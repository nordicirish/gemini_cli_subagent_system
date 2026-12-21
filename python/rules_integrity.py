"""
Deterministic integrity checks for the trading rule files (gem_trading_rules/rules.md + rules_reference.md).

check_rules() returns plain-language problems (an empty list means the files are sound):
  - every registry entry links to an anchor in the file it names and its rule text is non-empty;
  - every other link in the files points at a real anchor (lookup_rule cannot follow heading slugs);
  - no rule's lookup text exceeds lookup_rule's limit (the Council would see it cut off);
  - no anchor is defined twice;
  - every ENH_/MANDATE_ ID cited in either file is defined (anchor, gate **Id:** field, or migrated ID);
  - no two ACTIVE rules carry the same text;
  - every rule in rules_reference.md uses the `## [ID] Title` heading;
  - the always-loaded core stays under its size limit.

new_problems() returns only the problems an edit introduces, so a change is never blamed for older ones.
"""

import re
from typing import Dict, Iterable, List, Set

try:
    import rule_lookup as _rl
except ImportError:
    from python import rule_lookup as _rl

CORE_FILE = "rules.md"
REFERENCE_FILE = "rules_reference.md"
CORE_MAX_BYTES = 52_000
MIN_DUPLICATE_CHARS = 200

_ANCHOR_RE = re.compile(r'<a name="([^"]+)"></a>')
_REGISTRY_RE = re.compile(r"^- \[([^\]]+)\]\((rules_reference\.md|rules\.md)?#([^)\s]+)\):", re.MULTILINE)
_LINK_RE = re.compile(r"\]\(((?:rules_reference\.md|rules\.md)?)#([^)\s]+)\)")
_CITED_ID_RE =re.compile(r"\b(?:ENH|MANDATE)_(?:FIN_)?\d+(?:_[A-Z](?![A-Za-z0-9]))?")
_GATE_ID_RE = re.compile(r"\*\*Id:\*\*\s*`?([A-Z][A-Z0-9_]+)")
_MIGRATED_RE = re.compile(r"MIGRATED FROM ((?:ENH|MANDATE)_\d+)")
_REFERENCE_HEADING_RE = re.compile(r"^## \[[^\]]+\] \S")
_LABEL_RE = re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*[^*]+:\*\*)?\s*")
_SKIP_FIELDS = ("**status:**", "**rule id:**", "**id:**", "**title:**")


def _normalise(texts: Dict[str, str]) -> Dict[str, str]:
    return {name: text.replace("\r\n", "\n") for name, text in texts.items()}


def _anchor_groups(text: str) -> List[List[str]]:
    """Anchors stacked on one rule, in file order."""
    groups: List[List[str]] = []
    last_end = -1
    for m in _ANCHOR_RE.finditer(text):
        if groups and text[last_end:m.start()].strip() == "":
            groups[-1].append(m.group(1))
        else:
            groups.append([m.group(1)])
        last_end = m.end()
    return groups


def _status(body: str) -> str:
    m = re.search(r"\*\*Status:\*\*\s*([^\n]*)", body)
    return m.group(1).strip().upper() if m else ""


def _fingerprint(body: str) -> str:
    lines = body.split("\n")[1:]  # drop the title line, which differs between copies
    kept = [_LABEL_RE.sub("", ln) for ln in lines if ln.strip() and not ln.strip().lstrip("-* ").lower().startswith(_SKIP_FIELDS)]
    return re.sub(r"\s+", " ", " ".join(kept)).strip().lower()


def check_rules(texts: Dict[str, str]) -> List[str]:
    """Returns the problems found in the rule files; an empty list means they are sound."""
    texts = _normalise(texts)
    core = texts.get(CORE_FILE, "")
    problems: List[str] = []
    index = _rl._Index(texts)

    per_file = {name: _ANCHOR_RE.findall(text) for name, text in texts.items()}
    seen: Dict[str, str] = {}
    for name, anchors in per_file.items():
        for anchor in anchors:
            if anchor in seen:
                where = name if seen[anchor] == name else f"{seen[anchor]} and {name}"
                problems.append(f"Anchor '{anchor}' is defined more than once ({where}).")
            seen.setdefault(anchor, name)

    for rid, target, anchor in _REGISTRY_RE.findall(core):
        target = target or CORE_FILE
        if anchor not in per_file.get(target, ()):
            problems.append(f"{rid}: the registry links to '{target}#{anchor}', which does not exist.")
            continue
        _, body = _rl._rule_text(index, anchor)
        if not body:
            problems.append(f"{rid}: the rule has no text.")
        elif len(body) > _rl.MAX_RULE_CHARS:
            problems.append(
                f"{rid}: its text is {len(body):,} characters; lookup_rule cuts it off at {_rl.MAX_RULE_CHARS:,}. Split the rule."
            )

    for own, text in texts.items():
        for target, anchor in _LINK_RE.findall(text):
            target = target or own
            if anchor not in per_file.get(target, ()):
                problems.append(f"{own} links to '{target}#{anchor}', which is not an anchor lookup_rule can follow.")

    defined: Set[str] = {a.upper() for a in seen}
    for text in texts.values():
        defined.update(_GATE_ID_RE.findall(text))
        defined.update(_MIGRATED_RE.findall(text))
    undefined = set()
    for text in texts.values():
        for token in _CITED_ID_RE.findall(text):
            if token not in defined and not any(c.upper() in defined for c in _rl._candidate_anchors(token)):
                undefined.add(token)
    for token in sorted(undefined):
        problems.append(f"{token} is cited but defined nowhere in the rule files.")

    by_print: Dict[str, str] = {}
    for name, text in texts.items():
        for group in _anchor_groups(text):
            if index.anchors.get(group[0], ("",))[0] != name:
                continue  # a duplicate anchor, already reported above
            _, body = _rl._rule_text(index, group[0])
            if not body or not _status(body).startswith("ACTIVE"):
                continue
            fp = _fingerprint(body)
            if len(fp) < MIN_DUPLICATE_CHARS:
                continue
            label = group[0].upper()
            if fp in by_print:
                problems.append(f"{by_print[fp]} and {label} are both ACTIVE with the same text; keep one and point the other at it.")
            else:
                by_print[fp] = label

    reference = texts.get(REFERENCE_FILE, "")
    for m in re.finditer(r'(?:<a name="[^"]+"></a>\n)+', reference):
        nxt = reference[m.end():].lstrip("\n").split("\n", 1)[0]
        if not _REFERENCE_HEADING_RE.match(nxt):
            first = _ANCHOR_RE.search(m.group(0)).group(1)
            problems.append(f"'{first}' in {REFERENCE_FILE} does not start with a '## [ID] Title' heading.")

    size = len(core.encode("utf-8"))
    if size >= CORE_MAX_BYTES:
        problems.append(f"{CORE_FILE} is {size:,} bytes; the always-loaded core must stay under {CORE_MAX_BYTES:,}.")
    return problems


def new_problems(before: Dict[str, str], after: Dict[str, str]) -> List[str]:
    """Problems present after an edit that were not there before it."""
    old: Iterable[str] = set(check_rules(before))
    return [p for p in check_rules(after) if p not in old]
