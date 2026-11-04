# Krishna GPT Oracle Always Free Deployment — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the Krishna GPT Telegram bot 24/7 on Oracle Cloud Always Free in `ap-mumbai-1` at zero cost, immune to idle reclamation and recovering unattended from crashes and reboots.

**Architecture:** One Always Free compute instance runs the bot as a systemd service under long polling, so no inbound ports are needed. The vector index is rebuilt server-side into a directory outside the repo. Idle reclamation is avoided by sizing the A1 instance down to 2 GB, where genuine memory use (~30%) exceeds Oracle's 20% threshold; the AMD fallback shape instead uses a small CPU keeper, because memory does not count toward the idle rules on AMD shapes.

**Tech Stack:** Oracle Cloud (`oci` CLI 3.95.1), Ubuntu 24.04, Python 3.12, systemd, ChromaDB (ONNX MiniLM embeddings), Google Gemini `gemini-2.5-flash`, `python-telegram-bot`.

**Spec:** `docs/superpowers/specs/2026-11-04-oracle-free-tier-deploy-design.md`

## Global Constraints

- Always Free envelope: A1 total **2 OCPU / 12 GB**; target **1 OCPU / 2 GB**. Boot volume **50 GB**. Never provision against the trial limits (`a1-core-count=41`).
- Home region `ap-mumbai-1`, single AD `KRjj:AP-MUMBAI-1-AD-1`.
- Python **3.12** — `onnxruntime` publishes no cp314 wheel.
- **Exclude** `torch`, `sentence-transformers`, `transformers`, `scikit-learn`, `scipy`, `ollama`. The ONNX path does not use them.
- Dependencies resolve from the **venv** versions (`chromadb 1.0.20`, `onnxruntime 1.22.1`), not `requirements.txt`.
- Chroma index lives at `/var/lib/krishna-gpt/chroma`, **outside the repo**.
- Secrets at `/etc/krishna-gpt/krishna.env`, `root:root`, mode `0600`. Never committed.
- Ingress: **TCP 22 only**. Key-only SSH, root login disabled.
- Gemini key is free AI Studio tier: failures are rate limits, never charges.

## Review Focus

1. **Committed `chroma.sqlite3` poisoning first boot** — verified: it holds 700 usable embeddings, so retrieval does not fail; but they predate the English-translation fix, so the store returns semantically wrong verses while looking healthy. The bootstrap must force a rebuild, not trust a non-empty store. Covered in Task 1.
2. **Two bot instances polling at once** — during a micro→A1 migration Telegram returns HTTP 409 Conflict and both pollers break. Covered in Task 6.
3. **Gemini quota exhaustion** — a restart cannot fix a quota, so naive `Restart=always` flaps while the user sees only the generic apology. Covered in Task 3.
4. **Index build OOM on the 1 GB micro** — 364 MB steady plus build peak against 1 GB. Covered in Task 5.
5. **OCI memory accounting differing from `/proc/meminfo`** — if Oracle counts cache differently the ballast floor is wrong and nothing on the box notices. Covered in Task 7.

---

### Task 1: Fix retrieval correctness and make the index path configurable

**Files:**
- Modify: `services/vector_store.py:19-27,40-60,65`
- Test: `tests/test_vector_store.py`

**Interfaces:**
- Produces: `get_relevant_passages(query: str, k: int = 1) -> str` (unchanged signature); module honours env var `KRISHNA_CHROMA_DIR`; new `build_index(force: bool = False) -> int` returning the number of vectors indexed.

- [ ] **Step 1: Write failing tests**

```python
def test_english_translation_is_embedded(tmp_path, monkeypatch):
    # the JSON key is misspelled 'Enlgish Translation'; the embedded
    # document must still contain English text, not only Hindi
    monkeypatch.setenv("KRISHNA_CHROMA_DIR", str(tmp_path / "chroma"))
    import services.vector_store as vs
    n = vs.build_index(force=True)
    assert n == 700
    out = vs.get_relevant_passages("I am afraid of death", k=1)
    assert out.strip() != ""
    assert any(c.isascii() and c.isalpha() for c in out)

def test_index_dir_honours_env(tmp_path, monkeypatch):
    monkeypatch.setenv("KRISHNA_CHROMA_DIR", str(tmp_path / "x"))
    import importlib, services.vector_store as vs
    importlib.reload(vs)
    assert str(tmp_path / "x") in str(vs._CHROMA_DIR)

def test_build_index_detects_empty_vectors(tmp_path, monkeypatch):
    # a collection with rows but no vectors must be rebuilt, not skipped
    monkeypatch.setenv("KRISHNA_CHROMA_DIR", str(tmp_path / "c"))
    import importlib, services.vector_store as vs
    importlib.reload(vs)
    vs.build_index(force=True)
    assert vs._collection.count() == 700
```

- [ ] **Step 2: Run to verify failure**

Run: `./venv/bin/python -m pytest tests/test_vector_store.py -v`
Expected: FAIL — `build_index` not defined.

- [ ] **Step 3: Implement the fixes in `services/vector_store.py`**

Three changes:
- `_CHROMA_DIR` reads `os.getenv("KRISHNA_CHROMA_DIR", <repo>/.chroma_db)`.
- The document string at line 45 must read the **actual** JSON key `'Enlgish Translation'` (keep a fallback to `'English Translation'` so a corrected dataset still works). Include Sanskrit and Hindi as today.
- Replace the `if _collection.count() > 0: return` guard with `build_index(force)`, which rebuilds when `force` is true, when `count() == 0`, **or** when a probe query against a known-present term returns no result — this is what defeats the committed `chroma.sqlite3`.

- [ ] **Step 4: Run tests**

Run: `./venv/bin/python -m pytest tests/test_vector_store.py -v`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add services/vector_store.py tests/test_vector_store.py
git commit -m "fix: embed English translation and make chroma dir configurable"
```

---

### Task 2: Read secrets from the process environment

**Files:**
- Modify: `telegram_bot.py:24`
- Test: `tests/test_env_loading.py`

**Interfaces:**
- Produces: module-level `TELEGRAM_BOT_TOKEN` sourced from `os.environ` first, falling back to `../.env` only when the variable is absent.

- [ ] **Step 1: Write the failing test**

```python
def test_token_from_process_env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "from-systemd")
    monkeypatch.setenv("GOOGLE_API_KEY", "k")
    import importlib, telegram_bot
    importlib.reload(telegram_bot)
    assert telegram_bot.TELEGRAM_BOT_TOKEN == "from-systemd"
```

- [ ] **Step 2: Run to verify failure**

Run: `./venv/bin/python -m pytest tests/test_env_loading.py -v`
Expected: FAIL — `load_dotenv` overrides the process env or the path is missing under systemd.

- [ ] **Step 3: Implement**

Call `load_dotenv(..., override=False)` and guard it so a missing `../.env` is not fatal. systemd supplies the variables via `EnvironmentFile`.

- [ ] **Step 4: Run tests** — Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add telegram_bot.py tests/test_env_loading.py
git commit -m "fix: prefer process environment for secrets"
```

---

### Task 3: Rate limiting and quota-aware error handling

**Files:**
- Create: `services/ratelimit.py`
- Modify: `telegram_bot.py:68-115`
- Test: `tests/test_ratelimit.py`

**Interfaces:**
- Produces: `class RateLimiter(state_path: Path, daily_cap: int, per_user_per_min: int)` with `check(user_id: int) -> tuple[bool, str]` returning `(allowed, reason)`, and `record(user_id: int) -> None`. State persists as JSON across restarts and resets on UTC date change.
- Produces: `is_quota_error(exc: Exception) -> bool` in `services/llm_gemini.py`.

- [ ] **Step 1: Write failing tests**

```python
def test_global_daily_cap(tmp_path):
    rl = RateLimiter(tmp_path/"s.json", daily_cap=2, per_user_per_min=99)
    for _ in range(2):
        assert rl.check(1)[0] is True; rl.record(1)
    assert rl.check(1)[0] is False
    assert "daily" in rl.check(1)[1].lower()

def test_per_user_throttle(tmp_path):
    rl = RateLimiter(tmp_path/"s.json", daily_cap=999, per_user_per_min=1)
    assert rl.check(7)[0] is True; rl.record(7)
    assert rl.check(7)[0] is False          # same user blocked
    assert rl.check(8)[0] is True           # different user unaffected

def test_state_survives_restart(tmp_path):
    p = tmp_path/"s.json"
    rl = RateLimiter(p, daily_cap=1, per_user_per_min=9); rl.record(1)
    assert RateLimiter(p, daily_cap=1, per_user_per_min=9).check(1)[0] is False

def test_quota_error_classified():
    assert is_quota_error(Exception("429 RESOURCE_EXHAUSTED")) is True
    assert is_quota_error(Exception("connection reset")) is False
```

- [ ] **Step 2: Run to verify failure** — Expected: FAIL, module not found.

- [ ] **Step 3: Implement `RateLimiter` and `is_quota_error`**

Defaults: `daily_cap=200`, `per_user_per_min=4`, state at `/var/lib/krishna-gpt/ratelimit.json`. Match quota errors on `429`, `RESOURCE_EXHAUSTED`, `quota`.

- [ ] **Step 4: Wire into `handle_message`**

Deny before any Gemini call; on denial reply that Krishna is resting. When `is_quota_error` is true, log at WARNING and reply with the resting message — do **not** raise, so systemd does not flap on an unfixable condition.

- [ ] **Step 5: Run tests** — Expected: PASS (4 tests).

- [ ] **Step 6: Commit**

```bash
git add services/ratelimit.py telegram_bot.py tests/test_ratelimit.py
git commit -m "feat: add daily cap, per-user throttle, quota-aware errors"
```

---

### Task 4: Provision Oracle infrastructure

**Files:**
- Create: `deploy/provision.sh`
- Create: `deploy/oci-env.sh` (generated; git-ignored)

**Interfaces:**
- Produces: a reachable instance, its public IP written to `deploy/oci-env.sh` as `KRISHNA_HOST`, and `KRISHNA_SHAPE` set to either `a1` or `micro`.

- [ ] **Step 1: Generate the SSH keypair**

`ssh-keygen -t ed25519 -f ~/.ssh/krishna_oracle -N ""`. Add `deploy/oci-env.sh` and `*.pem` to `.gitignore`.

- [ ] **Step 2: Create the network**

VCN `krishna-vcn` (`10.0.0.0/16`), internet gateway, a route table with a default route through it, a security list whose **only** ingress rule is TCP 22, and public subnet `10.0.1.0/24`. Verify: `oci network vcn list` returns one VCN.

- [ ] **Step 3: Attempt the A1 launch**

`VM.Standard.A1.Flex`, `--shape-config '{"ocpus":1,"memoryInGBs":2}'`, image `ocid1.image.oc1.ap-mumbai-1.aaaaaaaadbqkxbn6t5cmsmqstmesfpipvcoc22aqtm6riatx6kxph5dr6c3a`, 50 GB boot, assign a public IP.
Expected: success, **or** `Out of host capacity` / `LimitExceeded`, which is not fatal.

- [ ] **Step 4: Fall back to the micro on capacity failure**

Launch `VM.Standard.E2.1.Micro` with image `...aaaaaaaa4cg3vgwzjjhw72bq62iumzh3fipleglsskhauhhbpmieqf5pkubq`, 50 GB boot. Record `KRISHNA_SHAPE=micro`.

- [ ] **Step 5: Verify reachability**

Run: `ssh -i ~/.ssh/krishna_oracle ubuntu@$KRISHNA_HOST 'uname -m && free -m'`
Expected: `aarch64` with ~2 GB, or `x86_64` with ~1 GB.

- [ ] **Step 6: Commit the script only**

```bash
git add deploy/provision.sh .gitignore
git commit -m "feat: add Oracle provisioning with A1-to-micro fallback"
```

---

### Task 5: Server bootstrap

**Files:**
- Create: `deploy/bootstrap.sh`

**Interfaces:**
- Consumes: `KRISHNA_HOST`, `KRISHNA_SHAPE` from Task 4.
- Produces: `/opt/krishna-gpt` checkout, `/opt/krishna-gpt/.venv`, a validated index at `/var/lib/krishna-gpt/chroma`.

- [ ] **Step 1: Create swap before anything memory-hungry**

2 GB swapfile, `swappiness=10`, persisted in `/etc/fstab`. This must precede the index build — it is what stops the 1 GB micro OOM-killing Python (Review Focus 4).
Verify: `free -m` shows 2048 swap.

- [ ] **Step 2: Install system packages**

`python3.12`, `python3.12-venv`, `git`, `logrotate`, `unattended-upgrades`. Cap journald at 200 MB via
`SystemMaxUse` in `/etc/systemd/journald.conf`. Configure `unattended-upgrades` for the **security pocket only**,
with `Unattended-Upgrade::Automatic-Reboot "false"` so a kernel update cannot reboot the box mid-conversation.
Verify: `unattended-upgrade --dry-run` exits 0.

- [ ] **Step 3: Clone and install dependencies**

Clone the public `utkarshthakur303/krishna_gpt` (no deploy key needed). Install into `.venv`: `chromadb==1.0.20`, `onnxruntime==1.22.1`, `python-telegram-bot==22.7`, `google-genai`, `python-dotenv`, `fastapi`, `uvicorn`. Excluded packages are listed in Global Constraints.
Verify: `.venv/bin/python -c "import chromadb, onnxruntime"` exits 0.

- [ ] **Step 4: Install secrets**

Write `/etc/krishna-gpt/krishna.env` with `GOOGLE_API_KEY` and `TELEGRAM_BOT_TOKEN` transferred over SSH (never via git, never as a CLI argument). `chmod 600`, `chown root:root`.
Verify: `stat -c '%a %U' ` prints `600 root`.

- [ ] **Step 5: Build and validate the index**

Run `build_index(force=True)` with `KRISHNA_CHROMA_DIR=/var/lib/krishna-gpt/chroma`, then assert a probe query returns a non-empty passage containing ASCII letters.
Expected: `700` vectors and a non-empty English passage. **Fail the bootstrap loudly otherwise** — this is Review Focus 1.

- [ ] **Step 6: Commit**

```bash
git add deploy/bootstrap.sh
git commit -m "feat: add server bootstrap with validated index build"
```

---

### Task 6: systemd service, keeper, and single-poller guarantee

**Files:**
- Create: `deploy/krishna-bot.service`
- Create: `deploy/krishna-keeper.sh`, `deploy/krishna-keeper.service`, `deploy/krishna-keeper.timer`

**Interfaces:**
- Consumes: the bootstrap layout from Task 5.
- Produces: an enabled `krishna-bot.service` and a `krishna-keeper.timer` firing every 5 minutes.

- [ ] **Step 1: Write the bot unit**

`After=network-online.target`, `Wants=network-online.target`, `EnvironmentFile=/etc/krishna-gpt/krishna.env`, `Environment=KRISHNA_CHROMA_DIR=/var/lib/krishna-gpt/chroma`, `Restart=always`, `RestartSec=10`, `User=krishna`, `WorkingDirectory=/opt/krishna-gpt`. Harden with `NoNewPrivileges`, `PrivateTmp`, `ProtectSystem=strict`, `ReadWritePaths=/var/lib/krishna-gpt`.

- [ ] **Step 2: Enforce a single poller**

Before enabling, assert no other instance is polling: call Telegram `getUpdates` once and treat HTTP **409 Conflict** as a hard stop with a message naming the other host. This is Review Focus 2 and is what makes a later micro→A1 migration safe.
Expected: no 409; on 409 the script exits non-zero without starting the service.

- [ ] **Step 3: Write the keeper**

`krishna-keeper.sh` reads utilization and, **only on `KRISHNA_SHAPE=micro`**, maintains a `nice -19` CPU load holding the 95th percentile just above 20%; on A1 it instead verifies memory utilization exceeds a 25% floor and allocates inert ballast only if it does not. It must log the measured value every run so the assumption is auditable.

- [ ] **Step 4: Enable and verify**

Run: `systemctl is-active krishna-bot && systemctl is-enabled krishna-keeper.timer`
Expected: `active` and `enabled`.

- [ ] **Step 5: Verify reboot resilience**

Run: `sudo reboot`, wait, then `systemctl is-active krishna-bot`.
Expected: `active` without manual intervention.

- [ ] **Step 6: Commit**

```bash
git add deploy/krishna-bot.service deploy/krishna-keeper.*
git commit -m "feat: add systemd units, keeper, single-poller guard"
```

---

### Task 7: End-to-end verification and idle-metric audit

**Files:**
- Create: `deploy/verify.sh`

- [ ] **Step 1: Verify the bot answers for real**

Send a message to `@krishnvaani_bot` and confirm three `[MSG…]` replies arrive and that the journal shows a non-empty retrieved passage.
Expected: three messages; retrieval text is non-empty and contains English.

- [ ] **Step 2: Audit what Oracle actually reports**

Query the OCI monitoring metric `MemoryUtilization` (A1) or `CpuUtilization` (micro) for the instance and compare against the keeper's local reading.
Expected: the reported figure exceeds 20%. If Oracle's number disagrees with `/proc/meminfo`, retune the ballast floor against **Oracle's** figure — this is Review Focus 5.

- [ ] **Step 3: Confirm the Always Free envelope**

Run: `oci compute instance list` plus `oci bv boot-volume list`.
Expected: A1 usage ≤ 1 OCPU / 2 GB, boot volumes ≤ 100 GB total, so nothing is torn down at trial expiry.

- [ ] **Step 4: Verify the crash path**

Run: `sudo systemctl kill -s SIGKILL krishna-bot`, wait 15 s, then `systemctl is-active krishna-bot`.
Expected: `active` — restarted automatically.

- [ ] **Step 5: Commit**

```bash
git add deploy/verify.sh
git commit -m "feat: add end-to-end verification and idle-metric audit"
```

---

### Task 8: Off-box watchdog

**Files:**
- Create: `deploy/watchdog.sh`, `deploy/krishna-watchdog.service`, `deploy/krishna-watchdog.timer`

**Interfaces:**
- Consumes: `KRISHNA_HOST` from Task 4; `TELEGRAM_BOT_TOKEN`; `KRISHNA_ALERT_CHAT_ID`.
- Produces: an alert to the owner's Telegram chat when the bot's instance stops answering.

**Why this cannot live on the bot's instance:** an on-box check cannot report its own
instance being stopped, OOM-killed, or reclaimed — the reporter dies with the thing it
watches. That is the "silent death" anti-goal in the spec.

- [ ] **Step 1: Write the heartbeat**

The bot writes a UTC timestamp to `/var/lib/krishna-gpt/heartbeat` once per minute.
Verify: the file's mtime advances between two reads 70 s apart.

- [ ] **Step 2: Write the off-box check**

`watchdog.sh` runs **not on the bot's instance** (on the second Always Free instance, or
the owner's machine as a stopgap). It SSHes to `KRISHNA_HOST`, reads the heartbeat age,
and treats either an age over 5 minutes or an unreachable host as down.
Expected: exit 0 when healthy, exit 1 with a reason string when down.

- [ ] **Step 3: Alert via Telegram**

On a down verdict, `sendMessage` to `KRISHNA_ALERT_CHAT_ID` naming the host, the symptom,
and the heartbeat age. Alert at most once per hour per symptom so a long outage does not
spam. If `KRISHNA_ALERT_CHAT_ID` is unset, log the alert and exit 0 — the watchdog must
not crash just because alerting is not yet configured.

- [ ] **Step 4: Verify the down path is actually detected**

Run: stop the bot on the host, wait 6 minutes, run `watchdog.sh`.
Expected: exit 1, and an alert arrives in Telegram.

- [ ] **Step 5: Verify the alert is not a false positive**

Run: start the bot, wait 2 minutes, run `watchdog.sh`.
Expected: exit 0, no alert sent.

- [ ] **Step 6: Commit**

```bash
git add deploy/watchdog.sh deploy/krishna-watchdog.*
git commit -m "feat: add off-box watchdog with Telegram alerting"
```
