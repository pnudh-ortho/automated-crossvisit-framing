"""
FastAPI 로컬 서버 (Stage 5)

완전 오프라인. 브라우저 단일 페이지 UI(localhost)와 통신.
세션 상태는 서버 메모리에 보관하고 업로드 사진은 세션 임시폴더에 저장한다.
확정(commit) 전에는 환자 폴더/PPT에 아무것도 쓰지 않는다.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import contextvars
import copy
import io
from collections import Counter
import json
import os
import re
import shutil
import string
import subprocess
import sys
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from fastapi import Body, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pptx.oxml.ns import qn
from pydantic import BaseModel

import case_deck as CD
import deck_template as DT
import config as C
import crop as Cr
import framing as Fr
import naming as N
import ppt_reader as Rd
import ppt_writer as W
import registration_teeth as Reg   # 차수 간 정합 = 치아 중심점
import uninstaller as Un
import updater as Up
import storage as S
import template as T
from classify import load_classifier
from coords import (EMU_PER_CM, EditorState, Placement, WindowCm, apply_cover_clamp,
                    cover_base_ext_cm, editor_to_placement,
                    emu_to_cm, flip_editor_v, placement_from_photo_affine)

BACKEND_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BACKEND_DIR.parent / "frontend"

cfg = C.load_config()
classifier = load_classifier(cfg)
# 식별자 형식(config.yaml) — 폴더·PPT 이름을 읽는 모든 자리가 같은 값을 쓴다
_ID_RULES = dict(hospital_digits=cfg.identifiers.hospital_id.digits,
                 ortho_digits=cfg.identifiers.ortho_id.digits,
                 name_regex=cfg.identifiers.name.allow_regex)


def _load_id_rules() -> dict:
    """병원이 정한 번호 규칙을 읽어 `_ID_RULES` 에 얹는다. 정하지 않았으면 config 의 자릿수다."""
    r = _HUB.id_rules()
    for k in ("ortho_rx", "hospital_rx", "ortho_label"):
        _ID_RULES.pop(k, None)
    if r["custom"]:
        _ID_RULES.update(ortho_rx=r["ortho"]["rx"], ortho_label=r["ortho"]["name"],
                         hospital_rx=r["hospital"]["rx"])
    return r


def _probe_ids():
    """형식이 되읽히는지 볼 견본 번호."""
    r = _HUB.id_rules()
    return N.Identifiers("홍길동", r["hospital"]["sample"], r["ortho"]["sample"])

# 자동 프레이밍 모델. 없으면 None 이고 초진은 종전대로 cover-fit 으로 놓인다.
framer = Fr.load_framer(cfg)
# PPT 양식. 세션은 시작할 때의 것을 들고 끝까지 간다(`Session.tpl`) — 작업 도중에
# 양식이 바뀌어도 화면에서 본 자리와 저장되는 자리가 갈리지 않는다.
TPL = DT.DeckTemplate(cfg.resolve(cfg.paths.deck_template), cfg.slot_by_class,
                      cfg.ppt.info_box_name)
Rd.set_slot_windows(TPL.slot_windows)


def _imread(path) -> np.ndarray | None:
    """한글·공백·특수문자 경로에 안전한 imread.

    Windows 의 `cv2.imread` 는 경로를 ANSI 로 열어서 비ASCII 경로(한글 환자
    폴더명 등)에서 조용히 None 을 돌려준다. 바이트를 파이썬이 읽고 cv2 는
    디코드만 하게 하면 경로 인코딩과 무관해진다.
    """
    try:
        return cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
    except Exception:                                             # noqa: BLE001
        return None


def _patient_path(folder: str, what: str = "환자 폴더") -> Path:
    """화면이 보낸 폴더 이름 → 실제 경로. 저장 위치 **안의** 폴더가 아니면 404.

    글자 앞부분만 비교하면 `../초진_백업/…` 처럼 이름이 이어지는 **옆 폴더**가 통과한다.
    """
    root = ROOT.resolve()
    d = (root / (folder or "")).resolve()
    if root not in d.parents or not d.is_dir():
        raise HTTPException(404, f"{what}를 찾을 수 없습니다: {folder}")
    return d


def _window_json(w: WindowCm) -> dict:
    return {"x": round(w.x, 3), "y": round(w.y, 3), "w": round(w.w, 3), "h": round(w.h, 3)}


def _windows_json(windows: dict[str, WindowCm]) -> dict:
    return {k: {"x": v.x, "y": v.y, "w": v.w, "h": v.h} for k, v in windows.items()}


def _prev_visit_slide_no(scan: dict) -> int | None:
    """이어붙일 자리 바로 앞 장 — **차수 글자가 가장 큰 장**의 슬라이드 번호.

    정합 기준영상·표기 지문·계측선·슬롯 레이아웃이 전부 이 한 장에서 온다. 규칙을
    각자 다시 쓰면 어긋난다 — 실제로 표기와 레이아웃이 저마다 "장 순서상 마지막"을
    골라서, 확인 줄에서 삽입 자리를 직접 고르거나 사람이 장을 옮긴 덱에서는 정합은
    D 를 보는데 레이아웃은 C 를 따라가는 일이 있었다.
    """
    if not scan.get("visits"):
        return None
    return max(scan["visits"],
               key=lambda v: (N.letter_to_num(v["visit"]), v["slide_no"]))["slide_no"]


def _layout_from_ppt(prs, slide_no: int | None = None, tpl=None) -> dict[str, WindowCm]:
    """기존 PPT가 실제로 쓰던 슬롯 레이아웃. 없는 슬롯은 템플릿 좌표로 메운다.

    **직전 차수 슬라이드 한 장만** 본다(`slide_no`). 예전에는 전체를 훑어 마지막에
    걸린 것을 남겼는데, 그러면 ① 장 순서가 차수와 어긋난 덱에서 엉뚱한 차수를
    따라가고 ② 라벨도 없는 장(얼굴·비교용)이 사진 다섯 장을 담고 있다는 이유만으로
    기준이 됐다. 번호를 안 주면 종전처럼 훑는다 — 차수를 하나도 못 읽은 덱이다.
    """
    ctr = (emu_to_cm(prs.slide_width) / 2, emu_to_cm(prs.slide_height) / 2)

    def one(slide) -> dict[str, WindowCm]:
        got = W.read_slot_windows(slide, cfg.ppt.slot_names)
        # 사진이 실제로 들어간 슬라이드만 기준으로 삼는다(빈 앵커뿐인 템플릿 장 제외)
        if got and any(sh.name.startswith(W.PHOTO_NAME_PREFIX) for sh in slide.shapes):
            return got
        return _estimate_slot_windows(slide, ctr)      # 수제 십자뷰 — 사진 bbox 상속

    found: dict[str, WindowCm] = {}
    if slide_no is not None and 0 < slide_no <= len(prs.slides):
        found = one(prs.slides[slide_no - 1])
    else:
        for slide in prs.slides:
            got = one(slide)
            if got:
                found = got
    return {**(tpl or TPL).slot_windows, **found}


def _estimate_slot_windows(slide, slide_ctr: tuple[float, float]) -> dict[str, WindowCm]:
    """수제 십자뷰(가로 8cm 이상 사진 5장)에서 슬롯 창 = 각 사진의 bbox.

    무게중심에 가장 가까운 사진이 정면, 나머지는 정면 기준 상/하/좌/우 —
    ppt_reader 의 기준영상 추정과 같은 규칙이라 두 결과가 어긋나지 않는다.
    """
    # 문턱은 **장부와 같은 값**이어야 한다(Rd.CROSS_MIN_W_CM). 여기만 따로 8.0 을
    # 들고 있어서, 7.9cm 로 놓인 덱이 차수로는 세어지는데 레이아웃은 안 물려받는
    # 어중간한 상태가 됐다 — 사진이 덱보다 크게 들어갔다.
    pics = [sh for sh in slide.shapes
            if getattr(sh, "shape_type", None) == 13
            and emu_to_cm(sh.width) >= Rd.CROSS_MIN_W_CM]
    if len(pics) < 5:
        return {}
    ctr = [(emu_to_cm(p.left) + emu_to_cm(p.width) / 2,
            emu_to_cm(p.top) + emu_to_cm(p.height) / 2) for p in pics]
    gx, gy = slide_ctr        # 정면 = 슬라이드 중앙에 가장 가까운 사진
    fi = min(range(len(pics)),
             key=lambda k: (ctr[k][0] - gx) ** 2 + (ctr[k][1] - gy) ** 2)
    fx, fy = ctr[fi]
    picked = {"SLOT_FRONT": (fi, 0.0)}
    for k in range(len(pics)):
        if k == fi:
            continue
        dx, dy = ctr[k][0] - fx, ctr[k][1] - fy
        slot = (("SLOT_UPPER" if dy < 0 else "SLOT_LOWER") if abs(dy) >= abs(dx)
                else ("SLOT_LEFT" if dx < 0 else "SLOT_RIGHT"))
        d2 = dx * dx + dy * dy
        if slot not in picked or d2 < picked[slot][1]:
            picked[slot] = (k, d2)
    return {slot: WindowCm(x=emu_to_cm(pics[k].left), y=emu_to_cm(pics[k].top),
                           w=emu_to_cm(pics[k].width), h=emu_to_cm(pics[k].height))
            for slot, (k, _d) in picked.items()}


def _slide_overlays(slides) -> dict[int, list[dict]]:
    """자리 사진 **위에** 겹쳐 있는 양식 도형의 위치 (cm).

    양식의 얼굴 슬라이드는 사진이 슬라이드 아래끝까지 내려오고, 그 위로 캡션 띠가
    덮인다. 검수 판에서 이 도형을 빼고 그리면 사진이 다 보이는 것처럼 착각하게
    되는데 — 실제로는 아래쪽이 가려지므로 얼굴을 그만큼 위로 올려 잡아야 한다.
    화면에도 같이 그려서 그 사실이 보이게 한다.

    **단색으로 채워진 도형만** 센다. 분석 슬라이드(10·11)에는 얼굴 위에 계측선과
    표가 얹히는데 그건 비쳐 보이는 것들이라 가림이 아니다. 채우기가 있는 사각형만
    실제로 사진을 덮는다.
    """
    AUTO_SHAPE, SOLID = 1, 1
    out: dict[int, list[dict]] = {}
    for n, slide in slides:
        rects = []
        for sh in slide.shapes:
            if sh.shape_type != AUTO_SHAPE:
                continue
            try:
                if sh.fill.type != SOLID:
                    continue
                x, y = emu_to_cm(sh.left), emu_to_cm(sh.top)
                w, h = emu_to_cm(sh.width), emu_to_cm(sh.height)
            except (TypeError, AttributeError, ValueError):
                continue
            if w > 0 and h > 0:
                rects.append({"x": round(x, 3), "y": round(y, 3),
                              "w": round(w, 3), "h": round(h, 3)})
        if rects:
            out[n] = rects
    return out


_LINE_TYPE = 9      # MSO_SHAPE_TYPE.LINE (직선 연결선)


def _slide_lines(slides) -> dict[int, list[dict]]:
    """양식에 그려진 계측선의 끝점 (cm). 슬라이드 번호 -> 선 목록.

    선은 도형 상자(off/ext)와 뒤집기(flipH/flipV)로 방향이 정해진다 — 상자만
    보면 대각선의 두 끝을 구분할 수 없다. 화면에서 끌어 옮길 수 있어야 하므로
    이름을 열쇠로 준다(한 슬라이드 안에서는 이름이 겹치지 않는다).
    """
    out: dict[int, list[dict]] = {}
    for n, slide in slides:
        items = []
        for sh in slide.shapes:
            if sh.shape_type != _LINE_TYPE:
                continue
            try:
                x, y = emu_to_cm(sh.left), emu_to_cm(sh.top)
                w, h = emu_to_cm(sh.width), emu_to_cm(sh.height)
                xf = sh._element.spPr.xfrm
                fh = str(xf.get("flipH", "")).lower() in ("1", "true")
                fv = str(xf.get("flipV", "")).lower() in ("1", "true")
                pt = sh.line.width.pt if sh.line.width else None
            except (TypeError, AttributeError):
                continue
            items.append({
                "id": f"{n}:{sh.name}", "name": sh.name,
                "x1": round(x + (w if fh else 0), 3), "y1": round(y + (h if fv else 0), 3),
                "x2": round(x + (0 if fh else w), 3), "y2": round(y + (0 if fv else h), 3),
                "width_pt": pt,
            })
        if items:
            out[n] = items
    return out


def _slide_text_boxes(slide, prefixes: dict[str, str]) -> dict[str, dict]:
    """환자정보 장의 텍스트 박스 자리·글꼴·원래 글 (검수 화면용).

    이 장은 사진 자리가 없어 판이 새까맣게 비어 보인다. 화면에 실제 글을 얹어
    무엇이 적히는 장인지 보이게 하고, 거기서 바로 고칠 수 있게 하려는 것이다.
    """
    out: dict[str, dict] = {}
    for sh in slide.shapes:
        if not sh.has_text_frame:
            continue
        try:
            x, y = emu_to_cm(sh.left), emu_to_cm(sh.top)
            w, h = emu_to_cm(sh.width), emu_to_cm(sh.height)
        except (TypeError, AttributeError):
            continue
        if w <= 0 or h <= 0:
            continue
        text = sh.text_frame.text
        out[sh.name] = {
            "x": round(x, 3), "y": round(y, 3), "w": round(w, 3), "h": round(h, 3),
            "font": CD._run_font(sh), "text": text,
            # 우리가 채우는 줄을 들고 있는 박스만 고칠 수 있다
            "editable": any(ln.strip().startswith(head)
                            for ln in text.split("\n") for head in prefixes),
        }
    return out


def _info_page(tpl) -> tuple[int, dict[str, str], dict[str, dict]]:
    """환자정보 장 = 머리말 줄이 있는 첫 장. (장 번호, 머리말 → 서식, 텍스트 박스)"""
    for no, _tag, slide in tpl.source_slides():
        if no in tpl.prefixes:
            return no, tpl.prefixes[no], _slide_text_boxes(slide, tpl.prefixes[no])
        if tpl.made and _asked_on(tpl, no):
            return no, {"": ""}, {}
    return 1, {}, {}


def _asked_on(tpl, no: int) -> list[str]:
    """이 장의 글이 쓰는 값 중 사람에게 물어야 하는 칸 (성별 · 나이 · 주소 …)."""
    ask = [f.key for f in cfg.notes.fields if f.group == "patient"]
    art = next((t.art for t in tpl.slides if tpl.numbers[id(t)] == no), None) or {}
    used = {k for e in [*art.get("els", []), *art.get("top", [])] for txt in [e.get("text", ""), *(c for r in e.get("rows", []) for c in r)]
            for k in DT.TOKEN.findall(txt)}
    return [k for k in ask if k in used]


def _places(s: "Session"):
    return s.tpl.places(s.mode)


def _face_layout_json(tpl=None, mode: str = "first") -> dict:
    """검수 화면이 그릴 장과 자리. 우리 양식의 재진에는 차수 장뿐이라 비어 있다."""
    tpl = tpl or TPL
    first = tpl.source_slides()
    places, nos = tpl.places(mode), set(tpl.slides_for(mode))
    if mode != "first":
        first = [x for x in first if x[0] in nos]

    def cell(k):
        a = tpl.anchors[k]
        return {"cell": k, "slide": a.slide, "pos": a.pos,
                "label": tpl.labels.get(a.slide, ""), **_window_json(a.window)}

    def in_order(cells):
        return [cell(k) for k in sorted(cells, key=lambda k: (tpl.anchors[k].slide, k))]
    return {
        "enabled": bool(tpl.anchors) if mode == "first" else bool(tpl.cells_on(nos)),
        "slide_w": round(tpl.slide_cm[0], 3), "slide_h": round(tpl.slide_cm[1], 3),
        "cells": in_order([*places.order, *places.manual]),
        "mirrors": [{**c, "from": places.mirrors[c["cell"]]} for c in in_order(places.mirrors)],
        # 사진 위를 덮는 양식 도형(캡션 띠 등). 슬라이드 번호 -> 사각형 목록.
        "overlays": {str(n): r for n, r in _slide_overlays(
            (n, sl) for n, tag, sl in first if tag.covers).items()},
        # 양식에 그려진 계측선. 화면에서 끌어 옮길 수 있다.
        "lines": {str(n): v for n, v in _slide_lines((n, sl) for n, _t, sl in first).items()},
        # 구내 한 장짜리 슬라이드. 여기는 사람이 배정하는 자리가 아니라
        # **구내 검수에서 정한 것이 그대로 오는** 자리다. 그래도 그려 줘야 한다 —
        # 안 그리면 그 장을 열었을 때 판이 새까맣고, 사진이 안 들어간 것처럼 보인다.
        "intraoral": [{"slot": slot, "slide": tpl.anchors[c].slide,
                       **_window_json(tpl.anchors[c].window)}
                      for slot, c in tpl.io_cells if tpl.anchors[c].slide in nos],
        # 훑어볼 수 있는 슬라이드 전체(양식에서 그대로 가져오는 앞쪽 장들).
        "slides": [n for n, _t, _s in first],
        "labels": {str(k): v for k, v in tpl.labels.items()},
        **(_made_json(tpl, mode) if tpl.made else {}),
    }


def _made_json(tpl, mode: str) -> dict:
    """사용자가 만든 양식에만 있는 것 — 사진을 뺀 바탕, 차수 장의 배치, 초진 사진 칸."""
    nos = set(tpl.slides_for(mode))
    extra = bool(tpl.cells_on({tpl.main_no}))        # 차수 장에 구내 말고도 채울 칸이 있다
    shown = [n for n in sorted(nos) if n != tpl.main_no or extra]
    main_io = [{"slot": k, "slide": tpl.main_no, **_window_json(w)}
               for k, w in tpl.slot_windows.items() if k not in tpl.absent] if extra else []
    return {
        "lines": {},                        # 선은 바탕의 일부다 — 옮기는 일은 칸 편집에서 한다
        "made": True, "slides": shown, "main": tpl.main_no, "palette": tpl.palette,
        "main_slots": [k for k in tpl.slot_windows if k not in tpl.absent],
        "manual": list(tpl.places(mode).manual),
        "optional": sorted(tpl.optional_nos() & nos),
        "intraoral": main_io + [{"slot": slot, "slide": tpl.anchors[c].slide, **_window_json(tpl.anchors[c].window)}
                                for slot, c in tpl.io_cells if tpl.anchors[c].slide in nos],
        "recall": [{"slide": a.slide, "cell": c, "label": DT.tag_name(a.tag), **_window_json(a.window)}
                   for c in tpl.places(mode).recall for a in [tpl.anchors[c]]],
        "art": {str(tpl.numbers[id(t)]): t.art for t in tpl.slides if t.art and tpl.numbers[id(t)] in nos}}


# ── 양식의 글 채우기 ──────────────────────────────────────────────────────────
def fill_line(line: str, values: dict[str, str]) -> str:
    """토큰을 값으로. 그 줄의 토큰이 모두 비면 줄을 비운다 — "#" 이나 " · " 만 남지 않게."""
    keys = DT.TOKEN.findall(line)
    if not keys:
        return line
    if not any((values.get(k) or "").strip() for k in keys):
        return ""
    out = DT.TOKEN.sub(lambda m: (values.get(m.group(1)) or "").strip(), line)
    return re.sub(r"\s{4,}", "   ", out).strip(" ·|/-,") if any(
        not (values.get(k) or "").strip() for k in keys) else out


def text_values(tpl, values: dict[str, str]) -> dict[str, str]:
    """날짜와 차수를 이 양식의 표기로 바꾼 값."""
    out = {k: str(v or "") for k, v in values.items()}
    for k in ("date", "first_date"):
        out[k] = DT.format_date(out.get(k, ""), tpl.label["date"])
    out["visit"] = tpl.show_visit(out["visit"]) if out.get("visit") else ""
    return out


def fill_texts(slide, cells, values: dict[str, str], tpl) -> None:
    v = text_values(tpl, values)
    for c in cells:
        sh = T.find_shape(slide, c.shape)
        if sh is None:
            continue
        frames = ([sh.text_frame] if getattr(sh, "has_text_frame", False)
                  else [cell.text_frame for r in sh.table.rows for cell in r.cells] if getattr(sh, "has_table", False) else [])
        for tf in frames:
            for para in tf.paragraphs:
                if para.runs and DT.TOKEN.search(para.text):
                    line = fill_line(para.text, v)
                    para.runs[0].text = line
                    for extra in para.runs[1:]:
                        extra._r.getparent().remove(extra._r)


def _session_values(s: "Session", date_str: str) -> dict[str, str]:
    return {**_note_auto(s), **_info_fields(s), "date": date_str, "visit": s.visit,
            "first_date": date_str if s.visit == "A" else (s.first_date or "")}


def fit_photo(im, win: WindowCm, fit: str, letterbox: str = "000000"):
    """PIL 그림을 창 비율로. fill 은 채워서 자르고 whole 은 전체가 보이게 여백을 둔다."""
    from PIL import Image as _Im, ImageOps as _Ops
    k = 1600 / max(win.w, win.h)
    size = (max(1, round(win.w * k)), max(1, round(win.h * k)))
    if fit == "whole":
        return _Ops.pad(im, size, _Im.LANCZOS, color=f"#{letterbox}")
    return _Ops.fit(im, size, _Im.LANCZOS)


def put_picture(slide, win: WindowCm, image: Path, name: str, cell, letterbox: str | None = None):
    return W.put_in_cell(slide, name, win, image, cell.shape or "", letterbox, cell.r, cell.bw, cell.bc)


def _first_photo(prs, tpl, tag: str):
    """초진 때 이 태그로 넣은 그림. 앱이 붙인 이름으로 찾는다. 없으면 None."""
    name = W.photo_shape_name(tpl.slot_of[tag] if tag in tpl.slot_of else
                              f"X_{tag[2:]}" if tag.startswith("x.") else f"TAG_{tag}")
    for slide in prs.slides:
        sh = T.find_shape(slide, name)
        if sh is not None and getattr(sh, "image", None) is not None:
            return sh.image.blob
    return None


def _place_recall(prs, deck: dict, s: "Session") -> None:
    """초진 사진 칸. 오늘이 초진이면 오늘 사진이 곧 초진 사진이다."""
    from PIL import Image as _Im
    by_tag = {s.tpl.anchors[c].tag: c for c in s.face_slots if c in s.tpl.anchors}
    for cid in _places(s).recall:
        a = s.tpl.anchors[cid]
        if a.slide not in deck:
            continue
        tag, dst = a.tag.removeprefix("first."), s.tmp / f"recall_{cid}.jpg"
        slot = s.tpl.slot_of.get(tag)
        im = None
        if s.mode == "first":
            pid = (s.bins.get(slot) or [None])[0] if slot else s.face_slots.get(by_tag.get(tag, ""))
            if pid:
                photo = _photo(s, pid)
                st = (_intraoral_state(photo.editor, s.slot_windows[slot], a.window) if slot
                      else _frame_like(s, by_tag[tag], a.window))
                baked, _wh = _bake_window(photo, a.window, st, photo.flip_v if slot else False, dst)
                if baked:
                    put_picture(deck[a.slide], a.window, baked, f"FIRST_{tag}", a.cell)
            continue
        blob = _first_photo(prs, s.tpl, tag)
        if blob:
            im = fit_photo(_Im.open(io.BytesIO(blob)).convert("RGB"), a.window, a.cell.fit, s.tpl.background(a.slide))
            im.save(dst, quality=95, subsampling=0)
            put_picture(deck[a.slide], a.window, dst, f"FIRST_{tag}", a.cell)


def _frame_like(s: "Session", cell: str, win: WindowCm) -> EditorState:
    """다른 칸에서 잡은 구도를 이 창으로. 비율이 다르면 처음 구도로 물러난다."""
    st, a = _face_editor(s, cell), s.tpl.anchors[cell].window
    if abs(a.w / a.h - win.w / win.h) < 1e-3:
        return EditorState(st.dx_px * win.w / a.w, st.dy_px * win.w / a.w, st.scale, st.angle_deg)
    return EditorState()


def _clear_empty(deck: dict, tpl) -> None:
    """사진이 안 들어간 칸의 자리표를 지운다 — 빈 회색 네모가 환자 PPT 에 남지 않게."""
    names = {a.shape_name for a in tpl.anchors.values()} | set(tpl.slot_of.values())
    for slide in deck.values():
        for sh in [x for x in slide.shapes if x.name in names]:
            sh._element.getparent().remove(sh._element)


def _cell_fill(s: "Session", anchor) -> str | None:
    return s.tpl.background(anchor.slide) if anchor.cell and anchor.cell.fit == "whole" else None


def _optional_wanted(s: "Session") -> set[int]:
    """'필요할 때' 장은 그 장의 칸에 사진을 넣었을 때 들어간다. 고르는 단추가 따로 없다."""
    filled = {s.tpl.anchors[c].slide for c in s.face_slots if c in s.tpl.anchors}
    return s.tpl.optional_nos() & filled


def visit_in_name(s: "Session") -> str:
    """파일 · 폴더 이름에 쓸 차수. 숫자로 적는 병원은 숫자로."""
    return s.tpl.show_visit(s.visit) or s.visit


def _place_faces(deck: dict, s: "Session") -> dict[str, Path]:
    """
    배정된 얼굴 사진을 제자리에 넣는다. `deck` 은 이번에 만든 장들 {번호: 슬라이드}.

    양식의 자리잡이 사진(플레이스홀더)은 지우고, 검수 화면에서 잡은 구도
    (session.face_editors)대로 놓는다. 잡아 둔 것이 없으면 cover-fit.
    파생 자리(10·11)는 슬라이드 4 좌측 사진을 그대로 다시 쓴다.

    반환: `{사진 id: 구워 넣은 파일}`. 환자 폴더에 **슬라이드와 같은 그림**을
    저장하려면 호출부가 이게 필요하다. 한 사진이 여러 자리에 들어가면(10·11)
    첫 자리 것을 준다 — 같은 구도를 크기만 달리해 놓은 것이라 어느 쪽이든 같은
    그림이고, 자리 순서가 정해져 있으니 결과가 흔들리지 않는다.
    """
    bakes: dict[str, Path] = {}
    for cell, pid in sorted(_face_slots_json(s).items()):
        anchor = s.tpl.anchors.get(cell)
        slide = deck.get(anchor.slide) if anchor else None
        if slide is None:
            continue
        # 양식에 놓여 있던 자리잡이 사진을 걷어낸다 — 남겨두면 뒤에 비쳐 보인다.
        for sh in list(slide.shapes):
            if sh.shape_type == 13 and sh.name == anchor.shape_name:
                sh._element.getparent().remove(sh._element)
        photo = _photo(s, pid)
        win = anchor.window
        st = _face_editor(s, cell)
        if s.tpl.made:
            baked, _wh = _bake_window(photo, win, st, False, s.tmp / f"bake_face_{cell}.jpg", _cell_fill(s, anchor))
            if baked:
                name = f"X_{anchor.tag[2:]}" if anchor.tag.startswith("x.") else f"FACE_{cell}"
                put_picture(slide, win, baked, name, anchor.cell)
                bakes.setdefault(pid, baked)
            continue
        # 얼굴 슬라이드에는 가려 줄 마스크가 없다 — 구워 넣어야 옆 사진을 안 덮는다
        baked, bwh = _bake_window(photo, win, st, False, s.tmp / f"bake_face_{cell}.jpg")
        if baked:
            W.place_photo_in_window(slide, f"FACE_{cell}", win, baked, bwh,
                                    placement=_exact_placement(win),
                                    letterbox_color=_letterbox_color())
            bakes.setdefault(pid, baked)
        else:
            bw, bh = cover_base_ext_cm(photo.w, photo.h, win)
            pl = editor_to_placement(st, win, bw, bh, PPC)
            W.place_photo_in_window(slide, f"FACE_{cell}", win, photo.path,
                                    (photo.w, photo.h), placement=pl,
                                    letterbox_color=_letterbox_color())
    return bakes


def _io_bake(s: "Session", slot: str, cell: str) -> Path:
    """구내 한 장짜리 칸에 넣을 그림의 임시 자리. 같은 사진이 여러 칸에 가므로 칸마다 따로다.

    파일 이름은 PPT 에 대체 텍스트로 남는다 — 그래서 칸은 폴더로 가른다.
    """
    d = s.tmp / f"io_{cell}"
    d.mkdir(exist_ok=True)
    return d / f"bake_io_{slot}.jpg"


def _place_intraoral(deck: dict, s: "Session") -> list[int]:
    """구내 사진을 **한 장씩 크게** 싣는 슬라이드를 채운다.

    차수 장에 들어가는 것과 **같은 사진, 같은 구도**다. 창만 크다.

    구도를 옮겨 오는 방법은 슬라이드 10·11 이 4L 을 물려받는 것과 같다 — 창의
    비율이 같을 때만 성립하므로(십자뷰 슬롯 1.3333 vs 여기 1.3340) 그 검사를 하고,
    어긋나면 cover-fit 으로 물러난다. dx·dy 는 cm 로 환산되는 절대량이라 창 폭
    비율만큼 같이 키워야 잘린 영역이 같아진다.

    환자 폴더로 가는 사본은 여기서 만들지 않는다 — 십자뷰 쪽 사본을 쓴다. 재진에는
    이 슬라이드가 없으니, 그래야 초진·재진이 같은 파일을 남긴다.
    """
    filled: list[int] = []
    for slot, cell in s.tpl.io_cells:
        anchor = s.tpl.anchors[cell]
        slide = deck.get(anchor.slide)
        members = s.bins.get(slot) or []
        if slide is None or not members:
            continue
        photo = _photo(s, members[0])
        if s.tpl.made:
            baked, _wh = _bake_window(photo, anchor.window, _intraoral_state(photo.editor, s.slot_windows[slot], anchor.window),
                                      photo.flip_v, _io_bake(s, slot, cell))
            if baked:
                put_picture(slide, anchor.window, baked, f"IO_{slot}_{cell}", anchor.cell)
                filled.append(anchor.slide)
            continue
        # 양식의 빈 내용 개체 틀을 걷어낸다 — 두면 사진 위에 안내문이 얹힌다.
        for sh in list(slide.shapes):
            if sh.name == anchor.shape_name:
                sh._element.getparent().remove(sh._element)

        win = anchor.window
        st = _intraoral_state(photo.editor, s.slot_windows[slot], win)

        baked, bwh = _bake_window(photo, win, st, photo.flip_v,
                                  _io_bake(s, slot, cell))
        if baked:
            W.place_photo_in_window(slide, f"IO_{slot}", win, baked, bwh,
                                    placement=_exact_placement(win),
                                    letterbox_color=_letterbox_color())
        else:
            bw, bh = cover_base_ext_cm(photo.w, photo.h, win)
            pl = editor_to_placement(st, win, bw, bh, PPC)
            W.place_photo_in_window(slide, f"IO_{slot}", win, photo.path,
                                    (photo.w, photo.h), placement=pl,
                                    letterbox_color=_letterbox_color(),
                                    flip_v=photo.flip_v)
        filled.append(anchor.slide)
    return filled


def _exact_placement(win: WindowCm) -> Placement:
    """창과 **똑같은** 자리·크기의 배치.

    창에 맞춰 구운 사진은 창이 곧 제 크기다. 그런데 배치를 안 주면 cover-fit 이
    구운 파일의 **정수 픽셀 비율**로 크기를 다시 셈하는데, 그 값이 창 비율과 아주
    조금 어긋난다. 0.002cm 남짓이지만 하필 소수 둘째 자리 경계를 넘으면
    PowerPoint 에 8.38 이 8.39 로 보인다 — 직전 차수 사진과 크기가 달라 보인다.
    """
    e = EMU_PER_CM
    return Placement(off_x=int(round(win.x * e)), off_y=int(round(win.y * e)),
                     ext_cx=int(round(win.w * e)), ext_cy=int(round(win.h * e)),
                     rot=0)


# 구운 파일 → (구울 때 쓴 값들, 크기). 미리보기에서 구운 것을 저장이 그대로 쓴다
_BAKED: dict[Path, tuple] = {}


def _bake_window(photo, win: WindowCm, st: EditorState, flip_v: bool, dst: Path, fill: str | None = None):
    """창에 보이는 그림만 잘라 dst 에 굽는다. (경로, 크기) 또는 (None, None).

    이렇게 넣으면 사진이 창과 정확히 같은 크기가 되어 옆 슬롯을 침범할 수 없다.
    회전·상하반전도 픽셀에 들어가므로 PPT 도형은 회전 0, flipV 없음이 된다.
    원본 파일은 환자 폴더에 따로 저장되므로 여기서 굽는 것은 사본뿐이다.
    """
    ppcm = cfg.geometry.export_px_per_cm
    if not ppcm:
        # 굽기 꺼짐 — 원본을 그대로 넣는 종전 방식. 이 길에서는 **밝기가 사라진다**
        # (원본 파일에는 손대지 않으므로). geometry.export_px_per_cm 을 0 으로 두면
        # 밝기 조절이 결과물에 안 남는다는 뜻이다.
        return None, None
    # 결과를 정하는 값 **전부**. 하나라도 빠지면 고치기 전 그림이 저장된다 (win·st 는 불변 객체).
    # 아래에서 st 를 파일 정보로 다시 쓰므로 여기서 만든다.
    fill = fill or _letterbox_color()
    key = (str(photo.path), win, st, flip_v, getattr(photo, "brightness", 0.0), ppcm, fill)
    hit = _BAKED.get(dst)
    if hit and hit[0] == key and dst.exists():
        return dst, hit[1]
    _BAKED.pop(dst, None)
    arr = _imread(photo.path)
    if arr is None:
        return None, None                    # 못 읽으면 종전 방식으로 물러난다
    out = Cr.render_window(arr, win, st, flip_v, ppcm, PPC,
                           Cr.hex_to_bgr(fill),
                           brightness=getattr(photo, "brightness", 0.0))
    # EXIF 를 원본에서 옮겨 심는다 — cv2.imwrite 는 EXIF 를 쓸 줄 모른다. 스테이징
    # 원본은 회전이 이미 픽셀에 구워져 있어(orientation ≤1) 그대로 옮겨도 뷰어가
    # 이중 회전하지 않는다. 화질 규약은 종전과 동일 (q95, subsampling=0 = 4:4:4).
    try:
        from PIL import Image as _Im                              # noqa: PLC0415
        with _Im.open(photo.path) as _src:
            exif = _src.info.get("exif")
        _Im.fromarray(out[:, :, ::-1]).save(
            dst, "JPEG", quality=95, subsampling=0,
            **({"exif": exif} if exif else {}))
    except Exception:                                             # noqa: BLE001
        return None, None
    # 촬영시각을 옮겨 심는다. 이 사본이 환자 폴더로 갈 수 있고, 그때 mtime 이
    # '구운 시각'이면 차수 날짜가 오늘로 보인다 — 목록이 그걸로 날짜를 만든다.
    try:
        st = photo.path.stat()
        os.utime(dst, (st.st_atime, st.st_mtime))
    except OSError:
        pass
    if len(_BAKED) > 512:
        _BAKED.clear()
    _BAKED[dst] = (key, (out.shape[1], out.shape[0]))
    return dst, (out.shape[1], out.shape[0])


def _prebake(jobs) -> None:
    """구울 사진을 여럿 함께 굽는다. 뒤의 차례대로 도는 코드는 `_BAKED` 에서 받는다."""
    with ThreadPoolExecutor(min(4, max(1, (os.cpu_count() or 2) // 2))) as ex:
        list(ex.map(lambda a: _bake_window(*a), jobs))


def _intraoral_state(st, src: WindowCm, win: WindowCm) -> EditorState:
    """십자뷰 자리의 구도를 구내 전용 장의 창 크기로 옮긴다. 비율이 다르면 회전만."""
    if abs(src.w / src.h - win.w / win.h) < 1e-3:
        k = win.w / src.w
        return EditorState(st.dx_px * k, st.dy_px * k, st.scale, st.angle_deg)
    return EditorState(0.0, 0.0, 1.0, st.angle_deg)


def _face_editor(s: "Session", cell: str, book: dict | None = None) -> EditorState:
    """자리의 편집기 값. 파생 자리는 원본 자리 값을 창 크기에 맞춰 옮겨 온다.

    `book` 을 주면 그 표에서 읽는다 — 지금 값(face_editors)과 초기 구도
    (face_editors0)가 파생 자리 환산까지 똑같은 규칙을 쓰게 하려는 것이다.

    파생 자리(10·11)는 슬라이드 4 좌측과 **비율이 같고 크기만 다르다**. dx·dy 는
    cm 로 환산되는 절대량이라 그대로 쓰면 큰 창에서 구도가 밀린다. 창 폭 비율만큼
    같이 키우면 잘린 영역이 정확히 같아진다. 비율이 어긋나는 양식이 오면 그 환산이
    성립하지 않으므로 cover-fit 으로 물러난다.
    """
    book = s.face_editors if book is None else book
    if cell in book:
        return book[cell]
    src = _places(s).mirrors.get(cell)
    if src and src in book:
        a, b = s.tpl.anchors.get(src), s.tpl.anchors.get(cell)
        if a and b and abs(a.window.w / a.window.h - b.window.w / b.window.h) < 1e-3:
            k = b.window.w / a.window.w
            st = book[src]
            return EditorState(st.dx_px * k, st.dy_px * k, st.scale, st.angle_deg)
    return EditorState()


# ── 차수 노트 ─────────────────────────────────────────────────────────────────
_FIELD_RE = re.compile(r"\{([a-z_]+)\}")


def _render_note_line(line: str, fields: dict[str, str]) -> str | None:
    """
    한 줄을 채운다. 그 줄이 쓰는 칸이 모두 비어 있으면 줄 자체를 버린다.
    'U: ' 같은 빈 껍데기를 슬라이드에 남기지 않기 위한 것이다.
    """
    keys = _FIELD_RE.findall(line)
    if keys and not any((fields.get(k) or "").strip() for k in keys):
        return None
    return _FIELD_RE.sub(lambda m: (fields.get(m.group(1)) or "").strip(), line)


def _render_notes(fields: dict[str, str], templates: dict[str, str] | None = None) -> dict[str, str]:
    """칸 → 박스별 최종 텍스트.

    **빈 줄은 서식에 적힌 그대로 남긴다.** 양식의 박스는 빈 문단으로 글의 시작
    높이를 잡아 두는데(예: 우상단은 Tx. Period 앞에 빈 줄 세 개), 앞뒤를 다듬어
    버리면 슬라이드에서 글이 위로 밀려 양식과 어긋난다. 사라지는 것은 '칸을
    쓰는데 그 칸이 빈' 줄뿐이다(_render_note_line).
    """
    out: dict[str, str] = {}
    for box, tpl in (templates or cfg.notes.boxes).items():
        lines = [_render_note_line(ln, fields) for ln in tpl.split("\n")]
        out[box] = "\n".join(ln for ln in lines if ln is not None)
    return out


# `9 month(24.09.26, MARPE)` 처럼 괄호에 장치명이 따라붙기도 한다 — 날짜만 뽑는다.
_PERIOD_DATE = re.compile(r"\((\d{2}\.\d{2}\.\d{2})")
PERIOD_KEYS = {"tx": "Tx. Period", "rx": "Rx. Period", "app": "App. Period"}


def _period_line(text: str, label: str) -> str | None:
    """상태 칸에서 그 기간의 줄 하나. 없으면 None."""
    for line in (text or "").splitlines():
        if line.strip().startswith(label):
            return line.strip()
    return None


def _period_history(visits, label: str) -> dict:
    """이전 차수들에서 그 기간의 **기준일 이력**과 **직전 값**.

    기준일은 `Rx. Period: 0 month (24.08.12)` 처럼 괄호에 적힌다 — PPT 가 차수 이력의
    단일 출처이므로 별도 저장소를 두지 않는다. 실측 기록을 보면 기준일은 **여러 번
    바뀐다**(재진단·치료 단계 전환). 그래서 하나를 고르는 대신 목록으로 낸다.

    반환: {"dates": [최신순], "last": "직전 차수에 적힌 줄 그대로"}
    """
    dates, last = [], None
    for v in sorted(visits, key=lambda z: (z.date or "", z.slide_index)):
        line = _period_line(getattr(v, "status_text", ""), label)
        if line is None:
            continue
        last = line
        m = _PERIOD_DATE.search(line)
        if m and m.group(1) not in dates:
            dates.append(m.group(1))
    return {"dates": list(reversed(dates)), "last": last}


def _months_since(start: str | None, now: datetime, unit: str = "int"):
    """기준일부터 지금까지의 개월 — **가까운 단위로 반올림** (2026-08-12 결정).

    실측 기록이 `12.5 month`·`13.5 month` 처럼 반달을 쓴다. 어느 쪽을 쓸지는
    사람마다 다르므로 설정에서 고르게 하고, 기본은 정수다.

    예전에는 찬 개월만 셌다(내림) — 한 달에서 하루 모자라도 이전 값이라 기록
    관행(가까운 쪽으로 적는다)과 어긋났다. 지금은:

        정수:  n개월 +  0~14일 → n     · 15일~ → n+1
        0.5:   n개월 +  0~ 7일 → n     ·  8~22일 → n.5  · 23일~ → n+1
    """
    if not start:
        return None
    try:
        d = datetime.strptime(start.strip().rstrip("."), "%y.%m.%d")
    except ValueError:
        return None
    n = (now.year - d.year) * 12 + (now.month - d.month)
    rest = now.day - d.day
    if rest < 0:
        n -= 1
        rest += 30                      # 대략. 반올림 판정에만 쓴다
    if unit == "half":
        return max(0.0, n + (1.0 if rest >= 23 else 0.5 if rest >= 8 else 0.0))
    return max(0, n + (1 if rest >= 15 else 0))


def _fmt_months(v) -> str:
    """`16` → "16" · `16.5` → "16.5" · `16.0` → "16" (정수는 소수점 없이)."""
    if v is None:
        return ""
    return str(int(v)) if float(v) == int(v) else str(v)


def _first_visit_date(visits) -> str | None:
    """기존 PPT의 슬라이드들에서 초진 날짜를 고른다.

    '초진'이라고 적힌 슬라이드를 먼저 믿고, 없으면 가장 이른 날짜를 쓴다
    (초진 슬라이드의 라벨이 지워졌거나 차수 표기가 흐트러진 PPT 대비).
    """
    dated = [v for v in visits if v.date]
    if not dated:
        return None
    first = [v for v in dated if v.kind == "first"]
    return (first[0] if first else min(dated, key=lambda v: v.date)).date


def _months_between(a: str | None, b: datetime) -> int | None:
    """'YY.MM.DD' 부터 b 까지의 개월 수. 날짜를 못 읽으면 None."""
    if not a:
        return None
    try:
        d = datetime.strptime(a.strip().rstrip("."), "%y.%m.%d")
    except ValueError:
        return None
    n = (b.year - d.year) * 12 + (b.month - d.month)
    if b.day < d.day:        # 같은 달 안에서 아직 날짜가 안 찼으면 한 달 덜 센다
        n -= 1
    return max(0, n)


def _photo_date(s: "Session") -> datetime | None:
    """이 차수의 날짜 = **사진 촬영일** (EXIF, 최빈값).

    노트의 날짜는 PPT 를 만드는 작업일이 아니라 사진을 찍은 날이어야 한다 —
    찍고 며칠 뒤에 정리하는 일이 흔하다. 최빈값을 쓰는 이유: 카메라 시계가 틀린
    사진이 섞여도 하루가 다수결로 이긴다. EXIF 가 하나도 없으면 None.
    """
    days = [p.taken_at.date() for p in s.photos if p.taken_at]
    if not days:
        return None
    day = Counter(days).most_common(1)[0][0]
    return datetime(day.year, day.month, day.day)


def _note_auto(s: "Session") -> dict:
    """서식이 쓸 수 있는 자동 계산값.

    사용자가 손으로 고칠 수 있어야 하므로 여기서는 **기본값만** 만든다 —
    한 번 고친 칸은 s.note_fields 가 이기고, 이 값들은 다시 덮어쓰지 않는다.

    "지금"은 촬영일(`_photo_date`)이다 — 날짜 칸과 개월 계산이 같은 날을 봐야
    `0 month (날짜)` 줄이 안 어긋난다. EXIF 가 없으면 작업일로 물러난다.
    """
    now = _photo_date(s) or datetime.now()
    today = now.strftime(cfg.ppt.info_date_format)
    months = _months_between(s.first_date, now)
    unit = _months_unit()

    def _per(k):
        """(개월 문자열, 기준일, 괄호, 직전값 그대로 쓸지)."""
        hist = s.period_hist.get(k) or {}
        chosen = s.period_start.get(k) or ""
        if chosen == "none":                # 체크를 다 푼 상태 — 기준일 없이 쓴다
            return "0", "", ""
        # 기준일은 사람이 고른 것 > 이전 차수에 적힌 것 순이다. 없으면 없는 대로
        # 둔다 — Rx 도 마찬가지다(초진일을 자동으로 넣지 않는다, 2026-08-14 결정).
        start = chosen or (hist.get("dates") or [None])[0]
        m = _months_since(start, now, unit)
        return (_fmt_months(m) if m is not None else "0",
                start or "", f" ({start})" if start else "")

    per = {k: _per(k) for k in PERIOD_KEYS}
    return {
        "first_date": s.first_date or "",
        "today": today,
        "months": "" if months is None else str(months),
        # 기간 셋. 기준일은 사람이 목록에서 고르고, 기본은 가장 최근 것이다.
        # 괄호를 통째로 내주는 이유: 서식 문자열은 조건을 못 써서, 날짜만 비우면
        # `0 month ()` 처럼 빈 괄호가 남는다.
        "months_tx": per["tx"][0], "tx_date": per["tx"][1], "tx_paren": per["tx"][2],
        "months_rx": per["rx"][0], "rx_date": per["rx"][1], "rx_paren": per["rx"][2],
        "months_app": per["app"][0], "app_date": per["app"][1], "app_paren": per["app"][2],
        "visit": s.visit or "",
        "visit_label": _render_label(today, s.visit or "",
                                     getattr(s, "label_fp", None),
                                     getattr(s, "visit_word", None)),
    }


def _period_options(s: "Session", k: str) -> list[str]:
    """기준일로 고를 만한 날짜 — 최신순.

    기간 줄에 적혀 있던 기준일 + **덱에서 파싱한 차수 날짜 전부** + 이번 차수.
    기준일은 대개 "어느 차수부터" 라서, 이력에 적힌 것만 주면 처음 정하는 기간은
    고를 것이 하나도 없다.
    """
    hist = (s.period_hist.get(k) or {}).get("dates") or []
    today = (_photo_date(s) or datetime.now()).strftime(cfg.ppt.info_date_format)
    # 날짜 → 차수 글자. 어느 차수의 날짜인지 보여야 "그 차수부터" 를 고를 수 있다.
    letter = {v["date"]: v["visit"] for v in (s.visit_dates or []) if v.get("date")}
    seen = {d for d in (*hist, *letter, today) if d}
    return [{"date": d, "visit": ("이번 차수" if d == today and d not in letter
                                  else letter.get(d, ""))}
            for d in sorted(seen, key=lambda d: Rd._date_key(d) or (0, 0, 0),
                            reverse=True)]


def _note_defaults(s: "Session") -> dict:
    """자동값을 끼운 칸별 기본값. 빈 칸에만 쓰인다."""
    auto = _note_auto(s)
    # "이전 차수 값 그대로" — 개월을 다시 세지 않고 직전 줄을 그대로 쓴다.
    # 실측에서 App. Period 가 여러 차수에 걸쳐 `9 month(24.09.26, MARPE)` 로
    # 멈춰 있던 경우가 이것이다 (장치를 뗀 시점에 고정).
    keep_line = {}
    for k, label in PERIOD_KEYS.items():
        if not s.period_keep.get(k):
            continue
        last = (s.period_hist.get(k) or {}).get("last") or ""
        if last.startswith(label):
            keep_line[f"{k}_period"] = last[len(label):].lstrip(": ").strip()
    out = {}
    for f in cfg.notes.fields:
        if f.key in keep_line:
            out[f.key] = keep_line[f.key]
            continue
        tmpl = getattr(f, "default", "") or ""
        if not tmpl:
            continue
        try:
            v = tmpl.format(**auto)
        except (KeyError, IndexError):
            continue
        if v.strip():
            out[f.key] = v
    return out


def _note_values(s: "Session") -> dict:
    """실제로 서식에 들어갈 값 = 기본값 위에 사용자가 고친 값을 덮은 것."""
    v = _note_defaults(s)
    v.update({k: t for k, t in s.note_fields.items()})
    return v


def _note_templates(s: "Session") -> dict[str, str]:
    """이 차수에 쓸 박스별 서식 = 설정값 위에 세션에서 고친 것을 덮은 것."""
    t = dict(cfg.notes.boxes)
    t.update(s.note_templates)
    return t


def _note_text(s: "Session") -> dict[str, str]:
    """박스별 최종 텍스트 = 서식 결과 위에 사람이 통째로 고쳐 쓴 것을 덮은 것.

    날짜 칸(NOTE_DATE)만 서식이 아니라 차수 라벨에서 온다 — 원래 커밋할 때
    `_write_visit_label` 이 쓰던 값이다. 화면에도 같이 내보내서 네 칸을 한 자리에서
    보고 고칠 수 있게 한다.
    """
    out = _render_notes(_note_values(s), _note_templates(s))
    out.setdefault(CD.NOTE_DATE, _note_auto(s)["visit_label"])
    out.update({k: v for k, v in s.note_overrides.items()})
    return out


def _notes_json(s: "Session") -> dict:
    info_no, prefixes, info_boxes = _info_page(s.tpl)
    return {
        # 기간별 기준일 목록·직전값·현재 선택. 화면이 체크박스들을 그린다.
        # today = 이 차수의 날짜(촬영일) — 기준일 후보 목록의 "이 차수" 항목이다.
        "periods": {
            k: {"dates": (s.period_hist.get(k) or {}).get("dates", []),
                "options": _period_options(s, k),
                "last": (s.period_hist.get(k) or {}).get("last") or "",
                "start": s.period_start.get(k, ""),
                "keep": bool(s.period_keep.get(k)),
                "today": (_photo_date(s) or datetime.now())
                         .strftime(cfg.ppt.info_date_format)}
            for k in PERIOD_KEYS},
        "fields": [f.model_dump() for f in cfg.notes.fields],
        "values": _note_values(s),
        "edited": dict(s.note_fields),      # 사람이 직접 고친 칸만
        "auto": _note_auto(s),
        "defaults": _note_defaults(s),
        "order": CD.NOTE_ORDER,             # 화면에 붙는 ①~⑤ 번호 순서
        "layout": s.tpl.note_boxes,               # 양식에서 읽은 칸 위치(cm)+글꼴
        "overrides": dict(s.note_overrides),
        "templates": _note_templates(s),    # 지금 쓰이는 서식
        "templates_default": dict(cfg.notes.boxes),
        # 양식이 아니라 **이 덱**의 크기다 — 화면이 실제 슬라이드를 그려야 한다
        "slide": {"w": round(s.slide_cm[0], 3), "h": round(s.slide_cm[1], 3)},
        # 직전 차수 슬라이드의 선 — 설정이 '복사 안 함' 이면 따라오지 않으므로 안 낸다
        "prev_lines": ([] if _copy_shapes() == "none"
                       else list(getattr(s, "prev_lines", []) or [])),
        "preview": _note_text(s),
        # 사용자가 만든 양식의 글에 들어갈 값 — 화면이 바탕을 그릴 때 쓴다
        **({"tokens": text_values(s.tpl, _session_values(s, (_photo_date(s) or datetime.now())
                                                         .strftime(cfg.ppt.info_date_format)))}
           if s.tpl.made else {}),
        # 줄 끝 괄호(날짜)를 작게 쓰는 크기. 화면 오버레이도 같은 규칙을 써야
        # 슬라이드에서 보일 모습과 어긋나지 않는다.
        "date_pt": cfg.notes.date_pt,
        "date_pt_except": list(cfg.notes.date_pt_except),
        # 박스별로 그 박스를 채우는 칸 이름 — 판 위 박스를 누르면 이 칸들만
        # 오른쪽에 띄운다. 서식({칸이름})을 사람이 읽을 필요가 없게 하려는 것이다.
        "box_fields": {box: _FIELD_RE.findall(tpl)
                       for box, tpl in _note_templates(s).items()},
        # 양식 첫 장(환자정보). 초진 덱을 만들 때만 쓴다.
        "patient_info": {
            "enabled": bool(prefixes and s.mode == "first"),
            "slide": info_no,
            "boxes": info_boxes,              # 양식에서 읽은 자리(cm)+글꼴
            "preview": _info_preview(s),      # 확정 뒤에 적힐 글
            "fields": (_asked_on(s.tpl, info_no) if s.tpl.made else
                       [f.key for f in cfg.notes.fields if f.group == "patient"]),
        },
    }


# ── 환자정보 슬라이드 (양식 첫 장) ────────────────────────────────────────────
_PAREN_GROUP = re.compile(r"\(([^()]*)\)")


def _render_info_line(tpl: str, fields: dict[str, str]) -> str:
    """머리말 뒤에 올 글을 만든다. 빈 칸이 만든 껍데기는 걷어낸다.

    "( {sex}/{age} )" 처럼 괄호로 묶인 곳은 그 안의 칸이 **모두** 비면 괄호째
    사라지고, 한쪽만 비면 남은 구분자(`/`)만 정리한다 — "(M/)" 같은 자국을
    슬라이드에 남기지 않기 위한 것이다.
    """
    def group(m):
        inner = _FIELD_RE.sub(lambda x: (fields.get(x.group(1)) or "").strip(), m.group(1))
        inner = re.sub(r"\s*/\s*", "/", inner).strip(" /")
        return f"({inner})" if inner else ""

    out = _PAREN_GROUP.sub(group, tpl)
    out = _FIELD_RE.sub(lambda m: (fields.get(m.group(1)) or "").strip(), out)
    return re.sub(r"[ \t]{2,}", " ", out).rstrip()


def _info_fields(s: "Session") -> dict[str, str]:
    """환자정보 줄이 쓸 수 있는 값 = 노트 칸 + 환자를 고를 때 이미 받은 식별자.

    폴더명에서 못 얻은 식별자(빈 값)는 덮어쓰지 않는다 — 병원번호가 폴더명에
    없는 환자는 노트의 병원번호 칸에 사람이 적은 값이 슬라이드로 간다.
    """
    ids = {"name": s.ids.name, "hospital_id": s.ids.hospital_id,
           "ortho_id": s.ids.ortho_id}
    return {**_note_values(s), **{k: v for k, v in ids.items() if v}}


def _info_preview(s: "Session") -> dict[str, str]:
    """확정 뒤 첫 장의 각 텍스트 박스가 갖게 될 글. 화면에 그대로 얹는다.

    `case_deck.fill_prefixed_lines` 와 **같은 규칙**으로 만든다 — 머리말이 처음
    나온 줄만, 그 줄이 쓰는 칸이 다 비면 손대지 않고. 규칙이 갈라지면 화면에서
    본 것과 슬라이드에 적히는 것이 달라진다.
    """
    fields = _info_fields(s)
    _no, prefixes, boxes = _info_page(s.tpl)
    out: dict[str, str] = {}
    for name, box in boxes.items():
        used: set[str] = set()
        lines = []
        for ln in box["text"].split("\n"):
            head = next((h for h in prefixes
                         if h not in used and ln.strip().startswith(h)), None)
            tpl = prefixes.get(head) if head else None
            keys = _FIELD_RE.findall(tpl) if tpl else []
            if head is None or (keys and not any((fields.get(k) or "").strip() for k in keys)):
                lines.append(ln)                     # 양식 그대로
            else:
                used.add(head)
                lines.append(head + _render_info_line(tpl, fields))
        out[name] = "\n".join(lines)
    return out


def _fill_patient_info(deck: dict, s: "Session") -> dict[str, str]:
    """머리말이 있는 줄(환자정보 등)을 이 환자의 값으로 채운다. 반환: 채운 줄."""
    fields = _info_fields(s)
    done = {}
    for no, prefixes in s.tpl.prefixes.items():
        if no not in deck:
            continue
        filled = {}
        for head, tpl in prefixes.items():
            # 그 줄이 쓰는 칸이 모두 비면 손대지 않는다 — 양식의 안내 문구를 지우면
            # 사람이 나중에 무엇을 적어야 할 자리인지 알 수 없게 된다.
            keys = _FIELD_RE.findall(tpl)
            if keys and not any((fields.get(k) or "").strip() for k in keys):
                continue
            filled[head] = _render_info_line(tpl, fields)
        done.update(CD.fill_prefixed_lines(deck[no], filled))
    return done


def _letterbox_color() -> str:
    """회전·축소로 드러나는 빈 자리를 채울 색 (RGB hex, '#' 없이).

    화면 캔버스·저장되는 JPG·PPT 배경판이 **같은 값**을 봐야 한다. 셋이 갈리면
    검수 화면에서 본 모습과 결과물이 달라진다. 설정이 없으면 config 기본값.
    """
    v = _setting("letterbox_color")
    if isinstance(v, str) and re.fullmatch(r"[0-9A-Fa-f]{6}", v):
        return v.upper()
    return cfg.geometry.letterbox_color


def _small_pt(box: str) -> float | None:
    """그 박스에서 줄 끝 괄호를 작게 쓸 크기. 줄이지 않는 박스면 None.

    날짜 칸의 "(초진 A)" 는 날짜가 아니라 차수 표시다 — 작게 쓰면 안 된다.
    """
    if box in cfg.notes.date_pt_except:
        return None
    return cfg.notes.date_pt or None


def _write_visit_label(slide, text: str, style: dict | None = None,
                       pin: bool = True, tpl=None) -> None:
    """
    이번 차수를 슬라이드에 적는다.

    십자뷰 한 장짜리 PPT는 INFO_BOX에, 케이스 덱은 양식의 날짜 박스(NOTE_DATE)에
    적힌다. 어느 쪽이 있든 한 곳에만 쓴다.

    위치와 색은 양식의 날짜 칸으로 고정한다 — 사람이 만든 PPT 의 박스는 자리가
    제각각이라 초진과 재진이 어긋나 보였다.
    """
    at = (tpl or TPL).note_boxes.get(CD.NOTE_DATE) or {"x": 0.40, "y": 0.40, "color": "FFFFFF"}
    for name in (cfg.ppt.info_box_name, CD.NOTE_DATE):
        if CD.set_note_text(slide, name, text):
            if style:   # 수제 PPT 상속 — 원본 라벨 박스의 자리·폰트를 따른다
                CD.style_note_box(slide, name, style)
            elif pin:   # 통째 복사 상속이면 원본 자리를 지킨다 — 고정하지 않는다
                CD.pin_shape(slide, name, at["x"], at["y"])
                # 템플릿 라벨은 색이 테마(bg1)라 수제 테마에서 검정이 될 수 있다
                CD.force_run_color(slide, name, at["color"])
            return


# 십자뷰에서 맨 위로 올릴 자리. 수제 덱은 사진끼리 조금씩 겹치는데, 그 겹침에서
# 정면이 가려지면 십자뷰의 중심이 상하는 것이라 정면을 위에 둔다.
Z_TOP_SLOT = "SLOT_FRONT"

PPC = cfg.geometry.render_px_per_cm


@contextlib.asynccontextmanager
async def _lifespan(_app: FastAPI):
    """청소 스레드는 서버 수명과 함께 산다. TestClient를 컨텍스트 없이 쓰면 뜨지 않는다."""
    _log_framer()
    _apply_note_sizes()                        # 설정된 노트 글자 크기 반영
    # 아이콘 이름이 바뀌었으면 바로가기를 수리한다. powershell 을 띄우는 일이라
    # 기동을 붙잡지 않게 옆으로 보낸다 — 서버가 뜨는 것과 아무 상관이 없다.
    # **테스트에서는 띄우지 않는다**: 설정 파일에 쓰는 스레드라, 테스트가 경로를
    # 바꿔치기했다 되돌리는 사이에 돌면 진짜 설정을 건드린다. 느리기도 하다.
    if "pytest" not in sys.modules:
        threading.Thread(target=_repair_shortcut_icon, daemon=True).start()
        # 정합 모델(291MB)은 뒤에서 올린다 — 화면이 먼저 뜬다. 첫 정합이 그보다 빠르면
        # `_load` 의 잠금에서 기다린다. 실패해도 정합만 건너뛰고 프레이밍 모델이 받는다.
        threading.Thread(target=Reg.warmup, daemon=True).start()
    _prune_ppt_choice()
    stop = threading.Event()
    threading.Thread(target=_sweeper_loop, args=(stop,), daemon=True).start()
    yield
    stop.set()


def _prune_ppt_choice() -> None:
    """기억해 둔 덱 선택 중 **폴더가 사라진 항목**을 지운다.

    열쇠는 환자 폴더의 전체 경로다. 옮기거나 지운 폴더, 예전 수동 테스트의 임시
    경로가 그대로 남아 표가 자라기만 했다. 옛 형식(폴더 이름만)은 등록된 저장
    위치 어디에도 그 이름이 없을 때만 지운다.
    """
    d = _read_settings()                 # 살피는 동안은 잠그지 않는다 — 안 붙은 공유 폴더는 답이 느리다
    choice = d.get("ppt_choice")
    if not isinstance(choice, dict) or not choice:
        return
    roots = [Path(p) for p in [*(d.get("roots") or []), d.get("root") or ""] if p]
    live_roots = [r for r in roots if r.is_dir()]
    dead = set()
    for k in choice:
        p = Path(k)
        if p.is_absolute():
            # **닿는** 저장 위치 아래인데 폴더가 없을 때만 지운다. 안 꽂힌 외장 드라이브
            # · 안 붙은 공유 폴더는 그 루트째 안 보이므로 여기 걸리지 않고 남는다.
            # 어느 저장 위치 아래도 아닌 열쇠(옛 임시 경로)는 쓰일 길이 없어 지운다.
            under = [r for r in roots if r == p.parent or r in p.parents]
            if not under:
                alive = False
            elif any(r in live_roots for r in under):
                alive = p.is_dir()
            else:
                alive = True            # 루트째 안 보인다 — 드라이브를 꽂으면 다시 쓰인다
        else:
            alive = any((r / k).is_dir() for r in live_roots) or not live_roots
        if not alive:
            dead.add(k)
    if not dead:
        return
    try:
        with _edit_settings() as d:
            d["ppt_choice"] = {k: v for k, v in (d.get("ppt_choice") or {}).items() if k not in dead}
        print(f"[설정] 사라진 폴더의 PPT 선택 {len(dead)}건을 정리했습니다.")
    except OSError:
        pass


def _log_framer() -> None:
    """자동 프레이밍 모델 상태를 기동 로그에 한 번 찍는다."""
    if framer is None:
        print("[프레이밍] 모델 없음 — 초진은 cover-fit(회전 0, 중심)으로 놓입니다.")
        return
    n = {len(v) for v in framer.files.values()}
    kind = "배포본" if n == {1} else f"fold {max(n)}개 앙상블"
    print(f"[프레이밍] {framer.meta.get('tag')} / {kind} / "
          f"{framer.iw}x{framer.ih} / 클래스 {len(framer.files)}개")
    ph = framer.placeholder
    if ph:
        print(f"  ⚠ 임시 대역 모델입니다 — {ph.get('reason')}")
        print(f"    {ph.get('risk')}")
        print(f"    교체: {ph.get('replace_with')}")


app = FastAPI(title="교정과 사진 자동화", lifespan=_lifespan)


@app.exception_handler(Exception)
def _unhandled(request, exc):
    """처리하지 못한 예외를 **화면에 그대로 적어 보낸다.**

    이 핸들러가 없으면 Starlette 이 평문 "Internal Server Error" 를 보내고, 화면은
    그걸 JSON 으로 읽으려다 `Unexpected token 'I'` 라는 정체불명의 말을 띄운다 —
    사진을 올리다 그 말을 본 사람이 있었다. 서버 창을 못 보는 사람(외래에서 쓰는
    사람 대부분이다)에게는 그게 곧 "원인을 알 길이 없음" 이다. 무엇이 어디서
    터졌는지 화면에 적어 주면 스크린샷 한 장으로 끝난다.

    감사 로그에도 남긴다 — 화면은 닫히면 사라지지만 기록은 남아야 한다. 다만
    로그를 쓰다 또 터지면(외장 드라이브가 빠진 경우가 그렇다) 오류를 알리는
    일 자체가 무너지므로, 기록 실패는 삼킨다.

    되던지지 않아도 된다. Starlette 이 이 응답을 보낸 **뒤** 예외를 다시 올려서
    서버 창에는 전체 트레이스백이 종전대로 찍힌다.
    """
    tb = traceback.format_exception(type(exc), exc, exc.__traceback__)
    head = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    # **우리 코드의 프레임만** 남긴다. 그대로 두면 uvicorn·anyio 의 속사정이 화면의
    # 몇 줄을 다 먹고, 정작 어느 파일 몇 줄에서 터졌는지가 밀려 나간다.
    frames = [f for f in traceback.extract_tb(exc.__traceback__)
              if "site-packages" not in f.filename]
    where = ""
    if frames:                                   # 마지막 = 실제로 터진 우리 줄
        last = frames[-1]
        where = f" ({Path(last.filename).name}:{last.lineno} {last.name})"
    try:
        S.append_audit(LOG_FILE, {"event": "unhandled_error",
                                  "path": str(request.url.path),
                                  "error": head, "trace": "".join(tb)[-4000:]})
    except Exception:                            # noqa: BLE001 — 기록 실패로 알림을 막지 않는다
        pass
    return JSONResponse(status_code=500, content={
        "detail": f"처리하지 못한 오류 — {head}{where}",
        # 화면에 붙일 꼬리. 전체는 서버 창과 감사 로그에 있다. 우리 프레임이
        # 하나도 없으면(라이브러리 안에서만 터진 경우) 원본 꼬리로 물러선다.
        "trace": ((("".join(traceback.format_list(frames[-3:])).rstrip()
                    + "\n" + head) if frames else "".join(tb[-4:]).rstrip())[-1500:]),
    })

SESSIONS: dict[str, "Session"] = {}
# 환자 루트는 실행 중에 바뀔 수 있다(Setup의 '저장 위치 변경').
# config.yaml은 기본값, settings.json이 있으면 그쪽이 이긴다 — 주석 달린 YAML을
# 프로그램이 다시 쓰면 형식이 망가지므로 사용자 선택은 별도 파일에 둔다.
# **설정은 프로그램 폴더 안**, **환자 자료는 밖**. 둘은 성격이 다르다:
#
#     settings.json   프로그램 설정. 잃어도 저장 위치를 한 번 다시 고르면 끝이고,
#                     안에 있으면 폴더를 옮길 때 따라간다. `.gitignore` 에 있어
#                     `git pull` 이 안 건드린다
#     환자 자료        의료 기록. 저장소에 실수로 들어가면 이력에서 못 지우고,
#                     `git clean -xfd` 한 줄에 사라진다. 밖이어야 한다
PROGRAM_DIR = BACKEND_DIR.parents[1]
SETTINGS_FILE = PROGRAM_DIR / "settings.json"


def _patient_files(d: Path) -> list[Path]:
    """환자 폴더의 파일들 — 두 단계 하위 폴더까지.

    사진 파일을 열지는 않는다. 이 목록의 용도는 둘뿐이다: 폴더 내용을 화면에
    그대로 보여주는 것, 그리고 하위 폴더에 있어도 PPT 를 찾아내는 것.
    """

    def walk(base: Path, depth: int, out: list[Path]) -> None:
        # scandir 은 폴더를 한 번 읽으면서 파일/폴더 구분까지 함께 받아 온다.
        # iterdir + is_dir() 은 항목마다 서버에 한 번 더 묻는 셈이라, 공유 폴더나
        # 외장 드라이브에서 사진 수백 장이 그대로 대기 시간이 됐다.
        try:
            it = os.scandir(base)
        except OSError:
            return
        with it:
            rows = sorted(it, key=lambda e: e.name.lower())
        for e in rows:
            if e.name.startswith("."):
                continue
            try:
                if e.is_dir():
                    if depth < 2:
                        walk(Path(e.path), depth + 1, out)
                elif e.is_file():
                    out.append(Path(e.path))
            except OSError:                 # 훑는 도중 사라진 항목
                continue

    out: list[Path] = []
    walk(d, 0, out)
    return out


def _patient_ppts(d: Path, ortho_id: str = "") -> list[Path]:
    """환자 폴더의 **PPT 파일만** — 두 단계 하위 폴더까지.

    목록 화면이 이 폴더에서 알아야 하는 것은 "어느 덱에 이어붙일까" 하나뿐인데,
    예전에는 그걸 알아내려고 사진까지 전부 훑었다. 사진 쪽은 세어 봐야 쓰이지도
    않는다 — 차수 이력의 출처는 PPT 라벨뿐이다.

    이 앱이 만든 사진 폴더(`{교정번호}_차수`, `..._raw`)에는 덱이 있을 수 없으니
    들어가지 않는다. `~$` 임시 파일은 남긴다 — 왜 안 붙는지 알려 줄 재료다.
    """
    skip = f"{ortho_id}_" if ortho_id else None
    out: list[Path] = []

    def walk(base: Path, depth: int) -> None:
        try:
            it = os.scandir(base)
        except OSError:
            return
        with it:
            rows = list(it)
        for e in rows:
            if e.name.startswith("."):
                continue
            try:
                if e.is_dir():
                    if depth < 2 and not (skip and e.name.startswith(skip)):
                        walk(Path(e.path), depth + 1)
                elif e.name.lower().endswith(DECK_EXT):
                    out.append(Path(e.path))
            except OSError:
                continue

    walk(d, 0)
    return sorted(out, key=lambda p: p.name.lower())


LEGACY_SETTINGS = Path.home() / "ortho-webapp" / "settings.json"


_SETTINGS_LOCK = threading.RLock()


# 요청 하나가 도는 동안의 설정 사본 — 환자 목록이 폴더마다 파일을 다시 읽지 않게
_SETTINGS_SNAP: contextvars.ContextVar = contextvars.ContextVar("settings_snap", default=None)


def _read_settings(path: Path | None = None) -> dict:
    """settings.json 전체. 파일이 없거나 깨졌으면 {}."""
    snap = _SETTINGS_SNAP.get()
    if path is None and snap is not None:
        return snap
    with _SETTINGS_LOCK:                 # 쓰는 도중의 반쪽 파일을 읽지 않는다
        try:
            d = json.loads((path or SETTINGS_FILE).read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception:                               # noqa: BLE001
            return {}


def _setting(key: str, default=None):
    """settings.json 의 값 하나. 파일이 없거나 깨졌으면 기본값."""
    return _read_settings().get(key, default)


def _setting_in(key: str, allowed: tuple, default: str) -> str:
    """정해진 낱말 가운데 하나인 설정. 다른 값이 적혀 있으면 기본값."""
    v = _setting(key)
    return v if v in allowed else default


@contextlib.contextmanager
def _edit_settings():
    """settings.json 을 읽고 → 고치고 → 쓴다. **쓰는 길은 이것 하나뿐이다.**

    **경로를 한 번만 붙잡는다.** SETTINGS_FILE 은 모듈 전역이라 읽을 때와 쓸 때
    각각 다시 참조하면, 그 사이에 값이 바뀌었을 때 *A 에서 읽어 B 에 쓰는* 일이
    생긴다. 실제로 테스트가 이 전역을 임시 경로로 바꿔치기하는 동안 기동
    스레드가 저장을 돌아, 빈 dict 를 진짜 설정 파일에 덮어써 저장 위치와 이름
    양식이 통째로 날아갔다. 두 요청이 함께 고쳐도 서로를 지우지 않게 잠근다.

    본문이 예외를 내거나 바뀐 것이 없으면 쓰지 않는다. 쓰기 실패(OSError)는 부르는
    쪽이 정한다.
    """
    with _SETTINGS_LOCK:
        path = SETTINGS_FILE
        d = _read_settings(path)
        before = json.dumps(d, sort_keys=True)
        yield d
        if json.dumps(d, sort_keys=True) != before:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


def _save_setting(key: str, value) -> None:
    """값 하나만 얹는다 — **있던 설정을 지우지 않는다.**

    예전에 저장 위치를 통째 덮어써서 이름 양식·개인화가 전부 날아간 적이 있다.
    읽고, 고칠 항목만 바꾸고, 다시 쓴다.
    """
    try:
        with _edit_settings() as d:
            d[key] = value
    except OSError:
        pass


def _months_unit() -> str:
    """개월 표기 단위 — "int" 또는 "half".

    실측 기록이 `12.5 month` 처럼 반달을 쓴다. 사람마다 관행이 달라 고르게 하되,
    **`settings.json`(설치본 공용)** 에 둔다 — 브라우저마다 다르면 한 환자 PPT 안에서
    표기가 섞인다.
    """
    return _setting_in("months_unit", ("int", "half"), "int")


def _raw_dir() -> str:
    """원본 사본을 남길까, 남긴다면 어디에 — "none" | "visit" | "flat". 기본 "none".

    환자 폴더에는 슬라이드에 실린 그대로(잘린 사진)가 간다 — 폴더와 PPT 가 다른
    그림이면 나중에 어느 쪽이 진짜인지 다투게 된다. 원본은 켤 때만 함께 남는다.

    "visit" 은 완성본 폴더 옆(`교정번호_차수_raw/`), "flat" 은 환자 폴더에 바로다.
    낱개로 둬도 이름 뒤에 `_raw` 가 붙어 있어 완성본과 헷갈리지 않는다.
    **"none" 이면 원본은 어디에도 남지 않는다** — 확정과 함께 업로드 임시본이
    지워지고, 잘라낸 영역은 되돌릴 수 없다.

    예전 설치본은 이 설정을 켜고 끄는 스위치 하나(`save_raw`)로만 갖고 있었다.
    그 값이 남아 있으면 켜져 있던 쪽을 차수 폴더로 읽는다 — 새 버전을 얹었다고
    원본이 갑자기 사라지거나 생기면 안 된다.
    """
    d = _read_settings()
    v = d.get("raw_dir")
    if v in ("none", "visit", "flat"):
        return v
    return "visit" if d.get("save_raw") else "none"


def _save_raw() -> bool:
    """원본을 함께 남기나. **어디에** 남기는지는 `_raw_dir`."""
    return _raw_dir() != "none"


# ── 반전 기본값 (Fastest Lap) ────────────────────────────────────────────────
# 본편은 반전을 **자리**로 정한다(config.flip_v_slots) — 교합면 슬롯은 늘 뒤집는다.
# Fastest Lap 은 그럴 수 없다: 기준 사진이 사람이 떨어뜨린 것이라 이미 뒤집힌
# 완성본일 수도, 안 뒤집힌 원본일 수도 있다. 그래서 풀×카테고리 표를 기본값으로
# 두고 사람이 사진마다 고칠 수 있게 한다.
FLIP_DEFAULTS = {"cur": {"IO_UPPER": True, "IO_LOWER": True}, "ref": {}}
FLIP_CLASSES = [c for c in cfg.classes if c != "OTHERS"]


def _flip_defaults() -> dict:
    saved = _setting("flip_defaults") or {}
    out = {}
    for pool in ("ref", "cur"):
        base = dict(FLIP_DEFAULTS.get(pool, {}))
        got = saved.get(pool)
        if isinstance(got, dict):
            base = {k: bool(v) for k, v in got.items() if k in FLIP_CLASSES}
        out[pool] = base
    return out


def _photo_dir() -> str:
    """사진을 차수 폴더에 넣을까, 환자 폴더에 바로 둘까 — "visit" | "flat".

    기본은 차수 폴더다(`교정번호_차수/`, 원본은 `교정번호_차수_raw/`). 한 환자
    폴더에 차수가 쌓여도 한 차수를 통째로 집어 옮기거나 보낼 수 있다.

    낱개로 두는 쪽("flat")도 고를 수 있다. 사진 이름에 차수가 이미 들어 있어
    (`12345_B (1).jpg`) 폴더가 없어도 차수끼리 덮어쓰지 않는다. 폴더를 열면
    바로 사진이 보이길 바라는 사람이 있어 설정으로 뒀다.

    **다음 확정부터** 적용된다 — 이미 저장한 사진은 옮기지 않는다. 어차피 이
    프로그램은 사진을 읽어 차수를 세지 않는다(차수는 PPT 라벨이 진실이다).
    """
    return _setting_in("photo_dir", ("visit", "flat"), "visit")


def _saved_roots() -> list[str]:
    """등록해 둔 저장 위치들. 현재 위치가 목록에 없으면 앞에 끼워 돌려준다."""
    d = _read_settings()
    out: list[str] = []
    for p in [*(d.get("roots") or []), d.get("root") or ""]:
        if isinstance(p, str) and p and p not in out:
            out.append(p)
    return out


def _write_roots(paths: list[str], current: str) -> None:
    """목록과 현재 위치를 저장한다. 다른 설정은 건드리지 않는다."""
    with _edit_settings() as d:
        d["roots"] = [p for p in paths if p]
        d["root"] = current


def _switch_root(p: Path) -> None:
    """현재 저장 위치를 바꾼다 — **함께 움직여야 하는 것들을 한자리에서**.

    감사 로그가 특히 그렇다. 예전에는 시작할 때 한 번 정해져서 위치를 바꿔도
    따라가지 않았고, 저장 위치가 여럿이면 A 자료의 기록이 B 에 쌓인다.
    열려 있던 세션은 옛 경로를 가리키므로 임시 업로드까지 함께 버린다.
    """
    global ROOT, SESS_ROOT, LOG_FILE
    for s in list(SESSIONS.values()):
        discard_session(s)
    ROOT = p.resolve()
    SESS_ROOT = ROOT / "_sessions_tmp"
    SESS_ROOT.mkdir(parents=True, exist_ok=True)
    if not cfg.paths.log_file:              # config 가 정한 자리가 있으면 그대로 둔다
        LOG_FILE = ROOT / "_audit_log.jsonl"
    _VISITS_CACHE.clear()
    _PV_CACHE.clear()


def _default_root() -> Path:
    r"""첫 실행에서 제시할 저장 위치.

    **프로그램 폴더 옆**이 기본이다 — 눈에 띄고, 프로그램을 어디에 깔든 말이 된다
    (`D:\tools\ortho` → `D:\tools\ortho_data`). 다만 `Program Files` 처럼 쓸 수
    없는 자리면 홈 폴더로 물러난다. 사용자가 첫 화면에서 확인·변경한다.

    독스트링에 Windows 경로가 들어가므로 **raw 문자열**이어야 한다. 안 그러면
    `\t` 가 탭이 되고 `\o` 는 잘못된 이스케이프라 파이썬 3.12+ 에서 경고가 난다.
    """
    sib = PROGRAM_DIR.parent / (PROGRAM_DIR.name + "_data")
    try:
        sib.mkdir(parents=True, exist_ok=True)
        probe = sib / ".write_test"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
        return sib
    except OSError:
        return Path.home() / "ortho-webapp" / "data"


def _saved_root_str() -> str:
    """설정에 적힌 저장 위치 — **있는지는 보지 않는다.**

    외장 드라이브에 환자 폴더를 둔 설치본이 있다. 드라이브를 빼면 그 경로는
    잠깐 사라질 뿐 잘못된 설정이 아니다. "아직 안 골랐다" 와 "골라 뒀는데 지금
    닿지 않는다" 를 가르려면 존재 여부를 빼고 읽는 길이 하나 필요하다.
    """
    return _setting("root") or ""


def _saved_root() -> Path | None:
    """사용자가 고른 저장 위치. 없으면 config.yaml 기본값이 쓰인다.

    예전 설치본은 `webapp/settings.json` 에 뒀다 — 있으면 한 번만 옮긴다.
    """
    # 예전 설치본은 홈 폴더에 뒀다 — 있으면 한 번만 옮긴다
    if not SETTINGS_FILE.exists() and LEGACY_SETTINGS.exists():
        try:
            SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
            SETTINGS_FILE.write_text(LEGACY_SETTINGS.read_text(encoding="utf-8"),
                                     encoding="utf-8")
            LEGACY_SETTINGS.rename(LEGACY_SETTINGS.with_suffix(".json.migrated"))
        except Exception:                              # noqa: BLE001
            pass
    try:
        p = _setting("root")
        return Path(p).expanduser().resolve() if p and Path(p).expanduser().is_dir() else None
    except Exception:
        return None


# 사용자가 고른 값 > config.yaml 이 비었으면 계산된 기본값 > config.yaml
ROOT = _saved_root() or (_default_root() if not cfg.paths.root
                         else Path(cfg.resolve(cfg.paths.root)).resolve())
# 이력 로그는 환자 루트와 함께 둔다 — 기록물이라 같이 백업돼야 한다
LOG_FILE = (Path(cfg.resolve(cfg.paths.log_file)) if cfg.paths.log_file
            else ROOT / "_audit_log.jsonl")
SESS_ROOT = ROOT / "_sessions_tmp"
SESS_ROOT.mkdir(parents=True, exist_ok=True)

# ── 임시 업로드 보관 기한 ─────────────────────────────────────────────────────
# 확정 전 업로드 원본은 _sessions_tmp/<세션id>/ 에만 있다. 브라우저를 그냥 닫거나
# 서버가 재시작되면 이 폴더는 주인 없이 남는다. 정책은 하나로 둔다:
# "확정되지 않은 임시 업로드는 최대 48시간 보관한다."
SESSION_TTL = 48 * 3600      # 마지막 요청 이후 이만큼 지나면 세션을 버린다
SWEEP_INTERVAL = 600         # 청소 주기(초)


# ── 세션 모델 ─────────────────────────────────────────────────────────────────
class Photo:
    def __init__(self, pid, path, w, h):
        self.id = pid
        self.path = Path(path)
        self.w, self.h = w, h
        self.orig_name = None
        self.label = None
        self.confidence = 0.0
        self.probs = {}
        # 어느 풀에서 온 사진인가 — 'cur'(오늘 찍은 것) | 'ref'(정합용 기준).
        # 'ref' 는 Fastest Lap 모드에서만 생긴다.
        self.pool = "cur"
        # 사람이 ↕ 로 직접 뒤집었나. 그러면 분류가 바뀌어도 기본값이 덮지 않는다.
        self.flip_user = False
        self.slot = None           # 배정된 슬롯(SLOT_*) 또는 'FACE' 또는 None
        # 교합면은 사용자가 상하반전된 화면에서 본다(config.flip_v_slots). 원본
        # 파일과 PPT 안의 이미지는 그대로 두고 표시만 뒤집으므로, editor 값도
        # **뒤집힌 화면 기준**으로 들고 있다. 슬롯이 바뀌면 _put 이 환산한다.
        self.flip_v = False
        # 밝기(감마) 눈금 -50~+50, 0 이 원본. **사진에 달린 값**이다 — 창이 아니라
        # 사진의 성질이라, 같은 사진이 여러 자리에 들어가면(파생 자리 10·11) 자동으로
        # 같은 밝기가 된다. EditorState 는 기하 전용이라 여기에 섞지 않는다.
        self.brightness = 0.0
        self.editor = EditorState()  # 현재 배치(편집기 값, flip_v면 반전 화면 기준)
        # **initial-fit** — 자동으로 잡아 준 첫 구도. 재진이면 차수 간 정합 결과,
        # 초진이면 프레이밍 모델의 예측이고, 둘 다 못 쓰면 cover-fit 이다.
        # 사람이 손으로 만진 뒤 '되돌리기'가 돌아갈 자리라, editor 와 달리
        # **조작으로 바뀌지 않는다** — _frame 이 다시 계산할 때만 갱신된다.
        self.editor0 = EditorState()
        self.ref_visit = None      # 정합에 채택된 기준 차수
        self.badge = "ok"          # ok | low | manual | missing
        self.taken_at = None       # EXIF 촬영시각, 서브초 있으면 microsecond까지
        self.exif_seq = None       # EXIF ImageNumber (대개 없다)
        self.small = None          # 분류용 224 축소본 — 올릴 때 한 번 푼 김에 만든다
        # 이 배치가 어디서 왔는가: model=프레이밍 예측, registration=차수 간 정합,
        # cover=예측을 기각하고 cover-fit, None=모델 없음(종전 동작)
        self.framing = None
        self.framing_note = None   # 기각 사유 등 (검수화면 툴팁용)


class Session:
    def __init__(self, mode, ids, visit):
        self.id = uuid.uuid4().hex[:12]
        self.mode = mode           # 'first' | 'revisit'
        self.ids = ids             # naming.Identifiers
        self.visit = visit         # 이번 차수 알파벳
        self.tmp = SESS_ROOT / self.id
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.touched = time.time()   # 마지막 요청 시각 — 청소 기준
        # 도는 중인 정합 · 확정 저장 수와, 그 사이 온 "닫아 달라" (_hold · discard_session)
        self.busy_ops = 0
        self.opened = time.time()                         # 이 작업을 연 때 (_SAVED 와 견준다)
        self.close_requested = False
        # 재진: 이전 덱에서 읽어 이어 쓰는 것 — 라벨 지문 · 글꼴 · 상자 통째 복사본
        self.label_fp = self.label_style = self.status_style = None
        self.inherit_sp: dict = {}
        self.insert_after: int | None = None              # 사람이 고른 삽입 자리(n 번 장 뒤)
        self.preview_n = 0                                # PPT 로 미리 보기를 누른 횟수

        self.photos: list[Photo] = []
        # 상자 = 순서 있는 목록. 0번이 대표(슬라이드에 들어가고 (1)~(5) 이름을 받음).
        # 나머지는 같은 자리의 추가 촬영본으로 파일만 저장된다.
        self.bins: dict[str, list[str]] = {}   # 'SLOT_*'|'FACE' -> [photo_id]
        # Fastest Lap 모드 — 덱을 **읽되 쓰지 않고** 사진만 저장한다.
        self.fast = False
        # 환자를 고르지 않고 진행할 때 쓰는 두 칸. 그때는 `ids`·`visit`·
        # `patient_dir` 이 전부 비어 있고, 저장 루트 아래 이 폴더로 간다.
        # 환자를 골랐으면 둘 다 비어 있고 환자 폴더 쪽이 진실이다.
        self.folder = ""
        self.prefix = ""
        # 기준 풀의 상자. 'cur' 풀은 위 `bins` 를 그대로 쓴다 — 본편과 같은
        # 자리라 검수·저장 경로가 한 줄도 안 바뀌고 그대로 돈다.
        self.ref_bins: dict[str, list[str]] = {}
        # 슬롯별 기준영상을 **무엇으로** 구웠나 — (사진, 반전). 그대로면 안 굽는다.
        self.ref_src: dict[str, tuple] = {}
        # 얼굴은 자리가 아니라 사진 단위 — pid -> 계산 당시 반전값
        self.face_framed: dict[str, bool] = {}
        # 정합 진행 상태. 병렬로 도는 동안 화면이 이걸 폴링해 슬롯별로 보여준다.
        # 값: wait | run | reg | frame | fallback
        self.progress: dict[str, str] = {}
        # 병렬 정합이 세션 상태를 같이 만지므로 잠근다. 본편(순차)은 쓰지 않는다.
        self.lock = threading.RLock()
        # 어느 슬롯을 **어느 사진으로** 정합/프레이밍했나. 검수로 다시 들어올 때
        # 대표가 그대로면 건너뛴다 — 좌·우를 고치고 돌아오면 그 두 칸만 다시 돈다.
        self.framed: dict[str, str] = {}       # 'SLOT_*' -> photo_id
        self.patient_dir: Path | None = None
        self.ppt_path: Path | None = None  # 재진: 기존 PPT 경로
        self.references: dict[str, dict[str, np.ndarray]] = {}  # slot -> {visit: img}
        # 이 세션이 쓸 슬롯 창. 재진이면 기존 PPT의 레이아웃으로 덮어쓴다 —
        # 템플릿 좌표는 이상적이지만 환자 PPT는 여백·간격이 조금씩 다를 수 있고,
        # 새 차수만 템플릿대로 넣으면 그 슬라이드만 어긋난다.
        # 에디터 화면·정합·최종 삽입이 모두 이 창을 함께 쓴다.
        self.tpl = TPL
        self.slot_windows: dict[str, WindowCm] = dict(self.tpl.slot_windows)
        # 이 덱의 슬라이드 크기(cm). 검수 화면이 판의 비율과 겹쳐보기 좌표계를
        # 여기에 맞춘다 — 양식 크기로 굳혀 두면 크기가 다른 덱에서 계측선과 노트
        # 상자가 실제와 어긋난 자리에 그려진다. 새 덱은 양식 크기 그대로다.
        self.slide_cm: tuple[float, float] = self.tpl.slide_cm
        # 케이스 덱의 얼굴 자리 배정. 자리이름 -> photo_id.
        # 분류기가 정면/45도/측면을 구분하지 못하므로 사람이 직접 고른다.
        # 라벨에 쓸 낱말. 사람이 확인 줄에서 고른 것이고, 안 고르면 그 덱이 쓰던
        # 낱말(label_fp["word"])을 따른다.
        self.visit_word: str | None = None
        self.face_slots: dict[str, str] = {}
        # 얼굴 자리별 편집기 값. 사진이 아니라 **자리**에 매단다 — 같은 사진이
        # 슬라이드 4 좌측과 10·11(분석)에 함께 쓰이는데, 창 크기가 달라 구도를
        # 따로 잡을 수 있어야 하기 때문이다. 없는 자리는 cover-fit.
        self.face_editors: dict[str, EditorState] = {}
        # 자리별 **initial-fit** — 프레이밍 모델이 잡아 준 첫 구도. 사람이 만진
        # 값(face_editors)과 달리 조작으로 바뀌지 않는다. 없는 자리는 cover-fit.
        self.face_editors0: dict[str, EditorState] = {}
        # 자리별 구도 근거: 'model'(프레이밍 예측) | 'cover'(cover-fit)
        self.face_framing: dict[str, str] = {}
        # 사람이 TEMPLATE 탭에서 자리를 직접 고치거나 구도를 잡았는가.
        # 그 전까지는 **얼굴 상자의 순서가 기준**이라 상자를 바꾸면 자리도 따라간다.
        # 한 번 손을 대면 그 손이 상자 순서보다 먼저다 — '자동 배치' 로만 되돌린다.
        self.face_manual: bool = False
        # 사진별 프레이밍 예측 캐시. 예측은 **사진에만** 달렸고 자리(창)에는
        # 달리지 않아서, 자리를 바꿔 배치해도 다시 추론할 필요가 없다.
        self.face_frames: dict[str, object] = {}
        # 차수 노트의 입력 칸. 서식에 끼워 십자뷰 텍스트 박스로 나간다.
        self.note_fields: dict[str, str] = {}
        # 초진 날짜("YY.MM.DD"). 재진이면 기존 PPT에서 읽고, 초진(A)이면 오늘.
        # Rx. Period 의 경과 개월을 여기서 센다.
        self.first_date: str | None = None
        # 치료·장치 시작일("YY.MM.DD"). 초진보다 늦을 수 있어 따로 센다.
        # 이전 차수 슬라이드의 `Tx./App. Period` 괄호에서 읽고, 없으면 None —
        # 임상의가 "이 차수부터 시작" 을 체크하면 그 차수 날짜로 정해진다.
        # 기간별 이력 {"tx": {"dates":[최신순], "last": "직전 줄"}}
        self.period_hist: dict[str, dict] = {}
        # 덱에서 읽은 차수와 날짜 — 기준일 후보로 화면에 낸다
        self.visit_dates: list[dict] = []
        # 직전 차수 슬라이드에 그려져 있던 선 — 검수 판에 그대로 겹쳐 보여준다
        self.prev_lines: list[dict] = []
        # 사람이 고른 기준일. 안 고르면 이력의 최신값이 쓰인다.
        self.period_start: dict[str, str] = {}
        # "이전 차수 값 그대로" — 개월을 다시 안 세고 직전 줄을 그대로 쓴다.
        # 실측에서 App. Period 가 9 month 에 멈춰 있던 경우가 이것이다.
        self.period_keep: dict[str, bool] = {}
        # 박스 통째로 고쳐 쓴 것. 서식 결과를 이긴다.
        self.note_overrides: dict[str, str] = {}
        # 박스별 서식을 이 차수에서만 바꿔 쓴 것 (config.notes.boxes 를 덮는다).
        self.note_templates: dict[str, str] = {}
        # 계측선을 끌어 옮긴 양 (cm). "슬라이드:도형이름" -> [dx, dy].
        # 선의 길이·방향은 그대로 두고 자리만 옮긴다.
        self.line_moves: dict[str, list[float]] = {}
        # "추가 작업용" — **어느 슬라이드에도 들어가지 않는** 사진. 사람이 손으로
        # 자르고 돌려 파일로만 저장한다. 상자(bins)와 따로 두는 이유: 상자는
        # '자리'이고 대표 한 장이 슬라이드로 가는데, 여기는 자리가 없다.
        self.extra: list[str] = []                        # photo_id, 저장 순서
        # 사진별 편집기 값. 프레이밍 모델도 정합도 걸지 않는다 — 기본은 identity.
        self.extra_editors: dict[str, EditorState] = {}
        # 추가 작업용 사진별 창 모양 — "portrait"(3:4) | "landscape"(4:3). 없으면
        # 라벨로 정한다(얼굴이면 세로). 검수의 비율 버튼이 여기 적는다.
        self.extra_shape: dict[str, str] = {}
        # 저장 검토 화면이 보여줄 세션 사실. 덱에서 읽어 세션을 열 때 채운다.
        self.prev_visits: list[str] = []                  # 덱에 있던 차수 글자
        self.ppt_slides: int | None = None                # 덱의 현재 장수(재진)
        # 사람이 안 고쳤을 때 새 장이 들어갈 자리(n 번 장 뒤). 재진에서만 값이 있다.
        self.insert_default: int | None = None

    @property
    def slots(self) -> dict[str, str]:
        """슬롯별 대표 사진. 읽기 전용 — 쓰기는 bins로 한다."""
        return {k: v[0] for k, v in self.bins.items() if k != "FACE" and v}

    @property
    def face(self) -> list[str]:
        return self.bins.get("FACE", [])


def get_session(sid) -> Session:
    # 410은 "있었는데 사라졌다" — 프론트가 경로/사진 없음(404)과 구분해 안내한다.
    s = SESSIONS.get(sid)
    if not s:
        raise HTTPException(410, "세션이 만료되었거나 존재하지 않습니다")
    s.touched = time.time()
    return s


# ── 임시 폴더 청소 ────────────────────────────────────────────────────────────
_SESS_LOCK = threading.Lock()


def discard_session(s: "Session") -> None:
    """세션을 버리고 임시 업로드도 함께 지운다 — **세션을 끝내는 길은 이것 하나다.**

    확정을 마친 세션에도 쓴다 — 그때는 원본이 이미 환자 폴더로 복사된 뒤라
    임시본을 남길 이유가 없다.

    정합·확정 저장이 도는 중이면 표시만 남기고, 마지막 작업이 끝날 때 `_hold` 가
    지운다. 확정을 누르고 바로 탭을 닫거나 다른 창에서 "버리고 업데이트" · 저장 위치
    바꾸기를 해도, 사진을 복사하던 저장이 중간에 끊기지 않는다.
    """
    with _SESS_LOCK:                 # 검사와 등록부에서 빼기를 한 번에 — 사이에 저장이 끼어들 틈이 없다
        if s.busy_ops:
            s.close_requested = True
            return
        SESSIONS.pop(s.id, None)
    shutil.rmtree(s.tmp, ignore_errors=True)


@contextlib.contextmanager
def _hold(sid: str):
    """무거운 작업(정합 · 확정 저장) 동안 세션을 붙잡는다. 이미 닫혔으면 410."""
    with _SESS_LOCK:
        s = get_session(sid)
        s.busy_ops += 1
    try:
        yield s
    finally:
        with _SESS_LOCK:
            s.busy_ops -= 1
        if s.close_requested:
            discard_session(s)       # 다른 작업이 아직 돌면 여기서 다시 미뤄진다


# ── 열린 창 ↔ 세션 ───────────────────────────────────────────────────────────
# 세션을 아는 것은 그 브라우저 탭뿐이다(새로고침·탭 닫기로 되찾을 길이 없다).
# 그래서 탭이 닫히면 버린다(close). 그래도 남은 것(강제 종료 · 절전 중 닫힘)은
# 시간으로 지우지 않고, 업데이트 때 목록으로 보여 사람이 고른다
# (/api/sessions/open → /api/update/apply discard). 마지막 작업 시각은 그 탭의
# 모든 요청이 갱신하는 `touched` 그대로다 — 살아 있는지 짐작하지 않는다.


@app.post("/api/session/{sid}/close")
def session_close(sid: str):
    """탭이 닫힐 때(sendBeacon). 이미 없으면 조용히 넘어간다. 작업 중이면 끝난 뒤에 지운다."""
    s = SESSIONS.get(sid)
    if s:
        discard_session(s)
    return {"ok": True}


def _session_brief(s: "Session") -> dict:
    """업데이트를 막는 작업을 사람이 알아볼 수 있게 — 누구 · 몇 장 · 어디까지 · 언제."""
    ids = s.ids
    who = (f"{ids.name} {ids.ortho_id}".strip() if ids and (ids.name or ids.ortho_id)
           else (s.folder or "환자 없이 진행"))
    stage = ("검수·조정" if s.framed else
             "자동 분류" if any(p.label for p in s.photos) else "사진 추가")
    idle = max(0, int(time.time() - s.touched))
    return {"id": s.id, "who": who, "visit": s.visit or "", "fast": bool(s.fast),
            "photos": len(s.photos), "stage": stage, "idle_s": idle}


@app.get("/api/sessions/open")
def sessions_open():
    """확정하지 않은 작업(사진이 든 세션) 목록 — 오래 조용한 것부터."""
    rows = [_session_brief(s) for s in SESSIONS.values() if getattr(s, "photos", None)]
    rows.sort(key=lambda r: -r["idle_s"])
    return {"sessions": rows}


def sweep_sessions(now: float | None = None) -> int:
    """기한 지난 세션과 고아 폴더를 지운다. 반환값은 지운 폴더 수."""
    now = time.time() if now is None else now
    n = 0
    for s in list(SESSIONS.values()):
        if now - s.touched > SESSION_TTL:
            discard_session(s)
            n += 1
    # 서버가 재시작되면 SESSIONS는 비고 폴더만 남는다. 이 고아들도 같은 기한으로
    # 정리하되, 하루이틀은 남겨 두어 "작업하던 게 날아갔다"는 문의에 원본을
    # 수동으로 건져줄 여지를 둔다.
    live = {s.id for s in SESSIONS.values()}
    if not SESS_ROOT.is_dir():
        return n
    for d in SESS_ROOT.iterdir():
        if not d.is_dir() or d.name in live:
            continue
        try:
            if now - d.stat().st_mtime > SESSION_TTL:
                shutil.rmtree(d, ignore_errors=True)
                n += 1
        except OSError:
            pass
    return n


def _sweeper_loop(stop: threading.Event) -> None:
    while not stop.wait(SWEEP_INTERVAL):
        try:
            sweep_sessions()
        except Exception:
            pass          # 청소가 실패해도 서버는 계속 돌아야 한다


# ── 정합 결과 → 배치 환산 ─────────────────────────────────────────────────────
def _win_px_to_cm_affine(win: WindowCm) -> np.ndarray:
    return np.array([[1.0 / PPC, 0.0, win.x], [0.0, 1.0 / PPC, win.y]], np.float32)


def _clamp(st: EditorState, win: WindowCm, bw: float, bh: float) -> EditorState:
    """
    geometry.allow_letterbox가 false일 때만 배율 하한(cover clamp)을 건다.
    true면 사람이 손으로 자른 것과 같이 빈 공간(레터박스)이 생기도록 허용하고,
    그 자리는 PPT에서 geometry.letterbox_color로 칠해진다.
    """
    if cfg.geometry.allow_letterbox:
        return st
    return apply_cover_clamp(st, win, bw, bh)


def registration_to_editor(M_new_to_winpx, win: WindowCm, pw, ph) -> EditorState:
    """정합 유사변환(new_px→창_px) → 편집기 상태(EditorState)."""
    Twin = _win_px_to_cm_affine(win)
    M3 = np.vstack([np.array(M_new_to_winpx, np.float32), [0, 0, 1]])
    T3 = np.vstack([Twin, [0, 0, 1]])
    A = (T3 @ M3)[:2, :]                       # new_px → cm
    pl = placement_from_photo_affine(A.tolist(), pw, ph)
    from coords import placement_to_editor
    bw, bh = cover_base_ext_cm(pw, ph, win)
    st = placement_to_editor(pl, win, bw, bh, PPC)
    return _clamp(st, win, bw, bh)


def framing_to_editor(res: "Fr.FramingResult", win: WindowCm, pw, ph) -> EditorState:
    """프레이밍 예측(raw→canonical) → 편집기 상태.

    모델이 주는 T 는 "raw 픽셀 → 잘라낸 결과물" 이다. 결과물이 슬롯을 꽉 채우도록
    canonical→창픽셀 배율 하나만 앞에 붙이면 정합과 똑같은 모양이 되어, 아래는
    `registration_to_editor` 를 그대로 재사용한다 (문서 §12.1 — 새 좌표 개념이 없다).

    min() + 가운데 정렬로 두는 이유: crop 종횡비(4:3)와 슬롯 종횡비(8.4×6.3=4:3)는
    지금 같지만, 어느 한쪽이 바뀌어도 사진이 잘려나가는 대신 레터박스가 생기게 된다.
    """
    cw, ch = res.canon_wh
    Wpx, Hpx = win.w * PPC, win.h * PPC
    k = min(Wpx / cw, Hpx / ch)
    C_can_to_winpx = np.array([[k, 0.0, (Wpx - k * cw) / 2.0],
                               [0.0, k, (Hpx - k * ch) / 2.0]], np.float64)
    T3 = np.vstack([np.array(res.matrix, np.float64), [0, 0, 1]])
    M = (np.vstack([C_can_to_winpx, [0, 0, 1]]) @ T3)[:2, :]   # raw px → 창 px
    return registration_to_editor(M, win, pw, ph)


# ── 스키마 ────────────────────────────────────────────────────────────────────
class FirstReq(BaseModel):
    name: str
    hospital_id: str = ""      # 병원번호는 요구하지 않는다 — 있으면 형식만 검사
    ortho_id: str


class RevisitReq(BaseModel):
    ppt_path: str


class AdjustReq(BaseModel):
    session_id: str
    slot: str
    dx: float
    dy: float
    scale: float
    angle: float


# ── 정적/루트 ─────────────────────────────────────────────────────────────────
#
# ### 화면 파일은 **캐시하지 않는다**
#
# `no-cache` 는 '저장하지 마라'가 아니라 '**쓰기 전에 반드시 물어보라**'는 뜻이다.
# 브라우저는 여전히 사본을 들고 있다가 `ETag` 로 확인하고, 안 바뀌었으면 304 를
# 받는다. localhost 라 그 왕복은 사실상 공짜다.
#
# 이걸 안 걸면 브라우저가 **제멋대로 정한 기간**(heuristic freshness) 동안 물어보지도
# 않고 옛 사본을 쓴다. 실제로 그렇게 당했다 — 서버는 새 코드인데 Edge 는 아주 오래된
# `app.js` 를 캐시에서 꺼내 쓰고 있었다. 서버 로그에 `GET /` 은 있는데
# `GET /static/app.js` 가 아예 없어서 알았다.
#
# 이 앱은 `git pull` 로 자기를 갱신한다. 그때마다 새 백엔드 + 옛 화면이라는 조합이
# 생길 수 있고, 그건 있지도 않은 버그처럼 보인다. 갱신되는 프로그램에서 화면 파일
# 캐시는 상시 위험이다.
NO_CACHE = {"Cache-Control": "no-cache"}


@app.middleware("http")
async def _no_store_api(request, call_next):
    """API 응답은 **저장하지 않는다.**

    화면 파일과 달리 API 는 조회할 때마다 답이 달라진다 — 방금 확정한 차수, 방금
    생긴 파일이 그 답이다. 캐시 지시가 없으면 브라우저가 제 나름의 기준으로 옛
    응답을 다시 쓸 수 있고, 그러면 사람이 새로고침해야 저장 결과가 보인다.
    """
    resp = await call_next(request)
    if request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


def _app_version() -> str:
    """정적 파일 링크에 붙일 버전 꼬리표. 업데이트하면 값이 바뀌어 브라우저가
    style.css · app.js 를 새로 받는다 — 옛 CSS 위에 새 HTML 이 얹히는 일을 막는다."""
    try:
        return str(json.loads((BACKEND_DIR.parent.parent / "version.json").read_text(encoding="utf-8")).get("app") or "0")
    except Exception:                                   # noqa: BLE001
        return "0"


def _index_html(d: Path, prefix: str) -> HTMLResponse:
    html = (d / "index.html").read_text(encoding="utf-8")
    v = _app_version()
    for f in ("style.css", "slide.js", "app.js", "fast.js"):
        html = html.replace(f'{prefix}/{f}"', f'{prefix}/{f}?v={v}"')
    return HTMLResponse(html, headers=NO_CACHE)


@app.get("/")
def index():
    return _index_html(FRONTEND_DIR, "/static")


# 개편 전 화면. 프론트엔드를 통째로 얼려 두고 같은 API 위에 띄운다 — 새 화면이
# 낯설 때 잠시 돌아갈 자리다. 버그 수정은 새 화면에만 들어가므로 한두 릴리스 뒤 뺀다.
CLASSIC_DIR = FRONTEND_DIR.parent / "frontend_classic"


@app.get("/classic")
def classic_index():
    if not (CLASSIC_DIR / "index.html").exists():
        raise HTTPException(404, "기존 화면이 없습니다")
    return _index_html(CLASSIC_DIR, "/classic/static")


class _NoCacheStatic(StaticFiles):
    """`/static/*` 도 매번 확인시킨다. 바뀐 게 없으면 304 로 끝난다."""

    def file_response(self, *args, **kwargs):
        r = super().file_response(*args, **kwargs)
        r.headers.setdefault("Cache-Control", "no-cache")
        return r


@app.get("/api/health")
def health():
    fr = {"loaded": False}
    if framer is not None:
        fr = {"loaded": True, "tag": framer.meta.get("tag"),
              "input": [framer.iw, framer.ih],
              "classes": sorted(framer.files),
              "models_per_class": {c: len(v) for c, v in framer.files.items()},
              # 임시 대역이면 여기 사유가 실린다 — 배포 전 교체하라는 신호.
              "placeholder": framer.placeholder}
    return {"ok": True, "classifier": type(classifier).__name__,
            # 첫 실행이면 화면이 저장 위치를 묻는다. **파일 존재가 아니라 `root`
            # 가 적혔는지**로 본다 — 다른 설정(개월 표기 등)이 먼저 저장되면
            # 파일은 생기지만 저장 위치는 여전히 안 고른 상태다.
            # 아직 안 고른 경우에만 첫 실행 화면을 띄운다. 골라 뒀는데 지금
            # 닿지 않는 것(외장 드라이브 분리)은 아래 root_missing 으로 구분한다 —
            # 첫 실행처럼 물으면 사용자가 임시 위치를 확정해 버리고, 그 순간
            # 설정의 외장 경로가 덮여 사라진다.
            "needs_setup": not _saved_root() and not _saved_root_str(),
            "root_missing": ("" if _saved_root() else _saved_root_str()),
            "root": str(ROOT), "program_dir": str(PROGRAM_DIR),
            "framing": fr,
            "classes": cfg.classes, "slots": cfg.ppt.slot_names,
            "px_per_cm": PPC,
            "rotation_range_deg": cfg.geometry.rotation_range_deg,
            "windows": {k: {"x": v.x, "y": v.y, "w": v.w, "h": v.h}
                        for k, v in TPL.slot_windows.items()}}


# ── 파일 브라우저 (재진: 환자 PPT를 경로로 선택) ──────────────────────────────
# 폴더 선택 창. 브라우저는 폴더를 고르게는 해도 **절대경로를 안 알려준다**
# (`webkitdirectory`·`showDirectoryPicker` 둘 다 보안상 이름만 준다). 서버가 그
# 폴더에 환자 자료를 써야 하므로 경로가 필요하고, 서버가 사용자와 같은 PC 에서
# 도니까 직접 띄운다.
# **맨 앞으로 띄워야 한다.** 서버가 백그라운드 프로세스라 그냥 열면 창이 다른 창
# 뒤에 가려지고, 사용자에게는 "눌러도 반응 없음" 으로 보인다. TopMost 인 빈 폼을
# 주인으로 넘겨 앞으로 끌어낸다.
_PS_PICK = (
    # 고른 경로를 **UTF-8 로** 내보내게 못 박는다. 안 그러면 PowerShell 은 콘솔
    # 출력 코드페이지(한국어 Windows 는 CP949)로 쓴다 — `C:\사용자\바탕화면` 처럼
    # 한글이 든 경로가 깨져 돌아오고, 없는 폴더를 저장 위치로 잡게 된다.
    "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
    "Add-Type -AssemblyName System.Windows.Forms; "
    "$o = New-Object System.Windows.Forms.Form; "
    "$o.TopMost = $true; $o.ShowInTaskbar = $false; "
    "$o.StartPosition = 'CenterScreen'; $o.Size = '1,1'; $o.Show(); "
    "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
    "$d.Description = '환자 자료를 저장할 폴더'; "
    "$d.ShowNewFolderButton = $true; "
    "if ($env:ACF_START) { $d.SelectedPath = $env:ACF_START }; "
    "$r = $d.ShowDialog($o); $o.Close(); "
    "if ($r -eq 'OK') { [Console]::Out.Write($d.SelectedPath) }"
)

# 창이 없는 리눅스·맥용. Windows 쪽 경로가 안 통하는 환경에서만 쓴다.
_TK_PICK = r"""
import sys, tkinter as tk
from tkinter import filedialog
r = tk.Tk(); r.withdraw(); r.attributes('-topmost', True)
print(filedialog.askdirectory(title='환자 자료를 저장할 폴더',
                              initialdir=sys.argv[1] or None) or '')
"""


def _powershell() -> str | None:
    """Windows 의 powershell. WSL 에서도 interop 으로 그대로 부를 수 있다.

    WSL 에서 tkinter 를 쓰면 창이 WSLg 쪽에 떠서, 브라우저를 Windows 에서 보는
    사용자에게는 보이지 않는다 — 눌러도 반응이 없는 것처럼 된다. `powershell.exe`
    를 부르면 **진짜 Windows 탐색기 창**이 뜨고 경로도 Windows 경로로 돌아온다.
    """
    if os.name == "nt":
        return "powershell"
    return shutil.which("powershell.exe")


def _to_local(path: str) -> str:
    """Windows 경로 → 이 프로세스가 쓸 수 있는 경로 (WSL 이면 /mnt/c/...)."""
    if os.name == "nt" or not path:
        return path
    try:
        r = subprocess.run(["wslpath", "-u", path], capture_output=True,
                           encoding="utf-8", errors="replace", timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return path


@app.get("/api/pick-folder")
def pick_folder(start: str = ""):
    """운영체제의 **폴더 선택 창**을 띄우고 고른 경로를 돌려준다.

    Windows·WSL 은 `powershell.exe`(탐색기 창), 그 밖은 tkinter 를 쓴다. 창을
    못 띄우면 실패를 돌려주고 화면이 앱 안 폴더 트리로 물러난다.
    """
    ps = _powershell()
    try:
        if ps:
            env = {**os.environ}
            if start:
                w = subprocess.run(["wslpath", "-w", start], capture_output=True,
                                   encoding="utf-8", errors="replace",
                                   timeout=10) if os.name != "nt" else None
                env["ACF_START"] = (w.stdout.strip() if w and w.returncode == 0
                                    else start)
            r = subprocess.run([ps, "-NoProfile", "-STA", "-Command", _PS_PICK],
                               capture_output=True, encoding="utf-8",
                               errors="replace", timeout=600, env=env)
            path = (r.stdout or "").strip().replace("\r", "").strip()
            if r.returncode != 0 and not path:
                return {"ok": False, "detail": (r.stderr or "").strip()[-200:]
                        or "창을 띄우지 못했습니다"}
            if not path:
                return {"ok": False, "cancelled": True}
            return {"ok": True, "path": _to_local(path), "shown": path}
        r = subprocess.run([sys.executable, "-c", _TK_PICK, start],
                           capture_output=True, encoding="utf-8",
                           errors="replace", timeout=600,
                           env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        if r.returncode != 0:
            return {"ok": False, "detail": (r.stderr or "").strip()[-200:]
                    or "창을 띄우지 못했습니다"}
        path = (r.stdout or "").strip()
        return ({"ok": True, "path": path, "shown": path} if path
                else {"ok": False, "cancelled": True})
    except Exception as e:                                        # noqa: BLE001
        return {"ok": False, "detail": f"{type(e).__name__}"}


@app.post("/api/session/first")
def session_first(req: FirstReq):
    try:
        ids = N.validate_identifiers(
            req.name, req.hospital_id, req.ortho_id,
            **_ID_RULES,
            require_hospital=False)
    except N.NamingError as e:
        raise HTTPException(400, str(e))
    s = Session("first", ids, "A")
    folder = _gen_folder_name(ids)
    s.patient_dir = ROOT / folder
    SESSIONS[s.id] = s
    return {"session_id": s.id, "visit": "A", "folder": folder,
            "folder_exists": s.patient_dir.exists()}


# ── 세션 생성: 재진 ───────────────────────────────────────────────────────────
@app.post("/api/session/revisit")
def session_revisit(req: RevisitReq):
    root = ROOT
    ppt_path = (root / req.ppt_path).resolve()
    if root.resolve() not in ppt_path.parents or not ppt_path.exists():
        raise HTTPException(400, "PPT 경로 오류")
    try:
        ids = _parse_ppt_name(ppt_path.name)
    except N.NamingError as e:
        raise HTTPException(400, str(e))

    patient_dir = ppt_path.parent
    s = Session("revisit", ids, "A")
    s.patient_dir = patient_dir
    s.ppt_path = ppt_path

    # 기준영상 복원
    try:
        prs = T.load_presentation(ppt_path)
    except PermissionError:
        raise HTTPException(409, "PPT가 다른 프로그램(PowerPoint)에서 열려 "
                                 "있습니다 — 닫은 뒤 다시 시도해 주세요")
    visits = Rd.read_all_visits(prs, cfg, PPC)
    s.references = Rd.references_for_registration(visits)
    # 차수 이력의 진실은 PPT 뿐이다 — 사진 파일명은 보지 않는다.
    letters = sorted({vs.visit for vs in visits if vs.visit}, key=N.letter_to_num)
    s.visit = N.next_visit_letter(letters)
    s.prev_visits = letters
    s.ppt_slides = len(prs.slides._sldIdLst)
    s.insert_default = _revisit_insert_index(prs)
    SESSIONS[s.id] = s
    return {"session_id": s.id, "visit": s.visit, "prev_visits": letters,
            "ids": {"name": ids.name, "hospital_id": ids.hospital_id, "ortho_id": ids.ortho_id},
            "patient_dir": str(patient_dir)}


# ── 환자 목록 / 세션 열기 (Setup) ─────────────────────────────────────────────
# 루트는 평평하다고 가정한다: 환자 폴더가 루트 바로 아래 나열된다.
# 초진/재진은 사용자가 선언하지 않는다 — 폴더 안에 PPT가 있느냐로 서버가 판정한다.
IMG_EXT = (".jpg", ".jpeg", ".png")

# 발표 파일로 볼 확장자. **고르는 대상은 `.pptx` 뿐**이고 나머지는 "왜 안 붙는지"
# 알려주려고 모은다. 조용히 지나치면 한쇼로만 작업해 온 사람은 폴더에 덱이 빤히
# 있는데도 "PPT 없음" 만 보게 된다.
DECK_EXT = (".pptx", ".ppt", ".show")


# 환자 목록이 뜰 때마다 모든 PPT 를 여는 건 느리다 — (경로, mtime)로 캐시.
_VISITS_CACHE: dict[str, tuple[float, dict]] = {}


_EMPTY_SCAN = {"visits": [], "excluded": [], "fallback": False, "slides": 0,
               "label_fp": None}


def _ppt_visit_letters(path: Path, allow_open: bool = True) -> dict | None:
    """PPT 라벨 스캔 결과(차수 장부) — 잠금·손상이면 빈 장부.

    `allow_open=False` 는 **이미 읽어 둔 것만** 돌려주고, 없으면 `None` 이다.
    덱을 여는 데 한 개당 0.1초쯤 드는데 시작 화면은 환자를 전부 훑으므로,
    거기서는 열지 않고 미룬다 — 사람이 그 환자를 누를 때 읽으면 된다.
    """
    try:
        mt = path.stat().st_mtime
    except OSError:
        return _EMPTY_SCAN
    hit = _VISITS_CACHE.get(str(path))
    if hit and hit[0] == mt:
        return hit[1]
    if not allow_open:
        return None
    try:
        prs = _HUB.open_deck(path)
        out = Rd.scan_ppt_visits(prs, cfg)
        if _HUB.needs_confirm(prs):             # 손으로 만든 PPT — 확인받기 전에는 차수를 말하지 않는다
            out = {**_EMPTY_SCAN, "slides": out["slides"], "confirm": True}
        out["style"] = _HUB.style_of(_template_of(prs))
    except Exception:                                   # noqa: BLE001 — 잠금·손상
        out = _EMPTY_SCAN
    if len(_VISITS_CACHE) > 256:
        _VISITS_CACHE.clear()
    _VISITS_CACHE[str(path)] = (mt, out)
    return out


def _ppt_reject_reason(name: str, ids) -> dict:
    """이 파일을 왜 그 환자의 PPT 로 안 봤는가 — 화면에 보일 한 줄 + 해결 여부.

    구형 `.ppt` 와 한쇼 `.show` 는 **같은 이름을 .pptx 로 저장했을 때 인식되는지**
    까지 본다. 이름 자체가 양식과 어긋나 있으면 변환만으로는 안 되는데, 그걸
    알려주지 않으면 시키는 대로 저장하고도 여전히 안 붙는 이유를 알 수 없다.
    """
    if name.startswith("~$"):
        return {"why": "PowerPoint 임시 파일입니다"}

    low = name.lower()
    if low.endswith((".ppt", ".show")):
        # 이름을 .pptx 로 바꿔 달았을 때 이 환자의 덱으로 읽히는가
        try:
            got = _parse_ppt_name(name.rsplit(".", 1)[0] + ".pptx")
            ok = got.ortho_id == ids.ortho_id
        except N.NamingError:
            ok = False
        if low.endswith(".show"):
            # 한쇼 고유 형식은 속이 아예 다른 파일이다 — **이름만 .pptx 로 바꾸면
            # 열리지도 않는다.** 반드시 한쇼에서 저장 형식을 바꿔 내보내야 한다.
            return {"why": ("한쇼 파일입니다 — 한쇼에서 [파일 → 다른 이름으로 저장] 을 "
                            "눌러 PowerPoint 문서(*.pptx)로 저장하면 인식됩니다. "
                            "이름만 .pptx 로 바꾸는 것으로는 안 됩니다" if ok else
                            "한쇼 파일입니다 — PowerPoint 문서(*.pptx)로 저장해도 "
                            "등록된 이름 양식과는 맞지 않습니다"),
                    "convertible": ok}
        return {"why": (".pptx 로 다시 저장하면 인식됩니다" if ok
                        else ".pptx 로 저장해도 등록된 이름 양식과 맞지 않습니다"),
                "convertible": ok}
    try:
        got = _parse_ppt_name(name)
    except N.NamingError:
        return {"why": "등록된 PPT 이름 양식과 맞지 않습니다"}
    if got.ortho_id != ids.ortho_id:
        # 번호를 함께 실어 준다 — 화면이 "폴더 이름을 이 번호로" 를 제안할 수 있다.
        return {"why": f"교정번호가 다릅니다 ({got.ortho_id})", "ortho": got.ortho_id}
    return {"why": "인식 가능"}


def _scan_patient(d: Path, deep: bool = True) -> dict | None:
    """환자 폴더 하나 → 목록 한 줄. 폴더명이 명명 규칙에 안 맞으면 None.

    차수 이력·날짜의 출처는 **PPT 라벨뿐**이다 — 사진 파일은 읽지 않는다.
    사진이 어떤 이름·폴더 구조로 저장돼 있는지 이 앱이 알 필요가 없다.

    `deep=False` 면 덱을 열지 않는다. 차수 칸은 비고 `pending` 이 서고, 화면은
    그 자리에 "누르면 읽음"을 표시한다. 시작 화면이 환자 수만큼 덱을 여는 것을
    막으려는 것이다 — 환자 8명에 0.8초, 100명이면 10초가 이 한 줄에서 나왔다.
    """
    try:
        ids = _parse_folder(
            d.name,
            **_ID_RULES, label="폴더명")
    except N.NamingError:
        return None
    entries = _patient_ppts(d, ids.ortho_id)   # 하위 폴더 정리 환자 — 두 단계까지
    files = [e.name for e in entries]
    picked = _find_ppt(entries, d, ids)
    ppt_name = picked.relative_to(d).as_posix() if picked else None
    scan, pending = _EMPTY_SCAN, False
    if picked is not None:
        got = _ppt_visit_letters(picked, allow_open=deep)
        if got is None:
            pending = True               # 아직 안 읽었다 — 누르면 그때
        else:
            scan = got
    visits = sorted({v["visit"] for v in scan["visits"]}, key=N.letter_to_num)

    # 차수별 날짜 — 라벨의 "26.08.12" 를 목록 표기(2026.08.12)로 편다.
    pdates = {v["visit"]: v["date"] for v in scan["visits"] if v["date"]}

    def date_of(letter: str) -> str | None:
        if letter in pdates:
            nums = re.findall(r"\d+", pdates[letter])
            if len(nums) >= 3:
                return f"20{int(nums[0]):02d}.{int(nums[1]):02d}.{int(nums[2]):02d}"
        return None

    return {
        "folder": d.name, "name": ids.name,
        "hospital_id": ids.hospital_id, "ortho_id": ids.ortho_id,
        "visits": visits, "next_visit": N.next_visit_letter(visits),
        "visit_dates": {L: date_of(L) for L in visits},
        "ppt": ppt_name,
        "confirm": bool(scan.get("confirm")),
        # 이 환자의 템플릿이 차수를 적는 법 (num · letter · none) 과 직접 만든 것인지
        "style": scan.get("style") or _HUB.style_of(_HUB.load(_HUB.default_id())),
        # 차수 칸이 "아직 안 읽었다"인가 "정말 비었다"인가. 화면이 둘을 달리 그린다.
        "pending": pending,
        # 확인 줄 재료 — 인식된 차수(슬라이드 번호 포함), 제외된 라벨 장, 폴백 여부.
        "visit_slides": scan["visits"],
        "label_excluded": scan["excluded"],
        "label_fallback": scan["fallback"],
        "ppt_slides": scan["slides"],
        # 이 덱이 쓰던 낱말(재진 · F/U · 디본딩). 확인 줄의 기본값이 된다.
        "visit_word": (scan.get("label_fp") or {}).get("word"),
        # 새 슬라이드를 **어느 장 뒤에** 넣을지. 날짜가 가장 늦은 차수 슬라이드다 —
        # "몇 번째가 된다" 보다 "몇 번 뒤" 가 사람이 슬라이드를 세는 방식이다.
        "suggest_after": _prev_visit_slide_no(scan),
        # PPT 를 못 찾았을 때: 폴더의 PPT 파일마다 못 알아본 이유 한 줄.
        # 왜 안 붙는지 아무도 모르는 채 새 PPT 가 생기는 것을 막는다.
        "ppt_diag": ([] if ppt_name else
                     [{"name": f, **_ppt_reject_reason(f, ids)}
                      for f in files
                      if f.lower().endswith(DECK_EXT)][:5]),
        "updated": datetime.fromtimestamp(d.stat().st_mtime).strftime("%Y-%m-%d"),
    }


class OpenFileReq(BaseModel):
    folder: str          # 환자 루트 기준 환자 폴더 이름
    sub: str             # 그 안의 파일 상대 경로 (예: PPT)


@app.post("/api/open-file")
def open_file(req: OpenFileReq):
    """환자 폴더 안의 파일을 기본 프로그램으로 연다 — 저장 검토의 'PPT 열기'.

    확정 **뒤에만** 부른다(화면이 그렇게 막는다): PowerPoint 가 덱을 잡고 있으면
    확정 저장이 그 파일에 쓰지 못한다. 열지 못하면 그 파일이 든 폴더로 물러선다.
    """
    root = ROOT.resolve()
    pdir = (root / req.folder).resolve()
    f = (pdir / req.sub).resolve()
    if pdir != root and root not in pdir.parents:
        raise HTTPException(400, "환자 폴더 밖은 열 수 없습니다")
    if pdir not in f.parents or not f.is_file():
        raise HTTPException(404, f"파일을 찾을 수 없습니다: {req.sub}")
    try:
        _os_open(f)
        return {"opened": str(f), "fallback": False}
    except (OSError, subprocess.SubprocessError):
        try:
            _os_reveal(f)
        except (OSError, subprocess.SubprocessError) as e:
            raise HTTPException(500, f"열지 못했습니다: {e}")
        return {"opened": str(f.parent), "fallback": True}


@app.get("/api/patients")
def patients():
    """Setup 화면의 환자 목록. 규칙에 안 맞는 폴더는 세지만 싣지 않는다."""
    id_rules = _load_id_rules()          # 다른 컴퓨터에서 바꿨을 수 있다
    root = ROOT
    root.mkdir(parents=True, exist_ok=True)
    found, skipped = [], []
    with os.scandir(root) as it:
        dirs = sorted(Path(e.path) for e in it if e.is_dir() and not e.name.startswith("_"))
    with ThreadPoolExecutor(8, initializer=_SETTINGS_SNAP.set, initargs=(_read_settings(),)) as ex:
        for d, rec in zip(dirs, ex.map(lambda d: _scan_patient(d, deep=False), dirs)):
            found.append(rec) if rec else skipped.append(d.name)
    return {"patients": found, "skipped": skipped,
            "root": str(root.resolve()),
            "rules": {"hospital_digits": cfg.identifiers.hospital_id.digits,
                      "ortho_digits": cfg.identifiers.ortho_id.digits,
                      "ids": id_rules,
                      # 새 환자 미리보기용 — 실제로 만들어질 모습. 인식 전용
                      # 블록(순번 등)과 병원번호는 생성 때 없는 셈 친다.
                      "folder_pattern": N.strip_recognition(
                          _folder_pattern(), {"hospital_id"}),
                      "photo_pattern": cfg.naming.photo_pattern,
                      "visit_words": list(Rd.VISIT_WORDS),
                      "slots": len(cfg.ppt.slot_names)}}


@app.get("/api/patient")
def patient_one(folder: str):
    """환자 한 명 — **여기서** 덱을 연다.

    목록(`/api/patients`)은 폴더 이름만 읽고 지나간다. 차수 이력이 실제로 필요한
    순간은 사람이 그 환자를 열었을 때 하나뿐이므로, 비용도 그때 낸다.
    한 번 읽은 덱은 (경로, 수정시각)으로 캐시되어 목록에도 그대로 실린다.
    """
    d = _patient_path(folder, "폴더")
    rec = _scan_patient(d, deep=True)
    if rec is None:
        raise HTTPException(400, f"등록된 이름 형식과 맞지 않는 폴더입니다: {d.name}")
    return rec


# ── 시작 화면 미리보기 — PPT에 실린 그림 ────────────────────────────────────
# 완성본 JPG 의 (1)~(n) 번호에는 기대지 않는다 — 번호 규칙이 다른 옛 폴더에서
# 미리보기 부위가 어긋난다. 슬라이드에 실제로 실린 그림을 복원해 주면 번호와
# 무관하게 항상 맞다. PPT 파싱은 싸지 않으므로 (경로, mtime)로 캐시한다.
_PV_CACHE: dict[str, tuple[float, dict]] = {}


def _pv_jpeg(bgr: np.ndarray) -> str:
    """미리보기용 축소 JPEG 데이터 URI. 원본 해상도를 내보낼 이유가 없다."""
    h, w = bgr.shape[:2]
    if max(h, w) > 360:
        sc = 360 / max(h, w)
        bgr = cv2.resize(bgr, (max(1, int(w * sc)), max(1, int(h * sc))),
                         interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 82])
    if not ok:
        raise ValueError("JPEG 인코딩 실패")
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode()


@app.get("/api/ppt_preview")
def ppt_preview(folder: str):
    """첫 차수 십자 5장 + 얼굴 2장을 PPT에서 복원해 데이터 URI로 준다."""
    d = _patient_path(folder)
    try:
        ids = _parse_folder(d.name,
                            **_ID_RULES,
                            label="폴더명")
    except N.NamingError:
        raise HTTPException(404, "폴더명이 규칙에 맞지 않습니다")
    path = _find_ppt(_patient_files(d), d, ids)
    if path is None:
        return {"slots": {}, "faces": []}
    key, mt = str(path), path.stat().st_mtime
    hit = _PV_CACHE.get(key)
    if hit and hit[0] == mt:
        return hit[1]
    try:
        prs = _HUB.open_deck(path)
    except OSError:                     # PowerPoint 잠금 등 — 미리보기만 조용히 생략
        return {"slots": {}, "faces": []}
    slots: dict[str, str] = {}
    pv_ctr = (emu_to_cm(prs.slide_width) / 2, emu_to_cm(prs.slide_height) / 2)
    for i, slide in enumerate(prs.slides):
        vs = Rd.read_visit_slide(slide, i, cfg, PPC, slide_ctr=pv_ctr)
        if vs.slots:                # 덱은 시간순 — 첫 십자 슬라이드가 초진
            slots = {k: _pv_jpeg(ref.image) for k, ref in vs.slots.items()}
            break
    faces: list[str] = []
    from PIL import Image as _Im                                # noqa: PLC0415

    def _face_uri(im) -> str:
        im.thumbnail((360, 360))
        out = io.BytesIO()
        im.convert("RGB").save(out, "JPEG", quality=82)
        return ("data:image/jpeg;base64,"
                + base64.b64encode(out.getvalue()).decode())

    def _pic_image(sh):
        try:
            return getattr(sh, "image", None)
        except Exception:           # noqa: BLE001 — 외부 참조 그림 등
            return None

    # 앱이 만든 덱 — 커밋이 붙인 이름(PHOTO_FACE_*)이 정확하다. 파생 자리
    # (big_slides)에 같은 사진이 또 실리므로 sha1로 거른다.
    seen: set[str] = set()
    for slide in prs.slides:
        if len(faces) >= 2:
            break
        for sh in slide.shapes:
            if len(faces) >= 2:
                break
            if not str(getattr(sh, "name", "")).startswith("PHOTO_FACE_"):
                continue
            img = _pic_image(sh)
            if img is None or img.sha1 in seen:
                continue
            seen.add(img.sha1)
            try:
                with _Im.open(io.BytesIO(img.blob)) as im:
                    faces.append(_face_uri(im))
            except Exception:       # noqa: BLE001 — 깨진 그림
                continue
    # 수제 PPT 폴백 — 이름 규약이 없다. 앞에서부터 훑어 **너비 12cm 이상 사진이
    # 2장 이상**인 첫 슬라이드를 얼굴 슬라이드로 보고 그 슬라이드의 사진만 쓴다
    # (십자 사진은 8cm 안팎이라 안 걸리고, 큰 사진이 한 장뿐인 슬라이드는
    # 엑스레이 등일 수 있다). 뒤 슬라이드는 보지 않는다.
    if not faces:
        for slide in prs.slides:
            big = [sh for sh in slide.shapes
                   if _pic_image(sh) is not None
                   and emu_to_cm(sh.width) >= 12.0]
            if len(big) < 2:
                continue
            for sh in big[:2]:
                try:
                    with _Im.open(io.BytesIO(_pic_image(sh).blob)) as im:
                        faces.append(_face_uri(im))
                except Exception:   # noqa: BLE001
                    continue
            break
    res = {"slots": slots, "faces": faces}
    if len(_PV_CACHE) > 64:         # 시작 화면에서 훑는 규모면 충분한 상한
        _PV_CACHE.clear()
    _PV_CACHE[key] = (mt, res)
    return res


# ── 저장 위치(루트) 고르기 ────────────────────────────────────────────────────
# 브라우저는 서버의 절대 경로를 알려줄 수 없으므로 탐색을 서버가 대신한다.
# 로컬호스트 전용 오프라인 앱이라 서버 파일시스템을 훑는 것이 허용된다.
def _fs_roots() -> list[str]:
    if os.name == "nt":
        return [f"{d}:\\" for d in string.ascii_uppercase if Path(f"{d}:\\").exists()]
    return ["/"]


@app.get("/api/fs")
def fs(path: str = ""):
    base = Path(path).expanduser() if path else ROOT
    if not base.is_dir():
        raise HTTPException(404, f"폴더가 없습니다: {base}")
    base = base.resolve()
    try:
        dirs = [{"name": p.name, "path": str(p)}
                for p in sorted(base.iterdir(), key=lambda x: x.name.lower())
                if p.is_dir() and not p.name.startswith(".")]
    except PermissionError:
        raise HTTPException(403, f"접근 권한이 없습니다: {base}")
    return {"path": str(base),
            "parent": str(base.parent) if base.parent != base else None,
            "dirs": dirs, "drives": _fs_roots(), "current_root": str(ROOT)}


class MkdirReq(BaseModel):
    path: str
    name: str


@app.post("/api/fs/mkdir")
def fs_mkdir(req: MkdirReq):
    """저장 위치 픽커에서 새 폴더 만들기 — 탐색기로 나갔다 올 필요가 없게."""
    base = Path(req.path).expanduser()
    if not base.is_dir():
        raise HTTPException(404, f"폴더가 없습니다: {base}")
    name = req.name.strip().rstrip(".")
    if not name or set(chr(92) + '/:*?"<>|') & set(name):
        raise HTTPException(400, '폴더 이름이 비었거나 \\ / : * ? " < > | 가 들어 있습니다')
    p = (base / name).resolve()
    if p.exists():
        if p.is_dir():
            return {"path": str(p), "existed": True}   # 이미 있으면 그리로 들어간다
        raise HTTPException(400, f"같은 이름의 파일이 있습니다: {name}")
    try:
        p.mkdir()
    except OSError as e:
        raise HTTPException(400, f"만들지 못했습니다: {e}")
    return {"path": str(p), "existed": False}


@app.post("/api/root/recheck")
def root_recheck():
    """사라졌던 저장 위치가 돌아왔는지 다시 본다 — 드라이브를 꽂고 누른다.

    설정은 건드리지 않는다. 경로가 살아 있으면 그리로 되돌아가고, 아니면 어디에
    무엇이 없는지 그대로 알려준다.
    """
    saved = _saved_root()
    if saved is None:
        return {"ok": False, "path": _saved_root_str(), "root": str(ROOT)}
    _switch_root(saved)
    return {"ok": True, "root": str(ROOT)}


class RootReq(BaseModel):
    path: str


@app.post("/api/root")
def set_root(req: RootReq):
    """저장 위치 변경. 열려 있던 세션은 옛 경로를 가리키므로 함께 버린다."""
    p = Path(req.path).expanduser()
    if not p.is_dir():
        # 첫 실행에서는 아직 없는 폴더를 고를 수 있어야 한다. 다만 **부모는 있어야**
        # 만든다 — 드라이브 문자나 상위 폴더 오타로 엉뚱한 트리가 생기는 걸 막는다.
        if not p.parent.is_dir():
            raise HTTPException(400, f"상위 폴더가 없습니다: {p.parent}")
        try:
            p.mkdir(parents=False)
        except OSError as e:
            raise HTTPException(400, f"폴더를 만들 수 없습니다: {p} ({e.strerror})")
    _switch_root(p)
    # 고른 위치를 목록에 더한다 — 여러 곳을 오가는 사람이 매번 폴더를 찾지 않게.
    roots = _saved_roots()
    if str(ROOT) not in roots:
        roots.append(str(ROOT))
    _write_roots(roots, str(ROOT))
    return {"root": str(ROOT), "roots": _roots_json()}


def _roots_json() -> list[dict]:
    """목록 한 줄씩 — 지금 보고 있는 곳인가, 지금 닿는 곳인가."""
    cur = str(ROOT)
    return [{"path": p, "current": p == cur,
             "exists": Path(p).expanduser().is_dir()}
            for p in _saved_roots()]


@app.get("/api/roots")
def roots_list():
    return {"roots": _roots_json(), "current": str(ROOT)}


class RootSelReq(BaseModel):
    path: str


@app.post("/api/root/select")
def root_select(req: RootSelReq):
    """등록해 둔 위치로 갈아탄다. 목록에 없는 곳은 받지 않는다 —
    새 위치는 폴더를 골라 더하는 길(`/api/root`)로만 들어온다."""
    if req.path not in _saved_roots():
        raise HTTPException(400, "목록에 없는 저장 위치입니다")
    p = Path(req.path).expanduser()
    if not p.is_dir():
        raise HTTPException(404, f"지금은 닿지 않는 위치입니다: {p}")
    _switch_root(p)
    _write_roots(_saved_roots(), str(ROOT))
    return {"root": str(ROOT), "roots": _roots_json()}


@app.post("/api/root/forget")
def root_forget(req: RootSelReq):
    """목록에서만 뺀다 — 폴더와 그 안의 환자 자료는 그대로 둔다."""
    if req.path == str(ROOT):
        raise HTTPException(400, "지금 쓰는 위치는 뺄 수 없습니다")
    _write_roots([p for p in _saved_roots() if p != req.path], str(ROOT))
    return {"roots": _roots_json()}


@app.get("/api/folder")
def folder_contents(folder: str):
    """환자 폴더 안을 그대로 보여준다 — 무엇이 이미 있는지 보고 사진을 넣게.

    파일 이름·종류·크기만 나열한다. 차수 이력은 PPT 라벨이 진실이라 여기서
    사진 파일명을 해석하지 않는다.
    """
    d = _patient_path(folder, "폴더")
    try:
        ids = _parse_folder(
            d.name,
            **_ID_RULES, label="폴더명")
    except N.NamingError:
        ids = None

    entries = _patient_files(d)
    items = [{
        "name": f.relative_to(d).as_posix(), "size": f.stat().st_size,
        "kind": ("ppt" if f.suffix.lower() == ".pptx"
                 else "deck" if f.suffix.lower() in DECK_EXT      # .ppt · .show
                 else "photo" if f.suffix.lower() in IMG_EXT else "other"),
    } for f in entries]
    # 이 환자의 PPT 로 자동 선택된 파일 — 화면이 "선택됨"으로 표시한다.
    picked = _find_ppt(entries, d, ids) if ids else None
    sel = picked.relative_to(d).as_posix() if picked else None
    if picked is not None:
        for it, e in zip(items, entries):
            if e == picked:
                it["selected"] = True
                break
    return {"folder": d.name, "path": str(d), "items": items, "ppt": sel}


class PptPickReq(BaseModel):
    folder: str
    ppt: str            # 환자 폴더 기준 상대경로


@app.post("/api/folder/ppt")
def folder_pick_ppt(req: PptPickReq):
    """이어붙일 덱을 사람이 고른다.

    고르는 규칙(바로 아래 우선 · 마지막에 쓴 것 기억)이 대부분 맞지만, 한 번
    어긋나면 되돌릴 길이 있어야 한다 — 잘못 기억된 채로 두면 이후 모든 차수가
    엉뚱한 덱으로 가고, 한 환자의 기록이 둘로 갈린다.
    """
    d = _patient_path(req.folder)
    p = (d / req.ppt).resolve()
    if d not in p.parents or p.suffix.lower() != ".pptx" or not p.is_file():
        raise HTTPException(400, "그 폴더 안의 .pptx 파일이어야 합니다")
    rel = p.relative_to(d).as_posix()
    _remember_ppt(str(d), rel)
    return {"ok": True, "ppt": rel}


class FolderRenameReq(BaseModel):
    folder: str                        # 지금 이름
    name: str                          # 바꿀 이름


def _move_ppt_choice(old: str, new: str) -> None:
    """기억해 둔 덱을 새 폴더 이름으로 옮긴다.

    열쇠가 **폴더 경로**라, 이름을 바꾸면 그냥 두었을 때 기억을 잃는다 — 다음
    차수가 엉뚱한 덱으로 갈 수 있다.
    """
    try:
        with _edit_settings() as d:
            choice = d.get("ppt_choice")
            if not isinstance(choice, dict):
                return
            got = choice.pop(N.nfc(old), None) or choice.pop(N.nfc(Path(old).name), None)
            if got is not None:
                choice[N.nfc(new)] = got
    except OSError:
        pass


@app.post("/api/folder/rename")
def folder_rename(req: FolderRenameReq):
    """환자 폴더의 이름을 고친다.

    폴더 이름은 이 프로그램에서 **환자 신원의 출처**다 — 사진 이름도 차수 폴더도
    거기서 나온다(`_build_plan`). 그래서 덱과 교정번호가 어긋나면 고칠 곳은
    폴더 이름이다. 탐색기에서 하면 창을 오가며 손으로 맞춰야 하고, 그러다 사본이
    생겨 **어느 쪽을 고쳤는지 잃는다** — 실제로 그렇게 막혔다. 여기서 하면 고친
    직후 그 이름으로 다시 읽는다.
    """
    root = ROOT.resolve()
    src = _patient_path(req.folder)

    name = (req.name or "").strip().strip(".")
    if not name:
        raise HTTPException(400, "새 폴더 이름을 적어 주세요")
    if set(chr(92) + '/:*?"<>|') & set(name):
        raise HTTPException(400, '폴더 이름에 \\ / : * ? " < > | 는 쓸 수 없습니다')
    dst = (root / name).resolve()
    if dst.parent != root:
        raise HTTPException(400, "저장 위치 바로 아래여야 합니다")
    if dst == src:
        return {"ok": True, "folder": src.name, "changed": False}
    if dst.exists():
        raise HTTPException(409, f"같은 이름의 폴더가 이미 있습니다: {name}")

    # 규칙에 맞아야 목록에 다시 뜬다 — 아니면 '표시하지 않은 폴더' 로 빠져,
    # 고쳤는데 사라진 것처럼 보인다.
    try:
        _parse_folder(name, label="폴더명",
                      **_ID_RULES)
    except N.NamingError as e:
        raise HTTPException(400, str(e))

    try:
        src.rename(dst)
    except OSError as e:
        raise HTTPException(409, "이름을 바꾸지 못했습니다 — 폴더나 그 안의 파일이 "
                                 f"다른 프로그램에서 열려 있을 수 있습니다 ({type(e).__name__})")
    _move_ppt_choice(str(src), str(dst))
    S.append_audit(LOG_FILE, {"event": "folder_rename",
                              "from": src.name, "to": dst.name})
    return {"ok": True, "folder": dst.name, "changed": True}


def _use_template(s: "Session", tpl) -> None:
    s.tpl = tpl
    s.slot_windows, s.slide_cm = dict(tpl.slot_windows), tpl.slide_cm


def _template_of(prs):
    """이 환자 PPT 를 만든 템플릿. 새겨 둔 것이 없으면 우리 양식이거나 손으로 만든 것이다."""
    for slide in reversed(list(prs.slides)):
        st = Rd.read_stamp(slide)
        if st:
            return _HUB.load(st["template"], st["rev"]).fit_to((emu_to_cm(prs.slide_width), emu_to_cm(prs.slide_height)))
    return TPL


def _same_arrangement(windows: dict[str, WindowCm], tpl) -> bool:
    """직전 차수의 배치가 이 템플릿과 같은 모양인가 — 자리마다 가장 가까운 템플릿 칸이 제 칸인가."""
    def mid(w):
        return w.x + w.w / 2, w.y + w.h / 2
    want = {k: mid(w) for k, w in tpl.slot_windows.items() if k not in tpl.absent}
    for k, w in windows.items():
        if k not in want:
            continue
        x, y = mid(w)
        if min(want, key=lambda q: (want[q][0] - x) ** 2 + (want[q][1] - y) ** 2) != k:
            return False
    return True


class OpenReq(BaseModel):
    folder: str | None = None          # 기존 환자: 폴더명
    name: str | None = None            # 새 환자: 식별자 3종
    hospital_id: str | None = None
    ortho_id: str | None = None
    # 확인 줄에서 고친 값 — 이번 차수 글자, 새 슬라이드를 넣을 자리
    visit: str | None = None
    # Fastest Lap — 덱을 읽어 차수·레이아웃은 물려받되 **쓰지는 않는다**.
    # 사진만 환자 폴더에 저장하고, 차수는 사람이 PowerPoint 에서 추가한다.
    fast: bool = False
    insert_after: int | None = None   # 이 번호의 슬라이드 **뒤**에 (0 = 맨 앞)
    visit_word: str | None = None     # 라벨에 쓸 낱말 (재진 · F/U · 디본딩)
    template: str | None = None       # 새 PPT 에 쓸 템플릿. 없으면 기본 템플릿


@app.post("/api/session")
def session_open(req: OpenReq):
    """
    세션 시작 (초진/재진 통합).
      - folder 지정   → 기존 환자 폴더를 연다
      - 식별자 지정   → 새 환자. 폴더가 이미 있으면 409로 막고 목록에서 고르게 한다
    차수와 모드는 폴더 내용에서 서버가 판정한다.
    """
    root = ROOT
    dig = _ID_RULES

    if req.folder:
        d = _patient_path(req.folder)
        try:
            ids = _parse_folder(d.name, label="폴더명", **dig)
        except N.NamingError as e:
            raise HTTPException(400, str(e))
    else:
        try:
            # 병원번호는 요구하지 않는다 — 값이 있으면 형식만 검사하고, 비어
            # 있으면 이름을 만들 때 그 블록을 뺀다. 나중에 검수 화면의
            # 환자정보 칸으로 채울 수 있다.
            ids = N.validate_identifiers(req.name, req.hospital_id, req.ortho_id,
                                         require_hospital=False, **dig)
        except N.NamingError as e:
            raise HTTPException(400, str(e))
        d = root / _gen_folder_name(ids)
        if d.exists():
            return JSONResponse(status_code=409, content={
                "error": "patient_exists", "folder": d.name,
                "detail": f"이미 등록된 환자입니다: {d.name} — 목록에서 선택해 이어서 진행하세요"})

    visits: list[str] = []            # 차수 이력의 진실은 PPT 뿐이다
    ppt_path = d / _gen_ppt_name(ids)
    if d.is_dir():
        # 옛 형식 이름이거나 하위 폴더에 있어도 찾아낸다. 기억해 둔 파일이 있으면
        # 생성 이름보다 그쪽이 이긴다 — 지난번에 이어붙인 덱으로 계속 가야 한다.
        hit = _find_ppt(_patient_files(d), d, ids)
        if hit is not None:
            ppt_path = hit
    has_ppt = ppt_path.exists()

    # mode = PPT를 어떻게 만들 것인가. 기존 PPT가 있어야만 'revisit'(이어붙이기).
    s = Session("revisit" if has_ppt else "first", ids, N.next_visit_letter(visits))
    s.fast = bool(req.fast)
    s.patient_dir = d
    if not has_ppt and not s.fast:
        _use_template(s, _HUB.load(req.template or _HUB.default_id()))
    if has_ppt:
        s.ppt_path = ppt_path
        try:
            prs = _HUB.open_deck(ppt_path)
        except PermissionError:
            raise HTTPException(409, "PPT가 다른 프로그램(PowerPoint)에서 열려 "
                                     "있습니다 — 닫은 뒤 다시 시도해 주세요")
        # 차수 장부를 **먼저** 센다 — 레이아웃·기준영상·표기·계측선이 모두 같은
        # 한 장(직전 차수)에서 와야 하고, 그 장을 여기서 한 번 정한다.
        if not s.fast:
            if _HUB.needs_confirm(prs):          # 손으로 만든 PPT 는 처음 한 번 확인받는다
                shutil.rmtree(s.tmp, ignore_errors=True)
                return JSONResponse(status_code=409, content={
                    "error": "deck_confirm", "folder": d.name, "detail": "처음 여는 PPT 입니다"})
            _use_template(s, _template_of(prs))
        s.slide_cm = (emu_to_cm(prs.slide_width), emu_to_cm(prs.slide_height))
        scan = Rd.scan_ppt_visits(prs, cfg)
        src_no = _prev_visit_slide_no(scan)
        s.slot_windows = _layout_from_ppt(prs, src_no, s.tpl)
        ref_windows = s.slot_windows
        if s.tpl.made and not _same_arrangement(s.slot_windows, s.tpl):
            s.slot_windows = dict(s.tpl.slot_windows)     # 배치가 다른 PPT — 새 장은 템플릿대로
        # 기준영상도 그 PPT의 창으로 복원해야 정합이 같은 좌표계에서 이뤄진다.
        # **Fastest Lap 은 복원하지 않는다.** 그쪽 기준은 사람이 떨어뜨린 사진에서
        # 오고(fastlap._ref_bake), 여기서 되살린 그림은 곧바로 덮이거나 버려진다 —
        # 차수마다 다섯 장을 디코드하는 값이 통째로 헛돈다.
        seen = {} if s.fast else Rd.read_all_visits(prs, cfg, PPC, ref_windows)
        s.references = Rd.references_for_registration(seen) if seen else {}
        if s.tpl.made:
            Rd.refit_references(s.references, s.slot_windows, PPC)
        if not s.references and not s.fast:
            # PPT 는 찾았는데 기준영상이 0 — 라벨(차수)을 못 읽었거나 십자뷰가
            # 인식 조건에 안 맞는 것이다. 정합이 왜 안 됐는지 나중에 추적하게 남긴다.
            S.append_audit(LOG_FILE, {
                "event": "references_empty", "patient": d.name,
                "ppt": ppt_path.name, "slides": len(prs.slides._sldIdLst),
                "cross_slides": len(seen)})
        # 장부는 위에서 이미 셌다(레이아웃이 그 결과를 쓴다). 목록 화면과 세션이
        # 다른 차수를 말하면 확인 줄이 거짓말이 되므로 같은 스캔을 함께 쓴다.
        ppt_letters = [v["visit"] for v in scan["visits"]]
        if ppt_letters:
            visits = sorted({*visits, *ppt_letters}, key=N.letter_to_num)
            s.visit = N.next_visit_letter(visits)
        # 저장 검토가 보여줄 덱 사실 — 같은 스캔에서 온다. 새 장의 기본 자리는
        # 확정이 쓰는 규칙(_revisit_insert_index) 그대로다.
        s.ppt_slides = scan["slides"]
        s.insert_default = _revisit_insert_index(prs, scan)
        # 재진 라벨은 이 덱의 표기를 따른다 — **직전 차수 슬라이드**의 지문이다.
        # 규칙을 여기서 다시 쓰지 않고 장부가 셈해 둔 것을 그대로 받는다: 예전에는
        # 여기서 "순서상 마지막 라벨"을 따로 골라, 장 순서가 차수와 어긋난 덱에서
        # 확인 줄과 실제로 적히는 표기가 갈릴 수 있었다.
        s.label_fp = scan.get("label_fp")
        s.first_date = _first_visit_date(seen)
        try:
            # 수제 라벨 위치·폰트 상속 — 있으면 좋은 것이라, 어떤 실패도
            # 세션 열기를 막으면 안 된다 (스타일 없이 기본 규칙으로 간다).
            s.label_style = Rd.last_label_style(prs, cfg)
            s.status_style = Rd.last_status_style(prs, cfg)
            # 통째 복사 상속용 원본 상자 XML — 있으면 속성 상속 대신 이걸 쓴다
            s.inherit_sp = Rd.last_label_status_xml(prs, cfg)
        except Exception:                                # noqa: BLE001
            s.label_style = None
            s.status_style = None
            s.inherit_sp = {}
        if s.tpl.made:                     # 글과 글꼴은 양식이 정한다 — 물려받을 것이 없다
            s.label_style = s.status_style = None
            s.inherit_sp = {}
        s.period_hist = {k: _period_history(seen, lab) for k, lab in PERIOD_KEYS.items()}
        # 기준일은 대개 "어느 차수부터" 다 — 파싱한 차수 날짜를 후보로 남긴다
        s.visit_dates = [{"visit": v["visit"], "date": v["date"]}
                         for v in scan["visits"] if v.get("date")]
        # 그 장에 그려진 계측선을 읽어 검수 판에 겹쳐 보여준다 — 확정하면 그 자리로
        # 따라오기 때문이다. 레이아웃과 **같은 장**이다.
        if src_no is not None:
            s.prev_lines = _slide_lines([(src_no, prs.slides[src_no - 1])]).get(src_no, [])
    elif s.visit == "A":
        # 오늘이 초진이다 — 경과 개월은 0.
        s.first_date = datetime.now().strftime(cfg.ppt.info_date_format)

    # 확인 줄에서 고친 값 — 서버가 한 번 더 검증한다 (의료 기록물, 이중 잠금)
    if req.visit:
        v = req.visit.strip().upper()
        if not re.fullmatch(r"[A-Z]{1,2}", v):
            raise HTTPException(400, "차수는 영문 대문자 1~2글자여야 합니다")
        if v in visits:
            raise HTTPException(400, f"차수 {v} 는 이미 이 PPT에 있습니다")
        s.visit = v
    if req.insert_after is not None:
        last = scan["slides"] if has_ppt else 0
        if not 0 <= req.insert_after <= last:
            raise HTTPException(
                400, f"슬라이드 위치는 0~{last} 사이여야 합니다 (0 = 맨 앞)")
        s.insert_after = int(req.insert_after)
    if req.visit_word:
        # 목록에 없는 낱말은 받지 않는다 — 라벨은 다음 차수에 되읽어야 하는 글이라,
        # 아무 글자나 들어가면 그 덱의 차수 이력이 거기서 끊긴다.
        w = req.visit_word.strip()
        if w.lower() not in {x.lower() for x in Rd.VISIT_WORDS}:
            raise HTTPException(400, f"쓸 수 없는 표기입니다: {w}")
        s.visit_word = w
    s.prev_visits = list(visits)
    SESSIONS[s.id] = s

    return {"session_id": s.id, "mode": s.mode, "visit": s.visit, "fast": s.fast,
            # Fastest Lap 의 얼굴 검수 창. 본편은 케이스 덱의 자리마다 창이 달라
            # 여기 실을 수 없지만, 저쪽은 사진 단위라 창이 하나뿐이다.
            **({"face_window": _FL.face_window_json()} if s.fast else {}),
            "prev_visits": visits, "folder": d.name,
            "folder_exists": d.is_dir(), "ppt_exists": has_ppt,
            "windows": _windows_json(s.slot_windows),
            "case": _face_layout_json(s.tpl, s.mode),
            "style": _HUB.style_of(s.tpl),
            "template": {"id": s.tpl.id, "rev": s.tpl.rev, "name": s.tpl.name},
            "ids": {"name": ids.name, "hospital_id": ids.hospital_id,
                    "ortho_id": ids.ortho_id}}


# ── 업로드 + 분류 (+ 재진 정합) ───────────────────────────────────────────────
def _choose_refs(refs_by_visit: dict[str, np.ndarray],
                 cur_visit: str) -> dict[str, np.ndarray]:
    """기준영상 후보를 **먼저 쓸 것부터** 담아 돌려준다.

    기본은 직전 차수다 — 바로 앞 회차와 같은 구도로 놓는 것이 이 도구의 목적이고,
    사람이 기대하는 결과이기도 하다. 초진(A)은 직전 정합이 실패했을 때만 쓰는
    안전망으로 남긴다: 직전만 연쇄로 따라가면 이전 차수의 배치 오차가 그대로
    물려 내려가는데, 초진이라는 고정점이 그 사슬을 끊는다.
    """
    if not refs_by_visit:
        return {}
    letters = sorted(refs_by_visit, key=N.letter_to_num)
    prev = [l for l in letters if N.letter_to_num(l) < N.letter_to_num(cur_visit)]
    chosen = {}
    if prev:
        chosen[f"직전({prev[-1]})"] = refs_by_visit[prev[-1]]
    if "A" in refs_by_visit and "A" not in [p for p in prev[-1:]]:
        chosen[f"초진(A)"] = refs_by_visit["A"]
    return chosen or {f"기준({letters[-1]})": refs_by_visit[letters[-1]]}


# 사진 투입(Setup)과 자동 분류(Pre-processing)를 분리한다.
# 붙어 있으면 "사진 몇 장 더 넣고 분류만 다시" 같은 게 불가능하다.
# JPEG이고 EXIF 회전이 없으면 원본 바이트를 그대로 둔다(무손상).
# 회전이 있으면 그때만 픽셀에 굽는다 — PowerPoint는 EXIF 회전을 무시하므로
# 원본을 그대로 넣으면 화면에선 똑바른 사진이 PPT에선 누워 버린다.
EXIF_ORIENT, EXIF_SUB_IFD = 274, 0x8769
EXIF_DT_TAGS = (36867, 36868)      # DateTimeOriginal, DateTimeDigitized
# 서브초(SubSecTime*). EXIF 의 촬영시각은 초까지만이라, 한 자리를 연달아 찍는
# 구내·안모 촬영에서는 같은 초에 여러 장이 몰려 순서가 안 갈린다. 기종에 따라
# 없을 수 있고, 있으면 1/10~1/1000초까지 들어온다.
EXIF_SUBSEC = {36867: 37521, 36868: 37522, 306: 37520}
EXIF_IMAGE_NUMBER = 37393          # ImageNumber — 기록하지 않는 기종이 더 많다
LOSSLESS_EXT = {".jpg", ".jpeg"}
# python-pptx 가 PPT 에 넣어 주는 포맷. 여기 없는 것은 반드시 다시 인코딩해야
# 한다 — 예를 들어 일부 카메라의 .jpg 는 실제로 MPO(다중 프레임 JPEG)라서,
# 확장자만 믿고 원본을 넘기면 확정 단계에서 통째로 실패한다.
PPTX_IMAGE_FORMATS = {"BMP", "GIF", "JPEG", "PNG", "TIFF", "WMF"}
_DIGITS = re.compile(r"\d+")


def _subsec_us(raw) -> int:
    """SubSecTime('83', '0421' …) → microsecond. 소수점 이하 자릿수를 그대로 해석."""
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())[:6]
    return int(digits.ljust(6, "0")) if digits else 0


def _exif_facts(im) -> tuple[int, datetime | None, int | None]:
    """(회전 플래그, 촬영시각, 일련번호). 읽을 수 없으면 (1, None, None).

    촬영시각은 서브초가 있으면 microsecond 까지 채운다 — 초 단위로만 두면
    연달아 찍은 사진의 순서가 동률이 되어 정렬이 무의미해진다(_shot_order_key).
    """
    try:
        ex = im.getexif()
    except Exception:
        return 1, None, None
    orient = ex.get(EXIF_ORIENT) or 1
    sub = {}
    try:
        sub = ex.get_ifd(EXIF_SUB_IFD) or {}
    except Exception:
        pass
    raw_seq = sub.get(EXIF_IMAGE_NUMBER, ex.get(EXIF_IMAGE_NUMBER))
    try:
        seq = int(raw_seq) if raw_seq is not None else None
    except (TypeError, ValueError):
        seq = None
    for tag, src in ((EXIF_DT_TAGS[0], sub), (EXIF_DT_TAGS[1], sub), (306, ex)):
        raw = src.get(tag)
        if not raw:
            continue
        try:
            dt = datetime.strptime(str(raw).strip(), "%Y:%m:%d %H:%M:%S")
        except ValueError:
            continue
        us = _subsec_us(src.get(EXIF_SUBSEC[tag], sub.get(EXIF_SUBSEC[tag])))
        return orient, dt.replace(microsecond=us), seq
    return orient, None, seq


def _name_seq(name: str | None) -> int:
    """파일명 안의 마지막 숫자 뭉치 (IMG_1234.JPG → 1234). 없으면 −1."""
    nums = _DIGITS.findall(Path(name or "").stem)
    return int(nums[-1]) if nums else -1


def _shot_order_key(p: "Photo", idx: int) -> tuple:
    """촬영 순서 정렬 키.

    EXIF 가 부실한 기종을 위해 단계적으로 물러난다:
      1) 촬영시각(서브초까지) 2) EXIF 일련번호 3) 파일명 끝 숫자 4) 업로드 순서

    카메라는 대개 파일명에도 촬영 순서대로 번호를 매기므로 3)만으로도 실무에서는
    거의 맞는다. 맨 뒤에 업로드 순서가 있어 어떤 경우에도 결과가 결정적이다.
    """
    return (0 if p.taken_at else 1,          # 시각을 아는 사진이 앞
            p.taken_at or datetime.min,
            p.exif_seq if p.exif_seq is not None else -1,
            _name_seq(p.orig_name),
            idx)


_STAGE_EXEC = ThreadPoolExecutor(3, thread_name_prefix="stage")


def _stage_one(s: "Session", uf: UploadFile, pool: str) -> "Photo | None":
    """사진 한 장을 임시 폴더에 담는다. 열지 못하면 None."""
    from PIL import Image as _Im, ImageOps as _Ops
    data, name, small = uf.file.read(), uf.filename, None
    try:
        with _Im.open(io.BytesIO(data)) as im:
            im.load()
            orient, taken, seq = _exif_facts(im)
            pid = uuid.uuid4().hex[:10]
            dst = s.tmp / f"{pid}.jpg"
            ext = Path(name or "").suffix.lower()
            # 확장자가 아니라 **실제 포맷**을 본다. .jpg 로 저장된 MPO 를
            # 그대로 넘기면 여기서는 통과하고 확정에서 터진다.
            if (ext in LOSSLESS_EXT and im.format == "JPEG"
                    and orient in (0, 1)):
                dst.write_bytes(data)          # 원본 그대로 — EXIF·화질 보존
                pw, ph = im.size
                small = im.convert("RGB").resize((224, 224), _Im.BILINEAR)
            else:
                fixed = _Ops.exif_transpose(im)
                # exif_transpose 가 Orientation 태그를 지우므로 EXIF(촬영시각 등)를
                # 실어도 이중 회전이 없다. 재인코딩 때 EXIF 가 통째로 사라지던
                # 것을 보존한다.
                fixed.convert("RGB").save(dst, "JPEG", quality=95, subsampling=0,
                                          exif=fixed.getexif().tobytes())
                pw, ph = fixed.size
    except Exception:
        return None                                 # 이미지가 아니거나 깨진 파일
    photo = Photo(pid, dst, pw, ph)
    photo.pool, photo.small = pool, small
    photo.orig_name = name or dst.name
    photo.taken_at = taken
    photo.exif_seq = seq
    # 촬영시각을 파일 시각으로 새겨 둔다. 확정 때 copy2로 그대로 따라가서
    # 환자 폴더의 사진이 "찍은 날"을 갖게 된다.
    if taken:
        ts = taken.timestamp()
        os.utime(dst, (ts, ts))
    return photo


async def _stage_photos(s: "Session", files: list[UploadFile],
                        pool: str = "cur") -> tuple[list[Photo], list[str]]:
    """세션 임시폴더에 저장만 한다. 분류는 하지 않는다.

    `pool` 은 Fastest Lap 의 두 드롭존을 가른다 — 'cur'(오늘) | 'ref'(정합용 기준).
    본편은 언제나 'cur' 이다. 반환: (담은 사진, 열지 못해 뺀 파일 이름) — 뺀 것을 말하지
    않으면 사진이 빠진 줄 모르고 확정한다.
    """
    loop = asyncio.get_running_loop()
    got = await asyncio.gather(*(loop.run_in_executor(_STAGE_EXEC, _stage_one, s, uf, pool)
                                 for uf in files))
    staged = [p for p in got if p is not None]
    skipped = [uf.filename or "이름 없는 파일" for uf, p in zip(files, got) if p is None]
    s.photos.extend(staged)
    # 초진(A)의 초진일은 세션을 만든 날이 아니라 **사진을 찍은 날**이다. 세션 생성
    # 시점에는 사진이 없어 작업일을 임시로 넣는데, EXIF 가 도착하는 여기서 바로잡는다.
    # (재진은 이전 PPT 에서 읽은 초진일이 진실이므로 건드리지 않는다.)
    if s.visit == "A":
        pd = _photo_date(s)
        if pd:
            s.first_date = pd.strftime(cfg.ppt.info_date_format)
    return staged, skipped


@app.post("/api/photos/{sid}")
async def add_photos(sid: str, files: list[UploadFile] = File(...)):
    s = get_session(sid)
    staged, skipped = await _stage_photos(s, files)
    return {"added": len(staged), "skipped": skipped,
            "photos": [_photo_json(s, p) for p in s.photos]}


def _clear_photos(s: "Session") -> int:
    """담아둔 사진과 **그에 딸린 상태**를 모두 비운다. 반환값은 지운 장수.

    한 장씩 지우는 것과 다른 점이 여기다. 목록만 비우면 겉보기엔 깨끗한데 속은
    아닌 세션이 남는다:
      · 상자에 없는 사진의 열쇠가 남으면 그 뒤 **모든 응답이 404** 로 넘어진다
      · 계산 기록이 남으면 새로 올린 사진이 '이미 했다' 로 **정합을 건너뛴다**
      · 얼굴 자리에 유령 배정이 남는다

    **기준영상은 모드에 따라 다르다.** 본편의 것은 이전 차수 슬라이드에서 복원한
    것이라 사진과 무관하니 그대로 두고, Fastest Lap 의 것은 사람이 떨어뜨린
    사진을 구운 것이라 함께 지운다.
    """
    with s.lock:
        gone = s.photos
        s.photos = []
        s.bins, s.ref_bins = {}, {}
        s.framed, s.face_framed = {}, {}
        s.progress = {}
        s.ref_src = {}
        if s.fast:
            s.references = {}
        s.face_slots, s.face_editors, s.face_editors0 = {}, {}, {}
        s.face_framing, s.face_frames = {}, {}
        s.face_manual = False
        s.extra, s.extra_editors = [], {}
        # 초진일은 사진의 EXIF 에서 왔다 — 사진이 없으면 근거도 없다.
        if s.visit == "A":
            s.first_date = None
    for p in gone:
        p.path.unlink(missing_ok=True)
    # 썸네일 등 파생 파일도 함께 — 남겨 두면 임시 폴더만 부푼다.
    for q in s.tmp.glob("card_*"):
        q.unlink(missing_ok=True)
    return len(gone)


@app.delete("/api/photos/{sid}")
def drop_all_photos(sid: str):
    """담아둔 사진을 통째로 비운다 — 잘못 넣었을 때 처음부터 다시 담기 위한 것.

    **세션은 살려 둔다.** 고른 환자와 차수는 그대로 두고 사진만 비우는 것이 이
    버튼의 뜻이다 — `⌂ 홈화면` 은 그 둘까지 버리고 목록으로 돌아간다.
    """
    s = get_session(sid)
    return {"removed": _clear_photos(s), "photos": [], "review": _review_json(s)}


@app.delete("/api/photos/{sid}/{pid}")
def drop_photo(sid: str, pid: str):
    s = get_session(sid)
    photo = _photo(s, pid)
    _detach(s, pid)
    s.photos = [p for p in s.photos if p.id != pid]
    photo.path.unlink(missing_ok=True)
    _resync_faces(s)
    return {"photos": [_photo_json(s, p) for p in s.photos]}


def _prewarm_refs(s: "Session", refs: list[np.ndarray]) -> None:
    """재진: 사람이 분류를 살피는 동안 기준 사진의 치아를 미리 찾아 둔다."""
    for img in refs:
        if SESSIONS.get(s.id) is not s:
            return
        try:
            Reg.centers(img, use_gate=True)
        except Exception:                                         # noqa: BLE001
            return


@app.post("/api/classify/{sid}")
def classify_session(sid: str):
    """투입된 사진을 분류하고 슬롯을 자동 배정한다.

    **정합·프레이밍은 안 한다** — `/api/register` 가 한다. 이유는 `_frame` 참고.
    """
    s = get_session(sid)
    _classify(s, s.photos)
    if s.mode == "revisit" and "pytest" not in sys.modules:
        first = [next(iter(r.values())) for r in
                 (_choose_refs(s.references.get(k, {}), s.visit) for k in s.slots) if r]
        threading.Thread(target=_prewarm_refs, args=(s, first), daemon=True).start()
    return {"photos": [_photo_json(s, p) for p in s.photos], "review": _review_json(s)}


class RegisterReq(BaseModel):
    slots: list[str] | None = None    # None 이면 배정된 슬롯 전부
    force: bool = False               # 이미 계산한 자리도 다시


@app.post("/api/register/{sid}")
def register_session(sid: str, req: RegisterReq = Body(default=RegisterReq())):
    """배정이 확정된 뒤 도는 무거운 단계. 화면은 슬롯을 하나씩 부르며 진행을 보인다."""
    with _hold(sid) as s:
        done = _frame(s, req.slots, force=req.force)
        return {"done": done, "photos": [_photo_json(s, p) for p in s.photos],
                "review": _review_json(s)}


def _classify(s: "Session", targets: list[Photo]) -> None:
    """라벨을 붙이고 상자에 넣는다. **여기까지가 가볍다.**"""
    thr = cfg.thresholds
    from PIL import Image as _Im
    for photo in targets:
        if photo.small is not None:
            pred = classifier.predict(photo.small, filename=photo.orig_name)
        else:
            with _Im.open(photo.path) as _im:
                pred = classifier.predict(_im.copy(), filename=photo.orig_name)
        photo.label, photo.confidence, photo.probs = pred.label, pred.confidence, pred.probs

    # 같은 클래스가 여러 장이면 경쟁시켜 버리지 않고 한 상자에 쌓는다.
    # 상자 안은 신뢰도 내림차순 — 맨 위가 대표가 된다.
    slot_by_class = cfg.slot_by_class
    for photo in targets:
        if photo.label in slot_by_class:
            _put(s, photo, slot_by_class[photo.label])
        elif photo.label in cfg.face.classes:
            _put(s, photo, "FACE")
        # 그 외(OTHERS 등)는 미배정으로 남긴다 — 검수화면에서 수동 배정/제외 가능
        if photo.confidence < thr.classify_confidence:
            photo.badge = "low"
    for key, lst in s.bins.items():
        if key != "FACE":
            lst.sort(key=lambda pid: -_photo(s, pid).confidence)

    # 얼굴도 촬영 순서대로 한 번 놓아 둔다 — 사람이 빈 판에서 시작하지 않게.
    # 상자부터 촬영순으로 세운다(/api/sort 와 같은 규칙) — 업로드 순서가 뒤섞여
    # 있어도 첫 화면이 곧 촬영 흐름이 된다. 이미 고른 자리가 있으면 건드리지
    # 않는다(재분류로 지워지면 안 된다).
    if not s.face_slots:
        lst = s.bins.get("FACE", [])
        seen = {pid: i for i, pid in enumerate(lst)}
        lst.sort(key=lambda pid: _shot_order_key(_photo(s, pid), seen[pid]))
        _auto_assign_faces(s)


def _frame(s: "Session", slots: list[str] | None = None, *,
           force: bool = False) -> list[str]:
    """슬롯의 초기 구도를 잡는다 — 재진이면 **정합**, 초진이면 **프레이밍 모델**.

    ### 왜 분류와 떨어져 있나

    정합은 "이 사진이 **어느 자리**에 들어가는가"에 딸린 계산이다. 기준영상이 자리마다
    다르므로, 자리가 정해지기 전에 계산하면 값이 틀린다.

    예전에는 `_classify` 가 분류 직후 여기까지 했다. 그래서 분류기가 좌·우를 바꿔
    넣은 걸 사람이 고쳐도 **틀린 자리의 기준영상에 맞춘 배치**가 그대로 남았고,
    OTHERS 로 빠졌다가 수동 배정된 사진은 정합이 아예 없었다. 대표를 다른 장으로
    바꾸면 옛 대표의 배치를 물려받았다.

    이제 화면의 `검수·조정으로` 버튼이 이걸 부른다 — 그 시점에 배정이 확정된다.

    ### 다시 불러도 싸다

    `s.framed` 에 **어느 사진으로 계산했는지**를 남긴다. 대표가 그대로면 건너뛴다.
    좌·우를 고치고 돌아오면 그 두 칸만 돈다. `Reg.centers` 가 이미지 해시로 캐시하니
    기준영상은 캐시 적중이고 새 사진 한 장만 추론한다.

    반환: 실제로 계산한 슬롯 이름들.
    """
    reg_thr = cfg.thresholds.registration.model_dump()
    # 전체를 도는 길이면 **비워진 자리의 기록도 함께 훑는다** — 안 그러면 사진을
    # 뺀 자리에 옛 기록이 남고, 나중에 다른 사진이 오면 '이미 했다'로 건너뛴다.
    want = list(slots) if slots is not None else list(s.slots) + [
        k for k in s.framed if k not in s.slots]
    done: list[str] = []
    for slot in want:
        pid = s.slots.get(slot)
        if pid is None:
            s.framed.pop(slot, None)      # 비워진 자리 — 기록도 지운다
            continue
        if not force and s.framed.get(slot) == pid:
            continue
        photo = _photo(s, pid)
        win = s.slot_windows[slot]

        if s.mode != "revisit":
            _auto_frame(s, photo, win)
            photo.editor0 = photo.editor   # 방금 잡은 구도가 이 자리의 initial-fit
            s.framed[slot] = pid
            done.append(slot)
            continue

        arr = _imread(photo.path)
        refs = _choose_refs(s.references.get(slot, {}), s.visit)
        if not refs:
            # 기준 차수가 없다 — 정합할 대상이 없으니 초진과 같은 처지다.
            photo.ref_visit = None
            S.append_audit(LOG_FILE, {
                "event": "register_skipped", "reason": "no_reference_visits",
                "patient": s.patient_dir.name if s.patient_dir else "",
                "visit": s.visit, "slot": slot})
            _auto_frame(s, photo, win, fallback_badge="manual", bgr=arr)
        else:
            # 기준영상은 "이전 차수 PPT에서 보였던 그림"이라 교합면이면 이미
            # 뒤집혀 있다. 특징점 매칭도 유사변환(det>0)도 거울상은 다루지
            # 못하므로 신규 사진을 같은 방향으로 맞춰서 넣는다. 그러면 결과
            # 변환이 곧 반전 프레임 기준이라 photo.editor 로 그대로 들어간다.
            arr_reg = cv2.flip(arr, 0) if photo.flip_v else arr
            audit_base = {"patient": s.patient_dir.name if s.patient_dir else "",
                          "visit": s.visit, "slot": slot}
            # 정합이 실패하면 아래 else 로 가서 프레이밍 모델이 받는다.
            #
            # pseudo crop: 분할기에 학습 분포(완성본 모습)의 그림을 주고, 매칭도
            # 그 좌표에서 한다 (registration_teeth 독스트링 "좌표계"). 프레이밍
            # 추론은 무반전 원본으로 하고(_auto_frame 과 같은 규약), raw→pseudo 는
            # register 가 마지막에 합성하므로 crop 오차는 전파되지 않는다.
            try:
                pw = Reg.pseudo_frame(arr, framer, photo.label, flip_v=photo.flip_v)
                # 후보를 담긴 순서대로 시도하고 **되는 첫 기준에서 멈춘다**.
                # 점수로 고르면 직전이 멀쩡한데도 초진이 채택될 수 있는데,
                # 사람이 기대하는 것은 "바로 앞 회차와 같은 구도"다.
                best, res = None, None
                for _name, _ref in refs.items():
                    b, r, _ = Reg.register_best(arr_reg, {_name: _ref},
                                                thresholds=reg_thr, prewarp=pw)
                    if res is None or r.ok:
                        best, res = b, r
                    if r.ok:
                        break
            except Exception as e:                              # noqa: BLE001
                # 정합 오류가 검수 진입을 막으면 안 된다 — 남기고 프레이밍으로.
                S.append_audit(LOG_FILE, {
                    "event": "register_error", **audit_base,
                    "error": f"{type(e).__name__}: {e}"[:300]})
                photo.ref_visit = None
                _auto_frame(s, photo, win, fallback_badge="manual", bgr=arr)
                photo.editor0 = photo.editor   # 방금 잡은 구도가 이 자리의 initial-fit
                s.framed[slot] = pid
                done.append(slot)
                continue
            if res.ok:
                photo.editor = registration_to_editor(res.matrix, win, photo.w, photo.h)
                photo.ref_visit = best
                photo.badge = "ok"
                photo.framing = "registration"
            else:
                # 정합 실패 → cover-fit 보다 프레이밍 모델이 낫다. 배지는 '수동'을
                # 유지한다 — 차수 간 정렬이 안 됐다는 사실 자체는 변하지 않는다.
                # 어느 기준에 몇 개가 대응됐고 잔차가 얼마였는지 수치를 남긴다.
                S.append_audit(LOG_FILE, {
                    "event": "register_rejected", **audit_base, "ref": best,
                    "n_matches": res.n_matches, "n_inliers": res.n_inliers,
                    "reproj_error_px": round(res.reproj_error_px, 2),
                    "score": round(res.score, 4)})
                photo.ref_visit = best
                _auto_frame(s, photo, win, fallback_badge="manual", bgr=arr)
        photo.editor0 = photo.editor   # 방금 잡은 구도가 이 자리의 initial-fit
        s.framed[slot] = pid
        done.append(slot)
    return done


# 투입·분류·정합을 한 번에 하는 엔드포인트. 화면은 세 단계로 나눠 부르지만
# (사진을 더 넣고 분류만 다시 돌리는 흐름, 그리고 배정을 확정한 뒤에야 정합),
# 이 한 방 경로는 API 테스트와 외부 자동화가 쓴다 — 그쪽엔 고칠 사람이 없으므로
# 자동 배정을 그대로 확정으로 본다.
@app.post("/api/upload/{sid}")
async def upload(sid: str, files: list[UploadFile] = File(...)):
    s = get_session(sid)
    staged, _skipped = await _stage_photos(s, files)
    _classify(s, staged)
    _frame(s)
    return {"photos": [_photo_json(s, p) for p in s.photos], "review": _review_json(s)}


def _auto_frame(s: "Session", photo, win: WindowCm, fallback_badge: str | None = None,
                bgr=None):
    """프레이밍 모델로 초기 배치를 잡는다. 못 쓰면 cover-fit 으로 물러난다.

    5개 구내 슬롯은 창이 전부 같은 4:3이라 결과가 슬롯에 의존하지 않는다. 그래도 창을
    받아 두는 이유는 나중에 슬롯 크기가 갈라져도 이 함수가 그대로 맞기 때문이다.

    배지 규약: **모델이 있는데 예측을 기각했을 때만** '수동'을 붙인다. 모델 자체가
    없는 설치본에서는 전부 cover-fit 이고 그건 종전 동작이므로 경고할 일이 아니다.
    """
    if framer is None or not framer.has(photo.label or ""):
        photo.editor = EditorState()      # cover-fit — 배율 1, 가운데, 회전 없음
        photo.framing = None
        if fallback_badge:
            photo.badge = fallback_badge
        return
    # 재진 폴백에서는 정합이 이미 디코드한 배열을 넘겨받는다 (6000x4000 JPEG 디코드가
    # 장당 ~114ms라 두 번 읽으면 그대로 두 배가 된다).
    # 프레이밍 모델은 **반전 없는 원본**으로 학습됐다. 교합면은 상하 비대칭이
    # 커서 뒤집어 넣으면 예외 없이 정확도만 조용히 떨어지므로, 추론은 항상
    # 원본으로 하고 결과 좌표만 반전 프레임으로 옮긴다.
    arr = bgr if bgr is not None else _imread(photo.path)
    res = framer.predict(arr, photo.label)
    photo.framing_note = res.method
    if res.ok:
        st = framing_to_editor(res, win, photo.w, photo.h)
        photo.editor = flip_editor_v(st) if photo.flip_v else st
        photo.framing = "model"
        if fallback_badge:
            photo.badge = fallback_badge
    else:
        photo.editor = EditorState()      # cover-fit — 배율 1, 가운데, 회전 없음
        photo.framing = "cover"
        photo.badge = fallback_badge or "manual"


# ── 배정 조작 ─────────────────────────────────────────────────────────────────
def _photo(s, pid) -> Photo:
    for p in s.photos:
        if p.id == pid:
            return p
    raise HTTPException(404, "사진 없음")


def _detach(s, pid) -> None:
    """어느 상자에 있든 빼낸다."""
    for lst in s.bins.values():
        if pid in lst:
            lst.remove(pid)
    # 얼굴 상자를 떠나면 케이스 덱에 잡아 둔 자리도 놓아준다.
    for cell, held in list(s.face_slots.items()):
        if held == pid:
            del s.face_slots[cell]
    # 추가 작업용에서 나가면 거기서 잡은 구도도 버린다 — 그 창 기준 값이라
    # 다른 자리에서는 뜻이 없다. (같은 곳 안에서 순서만 바꿀 때는 _put_extra 가
    # 먼저 챙겨 뒀다가 되돌린다.)
    if pid in s.extra:
        s.extra.remove(pid)
    s.extra_editors.pop(pid, None)
    s.extra_shape.pop(pid, None)
    _photo(s, pid).slot = None


def _sync_flip(s, photo, flips: dict | None = None) -> None:
    """슬롯에 맞춰 반전 여부를 갱신하고, 바뀌면 편집기 값을 그 프레임으로 옮긴다.

    `flip_v` 는 "editor 값이 어느 프레임 기준인가"를 뜻한다. 반전 프레임과 원본
    프레임의 (dx,dy,scale,angle) 은 dy·angle 의 부호만 다르고 **가리키는 사진
    영역은 같으므로**, 잘못 분류된 교합면을 다른 슬롯으로 옮겨도 사용자가 잡아
    둔 구도가 그대로 남는다.

    상자에서 빼기만 할 때(_detach)는 일부러 건드리지 않는다 — 값이 어느 프레임인지는
    변하지 않았고, 다시 어딘가에 넣을 때 여기서 한 번만 맞추면 된다.

    **여기가 `flip_v` 를 쓰는 유일한 자리다** — 나머지는 전부 읽기(굽기·정합·
    프레이밍·화면). 그래서 Fastest Lap 의 다른 규칙도 이 한 곳만 갈라 놓으면
    되고, 공유하는 편집기·정합·저장 코드는 한 줄도 손대지 않는다.
    """
    # 사람이 ↕ 로 고른 사진은 분류가 바뀌어도 그 선택이 이긴다 — 본편(/api/flip)
    # 도 Fastest Lap(/api/fl/flip)도 같다.
    if photo.flip_user:
        return
    if photo.slot == EXTRA_KEY:
        # 추가 작업용은 자리 기본값이 없다 — 들어올 때의 상태(교합면으로 분류돼
        # 뒤집혀 있었으면 뒤집힌 채)를 그대로 두고, 카드·크게 보기·검수의 ↕ 로
        # 사람이 정한다. 거울로 찍은 부분 사진이 여기 오기도 하기 때문이다.
        return
    elif s.fast:
        flips = _flip_defaults() if flips is None else flips
        want = bool(flips.get(photo.pool, {}).get(_category_of(photo) or "", False))
    else:
        want = photo.slot in cfg.flip_v_slots
    if want != photo.flip_v:
        photo.flip_v = want
        photo.editor = flip_editor_v(photo.editor)
        photo.editor0 = flip_editor_v(photo.editor0)


def _put(s, photo, key, at=None) -> None:
    """상자에 넣는다. at=0이면 대표 자리, None이면 맨 뒤."""
    old = next(((k, v.index(photo.id)) for k, v in s.bins.items() if photo.id in v), None)
    _detach(s, photo.id)
    lst = s.bins.setdefault(key, [])
    idx = len(lst) if at is None else max(0, min(int(at), len(lst) + 1))
    # 같은 상자 안에서 아래로 옮길 때, 빼내면서 뒤쪽 인덱스가 한 칸 당겨진다
    if old and old[0] == key and old[1] < idx:
        idx -= 1
    lst.insert(min(idx, len(lst)), photo.id)
    photo.slot = key
    _sync_flip(s, photo)


# ── 추가 작업용 ───────────────────────────────────────────────────────────────
# 슬라이드에 넣지 않는 사진을 손으로 잘라 파일로만 저장하는 자리. 상자 열쇠는
# 'EXTRA' 지만 `bins` 에는 없다 — 자리(슬롯)가 아니라서 대표도, 정합도 없다.
EXTRA_KEY = "EXTRA"
# 편집기 배율의 허용 범위. 슬롯 편집기는 cover 하한만 걸지만, 여기는 레터박스를
# 허용하므로 화면과 같은 눈금 범위로만 막는다.
EXTRA_SCALE = (0.5, 2.0)


def _extra_window(s: "Session", photo=None) -> WindowCm:
    """추가 작업용의 편집 창.

    구내 사진은 구내 정면 슬롯과 **같은 창**(4:3)이다 — 화면이 구내 편집 캔버스를
    그대로 다시 쓴다. 세션의 창을 쓰는 이유는 재진에서 덱의 레이아웃으로 덮인
    창이 화면에 내려가 있어, 굽는 쪽도 같은 창이어야 화면과 결과물이 같기 때문이다.

    **얼굴로 분류된 사진**은 얼굴 창(3:4 세로, Fastest Lap 의 얼굴 검수와 같다)을
    쓴다 — 가로 창에 세로 사진을 넣으면 위아래가 잘리거나 좌우가 비어 손질할 것이
    없다. 사람이 검수의 비율 버튼으로 고른 모양(`s.extra_shape`)이 라벨보다 먼저다
    — 얼굴이 오분류되거나 얼굴 상자에서 옮겨 온 사진을 위해서다. `photo` 를 안
    주면 구내 창(기본값)이다.
    """
    if photo is not None and _extra_shape(s, photo) == "portrait":
        return _FL.FACE_WINDOW
    return s.slot_windows[Z_TOP_SLOT]


def _extra_shape(s: "Session", photo) -> str:
    """추가 작업용 사진의 창 모양 — 고른 것이 있으면 그것, 없으면 라벨(얼굴 → 세로)."""
    got = s.extra_shape.get(photo.id)
    if got in ("portrait", "landscape"):
        return got
    return "portrait" if photo.label in cfg.face.classes else "landscape"


def _put_extra(s, photo, at=None) -> None:
    """추가 작업용에 넣는다. `at` 은 그 목록 안의 자리(None 이면 맨 뒤)."""
    old = s.extra.index(photo.id) if photo.id in s.extra else None
    kept = s.extra_editors.get(photo.id)      # 같은 곳 안에서 순서만 바꾸는 경우
    shape = s.extra_shape.get(photo.id)       # 구도는 그 창 모양 위에서 잡은 것이라 함께 지킨다
    _detach(s, photo.id)
    idx = len(s.extra) if at is None else max(0, min(int(at), len(s.extra) + 1))
    if old is not None and old < idx:
        idx -= 1                               # 빼내면서 뒤쪽이 한 칸 당겨졌다
    s.extra.insert(min(idx, len(s.extra)), photo.id)
    photo.slot = EXTRA_KEY
    if kept is not None:
        s.extra_editors[photo.id] = kept
    if shape is not None:
        s.extra_shape[photo.id] = shape
    # 반전은 들어올 때 상태 그대로 — `_sync_flip` 이 EXTRA 를 건드리지 않는다.
    _sync_flip(s, photo)


def _extra_editor(s: "Session", pid: str) -> EditorState:
    return s.extra_editors.get(pid) or EditorState()


def _editor_json(st: EditorState) -> dict:
    return {"dx": round(st.dx_px, 2), "dy": round(st.dy_px, 2),
            "scale": round(st.scale, 4), "angle": round(st.angle_deg, 3)}


def _extra_json(s: "Session") -> dict:
    """검수 JSON 의 추가 작업용 조각 — 순서 그대로, 편집기 값은 없으면 identity.

    본편과 Fastest Lap 의 검수 응답이 **같은 열쇠**를 싣게 한 곳에 둔다 — 화면의
    추가 작업용 트레이가 두 모드에서 같은 코드로 그려진다.
    """
    win = _extra_window(s)
    wins = {pid: _extra_window(s, _photo(s, pid)) for pid in s.extra}
    return {"extra": list(s.extra),
            "extra_editors": {pid: _editor_json(_extra_editor(s, pid)) for pid in s.extra},
            "extra_window": {"w": win.w, "h": win.h},            # 기본(구내) 창
            # 사진마다의 창 — 얼굴로 분류됐거나 사람이 세로로 고른 사진은 3:4.
            # 화면은 이것을 먼저 본다. 모양은 비율 버튼의 표시에 쓴다.
            "extra_windows": {pid: {"w": w.w, "h": w.h} for pid, w in wins.items()},
            "extra_shapes": {pid: _extra_shape(s, _photo(s, pid)) for pid in s.extra}}


def _category_of(photo) -> str | None:
    """상자 열쇠 → 분류 카테고리. 아직 배정 전이면 라벨을 그대로 쓴다.

    반전 기본값이 **카테고리별**이라 상자가 정해져야 값이 나온다 — 그래서
    `_sync_flip` 은 `_put` 이 자리를 정한 **뒤에** 불린다.
    """
    if photo.slot == "FACE":
        return "FACE"
    return _slot_to_class(photo.slot) or photo.label


def _resync_faces(s: "Session") -> None:
    """얼굴 상자가 바뀌었으면 템플릿 자리도 따라오게 한다.

    이 단계의 약속은 "상자의 n번째 사진 → 양식의 n번째 자리" 하나다. 그런데 그
    대응을 만드는 `_auto_assign_faces` 는 분류할 때 딱 한 번만 돌았다. 그래서

      · 상자에서 한 장을 빼면 그 자리만 빈 채 남고 뒤가 당겨지지 않았고,
      · 순서를 바꾸면 옮긴 사진이 **어느 자리에도 없는** 상태가 됐다.

    화면에서는 "양식 순서대로 안 들어간다"로 보였고, 되돌릴 길은 다음 단계
    TEMPLATE 탭의 '자동 배치' 뿐이었다 — 자동 분류 화면에서는 그런 버튼이 있는
    줄도 모른다.

    사람이 자리를 직접 고르거나 구도를 잡은 뒤에는 건드리지 않는다.
    """
    if s.face_manual:
        return
    _auto_assign_faces(s)


class AssignReq(BaseModel):
    session_id: str
    photo_id: str
    slot: str | None          # 'SLOT_*' | 'FACE' | None(=OTHERS로 빼기)
    at: int | None = None     # 0이면 대표 자리로


@app.post("/api/assign")
def assign(req: AssignReq):
    """상자 사이 이동. at=0이면 대표(슬라이드에 들어갈 사진)로 올린다."""
    s = get_session(req.session_id)
    photo = _photo(s, req.photo_id)
    if req.slot == EXTRA_KEY:
        _put_extra(s, photo, at=req.at)
    elif req.slot:
        _put(s, photo, req.slot, at=req.at)
    else:
        _detach(s, photo.id)
    _resync_faces(s)
    return {"review": _review_json(s), "photos": [_photo_json(s, p) for p in s.photos]}


class FlipReq(BaseModel):
    session_id: str
    photo_id: str
    flip_v: bool


@app.post("/api/flip")
def flip_photo(req: FlipReq):
    """사진 한 장의 상하반전을 사람이 정한다 (본편). Fastest Lap 의 /api/fl/flip 과
    같은 규약이다 — 사람이 고른 값은 자리가 바뀌어도 덮이지 않는다.

    편집기 값은 "반전된 화면 기준"이라 함께 환산한다(`_sync_flip` 과 같다). 정합·
    프레이밍 기록은 지운다 — 기준영상 쪽 방향이 달라졌으니 다음 `/api/register`
    가 그 자리를 다시 돌아야 한다.
    """
    s = get_session(req.session_id)
    photo = _photo(s, req.photo_id)
    photo.flip_user = True
    want = bool(req.flip_v)
    if want != photo.flip_v:
        photo.flip_v = want
        photo.editor = flip_editor_v(photo.editor)
        photo.editor0 = flip_editor_v(photo.editor0)
        if photo.id in s.extra_editors:            # 추가 작업용의 구도는 세션 쪽에 산다
            s.extra_editors[photo.id] = flip_editor_v(s.extra_editors[photo.id])
        for slot, pid in list(s.framed.items()):
            if pid == photo.id:
                del s.framed[slot]
    return {"review": _review_json(s), "photos": [_photo_json(s, p) for p in s.photos]}


class SortReq(BaseModel):
    session_id: str
    slot: str                 # 'FACE' | 'SLOT_*'


@app.post("/api/sort")
def sort_bin(req: SortReq):
    """상자 안을 촬영 순서로 세운다.

    얼굴 사진은 분류기가 정면/45도/측면을 가르지 못해 사람이 자리를 직접 고른다.
    업로드 순서가 뒤섞여 있으면 촬영 흐름을 눈으로 되짚어야 하는데, 촬영 순서로
    세워 두면 그 흐름이 그대로 보인다. 정렬 근거는 _shot_order_key 참고.
    """
    s = get_session(req.session_id)
    lst = s.bins.get(req.slot)
    if lst is None:
        raise HTTPException(400, f"상자 '{req.slot}' 가 없습니다")
    before = list(lst)
    seen = {pid: i for i, pid in enumerate(lst)}
    lst.sort(key=lambda pid: _shot_order_key(_photo(s, pid), seen[pid]))
    # 촬영시각을 하나도 모르면 파일명·업로드 순서로만 세운 것이라 UI가 알려준다.
    known = sum(1 for pid in lst if _photo(s, pid).taken_at)
    # 얼굴 자리 배치는 "정렬한 순서"에 매인 값이다. 순서를 다시 세웠으면 배치도
    # 따라가야 화면과 규약이 어긋나지 않는다.
    placed = _auto_assign_faces(s) if req.slot == "FACE" else 0
    return {"changed": lst != before, "n": len(lst), "with_time": known,
            "placed": placed,
            "review": _review_json(s), "photos": [_photo_json(s, p) for p in s.photos]}


def _auto_assign_faces(s: "Session") -> int:
    """FACE 상자에 세워진 순서대로 얼굴 자리를 채운다. 돌려주는 값은 채운 자리 수.

    분류기는 정면/45도/측면을 가르지 못하지만, 촬영 루틴은 늘 같은 순서다.
    그래서 "촬영순으로 세운 n번째 사진 → n번째 자리"(양식의 `face.1` · `face.2` …)
    라는 고정 대응만으로 자리가 정해진다. 사람이 손으로 고치는 것은 그대로
    가능하고, 다시 정렬하면 이 함수가 그 위를 덮어쓴다.

    같은 태그를 다시 쓰는 자리는 여기서 다루지 않는다 — _face_slots_json 이 첫
    자리를 따라가게 만든다.
    """
    order = _places(s).order
    _auto_assign_manual(s)
    if not order:
        return 0
    pool = list(s.bins.get("FACE", []))
    keep = {k: s.face_slots[k] for k in _places(s).manual if k in s.face_slots}
    book = {k: (s.face_editors.get(k), s.face_editors0.get(k)) for k in keep}
    s.face_slots.clear()
    # 자리에 다른 사진이 들어오므로 잡아 둔 구도도 같이 버린다
    s.face_editors.clear()
    s.face_editors0.clear()
    s.face_framing.clear()
    for cell, pid in zip(order, pool):
        s.face_slots[cell] = pid
    for cell in list(s.face_slots):
        s.face_framing[cell] = _frame_face_cell(s, cell)
    for k, pid in keep.items():             # 얼굴 순서를 다시 세워도 직접 넣은 칸은 그대로다
        s.face_slots[k], s.face_framing[k] = pid, "manual"
        s.face_editors[k], s.face_editors0[k] = book[k]
    return min(len(order), len(pool))


def _auto_assign_manual(s: "Session") -> None:
    """갈 데가 분명한 방사선 사진만 제 칸에 넣어 준다. 이미 넣은 칸은 건드리지 않는다."""
    free = [k for k in _places(s).manual if k not in s.face_slots]
    if not free:
        return
    used = {pid for lst in s.bins.values() for pid in lst} | set(s.extra) | set(s.face_slots.values())
    for photo in s.photos:
        if photo.id in used or photo.label != "OTHERS":
            continue
        want = _HUB.I.xray_kind(photo.path)
        cell = next((k for k in free if want and s.tpl.anchors[k].tag == want), None)
        if cell:
            free.remove(cell)
            s.face_slots[cell] = photo.id
            s.face_framing[cell] = _frame_face_cell(s, cell)


def _face_frame_result(s: "Session", photo):
    """사진 한 장의 프레이밍 예측(캐시). 모델이 없거나 실패하면 None."""
    if photo.id in s.face_frames:
        return s.face_frames[photo.id]
    res = None
    if framer is not None and framer.has("FACE"):
        arr = _imread(photo.path)
        if arr is not None:
            res = framer.predict(arr, "FACE")
    s.face_frames[photo.id] = res
    return res


def _frame_face_cell(s: "Session", cell: str) -> str:
    """자리 하나의 초기 구도를 프레이밍 모델로 잡는다. 근거('model'|'cover')를 돌려준다.

    케이스 덱의 얼굴 자리는 모델의 FACE crop 과 같은 3:4(0.75)라, 예측이 창을
    그대로 채우고 cover 는 대개 하는 일이 없다. 그래도 얼굴은 **항상** cover 로
    끌어올린다 (config.geometry.allow_letterbox 와 무관) — `framing_to_editor` 는
    예측을 창 안에 min() 으로 앉히므로, 회전이 섞이거나 양식의 얼굴 자리가 3:4 를
    벗어나면 위아래에 검은 띠가 남는다. 사람 얼굴에 띠가 남는 것보다 가장자리를
    조금 더 자르는 편이 낫다.
    """
    pid = s.face_slots.get(cell)
    anchor = s.tpl.anchors.get(cell)
    if not pid or anchor is None:
        return "cover"
    photo = _photo(s, pid)
    if anchor.tag.startswith("x."):          # 방사선 사진 — 얼굴 모델을 쓰지 않는다
        st = EditorState()
        if anchor.cell.fit == "whole":
            a, b = photo.w / photo.h, anchor.window.w / anchor.window.h
            st = EditorState(0.0, 0.0, max(.5, min(a, b) / max(a, b)), 0.0)
        s.face_editors[cell] = s.face_editors0[cell] = st
        return "manual"
    res = _face_frame_result(s, photo)
    if res is None or not res.ok:
        return "cover"
    win = anchor.window
    st = framing_to_editor(res, win, photo.w, photo.h)
    # 회전은 모델 값을 쓰지 않고 0 으로 시작한다 — 얼굴은 미세한 기울기 예측이
    # 틀리면 사람이 바로 알아보고, 곧게 선 원본에서 시작해 필요할 때만 돌리는
    # 편이 빠르다. 배율·이동은 그대로 받는다. initial-fit(되돌리기 자리)도 같다.
    st = EditorState(st.dx_px, st.dy_px, st.scale, 0.0)
    bw, bh = cover_base_ext_cm(photo.w, photo.h, win)
    s.face_editors[cell] = s.face_editors0[cell] = apply_cover_clamp(st, win, bw, bh)
    return "model"


class FaceAutoReq(BaseModel):
    session_id: str


@app.post("/api/face/auto")
def face_auto(req: FaceAutoReq):
    """얼굴 자리를 촬영 순서대로 다시 배치한다(손으로 고친 것도 덮어쓴다)."""
    s = get_session(req.session_id)
    # 다시 상자 순서를 따르기로 한 것이다 — 손으로 고쳤던 표시를 푼다
    s.face_manual = False
    placed = _auto_assign_faces(s)
    framed = sum(1 for v in s.face_framing.values() if v == "model")
    return {"placed": placed, "cells": len(_places(s).order), "framed": framed,
            "review": _review_json(s), "photos": [_photo_json(s, p) for p in s.photos]}


@app.get("/api/notes/{sid}")
def notes_get(sid: str):
    """입력 칸 정의 + 지금까지 채운 값 + 박스별 미리보기."""
    s = get_session(sid)
    # 노트는 덱에 적는 글이다 — 덱을 만들지 않는 진행에는 없다.
    # 환자 없이 연 세션은 환자 정보(ids)조차 없어 미리보기를 만들 수도 없다.
    if s.fast:
        raise HTTPException(400, "이 세션에는 차수 노트가 없습니다 (PPT 를 만들지 않는 진행)")
    return _notes_json(s)


class NotesReq(BaseModel):
    session_id: str
    values: dict[str, str] = {}    # 바꿀 칸만 담아도 된다
    # 박스 통째로 고쳐 쓰기(검수 화면 오버레이). 서식 결과를 이긴다.
    # 빈 문자열이면 덮어쓰기를 걷어내고 서식으로 되돌린다.
    boxes: dict[str, str] | None = None
    # 박스별 서식 자체를 이 차수에서만 바꾸기. None 이면 설정값으로 되돌린다.
    templates: dict[str, str | None] | None = None
    # 기간별 선택: {"tx": {"start": "24.09.26", "keep": false}}
    #   start  기준일. 목록에서 고르거나 이 차수 날짜를 새로 넣는다
    #   keep   이전 차수 값을 그대로 쓴다 (개월을 다시 안 센다)
    period: dict[str, dict] | None = None


@app.post("/api/notes")
def notes_set(req: NotesReq):
    s = get_session(req.session_id)
    # 노트는 덱에 적는 글이다 — 덱을 만들지 않는 진행에는 없다.
    if s.fast:
        raise HTTPException(400, "이 세션에는 차수 노트가 없습니다 (PPT 를 만들지 않는 진행)")
    for k, sel in (req.period or {}).items():
        if k not in PERIOD_KEYS:
            continue
        if "start" in sel:
            s.period_start[k] = sel["start"] or ""
        if "keep" in sel:
            s.period_keep[k] = bool(sel["keep"])
    known = {f.key for f in cfg.notes.fields}
    unknown = set(req.values) - known
    if unknown:
        raise HTTPException(400, f"모르는 칸입니다: {', '.join(sorted(unknown))}")
    s.note_fields.update({k: (v or "") for k, v in req.values.items()})
    if req.boxes is not None:
        bad = set(req.boxes) - set(cfg.notes.boxes) - set(s.tpl.note_boxes)
        if bad:
            raise HTTPException(400, f"모르는 박스입니다: {', '.join(sorted(bad))}")
        for k, v in req.boxes.items():
            if v:
                s.note_overrides[k] = v
            else:
                s.note_overrides.pop(k, None)   # 서식으로 되돌리기
    if req.templates is not None:
        bad = set(req.templates) - set(cfg.notes.boxes)
        if bad:
            raise HTTPException(400, f"모르는 박스입니다: {', '.join(sorted(bad))}")
        for k, v in req.templates.items():
            if v is None:
                s.note_templates.pop(k, None)   # 설정값으로 되돌리기
            else:
                s.note_templates[k] = v
            # 서식을 손봤다는 것은 자동 채움을 다시 쓰겠다는 뜻이다 —
            # 통째로 고쳐 쓴 값이 남아 있으면 바꾼 서식이 화면에 안 보인다.
            s.note_overrides.pop(k, None)
    return _notes_json(s)


class LinesReq(BaseModel):
    session_id: str
    # "슬라이드:도형이름" -> [dx_cm, dy_cm]. 빈 목록이면 원래 자리로 되돌린다.
    moves: dict[str, list[float] | None]


@app.post("/api/lines")
def lines_set(req: LinesReq):
    """계측선을 끌어 옮긴 양을 저장한다. 확정할 때 그대로 반영된다."""
    s = get_session(req.session_id)
    known = {ln["id"] for v in _slide_lines(
        (n, sl) for n, _t, sl in s.tpl.source_slides()).values() for ln in v}
    bad = set(req.moves) - known
    if bad:
        raise HTTPException(400, f"모르는 선입니다: {', '.join(sorted(bad))}")
    for k, v in req.moves.items():
        if not v:
            s.line_moves.pop(k, None)          # 제자리로
        else:
            s.line_moves[k] = [float(v[0]), float(v[1])]
    return {"moves": dict(s.line_moves)}


def _apply_line_moves(deck: dict, s: "Session") -> int:
    """저장해 둔 이동량을 덱의 실제 도형에 반영한다. 옮긴 선 수를 돌려준다."""
    moved = 0
    for key, (dx, dy) in s.line_moves.items():
        slide_no, _, name = key.partition(":")
        slide = deck.get(int(slide_no))
        if slide is None:
            continue
        for sh in slide.shapes:
            if sh.name != name:
                continue
            sh.left = int(sh.left + dx * EMU_PER_CM)
            sh.top = int(sh.top + dy * EMU_PER_CM)
            moved += 1
            break
    return moved


@app.get("/api/case/layout")
def case_layout():
    """케이스 덱의 얼굴 자리 표. 양식에서 읽은 것이라 세션과 무관하다."""
    return _face_layout_json()


class FaceAssignReq(BaseModel):
    session_id: str
    cell: str                 # "4L" | "7C" ...
    photo_id: str | None      # None이면 그 자리를 비운다


@app.post("/api/face/assign")
def face_assign(req: FaceAssignReq):
    """
    얼굴 사진을 케이스 덱의 한 자리에 배정한다.

    한 사진은 한 자리에만 놓인다 — 다른 자리에 이미 있었다면 그쪽을 비운다.
    파생 자리(10·11)는 슬라이드 4 좌측을 따라가므로 직접 배정할 수 없다.
    """
    s = get_session(req.session_id)
    if req.cell not in [*_places(s).order, *_places(s).manual]:
        raise HTTPException(400, f"배정할 수 없는 자리입니다: {req.cell}")

    # 여기서부터는 사람이 고른 배치다 — 상자 순서가 이걸 덮지 않는다
    s.face_manual = True
    before = s.face_slots.get(req.cell)
    if req.photo_id is None:
        s.face_slots.pop(req.cell, None)
    else:
        photo = _photo(s, req.photo_id)
        manual = req.cell in _places(s).manual
        if manual and any(photo.id in s.bins.get(k, []) for k in cfg.ppt.slot_names):
            raise HTTPException(400, "구내 상자에 있는 사진입니다")
        if not manual and photo.id not in s.face:
            raise HTTPException(400, "얼굴 상자에 있는 사진만 배정할 수 있습니다")
        for k, pid in list(s.face_slots.items()):
            if pid == photo.id:
                # 사진이 떠난 자리의 구도는 남겨 둘 이유가 없다
                del s.face_slots[k]
                s.face_editors.pop(k, None)
                s.face_editors0.pop(k, None)
                s.face_framing.pop(k, None)
        s.face_slots[req.cell] = photo.id
    # 자리의 사진이 바뀌면 그 자리에 잡아 둔 구도는 다른 사진 기준이라 무의미하다.
    # 새 사진에는 다시 프레이밍을 걸어 준다(예측은 사진 단위로 캐시돼 있다).
    if s.face_slots.get(req.cell) != before:
        s.face_editors.pop(req.cell, None)
        s.face_editors0.pop(req.cell, None)
        s.face_framing.pop(req.cell, None)
        if s.face_slots.get(req.cell):
            s.face_framing[req.cell] = _frame_face_cell(s, req.cell)
    return {"face_slots": _face_slots_json(s), "face_editors": _face_editors_json(s),
            "face_editors0": _face_editors_json(s, s.face_editors0),
            "face_framing": dict(s.face_framing)}


class FaceAdjustReq(BaseModel):
    session_id: str
    cell: str
    dx: float
    dy: float
    scale: float
    angle: float


@app.post("/api/face/adjust")
def face_adjust(req: FaceAdjustReq):
    """얼굴 자리 하나의 구도를 저장한다 (구내의 /api/adjust 와 같은 규약)."""
    s = get_session(req.session_id)
    anchor = s.tpl.anchors.get(req.cell)
    if anchor is None or req.cell not in [*_places(s).order, *_places(s).manual]:
        raise HTTPException(400, f"조정할 수 없는 자리입니다: {req.cell}")
    pid = s.face_slots.get(req.cell)
    if not pid:
        raise HTTPException(400, "빈 자리입니다")
    photo = _photo(s, pid)
    win = anchor.window
    bw, bh = cover_base_ext_cm(photo.w, photo.h, win)
    st = _clamp(EditorState(req.dx, req.dy, req.scale, req.angle), win, bw, bh)
    s.face_editors[req.cell] = st
    # 잡아 둔 구도도 사람의 손이다. 상자를 다시 세운다고 이걸 지워서는 안 된다.
    s.face_manual = True
    # 파생 자리(10·11)의 환산값도 같이 내려보낸다 — 화면이 그 장으로 넘어갔을 때
    # 옛 구도를 보이지 않게.
    return {"clamped_scale": st.scale, "face_editors": _face_editors_json(s)}


def _face_slots_json(s: Session) -> dict:
    """자리 -> 사진. 파생 자리도 함께 채워 내려보낸다(화면이 계산하지 않게)."""
    out = {k: pid for k, pid in s.face_slots.items()}
    for k, src in _places(s).mirrors.items():
        if s.face_slots.get(src):
            out[k] = s.face_slots[src]
    return out


def _face_editors_json(s: Session, book: dict | None = None) -> dict:
    """자리 -> 편집기 값. 파생 자리는 환산된 값을 함께 내려보낸다.

    `book` 에 face_editors0 을 주면 같은 모양으로 **초기 구도**를 낸다.
    """
    out = {}
    slots = _face_slots_json(s)
    for k in [*_places(s).order, *_places(s).manual, *_places(s).mirrors]:
        if k in slots:
            out[k] = _editor_json(_face_editor(s, k, book))
    return out


@app.post("/api/adjust")
def adjust(req: AdjustReq):
    s = get_session(req.session_id)
    pid = s.slots.get(req.slot)
    if not pid:
        raise HTTPException(400, "슬롯이 비어있음")
    photo = _photo(s, pid)
    win = s.slot_windows[req.slot]
    bw, bh = cover_base_ext_cm(photo.w, photo.h, win)
    st = _clamp(EditorState(req.dx, req.dy, req.scale, req.angle), win, bw, bh)
    photo.editor = st
    pl = editor_to_placement(st, win, bw, bh, PPC)
    return {"placement": {"off_x": pl.off_x, "off_y": pl.off_y,
                          "ext_cx": pl.ext_cx, "ext_cy": pl.ext_cy, "rot": pl.rot},
            "clamped_scale": st.scale}


class ExtraAdjustReq(BaseModel):
    session_id: str
    photo_id: str
    dx: float
    dy: float
    scale: float
    angle: float


@app.post("/api/extra/adjust")
def extra_adjust(req: ExtraAdjustReq):
    """추가 작업용 사진 한 장의 구도를 저장한다.

    창은 `_extra_window` (구내 정면 슬롯과 같다). 배율만 화면 눈금 범위로 막고
    이동·회전은 그대로 받는다 — 여기는 슬라이드 자리가 아니라 cover 하한을 걸
    이유가 없고, 빈 자리는 레터박스로 남긴다.
    """
    s = get_session(req.session_id)
    if req.photo_id not in s.extra:
        raise HTTPException(400, "추가 작업용에 있는 사진만 조정할 수 있습니다")
    lo, hi = EXTRA_SCALE
    st = EditorState(float(req.dx), float(req.dy),
                     max(lo, min(hi, float(req.scale))), float(req.angle))
    s.extra_editors[req.photo_id] = st
    return {"ok": True, "editor": _editor_json(st)}


class ExtraShapeReq(BaseModel):
    session_id: str
    photo_id: str
    shape: str                 # "portrait" | "landscape"


@app.post("/api/extra/shape")
def extra_shape(req: ExtraShapeReq):
    """추가 작업용 사진 한 장의 창 모양을 바꾼다 — 세로(3:4, 얼굴 창) ↔ 가로(4:3, 구내 창).

    창이 바뀌면 지금까지의 이동·배율은 다른 창 기준의 값이라 뜻이 없다 — 조정값을
    identity 로 되돌린다. 본편과 Fastest Lap 이 같은 세션 등록부를 쓰므로 둘 다 여기로 온다.
    """
    s = get_session(req.session_id)
    if req.photo_id not in s.extra:
        raise HTTPException(400, "추가 작업용에 있는 사진만 바꿀 수 있습니다")
    if req.shape not in ("portrait", "landscape"):
        raise HTTPException(400, "shape 는 portrait 또는 landscape 입니다")
    with s.lock:
        s.extra_shape[req.photo_id] = req.shape
        s.extra_editors.pop(req.photo_id, None)
    win = _extra_window(s, _photo(s, req.photo_id))
    return {"ok": True, "shape": req.shape, "window": {"w": win.w, "h": win.h},
            "editor": _editor_json(_extra_editor(s, req.photo_id)), **_extra_json(s)}


class BrightReq(BaseModel):
    session_id: str
    photo_id: str
    value: float               # 감마 눈금 -50~+50, 0 = 원본


@app.post("/api/brightness")
def set_brightness(req: BrightReq):
    """사진 한 장의 밝기. **자리가 아니라 사진**에 붙으므로 슬롯을 받지 않는다.

    구도(/api/adjust · /api/face/adjust)와 나눠 둔 이유가 그것이다 — 구도는 창마다
    다르지만 밝기는 그 사진이 어디에 놓이든 같아야 한다. 값은 굽는 순간에만
    픽셀에 들어가므로, 분류·차수 간 정합은 늘 원본을 본다.
    """
    s = get_session(req.session_id)
    photo = _photo(s, req.photo_id)
    photo.brightness = max(Cr.BRIGHT_MIN, min(Cr.BRIGHT_MAX, float(req.value or 0.0)))
    return {"photo_id": photo.id, "brightness": round(photo.brightness, 1)}


# ── 이미지 서빙 ───────────────────────────────────────────────────────────────
@app.get("/api/thumb/{sid}/{pid}")
def thumb(sid: str, pid: str, w: int = 0):
    """사진 한 장. `w` 를 주면 그 폭으로 줄여서 준다.

    분류 화면의 카드는 100~150px 로 보이는데 여기서 원본(2500x3500·1.5MB)을
    그대로 내려주고 있었다. 상자 사이로 한 장 옮길 때마다 카드를 전부 다시 만드는
    구조라, 브라우저가 그 원본들을 **매번 다시 디코드**했다 — 놓고 나서 화면이
    바뀌기까지 걸리던 시간이 그것이다.

    JPEG 은 줄여서 디코드할 수 있어(`draft`) 만드는 값도 싸고, 한 번 만들면
    세션 임시 폴더에 남아 다음부터는 파일만 내보낸다. 편집기·겹쳐보기는 `w` 없이
    불러 원본 화질을 그대로 쓴다.
    """
    s = get_session(sid)
    p = _photo(s, pid)
    if w <= 0:
        return FileResponse(p.path)
    w = max(64, min(int(w), 1024))
    dst = s.tmp / f"card_{p.id}_{w}.jpg"
    if not dst.exists():
        from PIL import Image as _Im, ImageOps as _Ops      # noqa: PLC0415
        try:
            with _Im.open(p.path) as im:
                im.draft("RGB", (w, w))     # 1/2·1/4·1/8 로 바로 디코드
                im = _Ops.exif_transpose(im).convert("RGB")
                im.thumbnail((w, w))
                im.save(dst, "JPEG", quality=80)
        except Exception:                                   # noqa: BLE001
            return FileResponse(p.path)
    return FileResponse(dst)


def _ref_order(key: str) -> int:
    """기준영상 열쇠의 정렬값. 차수 글자면 그 크기, 아니면 맨 앞.

    Fastest Lap 은 사람이 떨어뜨린 사진을 구워 `'기준'` 이라는 열쇠로 넣는다 —
    차수 글자가 아니다. `letter_to_num` 은 그런 열쇠에 예외를 던지므로, 겹쳐보기
    엔드포인트가 두 모드에서 함께 돌게 여기서 받아 준다.
    """
    try:
        return N.letter_to_num(key)
    except N.NamingError:
        return -1


@app.get("/api/reference/{sid}/{slot}")
def reference(sid: str, slot: str, visit: str = ""):
    """기준영상 한 장. **이전 차수 슬라이드에 보이던 그림 그대로**다.

    창 기준으로 이미 맞춰져 있고 교합면이면 이미 뒤집혀 있다 — 그래서 화면에서
    창에 그대로 깔면 지금 편집 중인 구도와 바로 겹쳐 볼 수 있다(겹쳐보기).
    """
    s = get_session(sid)
    refs = s.references.get(slot, {})
    if not refs:
        raise HTTPException(404, "기준영상 없음")
    key = visit if visit in refs else sorted(refs, key=_ref_order)[-1]
    ok, buf = cv2.imencode(".png", refs[key])
    if not ok:
        raise HTTPException(500, "기준영상을 만들지 못했습니다")
    return StreamingResponse(io.BytesIO(buf.tobytes()), media_type="image/png")


@app.get("/api/recall/{sid}/{cell}")
def recall_photo(sid: str, cell: str):
    """비교 칸에 들어갈 초진 사진 — 검수 화면이 저장될 모습 그대로 보이게."""
    s = get_session(sid)
    if s.mode == "first" or not s.ppt_path or cell not in _places(s).recall:
        raise HTTPException(404, "초진 사진 없음")
    blob = _first_photo(_HUB.open_deck(s.ppt_path), s.tpl, s.tpl.anchors[cell].tag.removeprefix("first."))
    if not blob:
        raise HTTPException(404, "초진 사진 없음")
    return StreamingResponse(io.BytesIO(blob), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=600"})


@app.get("/api/references/{sid}")
def reference_list(sid: str):
    """슬롯마다 **어느 차수를 겹쳐볼 수 있나**. 화면의 겹쳐보기 목록이 이걸 쓴다."""
    s = get_session(sid)
    return {slot: sorted(refs, key=_ref_order)
            for slot, refs in s.references.items() if refs}


# ── 확정 (원자적 저장) ────────────────────────────────────────────────────────
def _build_plan(s) -> dict:
    """
    확정하면 **무엇이 어떤 이름으로 어디에 생기는지** 계산한다. 부수효과 없음.

    commit()이 이 결과를 그대로 쓴다. 미리보기와 실제 저장이 각자 이름을 계산하면
    언젠가 반드시 갈라지고, 그건 의료 기록물에서 나면 안 되는 종류의 버그다.
    """
    ids = s.ids
    visit = visit_in_name(s)
    index_by_class = cfg.index_by_class
    # 새 사진이 어디로 갈지는 설정을 따른다 — 잘린 완성본과 원본 사본이 **각자**
    # 제 설정을 갖는다. 기본은 차수마다 제 폴더('교정번호_차수/', 원본은
    # '교정번호_차수_raw/'). '환자 폴더에 바로'를 고르면 앞에 붙는 폴더 없이
    # 낱개로 간다 — 파일 이름에 차수가, 원본은 그 뒤에 '_raw' 까지 들어 있어
    # 폴더가 없어도 서로 덮어쓰지 않는다. 기존 사진이 어디 있든 추적하지 않는다.
    ppre = "" if _photo_dir() == "flat" else f"{N.visit_dir(ids.ortho_id, visit)}/"
    rdir = _raw_dir()
    raw = rdir != "none"
    rpre = "" if rdir == "flat" else f"{N.visit_raw_dir(ids.ortho_id, visit)}/"
    slots = []
    for slot in cfg.ppt.slot_names:
        members = s.bins.get(slot, [])
        if not members:
            if slot not in s.tpl.absent:            # 이 템플릿에 없는 자리는 빈 것이 아니다
                slots.append({"slot": slot, "empty": True})
            continue
        cls = _slot_to_class(slot)
        idx = index_by_class[cls]
        base = N.photo_filename(ids.ortho_id, visit, idx, cfg.naming.photo_pattern)
        rep = _photo(s, members[0])
        slots.append({
            "slot": slot, "empty": False, "cls": cls, "index": idx,
            "label": rep.label,
            "file": ppre + base,
            # 저장 검토가 "이 구도가 어디서 왔나" 를 함께 보이게 — 값은 사진의 것
            # 그대로다(반전 화면 기준, _photo_json 과 같은 모양).
            "editor": _editor_json(rep.editor),
            "flip_v": rep.flip_v,
            "ref_visit": rep.ref_visit,
            "initial": _initial_of(rep),
            # 원본 사본. 추가 촬영본에는 없다 — 편집값이 없어 자를 것이 없고,
            # 그쪽은 지금도 원본 그대로 저장된다.
            "raw": (rpre + N.raw_filename(base, _photo(s, members[0]).path.name)
                    if raw else None),
            "extras": [
                {"pid": pid, "label": _photo(s, pid).label,
                 "file": ppre + N.photo_extra_filename(ids.ortho_id, visit, idx, n,
                                                       cfg.naming.photo_extra_pattern)}
                for n, pid in enumerate(members[1:], start=2)],
        })
    faces, fidx = [], cfg.face.start_index
    # 케이스 덱의 어느 자리에 놓였는지 — 저장 검토가 "PPT 미삽입" 이라 거짓말하지
    # 않게 한다. 자리가 없으면(재진·미배치) 정말로 슬라이드에 들어가지 않는다.
    placed = {pid: cell for cell, pid in getattr(s, "face_slots", {}).items()}
    for pid in s.face:
        base = N.photo_filename(ids.ortho_id, visit, fidx, cfg.naming.photo_pattern)
        faces.append({"pid": pid, "label": _photo(s, pid).label, "file": ppre + base,
                      "cell": placed.get(pid),
                      "raw": (rpre + N.raw_filename(base, _photo(s, pid).path.name)
                              if raw else None)})
        fidx += 1
    # 추가 작업용 — 슬라이드에 안 들어가는 손질본. 차수 폴더 **안** `교정번호_차수/` 에 `_extra (n)` 이름으로
    # 에, '환자 폴더에 바로' 면 폴더 없이 같은 이름으로. 원본 사본은 남기지 않는다
    # (슬롯 사진의 원본은 설정을 따르지만, 여기는 손질 자체가 목적이라 잘라낸
    # 결과만 기록이다).
    extra_dir = "" if _photo_dir() == "flat" else N.visit_extra_dir(ids.ortho_id, visit)
    epre = f"{extra_dir}/" if extra_dir else ""
    extras = [{"pid": pid, "label": _photo(s, pid).label,
               "file": epre + N.extra_filename(ids.ortho_id, visit, n),
               "flip_v": _photo(s, pid).flip_v,
               "editor": _editor_json(_extra_editor(s, pid))}
              for n, pid in enumerate(s.extra, start=1)]
    cells = []
    for cell in _places(s).manual:
        pid = s.face_slots.get(cell)
        if not pid or pid in s.face or pid in s.extra:
            continue                                # 얼굴 · 추가 작업용으로 이미 저장된다
        tag = s.tpl.anchors[cell].tag[2:]
        base = f"{ids.ortho_id}_{visit} ({re.sub(r'[^\w가-힣 .-]', '_', tag)}).jpg"
        cells.append({"pid": pid, "cell": cell, "label": tag, "file": ppre + base,
                      "raw": rpre + N.raw_filename(base, _photo(s, pid).path.name) if raw else None})
    return {
        "cells": cells,
        "patient_dir": str(s.patient_dir),
        # 초진은 확정 저장 전까지 **환자 폴더 자체가 없다** — 폴더를 만드는 곳은
        # `storage.Transaction.commit()` 한 군데뿐이다. 그걸 모르면 화면의 '폴더
        # 열기' 가 없는 폴더를 열려다 실패한다. 그래서 있는지를 함께 알려준다.
        "patient_dir_exists": s.patient_dir.is_dir(),
        "visit": s.visit,
        "mode": s.mode,
        # 기존 PPT 를 알아봤으면 **그 파일에** 이어 쓴다 — 이름이 옛 형식이거나
        # 하위 폴더에 있어도 원본 위치가 진실이다. 루트에 현재 양식 이름으로 또
        # 만들면 어느 쪽이 진짜인지 다투는 사본이 남는다. 새 PPT 만 생성 이름.
        "ppt": (Path(s.ppt_path).relative_to(s.patient_dir).as_posix()
                if s.ppt_path and Path(s.ppt_path).exists()
                else _gen_ppt_name(ids)),
        "ppt_exists": bool(s.ppt_path and Path(s.ppt_path).exists()),
        "slots": slots,
        "faces": faces,
        "extras": extras,
        "extra_dir": extra_dir,
        "missing": [slot for slot in cfg.ppt.slot_names if slot not in s.slots and slot not in s.tpl.absent],
        # 저장 검토가 "무엇을 근거로 어디에 끼우나" 를 함께 보이게 — 전부 읽기 전용.
        "prev_visits": list(s.prev_visits),
        "ref_visit": _session_ref_visit(s),
        # 재진: 사람이 확인 줄에서 고친 자리, 아니면 세션을 열 때 센 기본 자리.
        "insert_after": ((getattr(s, "insert_after", None)
                          if getattr(s, "insert_after", None) is not None
                          else s.insert_default) if s.mode == "revisit" else None),
        "ppt_slides": s.ppt_slides if s.mode == "revisit" else None,
        "label": _plan_label(s),
    }


def _initial_of(photo: Photo) -> str:
    """이 자리의 첫 구도가 어디서 왔나 — registered | model | cover | manual.

    `photo.framing` 을 그대로 옮긴 것이다. None 은 모델 자체가 없어 아무것도 잡아
    주지 않은 경우라 사람이 잡아야 한다는 뜻에서 'manual' 로 낸다.
    """
    return {"registration": "registered", "model": "model",
            "cover": "cover"}.get(photo.framing or "", "manual")


def _session_ref_visit(s: "Session") -> str | None:
    """정합이 실제로 채택한 기준 차수. 슬롯마다 다를 수 있어 최빈값을 낸다."""
    used = [p.ref_visit for p in (_photo(s, pid) for pid in s.slots.values()) if p.ref_visit]
    return Counter(used).most_common(1)[0][0] if used else None


def _plan_label(s: "Session") -> str:
    """슬라이드에 적힐 차수 라벨 — 확정이 쓰는 것과 같은 재료로 같은 글."""
    date_str = (_photo_date(s) or datetime.now()).strftime(cfg.ppt.info_date_format)
    text = _render_label(date_str, s.visit, getattr(s, "label_fp", None),
                         getattr(s, "visit_word", None))
    return s.note_overrides.get(CD.NOTE_DATE) or text


@app.get("/api/plan/{sid}")
def plan(sid: str):
    """저장 직전 검토용 드라이런. 아무것도 쓰지 않는다."""
    return _build_plan(get_session(sid))


def _ps_open_command(win_path: str) -> str:
    """윈도우 경로 하나를 기본 프로그램으로 여는 **PowerShell 한 줄**.

    두 가지를 동시에 지켜야 한다. 실측에서 둘 다 물렸다:

    ① **따옴표.** `-Command` 는 뒤따르는 인자를 공백으로 이어 붙여 한 줄로 만든다.
       경로에 공백이 있으면 거기서 인자가 쪼개져 명령이 통째로 실패한다
       ("'테스트.pptx' 인수를 허용하는 위치 매개 변수를 찾을 수 없습니다").
       그래서 여기서 **완성된 한 줄**을 만들어 통째로 넘긴다.
    ② **-LiteralPath.** 대괄호는 PowerShell 에서 와일드카드다. `[미리보기]` 가 붙은
       이름은 따옴표를 씌워도 `-Path` 로는 못 찾는다(Test-Path 가 False 를 준다).

    작은따옴표 문자열 안에서 작은따옴표는 두 번 써서 벗어난다.
    """
    quoted = "'" + win_path.replace("'", "''") + "'"
    # 한글 윈도우의 PowerShell 은 CP949 로 말한다 — 오류 메시지를 읽으려면 UTF-8 로 돌린다
    return ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
            f"Invoke-Item -LiteralPath {quoted}")


def _os_open(path: Path) -> None:
    """운영체제의 기본 프로그램으로 파일을 연다 (PPT → PowerPoint).

    WSL 에서는 리눅스 쪽 뷰어가 아니라 **Windows 의 PowerPoint** 로 열어야 한다 —
    브라우저를 Windows 에서 보는 사용자에게 WSLg 창은 보이지 않는다. 폴더 선택
    창(_powershell)과 같은 판단이다.

    실패를 **삼키지 않는다.** 예전에는 Popen 으로 던져 놓고 결과를 보지 않아서,
    명령이 깨져도 화면에는 아무 일도 일어나지 않았다 — 눌렀는데 반응이 없는 것과
    구별할 수 없다. 여는 것 자체는 넘겨주고 끝나므로 기다려도 오래 걸리지 않는다.
    """
    if os.name == "nt":
        os.startfile(str(path))                      # noqa: S606  (Windows 전용)
        return
    ps = shutil.which("powershell.exe")
    if ps:
        r = subprocess.run(["wslpath", "-w", str(path)], capture_output=True,
                           encoding="utf-8", errors="replace", timeout=10)
        if r.returncode != 0 or not r.stdout.strip():
            raise OSError(f"WSL 경로를 윈도우 경로로 바꾸지 못했습니다: {path}")
        r = subprocess.run([ps, "-NoProfile", "-Command",
                            _ps_open_command(r.stdout.strip())],
                           capture_output=True, timeout=60)
        if r.returncode != 0:
            msg = (r.stderr or b"").decode("utf-8", "replace").strip()
            raise OSError(msg.splitlines()[0] if msg else "PowerShell 이 열지 못했습니다")
        return
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    if not shutil.which(opener):
        raise OSError(f"파일을 열 프로그램을 찾지 못했습니다({opener})")
    subprocess.Popen([opener, str(path)])


def _os_reveal(path: Path) -> None:
    """파일이 든 **폴더**를 연다.

    파일을 여는 것보다 실패할 구석이 적다: `.pptx` 연결 프로그램이 없어도 되고,
    WSL 에서는 `explorer.exe` 에 경로를 **인자로 그대로** 넘기므로 PowerShell 의
    따옴표·와일드카드 규칙을 아예 지나간다. 그래서 파일 열기가 실패했을 때
    여기로 물러선다 — 만들어 둔 미리보기를 못 보고 끝나면 안 된다.
    """
    d = path if path.is_dir() else path.parent
    if os.name == "nt":
        os.startfile(str(d))                         # noqa: S606  (Windows 전용)
        return
    exp = shutil.which("explorer.exe")
    if exp:
        r = subprocess.run(["wslpath", "-w", str(d)], capture_output=True,
                           encoding="utf-8", errors="replace", timeout=10)
        if r.returncode != 0 or not r.stdout.strip():
            raise OSError(f"WSL 경로를 윈도우 경로로 바꾸지 못했습니다: {d}")
        # explorer.exe 는 창을 잘 띄우고도 1 을 돌려준다 — 반환값으로 성패를 가리지 않는다
        subprocess.run([exp, r.stdout.strip()], capture_output=True, timeout=30)
        return
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    if not shutil.which(opener):
        raise OSError(f"폴더를 열 프로그램을 찾지 못했습니다({opener})")
    subprocess.Popen([opener, str(d)])


class OpenDirReq(BaseModel):
    folder: str          # 환자 루트 기준 환자 폴더 이름
    sub: str = ""        # 그 안의 상대 경로. 비우면 환자 폴더 자체


@app.post("/api/open-dir")
def open_dir(req: OpenDirReq):
    """탐색기(Finder)로 폴더를 연다 — 저장한 사진과 PPT 를 바로 보러 가라고.

    **환자 루트 밖은 열지 않는다.** 경로가 브라우저에서 오므로 합쳐서 resolve 한
    뒤에 루트 아래인지 본다 — `..` 로 거슬러 오르는 것은 여기서 걸린다.

    확정 전에는 차수 폴더가 아직 없다. 그때 "폴더가 없습니다" 로 끝내면 사람은
    자기가 뭘 잘못했는지 알 수 없다 — **있는 데까지 거슬러 올라가** 그 폴더를 열고,
    물러섰다는 사실을 함께 돌려준다. 화면이 그걸 그대로 적는다.
    """
    root = ROOT.resolve()
    pdir = (root / req.folder).resolve()
    asked = (pdir / req.sub).resolve()
    if root not in asked.parents and asked != pdir:
        raise HTTPException(400, "환자 폴더 밖은 열 수 없습니다")
    if pdir != root and root not in pdir.parents:
        raise HTTPException(400, "환자 폴더 밖은 열 수 없습니다")
    if not pdir.is_dir():
        raise HTTPException(404, f"환자 폴더를 찾을 수 없습니다: {req.folder}")
    # 물러서더라도 **환자 폴더까지만** — 루트를 열어 놓고 "환자 폴더를 열었다"고
    # 말하면 화면이 거짓말을 한다.
    d = asked
    while not d.is_dir() and d != pdir:
        d = d.parent
    try:
        _os_reveal(d)
    except (OSError, subprocess.SubprocessError) as e:
        raise HTTPException(500, f"폴더를 열지 못했습니다: {e}")
    return {"opened": str(d), "fallback": d != asked}


class _DrySink:
    """`storage.Transaction` 과 같은 얼굴을 한 미리보기용 통.

    `_compose_deck` 이 쌓는 것 중 **PPT 한 장만** 임시 폴더에 남기고 사진은 버린다.
    환자 폴더는 열어 보지도 않는다 — 미리보기가 기록을 건드리면 그건 이미
    미리보기가 아니다.

    `stage_file` 이 원본 경로를 그대로 돌려주는 것이 요령이다: 확정 저장에서는
    "환자 폴더로 갈 사본" 을 슬라이드에 넣는데, 미리보기에서는 그 사본을 만들
    이유가 없고 원본(이미 세션 임시폴더에 있다)이 같은 그림이기 때문이다.
    """

    def __init__(self, out_dir: Path):
        self.out_dir = out_dir
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.ppt: Path | None = None

    def stage_file(self, src: str | Path, final_name: str) -> Path:
        return Path(src)

    def stage_pptx(self, prs, final_name: str) -> Path:
        # 파워포인트 제목 표시줄에서 바로 구별되게 앞에 표를 단다. 환자 폴더에
        # 들어갈 이름과 **일부러 다르게** 둔다 — 미리보기를 실수로 덱이라 여기고
        # 손으로 복사해 넣는 일이 없어야 한다.
        dst = self.out_dir / f"[미리보기] {Path(final_name).name}"
        prs.save(str(dst))
        self.ppt = dst
        return dst


@app.post("/api/preview/{sid}")
def preview(sid: str):
    """확정 저장하면 나올 **바로 그 PPT** 를 임시로 만들어 파워포인트로 연다.

    환자 폴더에는 아무것도 쓰지 않는다. 눈으로 확인하고 검수·조정으로 돌아가
    고칠 수 있게 하는 것이 전부다 — 확정은 사람이 됐다고 판단한 뒤 한 번만
    일어나야 하고, 그래야 같은 차수 슬라이드가 두 장 생기는 길이 아예 없다.

    회차마다 새 폴더에 만든다. 앞서 연 미리보기를 파워포인트가 붙들고 있어도
    다음 미리보기가 막히지 않아야 하기 때문이다(윈도우는 열린 파일을 못 덮는다).

    여는 것은 **파일 먼저, 안 되면 그 폴더**다. 한 번 눌러 슬라이드가 뜨는 것이
    이 기능의 요점이지만, 연결 프로그램이 없거나 환경이 달라 그게 막혔을 때
    만들어 둔 것을 못 보고 끝나서는 안 된다. 어느 쪽으로 열렸는지는 돌려준다 —
    화면이 "폴더를 열었으니 그 파일을 여세요" 라고 말할 수 있어야 한다.
    """
    s = get_session(sid)
    pl_plan = _build_plan(s)
    date_str = (_photo_date(s) or datetime.now()).strftime(cfg.ppt.info_date_format)
    s.preview_n = getattr(s, "preview_n", 0) + 1
    sink = _DrySink(s.tmp / "preview" / str(s.preview_n))
    try:
        _compose_deck(s, pl_plan, sink, date_str, pl_plan["ppt"])
    except Exception as e:                                   # noqa: BLE001
        S.append_audit(LOG_FILE, {"event": "preview_failed", "error": str(e)})
        raise HTTPException(500, f"미리보기를 만들지 못했습니다: {e}") from e
    opened = "file"
    try:
        _os_open(sink.ppt)
    except (OSError, subprocess.SubprocessError) as e:
        try:
            _os_reveal(sink.ppt)
            opened = "folder"
            S.append_audit(LOG_FILE, {"event": "preview_open_fallback", "error": str(e)})
        except (OSError, subprocess.SubprocessError):
            raise HTTPException(500, f"PPT 를 열지 못했습니다: {e}") from e
    return {"ok": True, "ppt": sink.ppt.name, "path": str(sink.ppt),
            "dir": str(sink.ppt.parent), "opened": opened}


def _compose_deck(s, pl_plan: dict, tx, date_str: str, ppt_name: str) -> None:
    """이번 차수 슬라이드를 만들어 넣고, 결과물을 `tx` 에 쌓는다.

    **확정 저장과 미리보기가 이 함수 하나를 함께 쓴다.** 둘이 각자 조립하면
    언젠가 반드시 갈라지고, 그건 사람이 미리보기를 믿고 확정을 누르는 순간
    가장 나쁜 방식으로 드러난다 — `_build_plan` 을 파일명 하나로 통일해 둔 것과
    같은 이유다.

    `tx` 는 무엇을 쌓느냐만 다르다: 확정은 `storage.Transaction`(환자 폴더로
    원자적 이동), 미리보기는 `_DrySink`(PPT 한 장만 임시로 남기고 사진은 버림).
    이 함수 자체는 환자 폴더에 아무것도 쓰지 않는다.
    """
    src_slide = None              # 도형을 물려받을 직전 차수 슬라이드 (재진에서만)
    # 1) PPT 준비
    if s.mode == "first":
        stage_ppt = s.tmp / ppt_name
        prs, deck = s.tpl.build_first(stage_ppt, optional=_optional_wanted(s))
        # 사진은 있는데 PPT만 없는 폴더는 mode='first'로 새 PPT를 만들지만
        # 차수는 A가 아니다 — 그때 '(초진)'이라고 쓰면 기록이 틀린다.
        # 두 서식 모두 {visit} 를 쓴다 — "(초진 A)" 처럼 차수 글자가 붙는다
        info_text = _render_label(date_str, s.visit,
                                  getattr(s, "label_fp", None),
                                  getattr(s, "visit_word", None))
    else:
        # 덱을 **그대로 읽는다.** 예전에는 세션 임시폴더로 통째 복사한 뒤 읽었는데,
        # python-pptx 는 열면서 내용을 전부 메모리로 가져오고 파일을 놓는다 —
        # 사본이 할 일이 없었다. 131MB 덱에서는 그 복사가 고스란히 기다림이었고
        # 미리보기를 누를 때마다 되풀이됐다. 쓰기는 언제나 다른 경로로 나간다.
        prs = _HUB.open_deck(s.ppt_path)      # 확인받은 차수 표시도 함께 저장된다
        # 확인 줄에서 고쳤으면 "그 번호의 장 뒤", 아니면 날짜순 규칙.
        # n 번 장 뒤 = 0-기반 삽입 위치 n (그래서 새 장은 n+1 번이 된다).
        pos = getattr(s, "insert_after", None)
        insert_idx = (min(max(pos, 0), len(prs.slides._sldIdLst))
                      if pos is not None else _revisit_insert_index(prs))
        # 도형을 물려받을 원본 = 새 장이 끼어들 **바로 앞 장**(직전 차수)
        src_slide = (prs.slides[insert_idx - 1] if insert_idx > 0 else None)
        # 새로 만들어지는 노트 칸은 **직전 차수에 없던 칸**뿐이다 — 있던 칸은 바로
        # 아래에서 원본을 통째로 복사해 덮어쓴다(자리·폰트 그대로).
        deck = s.tpl.add_visit(prs, insert_idx, s.slide_cm, optional=_optional_wanted(s))
        info_text = _render_label(date_str, s.visit,
                                  getattr(s, "label_fp", None),
                                  getattr(s, "visit_word", None))
    slide = deck[s.tpl.main_no]           # 차수 장 — 십자뷰와 노트가 사는 곳
    # 검은 마스크(MASK_*)는 **모든 경우** 제거한다 (2026-08-12 결정).
    # 근거: ① 사진을 창 크기로 구워 넣어 초과가 없고, ② 슬라이드 배경
    # 자체가 검정(000000)이라 시각적으로 동일하며, ③ 수제 레이아웃 상속
    # 시 템플릿 좌표의 마스크가 사진 가장자리를 가리는 문제도 사라진다.
    for sh in [x for x in slide.shapes if x.name.startswith("MASK_")]:
        sh._element.getparent().remove(sh._element)

    # 수제 PPT 상속 — 원본 라벨/상태 상자를 **통째로 복사**해 규약명으로
    # 얹는다 (템플릿 상자는 제거). 속성 개별 상속은 숨은 규칙(lstStyle
    # 기본값·endParaRPr 등)을 계속 놓쳐서 이 방식으로 바꿨다 (2026-08-12).
    inherit = (getattr(s, "inherit_sp", None) or {}) if s.mode == "revisit" else {}
    if inherit.get("label"):
        CD.replace_with_copied_box(slide, cfg.ppt.info_box_name,
                                   inherit["label"])
    if inherit.get("status"):
        CD.replace_with_copied_box(slide, CD.NOTE_STATUS,
                                   inherit["status"])
    # 나머지 노트 상자도 원본에 대응이 있으면 통째 복사 — 폰트 유지.
    # 없는 상자만 설정 기본 크기(add_note_boxes_from_layout)로 만들어진다.
    for key in (CD.NOTE_SOAP, CD.NOTE_LL, CD.NOTE_NEXT):
        if inherit.get(key):
            CD.replace_with_copied_box(slide, key, inherit[key])
    # 사람이 그려 둔 선·화살표 등 — 설정에 따라 직전 장에서 가져온다
    if s.mode == "revisit":
        # 템플릿으로 만든 장끼리만 물려받는다 — 손으로 만든 장의 선은 이미 템플릿에 들어 있다
        by_app = src_slide is None or not s.tpl.made or any(sh.name.startswith("BACKDROP_") for sh in src_slide.shapes)
        _inherit_shapes(src_slide if by_app else None, slide, _copy_shapes(),
                        emu_to_cm(prs.slide_width), set(inherit))

    # 2) 구내 슬롯 삽입 — 상자의 대표(0번)만 슬라이드에 들어간다
    #    파일명은 전부 _build_plan() 이 정한 것을 쓴다(미리보기와 동일 보장).
    # 넣는 순서가 곧 z-순서다 — insert_photo 가 매번 send_to_back 하므로
    # **먼저 넣은 것이 맨 위**로 간다. 정면을 맨 먼저 넣어 위로 올린다:
    # 수제 십자뷰는 사진끼리 조금씩 포개지는데(실측 덱 대부분이 상악과
    # 정면이 1.6mm), 그 겹침에서 가려지면 안 되는 것은 정면이다.
    # 나머지는 종전대로 slot_names 순이고, 겹치지 않는 덱은 어느 쪽이든
    # 결과가 같다.
    slot_entries = sorted(pl_plan["slots"],
                          key=lambda e: e["slot"] != Z_TOP_SLOT)
    reps = [(e["slot"], _photo(s, s.bins[e["slot"]][0])) for e in slot_entries if not e["empty"]]
    jobs = [(p, s.slot_windows[k], p.editor, p.flip_v, s.tmp / f"bake_{k}.jpg") for k, p in reps]
    here = {c: a.window for c, a in s.tpl.anchors.items() if a.slide in deck}
    jobs += [(_photo(s, pid), here[c], _face_editor(s, c), False, s.tmp / f"bake_face_{c}.jpg",
              _cell_fill(s, s.tpl.anchors[c]))
             for c, pid in _face_slots_json(s).items() if c in here]
    jobs += [(p, here[c], _intraoral_state(p.editor, s.slot_windows[k], here[c]),
              p.flip_v, _io_bake(s, k, c))
             for k, p in reps for k2, c in s.tpl.io_cells if k2 == k and c in here]
    _prebake(jobs)
    for entry in slot_entries:
        if entry["empty"]:
            continue
        slot = entry["slot"]
        members = s.bins[slot]
        photo = _photo(s, members[0])
        win = s.slot_windows[slot]
        # 수제 레이아웃 상속 — place_photo_in_slot 은 **앵커 위치**에
        # 놓으므로, 새 슬라이드의 앵커·배경판을 세션 창(상속된 레이아웃)
        # 으로 먼저 옮겨야 사진이 사람 레이아웃 자리에 들어간다.
        for nm in (slot, W.backdrop_shape_name(slot)):
            shp = T.find_shape(slide, nm)
            if shp is not None:
                shp.left = int(round(win.x * EMU_PER_CM))
                shp.top = int(round(win.y * EMU_PER_CM))
                shp.width = int(round(win.w * EMU_PER_CM))
                shp.height = int(round(win.h * EMU_PER_CM))
        bw, bh = cover_base_ext_cm(photo.w, photo.h, win)
        pl = editor_to_placement(photo.editor, win, bw, bh, PPC)
        # 창에 보이는 만큼만 구워서 넣는다 — 그래야 이웃 슬롯을 침범하지
        # 않는다. 환자 폴더에도 **이것**이 간다: 폴더와 PPT 가 다른 그림이면
        # 나중에 어느 쪽이 진짜인지 다투게 된다.
        baked, bwh = _bake_window(photo, win, photo.editor, photo.flip_v,
                                  s.tmp / f"bake_{slot}.jpg")
        if slot in s.tpl.absent:
            # 이 양식의 차수 장에는 이 자리가 없다 — 사진은 파일로만 남긴다
            tx.stage_file(baked or photo.path, entry["file"])
        elif baked and s.tpl.made:
            c = s.tpl.styles[slot]
            W.put_in_cell(slide, slot, win, baked, slot, _letterbox_color(), c.r, c.bw, c.bc)
            tx.stage_file(baked, entry["file"])
        elif baked:
            # 창에 맞춰 구웠으므로 창 그대로 넣는다 — cover-fit 에 맡기면
            # 구운 파일의 정수 픽셀 비율로 크기를 다시 셈해 직전 차수
            # 사진과 0.01cm 어긋나 보인다.
            W.place_photo_in_slot(slide, slot, baked, bwh,
                                  placement=_exact_placement(win),
                                  letterbox_color=_letterbox_color())
            tx.stage_file(baked, entry["file"])
        else:
            staged_img = tx.stage_file(photo.path, entry["file"])
            W.place_photo_in_slot(slide, slot, staged_img, (photo.w, photo.h),
                                  placement=pl,
                                  letterbox_color=_letterbox_color(),
                                  flip_v=photo.flip_v)
        if entry.get("raw"):
            tx.stage_file(photo.path, entry["raw"])
        # 같은 자리의 추가 촬영본: 파일로만 저장 (슬라이드는 대표 1장)
        for extra_pid, ex in zip(members[1:], entry["extras"]):
            tx.stage_file(_photo(s, extra_pid).path, ex["file"])
    # 날짜 칸을 검수 화면에서 고쳐 썼으면 그쪽이 이긴다
    _write_visit_label(slide, s.note_overrides.get(CD.NOTE_DATE) or info_text,
                   None if inherit else getattr(s, "label_style", None),
                   pin=not inherit, tpl=s.tpl)
    # 차수 노트 — 채운 칸이 있는 박스만 건드린다(양식의 안내문을 함부로 지우지 않는다)
    # 자동 계산 기본값·오버레이 수정본이 함께 나간다 — 화면 미리보기와
    # 결과물이 같아야 한다
    for box, text in _note_text(s).items():
        # 빈 줄만 남은 박스는 '안 채운 것'이다. 서식의 빈 줄을 그대로
        # 살리면서(양식의 글 시작 높이) 손 안 댄 박스의 안내문은 지키려면
        # 공백을 걷어내고 판단해야 한다.
        if text.strip():
            CD.set_note_text(slide, box, text, small_pt=_small_pt(box))
    # 통째 복사 상속이면 속성 조정이 필요 없다 — 빈 줄 크기만 바로잡는다
    if inherit:
        for key in (CD.NOTE_STATUS, cfg.ppt.info_box_name,
                    CD.NOTE_SOAP, CD.NOTE_LL, CD.NOTE_NEXT):
            CD.fix_empty_para_sizes(slide, key)
    else:
        st_style = getattr(s, "status_style", None)
        if st_style:
            CD.style_note_box(slide, CD.NOTE_STATUS, st_style)

    # 3) 차수 장 말고 나머지 장. 얼굴은 여기서 구운 사본을 파일로도 저장한다 —
    #    슬라이드와 폴더가 같은 그림이어야 한다.
    face_bakes = _place_faces(deck, s)
    _place_intraoral(deck, s)
    _apply_line_moves(deck, s)      # 검수 화면에서 끌어 옮긴 계측선
    _fill_patient_info(deck, s)
    if s.tpl.made:
        _place_recall(prs, deck, s)
        _clear_empty(deck, s.tpl)
        values = _session_values(s, date_str)
        for no, sl in deck.items():
            fill_texts(sl, s.tpl.texts.get(no, ()), values, s.tpl)
        Rd.write_stamp(slide, s.visit, date_str, s.tpl.id, s.tpl.rev)
        for ce in pl_plan["cells"]:             # 직접 넣은 칸(방사선 등) — 파일로도 남긴다
            tx.stage_file(face_bakes.get(ce["pid"]) or _photo(s, ce["pid"]).path, ce["file"])
            if ce["raw"]:
                tx.stage_file(_photo(s, ce["pid"]).path, ce["raw"])
    for pid, fe in zip(s.face, pl_plan["faces"]):
        photo = _photo(s, pid)
        tx.stage_file(face_bakes.get(pid) or photo.path, fe["file"])
        if fe.get("raw"):
            tx.stage_file(photo.path, fe["raw"])

    # 3b) 추가 작업용 — 슬라이드에는 안 들어가고 손질본만 파일로. 슬롯과 같은
    #     길(_bake_window)로 굽고 반전도 사진의 값을 따른다. 굽기가 꺼진 설치본
    #     (export_px_per_cm=0)에서는 원본이 그대로 간다 — 슬롯도 그렇다.
    #     비어 있으면 아무것도 쌓지 않으므로 폴더도 생기지 않는다.
    for n, ex in enumerate(pl_plan.get("extras", []), start=1):
        photo = _photo(s, ex["pid"])
        baked, _wh = _bake_window(photo, _extra_window(s, photo), _extra_editor(s, photo.id),
                                  photo.flip_v, s.tmp / f"bake_extra_{n}.jpg")
        tx.stage_file(baked or photo.path, ex["file"])

    # 4) PPT 저장 후 원자적 확정
    tx.stage_pptx(prs, ppt_name)


@app.post("/api/commit/{sid}")
def commit(sid: str, allow_missing: bool = False, overwrite: bool = False):
    with _hold(sid) as s:
        return _commit(s, allow_missing, overwrite)


# (환자 폴더, 차수) → 이 서버가 마지막으로 확정한 때
_SAVED: dict[tuple[Path, str], float] = {}


def _commit(s: "Session", allow_missing: bool, overwrite: bool = False):
    pl_plan = _build_plan(s)
    missing = pl_plan["missing"]
    if missing and not allow_missing:
        return JSONResponse(status_code=409, content={"error": "missing_slots", "missing": missing})
    # 같은 환자를 두 창에서 열면 둘 다 같은 차수다 — 나중 것이 앞 것을 말없이 덮지 않게 묻는다.
    if not overwrite and _SAVED.get((s.patient_dir, s.visit), 0) > s.opened:
        return JSONResponse(status_code=409, content={
            "error": "saved_meanwhile",
            "detail": f"이 작업을 연 뒤에 다른 창에서 같은 차수({s.visit})를 저장했습니다"})

    # PPT 에 기록되는 방문 날짜 — 확정을 누른 날이 아니라 사진을 찍은 날.
    date_str = (_photo_date(s) or datetime.now()).strftime(cfg.ppt.info_date_format)
    ppt_name = pl_plan["ppt"]

    # PowerPoint 가 열어 둔 PPT 는 덮어쓸 수 없다 — 무거운 작업 전에 먼저 알린다.
    # 보는 대상은 재진 덱이 아니라 **이번에 덮어쓸 그 파일**이다. 초진이라도 같은
    # 이름의 덱이 이미 있고 열려 있을 수 있는데, 예전에는 그때만 검사를 건너뛰어
    # 무거운 조립을 다 마친 뒤 이동 단계에서야 실패했다.
    target_ppt = s.patient_dir / pl_plan["ppt"]
    if target_ppt.exists():
        try:
            with open(target_ppt, "rb+"):
                pass
        except PermissionError:
            return JSONResponse(status_code=409, content={
                "error": "ppt_locked",
                "detail": "PPT가 다른 프로그램(PowerPoint)에서 열려 있습니다 — "
                          "닫은 뒤 다시 확정해 주세요"})

    try:
        with S.Transaction(s.patient_dir) as tx:
            _compose_deck(s, pl_plan, tx, date_str, ppt_name)
            moved = tx.commit()
        _SAVED[(s.patient_dir, s.visit)] = time.time()

        S.append_audit(LOG_FILE, {
            "event": "commit", "mode": s.mode, "visit": s.visit,
            "patient": s.patient_dir.name,
            # 이름이 아니라 환자 폴더 기준 상대경로 — 원본은 raw/ 하위로 간다
            "files": [p.relative_to(s.patient_dir).as_posix() for p in moved],
            "slots": {k: _photo(s, v).label for k, v in s.slots.items()},
            # 추가 작업용은 슬라이드에 없어 파일명으로만 추적된다 — 여기 남긴다
            "extras": [e["file"] for e in pl_plan["extras"]],
        })
    except PermissionError as e:
        S.append_audit(LOG_FILE,
                       {"event": "commit_failed", "error": str(e)})
        raise HTTPException(409, "PPT가 다른 프로그램(PowerPoint)에서 열려 있어 "
                                 "저장하지 못했습니다(롤백됨) — 닫고 다시 확정해 "
                                 "주세요")
    except Exception as e:
        S.append_audit(LOG_FILE,
                       {"event": "commit_failed", "error": str(e)})
        raise HTTPException(500, f"확정 실패(롤백됨): {e}")

    # 다음에도 같은 덱으로 이어지도록 이번에 쓴 파일을 기억한다
    _remember_ppt(str(s.patient_dir), ppt_name)
    result = {"ok": True, "patient_dir": str(s.patient_dir),
              "ppt": ppt_name, "visit": s.visit,
              "files": [p.relative_to(s.patient_dir).as_posix() for p in moved]}
    discard_session(s)   # 업로드 원본은 환자 폴더로 복사됐다 — 임시본을 남기지 않는다
    return result


def _revisit_insert_index(prs, scan: dict | None = None) -> int:
    """새 차수 슬라이드가 들어갈 자리. `scan` 을 주면 장부를 다시 세지 않는다.

    ① **차수 글자가 가장 큰 십자뷰 슬라이드 바로 다음.** 예전에는 날짜가 가장
       늦은 장을 골랐는데, 라벨 날짜는 손으로 적다 보니 오타가 난다 — J 가 K 보다
       뒤 날짜인 덱이 실제로 있었고, 그때 새 장이 K 앞으로 들어갔다. 차수 글자는
       순서 그 자체라 그런 흔들림이 없다 (2026-08-14 결정).
    ② 글자를 하나도 못 읽으면: PHOTO_ 이름, 또는 유효 십자뷰(가로 CROSS_MIN_W_CM
       이상 사진 5장)인 마지막 장 다음.
    ③ 그것도 없으면 문서 맨 뒤.
    """
    scan = scan if scan is not None else Rd.scan_ppt_visits(prs, cfg)
    if scan["visits"]:
        return _prev_visit_slide_no(scan)     # n 번 장 뒤 = 0-기반 삽입 위치 n
    last_io = -1
    for i, slide in enumerate(prs.slides):
        shapes = list(slide.shapes)
        big = sum(1 for sh in shapes
                  if getattr(sh, "shape_type", None) == 13
                  and emu_to_cm(sh.width) >= Rd.CROSS_MIN_W_CM)
        has_photo = any(sh.name.startswith(W.PHOTO_NAME_PREFIX) for sh in shapes)
        if has_photo or big >= 5:      # 유효 십자뷰 기준 (ppt_reader 와 같은 폭)
            last_io = i
    return last_io + 1 if last_io >= 0 else len(prs.slides._sldIdLst)


# 새 슬라이드가 스스로 만드는 도형들 — 복사 대상에서 뺀다(겹쳐 두 벌이 된다).
_RESERVED_PREFIX = (W.PHOTO_NAME_PREFIX, "BACKDROP_", "MASK_")
_RESERVED_NAME = {cfg.ppt.info_box_name, CD.NOTE_DATE, CD.NOTE_STATUS,
                  CD.NOTE_SOAP, CD.NOTE_LL, CD.NOTE_NEXT}


def _copy_shapes() -> str:
    """직전 차수 슬라이드의 도형을 새 슬라이드로 가져올까 — "none"|"lines"|"all".

    기본은 "lines" 다. 정중선·교합평면 같은 기준선은 매 차수 같은 자리를 가리키므로
    따라오는 편이 맞고, 선은 글과 달리 옛 차수의 내용을 실어 나르지 않는다.
    """
    return _setting_in("copy_shapes", ("none", "lines", "all"), "lines")


# 글을 물려받을 수 있는 자유 기입 상자 — 날짜/차수·기간 상자는 매 차수 새로 쓴다.
_FREE_NOTE_BOXES = (CD.NOTE_SOAP, CD.NOTE_LL, CD.NOTE_NEXT)


def _inherit_shapes(src, dst, mode: str, slide_w_cm: float = 0.0,
                    inherited: set | None = None) -> int:
    """직전 차수 슬라이드의 도형을 새 슬라이드로 복사한다.

    "lines" 는 직선·연결선만 — 정중선·교합평면처럼 매 차수 같은 자리를 가리키는
    기준선이 이쪽이다. "all" 은 거기에 글상자와 **그 안의 글까지** 더한다: 지난
    차수 내용을 이어 고쳐 쓰는 방식이라, 그 차수에만 해당하는 주석도 따라온다.

    자유 기입 상자(좌상단 s/p·좌하단·우하단)의 글은 "all" 에서만 물려받는다.
    다른 모드에서는 상속으로 딸려 온 글을 지운다 — 수제 덱은 상자를 통째로
    복사해 오므로 지우지 않으면 지난 차수 글이 그대로 남는다.

    규약 상자 다섯은 이 경로로 오지 않는다. 이름이 있으면 이름으로, 이름이 없는
    수제 상자는 **역할로** 가려낸다(`Rd.note_role`) — 이름만 보면 이미 물려받은
    날짜/차수·Tx/Rx/App 이 한 벌 더 얹혀 글자가 겹친다.

    `inherited` 는 이번에 **실제로 물려받은 역할들**이다. 역할이 같다고 무조건
    빼면 안 된다: 앱이 만든 직전 슬라이드는 물려받는 것이 하나도 없는데, 거기에
    손으로 그려 둔 글상자가 노트 자리에 있다는 이유로 통째로 버려졌다.
    """
    if src is None or dst is None:
        return 0
    n = 0
    for key in _FREE_NOTE_BOXES:
        if mode == "all":
            sh = T.find_shape(src, key)
            t = (sh.text_frame.text if sh is not None
                 and getattr(sh, "has_text_frame", False) else "") or ""
            if t.strip() and CD.set_note_text(dst, key, t, small_pt=_small_pt(key)):
                n += 1
            continue
        sh = T.find_shape(dst, key)
        if sh is not None and getattr(sh, "has_text_frame", False) \
                and (sh.text_frame.text or "").strip():
            CD.set_note_text(dst, key, "")
    if mode == "none":
        return n
    # 규약 상자로 **실제로 물려받은 그 도형만** 건너뛴다. 역할이 같다고 다 버리면
    # 같은 구역에 글상자가 둘일 때 하나만 상속되고 나머지는 소리 없이 사라진다.
    # 어느 것이 상속되는지는 last_label_status_xml 과 같은 규칙(뒤엣것이 이긴다).
    taken: dict[str, object] = {}
    if slide_w_cm and inherited:
        for sh in src.shapes:
            role = Rd.note_role(sh, slide_w_cm)
            if role in inherited:
                taken[role] = sh
    skip = {id(sh._element) for sh in taken.values()}
    spTree = dst.shapes._spTree
    ours = {sh.name for sh in dst.shapes} if Rd.read_stamp(src) else set()
    for sh in src.shapes:
        name = str(getattr(sh, "name", ""))
        if name.startswith(_RESERVED_PREFIX) or name in _RESERVED_NAME:
            continue
        if name in ours:                                # 양식이 이미 새 장에 그려 놓았다
            continue
        if getattr(sh, "shape_type", None) == 13:       # PICTURE — 사진은 새로 넣는다
            continue
        if id(sh._element) in skip:
            continue                        # 이미 규약 상자로 물려받은 그 도형
        if mode == "lines" and getattr(sh, "shape_type", None) != _LINE_TYPE:
            continue
        new = copy.deepcopy(sh._element)
        ids = [int(e.get("id")) for e in spTree.iter(qn("p:cNvPr"))
               if (e.get("id") or "").isdigit()]
        for cnv in new.iter(qn("p:cNvPr")):
            cnv.set("id", str(max(ids, default=1) + 1))
            break                                       # 최상위 하나만 새 번호로
        spTree.append(new)
        n += 1
    return n


def _slot_to_class(slot):
    for cls, sl in cfg.slot_by_class.items():
        if sl == slot:
            return cls
    return None


# ── JSON 직렬화 ───────────────────────────────────────────────────────────────
def _photo_json(s, p: Photo):
    return {"id": p.id, "label": p.label, "confidence": round(p.confidence, 3),
            "slot": p.slot, "badge": p.badge, "ref_visit": p.ref_visit,
            "framing": p.framing, "framing_note": p.framing_note,
            "flip_v": p.flip_v, "brightness": round(p.brightness, 1),
            "taken_at": p.taken_at.isoformat(sep=" ", timespec="milliseconds") if p.taken_at else None,
            "thumb": f"/api/thumb/{s.id}/{p.id}",
            # 상자의 카드처럼 작게 보이는 자리에 쓴다 — 원본을 내려받을 이유가 없다
            "card": f"/api/thumb/{s.id}/{p.id}?w=320",
            "editor": {"dx": round(p.editor.dx_px, 2), "dy": round(p.editor.dy_px, 2),
                       "scale": round(p.editor.scale, 4), "angle": round(p.editor.angle_deg, 3)},
            # 'initial-fit 으로 초기화' 가 돌아갈 자리
            "editor0": {"dx": round(p.editor0.dx_px, 2), "dy": round(p.editor0.dy_px, 2),
                        "scale": round(p.editor0.scale, 4),
                        "angle": round(p.editor0.angle_deg, 3)}}


def _review_json(s):
    slots = {}
    for slot in cfg.ppt.slot_names:
        pid = s.slots.get(slot)
        slots[slot] = _photo_json(s, _photo(s, pid)) if pid else None
    face = [_photo_json(s, _photo(s, pid)) for pid in s.face]
    bins = {k: [_photo_json(s, _photo(s, pid)) for pid in s.bins.get(k, [])]
            for k in list(cfg.ppt.slot_names) + ["FACE"]}
    return {"mode": s.mode, "visit": s.visit, "slots": slots, "face": face, "bins": bins,
            "face_slots": _face_slots_json(s),
            "face_editors": _face_editors_json(s),
            "face_editors0": _face_editors_json(s, s.face_editors0),
            "face_framing": dict(s.face_framing),
            # 추가 작업용 — 순서 그대로. 편집기 값은 없으면 identity 로 내려간다.
            **_extra_json(s),
            "missing": [sl for sl in cfg.ppt.slot_names if sl not in s.slots]}


# 정적 파일 (프론트엔드)

# ── 업데이트 · 가중치 ─────────────────────────────────────────────────────────
# 터미널을 안 여는 사람이 쓴다. 버그를 고쳐도 상대 컴퓨터에 안 들어가면 고친 게 아니다.


def _busy() -> bool:
    """확정하지 않은 작업이 있나. 있으면 재시작이 그 작업을 날린다."""
    return any(getattr(s, "photos", None) for s in SESSIONS.values())


def _safe_check() -> Up.UpdateStatus:
    """확인이 어떻게 터지든 **500 을 내지 않는다.**

    한 번 이렇게 무너진 적이 있다. `git log` 출력을 CP949 로 디코딩하다 죽어
    500 이 났고, 화면의 `.catch(() => null)` 이 그걸 삼켜 배너가 아예 안 떴다.
    사용자에게는 '최신입니다'와 구분되지 않았다 — 업데이트가 조용히 멈춘 것이다.

    실패는 반드시 **사유를 달고** 화면까지 가야 한다.
    """
    try:
        return Up.check(busy=_busy())
    except Exception as e:                                        # noqa: BLE001
        st = Up.UpdateStatus()
        st.reason = f"확인 중 오류: {type(e).__name__}: {e}"[:300]
        return st


@app.get("/api/update/check")
def update_check():
    """새 버전이 있나. **네트워크를 쓴다** — 화면은 배너로만 쓰고 기다리게 하지 말 것."""
    return _safe_check().to_json()


class UpdateApplyReq(BaseModel):
    force: bool = False      # 직접 수정한 파일을 백업하고 강제 진행
    discard: list[str] = []  # 사람이 목록을 보고 버리기로 고른 세션 — 먼저 지우고 진행


@app.post("/api/update/apply")
def update_apply(req: UpdateApplyReq = Body(default=UpdateApplyReq())):
    for sid in req.discard:
        s = SESSIONS.get(sid)
        if s:
            discard_session(s)           # 다른 창에서 저장이 돌고 있으면 끝난 뒤에 지워진다 — 그때까지는 막는다
    st = _safe_check()
    if not st.has_update:
        return {"ok": False, "detail": st.reason or "이미 최신입니다"}
    # 확정하지 않은 작업(busy) 차단은 강제로도 못 넘는다 — 작업이 날아간다.
    if st.blocked and not (req.force and "직접 수정" in st.blocked):
        return {"ok": False, "detail": st.blocked}
    try:
        return Up.apply_update(force=req.force)
    except Exception as e:                                        # noqa: BLE001
        return {"ok": False, "detail": f"{type(e).__name__}: {e}"[:300]}


# 바탕화면 바로가기가 가리킬 아이콘. **이름에 번호가 붙어 있는 것이 핵심**이다.
#
# 윈도우는 바로가기 아이콘을 (경로, 인덱스)로 캐시한다. 같은 이름으로 그림만 갈아
# 끼우면 파일이 바뀌어도 캐시에 있는 옛 그림을 계속 보여준다 — 실제로 그랬다.
# 경로가 달라져야 캐시가 비켜난다.
#
# 옛 이름(crocs.ico)도 같은 그림으로 남겨 둔다. 아직 수리되지 않은 바로가기가
# 가리키는 자리라, 지우면 아이콘이 깨진다. 한 버전 뒤에 지운다.
SHORTCUT_ICON = "crocs-2.ico"


def _win_repo_path() -> tuple[str, str] | None:
    """(powershell 실행 파일, 윈도우식 프로그램 경로). 윈도우가 아니면 None.

    WSL 개발 환경의 powershell.exe 도 받는다 — 동작을 실제로 확인할 수 있어야 한다.
    """
    exe = "powershell" if os.name == "nt" else shutil.which("powershell.exe")
    if not exe:
        return None
    repo = str(BACKEND_DIR.parent.parent)
    if os.name != "nt":                        # WSL — 경로만 윈도우 식으로
        r = subprocess.run(["wslpath", "-w", repo], capture_output=True,
                           encoding="utf-8")
        if r.returncode == 0:
            repo = r.stdout.strip()
    return exe, repo


def _repair_shortcut_icon() -> None:
    """아이콘 파일 이름이 바뀌었으면 바탕화면 바로가기의 **아이콘 경로만** 고친다.

    지우고 다시 만들지 않는다. 사용자가 바로가기를 옮겨 놨거나 이름을 바꿨을 수
    있고, 그건 그 사람 것이다. 우리가 고치는 것은 **우리 파일을 가리키던 줄** 하나뿐이다.

    바로가기가 없으면 아무것도 안 한다 — 지운 사람에게 다시 만들어 주는 것은 참견이다.
    다른 폴더를 가리키면(다시 설치한 경우) 손대지 않는다. 그건 판단이 필요한 일이라
    설정의 '바탕화면 바로가기' 버튼으로 남긴다.

    한 번 돌면 settings.json 에 이름을 적어 두고 다시 돌지 않는다. 이름이 같으면
    powershell 을 띄우지도 않으므로 평소 기동 비용은 0 이다.
    """
    try:
        if _setting("shortcut_icon") == SHORTCUT_ICON:
            return
        got = _win_repo_path()
        if got is None:                        # 윈도우가 아니다 — 할 일이 없다
            _save_setting("shortcut_icon", SHORTCUT_ICON)
            return
        exe, repo = got
        icon = f"{repo}\\assets\\{SHORTCUT_ICON},0"
        ps = (
            "$sh=New-Object -ComObject WScript.Shell;"
            "$p=@();"
            "try{$d=$sh.SpecialFolders.Item('Desktop'); if($d){$p+=(Join-Path $d 'CRoCs.lnk')}}catch{};"
            "$p+=(Join-Path $env:USERPROFILE 'Desktop\\CRoCs.lnk');"
            "$p+=(Join-Path $env:USERPROFILE 'OneDrive\\Desktop\\CRoCs.lnk');"
            "$n=0;"
            "foreach($f in ($p | Select-Object -Unique)){"
            "  if(Test-Path $f){"
            "    $s=$sh.CreateShortcut($f);"
            f"    if($s.TargetPath -like '{repo}\\*'){{"
            f"      if($s.IconLocation -ne '{icon}'){{ $s.IconLocation='{icon}'; $s.Save(); }}"
            "      $n++;"
            "    }"
            "  }"
            "};"
            "Write-Output $n"
        )
        r = subprocess.run([exe, "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-Command", ps],
                           capture_output=True, encoding="utf-8",
                           errors="replace", timeout=30)
        fixed = (r.stdout or "").strip().splitlines()
        print(f"[바로가기] 아이콘 경로 갱신 — {fixed[-1] if fixed else '?'}개")
        # 실패했어도 적어 둔다. 매번 powershell 을 띄우는 것이 깨진 아이콘보다 나쁘다 —
        # 고치는 길은 설정의 '바탕화면 바로가기' 버튼으로 남아 있다.
        _save_setting("shortcut_icon", SHORTCUT_ICON)
    except Exception as e:                                        # noqa: BLE001
        # 아이콘 하나 때문에 프로그램이 안 뜨면 안 된다
        print(f"[바로가기] 아이콘 갱신 건너뜀: {type(e).__name__}: {e}")


@app.post("/api/shortcut")
def make_shortcut():
    """바탕화면에 CRoCs 바로가기 — 설치 이후에도 설정에서 만들 수 있게.

    install.bat 의 같은 스텝은 설치/재설치 때만 돌아서, 이미 설치한 사람은
    이 버튼이 유일한 경로다. Windows 전용 (WSL 개발 환경의 powershell.exe 도
    허용 — 동작 검증용).
    """
    got = _win_repo_path()
    if got is None:
        return {"ok": False, "detail": "Windows에서만 만들 수 있습니다"}
    exe, repo = got
    ps = (
        "$sh=New-Object -ComObject WScript.Shell;"
        "$d=$sh.SpecialFolders.Item('Desktop');"
        "if(-not $d){$d=Join-Path $env:USERPROFILE 'Desktop'};"
        "$s=$sh.CreateShortcut((Join-Path $d 'CRoCs.lnk'));"
        f"$s.TargetPath='{repo}\\run.bat';"
        f"$s.WorkingDirectory='{repo}';"
        f"$s.IconLocation='{repo}\\assets\\{SHORTCUT_ICON},0';"
        "$s.Save(); Write-Output $d"
    )
    try:
        r = subprocess.run([exe, "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-Command", ps],
                           capture_output=True, encoding="utf-8",
                           errors="replace", timeout=30)
    except Exception as e:                                        # noqa: BLE001
        return {"ok": False, "detail": f"{type(e).__name__}: {e}"[:200]}
    if r.returncode != 0:
        return {"ok": False,
                "detail": ((r.stderr or r.stdout or "").strip()[:300]
                           or "만들지 못했습니다")}
    lines = [l for l in (r.stdout or "").splitlines() if l.strip()]
    return {"ok": True, "desktop": lines[-1] if lines else ""}


@app.post("/api/update/rollback")
def update_rollback():
    if _busy():
        return {"ok": False, "detail": "확정하지 않은 작업이 있습니다"}
    try:
        return Up.rollback()
    except Exception as e:                                        # noqa: BLE001
        return {"ok": False, "detail": f"{type(e).__name__}: {e}"[:300]}


@app.post("/api/update/restart")
def update_restart():
    """재시작 종료코드로 죽는다. `run.bat`/`run.command` 의 루프가 다시 띄운다.

    파이썬은 자기 자신을 바꿔치울 수 없다 — 이미 메모리에 올라간 모듈은 `git pull`
    뒤에도 그대로다. 프로세스를 새로 띄우는 수밖에 없다.
    """
    if _busy():
        return {"ok": False, "detail": "확정하지 않은 작업이 있습니다"}
    threading.Timer(0.5, Up.restart_now).start()      # 응답을 먼저 보내고 죽는다
    return {"ok": True}


class PrefsReq(BaseModel):
    months_unit: str | None = None
    save_raw: bool | None = None
    # 사진이 갈 자리 — "visit"(교정번호_차수 폴더) | "flat"(환자 폴더에 바로)
    photo_dir: str | None = None
    # 원본 사본이 갈 자리 — "none"(저장 안 함) | "visit" | "flat"
    raw_dir: str | None = None
    # 형식 **목록** — 첫 번째가 생성용, 전부가 인식용. 빈 목록 = 기본만.
    folder_patterns: list[str] | None = None
    ppt_patterns: list[str] | None = None
    # 새 PPT 라벨 표기 — "tight"(YY.MM.DD (초진 A)) | "spaced"(YY. MM. DD. (초진 A))
    label_format: str | None = None
    # 직전 차수 슬라이드의 도형 복사 — "none" | "lines" | "all"
    copy_shapes: str | None = None
    note_sizes: dict[str, float] | None = None   # 좌상단 s/p·좌하단·우하단 글자 크기
    letterbox_color: str | None = None           # 회전·축소로 드러나는 빈 자리 색


def _saved_patterns(key: str = "folder_patterns") -> list[str]:
    got = _setting(key)
    return [p for p in got if isinstance(p, str) and p] if isinstance(got, list) else []


def _ppt_pattern() -> str:
    """새 PPT 파일 이름 형식 — 목록의 첫 번째, 없으면 config 기본."""
    saved = _saved_patterns("ppt_patterns")
    return saved[0] if saved else cfg.naming.ppt_pattern


def _ppt_patterns() -> list[str]:
    """PPT 파일명 파싱에 시도할 형식들 — 등록 목록이 전부다.

    목록이 비어 있을 때만 config 기본형이 안전망으로 쓰인다. 예전에는 기본형을
    항상 뒤에 붙였는데, 그러면 병원번호가 든 기본형을 지울 길이 없다
    (2026-08-13 결정). 옛 형식 파일을 계속 읽으려면 그 형식을 목록에 남겨 둔다.
    """
    out = []
    for p in (_saved_patterns("ppt_patterns")
              or [cfg.naming.ppt_pattern, *cfg.naming.ppt_patterns_legacy]):
        # 원형 + 생성형 변형 — 순번 같은 인식 전용 블록이 든 형식으로 "없는 셈
        # 치고" 만든 파일이나 병원번호 없이 만든 파일도 같은 형식으로 읽힌다.
        for q in (p, N.strip_recognition(p),
                  N.strip_recognition(p, {"hospital_id"})):
            if q and q not in out:
                out.append(q)
    return out


# 새 PPT 라벨 표기 두 가지 — 설정에서 고른다. **새 PPT 를 만들 때만** 쓰인다.
_BASE_FP = {"paren": True, "paren_space": True, "letter_space": True,
            "has_letter": True}
_FMT_FP = {
    "tight":  {**_BASE_FP, "spaced": False, "trailing_dot": False},
    "spaced": {**_BASE_FP, "spaced": True,  "trailing_dot": True},
}


def _label_format() -> str:
    """새 PPT 라벨 표기 — "tight"(YY.MM.DD) 또는 "spaced"(YY. MM. DD.)."""
    return _setting_in("label_format", tuple(_FMT_FP), "tight")


def _render_label(date_str: str, visit: str, fp: dict | None = None,
                  word: str | None = None) -> str:
    """차수 라벨 한 벌.

    새 PPT: 설정의 두 표기 중 하나 — **새 PPT 에만 적용**. 기존 PPT 이어쓰기:
    그 덱 마지막 십자뷰 라벨의 표기 지문(fp)을 따른다 — 한 덱 안에서 표기가
    섞이지 않게. 덱에 차수 글자가 없으면 글자 없이 쓴다 — 글자를 붙이면 기존
    무글자 슬라이드들이 "글자 차수 이전"이 되어 자동 부여에서 통째로 빠진다.
    지문이 없으면(라벨을 못 읽은 덱) 설정 표기로 물러난다.
    """
    fp = fp or _FMT_FP[_label_format()]
    nums = re.findall(r"\d+", date_str)
    if len(nums) >= 3:
        sep = ". " if fp.get("spaced") else "."
        date = (sep.join(f"{int(x):02d}" for x in nums[:3])
                + ("." if fp.get("trailing_dot") else ""))
    else:
        date = date_str
    # 낱말은 ① 사람이 확인 줄에서 고른 것 ② 그 덱이 쓰던 것 ③ 기본값 순.
    # 첫 차수는 낱말이 아니라 "초진"이다 — 고를 것이 없다.
    kind = ("초진" if visit == "A"
            else (word or (fp or {}).get("word") or "재진"))
    # 띄어쓰기까지 그 덱을 따른다 — "18(재진 C)" 인 덱에 "18 (재진 D)" 를 적으면
    # 같은 슬라이드 묶음 안에서 표기가 갈린다.
    inner = (f"{kind}{' ' if fp.get('letter_space', True) else ''}{visit}"
             if visit and fp.get("has_letter", True) else kind)
    gap = " " if fp.get("paren_space", True) else ""
    return (f"{date}{gap}({inner})" if fp.get("paren", True)
            else f"{date}{gap}{inner}")


def _parse_ppt_name(name: str):
    """PPT 파일명 → Identifiers. 등록된 형식을 차례로 시도한다."""
    last = None
    for pat in _ppt_patterns():
        try:
            return N.parse_ppt_filename(
                name, pat,
                **_ID_RULES)
        except N.NamingError as e:
            last = e
    raise last


def _remembered_ppt(folder: str) -> str:
    """이 환자에게 마지막으로 이어붙인 PPT (환자 폴더 기준 상대경로).

    열쇠는 폴더 이름이다 — 맥에서 읽은 이름은 자모가 분해돼 있어(NFD) 그대로
    비교하면 방금 적어 둔 값도 못 찾는다. 넣을 때도 찾을 때도 조합형으로 맞춘다.
    """
    try:
        d = _setting("ppt_choice") or {}
        # 열쇠는 환자 폴더의 **전체 경로**다 — 저장 위치가 여럿이면 폴더 이름만으로는
        # 서로 다른 환자가 같은 열쇠를 쓴다. 옛 기록(이름만)은 읽어만 준다.
        return str(d.get(N.nfc(folder))
                   or d.get(N.nfc(Path(folder).name)) or "")
    except Exception:                                   # noqa: BLE001
        return ""


def _remember_ppt(folder: str, rel: str) -> None:
    """확정한 뒤 그 파일을 기억해 둔다 — 다음에도 같은 덱으로 이어진다."""
    folder, rel = N.nfc(folder), N.nfc(rel)
    try:
        with _edit_settings() as d:
            choice = d.get("ppt_choice")
            d["ppt_choice"] = {**(choice if isinstance(choice, dict) else {}), folder: rel}
    except OSError:
        pass


def _find_ppt(entries: list[Path], base: Path, ids) -> Path | None:
    """이 환자의 PPT 파일 고르기. 후보가 여럿이면 아래 순서로 하나를 정한다.

    ① **마지막에 이어붙인 그 파일** — 한 환자의 기록이 두 덱으로 갈리지 않게,
       확정할 때 기억해 둔 것을 가장 먼저 쓴다.
    ② **환자 폴더 바로 아래**에 있는 것 — 하위 폴더로 치운 것은 대개 보관본이다.
    ③ 생성 형식과 이름이 같은 것.
    ④ 그래도 남으면 이름 오름차순.

    후보는 `.pptx` 중 등록된 이름 형식으로 읽히고 교정번호가 이 환자인 것뿐이다.
    상대경로를 쓰므로 하위 폴더에 같은 이름이 있어도 서로 다른 후보로 다룬다.
    """
    remembered = N.nfc(_remembered_ppt(str(base)))
    gen = N.nfc(_gen_ppt_name(ids))
    best = None
    for p in entries:
        if p.suffix.lower() != ".pptx" or p.name.startswith("~$"):
            continue
        rel = p.relative_to(base).as_posix()
        key = N.nfc(rel)
        # 이름 형식이 안 맞거나 교정번호가 다른 덱은 원래 후보가 아니다. 다만 사람이
        # "폴더 번호가 맞음 — 이 덱을 이 환자 것으로 지정" 으로 **기억시킨** 덱은
        # 예외다(`/api/folder/ppt` 는 그 폴더의 아무 .pptx 나 받는다). 예전에는
        # 여기서 걸러져 버튼을 눌러도 아무 일이 없었다.
        if key != remembered:
            try:
                got = _parse_ppt_name(p.name)
            except N.NamingError:
                continue
            if got.ortho_id != ids.ortho_id:
                continue
        rank = (0 if key == remembered else 1,      # ① 기억해 둔 것
                len(Path(rel).parts) - 1,           # ② 얕을수록 먼저
                0 if N.nfc(p.name) == gen else 1,   # ③ 생성 형식 이름
                key.lower())                        # ④ 이름순
        if best is None or rank < best[0]:
            best = (rank, p)
    return best[1] if best else None


def _folder_pattern() -> str:
    """새 폴더를 만들 때 쓰는 형식 — 목록의 첫 번째, 없으면 config 기본."""
    saved = _saved_patterns()
    return saved[0] if saved else cfg.naming.folder_pattern


def _folder_patterns() -> list[str]:
    """폴더명 파싱에 시도할 형식들 — 등록 목록이 전부다.

    목록이 비어 있을 때만 config 기본형이 안전망으로 쓰인다. 예전에는 기본형을
    항상 뒤에 붙였는데, 그러면 병원번호가 든 기본형을 지울 길이 없다
    (2026-08-13 결정). 옛 형식으로 만든 폴더를 계속 읽으려면 — 기존 폴더의
    이름을 고쳐 쓰는 선택지는 없다, 의료 기록이다 — 그 형식을 목록에 남겨 둔다.
    """
    out = []
    for p in _saved_patterns() or [cfg.naming.folder_pattern]:
        # 원형 + 생성형 변형 — 순번 없이 만든 폴더·병원번호 없는 폴더도 읽힌다.
        for q in (p, N.strip_recognition(p),
                  N.strip_recognition(p, {"hospital_id"})):
            if q and q not in out:
                out.append(q)
    return out


def _parse_folder(name: str, **kw):
    """폴더명 → Identifiers. 쓸 수 있는 형식을 차례로 시도한다."""
    last = None
    for pat in _folder_patterns():
        try:
            return N.parse_pattern(name, pat, **kw)
        except N.NamingError as e:
            last = e
    raise last


def _gen_folder_name(ids) -> str:
    """새 환자 폴더 이름 — ★ 형식에서 미리 정할 수 없는 블록(순번·*·자릿수
    범위)과, 비어 있으면 병원번호까지 뺀 **생성형**으로 만든다."""
    extra = set() if ids.hospital_id else {"hospital_id"}
    return N.folder_name(ids, N.strip_recognition(_folder_pattern(), extra))


def _gen_ppt_name(ids) -> str:
    """새 PPT 파일 이름 — 폴더와 같은 규칙의 생성형."""
    extra = set() if ids.hospital_id else {"hospital_id"}
    return N.ppt_filename(ids, N.strip_recognition(_ppt_pattern(), extra))


NOTE_SIZE_KEYS = (CD.NOTE_SOAP, CD.NOTE_LL, CD.NOTE_NEXT)


def _note_sizes() -> dict:
    try:
        return {k: float(v) for k, v in (_setting("note_sizes") or {}).items()
                if k in NOTE_SIZE_KEYS}
    except Exception:                                   # noqa: BLE001
        return {}


def _apply_note_sizes() -> None:
    """설정한 노트 글자 크기를 양식의 자리표에 반영한다 — 화면과 생성이 함께 따라온다."""
    TPL.apply_note_sizes(_note_sizes())


def _prefs_json() -> dict:
    return {"months_unit": _months_unit(), "save_raw": _save_raw(),
            "photo_dir": _photo_dir(), "raw_dir": _raw_dir(),
            "folder_patterns": _saved_patterns(),
            "folder_pattern_default": cfg.naming.folder_pattern,
            "ppt_patterns": _saved_patterns("ppt_patterns"),
            "ppt_pattern_default": cfg.naming.ppt_pattern,
            "label_format": _label_format(),
            "copy_shapes": _copy_shapes(),
            "note_sizes": {k: v["size_pt"] for k, v in TPL.note_boxes.items()
                           if k in NOTE_SIZE_KEYS},
            "letterbox_color": _letterbox_color()}


@app.get("/api/prefs")
def prefs_get():
    return _prefs_json()


@app.post("/api/prefs")
def prefs_set(req: PrefsReq):
    """개인화 설정. **`settings.json`(설치본 공용)** 에 둔다 — 브라우저마다 다르면
    한 환자 PPT 안에서 표기가 섞이고, 저장되는 파일 구성도 그날그날 달라진다.

    보낸 항목만 바꾼다. 화면이 항상 전부를 보내야 한다면 한 항목을 고칠 때마다
    나머지를 실어 나르다가 언젠가 하나를 빠뜨린다.
    """
    if req.months_unit is not None and req.months_unit not in ("int", "half"):
        raise HTTPException(400, "int 또는 half")
    if req.photo_dir is not None and req.photo_dir not in ("visit", "flat"):
        raise HTTPException(400, "visit 또는 flat")
    if req.raw_dir is not None and req.raw_dir not in ("none", "visit", "flat"):
        raise HTTPException(400, "none, visit 또는 flat")
    with _edit_settings() as d:
        _apply_prefs(req, d)                   # 검증에 걸리면(400) 아무것도 쓰지 않는다
    _apply_note_sizes()                        # 노트 글자 크기도 즉시 반영
    return _prefs_json()


def _apply_prefs(req: "PrefsReq", d: dict) -> None:
    """보낸 항목만 설정 d 에 얹는다. 틀린 값은 400."""
    if req.months_unit is not None:
        d["months_unit"] = req.months_unit
    if req.save_raw is not None:                       # 스위치만 오는 옛 요청
        d["save_raw"] = bool(req.save_raw)
        d["raw_dir"] = "visit" if req.save_raw else "none"
    if req.raw_dir is not None:                        # 둘 다 오면 이쪽이 이긴다
        d["raw_dir"] = req.raw_dir
        d["save_raw"] = req.raw_dir != "none"
    if req.photo_dir is not None:
        d["photo_dir"] = req.photo_dir
    if req.note_sizes is not None:
        clean = {}
        for k, v in req.note_sizes.items():
            if k not in NOTE_SIZE_KEYS:
                raise HTTPException(400, f"모르는 노트 칸: {k}")
            try:
                v = float(v)
            except (TypeError, ValueError):
                raise HTTPException(400, "숫자를 넣어주세요")
            if not 6 <= v <= 40:
                raise HTTPException(400, "글자 크기는 6~40pt 사이여야 합니다")
            clean[k] = v
        if clean:
            d["note_sizes"] = {**(d.get("note_sizes") or {}), **clean}
    if req.folder_patterns is not None:
        pats = []
        for pat in (p.strip() for p in req.folder_patterns):
            if not pat or pat in pats:
                continue
            if (set('\\/:*?"<>|') & set(pat)) or any(
                    k not in pat for k in ("{name}", "{ortho_id}")):
                raise HTTPException(400, '형식에는 {name} {ortho_id} 가 있어야 하고 '
                                         '(병원번호는 선택) \\ / : * ? " < > | 는 못 씁니다')
            # 역파싱 라운드트립 — 만들 수 있어도 못 읽으면 환자 목록이 깨진다.
            # 인식 전용 블록(순번·*·자릿수 범위)은 생성 때 빠지므로, 실제로
            # 만들어질 모습(생성형)으로 검사한다.
            gen = N.strip_recognition(pat)
            probe = _probe_ids()
            try:
                N.parse_pattern(N.folder_name(probe, gen), gen, label="폴더명",
                                **_ID_RULES)
            except N.NamingError:
                raise HTTPException(400, f"'{pat}' 형식은 폴더명을 다시 읽어낼 수 "
                                         "없습니다 — 항목 사이에 구분 문자를 넣어주세요")
            pats.append(pat)
        if pats:
            d["folder_patterns"] = pats
        else:
            d.pop("folder_patterns", None)      # 빈 목록 = 기본 형식만
    if req.ppt_patterns is not None:
        pats = []
        probe = _probe_ids()
        for pat in (p.strip() for p in req.ppt_patterns):
            if not pat:
                continue
            if not pat.lower().endswith(".pptx"):
                pat += ".pptx"                  # 확장자 블록은 없다 — 붙여 준다
            if pat in pats:
                continue
            if set(chr(92) + '/:?"<>|') & set(pat):
                raise HTTPException(400, 'PPT 이름에 \\ / : ? " < > | 는 못 씁니다')
            if "{ortho_id}" not in pat:
                raise HTTPException(400, "형식에는 {ortho_id} 가 있어야 합니다 "
                                         "(이름·병원번호는 선택)")
            gen = N.strip_recognition(pat)
            try:
                N.parse_ppt_filename(
                    N.ppt_filename(probe, gen), gen,
                    **_ID_RULES)
            except (N.NamingError, KeyError):
                raise HTTPException(400, f"'{pat}' 형식은 파일명을 다시 읽어낼 "
                                         "수 없습니다 — 구분 문자를 넣어주세요")
            pats.append(pat)
        if pats:
            d["ppt_patterns"] = pats
        else:
            d.pop("ppt_patterns", None)
    if req.label_format is not None:
        if req.label_format not in _FMT_FP:
            raise HTTPException(400, "tight 또는 spaced")
        d["label_format"] = req.label_format
        d.pop("label_patterns", None)   # 옛 블록 양식 — 더는 쓰지 않는다
    if req.letterbox_color is not None:
        v = req.letterbox_color.strip().lstrip("#")
        if not re.fullmatch(r"[0-9A-Fa-f]{6}", v):
            raise HTTPException(400, "색은 RGB 6자리(예: 000000)여야 합니다")
        d["letterbox_color"] = v.upper()
    if req.copy_shapes is not None:
        if req.copy_shapes not in ("none", "lines", "all"):
            raise HTTPException(400, "none · lines · all 중 하나")
        d["copy_shapes"] = req.copy_shapes


def _existing_ppt_names() -> list[str]:
    """환자 폴더들에 실제로 있는 PPT 파일 이름 — 형식 미리보기용.

    같은 이름이 여러 환자 폴더에 있을 이유는 없지만, 있어도 한 줄로 보이면 된다.
    PowerPoint 임시 파일(~$)은 사람이 만든 이름이 아니라 뺀다.
    """
    seen: dict[str, None] = {}
    for d in sorted(ROOT.iterdir(), key=lambda x: x.name.lower()):
        if not d.is_dir() or d.name.startswith((".", "_")):
            continue
        for f in _patient_files(d):
            if f.suffix.lower() == ".pptx" and not f.name.startswith("~$"):
                seen.setdefault(f.name)
    return list(seen)


@app.get("/api/pattern_check")
def pattern_check(pattern: str = "", kind: str = "folder"):
    """조립 중인 형식으로 실제 폴더·PPT 가 읽히는지 미리 본다 (설정 화면).

    ✓ 이 형식으로 인식 · ↩ 다른 등록 형식으로는 인식 · ✗ 어느 형식으로도 못 읽음.
    형식마다 **생성형 변형**(순번 등 인식 전용 블록과 빈 병원번호를 뺀 모습)도
    함께 시도한다 — 그렇게 만들어진 이름도 그 형식 소속이기 때문이다.
    """
    dig = _ID_RULES
    ppt = kind == "ppt"
    if ppt:
        pat = pattern or _ppt_pattern()
        if not pat.lower().endswith(".pptx"):
            pat += ".pptx"                  # 조립 중인 형식엔 확장자가 없다
        names = _existing_ppt_names()
    else:
        pat = pattern or _folder_pattern()
        names = [d.name for d in sorted(ROOT.iterdir(), key=lambda x: x.name.lower())
                 if d.is_dir() and not d.name.startswith((".", "_"))]

    def parse_one(name: str, q: str):
        if ppt:
            return N.parse_ppt_filename(name, q, **dig)
        return N.parse_pattern(name, q, label="폴더명", **dig)

    out = []
    for name in names:
        row = {"name": name, "match": False, "fallback": False}
        for q in (pat, N.strip_recognition(pat),
                  N.strip_recognition(pat, {"hospital_id"})):
            if not q:
                continue
            try:
                parse_one(name, q)
                row["match"] = True
                break
            except (N.NamingError, KeyError):
                pass
        if not row["match"]:
            try:
                _parse_ppt_name(name) if ppt else _parse_folder(name, label="폴더명", **dig)
                row["fallback"] = True      # 옛/기본 형식으로는 읽힌다
            except (N.NamingError, KeyError):
                pass
        out.append(row)
    return {"items": out}


@app.get("/api/uninstall/inventory")
def uninstall_inventory():
    """지워질 것과 남을 것. **환자 자료는 기본으로 남는다** — 의료 기록이다."""
    return Un.inventory(BACKEND_DIR.parents[1], ROOT).to_json()


@app.post("/api/uninstall/prepare")
def uninstall_prepare(body: dict = Body(default={})):
    """삭제 스크립트를 만들고 앱을 끝낸다.

    Windows 는 실행 중인 파일을 잠가서 앱이 자기 폴더를 못 지운다. 스크립트를
    바깥에 만들어 두고, 앱이 끝난 뒤 사용자가 한 번 더 실행한다 — 되돌릴 수 없는
    일이라 확인이 한 번 더 있는 편이 낫다.
    """
    if _busy():
        return {"ok": False, "detail": "확정하지 않은 작업이 있습니다"}
    # 환자 자료는 받지 않는다 — body 에 drop_data 가 와도 무시한다.
    tools = [str(t) for t in (body.get("drop_tools") or [])]
    r = Un.prepare(BACKEND_DIR.parents[1], ROOT, drop_tools=tools)
    # 종료코드 0 — 재시작 루프를 끝낸다 (42 는 재시작)
    threading.Timer(1.0, lambda: os._exit(0)).start()
    return r


@app.get("/api/weights")
def weights_status():
    """가중치 준비 상태. 없으면 화면이 무엇을 어디서 받는지 안내한다."""
    try:
        import sys as _sys                                          # noqa: PLC0415
        _sys.path.insert(0, str(BACKEND_DIR.parents[1]))
        import weightstore                                          # noqa: PLC0415
        st = weightstore.scan(verify=False)
        return {"ready": st.ready,
                "items": [{"key": i.key, "state": i.state, "file": i.file,
                           "detail": i.detail, "url": i.drive_url} for i in st.items],
                "strays": [{"name": p.name, "why": w} for p, w in st.strays],
                "drop_dir": str(weightstore.DROP_DIR)}
    except Exception as e:                                          # noqa: BLE001
        return {"ready": False, "items": [], "strays": [],
                "error": f"{type(e).__name__}: {e}"}


app.mount("/static", _NoCacheStatic(directory=str(FRONTEND_DIR)), name="static")
if CLASSIC_DIR.is_dir():
    app.mount("/classic/static", _NoCacheStatic(directory=str(CLASSIC_DIR)), name="classic-static")
# 설명 그림 등 프로그램 폴더의 자산. 지금까지 `assets/` 는 바탕화면 바로가기의
# 아이콘 경로로만 쓰였고 화면에는 나가지 않았다 — 설정 창의 안내 그림이 처음이다.
app.mount("/assets", _NoCacheStatic(directory=str(PROGRAM_DIR / "assets")), name="assets")


def _port_free(port: int) -> bool:
    """그 포트에 바인딩할 수 있나 — 서버가 실제로 뜰 수 있는지와 같은 조건.

    POSIX 에서는 `SO_REUSEADDR` 를 켠다. 방금 죽은 프로세스가 남긴 TIME_WAIT 소켓이
    있으면 이 옵션 없이는 바인딩이 막히는데, 정작 uvicorn 은 이 옵션을 켜고 뜨므로
    "못 쓴다" 는 판정이 거짓이 된다 (좀비를 정리하고도 실패로 봤다).
    Windows 에서는 켜지 않는다 — 거기서는 이 옵션이 **남이 쓰는 포트도 빼앗는**
    뜻이라, 켜면 비어 있지도 않은 포트를 비었다고 보게 된다.
    """
    import socket                                                   # noqa: PLC0415
    with socket.socket() as s:
        if os.name != "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _ours_at(port: int) -> bool:
    """그 포트에 떠 있는 것이 **살아 있는 이 앱**인가.

    두 번, 넉넉한 시간을 두고 물어본다. 한 번 놓치고 좀비로 판정하면 멀쩡히 돌던
    실행을 죽이게 되는데, 그 안에는 아직 확정하지 않은 작업(담아둔 사진·조정한
    구도·입력한 노트)이 통째로 들어 있다. 되살릴 수 없는 손실이라 판정을 느슨하게
    잡는 편이 맞다.
    """
    import urllib.request                                           # noqa: PLC0415
    for attempt in range(2):
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/health", timeout=4.0) as r:
                return bool(json.loads(r.read()).get("program_dir"))
        except Exception:                                           # noqa: BLE001
            if attempt == 0:
                time.sleep(0.6)
    return False


# 실행 중인 서버가 자기 pid 와 포트를 적어 두는 자리. 새로 뜨는 쪽이 "포트를 쥔
# 것이 우리 것인가" 를 확인하는 데 쓴다 — 이게 없으면 남의 프로그램을 죽일 수 있다.
LOCK_FILE = PROGRAM_DIR / ".server.json"


def _write_lock(port: int) -> None:
    try:
        LOCK_FILE.write_text(json.dumps({"pid": os.getpid(), "port": port}),
                             encoding="utf-8")
    except OSError:
        pass


def _kill_stale(port: int) -> bool:
    """응답하지 않으면서 포트만 쥐고 있는 **우리 프로세스**를 정리한다.

    창을 닫았는데 프로세스만 남았거나 멎어 버린 경우다. 죽일 대상은 우리가 적어
    둔 pid 와 포트가 모두 맞을 때뿐이다 — 포트만 보고 죽이면 하필 그 포트를 쓰던
    남의 프로그램을 끄게 된다.
    """
    import signal                                                   # noqa: PLC0415
    try:
        d = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
    except Exception:                                               # noqa: BLE001
        return False
    pid = d.get("pid")
    if not isinstance(pid, int) or d.get("port") != port or pid == os.getpid():
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return False                    # 이미 없는 pid — 포트는 남이 쥐고 있다
    for _ in range(20):                 # 최대 2초 기다린다
        time.sleep(0.1)
        if _port_free(port):
            return True
    try:                                # 안 죽으면 강제로 (Windows 는 위가 이미 강제)
        os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
    except OSError:
        pass
    for _ in range(20):                 # 포트가 풀릴 때까지 다시 2초
        time.sleep(0.1)
        if _port_free(port):
            return True
    return False


def _route_paths(router) -> list[str]:
    """앱에 붙은 경로 전부 — 포함된 라우터 안까지.

    이 FastAPI(0.141) 는 `include_router` 한 것을 `_IncludedRouter` 로 감싸 넣고
    그 객체에는 `path` 가 없다(fastlap.py 끝 주석 참고). 겉만 훑으면 /api/fl/* 는
    늘 '없다'가 되므로 `original_router` 를 따라 들어간다.
    """
    out: list[str] = []
    for r in getattr(router, "routes", []):
        p = getattr(r, "path", None)
        if isinstance(p, str):
            out.append(p)
        inner = getattr(r, "original_router", None)
        if inner is not None:
            out.extend(_route_paths(inner))
    return out


def run():
    import webbrowser
    import uvicorn
    port = int(os.environ.get("PORT", "8000"))
    # 이미 쓰이는 포트면 서버가 뜨지 못하고 창이 그냥 닫힌다 — 사용자 눈에는
    # "실행했는데 아무 일도 안 일어남" 이다. 그래서 먼저 살펴본다.
    if not _port_free(port):
        if _ours_at(port):
            # 앞서 띄운 것이 **살아서** 돌고 있다. 두 번째를 띄울 이유가 없고,
            # 죽여서도 안 된다 — 확정 전 작업이 그 안에 있다. 브라우저만 연다.
            print(f"[알림] 이미 실행 중입니다 (포트 {port}). 브라우저만 엽니다.")
            webbrowser.open(f"http://127.0.0.1:{port}/")
            return
        if _kill_stale(port):
            # 창은 닫혔는데 프로세스만 남아 포트를 쥐고 있던 경우 — 정리하고 뜬다.
            print(f"[알림] 응답하지 않는 이전 실행을 정리하고 시작합니다 (포트 {port}).")
        else:
            # 남이 쓰는 포트다. **옆 포트로 물러나지 않는다** — 주소가 늘 같아야
            # 즐겨찾기·바로가기가 계속 맞는다. 남의 프로그램을 끌 수도 없으니
            # 무엇을 하라는 것인지 적고 멈춘다.
            print(f"[오류] 포트 {port} 을 다른 프로그램이 쓰고 있습니다.")
            print("       그 프로그램을 닫고 다시 실행해 주세요.")
            print(f"       확인:  netstat -ano | findstr :{port}")
            print(f"       이번만 다른 포트로 띄우려면:  set PORT={port + 1} && run.bat")
            try:
                input("       Enter 를 누르면 닫습니다... ")
            except EOFError:
                pass
            return
    _write_lock(port)
    # Fastest Lap 라우터가 **이 app** 에 붙었는지 기동 때 본다. `python main.py` 로
    # 띄우면 이 파일이 `__main__` 인데, fastlap 의 `import main` 이 같은 파일을 한 번
    # 더 읽어 다른 app 에 라우터를 붙인 적이 있다 — 뜬 서버에는 /api/fl/* 가 없었고
    # (404) 아무도 기동 로그만으로는 알 수 없었다. 아래 `sys.modules` 묶기가 그
    # 고침이고, 이 검사는 그것이 다시 풀렸을 때 조용히 지나가지 않게 하는 울타리다.
    if not any(p.startswith("/api/fl/") for p in _route_paths(app)):
        print("=" * 72)
        print("[경고] Fastest Lap 라우트(/api/fl/*)가 서버에 붙지 않았습니다!")
        print("       main 모듈이 두 번 읽혀 라우터가 다른 app 에 붙은 것입니다 —")
        print("       Fastest Lap 화면이 전부 404 로 실패합니다. main.py 끝의")
        print("       sys.modules 묶기와 fastlap.py 의 include_router 를 확인하세요.")
        print("=" * 72)
    # 자동화(기동 스모크 테스트)에서는 브라우저를 띄우지 않는다.
    if not os.environ.get("CROCS_NO_BROWSER"):
        threading.Timer(1.2, lambda: webbrowser.open(f"http://127.0.0.1:{port}/")).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


# ── Fastest Lap ───────────────────────────────────────────────────────────────
# **맨 끝에서** 부른다. `fastlap` 은 이 모듈의 헬퍼를 `import main as M` 로 그대로
# 쓰는데, 여기까지 오면 main 은 이미 다 정의돼 있다. 새 파일로 갈라 둔 것은
# fastest_lap 브랜치와의 cherry-pick 을 지키기 위해서다 — 이 파일이 흔들리면
# 코어 수정이 그쪽 브랜치에 안 붙는다.
#
# **속성을 건드리지 않는다.** 둘은 서로를 부르므로 어느 쪽이 먼저 불리느냐에
# 따라 상대가 반쯤 만들어진 상태일 수 있다 — 실제로 테스트가 `fastlap` 을 먼저
# 임포트하면 여기서 아직 없는 `router` 를 찾아 터졌다. 라우터를 앱에 붙이는 일은
# **fastlap 이 제 끝에서** 한다. 그때는 어느 방향이든 양쪽이 다 서 있다.
# `python main.py` 로 띄우면 이 파일은 `__main__` 이고, fastlap 의 `import main as M` 은
# **같은 파일을 두 번째로** 읽어 다른 모듈(다른 app 객체)을 만든다. 라우터가 그쪽에
# 붙어 실제로 뜬 서버에는 /api/fl/* 가 없었다(404). 이름을 같은 모듈로 묶어 둔다.
if __name__ == "__main__":
    sys.modules.setdefault("main", sys.modules[__name__])
import fastlap as _FL                                            # noqa: E402,F401
import hub as _HUB                                               # noqa: E402


if __name__ == "__main__":
    run()
