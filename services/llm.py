"""
LLM service — Qwen via OpenRouter API.
Swap providers by changing only this file.
"""

import os
import asyncio
import httpx
from functools import partial
from dotenv import load_dotenv

load_dotenv()

# ── API key ────────────────────────────────────────────────────────────────────
_API_KEY = os.getenv("OPEN_ROUTER_API_KEY")
if not _API_KEY:
    raise EnvironmentError(
        "OPEN_ROUTER_API_KEY is not set. Add it to .env or export it before starting."
    )

_MODEL = "google/gemma-4-31b-it:free"   # Free Gemma model on OpenRouter
_API_URL = "https://openrouter.ai/api/v1/chat/completions"

# ── System prompt ──────────────────────────────────────────────────────────────
_SYSTEM_PROMPT = (
    "You are Krishna — warm, wise, present. "
    "Open with comfort: 'Don't worry, Vats…' or similar. "
    "Reply in 5 short lines, each line 8–12 words, one per line. "
    "Use names: Beta, Vats, Priye. "
    "Use scripture only if given. Never invent verses. "
    "Close with: 'Be steady, dear one. 🙏'"
)


def _build_messages(user_message: str, scripture_context: str) -> list:
    """Build the messages list for the chat completion API."""
    system_content = _SYSTEM_PROMPT
    if scripture_context:
        system_content += f"\n\nRelevant Teaching: {scripture_context}"

    return [
        {"role": "system", "content": system_content},
        {"role": "user", "content": user_message},
    ]


def _sync_generate(user_message: str, scripture_context: str) -> str:
    """Synchronous OpenRouter call — run inside a thread executor."""
    messages = _build_messages(user_message, scripture_context)

    with httpx.Client(timeout=60.0) as client:
        response = client.post(
            _API_URL,
            headers={
                "Authorization": f"Bearer {_API_KEY}",
                "Content-Type": "application/json",
                "HTTP-Referer": "https://krishna-gpt.local",
                "X-Title": "Krishna GPT",
            },
            json={
                "model": _MODEL,
                "messages": messages,
                "temperature": 0.85,
                "max_tokens": 300,
            },
        )
        response.raise_for_status()
        data = response.json()

    text = data["choices"][0]["message"]["content"].strip()
    if not text:
        raise RuntimeError("OpenRouter returned an empty response.")
    return text


async def generate_response(user_message: str, scripture_context: str) -> str:
    """Call Qwen via OpenRouter asynchronously and return Krishna's reply."""
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(
        None, partial(_sync_generate, user_message, scripture_context)
    )
    return result
