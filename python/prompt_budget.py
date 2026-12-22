"""
Prompt stdin-budget enforcement, rules.md priority compaction, and whole-section
DATA_PACKET shedding for headless `agy.exe` runs.

Extracted from `python/agent_framework.py` with full re-exports preserved there so
existing imports, tests, and monkeypatches remain backward-compatible.
"""

import json
import logging
import threading
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

llm_logger = logging.getLogger("gem_handshakes")

# agy.exe silently drops the tail of stdin above ~192 KiB (S0 probe 2026-12-02: 190,039 bytes intact,
# 196,073 truncated, exit code 0, same on hydrogen-low/high). Stay well below; re-verify after agy
# updates with scripts/probe_agy_stdin_limit.py.
AGY_STDIN_LIMIT_VERIFIED_BYTES = 190_039
MAX_AGY_STDIN_BYTES = 175_000
# S3: space guaranteed to the always-loaded core rules.md before the dynamic prompt is clipped.
RULES_CORE_RESERVED_BYTES = 56_000
# Never clip the dynamic prompt (DATA_PACKET + query + tool replay) below this to make room for rules.
MIN_DYNAMIC_PROMPT_BYTES = 24_000

_RULES_SECTION_PRIORITY = (
    "HEADER",
    # Risk limits and the gates on new buying must survive compaction.
    "## Risk & Liquidity Parameters",
    "## System Thresholds",
    "## Global Logic Gates",
    "## Anti Hallucination Core",
    "## Tool Supremacy Hierarchy",
    "## Context Write Protocol",
    "## Score Protocol",
    "## Signal Consistency Thresholds",
    "## Execution Protocols",
    "## Macro & Geopolitical Protocols",
    "## Mandate Registry",
    "## Enh Xx Registry",
    "## Engine Registry",
    "## Behavioral Guardrails",
)

_KB_MARKER = "--- ATTACHED KNOWLEDGE BASE (GEM_Rules_Data) ---"
_PERSONA_MARKER = "--- AGENT PERSONA INSTRUCTIONS ---"
_RULES_COMPACTED_NOTE = "[Note: Static rules.md compacted to fit CLI stdin budget"
_RULES_OMITTED_NOTE = "[Static rules.md omitted from inline prompt"

# Optional DATA_PACKET sections removed WHOLE, in this order (Owner decision 2026-12-20), when a prompt would
# exceed the stdin cap: the packet is never cut mid-JSON while one of these can go instead. Prices, positions,
# SSoT, the rest of precomputed_analytics and the rules are never shed here.
DATA_PACKET_SHED_ORDER: Tuple[str, ...] = (
    "precomputed_analytics.colab_sec_nlp",
    "precomputed_analytics.colab_vol_surface",
    "trade_lessons",  # oldest lesson first, one at a time
    "intraday_1m_structure",
)
DATA_PACKET_OMITTED_NOTE = (
    "These DATA_PACKET sections were left out so the packet fits the model's input limit. They are absent, "
    "not empty or neutral: do not infer values for them; fetch them with a tool if the analysis needs them."
)
_DATA_PACKET_END = "\n```\n[END_DATA_PACKET]"
_packet_shed_lock = threading.Lock()
_packet_shed_events: List[Dict[str, Any]] = []

AGY_ANALYTICAL_OUTPUT_INSTRUCTION = (
    "ANALYTICAL OUTPUT INSTRUCTION: You are an analytical financial intelligence engine. "
    "Do NOT attempt to execute host shell commands, local workspace edits, or terminal tasks. "
    "Output all analyses, reasoning, and JSON payloads directly as text."
)


def _truncate_utf8_lines(text: str, max_bytes: int) -> str:
    """Truncates text on line boundaries (or UTF-8 char boundaries) within max_bytes."""
    if max_bytes <= 0:
        return ""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    clipped = encoded[:max_bytes].decode("utf-8", errors="ignore")
    last_nl = clipped.rfind("\n")
    if last_nl > 0:
        clipped = clipped[:last_nl]
    return clipped


def _compact_rules_for_budget(rules_text: str, max_bytes: int) -> str:
    """Prioritizes high-signal rules.md sections so compacted static rules fit inside max_bytes."""
    note = "\n[Note: Static rules.md compacted to fit CLI stdin budget; full canonical rules remain in gem_trading_rules/rules.md.]"
    note_bytes = len(note.encode("utf-8"))
    if max_bytes <= note_bytes + 64:
        return _truncate_utf8_lines(note.lstrip("\n"), max_bytes)

    body_budget = max_bytes - note_bytes
    sections: List[Tuple[str, str]] = []
    cur_heading = "HEADER"
    cur_lines: List[str] = []
    for line in rules_text.splitlines(keepends=True):
        if line.startswith("## "):
            if cur_lines:
                sections.append((cur_heading, "".join(cur_lines)))
            cur_heading = line.strip()
            cur_lines = [line]
        else:
            cur_lines.append(line)
    if cur_lines:
        sections.append((cur_heading, "".join(cur_lines)))

    used_indices: Set[int] = set()
    ordered_chunks: List[str] = []
    for prio in _RULES_SECTION_PRIORITY:
        for idx, (heading, chunk) in enumerate(sections):
            if idx not in used_indices and (heading == prio or heading.startswith(prio)):
                used_indices.add(idx)
                ordered_chunks.append(chunk)
    for idx, (_heading, chunk) in enumerate(sections):
        if idx not in used_indices:
            ordered_chunks.append(chunk)

    selected: List[str] = []
    used_bytes = 0
    for chunk in ordered_chunks:
        chunk_bytes = len(chunk.encode("utf-8"))
        if used_bytes + chunk_bytes <= body_budget:
            selected.append(chunk)
            used_bytes += chunk_bytes
        else:
            remaining = body_budget - used_bytes
            if remaining > 128:
                partial = _truncate_utf8_lines(chunk, remaining)
                if partial:
                    selected.append(partial)
            break

    return "".join(selected).rstrip() + note


def _clip_head_tail_utf8(text: str, max_bytes: int, marker: str = "\n...[TRUNCATED TO FIT CLI STDIN BUDGET]...\n") -> str:
    """Clips text to <= max_bytes UTF-8 while keeping both head (context start) and tail (USER_QUERY)."""
    if max_bytes <= 0:
        return ""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    marker_bytes = len(marker.encode("utf-8"))
    if max_bytes <= marker_bytes + 64:
        return _truncate_utf8_lines(text, max_bytes)
    usable = max_bytes - marker_bytes
    # Give 40% to head (DATA_PACKET header / framing) and 60% to tail ([USER_QUERY] & latest results)
    head_budget = usable * 2 // 5
    tail_budget = usable - head_budget
    head = encoded[:head_budget].decode("utf-8", errors="ignore").rstrip()
    tail = encoded[-tail_budget:].decode("utf-8", errors="ignore").lstrip() if tail_budget > 0 else ""
    combined = f"{head}{marker}{tail}"
    if len(combined.encode("utf-8")) > max_bytes:
        return _truncate_utf8_lines(combined, max_bytes)
    return combined


def _clip_base_instruction_preserving_output(base_part: str, max_bytes: int) -> str:
    """Clips base instruction (e.g., terminal.md) while preserving top header and trailing ## Output Format / ## Routing Logic."""
    if max_bytes <= 0:
        return ""
    if len(base_part.encode("utf-8")) <= max_bytes:
        return base_part
    for marker in ("\n## Output Format", "\n## Routing Logic"):
        idx = base_part.find(marker)
        if idx != -1:
            tail = base_part[idx:]
            tail_bytes = len(tail.encode("utf-8"))
            if tail_bytes < max_bytes - 256:
                head_budget = max_bytes - tail_bytes - 40
                head = _truncate_utf8_lines(base_part[:idx], head_budget)
                combined = f"{head}\n...[base instruction compacted]...\n{tail}"
                if len(combined.encode("utf-8")) <= max_bytes:
                    return combined
    return _truncate_utf8_lines(base_part, max_bytes)


def _split_kb_and_base(sys_head: str) -> Tuple[str, str, bool]:
    """Splits system instruction head into (rules_part, base_part, rules_first).

    Supports both the cache-friendly shared-prefix-first layout
    (`_KB_MARKER\\n<rules>\\n\\n_PERSONA_MARKER\\n<persona>`) and legacy persona-first inputs
    (`<persona>\\n\\n_KB_MARKER\\n<rules>`).
    """
    kb_idx = sys_head.find(_KB_MARKER)
    if kb_idx == -1:
        return "", sys_head, False
    after_kb = sys_head[kb_idx + len(_KB_MARKER):]
    persona_rel = after_kb.find(_PERSONA_MARKER)
    if persona_rel != -1:
        rules_part = after_kb[:persona_rel].strip("\r\n")
        base_part = after_kb[persona_rel + len(_PERSONA_MARKER):].lstrip("\r\n")
        return rules_part, base_part, True
    return after_kb.lstrip("\r\n"), sys_head[:kb_idx], False


def describe_prompt_budget(system_instruction: str, prompt: str, final_prompt: str, max_bytes: int) -> Dict[str, Any]:
    """Byte accounting for one bounded prompt (S0 measurement; read-only, no behaviour change).

    rules_mode: none (no rules attached) | full | compacted | omitted | dropped.
    """
    si = system_instruction or ""
    tool_positions = [si.find(m) for m in ("\n\nAvailable Tools:\n", "\n\nIf you need to query subagents or execute tools,")]
    tools_idx = min([p for p in tool_positions if p != -1] or [len(si)])
    rules_part, _, _ = _split_kb_and_base(si[:tools_idx])
    kb_idx = si.find(_KB_MARKER)
    if kb_idx == -1:
        rules_bytes, instr_bytes = 0, len(si.encode("utf-8"))
    else:
        rules_bytes = len(rules_part.encode("utf-8"))
        instr_bytes = len(si.encode("utf-8")) - rules_bytes
    if kb_idx == -1:
        mode = "none"
    elif _RULES_OMITTED_NOTE in final_prompt:
        mode = "omitted"
    elif _RULES_COMPACTED_NOTE in final_prompt:
        mode = "compacted"
    elif _KB_MARKER not in final_prompt:
        mode = "dropped"
    else:
        mode = "full"
    return {
        "max_bytes": max_bytes,
        "final_bytes": len(final_prompt.encode("utf-8")),
        "instruction_bytes": instr_bytes,
        "rules_bytes": rules_bytes,
        "prompt_bytes": len((prompt or "").encode("utf-8")),
        "rules_mode": mode,
    }


def describe_data_packet(packet: Any) -> Dict[str, int]:
    """Compact-JSON byte size per top-level DATA_PACKET key, plus precomputed_analytics sub-keys (S0 measurement)."""
    def _size(obj: Any) -> int:
        return len(json.dumps(obj, separators=(",", ":"), default=str).encode("utf-8"))

    sizes: Dict[str, int] = {}
    if not isinstance(packet, dict):
        return sizes
    sizes["total"] = _size(packet)
    for key, val in packet.items():
        sizes[str(key)] = _size(val)
    analytics = packet.get("precomputed_analytics")
    if isinstance(analytics, dict):
        for key, val in analytics.items():
            sizes[f"precomputed_analytics.{key}"] = _size(val)
    return sizes


def drain_data_packet_shed_events() -> List[Dict[str, Any]]:
    """Returns and clears the record of DATA_PACKET sections shed since the last call (for the chat notice)."""
    with _packet_shed_lock:
        events = list(_packet_shed_events)
        _packet_shed_events.clear()
    return events


def _record_packet_shed(omitted: List[str], fitted: bool) -> None:
    with _packet_shed_lock:
        _packet_shed_events.append({"omitted_sections": list(omitted), "fitted": fitted})
        del _packet_shed_events[:-20]


def _shed_data_packet_sections(prompt: str, fits: Callable[[str], bool]) -> Tuple[str, List[str]]:
    """
    Removes whole optional DATA_PACKET sections (DATA_PACKET_SHED_ORDER) from the current request's packet
    until fits(prompt) is true, and names them in a leading `_omitted_sections` entry so the model knows.
    Returns (prompt, omitted); the prompt is unchanged when there is no parseable packet or nothing to shed.
    """
    end = prompt.rfind(_DATA_PACKET_END)
    start = prompt.rfind("```json\n", 0, end) if end != -1 else -1
    if start == -1:
        return prompt, []
    try:
        packet = json.loads(prompt[start + len("```json\n"):end])
    except (ValueError, RecursionError):
        return prompt, []
    if not isinstance(packet, dict):
        return prompt, []

    omitted: List[str] = []
    lessons_total = len(packet["trade_lessons"]) if isinstance(packet.get("trade_lessons"), list) else 0

    def _labels() -> List[str]:
        dropped = lessons_total - len(packet.get("trade_lessons") or []) if lessons_total else 0
        return [f"trade_lessons (oldest {dropped} of {lessons_total})" if x == "trade_lessons" else x for x in omitted]

    def _render() -> str:
        body = {"_omitted_sections": {"sections": _labels(), "note": DATA_PACKET_OMITTED_NOTE}}
        body.update((k, v) for k, v in packet.items() if k != "_omitted_sections")
        rendered = json.dumps(body, separators=(",", ":"), default=str)
        return prompt[:start] + "```json\n" + rendered + prompt[end:]

    candidate = prompt
    for path in DATA_PACKET_SHED_ORDER:
        if path == "trade_lessons":
            lessons = packet.get("trade_lessons")
            while isinstance(lessons, list) and lessons:
                lessons.pop(0)
                if "trade_lessons" not in omitted:
                    omitted.append("trade_lessons")
                candidate = _render()
                if fits(candidate):
                    return candidate, _labels()
            continue
        parent_key, _, child_key = path.partition(".")
        holder = packet.get(parent_key) if child_key else packet
        key = child_key or parent_key
        if isinstance(holder, dict) and key in holder:
            del holder[key]
            omitted.append(path)
            candidate = _render()
            if fits(candidate):
                return candidate, _labels()
    return candidate, _labels()


def _unbounded_prompt(analytical_output_instruction: str, system_instruction: str, prompt: str) -> str:
    """The single agy message run_prompt would send before any budget handling."""
    if system_instruction:
        return (
            f"{analytical_output_instruction}\n\n"
            f"System Instructions:\n{system_instruction}\n\n"
            f"Task / User Prompt:\n{prompt}\n"
        )
    return f"{analytical_output_instruction}\n\nTask / User Prompt:\n{prompt}\n"


def single_message_bytes(system_instruction: str, prompt: str) -> int:
    """UTF-8 size of the agy message run_prompt would build for this system instruction and prompt."""
    return len(_unbounded_prompt(AGY_ANALYTICAL_OUTPUT_INSTRUCTION, system_instruction, prompt).encode("utf-8"))


def _build_bounded_prompt(
    analytical_output_instruction: str,
    system_instruction: str,
    prompt: str,
    max_bytes: int = MAX_AGY_STDIN_BYTES,
    *,
    describe_fn: Optional[Callable[[str, str, str, int], Dict[str, Any]]] = None,
) -> str:
    """Builds the bounded CLI prompt and logs a one-line [PromptBudget] byte breakdown (S0 measurement)."""
    final = _build_bounded_prompt_unlogged(analytical_output_instruction, system_instruction, prompt, max_bytes)
    try:
        b = (describe_fn or describe_prompt_budget)(system_instruction, prompt, final, max_bytes)
        llm_logger.info(
            "[PromptBudget] final=%d max=%d instruction=%d rules=%d prompt=%d rules_mode=%s",
            b["final_bytes"], b["max_bytes"], b["instruction_bytes"], b["rules_bytes"], b["prompt_bytes"], b["rules_mode"],
        )
    except Exception:  # measurement must never break a Council turn
        pass
    return final


def _build_bounded_prompt_unlogged(
    analytical_output_instruction: str,
    system_instruction: str,
    prompt: str,
    max_bytes: int = MAX_AGY_STDIN_BYTES,
) -> str:
    """
    Constructs the CLI stdin prompt within max_bytes so agy.exe never truncates the
    trailing live DATA_PACKET, local_storage_state, or user query.
    """
    full_prompt = _unbounded_prompt(analytical_output_instruction, system_instruction, prompt)

    if len(full_prompt.encode("utf-8")) <= max_bytes:
        return full_prompt

    # Over the cap: shed whole optional DATA_PACKET sections first, so the packet is never cut mid-JSON
    # while something optional can go instead; the clipping below is the last resort.
    overflow = len(full_prompt.encode("utf-8")) - max_bytes
    prompt_target = len(prompt.encode("utf-8")) - overflow
    shed_prompt, omitted = _shed_data_packet_sections(prompt, lambda p: len(p.encode("utf-8")) <= prompt_target)
    if omitted:
        fitted = len(shed_prompt.encode("utf-8")) <= prompt_target
        _record_packet_shed(omitted, fitted)
        llm_logger.error(
            "[PromptBudget] DATA_PACKET over the %d-byte stdin cap: omitted whole sections %s (%s).",
            max_bytes, ", ".join(omitted), "now fits" if fitted else "still over, clipping follows",
        )
        prompt = shed_prompt
        full_prompt = _unbounded_prompt(analytical_output_instruction, system_instruction, prompt)
        if len(full_prompt.encode("utf-8")) <= max_bytes:
            return full_prompt

    # If no system instruction, still strictly enforce max_bytes while preserving [USER_QUERY] tail.
    if not system_instruction:
        framing = f"{analytical_output_instruction}\n\nTask / User Prompt:\n\n"
        prompt_budget = max_bytes - len(framing.encode("utf-8"))
        if prompt_budget > 128:
            clipped_prompt = _clip_head_tail_utf8(prompt, prompt_budget)
            candidate = f"{analytical_output_instruction}\n\nTask / User Prompt:\n{clipped_prompt}\n"
            if len(candidate.encode("utf-8")) <= max_bytes:
                llm_logger.warning(
                    "Bounded prompt clipped dynamic user prompt to fit %d-byte CLI stdin budget (no system instruction).",
                    max_bytes,
                )
                return candidate
        return _truncate_utf8_lines(full_prompt, max_bytes)

    tools_markers = (
        "\n\nAvailable Tools:\n",
        "\n\nIf you need to query subagents or execute tools,",
    )
    tools_indices = [system_instruction.find(m) for m in tools_markers if system_instruction.find(m) != -1]
    tools_idx = min(tools_indices) if tools_indices else len(system_instruction)
    sys_head = system_instruction[:tools_idx]
    tools_suffix = system_instruction[tools_idx:]

    rules_part, base_part, rules_first = _split_kb_and_base(sys_head)
    kb_header = f"{_KB_MARKER}\n" if rules_part else ""

    def _assemble(b_part: str, r_part: str, p_part: str = prompt, t_part: str = tools_suffix, kb_hdr: str = kb_header) -> str:
        if rules_first:
            if kb_hdr or r_part:
                sys_body = f"{kb_hdr}{r_part}\n\n{_PERSONA_MARKER}\n{b_part}{t_part}"
            else:
                sys_body = f"{b_part}{t_part}"
        else:
            sys_body = f"{b_part}{kb_hdr}{r_part}{t_part}"
        return (
            f"{analytical_output_instruction}\n\n"
            f"System Instructions:\n{sys_body}\n\n"
            f"Task / User Prompt:\n{p_part}\n"
        )

    if rules_part:
        without_rules = _assemble(base_part, "")
        rules_budget = max_bytes - len(without_rules.encode("utf-8"))
        rules_bytes = len(rules_part.encode("utf-8"))
        reserved = min(rules_bytes, RULES_CORE_RESERVED_BYTES)
        if rules_budget >= reserved and rules_budget > 512:
            candidate = _assemble(base_part, _compact_rules_for_budget(rules_part, rules_budget))
            if len(candidate.encode("utf-8")) <= max_bytes:
                return candidate

        # S3: the core rules keep their reserved slot; clip the dynamic prompt (head 40% / tail 60%,
        # so DATA_PACKET header and [USER_QUERY] survive) rather than silently dropping the rules.
        kept_rules = rules_part if rules_bytes <= reserved else _compact_rules_for_budget(rules_part, reserved)
        no_prompt = _assemble(base_part, kept_rules, "")
        prompt_budget = max_bytes - len(no_prompt.encode("utf-8")) - 8
        prompt_bytes = len(prompt.encode("utf-8"))
        if prompt_budget >= MIN_DYNAMIC_PROMPT_BYTES:
            clipped_prompt = _clip_head_tail_utf8(prompt, prompt_budget)
            candidate = _assemble(base_part, kept_rules, clipped_prompt)
            if len(candidate.encode("utf-8")) <= max_bytes:
                llm_logger.error(
                    "[PromptBudget] Dynamic prompt clipped by %d bytes (%d -> %d) to keep core rules.md (%d bytes) within %d-byte stdin cap.",
                    prompt_bytes - len(clipped_prompt.encode("utf-8")), prompt_bytes, len(clipped_prompt.encode("utf-8")),
                    len(kept_rules.encode("utf-8")), max_bytes,
                )
                return candidate

        # Budget too small to reserve the core and keep a usable prompt: fit what rules we can.
        if rules_budget > 512:
            candidate = _assemble(base_part, _compact_rules_for_budget(rules_part, rules_budget))
            if len(candidate.encode("utf-8")) <= max_bytes:
                return candidate
        llm_logger.warning(
            "Static rules.md omitted from inline prompt (rules_budget=%d) to preserve live DATA_PACKET and user query.",
            rules_budget,
        )
        brief_note = "[Static rules.md omitted from inline prompt to preserve live DATA_PACKET and user query; canonical rules remain in gem_trading_rules/rules.md.]\n"
        candidate = _assemble(base_part, brief_note)
        if len(candidate.encode("utf-8")) <= max_bytes:
            return candidate
        kb_header = ""
        candidate = _assemble(base_part, "", kb_hdr="")
        if len(candidate.encode("utf-8")) <= max_bytes:
            return candidate

    # Oversized dynamic prompt or base instruction: reserve protected budget for base_part + tools_suffix,
    # then clip oversized prompt head/tail so neither terminal.md Output Format nor [USER_QUERY] is lost.
    framing_only = _assemble("", "", "", tools_suffix, "")
    framing_bytes = len(framing_only.encode("utf-8"))
    eff_tools = tools_suffix
    if framing_bytes >= max_bytes - 256:
        # Extreme case: tools_suffix + analytical instruction alone exceed budget
        avail_tools = max(0, max_bytes - len(_assemble("", "", "", "", "").encode("utf-8")) - 512)
        eff_tools = _truncate_utf8_lines(tools_suffix, avail_tools)
        framing_bytes = len(_assemble("", "", "", eff_tools, "").encode("utf-8"))

    remaining = max(0, max_bytes - framing_bytes)
    base_bytes = len(base_part.encode("utf-8"))
    prompt_bytes = len(prompt.encode("utf-8"))

    if base_bytes + prompt_bytes <= remaining:
        candidate = _assemble(base_part, "", prompt, eff_tools, "")
    else:
        # Reserve up to 45% of remaining budget (or full base_part if smaller) for base instruction
        base_target = min(base_bytes, max(2048, (remaining * 45) // 100)) if remaining > 4096 else min(base_bytes, remaining // 2)
        kept_base = _clip_base_instruction_preserving_output(base_part, base_target)
        prompt_budget = max(0, remaining - len(kept_base.encode("utf-8")))
        kept_prompt = _clip_head_tail_utf8(prompt, prompt_budget)
        llm_logger.warning(
            "Prompt exceeded %d-byte CLI stdin budget (base=%dB, prompt=%dB); clipped dynamically (kept_base=%dB, kept_prompt=%dB).",
            max_bytes, base_bytes, prompt_bytes, len(kept_base.encode("utf-8")), len(kept_prompt.encode("utf-8")),
        )
        candidate = _assemble(kept_base, "", kept_prompt, eff_tools, "")

    if len(candidate.encode("utf-8")) > max_bytes:
        return _truncate_utf8_lines(candidate, max_bytes)
    return candidate
