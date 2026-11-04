"""Task 3 — global daily cap, per-user throttle, quota-error classification."""
import os, sys, pathlib, importlib, datetime as dt
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from services.ratelimit import RateLimiter          # noqa: E402


def test_global_daily_cap_blocks_everyone(tmp_path):
    rl = RateLimiter(tmp_path / "s.json", daily_cap=2, per_user_per_min=99)
    for uid in (1, 2):
        allowed, _ = rl.check(uid)
        assert allowed is True
        rl.record(uid)
    allowed, reason = rl.check(3)          # a different user is still blocked
    assert allowed is False
    assert "daily" in reason.lower()


def test_per_user_throttle_is_independent(tmp_path):
    rl = RateLimiter(tmp_path / "s.json", daily_cap=999, per_user_per_min=1)
    assert rl.check(7)[0] is True
    rl.record(7)
    assert rl.check(7)[0] is False, "same user must be throttled"
    assert rl.check(8)[0] is True, "a different user must be unaffected"


def test_state_survives_restart(tmp_path):
    path = tmp_path / "s.json"
    first = RateLimiter(path, daily_cap=1, per_user_per_min=9)
    first.record(1)
    second = RateLimiter(path, daily_cap=1, per_user_per_min=9)
    assert second.check(1)[0] is False, "daily count must persist across restart"


def test_daily_counter_resets_on_new_utc_day(tmp_path):
    path = tmp_path / "s.json"
    rl = RateLimiter(path, daily_cap=1, per_user_per_min=9)
    rl.record(1)
    assert rl.check(1)[0] is False
    rl._state["date"] = (dt.datetime.now(dt.timezone.utc).date()
                         - dt.timedelta(days=1)).isoformat()
    assert rl.check(1)[0] is True, "a new UTC day must reset the global counter"


def test_corrupt_state_file_does_not_crash(tmp_path):
    path = tmp_path / "s.json"
    path.write_text("{not json at all")
    rl = RateLimiter(path, daily_cap=5, per_user_per_min=5)
    assert rl.check(1)[0] is True, "a corrupt state file must fail open, not crash"


def test_quota_error_classification(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    import services.llm_gemini as llm
    importlib.reload(llm)
    assert llm.is_quota_error(Exception("429 RESOURCE_EXHAUSTED")) is True
    assert llm.is_quota_error(Exception("Quota exceeded for model")) is True
    assert llm.is_quota_error(Exception("connection reset by peer")) is False
