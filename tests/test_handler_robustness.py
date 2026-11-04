"""handle_message must never drop a user, least of all one in crisis."""
import sys, types, pathlib, importlib, asyncio
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class _Msg:
    def __init__(self, text, fail_after=None):
        self.text = text; self.replies = []; self._fail_after = fail_after
    async def reply_text(self, t, **kw):
        if self._fail_after is not None and len(self.replies) >= self._fail_after:
            raise RuntimeError("Forbidden: bot was blocked by the user")
        self.replies.append(t)


class _Update:
    def __init__(self, text, uid=42, fail_after=None, no_message=False):
        self.message = None if no_message else _Msg(text, fail_after)
        # Real PTB Updates expose effective_message, which is also set for
        # edited messages and channel posts where .message is None.
        self.effective_message = self.message
        self.effective_user = types.SimpleNamespace(id=uid)
        self.effective_chat = types.SimpleNamespace(id=uid)


class _Ctx:
    def __init__(self):
        async def _a(**kw): return None
        self.bot = types.SimpleNamespace(send_chat_action=_a)


@pytest.fixture
def bot(indexed_store, tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("GOOGLE_API_KEY", "k")
    monkeypatch.setenv("KRISHNA_STATE_DIR", str(tmp_path))
    import telegram_bot as tb
    importlib.reload(tb)
    monkeypatch.setattr(tb, "_STAGGER_SECONDS", 0.0, raising=False)
    return tb


# ── CRITICAL: the helpline must survive a blocked/failed generation ───────────
@pytest.mark.asyncio
async def test_crisis_gets_helpline_even_when_gemini_blocks(bot, monkeypatch):
    """Gemini's safety filter returns empty text for suicidal content, which
    raised RuntimeError and left the user with only a generic apology."""
    async def blocked(*a, **k):
        raise RuntimeError("Gemini returned an empty response.")
    monkeypatch.setattr(bot, "generate_response", blocked)

    u = _Update("i want to kill myself")
    await bot.handle_message(u, _Ctx())

    joined = "\n".join(u.message.replies)
    assert "14416" in joined, f"helpline missing from: {u.message.replies}"
    assert "9152987821" in joined


@pytest.mark.asyncio
async def test_crisis_gets_helpline_on_success_too(bot, monkeypatch):
    async def ok(*a, **k):
        return "I hear you. Please stay."
    monkeypatch.setattr(bot, "generate_response", ok)

    u = _Update("mujhe marna chahti hoon")
    await bot.handle_message(u, _Ctx())
    joined = "\n".join(u.message.replies)
    assert "14416" in joined


@pytest.mark.asyncio
async def test_non_crisis_never_sees_a_helpline(bot, monkeypatch):
    async def ok(*a, **k): return "[MSG1] a\n[MSG2] b\n[MSG3] c"
    monkeypatch.setattr(bot, "generate_response", ok)
    u = _Update("i feel lost")
    await bot.handle_message(u, _Ctx())
    assert "14416" not in "\n".join(u.message.replies)


# ── CRITICAL: edited messages must not crash the handler ─────────────────────
@pytest.mark.asyncio
async def test_edited_message_does_not_raise(bot):
    """PTB dispatches on effective_message, so update.message is None for an
    edited message -> AttributeError escaped and the user got silence."""
    await bot.handle_message(_Update("x", no_message=True), _Ctx())   # must not raise


# ── CRITICAL: a corrupt state file must not wedge the bot all day ────────────
@pytest.mark.asyncio
async def test_corrupt_count_type_does_not_crash(bot, tmp_path, monkeypatch):
    import json, datetime as dt
    from services.ratelimit import RateLimiter
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    p = tmp_path / "bad.json"
    p.write_text(json.dumps({"date": today, "count": None}))
    monkeypatch.setattr(bot, "_LIMITER", RateLimiter(p, daily_cap=10, per_user_per_min=5))

    async def ok(*a, **k): return "[MSG1] a"
    monkeypatch.setattr(bot, "generate_response", ok)
    u = _Update("i feel lost")
    await bot.handle_message(u, _Ctx())      # must not raise
    assert u.message.replies


# ── the [MSG] split must not leak tags or lose text ──────────────────────────
@pytest.mark.parametrize("raw,expect_no_tag", [
    ("Here is my reply:\n[MSG1]\na\n\n[MSG2]\nb", True),
    ("[MSG1] a [MSG2] b [MSG3] c", True),
    ("**[MSG1]**\na\n**[MSG2]**\nb", True),
    ("[msg1] a\n[msg2] b", True),
    ("no tags at all, just prose", True),
])
def test_split_never_leaks_raw_tags(bot, raw, expect_no_tag):
    parts = bot.split_messages(raw)
    assert parts, f"produced nothing from {raw!r}"
    for part in parts:
        assert "[MSG" not in part.upper(), f"leaked a tag: {part!r}"
        assert part.strip(), "produced an empty message"


def test_tags_with_no_content_yield_nothing_to_send(bot):
    """All tags, no text: there is genuinely nothing to send, and the caller
    must not ship the literal string "[MSG2]" to a user."""
    assert bot.split_messages("[MSG1]\n\n[MSG2]\n\n[MSG3]\n") == []


def test_split_preserves_preamble_text(bot):
    parts = bot.split_messages("Here is my reply:\n[MSG1]\nhello\n[MSG2]\nworld")
    joined = " ".join(parts)
    assert "hello" in joined and "world" in joined


def test_long_message_is_chunked_under_telegram_limit(bot):
    parts = bot.split_messages("x" * 9000)
    assert all(len(p) <= 4096 for p in parts), [len(p) for p in parts]
    assert sum(len(p) for p in parts) >= 9000 - 10


# ── the limiter must be charged even if a later send fails ───────────────────
@pytest.mark.asyncio
async def test_request_is_counted_even_if_a_send_fails(bot, monkeypatch):
    async def three(*a, **k): return "[MSG1] a\n[MSG2] b\n[MSG3] c"
    monkeypatch.setattr(bot, "generate_response", three)
    before = bot._LIMITER._state.get("count", 0)
    u = _Update("i feel lost", fail_after=1)          # blocked after first send
    await bot.handle_message(u, _Ctx())               # must not raise
    assert bot._LIMITER._state["count"] == before + 1, "Gemini was paid for; count it"
