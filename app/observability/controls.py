"""
    Operator switches, checked on every request so they work without a restart.

    A switch is on when its environment variable is "1" or when its pause file
    exists. The file is how an operator flips it on a running container:

        docker compose exec api touch /tmp/docstore-writes.paused     # pause
        docker compose exec api rm /tmp/docstore-writes.paused        # resume

    Only the operator controls these. Nothing a user sends and nothing the
    model says can change them.
"""

import os
from pathlib import Path

# Stop the agent from starting or continuing runs. Reading runs still works.
AGENT_PAUSE_ENV = "AGENT_PAUSED"
AGENT_PAUSE_FILE_ENV = "AGENT_PAUSE_FILE"
AGENT_PAUSE_FILE_DEFAULT = "/tmp/docstore-agent.paused"

# Stop approvals that would write to Dropbox or the calendar. Rejecting a
# proposal, starting workflows and every read still work.
WRITES_PAUSE_ENV = "WRITES_PAUSED"
WRITES_PAUSE_FILE_ENV = "WRITES_PAUSE_FILE"
WRITES_PAUSE_FILE_DEFAULT = "/tmp/docstore-writes.paused"


def _on(env: str, file_env: str, file_default: str) -> bool:
    if os.getenv(env, "0") == "1":
        return True
    try:
        return Path(os.getenv(file_env, file_default)).exists()
    except OSError:
        return False


def agent_paused() -> bool:
    return _on(AGENT_PAUSE_ENV, AGENT_PAUSE_FILE_ENV, AGENT_PAUSE_FILE_DEFAULT)


def writes_paused() -> bool:
    return _on(WRITES_PAUSE_ENV, WRITES_PAUSE_FILE_ENV, WRITES_PAUSE_FILE_DEFAULT)
