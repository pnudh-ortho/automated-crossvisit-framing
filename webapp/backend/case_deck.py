"""
슬라이드 위의 글 상자와 도형 — 노트 칸, 환자정보 줄, 수제 PPT 에서 물려받은 상자.

어느 장에 무엇이 들어가는지는 여기서 모른다. 그건 양식(`deck_template`)이 정한다.
"""

from __future__ import annotations

from copy import deepcopy
import re

from lxml import etree
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

from coords import EMU_PER_CM


# 노트 칸의 이름. 자리와 글꼴은 양식이 정한다.
NOTE_DATE = "NOTE_DATE"      # ① 날짜 · 차수  "24.08.12 (초진 A)"
NOTE_SOAP = "NOTE_SOAP"      # ② 진단 목록 또는 s)/p)
NOTE_STATUS = "NOTE_STATUS"  # ③ 와이어 + Tx./Rx./App. Period
NOTE_LL = "NOTE_LL"          # ④ 자유 기입
NOTE_NEXT = "NOTE_NEXT"      # ⑤ n) 다음 계획

# 화면에 붙는 번호 순서. 사람이 "3번 박스"라고 부를 수 있게 한 곳에 못박는다.
NOTE_ORDER = [NOTE_DATE, NOTE_SOAP, NOTE_STATUS, NOTE_LL, NOTE_NEXT]

_P14 = "{http://schemas.microsoft.com/office/powerpoint/2010/main}"


# ── 슬라이드 삭제 ─────────────────────────────────────────────────────────────
def drop_slides(prs: Presentation, keep: set[int]) -> None:
    """
    keep에 없는 슬라이드를 모두 지운다 (1-based).
    python-pptx에 삭제 API가 없어 sldIdLst와 관계(rel)를 직접 정리한다.
    """
    sldIdLst = prs.slides._sldIdLst
    for i, sldId in reversed(list(enumerate(list(sldIdLst), start=1))):
        if i in keep:
            continue
        prs.part.drop_rel(sldId.rId)
        sldIdLst.remove(sldId)
        # 구역(section) 목록도 장을 번호로 가리킨다 — 남겨 두면 PowerPoint 가 복구를 묻는다
        for ref in prs.element.iter(_P14 + "sldId"):
            if ref.get("id") == sldId.get("id"):
                ref.getparent().remove(ref)
                break


# ── 노트 텍스트박스 ───────────────────────────────────────────────────────────
def note_key(x_cm: float, y_cm: float, slide_w_cm: float) -> str:
    """텍스트박스의 위치로 어느 노트 칸인지 정한다 (십자뷰의 네 모서리).

    템플릿에는 '내용 개체 틀 2'가 두 개라 이름으로는 구분할 수 없다. 위치가
    유일한 단서이므로 판정을 여기 한 곳에만 둔다 — 이름 붙이기·보충·화면
    오버레이가 전부 같은 규칙을 써야 한 칸이 두 뜻을 갖는 일이 없다.
    """
    half = slide_w_cm / 2
    if x_cm < half and y_cm < 1.2:
        return NOTE_DATE            # ① 좌상단 — 날짜/차수
    if x_cm >= half and y_cm < 6.0:
        return NOTE_STATUS          # ③ 우상단 — 와이어 · Tx./Rx./App. Period
    if x_cm < half:
        # 십자뷰 아래칸(12.72cm~)까지 내려온 것만 좌하단이다. 그 위는 ① 아래 칸.
        return NOTE_LL if y_cm >= 12.0 else NOTE_SOAP
    return NOTE_NEXT                # ⑤ 우하단 — n) 다음


def _run_font(shape) -> dict:
    """박스 첫 글자의 글꼴(크기 pt · 색 · 굵기). 화면 오버레이를 양식과 같게 보이려는 것.

    테마색은 실제 색을 파일에서 알 수 없다(테마 파트를 따라가야 한다). 노트 박스에
    쓰이는 것은 배경 대비색 하나뿐이라 흰색으로 둔다 — 틀리면 화면만 달라 보이고
    슬라이드 결과에는 영향이 없다.
    """
    for para in shape.text_frame.paragraphs:
        for r in para.runs:
            f = r.font
            col = None
            try:
                col = str(f.color.rgb)
            except Exception:
                if f.color is not None and f.color.type is not None:
                    col = "FFFFFF"          # 테마색 → 배경 대비색으로 간주
            return {"size_pt": f.size.pt if f.size else None,
                    "color": col, "bold": bool(f.bold)}
    return {"size_pt": None, "color": None, "bold": False}


def pin_shape(slide, name: str, x_cm: float, y_cm: float) -> bool:
    """이름이 맞는 도형을 지정 좌표(cm)로 옮긴다.

    재진의 날짜/차수 박스는 사람이 만든 PPT 에서 오므로 자리가 제각각이다 —
    쓸 때마다 초진과 같은 자리로 고정한다.
    """
    for sh in slide.shapes:
        if sh.name == name:
            sh.left = Emu(int(round(x_cm * EMU_PER_CM)))
            sh.top = Emu(int(round(y_cm * EMU_PER_CM)))
            return True
    return False


def replace_with_copied_box(slide, name: str, sp_xml) -> bool:
    """원본 PPT 의 텍스트 상자를 **통째로 복사**해 오고 이름만 규약명으로 바꾼다.

    위치·크기·글꼴·문단 규칙(lstStyle)·배경까지 전부 따라오므로 속성 개별 상속이
    필요 없다. 내용은 이후 `set_note_text` 가 원래 글꼴을 되살려 갈아끼운다.
    같은 이름의 기존 박스(템플릿 것)는 제거한다.
    """
    if not sp_xml:
        return False
    spTree = slide.shapes._spTree
    for sh in list(slide.shapes):
        if sh.name == name:
            sh._element.getparent().remove(sh._element)
    new = etree.fromstring(sp_xml)
    nv = new.find(qn("p:nvSpPr"))
    cnv = nv.find(qn("p:cNvPr")) if nv is not None else None
    if cnv is None:
        return False
    ids = [int(e.get("id")) for e in spTree.iter(qn("p:cNvPr"))
           if (e.get("id") or "").isdigit()]
    cnv.set("id", str(max(ids, default=1) + 1))
    cnv.set("name", name)
    spTree.append(new)                  # 맨 뒤 = 맨 앞(z-order 위) — 글자가 보인다
    return True


def force_run_color(slide, name: str, rgb: str = "FFFFFF") -> None:
    """박스의 글자 색을 명시 RGB 로 고정한다.

    템플릿 라벨(INFO_BOX)은 색이 테마(bg1)로 지정돼 있어, 수제 PPT 에 슬라이드를
    끼워 넣으면 그 파일의 테마에 따라 검정으로 풀릴 수 있다. 명시 흰색이면
    어떤 테마에서도 같은 모습이다.
    """
    for sh in slide.shapes:
        if sh.name != name or not getattr(sh, "has_text_frame", False):
            continue
        for para in sh.text_frame.paragraphs:
            for r in para.runs:
                r.font.color.rgb = RGBColor.from_string(rgb)
        return


def fix_empty_para_sizes(slide, name: str) -> None:
    """빈 문단의 endParaRPr 크기를 본문 크기로 맞춘다.

    `set_note_text` 가 문단을 다시 만들면 빈 줄에는 run 이 없어, 복사해 온
    lstStyle 의 기본 크기(옛 마스터 32pt 등)로 떨어질 수 있다.
    """
    for sh in slide.shapes:
        if sh.name != name or not getattr(sh, "has_text_frame", False):
            continue
        base = None
        for para in sh.text_frame.paragraphs:
            for r in para.runs:
                if r.font.size:
                    base = r.font.size.pt
                    break
            if base:
                break
        if not base:
            return
        for para in sh.text_frame.paragraphs:
            if para.runs:
                continue
            p_el = para._p
            end = p_el.find(qn("a:endParaRPr"))
            if end is None:
                end = p_el.makeelement(qn("a:endParaRPr"), {})
                p_el.append(end)
            end.set("sz", str(int(base * 100)))
        return


def style_note_box(slide, name: str, style: dict) -> bool:
    """라벨 박스에 수제 PPT 의 자리·크기·폰트를 입힌다.

    `ppt_reader.last_label_style` 의 출력을 받는다 — 수제 PPT 에 이어붙일 때
    원본 라벨 모습을 따라가기 위한 것 (앱 PPT 는 (0.4, 0.4) 고정 규칙 유지).
    """
    for sh in slide.shapes:
        if sh.name != name:
            continue
        sh.left = Emu(int(round(style["x"] * EMU_PER_CM)))
        sh.top = Emu(int(round(style["y"] * EMU_PER_CM)))
        sh.width = Emu(int(round(style["w"] * EMU_PER_CM)))
        sh.height = Emu(int(round(style["h"] * EMU_PER_CM)))
        if sh.has_text_frame:
            tf = sh.text_frame
            try:
                # 원본 박스에는 자동 맞춤이 없다 — spAutoFit 이 남아 있으면
                # 상자 높이가 텍스트에 끌려가 상속한 크기가 무의미해진다.
                tf.auto_size = None
            except Exception:                                     # noqa: BLE001
                pass
            xml = style.get("lst_style_xml")
            if xml:
                # 원본 상자의 lstStyle 에서 **간격 규칙만** 이식한다.
                # 통째로 옮기면 옛 마스터 기본값(defRPr sz=3200=32pt, 불릿)까지
                # 따라와서, 명시 크기가 없는 빈 줄이 32pt 로 커진다 — 원본은
                # 모든 문단에 명시값이 있어 그 기본값이 드러나지 않았을 뿐이다.
                new = etree.fromstring(xml)
                keep = {qn("a:spcBef"), qn("a:spcAft"), qn("a:lnSpc")}
                for lvl in list(new):
                    for child in list(lvl):
                        if child.tag not in keep:
                            lvl.remove(child)
                tb = tf._txBody
                old = tb.find(qn("a:lstStyle"))
                if old is not None:
                    tb.remove(old)
                bp = tb.find(qn("a:bodyPr"))
                tb.insert(list(tb).index(bp) + 1, new)
            base = style.get("size_pt")
            for para in tf.paragraphs:
                # 줄간격은 **원본 값 그대로** — 미지정(None)이면 None 으로 둔다.
                # 1.0 을 강제로 박으면 개체 틀 상속 기본과 미묘하게 달라진다.
                para.line_spacing = style.get("line_spacing")
                if base and not para.runs:
                    # 빈 문단은 run 이 없어 endParaRPr 가 줄 높이를 정한다 —
                    # 없으면 기본 18pt 로 떨어져 원본(15pt)과 달라진다.
                    p_el = para._p
                    end = p_el.find(qn("a:endParaRPr"))
                    if end is None:
                        end = p_el.makeelement(qn("a:endParaRPr"), {})
                        p_el.append(end)
                    end.set("sz", str(int(base * 100)))
                for r in para.runs:
                    cur = r.font.size.pt if r.font.size else None
                    # 줄 끝 괄호(9pt) 같은 '작은 글씨' run 만 보존한다 — 기준의
                    # 80% 미만일 때다. (템플릿 14pt vs 원본 15pt 처럼 근소하게
                    # 작은 것은 '작은 글씨'가 아니라 그냥 다른 기본값이다.)
                    if base and (cur is None or cur >= base * 0.8):
                        r.font.size = Pt(base)
                    if style.get("font"):
                        r.font.name = style["font"]
                    if style.get("bold") is not None:
                        r.font.bold = style["bold"]
                    if style.get("color"):
                        r.font.color.rgb = RGBColor.from_string(style["color"])
        return True
    return False


# Tx/Rx/App 상자의 줄 앞 간격 — 글자 크기의 20%(PowerPoint 본문 기본값이자 실제
# 덱들이 쓰는 값). 재진은 직전 상자를 통째로 복사해 제 간격이 따라오지만, 초진은
# 물려받을 원본이 없어 세 줄이 붙어 나왔다. 사람에게 물을 값이 아니라 기본으로 둔다.
STATUS_SPACE_PCT = "20000"


def add_note_box(slide, name: str, win: dict, size_pt: float = 12.0,
                 color_rgb: str = "FFFFFF", bold: bool = False) -> bool:
    """빈 노트 텍스트박스를 새로 만든다 (양식에 없는 칸용).

    글꼴은 같은 쪽 칸(s)/p))에 맞춰 둔다 — 양식을 흉내 내는 것이지 새 서식을
    들이는 게 아니다. 채우기·테두리는 두지 않아 슬라이드 배경이 그대로 비친다.
    """
    try:
        box = slide.shapes.add_textbox(
            Emu(int(win["x"] * EMU_PER_CM)), Emu(int(win["y"] * EMU_PER_CM)),
            Emu(int(win["w"] * EMU_PER_CM)), Emu(int(win["h"] * EMU_PER_CM)))
    except Exception:
        return False
    box.name = name
    tf = box.text_frame
    tf.word_wrap = True
    if name == NOTE_STATUS:
        set_para_space_pct(tf, STATUS_SPACE_PCT)
    p = tf.paragraphs[0]
    _apply_para(p, None)          # 글머리 점 없음 — 양식의 노트 칸과 같게
    r = p.add_run()
    r.text = ""
    r.font.size = Pt(size_pt)
    r.font.bold = bold
    r.font.color.rgb = RGBColor.from_string(color_rgb)
    # 빈 상자는 PowerPoint 가 빈 run 을 무시하고 커서 글꼴을 기본 18pt 로
    # 보여준다 — endParaRPr 에도 크기·색을 새겨 타이핑이 설정 크기를 따르게 한다.
    end = p._p.find(qn("a:endParaRPr"))
    if end is None:
        end = p._p.makeelement(qn("a:endParaRPr"), {})
        p._p.append(end)
    end.set("sz", str(int(size_pt * 100)))
    return True


def anchored_window(win: dict, ref_cm: tuple[float, float] | None,
                    slide_cm: tuple[float, float] | None) -> dict:
    """자리표를 실제 슬라이드 크기에 맞춰 옮긴다 — **가까운 모서리에서의 여백**을 지킨다.

    자리표는 양식(`ref_cm`) 좌표다. 덱이 그보다 작으면 오른쪽·아래에 붙는 칸이
    슬라이드 밖으로 밀려난다. 이 칸들은 원래 좌표가 아니라 **모서리에 붙어 있는
    것**이라, 옮겨야 할 것은 좌표가 아니라 여백이다.

    크기는 건드리지 않는다 — 글자 크기는 그대로인데 칸만 줄이면 글이 넘친다.
    슬라이드 크기가 같으면 한 EMU도 바뀌지 않는다.
    """
    if not ref_cm or not slide_cm:
        return win
    rw, rh = ref_cm
    nw, nh = slide_cm
    if not (rw and rh and nw and nh):
        return win
    x, y, w, h = win["x"], win["y"], win["w"], win["h"]
    if x + w / 2 > rw / 2:                 # 오른쪽 절반에 있다 → 오른쪽 모서리 기준
        x = nw - (rw - (x + w)) - w
    if y + h / 2 > rh / 2:                 # 아래쪽 절반에 있다 → 아래 모서리 기준
        y = nh - (rh - (y + h)) - h
    return {**win, "x": round(max(0.0, x), 3), "y": round(max(0.0, y), 3)}


def add_note_boxes_from_layout(slide, layout: dict[str, dict],
                               skip: set[str] = frozenset(),
                               ref_cm: tuple[float, float] | None = None,
                               slide_cm: tuple[float, float] | None = None) -> list[str]:
    """자리표(`DeckTemplate.note_boxes`)대로 빠진 노트 칸을 만든다.

    재진 슬라이드는 십자뷰 양식에서 임포트되는데 거기엔 노트 칸이 아예 없다 —
    그대로 두면 이번 차수에 적은 노트가 갈 곳이 없어 조용히 사라진다.
    화면 오버레이가 쓰는 자리표를 그대로 쓰므로 화면과 결과물이 어긋나지 않는다.
    반환: 새로 만든 칸 이름 목록.
    """
    have = {sh.name for sh in slide.shapes}
    added: list[str] = []
    for name in NOTE_ORDER:
        win = layout.get(name)
        if win is None or name in have or name in skip:
            continue
        win = anchored_window(win, ref_cm, slide_cm)
        f = win.get("font") or {}
        if add_note_box(slide, name, win,
                        size_pt=f.get("size_pt") or 12.0,
                        color_rgb=f.get("color") or "FFFFFF",
                        bold=bool(f.get("bold"))):
            added.append(name)
    return added


def bring_to_front(slide, names) -> list[str]:
    """도형을 spTree 맨 끝으로 옮긴다 — 맨 앞에 그려진다.

    십자뷰를 얹으면(`graft_cross_view`) 검은 마스크가 노트 칸 **위에** 쌓인다.
    MASK_R1_L/R·MASK_R3_L/R 이 덮는 네 모서리가 정확히 노트 칸 자리라, 글자는
    파일에 남아 있어도 화면과 인쇄물에서는 보이지 않는다. 얹은 뒤 다시 올린다.
    """
    spTree = slide.shapes._spTree
    moved: list[str] = []
    for name in names:
        for sh in slide.shapes:
            if sh.name != name:
                continue
            el = sh._element
            spTree.remove(el)
            spTree.append(el)
            moved.append(name)
            break
    return moved


_TAIL_PAREN = re.compile(r"\s*\([^()]*\)\s*$")


def _copy_font(src: dict, dst_font, size_pt: float | None = None) -> None:
    """떠 둔 서식을 새 run 에 입힌다. size_pt 를 주면 크기만 그걸로 바꾼다."""
    want = size_pt if size_pt is not None else src["size_pt"]
    if want:
        dst_font.size = Pt(want)
    if src["bold"] is not None:
        dst_font.bold = src["bold"]
    if src["rgb"]:
        dst_font.color.rgb = RGBColor.from_string(src["rgb"])
    elif src["theme"] is not None:
        dst_font.color.theme_color = src["theme"]


def _base_para(tf):
    """박스 첫 문단의 문단서식(`a:pPr`). 글을 갈아끼운 뒤 되살리려고 떠 둔다.

    `tf.clear()` 는 문단을 통째로 새로 만들어 pPr 이 사라진다. 그러면 문단이
    개체 틀의 목록서식(lvl1pPr)을 물려받아 **없던 글머리 점(•)** 이 Tx./Rx./App.
    앞에 생긴다 — 양식의 문단들은 저마다 `buNone` 을 들고 있어서 점이 없었다.
    들여쓰기·정렬도 같이 들어 있으므로 통째로 떠서 그대로 다시 입힌다.
    """
    for para in tf.paragraphs:
        pPr = para._p.find(qn("a:pPr"))
        if pPr is not None:
            return deepcopy(pPr)
    return None


def _apply_para(para, pPr) -> None:
    """떠 둔 문단서식을 새 문단에 입힌다. 뜬 게 없으면 글머리 점만 끈다."""
    p = para._p
    old = p.find(qn("a:pPr"))
    if old is not None:
        p.remove(old)
    if pPr is not None:
        p.insert(0, deepcopy(pPr))
        return
    new = p.makeelement(qn("a:pPr"), {})
    new.append(new.makeelement(qn("a:buNone"), {}))
    p.insert(0, new)


def _base_font(tf) -> dict:
    """박스의 첫 글자 서식. 글을 갈아끼운 뒤 되살리려고 미리 떠 둔다."""
    for para in tf.paragraphs:
        for r in para.runs:
            f, rgb, theme = r.font, None, None
            # 색을 아예 안 지정한 run 은 rgb 도 theme_color 도 예외를 던진다
            # (_NoneColor). 그 경우 색은 건드리지 않고 문단 서식을 물려받게 둔다.
            try:
                rgb = str(f.color.rgb)
            except Exception:
                try:
                    theme = f.color.theme_color
                except Exception:
                    theme = None
            return {"size_pt": f.size.pt if f.size else None,
                    "bold": f.bold, "rgb": rgb, "theme": theme}
    return {"size_pt": None, "bold": None, "rgb": None, "theme": None}


def set_para_space_pct(tf, pct: str | int) -> None:
    """상자의 **문단 앞 간격**을 목록서식(lstStyle)에 새긴다.

    실제 덱은 이 값을 문단마다 두지 않고 상자의 `lvl1pPr/spcBef/spcPct` 에 둔다 —
    글자 크기에 대한 백분율이라 크기를 바꿔도 비율이 유지된다. 여기 새겨 두면
    `set_note_text` 가 글을 갈아끼워도(문단을 새로 만들어도) 간격이 남는다.
    """
    body = tf._txBody
    lst = body.find(qn("a:lstStyle"))
    if lst is None:
        lst = body.makeelement(qn("a:lstStyle"), {})
        body.insert(1, lst)                 # a:bodyPr 다음 자리
    lvl = lst.find(qn("a:lvl1pPr"))
    if lvl is None:
        lvl = lst.makeelement(qn("a:lvl1pPr"), {})
        lst.append(lvl)
    old = lvl.find(qn("a:spcBef"))
    if old is not None:
        lvl.remove(old)
    spc = lvl.makeelement(qn("a:spcBef"), {})
    spc.append(spc.makeelement(qn("a:spcPct"), {"val": str(pct)}))
    lvl.insert(0, spc)                      # lvl1pPr 안에서 앞자리 (lnSpc 다음)


def set_note_text(slide, box_name: str, text: str, small_pt: float | None = None,
                  space_pt: float | None = None) -> bool:
    """노트 박스의 텍스트를 통째로 갈아끼운다. 원래 글꼴을 되살려 쓴다.

    `small_pt` 를 주면 **줄 끝 괄호**(예: "Rx. Period: 23 month (24.08.12)" 의
    날짜)만 그 크기로 줄여 쓴다 — 양식이 그렇게 돼 있다(본문 15pt, 날짜 9pt).
    괄호만 있는 줄은 본문이 없으니 건드리지 않는다.

    `space_pt` 는 **줄 앞 간격**이다. 수제 덱(.ppt 를 변환한 것)은 상자 안에 이
    간격이 구워져 있어 Tx/Rx/App 이 떨어져 보이는데, 앱이 새로 만드는 상자에는
    그런 게 없다. 원본에 제 간격이 있으면 그쪽이 이긴다 — 상속을 덮지 않는다.
    첫 줄에는 넣지 않는다: 넣으면 글 전체가 상자 안에서 아래로 밀린다.
    """
    for sh in slide.shapes:
        if sh.name != box_name or not sh.has_text_frame:
            continue
        tf = sh.text_frame
        base = _base_font(tf)
        base_p = _base_para(tf)
        own_spc = base_p is not None and base_p.find(qn("a:spcBef")) is not None
        tf.clear()
        for i, ln in enumerate((text or "").split("\n")):
            para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            _apply_para(para, base_p)
            if space_pt and i and not own_spc:
                para.space_before = Pt(space_pt)
            head, tail = ln, ""
            if small_pt:
                m = _TAIL_PAREN.search(ln)
                if m and ln[:m.start()].strip():
                    head, tail = ln[:m.start()], ln[m.start():]
            r = para.add_run()
            r.text = head
            _copy_font(base, r.font)
            if tail:
                r2 = para.add_run()
                r2.text = tail
                _copy_font(base, r2.font, size_pt=small_pt)
        return True
    return False


# ── 환자정보 슬라이드 ─────────────────────────────────────────────────────────
def fill_prefixed_lines(slide, filled: dict[str, str]) -> dict[str, str]:
    """머리말로 문단을 찾아 **그 뒤만** 갈아끼운다.

    양식 첫 장의 "Hospital No. / Case No. / Pt. name : / C/C :" 처럼, 사람이
    적을 자리만 비워 둔 줄을 채우기 위한 것이다. 문단을 통째로 새로 쓰면 양식의
    글꼴·줄간격·정렬이 날아가므로, 첫 run 의 글을 갈아끼우고 나머지 run 만
    걷어낸다 — 서식은 첫 run 이 들고 있다.

    filled: {머리말: 머리말 뒤에 올 글}. 머리말은 양식에 적힌 글자 그대로.
    반환: 실제로 채운 {머리말: 최종 문단 글}.
    """
    todo = dict(filled)
    done: dict[str, str] = {}
    for sh in slide.shapes:
        if not sh.has_text_frame or not todo:
            continue
        for para in sh.text_frame.paragraphs:
            text = para.text.strip()
            if not text:
                continue
            key = next((k for k in todo if text.startswith(k)), None)
            if key is None:
                continue
            runs = para.runs
            if not runs:            # 서식을 물려받을 run 이 없으면 건드리지 않는다
                continue
            runs[0].text = key + todo[key]
            for extra in runs[1:]:
                extra._r.getparent().remove(extra._r)
            done[key] = key + todo.pop(key)
            if not todo:
                break
    return done


def get_note_text(slide, box_name: str) -> str | None:
    for sh in slide.shapes:
        if sh.name == box_name and sh.has_text_frame:
            return sh.text_frame.text
    return None
