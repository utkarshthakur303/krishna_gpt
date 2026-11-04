"""Task 8 Step 1 — a heartbeat proving the event loop, not just the process."""
import asyncio, os, sys, pathlib, importlib, time
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture
def bot(indexed_store, tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("GOOGLE_API_KEY", "k")
    monkeypatch.setenv("KRISHNA_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("KRISHNA_HEARTBEAT_SECONDS", "1")
    import telegram_bot as tb
    importlib.reload(tb)
    return tb


async def test_heartbeat_file_is_written_and_advances(bot, tmp_path):
    hb = tmp_path / "heartbeat"
    task = asyncio.create_task(bot.heartbeat_loop())
    try:
        await asyncio.sleep(0.3)
        assert hb.exists(), "heartbeat file should appear immediately"
        first = hb.read_text().strip()
        assert first, "heartbeat must contain a timestamp"
        await asyncio.sleep(1.2)
        assert hb.read_text().strip() != first, "heartbeat must advance"
    finally:
        task.cancel()


async def test_heartbeat_survives_a_write_failure(bot, tmp_path, monkeypatch):
    """A full or read-only disk must not kill the bot's event loop."""
    calls = {"n": 0}
    real = pathlib.Path.write_text

    def flaky(self, *a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("disk full")
        return real(self, *a, **k)

    monkeypatch.setattr(pathlib.Path, "write_text", flaky)
    task = asyncio.create_task(bot.heartbeat_loop())
    try:
        await asyncio.sleep(1.5)
        assert not task.done(), "heartbeat loop must survive a write error"
        assert calls["n"] >= 2, "it must keep trying after a failure"
    finally:
        task.cancel()
