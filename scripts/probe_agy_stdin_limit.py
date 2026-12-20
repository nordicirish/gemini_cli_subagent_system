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
  .\\.venv\\Scripts\\python.exe scripts/probe_agy_stdin_limit.py 180 --split    # two 180 KB messages, one conversation
--split checks what the Council's split first turn relies on, the same way it sends it: one agy process
starts the conversation, a second resumes it with --conversation; each message stays under the per-message limit
while the conversation holds both.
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


def _workspace() -> str:
    """Same empty cwd as Council agy runs (agent_framework.agy_workspace_dir): never the repo, whose .agents/
    hooks agy would otherwise load (stage gate on every answer, extra tokens)."""
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".cache")
    path = os.path.join(base, "gem_council", "agy_workspace")
    os.makedirs(path, exist_ok=True)
    return path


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
        proc = subprocess.run([agy, "--sandbox", "--disable-slash-commands", "--model", model], input=prompt, cwd=_workspace(),
                              capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        out, rc = proc.stdout.strip(), proc.returncode
    except subprocess.TimeoutExpired:
        out, rc = "", -1
    verdict = ("INTACT" if head in out and tail in out else "TAIL_LOST" if head in out
               else "HEAD_LOST" if tail in out else "ERROR" if rc != 0 or not out else "BOTH_MISSING")
    return {"kb": kb, "bytes": len(prompt.encode("utf-8")), "verdict": verdict, "rc": rc,
            "secs": round(time.monotonic() - started, 1), "reply_tail": out[-120:]}


def _agy_json_result(stdout: str) -> dict:
    for line in reversed(stdout.splitlines()):
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj.get("result") if isinstance(obj.get("result"), dict) else obj
    return {}


def probe_split(agy: str, model: str, kb_each: int, timeout: int = 600) -> dict:
    """
    Two messages of kb_each KB on one conversation, the way the Council's split first turn sends them:
    one agy process starts the conversation (HEAD in message 1), a second resumes it with --conversation
    (TAIL in message 2).
    """
    head, tail = _code(), _code()
    first = (f"HEAD_CODE={head}\n\nPart 1 of 2 of the input. Filler data follows; ignore it.\n"
             + _filler(kb_each * 1000 - 200) + "\n\nEnd of part 1. Reply with exactly: OK")
    second = ("Part 2 of 2. More filler data follows; ignore it.\n" + _filler(kb_each * 1000 - 300)
              + f"\n\nTAIL_CODE={tail}\n\nTask: reply with exactly one line in the form HEAD=<code> TAIL=<code> "
              "using HEAD_CODE (from part 1) and TAIL_CODE (from this message). Nothing else.")
    base = [agy, "--sandbox", "--disable-slash-commands", "--model", model, "--output-format", "json"]
    started, turns, conv, rc = time.monotonic(), [], None, 0
    for i, message in enumerate((first, second)):
        cmd = base + (["--conversation", conv] if i and conv else [])
        try:
            proc = subprocess.run(cmd, input=message, cwd=_workspace(), capture_output=True, text=True, encoding="utf-8", timeout=timeout)
            res, rc = _agy_json_result(proc.stdout), proc.returncode
        except subprocess.TimeoutExpired:
            res, rc = {}, -1
        conv = conv or res.get("conversation_id")
        turns.append({"status": res.get("status"), "input_tokens": (res.get("usage") or {}).get("input_tokens"),
                      "reply": str(res.get("response") or "").strip()[:80]})
        if rc != 0 or not conv:
            break
    out = turns[-1]["reply"] if len(turns) == 2 else ""
    verdict = ("INTACT" if head in out and tail in out else "TAIL_LOST" if head in out
               else "HEAD_LOST" if tail in out else "ERROR" if rc != 0 or not out else "BOTH_MISSING")
    if conv:  # the probe keeps nothing: delete its conversation by ID
        subprocess.run([agy, "conversations", "clean", "--yes", conv], cwd=_workspace(), capture_output=True, text=True, timeout=120)
    return {"kb": kb_each, "split": 2, "resume": True, "verdict": verdict, "rc": rc, "turns": turns,
            "secs": round(time.monotonic() - started, 1)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("sizes_kb", nargs="*", type=int, default=[175, 190])
    parser.add_argument("--model", default="gemini-4-hydrogen-low")
    parser.add_argument("--split", action="store_true", help="send each size as two messages on one conversation")
    parser.add_argument("--agy", default=os.environ.get("AGY_PATH") or os.path.expanduser(r"~\.gemini\bin\agy.exe"))
    args = parser.parse_args()
    if not os.path.exists(args.agy):
        print(f"agy.exe not found at {args.agy}; pass --agy or set AGY_PATH", file=sys.stderr)
        return 2
    if args.split:
        results = [probe_split(args.agy, args.model, kb) for kb in args.sizes_kb]
        for r in results:
            print(json.dumps(r))
        return 0 if all(r["verdict"] == "INTACT" for r in results) else 1
    results = [probe(args.agy, args.model, kb) for kb in args.sizes_kb]
    for r in results:
        print(json.dumps(r))
    return 0 if all(r["verdict"] == "INTACT" for r in results if r["kb"] * 1000 <= 175_000) else 1


if __name__ == "__main__":
    raise SystemExit(main())
