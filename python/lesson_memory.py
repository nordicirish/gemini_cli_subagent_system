"""Local Semantic Memory over trade lessons and the Council decision log (Stage 1 / Use Case 2).

100% local CPU: nothing here leaves localhost. `decision_log` holds live holdings context, so the
index, the vectors and every search run in-process. Two scoring backends:

* Dense (optional): `fastembed` ONNX embeddings (default `BAAI/bge-small-en-v1.5`, override with
  `GEM_LESSON_MEMORY_MODEL`). Used only when the package is installed AND the model is already in
  the local fastembed cache (`GEM_LESSON_MEMORY_ALLOW_DOWNLOAD=1` permits a one-time public model
  download). Dense scores are blended with a small lexical term so rule codes like `L-234` match.
* Lexical fallback (always available, deterministic): TF-IDF cosine over normalized tokens, so
  tests and offline boots never fail.

Ranking = similarity + ticker boost (explicit `ticker` argument, or tickers named in the query)
+ exact rule-code boost. Results are compact and capped at `MAX_RESULT_CHARS` so they fit the
`MAX_AGY_STDIN_BYTES` prompt budget.

Persistence: `cache/lesson_memory_index.json` (atomic writes), docs keyed by
`<source_file>:<item_hash>`; only new/changed items are re-embedded when the sources change
(fingerprinted by sha256 of their canonical JSON, plus an mtime fast path for raw files).
The sources (`context/trade_lessons.json`, `context/decision_log.json` or the SQLite-backed
`PersistenceService` that now owns them) are only ever READ.

Past per-ticker decisions come back with how they turned out: the five-session return against SPY,
looked up at search time because it only becomes known after the decision is indexed.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    from atomic_io import atomic_write_json
    from decision_backtester import backtest_decision_log, decision_key, scored_decisions
except ImportError:  # pragma: no cover - package-mode import
    from python.atomic_io import atomic_write_json
    from python.decision_backtester import backtest_decision_log, decision_key, scored_decisions

INDEX_VERSION = 1
DEFAULT_INDEX_PATH = os.path.join("cache", "lesson_memory_index.json")
DEFAULT_CONTEXT_DIR = "context"
DEFAULT_MODEL_ID = "BAAI/bge-small-en-v1.5"
# Durable model cache (fastembed's default lives in %TEMP%, which Windows may clean up).
DEFAULT_MODEL_CACHE_DIR = os.path.join("cache", "fastembed_models")
LESSONS_FILE = "trade_lessons.json"
DECISIONS_FILE = "decision_log.json"

MAX_RESULT_CHARS = 3000
MAX_TOP_K = 10
MAX_QUERY_CHARS = 400
DOC_TEXT_MAX_CHARS = 1500
SNIPPET_MAX_CHARS = 420
SNIPPET_MIN_CHARS = 90

TICKER_BOOST = 0.18
QUERY_TICKER_BOOST = 0.08
RULE_CODE_BOOST = 0.35
DENSE_LEXICAL_BLEND = 0.25

_RULE_CODE_RE = re.compile(r"\b([A-Z]{1,10}[-_]\d{1,4}(?:_[A-Z])?)\b")
_LEAD_RULE_CODE_RE = re.compile(r"^\s*([A-Z]{1,10}[-_]\d{1,4}(?:_[A-Z])?)\b")
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-_][a-z0-9]+)*")
_BOLD_TICKER_RE = re.compile(r"\*\*\$?([A-Z]{1,5}(?:\.[A-Z])?)\*\*")
_QUERY_TICKER_RE = re.compile(r"\$?\b([A-Z]{1,5})\b")
_TICKER_OK_RE = re.compile(r"^[A-Z0-9.\-\^]{1,12}$")
_MD_NOISE_RE = re.compile(r"[*#>`|_~]+")
_WS_RE = re.compile(r"\s+")
# Cash balances are redacted from decision-log prose before indexing (EUR amounts always; any
# currency amount shortly after a cash/liquidity phrase). Stock prices like "$72.33" are kept.
_EUR_AMOUNT_RE = re.compile(r"€\s?\d[\d,]*(?:\.\d+)?(?:\s?EUR\b)?|\b\d[\d,]*(?:\.\d+)?\s?EUR\b")
_CASH_CTX_RE = re.compile(
    r"(?i)(\b(?:cash|liquidity|unallocated|balance|buying power|dry powder)\b[^.;\n]{0,60}?)"
    r"(\$\s?\d[\d,]*(?:\.\d+)?(?:\s?USD\b)?)"
)
_REDACTED = "[balance redacted]"
_NON_TICKERS = frozenset({"SESSION", "PORTFOLIO", "HOLD", "TRIM", "SELL", "BUY", "EXIT", "VWAP", "HOD", "LOD",
                          "RSI", "GEX", "EUR", "USD", "RTH", "ATR", "MACD", "AI", "ETF", "FOMC", "CPI", "EPS",
                          "SEC", "NOT", "AND", "THE", "FOR", "NEW", "ALL", "NONE", "LONG", "SHORT", "WAC", "VIX"})
_STOPWORDS = frozenset({
    "a", "an", "the", "and", "or", "of", "to", "in", "on", "at", "for", "with", "by", "is", "are", "was",
    "were", "be", "been", "it", "its", "this", "that", "as", "from", "if", "then", "than", "into", "over",
    "under", "must", "should", "when", "what", "which", "who", "how", "last", "time", "we", "our", "any",
})


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonical_sha(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str, ensure_ascii=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _clean_text(raw: Any, max_chars: int = DOC_TEXT_MAX_CHARS) -> str:
    text = _MD_NOISE_RE.sub(" ", str(raw or ""))
    return _WS_RE.sub(" ", text).strip()[:max_chars]


def redact_balances(text: str) -> str:
    """Strip cash/liquidity balances from free text (applied to every decision-log document)."""
    out = _EUR_AMOUNT_RE.sub(_REDACTED, str(text or ""))
    return _CASH_CTX_RE.sub(lambda m: m.group(1) + _REDACTED, out)


def _stem(tok: str) -> str:
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def tokenize(text: str) -> List[str]:
    """Deterministic lowercase tokenizer (keeps rule codes like `l-234` / `enh_17_b` intact)."""
    out: List[str] = []
    for tok in _TOKEN_RE.findall(str(text or "").lower()):
        if tok in _STOPWORDS or len(tok) < 2:
            continue
        out.append(_stem(tok))
        if "-" in tok or "_" in tok:  # also index the parts (e.g. "enh", "17")
            out.extend(_stem(p) for p in re.split(r"[-_]", tok) if len(p) >= 2 and p not in _STOPWORDS)
    return out


def _norm_ticker(raw: Any) -> str:
    sym = str(raw or "").strip().upper().lstrip("$")
    return sym if sym and _TICKER_OK_RE.match(sym) and sym not in _NON_TICKERS else ""


def _norm_rule_code(code: str) -> str:
    return str(code or "").strip().upper().replace("_", "-")


def _extract_rule_codes(text: str) -> List[str]:
    seen: List[str] = []
    for m in _RULE_CODE_RE.findall(str(text or "")):
        code = _norm_rule_code(m)
        if code not in seen:
            seen.append(code)
    return seen[:8]


# ─── Document normalization ──────────────────────────────────────────────────────────────


def _unwrap_list(raw: Any, key: str) -> List[Any]:
    if isinstance(raw, dict):
        raw = raw.get(key, [])
    return list(raw) if isinstance(raw, list) else []


def _lesson_docs(lessons: Sequence[Any]) -> List[Dict[str, Any]]:
    docs: List[Dict[str, Any]] = []
    for idx, item in enumerate(lessons):
        if isinstance(item, dict):
            rule_text = item.get("rule") or item.get("lesson") or item.get("text") or ""
            lesson_id = item.get("id", idx + 1)
            tickers = [t for t in (_norm_ticker(item.get("ticker")),) if t]
        else:
            rule_text, lesson_id, tickers = item, idx + 1, []
        text = _clean_text(rule_text)
        if not text:
            continue
        lead = _LEAD_RULE_CODE_RE.match(str(rule_text or ""))
        docs.append({
            "source": LESSONS_FILE,
            "item_hash": _canonical_sha(item)[:16],
            "kind": "lesson",
            "id": lesson_id if isinstance(lesson_id, (int, str)) else str(lesson_id),
            "rule_code": _norm_rule_code(lead.group(1)) if lead else None,
            "rule_codes": _extract_rule_codes(rule_text),
            "date": None,
            "tickers": tickers,
            "text": text,
        })
    return docs


def _debate_text(debate: Any) -> str:
    if isinstance(debate, dict):
        parts = []
        for k, v in debate.items():
            if isinstance(v, (str, int, float)) and str(v).strip():
                parts.append(f"{k}: {v}")
        return " ".join(parts)
    if isinstance(debate, list):
        return " ".join(_debate_text(x) for x in debate)
    return str(debate or "")


def _ticker_decision_docs(entries: Sequence[Any]) -> List[Dict[str, Any]]:
    """One document per scored recommendation logged from a Council reply (the SQLite row shape)."""
    docs: List[Dict[str, Any]] = []
    for entry in scored_decisions(list(entries))[0]:
        text = _clean_decision_text(entry.get("transcript_text"))
        if not entry.get("action_proposed") or not text:
            continue
        date, ticker, action = decision_key(entry)
        docs.append({
            "source": DECISIONS_FILE,
            "item_hash": f"{_canonical_sha(entry)[:16]}-r",
            "kind": "decision",
            "rule_codes": _extract_rule_codes(text),
            "date": date,
            "tickers": [ticker],
            "text": text,
            "trade_state": action,
            "scored": True,
        })
    return docs


def _clean_decision_text(raw: Any) -> str:
    return redact_balances(_clean_text(raw))


def _decision_docs(entries: Sequence[Any]) -> List[Dict[str, Any]]:
    docs: List[Dict[str, Any]] = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        entry_hash = _canonical_sha(entry)[:16]
        if isinstance(entry.get("decisions"), list) or "trigger_context" in entry or "council_debate" in entry:
            ts = str(entry.get("timestamp") or "")
            date = ts[:10] or None
            trigger = str(entry.get("trigger_context") or "").strip()
            # market_context balances (cash/portfolio value) are deliberately NOT indexed; regime only.
            mctx = entry.get("market_context") if isinstance(entry.get("market_context"), dict) else {}
            regime = str(mctx.get("regime") or "").strip()
            decisions = [d for d in entry.get("decisions") or [] if isinstance(d, dict)]
            tickers = []
            for d in decisions:
                sym = _norm_ticker(d.get("ticker"))
                if sym and sym not in tickers:
                    tickers.append(sym)
            states = ", ".join(
                f"{_norm_ticker(d.get('ticker')) or '?'} {str(d.get('trade_state') or '').strip()}".strip()
                for d in decisions[:12]
            )
            turn_text = _clean_decision_text(
                f"{trigger} regime {regime}. decisions: {states}. {_debate_text(entry.get('council_debate'))}"
            )
            if turn_text:
                docs.append({
                    "source": DECISIONS_FILE,
                    "item_hash": f"{entry_hash}-t",
                    "kind": "decision_turn",
                    "id": idx,
                    "rule_code": None,
                    "rule_codes": _extract_rule_codes(turn_text),
                    "date": date,
                    "tickers": tickers[:20],
                    "text": turn_text,
                    "trigger": trigger[:60] or None,
                })
            for d_idx, d in enumerate(decisions):
                sym = _norm_ticker(d.get("ticker"))
                if not sym:
                    continue
                audit = d.get("scrutiny_audit")
                audit_text = json.dumps(audit, default=str) if isinstance(audit, (dict, list)) else str(audit or "")
                d_text = _clean_decision_text(
                    f"{sym} {str(d.get('trade_state') or '').strip()} trigger {trigger} regime {regime}. {audit_text}"
                )
                docs.append({
                    "source": DECISIONS_FILE,
                    "item_hash": f"{entry_hash}-d{d_idx}",
                    "kind": "decision",
                    "id": idx,
                    "rule_code": None,
                    "rule_codes": _extract_rule_codes(d_text),
                    "date": str(d.get("timestamp") or ts)[:10] or None,
                    "tickers": [sym],
                    "text": d_text,
                    "trigger": trigger[:60] or None,
                    "trade_state": str(d.get("trade_state") or "")[:24] or None,
                })
        else:
            lesson = entry.get("lesson") or entry.get("text") or entry.get("note") or ""
            text = _clean_decision_text(lesson)
            if not text:
                continue
            tickers: List[str] = []
            sym = _norm_ticker(entry.get("ticker"))
            if sym:
                tickers.append(sym)
            for bold in _BOLD_TICKER_RE.findall(str(lesson)):
                b = _norm_ticker(bold)
                if b and b not in tickers:
                    tickers.append(b)
            docs.append({
                "source": DECISIONS_FILE,
                "item_hash": f"{entry_hash}-n",
                "kind": "decision_note",
                "id": idx,
                "rule_code": None,
                "rule_codes": _extract_rule_codes(lesson),
                "date": str(entry.get("date") or entry.get("timestamp") or "")[:10] or None,
                "tickers": tickers[:20],
                "text": text,
                "outcome": str(entry.get("outcome") or "")[:40] or None,
            })
    return docs


def build_documents(lessons: Sequence[Any], decisions: Sequence[Any]) -> List[Dict[str, Any]]:
    """Normalize both source shapes into flat searchable documents (pure function)."""
    return _lesson_docs(lessons) + _decision_docs(decisions) + _ticker_decision_docs(decisions)


# ─── Embedding backends ──────────────────────────────────────────────────────────────────


class FastEmbedEmbedder:
    """Lazy fastembed (ONNX Runtime, CPU) wrapper. `available` is False when the package or the
    locally cached model is missing — callers then fall back to lexical scoring."""

    def __init__(self, model_id: str = DEFAULT_MODEL_ID, allow_download: Optional[bool] = None) -> None:
        self.model_id = model_id
        if allow_download is None:
            allow_download = (os.environ.get("GEM_LESSON_MEMORY_ALLOW_DOWNLOAD") or "").strip().lower() in {"1", "true", "yes"}
        self.allow_download = bool(allow_download)
        self.cache_dir = os.environ.get("GEM_LESSON_MEMORY_MODEL_DIR") or DEFAULT_MODEL_CACHE_DIR
        self._model = None
        self._loaded = False
        self.load_error: Optional[str] = None

    @property
    def name(self) -> str:
        return f"fastembed:{self.model_id}"

    @property
    def available(self) -> bool:
        self._ensure_loaded()
        return self._model is not None

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            from fastembed import TextEmbedding  # type: ignore
        except Exception as exc:  # package absent -> deterministic fallback
            self.load_error = f"fastembed unavailable: {type(exc).__name__}"
            return
        try:
            try:
                self._model = TextEmbedding(model_name=self.model_id, cache_dir=self.cache_dir,
                                            local_files_only=not self.allow_download)
            except TypeError:
                if not self.allow_download:
                    self.load_error = "fastembed too old for local_files_only; set GEM_LESSON_MEMORY_ALLOW_DOWNLOAD=1"
                    return
                self._model = TextEmbedding(model_name=self.model_id, cache_dir=self.cache_dir)
        except Exception as exc:
            self._model = None
            self.load_error = f"model not available locally: {str(exc)[:160]}"

    def embed(self, texts: Sequence[str]) -> List[List[float]]:
        self._ensure_loaded()
        if self._model is None:
            raise RuntimeError(self.load_error or "embedder unavailable")
        return [[float(x) for x in vec] for vec in self._model.embed(list(texts))]


def _l2_normalize(vec: Sequence[float]) -> List[float]:
    norm = math.sqrt(sum(float(v) * float(v) for v in vec))
    if norm <= 0 or not math.isfinite(norm):
        return [0.0 for _ in vec]
    return [round(float(v) / norm, 6) for v in vec]


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return float(sum(x * y for x, y in zip(a, b)))


class _TfidfScorer:
    """Deterministic TF-IDF cosine scorer over the current document set."""

    def __init__(self, docs: Sequence[Dict[str, Any]]) -> None:
        self._doc_tokens = [Counter(tokenize(d.get("text", ""))) for d in docs]
        n_docs = max(1, len(self._doc_tokens))
        df: Counter = Counter()
        for toks in self._doc_tokens:
            df.update(toks.keys())
        self._idf = {t: math.log((1 + n_docs) / (1 + c)) + 1.0 for t, c in df.items()}
        self._doc_vecs = [self._weigh(toks) for toks in self._doc_tokens]

    def _weigh(self, toks: Counter) -> Dict[str, float]:
        vec = {t: (1.0 + math.log(c)) * self._idf.get(t, 0.0) for t, c in toks.items() if c > 0}
        norm = math.sqrt(sum(v * v for v in vec.values()))
        return {t: v / norm for t, v in vec.items()} if norm > 0 else {}

    def scores(self, query: str) -> List[float]:
        q_toks = Counter(tokenize(query))
        q_vec = {t: (1.0 + math.log(c)) * self._idf.get(t, 1.0) for t, c in q_toks.items()}
        norm = math.sqrt(sum(v * v for v in q_vec.values()))
        if norm <= 0:
            return [0.0] * len(self._doc_vecs)
        q_vec = {t: v / norm for t, v in q_vec.items()}
        return [sum(w * dv.get(t, 0.0) for t, w in q_vec.items()) for dv in self._doc_vecs]


# ─── Source loading (strictly read-only) ─────────────────────────────────────────────────


def _read_json_file_readonly(path: str) -> Any:
    """Plain read (no lock file, no writes) so the protected context/ directory is never touched."""
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read().strip()
        return json.loads(content) if content else None
    except Exception:
        return None


def _persistence_loader() -> Tuple[List[Any], List[Any]]:
    try:
        from persistence import get_persistence_service
    except ImportError:  # pragma: no cover
        from python.persistence import get_persistence_service
    service = get_persistence_service()
    return list(service.get_trade_lessons() or []), list(service.get_decision_log() or [])


_OUTCOMES_TTL_SEC = 3600
_outcomes_lock = threading.Lock()
_outcomes_cache: Tuple[float, Dict[Tuple[str, str, str], str]] = (0.0, {})


def decision_outcomes() -> Dict[Tuple[str, str, str], str]:
    """How each finished decision turned out, by `decision_key`. Recomputed at most hourly."""
    global _outcomes_cache
    with _outcomes_lock:
        loaded_at, outcomes = _outcomes_cache
        if not loaded_at or time.monotonic() - loaded_at > _OUTCOMES_TTL_SEC:
            entries = backtest_decision_log(_persistence_loader()[1], max_entries=300)["entries"]
            outcomes = {
                (e["date"], e["ticker"], e["action"]): (
                    f"{'RIGHT' if e['hit'] else 'WRONG'}: {e['ret_5d_pct']:+.1f}% in 5 sessions, "
                    f"{e['vs_spy_5d_pct']:+.1f} pts vs SPY"
                )
                for e in entries
            }
            _outcomes_cache = (time.monotonic(), outcomes)
        return outcomes


class LessonMemory:
    """Thread-safe incremental local semantic index over lessons + decisions."""

    def __init__(
        self,
        index_path: str = DEFAULT_INDEX_PATH,
        *,
        context_dir: Optional[str] = None,
        source_loader: Optional[Callable[[], Tuple[List[Any], List[Any]]]] = None,
        embedder: Optional[Any] = None,
        use_dense: Optional[bool] = None,
        outcome_loader: Optional[Callable[[], Dict[Tuple[str, str, str], str]]] = None,
    ) -> None:
        self.index_path = index_path
        self._outcome_loader = outcome_loader
        self.context_dir = context_dir
        self._source_loader = source_loader
        if use_dense is None:
            use_dense = (os.environ.get("GEM_LESSON_MEMORY_BACKEND") or "auto").strip().lower() != "lexical"
        self._use_dense = bool(use_dense)
        self._embedder = embedder if embedder is not None else (
            FastEmbedEmbedder(os.environ.get("GEM_LESSON_MEMORY_MODEL") or DEFAULT_MODEL_ID) if self._use_dense else None
        )
        self._lock = threading.RLock()
        self._docs: List[Dict[str, Any]] = []
        self._vectors: Dict[str, List[float]] = {}
        self._backend: str = "lexical_tfidf"
        self._source_sha: Optional[str] = None
        self._file_stat_key: Optional[Tuple[Any, ...]] = None
        self._tfidf: Optional[_TfidfScorer] = None
        self._loaded_from_disk = False
        self._last_build: Dict[str, Any] = {"built_at_utc": None, "embedded": 0, "reused": 0, "removed": 0, "ms": 0}
        self._last_error: Optional[str] = None

    # -- sources ---------------------------------------------------------------------------
    def _file_paths(self, base: str) -> Tuple[str, str]:
        return os.path.join(base, LESSONS_FILE), os.path.join(base, DECISIONS_FILE)

    def _stat_key(self, base: str) -> Tuple[Any, ...]:
        key: List[Any] = []
        for p in self._file_paths(base):
            try:
                st = os.stat(p)
                key.append((p, int(st.st_mtime_ns), int(st.st_size)))
            except OSError:
                key.append((p, None, None))
        return tuple(key)

    def _load_files(self, base: str) -> Tuple[List[Any], List[Any]]:
        lp, dp = self._file_paths(base)
        return (
            _unwrap_list(_read_json_file_readonly(lp), "trade_lessons"),
            _unwrap_list(_read_json_file_readonly(dp), "decision_log"),
        )

    def _load_sources(self) -> Tuple[List[Any], List[Any], Optional[Tuple[Any, ...]]]:
        if self.context_dir is not None:
            return (*self._load_files(self.context_dir), self._stat_key(self.context_dir))
        if self._source_loader is not None:
            lessons, decisions = self._source_loader()
            return _unwrap_list(lessons, "trade_lessons"), _unwrap_list(decisions, "decision_log"), None
        try:
            lessons, decisions = _persistence_loader()
            return lessons, decisions, None
        except Exception:
            return (*self._load_files(DEFAULT_CONTEXT_DIR), self._stat_key(DEFAULT_CONTEXT_DIR))

    # -- index persistence -----------------------------------------------------------------
    def _load_index_from_disk(self) -> None:
        self._loaded_from_disk = True
        data = _read_json_file_readonly(self.index_path)
        if not isinstance(data, dict) or data.get("version") != INDEX_VERSION:
            return
        items = data.get("items")
        if not isinstance(items, dict):
            return
        backend = str(data.get("backend") or "lexical_tfidf")
        for key, rec in items.items():
            if isinstance(rec, dict) and isinstance(rec.get("vector"), list) and backend != "lexical_tfidf":
                self._vectors[f"{backend}|{key}"] = [float(x) for x in rec["vector"]]

    def _persist_index(self) -> None:
        items: Dict[str, Any] = {}
        for d in self._docs:
            key = f"{d['source']}:{d['item_hash']}"
            rec = {k: v for k, v in d.items() if k not in ("item_hash",)}
            vec = self._vectors.get(f"{self._backend}|{key}")
            if vec is not None:
                rec["vector"] = vec
            items[key] = rec
        payload = {
            "version": INDEX_VERSION,
            "backend": self._backend,
            "source_sha256": self._source_sha,
            "updated_at_utc": _utc_now_iso(),
            "doc_count": len(self._docs),
            "items": items,
        }
        parent = os.path.dirname(os.path.abspath(self.index_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        atomic_write_json(self.index_path, payload, indent=None)

    # -- build -----------------------------------------------------------------------------
    def ensure_index(self, force: bool = False) -> Dict[str, Any]:
        """Incrementally (re)build the index when the sources changed. Returns build stats."""
        with self._lock:
            if not self._loaded_from_disk:
                self._load_index_from_disk()
            started = time.perf_counter()
            stat_key = self._stat_key(self.context_dir) if self.context_dir is not None else None
            if not force and stat_key is not None and stat_key == self._file_stat_key and self._docs:
                return dict(self._last_build, changed=False)

            lessons, decisions, stat_key = self._load_sources()
            source_sha = _canonical_sha({"l": lessons, "d": decisions})
            if not force and source_sha == self._source_sha and (self._docs or not (lessons or decisions)):
                self._file_stat_key = stat_key
                return dict(self._last_build, changed=False)

            docs = build_documents(lessons, decisions)
            backend = "lexical_tfidf"
            embedded = reused = 0
            emb = self._embedder
            if self._use_dense and emb is not None and getattr(emb, "available", False):
                backend = str(getattr(emb, "name", "dense"))
                missing = [d for d in docs if f"{backend}|{d['source']}:{d['item_hash']}" not in self._vectors]
                reused = len(docs) - len(missing)
                if missing:
                    try:
                        vecs = emb.embed([d["text"] for d in missing])
                        for d, v in zip(missing, vecs):
                            self._vectors[f"{backend}|{d['source']}:{d['item_hash']}"] = _l2_normalize(v)
                        embedded = len(missing)
                    except Exception as exc:
                        self._last_error = f"dense embedding failed, using lexical fallback: {str(exc)[:160]}"
                        backend = "lexical_tfidf"
                        embedded = reused = 0

            live_keys = {f"{backend}|{d['source']}:{d['item_hash']}" for d in docs}
            stale = [k for k in self._vectors if k not in live_keys]
            for k in stale:
                self._vectors.pop(k, None)

            self._docs = docs
            self._backend = backend
            self._source_sha = source_sha
            self._file_stat_key = stat_key
            self._tfidf = _TfidfScorer(docs)
            self._last_build = {
                "built_at_utc": _utc_now_iso(),
                "embedded": embedded,
                "reused": reused,
                "removed": len(stale),
                "ms": round((time.perf_counter() - started) * 1000.0, 2),
            }
            try:
                self._persist_index()
            except Exception as exc:
                self._last_error = f"index persist failed: {str(exc)[:160]}"
            return dict(self._last_build, changed=True)

    # -- search ----------------------------------------------------------------------------
    def search(
        self,
        query: str,
        ticker: Optional[str] = None,
        top_k: int = 5,
        include_decisions: bool = True,
    ) -> Dict[str, Any]:
        q = _WS_RE.sub(" ", str(query or "")).strip()[:MAX_QUERY_CHARS]
        sym = _norm_ticker(ticker) if ticker else ""
        try:
            k = max(1, min(MAX_TOP_K, int(top_k or 5)))
        except (TypeError, ValueError):
            k = 5
        if not q and not sym:
            return {"status": "error", "error": "query or ticker is required", "results": []}

        with self._lock:
            try:
                self.ensure_index()
            except Exception as exc:
                return {"status": "error", "error": f"memory index unavailable: {str(exc)[:200]}", "results": []}
            docs = self._docs
            backend = self._backend
            tfidf = self._tfidf or _TfidfScorer(docs)
            effective_q = q or sym
            lex = tfidf.scores(effective_q)
            dense: Optional[List[float]] = None
            if backend != "lexical_tfidf" and self._embedder is not None:
                try:
                    qv = _l2_normalize(self._embedder.embed([effective_q])[0])
                    dense = [
                        _dot(qv, self._vectors.get(f"{backend}|{d['source']}:{d['item_hash']}", ())) for d in docs
                    ]
                except Exception as exc:
                    self._last_error = f"dense query failed, lexical fallback: {str(exc)[:160]}"
                    dense = None

            q_codes = set(_extract_rule_codes(q))
            q_tickers = {t for t in (_norm_ticker(m) for m in _QUERY_TICKER_RE.findall(q)) if t}
            scored: List[Tuple[float, int]] = []
            for i, d in enumerate(docs):
                if not include_decisions and d["source"] != LESSONS_FILE:
                    continue
                base = (1.0 - DENSE_LEXICAL_BLEND) * dense[i] + DENSE_LEXICAL_BLEND * lex[i] if dense is not None else lex[i]
                doc_tickers = set(d.get("tickers") or [])
                boost = 0.0
                if sym and sym in doc_tickers:
                    boost += TICKER_BOOST
                if q_tickers & doc_tickers:
                    boost += QUERY_TICKER_BOOST
                if q_codes and q_codes & set(d.get("rule_codes") or []):
                    boost += RULE_CODE_BOOST
                total = base + boost
                if total > 0.0:
                    scored.append((total, i))
            scored.sort(key=lambda t: (-t[0], t[1]))
            picked = [(s, docs[i]) for s, i in scored[:k]]

        return self._bounded_response(q, sym, backend, len(docs), self._with_outcomes(picked))

    def _with_outcomes(self, picked: List[Tuple[float, Dict[str, Any]]]) -> List[Tuple[float, Dict[str, Any]]]:
        if self._outcome_loader is None or not any(d.get("scored") for _, d in picked):
            return picked
        try:
            outcomes = self._outcome_loader()
        except Exception as exc:
            self._last_error = f"decision outcomes unavailable: {str(exc)[:160]}"
            return picked
        return [
            (s, {**d, "outcome": outcomes.get((d["date"], d["tickers"][0], d["trade_state"]), "not known yet")})
            if d.get("scored") else (s, d)
            for s, d in picked
        ]

    @staticmethod
    def _render_result(score: float, d: Dict[str, Any], snippet_len: int) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "source": "trade_lessons" if d["source"] == LESSONS_FILE else "decision_log",
            "kind": d.get("kind"),
            "id": d.get("id"),
            "score": round(float(score), 4),
        }
        for opt in ("rule_code", "date", "trigger", "trade_state", "outcome"):
            if d.get(opt):
                out[opt] = d[opt]
        if d.get("tickers"):
            out["tickers"] = list(d["tickers"])[:6]
        text = str(d.get("text") or "")
        out["text"] = text if len(text) <= snippet_len else text[: max(0, snippet_len - 1)].rstrip() + "…"
        return out

    def _bounded_response(
        self, q: str, sym: str, backend: str, n_docs: int, picked: List[Tuple[float, Dict[str, Any]]]
    ) -> Dict[str, Any]:
        base = {
            "status": "ok",
            "backend": backend,
            "query": q[:160],
            "ticker": sym or None,
            "indexed_docs": n_docs,
            "truncated": False,
            "results": [],
        }
        snippet_len = SNIPPET_MAX_CHARS
        items = list(picked)
        while True:
            base["results"] = [self._render_result(s, d, snippet_len) for s, d in items]
            size = len(json.dumps(base, separators=(",", ":"), ensure_ascii=False, default=str))
            if size <= MAX_RESULT_CHARS:
                return base
            base["truncated"] = True
            if snippet_len > SNIPPET_MIN_CHARS:
                snippet_len = max(SNIPPET_MIN_CHARS, int(snippet_len * 0.75))
            elif items:
                items = items[:-1]
            else:  # pragma: no cover - empty results always fit
                return base

    def status(self) -> Dict[str, Any]:
        with self._lock:
            emb = self._embedder
            return {
                "backend": self._backend,
                "indexed_docs": len(self._docs),
                "dense_model": getattr(emb, "model_id", None) if emb is not None else None,
                "dense_error": getattr(emb, "load_error", None) if emb is not None else None,
                "index_path": self.index_path,
                "last_build": dict(self._last_build),
                "last_error": self._last_error,
            }


LESSON_MEMORY = LessonMemory(outcome_loader=decision_outcomes)


def search_trade_memory(
    query: str,
    ticker: Optional[str] = None,
    top_k: int = 5,
    include_decisions: bool = True,
) -> Dict[str, Any]:
    """Module-level API over the process-wide `LESSON_MEMORY` index (read-only over context/)."""
    return LESSON_MEMORY.search(query, ticker=ticker, top_k=top_k, include_decisions=include_decisions)
