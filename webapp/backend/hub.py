"""PPT Template Hub — 템플릿 저장소와 그 API.

템플릿은 **저장 위치 안의 `_templates`** 에 산다. 공유 폴더를 쓰는 병원은 한 번 만들면
모든 컴퓨터에 바로 적용되고, 환자 자료와 함께 백업된다.

    _templates/<id>/v3/        doc.json · deck.pptx · deck.template.json
    _templates/_brand/         light.png · dark.png
    _templates/_settings.json  기본 템플릿 · 지운 템플릿 · Hub 주소

고칠 때마다 새 판(v4 …)을 만들고 옛 판은 남긴다. 환자는 처음 쓴 판을 끝까지 쓴다.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.request
import uuid
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Body, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
import numpy as np
from PIL import Image, ImageChops
from pydantic import BaseModel, ValidationError

import deck_build as B
import deck_import as I
import deck_marks as D
import deck_template as DT
import hub_layouts as L
import main as M

router = APIRouter()
_LOCK = threading.RLock()
_CACHE: dict[tuple, DT.DeckTemplate] = {}
BUILTIN = "pnudh"
SAMPLES = M.FRONTEND_DIR / "hub"


# ── 저장소 ────────────────────────────────────────────────────────────────────
def home() -> Path:
    return M.ROOT / "_templates"


def _settings() -> dict:
    try:
        d = json.loads((home() / "_settings.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_settings(**change) -> dict:
    with _LOCK:
        d = {**_settings(), **change}
        _write(home() / "_settings.json", json.dumps(d, ensure_ascii=False, indent=1).encode())
        return d


def _write(p: Path, data: bytes) -> None:
    """다 쓴 뒤에 이름을 바꾼다 — 공유 폴더에서 다른 컴퓨터가 반쯤 쓴 파일을 읽지 않게."""
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{uuid.uuid4().hex[:6]}")
    tmp.write_bytes(data)
    os.replace(tmp, p)


def _dir(tid: str) -> Path:
    if not re.fullmatch(r"t[0-9a-f]{8}", tid or ""):
        raise HTTPException(404, "템플릿이 없습니다")
    return home() / tid


def revs(tid: str) -> list[int]:
    try:
        return sorted(int(p.name[1:]) for p in _dir(tid).iterdir()
                      if re.fullmatch(r"v\d+", p.name) and (p / "deck.template.json").exists())
    except OSError:
        return []


def doc_of(tid: str, rev: int | None = None) -> dict:
    n = rev or (revs(tid) or [0])[-1]
    try:
        return json.loads((_dir(tid) / f"v{n}" / "doc.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(404, "템플릿이 없습니다") from None


def logos() -> dict[str, Path]:
    return {k: p for k in ("light", "dark") if (p := home() / "_brand" / f"{k}.png").exists()}


def _paper(im: Image.Image) -> tuple[int, int, int] | None:
    """투명하지 않은 로고의 배경색. 가장자리가 고르게 밝을 때만 배경으로 본다."""
    a = np.asarray(im.convert("RGBA")).astype(int)
    edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    bg = np.median(edge[:, :3], axis=0)
    ok = edge[:, 3].min() > 250 and bg.min() > 200 and (np.abs(edge[:, :3] - bg).max(axis=1) < 16).mean() > .6
    return tuple(int(v) for v in bg) if ok else None


def _cut(im: Image.Image) -> Image.Image:
    """밝은 배경을 투명하게. 배경에서 먼 만큼 진하게 하고 섞인 배경색을 덜어 낸다 — 테두리가 남지 않는다."""
    bg = _paper(im)
    a = np.asarray(im.convert("RGBA")).astype(float)
    if bg is None:
        return Image.fromarray(a.astype("uint8"))
    far = np.abs(a[..., :3] - bg).max(axis=2)
    alpha = np.clip((far - 14) / 70, 0, 1)
    k = np.maximum(alpha, 1e-3)[..., None]
    rgb = np.clip((a[..., :3] - (1 - k) * bg) / k, 0, 255)
    return Image.fromarray(np.dstack([rgb, alpha * 255]).round().astype("uint8"))


@lru_cache(maxsize=8)
def _has_paper(p: Path, _at: int) -> bool:
    with Image.open(p) as im:
        return _paper(im) is not None


def art_logos() -> dict[str, Path]:
    """로고와 워터마크 그림. 워터마크는 배경을 빼고, 바탕과 밝기가 비슷하면 흰색 · 검정 한 색으로 만든다."""
    have = logos()
    out = dict(have)
    for k, other in (("light", "dark"), ("dark", "light")) if have else ():
        src = have.get(k) or have[other]
        dst = home() / "_brand" / f"mark_{k}_{src.stem}_{src.stat().st_mtime_ns}.png"
        if not dst.exists():
            with Image.open(src) as im:
                a = np.asarray(_cut(im)).copy()
            w = a[..., 3].astype(float)
            lum = float((a[..., :3] @ (.299, .587, .114) * w).sum() / max(w.sum(), 1))
            if k == "dark" and lum < 120:
                a[..., :3] = 255
            elif k == "light" and lum > 190:
                a[..., :3] = (27, 31, 36)
            buf = io.BytesIO()
            Image.fromarray(a).save(buf, "PNG", optimize=True)
            for old in (home() / "_brand").glob(f"mark_{k}_*.png"):
                old.unlink(missing_ok=True)
            _write(dst, buf.getvalue())
        out[f"mark_{k}"] = dst
    return out


def load(tid: str | None, rev: int | None = None) -> DT.DeckTemplate:
    """템플릿 하나. 못 읽으면 우리 기본 양식 — 환자 작업을 막지 않는다."""
    if not tid or tid == BUILTIN:
        return M.TPL
    try:
        n = rev or revs(tid)[-1]
        p = _dir(tid) / f"v{n}" / "deck.template.json"
        key = (str(p), p.stat().st_mtime_ns)
        if key not in _CACHE:
            if len(_CACHE) > 32:
                _CACHE.clear()
            _CACHE[key] = DT.DeckTemplate(p, M.cfg.slot_by_class, M.cfg.ppt.info_box_name)
        return _CACHE[key]
    except (OSError, IndexError, HTTPException, DT.TemplateError) as e:
        M.S.append_audit(M.LOG_FILE, {"event": "template_unreadable", "template": f"{tid}@{rev}", "error": str(e)[:200]})
        return M.TPL


def default_id() -> str:
    tid = _settings().get("default") or BUILTIN
    return tid if tid == BUILTIN or (re.fullmatch(r"t[0-9a-f]{8}", tid) and revs(tid)) else BUILTIN


def listing() -> list[dict]:
    gone = set(_settings().get("deleted") or [])
    dflt = default_id()
    out = [{"id": BUILTIN, "name": M.TPL.name, "rev": 1, "ratio": "4:3", "builtin": True,
            "pages": len(M.TPL.slides), "default": dflt == BUILTIN, "style": style_of(M.TPL)}]
    try:
        ids = [p.name for p in home().iterdir() if p.is_dir() and re.fullmatch(r"t[0-9a-f]{8}", p.name)]
    except OSError:
        ids = []
    rows = []
    for tid in ids:
        rv = revs(tid)
        if not rv or tid in gone:
            continue
        try:
            d = doc_of(tid)
        except HTTPException:
            continue
        rows.append({"id": tid, "name": d["name"], "rev": rv[-1], "ratio": d.get("ratio", "16:9"), "builtin": False,
                     "pages": len(d["slides"]), "default": tid == dflt, "theme": d.get("theme"), "style": {"visit": d.get("label", {}).get("visit", "num"), "made": True},
                     "at": (_dir(tid) / f"v{rv[-1]}" / "doc.json").stat().st_mtime})
    return out + sorted(rows, key=lambda r: -r["at"])


def _parse(raw: dict) -> B.Doc:
    try:
        return B.Doc(**raw)
    except ValidationError as e:
        first = e.errors()[0]
        raise HTTPException(400, f"{first['msg'].removeprefix('Value error, ')} ({'.'.join(map(str, first['loc']))})") from e


def _build(doc: B.Doc, out: Path, rev: int) -> None:
    try:
        DT.DeckTemplate(B.build(doc, out, art_logos(), rev), M.cfg.slot_by_class, M.cfg.ppt.info_box_name)
    except DT.TemplateError as e:
        raise HTTPException(400, str(e)) from e


# ── 번호 규칙 ─────────────────────────────────────────────────────────────────
class IdRule(BaseModel):
    name: str = ""
    min: int = 1
    max: int = 20
    free: bool = False          # 영문과 '-' 도 받는다


def _rule(r: IdRule) -> dict:
    """규칙 → 식과 견본. 폴더 · 파일 이름에 들어가므로 영문 · 숫자 · '-' 밖은 받지 않는다."""
    if r.free:
        n = max(r.min, min(r.max, 5))
        rx, sample = rf"[A-Za-z0-9][A-Za-z0-9-]{{{r.min - 1},{r.max - 1}}}", ("A" + "1" * (n - 1))[:n]
    else:
        rx, sample = rf"\d{{{r.min},{r.max}}}[A-Z]?", "2" * r.min
    return {**r.model_dump(), "rx": rx, "sample": sample}


def id_rules() -> dict:
    o, h = M.cfg.identifiers.ortho_id.digits, M.cfg.identifiers.hospital_id.digits
    saved = _settings().get("ids")
    base = {"ortho": IdRule(name="교정번호", min=o, max=o), "hospital": IdRule(name="병원번호", min=h, max=h)}
    if isinstance(saved, dict):
        try:
            base = {k: IdRule(**saved[k]) if isinstance(saved.get(k), dict) else v for k, v in base.items()}
        except ValidationError:
            saved = None
    return {"custom": isinstance(saved, dict), **{k: _rule(v) for k, v in base.items()}}


class IdRulesReq(BaseModel):
    ortho: IdRule | None = None
    hospital: IdRule | None = None


@router.post("/api/id-rules")
def id_rules_set(req: IdRulesReq):
    """번호 규칙. 둘 다 비우면 처음 규칙으로 돌아간다. 읽히는 환자 폴더 수를 함께 돌려준다."""
    new = {}
    for k in ("ortho", "hospital"):
        r = getattr(req, k)
        if r is None:
            continue
        r.name = re.sub(r"[\x00-\x1f<>]", "", r.name).strip()[:20]
        if not r.name:
            raise HTTPException(400, "번호 이름을 적으세요")
        if not 1 <= r.min <= r.max <= 20:
            raise HTTPException(400, "자릿수는 1~20 입니다")
        new[k] = r.model_dump()
    with _LOCK:
        d = _settings()
        d.pop("ids", None)
        if new:
            d["ids"] = new
        _write(home() / "_settings.json", json.dumps(d, ensure_ascii=False, indent=1).encode())
    M._load_id_rules()
    got = M.patients()
    return {"rules": id_rules(), "read": len(got["patients"]), "skipped": len(got["skipped"])}


# ── 화면 ──────────────────────────────────────────────────────────────────────
@router.get("/hub")
def page():
    html = (M.FRONTEND_DIR / "hub.html").read_text(encoding="utf-8")
    v = M._app_version()
    for f in ("hub.css", "hub.js", "hub-edit.js", "slide.js"):
        html = html.replace(f'/static/{f}"', f'/static/{f}?v={v}"')
    return HTMLResponse(html, headers=M.NO_CACHE)


@router.get("/api/hub/layouts")
def hub_layouts(ratio: str = "16:9"):
    if ratio not in L.SLIDE_CM:
        raise HTTPException(400, "16:9 또는 4:3")
    return {**L.layouts(ratio), "themes": L.THEMES}


@router.get("/api/templates")
def templates_list():
    return {"templates": listing(), "default": default_id(), "online": bool(hub_url()), "logos": sorted(art := art_logos()),
            "logo_at": {k: int(p.stat().st_mtime) for k, p in art.items()},
            "paper": [k for k, p in logos().items() if _has_paper(p, p.stat().st_mtime_ns)],
            "cut": [k for k in logos() if (home() / "_brand" / f"{k}.orig.png").exists()]}


@router.get("/api/templates/{tid}")
def template_get(tid: str, rev: int | None = None):
    return {"id": tid, "rev": rev or (revs(tid) or [0])[-1], "doc": doc_of(tid, rev)}


class SaveReq(BaseModel):
    doc: dict
    default: bool | None = None


@router.post("/api/templates")
def template_save(req: SaveReq):
    """저장 = 새 판. 없던 id 면 새 템플릿이다."""
    doc = _parse(req.doc)
    with _LOCK:
        if doc.id and doc.id != BUILTIN and revs(doc.id):
            tid = doc.id
        else:
            tid = "t" + uuid.uuid4().hex[:8]
        doc.id = tid
        rev = (revs(tid) or [0])[-1] + 1
        final = home() / tid / f"v{rev}"
        final.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=".new", dir=final.parent))
        try:
            _build(doc, tmp, rev)
            (tmp / "doc.json").write_text(doc.model_dump_json(indent=1, exclude_defaults=True), encoding="utf-8")
            os.replace(tmp, final)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            if not revs(tid):
                shutil.rmtree(final.parent, ignore_errors=True)
            raise
        first = len(listing()) == 2
        if req.default or (req.default is None and first and default_id() == BUILTIN):
            _save_settings(default=tid)
    M.S.append_audit(M.LOG_FILE, {"event": "template_save", "template": f"{tid}@{rev}", "name": doc.name})
    return {"id": tid, "rev": rev, "templates": listing()}


@router.post("/api/templates/{tid}/default")
def template_default(tid: str):
    if tid != BUILTIN and not revs(tid):
        raise HTTPException(404, "템플릿이 없습니다")
    _save_settings(default=tid)
    return {"templates": listing()}


@router.delete("/api/templates/{tid}")
def template_delete(tid: str):
    """목록에서만 뺀다 — 이 템플릿으로 만든 환자가 이어 쓸 수 있어야 한다."""
    if tid == BUILTIN or not revs(tid):
        raise HTTPException(404, "지울 수 없는 템플릿입니다")
    d = _settings()
    _save_settings(deleted=sorted({*(d.get("deleted") or []), tid}),
                   **({"default": BUILTIN} if d.get("default") == tid else {}))
    return {"templates": listing()}


# ── 로고 ──────────────────────────────────────────────────────────────────────
def _trim(im: Image.Image) -> Image.Image:
    """둘레의 빈 여백을 잘라 낸다. 투명이면 투명한 곳, 아니면 네 귀퉁이와 같은 색."""
    im = im.convert("RGBA")
    if im.getchannel("A").getextrema()[0] < 250:
        box = im.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    else:
        rgb = im.convert("RGB")
        edge = Image.new("RGB", rgb.size, rgb.getpixel((0, 0)))
        box = ImageChops.difference(rgb, edge).convert("L").point(lambda v: 255 if v > 12 else 0).getbbox()
    return im.crop(box) if box else im


def _rebuild_all() -> None:
    """로고가 바뀌면 모든 판의 PPT 를 다시 만든다. 환자 PPT 는 건드리지 않는다."""
    for p in home().glob("t*/v*/doc.json"):
        try:
            d = B.Doc(**json.loads(p.read_text(encoding="utf-8")))
            tmp = Path(tempfile.mkdtemp(prefix=".re", dir=p.parent.parent))
            B.build(d, tmp, art_logos(), int(p.parent.name[1:]))
            for f in ("deck.pptx", "deck.template.json"):
                os.replace(tmp / f, p.parent / f)
            shutil.rmtree(tmp, ignore_errors=True)
        except (OSError, ValueError, DT.TemplateError) as e:
            M.S.append_audit(M.LOG_FILE, {"event": "template_rebuild_failed", "path": str(p), "error": str(e)[:200]})


@router.post("/api/brand/{kind}")
async def brand_set(kind: str, file: UploadFile = File(...)):
    if kind not in ("light", "dark"):
        raise HTTPException(404, "light 또는 dark")
    data = await file.read(20 * 2 ** 20 + 1)
    if len(data) > 20 * 2 ** 20:
        raise HTTPException(400, "20 MB 이하만 올릴 수 있습니다")
    try:
        im = Image.open(io.BytesIO(data))
        if im.format not in ("PNG", "JPEG"):
            raise ValueError
        im = _trim(im)
    except Exception:                                             # noqa: BLE001
        raise HTTPException(400, "PNG 파일이 아닙니다") from None
    small = max(im.size) < 300                   # 슬라이드에서 흐려 보일 크기
    if max(im.size) > 1600:
        im.thumbnail((1600, 1600), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    with _LOCK:
        _write(home() / "_brand" / f"{kind}.png", buf.getvalue())
        (home() / "_brand" / f"{kind}.orig.png").unlink(missing_ok=True)
        _rebuild_all()
    return {**templates_list(), "size": list(im.size), "small": small}


@router.delete("/api/brand/{kind}")
def brand_delete(kind: str):
    if kind not in ("light", "dark"):
        raise HTTPException(404, "light 또는 dark")
    with _LOCK:
        for name in (f"{kind}.png", f"{kind}.orig.png"):
            (home() / "_brand" / name).unlink(missing_ok=True)
        _rebuild_all()
    return templates_list()


@router.post("/api/brand/{kind}/cut")
def brand_cut(kind: str):
    """로고 배경을 지운다. 이미 지웠으면 처음 그림으로 되돌린다."""
    p = logos().get(kind)
    if p is None:
        raise HTTPException(404, "로고가 없습니다")
    orig = p.with_name(f"{kind}.orig.png")
    with _LOCK:
        if orig.exists():
            os.replace(orig, p)
            os.utime(p)
        else:
            old = p.read_bytes()
            buf = io.BytesIO()
            _cut(Image.open(io.BytesIO(old))).save(buf, "PNG", optimize=True)
            _write(orig, old)
            _write(p, buf.getvalue())
        _rebuild_all()
    return templates_list()


@router.get("/api/brand/{kind}.png")
def brand_get(kind: str):
    p = art_logos().get(kind)
    if p is None:
        raise HTTPException(404, "로고가 없습니다")
    return FileResponse(p, headers=M.NO_CACHE)


# ── 올리기 · 내려받기 ─────────────────────────────────────────────────────────
@router.post("/api/templates/import")
def import_ppt(file: UploadFile = File(...)):
    """쓰던 PPT 를 읽어 장 목록으로. 올린 파일은 디스크에 쓰지 않는다."""
    data = file.file.read()
    if not data.startswith(b"PK"):
        raise HTTPException(400, "PowerPoint 문서(.pptx)가 아닙니다")
    try:
        return I.read(data, M.classifier, file.filename or "")
    except Exception as e:                                        # noqa: BLE001
        raise HTTPException(400, f"PPT 를 읽지 못했습니다: {type(e).__name__}") from e


_SAMPLE_OF = {"io.front": "front", "io.right": "right", "io.left": "left", "io.upper": "upper", "io.lower": "lower"}


def sample_photo(tag: str) -> Path | None:
    """미리보기에 넣을 견본 사진."""
    first = tag.startswith("first.")
    tag = tag.removeprefix("first.")
    name = _SAMPLE_OF.get(tag)
    if name:
        name += "0" if first else ""
    elif tag.startswith("face."):
        name = f"face{(int(tag[5:]) - 1) % 4 + 1}"
    elif tag.startswith("x."):
        t = tag[2:]
        name = next((v for k, v in (("파노라마", "pano"), ("세팔로", "ceph"), ("Axial", "cut0"), ("Coronal", "cut1"),
                                    ("Sagittal", "cut2")) if t.startswith(k)), None)
    p = SAMPLES / f"{name}.jpg"
    return p if name and p.exists() else None


SAMPLE_TEXT = {"name": "홍길동", "ortho_id": "12345", "hospital_id": "123456789", "age": "24", "sex": "F", "cc": "덧니",
               "date": "26.12.27", "first_date": "26.03.07", "visit": "L", "months_tx": "9", "months_rx": "9", "months_app": "9"}


@router.post("/api/templates/preview")
def preview(doc: dict = Body(...)):
    """견본 사진을 넣은 PPT. 저장하지 않는다."""
    d = _parse(doc)
    tmp = Path(tempfile.mkdtemp(prefix="crocs_tpl"))
    try:
        _build(d, tmp / "t", 1)
        tpl = DT.DeckTemplate(tmp / "t" / "deck.template.json", M.cfg.slot_by_class, M.cfg.ppt.info_box_name)
        prs, deck = tpl.build_first(tmp / "out.pptx", optional=tpl.optional_nos())
        main = tpl.styles
        jobs = [(tpl.main_no, tpl.slot_windows[s], s, c.tag, c) for s, c in main.items()]
        jobs += [(a.slide, a.window, a.shape_name, a.tag, a.cell) for a in tpl.anchors.values()]
        for no, win, shape, tag, cell in jobs:
            src = sample_photo(tag)
            if src is None:
                continue
            with Image.open(src) as im:
                part = M.fit_photo(im.convert("RGB"), win, cell.fit, tpl.background(no))
            buf = tmp / f"{uuid.uuid4().hex}.jpg"
            part.save(buf, quality=88)
            M.W.put_in_cell(deck[no], shape, win, buf, shape, None, cell.r, cell.bw, cell.bc)
        for no, slide in deck.items():
            M.fill_texts(slide, tpl.texts.get(no, ()), SAMPLE_TEXT, tpl)
        bio = io.BytesIO()
        prs.save(bio)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return Response(bio.getvalue(), headers={"Content-Disposition": "attachment; filename=template.pptx"},
                    media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation")


# ── 온라인 Hub ────────────────────────────────────────────────────────────────
# 앱이 바깥과 통하는 길은 업데이트 확인과 여기 둘뿐이다. 나가는 것은 사람이 '공유'를 눌러
# 보낸 템플릿 문서 하나고, 환자 사진과 PPT 는 이 길에 없다.
_ONLINE: dict[str, tuple[float, object]] = {}
_MAX_NET = 4 * 2 ** 20


def hub_url() -> str:
    u = (os.environ.get("CROCS_HUB_URL") or M.cfg.paths.hub_url or "").strip()
    return u if re.match(r"https://|http://127\.0\.0\.1[:/]", u) else ""


def _net(query: str = "", body: dict | None = None) -> dict:
    u = hub_url()
    if not u:
        raise HTTPException(404, "온라인 Hub 가 없습니다")
    if query:
        u += ("&" if "?" in u else "?") + query
    req = urllib.request.Request(u, headers={"User-Agent": "CRoCs"}, data=json.dumps(body, ensure_ascii=False).encode() if body else None)
    if body:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read(_MAX_NET + 1)
        if len(raw) > _MAX_NET:
            raise ValueError("너무 큽니다")
        d = json.loads(raw)
    except (OSError, ValueError) as e:
        raise HTTPException(502, "Hub 에 연결하지 못했습니다") from e
    if not isinstance(d, dict) or not d.get("ok"):
        raise HTTPException(502, str((d or {}).get("error") or "Hub 오류")[:200] if isinstance(d, dict) else "Hub 오류")
    return d


def _from_net(raw) -> dict:
    """받은 문서를 우리 규칙으로 다시 검사한다 — 모르는 값은 여기서 떨어진다."""
    d = _parse(raw if isinstance(raw, dict) else {})
    d.id = ""
    return d.model_dump(exclude_defaults=True) | {"name": d.name, "ratio": d.ratio}


@router.get("/api/hub/online")
def online_list():
    if not hub_url():
        return {"on": False, "items": []}
    hit = _ONLINE.get("list")
    if not hit or time.time() - hit[0] > 300:
        out = []
        for it in (_net("api=list").get("items") or [])[:300]:
            try:
                c = _from_net({"name": it["name"], "ratio": it.get("ratio", "16:9"), "size": it.get("size"), "theme": it.get("theme", "white"),
                               "colors": it.get("colors") or {}, "label": it.get("label") or {}, "slides": [it["cover"]]})
                out.append({"id": str(it["id"]), "by": str(it.get("by") or "")[:40], "pages": int(it.get("pages") or 1), "doc": c})
            except (HTTPException, KeyError, TypeError, ValueError):
                continue                                  # 하나가 깨졌다고 목록을 못 보면 안 된다
        _ONLINE["list"] = hit = (time.time(), out)
    return {"on": True, "items": hit[1]}


@router.get("/api/hub/online/{oid}")
def online_get(oid: str):
    if not re.fullmatch(r"[\w-]{5,100}", oid):
        raise HTTPException(404, "템플릿이 없습니다")
    return {"doc": _from_net(_net(f"api=get&id={oid}").get("doc"))}


class ShareReq(BaseModel):
    id: str
    by: str = ""


@router.post("/api/hub/share")
def share(req: ShareReq):
    """내 템플릿을 접수함으로. 로고 그림은 문서에 없고 자리만 간다. 공개는 사람이 확인한 뒤다."""
    d = doc_of(req.id)
    d["id"] = ""
    _net(body={"crocs": "template", "by": req.by.strip()[:40], "doc": _from_net(d)})
    M.S.append_audit(M.LOG_FILE, {"event": "template_share", "template": req.id, "name": d["name"]})
    return {"ok": True}


# ── 손으로 만든 환자 PPT ──────────────────────────────────────────────────────
def _marks_file() -> Path:
    return home() / "_decks.json"


def _deck_key(path: Path) -> str:
    try:
        return M.N.nfc(Path(path).resolve().relative_to(M.ROOT.resolve()).as_posix())
    except ValueError:
        return M.N.nfc(str(path))


def open_deck(path):
    """환자 PPT 를 연다. 확인받아 둔 표시가 있으면 새겨서 돌려준다(파일은 그대로다)."""
    prs = M.T.load_presentation(path)
    D.apply(prs, D.load(_marks_file()).get(_deck_key(path)))
    return prs


def style_of(tpl) -> dict:
    return {"visit": tpl.label["visit"], "made": tpl.made}


def needs_confirm(prs) -> bool:
    """기본 템플릿을 직접 만든 병원에서, 손으로 만든 PPT 를 처음 열었는가.

    우리 기본 양식을 쓰는 곳은 지금까지의 십자뷰 인식을 그대로 쓴다 — 확인 화면이 없다.
    """
    return default_id() != BUILTIN and not D.is_ours(prs, M.cfg.ppt.info_box_name)


def _patient_deck(folder: str) -> Path:
    d = M._patient_path(folder)
    try:
        ids = M._parse_folder(d.name, label="폴더명", **M._ID_RULES)
    except M.N.NamingError as e:
        raise HTTPException(400, str(e)) from e
    p = M._find_ppt(M._patient_files(d), d, ids)
    if p is None:
        raise HTTPException(404, "PPT 가 없습니다")
    return p


@router.get("/api/deck/guess")
def deck_guess(folder: str):
    p = _patient_deck(folder)
    tpl = load(default_id())
    return {"ppt": p.name, "date": tpl.label["date"], **D.guess(M.T.load_presentation(p), M.classifier, tpl.label["date"])}


class ConfirmReq(BaseModel):
    folder: str
    visits: list[dict]


@router.post("/api/deck/confirm")
def deck_confirm(req: ConfirmReq):
    p, tid = _patient_deck(req.folder), default_id()
    try:
        got = D.clean({"visits": req.visits}, M.TPL.slot_of)
    except (ValueError, KeyError, TypeError) as e:
        raise HTTPException(400, str(e)) from e
    if not got["visits"]:
        raise HTTPException(400, "내원 기록을 한 장 이상 고르세요")
    with _LOCK:
        d = D.load(_marks_file())
        d[_deck_key(p)] = {**got, "template": tid, "rev": (revs(tid) or [1])[-1]}
        _write(_marks_file(), json.dumps(d, ensure_ascii=False).encode())
    M._VISITS_CACHE.clear()
    M._PV_CACHE.clear()
    return {"ok": True, "visits": len(got["visits"])}


# main 과 이 파일은 서로를 부른다. 붙이는 일은 이쪽 끝에서 한다 (fastlap.py 끝 주석 참고).
if not getattr(M.app, "_hub_installed", False):
    M.app.include_router(router)
    M.app._hub_installed = True
