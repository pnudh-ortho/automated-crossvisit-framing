"""업데이트를 막는 작업 — 탭이 닫히면 버리고, 남은 것은 목록으로 보이고 골라서 버린다."""
import os
import sys

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
import main                                                      # noqa: E402
import updater as Up                                             # noqa: E402
from test_preview import _first_session                          # noqa: E402


def _client():
    return TestClient(main.app)


def test_close_discards_the_session_and_is_idempotent():
    c = _client()
    sid = _first_session(c)
    assert sid in main.SESSIONS
    assert c.post(f"/api/session/{sid}/close").json()["ok"]
    assert sid not in main.SESSIONS
    assert c.post(f"/api/session/{sid}/close").json()["ok"], "이미 없어도 조용히 넘어간다"


def test_open_lists_work_with_who_photos_stage_and_last_activity():
    c = _client()
    sid = _first_session(c)
    s = main.get_session(sid)
    s.touched -= 3 * 3600                        # 세 시간 전에 마지막으로 만진 작업
    rows = {r["id"]: r for r in c.get("/api/sessions/open").json()["sessions"]}
    r = rows[sid]
    assert r["photos"] == len(s.photos) > 0
    assert r["stage"] in ("사진 추가", "자동 분류", "검수·조정")
    assert r["idle_s"] >= 3 * 3600 - 5
    assert "stale" not in r, "열린 창인지 짐작하지 않는다 — 사실만 준다"
    main.discard_session(s)


def test_apply_discards_chosen_sessions_before_checking(monkeypatch):
    monkeypatch.setattr(main, "SESSIONS", {})    # 다른 테스트가 남긴 세션과 섞이지 않게
    c = _client()
    sid = _first_session(c)
    seen = {}

    def fake_check(busy=False):
        seen["busy"] = busy
        return Up.UpdateStatus(ok=True, has_update=False)
    monkeypatch.setattr(main.Up, "check", fake_check)
    r = c.post("/api/update/apply", json={"discard": [sid]}).json()
    assert sid not in main.SESSIONS
    assert seen["busy"] is False, "버린 뒤에 확인해야 막히지 않는다"
    assert r["ok"] is False                      # 여기선 새 버전이 없다고 꾸몄다


def test_close_during_a_running_save_waits_until_it_finishes():
    """확정 저장을 누르고 바로 탭을 닫아도 저장이 끊기지 않는다 — 닫힘은 작업이 끝난 뒤에."""
    c = _client()
    sid = _first_session(c)
    s = main.get_session(sid)
    with main._hold(sid):
        assert c.post(f"/api/session/{sid}/close").json()["ok"]
        assert sid in main.SESSIONS and s.tmp.exists(), "작업 중에는 지우지 않는다"
    assert sid not in main.SESSIONS, "작업이 끝나면 미뤄 둔 닫힘을 처리한다"
    assert not s.tmp.exists()


def test_close_during_commit_keeps_the_commit_intact(monkeypatch):
    """실제 확정 경로: 저장 도중 닫힘 신호가 와도 파일이 다 쓰인다."""
    c = _client()
    sid = _first_session(c)
    real_stage = main.S.Transaction.stage_file
    fired = {}

    def stage_and_close(self, src, final_name):
        if not fired:
            fired["x"] = True
            c.post(f"/api/session/{sid}/close")      # 첫 파일을 옮기는 순간 탭이 닫힌다
        return real_stage(self, src, final_name)
    monkeypatch.setattr(main.S.Transaction, "stage_file", stage_and_close)
    r = c.post(f"/api/commit/{sid}")
    assert r.status_code == 200, r.text
    assert fired and sid not in main.SESSIONS


def test_discard_and_update_does_not_cut_a_running_save(monkeypatch):
    """"버리고 업데이트" 가 골라도, 다른 창에서 저장이 도는 세션은 끝날 때까지 남는다."""
    monkeypatch.setattr(main, "SESSIONS", {})
    c = _client()
    sid = _first_session(c)
    monkeypatch.setattr(main.Up, "check",
                        lambda busy=False: Up.UpdateStatus(ok=True, has_update=True,
                                                           blocked="확정하지 않은 작업이 있습니다" if busy else ""))
    with main._hold(sid):
        r = c.post("/api/update/apply", json={"discard": [sid]}).json()
        assert sid in main.SESSIONS, "돌고 있는 저장은 끊지 않는다"
        assert r["ok"] is False and "확정하지 않은" in r["detail"], "그래서 업데이트도 아직 막힌다"
    assert sid not in main.SESSIONS, "저장이 끝나면 미뤄 둔 닫기를 처리한다"


def test_hold_counter_is_consistent_under_concurrency():
    import threading
    c = _client()
    sid = _first_session(c)
    s = main.get_session(sid)
    def work():
        for _ in range(300):
            with main._hold(sid):
                pass
    ts = [threading.Thread(target=work) for _ in range(8)]
    for t in ts: t.start()
    for t in ts: t.join()
    assert s.busy_ops == 0
    main.discard_session(s)


def test_hold_after_close_does_not_resurrect_the_session():
    """닫기가 먼저 등록부에서 뺐으면, 그 뒤 시작한 저장은 세션을 붙잡지 못하고 410 으로 멈춘다."""
    c = _client()
    sid = _first_session(c)
    s = main.get_session(sid)
    main.discard_session(s)
    with pytest.raises(main.HTTPException) as e:
        with main._hold(sid):
            pass
    assert e.value.status_code == 410
    assert sid not in main.SESSIONS and s.busy_ops == 0
    assert c.post(f"/api/commit/{sid}").status_code == 410


def test_switching_the_root_does_not_cut_a_running_save(tmp_path):
    """저장 위치를 바꿔도 다른 창에서 돌던 저장은 끝까지 간다."""
    c = _client()
    sid = _first_session(c)
    with main._hold(sid) as s:
        main._switch_root(tmp_path)
        assert s.tmp.exists(), "저장 중에는 임시 사진을 지우지 않는다"
    assert sid not in main.SESSIONS and not s.tmp.exists()


def test_second_window_is_asked_before_overwriting_a_visit_saved_meanwhile():
    """같은 환자를 두 창에서 열면 둘 다 A 차수다 — 나중 저장이 앞 저장을 말없이 덮지 않는다."""
    c = _client()
    a, b = _first_session(c), _first_session(c)
    assert c.post(f"/api/commit/{a}").status_code == 200
    r = c.post(f"/api/commit/{b}")
    assert r.status_code == 409 and r.json()["error"] == "saved_meanwhile"
    assert b in main.SESSIONS, "묻는 동안 작업은 남아 있어야 한다"
    assert c.post(f"/api/commit/{b}?overwrite=true").status_code == 200
