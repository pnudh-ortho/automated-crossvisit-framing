"""PPT 양식 = PPT 파일 + 태그 (TEMPLATE_SPEC.md)

`이름.template.json` 이 **어느 장을 언제 쓰고, 어느 도형에 무엇이 들어가는지** 적는다.
코드는 슬라이드 번호나 십자 모양을 알지 못한다 — 여기서 읽은 것만 본다. 병원마다
장수와 배치가 달라도 이 파일만 다르면 된다.

좌표는 적지 않는다. 도형 이름으로 찾아 PPT 에서 읽으므로, PowerPoint 에서 칸을
옮기면 코드도 태그 파일도 손대지 않고 따라온다.

    슬라이드 태그 use   first 초진 한 번 · visit 매번 추가 · optional 필요할 때
                        (적히지 않은 장은 '제외')
    칸 태그 tag         io.front …   구내 5종. **환자의** 좌우다
                        face.N       찍은 순서로 세운 N 번째 얼굴
                        x.이름       사람이 직접 넣는 사진
                        line         머리말 뒤에 값을 채우는 줄
                        note         날짜 · 기간 · 자유 기입 상자
                        text         {date} · {name} 같은 토큰이 든 글 (글꼴은 칸의 것)
                        first.태그   초진 때 넣은 그 사진 (비교용)
"""

from __future__ import annotations

import copy
import json
import re
import shutil
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from pptx import Presentation
from pydantic import BaseModel, ValidationError

import case_deck as CD
import ppt_writer as W
from coords import WindowCm, emu_to_cm
from template import load_presentation, shape_window_cm

FORMAT = 1
IO_TAGS = {"io.front": "IO_FRONT", "io.right": "IO_RIGHT", "io.left": "IO_LEFT",
           "io.upper": "IO_UPPER", "io.lower": "IO_LOWER"}
_PHOTO = r"io\.(?:front|right|left|upper|lower)|face\.[1-9]\d*|x\.\S.*"
TAG = re.compile(rf"(?:first\.)?(?:{_PHOTO})")
_ANY_TAG = re.compile(rf"(?:first\.)?(?:{_PHOTO})|line|note|text")
TOKEN = re.compile(r"\{([a-z_]+)\}")
# '매번 추가' 장은 환자 PPT 로 복제된다. 옮길 줄 아는 딸린 파일은 이 넷뿐이다.
_CLONABLE = ("/image", "/hyperlink", "/slideLayout", "/notesSlide")


class TemplateError(ValueError):
    """양식을 쓸 수 없다. 사람에게 그대로 보여 줄 글을 담는다."""


class Cell(BaseModel):
    id: str
    tag: str
    # 자리 — 셋 중 하나. shape 가 원칙이고, 자리 잡을 도형이 없을 때만 나머지를 쓴다.
    shape: str | None = None
    like: str | None = None                      # 다른 칸과 같은 자리
    box: tuple[float, float, float, float] | None = None      # x y w h (cm)
    pos: str = ""                                # 화면에 보일 자리 이름 (L · R · C …)
    # line
    prefix: str = ""
    text: str = ""
    # 사진 칸의 모양 — 전체 보기 · 둥글기(%) · 테두리(pt, 색)
    fit: Literal["fill", "whole"] = "fill"
    r: float = 0
    bw: float = 0
    bc: str = "000000"
    # note — box 로 새로 만들 때의 글꼴. shape 면 도형에서 읽는다.
    size_pt: float = 12.0
    color: str = "FFFFFF"
    bold: bool = False


class SlideTag(BaseModel):
    slide: int                                   # PPT 안의 장 번호 (1부터)
    use: Literal["first", "visit", "optional"]
    file: str | None = None                      # base 가 아닌 PPT 의 장
    label: str = ""
    art: dict | None = None                      # 사진을 뺀 나머지 칸 — 검수 화면의 바탕
    covers: bool = False                         # 사진을 가리는 띠를 화면에도 그린다
    cells: list[Cell] = []


class TemplateFile(BaseModel):
    format: int
    id: str
    name: str
    base: str
    rev: int = 1
    # 앱이 만든 양식인가. 그러면 빈 사진 칸을 지우고, 차수 장에 차수를 새겨 둔다.
    made: bool = False
    label: dict[str, str] = {}
    palette: dict[str, str] = {}
    slides: list[SlideTag]


@dataclass(frozen=True)
class Anchor:
    """사진이 들어갈 자리."""
    slide: int            # 장 번호 (`DeckTemplate.numbers`)
    pos: str
    window: WindowCm
    shape_name: str       # 넣기 전에 걷어낼 자리잡이 도형
    tag: str = ""
    cell: Cell | None = None


_TAG_NAMES = {"io.front": "정면", "io.right": "우측", "io.left": "좌측", "io.upper": "상악", "io.lower": "하악"}


def tag_name(tag: str) -> str:
    """사람이 읽는 태그 이름."""
    if tag.startswith("first."):
        return "초진 " + tag_name(tag[6:])
    if tag.startswith("face."):
        return f"얼굴 {tag[5:]}"
    return _TAG_NAMES.get(tag) or (tag[2:] if tag.startswith("x.") else tag)


def visit_number(letter: str) -> int:
    """차수 글자 → 몇 번째 내원인가. A=1 … Z=26, ZA=27 (naming.next_letter 의 순서)."""
    z = len(letter) - len(letter.lstrip("Z"))
    rest = letter[z:]
    if not rest:
        return 26 * z
    n = 0
    for ch in rest:
        n = n * 26 + ord(ch) - 64
    return 26 * z + n


def format_date(yymmdd: str, pattern: str) -> str:
    """"24.09.26" → 양식의 날짜 표기."""
    nums = re.findall(r"\d+", yymmdd or "")
    if len(nums) < 3:
        return yymmdd or ""
    y, m, d = (int(x) for x in nums[:3])
    y += 2000 if y < 100 else 0
    for k, v in (("yyyy", f"{y:04d}"), ("yy", f"{y % 100:02d}"), ("mm", f"{m:02d}"), ("dd", f"{d:02d}"),
                 ("m", str(m)), ("d", str(d))):
        pattern = re.sub(rf"(?<![a-z]){k}(?![a-z])", v, pattern)
    return pattern


@dataclass(frozen=True)
class Places:
    """이 작업에서 실제로 만드는 장에 있는 자리들."""
    order: list[str] = field(default_factory=list)        # 얼굴 1번부터의 칸
    mirrors: dict[str, str] = field(default_factory=dict)  # 같은 얼굴을 다시 쓰는 칸 → 첫 칸
    manual: list[str] = field(default_factory=list)       # 사람이 직접 넣는 칸
    recall: list[str] = field(default_factory=list)       # 초진 사진을 불러오는 칸


def _find(slide, name: str):
    """이름이 맞는 도형 중 가장 큰 것. 한 장에 같은 이름이 겹치는 양식이 있다."""
    got = [sh for sh in slide.shapes if sh.name == name]
    return max(got, key=lambda s: (s.width or 0) * (s.height or 0)) if got else None


class DeckTemplate:
    """읽어 둔 양식 하나. 만들어진 뒤에는 바뀌지 않는다(노트 글자 크기만 설정을 따른다).

    **장 번호**는 초진 PPT 에서의 순서다. `optional` 장은 넣을지 그때 정해지므로
    번호를 맨 뒤로 미룬다 — 넣고 안 넣고에 따라 다른 장의 번호가 밀리면 안 된다.
    """

    def __init__(self, path: str | Path, slot_by_class: dict[str, str],
                 info_box: str = "INFO_BOX"):
        self.path = Path(path)
        self.info_box = info_box
        try:
            spec = TemplateFile(**json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, ValidationError, TypeError) as e:
            raise TemplateError(f"양식 파일을 읽을 수 없습니다: {self.path.name} — {e}") from e
        if spec.format != FORMAT:
            raise TemplateError(f"이 버전에서 읽을 수 없는 양식입니다 (format {spec.format})")
        for f in {spec.base, *(s.file for s in spec.slides if s.file)}:
            if Path(f).name != f or not f.lower().endswith(".pptx"):
                raise TemplateError(f"양식의 PPT 는 같은 폴더에 있어야 합니다: {f}")
        self.id, self.name, self.rev, self.made = spec.id, spec.name, spec.rev, spec.made
        self.label = {"date": "yy.mm.dd", "visit": "letter", **spec.label}
        self.palette = spec.palette
        self.slot_of = {t: slot_by_class[c] for t, c in IO_TAGS.items()}
        self._open: dict[str, Presentation] = {}
        self.scale: tuple[float, float, float] | None = None
        spec = self._without_missing_base(spec)
        self.base, self.slides = spec.base, spec.slides
        always = [s for s in self.slides if s.use != "optional"]
        self.numbers = {id(s): n for n, s in enumerate(
            always + [s for s in self.slides if s.use == "optional"], start=1)}
        self._check()
        self._read()

    # ── 읽기 ────────────────────────────────────────────────────────────────
    def _without_missing_base(self, spec: TemplateFile) -> TemplateFile:
        """앞부분 PPT 가 없으면 '매번 추가' 장만으로 산다 — 십자뷰 한 장짜리 PPT."""
        if (self.path.parent / spec.base).exists():
            return spec
        rest = [s for s in spec.slides if s.file and (self.path.parent / s.file).exists()]
        if not rest or len({s.file for s in rest}) > 1:
            raise TemplateError(f"양식의 PPT 가 없습니다: {spec.base}")
        slides = [s.model_copy(update={"file": None,
                                       "cells": [c for c in s.cells if c.shape]}) for s in rest]
        return spec.model_copy(update={"base": rest[0].file, "slides": slides})

    def _source(self, s: SlideTag):
        """장의 원본 슬라이드. **읽기만 한다** — 고칠 PPT 는 따로 연다."""
        f = s.file or self.base
        if f not in self._open:
            p = self.path.parent / f
            if not p.exists():
                raise TemplateError(f"양식의 PPT 가 없습니다: {f}")
            self._open[f] = load_presentation(p)
        slides = self._open[f].slides
        if not 1 <= s.slide <= len(slides):
            raise TemplateError(f"{f} 에 {s.slide}번 장이 없습니다 (모두 {len(slides)}장)")
        return slides[s.slide - 1]

    def _check(self) -> None:
        """쓰다가 깨질 양식을 **올릴 때** 막는다."""
        seen: set[str] = set()
        where: set[tuple] = set()
        for s in self.slides:
            src = self._source(s)
            at = f"{s.slide}번 장"
            if (s.file, s.slide) in where:
                raise TemplateError(f"{at}이 두 번 적혀 있습니다")
            where.add((s.file, s.slide))
            for c in s.cells:
                if not _ANY_TAG.fullmatch(c.tag):
                    raise TemplateError(f"{at}: 모르는 태그입니다 — {c.tag}")
                if not re.fullmatch(r"[\w.-]+", c.id):      # 임시 파일 이름에도 쓰인다
                    raise TemplateError(f"{at}: 칸 이름에 쓸 수 없는 글자가 있습니다 — {c.id}")
                if c.id in seen:
                    raise TemplateError(f"{at}: 칸 이름이 겹칩니다 — {c.id}")
                if c.like and c.like not in seen:
                    raise TemplateError(f"{at}: 따라갈 칸이 없습니다 — {c.like}")
                seen.add(c.id)
                if c.tag == "line":
                    if not c.prefix:
                        raise TemplateError(f"{at}: 머리말이 비어 있습니다 — {c.id}")
                elif c.shape is None and c.like is None and c.box is None:
                    raise TemplateError(f"{at}: 자리가 없는 칸입니다 — {c.id}")
                elif c.shape is not None and _find(src, c.shape) is None:
                    raise TemplateError(f"{at}: 도형 '{c.shape}' 이 없습니다")
            if s.use != "first" and any(
                    not r.reltype.endswith(_CLONABLE) for r in src.part.rels.values()):
                raise TemplateError(f"{at}: 차트 · 동영상이 있는 장은 '매번 추가'나 "
                                    "'필요할 때 추가'로 쓸 수 없습니다")
        if not any(s.use == "visit" for s in self.slides):
            raise TemplateError("'매번 추가' 장이 하나는 있어야 합니다")
        if not any(c.tag in IO_TAGS for c in self.main.cells):
            raise TemplateError("'매번 추가' 장에 구내 사진 칸이 하나는 있어야 합니다")

    @property
    def main(self) -> SlideTag:
        """차수 장 — 구내 칸이 가장 많은 '매번 추가' 장. 정합과 차수 표시가 여기서 산다."""
        return max((s for s in self.slides if s.use == "visit"),
                   key=lambda s: len({c.tag for c in s.cells} & IO_TAGS.keys()))

    def _slot_cells(self) -> dict[str, Cell]:
        """차수 장의 구내 칸 {슬롯: 칸}. 같은 사진을 두 번 놓았으면 앞의 것이 자리고 뒤는 덤이다."""
        out: dict[str, Cell] = {}
        for c in self.main.cells:
            if c.tag in IO_TAGS:
                out.setdefault(self.slot_of[c.tag], c)
        return out

    def _read(self) -> None:
        base = self._source(next((s for s in self.slides if not s.file), self.slides[0]))
        prs = base.part.package.presentation_part.presentation
        self.slide_cm = (emu_to_cm(prs.slide_width), emu_to_cm(prs.slide_height))
        main = self.main
        self.main_no = self.numbers[id(main)]
        self.anchors: dict[str, Anchor] = {}     # 차수 장을 뺀 나머지의 사진 자리
        self.io_cells: list[tuple[str, str]] = []            # (슬롯, 칸)
        self.texts: dict[int, list[Cell]] = {}   # 토큰이 든 글
        self.prefixes: dict[int, dict[str, str]] = {}        # 장 → {머리말: 서식}
        self.labels = {self.numbers[id(s)]: s.label for s in self.slides if s.label}
        slots: dict[str, WindowCm] = {}
        notes: dict[str, dict] = {}
        windows: dict[str, WindowCm] = {}
        for s in self.slides:
            src, no = self._source(s), self.numbers[id(s)]
            for c in s.cells:
                if c.tag == "line":
                    self.prefixes.setdefault(no, {})[c.prefix] = c.text
                    continue
                if c.tag == "text":
                    self.texts.setdefault(no, []).append(c)
                    continue
                shape = _find(src, c.shape) if c.shape else None
                win = (shape_window_cm(shape) if shape is not None
                       else windows[c.like] if c.like else WindowCm(*c.box))
                windows[c.id] = win
                if c.tag == "note":
                    if s is main:
                        font = (CD._run_font(shape) if shape is not None else
                                {"size_pt": c.size_pt, "color": c.color, "bold": c.bold})
                        notes[c.id] = {"x": win.x, "y": win.y, "w": win.w, "h": win.h,
                                       "size_pt": font["size_pt"] or 12.0,
                                       "color": font["color"] or "FFFFFF",
                                       "bold": font["bold"], "font": font}
                    continue
                if s is main and c.tag in IO_TAGS and self._slot_cells()[self.slot_of[c.tag]] is c:
                    slots[self.slot_of[c.tag]] = win
                    continue
                self.anchors[c.id] = Anchor(no, c.pos, win, c.shape or "", c.tag, c)
                if c.tag in IO_TAGS:
                    self.io_cells.append((self.slot_of[c.tag], c.id))
        self._places = {m: self._places_in(self.slides_for(m)) for m in ("first", "revisit")}
        self.face_order, self.mirrors = self._places["first"].order, self._places["first"].mirrors
        # 양식에 없는 구내 칸도 창은 있어야 한다 — 슬라이드에는 안 실려도 잘라서
        # 파일로는 저장한다. 크기는 있는 칸을 따른다.
        ref = next(iter(slots.values()))
        self.absent = {x for x in self.slot_of.values() if x not in slots}
        self.slot_windows = {x: slots.get(x) or WindowCm(0.0, 0.0, ref.w, ref.h)
                             for x in self.slot_of.values()}
        self.note_boxes = {k: notes[k] for k in CD.NOTE_ORDER if k in notes}

    def source_slides(self, use: str = "first"):
        """(장 번호, 태그, 원본 슬라이드) — 화면이 양식의 띠 · 선 · 글을 읽어 가는 길."""
        return [(self.numbers[id(s)], s, self._source(s)) for s in self.slides if s.use == use]

    def _places_in(self, nos: list[int]) -> Places:
        faces: dict[int, str] = {}
        out = Places()
        seen: dict[str, str] = {}
        for cid, a in self.anchors.items():
            if a.slide not in nos:
                continue
            if a.tag.startswith("first."):
                out.recall.append(cid)
            elif a.tag.startswith("face."):
                n = int(a.tag[5:])
                if n in faces:
                    out.mirrors[cid] = faces[n]
                else:
                    faces[n] = cid
            elif a.tag.startswith("x."):
                if a.tag in seen:
                    out.mirrors[cid] = seen[a.tag]
                else:
                    seen[a.tag] = cid
                    out.manual.append(cid)
        out.order.extend(faces[n] for n in sorted(faces))
        return out

    def places(self, mode: str) -> Places:
        return self._places["first" if mode == "first" else "revisit"]

    @property
    def styles(self) -> dict[str, Cell]:
        """차수 장의 구내 칸 모양 {슬롯: 칸}."""
        return self._slot_cells()

    def background(self, no: int) -> str:
        """그 장의 배경색 — '전체 보기' 칸에서 사진 옆에 남는 자리를 이 색으로 채운다."""
        art = next((s.art for s in self.slides if self.numbers[id(s)] == no and s.art), None)
        return art["bg"] if art else "000000"

    def fit_to(self, slide_cm: tuple[float, float]) -> "DeckTemplate":
        """슬라이드 크기가 다른 PPT 에 쓸 사본. 비율을 지켜 줄이고 가운데에 놓는다."""
        (w, h), (W0, H0) = self.slide_cm, slide_cm
        if not self.made or (abs(w - W0) < .02 and abs(h - H0) < .02):
            return self
        k = min(W0 / w, H0 / h)
        dx, dy = (W0 - w * k) / 2, (H0 - h * k) / 2

        def win(b):
            return WindowCm(b.x * k + dx, b.y * k + dy, b.w * k, b.h * k)

        def art(e):
            out = {**e, "x": e["x"] * k + dx, "y": e["y"] * k + dy, "w": e["w"] * k, "h": e["h"] * k}
            return {**out, "pt": e["pt"] * k} if "pt" in e else {**out, "pt": 18 * k} if e["t"] in ("text", "table") else out
        t = copy.copy(self)
        t.scale, t.slide_cm = (k, dx, dy), tuple(slide_cm)
        t.anchors = {c: replace(a, window=win(a.window)) for c, a in self.anchors.items()}
        t.slot_windows = {s: win(b) for s, b in self.slot_windows.items()}
        t.note_boxes = {n: {**b, **{f: getattr(win(WindowCm(b["x"], b["y"], b["w"], b["h"])), f) for f in "xywh"}}
                        for n, b in self.note_boxes.items()}
        t.slides = [s.model_copy(update={"art": s.art and {**s.art, "els": [art(e) for e in s.art["els"]],
                                                           "top": [art(e) for e in s.art.get("top", [])]}}) for s in self.slides]
        t.numbers = {id(n): self.numbers[id(o)] for n, o in zip(t.slides, self.slides)}
        return t

    def cells_on(self, nos) -> dict[str, Anchor]:
        return {k: a for k, a in self.anchors.items() if a.slide in nos}

    def slides_for(self, mode: str) -> list[int]:
        """이 작업(초진 · 재진)에서 만들 장 번호."""
        return [n for s in self.slides for n in [self.numbers[id(s)]]
                if s.use != "first" or mode == "first"]

    def optional_nos(self) -> set[int]:
        return {self.numbers[id(s)] for s in self.slides if s.use == "optional"}

    def show_visit(self, letter: str) -> str:
        how = self.label["visit"]
        return "" if how == "none" else str(visit_number(letter)) if how == "num" else letter

    def apply_note_sizes(self, sizes: dict) -> None:
        for k, v in (sizes or {}).items():
            if k in self.note_boxes and v:
                self.note_boxes[k]["size_pt"] = float(v)
                self.note_boxes[k]["font"]["size_pt"] = float(v)

    # ── 만들기 ──────────────────────────────────────────────────────────────
    def _name_cells(self, s: SlideTag, slide) -> None:
        """차수 장의 도형에 규약 이름을 단다. 다음 내원 때 이 이름으로 정확히 찾는다."""
        if s is not self.main:
            return
        for slot, c in self._slot_cells().items():
            if c.shape:
                _find(slide, c.shape).name = slot
        for c in s.cells:
            if c.shape and c.tag == "note":
                _find(slide, c.shape).name = c.id

    def build_first(self, dest: str | Path, optional: set[int] = frozenset()):
        """초진 PPT. 반환: (PPT, {장 번호: 슬라이드})."""
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.path.parent / self.base, dest)
        prs = load_presentation(dest)
        want = [s for s in self.slides
                if s.use != "optional" or self.numbers[id(s)] in optional]
        own = {s.slide: el for s in self.slides if not s.file
               for el in [prs.slides._sldIdLst[s.slide - 1]]}
        keep = {s.slide for s in want if not s.file}
        layout = prs.slides[max(keep) - 1].slide_layout if keep else None
        CD.drop_slides(prs, keep=keep)
        ids = prs.slides._sldIdLst
        out: dict[int, object] = {}
        for at, s in enumerate(want):
            if s.file:
                # 다른 PPT 에서 온 장 — 바탕을 앞부분과 같게 하려고 그 레이아웃 위에 얹는다
                slide = W.clone_slide(prs, self._source(s), layout=layout,
                                      drop={self.info_box} if CD.NOTE_DATE in self.note_boxes
                                      else frozenset())
                el = ids[-1]
            else:
                el = own[s.slide]
                slide = prs.part.related_slide(el.rId)
            ids.remove(el)
            ids.insert(at, el)                   # 적힌 순서가 곧 PPT 의 순서다
            self._name_cells(s, slide)
            if s is self.main:
                CD.add_note_boxes_from_layout(slide, self.note_boxes)
                CD.bring_to_front(slide, CD.NOTE_ORDER)
            out[self.numbers[id(s)]] = slide
        return prs, out

    def add_visit(self, prs, index: int, slide_cm: tuple[float, float] | None = None,
                  optional: set[int] = frozenset()) -> dict[int, object]:
        """환자 PPT 의 index 자리에 '매번 추가' 장들을 끼운다. 반환: {장 번호: 슬라이드}."""
        out: dict[int, object] = {}
        for s in self.slides:
            no = self.numbers[id(s)]
            if s.use == "first" or (s.use == "optional" and no not in optional):
                continue
            slide = W.clone_slide(prs, self._source(s), index + len(out),
                                  background=s.file is None)
            self._name_cells(s, slide)
            if self.scale:
                W.scale_slide(slide, *self.scale)
            if s is self.main:
                # 자리표는 양식 좌표다. 덱의 슬라이드 크기가 다르면 모서리 기준으로 앉힌다.
                have = {sh.name for sh in slide.shapes}
                CD.add_note_boxes_from_layout(
                    slide, self.note_boxes,
                    skip={CD.NOTE_DATE} if self.info_box in have else frozenset(),
                    ref_cm=self.slide_cm, slide_cm=slide_cm)
            out[no] = slide
        return out
