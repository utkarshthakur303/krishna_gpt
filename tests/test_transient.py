"""Transient Gemini failures must be retried, not reported as defeat.

Observed live: 503 UNAVAILABLE "This model is currently experiencing high
demand." That is temporary and usually succeeds on a retry, but it is NOT a
quota error, so it previously fell through to the generic apology.
"""
import sys, pathlib, importlib
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from services.conversation import Intent, Language      # noqa: E402


@pytest.fixture
def llm(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "k")
    import services.llm_gemini as m
    importlib.reload(m)
    monkeypatch.setattr(m, "_RETRY_SLEEP", 0.0)
    return m


def test_classifies_503_as_transient_not_quota(llm):
    e = Exception("503 UNAVAILABLE high demand")
    assert llm.is_transient_error(e) is True
    assert llm.is_quota_error(e) is False


def test_quota_is_not_treated_as_transient(llm):
    e = Exception("429 RESOURCE_EXHAUSTED")
    assert llm.is_quota_error(e) is True
    assert llm.is_transient_error(e) is False, "retrying a spent quota is futile"


def test_retries_then_succeeds(llm, monkeypatch):
    calls = {"n": 0}

    class _Resp:
        text = "[MSG1] ok"

    def flaky(**kwargs):
        calls["n"] += 1
        if calls["n"] < 3:
            raise Exception("503 UNAVAILABLE high demand")
        return _Resp()

    monkeypatch.setattr(llm._client.models, "generate_content", flaky)
    out = llm._sync_generate("hi", "", Language.ENGLISH, Intent.SUBSTANTIVE, False)
    assert out == "[MSG1] ok"
    assert calls["n"] == 3, "should have retried twice before succeeding"


def test_gives_up_after_max_retries(llm, monkeypatch):
    calls = {"n": 0}

    def always_down(**kwargs):
        calls["n"] += 1
        raise Exception("503 UNAVAILABLE high demand")

    monkeypatch.setattr(llm._client.models, "generate_content", always_down)
    with pytest.raises(Exception, match="503"):
        llm._sync_generate("hi", "", Language.ENGLISH, Intent.SUBSTANTIVE, False)
    assert calls["n"] == llm._MAX_ATTEMPTS


def test_quota_error_is_not_retried(llm, monkeypatch):
    calls = {"n": 0}

    def quota(**kwargs):
        calls["n"] += 1
        raise Exception("429 RESOURCE_EXHAUSTED")

    monkeypatch.setattr(llm._client.models, "generate_content", quota)
    with pytest.raises(Exception, match="429"):
        llm._sync_generate("hi", "", Language.ENGLISH, Intent.SUBSTANTIVE, False)
    assert calls["n"] == 1, "a spent quota must fail immediately"
