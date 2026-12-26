"""저장이 중간에 실패하면 **있던 파일이 그대로 돌아와야** 한다.

예전에는 이미 옮긴 파일을 지우기만 해서, 같은 차수를 다시 저장하다 한 장에서 실패하면
덮어쓴 환자 사진까지 함께 사라졌다.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
import storage as S                                              # noqa: E402


def _tx(tmp_path, names):
    src = tmp_path / "new.jpg"
    src.write_text("new")
    tx = S.Transaction(tmp_path / "환자").__enter__()
    for n in names:
        tx.stage_file(src, n)
    return tx


@pytest.mark.parametrize("hardlink", [True, False])
def test_failed_move_restores_overwritten_files(tmp_path, monkeypatch, hardlink):
    if not hardlink:                         # 공유 폴더 · 외장 드라이브
        monkeypatch.setattr(S.os, "link", lambda *a: (_ for _ in ()).throw(OSError()))
    d = tmp_path / "환자"
    d.mkdir()
    (d / "1.jpg").write_text("old1")
    (d / "3.jpg").mkdir()                    # 셋째에서 실패하게
    tx = _tx(tmp_path, ["1.jpg", "2.jpg", "3.jpg"])
    with pytest.raises(OSError):
        tx.commit()
    tx.__exit__(None, None, None)
    assert (d / "1.jpg").read_text() == "old1", "덮어쓴 파일은 되돌린다"
    assert not (d / "2.jpg").exists(), "새로 생긴 파일은 지운다"
    assert not list(tmp_path.glob(".tx_*"))


def test_backup_is_kept_when_it_cannot_be_put_back(tmp_path, monkeypatch):
    d = tmp_path / "환자"
    d.mkdir()
    (d / "1.jpg").write_text("old1")
    (d / "2.jpg").mkdir()
    tx = _tx(tmp_path, ["1.jpg", "2.jpg"])
    real = os.replace

    def locked(a, b):
        if ".old" in str(a):
            raise PermissionError("열려 있음")
        return real(a, b)
    monkeypatch.setattr(S.os, "replace", locked)
    with pytest.raises(OSError):
        tx.commit()
    tx.__exit__(None, None, None)
    assert [p.read_text() for p in tmp_path.glob(".tx_*/.old/*")] == ["old1"]
