"""Task 3 Step 4 — the bot must consult the limiter before calling Gemini."""
import os, sys, types, pathlib, importlib
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class _Msg:
    def __init__(self, text): self.text = text; self.replies = []
    async def reply_text(self, t, **kw): self.replies.append(t)


class _Update:
    def __init__(self, text, uid=42):
        self.message = _Msg(text)
        self.effective_user = types.SimpleNamespace(id=uid)
        self.effective_chat = types.SimpleNamespace(id=uid)


class _Ctx:
    def __init__(self):
        async def _action(**kw): return None
        self.bot = types.SimpleNamespace(send_chat_action=_action)


@pytest.fixture
def bot(indexed_store, tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("GOOGLE_API_KEY", "k")
    monkeypatch.setenv("KRISHNA_STATE_DIR", str(tmp_path))
    import telegram_bot as tb
    importlib.reload(tb)
    return tb


@pytest.mark.asyncio
async def test_blocked_user_never_reaches_gemini(bot, tmp_path, monkeypatch):
    from services.ratelimit import RateLimiter
    monkeypatch.setattr(bot, "_LIMITER",
                        RateLimiter(tmp_path / "s.json", daily_cap=0, per_user_per_min=9))

    called = []
    async def _boom(*a, **k):
        called.append(1); return "[MSG1] x"
    monkeypatch.setattr(bot, "generate_response", _boom)

    u = _Update("I feel lost")
    await bot.handle_message(u, _Ctx())

    assert called == [], "Gemini must not be called once the budget is spent"
    assert u.message.replies, "user must still get a reply"
    assert "resting" in u.message.replies[0].lower()


@pytest.mark.asyncio
async def test_quota_error_is_reported_not_raised(bot, tmp_path, monkeypatch):
    async def _quota(*a, **k):
        raise RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")
    monkeypatch.setattr(bot, "generate_response", _quota)

    u = _Update("I feel lost")
    await bot.handle_message(u, _Ctx())      # must not raise

    assert u.message.replies
    assert "resting" in u.message.replies[0].lower()
