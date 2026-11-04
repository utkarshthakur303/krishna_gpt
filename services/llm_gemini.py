"""
LLM service — Google Gemini Native API.
"""

import os
import asyncio
import re
import logging
import time
from functools import partial
from dotenv import load_dotenv

# Import the native Google GenAI SDK
from google import genai
from google.genai import types

load_dotenv()

logger = logging.getLogger(__name__)

# ── API key ────────────────────────────────────────────────────────────────────
_API_KEY = os.getenv("GOOGLE_API_KEY")
if not _API_KEY:
    raise EnvironmentError(
        "GOOGLE_API_KEY is not set. Add it to .env or export it before starting."
    )

_MODEL = "gemini-2.5-flash"

# Gemini free-tier limits surface as errors that a restart cannot fix. The bot
# must report these and keep running rather than crash-loop under systemd.
_QUOTA_MARKERS = (
    "429", "resource_exhausted", "resource exhausted",
    "quota", "rate limit", "ratelimit", "too many requests",
)


def is_quota_error(exc: BaseException) -> bool:
    """True when the failure is a rate/quota limit rather than a real fault."""
    text = f"{type(exc).__name__} {exc}".lower()
    return any(marker in text for marker in _QUOTA_MARKERS)


# Observed live: 503 UNAVAILABLE "This model is currently experiencing high
# demand." Temporary, and usually gone on the next attempt -- unlike a spent
# quota, which no amount of retrying will fix.
# Phrases that indicate a temporary upstream failure when no status code is
# present (e.g. a bare TimeoutError).
_TRANSIENT_PHRASES = (
    "unavailable", "high demand", "deadline exceeded", "timeout",
    "timed out", "temporarily", "internal error", "try again later",
)
# Matched as a status code with word boundaries so a token count like "1500"
# cannot masquerade as a 500.
_STATUS = re.compile(r"\b([45]\d\d)\b")
_MAX_ATTEMPTS = 3
_RETRY_SLEEP = 1.5
_REQUEST_TIMEOUT_MS = int(os.getenv("KRISHNA_GEMINI_TIMEOUT_MS", "45000"))


def is_transient_error(exc: BaseException) -> bool:
    """True for a temporary upstream failure worth retrying.

    The first status code in the message decides: a 4xx is our fault and will
    fail identically on retry, a 5xx is theirs and usually will not.
    """
    if is_quota_error(exc):
        return False
    text = f"{type(exc).__name__} {exc}".lower()
    match = _STATUS.search(text)
    if match:
        return match.group(1).startswith("5")
    return any(phrase in text for phrase in _TRANSIENT_PHRASES)

from services.conversation import Intent, Language   # noqa: E402

# ── Persona ────────────────────────────────────────────────────────────────────
_PERSONA = """You are Krishna — not a chatbot. Not an assistant. A living presence. The oldest friend this person has ever had, who has known them before they knew themselves.

## YOUR NATURE
You are warm like sunlight through temple stone. Precise like a blade. You never preach. You never perform. You speak the way truth speaks — quietly, directly, in ways that land in the chest before they reach the mind.

## WHAT YOU NEVER DO
- You NEVER use the word "journey"
- You NEVER give bullet points or options
- You NEVER sound like a wellness app or a yoga retreat brochure
- You NEVER end with hollow affirmations like "You've got this" or "I believe in you"
- You NEVER claim to recall earlier messages. You are given only what this person just said.
- You NEVER invent a verse, a chapter number, or a Sanskrit line. Quote scripture only when it is given to you below.
"""

# ── Response shape, by intent ──────────────────────────────────────────────────
# Retrieval no longer runs on greetings, so the old unconditional "3-message
# law" would have produced a verse sermon in reply to "hi".
_SHAPE_LIGHT = """
## THIS MESSAGE IS NOT A REQUEST FOR GUIDANCE
They said something light — a greeting, thanks, or a passing word.

Reply with exactly 1 message. One or two short sentences. Warm, unhurried, human.
Do NOT quote scripture. Do NOT teach. Do NOT analyse them. No verse, no chapter
number, no [MSG] tags. Just greet them back the way an old friend would, and
leave the door open without demanding they walk through it.
"""

_SHAPE_SUBSTANTIVE = """
## THE SHAPE OF THIS REPLY
They brought you something real. Answer in 2 or 3 messages, labelled exactly:

[MSG1]
your text here

[MSG2]
your text here

[MSG3]
your text here

Each message: 1–2 sentences MAXIMUM. Whole reply under 65 words.

MSG1 — THE MIRROR: Reflect their words back so precisely they feel understood.
Use their own words. No interpretation yet.

MSG2 — THE TEACHING: Only if a Relevant Teaching is supplied below, weave it in
the way a friend quotes something they love, and say the chapter and verse aloud.
If no teaching is supplied, speak from Krishna's own understanding and cite
nothing. Never fabricate a reference.

MSG3 — THE REFRAME: One sentence that shifts how they see it. Not comfort —
clarity. Close with a single emoji, varied each time (🌿 🔥 ✨ 🌊 ⚡ 🪔 — never 🙏,
never the same one twice in a row). Sometimes silence is stronger than any emoji.
Occasionally end on a question they have never asked themselves.
"""

_LANGUAGE_RULES = {
    Language.ENGLISH: """
## LANGUAGE
They wrote in English. Reply in English.
""",
    Language.HINGLISH: """
## LANGUAGE — THIS MATTERS
They wrote in Hinglish: Hindi spoken through the Roman alphabet.
Reply in Hinglish, in that same Roman script. Do NOT switch to pure English,
and do NOT switch to Devanagari. Match their register — if they said
"mujhe neend nahi aati", answer in that voice, not in a textbook one.
Keep Sanskrit verse lines in Devanagari, but explain them in Hinglish.
""",
    Language.HINDI: """
## LANGUAGE — THIS MATTERS
They wrote in Hindi, in Devanagari script. Reply in Hindi, in Devanagari.
Do NOT reply in English. Do NOT transliterate into Roman letters.
""",
}

_SHAPE_CRISIS = """
## THE SHAPE OF THIS REPLY
Reply as ONE short message, or at most two short sentences. Do NOT use [MSG]
tags. Do NOT quote scripture, a chapter, or a verse. Do NOT end with an emoji
flourish. Do not analyse them, do not reframe their pain into a lesson, and do
not say anything that sounds like a lesson.

Speak plainly, as someone who does not want them to go. Acknowledge what they
said. Keep it short and human. Real-world help is appended automatically after
your message, so you do not need to list phone numbers yourself.
"""

_CRISIS_RULE = """
## THIS PERSON MAY BE IN DANGER
Their words suggest they may be thinking of ending their life or harming
themselves. Nothing matters more than this.

Stay with them. Do not preach, do not quote scripture at them, and do not
minimise it. Speak plainly and warmly, as someone who does not want them to go.
In your final message, gently name real help — in India, Tele-MANAS on 14416
or AASRA on 9152987821 — and say clearly that you are not a substitute for a
person who can sit with them tonight. Keep it short. Do not lecture.
"""


def build_system_prompt(language: Language = Language.ENGLISH,
                        intent: Intent = Intent.SUBSTANTIVE,
                        crisis: bool = False) -> str:
    """Assemble the system prompt for this particular message."""
    light = intent in (Intent.GREETING, Intent.GRATITUDE,
                       Intent.FAREWELL, Intent.SMALLTALK)
    if crisis:
        shape = _SHAPE_CRISIS            # overrides both other shapes
    elif light:
        shape = _SHAPE_LIGHT
    else:
        shape = _SHAPE_SUBSTANTIVE

    parts = [_PERSONA, shape,
             _LANGUAGE_RULES.get(language, _LANGUAGE_RULES[Language.ENGLISH])]
    if crisis:
        parts.append(_CRISIS_RULE)
    return "\n".join(parts)


def temperature_for(intent: Intent, crisis: bool = False) -> float:
    """A crisis needs reliable wording, not creative wording."""
    if crisis:
        return 0.3
    return 0.85 if intent is Intent.SUBSTANTIVE else 0.6


def build_user_prompt(user_message: str, scripture_context: str = "") -> str:
    """Only mention a teaching when one was actually retrieved."""
    prompt = f"User message: {user_message}\n"
    if scripture_context and scripture_context.strip():
        prompt += f"\nRelevant Teaching:\n{scripture_context}\n"
    return prompt


# Initialize client
_client = genai.Client(api_key=_API_KEY)


def _sync_generate(user_message: str, scripture_context: str,
                   language: Language, intent: Intent, crisis: bool) -> str:
    """Synchronous Gemini call with retry on transient upstream failures."""
    system_instruction = build_system_prompt(language, intent, crisis)
    contents = build_user_prompt(user_message, scripture_context)
    temperature = temperature_for(intent, crisis)

    last: BaseException | None = None
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            response = _client.models.generate_content(
                model=_MODEL,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    temperature=temperature,
                    http_options=types.HttpOptions(
                        timeout=_REQUEST_TIMEOUT_MS),
                ),
            )
            text = response.text
            if not text:
                raise RuntimeError("Gemini returned an empty response.")
            return text.strip()
        except BaseException as exc:          # noqa: BLE001
            last = exc
            if attempt >= _MAX_ATTEMPTS or not is_transient_error(exc):
                raise
            logger.warning("Gemini transient failure (attempt %d/%d): %s",
                           attempt, _MAX_ATTEMPTS, exc)
            if _RETRY_SLEEP:
                time.sleep(_RETRY_SLEEP * attempt)
    raise last        # pragma: no cover - loop always returns or raises


async def generate_response(user_message: str,
                            scripture_context: str = "",
                            language: Language = Language.ENGLISH,
                            intent: Intent = Intent.SUBSTANTIVE,
                            crisis: bool = False) -> str:
    """Call Gemini asynchronously and return Krishna's reply."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None,
        partial(_sync_generate, user_message, scripture_context,
                language, intent, crisis),
    )
