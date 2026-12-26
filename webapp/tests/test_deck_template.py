"""우리 병원 것이 아닌 양식 — 태그만 바꿔 다른 모양의 PPT 가 나오는가.

십자 모양 · 25.4×19.05 · 16장짜리 앞부분은 우리 양식의 사정이다. 여기서는 16:9 에
사진을 한 줄 또는 2×3 으로 놓은 가상 양식을 만들어 **앱의 저장 길 그대로** 태운다.
"""
import io
import json

import case_deck as CD
import cv2
import deck_template as DT
import main as M
import numpy as np
import pytest
import template as T
from fastapi.testclient import TestClient
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.oxml.ns import qn
from pptx.util import Cm, Pt

client = TestClient(M.app)
FOLDER, PPT = "양식시험_111222777_54321", "양식시험(54321).pptx"
IO = ["io.front", "io.right", "io.left", "io.upper", "io.lower"]
SLOT = {"io.front": "SLOT_FRONT", "io.right": "SLOT_LEFT", "io.left": "SLOT_RIGHT",
        "io.upper": "SLOT_UPPER", "io.lower": "SLOT_LOWER"}
ROW = {t: (0.6 + 6.6 * i, 6.0, 6.2, 4.65) for i, t in enumerate(IO)}
GRID = {t: (1 + 10.6 * (i % 3), 2.5 + 8.2 * (i // 3), 10.0, 7.5) for i, t in enumerate(IO)}


def _jpg(seed: int, w=1200, h=900) -> bytes:
    a = np.random.default_rng(seed).integers(0, 255, (9, 12, 3), np.uint8)
    return cv2.imencode(".jpg", cv2.resize(a, (w, h)))[1].tobytes()


def _box(slide, name, x, y, w, h, text=None):
    if text is None:
        sh = slide.shapes.add_shape(1, Cm(x), Cm(y), Cm(w), Cm(h))
    else:
        sh = slide.shapes.add_textbox(Cm(x), Cm(y), Cm(w), Cm(h))
        sh.text_frame.text = text
        sh.text_frame.paragraphs[0].runs[0].font.size = Pt(20)
        sh.text_frame.paragraphs[0].runs[0].font.color.rgb = RGBColor(0x11, 0x22, 0x33)
    sh.name = name


def _make(folder, layout, change=None):
    """1 다른 환자 기록(제외) · 2 환자정보 · 3 차수(로고 · 배경) · 4 파노라마(필요할 때) · 5 얼굴"""
    prs = Presentation()
    prs.slide_width, prs.slide_height = Cm(33.867), Cm(19.05)
    s = [prs.slides.add_slide(prs.slide_layouts[6]) for _ in range(5)]
    _box(s[0], "기록", 1, 1, 9, 2, "다른환자 진료기록")
    _box(s[1], "표지", 2, 2, 20, 3, "차트번호: ")
    s[2].background.fill.solid()
    s[2].background.fill.fore_color.rgb = RGBColor(0xF0, 0xF4, 0xFF)
    s[2].shapes.add_picture(io.BytesIO(_jpg(1, 300, 100)), Cm(28), Cm(.4), Cm(4.5), Cm(1.5)).name = "로고"
    for t, b in layout.items():
        _box(s[2], f"칸 {t}", *b)
    _box(s[2], "날짜칸", 1.5, 0.8, 8, 1.2, "날짜")
    _box(s[3], "파노", 2, 2, 28, 14)
    for i in range(2):
        _box(s[4], f"얼굴{i + 1}", 2 + 14 * i, 2, 11.25, 15)
    prs.save(folder / "우리치과.pptx")
    spec = {"format": 1, "id": "t", "name": "가상 치과", "base": "우리치과.pptx", "slides": [
        {"slide": 2, "use": "first", "cells": [
            {"id": "chart", "tag": "line", "prefix": "차트번호:", "text": " {ortho_id}"}]},
        {"slide": 3, "use": "visit", "cells": [
            *({"id": t, "tag": t, "shape": f"칸 {t}"} for t in layout),
            {"id": "NOTE_DATE", "tag": "note", "shape": "날짜칸"}]},
        {"slide": 4, "use": "optional", "cells": [{"id": "pano", "tag": "x.파노라마", "shape": "파노"}]},
        {"slide": 5, "use": "first", "label": "얼굴", "cells": [
            {"id": f"f{i}", "tag": f"face.{i}", "shape": f"얼굴{i}"} for i in (1, 2)]}]}
    if change:
        change(spec)
    p = folder / "t.template.json"
    p.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    return DT.DeckTemplate(p, M.cfg.slot_by_class, M.cfg.ppt.info_box_name)


def _visit(faces=0, seed=10):
    sid = client.post("/api/session", json={"folder": FOLDER}).json()["session_id"]
    files = [("files", (f"i{k}.jpg", io.BytesIO(_jpg(seed + k)), "image/jpeg")) for k in range(5)]
    files += [("files", (f"f{k}.jpg", io.BytesIO(_jpg(seed + 50 + k, 900, 1200)), "image/jpeg"))
              for k in range(faces)]
    ids = [p["id"] for p in client.post(f"/api/photos/{sid}", files=files).json()["photos"]]
    client.post(f"/api/classify/{sid}")
    for k, pid in enumerate(ids):
        client.post("/api/assign", json={"session_id": sid, "photo_id": pid, "at": 99,
                                         "slot": SLOT[IO[k]] if k < 5 else "FACE"})
    if faces:
        client.post("/api/face/auto", json={"session_id": sid})
    r = client.post(f"/api/commit/{sid}?allow_missing=true")
    assert r.status_code == 200, r.text
    return r.json()


def _at(slide, name):
    sh = T.find_shape(slide, name)
    assert sh is not None, (name, [x.name for x in slide.shapes])
    return tuple(round(v / 360000, 2) for v in (sh.left, sh.top, sh.width, sh.height))


def _all_text(prs):
    return "\n".join(sh.text_frame.text for s in prs.slides for sh in s.shapes if sh.has_text_frame)


@pytest.mark.parametrize("layout", [ROW, GRID], ids=["한 줄", "2x3"])
def test_십자가_아닌_양식으로_초진과_재진을_저장한다(tmp_path, monkeypatch, layout):
    monkeypatch.setattr(M, "TPL", _make(tmp_path, layout))
    d = M.ROOT / FOLDER
    d.mkdir()

    _visit(faces=2)
    prs = T.load_presentation(d / PPT)
    assert len(prs.slides) == 3                                  # 환자정보 · 차수 · 얼굴
    info, cross, face = prs.slides
    assert "차트번호: 54321" in info.shapes[0].text_frame.text
    for t, b in layout.items():                                  # 사진이 태그한 자리에 들어갔다
        assert _at(cross, f"PHOTO_{SLOT[t]}") == pytest.approx(b, abs=0.011), t
    assert _at(face, "PHOTO_FACE_f1")[:2] == (2, 2) and _at(face, "PHOTO_FACE_f2")[:2] == (16, 2)
    assert "다른환자" not in _all_text(prs), "제외한 장의 글이 남았다"

    r = _visit(seed=30)
    assert r["visit"] == "B"
    prs = T.load_presentation(d / PPT)
    assert len(prs.slides) == 4                                  # 차수 장만 하나 더
    first, second = prs.slides[1], prs.slides[2]                 # 직전 차수 바로 뒤
    assert "초진 A" in _all_text(prs) and "재진 B" in _all_text(prs)
    for t, b in layout.items():
        assert _at(second, f"PHOTO_{SLOT[t]}") == pytest.approx(b, abs=0.011), t
    # 로고 · 배경 · 날짜 칸의 자리와 글꼴까지 앞 차수와 같다
    logo = T.find_shape(second, "로고")
    assert logo.image.sha1 == T.find_shape(first, "로고").image.sha1
    assert second._element.cSld.find(qn("p:bg")) is not None
    assert _at(second, CD.NOTE_DATE) == _at(first, CD.NOTE_DATE) == (1.5, 0.8, 8.0, 1.2)
    run = T.find_shape(second, CD.NOTE_DATE).text_frame.paragraphs[0].runs[0]
    assert run.font.size.pt == 20 and str(run.font.color.rgb) == "112233"
    # 앱이 다시 읽을 때도 두 차수의 다섯 장을 모두 찾는다
    seen = M.Rd.read_all_visits(prs, M.cfg, 20, M.TPL.slot_windows)
    assert [(v.visit, len(v.slots)) for v in seen] == [("A", 5), ("B", 5)]


def test_없는_구내_칸의_사진은_파일로만_남는다(tmp_path, monkeypatch):
    part = {t: ROW[t] for t in IO[:3]}
    monkeypatch.setattr(M, "TPL", _make(tmp_path, part))
    d = M.ROOT / FOLDER
    d.mkdir()
    r = _visit()
    assert len([f for f in r["files"] if f.endswith(".jpg")]) == 5
    cross = T.load_presentation(d / PPT).slides[1]
    assert sum(sh.name.startswith("PHOTO_") for sh in cross.shapes) == 3


def test_필요할_때_장은_고를_때만_들어간다(tmp_path):
    t = _make(tmp_path, ROW)
    prs, got = t.build_first(tmp_path / "a.pptx")
    assert len(prs.slides) == 3 and sorted(got) == [1, 2, 3]
    pano = t.anchors["pano"].slide
    prs, got = t.build_first(tmp_path / "b.pptx", optional={pano})
    assert len(prs.slides) == 4 and T.find_shape(got[pano], "파노") is not None
    assert T.find_shape(prs.slides[2], "파노") is not None, "적힌 순서대로 놓인다"
    assert t.main_no == 2 and got[2].slide_id == prs.slides[1].slide_id   # 번호가 밀리지 않는다


def test_버린_장은_구역_목록에서도_빠진다(tmp_path):
    prs = Presentation()
    for _ in range(3):
        prs.slides.add_slide(prs.slide_layouts[6])
    ids = [x.get("id") for x in prs.slides._sldIdLst]
    from lxml import etree
    p14 = "http://schemas.microsoft.com/office/powerpoint/2010/main"
    prs.element.append(etree.fromstring(
        f'<p:extLst xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        f'<p:ext uri="x"><p14:sectionLst xmlns:p14="{p14}"><p14:section><p14:sldIdLst>'
        + "".join(f'<p14:sldId id="{i}"/>' for i in ids)
        + "</p14:sldIdLst></p14:section></p14:sectionLst></p:ext></p:extLst>"))
    CD.drop_slides(prs, keep={2})
    assert [x.get("id") for x in prs.element.iter(f"{{{p14}}}sldId")] == [ids[1]]




@pytest.mark.parametrize("change, says", [
    (lambda s: s["slides"].pop(1), "'매번 추가' 장이"),
    (lambda s: s["slides"][1]["cells"][0].update(tag="io.middle"), "모르는 태그"),
    (lambda s: s["slides"][1]["cells"][0].update(shape="없는 도형"), "없는 도형"),
    (lambda s: s["slides"][1]["cells"][0].update(tag="io.left"), "같은 구내 사진 칸"),
    (lambda s: s["slides"][1]["cells"][0].update(id="chart"), "겹칩니다"),
    (lambda s: s["slides"][1]["cells"][0].update(id="../x"), "쓸 수 없는 글자"),
    (lambda s: s["slides"][0].update(slide=9), "9번 장이 없습니다"),
    (lambda s: s["slides"][0].update(slide=3), "두 번"),
    (lambda s: s.update(base="../우리치과.pptx"), "같은 폴더"),
    (lambda s: s.update(format=2), "읽을 수 없는 양식"),
    (lambda s: s["slides"][1].update(use="often"), "읽을 수 없습니다"),
])
def test_잘못된_양식은_올릴_때_까닭을_말한다(tmp_path, change, says):
    with pytest.raises(DT.TemplateError, match=says):
        _make(tmp_path, ROW, change)


def test_앞부분_PPT_가_없으면_차수_장만으로_산다(tmp_path):
    """우리 양식에서 case_template.pptx 가 빠진 설치본 — 예전처럼 한 장짜리 PPT 를 만든다."""
    import shutil
    src = M.cfg.resolve(M.cfg.paths.deck_template)
    for f in (src.name, "intraoral_template.pptx"):
        shutil.copy(src.parent / f, tmp_path / f)
    t = DT.DeckTemplate(tmp_path / src.name, M.cfg.slot_by_class, M.cfg.ppt.info_box_name)
    prs, got = t.build_first(tmp_path / "a.pptx")
    assert len(prs.slides) == 1 and not t.anchors
    assert T.find_shape(got[t.main_no], M.cfg.ppt.info_box_name) is not None
