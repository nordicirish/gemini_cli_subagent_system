#!/usr/bin/env python3
"""
Dual-Runtime PreToolUse Guard — GEM (gemini_cli_subagent_system).

Enforces hard safety boundaries before file-write or shell-execution tools run:
  - DENY edits/writes to Protocol 06 Protected Financial Assets, secrets, runtime SQLite
    DBs/locks, generated `.agents`/`.claude` manifests, and `docs/engineering/STAGE_*.md` reports.
  - DENY destructive shell commands (`git push --force`, `git reset --hard`, `git clean -f`,
    `git commit --amend`, shell writes to Protocol 06 files).
  - ASK before edits to Council instructions (`engine_instructions/`), Git history/remote/branch writes and dependency mutations (pip/npm installs).

Runtime contracts (auto-detected from stdin JSON):
  - Antigravity (.agents/hooks.json): {"decision": "allow"|"deny"|"ask", "reason": "..."}
  - Claude Code (.claude/settings.json, payload carries hook_event_name):
    {} on allow, else {"hookSpecificOutput": {"hookEventName": "PreToolUse",
    "permissionDecision": ..., "permissionDecisionReason": ...}}
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

WRITE_TOOL_NAMES = frozenset({
    "edit_file", "write_file", "replace_file_content", "multi_replace_file_content",
    "write_to_file", "notebook_edit", "Edit", "Write", "MultiEdit", "NotebookEdit",
})
SHELL_TOOL_NAMES = frozenset({"run_command", "Bash"})

SECRET_BASENAMES = frozenset({".env", "credentials.json", "token.json"})
# gem_trading_rules/rules.md is intentionally absent: Owner decision 2026-12-02 lets agents edit it
# (and its registries) directly; the Owner reviews rule changes through the git diff.
PROTECTED_EXACT_REL = frozenset({
    "context/ssot.json",
    "context/trade_lessons.json",
    "context/decision_log.json",
    "context/config.json",
    "config.json",
})
GENERATED_REL_PREFIXES = (
    ".agents/agents/", ".agents/rules/", ".agents/skills/",
    ".claude/agents/", ".claude/rules/", ".claude/skills/",
)
DB_OR_LOCK_REL_RE = re.compile(
    r"^(?:context/[^/]+\.db(?:-shm|-wal)?|cache/[^/]+\.db(?:-shm|-wal)?|.*\.(?:lock|restore_lock|cutover_lock))$",
    re.IGNORECASE,
)
STAGE_REPORT_REL_RE = re.compile(r"^docs/engineering/stage_.*\.md$", re.IGNORECASE)

# Strip quoted payloads (PowerShell here-strings, commit messages) so their text never triggers rules.
HERESTRING_RE = re.compile(r"@'[\s\S]*?'@")
COMMIT_MSG_DQ_RE = re.compile(r'(?:-m|--message)\s+"(?:\\.|[^"\\])*"')
COMMIT_MSG_SQ_RE = re.compile(r"(?:-m|--message)\s+'[^']*'")

GIT_PREFIX = r"(?:^|[;|&\n])\s*(?:&\s*)?git(?:\.exe)?(?:\s+-C\s+\S+)*\s+"

DENY_CMD_PATTERNS: Tuple[Tuple["re.Pattern[str]", str], ...] = (
    (re.compile(GIT_PREFIX + r"push\b[^\n;|]*(?:--force\b|--force-with-lease\b|\s-f(?:\s|$))", re.IGNORECASE),
     "Force-push is prohibited by GEM Git Policy."),
    (re.compile(GIT_PREFIX + r"reset\s+--hard\b", re.IGNORECASE),
     "`git reset --hard` is prohibited by GEM Git Policy."),
    (re.compile(GIT_PREFIX + r"clean\s+-[a-zA-Z]*f", re.IGNORECASE),
     "`git clean -f` is prohibited by GEM Git Policy."),
    (re.compile(GIT_PREFIX + r"commit\b[^\n;|]*--amend\b", re.IGNORECASE),
     "`git commit --amend` is prohibited by GEM Git Policy."),
)
# Council instructions may only change through the file edit tools, which prompt the Owner. A shell command
# that names the folder and contains any write operation is refused; reads, diffs and git add/commit pass.
INSTRUCTION_DIR_RE = re.compile(r"engine_instructions", re.IGNORECASE)
COMMIT_MSG_HERESTRING_RE = re.compile(r"(?:-m|--message)\s+@(['\"])[\s\S]*?\n\1@")
SHELL_WRITE_RE = re.compile(
    r"\b(?:Set-Content|Add-Content|Clear-Content|Out-File|Tee-Object|Remove-Item|Move-Item|Copy-Item|Rename-Item|New-Item)\b"
    r"|(?:^|[;|&(\n{])\s*(?:sudo\s+)?(?:rm|mv|cp|tee|truncate|dd|install|patch|del|erase|move|copy|ren|sc|ac|ri|mi|ci|ni)\s"
    r"|\b(?:sed|perl)\b[^\n;|]*\s-[a-z]*i"
    r"|>>?\s*['\"]?[^\s'\"|;&>]*engine_instructions"
    r"|\bgit\b[^\n;|]*\s(?:checkout|restore|apply|stash|rm|mv)\b"
    r"|\.(?:write|write_text|write_bytes|writelines|unlink|rename|replace_file)\s*\(|\bopen\([^)]*,\s*(?:mode\s*=\s*)?['\"][rb]*[wax+]"
    r"|\bWriteAll(?:Text|Lines|Bytes)\b|\bAppendAll(?:Text|Lines)\b|\bshutil\.|\bos\.(?:remove|rename|replace|unlink)\b",
    re.IGNORECASE,
)
ASK_CMD_PATTERNS: Tuple[Tuple["re.Pattern[str]", str], ...] = (
    (re.compile(GIT_PREFIX + r"(?:commit|push|merge|pull|rebase|checkout|switch|cherry-pick|tag)\b", re.IGNORECASE),
     "Git write/branch operation requires explicit Human Owner approval."),
    (re.compile(r"(?:\bpip3?(?:\.exe)?|-m\s+pip)\s+install\b", re.IGNORECASE),
     "Python package installation requires explicit Human Owner approval."),
    (re.compile(r"\bnpm(?:\.cmd)?\s+(?:install|i|ci|uninstall|update)\b", re.IGNORECASE),
     "Node package/lockfile modification requires explicit Human Owner approval."),
)


def find_repo_root(start_dir: Optional[Path] = None) -> Path:
    current = (start_dir or Path(__file__).resolve().parent).resolve()
    while True:
        if (current / "AGENTS.md").exists() or (current / "package.json").exists():
            return current
        if current.parent == current:
            return Path(__file__).resolve().parent.parent
        current = current.parent


def parse_stdin_json(raw_stdin: str) -> Dict[str, Any]:
    text = (raw_stdin or "").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def format_pre_tool_decision(is_claude: bool, decision: str, reason: str = "") -> Dict[str, Any]:
    if is_claude:
        if decision == "allow":
            return {}
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }}
    out: Dict[str, Any] = {"decision": decision}
    if reason:
        out["reason"] = reason
    return out


def _extract_tool_name_and_args(payload: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    tool_call = payload.get("toolCall")
    if isinstance(tool_call, dict):
        args = tool_call.get("args")
        return str(tool_call.get("name") or ""), (args if isinstance(args, dict) else {})
    args = payload.get("tool_input")
    return str(payload.get("tool_name") or ""), (args if isinstance(args, dict) else {})


def _repo_relative(resolved: Path, repo_root: Path) -> Optional[str]:
    root_s = str(repo_root.resolve())
    res_s = str(resolved)
    if os.path.normcase(res_s).startswith(os.path.normcase(root_s) + os.sep):
        return res_s[len(root_s) + 1:].replace("\\", "/")
    return None


def check_file_write_target(raw_path: str, repo_root: Path, cwd: Path) -> Tuple[str, str]:
    cleaned = (raw_path or "").strip()
    if not cleaned:
        return "allow", ""
    target = Path(cleaned)
    resolved = (target if target.is_absolute() else (cwd / target)).resolve()
    base = resolved.name.lower()
    if base in SECRET_BASENAMES or base.startswith(".env."):
        return "deny", f"Off-limits secret file '{resolved.name}' cannot be modified by agents."

    rel = _repo_relative(resolved, repo_root)
    if rel is None:
        return "allow", ""
    rel_l = rel.lower()
    if rel_l.startswith("engine_instructions/"):  # Owner decision 2026-12-03: editable with per-edit consent
        return "ask", f"'{rel}' is a Council instruction file: each edit needs the Human Owner's consent."
    if rel_l in PROTECTED_EXACT_REL:
        return "deny", f"Protocol 06 Protected Financial Asset '{rel}' is read-only to engineering agents."
    if rel_l.startswith(("quant-terminal/data/", "quant-terminal/public/vendor/")):
        return "deny", f"'{rel}' is Quant Terminal saved data or a vendored library and cannot be edited by agents."
    if DB_OR_LOCK_REL_RE.match(rel_l):
        return "deny", f"Runtime database/lock artifact '{rel}' cannot be modified directly."
    if rel_l.startswith(GENERATED_REL_PREFIXES):
        return "deny", (f"'{rel}' is generated — edit sources under docs/agents/ and run "
                        "scripts/sync_agent_manifests.py.")
    if STAGE_REPORT_REL_RE.match(rel_l):
        return "deny", f"Unauthorized stage report '{rel}' — deliver stage reports in chat only."
    return "allow", ""


def check_instruction_shell_write(raw_cmd: str) -> Tuple[str, str]:
    """Refuses shell writes to engine_instructions/; commit-message text is ignored."""
    cmd = COMMIT_MSG_HERESTRING_RE.sub("", raw_cmd or "")
    cmd = COMMIT_MSG_SQ_RE.sub("", COMMIT_MSG_DQ_RE.sub("", cmd))
    if INSTRUCTION_DIR_RE.search(cmd) and SHELL_WRITE_RE.search(cmd):
        return "deny", ("Council instruction files cannot be changed from a shell command. "
                        "Use the file edit tools, which ask the Human Owner for consent.")
    return "allow", ""


def check_shell_command(raw_cmd: str) -> Tuple[str, str]:
    if not raw_cmd or not raw_cmd.strip():
        return "allow", ""
    decision, why = check_instruction_shell_write(raw_cmd)
    if decision != "allow":
        return decision, why
    sanitized = HERESTRING_RE.sub("''", raw_cmd)
    sanitized = COMMIT_MSG_DQ_RE.sub('-m ""', sanitized)
    sanitized = COMMIT_MSG_SQ_RE.sub("-m ''", sanitized)
    for pattern, reason in DENY_CMD_PATTERNS:
        if pattern.search(sanitized):
            return "deny", reason
    for pattern, reason in ASK_CMD_PATTERNS:
        if pattern.search(sanitized):
            return "ask", reason
    return "allow", ""


def evaluate_pre_tool_guard(raw_stdin: str = "", repo_root: Optional[Path] = None) -> Dict[str, Any]:
    payload = parse_stdin_json(raw_stdin)
    is_claude = "hook_event_name" in payload
    root = (repo_root or find_repo_root()).resolve()
    raw_cwd = payload.get("cwd")
    cwd = Path(raw_cwd).resolve() if isinstance(raw_cwd, str) and raw_cwd.strip() else root

    tool_name, args = _extract_tool_name_and_args(payload)
    if tool_name in WRITE_TOOL_NAMES:
        raw_path = (args.get("Path") or args.get("TargetFile") or args.get("file_path")
                    or args.get("notebook_path") or "")
        decision, reason = check_file_write_target(str(raw_path), root, cwd)
        return format_pre_tool_decision(is_claude, decision, reason)
    if tool_name in SHELL_TOOL_NAMES:
        decision, reason = check_shell_command(str(args.get("CommandLine") or args.get("command") or ""))
        return format_pre_tool_decision(is_claude, decision, reason)
    if tool_name == "PowerShell":  # only the Council-instruction check applies here
        decision, reason = check_instruction_shell_write(str(args.get("command") or ""))
        return format_pre_tool_decision(is_claude, decision, reason)
    return format_pre_tool_decision(is_claude, "allow")


def main() -> int:
    raw = ""
    if not sys.stdin.isatty():
        try:
            raw = sys.stdin.read()
        except Exception:
            raw = ""
    print(json.dumps(evaluate_pre_tool_guard(raw_stdin=raw)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
