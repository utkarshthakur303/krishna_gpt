"""Timeouts, error classification, and degraded-but-alive startup."""
import sys, pathlib, importlib, json, datetime as dt
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from services.conversation import Intent, Language       # noqa: E402


@pytest.fixture
def llm(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "k")
    import services.llm_gemini as m
    importlib.reload(m)
    monkeypatch.setattr(m, "_RETRY_SLEEP", 0.0)
    return m


# ── a hung request must not wedge the only update slot forever ───────────────
def test_request_carries_a_timeout(llm, monkeypatch):
    seen = {}

    class _R:
        text = "[MSG1] ok"

    def capture(**kw):
        seen["config"] = kw.get("config")
        return _R()

    monkeypatch.setattr(llm._client.models, "generate_content", capture)
    llm._sync_generate("hi", "", Language.ENGLISH, Intent.SUBSTANTIVE, False)
    http = getattr(seen["config"], "http_options", None)
    assert http is not None, "no http_options -> no timeout -> can hang forever"
    assert http.timeout and http.timeout > 0


# ── substring markers must not over-match ────────────────────────────────────
@pytest.mark.parametrize("msg", [
    "400 INVALID_ARGUMENT: token count 1500 exceeds limit",
    "400 Bad Request: field value 500 invalid",
])
def test_bad_request_is_not_mistaken_for_transient(llm, msg):
    """'500' as a bare substring matched token counts, causing 3 pointless
    retries while holding the only update slot."""
    assert llm.is_transient_error(Exception(msg)) is False


@pytest.mark.parametrize("msg", [
    "503 UNAVAILABLE high demand",
    "500 INTERNAL error",
    "504 DEADLINE_EXCEEDED",
])
def test_real_upstream_failures_are_transient(llm, msg):
    assert llm.is_transient_error(Exception(msg)) is True


def test_uses_get_running_loop(llm):
    import inspect
    src = inspect.getsource(llm.generate_response)
    assert "get_running_loop" in src, "get_event_loop is deprecated in a running loop"


# ── the limiter must fail open on a bad count type ───────────────────────────
def test_non_integer_count_fails_open(tmp_path):
    from services.ratelimit import RateLimiter
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    for bad in (None, "12", [], {}):
        p = tmp_path / f"s{abs(hash(str(bad)))}.json"
        p.write_text(json.dumps({"date": today, "count": bad}))
        rl = RateLimiter(p, daily_cap=5, per_user_per_min=5)
        allowed, _ = rl.check(1)
        assert allowed is True, f"count={bad!r} should fail open, not raise"
        rl.record(1)


# ── a broken index must degrade, not crash-loop the service ──────────────────
def test_index_failure_leaves_module_importable(monkeypatch, tmp_path, indexed_store):
    """Import-time build_index() raising meant telegram_bot never started, and
    Restart=always turned that into a permanent 10-second crash loop."""
    monkeypatch.setenv("KRISHNA_CHROMA_DIR", str(tmp_path / "c"))
    import services.vector_store as vs
    importlib.reload(vs)

    def boom(*a, **k):
        raise RuntimeError("EROFS: read-only file system")

    monkeypatch.setattr(vs, "build_index", boom)
    vs.ensure_index()                      # must not raise
    assert vs.index_ready() is False
    assert vs.get_relevant_passages("anything", k=1) == "", \
        "retrieval must not pretend to work when the index is unusable"

    # Restore the shared module state: reloading left it pointing at tmp_path,
    # which would break the session-scoped fixture other test files use.
    monkeypatch.undo()
    importlib.reload(vs)
    vs.ensure_index()
