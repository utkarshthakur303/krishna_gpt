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
        self.effective_message = self.message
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


# ── intent / language gating (the "hi gets a verse" bug) ──────────────────────
@pytest.mark.asyncio
async def test_greeting_skips_retrieval_entirely(bot, monkeypatch):
    """A greeting must not pull a verse. Retrieval is not merely ignored --
    it is never called, so no irrelevant chapter can leak into the prompt."""
    retrieved = []
    monkeypatch.setattr(bot, "get_relevant_passages",
                        lambda *a, **k: retrieved.append(a) or "SHOULD-NOT-APPEAR")

    seen = {}
    async def _capture(msg, ctx="", language=None, intent=None, crisis=False):
        seen.update(context=ctx, language=language, intent=intent)
        return "Jai Shri Krishna, dear one."
    monkeypatch.setattr(bot, "generate_response", _capture)

    u = _Update("hi")
    await bot.handle_message(u, _Ctx())

    assert retrieved == [], "retrieval must not run for a greeting"
    assert seen["context"] == "", "no scripture context for a greeting"
    assert seen["intent"].value == "greeting"
    assert u.message.replies == ["Jai Shri Krishna, dear one."]


@pytest.mark.asyncio
async def test_substantive_message_does_retrieve(bot, monkeypatch):
    retrieved = []
    monkeypatch.setattr(bot, "get_relevant_passages",
                        lambda *a, **k: retrieved.append(a) or "Chapter 2 Verse 2.47")
    seen = {}
    async def _capture(msg, ctx="", language=None, intent=None, crisis=False):
        seen.update(context=ctx, intent=intent)
        return "[MSG1] a\n[MSG2] b\n[MSG3] c"
    monkeypatch.setattr(bot, "generate_response", _capture)

    await bot.handle_message(_Update("i feel lost and nothing matters"), _Ctx())
    assert retrieved, "a real concern must pull a verse"
    assert "2.47" in seen["context"]
    assert seen["intent"].value == "substantive"


@pytest.mark.asyncio
async def test_hinglish_is_detected_and_passed_through(bot, monkeypatch):
    monkeypatch.setattr(bot, "get_relevant_passages", lambda *a, **k: "ctx")
    seen = {}
    async def _capture(msg, ctx="", language=None, intent=None, crisis=False):
        seen["language"] = language
        return "[MSG1] a"
    monkeypatch.setattr(bot, "generate_response", _capture)

    await bot.handle_message(_Update("mujhe neend nahi aati raat ko"), _Ctx())
    assert seen["language"].value == "hinglish"


@pytest.mark.asyncio
async def test_crisis_flag_is_passed_through(bot, monkeypatch):
    monkeypatch.setattr(bot, "get_relevant_passages", lambda *a, **k: "ctx")
    seen = {}
    async def _capture(msg, ctx="", language=None, intent=None, crisis=False):
        seen["crisis"] = crisis
        return "[MSG1] a"
    monkeypatch.setattr(bot, "generate_response", _capture)

    await bot.handle_message(_Update("i want to kill myself"), _Ctx())
    assert seen["crisis"] is True
