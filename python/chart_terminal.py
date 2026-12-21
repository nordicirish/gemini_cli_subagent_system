"""Starts the Quant Terminal (`quant-terminal/`) and returns its local address.

The terminal is a separate Node app bound to this computer. It reads GET /api/chart_holdings to show
your holdings and watchlist beside its charts and never writes back. Alerts that fire there are read from its log.
"""

import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

TERMINAL_DIR = Path(__file__).resolve().parents[1] / "quant-terminal"
DEFAULT_PORT = 3777
START_TIMEOUT_SECONDS = 60
ALERT_POLL_SECONDS = 15
_URL_RE = re.compile(r"http://localhost:\d{2,5}\b")
_start_lock = threading.Lock()


def _chart_symbol(ticker: str) -> str:
    """The id Quant Terminal gives this ticker (resolve() in quant-terminal/lib/providers.js), so lookups match."""
    if ticker.startswith("^"):
        return f"YAHOO:{ticker}"
    # "US:" keeps a stock ticker from being read as a coin or a futures contract.
    return f"US:{ticker}" if re.fullmatch(r"[A-Z]{1,5}([-.][A-Z])?", ticker) else ticker


def watchlist_for_charts(tickers: List[str]) -> List[str]:
    """The dashboard's watchlist as chart symbols, in order and without repeats."""
    return list(dict.fromkeys(_chart_symbol(t) for t in tickers))


def fib_levels_for_charts(tickers: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """The Fibonacci levels the Council is given, by chart symbol. Tickers without levels are left out."""
    out = {}
    for row in tickers:
        fib = row.get("fib_forecast") or {}
        levels = [{"ratio": lv["ratio"], "price": lv["price"]} for lv in fib.get("levels") or [] if lv["price"] > 0]
        if levels:
            out[_chart_symbol(row["ticker"])] = {"mode": fib["mode"], "next": fib["next_resistance"], "levels": levels}
    return out


def holdings_for_charts(positions: List[Dict[str, Any]], stop_audit: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Shares, USD break-even (EUR cost at today's rate) and current stop per holding; None when unknown."""
    stops = {a["ticker"]: a.get("effective_stop_price") for a in stop_audit}
    rows = []
    for pos in positions:
        shares = Decimal(str(pos.get("shares") or 0))
        if shares <= 0:
            continue
        sym = pos["ticker"]
        cost = (pos.get("valuation") or {}).get("cost_basis_usd")
        stop = stops.get(sym)
        rows.append({
            "symbol": _chart_symbol(sym),
            "shares": shares,
            "break_even_usd": (Decimal(str(cost)) / shares).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP) if cost else None,
            "stop_usd": Decimal(str(stop)) if stop else None,
        })
    return rows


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


def import_alerts(record: Callable[..., Any], after: datetime) -> datetime:
    """Records alerts that fired in the terminal since `after`, oldest first; returns the newest time seen."""
    if not _running_url():
        return after
    with urllib.request.urlopen(f"http://127.0.0.1:{DEFAULT_PORT}/api/alerts/log", timeout=5) as resp:
        log = json.loads(resp.read())
    fired = sorted(((datetime.fromisoformat(a["at"].replace("Z", "+00:00")), a) for a in log), key=lambda item: item[0])
    fired = [item for item in fired if item[0] > after]
    for at, alert in fired:
        symbol = alert["symbol"]
        text = alert["text"].removeprefix("Alert: ").replace("US:", "")
        record(
            source="chart_terminal",
            dedupe_key=alert["id"],
            ticker=symbol[3:] if symbol.startswith("US:") else "",
            severity="warning",
            label="Chart alert",
            message=f"Chart alert: {text}",
            now_ts=at.timestamp(),
        )
    return fired[-1][0] if fired else after


def start_alert_feed(record: Callable[..., Any], log: Callable[[str], Any]) -> threading.Thread:
    def _loop() -> None:
        after = datetime.now(timezone.utc) - timedelta(hours=24)  # includes alerts missed while this app was off
        failing = False
        while True:
            try:
                after = import_alerts(record, after)
                failing = False
            except Exception as exc:
                if not failing:
                    log(f"[System Warning] Quant Terminal alerts could not be read: {type(exc).__name__}")
                failing = True
            time.sleep(ALERT_POLL_SECONDS)

    thread = threading.Thread(target=_loop, name="chart-alert-feed", daemon=True)
    thread.start()
    return thread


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
