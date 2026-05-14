"""
Telegram Bot — Krishna GPT
Connects Telegram users directly to the Krishna GPT pipeline
(ChromaDB retrieval + Gemini LLM) without going through the HTTP API.
"""

import os
import asyncio
import logging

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
from services.retrieval import get_relevant_passages  # noqa: E402
from services.llm_gemini import generate_response     # noqa: E402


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

    # Show a typing indicator while processing
    try:
        await context.bot.send_chat_action(
            chat_id=update.effective_chat.id, action="typing"
        )
    except Exception as e:
        logger.warning("Could not send typing indicator: %s", e)

    try:
        # 1. Retrieve relevant Gita passages via ChromaDB
        scripture_context = get_relevant_passages(user_message, k=2)

        # 2. Generate Krishna's response via Gemini
        reply = await generate_response(user_message, scripture_context)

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

    except Exception as exc:
        logger.error("Error generating response: %s", exc, exc_info=True)
        await update.message.reply_text(
            "🙏 Forgive me, dear one — I encountered a difficulty. "
            "Please try again in a moment."
        )


# ── Main ───────────────────────────────────────────────────────────────────────

def main() -> None:
    """Start the bot using long-polling."""
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    logger.info("Krishna GPT Telegram Bot is starting… 🚀")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
