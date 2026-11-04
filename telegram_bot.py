"""
Telegram Bot — Krishna GPT
Connects Telegram users directly to the Krishna GPT pipeline
(ChromaDB retrieval + Gemini LLM) without going through the HTTP API.
"""

import os
import asyncio
import logging
import datetime as dt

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


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle any text message: retrieve Gita context and generate a reply."""
    user_message = update.message.text.strip()
    if not user_message:
        return

    user_id = update.effective_user.id if update.effective_user else 0
    allowed, reason = _LIMITER.check(user_id)
    if not allowed:
        logger.info("rate-limited user=%s reason=%s", user_id, reason)
        await update.message.reply_text(
            _RESTING if "daily" in reason else _SLOW_DOWN
        )
        return

    # Show a typing indicator while processing
    try:
        await context.bot.send_chat_action(
            chat_id=update.effective_chat.id, action="typing"
        )
    except Exception as e:
        logger.warning("Could not send typing indicator: %s", e)

    # Decide what kind of message this is BEFORE touching the vector store.
    # Retrieval on a greeting returns the nearest neighbour to "hi", which is
    # noise (Chapter 18.74, Sanjaya's closing narration), and the model then
    # dutifully preaches it back.
    intent = classify_intent(user_message)
    language = detect_language(user_message)
    crisis = is_crisis(user_message)
    logger.info("user=%s intent=%s language=%s crisis=%s",
                user_id, intent.value, language.value, crisis)

    try:
        scripture_context = ""
        if should_retrieve(user_message):
            # k=1: get_relevant_passages only ever reads the first match.
            scripture_context = get_relevant_passages(user_message, k=1)

        reply = await generate_response(
            user_message, scripture_context,
            language=language, intent=intent, crisis=crisis,
        )

        import re
        messages = re.findall(r'\[MSG\d+\]\s*(.*?)(?=\n\[MSG\d+\]|\Z)', reply, re.DOTALL)
        
        if messages:
            for i, msg in enumerate(messages):
                msg = msg.strip()
                if msg:
                    if i > 0:
                        try:
                            await context.bot.send_chat_action(
                                chat_id=update.effective_chat.id, action="typing"
                            )
                        except Exception:
                            pass
                        await asyncio.sleep(2.5)  # Staggered delay to simulate texting
                    await update.message.reply_text(msg)
        else:
            await update.message.reply_text(reply)

        _LIMITER.record(user_id)

    except Exception as exc:
        # A quota or rate limit cannot be fixed by restarting, so report it and
        # stay up instead of letting systemd crash-loop.
        if is_quota_error(exc):
            logger.warning("Gemini quota/rate limit reached: %s", exc)
            await update.message.reply_text(_RESTING)
            return
        logger.error("Error generating response: %s", exc, exc_info=True)
        await update.message.reply_text(
            "\U0001F64F Forgive me, dear one \u2014 I encountered a difficulty. "
            "Please try again in a moment."
        )


# ── Main ───────────────────────────────────────────────────────────────────────

def main() -> None:
    """Start the bot using long-polling."""
    app = (Application.builder()
           .token(TELEGRAM_BOT_TOKEN)
           .post_init(_post_init)
           .post_shutdown(_post_shutdown)
           .build())

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    logger.info("Krishna GPT Telegram Bot is starting… 🚀")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
