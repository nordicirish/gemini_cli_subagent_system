"""Read-only rule lookup across gem_trading_rules/rules.md (core) and rules_reference.md (S2).

The Council prompt carries only the core rules; every other rule's full text lives in
rules_reference.md. lookup_rule("MANDATE_48") returns one rule's text by its registry ID so any
Council role can read the exact wording on demand instead of loading the 150 KB reference.

Rules are found by their `<a name="...">` anchors (the same anchors the registries link to). A rule's
text runs from its anchor to the next anchor or `## ` section heading. Files are re-indexed when their
modification time or size changes. Nothing here writes to disk.
"""

from __future__ import annotations

import difflib
import os
import re
import threading
from typing import Dict, List, Optional, Tuple

RULES_DIR = "gem_trading_rules"
RULE_FILES: Tuple[str, ...] = ("rules.md", "rules_reference.md")
MAX_RULE_CHARS = 4000

_ANCHOR_RE = re.compile(r'<a name="([^"]+)"></a>')
_REGISTRY_ENTRY_RE = re.compile(r"^- \[([^\]]+)\]\((?:rules_reference\.md|rules\.md)?#([^)\s]+)\):\s*(.*)$", re.MULTILINE)
_REGISTRY_PLAIN_RE = re.compile(r"^- ((?:ENH|MANDATE|L)[-_][A-Z0-9_\-]+):\s*(.*)$", re.MULTILINE)

_lock = threading.Lock()
_cache: Dict[str, object] = {"sig": None, "index": None}


class _Index:
    def __init__(self, texts: Dict[str, str]):
        self.texts = texts
        self.anchors: Dict[str, Tuple[str, int]] = {}   # anchor -> (file, offset just after the anchor tag)
        self.titles: Dict[str, str] = {}                 # anchor -> registry title
        self.registry_only: Dict[str, str] = {}          # upper-case rule id -> title (no rule text anywhere)
        for name, text in texts.items():
            for m in _ANCHOR_RE.finditer(text):
                self.anchors.setdefault(m.group(1), (name, m.end()))
        core = texts.get("rules.md", "")
        for rid, anchor, title in _REGISTRY_ENTRY_RE.findall(core):
            label = f"{rid}: {title.strip()}"
            self.titles.setdefault(anchor, label)
            for alias in _candidate_anchors(rid):  # short alias anchors share the registry title
                self.titles.setdefault(alias, label)
        for rid, title in _REGISTRY_PLAIN_RE.findall(core):
            self.registry_only[rid.upper()] = title.strip()


def _signature(base_dir: str) -> Tuple:
    sig = []
    for name in RULE_FILES:
        path = os.path.join(base_dir, RULES_DIR, name)
        try:
            st = os.stat(path)
            sig.append((name, st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append((name, None, None))
    return tuple(sig)


def _get_index(base_dir: str) -> _Index:
    sig = (base_dir, _signature(base_dir))
    with _lock:
        if _cache["sig"] == sig and _cache["index"] is not None:
            return _cache["index"]  # type: ignore[return-value]
    texts: Dict[str, str] = {}
    for name in RULE_FILES:
        path = os.path.join(base_dir, RULES_DIR, name)
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                texts[name] = fh.read().replace("\r\n", "\n")
    index = _Index(texts)
    with _lock:
        _cache["sig"], _cache["index"] = sig, index
    return index


def _candidate_anchors(rule_id: str) -> List[str]:
    raw = (rule_id or "").strip().strip("[]`#").strip()
    low = raw.lower()
    cands = [low, re.sub(r"[\s\-]+", "_", low), low.replace(" ", "-")]
    m = re.fullmatch(r"(?:amendment[\s_\-]*)?a[\s_\-]*(\d+)", low)
    if m:
        cands.insert(0, f"amendment_a_{int(m.group(1))}")
    m = re.fullmatch(r"(enh|mandate)[\s_\-]*(\d+)((?:[\s_\-]*[a-z0-9]+)*)", low)
    if m:
        num = m.group(2).zfill(2) if len(m.group(2)) < 2 else m.group(2)
        suffix = re.sub(r"[\s\-]+", "_", m.group(3) or "")
        cands.insert(0, f"{m.group(1)}_{num}{suffix}")
    seen, out = set(), []
    for c in cands:
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out


def _rule_text(index: _Index, anchor: str) -> Tuple[str, str]:
    name, start = index.anchors[anchor]
    text = index.texts[name]
    # Skip alias anchors stacked directly after this one (e.g. mandate_01 + mandate_01_gatekeeper).
    pos = start
    while True:
        m = re.match(r'\s*<a name="[^"]+"></a>', text[pos:])
        if not m:
            break
        pos += m.end()
    while pos < len(text) and text[pos] in "\r\n":
        pos += 1
    search_from = pos
    if text.startswith("## ", pos):  # rule anchored on its own section heading: keep the heading line
        nl = text.find("\n", pos)
        search_from = len(text) if nl == -1 else nl
    ends = [p for p in (text.find("<a name=", search_from), text.find("\n## ", search_from)) if p != -1]
    end = min(ends) if ends else len(text)
    return name, text[pos:end].strip()


def lookup_rule(rule_id: str, base_dir: Optional[str] = None, max_chars: int = MAX_RULE_CHARS) -> str:
    """Returns one rule's verbatim text by ID (e.g. MANDATE_48, ENH_117, L-251, A-3), bounded to max_chars."""
    base = base_dir or os.getcwd()
    index = _get_index(base)
    if not index.texts:
        return "[lookup_rule] Rule files are unavailable (gem_trading_rules/rules.md and rules_reference.md not found)."

    for anchor in _candidate_anchors(rule_id):
        if anchor in index.anchors:
            name, body = _rule_text(index, anchor)
            title = index.titles.get(anchor, anchor.upper())
            header = f"RULE {title} — source: {RULES_DIR}/{name} (verbatim; Owner-Approved Amendments in rules.md take precedence)"
            if len(body) > max_chars:
                body = body[:max_chars].rstrip() + f"\n…[truncated: {len(body) - max_chars} more characters]"
            return f"{header}\n{body}"

    wanted = (rule_id or "").strip().upper().replace(" ", "_")
    if wanted in index.registry_only:
        return f"[lookup_rule] {wanted} is listed in the registry ({index.registry_only[wanted]}) but has no rule text in either file."

    known = sorted({a.upper() for a in index.anchors if re.match(r"^(enh|mandate|l-|amendment)", a)})
    close = difflib.get_close_matches((rule_id or "").strip().upper().replace(" ", "_"), known, n=5, cutoff=0.6)
    hint = f" Closest IDs: {', '.join(close)}." if close else ""
    return f"[lookup_rule] No rule with ID '{rule_id}' in rules.md or rules_reference.md.{hint} Use IDs from the registries at the top of rules.md."
