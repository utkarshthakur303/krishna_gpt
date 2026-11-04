"""Task 2 — secrets must come from the process environment under systemd."""
import os, sys, subprocess, pathlib, textwrap

ROOT = pathlib.Path(__file__).resolve().parent.parent
PY_BIN = str(ROOT / "venv" / "bin" / "python")


def _run_import(env_extra, cwd):
    """Import telegram_bot in a clean subprocess and report the token it saw."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        # point at the already-built index so import stays fast
        "KRISHNA_CHROMA_DIR": os.environ["KRISHNA_CHROMA_DIR"],
    }
    env.update(env_extra)
    code = textwrap.dedent("""
        import sys; sys.path.insert(0, %r)
        import telegram_bot
        print("TOKEN=" + (telegram_bot.TELEGRAM_BOT_TOKEN or ""))
    """ % str(ROOT))
    return subprocess.run([PY_BIN, "-c", code], env=env, cwd=cwd,
                          capture_output=True, text=True, timeout=600)


def test_token_comes_from_process_env(indexed_store):
    """systemd supplies secrets as environment variables."""
    r = _run_import({"TELEGRAM_BOT_TOKEN": "from-systemd",
                     "GOOGLE_API_KEY": "k"}, cwd=ROOT)
    assert "TOKEN=from-systemd" in r.stdout, r.stderr[-800:]


def test_import_survives_missing_dotenv(indexed_store, tmp_path):
    """On the server there is no ../.env. A missing file must not be fatal,
    and must not stop the process env from being used."""
    shim = tmp_path / "app"
    shim.mkdir()
    for name in ("telegram_bot.py", "bhagavad-gita.json"):
        (shim / name).symlink_to(ROOT / name)
    for name in ("services", "models", "routes"):
        (shim / name).symlink_to(ROOT / name)

    env = {
        "PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", ""),
        "KRISHNA_CHROMA_DIR": os.environ["KRISHNA_CHROMA_DIR"],
        "TELEGRAM_BOT_TOKEN": "no-dotenv-here", "GOOGLE_API_KEY": "k",
    }
    code = textwrap.dedent("""
        import sys; sys.path.insert(0, %r)
        import telegram_bot
        print("TOKEN=" + (telegram_bot.TELEGRAM_BOT_TOKEN or ""))
    """ % str(shim))
    r = subprocess.run([PY_BIN, "-c", code], env=env, cwd=str(shim),
                       capture_output=True, text=True, timeout=600)
    assert not (shim.parent / ".env").exists(), "fixture: no ../.env present"
    assert "TOKEN=no-dotenv-here" in r.stdout, r.stderr[-800:]
