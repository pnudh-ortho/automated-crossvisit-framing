"""접수된 템플릿 확인.   python hub/check.py 접수파일.json

공개하기 전에 볼 것 세 가지를 한 번에: ① 남아 있는 글 전부 ② PPT 로 만들어지는지
③ 견본 사진을 넣은 PPT 파일.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "webapp" / "backend"))
os.environ.setdefault("CROCS_NO_BROWSER", "1")


def main(path: Path) -> int:
    import main as M
    M.ROOT = Path(tempfile.mkdtemp(prefix="crocs_check"))
    import hub as H
    doc = json.loads(path.read_text(encoding="utf-8"))["doc"]
    d = H._parse(doc)
    texts = [t for s in d.slides for e in s.els for t in [e.text, *(c for r in e.rows for c in r)] if t.strip()]
    print(f"{d.name} · {d.ratio} · {len(d.slides)}장\n\n남아 있는 글 — 환자 이름 · 번호가 없는지 보세요")
    for t in dict.fromkeys(texts):
        print("  ", t.replace("\n", " / "))
    out = path.with_name(path.stem + "_확인.pptx")
    out.write_bytes(H.preview(doc).body)
    print(f"\nPPT 만들기 성공 → {out}\n이상이 없으면 파일을 드라이브의 '공개' 폴더로 옮기세요.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(Path(sys.argv[1])))
