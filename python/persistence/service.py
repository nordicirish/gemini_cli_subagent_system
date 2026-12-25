"""
Shared Application Persistence Service for GEM.
Governed by Stage 2 Architecture and Agent Governance Framework.

Provides a unified application-level persistence boundary for CLI, Web, and Daemon.
Delegates to:
- JsonPersistenceAdapter (default runtime)
- SqlitePersistenceAdapter (controlled integration / test isolation)
"""

import collections.abc
import gc
import hashlib
import os
from pathlib import Path
import threading
from typing import Any, Dict, List, Optional, Union
import uuid


def strip_ssot_history(ssot: Any) -> Dict[str, Any]:
    """
    Returns a shallow dict copy of an SSoT payload without unbounded historical
    arrays ('decision_log' and 'trade_lessons') for prompt/tool budgeting.
    """
    if not isinstance(ssot, collections.abc.Mapping):
        return {}
    stripped = {
        k: v
        for k, v in ssot.items()
        if k not in ("decision_log", "trade_lessons")
    }
    ms = stripped.get("mutable_state")
    if isinstance(ms, collections.abc.Mapping) and ("decision_log" in ms or "trade_lessons" in ms):
        stripped["mutable_state"] = {
            mk: mv
            for mk, mv in ms.items()
            if mk not in ("decision_log", "trade_lessons")
        }
    return stripped

try:
    from python.atomic_io import FileLock, FileLockTimeoutError
except ImportError:
    from atomic_io import FileLock, FileLockTimeoutError

try:
    from python.database.manager import DatabaseManager, PRIMARY_FINANCIAL_PROFILE
    from python.database.schema import SchemaMigrator
    from python.database.projections import SSoTProjectionGenerator
    from python.database.migration.importer import LegacyJsonImporter
    from python.database.migration.parity import SSoTParityVerifier
    from python.database.migration.contract import load_strict_json_file, validate_migration_destination
    from python.database.repositories.base import utc_now_iso
except ImportError:
    from database.manager import DatabaseManager, PRIMARY_FINANCIAL_PROFILE
    from database.schema import SchemaMigrator
    from database.projections import SSoTProjectionGenerator
    from database.migration.importer import LegacyJsonImporter
    from database.migration.parity import SSoTParityVerifier
    from database.migration.contract import load_strict_json_file, validate_migration_destination
    from database.repositories.base import utc_now_iso

from .contracts import (
    PersistenceAdapter,
    PersistenceError,
    PersistenceValidationError,
    PersistenceAuthorizationError,
    PersistenceIntegrityError,
)
from .json_adapter import JsonPersistenceAdapter
from .sqlite_adapter import SqlitePersistenceAdapter


class PersistenceService:
    """
    Unified application persistence service coordinating authoritative state operations.
    """

    def __init__(self, adapter: PersistenceAdapter):
        if adapter is None:
            raise ValueError("Persistence adapter cannot be None")
        self._adapter = adapter

    @property
    def backend_name(self) -> str:
        """The active persistence backend name ('json' or 'sqlite')."""
        return self._adapter.backend_name

    @property
    def adapter(self) -> PersistenceAdapter:
        """The underlying adapter instance."""
        return self._adapter

    # -----------------------------------------------------------------------
    # Delegated Contract Methods
    # -----------------------------------------------------------------------

    def get_ssot_data(self) -> Dict[str, Any]:
        return self._adapter.get_ssot_data()

    def get_ssot_data_slim(self) -> Dict[str, Any]:
        if hasattr(self._adapter, "get_ssot_data_slim"):
            return self._adapter.get_ssot_data_slim()
        return strip_ssot_history(self.get_ssot_data())

    def get_daemon_cycle_snapshot(self) -> Dict[str, Any]:
        if hasattr(self._adapter, "get_daemon_cycle_snapshot"):
            return self._adapter.get_daemon_cycle_snapshot()
        ssot_slim = strip_ssot_history(self.get_ssot_data())
        held_and_watched = set()
        try:
            basket = self.get_portfolio_basket()
            for p in basket.get("portfolio", []):
                ticker = p.get("ticker")
                if ticker:
                    held_and_watched.add(str(ticker).upper())
            for w in self.get_watchlist():
                if w:
                    held_and_watched.add(str(w).upper())
        except Exception:
            held_and_watched = {str(t).upper() for t in self.get_ssot_tickers() if t}
        return {
            "ssot_slim": ssot_slim,
            "trade_lessons": self.get_trade_lessons(),
            "ssot_tickers": sorted(held_and_watched),
            "held_and_watched": held_and_watched,
        }

    def get_portfolio_basket(self) -> Dict[str, Any]:
        return self._adapter.get_portfolio_basket()

    def save_portfolio_basket(
        self,
        portfolio: List[Dict[str, Any]],
        unallocated_cash_eur: float,
        unallocated_cash_usd: float = 0.0,
        caller_role: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._adapter.save_portfolio_basket(
            portfolio=portfolio,
            unallocated_cash_eur=unallocated_cash_eur,
            unallocated_cash_usd=unallocated_cash_usd,
            caller_role=caller_role,
        )

    def update_ssot_payload(
        self,
        payload: Union[str, Dict[str, Any]],
        caller_role: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._adapter.update_ssot_payload(payload=payload, caller_role=caller_role)

    def get_ssot_tickers(self) -> List[str]:
        return self._adapter.get_ssot_tickers()

    def reconcile_ssot_format(self) -> None:
        return self._adapter.reconcile_ssot_format()

    def get_watchlist(self) -> List[str]:
        return self._adapter.get_watchlist()

    def save_watchlist(
        self,
        watchlist: Union[List[str], Dict[str, Any]],
        caller_role: Optional[str] = None,
    ) -> List[str]:
        return self._adapter.save_watchlist(watchlist=watchlist, caller_role=caller_role)

    def get_scout_categories(self) -> Dict[str, Any]:
        return self._adapter.get_scout_categories()

    def save_scout_categories(
        self,
        categories: Union[Dict[str, Any], List[Any]],
        caller_role: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._adapter.save_scout_categories(categories=categories, caller_role=caller_role)

    def get_trade_lessons(self) -> List[Dict[str, Any]]:
        return self._adapter.get_trade_lessons()

    def save_trade_lessons(
        self,
        lessons: Union[List[Dict[str, Any]], Dict[str, Any], str],
        caller_role: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        return self._adapter.save_trade_lessons(lessons=lessons, caller_role=caller_role)

    def get_decision_log(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        return self._adapter.get_decision_log(limit=limit)

    def append_decision_log(
        self,
        entry: Dict[str, Any],
        prepend: bool = False,
        caller_role: Optional[str] = None,
    ) -> None:
        return self._adapter.append_decision_log(entry=entry, prepend=prepend, caller_role=caller_role)

    def append_decision_log_from_payload(
        self,
        payload: Union[str, Dict[str, Any]],
        caller_role: Optional[str] = None,
    ) -> bool:
        return self._adapter.append_decision_log_from_payload(payload=payload, caller_role=caller_role)

    def clear_decision_log(self, caller_role: Optional[str] = None) -> None:
        return self._adapter.clear_decision_log(caller_role=caller_role)

    def prune_decision_log(self, older_than_days: int = 90, now_utc: Any = None, caller_role: Optional[str] = None) -> int:
        return self._adapter.prune_decision_log(older_than_days=older_than_days, now_utc=now_utc, caller_role=caller_role)

    def record_trade(
        self,
        trade: Dict[str, Any],
        market: Optional[Dict[str, Any]] = None,
        caller_role: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._adapter.record_trade(trade=trade, market=market, caller_role=caller_role)

    def correct_trade_cost(
        self,
        trade_id: str,
        wac_eur: Any,
        update_holding: bool = False,
        caller_role: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._adapter.correct_trade_cost(
            trade_id=trade_id, wac_eur=wac_eur, update_holding=update_holding, caller_role=caller_role,
        )

    def edit_trade(
        self,
        trade_id: str,
        patch: Dict[str, Any],
        apply_to_portfolio: bool = True,
        caller_role: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._adapter.edit_trade(
            trade_id=trade_id, patch=patch, apply_to_portfolio=apply_to_portfolio, caller_role=caller_role,
        )

    def delete_trade(
        self,
        trade_id: str,
        reverse_portfolio: bool = True,
        caller_role: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._adapter.delete_trade(
            trade_id=trade_id, reverse_portfolio=reverse_portfolio, caller_role=caller_role,
        )

    def list_trades(self, ticker: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
        return self._adapter.list_trades(ticker=ticker, limit=limit)

    def close(self) -> None:
        self._adapter.close()


# ---------------------------------------------------------------------------
# Global Singleton Lifecycle Management
# ---------------------------------------------------------------------------

_ACTIVE_PERSISTENCE_SERVICE: Optional[PersistenceService] = None
_PERSISTENCE_LOCK = threading.Lock()


def get_persistence_service(repo_root: Optional[Union[str, Path]] = None) -> PersistenceService:
    """
    Returns the thread-safe active PersistenceService singleton.
    In Stage 3.2:
    - If context/gem.db exists, activates SqlitePersistenceAdapter with PRIMARY_FINANCIAL_PROFILE.
    - If SQLite fails (corrupt, unavailable), fails closed with PersistenceIntegrityError/PersistenceError.
      Silent fallback to JSON or default empty portfolios is strictly prohibited.
    - In pre-cutover test environments where context/gem.db is absent, raises PersistenceError
      unless explicitly configured via configure_persistence(backend='json').
    """
    global _ACTIVE_PERSISTENCE_SERVICE
    if _ACTIVE_PERSISTENCE_SERVICE is None:
        with _PERSISTENCE_LOCK:
            if _ACTIVE_PERSISTENCE_SERVICE is None:
                root_path = Path(repo_root).resolve() if repo_root else Path(__file__).resolve().parent.parent.parent
                db_path = root_path / "context" / "gem.db"
                if db_path.exists():
                    try:
                        mgr = DatabaseManager(str(db_path), profile=PRIMARY_FINANCIAL_PROFILE)
                        with mgr.connection() as conn:
                            cur = conn.cursor()
                            cur.execute("PRAGMA integrity_check;")
                            rows = cur.fetchall()
                            if rows != [("ok",)]:
                                raise PersistenceIntegrityError(f"Database integrity check failed for '{db_path}': {rows}")
                            # Bring the core schema to CURRENT_SCHEMA_VERSION: a current DB is only
                            # verified; a supported older one (v1/v2) migrates in one transaction that
                            # rolls back on any failure; newer/unknown versions fail closed.
                            SchemaMigrator.initialize_core_schema(conn)
                        adapter = SqlitePersistenceAdapter(mgr, base_ssot_path=str(root_path / "context" / "ssot.json"))
                        _ACTIVE_PERSISTENCE_SERVICE = PersistenceService(adapter)
                    except (PersistenceIntegrityError, PersistenceError):
                        raise
                    except Exception as e:
                        raise PersistenceIntegrityError(
                            f"Failed to initialize active SQLite persistence backend from '{db_path}': {e}. "
                            "Silent fallback to JSON is strictly prohibited."
                        ) from e
                else:
                    raise PersistenceError(
                        f"Authoritative SQLite persistence database '{db_path}' not found. "
                        "Silent JSON fallback is prohibited. "
                        "For isolated pre-cutover test environments, explicitly call configure_persistence(backend='json')."
                    )
    return _ACTIVE_PERSISTENCE_SERVICE


def configure_persistence(
    backend: str = "json",
    db_manager: Optional[DatabaseManager] = None,
    base_dir: Optional[str] = None,
    adapter: Optional[PersistenceAdapter] = None,
    base_ssot_path: Optional[str] = None,
) -> PersistenceService:
    """
    Explicitly configures the persistence service backend.
    Used for test isolation or controlled environments.
    """
    global _ACTIVE_PERSISTENCE_SERVICE
    with _PERSISTENCE_LOCK:
        if adapter is not None:
            new_adapter = adapter
        elif backend.lower() == "sqlite":
            if db_manager is None:
                raise ValueError("db_manager is required when configuring SQLite persistence backend.")
            new_adapter = SqlitePersistenceAdapter(db_manager, base_ssot_path=base_ssot_path)
        elif backend.lower() == "json":
            new_adapter = JsonPersistenceAdapter(base_dir=base_dir)
        else:
            raise ValueError(f"Unsupported persistence backend: '{backend}'. Must be 'json' or 'sqlite'.")

        # Dispose existing if open
        if _ACTIVE_PERSISTENCE_SERVICE is not None:
            try:
                _ACTIVE_PERSISTENCE_SERVICE.close()
            except Exception:
                pass

        _ACTIVE_PERSISTENCE_SERVICE = PersistenceService(new_adapter)
        return _ACTIVE_PERSISTENCE_SERVICE


def reset_persistence_service() -> None:
    """Disposes and resets the global persistence service singleton to uninitialized."""
    global _ACTIVE_PERSISTENCE_SERVICE
    with _PERSISTENCE_LOCK:
        if _ACTIVE_PERSISTENCE_SERVICE is not None:
            try:
                _ACTIVE_PERSISTENCE_SERVICE.close()
            except Exception:
                pass
            _ACTIVE_PERSISTENCE_SERVICE = None


def _atomic_no_overwrite_promote(staging_path: Path, target_path: Path) -> None:
    """
    Promote staging database to target database using same-filesystem atomic no-overwrite strategy.
    Guarantees:
    - Uses os.link() as the atomic no-overwrite promotion primitive.
    - If destination exists, raises PersistenceIntegrityError.
    - If os.link() is unavailable or fails, fails closed with a controlled PersistenceIntegrityError,
      preserving the original exception as its cause.
    - Never uses os.replace() or an overwrite-capable fallback.
    - Successfully unlinks staging_path after hard-linking target_path.
    """
    if target_path.exists():
        raise PersistenceIntegrityError(
            f"Refusing SQLite cutover: destination already exists: {target_path}"
        )
    try:
        os.link(staging_path, target_path)
    except FileExistsError as exc:
        raise PersistenceIntegrityError(
            f"Refusing SQLite cutover: destination already exists: {target_path}"
        ) from exc
    except OSError as exc:
        raise PersistenceIntegrityError(
            f"Atomic promotion failed: os.link() unavailable or rejected by filesystem: {exc}"
        ) from exc

    try:
        staging_path.unlink()
    except OSError:
        pass


def perform_sqlite_cutover(
    repo_root: Optional[Union[str, Path]] = None,
    default_timestamp: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Performs atomic initialisation and cutover to SQLite persistence at context/gem.db.
    Guarantees:
    - Pre-check destination absence before staging work begins.
    - Exclusive destination cutover lock.
    - Disposable staging database on the same filesystem (context/staging_gem_<uuid>.db).
    - Validation of destination isolation rules.
    - Full schema initialisation using PRIMARY_FINANCIAL_PROFILE.
    - Ingestion of legacy JSON sources (context/ssot.json, trade_lessons.json, decision_log.json).
    - Zero floating-point conversions and full SSoT canonical projection parity validation.
    - Migration discrepancy and skipped record gate: blocks uncodified trade lessons,
      unsupported decision entries, and unrecognised discrepancy classifications.
    - PRAGMA integrity_check and foreign_key_check on staging database.
    - Zero modification to protected JSON assets (SHA-256 byte-for-byte invariance verified).
    - Hardened WAL truncation.
    - Recheck destination absence immediately before promotion.
    - Same-filesystem atomic no-overwrite promotion via os.link (never os.replace).
    - Post-promotion verification on context/gem.db with failure cleanup.
    """
    root_dir = Path(repo_root).resolve() if repo_root else Path(__file__).resolve().parent.parent.parent
    context_dir = root_dir / "context"
    target_db = context_dir / "gem.db"

    # Pre-check destination before staging work begins
    if target_db.exists():
        raise PersistenceIntegrityError(
            f"Refusing SQLite cutover: destination already exists: {target_db}"
        )

    ssot_path = context_dir / "ssot.json"
    lessons_path = context_dir / "trade_lessons.json"
    decisions_path = context_dir / "decision_log.json"

    sources_to_check = [ssot_path, lessons_path, decisions_path]
    for p in sources_to_check:
        if not p.exists():
            raise PersistenceIntegrityError(f"Required cutover source file missing: {p}")

    initial_hashes = {
        str(p): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sources_to_check
    }

    staging_name = f"staging_gem_{uuid.uuid4().hex}.db"
    staging_path = context_dir / staging_name
    cutover_lock_path = context_dir / "gem.db.cutover_lock"
    staging_mgr: Optional[DatabaseManager] = None
    promoted = False

    try:
        try:
            lock_ctx = FileLock(str(cutover_lock_path), timeout=0.2)
        except Exception as exc:
            raise PersistenceIntegrityError(
                f"Failed to initialize cutover lock at {cutover_lock_path}: {exc}"
            ) from exc

        with lock_ctx:
            # Recheck destination absence inside exclusive lock
            if target_db.exists():
                raise PersistenceIntegrityError(
                    f"Refusing SQLite cutover: destination already exists: {target_db}"
                )

            # Validate destination safety
            validate_migration_destination(staging_path, repository_root=root_dir)

            # 1. Initialize schema
            staging_mgr = DatabaseManager(str(staging_path), profile=PRIMARY_FINANCIAL_PROFILE)
            with staging_mgr.connection() as conn:
                SchemaMigrator.initialize_core_schema(conn)

            # 2. Import legacy JSON financial state
            cutover_ts = default_timestamp or utc_now_iso()
            importer = LegacyJsonImporter(repository_root=root_dir)
            import_result = importer.import_into(
                sources=[ssot_path, lessons_path, decisions_path],
                destination=staging_mgr,
                default_timestamp=cutover_ts,
                allow_date_only=True,
                allow_naive_utc=True,
                initialize_schema=False,
            )

            # 3. Canonical projection and parity verification
            generator = SSoTProjectionGenerator(staging_mgr)
            base_doc, _, _ = load_strict_json_file(ssot_path, repository_root=root_dir)
            with staging_mgr.connection() as conn:
                projection = generator.generate(conn, base_document=base_doc)

            verifier = SSoTParityVerifier(
                generator=generator,
                default_timestamp=cutover_ts,
                allow_date_only=True,
                allow_naive_utc=True,
            )
            parity_res = verifier.compare(
                legacy_sources=[ssot_path, lessons_path, decisions_path],
                projected_document=projection,
                base_document=base_doc,
            )

            # Inspect import discrepancies and skipped records
            discrepancy_counts: Dict[str, int] = {}
            for disc in import_result.discrepancies:
                disc_type = disc.get("type") or disc.get("reason") or "UNKNOWN"
                discrepancy_counts[disc_type] = discrepancy_counts.get(disc_type, 0) + 1
                if disc_type == "EXACT_DUPLICATE_DEDUPLICATED":
                    continue
                elif disc_type == "UNCODIFIED_RULE_NO_L_PREFIX":
                    raise PersistenceIntegrityError(
                        f"SQLite cutover blocked: uncodified trade lesson without 'L-xxx' prefix detected in migration: {disc.get('message')}"
                    )
                elif disc_type == "MISSING_TIMESTAMPS":
                    raise PersistenceIntegrityError(
                        f"SQLite cutover blocked: record with missing timestamp detected in migration: {disc.get('message')}"
                    )
                elif disc_type == "HETEROGENEOUS_LEGACY_DECISION_SHAPE":
                    raise PersistenceIntegrityError(
                        f"SQLite cutover blocked: unsupported decision-log entry detected in migration: {disc.get('message')}"
                    )
                else:
                    raise PersistenceIntegrityError(
                        f"SQLite cutover blocked: unrecognised migration discrepancy classification '{disc_type}': {disc.get('message')}"
                    )

            for domain, skipped_count in import_result.skipped_counts.items():
                if skipped_count > 0:
                    raise PersistenceIntegrityError(
                        f"SQLite cutover blocked: {skipped_count} skipped records detected in domain '{domain}'."
                    )

            # Complete migration parity gate
            if not parity_res.is_parity:
                raise PersistenceIntegrityError(
                    f"SQLite cutover blocked: legacy-to-SQLite parity verification failed: "
                    f"financial_mismatches={parity_res.summary.financial_mismatches}, "
                    f"missing_records={parity_res.summary.missing_records}, "
                    f"unexpected_records={parity_res.summary.unexpected_records}, "
                    f"timestamp_mismatches={parity_res.summary.timestamp_mismatches}, "
                    f"identity_mismatches={parity_res.summary.identity_mismatches}, "
                    f"unresolved={parity_res.summary.unresolved}"
                )

            # 4. PRAGMA integrity and FK checks
            with staging_mgr.connection() as conn:
                cur = conn.cursor()
                cur.execute("PRAGMA integrity_check;")
                rows = cur.fetchall()
                if rows != [("ok",)]:
                    raise PersistenceIntegrityError(f"Staging database integrity_check failed: {rows}")

                cur.execute("PRAGMA foreign_key_check;")
                fk_rows = cur.fetchall()
                if fk_rows:
                    raise PersistenceIntegrityError(f"Staging database foreign_key_check failed: {fk_rows}")
                cur.close()

            # 5. Pre-promotion hash invariance verification
            for p_str, expected_hash in initial_hashes.items():
                actual_hash = hashlib.sha256(Path(p_str).read_bytes()).hexdigest()
                if actual_hash != expected_hash:
                    raise PersistenceIntegrityError(
                        f"Protected asset '{p_str}' altered during migration staging! "
                        f"Expected: {expected_hash}, Actual: {actual_hash}"
                    )

            # 6. Checkpoint staging database and release all connection handles before atomic promotion
            staging_mgr.checkpoint(mode="TRUNCATE")
            del staging_mgr, conn, cur, generator, verifier, projection
            staging_mgr = None
            gc.collect()

            # Clean staging sidecars
            for ext in ("-wal", "-shm", ".lock", ".restore_lock"):
                sidecar = Path(str(staging_path) + ext)
                if sidecar.exists():
                    try:
                        sidecar.unlink()
                    except OSError:
                        pass

            # 7. Recheck destination absence immediately before promotion
            if target_db.exists():
                raise PersistenceIntegrityError(
                    f"Refusing SQLite cutover: destination already exists: {target_db}"
                )

            # 8. Same-filesystem atomic no-overwrite promotion
            _atomic_no_overwrite_promote(staging_path, target_db)
            promoted = True

            # 9. Post-promotion validation on target database
            try:
                verify_mgr = DatabaseManager(str(target_db), profile=PRIMARY_FINANCIAL_PROFILE)
                if verify_mgr.verify_integrity() != ["ok"]:
                    raise PersistenceIntegrityError("Target database integrity check failed after promotion.")
                with verify_mgr.connection() as conn:
                    # Verify projection generation succeeds on promoted database
                    gen = SSoTProjectionGenerator(verify_mgr)
                    promoted_proj = gen.generate(conn, base_document=base_doc)
                    db_revision = promoted_proj.get("_projection_metadata", {}).get("db_revision", 0)

                # 10. Post-promotion hash invariance verification
                for p_str, expected_hash in initial_hashes.items():
                    actual_hash = hashlib.sha256(Path(p_str).read_bytes()).hexdigest()
                    if actual_hash != expected_hash:
                        raise PersistenceIntegrityError(
                            f"Protected asset '{p_str}' altered during atomic promotion! "
                            f"Expected: {expected_hash}, Actual: {actual_hash}"
                        )
            except Exception:
                # Cleanup promoted target database on post-promotion verification failure
                if promoted and target_db.exists():
                    try:
                        target_db.unlink()
                    except OSError:
                        pass
                    for ext in ("-wal", "-shm", ".lock", ".restore_lock"):
                        sidecar = Path(str(target_db) + ext)
                        if sidecar.exists():
                            try:
                                sidecar.unlink()
                            except OSError:
                                pass
                raise

            # 11. Reset active persistence singleton so next access opens promoted database
            reset_persistence_service()

            return {
                "status": "success",
                "target_database": str(target_db),
                "db_revision": db_revision,
                "imported_counts": import_result.imported_counts,
                "skipped_counts": import_result.skipped_counts,
                "discrepancy_classifications": discrepancy_counts,
                "discrepancies_total": len(import_result.discrepancies),
                "parity_summary": {
                    "exact_matches": parity_res.summary.exact_matches,
                    "equivalent_values": parity_res.summary.equivalent_values,
                    "expected_external_sections": parity_res.summary.expected_external_sections,
                    "financial_mismatches": parity_res.summary.financial_mismatches,
                    "missing_records": parity_res.summary.missing_records,
                    "unexpected_records": parity_res.summary.unexpected_records,
                    "timestamp_mismatches": parity_res.summary.timestamp_mismatches,
                    "identity_mismatches": parity_res.summary.identity_mismatches,
                    "unresolved": parity_res.summary.unresolved,
                },
                "protected_hashes_verified": True,
            }

    except FileLockTimeoutError as exc:
        raise PersistenceIntegrityError(
            "Concurrent SQLite cutover in progress; exclusive destination cutover lock could not be acquired."
        ) from exc

    finally:
        if staging_mgr is not None:
            try:
                del staging_mgr
            except Exception:
                pass
            gc.collect()

        if staging_path.exists():
            try:
                staging_path.unlink()
            except OSError:
                pass

        for ext in ("-wal", "-shm", ".lock", ".restore_lock"):
            sidecar = Path(str(staging_path) + ext)
            if sidecar.exists():
                try:
                    sidecar.unlink()
                except OSError:
                    pass

