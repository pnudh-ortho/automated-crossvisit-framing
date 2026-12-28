"""Template Hub — 만들고, 올리고, 환자에게 쓰는 길.

환자 저장은 앱의 실제 길(세션 → 업로드 → 확정)을 그대로 태운다.
"""
import io
import json

import cv2
import deck_import as I
import hub as H
import hub_layouts as L
import main as M
import numpy as np
import ppt_reader as Rd
import pytest
import template as T
from classify import Prediction
from fastapi.testclient import TestClient
from PIL import Image
from pptx import Presentation
from pptx.util import Cm, Pt

client = TestClient(M.app)
FOLDER, PPT = "허브시험_111222777_54321", "허브시험(54321).pptx"
SLOTS = ["SLOT_FRONT", "SLOT_LEFT", "SLOT_RIGHT", "SLOT_UPPER", "SLOT_LOWER"]


def _jpg(seed, w=1200, h=900, gray=False):
    a = np.random.default_rng(seed).integers(0, 255, (9, 12, 1 if gray else 3), np.uint8)
    a = np.repeat(a, 3, axis=2) if gray else a
    return cv2.imencode(".jpg", cv2.resize(a, (w, h)))[1].tobytes()


def _png(size=(400, 200), box=(100, 50, 300, 150)):
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    im.paste((20, 120, 100, 255), box)
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def _doc(picks, ratio="16:9", use=None, **more):
    """항목별 배치 이름으로 문서를 만든다 — 화면의 pick 과 같은 일."""
    slides = []
    for sec in L.layouts(ratio)["sections"]:
        for k in picks.get(sec["key"], "").split():
            lay = next(x for x in sec["layouts"] if x["id"] == k)
            slides += [{"section": sec["key"], "name": lay["name"], "layout": k, "use": (use or {}).get(k, sec["use"]),
                        "els": [dict(e) for e in s["els"]]} for s in lay["slides"]]
    return {"name": "시험", "ratio": ratio, "slides": slides, **more}


def _save(doc):
    r = client.post("/api/templates", json={"doc": doc, "default": True})
    assert r.status_code == 200, r.text
    return r.json()


def _visit(xrays=(), faces=0, seed=10, slots=SLOTS, assign=True, **opened):
    r = client.post("/api/session", json={"folder": FOLDER, **opened}).json()
    sid = r["session_id"]
    files = [("files", (f"i{k}.jpg", io.BytesIO(_jpg(seed + k)), "image/jpeg")) for k in range(len(slots))]
    files += [("files", (f"f{k}.jpg", io.BytesIO(_jpg(seed + 40 + k, 900, 1200)), "image/jpeg")) for k in range(faces)]
    files += [("files", (f"x{k}.jpg", io.BytesIO(_jpg(seed + 80 + k, 1800, 900, True)), "image/jpeg")) for k in range(len(xrays))]
    ids = [p["id"] for p in client.post(f"/api/photos/{sid}", files=files).json()["photos"]]
    for k, pid in enumerate(ids[:len(slots) + faces]):
        client.post("/api/assign", json={"session_id": sid, "photo_id": pid, "at": 99,
                                         "slot": slots[k] if k < len(slots) else "FACE"})
    if faces:
        client.post("/api/face/auto", json={"session_id": sid})
    for cell, pid in zip(xrays, ids[len(slots) + faces:]):
        a = client.post("/api/face/assign", json={"session_id": sid, "cell": cell, "photo_id": pid})
        assert a.status_code == 200, a.text
    c = client.post(f"/api/commit/{sid}?allow_missing=true")
    assert c.status_code == 200, c.text
    return r, c.json(), T.load_presentation(M.ROOT / FOLDER / PPT)


def _texts(slide):
    return [sh.text_frame.text for sh in slide.shapes if sh.has_text_frame and sh.text_frame.text.strip()]


def _cell(tid, tag):
    return next(e["id"] for s in H.doc_of(tid)["slides"] for e in s["els"] if e.get("tag") == tag)


@pytest.fixture
def patient():
    (M.ROOT / FOLDER).mkdir()


@pytest.mark.parametrize("ratio", ["16:9", "4:3"])
def test_모든_기본_장이_PPT_로_만들어지고_다시_읽힌다(ratio, tmp_path):
    n = 0
    for sec in L.layouts(ratio)["sections"]:
        for lay in sec["layouts"]:
            picks = {"visit": "v1", sec["key"]: lay["id"]}
            doc = H._parse(_doc(picks, ratio, theme="navy"))
            H._build(doc, tmp_path / lay["id"], 1)
            n += 1
    assert n == 58


def test_초진과_재진을_이어_저장한다(patient):
    tid = _save(_doc({"info": "i1", "face": "f1", "visit": "v5", "xray": "x1"}, theme="navy",
                     label={"date": "yyyy-mm-dd", "visit": "num"}))["id"]
    pano = _cell(tid, "x.파노라마")
    r, done, prs = _visit([pano], faces=3)
    assert r["template"]["id"] == tid and r["case"]["made"]
    assert len(prs.slides) == 4                                   # 정보 · 얼굴 · 차수 · 방사선
    assert "54321" in _texts(prs.slides[0]) and "허브시험" in _texts(prs.slides[0])
    st = Rd.read_stamp(prs.slides[2])
    assert (st["visit"], st["template"], st["rev"]) == ("A", tid, 1)
    assert any("#1" in t for t in _texts(prs.slides[2]))
    assert any(f.endswith("54321_1 (파노라마).jpg") for f in done["files"])
    names = {sh.name for s in prs.slides for sh in s.shapes}
    assert not any(n.startswith("photo ") or n in SLOTS for n in names), "빈 자리표가 남았다"
    # 같은 파노라마가 방사선 장에도 따라간다
    assert sum(sh.name == "PHOTO_X_파노라마" for s in prs.slides for sh in s.shapes) == 2

    r, done, prs = _visit([pano], seed=200)
    assert (r["mode"], r["visit"]) == ("revisit", "B")
    assert [c["cell"] for c in r["case"]["cells"]] == [pano]      # 재진에는 차수 장의 칸만
    assert len(prs.slides) == 5 and Rd.read_stamp(prs.slides[3])["visit"] == "B"
    assert any("#2" in t for t in _texts(prs.slides[3]))
    a, b = prs.slides[2], prs.slides[3]
    for slot in SLOTS:
        x, y = T.find_shape(a, f"PHOTO_{slot}"), T.find_shape(b, f"PHOTO_{slot}")
        assert (x.left, x.top, x.width, x.height) == (y.left, y.top, y.width, y.height)
    # 양식의 선 · 글 · 로고가 두 벌 들어가지 않는다
    assert len([s for s in a.shapes if not s.name.startswith(("PHOTO", "BACK"))]) == len(
        [s for s in b.shapes if not s.name.startswith(("PHOTO", "BACK"))])


def test_초진_비교_칸에_초진_사진이_들어간다(patient):
    _save(_doc({"visit": "v9"}))
    _r, _d, prs = _visit()
    first = T.find_shape(prs.slides[0], "PHOTO_SLOT_FRONT").image.blob
    assert T.find_shape(prs.slides[0], "PHOTO_FIRST_io.front") is not None     # 오늘이 초진이면 오늘 사진
    _r, _d, prs = _visit(seed=300)
    got = T.find_shape(prs.slides[1], "PHOTO_FIRST_io.front").image.blob
    now = T.find_shape(prs.slides[1], "PHOTO_SLOT_FRONT").image.blob

    def small(b):
        return np.asarray(Image.open(io.BytesIO(b)).convert("L").resize((16, 12)), float)
    assert np.abs(small(got) - small(first)).mean() < 6 < np.abs(small(got) - small(now)).mean()


def test_필요할_때_장은_사진을_넣은_날에만_들어간다(patient):
    tid = _save(_doc({"visit": "v1", "xray": "x1"}, use={"x1": "optional"}))["id"]
    _r, _d, prs = _visit()
    assert len(prs.slides) == 1
    _r, _d, prs = _visit([_cell(tid, "x.파노라마")], seed=90)
    assert len(prs.slides) == 3


def test_같은_사진을_두_칸에_놓을_수_있다(patient):
    doc = _doc({"visit": "v1"})
    doc["slides"][0]["els"].append({"t": "photo", "tag": "io.front", "x": 1, "y": 14, "w": 4, "h": 3, "r": 20, "bw": 2})
    _save(doc)
    _r, _d, prs = _visit()
    pics = [s for s in prs.slides[0].shapes if s.name.startswith("PHOTO_")]
    assert len(pics) == 6
    assert any(p._element.xpath(".//a:prstGeom[@prst='roundRect']") for p in pics)


def test_고치면_새_판이고_기존_환자는_옛_판을_쓴다(patient):
    out = _save(_doc({"visit": "v1"}))
    _visit()
    doc = {**H.doc_of(out["id"]), "id": out["id"], "ratio": "16:9"}
    v2 = _doc({"visit": "v2"})
    again = _save({**doc, "slides": v2["slides"]})
    assert again["id"] == out["id"] and again["rev"] == 2
    r, _d, prs = _visit(seed=50)
    assert r["template"]["rev"] == 1
    assert Rd.read_stamp(prs.slides[1])["rev"] == 1
    # 목록에서 지워도 이 환자는 이어 쓴다
    assert client.delete(f"/api/templates/{out['id']}").status_code == 200
    assert len(client.get("/api/templates").json()["templates"]) == 1
    r, _d, _p = _visit(seed=70)
    assert r["template"]["id"] == out["id"]


def test_로고는_여백을_잘라_저장하고_바꾸면_모든_판에_반영된다(patient):
    r = client.post("/api/brand/light", files={"file": ("l.png", _png(), "image/png")}).json()
    assert r["size"] == [200, 100] and r["small"]
    doc = _doc({"visit": "v1"}, theme="black")
    doc["slides"][0]["els"].append({"t": "logo", "x": 25, "y": 17, "w": 6, "h": 1.5})
    tid = _save(doc)["id"]

    def pics():
        s = Presentation(H.home() / tid / "v1" / "deck.pptx").slides[0]
        return {x.name.split()[0] + (" 바탕" if x.name.endswith("바탕") else ""): x for x in s.shapes if x.name.startswith("logo")}
    before = pics()
    assert "logo 바탕" in before                                   # 어두운 배경인데 밝은 로고뿐이면 흰 바탕
    lg = before["logo"]
    assert abs(lg.width / lg.height - 2) < .02, "비율이 바뀌었다"
    client.post("/api/brand/dark", files={"file": ("d.png", _png(box=(0, 0, 400, 100)), "image/png")})
    after = pics()
    assert "logo 바탕" not in after and after["logo"].image.sha1 != lg.image.sha1
    assert client.post("/api/brand/light", files={"file": ("l.png", b"nope", "image/png")}).status_code == 400


def _their_deck():
    """손으로 만든 PPT — 이름표 · 환자 이름 · 장마다 되풀이되는 로고 · 묶음 · 표."""
    prs = Presentation()
    prs.slide_width, prs.slide_height = Cm(33.867), Cm(19.05)
    for n in range(2):
        s = prs.slides.add_slide(prs.slide_layouts[6])
        s.shapes.add_picture(io.BytesIO(_png()), Cm(28), Cm(.5), Cm(4), Cm(2))
        for k in range(5):
            s.shapes.add_picture(io.BytesIO(_jpg(500 + n * 10 + k)), Cm(.5 + 6.6 * k), Cm(5), Cm(6.4), Cm(4.8))
        for text, x in (("2024-09-26 (3차)", 1), ("환자: 홍길동", 12), ("Wire", 20)):
            b = s.shapes.add_textbox(Cm(x), Cm(1), Cm(7), Cm(1))
            b.text_frame.text = text
            b.text_frame.paragraphs[0].runs[0].font.size = Pt(24)
        s.notes_slide.notes_text_frame.text = "홍길동 진료기록"
    g = prs.slides[1].shapes.add_group_shape()
    g.shapes.add_textbox(Cm(2), Cm(14), Cm(5), Cm(1)).text_frame.text = "메모"
    b = io.BytesIO()
    prs.save(b)
    return b.getvalue()


def test_올린_PPT_에서_칸과_표기만_가져온다():
    tags = iter(["OTHERS"] + ["IO_RIGHT", "IO_FRONT", "IO_LEFT", "IO_UPPER", "IO_LOWER"] * 2)

    class Fake:
        def predict(self, im, filename=None):
            return Prediction(next(tags), 1.0, {})
    # 맨 앞의 하나는 되풀이되는 로고
    got = I.read(_their_deck(), Fake())
    s = got["slides"][1]
    photos = [e for e in s["els"] if e["t"] == "photo"]
    assert [e["tag"] for e in photos] == ["io.right", "io.front", "io.left", "io.upper", "io.lower"]
    assert photos[1]["x"] == pytest.approx(7.1, abs=.01) and s["section"] == "visit"
    assert got["label"] == {"date": "yyyy-mm-dd", "visit": "num"}
    assert got["skipped"]["로고 · 장식 그림"] == 2
    keep = {t["text"]: t["keep"] for t in s["texts"]}
    assert keep["{date} ({visit}차)"] and keep["Wire"] and keep["메모"] and not keep["환자: 홍길동"]
    memo = next(e for e in s["els"] if e.get("text") == "메모")
    assert memo["x"] == pytest.approx(2, abs=.02) and memo["y"] == pytest.approx(14, abs=.02)     # 묶음을 풀어도 제자리


def test_올린_PPT_의_환자_정보는_템플릿에_남지_않는다():
    r = client.post("/api/templates/import", files={"file": ("a.pptx", _their_deck())})
    s = r.json()["slides"][1]
    drop = {t["id"] for t in s["texts"] if not t["keep"]}
    els = [{**e, "text": ""} if e["id"] in drop else e for e in s["els"]]
    for e, t in zip([e for e in els if e["t"] == "photo"], ["io.right", "io.front", "io.left", "io.upper", "io.lower"]):
        e["tag"] = t
    tid = _save({"name": "올린 것", "ratio": "16:9", "slides": [{"use": "visit", "els": els}]})["id"]
    prs = Presentation(H.home() / tid / "v1" / "deck.pptx")
    dump = json.dumps(H.doc_of(tid), ensure_ascii=False) + "".join(sh.text_frame.text for x in prs.slides for sh in x.shapes if sh.has_text_frame)
    assert "홍길동" not in dump
    assert not any(x.has_notes_slide for x in prs.slides)
    assert not any(sh.shape_type == 13 for x in prs.slides for sh in x.shapes), "올린 사진이 남았다"


@pytest.mark.parametrize("change, says", [
    (lambda d: d["slides"].clear(), "slides"),
    (lambda d: [s.update(use="first") for s in d["slides"]], "내원 기록이 없습니다"),
    (lambda d: d["slides"][0].update(els=[]), "구내 사진 칸이 하나는"),
    (lambda d: d["slides"][0]["els"][0].update(tag="io.middle"), "태그 없는 사진 칸"),
    (lambda d: d["slides"][0]["els"][0].update(x=9999), "x"),
    (lambda d: d["slides"][0]["els"][0].update(id="../../x"), "쓸 수 없는 글자"),
    (lambda d: d.update(colors={"bg": "red;}"}), "색을 읽을 수 없습니다"),
    (lambda d: d.update(name=""), "name"),
])
def test_잘못된_문서는_까닭을_말하고_아무것도_남기지_않는다(change, says):
    doc = json.loads(json.dumps(_doc({"visit": "v1"})))
    change(doc)
    r = client.post("/api/templates", json={"doc": doc})
    assert r.status_code == 400 and says in r.json()["detail"], r.text
    assert not list(H.home().glob("t*"))


def test_폴더_밖을_가리키는_이름은_없는_템플릿이다():
    for bad in ("..", "t12345", "pnudh2", "%2e%2e%2f"):
        assert client.get(f"/api/templates/{bad}").status_code == 404


def test_미리보기는_저장하지_않는다():
    r = client.post("/api/templates/preview", json=_doc({"info": "i1", "visit": "v3", "xray": "x1"}))
    assert r.status_code == 200 and len(Presentation(io.BytesIO(r.content)).slides) == 3
    assert not H.home().exists()


@pytest.mark.parametrize("text, want", [
    ("24.09.26 (재진 C)", ("{date} (재진 {visit})", {"date": "yy.mm.dd", "visit": "letter"})),
    ("2024. 9. 26. #12", ("{date} #{visit}", {"date": "yyyy.mm.dd", "visit": "num"})),
    ("2024년 9월 6일", ("{date}", {"date": "yyyy년 m월 d일"})),
    ("Wire 016", ("Wire 016", {})),
])
def test_날짜와_차수를_토큰으로(text, want):
    assert I.tokenize(text) == want


# ── 손으로 만들어 온 환자 PPT ────────────────────────────────────────────────
def _old_deck(size=(33.867, 19.05), rows=((1, 5), (1, 5)), label="2024-0{n}-26 ({n}차)"):
    """차수 두 장. 사진은 가로 한 줄. 앱의 이름표는 하나도 없다."""
    prs = Presentation()
    prs.slide_width, prs.slide_height = Cm(size[0]), Cm(size[1])
    k = size[0] / 33.867
    prs.slides.add_slide(prs.slide_layouts[6]).shapes.add_textbox(Cm(1), Cm(1), Cm(9), Cm(1)).text_frame.text = "표지"
    for n, (x0, y) in enumerate(rows, start=1):
        s = prs.slides.add_slide(prs.slide_layouts[6])
        for i in range(5):
            s.shapes.add_picture(io.BytesIO(_jpg(600 + n * 10 + i)), Cm((x0 + 6.4 * i) * k), Cm(y * k), Cm(6.2 * k), Cm(4.65 * k))
        s.shapes.add_textbox(Cm(1), Cm(1), Cm(9), Cm(1)).text_frame.text = label.format(n=n)
        s.shapes.add_connector(1, Cm(3), Cm(2), Cm(3), Cm(9))
    prs.save(M.ROOT / FOLDER / PPT)


class _Tags:
    def __init__(self, tags):
        self.tags = tags

    def predict(self, im, filename=None):
        self.tags = self.tags[1:] + self.tags[:1]
        return Prediction(self.tags[-1], 1.0, {})


ROW = ["IO_RIGHT", "IO_FRONT", "IO_LEFT", "IO_UPPER", "IO_LOWER"]


def _confirm(monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(M, "classifier", _Tags(ROW))
        g = client.get("/api/deck/guess", params={"folder": FOLDER}).json()
    pick = [s for s in g["slides"] if s.get("visit")]
    body = [{"no": s["no"], "sid": s["sid"], "visit": s["visit"], "date": s["date"],
             "photos": {p["id"]: p["tag"] for p in s["photos"] if p["tag"]}} for s in pick]
    return g, client.post("/api/deck/confirm", json={"folder": FOLDER, "visits": body})


def test_손으로_만든_PPT_는_한_번_확인하고_이어_쓴다(patient, monkeypatch):
    _save(_doc({"visit": "v2"}))
    _old_deck()
    before = (M.ROOT / FOLDER / PPT).read_bytes()
    r = client.post("/api/session", json={"folder": FOLDER})
    assert r.status_code == 409 and r.json()["error"] == "deck_confirm"
    g, ok = _confirm(monkeypatch)
    assert [(s["no"], s["visit"], s["date"]) for s in g["slides"]] == [(2, 1, "24.01.26"), (3, 2, "24.02.26")]
    assert ok.status_code == 200, ok.text
    assert (M.ROOT / FOLDER / PPT).read_bytes() == before, "확인만으로 환자 PPT 가 바뀌면 안 된다"

    r, _d, prs = _visit(seed=700)
    assert (r["mode"], r["visit"], r["prev_visits"]) == ("revisit", "C", ["A", "B"])
    assert [Rd.read_stamp(s) and Rd.read_stamp(s)["visit"] for s in prs.slides] == [None, "A", "B", "C"]
    new, old = prs.slides[3], prs.slides[2]
    for slot in SLOTS:                                   # 배치는 직전 차수를 그대로 따른다
        a, b = T.find_shape(new, f"PHOTO_{slot}"), T.find_shape(old, f"PHOTO_{slot}")
        assert abs(a.left - b.left) < 400 and abs(a.top - b.top) < 400 and abs(a.width - b.width) < 400
    assert any("3차" in t for t in _texts(new))
    # 이제 이름이 남아 다시 묻지 않는다
    (H.home() / "_decks.json").unlink()
    assert client.post("/api/session", json={"folder": FOLDER}).status_code == 200


def test_배치와_크기가_다른_PPT_에는_템플릿_배치로_맞춰_넣는다(patient, monkeypatch):
    _save(_doc({"visit": "v1"}))                         # 2×3 · 16:9
    _old_deck(size=(25.4, 19.05))                        # 가로 한 줄 · 4:3
    client.post("/api/session", json={"folder": FOLDER})
    _confirm(monkeypatch)
    _r, _d, prs = _visit(seed=710)
    W, HH = prs.slide_width, prs.slide_height
    new = prs.slides[3]
    ys = {T.find_shape(new, f"PHOTO_{s}").top for s in SLOTS}
    assert len(ys) == 2, "템플릿의 두 줄 배치가 아니다"
    for sh in new.shapes:
        assert sh.left >= -9 and sh.top >= -9 and sh.left + sh.width <= W + 9 and sh.top + sh.height <= HH + 9, sh.name


def test_기본_양식을_쓰는_곳에는_확인_화면이_없다(patient):
    _old_deck(label="24.0{n}.26 (재진 B)")
    assert client.post("/api/session", json={"folder": FOLDER}).status_code == 200


def test_확인_내용이_겹치면_까닭을_말한다(patient, monkeypatch):
    _save(_doc({"visit": "v2"}))
    _old_deck()
    g, _ok = _confirm(monkeypatch)
    s = g["slides"][0]
    same = {"no": 2, "sid": s["sid"], "visit": 1, "date": "24.01.26", "photos": {}}
    for visits, says in (([same, {**same, "no": 3}], "두 장입니다"), ([], "한 장 이상"), ([{**same, "date": "언젠가"}], "날짜를 읽을 수 없습니다"),
                         ([{**same, "photos": {"2": "io.front", "3": "io.front"}}], "같은 사진이 두 개")):
        r = client.post("/api/deck/confirm", json={"folder": FOLDER, "visits": visits})
        assert r.status_code == 400 and says in r.json()["detail"], r.text


def test_파일_이름의_환자_이름과_번호는_칸이_된다():
    r = client.post("/api/templates/import", files={"file": ("홍길동(40001).pptx", _their_deck())}).json()
    texts = {t["text"]: t["keep"] for t in r["slides"][1]["texts"]}
    assert texts["환자: {name}"] is True


def test_기준영상은_이번_칸의_크기로_맞춘다():
    """직전 차수의 칸이 더 크면 정합 답의 좌표도 커서 사진이 칸 밖으로 밀렸다."""
    from coords import WindowCm
    big = np.zeros((1200, 1600, 3), np.uint8)
    big[600:640, 800:840] = 255                       # 가운데 점
    refs = {"SLOT_FRONT": {"C": big}}
    Rd.refit_references(refs, {"SLOT_FRONT": WindowCm(3, 3, 8, 6)}, 100)
    got = refs["SLOT_FRONT"]["C"]
    assert got.shape == (600, 800, 3)
    ys, xs = np.nonzero(got[..., 0] > 128)
    assert abs(xs.mean() - 410) < 2 and abs(ys.mean() - 310) < 2


# ── 번호 규칙 ─────────────────────────────────────────────────────────────────
@pytest.fixture
def _rules_back():
    yield
    for k in ("ortho_rx", "hospital_rx", "ortho_label"):
        M._ID_RULES.pop(k, None)


def test_차트번호_형식을_병원이_정한다(_rules_back):
    (M.ROOT / "홍길동_2024-0153").mkdir()
    (M.ROOT / "김철수_12345").mkdir()
    assert [p["ortho_id"] for p in client.get("/api/patients").json()["patients"]] == ["12345"]
    r = client.post("/api/id-rules", json={"ortho": {"name": "차트번호", "min": 1, "max": 12, "free": True}}).json()
    assert (r["read"], r["skipped"], r["rules"]["ortho"]["name"]) == (2, 0, "차트번호")
    _save(_doc({"visit": "v1"}))
    s = client.post("/api/session", json={"folder": "홍길동_2024-0153"})
    assert s.status_code == 200 and s.json()["ids"]["ortho_id"] == "2024-0153"
    bad = client.post("/api/session", json={"name": "이영희", "ortho_id": "../1"})
    assert bad.status_code == 400 and "차트번호 형식이 아닙니다" in bad.json()["detail"]
    # 폴더 이름 형식도 새 규칙으로 되읽힌다
    assert client.post("/api/prefs", json={"folder_patterns": ["{ortho_id}_{name}"]}).status_code == 200
    # 비우면 처음 규칙
    assert client.post("/api/id-rules", json={}).json()["rules"]["custom"] is False
    assert client.post("/api/session", json={"name": "이영희", "ortho_id": "77"}).status_code == 400


@pytest.mark.parametrize("rule", [{"name": "", "min": 1, "max": 3}, {"name": "x", "min": 5, "max": 3}, {"name": "x", "min": 0, "max": 99}])
def test_틀린_번호_규칙은_막는다(rule, _rules_back):
    assert client.post("/api/id-rules", json={"ortho": rule}).status_code == 400


def test_숫자로_세는_병원은_파일_이름도_숫자다(patient):
    _save(_doc({"visit": "v1"}, label={"visit": "num"}))
    _r, done, _p = _visit()
    assert all("/54321_1 (" in "/" + f or f.endswith(".pptx") for f in done["files"]), done["files"]
    row = client.get("/api/patient", params={"folder": FOLDER}).json()
    assert row["style"] == {"visit": "num", "made": True} and row["visits"] == ["A"] and row["confirm"] is False


# ── 온라인 Hub ────────────────────────────────────────────────────────────────
@pytest.fixture
def online(monkeypatch):
    """구글 스크립트(hub/Code.gs) 흉내. 목록 · 받기 · 접수."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import parse_qs, urlparse
    box = {"sent": [], "docs": {"abcde1": _doc({"info": "i1", "visit": "v2"}), "broken1": {"name": "깨짐"}}}

    class Srv(BaseHTTPRequestHandler):
        def _out(self, o):
            b = json.dumps(o, ensure_ascii=False).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            if q.get("api") == "list":
                self._out({"ok": True, "items": [{"id": k, "name": d["name"], "by": "<b>가상</b>", "ratio": d.get("ratio"), "pages": 2,
                                                  "cover": (d.get("slides") or [None])[-1]} for k, d in box["docs"].items()]})
            else:
                d = box["docs"].get(q.get("id"))
                self._out({"ok": True, "doc": d} if d else {"ok": False, "error": "없는 템플릿입니다"})

        def do_POST(self):
            box["sent"].append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self._out({"ok": True})

        def log_message(self, *a):
            pass
    s = HTTPServer(("127.0.0.1", 0), Srv)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setenv("CROCS_HUB_URL", f"http://127.0.0.1:{s.server_port}/")
    H._ONLINE.clear()
    yield box
    s.shutdown()
    H._ONLINE.clear()


def test_온라인_목록을_받아_쓰고_내_것을_보낸다(online):
    r = client.get("/api/hub/online").json()
    assert r["on"] and [i["id"] for i in r["items"]] == ["abcde1"], "깨진 것은 빼고 보여 준다"
    doc = client.get("/api/hub/online/abcde1").json()["doc"]
    assert _save(doc)["rev"] == 1
    assert client.get("/api/hub/online/nothing").status_code == 502
    client.post("/api/brand/light", files={"file": ("l.png", _png(), "image/png")})
    mine = _doc({"visit": "v1"})
    mine["slides"][0]["els"].append({"t": "logo", "x": 25, "y": 17, "w": 6, "h": 1.5})
    tid = _save(mine)["id"]
    assert client.post("/api/hub/share", json={"id": tid, "by": "가상치과"}).status_code == 200
    sent = online["sent"][0]
    assert sent["by"] == "가상치과" and sent["doc"].get("id", "") == "" and "png" not in json.dumps(sent).lower()
    assert any(e["t"] == "logo" for e in sent["doc"]["slides"][0]["els"]), "로고 자리는 남아야 받는 쪽 로고가 들어간다"


def test_주소가_없으면_온라인은_꺼져_있다(monkeypatch):
    monkeypatch.delenv("CROCS_HUB_URL", raising=False)
    assert client.get("/api/hub/online").json() == {"on": False, "items": []}
    assert client.get("/api/templates").json()["online"] is False
    monkeypatch.setenv("CROCS_HUB_URL", "file:///etc/passwd")
    assert client.get("/api/hub/online").json()["on"] is False


def test_연결이_안_되면_까닭만_말한다(monkeypatch):
    monkeypatch.setenv("CROCS_HUB_URL", "http://127.0.0.1:9/")
    H._ONLINE.clear()
    r = client.get("/api/hub/online")
    assert r.status_code == 502 and "연결하지 못했습니다" in r.json()["detail"]


def test_선택_번호_형식도_병원이_정한다(_rules_back):
    (M.ROOT / "홍길동_AB12_77").mkdir()
    r = client.post("/api/id-rules", json={"ortho": {"name": "차트번호", "min": 1, "max": 4},
                                           "hospital": {"name": "등록번호", "min": 2, "max": 6, "free": True}}).json()
    assert r["read"] == 1 and r["rules"]["hospital"]["name"] == "등록번호"
    p = client.get("/api/patients").json()["patients"][0]
    assert (p["ortho_id"], p["hospital_id"]) == ("77", "AB12")


def test_비교_칸의_초진_사진을_검수_화면에도_보인다(patient):
    _save(_doc({"visit": "v8"}))
    r, _done, _p = _visit()
    cell = r["case"]["recall"][0]["cell"]
    r2 = client.post("/api/session", json={"folder": FOLDER}).json()
    got = client.get(f"/api/recall/{r2['session_id']}/{cell}")
    assert got.status_code == 200 and got.content[:2] == b"\xff\xd8"
    assert client.get(f"/api/recall/{r2['session_id']}/none").status_code == 404


def test_여러_장에_다시_쓴_환자_사진은_로고로_보지_않는다():
    """초진 사진을 비교하려고 다음 장에 또 넣은 PPT 에서 칸이 사라졌다."""
    prs = Presentation()
    prs.slide_width, prs.slide_height = Cm(33.867), Cm(19.05)
    pic = _jpg(700)
    for _n in range(2):
        s = prs.slides.add_slide(prs.slide_layouts[6])
        s.shapes.add_picture(io.BytesIO(pic), Cm(1), Cm(3), Cm(8), Cm(6))
    b = io.BytesIO()
    prs.save(b)

    class Fake:
        def predict(self, im, filename=None):
            return Prediction("IO_FRONT", 1.0, {})
    got = I.read(b.getvalue(), Fake())
    assert [[e["tag"] for e in s["els"]] for s in got["slides"]] == [["io.front"], ["io.front"]]
    assert not got["skipped"].get("로고 · 장식 그림")


# ── 배치 · 워터마크 ───────────────────────────────────────────────────────────
def test_기본_배치는_얼굴과_구내_사진을_자르지_않는다():
    """'3컷 + 정보' 의 얼굴 칸이 가로로 넓어 정수리와 턱이 잘렸다."""
    for ratio in ("16:9", "4:3"):
        for sec in client.get("/api/hub/layouts", params={"ratio": ratio}).json()["sections"]:
            for lay in sec["layouts"]:
                for e in (e for s in lay["slides"] for e in s["els"] if e["t"] == "photo"):
                    want = .75 if e["tag"].startswith("face.") else 4 / 3 if "io." in e["tag"] else None
                    assert want is None or e["w"] / e["h"] == pytest.approx(want, abs=.03), (ratio, lay["name"], e["tag"])


def _solid_logo(bg=(240, 240, 238), ink=(20, 20, 20)):
    im = Image.new("RGB", (400, 200), bg)
    im.paste(ink, (60, 60, 340, 140))
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def test_워터마크는_맨_뒤에_연하게_들어가고_배경은_투명하다():
    client.post("/api/brand/light", files={"file": ("l.png", _solid_logo(), "image/png")})
    doc = _doc({"visit": "v1"}, theme="navy")
    doc["slides"][0]["els"].insert(0, {"t": "logo", "mark": True, "op": 12, "x": 10, "y": 5, "w": 12, "h": 6})
    tid = _save(doc)["id"]
    slide = Presentation(H.home() / tid / "v1" / "deck.pptx").slides[0]
    pic = slide.shapes[0]
    assert pic.name.startswith("logo ") and 'amt="12000"' in pic._element.xml
    im = Image.open(io.BytesIO(pic.image.blob)).convert("RGBA")
    assert im.getpixel((im.width // 2, im.height // 2))[:3] == (255, 255, 255), "어두운 배경에서는 검은 로고를 흰색으로"
    assert not any("바탕" in s.name for s in slide.shapes)


def test_로고_배경을_지웠다가_되돌린다():
    im = Image.new("RGB", (400, 200), (240, 240, 238))
    im.paste((20, 20, 20), (0, 90, 400, 110))
    im.paste((20, 20, 20), (190, 0, 210, 200))
    b = io.BytesIO()
    im.save(b, "PNG")
    r = client.post("/api/brand/light", files={"file": ("l.png", b.getvalue(), "image/png")}).json()
    assert r["paper"] == ["light"] and r["cut"] == []
    before = client.get("/api/brand/light.png").content
    r = client.post("/api/brand/light/cut").json()
    got = Image.open(io.BytesIO(client.get("/api/brand/light.png").content))
    assert r["paper"] == [] and r["cut"] == ["light"]
    assert got.getpixel((5, 5))[3] == 0 and got.getpixel((200, 100)) == (20, 20, 20, 255)
    assert client.post("/api/brand/light/cut").json()["cut"] == [] and client.get("/api/brand/light.png").content == before
    assert client.post("/api/brand/dark/cut").status_code == 404
