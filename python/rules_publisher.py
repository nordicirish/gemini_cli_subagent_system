"""Commits and pushes trading rule changes after the Owner approves the exact diff in the dashboard.

Only the two rule files are ever committed, only on main, and never with force. The push is refused when
it would also publish other unpushed work.
"""

import hashlib
import subprocess
import threading
from pathlib import Path
from typing import Any, Dict, List

try:
    import rules_integrity
    from improvement_proposals import is_agent_caller
except ImportError:
    from python import rules_integrity
    from python.improvement_proposals import is_agent_caller

REPO_ROOT = Path(__file__).resolve().parent.parent
RULE_FILES = ("gem_trading_rules/rules.md", "gem_trading_rules/rules_reference.md")
_lock = threading.Lock()


class RulesPublishError(RuntimeError):
    """The rule changes could not be committed or pushed; the message is safe to show."""


def _git(*args: str, root: Path, failure: str) -> str:
    try:
        done = subprocess.run(
            ["git", *args],
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RulesPublishError(failure) from exc
    if done.returncode != 0:
        raise RulesPublishError(failure)
    return done.stdout


def _integrity_problems(root: Path) -> List[str]:
    """Rule-file problems the unpublished changes add on top of what is already on GitHub."""
    after: Dict[str, str] = {}
    before: Dict[str, str] = {}
    for rel in RULE_FILES:
        name = rel.rsplit("/", 1)[-1]
        path = root / rel
        if path.exists():
            after[name] = path.read_text(encoding="utf-8")
        try:
            before[name] = _git("show", f"origin/main:{rel}", root=root, failure="missing")
        except RulesPublishError:
            pass  # not on GitHub yet: every problem counts as new
    return rules_integrity.new_problems(before, after)


def pending_changes(root: Path = REPO_ROOT) -> Dict[str, Any]:
    """The rule changes not yet on GitHub, and a fingerprint that ties an approval to exactly this diff."""
    unreadable = "Could not read the rule changes from git."
    branch = _git("branch", "--show-current", root=root, failure=unreadable).strip()
    head = _git("rev-parse", "HEAD", root=root, failure=unreadable).strip()
    diff = _git("diff", "--no-ext-diff", "--no-color", "-U0", "origin/main", "--", *RULE_FILES, root=root, failure=unreadable)
    uncommitted = _git("diff", "--no-ext-diff", "--name-only", "HEAD", "--", *RULE_FILES, root=root, failure=unreadable)
    unpushed = _git("log", "--name-only", "--format=", "origin/main..HEAD", root=root, failure=unreadable).split("\n")
    blocked = None
    if branch != "main":
        blocked = "The app is not running from the main branch."
    elif any(path and path not in RULE_FILES for path in unpushed):
        blocked = "Other commits are waiting to be pushed. Push those first."
    elif diff.strip():
        broken = _integrity_problems(root)
        if broken:
            blocked = "These changes would break the rule files: " + " ".join(broken[:3])
    return {
        "diff": diff,
        "fingerprint": hashlib.sha256(f"{head}\n{diff}".encode("utf-8")).hexdigest(),
        "uncommitted": bool(uncommitted.strip()),
        "blocked": blocked,
    }


def publish(fingerprint: str, root: Path = REPO_ROOT) -> str:
    """Commits and pushes the approved rule changes; returns the new commit's short id."""
    if is_agent_caller():
        raise PermissionError("Only the owner can publish rule changes.")
    with _lock:
        changes = pending_changes(root)
        if changes["blocked"]:
            raise RulesPublishError(changes["blocked"])
        if not changes["diff"] or fingerprint != changes["fingerprint"]:
            raise RulesPublishError("The rules changed since you reviewed them. Reload the page and review them again.")
        if changes["uncommitted"]:
            message = "rules: owner-approved rule changes"
            # Naming the files commits only them, even when other files are staged.
            _git("commit", "-m", message, "--", *RULE_FILES, root=root, failure="The commit failed. Nothing was pushed.")
        _git("push", "origin", "main", root=root, failure="Committed on this computer, but the push to GitHub failed. Reload the page to try again.")
        return _git("rev-parse", "--short", "HEAD", root=root, failure="Pushed, but the commit id could not be read.").strip()
