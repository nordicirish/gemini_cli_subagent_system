"""
Owner-approved self-improvement proposals (trade lessons and trading rule changes).

Agents never change their own lessons or rules directly:
  * an agent's ``update_trade_lessons`` call is staged here as one ``lesson`` proposal per lesson;
  * ``[RULE_PROPOSAL]`` lines in a Review Log reply are staged as ``rule`` proposals.

Nothing is written until the owner clicks Apply in the UI (optionally after editing the text).
Applying a lesson appends it to the trade_lessons registry. Applying a rule replaces the
rule it names with the approved full text (or adds a new rule) in gem_trading_rules/ through ``tools.write_rule_file``, bound to a one-time owner approval for that exact content.

Proposals persist in context/improvement_proposals.json so they survive server restarts.
"""

import datetime
import itertools
import json
import os
import re
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    import rules_integrity
    import target_tuner
    from atomic_io import atomic_read_json, atomic_update_json
    from rule_lookup import _candidate_anchors
    from tool_registry import TRUSTED_SYSTEM_ROLES, get_active_caller_role
except ImportError:
    from python import rules_integrity
    from python import target_tuner
    from python.atomic_io import atomic_read_json, atomic_update_json
    from python.rule_lookup import _candidate_anchors
    from python.tool_registry import TRUSTED_SYSTEM_ROLES, get_active_caller_role

KIND_LESSON = "lesson"
KIND_RULE = "rule"
KIND_TARGET = "target"
KIND_ROTATION_TUNING = "rotation_tuning"
STATUS_PENDING = "pending"
STATUS_APPLIED = "applied"
STATUS_DISCARDED = "discarded"
STATUS_SUPERSEDED = "superseded"

CORE_RULES_FILE = "rules.md"
REFERENCE_RULES_FILE = "rules_reference.md"
REGISTRY_HEADING = "## Mandate Registry"
NEW_RULES_HEADING = "## Execution Protocols"
MAX_TEXT_CHARS = 2000
MAX_RULE_CHARS = 8000
MAX_STORED_RECORDS = 200
MAX_ROTATION_TUNE_PER_TURN = 2
DEFAULT_STORE_PATH = os.path.join("context", "improvement_proposals.json")
DEFAULT_RULES_PATH = os.path.join("gem_trading_rules", "rules.md")
REWRITE_PROMPT_PATH = os.path.join("prompts", "rule_rewrite_prompt.txt")
STEWARD_PROMPT_PATH = os.path.join("prompts", "rules_steward_audit_prompt.txt")
MAX_STEWARD_CORE_CHARS = 45000
MAX_STEWARD_FINDINGS = 5
MAX_STEWARD_SUMMARY_CHARS = 800
MAX_STEWARD_FINDING_CHARS = 1000

_RULE_ID_RE = re.compile(r"^(?:MANDATE|ENH|L)[-_ ]?[A-Z0-9_]+$|^[A-Z][A-Z0-9_\-]{2,40}$")
_ROT_RECO_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s.*actionable recommendations?", re.IGNORECASE)
_ROT_SECTION_END_RE = re.compile(r"^\s{0,3}(?:#{1,6}\s|---+\s*$|<details)")
_ROT_PAIR_RE = re.compile(r"^([a-z][a-z0-9_]{2,48})\s*=\s*(-?\d+(?:\.\d+)?)$")


class ImprovementNotFoundError(KeyError):
    """Unknown proposal id."""


class ImprovementStateError(RuntimeError):
    """Proposal is no longer pending."""


class ImprovementValidationError(ValueError):
    """Proposal text or fields are invalid."""


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def _clean_text(text: Any, limit: int = MAX_TEXT_CHARS) -> str:
    cleaned = str(text or "").replace("\r\n", "\n").strip()
    if not cleaned:
        raise ImprovementValidationError("Proposal text cannot be empty.")
    if len(cleaned) > limit:
        raise ImprovementValidationError(f"Proposal text must be at most {limit} characters.")
    return cleaned


def is_agent_caller() -> bool:
    """True when the active caller is an agent role (not the owner/UI/system context)."""
    return get_active_caller_role() not in TRUSTED_SYSTEM_ROLES


def parse_rule_proposal_line(line_text: str) -> Optional[Dict[str, str]]:
    """Parses '[RULE_PROPOSAL] RULE_ID — (ADD|MODIFY) text ... Justification: ...' prose into fields."""
    text = str(line_text or "").replace("**", "").replace("`", "").strip()
    text = re.sub(r"^\s*(?:[*\-+]|\d+[.)])\s+", "", text)
    m = re.match(r"^\[?RULE_PROPOSAL\]?[\s:]*", text, re.IGNORECASE)
    if not m:
        return None
    body = text[m.end():].strip()
    if not body:
        return None

    rule_id = "NEW_RULE"
    head = re.match(r"^([A-Z][A-Z0-9_\-]{1,40})\b[\s:]*[—–\-:]*\s*", body)
    # Rule ids are written in caps and carry a digit or underscore (MANDATE_52, ENH_259, L-18, NEW_RULE),
    # so a capitalised first word of prose ("Always ...") is never mistaken for one.
    if head and _RULE_ID_RE.match(head.group(1)) and re.search(r"[\d_\-]", head.group(1)):
        rule_id = head.group(1)
        body = body[head.end():].strip()

    action = "ADD"
    act = re.match(r"^\(?\s*(ADD|MODIFY)\s*\)?[\s:—–\-]*", body, re.IGNORECASE)
    if act:
        action = act.group(1).upper()
        body = body[act.end():].strip()
    elif re.search(r"\bmodify\b", body[:80], re.IGNORECASE):
        action = "MODIFY"

    justification = ""
    jm = re.search(r"\b(?:Justification|Evidence)\s*:\s*", body, re.IGNORECASE)
    if jm:
        justification = body[jm.end():].strip()
        body = body[:jm.start()].strip().rstrip(".;,— -")
    body = body.strip().strip('"“”').strip()
    if not body:
        return None
    return {"rule_id": rule_id, "action": action, "text": body, "justification": justification}


def extract_rule_proposals(response_text: str) -> List[Dict[str, str]]:
    """Extracts every [RULE_PROPOSAL] bullet from a markdown reply."""
    found: List[Dict[str, str]] = []
    for line in str(response_text or "").splitlines():
        if "RULE_PROPOSAL" not in line.upper():
            continue
        parsed = parse_rule_proposal_line(line)
        if parsed:
            found.append(parsed)
    return found


def _load_sector_rotation_module():
    try:
        import sector_rotation
        return sector_rotation
    except ImportError:
        from python import sector_rotation
        return sector_rotation


def parse_rotation_tune_line(line_text: str) -> Optional[Dict[str, Any]]:
    """Parses '[ROTATION_TUNE] key=val[, key2=val2] — summary. Justification: ...' fail-closed."""
    text = str(line_text or "").replace("**", "").replace("`", "").strip()
    text = re.sub(r"^\s*(?:[*\-+]|\d+[.)])\s+", "", text)
    m = re.match(r"^\[?ROTATION_TUNE\]?[\s:]*", text, re.IGNORECASE)
    if not m:
        return None
    body = text[m.end():].strip()
    if not body:
        return None

    justification = ""
    jm = re.search(r"\b(?:Justification|Evidence)\s*:\s*", body, re.IGNORECASE)
    if jm:
        justification = body[jm.end():].strip()
        body = body[:jm.start()].strip().rstrip(".;,— -")

    sep = re.search(r"\s+[—–]\s+|\s+--\s+|\s+-\s+", body)
    if sep:
        assign_part = body[:sep.start()].strip()
        summary_text = body[sep.end():].strip().strip('"“”').strip()
    else:
        assign_part = body
        summary_text = ""

    raw_pairs: Dict[str, str] = {}
    tokens = [tok.strip() for tok in assign_part.split(",")]
    if not tokens or any(not tok for tok in tokens):
        return None
    for tok in tokens:
        pm = _ROT_PAIR_RE.match(tok)
        if not pm:
            return None
        key = pm.group(1)
        if key in raw_pairs:
            return None
        raw_pairs[key] = pm.group(2)
    if not raw_pairs:
        return None

    try:
        validated = _load_sector_rotation_module().validate_threshold_updates(raw_pairs)
    except ValueError:
        return None

    if not summary_text:
        summary_text = "Update sector rotation thresholds: " + ", ".join(f"{k}={v}" for k, v in validated.items())
    return {"changes": validated, "text": summary_text, "justification": justification}


def extract_rotation_tune_proposals(response_text: str) -> List[Dict[str, Any]]:
    """Extracts up to MAX_ROTATION_TUNE_PER_TURN valid [ROTATION_TUNE] bullets from Actionable Recommendations."""
    found: List[Dict[str, Any]] = []
    in_section = False
    in_fence = False
    for line in str(response_text or "").splitlines():
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if _ROT_RECO_HEADING_RE.match(line):
            in_section = True
            continue
        if not in_section:
            continue
        if _ROT_SECTION_END_RE.match(line):
            in_section = False
            continue
        if "ROTATION_TUNE" not in line.upper():
            continue
        parsed = parse_rotation_tune_line(line)
        if parsed:
            found.append(parsed)
            if len(found) >= MAX_ROTATION_TUNE_PER_TURN:
                break
    return found


def _rule_at_start(text: str) -> str:
    """The rule that text starts with, up to the next rule, heading or divider."""
    title, *rest = text.split("\n")
    heading = re.match(r"#+ ", title)
    lines = [title]
    for line in rest:
        if line.lstrip().startswith("<a name="):
            break
        if heading:
            sub = re.match(r"#+ ", line)
            if (sub and len(sub.group(0)) <= len(heading.group(0))) or line.strip() == "---":
                break
        elif line.strip() and not line[0].isspace():
            break
        lines.append(line)
    return "\n".join(lines).rstrip()


def find_rule(texts: Dict[str, str], rule_id: str) -> Optional[Tuple[str, int, str]]:
    """Returns (file name, offset, rule text); a consolidated rule leads to its replacement."""
    anchors = _candidate_anchors(rule_id)
    for _ in range(3):
        for anchor, (name, text) in itertools.product(anchors, texts.items()):
            m = re.search(rf'<a name="{re.escape(anchor)}"></a>(?:\s*<a name="[^"]+"></a>)*\s*(?=\S)', text)
            if m:
                break
        else:
            return None
        rule = _rule_at_start(text[m.end():])
        moved = re.search(r"CONSOLIDATED -> See \[[^\]]*\]\([\w.]*#([^)\s]+)\)", rule)
        if not moved:
            return name, m.end(), rule
        anchors = [moved.group(1)]
    return None


def check_rewrite(current: str, new: str) -> None:
    """Rejects a rewrite that changes nothing, renames the rule or would spill into the rules around it."""
    if new == current:
        raise ImprovementValidationError("The new text is the same as the current rule.")
    if new.split("\n")[0].rstrip() != current.split("\n")[0].rstrip():
        raise ImprovementValidationError("Keep the rule's first line as it is.")
    if _rule_at_start(new) != new:
        raise ImprovementValidationError("The new text must stay one rule, without new headings, dividers or rules.")


def draft_rewrites(items: List[Dict[str, Any]], generate: Callable[[str], str]) -> List[str]:
    """Full new text for each item's rule. Keeps the current text where the model's draft is missing or unusable."""
    with open(REWRITE_PROMPT_PATH, "r", encoding="utf-8") as f:
        template = f.read()
    blocks = [
        f'<item id="{n}">\n<current_rule>\n{item["current_text"]}\n</current_rule>\n'
        f'<requested_change>\n{item["change"]}\n</requested_change>\n</item>'
        for n, item in enumerate(items, start=1)
    ]
    reply = generate(template.replace("{items}", "\n".join(blocks))).replace("\r\n", "\n")
    drafts = dict(re.findall(r'<rule id="(\d+)">\s*\n(.*?)\n\s*</rule>', reply, re.DOTALL))
    texts = []
    for n, item in enumerate(items, start=1):
        draft = drafts.get(str(n), "").strip()
        try:
            check_rewrite(item["current_text"], draft)
            texts.append(_clean_text(draft, MAX_RULE_CHARS))
        except ImprovementValidationError:
            texts.append(item["current_text"])
    return texts


def _extract_json_object(raw: str) -> Optional[Dict[str, Any]]:
    """Extracts the first valid JSON object from a model reply (tolerating markdown fences)."""
    text = str(raw or "").strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*\n(.*?)\n\s*```", text, re.IGNORECASE | re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start:end + 1])
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None
    return None


def _normalize_steward_review(raw: Any) -> Optional[Dict[str, Any]]:
    """Validates and normalizes a single steward audit result dict."""
    if not isinstance(raw, dict):
        return None
    verdict = str(raw.get("verdict") or "").strip().upper()
    if verdict not in {"CLEAN", "FINDINGS", "UNAVAILABLE"}:
        verdict = "FINDINGS" if raw.get("findings") else "CLEAN"
    change_class = str(raw.get("change_class") or "").strip().upper()
    if change_class not in {"A", "B"}:
        change_class = "UNKNOWN"
    summary = str(raw.get("summary") or "").strip()[:MAX_STEWARD_SUMMARY_CHARS]
    raw_findings = raw.get("findings")
    findings: List[str] = []
    if isinstance(raw_findings, list):
        for entry in raw_findings:
            cleaned = str(entry or "").strip()
            if cleaned:
                findings.append(cleaned[:MAX_STEWARD_FINDING_CHARS])
            if len(findings) >= MAX_STEWARD_FINDINGS:
                break
    if findings and verdict == "CLEAN":
        verdict = "FINDINGS"
    normalized = {
        "verdict": verdict,
        "change_class": change_class,
        "summary": summary,
        "findings": findings,
    }
    if isinstance(raw.get("incorporated"), bool):
        normalized["incorporated"] = raw["incorporated"]
    return normalized


def audit_rule_proposals(
    items: List[Dict[str, Any]],
    rules_texts: Dict[str, str],
    generate: Callable[[str], str],
) -> List[Optional[Dict[str, Any]]]:
    """Runs a read-only Rules Steward audit over proposed rule additions/rewrites in one batched call."""
    if not items or not rules_texts:
        return [None] * len(items)
    core_rules = (rules_texts.get(CORE_RULES_FILE) or "").strip()
    if not core_rules:
        return [None] * len(items)
    if len(core_rules) > MAX_STEWARD_CORE_CHARS:
        core_rules = core_rules[:MAX_STEWARD_CORE_CHARS] + "\n...[truncated for prompt budget]"
    with open(STEWARD_PROMPT_PATH, "r", encoding="utf-8") as f:
        template = f.read()
    blocks: List[str] = []
    for n, item in enumerate(items, start=1):
        parts = [
            f'<item id="{n}" rule_id="{item.get("rule_id") or "NEW_RULE"}" action="{item.get("action") or "ADD"}">'
        ]
        if item.get("current_text"):
            parts.append(f"<current_rule>\n{item['current_text']}\n</current_rule>")
        if item.get("change"):
            parts.append(f"<requested_change>\n{item['change']}\n</requested_change>")
        parts.append(f"<proposed_rule>\n{item.get('text') or ''}\n</proposed_rule>")
        if item.get("justification"):
            parts.append(f"<justification>\n{item['justification']}\n</justification>")
        parts.append("</item>")
        blocks.append("\n".join(parts))

    prompt = template.replace("{core_rules}", core_rules).replace("{items}", "\n".join(blocks))
    reply = generate(prompt)
    parsed = _extract_json_object(reply)
    reviews_raw = parsed.get("reviews") if isinstance(parsed, dict) else None
    by_id: Dict[str, Dict[str, Any]] = {}
    if isinstance(reviews_raw, list):
        for entry in reviews_raw:
            if not isinstance(entry, dict):
                continue
            item_id = str(entry.get("id") or "").strip()
            normalized = _normalize_steward_review(entry)
            if item_id and normalized is not None:
                by_id[item_id] = normalized
    if not by_id:
        fallback = {
            "verdict": "UNAVAILABLE",
            "change_class": "UNKNOWN",
            "summary": "Rules Steward audit could not be parsed; review manually before applying.",
            "findings": [],
        }
        return [dict(fallback) for _ in items]
    return [by_id.get(str(n)) for n in range(1, len(items) + 1)]


def incorporate_steward_findings(
    items: List[Dict[str, Any]],
    reviews: List[Optional[Dict[str, Any]]],
    generate: Callable[[str], str],
) -> Tuple[List[str], List[Optional[Dict[str, Any]]]]:
    """Revises proposed rule texts to incorporate Rules Steward FINDINGS before staging for approval.

    Only items with verdict == "FINDINGS" and non-empty findings trigger a revision call.
    Falls back safely to the previous valid text if a revised draft is missing or invalid.
    """
    final_texts = [str(item.get("text") or "") for item in items]
    updated_reviews: List[Optional[Dict[str, Any]]] = [
        dict(r) if isinstance(r, dict) else r for r in reviews
    ]
    targets = [
        idx for idx, rev in enumerate(updated_reviews)
        if isinstance(rev, dict) and rev.get("verdict") == "FINDINGS" and rev.get("findings")
    ]
    if not targets:
        return final_texts, updated_reviews

    with open(REWRITE_PROMPT_PATH, "r", encoding="utf-8") as f:
        template = f.read()

    blocks: List[str] = []
    for n, idx in enumerate(targets, start=1):
        item = items[idx]
        rev = updated_reviews[idx] or {}
        feedback_lines: List[str] = []
        if rev.get("summary"):
            feedback_lines.append(f"Summary: {rev['summary']}")
        for finding in rev.get("findings") or []:
            feedback_lines.append(f"- {finding}")
        feedback = "\n".join(feedback_lines)
        if item.get("current_text"):
            blocks.append(
                f'<item id="{n}">\n'
                f'<current_rule>\n{item["current_text"]}\n</current_rule>\n'
                f'<draft_rule>\n{item["text"]}\n</draft_rule>\n'
                f'<requested_change>\n{item.get("change") or ""}\n</requested_change>\n'
                f'<steward_feedback>\n{feedback}\n</steward_feedback>\n'
                f'</item>'
            )
        else:
            just_block = f'\n<justification>\n{item["justification"]}\n</justification>' if item.get("justification") else ""
            blocks.append(
                f'<item id="{n}">\n'
                f'<proposed_rule>\n{item["text"]}\n</proposed_rule>{just_block}\n'
                f'<steward_feedback>\n{feedback}\n</steward_feedback>\n'
                f'</item>'
            )

    reply = generate(template.replace("{items}", "\n".join(blocks))).replace("\r\n", "\n")
    drafts = dict(re.findall(r'<rule id="(\d+)">\s*\n(.*?)\n\s*</rule>', reply, re.DOTALL))

    for n, idx in enumerate(targets, start=1):
        item = items[idx]
        rev = updated_reviews[idx]
        assert isinstance(rev, dict)
        raw_draft = drafts.get(str(n), "").strip()
        if not raw_draft:
            rev["incorporated"] = False
            continue
        try:
            if item.get("current_text"):
                check_rewrite(item["current_text"], raw_draft)
                cleaned = _clean_text(raw_draft, MAX_RULE_CHARS)
            else:
                cleaned = _clean_text(raw_draft, MAX_TEXT_CHARS)
            if cleaned != final_texts[idx]:
                final_texts[idx] = cleaned
                rev["incorporated"] = True
            else:
                rev["incorporated"] = False
        except ImprovementValidationError:
            rev["incorporated"] = False

    return final_texts, updated_reviews


def _append_to_section(text: str, heading: str, block: str) -> str:
    m = re.search(rf"^{re.escape(heading)}[ \t]*$", text, re.MULTILINE)
    if m is None:
        return f"{text.rstrip()}\n\n{heading}\n{block}"
    nxt = re.search(r"^## ", text[m.end():], re.MULTILINE)
    end = len(text) if nxt is None else m.end() + nxt.start()
    return text[:end].rstrip("\n") + "\n" + block + ("\n" + text[end:] if nxt else "")


def merge_rule_change(texts: Dict[str, str], record: Dict[str, Any], text: str, approved_at: str) -> Tuple[str, str, str]:
    """Replaces the rule an approved change names, or adds a new rule if there is none.

    texts maps rule file names to their content. Returns (changed file, its new content, rule id).
    """
    rule_id = record.get("rule_id") or "NEW_RULE"
    found = find_rule(texts, rule_id)
    current = record.get("current_text")
    if found or current:
        if not found or found[2] != current:
            raise ImprovementStateError("This rule has changed since the proposal was written. Run Review Log again.")
        check_rewrite(current, text)
        name, start, _ = found
        return name, texts[name][:start] + text + texts[name][start + len(current):], rule_id

    core = texts[CORE_RULES_FILE]
    number = max([int(n) for t in texts.values() for n in re.findall(r"\bA-(\d+)\b", t)] or [0]) + 1
    new_id, anchor = f"A-{number}", f"amendment_a_{number}"
    summary = " ".join(text.split())
    title = rule_id if rule_id != "NEW_RULE" else summary[:90].rstrip() + ("…" if len(summary) > 90 else "")
    lines = [
        "",
        f'<a name="{anchor}"></a>',
        f"### [{new_id}] {title}",
        f"- **Status:** ACTIVE (owner-approved {approved_at[:10]}, `{record['id']}`)",
        "- **Content:** " + text.replace("\n", "\n  "),
    ]
    if record.get("justification"):
        lines.append(f"- **Justification:** {record['justification']}")
    core = _append_to_section(core, REGISTRY_HEADING, f"- [{new_id}](#{anchor}): {title}\n")
    return CORE_RULES_FILE, _append_to_section(core, NEW_RULES_HEADING, "\n".join(lines) + "\n"), new_id


class ImprovementProposalStore:
    """Persistent queue of agent-proposed lessons and rule changes awaiting owner approval."""

    def __init__(
        self,
        store_path: str = DEFAULT_STORE_PATH,
        rules_path: str = DEFAULT_RULES_PATH,
        service_factory: Optional[Callable[[], Any]] = None,
        rules_writer: Optional[Callable[[str, str], Any]] = None,
    ):
        self.store_path = store_path
        self.rules_path = rules_path
        self._service_factory = service_factory
        self._rules_writer = rules_writer
        self._lock = threading.RLock()
        self.current_turn_id: Optional[str] = None

    # --- persistence -----------------------------------------------------------------

    def _read_all(self) -> List[Dict[str, Any]]:
        data = atomic_read_json(self.store_path, default={"proposals": []}) if os.path.exists(self.store_path) else {}
        items = data.get("proposals") if isinstance(data, dict) else None
        return [x for x in (items or []) if isinstance(x, dict)]

    def _mutate(self, fn: Callable[[List[Dict[str, Any]]], Any]) -> Any:
        result_box: Dict[str, Any] = {}

        def _apply(current: Any) -> Dict[str, Any]:
            items = current.get("proposals") if isinstance(current, dict) else None
            items = [x for x in (items or []) if isinstance(x, dict)]
            result_box["value"] = fn(items)
            if len(items) > MAX_STORED_RECORDS:
                # Never drop pending proposals; trim the oldest resolved ones first.
                pending = [x for x in items if x.get("status") == STATUS_PENDING]
                resolved = [x for x in items if x.get("status") != STATUS_PENDING]
                keep_resolved = max(0, MAX_STORED_RECORDS - len(pending))
                items = (resolved[-keep_resolved:] if keep_resolved else []) + pending
                items.sort(key=lambda x: x.get("created_at") or "")
            return {"proposals": items}

        with self._lock:
            parent = os.path.dirname(self.store_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            atomic_update_json(self.store_path, _apply, default_factory=lambda: {"proposals": []})
        return result_box.get("value")

    # --- staging ---------------------------------------------------------------------

    def _stage(self, record: Dict[str, Any]) -> Dict[str, Any]:
        def _fn(items: List[Dict[str, Any]]) -> Dict[str, Any]:
            key = (record["kind"], _norm(record["text"]), _norm(record.get("change")))
            for existing in items:
                if existing.get("status") == STATUS_PENDING and (
                    existing.get("kind"), _norm(existing.get("text")), _norm(existing.get("change"))
                ) == key:
                    return dict(existing)
            rule_id = record.get("rule_id")
            if (
                record.get("kind") == KIND_RULE
                and record.get("action") == "MODIFY"
                and rule_id
                and rule_id != "NEW_RULE"
            ):
                now_iso = _utc_now_iso()
                for existing in items:
                    if (
                        existing.get("status") == STATUS_PENDING
                        and existing.get("kind") == KIND_RULE
                        and existing.get("action") == "MODIFY"
                        and existing.get("rule_id") == rule_id
                    ):
                        existing["status"] = STATUS_SUPERSEDED
                        existing["resolved_at"] = now_iso
                        existing["superseded_by"] = record["id"]
            items.append(record)
            return dict(record)

        return self._mutate(_fn)

    def _base_record(self, kind: str, text: str, source: str, turn_id: Optional[str], limit: int = MAX_TEXT_CHARS) -> Dict[str, Any]:
        return {
            "id": f"imp-{uuid.uuid4().hex[:12]}",
            "kind": kind,
            "status": STATUS_PENDING,
            "text": _clean_text(text, limit),
            "source": str(source or "Agent")[:64],
            "turn_id": turn_id or self.current_turn_id,
            "created_at": _utc_now_iso(),
        }

    def stage_lesson(self, text: str, ticker: str = "PORTFOLIO", source: str = "Agent", turn_id: Optional[str] = None) -> Dict[str, Any]:
        rec = self._base_record(KIND_LESSON, text, source, turn_id)
        sym = str(ticker or "").strip().upper()
        rec["ticker"] = sym if (sym and len(sym) <= 10) else "PORTFOLIO"
        return self._stage(rec)

    def stage_rule(
        self,
        rule_id: str,
        text: str,
        action: str = "ADD",
        justification: str = "",
        source: str = "Review Engine",
        turn_id: Optional[str] = None,
        current_text: Optional[str] = None,
        change: str = "",
        steward_review: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Stages a new rule or, with current_text, the full replacement text of an existing one."""
        rec = self._base_record(KIND_RULE, text, source, turn_id, MAX_RULE_CHARS if current_text else MAX_TEXT_CHARS)
        if current_text:
            rec.update(current_text=current_text, change=change)
        rec["rule_id"] = (str(rule_id or "NEW_RULE").strip().upper() or "NEW_RULE")[:48]
        rec["action"] = "MODIFY" if str(action or "").upper() == "MODIFY" else "ADD"
        rec["justification"] = str(justification or "").strip()[:MAX_TEXT_CHARS]
        normalized_steward = _normalize_steward_review(steward_review) if steward_review is not None else None
        if normalized_steward is not None:
            rec["steward_review"] = normalized_steward
        return self._stage(rec)

    def stage_rule_changes(
        self,
        proposals: List[Dict[str, str]],
        generate: Callable[[str], str],
        turn_id: Optional[str] = None,
        steward_audit: Optional[Callable[[str], str]] = None,
        on_held_back: Optional[Callable[[str, Optional[Dict[str, Any]]], None]] = None,
    ) -> List[Dict[str, Any]]:
        """Stages one card per rule; when steward_audit is given, incorporates FINDINGS, re-audits once, and stages only CLEAN rules."""
        texts = self._read_rules()
        new_rules: List[Dict[str, str]] = []
        changed: Dict[Tuple[str, int], Dict[str, Any]] = {}
        for prop in proposals:
            found = find_rule(texts, prop["rule_id"])
            if not found:
                new_rules.append(prop)
                continue
            name, start, current = found
            item = changed.setdefault((name, start), {**prop, "current_text": current, "change": "", "justification": ""})
            item["change"] = f"{item['change']}\n{prop['action']}: {prop['text']}".strip()
            item["justification"] = f"{item['justification']} {prop['justification']}".strip()
        items = list(changed.values())
        drafts = draft_rewrites(items, generate) if items else []

        audit_inputs: List[Dict[str, Any]] = [
            {
                "rule_id": prop["rule_id"],
                "action": prop["action"],
                "text": prop["text"],
                "justification": prop["justification"],
            }
            for prop in new_rules
        ] + [
            {
                "rule_id": item["rule_id"],
                "action": "MODIFY",
                "text": text,
                "current_text": item["current_text"],
                "change": item["change"],
                "justification": item["justification"],
            }
            for item, text in zip(items, drafts)
        ]
        enforce_steward = steward_audit is not None and bool(audit_inputs) and bool(texts)
        steward_reviews: List[Optional[Dict[str, Any]]] = (
            audit_rule_proposals(audit_inputs, texts, steward_audit)
            if enforce_steward
            else [None] * len(audit_inputs)
        )
        final_texts, steward_reviews = incorporate_steward_findings(
            audit_inputs, steward_reviews, generate
        )

        # Single re-audit pass on revised items so incorporated fixes can clear as CLEAN.
        if enforce_steward:
            revised_indices = [
                idx for idx, rev in enumerate(steward_reviews)
                if isinstance(rev, dict) and rev.get("incorporated") is True
            ]
            if revised_indices:
                re_audit_inputs = [
                    {**audit_inputs[idx], "text": final_texts[idx]}
                    for idx in revised_indices
                ]
                re_reviews = audit_rule_proposals(re_audit_inputs, texts, steward_audit)
                for idx, rev in zip(revised_indices, re_reviews):
                    if isinstance(rev, dict):
                        updated = dict(rev)
                        updated["incorporated"] = True
                        steward_reviews[idx] = updated

        staged: List[Dict[str, Any]] = []
        split = len(new_rules)
        for prop, final_text, review in zip(new_rules, final_texts[:split], steward_reviews[:split]):
            if enforce_steward and (not isinstance(review, dict) or review.get("verdict") != "CLEAN"):
                if on_held_back is not None:
                    on_held_back(prop["rule_id"], review)
                continue
            staged.append(self.stage_rule(
                prop["rule_id"], final_text, prop["action"], prop["justification"],
                turn_id=turn_id, steward_review=review,
            ))
        for item, final_text, review in zip(items, final_texts[split:], steward_reviews[split:]):
            if enforce_steward and (not isinstance(review, dict) or review.get("verdict") != "CLEAN"):
                if on_held_back is not None:
                    on_held_back(item["rule_id"], review)
                continue
            staged.append(self.stage_rule(
                item["rule_id"], final_text, "MODIFY", item["justification"], turn_id=turn_id,
                current_text=item["current_text"], change=item["change"], steward_review=review,
            ))
        return staged

    def stage_target(self, ticker: str, scale: float, text: str) -> Dict[str, Any]:
        rec = self._base_record(KIND_TARGET, text, "the daily target check", None)
        return self._stage({**rec, "ticker": ticker, "scale": scale})

    def stage_rotation_tuning(
        self,
        changes: Dict[str, Any],
        text: str,
        justification: str = "",
        source: str = "Review Engine",
        turn_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Stages validated sector-rotation threshold updates as an owner-approval card."""
        sr = _load_sector_rotation_module()
        try:
            validated = sr.validate_threshold_updates(changes)
        except ValueError as exc:
            raise ImprovementValidationError(str(exc)) from exc
        current = sr.get_thresholds()
        effective = {k: v for k, v in validated.items() if str(current.get(k)) != str(v)}
        if not effective:
            raise ImprovementValidationError("Proposed thresholds already match active settings.")
        prev_vals = {k: current.get(k) for k in effective}
        key_set = set(effective.keys())

        def _fn(items: List[Dict[str, Any]]) -> Dict[str, Any]:
            for existing in items:
                if existing.get("status") == STATUS_PENDING and existing.get("kind") == KIND_ROTATION_TUNING:
                    if existing.get("changes") == effective:
                        return dict(existing)
                    if set((existing.get("changes") or {}).keys()) & key_set:
                        existing["status"] = "superseded"
                        existing["resolved_at"] = _utc_now_iso()
            rec = self._base_record(KIND_ROTATION_TUNING, text, source, turn_id)
            rec["changes"] = dict(effective)
            rec["previous_values"] = prev_vals
            rec["justification"] = str(justification or "").strip()[:MAX_TEXT_CHARS]
            items.append(rec)
            return dict(rec)

        return self._mutate(_fn)

    def discard_pending_rotation_tuning(self, reason: str = "superseded") -> int:
        """Marks all pending sector-rotation tuning proposals as resolved (e.g. after owner reset)."""
        now_iso = _utc_now_iso()

        def _fn(items: List[Dict[str, Any]]) -> int:
            count = 0
            for existing in items:
                if existing.get("status") == STATUS_PENDING and existing.get("kind") == KIND_ROTATION_TUNING:
                    existing["status"] = reason
                    existing["resolved_at"] = now_iso
                    count += 1
            return count

        return int(self._mutate(_fn) or 0)

    # --- queries ---------------------------------------------------------------------

    def get(self, proposal_id: str) -> Dict[str, Any]:
        for item in self._read_all():
            if item.get("id") == proposal_id:
                return dict(item)
        raise ImprovementNotFoundError(proposal_id)

    def list(self, status: Optional[str] = STATUS_PENDING, turn_id: Optional[str] = None) -> List[Dict[str, Any]]:
        items = self._read_all()
        return [
            dict(x) for x in items
            if (status is None or x.get("status") == status) and (turn_id is None or x.get("turn_id") == turn_id)
        ]

    # --- resolution ------------------------------------------------------------------

    def _resolve(
        self,
        proposal_id: str,
        new_status: str,
        extra: Dict[str, Any],
        supersede_rule_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        def _fn(items: List[Dict[str, Any]]) -> Dict[str, Any]:
            for item in items:
                if item.get("id") == proposal_id:
                    if item.get("status") != STATUS_PENDING:
                        raise ImprovementStateError(f"Proposal {proposal_id} is already {item.get('status')}.")
                    now_iso = _utc_now_iso()
                    item["status"] = new_status
                    item["resolved_at"] = now_iso
                    item.update(extra)
                    if (
                        new_status == STATUS_APPLIED
                        and supersede_rule_id
                        and supersede_rule_id != "NEW_RULE"
                    ):
                        for other in items:
                            if (
                                other.get("id") != proposal_id
                                and other.get("status") == STATUS_PENDING
                                and other.get("kind") == KIND_RULE
                                and other.get("action") == "MODIFY"
                                and other.get("rule_id") == supersede_rule_id
                            ):
                                other["status"] = STATUS_SUPERSEDED
                                other["resolved_at"] = now_iso
                                other["superseded_by"] = proposal_id
                    return dict(item)
            raise ImprovementNotFoundError(proposal_id)

        return self._mutate(_fn)

    def discard(self, proposal_id: str, status: str = STATUS_DISCARDED) -> Dict[str, Any]:
        return self._resolve(proposal_id, status, {})

    def apply(self, proposal_id: str, edited_text: Optional[str] = None) -> Dict[str, Any]:
        """Owner approval: writes the (optionally edited) lesson or rule change, then marks it applied."""
        if is_agent_caller():
            raise PermissionError("Only the owner can apply improvement proposals.")
        with self._lock:
            record = self.get(proposal_id)
            if record.get("status") != STATUS_PENDING:
                raise ImprovementStateError(f"Proposal {proposal_id} is already {record.get('status')}.")
            limit = MAX_RULE_CHARS if record.get("current_text") else MAX_TEXT_CHARS
            text = _clean_text(edited_text, limit) if edited_text is not None else record["text"]
            if record["kind"] == KIND_LESSON:
                result = append_owner_lesson(
                    self._service(), text, record.get("ticker") or "PORTFOLIO",
                    source=f"OWNER_APPROVED_{(record.get('source') or 'AGENT').upper().replace(' ', '_')}"[:64],
                )
                extra = {"applied_text": text, "duplicate": result["duplicate"]}
            elif record["kind"] == KIND_RULE:
                extra = {"applied_text": text, **self._apply_rule(record, text)}
            elif record["kind"] == KIND_TARGET:
                target_tuner.set_scale(record["ticker"], record["scale"])
                extra = {}
            elif record["kind"] == KIND_ROTATION_TUNING:
                sr = _load_sector_rotation_module()
                changes = record.get("changes") or {}
                prev_expected = record.get("previous_values") if isinstance(record.get("previous_values"), dict) else {}
                current_active = sr.get_thresholds()
                for k in changes:
                    if k in prev_expected and str(current_active.get(k)) != str(prev_expected.get(k)):
                        raise ImprovementStateError(
                            f"Sector rotation threshold '{k}' changed since this proposal was written. Run Review Log again."
                        )
                meta = sr.update_thresholds(changes, source="owner_approved_review")
                extra = {"applied_changes": dict(changes), "active_thresholds": meta["active"]}
            else:
                raise ImprovementValidationError(f"Unknown proposal kind: {record.get('kind')}")
            supersede_rule_id = (
                record.get("rule_id")
                if (record.get("kind") == KIND_RULE and record.get("action") == "MODIFY")
                else None
            )
            return self._resolve(proposal_id, STATUS_APPLIED, extra, supersede_rule_id=supersede_rule_id)

    def _service(self) -> Any:
        if self._service_factory is not None:
            return self._service_factory()
        try:
            from persistence import get_persistence_service
        except ImportError:
            from python.persistence import get_persistence_service
        return get_persistence_service()

    def _read_rules(self) -> Dict[str, str]:
        texts: Dict[str, str] = {}
        for name in (CORE_RULES_FILE, REFERENCE_RULES_FILE):
            path = os.path.join(os.path.dirname(self.rules_path), name)
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    texts[name] = f.read()
        return texts

    def _apply_rule(self, record: Dict[str, Any], text: str) -> Dict[str, Any]:
        rules_dir = os.path.dirname(self.rules_path)
        approved_at = _utc_now_iso()
        before = self._read_rules()
        name, new_content, rule_id = merge_rule_change(before, record, text, approved_at)
        broken = rules_integrity.new_problems(before, {**before, name: new_content})
        if broken:
            raise ImprovementValidationError(
                "Nothing was written: this change would break the rule files. " + " ".join(broken[:3])
            )
        if self._rules_writer is not None:
            self._rules_writer(name, new_content)
        else:
            try:
                import tools
                from tool_registry import GLOBAL_OWNER_APPROVAL
            except ImportError:
                from python import tools
                from python.tool_registry import GLOBAL_OWNER_APPROVAL
            # Bind a one-time owner approval to exactly this file and content, then go through the guarded writer.
            GLOBAL_OWNER_APPROVAL.grant_one_time_approval("update_rules", os.path.join(rules_dir, name), new_content)
            tools.write_rule_file(name, new_content)
        return {"amendment_id": rule_id, "approved_at": approved_at}


def append_owner_lesson(service: Any, lesson_text: str, ticker: str = "PORTFOLIO", source: str = "OWNER_APPROVED_REVIEW") -> Dict[str, Any]:
    """Appends one owner-approved lesson to the trade_lessons registry (dedup by exact text)."""
    try:
        from tool_registry import authorize_financial_mutation
    except ImportError:
        from python.tool_registry import authorize_financial_mutation
    lesson_text = _clean_text(lesson_text)
    sym = str(ticker or "").strip().upper()
    sym = sym if (sym and len(sym) <= 10) else "PORTFOLIO"
    entry = {
        "date": datetime.datetime.now().strftime("%Y-%m-%d"),
        "ticker": sym,
        "lesson": lesson_text,
        "source": str(source or "OWNER_APPROVED_REVIEW").strip()[:64],
    }
    authorize_financial_mutation(
        operation_name="update_trade_lessons",
        target_resource="context/trade_lessons.json",
        payload=entry,
    )
    existing = service.get_trade_lessons()
    lessons_list = list(existing) if isinstance(existing, list) else []
    already = any(
        isinstance(x, dict) and str(x.get("lesson") or x.get("rule") or "").strip() == lesson_text
        for x in lessons_list
    )
    if not already:
        lessons_list.append(entry)
        service.save_trade_lessons(lessons_list)
    return {"entry": entry, "duplicate": already, "total_lessons": len(lessons_list)}


def lesson_items_from_payload(parsed: Any) -> List[Dict[str, str]]:
    """Normalizes an update_trade_lessons payload (list/dict/str) into [{'text','ticker'}]."""
    if isinstance(parsed, dict):
        for key in ("trade_lessons", "new_trade_lessons", "lessons"):
            if isinstance(parsed.get(key), list):
                parsed = parsed[key]
                break
        else:
            parsed = [parsed]
    if isinstance(parsed, str):
        parsed = [parsed]
    items: List[Dict[str, str]] = []
    for raw in parsed if isinstance(parsed, list) else []:
        if isinstance(raw, str):
            text, ticker = raw, "PORTFOLIO"
        elif isinstance(raw, dict):
            text = next((str(raw[k]) for k in ("rule", "lesson", "directive_text", "text") if raw.get(k)), "")
            ticker = str(raw.get("ticker") or "PORTFOLIO")
        else:
            continue
        if text.strip():
            items.append({"text": text.strip()[:MAX_TEXT_CHARS], "ticker": ticker})
    return items


IMPROVEMENT_STORE = ImprovementProposalStore()
