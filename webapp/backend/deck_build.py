"""편집 문서 → 빈 PPT + 태그 파일.

사용자가 올린 PPT 를 고쳐 쓰지 않는다. **문서에 적힌 칸만으로 새로 만든다** — 그래서
올린 PPT 에 있던 환자 사진 · 이름 · 발표자 노트가 템플릿에 남을 길이 없다.
"""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Literal

from lxml import etree
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Cm, Emu, Pt
from pydantic import BaseModel, Field, field_validator

import case_deck as CD
import deck_template as DT
from hub_layouts import SLIDE_CM, THEMES

FONT = "Malgun Gothic"
ALIGN = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}
COLOR_NAMES = ("bg", "ink", "line", "panel", "accent")
_HEX = re.compile(r"#?[0-9A-Fa-f]{6}")
# 자유 기입 상자가 쓰는 규약 이름. 남는 상자는 이름 없이 둔다 — PowerPoint 에서 적는다.
MEMO_NAMES = (CD.NOTE_SOAP, CD.NOTE_LL, CD.NOTE_NEXT)


class El(BaseModel):
    """칸 하나. 좌표는 cm."""
    id: str = Field(default_factory=lambda: "e" + uuid.uuid4().hex[:8])
    t: Literal["photo", "text", "rect", "line", "table", "logo"]
    ratio: str = Field("", max_length=8)      # "free" — 편집기에서 비율을 안 지킨다
    x: float = Field(ge=-100, le=100)
    y: float = Field(ge=-100, le=100)
    w: float = Field(ge=0, le=100)
    h: float = Field(ge=0, le=100)
    # photo
    tag: str = ""
    fit: Literal["fill", "whole"] = "fill"
    r: float = Field(0, ge=0, le=50)          # 모서리 둥글기 (짧은 변의 %)
    bw: float = Field(0, ge=0, le=20)         # 테두리 pt
    bc: str = "line"
    # text · table
    text: str = Field("", max_length=4000)
    memo: bool = False
    pt: float = Field(18, ge=1, le=400)
    b: bool = False
    i: bool = False
    font: str = Field("", max_length=80)
    color: str = "ink"
    align: Literal["l", "c", "r"] = "l"
    pad: float = Field(0, ge=0, le=10)
    rows: list[list[str]] = Field([], max_length=60)
    cols: list[float] = Field([], max_length=30)
    head: str | None = None
    # rect · logo 바탕
    fill: str | None = None
    # line
    lw: float = Field(.75, ge=0, le=40)
    # logo
    auto: bool = False                        # 자동 위치를 쓰는 중 (화면이 다시 잡는다)
    op: float = Field(100, ge=0, le=100)      # 투명도 %
    mark: bool = False                        # 워터마크 — 배경 뺀 그림을 연하게, 맨 뒤에

    @field_validator("id")
    @classmethod
    def _id(cls, v):
        if not re.fullmatch(r"[\w.-]{1,40}", v):
            raise ValueError("칸 이름에 쓸 수 없는 글자가 있습니다")
        return v

    @field_validator("bc", "color", "fill", "head")
    @classmethod
    def _color(cls, v):
        if v is not None and v not in COLOR_NAMES and not _HEX.fullmatch(v):
            raise ValueError(f"색을 읽을 수 없습니다: {v}")
        return v


class DocSlide(BaseModel):
    section: str = Field("", max_length=40)
    name: str = Field("", max_length=80)
    by: str = Field("", max_length=80)
    layout: str = ""                          # Hub 의 어느 장에서 왔나
    use: Literal["first", "visit", "optional"] = "first"
    bg: str | None = None                     # 이 장만 다른 배경
    nologo: bool = False                      # 이 장에서는 로고를 뺐다
    nomark: bool = False                      # 이 장에서는 워터마크를 뺐다
    els: list[El] = Field([], max_length=300)


class LabelFmt(BaseModel):
    date: str = Field("yyyy.mm.dd", max_length=30)
    visit: Literal["num", "letter", "none"] = "num"


class LogoCfg(BaseModel):
    on: bool = False
    size: Literal["s", "m", "l"] = "m"
    pos: Literal["auto", "tl", "tr", "bl", "br"] = "auto"
    scope: Literal["all", "first"] = "all"
    mark: float = Field(0, ge=0, le=100)      # 워터마크의 진하기 %. 0 이면 없다


class Section(BaseModel):
    key: str = Field(max_length=40)
    name: str = Field(max_length=40)
    use: Literal["first", "visit", "optional"] = "first"
    required: bool = False


class Doc(BaseModel):
    format: int = 1
    id: str = ""
    name: str = Field(min_length=1, max_length=60)
    ratio: Literal["16:9", "4:3"] = "16:9"
    size: tuple[float, float] | None = None   # 올린 PPT 의 크기가 두 비율이 아닐 때 (cm)
    theme: str = "white"
    colors: dict[str, str] = {}
    label: LabelFmt = LabelFmt()
    logo: LogoCfg = LogoCfg()
    sections: list[Section] = Field([], max_length=30)      # 항목과 그 순서
    slides: list[DocSlide] = Field(min_length=1, max_length=80)

    @field_validator("colors")
    @classmethod
    def _colors(cls, v):
        for k, c in v.items():
            if k not in COLOR_NAMES or not _HEX.fullmatch(c):
                raise ValueError(f"색을 읽을 수 없습니다: {k} {c}")
        return v

    @field_validator("size")
    @classmethod
    def _size(cls, v):
        if v and not all(5 <= n <= 140 for n in v):
            raise ValueError("슬라이드 크기가 5~140 cm 밖입니다")
        return v

    @property
    def slide_cm(self) -> tuple[float, float]:
        return tuple(self.size) if self.size else SLIDE_CM[self.ratio]

    def palette(self) -> dict[str, str]:
        base = THEMES.get(self.theme, THEMES["white"])
        return {k: (self.colors.get(k) or base[k]).lstrip("#").upper() for k in COLOR_NAMES}


def is_dark(rgb: str) -> bool:
    r, g, b = (int(rgb[i:i + 2], 16) for i in (0, 2, 4))
    return r * .299 + g * .587 + b * .114 < 128


# ── 칸 그리기 ─────────────────────────────────────────────────────────────────
class _Painter:
    def __init__(self, doc: Doc, logos: dict[str, Path]):
        self.doc, self.logos = doc, logos
        self.colors = doc.palette()

    def rgb(self, name: str | None) -> RGBColor | None:
        if not name:
            return None
        return RGBColor.from_string(self.colors.get(name) or name.lstrip("#").upper())

    def box(self, e: El):
        return Cm(e.x), Cm(e.y), Cm(e.w), Cm(e.h)

    def _font(self, run_or_end, e: El, bold: bool) -> None:
        """한글은 ea 글꼴을 따로 봐서 latin 만 정하면 다른 글꼴로 나온다. 둘 다 적는다."""
        rPr = run_or_end
        rPr.set("sz", str(int(round(e.pt * 100))))
        rPr.set("b", "1" if bold else "0")
        if e.i:
            rPr.set("i", "1")
        rPr.set("lang", "ko-KR")
        for tag in ("a:solidFill", "a:latin", "a:ea"):
            for old in rPr.findall(qn(tag)):
                rPr.remove(old)
        fill = etree.SubElement(rPr, qn("a:solidFill"))
        etree.SubElement(fill, qn("a:srgbClr")).set("val", str(self.rgb(e.color)))
        for tag in ("a:latin", "a:ea"):
            etree.SubElement(rPr, qn(tag)).set("typeface", e.font or FONT)

    def write(self, tf, text: str, e: El, bold: bool) -> None:
        for n, line in enumerate(text.split("\n")):
            p = tf.paragraphs[0] if n == 0 else tf.add_paragraph()
            p.alignment = ALIGN[e.align]
            r = p.add_run()
            r.text = line
            self._font(r._r.get_or_add_rPr(), e, bold)
            # 빈 상자에 사람이 적을 때도 같은 글꼴로 나오게 한다
            end = etree.SubElement(p._p, qn("a:endParaRPr"))
            self._font(end, e, bold)

    def text(self, slide, e: El, name: str):
        sh = slide.shapes.add_textbox(*self.box(e))
        sh.name = name
        tf = sh.text_frame
        tf.word_wrap, tf.auto_size, tf.vertical_anchor = True, MSO_AUTO_SIZE.NONE, MSO_ANCHOR.TOP
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = Cm(e.pad)
        if e.fill:
            sh.fill.solid()
            sh.fill.fore_color.rgb = self.rgb(e.fill)
        self.write(tf, e.text, e, e.b)
        return sh

    def rect(self, slide, e: El, name: str, fill: str | None):
        kind = MSO_SHAPE.ROUNDED_RECTANGLE if e.r else MSO_SHAPE.RECTANGLE
        sh = slide.shapes.add_shape(kind, *self.box(e))
        sh.name = name
        if e.r:
            sh.adjustments[0] = e.r / 100
        if fill:
            sh.fill.solid()
            sh.fill.fore_color.rgb = self.rgb(fill)
        else:
            sh.fill.background()
        if e.bw:
            sh.line.width, sh.line.color.rgb = Pt(e.bw), self.rgb(e.bc)
        else:
            sh.line.fill.background()
        sh.shadow.inherit = False
        return sh

    def line(self, slide, e: El, name: str):
        sh = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Cm(e.x), Cm(e.y), Cm(e.x + e.w), Cm(e.y + e.h))
        sh.name = name
        sh.line.width, sh.line.color.rgb = Pt(e.lw), self.rgb(e.color)
        return sh

    def table(self, slide, e: El, name: str):
        rows = [r for r in e.rows if r]
        if not rows:
            return None
        n = max(len(r) for r in rows)
        sh = slide.shapes.add_table(len(rows), n, *self.box(e))
        sh.name = name
        tb = sh.table
        pr = tb._tbl.tblPr
        for k in ("firstRow", "bandRow"):
            pr.set(k, "0")
        for s in pr.findall(qn("a:tableStyleId")):
            s.text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"        # 서식 없음 · 눈금 없음
        cols = e.cols if len(e.cols) == n and sum(e.cols) > 0 else [1 / n] * n
        for c, f in zip(tb.columns, cols):
            c.width = Cm(e.w * f / sum(cols))
        for i, r in enumerate(rows):
            tb.rows[i].height = Cm(e.h / len(rows))
            for j in range(n):
                cell = tb.cell(i, j)
                cell.margin_left = cell.margin_right = Cm(.2)
                cell.margin_top = cell.margin_bottom = Cm(.05)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                if i == 0 and e.head:
                    cell.fill.solid()
                    cell.fill.fore_color.rgb = self.rgb(e.head)
                else:
                    cell.fill.background()
                self.write(cell.text_frame, r[j] if j < len(r) else "", e, i == 0)
                tcPr = cell._tc.get_or_add_tcPr()
                ln = etree.Element(qn("a:lnB"))
                ln.set("w", "9525")
                etree.SubElement(etree.SubElement(ln, qn("a:solidFill")), qn("a:srgbClr")).set("val", str(self.rgb("line")))
                tcPr.insert(0, ln)               # 규격상 선이 채우기보다 앞이다
        return sh

    def logo(self, slide, e: El, name: str, bg: str):
        """로고 PNG 를 칸 안에 비율 그대로. 어두운 배경인데 밝은 배경용뿐이면 흰 바탕을 깐다."""
        dark = is_dark(bg)
        src = (self.logos.get("mark_dark" if dark else "mark_light") if e.mark else
               self.logos.get("dark" if dark else "light") or self.logos.get("light") or self.logos.get("dark"))
        if src is None:
            return
        fill = e.fill
        if e.mark:
            pass                                 # 워터마크에는 바탕을 깔지 않는다
        elif fill is None and dark and "dark" not in self.logos:
            fill = "FFFFFF"
        elif fill is None and not dark and "light" not in self.logos:
            fill = "1B1F24"
        if fill:
            back = self.rect(slide, e.model_copy(update={"r": 12, "bw": 0}), f"{name} 바탕", fill)
            back.name = f"{name} 바탕"
        pad = min(e.w, e.h) * .12 if fill else 0
        with Image.open(src) as im:
            iw, ih = im.size
        bw, bh = e.w - pad * 2, e.h - pad * 2
        k = min(bw / iw, bh / ih)
        w, h = iw * k, ih * k
        pic = slide.shapes.add_picture(str(src), Cm(e.x + (e.w - w) / 2), Cm(e.y + (e.h - h) / 2), Cm(w), Cm(h))
        pic.name = name
        if e.op < 100:
            blip = pic._element.find(".//" + qn("a:blip"))
            etree.SubElement(blip, qn("a:alphaModFix")).set("amt", str(int(e.op * 1000)))


# ── 문서 → 파일 ───────────────────────────────────────────────────────────────
def _boxes(s: DocSlide):
    return {e.tag: (e.x, e.y, e.w, e.h) for e in s.els if e.t == "photo"}


def _same_photos(a: DocSlide, b: DocSlide) -> bool:
    """사진 구성이 같은 장인가 — 초진 PPT 에 십자뷰가 두 장 생기지 않게 본다."""
    x, y = _boxes(a), _boxes(b)
    return bool(x) and x.keys() == y.keys() and all(
        abs(p - q) < .3 for k in x for p, q in zip(x[k], y[k]))


def check(doc: Doc) -> None:
    """저장하기 전에 사람이 고칠 수 있는 말로 막는다."""
    visits = [s for s in doc.slides if s.use == "visit"]
    if not visits:
        raise DT.TemplateError("내원 기록이 없습니다")
    if not any(e.t == "photo" and e.tag in DT.IO_TAGS for s in visits for e in s.els):
        raise DT.TemplateError("내원 기록에 구내 사진 칸이 하나는 있어야 합니다")
    ids = [e.id for s in doc.slides for e in s.els]
    if len(ids) != len(set(ids)):
        raise DT.TemplateError("칸 이름이 겹칩니다")
    for s in doc.slides:
        for e in s.els:
            if e.t == "photo" and not DT.TAG.fullmatch(e.tag):
                raise DT.TemplateError(f"'{s.name or s.section}' 에 태그 없는 사진 칸이 있습니다")
            if e.t == "photo" and (e.w < .3 or e.h < .3):
                raise DT.TemplateError(f"'{s.name or s.section}' 에 너무 작은 사진 칸이 있습니다")


def build(doc: Doc, out: Path, logos: dict[str, Path], rev: int = 1) -> Path:
    """문서를 out 폴더에 PPT 와 태그 파일로 만든다. 반환: 태그 파일 경로."""
    check(doc)
    out.mkdir(parents=True, exist_ok=True)
    prs = Presentation()
    prs.slide_width, prs.slide_height = (Emu(int(round(v * 360000))) for v in doc.slide_cm)
    prs.core_properties.author = prs.core_properties.last_modified_by = "CRoCs"
    prs.core_properties.title = doc.name
    paint = _Painter(doc, logos)
    visits = [s for s in doc.slides if s.use == "visit"]
    tags = []
    memo_slide = max(visits, key=lambda s: len({e.tag for e in s.els} & DT.IO_TAGS.keys()))
    for s in doc.slides:
        if s.use == "first" and any(_same_photos(s, v) for v in visits):
            continue
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        bg = (s.bg or "bg")
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = paint.rgb(bg)
        cells, memos = [], list(MEMO_NAMES) if s is memo_slide else []
        for e in s.els:
            name = f"{e.t} {e.id}"
            if e.t == "photo":
                paint.rect(slide, e, name, "panel")
                cells.append({"id": e.id, "tag": e.tag, "shape": name, "fit": e.fit, "pos": DT.tag_name(e.tag),
                              "r": e.r, "bw": e.bw, "bc": str(paint.rgb(e.bc))})
            elif e.t == "text":
                paint.text(slide, e, name)
                if DT.TOKEN.search(e.text):
                    cells.append({"id": e.id, "tag": "text", "shape": name, "text": e.text})
                elif e.memo and memos:
                    cells.append({"id": memos.pop(0), "tag": "note", "shape": name})
            elif e.t == "rect":
                paint.rect(slide, e, name, e.fill)
            elif e.t == "line":
                paint.line(slide, e, name)
            elif e.t == "table":
                if paint.table(slide, e, name) is not None and any(DT.TOKEN.search(c) for r in e.rows for c in r):
                    cells.append({"id": e.id, "tag": "text", "shape": name, "text": ""})
            elif e.t == "logo":
                paint.logo(slide, e, name, str(paint.rgb(bg)))
        # 마지막 사진 뒤에 놓인 것은 사진 위에 얹힌다 — 화면도 두 겹으로 그린다
        last = max((i for i, e in enumerate(s.els) if e.t == "photo"), default=-1)
        layer = [(i > last >= 0, e.model_dump(exclude_defaults=True) | {"t": e.t}) for i, e in enumerate(s.els) if e.t != "photo"]
        art = {"bg": str(paint.rgb(bg)), "els": [e for top, e in layer if not top], "top": [e for top, e in layer if top]}
        tags.append({"art": art, "slide": len(prs.slides), "use": s.use, "label": s.name or s.section, "cells": cells})
    prs.save(out / "deck.pptx")
    spec = {"format": DT.FORMAT, "id": doc.id or "draft", "rev": rev, "name": doc.name, "base": "deck.pptx",
            "made": True, "label": doc.label.model_dump(), "palette": paint.colors, "slides": tags}
    dst = out / "deck.template.json"
    dst.write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
    return dst
