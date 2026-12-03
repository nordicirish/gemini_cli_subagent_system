"""Records what it costs to borrow each US stock, once per trading day, so squeeze signals can be tested later.

Interactive Brokers publishes the current list only, so a missed day cannot be recovered. Nothing in the
trading plan reads these files.
"""

import ftplib
import gzip
import os
import re
import threading
from datetime import datetime
from typing import Any, Callable, List
from zoneinfo import ZoneInfo

NY_TZ = ZoneInfo("America/New_York")
FOLDER = os.path.join("cache", "borrow_fees")
HOST = "ftp2.interactivebrokers.com"
CHECK_SECONDS = 900
START_HOUR = 9  # New York, shortly before the open


def download() -> str:
    """The public list for all US stocks, so no holdings are revealed."""
    parts: List[bytes] = []
    with ftplib.FTP(HOST, timeout=60) as ftp:
        ftp.login("shortstock", "")
        ftp.retrbinary("RETR usa.txt", parts.append)
    return b"".join(parts).decode("utf-8", errors="replace")


def compact(text: str, day: str) -> str:
    """Symbol, yearly fee % and shares available, or ValueError if the list is incomplete or from another day."""
    lines = text.splitlines()
    if not lines or not lines[0].startswith(f"#BOF|{day.replace('-', '.')}|"):
        raise ValueError("list is not from today")
    if lines[-1] != f"#EOF|{len(lines) - 3}":
        raise ValueError("list is incomplete")
    out = [f"# {day} {lines[0].split('|')[2]} New York", "symbol,fee_pct,available"]
    for line in lines[2:-1]:
        f = line.split("|")
        if len(f) >= 8 and f[1] == "USD" and re.fullmatch(r"[A-Z]{1,5}( [A-Z])?", f[0]):
            out.append(f"{f[0]},{f[6]},{f[7]}")
    if len(out) < 1000:
        raise ValueError("list has too few stocks")
    return "\n".join(out) + "\n"


def record(now: datetime, fetch: Callable[[], str] = download) -> bool:
    """Saves today's list if it is due and not saved yet."""
    now = now.astimezone(NY_TZ)
    day = now.date().isoformat()
    path = os.path.join(FOLDER, f"{day}.csv.gz")
    if now.weekday() >= 5 or now.hour < START_HOUR or os.path.exists(path):
        return False
    data = compact(fetch(), day)
    os.makedirs(FOLDER, exist_ok=True)
    tmp = f"{path}.tmp"
    with gzip.open(tmp, "wt", encoding="utf-8", newline="") as f:
        f.write(data)
    os.replace(tmp, path)
    return True


def start(log: Callable[[str], Any]) -> threading.Thread:
    wait = threading.Event()

    def _loop() -> None:
        while True:
            try:
                if record(datetime.now(NY_TZ)):
                    log("[Borrow fees] Today's list saved.")
            except Exception as exc:
                log(f"[System Warning] Borrow fees not saved, will retry: {type(exc).__name__}")
            wait.wait(CHECK_SECONDS)

    thread = threading.Thread(target=_loop, name="borrow-fees", daemon=True)
    thread.start()
    return thread
