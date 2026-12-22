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
  - a threshold restated inline ('NAME (Dynamic: ...)') matches its System Thresholds entry
    (only that exact form, only thresholds whose System Thresholds label is in Title Case, and only
    in the rule files: engine_instructions/ is not scanned);
  - every rule ID a CONSOLIDATED / PROMOTED stub says its target covers is mentioned in that target;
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
_INLINE_THRESHOLD_RE = re.compile(r"\b([A-Z][A-Z0-9_]{3,}) \(Dynamic: ([^)]*)\)")
_STUB_RE = re.compile(r"(?:CONSOLIDATED|PROMOTED_TO_MANDATE) -> See \[[^\]]*\]\((?:rules_reference\.md|rules\.md)?#([^)\s]+)\)(.*)")
_GATE_ID_RE =re.compile(r"\*\*Id:\*\*\s*`?([A-Z][A-Z0-9_]+)")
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

    defined = _defined_ids(texts)
    undefined = set()
    for text in texts.values():
        for token in _CITED_ID_RE.findall(text):
            if not _is_defined(token, defined):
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

    problems.extend(_inline_threshold_problems(texts))
    problems.extend(_stub_scope_problems(texts, index))
    problems.extend(_rule_check_problems(texts, index))

    size = len(core.encode("utf-8"))
    if size >= CORE_MAX_BYTES:
        problems.append(f"{CORE_FILE} is {size:,} bytes; the always-loaded core must stay under {CORE_MAX_BYTES:,}.")
    return problems


def _defined_ids(texts: Dict[str, str]) -> Set[str]:
    """Every rule ID the rule files define: anchors, gate **Id:** fields and migrated IDs."""
    defined: Set[str] = set()
    for text in texts.values():
        defined.update(a.upper() for a in _ANCHOR_RE.findall(text))
        defined.update(_GATE_ID_RE.findall(text))
        defined.update(_MIGRATED_RE.findall(text))
    return defined


def _is_defined(token: str, defined: Set[str]) -> bool:
    return token in defined or any(c.upper() in defined for c in _rl._candidate_anchors(token))


def _threshold_values(core: str, name: str) -> Dict[str, str]:
    """Normal/Stressed (etc.) values of a System Thresholds entry such as '- **Protective Exit Session Drop:**'."""
    label = name.replace("_", " ").title()
    m = re.search(rf"^- \*\*{re.escape(label)}:\*\*\n((?:[ \t]+.*\n?)*)", core, re.MULTILINE)
    if not m:
        return {}
    return {k.lower(): v for k, v in re.findall(r"^\s+- \*\*([\w ]+?):\*\*\s*(-?[\d.]+)\s*$", m.group(1), re.MULTILINE)}


_RULE_CHECK_SECTION = "## Rule Check Thresholds"
_RULE_CHECK_ENTRY_RE = re.compile(r"^- \*\*(Check [^*:]+):\*\*\n((?:[ \t]+.*\n?)*)", re.MULTILINE)


_NUMBER_WORDS = {"two": 2.0, "three": 3.0, "four": 4.0, "five": 5.0, "six": 6.0, "seven": 7.0, "eight": 8.0, "nine": 9.0, "ten": 10.0}


def _rule_numbers(body: str) -> set:
    """Absolute values of every number in a rule's text; '10:30' also counts as 1030 and 'two' as 2."""
    nums = {abs(float(n)) for n in re.findall(r"\d+(?:\.\d+)?", body)}
    nums |= {v for w, v in _NUMBER_WORDS.items() if re.search(rf"\b{w}\b", body, re.IGNORECASE)}
    nums |= {float(h) * 100 + float(m) for h, m in re.findall(r"\b(\d{1,2}):(\d{2})\b", body)}
    return nums


def _rule_check_problems(texts: Dict[str, str], index: "_rl._Index") -> List[str]:
    """Every value in a Rule Check Thresholds entry must also appear in the text of the rule it names."""
    problems: List[str] = []
    for text in texts.values():
        start = text.find(_RULE_CHECK_SECTION)
        if start == -1:
            continue
        end = text.find("\n## ", start + len(_RULE_CHECK_SECTION))
        section = text[start:] if end == -1 else text[start:end + 1]
        for label, body in _RULE_CHECK_ENTRY_RE.findall(section):
            rule = re.search(r"^\s+- \*\*Rule:\*\*\s*(\S+)", body, re.MULTILINE)
            if not rule:
                problems.append(f"Rule Check Thresholds > {label} does not name its rule.")
                continue
            anchor = next((a for a in _rl._candidate_anchors(rule.group(1)) if a in index.anchors), None)
            if anchor is None:
                problems.append(f"Rule Check Thresholds > {label} names {rule.group(1)}, which has no rule text.")
                continue
            numbers = _rule_numbers(_rl._rule_text(index, anchor)[1])
            for key, value in re.findall(r"^\s+- \*\*(\w+):\*\*\s*(-?[\d.]+)\s*$", body, re.MULTILINE):
                if abs(float(value)) not in numbers:
                    problems.append(
                        f"Rule Check Thresholds > {label} > {key} is {value}, which {rule.group(1)}'s text does not state."
                    )
    return problems


def system_threshold_values(core: str, label: str) -> Dict[str, str]:
    """Values of the System Thresholds entry named `label` (e.g. 'Risk Free Rate'), keyed in lower case."""
    return _threshold_values(core, label.replace(" ", "_"))


def _inline_threshold_problems(texts: Dict[str, str]) -> List[str]:
    """A threshold restated inline as 'NAME (Dynamic: -2.0% Normal | -1.0% Stressed)' must match System Thresholds."""
    core = texts.get(CORE_FILE, "")
    problems: List[str] = []
    for text in texts.values():
        for name, body in _INLINE_THRESHOLD_RE.findall(text):
            master = _threshold_values(core, name)
            if not master:
                continue
            for value, label in re.findall(r"(-?\d+(?:\.\d+)?)%?\s+(\w+)", body):
                want = master.get(label.lower())
                if want is not None and float(want) != float(value):
                    problems.append(
                        f"{name} {label} is {value}% where it is restated inline, but System Thresholds says {want}."
                    )
    return problems


def _stub_scope_problems(texts: Dict[str, str], index: "_rl._Index") -> List[str]:
    """Every rule ID a CONSOLIDATED / PROMOTED stub's summary names must also appear in the rule it points at."""
    problems: List[str] = []
    for own, text in texts.items():
        for group in _anchor_groups(text):
            if index.anchors.get(group[0], ("",))[0] != own:
                continue
            _, body = _rl._rule_text(index, group[0])
            m = _STUB_RE.search(body)
            if not m:
                continue
            target_anchor, summary = m.group(1), m.group(2)
            if target_anchor not in index.anchors:
                continue  # reported as a broken link above
            _, target_body = _rl._rule_text(index, target_anchor)
            own_ids = {c.upper() for c in group}
            for token in sorted(set(_CITED_ID_RE.findall(summary))):
                if token.upper() in own_ids or token.lower() == target_anchor:
                    continue
                if not re.search(rf"\b{re.escape(token)}(?![A-Za-z0-9_])", target_body):
                    problems.append(
                        f"{group[0].upper()} says {target_anchor.upper()} covers {token}, but {target_anchor.upper()} does not mention it."
                    )
    return problems


_ENGINE_ID_RE = re.compile(r"\b(?:ENH|MANDATE)_(?:FIN_)?\d+(?:_[A-Z](?![A-Za-z0-9]))?")
# Rule IDs, lesson / procedure labels and step labels such as '9a' are names, not values.
_ENGINE_NAME_RE = re.compile(
    r"\b(?:ENH|MANDATE)_[A-Z0-9_]*(?:-\d+)?|\b(?:L|A)-\d+\b|\bPROC_\d+|\bLesson \d+|\b\d+[a-z]\b"
    r"|\b(?:8-K|10-[KQ]|S-[13]|144|424B\d?)\b"  # SEC form names
    r"|^\s*(?:[-*]\s+)?\d+\.\s|\(\d\)"  # list step numbers ('3. ') and item markers ('(1)')
)
_ENGINE_NUMBER_RE = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w])")
_ENGINE_TRIVIAL = {0.0, 1.0}


def _engine_line_numbers(line: str) -> Set[float]:
    rest = _ENGINE_NAME_RE.sub(" ", line)
    times = {float(h) * 100 + float(m) for h, m in re.findall(r"\b(\d{1,2}):(\d{2})\b", rest)}
    rest = re.sub(r"\b\d{1,2}:\d{2}\b", " ", rest)
    nums = {abs(float(n)) for n in _ENGINE_NUMBER_RE.findall(rest)} | times
    return nums - _ENGINE_TRIVIAL


def check_engine_files(rule_texts: Dict[str, str], engine_texts: Dict[str, str]) -> List[str]:
    """Problems in the Council's engine files (engine_instructions/*.md) measured against the rule files.

    Engine files keep one-line role notes; each rule's numbers live only in the rule files. So:
      - every ENH_ / MANDATE_ ID an engine file cites must be defined in the rule files;
      - a number on a line that cites rules must appear in the text of one of those rules, or the line
        restates (and may contradict) a value the rule files own. A nested line without IDs of its own
        (e.g. '  - **Directive:** ...' under '- **ENH_112 ...:**') belongs to the rules its parent cites.
    """
    rule_texts = _normalise(rule_texts)
    index = _rl._Index(rule_texts)
    defined = _defined_ids(rule_texts)
    numbers_of: Dict[str, Set[float]] = {}

    def rule_numbers(token: str) -> Set[float]:
        if token not in numbers_of:
            anchor = next((a for a in _rl._candidate_anchors(token) if a in index.anchors), None)
            numbers_of[token] = _rule_numbers(_rl._rule_text(index, anchor)[1]) if anchor else set()
        return numbers_of[token]

    problems: List[str] = []
    for name, text in sorted(_normalise(engine_texts).items()):
        undefined: Set[str] = set()
        parents: List[tuple] = []  # (indent, ids) of the enclosing list items
        for lineno, line in enumerate(text.split("\n"), 1):
            if not line.strip():
                continue
            if line.startswith("#"):
                parents = []
                continue
            indent = len(line) - len(line.lstrip())
            while parents and parents[-1][0] >= indent:
                parents.pop()
            own = sorted(set(_ENGINE_ID_RE.findall(line)))
            ids = own or (parents[-1][1] if parents else [])
            parents.append((indent, ids))
            if not ids:
                continue
            undefined.update(t for t in own if not _is_defined(t, defined))
            stated: Set[float] = set()
            for token in ids:
                stated |= rule_numbers(token)
            extra = sorted(n for n in _engine_line_numbers(line) if n not in stated)
            if extra:
                shown = ", ".join(f"{n:g}" for n in extra)
                problems.append(
                    f"{name}:{lineno} states {shown}, which {' / '.join(ids)} do not; "
                    "leave the number to the rule text."
                )
        for token in sorted(undefined):
            problems.append(f"{name} cites {token}, which the rule files do not define.")
    return problems


def new_problems(before: Dict[str, str], after: Dict[str, str]) -> List[str]:
    """Problems present after an edit that were not there before it."""
    old: Iterable[str] = set(check_rules(before))
    return [p for p in check_rules(after) if p not in old]
