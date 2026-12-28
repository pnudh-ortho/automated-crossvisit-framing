"""PPT Template Hub 의 기본 장들.

장 하나 = 칸 목록. 화면은 이 목록을 그대로 그리고, 서버는 이 목록으로 PPT 를 만든다
(`deck_build`) — 그래서 Hub 에서 본 것과 나오는 PPT 가 갈릴 수 없다.

좌표는 슬라이드 높이를 180 으로 본 단위(u)로 적고 끝에서 cm 로 바꾼다. 16:9 는 폭 320,
4:3 은 240 이다. 폭에 따라 달라지는 자리만 W 로 적으면 두 비율이 함께 나온다.
"""

from __future__ import annotations

from functools import lru_cache

SLIDE_CM = {"16:9": (33.867, 19.05), "4:3": (25.4, 19.05)}
U = 19.05 / 180                 # 1u = 몇 cm
PT = U / 2.54 * 72              # 1u = 몇 pt
H = 180

# 배경을 고르면 이 다섯 색이 함께 바뀐다. 칸은 색을 이름으로 적는다.
THEMES = {
    "white": {"name": "흰색", "bg": "FFFFFF", "ink": "1B1F24", "line": "C9CCD1", "panel": "EEF1F5", "accent": "2C5FA3", "dark": False},
    "gray":  {"name": "회색", "bg": "ECEEF1", "ink": "1B1F24", "line": "BFC4CA", "panel": "DDE1E6", "accent": "2C5FA3", "dark": False},
    "ivory": {"name": "아이보리", "bg": "F7F3EA", "ink": "2B2721", "line": "D3CBBB", "panel": "ECE5D6", "accent": "8A5A2B", "dark": False},
    "navy":  {"name": "네이비", "bg": "13233B", "ink": "F1F5FA", "line": "4A5D79", "panel": "1F3453", "accent": "9CC2F0", "dark": True},
    "green": {"name": "녹색", "bg": "12302B", "ink": "EEF6F3", "line": "47685F", "panel": "1D443D", "accent": "9FD8C4", "dark": True},
    "black": {"name": "검정", "bg": "000000", "ink": "FFFFFF", "line": "5B5F66", "panel": "24282E", "accent": "FFE45C", "dark": True},
}

SECTIONS = [
    {"key": "info", "name": "환자 정보", "use": "first"},
    {"key": "face", "name": "얼굴 사진", "use": "first"},
    {"key": "io", "name": "구내 사진", "use": "first"},
    {"key": "visit", "name": "내원 기록", "use": "visit", "required": True},
    {"key": "xray", "name": "방사선 사진", "use": "first"},
]

IO5 = ["io.right", "io.front", "io.left", "io.upper", "io.lower"]
TOP, OCC = IO5[:3], IO5[3:]
IO_NAME = {"io.right": "우측", "io.front": "정면", "io.left": "좌측", "io.upper": "상악", "io.lower": "하악"}
FACE = {"f": "face.1", "s": "face.2", "q": "face.3", "p": "face.4", "q2": "face.5", "p2": "face.6"}
SNA = [("SNA", "82"), ("SNB", "80"), ("ANB", "2"), ("FMA", "25"), ("IMPA", "90")]


# ── 칸 ────────────────────────────────────────────────────────────────────────
def P(tag, x, y, w, h=None, **k):
    return {"t": "photo", "tag": tag, "x": x, "y": y, "w": w, "h": w * .75 if h is None else h, **k}


def F(kind, x, y, w, h=None):
    return P(FACE[kind], x, y, w, w * 4 / 3 if h is None else h)


def X(name, x, y, w, h):
    """방사선 사진. 잘리면 안 되므로 '전체 보기'가 기본이다."""
    return P(f"x.{name}", x, y, w, h, fit="whole")


def T(text, x, base, size=8, bold=False, w=None, color="ink", align="l"):
    """글. base 는 글자의 밑선 — 그래야 옆 칸의 글과 줄이 맞는다."""
    lines = text.count("\n") + 1
    return {"t": "text", "text": text, "x": x, "y": base - size * 1.05, "w": w or 90,
            "h": size * 1.35 * lines, "pt": size * PT, "b": bold, "color": color, "align": align}


def R(x, y, w, h, fill="panel", **k):
    return {"t": "rect", "x": x, "y": y, "w": w, "h": h, "fill": fill, **k}


def MEMO(x, y, w, h):
    """자유 기입 상자 — PowerPoint 에서 바로 적을 수 있는 빈 글상자."""
    return {"t": "text", "text": "", "memo": True, "x": x, "y": y, "w": w, "h": h, "pt": 6.5 * PT,
            "b": False, "color": "ink", "align": "l", "fill": "panel", "pad": 3}


def LN(x, y, w, color="line", h=0):
    return {"t": "line", "x": x, "y": y, "w": w, "h": h, "color": color, "lw": .75}


def TABLE(x, y, w, rows, rh=18, first=.34):
    n = len(rows[0])
    return {"t": "table", "x": x, "y": y, "w": w, "h": rh * len(rows), "rows": rows, "pt": 7 * PT,
            "cols": [first] + [(1 - first) / (n - 1)] * (n - 1), "color": "ink", "head": "panel"}


def FORM(x, y, items, w, step=22, label=54):
    """'이름 ______' 줄들."""
    out = []
    for i, (name, value) in enumerate(items):
        yy = y + i * step
        out += [T(name, x, yy, 8, w=label), LN(x + label, yy + 3, w - label)]
        if value:
            out.append(T(value, x + label + 3, yy, 8, w=w - label - 3))
    return out


def ROW(tags, x, y, w, g=3, h=None):
    return [P(t, x + i * (w + g), y, w, h) for i, t in enumerate(tags)]


def CROSS(x, y, w):
    at = {"io.upper": (1, 0), "io.right": (0, 1), "io.front": (1, 1), "io.left": (2, 1), "io.lower": (1, 2)}
    return [P(t, x + i * w + .5, y + j * w * .75 + .5, w - 1, w * .75 - 1) for t, (i, j) in at.items()]


def THREE2(x, y, w, g=3):
    return ROW(TOP, x, y, w, g) + ROW(OCC, x + (w + g) / 2, y + w * .75 + g, w, g)


DATE, NO = "{date}", "#{visit}"
WHO = [("이름", "{name}"), ("차트번호", "{ortho_id}")]


# ── 장 ────────────────────────────────────────────────────────────────────────
def _info(W, M):
    in_w = W - M * 2
    fi = min(93, W * .35)
    f3 = min((in_w - 12) / 3, 81)
    col = (in_w - 12) / 2
    return {
        "i1": [T("Case Presentation", M, 36, 15, True, 200),
               *FORM(M, 70, [("Hospital No.", "{hospital_id}"), ("Case No.", "{ortho_id}"),
                             ("Name", "{name}"), ("C/C", "{cc}")], in_w, 25)],
        "i5": [T("증례 발표", M, 86, 22, True, 200), LN(M, 98, 60, "accent"),
               T("{name} · {ortho_id}", M, 116, 9, w=200), T(DATE, M, 130, 9)],
        "i2": [T("환자 정보", M, 32, 12, True), TABLE(M, 44, in_w, [
            ["항목", "내용"], ["이름", "{name}"], ["차트번호", "{ortho_id}"], ["초진일", DATE],
            ["담당의", ""], ["주소", "{cc}"]], 20)],
        "i3": [F("f", M, (H - fi * 4 / 3) / 2, fi),
               *FORM(M + fi + 16, 52, [*WHO, ("나이 · 성별", "{age} {sex}"), ("주소", "{cc}")],
                     in_w - fi - 16, 26)],
        "i4": [R(0, 0, W * .34, H), T("초진", 14, 34, 14, True, 60), T(DATE, 14, 50, 8, w=70),
               *FORM(W * .34 + 16, 50, [*WHO, ("진단", ""), ("계획", "")], W * .66 - 32, 26)],
        "i6": [T("Problem List", M, 30, 11, True, W / 2 - M), LN(W / 2, 22, 0, h=136),
               T("Treatment Plan", W / 2 + 12, 30, 11, True, W / 2 - M),
               *[e for i in range(5) for x in (M, W / 2 + 12) for e in (
                   T(f"{i + 1}.", x, 50 + i * 22, 8, w=10), LN(x + 12, 53 + i * 22, W / 2 - M - 22))]],
        "i7": [*[F(k, M + i * (in_w - f3) / 2, 126 - f3 * 4 / 3, f3) for i, k in enumerate("fqp")],
               *FORM(M, 144, WHO, col, 20, 42), *FORM(M + col + 12, 144, [("주소", "{cc}"), ("진단", "")], col, 20, 34)],
        "i9": [R(0, 0, W, 40), T("{name}   ·   {ortho_id}", M, 25, 9, True, W * .6),
               *[e for i, k in enumerate(["주소", "진단", "치료 계획", "예상 기간"]) for e in (
                   MEMO(M + (i % 2) * (in_w + 8) / 2, 52 + (i > 1) * 60, (in_w - 8) / 2, 52),
                   T(k, M + 8 + (i % 2) * (in_w + 8) / 2, 64 + (i > 1) * 60, 7.5, True))]],
        "i8": [T("분석", M, 30, 11, True), TABLE(M, 40, in_w, [
            ["", "정상", "초진", "차이"], *[[a, b, "", ""] for a, b in SNA]], 20, .25)],
    }, [("i1", "기본"), ("i5", "표지"), ("i2", "표"), ("i3", "사진 + 정보"), ("i4", "사이드"),
        ("i6", "진단 · 계획"), ("i7", "3컷 + 정보"), ("i9", "카드"), ("i8", "계측표")]


def _face(W, M):
    in_w = W - M * 2
    a = (in_w - 10) / 3
    b = (in_w - 12) / 4
    big = 84 if W < 300 else 112
    s = (in_w - big - 16) / 3
    y3 = (H - big * 4 / 3) / 2
    ten = min(152, (W - 16) / 1.5 - 4)              # 4+1컷: 큰 칸의 높이
    sm = (ten - 4) / 2
    x10, y10 = (W - ten * 1.5 - 6) / 2, (H - ten) / 2
    nine = 114 if W >= 300 else 90                  # 얼굴 + 정면: 얼굴 칸의 폭
    x9, w9, y9 = M + nine + 6, in_w - nine - 6, (H - nine * 4 / 3) / 2
    pair = [("f", 0), ("p", 1)]
    return {
        "f1": [F(k, M + i * (a + 5), (H - a * 4 / 3) / 2, a) for i, k in enumerate("fqp")],
        "f2": [F(k, W / 2 - 116 + i * 118, 14, 114) for i, k in enumerate("fs")],
        "f6": [F("f", W / 2 - 62, 7, 124, 166)],
        "f5": [e for i, (k, n) in enumerate([("f", "정면"), ("s", "미소"), ("q", "45도"), ("p", "측면")]) for e in (
            F(k, M + i * (b + 4), 40, b), T(n, M + i * (b + 4), 53 + b * 4 / 3, 7.5, w=b))],
        "f4": [F(k, W / 2 - 93 + (i % 3) * 63, 8 + (i > 2) * 83, 60.75)
               for i, k in enumerate(["f", "q", "p", "s", "q2", "p2"])],
        "f7": [P(f"face.{i + 1}", W / 2 - 64 + (i % 3) * 43.25, 6 + (i // 3) * 57, 41.25, 55) for i in range(9)],
        "f3": [F("f", M, y3, big), T("초진", M + big + 8, y3 + 26, 12, True, 60),
               *[e for i, (k, n) in enumerate([("s", "미소"), ("q", "45도"), ("p", "측면")]) for e in (
                   F(k, M + big + 8 + i * (s + 4), y3 + 46, s),
                   T(n, M + big + 8 + i * (s + 4), y3 + 57 + s * 4 / 3, 7, w=s))]],
        "f10": [*[F(k, x10 + (i % 2) * (sm * .75 + 4), y10 + (i // 2) * (sm + 4), sm * .75) for i, k in enumerate(["s", "q", "p", "p2"])],
                F("f", x10 + sm * 1.5 + 9, y10, ten * .75)],
        "f8": [*[F(k, W / 2 - 116 + i * 118, 14, 114) for k, i in pair],
               *[LN(W / 2 - 118, 14 + 152 * y, 236, "accent") for y in (.42, .6, .8)],
               LN(W / 2 - 59, 10, 0, "accent", h=160)],
        "f9": [F("f", M, y9, nine), P("io.front", x9, y9, w9),
               MEMO(x9, y9 + w9 * .75 + 6, w9, nine * 4 / 3 - w9 * .75 - 6)],
    }, [("f1", "3컷"), ("f2", "2컷"), ("f6", "1컷"), ("f5", "4컷"), ("f4", "6컷"), ("f7", "9컷"),
        ("f3", "1+3컷"), ("f10", "4+1컷"), ("f8", "2컷 + 기준선"), ("f9", "얼굴 + 정면")]


def _corners(W):
    w = 70 if W < 300 else 92
    c = min(w * 1.36, W - w * 2 - 11)
    return [P("io.right", 4, 4, w), P("io.left", W - w - 4, 4, w), P("io.upper", 4, H - 4 - w * .75, w),
            P("io.lower", W - w - 4, H - 4 - w * .75, w), P("io.front", (W - c) / 2, (H - c * .75) / 2, c)]


def _big_front(W, y=12):
    if W < 300:                                     # 좁으면 정면 아래에 네 장
        s = (W - 29) / 4
        f = (H - 15 - y - s * .75) * 4 / 3
        return [P("io.front", (W - f) / 2, y, f), *ROW(["io.right", "io.left", *OCC], 10, H - 12 - s * .75, s)]
    s = (W - 31) / 4                                # 정면의 높이 = 두 줄의 높이
    f = s * 2 + 4
    y += (H - 12 - y - f * .75) / 2
    return [P("io.front", 10, y, f), *ROW(["io.right", "io.left"], 14 + f, y, s), *ROW(OCC, 14 + f, y + s * .75 + 3, s)]


def _intraoral(W, M):
    w3 = min((W - 22) / 3, 112)
    x3, y3 = (W - w3 * 3 - 6) / 2, (H - w3 * 1.5 - 3) / 2
    c = min(W * .33, 79)
    n = 72 if W < 300 else 90
    f = 76 if W < 300 else 96
    big = min(W - 14, 226)
    m = W * .55
    five = [e for i, t in enumerate(IO5) for x, y in [((W - n * 3 - 8) / 2 + (i % 3) * (n + 4), 8 + (i > 2) * (n * .75 + 17))]
            for e in (P(t, x, y, n), T(IO_NAME[t], x, y + n * .75 + 10, 7, w=n))]
    each = ["io.front", "io.right", "io.left", "io.upper", "io.lower"]
    return {
        "o1": [[P(t, (W - big) / 2, (H - big * .75) / 2, big)] for t in each],
        "o10": CROSS((W - c * 3) / 2, (H - c * 2.25) / 2, c),
        "o11": ROW(TOP, x3, y3, w3) + ROW(OCC, x3, y3 + w3 * .75 + 3, w3),
        "o12": ROW(IO5, 7, (H - (W - 22) / 5 * .75) / 2, (W - 22) / 5, 2),
        "o2": ROW(TOP, 8, (H - (W - 22) / 4) / 2, (W - 22) / 3),
        "o3": ROW(OCC, 8, (H - (W - 20) * .375) / 2, (W - 20) / 2, 4),
        "o4": THREE2((W - f * 3 - 6) / 2, 14, f),
        "o5": _big_front(W),
        "o13": _corners(W),
        "o7": five,
        "o6": [[P(t, M, 16, m), MEMO(M + m + 10, 16, W - m - M * 2 - 10, m * .75),
                T(IO_NAME[t], M, 40 + m * .75, 8, True)] for t in each],
        "o8": [P("io.upper", 10, 10, 104), P("io.lower", 10, 92, 104), TABLE(126, 14, W - 138, [
            ["", "상악", "하악"], ["배열", "", ""], ["공간", "", ""], ["대칭", "", ""], ["Spee", "", ""]], 22, .3)],
        "o9": [*ROW(["io.right", "io.left"], 8, (H - (W - 20) * .375) / 2 - 8, (W - 20) / 2, 4),
               *[T("Molar: Class", x, H / 2 + (W - 20) * .1875 + 6, 7.5, w=W / 2 - 14) for x in (8, W / 2 + 2)]],
    }, [("o1", "1컷"), ("o10", "십자"), ("o11", "2×3"), ("o12", "1×5"), ("o2", "3컷"), ("o3", "2컷"), ("o4", "3+2컷"),
        ("o5", "정면 확대"), ("o13", "중앙 확대"), ("o7", "5컷 + 이름"), ("o6", "1컷 + 메모"), ("o8", "교합면 분석"),
        ("o9", "좌우 + 메모")]


def _visit(W, M):
    w = (W - 26) / 3
    h = w * .75
    c = min(W * .33, 79)
    cs = 52 if W < 300 else 68
    r5 = (W - 22) / 5
    side = W * .25
    sw = (W - side - 20) / 3
    fw = min(W * .32, (H - 36) * .75) if W < 300 else 108
    fs = (W - fw - 28) / 3
    bar = min(w, 94)
    cmpw = (W - 52) / 5
    top = [T(f"{DATE}  {NO}", 10, 15, 8, True, 130)]
    grid = ROW(TOP, 10, 22, w) + ROW(OCC, 10, 25 + h, w)
    x3 = 10 + 2 * (w + 3)
    return {
        "v1": [*ROW(TOP, 10, 20, w), *ROW(OCC, 10, 23 + h, w), T(NO, x3 + 8, 42 + h, 12, True, w - 8),
               T(DATE, x3 + 8, 55 + h, 8, w=w - 8)],
        "v2": [T(DATE, 10, 34, 13, True, 160), T("{visit}차", 10, 49, 8.5), *ROW(IO5, 7, 66, r5, 2),
               MEMO(8, 132, W - 16, 36)],
        "v3": [*CROSS((W - c * 3) / 2, (H - c * 2.25) / 2, c), T(f"{DATE}\n{NO}", 6, 14, 7.5, w=(W - c) / 2 - 12),
               T("{months_tx} month", W / 2 + c / 2 + 6, 14, 7.5, w=(W - c) / 2 - 14, color="accent", align="r")],
        "v7": [T(DATE, 9, 15, 8, True), T(NO, W - 39, 15, 8, True, 30, align="r"), *THREE2(9, 24, (W - 24) / 3)],
        "v4": [*top, *_big_front(W, 24)],
        "v13": [*_corners(W), T(DATE, W / 2 - 40, H - 14, 8, True, 80, align="c"),
                T(NO, W / 2 - 40, H - 4, 8, w=80, align="c")],
        "v6": [*CROSS(6, (H - cs * 2.25) / 2, cs), MEMO(cs * 3 + 14, 38, W - cs * 3 - 22, H - 56),
               T(f"{DATE}\n{NO}" if W < 300 else f"{DATE}  {NO}", cs * 3 + 14, 16 if W < 300 else 26, 9, True,
                 W - cs * 3 - 22)],
        "v11": [R(0, 0, side, H), T(NO, 10, 30, 16, True, side - 14), T(DATE, 10, 46, 7.5, w=side - 14),
                T("Wire", 10, 78, 7.5, True, side - 14), LN(10, 92, side - 20), T("Next", 10, 112, 7.5, True, side - 14),
                LN(10, 126, side - 20), *ROW(TOP, side + 6, 22, sw), *ROW(OCC, side + 6, 26 + sw * .75, sw)],
        "v12": [R(0, 0, W, 24, "accent"), T("{name} · {ortho_id}", 10, 16, 8, True, W * .6, "bg"),
                T(f"{DATE}  {NO}", W - 90, 16, 8, w=80, color="bg", align="r"), *ROW(TOP, 10, 32, bar),
                *ROW(OCC, 10, 35 + bar * .75, bar),
                *[LN(18 + 2 * (bar + 3), 54 + bar * .75 + i * 16, W - 36 - 2 * (bar + 3)) for i in range(3)]],
        "v14": [T(f"{DATE}  {NO}", 7, 15, 8, True, 130), *ROW(IO5, 7, 24, r5, 2), TABLE(7, 34 + r5 * .75, W - 14, [
            ["", "Wire", "Elastic", "기타"], ["상악", "", "", ""], ["하악", "", "", ""]], 22, .16)],
        "v15": [T(f"{DATE}  {NO}", 8, 15, 8, True, 130), P("io.upper", 8, 24, 97), P("io.lower", 8, 100, 97),
                *[P(t, 109, 24 + i * 50, 64, 48) for i, t in enumerate(TOP)], MEMO(179, 24, W - 187, 148)],
        "v5": [*top, *grid, X("파노라마", x3, 25 + h, w, h)],
        "v10": [*top, F("f", 10, 24, fw), *ROW(TOP, 16 + fw, 24, fs, 2),
                *ROW(OCC, 16 + fw, 27 + fs * .75, fs, 2), MEMO(16 + fw, 34 + fs * 1.5, W - fw - 26, H - 46 - fs * 1.5)],
        "v16": [*top, *grid, F("f", x3, 25 + h, w / 2 - 1), F("s", x3 + w / 2 + 1, 25 + h, w / 2 - 1)],
        "v8": [e for i, (n, tags, d) in enumerate([("초진", [f"first.{t}" for t in IO5], "{first_date}"), ("오늘", IO5, DATE)])
               for e in (T(n, 6, 54 + i * 78, 7.5, True, 28), *ROW(tags, 32, 24 + i * 78, cmpw, 2),
                         T(d, 32, 34 + cmpw * .75 + i * 78, 7))],
        "v9": [T("초진", 10, 20, 9, True), T(f"{NO}", 16 + (W - 26) / 2, 20, 9, True),
               *ROW(["first.io.front", "io.front"], 10, 30, (W - 26) / 2, 6),
               T("{first_date}", 10, 42 + (W - 26) * .375, 7.5), T(DATE, 16 + (W - 26) / 2, 42 + (W - 26) * .375, 7.5)],
    }, [("v1", "2×3"), ("v2", "1×5"), ("v3", "십자"), ("v7", "3+2"), ("v4", "정면 확대"), ("v13", "중앙 확대"),
        ("v6", "십자 + 메모"), ("v11", "사이드"), ("v12", "상단 바"), ("v14", "와이어 표"), ("v15", "교합면 확대"),
        ("v5", "2×3 + 파노라마"), ("v10", "얼굴 + 구내"), ("v16", "2×3 + 얼굴"), ("v8", "초진 비교"), ("v9", "정면 비교")]


def _xray(W, M):
    in_w = W - 20
    c3 = (W - 22) / 3
    p4 = (W - 13) / 4
    ph = in_w * .5
    return {
        "x1": [X("파노라마", 10, (H - ph) / 2 - 2, in_w, ph)],
        "x4": [X("세팔로", (W - 140) / 2, 8, 140, 164)],
        "x2": [X("파노라마", 8, 30, in_w * .62, 120), X("세팔로", 12 + in_w * .62, 30, in_w * .38, 120)],
        "x3": [X("파노라마", 10, 12, in_w, 104), MEMO(10, 120, in_w, 42)],
        "x5": [X("세팔로", 10, 12, W * .44, 154), TABLE(20 + W * .44, 14, W * .56 - 32, [
            ["", "정상", "초진"], *[[a, b, ""] for a, b in SNA], ["U1-SN", "104", ""]], 21, .36)],
        "x7": [X(f"치근단 {i + 1}", 8 + (i % 4) * p4, 14 + (i > 3) * 76, p4 - 3, 72) for i in range(8)],
        "x8": [e for i, n in enumerate(["Axial", "Coronal", "Sagittal"]) for e in (
            X(n, 8 + i * (c3 + 3), 34, c3, min(c3, 116)), T(n, 8 + i * (c3 + 3), 46 + min(c3, 116), 7.5, w=c3))],
        "x6": [e for i, (n, t) in enumerate([("초진", "first.x.파노라마"), ("오늘", "x.파노라마")]) for e in (
            T(n, 10, 20 + i * 78, 8, True, 28), P(t, 40, 8 + i * 78, W - 50, 75, fit="whole"))],
        "x10": [e for i, (n, t, d) in enumerate([("초진", "first.x.세팔로", "{first_date}"), ("오늘", "x.세팔로", DATE)]) for e in (
            P(t, 10 + i * (W / 2 - 6), 26, W / 2 - 14, 128, fit="whole"), T(n, 10 + i * (W / 2 - 6), 18, 8, True),
            T(d, 10 + i * (W / 2 - 6), 166, 7.5))],
        "x9": [X("파노라마", 10, 8, in_w, 96), *ROW(TOP, (W - min(80, in_w / 3 - 2) * 3 - 6) / 2, 108, min(80, in_w / 3 - 2))],
    }, [("x1", "파노라마"), ("x4", "세팔로"), ("x2", "파노라마 + 세팔로"), ("x3", "파노라마 + 메모"), ("x5", "세팔로 + 계측"),
        ("x7", "치근단"), ("x8", "CBCT"), ("x6", "파노라마 비교"), ("x10", "세팔로 비교"), ("x9", "파노라마 + 구내")]


_MAKE = {"info": _info, "face": _face, "io": _intraoral, "visit": _visit, "xray": _xray}


def _cm(el: dict) -> dict:
    out = dict(el)
    for k in ("x", "y", "w", "h"):
        out[k] = round(el[k] * U, 3)
    if "pad" in el:
        out["pad"] = round(el["pad"] * U, 3)
    if "pt" in el:
        out["pt"] = round(el["pt"])
    return out


@lru_cache(maxsize=2)
def layouts(ratio: str) -> dict:
    """{'sections': [{key, name, use, required, layouts: [{id, name, by, slides: [{els}]}]}]}"""
    W = 320 if ratio == "16:9" else 240
    M = 22 if ratio == "16:9" else 16
    out = []
    for sec in SECTIONS:
        made, names = _MAKE[sec["key"]](W, M)
        out.append({**sec, "layouts": [
            {"id": k, "name": n, "by": "CRoCs",
             "slides": [{"els": [_cm(e) for e in els]} for els in (made[k] if isinstance(made[k][0], list) else [made[k]])]}
            for k, n in names]})
    return {"ratio": ratio, "slide_cm": SLIDE_CM[ratio], "sections": out}
