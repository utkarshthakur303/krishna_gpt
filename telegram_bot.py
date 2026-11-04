"""
Telegram Bot — Krishna GPT
Connects Telegram users directly to the Krishna GPT pipeline
(ChromaDB retrieval + Gemini LLM) without going through the HTTP API.
"""

import os
import asyncio
import logging
import datetime as dt
import re

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# ── Load env vars ──────────────────────────────────────────────────────────────
load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), "..", ".env"))

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
if not TELEGRAM_BOT_TOKEN:
    raise EnvironmentError(
        "TELEGRAM_BOT_TOKEN is not set. Add it to .env before starting."
    )

# ── Logging ────────────────────────────────────────────────────────────────────
logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ── Import Krishna GPT services ────────────────────────────────────────────────
# These are imported after load_dotenv so GOOGLE_API_KEY is already in env
from pathlib import Path                             # noqa: E402

from services.retrieval import get_relevant_passages  # noqa: E402
from services.llm_gemini import generate_response, is_quota_error  # noqa: E402
from services.ratelimit import RateLimiter            # noqa: E402
from services.conversation import (                   # noqa: E402
    classify_intent, detect_language, should_retrieve, is_crisis,
    CRISIS_HELP_TEXT,
)

# ── Request limiting ───────────────────────────────────────────────────────────
# The bot is public: anyone who finds it spends the same free-tier Gemini quota.
_STATE_DIR = Path(os.getenv("KRISHNA_STATE_DIR",
                            Path(__file__).resolve().parent / ".state"))
_LIMITER = RateLimiter(
    _STATE_DIR / "ratelimit.json",
    daily_cap=int(os.getenv("KRISHNA_DAILY_CAP", "200")),
    per_user_per_min=int(os.getenv("KRISHNA_PER_USER_PER_MIN", "4")),
)

_RESTING = (
    "\U0001FA94 Krishna is resting now \u2014 today's words are spent.\n\n"
    "Return tomorrow, dear one, and I shall be here."
)
_SLOW_DOWN = "\U0001F33F Breathe with me a moment, dear one. Then speak again."

_DIFFICULTY = ("\U0001F64F Forgive me, dear one \u2014 I encountered a difficulty. "
               "Please try again in a moment.")

# A per-minute rate limit and a spent daily quota both arrive as HTTP 429, but
# telling someone the day is over when the limit clears in 60 seconds is simply
# wrong.
_PER_MINUTE_MARKERS = ("per minute", "perminute", "requests per minute",
                       "rpm", "retry in", "retrydelay", "retry_delay")


def _rest_message(exc: BaseException) -> str:
    text = f"{exc}".lower()
    if any(m in text for m in _PER_MINUTE_MARKERS):
        return _SLOW_DOWN
    return _RESTING

# ── Heartbeat ──────────────────────────────────────────────────────────────────
# An off-box watchdog reads this file. It is written from inside the event loop
# on purpose: a live process with a wedged loop would still answer nobody.
_HEARTBEAT_PATH = _STATE_DIR / "heartbeat"
_HEARTBEAT_SECONDS = int(os.getenv("KRISHNA_HEARTBEAT_SECONDS", "60"))


async def heartbeat_loop() -> None:
    """Write a UTC timestamp every interval, forever. Never fatal."""
    while True:
        try:
            _STATE_DIR.mkdir(parents=True, exist_ok=True)
            _HEARTBEAT_PATH.write_text(
                dt.datetime.now(dt.timezone.utc).isoformat()
            )
        except Exception as exc:
            logger.warning("heartbeat write failed: %s", exc)
        await asyncio.sleep(_HEARTBEAT_SECONDS)


_HEARTBEAT_TASK = None


async def _post_init(application) -> None:
    # Own the task directly: Application.create_task before the app is running
    # warns that it will not be awaited, and this loop runs until cancelled.
    global _HEARTBEAT_TASK
    _HEARTBEAT_TASK = asyncio.create_task(heartbeat_loop())


async def _post_shutdown(application) -> None:
    if _HEARTBEAT_TASK is not None:
        _HEARTBEAT_TASK.cancel()



# ── Handlers ───────────────────────────────────────────────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send a welcome message when the user sends /start."""
    await update.message.reply_text(
        "🙏 Jai Shri Krishna!\n\n"
        "I am Krishna GPT — here to offer you wisdom, comfort, and guidance "
        "from the Bhagavad Gita.\n\n"
        "Share what is on your heart, dear one, and I shall respond. 🌸"
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send a help message when the user sends /help."""
    await update.message.reply_text(
        "Simply type your question or share what you are feeling.\n\n"
        "I will draw upon the wisdom of the Bhagavad Gita and respond "
        "as Shri Krishna — with warmth, care, and guidance. 🙏\n\n"
        "Commands:\n"
        "/start — Welcome message\n"
        "/help  — This message"
    )


TELEGRAM_LIMIT = 4096
_STAGGER_SECONDS = 2.5

# Tolerant of markdown bold, stray spaces, lowercase, and a missing number --
# all shapes Gemini actually emits. Previously a near-miss leaked the literal
# string "[MSG2]" to the user, or silently dropped the preamble.
_MSG_TAG = re.compile(r"\**\[\s*MSG\s*\d*\s*\]\**", re.IGNORECASE)


def _chunk(text: str, limit: int = TELEGRAM_LIMIT) -> list[str]:
    """Split on a boundary Telegram will accept; never lose characters."""
    out: list[str] = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut <= 0:
            cut = text.rfind(" ", 0, limit)
        if cut <= 0:
            cut = limit
        out.append(text[:cut].strip())
        text = text[cut:].strip()
    if text.strip():
        out.append(text.strip())
    return out


def split_messages(raw: str) -> list[str]:
    """Turn the model's reply into messages that are safe to send."""
    if not raw or not raw.strip():
        return []
    pieces = [piece.strip() for piece in _MSG_TAG.split(raw)]
    messages: list[str] = []
    for piece in pieces:
        if piece:
            messages.extend(_chunk(piece))
    return messages


async def _send_all(message, parts: list[str], chat_action) -> None:
    """Send each part, staggered. A failure part-way must not lose the rest."""
    for index, part in enumerate(parts):
        if index:
            try:
                await chat_action()
            except Exception:
                pass
            if _STAGGER_SECONDS:
                await asyncio.sleep(_STAGGER_SECONDS)
        await message.reply_text(part)


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle any text message: classify, retrieve if warranted, reply."""
    # PTB dispatches on effective_message, so update.message is None for an
    # edited message or a channel post. Reading .text blindly raised
    # AttributeError and the user got silence.
    message = update.effective_message
    if message is None or not (message.text or "").strip():
        return
    user_message = message.text.strip()
    user_id = update.effective_user.id if update.effective_user else 0

    # Everything below is inside the guard: a limiter fault must not take the
    # bot down for the rest of the UTC day.
    try:
        allowed, reason = _LIMITER.check(user_id)
    except Exception as exc:
        logger.warning("rate-limit check failed, allowing through: %s", exc)
        allowed, reason = True, ""

    if not allowed:
        logger.info("rate-limited user=%s reason=%s", user_id, reason)
        try:
            await message.reply_text(
                _RESTING if "daily" in reason else _SLOW_DOWN)
        except Exception as exc:
            logger.warning("could not deliver limit notice: %s", exc)
        return

    intent = classify_intent(user_message)
    language = detect_language(user_message)
    crisis = is_crisis(user_message)
    logger.info("user=%s intent=%s language=%s crisis=%s",
                user_id, intent.value, language.value, crisis)

    async def _typing():
        await context.bot.send_chat_action(
            chat_id=update.effective_chat.id, action="typing")

    try:
        await _typing()
    except Exception as exc:
        logger.warning("Could not send typing indicator: %s", exc)

    generated = False
    try:
        scripture_context = ""
        if should_retrieve(user_message):
            scripture_context = get_relevant_passages(user_message, k=1)

        reply = await generate_response(
            user_message, scripture_context,
            language=language, intent=intent, crisis=crisis,
        )
        generated = True

        parts = split_messages(reply)
        if not parts:
            logger.warning("model produced no sendable text for user=%s", user_id)
            parts = [_DIFFICULTY]
        await _send_all(message, parts, _typing)

    except Exception as exc:
        if is_quota_error(exc):
            logger.warning("Gemini quota/rate limit reached: %s", exc)
            await _safe_reply(message, _rest_message(exc))
        else:
            logger.error("Error generating response: %s", exc, exc_info=True)
            await _safe_reply(message, _DIFFICULTY)
    finally:
        # The helpline lives in CODE, not only in the prompt: Gemini's safety
        # filter blocks suicidal content, so the one user who must not be
        # failed is the one most likely to get an apology instead.
        if crisis:
            await _safe_reply(message, CRISIS_HELP_TEXT)
        # Gemini was already paid for once generation succeeded, even if a
        # later send failed, so charge it.
        if generated:
            try:
                _LIMITER.record(user_id)
            except Exception as exc:
                logger.warning("could not record request: %s", exc)


async def _safe_reply(message, text: str) -> None:
    """Deliver text, swallowing transport errors so cleanup always completes."""
    try:
        await message.reply_text(text)
    except Exception as exc:
        logger.warning("could not deliver message: %s", exc)


# ── Main ───────────────────────────────────────────────────────────────────────

def main() -> None:
    """Start the bot using long-polling."""
    app = (Application.builder()
           .token(TELEGRAM_BOT_TOKEN)
           # Default is max_concurrent_updates=1, so a single slow Gemini call
           # blocks every other user. Bounded at 4: enough that one hang does
           # not stall the bot, small enough that the daily budget cannot
           # overshoot by much between check() and record().
           .concurrent_updates(4)
           .post_init(_post_init)
           .post_shutdown(_post_shutdown)
           .build())

    async def _on_error(update, context) -> None:
        logger.error("unhandled error while processing an update: %s",
                     context.error, exc_info=context.error)

    app.add_error_handler(_on_error)
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    logger.info("Krishna GPT Telegram Bot is starting… 🚀")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
