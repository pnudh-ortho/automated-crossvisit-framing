"""쓰던 PPT → 편집 문서의 장.

여기서 나가는 것은 **칸의 자리와 모양, 사람이 남기기로 한 글**뿐이다. 사진은 무엇인지
알아보는 데만 쓰고 버린다 — X-ray 에는 환자 이름이 그림 안에 박혀 있을 수 있다.
"""

from __future__ import annotations

import io
import re
from collections import Counter

from PIL import Image, ImageOps, ImageStat
from pptx import Presentation
from pptx.oxml.ns import qn

from coords import emu_to_cm
from hub_layouts import SLIDE_CM

_PIC, _GROUP, _LINE, _TABLE, _SHAPE = 13, 6, 9, 19, 1
IO_TAG = {"IO_FRONT": "io.front", "IO_RIGHT": "io.right", "IO_LEFT": "io.left",
          "IO_UPPER": "io.upper", "IO_LOWER": "io.lower"}
# 날짜 모양 → 표기. 앞의 것부터 본다. 월-일-연과 일-월-연은 글만으로 가릴 수 없어 고르게 한다.
_DATES = [(r"(?<!\d)20\d\d-\d\d?-\d\d?(?!\d)", "yyyy-mm-dd"), (r"(?<!\d)20\d\d/\d\d?/\d\d?(?!\d)", "yyyy/mm/dd"),
          (r"(?<!\d)20\d\d\s*\.\s*\d\d?\s*\.\s*\d\d?(?!\d)\.?", "yyyy.mm.dd"),
          (r"20\d\d\s*년\s*\d\d?\s*월\s*\d\d?\s*일", "yyyy년 m월 d일"),
          (r"(?<!\d)\d\d?/\d\d?/20\d\d(?!\d)", "mm/dd/yyyy"),
          (r"(?<!\d)\d\d\s*\.\s*\d\d?\s*\.\s*\d\d?(?!\d)\.?", "yy.mm.dd"),
          (r"(?<!\d)\d\d-\d\d-\d\d(?!\d)", "yy-mm-dd"), (r"(?<!\d)\d\d/\d\d/\d\d(?!\d)", "yy/mm/dd")]
_VISITS = [(r"(#\s*)\d{1,3}(?!\d)", "num"), (r"()\d{1,3}(?=\s*(?:차|회))", "num"),
           (r"((?:초진|재진|F/U)\s*)[A-Z]{1,2}(?![A-Za-z])", "letter")]


def tokenize(text: str) -> tuple[str, dict]:
    """글에서 날짜와 차수를 찾아 토큰으로. (바뀐 글, 알아낸 표기)"""
    found = {}
    for rx, fmt in _DATES:
        new, n = re.subn(rx, "{date}", text, count=1)
        if n:
            text, found["date"] = new, fmt
            break
    if "date" in found or len(text) < 30:            # 긴 글 속의 '3차' 까지 건드리지 않는다
        for rx, kind in _VISITS:
            new, n = re.subn(rx, r"\1{visit}", text, count=1)
            if n:
                text, found["visit"] = new, kind
                break
    return text, found


# 이름일 수 있는 세 글자를 가리는 데 쓴다. 틀리면 '남길 글'에서 꺼진 채 보일 뿐이다.
_SURNAMES = "김이박최정강조윤장임한오서신권황안송류유전홍고문양손배백허남심노하곽성차주우구민나진지엄채원천방공현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국"


def risky(text: str, hints: set[str] = frozenset()) -> bool:
    """환자를 가리킬 수 있는 글인가. 틀려도 되는 쪽(지움)이 기본이다.

    hints 는 파일 이름에서 온 낱말이다 — 환자 이름과 번호는 대개 파일 이름에도 있다.
    """
    t = re.sub(r"\{\w+\}", "", text)
    if any(h in t for h in hints) or re.fullmatch(rf"[{_SURNAMES}][가-힣]{{2}}", t.strip()):
        return True
    return bool(re.search(r"\d{3,}", t)) or len(t.strip()) > 20 or bool(
        re.search(r"(?:이름|성명|환자|Name|Pt\.?)\s*[:：]\s*\S", t))


def _rgb(fill) -> str | None:
    try:
        if fill.type == 1:
            return str(fill.fore_color.rgb)
    except (AttributeError, TypeError, ValueError):
        pass
    return None


def _background(slide) -> str:
    for part in (slide, slide.slide_layout, slide.slide_layout.slide_master):
        bg = part._element.cSld.find(qn("p:bg"))
        if bg is None:
            continue
        clr = bg.find(".//" + qn("a:srgbClr"))
        if clr is not None:
            return clr.get("val").upper()
        sch = bg.find(".//" + qn("a:schemeClr"))
        if sch is not None:                          # 테마 색 — 밝기만 맞추면 된다
            return "000000" if sch.get("val") in ("tx1", "dk1", "dk2", "tx2") else "FFFFFF"
    return "FFFFFF"


def _walk(shapes, ox=0.0, oy=0.0, kx=1.0, ky=1.0):
    """묶음을 풀어 (도형, x, y, w, h cm). 묶음 안의 좌표는 묶음의 자기 좌표계다."""
    for sh in shapes:
        try:
            x, y, w, h = (emu_to_cm(v or 0) for v in (sh.left, sh.top, sh.width, sh.height))
        except (TypeError, AttributeError):
            continue
        X, Y, W, H = ox + x * kx, oy + y * ky, w * kx, h * ky
        if sh.shape_type == _GROUP:
            xf = sh._element.grpSpPr.find(qn("a:xfrm"))
            off, ext = (xf.find(qn(t)) if xf is not None else None for t in ("a:chOff", "a:chExt"))
            if ext is not None and int(ext.get("cx")) and int(ext.get("cy")):
                sx, sy = W / emu_to_cm(int(ext.get("cx"))), H / emu_to_cm(int(ext.get("cy")))
                yield from _walk(sh.shapes, X - emu_to_cm(int(off.get("x"))) * sx,
                                 Y - emu_to_cm(int(off.get("y"))) * sy, sx, sy)
            continue
        yield sh, X, Y, W, H


def _image(sh):
    try:
        blob = sh.image.blob
        im = Image.open(io.BytesIO(blob))
        im.load()
        return sh.image.sha1, im.convert("RGB")
    except Exception:                                # noqa: BLE001 — EMF · 연결된 그림
        return None, None


def _is_gray(im: Image.Image) -> bool:
    return ImageStat.Stat(im.resize((48, 48)).convert("HSV").getchannel("S")).mean[0] < 18


def xray_kind(path) -> str | None:
    """파노라마 · 세팔로인지 색과 모양으로만 본다. 아니면 None — 사람이 고른다."""
    try:
        with Image.open(path) as im:
            im = im.convert("RGB")
            if not _is_gray(im):
                return None
            return "x.파노라마" if im.width > im.height * 1.45 else "x.세팔로" if im.height > im.width * .95 else None
    except OSError:
        return None


def _photo_label(sh, im, classifier) -> str:
    """무슨 사진인가. 모델은 거울로 찍은 원본을 배웠는데 PPT 에는 뒤집어 놓은 그림이
    들어 있다 — 위아래를 뒤집어 물어야 상악과 하악을 맞힌다. flipV 로 뒤집어 보이는
    그림은 속이 이미 원본이다."""
    xf = getattr(sh._element.spPr, "xfrm", None)
    raw = xf is not None and str(xf.get("flipV", "")).lower() in ("1", "true")
    crop = [getattr(sh, f"crop_{k}", 0) or 0 for k in ("left", "top", "right", "bottom")]
    if any(c > 0 for c in crop):
        w, h = im.size
        l, t, r, b = (max(0.0, c) for c in crop)
        if l + r < .95 and t + b < .95:
            im = im.crop((int(w * l), int(h * t), int(w * (1 - r)), int(h * (1 - b))))
    p = classifier.predict(im if raw else ImageOps.flip(im))
    if p.label in IO_TAG:
        return IO_TAG[p.label]
    if p.label == "FACE":
        return "face"
    if _is_gray(im):
        return "x.파노라마" if im.width > im.height * 1.45 else "x.세팔로"
    return "x.사진"


def _font(tf) -> dict:
    out = {}
    for para in tf.paragraphs:
        for r in para.runs:
            f = r.font
            if f.size:
                out["pt"] = round(f.size.pt, 1)
            if f.bold:
                out["b"] = True
            if f.name:
                out["font"] = f.name[:80]
            try:
                out["color"] = str(f.color.rgb)
            except (AttributeError, TypeError):
                pass
            out["align"] = {2: "c", 3: "r"}.get(int(para.alignment) if para.alignment else 0, "l")
            return out
    return out


_OURS = {"SLOT_FRONT": "io.front", "SLOT_LEFT": "io.right", "SLOT_RIGHT": "io.left", "SLOT_UPPER": "io.upper", "SLOT_LOWER": "io.lower"}


def _own_tag(name: str) -> str | None:
    """앱이 만든 PPT 의 사진은 이름이 곧 태그다 (ppt_writer.photo_shape_name)."""
    if not name.startswith("PHOTO_"):
        return None
    key = name[6:]
    first = key.startswith("FIRST_")
    if first:
        return "first." + key[6:]
    m = re.match(r"(?:IO_)?(SLOT_(?:FRONT|LEFT|RIGHT|UPPER|LOWER))", key)
    return _OURS[m.group(1)] if m else f"x.{key[2:]}" if key.startswith("X_") else "face" if key.startswith("FACE_") else None


def _who(text: str, hints: set[str]) -> str:
    """파일 이름에도 있는 환자 이름 · 번호는 그 자리에 다음 환자의 것이 들어갈 칸이다."""
    for h in sorted(hints, key=len, reverse=True):
        if re.fullmatch(r"[가-힣]{2,5}", h):
            text = text.replace(h, "{name}", 1)
        elif re.fullmatch(r"\d{4,}[A-Z]?", h):
            text = re.sub(rf"(?<!\d){h}(?!\d)", "{ortho_id}", text, count=1)
    return text


def find_date(text: str, pattern: str = "") -> str | None:
    """글 속의 날짜 → "yy.mm.dd". 월과 일의 순서가 헷갈리는 표기는 템플릿의 것을 따른다."""
    for rx, fmt in _DATES:
        m = re.search(rx, text)
        if m:
            n = [int(x) for x in re.findall(r"\d+", m.group(0))]
            if fmt == "mm/dd/yyyy":
                y, a, b = n[2], *((n[1], n[0]) if pattern.startswith("dd") else (n[0], n[1]))
            else:
                y, a, b = n
            if 1 <= a <= 12 and 1 <= b <= 31:
                return f"{y % 100:02d}.{a:02d}.{b:02d}"
    return None


def find_visit(text: str) -> str | int | None:
    """글 속의 차수. 숫자면 int, 글자면 str. '초진'만 적혀 있으면 1."""
    plain = re.sub("|".join(rx for rx, _f in _DATES), " ", text)
    for rx, kind in _VISITS:
        m = re.search(rx, plain)
        if m:
            v = re.search(r"\d+|[A-Z]{1,2}$", m.group(0)).group(0)
            return int(v) if kind == "num" else v
    return 1 if "초진" in plain else None


def read(data: bytes, classifier, filename: str = "") -> dict:
    """올린 PPT → {ratio, size, slides: [{name, section, use, bg, els, texts}], label, skipped}"""
    prs = Presentation(io.BytesIO(data))
    W, H = emu_to_cm(prs.slide_width), emu_to_cm(prs.slide_height)
    ratio = next((r for r, (w, h) in SLIDE_CM.items() if abs(W / H - w / h) < .01), None)
    k = SLIDE_CM[ratio][0] / W if ratio else 1.0     # 같은 비율이면 표준 크기로 맞춘다
    slides = list(prs.slides)
    # 여러 장에 되풀이되는 그림은 로고나 장식이다. 구내 · 얼굴 사진은 되풀이돼도 사진이다
    # (초진 사진을 비교하려고 다시 넣는 병원이 있다)
    seen = Counter()
    for s in slides:
        seen.update({_image(sh)[0] for sh, *_ in _walk(s.shapes) if sh.shape_type == _PIC or hasattr(sh, "image")})
    hints = {w for w in re.split(r"[^0-9A-Za-z가-힣]+", filename.rsplit(".", 1)[0]) if len(w) > 1}
    skipped = Counter()
    tags: dict[str, str] = {}
    label: dict[str, str] = {}
    out = []
    for no, s in enumerate(slides, start=1):
        els, texts, faces = [], [], []
        for n, (sh, x, y, w, h) in enumerate(_walk(s.shapes)):
            box = {"id": f"u{no}.{n}", **{a: round(v * k, 3) for a, v in zip("xywh", (x, y, w, h))}}
            kind = sh.shape_type
            if sh.name.startswith("BACKDROP_"):      # 앱이 사진 뒤에 까는 검은 판
                continue
            if kind == _PIC or (sh.is_placeholder and hasattr(sh, "image")):
                sha, im = _image(sh)
                if im is None:
                    skipped["읽지 못한 그림"] += 1
                    continue
                tag = _own_tag(sh.name) or (tags.get(sha) if seen[sha] > 1 else None) or _photo_label(sh, im, classifier)
                tags[sha] = tag
                if seen[sha] > 1 and tag != "face" and not tag.startswith(("io.", "face.", "first.")):
                    skipped["로고 · 장식 그림"] += 1
                else:
                    el = {**box, "t": "photo", "tag": tag, **({"fit": "whole"} if tag.startswith("x.") else {})}
                    els.append(el)
                    if tag == "face":
                        faces.append(el)
            elif kind == _TABLE:
                rows = [[c.text for c in r.cells] for r in sh.table.rows]
                els.append({**box, "t": "table", "rows": rows, "pt": round(14 * k, 1), "color": "ink", "head": "panel"})
                texts.append({"id": box["id"], "text": "\n".join(" | ".join(r) for r in rows), "keep": False})
            elif kind == _LINE:
                try:
                    pt = sh.line.width.pt if sh.line.width else .75
                    els.append({**box, "t": "line", "color": str(sh.line.color.rgb), "lw": pt})
                except (AttributeError, TypeError):
                    els.append({**box, "t": "line", "color": "line", "lw": .75})
            elif getattr(sh, "has_text_frame", False):
                raw = sh.text_frame.text.replace("\v", "\n").strip()
                fill = _rgb(sh.fill) if kind == _SHAPE or not raw else None
                if fill and kind == _SHAPE:
                    els.append({**box, "id": box["id"] + "b", "t": "rect", "fill": fill})
                if raw:
                    text, got = tokenize(raw)
                    text = _who(text, hints)
                    for a, b in got.items():
                        label.setdefault(a, b)
                    f = _font(sh.text_frame)
                    els.append({**box, "t": "text", "text": text[:4000], "color": "ink", "pt": 18, **f,
                                **({"pt": max(1, round(f["pt"] * k, 1))} if "pt" in f else {})})
                    texts.append({"id": box["id"], "text": text[:300], "keep": not risky(text, hints)})
            elif kind is not None:
                skipped["차트 · 동영상"] += 1
        faces.sort(key=lambda e: (round(e["y"]), e["x"]))
        for i, e in enumerate(faces, start=1):
            e["tag"] = f"face.{i}"
        used = Counter()
        for e in els:                                # 같은 방사선 사진이 여럿이면 번호를 붙인다
            if e["t"] == "photo" and e["tag"].startswith("x."):
                used[e["tag"]] += 1
                if used[e["tag"]] > 1:
                    e["tag"] += f" {used[e['tag']]}"
        io_n = sum(e["t"] == "photo" and e["tag"].startswith("io.") for e in els)
        x_n = sum(e["t"] == "photo" and e["tag"].startswith("x.") for e in els)
        dated = any("{date}" in e.get("text", "") for e in els)
        named = any("{name}" in e.get("text", "") for e in els)
        section = ("info" if named and io_n < 3 else "visit" if io_n >= 3 and dated else "io" if io_n
                   else "face" if faces
                   else "xray" if x_n else "info")
        out.append({"no": no, "section": section, "use": "visit" if section == "visit" else "first",
                    "bg": _background(s), "els": els, "texts": texts, "photos": io_n + x_n + len(faces)})
    return {"ratio": ratio or ("4:3" if W / H < 1.55 else "16:9"), "size": None if ratio else [round(W, 3), round(H, 3)],
            "slides": out, "label": label, "skipped": dict(skipped)}
