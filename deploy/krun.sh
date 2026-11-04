#!/usr/bin/env bash
# Run a command as the bot user with a safe working directory.
#
# chromadb's pydantic settings stat `.env` relative to the CWD at import time.
# From /home/ubuntu the krishna user cannot traverse that directory, so the
# import dies with EACCES on a file that does not even exist. Always go
# through this wrapper for ad-hoc checks; the systemd units set
# WorkingDirectory themselves.
exec sudo -u krishna env -C /opt/krishna-gpt HOME=/opt/krishna-gpt \
     KRISHNA_CHROMA_DIR=/var/lib/krishna-gpt/chroma \
     KRISHNA_STATE_DIR=/var/lib/krishna-gpt \
     /opt/krishna-gpt/.venv/bin/python "$@"
