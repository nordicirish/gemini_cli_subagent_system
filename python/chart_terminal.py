"""Starts the Quant Terminal (the sibling `quant_chart` repo) and returns its local address.

The terminal is a separate Node app bound to this computer. Nothing is sent to it from here.
"""

import json
import os
import re
import shutil
import subprocess
import threading
import urllib.request
from pathlib import Path
from typing import Optional

TERMINAL_DIR = Path(__file__).resolve().parents[2] / "quant_chart" / "quant-terminal"
DEFAULT_PORT = 3777
START_TIMEOUT_SECONDS = 60
_URL_RE = re.compile(r"http://localhost:\d{2,5}\b")
_start_lock = threading.Lock()


class ChartTerminalError(RuntimeError):
    """The terminal could not be started; the message is safe to show to the user."""


def _running_url() -> Optional[str]:
    """The terminal's address if this copy already answers on its usual port."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{DEFAULT_PORT}/api/health", timeout=1) as resp:
            health = json.loads(resp.read())
        same_copy = os.path.normcase(health["root"]) == os.path.normcase(str(TERMINAL_DIR))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return f"http://localhost:{DEFAULT_PORT}" if same_copy and health.get("app") == "quant-terminal" else None


def ensure_running() -> str:
    """Returns the terminal's address, starting it first when needed."""
    with _start_lock:
        url = _running_url()
        if url:
            return url
        script = TERMINAL_DIR / "scripts" / "launch.js"
        if not script.is_file():
            raise ChartTerminalError(f"Quant Terminal was not found in {TERMINAL_DIR}")
        node = shutil.which("node")
        if not node:
            raise ChartTerminalError("Node.js is needed to run Quant Terminal and was not found")
        try:
            # launch.js also finds a copy on another port, starts it detached, and prints its address.
            done = subprocess.run(
                [node, str(script), "--no-open"],
                cwd=str(TERMINAL_DIR),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                timeout=START_TIMEOUT_SECONDS,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ChartTerminalError("Quant Terminal did not start") from exc
        match = _URL_RE.search(done.stdout or "")
        if done.returncode != 0 or not match:
            raise ChartTerminalError("Quant Terminal did not start")
        return match.group(0)
