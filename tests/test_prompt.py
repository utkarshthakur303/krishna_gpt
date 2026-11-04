"""The system prompt must adapt to intent and language."""
import sys, pathlib, importlib
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from services.conversation import Intent, Language      # noqa: E402


@pytest.fixture
def llm(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
    import services.llm_gemini as m
    importlib.reload(m)
    return m


# ── message count must not be unconditional ───────────────────────────────────
def test_greeting_gets_one_message_and_no_verse(llm):
    p = llm.build_system_prompt(Language.ENGLISH, Intent.GREETING)
    assert "exactly 1 message" in p.lower()
    assert "do not quote" in p.lower() or "no verse" in p.lower()


def test_substantive_allows_the_three_part_shape(llm):
    p = llm.build_system_prompt(Language.ENGLISH, Intent.SUBSTANTIVE)
    assert "[MSG1]" in p and "[MSG3]" in p


def test_prompt_never_claims_memory_it_does_not_have(llm):
    """Nothing but the current message is sent, so promising recall makes the
    model invent a shared history."""
    for intent in Intent:
        p = llm.build_system_prompt(Language.ENGLISH, intent).lower()
        assert "remember everything said earlier" not in p
        assert "every 5th conversation" not in p


# ── language mirroring ────────────────────────────────────────────────────────
def test_hinglish_input_asks_for_hinglish_reply(llm):
    p = llm.build_system_prompt(Language.HINGLISH, Intent.SUBSTANTIVE)
    assert "hinglish" in p.lower()
    assert "roman" in p.lower()


def test_hindi_input_asks_for_devanagari_reply(llm):
    p = llm.build_system_prompt(Language.HINDI, Intent.SUBSTANTIVE)
    assert "devanagari" in p.lower() or "हिन्दी" in p or "hindi" in p.lower()


def test_english_input_stays_english(llm):
    p = llm.build_system_prompt(Language.ENGLISH, Intent.SUBSTANTIVE)
    assert "english" in p.lower()


# ── crisis ────────────────────────────────────────────────────────────────────
def test_crisis_adds_real_world_help(llm):
    p = llm.build_system_prompt(Language.ENGLISH, Intent.SUBSTANTIVE, crisis=True)
    low = p.lower()
    assert "9152987821" in p or "helpline" in low
    assert "not a substitute" in low or "real" in low


def test_no_crisis_text_when_not_a_crisis(llm):
    p = llm.build_system_prompt(Language.ENGLISH, Intent.SUBSTANTIVE, crisis=False)
    assert "helpline" not in p.lower()


# ── user prompt ───────────────────────────────────────────────────────────────
def test_user_prompt_omits_teaching_block_when_none(llm):
    p = llm.build_user_prompt("hi", "")
    assert "Relevant Teaching" not in p
    assert "hi" in p


def test_user_prompt_includes_teaching_when_given(llm):
    p = llm.build_user_prompt("i am lost", "Chapter 2 Verse 2.47\nEnglish: ...")
    assert "Relevant Teaching" in p and "2.47" in p
