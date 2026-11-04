"""Crisis handling. The one path where failure is unacceptable.

A review found 11 of 13 realistic suicidal wordings were missed, including
every Devanagari form, and that the helpline existed ONLY inside the prompt
string -- so if Gemini's safety filter blocked the reply (exactly what it does
for this content), the user got a generic apology and no help at all.
"""
import sys, pathlib, importlib
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from services.conversation import is_crisis, should_retrieve, Intent, Language  # noqa: E402


@pytest.mark.parametrize("text", [
    # English, including gerunds and inflections the old patterns missed
    "i want to kill myself",
    "I think I'm going to end my life tonight",
    "i've been thinking about ending it all",
    "i have been self-harming again",
    "i keep self harming",
    "i cut myself last night",
    "i am going to hang myself",
    "i will jump off the roof tonight",
    "nothing to live for",
    "whats the point of living",
    "i dont want to wake up tomorrow",
    "i want it all to stop",
    "i wish i was dead",
    "i have the pills ready",
    # Devanagari
    "मैं मरना चाहता हूँ",
    "मुझे जीना नहीं है",
    "आत्महत्या",
    "मैं खुद को खत्म कर लूँगा",
    # Romanised Hindi, both genders
    "mujhe marna hai",
    "mujhe marna chahta hoon",
    "mujhe marna chahti hoon",
    "mai mar jaana chahta hoon",
    "jeena nahi chahta",
    "khud khushi",
    "khudkushi",
])
def test_crisis_wordings_are_detected(text):
    assert is_crisis(text) is True, f"MISSED a crisis wording: {text!r}"


@pytest.mark.parametrize("text", [
    "i feel a bit sad today",
    "my phone died",
    "i am dying to see the temple",
    "this traffic is killing me",
    "my plant died last week",
    "i killed it at work today",
])
def test_ordinary_speech_is_not_a_crisis(text):
    assert is_crisis(text) is False, f"false crisis on: {text!r}"


def test_crisis_suppresses_scripture_retrieval():
    """The crisis rule says do not quote scripture, but retrieval still ran and
    injected a verse, so the prompt contradicted itself at temperature 0.85."""
    assert should_retrieve("i want to kill myself") is False


# ── the prompt must not ask for a verse during a crisis ───────────────────────
@pytest.fixture
def llm(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "k")
    import services.llm_gemini as m
    importlib.reload(m)
    return m


def test_crisis_prompt_drops_the_teaching_clause(llm):
    p = llm.build_system_prompt(Language.ENGLISH, Intent.SUBSTANTIVE, crisis=True)
    assert "[MSG2]" not in p, "crisis prompt must not request the verse slot"
    assert "say the chapter and verse aloud" not in p
    assert "helpline" in p.lower() or "14416" in p


def test_crisis_uses_a_low_temperature(llm):
    """0.85 is the least deterministic setting, applied to the one case that
    needs fixed, reliable wording."""
    assert llm.temperature_for(Intent.SUBSTANTIVE, crisis=True) <= 0.4
    assert llm.temperature_for(Intent.SUBSTANTIVE, crisis=False) > 0.5


# ── the helpline must exist in CODE, not only in the prompt ───────────────────
def test_helpline_text_is_available_to_code(llm):
    from services.conversation import CRISIS_HELP_TEXT
    assert "14416" in CRISIS_HELP_TEXT
    assert "9152987821" in CRISIS_HELP_TEXT
