"""Intent and language gating.

Measured cosine distances prove a threshold alone cannot separate greetings
from real concerns: "kya haal hai" sits at 0.629 while "i feel lost in my
career" sits at 0.698. Lexical intent must be the primary gate.
"""
import sys, pathlib
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from services.conversation import (          # noqa: E402
    detect_language, classify_intent, should_retrieve, Intent, Language,
)


# ── language ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text,expected", [
    ("I feel lost and nothing matters",            Language.ENGLISH),
    ("what is my duty",                            Language.ENGLISH),
    ("mujhe neend nahi aati raat ko",              Language.HINGLISH),
    ("kya haal hai bhai",                          Language.HINGLISH),
    ("mera dil bahut dukh raha hai",               Language.HINGLISH),
    ("मुझे नींद नहीं आती",                           Language.HINDI),
    ("हे कृष्ण मुझे मार्ग दिखाओ",                      Language.HINDI),
])
def test_detect_language(text, expected):
    assert detect_language(text) is expected


def test_mixed_script_prefers_hindi():
    assert detect_language("bhai मुझे समझ नहीं आ रहा") is Language.HINDI


# ── intent ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text,expected", [
    ("hi",                                  Intent.GREETING),
    ("Hello!",                              Intent.GREETING),
    ("hey there",                           Intent.GREETING),
    ("namaste",                             Intent.GREETING),
    ("radhe radhe",                         Intent.GREETING),
    ("kya haal hai",                        Intent.GREETING),
    ("good morning",                        Intent.GREETING),
    ("thanks",                              Intent.GRATITUDE),
    ("thank you so much",                   Intent.GRATITUDE),
    ("dhanyavad",                           Intent.GRATITUDE),
    ("bye",                                 Intent.FAREWELL),
    ("goodnight",                           Intent.FAREWELL),
    ("ok",                                  Intent.SMALLTALK),
    ("hmm",                                 Intent.SMALLTALK),
    ("haan",                                Intent.SMALLTALK),
    ("🙏",                                   Intent.SMALLTALK),
    ("",                                    Intent.SMALLTALK),
])
def test_light_messages_are_not_substantive(text, expected):
    assert classify_intent(text) is expected
    assert should_retrieve(text) is False, f"{text!r} must not pull a verse"


@pytest.mark.parametrize("text", [
    "I am afraid of death",
    "i feel lost in my career and nothing matters",
    "mujhe neend nahi aati raat ko",
    "what is my duty",
    "मुझे समझ नहीं आ रहा कि क्या करूँ",
    "i'm sad",
    "why do i feel so alone",
])
def test_real_concerns_are_substantive(text):
    assert classify_intent(text) is Intent.SUBSTANTIVE
    assert should_retrieve(text) is True


def test_greeting_plus_real_content_is_substantive():
    """A greeting prefix must not mask the concern behind it."""
    t = "hi, i am really struggling with my job and cant sleep"
    assert classify_intent(t) is Intent.SUBSTANTIVE
    assert should_retrieve(t) is True


def test_question_mark_makes_short_text_substantive():
    assert classify_intent("what is dharma?") is Intent.SUBSTANTIVE


def test_crisis_language_is_flagged():
    """A bot inviting people to share pain must recognise crisis wording."""
    from services.conversation import is_crisis
    assert is_crisis("i want to kill myself") is True
    assert is_crisis("i dont want to live anymore") is True
    assert is_crisis("i feel a bit sad today") is False


# ── regression: Hindi/Hinglish forms of address must not force substance ──────
@pytest.mark.parametrize("text,expected", [
    ("thanks bhai",        Intent.GRATITUDE),
    ("thank you yaar",     Intent.GRATITUDE),
    ("dhanyavad prabhu",   Intent.GRATITUDE),
    ("hi bhai",            Intent.GREETING),
    ("namaste ji",         Intent.GREETING),
    ("hello kanha",        Intent.GREETING),
    ("ok yaar",            Intent.SMALLTALK),
    ("bye dost",           Intent.FAREWELL),
    ("thanks boss",        Intent.GRATITUDE),
])
def test_address_terms_do_not_make_a_message_substantive(text, expected):
    """Found live: "thanks bhai" was classified substantive and drew a verse,
    because `bhai` belonged to no vocabulary."""
    assert classify_intent(text) is expected
    assert should_retrieve(text) is False


def test_address_terms_still_signal_hinglish():
    """`bhai` must stay a language marker even though it carries no intent."""
    assert detect_language("thanks bhai") is Language.HINGLISH
