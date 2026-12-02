#!/usr/bin/env python3
"""Probe the largest stdin prompt agy.exe delivers intact (re-run after agy updates).

Each probe prompt carries a random HEAD code at the very start and a TAIL code just before the
question at the very end, separated by JSON-ish filler. The model must echo both codes.
INTACT = both echoed; TAIL_LOST = end of stdin silently dropped (agy still exits 0).

python/agent_framework.py keeps MAX_AGY_STDIN_BYTES (175,000) below the last verified intact size
(AGY_STDIN_LIMIT_VERIFIED_BYTES = 190,039 on 2026-12-02). If a probe at or below the cap is not
INTACT, lower the cap before the next Council turn.

Usage:
  .\\.venv\\Scripts\\python.exe scripts/probe_agy_stdin_limit.py                  # 175 KB and 190 KB
  .\\.venv\\Scripts\\python.exe scripts/probe_agy_stdin_limit.py 120 175 200 --model gemini-4-hydrogen-high
Each probe is one real agy call (~10-20 s) on the chosen model; it sends no portfolio data.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import string
import subprocess
import sys
import time


def _code() -> str:
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=8))


def _filler(n_bytes: int) -> str:
    rows, size, i = [], 0, 0
    while size < n_bytes:
        row = json.dumps({"ticker": f"T{i:04d}", "price": round(random.uniform(1, 900), 2),
                          "rsi": round(random.uniform(10, 90), 1), "note": "routine telemetry row, ignore"},
                         separators=(",", ":"))
        rows.append(row)
        size += len(row) + 1
        i += 1
    return "\n".join(rows)


def probe(agy: str, model: str, kb: int, timeout: int = 420) -> dict:
    head, tail = _code(), _code()
    prefix = f"HEAD_CODE={head}\n\nThe following is filler data; ignore it.\n"
    question = (f"\n\nTAIL_CODE={tail}\n\nTask: reply with exactly one line in the form HEAD=<code> TAIL=<code> "
                "using HEAD_CODE and TAIL_CODE from this input. Nothing else.")
    prompt = prefix + _filler(kb * 1000 - len(prefix) - len(question)) + question
    started = time.monotonic()
    try:
        proc = subprocess.run([agy, "--sandbox", "--disable-slash-commands", "--model", model], input=prompt,
                              capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        out, rc = proc.stdout.strip(), proc.returncode
    except subprocess.TimeoutExpired:
        out, rc = "", -1
    verdict = ("INTACT" if head in out and tail in out else "TAIL_LOST" if head in out
               else "HEAD_LOST" if tail in out else "ERROR" if rc != 0 or not out else "BOTH_MISSING")
    return {"kb": kb, "bytes": len(prompt.encode("utf-8")), "verdict": verdict, "rc": rc,
            "secs": round(time.monotonic() - started, 1), "reply_tail": out[-120:]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("sizes_kb", nargs="*", type=int, default=[175, 190])
    parser.add_argument("--model", default="gemini-4-hydrogen-low")
    parser.add_argument("--agy", default=os.environ.get("AGY_PATH") or os.path.expanduser(r"~\.gemini\bin\agy.exe"))
    args = parser.parse_args()
    if not os.path.exists(args.agy):
        print(f"agy.exe not found at {args.agy}; pass --agy or set AGY_PATH", file=sys.stderr)
        return 2
    results = [probe(args.agy, args.model, kb) for kb in args.sizes_kb]
    for r in results:
        print(json.dumps(r))
    return 0 if all(r["verdict"] == "INTACT" for r in results if r["kb"] * 1000 <= 175_000) else 1


if __name__ == "__main__":
    raise SystemExit(main())
