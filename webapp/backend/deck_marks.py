"""손으로 만든 환자 PPT 를 앱이 읽을 수 있게 하는 표시.

병원마다 배치와 표기가 달라 위치나 글만으로는 틀릴 수 있다. 그래서 AI 가 사진을 알아보고
글에서 날짜를 찾아 **추정한 것을 보여 주고, 환자마다 처음 한 번 확인받는다**. 확인한 내용은
`_templates/_decks.json` 에 두었다가 다음 확정 때 PPT 안에 새긴다(차수는 슬라이드 이름,
사진은 도형 이름). 그 뒤로는 앱이 만든 PPT 와 똑같이 읽힌다. 원본은 확정 전까지 그대로다.
"""

from __future__ import annotations

import base64
import io
import json

from PIL import Image

import deck_import as I
import deck_template as DT
import naming as N
import ppt_reader as Rd
import ppt_writer as W
from coords import emu_to_cm


def letter_of(n: int) -> str:
    """몇 번째 내원 → 차수 글자. visit_number 의 역."""
    z, r = divmod(max(1, n) - 1, 26)
    return "Z" * z + chr(65 + r)


def is_ours(prs, info_box: str) -> bool:
    """앱이 만들었거나 이미 표시한 PPT 인가."""
    for slide in prs.slides:
        if Rd.read_stamp(slide):
            return True
        for sh in slide.shapes:
            if sh.name in (info_box, "NOTE_DATE") or sh.name.startswith(W.PHOTO_NAME_PREFIX + "SLOT"):
                return True
    return False


def _pics(slide):
    for sh, x, y, w, h in I._walk(slide.shapes):
        if sh.shape_type == I._PIC or (sh.is_placeholder and hasattr(sh, "image")):
            yield sh, x, y, w, h


def guess(prs, classifier, date_pattern: str) -> dict:
    """장마다 사진이 무엇이고 몇 번째 내원인지 추정한다."""
    W0, H0 = emu_to_cm(prs.slide_width), emu_to_cm(prs.slide_height)
    out = []
    for no, slide in enumerate(prs.slides, start=1):
        photos = []
        for sh, x, y, w, h in _pics(slide):
            _sha, im = I._image(sh)
            if im is None:
                continue
            tag = I._photo_label(sh, im, classifier)
            im.thumbnail((260, 260))
            b = io.BytesIO()
            im.save(b, "JPEG", quality=72)
            photos.append({"id": sh.shape_id, "x": x / W0, "y": y / H0, "w": w / W0, "h": h / H0,
                           "tag": tag if tag.startswith("io.") else "",
                           "src": "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()})
        if not photos:
            continue
        # 한 장에 같은 사진이 둘이면 큰 쪽만 — 나머지는 사람이 정한다
        best: dict[str, dict] = {}
        for p in sorted(photos, key=lambda p: -p["w"] * p["h"]):
            if p["tag"] in best:
                p["tag"] = ""
            elif p["tag"]:
                best[p["tag"]] = p
        text = "\n".join(sh.text_frame.text for sh, *_ in I._walk(slide.shapes) if getattr(sh, "has_text_frame", False))
        out.append({"no": no, "sid": slide.slide_id, "photos": photos, "text": text[:200],
                    "date": I.find_date(text, date_pattern), "n": I.find_visit(text), "io": len(best)})
    dated = [s for s in out if s["io"] and s["date"]]
    visits = dated or [s for s in out if s["io"] >= 3]
    # 적힌 차수를 믿되, 하나라도 빠지거나 겹치면 날짜순(없으면 장 순서)으로 다시 센다
    nums = [DT.visit_number(s["n"]) if isinstance(s["n"], str) else s["n"] for s in visits]
    if None in nums or len(set(nums)) != len(nums):
        order = sorted(visits, key=lambda s: (s["date"] or "", s["no"])) if all(s["date"] for s in visits) else visits
        nums = {s["no"]: i for i, s in enumerate(order, start=1)}
        nums = [nums[s["no"]] for s in visits]
    for s, n in zip(visits, nums):
        s["visit"] = n
    return {"ratio": W0 / H0, "slides": out}


def apply(prs, marks: dict | None) -> None:
    """확인받은 내용을 (메모리의) PPT 에 새긴다."""
    if not marks:
        return
    by_id = {s.slide_id: s for s in prs.slides}
    for v in marks.get("visits", []):
        slide = by_id.get(v["sid"])
        if slide is None or Rd.read_stamp(slide):
            continue
        Rd.write_stamp(slide, v["visit"], v.get("date") or "", marks.get("template", "hand"), int(marks.get("rev", 1)))
        for sh, *_ in _pics(slide):
            slot = v["photos"].get(str(sh.shape_id))
            if slot:
                sh.name = W.photo_shape_name(slot)


def clean(raw: dict, slot_of: dict[str, str]) -> dict:
    """화면이 보낸 확인 결과를 검사해 저장할 모양으로."""
    visits, used = [], set()
    for v in raw.get("visits") or []:
        n = int(v["visit"])
        if not 1 <= n <= 700:
            raise ValueError("차수는 1 이상이어야 합니다")
        if n in used:
            raise ValueError(f"{n}번째 내원이 두 장입니다")
        used.add(n)
        photos = {str(int(k)): slot_of[t] for k, t in (v.get("photos") or {}).items() if t in slot_of}
        if len(set(photos.values())) != len(photos):
            raise ValueError(f"{int(v['no'])}번 장에 같은 사진이 두 개 있습니다")
        date = Rd._norm_date(v.get("date") or "")
        if v.get("date") and not date:
            raise ValueError(f"날짜를 읽을 수 없습니다: {v['date']}")
        letter = letter_of(n)
        N.letter_to_num(letter)
        visits.append({"sid": int(v["sid"]), "visit": letter, "date": date, "photos": photos})
    return {"visits": visits}


def load(path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}
