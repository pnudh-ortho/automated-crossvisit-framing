"""
명명 규칙 (Stage 2)

- 환자 폴더명 / PPT 파일명 / 사진 파일명을 config 템플릿으로 생성.
- 재진 차수 알파벳 자동 증가 (A..Z, 이후 ZA, ZB, ... 확장).
- 기존 PPT 파일명을 config 패턴으로 파싱해 식별자 획득 + 자릿수 검증.

패턴/자릿수는 하드코딩하지 않고 config에서 주입한다. 순수 표준 라이브러리.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


class NamingError(ValueError):
    """식별자 검증/파싱 실패."""


def nfc(s: str) -> str:
    """한글을 **조합형(NFC)** 으로 맞춘다.

    macOS 는 파일·폴더 이름의 한글을 자모로 분해해(NFD) 저장한다. 눈에는 같은
    "홍길동" 이지만 문자열로는 다르고(19자 vs 25자), 이름 규칙의 `[가-힣]` 은
    조합된 글자만 받으므로 맥에서는 한글 폴더가 통째로 인식에서 빠졌다.
    파일시스템에서 읽은 이름은 비교·파싱 전에 여기를 거친다.
    """
    return unicodedata.normalize("NFC", s or "")


# 이름 허용 문자. 한글·영문 혼용을 허용하되 세 가지를 의도적으로 막는다.
#   '_'  폴더명이 '{name}_{hospital_id}_{ortho_id}'라서 이름에 들어가면 파싱이 흔들린다
#   숫자  뒤따르는 번호와 헷갈린다
#   맨 앞/뒤의 공백·마침표  Windows가 폴더명으로 허용하지 않는다
# 결과적으로 \ / : * ? " < > | 같은 금지문자도 화이트리스트에서 자동으로 배제된다.
NAME_DEFAULT = r"[가-힣A-Za-z](?:[가-힣A-Za-z .'\-]{0,38}[가-힣A-Za-z])?"


def _bare(rx: str) -> str:
    """config의 ^...$ 앵커를 벗겨 캡처그룹 안에 넣을 수 있게 한다."""
    return rx.removeprefix("^").removesuffix("$")


@dataclass(frozen=True)
class Identifiers:
    name: str
    hospital_id: str
    ortho_id: str


# ── 식별자 검증 ───────────────────────────────────────────────────────────────
def validate_identifiers(
    name: str,
    hospital_id: str,
    ortho_id: str,
    *,
    hospital_digits: int = 9,
    ortho_digits: int = 5,
    name_regex: str | None = None,
    ortho_rx: str | None = None,
    hospital_rx: str | None = None,
    ortho_label: str = "교정과 환자번호",
    require_name: bool = True,
    require_hospital: bool = True,
) -> Identifiers:
    """식별자 검증. 교정번호만 절대 필수다 — 파일명·차수·PPT 매칭의 키라서.

    이름·병원번호는 요구(require_*)가 꺼져 있으면 비워 둘 수 있고, 값이
    있을 때는 요구 여부와 무관하게 형식을 검사한다.
    """
    name = nfc(name).strip()
    hospital_id = (hospital_id or "").strip()
    ortho_id = (ortho_id or "").strip()
    if (name or require_name) and not re.fullmatch(
            _bare(name_regex or NAME_DEFAULT), name):
        raise NamingError(
            f"이름 형식 오류: '{name}' — 한글/영문 1~40자, "
            "공백·마침표·하이픈만 함께 쓸 수 있습니다 (숫자·밑줄 불가)")
    # 번호는 "숫자 N자리 + 선택적 대문자 한 글자" — 20000A 같은 관행을 허용한다.
    if (hospital_id or require_hospital) and not re.fullmatch(
            hospital_rx or rf"\d{{{hospital_digits}}}[A-Z]?", hospital_id):
        raise NamingError(f"병원 환자번호는 {hospital_digits}자리 숫자"
                          f"(끝에 영문 대문자 하나 허용)여야 합니다: '{hospital_id}'")
    if ortho_rx:
        if not re.fullmatch(ortho_rx, ortho_id):
            raise NamingError(f"{ortho_label} 형식이 아닙니다: '{ortho_id}'")
    elif not re.fullmatch(rf"\d{{{ortho_digits}}}[A-Z]?", ortho_id):
        raise NamingError(f"교정과 환자번호는 {ortho_digits}자리 숫자"
                          f"(끝에 영문 대문자 하나 허용)여야 합니다: '{ortho_id}'")
    return Identifiers(name, hospital_id, ortho_id)


# ── 템플릿 포맷/파싱 ──────────────────────────────────────────────────────────
RECOG_ONLY = re.compile(r"\{(seq|any|all|[dc]\d+-\d+)\}")

# 토큰을 뺀 자리의 구분자 정리에 쓰는 문자들 — 팔레트의 구분자 블록과 같다.
_SEP_CHARS = "-_. "


def is_recognition_only(pattern: str) -> bool:
    """인식 전용 토큰이 든 형식인가 — 이 토큰들로는 글자를 만들어낼 수 없다."""
    return bool(RECOG_ONLY.search(pattern))


def strip_recognition(pattern: str, extra: frozenset[str] | set[str] = frozenset()) -> str:
    """인식 전용 토큰(+ extra 필드)을 뺀 **생성용** 형식.

    미리 확정할 수 없는 요소(순번·*·자릿수 범위)는 폴더를 만들 때 없는 셈 친다.
    빠진 자리 양옆에 같은 구분자가 겹치면 하나로 접고, 맨 앞/뒤에 남은 구분자는
    잘라낸다:  '{seq}_{name}_{ortho_id}' → '{name}_{ortho_id}'.
    """
    parts = re.split(r"(\{[^}]+\})", pattern)
    out: list[str] = []
    dropped = False
    for part in parts:
        if not part:
            continue
        m = re.fullmatch(r"\{([^}]+)\}", part)
        field = m.group(1) if m else None
        if field is not None and (RECOG_ONLY.fullmatch(part) or field in extra):
            dropped = True
            continue
        if dropped and field is None and out:
            prev = out[-1]
            while part and part[0] in _SEP_CHARS and prev.endswith(part[0]):
                part = part[1:]
        dropped = False
        if part:
            out.append(part)
    return "".join(out).strip(_SEP_CHARS)


def format_pattern(pattern: str, **fields) -> str:
    """'{a}_{b}' → 값 대입. 알 수 없는 필드가 있으면 그대로 KeyError로 노출."""
    return pattern.format(**fields)


# 필드별 정규식 (파싱 시 사용). config 자릿수에 맞춰 build.
def default_field_regex(hospital_digits: int = 9, ortho_digits: int = 5,
                        name_regex: str | None = None, ortho_rx: str | None = None,
                        hospital_rx: str | None = None) -> dict[str, str]:
    return {
        "name": _bare(name_regex) if name_regex else NAME_DEFAULT,
        "hospital_id": hospital_rx or rf"\d{{{hospital_digits}}}[A-Z]?",
        "ortho_id": ortho_rx or rf"\d{{{ortho_digits}}}[A-Z]?",
        "visit": r"[A-Z]+",
        "index": r"\d+",
        "n": r"\d+",
    }


def compile_pattern(pattern: str, field_regex: dict[str, str]) -> re.Pattern:
    """
    '{name}_{hospital_id}_{ortho_id}.pptx' → 명명 캡처그룹 정규식.
    리터럴 부분은 이스케이프, {field}는 (?P<field>...)로 치환.
    """
    out = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "{":
            j = pattern.index("}", i)
            field = pattern[i + 1 : j]
            if field not in field_regex:
                # 인식 전용 토큰 — 폴더를 '읽을' 때만 쓴다 (이름 생성엔 못 쓴다).
                #   {seq}    순번(숫자 1~3자리)   {any}   이후 아무거나
                #   {d1-3}   숫자 1~3자리         {c2-5}  아무 글자 2~5자리
                mr = re.fullmatch(r"seq|any|all|([dc])(\d+)-(\d+)", field)
                if mr:
                    if field == "seq":
                        out.append(r"\d{1,3}")
                    elif field == "any":
                        # 중간의 *는 구분자(- _ . 공백 괄호)를 먹지 않는다 — 먹으면
                        # 구분이 무의미해진다. 맨 끝의 *만 "이후 전부 무시"다.
                        out.append(r".*" if j == len(pattern) - 1
                                   else r"[^-_.() ]*")
                    elif field == "all":
                        # {all} 은 위치와 무관하게 구분자까지 통째로 받는다 —
                        # 자유 기입 구간(메모 등)이 구분자를 품고 있을 때 쓴다.
                        out.append(r".*")
                    else:
                        base = r"\d" if mr.group(1) == "d" else r"."
                        out.append(f"{base}{{{mr.group(2)},{mr.group(3)}}}")
                    i = j + 1
                    continue
                raise NamingError(f"패턴에 알 수 없는 필드: {{{field}}}")
            out.append(f"(?P<{field}>{field_regex[field]})")
            i = j + 1
        else:
            out.append(re.escape(ch))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def parse_pattern(
    text: str,
    pattern: str,
    *,
    hospital_digits: int = 9,
    ortho_digits: int = 5,
    name_regex: str | None = None,
    ortho_rx: str | None = None,
    hospital_rx: str | None = None,
    ortho_label: str = "교정과 환자번호",
    label: str = "이름",
) -> Identifiers:
    """폴더명/PPT 파일명 → 식별자. 자릿수 불일치 시 즉시 오류."""
    field_regex = default_field_regex(hospital_digits, ortho_digits, name_regex, ortho_rx, hospital_rx)
    rx = compile_pattern(pattern, field_regex)
    m = rx.match(nfc(text))          # 맥에서 온 이름은 분해형일 수 있다
    if not m:
        raise NamingError(
            f"{label}이 패턴과 불일치: '{text}'  (기대 형식: {pattern})"
        )
    g = m.groupdict()
    return validate_identifiers(
        g.get("name"), g.get("hospital_id"), g.get("ortho_id"),
        hospital_digits=hospital_digits, ortho_digits=ortho_digits,
        name_regex=name_regex, ortho_rx=ortho_rx, hospital_rx=hospital_rx, ortho_label=ortho_label,
        # 패턴에 없는 필드는 빈 값으로 통과한다 — 교정번호만 절대 필수
        require_name="{name}" in pattern,
        require_hospital="{hospital_id}" in pattern,
    )


def parse_ppt_filename(
    filename: str,
    pattern: str,
    *,
    hospital_digits: int = 9,
    ortho_digits: int = 5,
    name_regex: str | None = None,
    ortho_rx: str | None = None,
    hospital_rx: str | None = None,
    ortho_label: str = "교정과 환자번호",
) -> Identifiers:
    """재진: PPT 파일명 → 식별자."""
    return parse_pattern(filename, pattern, hospital_digits=hospital_digits,
                         ortho_digits=ortho_digits, name_regex=name_regex, ortho_rx=ortho_rx,
                         hospital_rx=hospital_rx, ortho_label=ortho_label, label="PPT 파일명")


# ── 차수 알파벳 ──────────────────────────────────────────────────────────────
# 차수는 A..Z 를 쓰다가 스물여섯 번을 넘기면 **Z 를 앞에 달고 다시 A 부터** 간다:
#   A, B, ... Y, Z, ZA, ZB, ... ZY, ZZ, ZZA, ZZB, ...
# 교정과가 실제로 환자 폴더에 써 온 순서다. 예전에는 여기서 자릿수 올림(AA, AB)을
# 했지만 그러면 우리가 만든 폴더와 교정과가 만든 폴더가 같은 차수에 다른 이름을
# 갖게 된다 — 사람이 쓰는 쪽에 맞춘다.
#
# 크기 비교(정렬·"이전 차수" 판정)는 예전 그대로 bijective base-26 값을 쓴다.
# 새 순서도 이 값으로 단조증가하고(Z=26 < ZA=677 < ZZ=702 < ZZA=18253),
# 옛 버전이 만들어 둔 AA·AB 폴더도 그대로 읽힌다.
def letter_to_num(s: str) -> int:
    """차수 알파벳의 크기값. A→1, Z→26, AA→27, ZA→677 ... (정렬용)"""
    n = 0
    for ch in s:
        if not ("A" <= ch <= "Z"):
            raise NamingError(f"차수 알파벳이 아님: '{s}'")
        n = n * 26 + (ord(ch) - ord("A") + 1)
    return n


def num_to_letter(n: int) -> str:
    """`letter_to_num` 의 역함수. 1→A, 26→Z, 27→AA ...

    크기값을 되돌리는 용도다. **다음 차수를 만들 때 쓰지 않는다** — 그건
    `next_letter` 다 (Z 다음은 AA 가 아니라 ZA).
    """
    if n < 1:
        raise NamingError("차수 번호는 1 이상")
    out = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        out = chr(ord("A") + r) + out
    return out


def next_letter(cur: str) -> str:
    """한 차수의 바로 다음 글자. 'A'→'B', 'Z'→'ZA', 'ZZ'→'ZZA'.

    끝자리가 Z 면 올림 대신 뒤에 'A' 를 붙인다. 그래서 앞자리는 건드리지 않고,
    옛 폴더 이름('AA')을 받아도 그 줄기를 그대로 이어 간다('AB').
    """
    letter_to_num(cur)               # 형식 검증 — 대문자 A~Z 만
    if cur.endswith("Z"):
        return cur + "A"
    return cur[:-1] + chr(ord(cur[-1]) + 1)


def next_visit_letter(existing: list[str] | None) -> str:
    """기존 차수 목록에서 가장 큰 차수의 다음 글자. 없으면 'A'."""
    if not existing:
        return "A"
    return next_letter(max(existing, key=letter_to_num))


# ── 최종 이름 생성 ────────────────────────────────────────────────────────────
def folder_name(ids: Identifiers, pattern: str) -> str:
    return format_pattern(pattern, name=ids.name, hospital_id=ids.hospital_id, ortho_id=ids.ortho_id)


def ppt_filename(ids: Identifiers, pattern: str) -> str:
    return format_pattern(pattern, name=ids.name, hospital_id=ids.hospital_id, ortho_id=ids.ortho_id)


def photo_filename(ortho_id: str, visit: str, index: int, pattern: str) -> str:
    return format_pattern(pattern, ortho_id=ortho_id, visit=visit, index=index)


def photo_extra_filename(ortho_id: str, visit: str, index: int, n: int, pattern: str) -> str:
    """같은 자리의 추가 촬영본. n은 2부터 (대표가 1번 자리)."""
    return format_pattern(pattern, ortho_id=ortho_id, visit=visit, index=index, n=n)


# ── 차수별 저장 폴더 · 원본 사본 (_raw) ───────────────────────────────────────
# 환자 폴더에는 차수마다 제 폴더가 생긴다: 잘린 완성본(슬라이드에 실린 그대로)은
# `교정번호_차수/`, 원본 사본은 `교정번호_차수_raw/`. 폴더와 PPT 가 다른 그림이면
# 나중에 어느 쪽이 진짜인지 다투게 된다 — 그래서 완성본이 기본이다.
#
# 원본을 함께 남기고 싶으면 설정에서 켠다. 그때 원본은 같은 이름에 `_raw` 를 붙여
# **원본 확장자 그대로** 저장한다 — 잘린 쪽은 항상 .jpg 지만 원본은 .png·.heic 일
# 수 있고, 확장자가 내용과 다르면 나중에 못 여는 파일이 된다.
RAW_SUFFIX = "_raw"


def visit_dir(ortho_id: str, visit: str) -> str:
    """한 차수의 잘린 완성본이 모이는 폴더 이름 — '교정번호_차수'."""
    return f"{ortho_id}_{visit}"


def visit_raw_dir(ortho_id: str, visit: str) -> str:
    """한 차수의 원본 사본 폴더 이름 — '교정번호_차수_raw'."""
    return f"{ortho_id}_{visit}{RAW_SUFFIX}"


# ── 추가 작업용 (_extra) ──────────────────────────────────────────────────────
# 슬라이드에 넣지 않고 손으로 잘라 파일로만 남기는 사진. 그 차수의 완성본 폴더
# `교정번호_차수/` **안에** `교정번호_차수_extra (n).jpg` 로 둔다 — 이름으로 구분한다.
EXTRA_SUFFIX = "_extra"


def visit_extra_dir(ortho_id: str, visit: str) -> str:
    """추가 작업용 손질본이 들어가는 폴더 — 그 차수의 완성본 폴더('교정번호_차수')와
    **같은 곳**이다. 파일 이름의 `_extra` 로 구분되므로 폴더를 따로 두지 않는다."""
    return visit_dir(ortho_id, visit)


def extra_filename(ortho_id: str, visit: str, n: int) -> str:
    """추가 작업용 손질본 파일 이름 — '교정번호_차수_extra (n).jpg', n 은 1부터."""
    return f"{ortho_id}_{visit}{EXTRA_SUFFIX} ({n}).jpg"


def raw_filename(final_name: str, src_name: str) -> str:
    """잘린 사진 이름 → 짝이 되는 원본 사본의 파일 이름.

        raw_filename("12345_A (1).jpg", "IMG_0042.PNG")  →  "12345_A (1)_raw.png"

    `_raw` 접미는 폴더 이름에도 있지만 파일에도 남긴다 — 폴더 밖으로 복사돼
    나가도 완성본과 안 헷갈리고, 옛 버전이 저장한 `_raw` 파일과 규칙이 같다.
    """
    stem = final_name.rsplit(".", 1)[0]
    ext = ("." + src_name.rsplit(".", 1)[1].lower()) if "." in src_name else ".jpg"
    return f"{stem}{RAW_SUFFIX}{ext}"


def is_raw(name: str) -> bool:
    """원본 사본인가. 사진 개수를 셀 때 빼야 한 차수가 두 배로 보이지 않는다."""
    return name.rsplit(".", 1)[0].endswith(RAW_SUFFIX)
