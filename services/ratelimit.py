"""
Request limiting for the public Telegram bot.

The bot answers anyone who finds it, and every answer costs a Gemini call on a
free-tier key. Two independent limits apply: a global daily budget that protects
the key's quota, and a short per-user window that stops one person exhausting
that budget alone.

State is a small JSON file so the budget survives restarts. It fails open: a
missing or corrupt file must never take the bot down.
"""

import json
import logging
import os
import time
import datetime as dt
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_DAILY_CAP = 200
DEFAULT_PER_USER_PER_MIN = 4


def _today() -> str:
    return dt.datetime.now(dt.timezone.utc).date().isoformat()


class RateLimiter:
    def __init__(self, state_path, daily_cap: int = DEFAULT_DAILY_CAP,
                 per_user_per_min: int = DEFAULT_PER_USER_PER_MIN):
        self.state_path = Path(state_path)
        self.daily_cap = daily_cap
        self.per_user_per_min = per_user_per_min
        self._recent: dict[int, list[float]] = {}
        self._state = self._load()

    # ── persistence ────────────────────────────────────────────────────────────
    def _load(self) -> dict:
        try:
            with self.state_path.open(encoding="utf-8") as f:
                state = json.load(f)
            if not isinstance(state, dict) or "date" not in state:
                raise ValueError("unexpected shape")
            # Validate the TYPE, not just presence: a null or string count got
            # through and then raised TypeError on every single message until
            # UTC midnight, which is the opposite of failing open.
            count = state.get("count", 0)
            if isinstance(count, bool) or not isinstance(count, int):
                logger.warning("rate-limit count was %r; resetting to 0", count)
                count = 0
            if count < 0:
                count = 0
            state["count"] = count
            if not isinstance(state.get("date"), str):
                raise ValueError("bad date")
            return state
        except FileNotFoundError:
            return {"date": _today(), "count": 0}
        except Exception as exc:
            # Fail open — a corrupt budget file must not silence the bot.
            logger.warning("rate-limit state unreadable (%s); starting fresh", exc)
            return {"date": _today(), "count": 0}

    def _save(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(f".{os.getpid()}.tmp")
            with tmp.open("w", encoding="utf-8") as f:
                json.dump(self._state, f)
            tmp.replace(self.state_path)
        except Exception as exc:
            logger.warning("could not persist rate-limit state: %s", exc)

    def _roll_day(self) -> None:
        if self._state.get("date") != _today():
            self._state = {"date": _today(), "count": 0}
            self._save()

    # ── public interface ───────────────────────────────────────────────────────
    def check(self, user_id: int) -> tuple[bool, str]:
        """Return ``(allowed, reason)``. ``reason`` is empty when allowed."""
        self._roll_day()

        if self._state["count"] >= self.daily_cap:
            return False, "daily budget reached"

        window = [t for t in self._recent.get(user_id, [])
                  if t > time.monotonic() - 60]
        self._recent[user_id] = window
        if len(window) >= self.per_user_per_min:
            return False, "too many messages in a minute"

        return True, ""

    def record(self, user_id: int) -> None:
        """Count one served request against both limits."""
        self._roll_day()
        self._state["count"] = self._state.get("count", 0) + 1
        self._recent.setdefault(user_id, []).append(time.monotonic())
        self._save()

    @property
    def remaining_today(self) -> int:
        self._roll_day()
        return max(0, self.daily_cap - self._state.get("count", 0))
