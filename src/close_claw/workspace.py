"""Filesystem-backed run workspace management.

RunWorkspace is the persistence boundary for the control system:

- It knows how artifacts are laid out on disk.
- It does not decide phase routing, prompt content, or validation outcomes.
- Every upper layer uses this class instead of hand-writing paths, which keeps the
  directory contract centralized and prevents path-handling logic from leaking.
"""

from __future__ import annotations

import json
import os
import sqlite3
import shutil
import uuid
from pathlib import Path
from typing import Any

from .checkpoint_models import validate_executor_continuation_checkpoint_payload
from .models import (
    ContextPack,
    ContractPack,
    CurrentArchitectureSnapshot,
    DeadLetterSnapshot,
    ExecutionReport,
    FinalRecoveryDecision,
    FinalRecoveryReport,
    FinalRecoverySession,
    GateDecision,
    GateReviewRecommendation,
    GatekeeperBriefing,
    GateSession,
    InterventionBriefing,
    IntentVersion,
    MemoryRecord,
    MergeCandidate,
    PhaseJournalEntry,
    PromotionReport,
    ResolutionDecision,
    RunManifest,
    SkillRecord,
    SkillScorecard,
    SkillSelectionPlan,
    SkillUsageRecord,
    SideEffectMarker,
    TestPack,
    ValidatorReport,
    utc_now,
)
from .serialization import from_dict


ATTEMPT_FILE_MAP = {
    "contract_pack_generated": "contract_pack.generated.json",
    "contract_pack": "contract_pack.json",
    "test_pack_generated": "test_pack.generated.json",
    "test_pack": "test_pack.json",
    "execution_report": "execution_report.json",
    "validator_report": "validator_report.json",
    "promotion_report": "promotion_report.json",
}

ATTEMPT_ARTIFACT_CLASSES = {
    "contract_pack_generated": ContractPack,
    "contract_pack": ContractPack,
    "test_pack_generated": TestPack,
    "test_pack": TestPack,
    "execution_report": ExecutionReport,
    "validator_report": ValidatorReport,
    "promotion_report": PromotionReport,
}

BOUND_ATTEMPT_ARTIFACTS = {
    "contract_pack",
    "test_pack",
}


class RunWorkspace:
    """Manage run directories and artifact persistence.

    This class is intentionally focused on storage semantics only. It should not become
    a control-plane or business-rules class.
    """

    def __init__(
        self,
        root: str | Path,
        *,
        runs_dir_name: str = ".runs",
        canonical_workspace_id: str = "canonical-workspace",
    ) -> None:
        """Initialize the root run directory and canonical workspace identifier."""
        self.root = Path(root)
        self.runs_dir = self.root / runs_dir_name
        self.skills_dir = self.root / "skills"
        self.skill_scorecards_dir = self.skills_dir / "scorecards"
        self.skill_usage_dir = self.skills_dir / "usage"
        self.memory_dir = self.root / "memory"
        self.state_db_path = self.root / "workspace_state.sqlite3"
        self.canonical_workspace_id = canonical_workspace_id
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        self.skill_scorecards_dir.mkdir(parents=True, exist_ok=True)
        self.skill_usage_dir.mkdir(parents=True, exist_ok=True)
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        self._init_state_db()

    def _connect_state_db(self) -> sqlite3.Connection:
        """Open one SQLite connection with row access enabled."""
        connection = sqlite3.connect(self.state_db_path)
        connection.row_factory = sqlite3.Row
        return connection

    def _init_state_db(self) -> None:
        """Create the lightweight workspace state tables if they do not already exist."""
        with self._connect_state_db() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS run_manifests (
                    run_id TEXT PRIMARY KEY,
                    path TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS run_attempts (
                    run_id TEXT NOT NULL,
                    attempt_no INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (run_id, attempt_no)
                );

                CREATE TABLE IF NOT EXISTS artifact_records (
                    artifact_ref TEXT PRIMARY KEY,
                    run_id TEXT,
                    attempt_no INTEGER,
                    artifact_name TEXT NOT NULL,
                    path TEXT NOT NULL,
                    sha256 TEXT,
                    payload_json TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_artifact_records_lookup
                ON artifact_records (run_id, attempt_no, artifact_name, created_at);

                CREATE TABLE IF NOT EXISTS attempt_artifact_bindings (
                    run_id TEXT NOT NULL,
                    attempt_no INTEGER NOT NULL,
                    artifact_name TEXT NOT NULL,
                    artifact_ref TEXT NOT NULL,
                    source_attempt_no INTEGER,
                    bound_at TEXT NOT NULL,
                    PRIMARY KEY (run_id, attempt_no, artifact_name)
                );

                CREATE INDEX IF NOT EXISTS idx_attempt_artifact_bindings_ref
                ON attempt_artifact_bindings (artifact_ref);

                CREATE TABLE IF NOT EXISTS run_artifact_bindings (
                    run_id TEXT NOT NULL,
                    artifact_name TEXT NOT NULL,
                    artifact_ref TEXT NOT NULL,
                    source_attempt_no INTEGER,
                    bound_at TEXT NOT NULL,
                    PRIMARY KEY (run_id, artifact_name)
                );

                CREATE INDEX IF NOT EXISTS idx_run_artifact_bindings_ref
                ON run_artifact_bindings (artifact_ref);

                CREATE TABLE IF NOT EXISTS memory_records (
                    memory_id TEXT PRIMARY KEY,
                    path TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def _upsert_run_manifest_row(self, run_id: str, manifest: RunManifest, path: Path) -> None:
        """Mirror the latest manifest snapshot into SQLite for authoritative state reads."""
        payload_json = json.dumps(manifest.to_dict(), sort_keys=True, ensure_ascii=True)
        with self._connect_state_db() as connection:
            connection.execute(
                """
                INSERT INTO run_manifests (run_id, path, payload_json, sha256, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    path=excluded.path,
                    payload_json=excluded.payload_json,
                    sha256=excluded.sha256,
                    updated_at=excluded.updated_at
                """,
                (
                    run_id,
                    str(path),
                    payload_json,
                    manifest.sha256,
                    manifest.updated_at.isoformat(),
                ),
            )

    def _record_attempt_row(self, run_id: str, attempt_no: int) -> None:
        """Persist one created attempt so authoritative state is queryable without scanning."""
        with self._connect_state_db() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO run_attempts (run_id, attempt_no, created_at)
                VALUES (?, ?, ?)
                """,
                (run_id, attempt_no, utc_now().isoformat()),
            )

    def _register_artifact(
        self,
        *,
        run_id: str | None,
        attempt_no: int | None,
        artifact_name: str,
        path: Path,
        sha256: str = "",
        payload_json: str | None = None,
    ) -> str:
        """Register one persisted artifact in SQLite and return its opaque record identifier."""
        artifact_ref = f"artifact:{uuid.uuid4()}"
        with self._connect_state_db() as connection:
            connection.execute(
                """
                INSERT INTO artifact_records (
                    artifact_ref, run_id, attempt_no, artifact_name, path, sha256, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    artifact_ref,
                    run_id,
                    attempt_no,
                    artifact_name,
                    str(path),
                    sha256,
                    payload_json,
                    utc_now().isoformat(),
                ),
            )
        return artifact_ref

    def _artifact_ref_for_exact_path(
        self,
        *,
        run_id: str | None,
        attempt_no: int | None,
        artifact_name: str,
        path: Path,
    ) -> str | None:
        """Return the registered artifact ref for one exact logical artifact path if it already exists."""
        with self._connect_state_db() as connection:
            row = connection.execute(
                """
                SELECT artifact_ref
                FROM artifact_records
                WHERE run_id IS ? AND attempt_no IS ? AND artifact_name = ? AND path = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (run_id, attempt_no, artifact_name, str(path)),
            ).fetchone()
        return None if row is None else str(row["artifact_ref"])

    def _bind_attempt_artifact_ref(
        self,
        run_id: str,
        attempt_no: int,
        artifact_name: str,
        artifact_ref: str,
        *,
        source_attempt_no: int | None = None,
    ) -> None:
        """Mark one artifact record as the authoritative logical artifact for an attempt."""
        with self._connect_state_db() as connection:
            connection.execute(
                """
                INSERT INTO attempt_artifact_bindings (
                    run_id, attempt_no, artifact_name, artifact_ref, source_attempt_no, bound_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id, attempt_no, artifact_name) DO UPDATE SET
                    artifact_ref=excluded.artifact_ref,
                    source_attempt_no=excluded.source_attempt_no,
                    bound_at=excluded.bound_at
                """,
                (
                    run_id,
                    attempt_no,
                    artifact_name,
                    artifact_ref,
                    source_attempt_no,
                    utc_now().isoformat(),
                ),
            )

    def _bound_artifact_path(
        self,
        run_id: str,
        attempt_no: int,
        artifact_name: str,
    ) -> Path | None:
        """Return the authoritative path for one bound logical artifact if a DB binding exists."""
        with self._connect_state_db() as connection:
            row = connection.execute(
                """
                SELECT records.path
                FROM attempt_artifact_bindings AS bindings
                JOIN artifact_records AS records
                  ON records.artifact_ref = bindings.artifact_ref
                WHERE bindings.run_id = ? AND bindings.attempt_no = ? AND bindings.artifact_name = ?
                LIMIT 1
                """,
                (run_id, attempt_no, artifact_name),
            ).fetchone()
        return None if row is None else Path(str(row["path"]))

    def _bound_artifact_ref(
        self,
        run_id: str,
        attempt_no: int,
        artifact_name: str,
    ) -> str | None:
        """Return the authoritative bound artifact ref for one logical attempt artifact slot."""
        with self._connect_state_db() as connection:
            row = connection.execute(
                """
                SELECT artifact_ref
                FROM attempt_artifact_bindings
                WHERE run_id = ? AND attempt_no = ? AND artifact_name = ?
                LIMIT 1
                """,
                (run_id, attempt_no, artifact_name),
            ).fetchone()
        return None if row is None else str(row["artifact_ref"])

    def _bind_run_artifact_ref(
        self,
        run_id: str,
        artifact_name: str,
        artifact_ref: str,
        *,
        source_attempt_no: int | None = None,
    ) -> None:
        """Mark one artifact record as the authoritative frozen artifact for the whole run."""
        with self._connect_state_db() as connection:
            connection.execute(
                """
                INSERT INTO run_artifact_bindings (
                    run_id, artifact_name, artifact_ref, source_attempt_no, bound_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(run_id, artifact_name) DO UPDATE SET
                    artifact_ref=excluded.artifact_ref,
                    source_attempt_no=excluded.source_attempt_no,
                    bound_at=excluded.bound_at
                """,
                (
                    run_id,
                    artifact_name,
                    artifact_ref,
                    source_attempt_no,
                    utc_now().isoformat(),
                ),
            )

    def _run_bound_artifact_ref(self, run_id: str, artifact_name: str) -> str | None:
        """Return the frozen artifact ref for one run-scoped artifact slot, if present."""
        with self._connect_state_db() as connection:
            row = connection.execute(
                """
                SELECT artifact_ref
                FROM run_artifact_bindings
                WHERE run_id = ? AND artifact_name = ?
                LIMIT 1
                """,
                (run_id, artifact_name),
            ).fetchone()
        return None if row is None else str(row["artifact_ref"])

    def _run_bound_artifact_path(self, run_id: str, artifact_name: str) -> Path | None:
        """Return the authoritative frozen path for one run-scoped artifact slot."""
        with self._connect_state_db() as connection:
            row = connection.execute(
                """
                SELECT records.path
                FROM run_artifact_bindings AS bindings
                JOIN artifact_records AS records
                  ON records.artifact_ref = bindings.artifact_ref
                WHERE bindings.run_id = ? AND bindings.artifact_name = ?
                LIMIT 1
                """,
                (run_id, artifact_name),
            ).fetchone()
        return None if row is None else Path(str(row["path"]))

    def _latest_registered_artifact_path(
        self,
        run_id: str,
        artifact_name: str,
        *,
        before_attempt_no: int | None = None,
    ) -> Path | None:
        """Return the newest registered artifact path for one logical artifact name."""
        upper_bound = before_attempt_no if before_attempt_no is not None else 2**31 - 1
        with self._connect_state_db() as connection:
            row = connection.execute(
                """
                SELECT path
                FROM artifact_records
                WHERE run_id = ? AND artifact_name = ? AND attempt_no IS NOT NULL AND attempt_no <= ?
                ORDER BY attempt_no DESC, created_at DESC
                LIMIT 1
                """,
                (run_id, artifact_name, upper_bound),
            ).fetchone()
        return None if row is None else Path(str(row["path"]))

    def _exact_registered_artifact_path(
        self,
        run_id: str,
        attempt_no: int,
        artifact_name: str,
    ) -> Path | None:
        """Return the newest registered path for one exact attempt-scoped artifact name."""
        with self._connect_state_db() as connection:
            row = connection.execute(
                """
                SELECT path
                FROM artifact_records
                WHERE run_id = ? AND attempt_no = ? AND artifact_name = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (run_id, attempt_no, artifact_name),
            ).fetchone()
        return None if row is None else Path(str(row["path"]))

    def _resolve_registered_or_default_path(
        self,
        run_id: str,
        attempt_no: int,
        artifact_name: str,
        default_path: Path,
    ) -> Path:
        """Resolve one attempt-scoped artifact path from SQLite first, then backfill from disk."""
        path = self._exact_registered_artifact_path(run_id, attempt_no, artifact_name)
        if path is not None:
            return path
        if default_path.exists():
            self._register_artifact(
                run_id=run_id,
                attempt_no=attempt_no,
                artifact_name=artifact_name,
                path=default_path,
            )
        return default_path

    def _resolve_run_artifact_path(
        self,
        run_id: str,
        artifact_name: str,
        default_path: Path,
    ) -> Path:
        """Resolve one run-scoped artifact path from SQLite first, then backfill from disk."""
        with self._connect_state_db() as connection:
            row = connection.execute(
                """
                SELECT path
                FROM artifact_records
                WHERE run_id = ? AND artifact_name = ?
                ORDER BY COALESCE(attempt_no, -1) DESC, created_at DESC
                LIMIT 1
                """,
                (run_id, artifact_name),
            ).fetchone()
        if row is not None:
            return Path(str(row["path"]))
        if default_path.exists():
            self._register_artifact(
                run_id=run_id,
                attempt_no=None,
                artifact_name=artifact_name,
                path=default_path,
            )
        return default_path

    def _resolve_attempt_artifact_path(self, run_id: str, attempt_no: int, artifact_name: str) -> Path:
        """Resolve one logical attempt artifact path from DB bindings before consulting the filesystem."""
        if artifact_name in BOUND_ATTEMPT_ARTIFACTS:
            bound = self._bound_artifact_path(run_id, attempt_no, artifact_name)
            if bound is not None:
                return bound
            frozen = self._run_bound_artifact_path(run_id, artifact_name)
            if frozen is not None:
                return frozen

        exact = self._exact_registered_artifact_path(run_id, attempt_no, artifact_name)
        if exact is not None:
            return exact

        if artifact_name in ATTEMPT_FILE_MAP:
            default_path = self.attempt_dir(run_id, attempt_no) / ATTEMPT_FILE_MAP[artifact_name]
        elif artifact_name == "merge_candidate":
            default_path = self.attempt_dir(run_id, attempt_no) / "merge_candidate" / "manifest.json"
        else:
            raise KeyError(f"unsupported artifact name: {artifact_name}")

        if not default_path.exists():
            return default_path

        artifact_ref = self._register_artifact(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name=artifact_name,
            path=default_path,
        )
        if artifact_name in BOUND_ATTEMPT_ARTIFACTS:
            self._bind_attempt_artifact_ref(run_id, attempt_no, artifact_name, artifact_ref)
        return default_path

    def create_run(self, current_task_status: str = "queued") -> str:
        """Create a new run directory tree and seed its top-level manifest artifacts."""
        run_id = f"run-{uuid.uuid4()}"
        run_dir = self.run_dir(run_id)
        (run_dir / "intent_versions").mkdir(parents=True, exist_ok=False)
        (run_dir / "attempts").mkdir(parents=True, exist_ok=False)
        (run_dir / "architecture_snapshots").mkdir(parents=True, exist_ok=False)
        (run_dir / "intent.md").write_text("", encoding="utf-8")
        (run_dir / "phase_journal.jsonl").write_text("", encoding="utf-8")
        (run_dir / "side_effect_markers.json").write_text("[]\n", encoding="utf-8")

        manifest = RunManifest(
            run_id=run_id,
            current_attempt_no=0,
            current_task_status=current_task_status,
            current_intent_version_id="",
            canonical_workspace_id=self.canonical_workspace_id,
            latest_successful_phase=None,
            last_dead_letter_summary=None,
            retry_budgets={},
            total_token_consumption={},
            created_at=utc_now(),
            updated_at=utc_now(),
        )
        self.save_run_manifest(run_id, manifest)
        return run_id

    def create_attempt(self, run_id: str) -> int:
        """Allocate a new monotonic attempt directory for artifact regeneration."""
        manifest = self.load_run_manifest(run_id)
        attempt_no = manifest.current_attempt_no + 1
        attempt_dir = self.attempt_dir(run_id, attempt_no)
        (attempt_dir / "gate_decisions").mkdir(parents=True, exist_ok=False)
        (attempt_dir / "gatekeeper_briefings").mkdir(parents=True, exist_ok=False)
        (attempt_dir / "gate_sessions").mkdir(parents=True, exist_ok=False)
        (attempt_dir / "context_packs").mkdir(parents=True, exist_ok=False)
        (attempt_dir / "artifacts").mkdir(parents=True, exist_ok=False)
        (attempt_dir / "merge_candidate").mkdir(parents=True, exist_ok=False)

        manifest.current_attempt_no = attempt_no
        manifest.updated_at = utc_now()
        manifest.refresh_sha256()
        self.save_run_manifest(run_id, manifest)
        self._record_attempt_row(run_id, attempt_no)
        return attempt_no

    def run_dir(self, run_id: str) -> Path:
        """Return the root directory for one run identifier."""
        return self.runs_dir / run_id

    def attempt_dir(self, run_id: str, attempt_no: int) -> Path:
        """Return the directory for one attempt inside a run."""
        return self.run_dir(run_id) / "attempts" / str(attempt_no)

    def save_run_manifest(self, run_id: str, manifest: RunManifest) -> Path:
        """Persist the authoritative run manifest after refreshing its fingerprint."""
        manifest.refresh_sha256()
        path = self.run_dir(run_id) / "run_manifest.json"
        self._write_json(path, manifest.to_dict())
        self._upsert_run_manifest_row(run_id, manifest, path)
        return path

    def load_run_manifest(self, run_id: str) -> RunManifest:
        """Load the authoritative run manifest for one run."""
        with self._connect_state_db() as connection:
            row = connection.execute(
                "SELECT payload_json FROM run_manifests WHERE run_id = ? LIMIT 1",
                (run_id,),
            ).fetchone()
        if row is not None:
            return from_dict(RunManifest, json.loads(str(row["payload_json"])))
        path = self.run_dir(run_id) / "run_manifest.json"
        manifest = from_dict(RunManifest, self._read_json(path))
        self._upsert_run_manifest_row(run_id, manifest, path)
        return manifest

    def save_intent_version(self, run_id: str, intent_version: IntentVersion) -> Path:
        """Persist a versioned IntentVersion and update the current intent pointer."""
        intent_version.refresh_sha256()
        version_index = len(list((self.run_dir(run_id) / "intent_versions").glob("v-*.md"))) + 1
        version_path = self.run_dir(run_id) / "intent_versions" / f"v-{version_index}.md"
        content = self._render_markdown_artifact("intent_version", intent_version.to_dict(), intent_version.task_goal)
        version_path.write_text(content, encoding="utf-8")
        current_path = self.run_dir(run_id) / "intent.md"
        shutil.copyfile(version_path, current_path)
        self._register_artifact(
            run_id=run_id,
            attempt_no=None,
            artifact_name=f"intent_version:{intent_version.intent_version_id}",
            path=version_path,
            sha256=intent_version.sha256,
        )
        self._register_artifact(
            run_id=run_id,
            attempt_no=None,
            artifact_name="intent_current",
            path=current_path,
            sha256=intent_version.sha256,
        )

        manifest = self.load_run_manifest(run_id)
        manifest.current_intent_version_id = intent_version.intent_version_id
        manifest.updated_at = utc_now()
        manifest.refresh_sha256()
        self.save_run_manifest(run_id, manifest)
        return version_path

    def load_current_intent_version(self, run_id: str) -> IntentVersion:
        """Load the currently active intent version for a run."""
        payload = self._parse_markdown_artifact(self.current_intent_path(run_id))
        return from_dict(IntentVersion, payload)

    def save_current_architecture_snapshot(
        self,
        run_id: str,
        snapshot: CurrentArchitectureSnapshot,
    ) -> Path:
        """Persist a versioned architecture snapshot and update the latest snapshot pointer."""
        snapshot.refresh_sha256()
        snapshots_dir = self.run_dir(run_id) / "architecture_snapshots"
        version_index = len(list(snapshots_dir.glob("v-*.json"))) + 1
        version_path = snapshots_dir / f"v-{version_index}.json"
        pointer_path = self.run_dir(run_id) / "architecture_snapshot.json"
        self._write_json(version_path, snapshot.to_dict())
        self._write_json(pointer_path, snapshot.to_dict())
        self._register_artifact(
            run_id=run_id,
            attempt_no=None,
            artifact_name="architecture_snapshot_version",
            path=version_path,
            sha256=snapshot.sha256,
        )
        self._register_artifact(
            run_id=run_id,
            attempt_no=None,
            artifact_name="architecture_snapshot_current",
            path=pointer_path,
            sha256=snapshot.sha256,
        )
        return version_path

    def load_current_architecture_snapshot(
        self,
        run_id: str,
    ) -> CurrentArchitectureSnapshot | None:
        """Load the latest architecture snapshot if one has already been promoted."""
        pointer_path = self.current_architecture_snapshot_path(run_id)
        if not pointer_path.exists():
            return None
        return from_dict(CurrentArchitectureSnapshot, self._read_json(pointer_path))

    def save_attempt_artifact(
        self,
        run_id: str,
        attempt_no: int,
        artifact_name: str,
        artifact: Any,
        *,
        source_attempt_no: int | None = None,
    ) -> Path:
        """Persist one named attempt artifact using the workspace file contract."""
        if artifact_name in ATTEMPT_FILE_MAP:
            path = self.attempt_dir(run_id, attempt_no) / ATTEMPT_FILE_MAP[artifact_name]
            artifact.refresh_sha256()
            self._write_json(path, artifact.to_dict())
            artifact_ref = self._register_artifact(
                run_id=run_id,
                attempt_no=attempt_no,
                artifact_name=artifact_name,
                path=path,
                sha256=artifact.sha256,
                payload_json=json.dumps(artifact.to_dict(), sort_keys=True, ensure_ascii=True),
            )
            if artifact_name in BOUND_ATTEMPT_ARTIFACTS:
                self._bind_attempt_artifact_ref(
                    run_id,
                    attempt_no,
                    artifact_name,
                    artifact_ref,
                    source_attempt_no=source_attempt_no,
                )
            return path

        if artifact_name == "merge_candidate":
            return self.save_merge_candidate(run_id, attempt_no, artifact)

        raise KeyError(f"unsupported artifact name: {artifact_name}")

    def freeze_approved_artifact(
        self,
        run_id: str,
        attempt_no: int,
        artifact_name: str,
        artifact: Any,
        *,
        source_attempt_no: int | None = None,
    ) -> Path:
        """Persist and freeze one approved attempt artifact as the run-wide single source of truth."""
        if artifact_name not in BOUND_ATTEMPT_ARTIFACTS:
            raise KeyError(f"unsupported approved artifact name: {artifact_name}")
        path = self.save_attempt_artifact(
            run_id,
            attempt_no,
            artifact_name,
            artifact,
            source_attempt_no=source_attempt_no,
        )
        artifact_ref = self._artifact_ref_for_exact_path(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name=artifact_name,
            path=path,
        )
        if artifact_ref is None:
            raise FileNotFoundError(f"artifact ref missing after freeze: {run_id}:{attempt_no}:{artifact_name}")
        self._bind_run_artifact_ref(
            run_id,
            artifact_name,
            artifact_ref,
            source_attempt_no=source_attempt_no if source_attempt_no is not None else attempt_no,
        )
        return path

    def bind_attempt_artifact_from_run(
        self,
        run_id: str,
        attempt_no: int,
        artifact_name: str,
        *,
        source_attempt_no: int | None = None,
    ) -> Path:
        """Bind one attempt-scoped logical artifact directly to the current frozen run artifact."""
        if artifact_name not in BOUND_ATTEMPT_ARTIFACTS:
            raise KeyError(f"unsupported approved artifact name: {artifact_name}")
        artifact_ref = self._run_bound_artifact_ref(run_id, artifact_name)
        if artifact_ref is None:
            raise FileNotFoundError(f"no frozen artifact bound for {run_id}:{artifact_name}")
        self._bind_attempt_artifact_ref(
            run_id,
            attempt_no,
            artifact_name,
            artifact_ref,
            source_attempt_no=source_attempt_no,
        )
        path = self._run_bound_artifact_path(run_id, artifact_name)
        if path is None:
            raise FileNotFoundError(f"frozen artifact path missing for {run_id}:{artifact_name}")
        return path

    def load_attempt_artifact(self, run_id: str, attempt_no: int, artifact_name: str) -> Any:
        """Load one named attempt artifact using the workspace file contract."""
        if artifact_name in ATTEMPT_FILE_MAP:
            path = self._resolve_attempt_artifact_path(run_id, attempt_no, artifact_name)
            cls = ATTEMPT_ARTIFACT_CLASSES[artifact_name]
            return from_dict(cls, self._read_json(path))

        if artifact_name == "merge_candidate":
            return self.load_merge_candidate(run_id, attempt_no)

        raise KeyError(f"unsupported artifact name: {artifact_name}")

    def save_merge_candidate(
        self,
        run_id: str,
        attempt_no: int,
        merge_candidate: MergeCandidate,
    ) -> Path:
        """Persist a MergeCandidate manifest in its dedicated merge_candidate directory."""
        merge_candidate.refresh_sha256()
        merge_dir = self.attempt_dir(run_id, attempt_no) / "merge_candidate"
        path = merge_dir / "manifest.json"
        self._write_json(path, merge_candidate.to_dict())
        self._register_artifact(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name="merge_candidate",
            path=path,
            sha256=merge_candidate.sha256,
            payload_json=json.dumps(merge_candidate.to_dict(), sort_keys=True, ensure_ascii=True),
        )
        return path

    def load_merge_candidate(self, run_id: str, attempt_no: int) -> MergeCandidate:
        """Load the persisted MergeCandidate for an attempt."""
        path = self._resolve_registered_or_default_path(
            run_id,
            attempt_no,
            "merge_candidate",
            self.attempt_dir(run_id, attempt_no) / "merge_candidate" / "manifest.json",
        )
        payload = self._read_json(path)
        return from_dict(MergeCandidate, payload)

    def save_context_pack(self, run_id: str, attempt_no: int, context_pack: ContextPack) -> Path:
        """Persist a role-specific ContextPack under the attempt context directory."""
        context_pack.refresh_sha256()
        path = self.attempt_dir(run_id, attempt_no) / "context_packs" / f"{context_pack.target_agent_role}.json"
        self._write_json(path, context_pack.to_dict())
        self._register_artifact(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name=f"context_pack:{context_pack.target_agent_role}",
            path=path,
            sha256=context_pack.sha256,
            payload_json=json.dumps(context_pack.to_dict(), sort_keys=True, ensure_ascii=True),
        )
        return path

    def load_context_pack(self, run_id: str, attempt_no: int, role: str) -> ContextPack:
        """Load a previously persisted ContextPack for one agent role."""
        path = self._resolve_registered_or_default_path(
            run_id,
            attempt_no,
            f"context_pack:{role}",
            self.attempt_dir(run_id, attempt_no) / "context_packs" / f"{role}.json",
        )
        payload = self._read_json(path)
        return from_dict(ContextPack, payload)

    def save_gatekeeper_briefing(
        self,
        run_id: str,
        attempt_no: int,
        briefing: GatekeeperBriefing,
    ) -> Path:
        """Persist the human-facing gate briefing as a markdown artifact."""
        briefing.refresh_sha256()
        path = self.attempt_dir(run_id, attempt_no) / "gatekeeper_briefings" / f"{briefing.gate_name}.md"
        path.write_text(
            self._render_markdown_artifact("gatekeeper_briefing", briefing.to_dict(), briefing.gate_name),
            encoding="utf-8",
        )
        self._register_artifact(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name=f"gatekeeper_briefing:{briefing.gate_name}",
            path=path,
            sha256=briefing.sha256,
        )
        return path

    def load_gatekeeper_briefing(
        self,
        run_id: str,
        attempt_no: int,
        gate_name: str,
    ) -> GatekeeperBriefing:
        """Load a persisted gate briefing for one attempt and gate."""
        payload = self._parse_markdown_artifact(
            self._resolve_registered_or_default_path(
                run_id,
                attempt_no,
                f"gatekeeper_briefing:{gate_name}",
                self.attempt_dir(run_id, attempt_no) / "gatekeeper_briefings" / f"{gate_name}.md",
            )
        )
        return from_dict(GatekeeperBriefing, payload)

    def save_gate_session(self, run_id: str, attempt_no: int, session: GateSession) -> Path:
        """Append the latest gate session state so human review stays auditable."""
        session.refresh_sha256()
        path = self.attempt_dir(run_id, attempt_no) / "gate_sessions" / f"{session.gate_name}.jsonl"
        path.write_text(
            json.dumps(session.to_dict(), sort_keys=True, ensure_ascii=True) + "\n",
            encoding="utf-8",
        )
        self._register_artifact(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name=f"gate_session:{session.gate_name}",
            path=path,
            sha256=session.sha256,
            payload_json=json.dumps(session.to_dict(), sort_keys=True, ensure_ascii=True),
        )
        return path

    def load_gate_session(self, run_id: str, attempt_no: int, gate_name: str) -> GateSession:
        """Load the latest snapshot of a gate session from its append-only log."""
        path = self._resolve_registered_or_default_path(
            run_id,
            attempt_no,
            f"gate_session:{gate_name}",
            self.attempt_dir(run_id, attempt_no) / "gate_sessions" / f"{gate_name}.jsonl",
        )
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if not lines:
            raise ValueError(f"empty gate session log: {path}")
        return from_dict(GateSession, json.loads(lines[-1]))

    def save_gate_decision(self, run_id: str, attempt_no: int, decision: GateDecision) -> Path:
        """Persist the terminal decision emitted by a completed gate session."""
        decision.refresh_sha256()
        path = self.attempt_dir(run_id, attempt_no) / "gate_decisions" / f"{decision.gate_name}.json"
        self._write_json(path, decision.to_dict())
        self._register_artifact(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name=f"gate_decision:{decision.gate_name}",
            path=path,
            sha256=decision.sha256,
            payload_json=json.dumps(decision.to_dict(), sort_keys=True, ensure_ascii=True),
        )
        return path

    def load_gate_decision(self, run_id: str, attempt_no: int, gate_name: str) -> GateDecision:
        """Load the terminal decision for a completed gate."""
        path = self._resolve_registered_or_default_path(
            run_id,
            attempt_no,
            f"gate_decision:{gate_name}",
            self.attempt_dir(run_id, attempt_no) / "gate_decisions" / f"{gate_name}.json",
        )
        return from_dict(GateDecision, self._read_json(path))

    def save_gate_review_recommendation(
        self,
        run_id: str,
        attempt_no: int,
        recommendation: GateReviewRecommendation,
    ) -> Path:
        """Persist one Steward-authored gate auto-review recommendation."""
        recommendation.refresh_sha256()
        path = self.attempt_dir(run_id, attempt_no) / "artifacts" / f"gate_recommendations/{recommendation.gate_name}.json"
        self._write_json(path, recommendation.to_dict())
        self._register_artifact(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name=f"gate_recommendation:{recommendation.gate_name}",
            path=path,
            sha256=recommendation.sha256,
            payload_json=json.dumps(recommendation.to_dict(), sort_keys=True, ensure_ascii=True),
        )
        return path

    def load_gate_review_recommendation(
        self,
        run_id: str,
        attempt_no: int,
        gate_name: str,
    ) -> GateReviewRecommendation:
        """Load the latest gate auto-review recommendation for one attempt."""
        path = self._resolve_registered_or_default_path(
            run_id,
            attempt_no,
            f"gate_recommendation:{gate_name}",
            self.attempt_dir(run_id, attempt_no) / "artifacts" / f"gate_recommendations/{gate_name}.json",
        )
        return from_dict(GateReviewRecommendation, self._read_json(path))

    def save_dead_letter_snapshot(self, run_id: str, snapshot: DeadLetterSnapshot) -> Path:
        """Persist the dead-letter snapshot emitted when automation stops for a human."""
        snapshot.refresh_sha256()
        path = self.run_dir(run_id) / "dead_letter_snapshot.json"
        self._write_json(path, snapshot.to_dict())
        self._register_artifact(
            run_id=run_id,
            attempt_no=snapshot.attempt_no,
            artifact_name="dead_letter_snapshot",
            path=path,
            sha256=snapshot.sha256,
            payload_json=json.dumps(snapshot.to_dict(), sort_keys=True, ensure_ascii=True),
        )
        return path

    def load_dead_letter_snapshot(self, run_id: str) -> DeadLetterSnapshot:
        """Load the current dead-letter snapshot for a run."""
        path = self._resolve_run_artifact_path(
            run_id,
            "dead_letter_snapshot",
            self.run_dir(run_id) / "dead_letter_snapshot.json",
        )
        return from_dict(DeadLetterSnapshot, self._read_json(path))

    def write_supporting_artifact(
        self,
        run_id: str,
        attempt_no: int,
        relative_path: str,
        content: str,
    ) -> Path:
        """Write a non-schema supporting artifact under the attempt artifacts directory."""
        path = self.attempt_dir(run_id, attempt_no) / "artifacts" / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        self._register_artifact(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name=f"supporting:{relative_path}",
            path=path,
            payload_json=content,
        )
        return path

    def read_supporting_artifact(self, run_id: str, attempt_no: int, relative_path: str) -> str:
        """Read a non-schema supporting artifact from the attempt artifacts directory."""
        path = self._resolve_registered_or_default_path(
            run_id,
            attempt_no,
            f"supporting:{relative_path}",
            self.attempt_dir(run_id, attempt_no) / "artifacts" / relative_path,
        )
        return path.read_text(encoding="utf-8")

    def executor_continuation_checkpoint_relative_path(self) -> str:
        """Return the canonical relative path used for executor continuation checkpoints."""
        return "executor_continuation_checkpoint.json"

    def save_executor_continuation_checkpoint(
        self,
        run_id: str,
        attempt_no: int,
        checkpoint_payload: dict[str, Any],
    ) -> Path:
        """Persist the authoritative executor continuation checkpoint for one attempt."""
        validated_payload = validate_executor_continuation_checkpoint_payload(checkpoint_payload)
        path = (
            self.attempt_dir(run_id, attempt_no)
            / "artifacts"
            / self.executor_continuation_checkpoint_relative_path()
        )
        self._write_json(path, validated_payload)
        artifact_ref = self._register_artifact(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name="executor_continuation_checkpoint",
            path=path,
            payload_json=json.dumps(validated_payload, sort_keys=True, ensure_ascii=True),
        )
        self._bind_attempt_artifact_ref(
            run_id,
            attempt_no,
            "executor_continuation_checkpoint",
            artifact_ref,
            source_attempt_no=attempt_no,
        )
        return path

    def executor_continuation_checkpoint_path(self, run_id: str, attempt_no: int) -> Path:
        """Return the authoritative executor continuation checkpoint path for one attempt."""
        bound = self._bound_artifact_path(run_id, attempt_no, "executor_continuation_checkpoint")
        if bound is not None:
            return bound
        return self._resolve_registered_or_default_path(
            run_id,
            attempt_no,
            "executor_continuation_checkpoint",
            self.attempt_dir(run_id, attempt_no)
            / "artifacts"
            / self.executor_continuation_checkpoint_relative_path(),
        )

    def load_executor_continuation_checkpoint(
        self,
        run_id: str,
        attempt_no: int,
    ) -> dict[str, Any]:
        """Load the authoritative executor continuation checkpoint payload for one attempt."""
        return self._read_json(self.executor_continuation_checkpoint_path(run_id, attempt_no))

    def rework_feedback_relative_path(self, target_role: str) -> str:
        """Return the canonical relative path used for control-plane rework feedback artifacts."""
        return f"rework_feedback/{target_role}.json"

    def latest_rework_feedback_path(
        self,
        run_id: str,
        target_role: str,
        *,
        before_attempt_no: int | None = None,
    ) -> Path | None:
        """Return the most recent persisted rework-feedback artifact for one role before the requested attempt."""
        manifest = self.load_run_manifest(run_id)
        upper_bound = manifest.current_attempt_no if before_attempt_no is None else before_attempt_no
        relative_path = self.rework_feedback_relative_path(target_role)
        registered = self._latest_registered_artifact_path(
            run_id,
            f"supporting:{relative_path}",
            before_attempt_no=upper_bound,
        )
        if registered is not None:
            return registered
        for attempt_no in range(upper_bound, 0, -1):
            path = self.attempt_dir(run_id, attempt_no) / "artifacts" / relative_path
            if path.exists():
                self._register_artifact(
                    run_id=run_id,
                    attempt_no=attempt_no,
                    artifact_name=f"supporting:{relative_path}",
                    path=path,
                )
                return path
        return None

    def intervention_briefing_relative_path(self) -> str:
        """Return the canonical relative path used for Steward intervention briefings."""
        return "intervention_briefing.json"

    def save_intervention_briefing(
        self,
        run_id: str,
        attempt_no: int,
        briefing: InterventionBriefing,
    ) -> Path:
        """Persist a Steward-authored intervention briefing for one failed attempt."""
        briefing.refresh_sha256()
        path = self.attempt_dir(run_id, attempt_no) / "artifacts" / self.intervention_briefing_relative_path()
        self._write_json(path, briefing.to_dict())
        self._register_artifact(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name="intervention_briefing",
            path=path,
            sha256=briefing.sha256,
            payload_json=json.dumps(briefing.to_dict(), sort_keys=True, ensure_ascii=True),
        )
        return path

    def load_intervention_briefing(self, run_id: str, attempt_no: int) -> InterventionBriefing:
        """Load the intervention briefing attached to one attempt."""
        path = self._resolve_registered_or_default_path(
            run_id,
            attempt_no,
            "intervention_briefing",
            self.attempt_dir(run_id, attempt_no) / "artifacts" / self.intervention_briefing_relative_path(),
        )
        return from_dict(InterventionBriefing, self._read_json(path))

    def latest_intervention_briefing_path(
        self,
        run_id: str,
        *,
        before_attempt_no: int | None = None,
    ) -> Path | None:
        """Return the most recent intervention briefing path before or at the requested attempt bound."""
        manifest = self.load_run_manifest(run_id)
        upper_bound = manifest.current_attempt_no if before_attempt_no is None else before_attempt_no
        registered = self._latest_registered_artifact_path(
            run_id,
            "intervention_briefing",
            before_attempt_no=upper_bound,
        )
        if registered is not None:
            return registered
        relative_path = self.intervention_briefing_relative_path()
        for attempt_no in range(upper_bound, 0, -1):
            path = self.attempt_dir(run_id, attempt_no) / "artifacts" / relative_path
            if path.exists():
                self._register_artifact(
                    run_id=run_id,
                    attempt_no=attempt_no,
                    artifact_name="intervention_briefing",
                    path=path,
                )
                return path
        return None

    def resolution_decision_relative_path(self) -> str:
        """Return the canonical relative path used for persisted human intervention choices."""
        return "resolution_decision.json"

    def save_resolution_decision(
        self,
        run_id: str,
        attempt_no: int,
        decision: ResolutionDecision,
    ) -> Path:
        """Persist the human-selected intervention choice for one failed attempt."""
        decision.refresh_sha256()
        path = self.attempt_dir(run_id, attempt_no) / "artifacts" / self.resolution_decision_relative_path()
        self._write_json(path, decision.to_dict())
        self._register_artifact(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name="resolution_decision",
            path=path,
            sha256=decision.sha256,
            payload_json=json.dumps(decision.to_dict(), sort_keys=True, ensure_ascii=True),
        )
        return path

    def load_resolution_decision(self, run_id: str, attempt_no: int) -> ResolutionDecision:
        """Load the human-selected intervention choice for one attempt."""
        path = self._resolve_registered_or_default_path(
            run_id,
            attempt_no,
            "resolution_decision",
            self.attempt_dir(run_id, attempt_no) / "artifacts" / self.resolution_decision_relative_path(),
        )
        return from_dict(ResolutionDecision, self._read_json(path))

    def latest_resolution_decision_path(
        self,
        run_id: str,
        *,
        before_attempt_no: int | None = None,
    ) -> Path | None:
        """Return the most recent persisted intervention choice before or at the requested attempt bound."""
        manifest = self.load_run_manifest(run_id)
        upper_bound = manifest.current_attempt_no if before_attempt_no is None else before_attempt_no
        registered = self._latest_registered_artifact_path(
            run_id,
            "resolution_decision",
            before_attempt_no=upper_bound,
        )
        if registered is not None:
            return registered
        relative_path = self.resolution_decision_relative_path()
        for attempt_no in range(upper_bound, 0, -1):
            path = self.attempt_dir(run_id, attempt_no) / "artifacts" / relative_path
            if path.exists():
                self._register_artifact(
                    run_id=run_id,
                    attempt_no=attempt_no,
                    artifact_name="resolution_decision",
                    path=path,
                )
                return path
        return None

    def final_recovery_report_relative_path(self) -> str:
        """Return the canonical relative path used for terminal recovery reports."""
        return "final_recovery_report.json"

    def save_final_recovery_report(
        self,
        run_id: str,
        attempt_no: int,
        report: FinalRecoveryReport,
    ) -> Path:
        """Persist one final recovery report for the requested attempt."""
        report.refresh_sha256()
        path = self.attempt_dir(run_id, attempt_no) / "artifacts" / self.final_recovery_report_relative_path()
        self._write_json(path, report.to_dict())
        self._register_artifact(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name="final_recovery_report",
            path=path,
            sha256=report.sha256,
            payload_json=json.dumps(report.to_dict(), sort_keys=True, ensure_ascii=True),
        )
        return path

    def load_final_recovery_report(self, run_id: str, attempt_no: int) -> FinalRecoveryReport:
        """Load the final recovery report attached to one attempt."""
        path = self._resolve_registered_or_default_path(
            run_id,
            attempt_no,
            "final_recovery_report",
            self.attempt_dir(run_id, attempt_no) / "artifacts" / self.final_recovery_report_relative_path(),
        )
        return from_dict(FinalRecoveryReport, self._read_json(path))

    def latest_final_recovery_report_path(
        self,
        run_id: str,
        *,
        before_attempt_no: int | None = None,
    ) -> Path | None:
        """Return the newest final recovery report before or at the requested attempt bound."""
        manifest = self.load_run_manifest(run_id)
        upper_bound = manifest.current_attempt_no if before_attempt_no is None else before_attempt_no
        registered = self._latest_registered_artifact_path(
            run_id,
            "final_recovery_report",
            before_attempt_no=upper_bound,
        )
        if registered is not None:
            return registered
        relative_path = self.final_recovery_report_relative_path()
        for attempt_no in range(upper_bound, 0, -1):
            path = self.attempt_dir(run_id, attempt_no) / "artifacts" / relative_path
            if path.exists():
                self._register_artifact(
                    run_id=run_id,
                    attempt_no=attempt_no,
                    artifact_name="final_recovery_report",
                    path=path,
                )
                return path
        return None

    def final_recovery_session_relative_path(self) -> str:
        """Return the canonical relative path used for terminal recovery sessions."""
        return "final_recovery_session.json"

    def save_final_recovery_session(
        self,
        run_id: str,
        attempt_no: int,
        session: FinalRecoverySession,
    ) -> Path:
        """Persist one final recovery review session snapshot."""
        session.refresh_sha256()
        path = self.attempt_dir(run_id, attempt_no) / "artifacts" / self.final_recovery_session_relative_path()
        self._write_json(path, session.to_dict())
        self._register_artifact(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name="final_recovery_session",
            path=path,
            sha256=session.sha256,
            payload_json=json.dumps(session.to_dict(), sort_keys=True, ensure_ascii=True),
        )
        return path

    def load_final_recovery_session(self, run_id: str, attempt_no: int) -> FinalRecoverySession:
        """Load the final recovery review session for one attempt."""
        path = self._resolve_registered_or_default_path(
            run_id,
            attempt_no,
            "final_recovery_session",
            self.attempt_dir(run_id, attempt_no) / "artifacts" / self.final_recovery_session_relative_path(),
        )
        return from_dict(FinalRecoverySession, self._read_json(path))

    def final_recovery_decision_relative_path(self) -> str:
        """Return the canonical relative path used for terminal recovery decisions."""
        return "final_recovery_decision.json"

    def save_final_recovery_decision(
        self,
        run_id: str,
        attempt_no: int,
        decision: FinalRecoveryDecision,
    ) -> Path:
        """Persist one final recovery terminal decision."""
        decision.refresh_sha256()
        path = self.attempt_dir(run_id, attempt_no) / "artifacts" / self.final_recovery_decision_relative_path()
        self._write_json(path, decision.to_dict())
        self._register_artifact(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name="final_recovery_decision",
            path=path,
            sha256=decision.sha256,
            payload_json=json.dumps(decision.to_dict(), sort_keys=True, ensure_ascii=True),
        )
        return path

    def load_final_recovery_decision(self, run_id: str, attempt_no: int) -> FinalRecoveryDecision:
        """Load the final recovery terminal decision for one attempt."""
        path = self._resolve_registered_or_default_path(
            run_id,
            attempt_no,
            "final_recovery_decision",
            self.attempt_dir(run_id, attempt_no) / "artifacts" / self.final_recovery_decision_relative_path(),
        )
        return from_dict(FinalRecoveryDecision, self._read_json(path))

    def latest_attempt_artifact_path(
        self,
        run_id: str,
        artifact_name: str,
        *,
        before_attempt_no: int | None = None,
    ) -> Path | None:
        """Return the newest path for one attempt artifact type before the requested attempt bound."""
        manifest = self.load_run_manifest(run_id)
        upper_bound = manifest.current_attempt_no if before_attempt_no is None else before_attempt_no
        registered = self._latest_registered_artifact_path(
            run_id,
            artifact_name,
            before_attempt_no=upper_bound,
        )
        if registered is not None:
            return registered
        for attempt_no in range(upper_bound, 0, -1):
            if artifact_name in ATTEMPT_FILE_MAP:
                path = self.attempt_dir(run_id, attempt_no) / ATTEMPT_FILE_MAP[artifact_name]
            elif artifact_name == "merge_candidate":
                path = self.attempt_dir(run_id, attempt_no) / "merge_candidate" / "manifest.json"
            else:
                raise KeyError(f"unsupported artifact name: {artifact_name}")
            if path.exists():
                self._register_artifact(
                    run_id=run_id,
                    attempt_no=attempt_no,
                    artifact_name=artifact_name,
                    path=path,
                )
                return path
        return None

    def save_skill_record(self, skill: SkillRecord) -> Path:
        """Persist one promoted skill under the shared workspace skill repository."""
        skill.refresh_sha256()
        path = self.skills_dir / f"{skill.skill_id}.json"
        self._write_json(path, skill.to_dict())
        return path

    def load_skill_record(self, skill_id: str) -> SkillRecord:
        """Load one promoted skill from the shared workspace skill repository."""
        path = self.skills_dir / f"{skill_id}.json"
        return from_dict(SkillRecord, self._read_json(path))

    def list_skill_records(self) -> list[SkillRecord]:
        """Load every promoted skill stored under the shared workspace skill repository."""
        skills: list[SkillRecord] = []
        for path in sorted(self.skills_dir.glob("*.json")):
            skills.append(from_dict(SkillRecord, self._read_json(path)))
        return skills

    def skill_selection_plan_relative_path(self, target_role: str) -> str:
        """Return the canonical relative path used for one role-specific skill selection plan."""
        return f"skill_selection_plans/{target_role}.json"

    def save_skill_selection_plan(
        self,
        run_id: str,
        attempt_no: int,
        plan: SkillSelectionPlan,
    ) -> Path:
        """Persist one Steward-authored skill selection plan for a role attempt."""
        plan.refresh_sha256()
        path = self.attempt_dir(run_id, attempt_no) / "artifacts" / self.skill_selection_plan_relative_path(plan.target_role)
        self._write_json(path, plan.to_dict())
        self._register_artifact(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name=f"skill_selection_plan:{plan.target_role}",
            path=path,
            sha256=plan.sha256,
            payload_json=json.dumps(plan.to_dict(), sort_keys=True, ensure_ascii=True),
        )
        return path

    def load_skill_selection_plan(self, run_id: str, attempt_no: int, target_role: str) -> SkillSelectionPlan:
        """Load the persisted skill selection plan for one role attempt."""
        path = self._resolve_registered_or_default_path(
            run_id,
            attempt_no,
            f"skill_selection_plan:{target_role}",
            self.attempt_dir(run_id, attempt_no) / "artifacts" / self.skill_selection_plan_relative_path(target_role),
        )
        return from_dict(SkillSelectionPlan, self._read_json(path))

    def latest_skill_selection_plan_path(
        self,
        run_id: str,
        target_role: str,
        *,
        before_attempt_no: int | None = None,
    ) -> Path | None:
        """Return the newest skill selection plan path for one role before the requested attempt bound."""
        manifest = self.load_run_manifest(run_id)
        upper_bound = manifest.current_attempt_no if before_attempt_no is None else before_attempt_no
        registered = self._latest_registered_artifact_path(
            run_id,
            f"skill_selection_plan:{target_role}",
            before_attempt_no=upper_bound,
        )
        if registered is not None:
            return registered
        relative_path = self.skill_selection_plan_relative_path(target_role)
        for attempt_no in range(upper_bound, 0, -1):
            path = self.attempt_dir(run_id, attempt_no) / "artifacts" / relative_path
            if path.exists():
                self._register_artifact(
                    run_id=run_id,
                    attempt_no=attempt_no,
                    artifact_name=f"skill_selection_plan:{target_role}",
                    path=path,
                )
                return path
        return None

    def save_skill_scorecard(self, scorecard: SkillScorecard) -> Path:
        """Persist the latest governance scorecard for one skill."""
        scorecard.refresh_sha256()
        path = self.skill_scorecards_dir / f"{scorecard.skill_id}.json"
        self._write_json(path, scorecard.to_dict())
        return path

    def load_skill_scorecard(self, skill_id: str) -> SkillScorecard:
        """Load one persisted governance scorecard."""
        path = self.skill_scorecards_dir / f"{skill_id}.json"
        return from_dict(SkillScorecard, self._read_json(path))

    def list_skill_scorecards(self) -> list[SkillScorecard]:
        """Load every persisted skill governance scorecard."""
        scorecards: list[SkillScorecard] = []
        for path in sorted(self.skill_scorecards_dir.glob("*.json")):
            scorecards.append(from_dict(SkillScorecard, self._read_json(path)))
        return scorecards

    def save_skill_usage_record(self, usage: SkillUsageRecord) -> Path:
        """Persist one append-only skill usage record."""
        usage.refresh_sha256()
        path = self.skill_usage_dir / f"{usage.usage_id}.json"
        self._write_json(path, usage.to_dict())
        return path

    def load_skill_usage_record(self, usage_id: str) -> SkillUsageRecord:
        """Load one recorded skill-usage observation."""
        path = self.skill_usage_dir / f"{usage_id}.json"
        return from_dict(SkillUsageRecord, self._read_json(path))

    def list_skill_usage_records(self, *, skill_id: str | None = None) -> list[SkillUsageRecord]:
        """Load skill usage records, optionally filtered to one skill identifier."""
        usages: list[SkillUsageRecord] = []
        for path in sorted(self.skill_usage_dir.glob("*.json")):
            usage = from_dict(SkillUsageRecord, self._read_json(path))
            if skill_id is not None and usage.skill_id != skill_id:
                continue
            usages.append(usage)
        return usages

    def save_memory_record(self, memory: MemoryRecord) -> Path:
        """Persist one long-term memory artifact."""
        memory.refresh_sha256()
        path = self.memory_dir / f"{memory.memory_id}.json"
        self._write_json(path, memory.to_dict())
        with self._connect_state_db() as connection:
            connection.execute(
                """
                INSERT INTO memory_records (memory_id, path, payload_json, sha256, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(memory_id) DO UPDATE SET
                    path=excluded.path,
                    payload_json=excluded.payload_json,
                    sha256=excluded.sha256,
                    created_at=excluded.created_at
                """,
                (
                    memory.memory_id,
                    str(path),
                    json.dumps(memory.to_dict(), sort_keys=True, ensure_ascii=True),
                    memory.sha256,
                    memory.created_at.isoformat(),
                ),
            )
        return path

    def load_memory_record(self, memory_id: str) -> MemoryRecord:
        """Load one persisted long-term memory artifact."""
        with self._connect_state_db() as connection:
            row = connection.execute(
                "SELECT payload_json, path FROM memory_records WHERE memory_id = ? LIMIT 1",
                (memory_id,),
            ).fetchone()
        if row is not None:
            return from_dict(MemoryRecord, json.loads(str(row["payload_json"])))
        path = self.memory_dir / f"{memory_id}.json"
        memory = from_dict(MemoryRecord, self._read_json(path))
        self.save_memory_record(memory)
        return memory

    def list_memory_records(self) -> list[MemoryRecord]:
        """Load every persisted long-term memory artifact."""
        with self._connect_state_db() as connection:
            rows = connection.execute(
                """
                SELECT payload_json
                FROM memory_records
                ORDER BY created_at DESC, memory_id ASC
                """
            ).fetchall()
        if rows:
            return [from_dict(MemoryRecord, json.loads(str(row["payload_json"]))) for row in rows]
        memories: list[MemoryRecord] = []
        for path in sorted(self.memory_dir.glob("*.json")):
            memory = from_dict(MemoryRecord, self._read_json(path))
            self.save_memory_record(memory)
            memories.append(memory)
        return memories

    def append_phase_journal(self, run_id: str, entry: PhaseJournalEntry) -> Path:
        """Append one immutable phase journal record to the run audit log."""
        entry.refresh_sha256()
        path = self.run_dir(run_id) / "phase_journal.jsonl"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry.to_dict(), sort_keys=True, ensure_ascii=True))
            handle.write("\n")
        return path

    def load_phase_journal(self, run_id: str) -> list[PhaseJournalEntry]:
        """Load the full append-only phase journal for one run."""
        path = self.run_dir(run_id) / "phase_journal.jsonl"
        entries: list[PhaseJournalEntry] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            entries.append(from_dict(PhaseJournalEntry, json.loads(line)))
        return entries

    def update_side_effect_markers(
        self,
        run_id: str,
        markers: list[SideEffectMarker],
    ) -> Path:
        """Persist the full side-effect marker set after each recovery-relevant update."""
        for marker in markers:
            marker.refresh_sha256()
        payload = [marker.to_dict() for marker in markers]
        path = self.run_dir(run_id) / "side_effect_markers.json"
        self._write_json(path, payload)
        return path

    def load_side_effect_markers(self, run_id: str) -> list[SideEffectMarker]:
        """Load the recorded side-effect marker set for a run."""
        payload = self._read_json(self.run_dir(run_id) / "side_effect_markers.json")
        return [from_dict(SideEffectMarker, item) for item in payload]

    def current_intent_path(self, run_id: str) -> Path:
        """Return the current intent pointer path for a run."""
        return self._resolve_run_artifact_path(run_id, "intent_current", self.run_dir(run_id) / "intent.md")

    def current_architecture_snapshot_path(self, run_id: str) -> Path:
        """Return the latest architecture snapshot pointer path for a run."""
        return self._resolve_run_artifact_path(
            run_id,
            "architecture_snapshot_current",
            self.run_dir(run_id) / "architecture_snapshot.json",
        )

    def artifact_path(self, run_id: str, attempt_no: int, artifact_name: str) -> Path:
        """Resolve one logical attempt artifact path through the authoritative SQLite registry."""
        if artifact_name in ATTEMPT_FILE_MAP or artifact_name == "merge_candidate":
            return self._resolve_attempt_artifact_path(run_id, attempt_no, artifact_name)
        return self._resolve_registered_or_default_path(
            run_id,
            attempt_no,
            artifact_name,
            self.attempt_dir(run_id, attempt_no) / "artifacts" / artifact_name,
        )

    def approved_contract_pack_path(self, run_id: str, attempt_no: int) -> Path:
        """Return the authoritative approved ContractPack path for one attempt."""
        return self._resolve_attempt_artifact_path(run_id, attempt_no, "contract_pack")

    def approved_contract_pack_ref(self, run_id: str, attempt_no: int) -> str:
        """Return the authoritative approved ContractPack ref for one attempt."""
        bound = self._bound_artifact_ref(run_id, attempt_no, "contract_pack")
        if bound is not None:
            return bound
        frozen = self._run_bound_artifact_ref(run_id, "contract_pack")
        if frozen is not None:
            return frozen
        path = self.approved_contract_pack_path(run_id, attempt_no)
        artifact_ref = self._artifact_ref_for_exact_path(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name="contract_pack",
            path=path,
        )
        if artifact_ref is None:
            raise FileNotFoundError(f"no approved contract ref found for {run_id}:{attempt_no}")
        return artifact_ref

    def approved_test_pack_path(self, run_id: str, attempt_no: int) -> Path:
        """Return the authoritative approved TestPack path for one attempt."""
        return self._resolve_attempt_artifact_path(run_id, attempt_no, "test_pack")

    def approved_test_pack_ref(self, run_id: str, attempt_no: int) -> str:
        """Return the authoritative approved TestPack ref for one attempt."""
        bound = self._bound_artifact_ref(run_id, attempt_no, "test_pack")
        if bound is not None:
            return bound
        frozen = self._run_bound_artifact_ref(run_id, "test_pack")
        if frozen is not None:
            return frozen
        path = self.approved_test_pack_path(run_id, attempt_no)
        artifact_ref = self._artifact_ref_for_exact_path(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name="test_pack",
            path=path,
        )
        if artifact_ref is None:
            raise FileNotFoundError(f"no approved test pack ref found for {run_id}:{attempt_no}")
        return artifact_ref

    def frozen_approved_artifact_path(self, run_id: str, artifact_name: str) -> Path:
        """Return the current frozen approved artifact path for the run."""
        if artifact_name not in BOUND_ATTEMPT_ARTIFACTS:
            raise KeyError(f"unsupported approved artifact name: {artifact_name}")
        bound = self._run_bound_artifact_path(run_id, artifact_name)
        if bound is not None:
            return bound
        latest = self._latest_registered_artifact_path(run_id, artifact_name)
        if latest is not None:
            return latest
        raise FileNotFoundError(f"no frozen artifact found for {run_id}:{artifact_name}")

    def frozen_approved_artifact_ref(self, run_id: str, artifact_name: str) -> str:
        """Return the current frozen approved artifact ref for the run."""
        if artifact_name not in BOUND_ATTEMPT_ARTIFACTS:
            raise KeyError(f"unsupported approved artifact name: {artifact_name}")
        bound = self._run_bound_artifact_ref(run_id, artifact_name)
        if bound is not None:
            return bound
        path = self.frozen_approved_artifact_path(run_id, artifact_name)
        artifact_ref = self._artifact_ref_for_exact_path(
            run_id=run_id,
            attempt_no=None,
            artifact_name=artifact_name,
            path=path,
        )
        if artifact_ref is None:
            raise FileNotFoundError(f"no frozen artifact ref found for {run_id}:{artifact_name}")
        return artifact_ref

    def load_frozen_approved_artifact(self, run_id: str, artifact_name: str) -> Any:
        """Load the current frozen approved artifact directly from the run-scoped binding."""
        if artifact_name not in BOUND_ATTEMPT_ARTIFACTS:
            raise KeyError(f"unsupported approved artifact name: {artifact_name}")
        path = self.frozen_approved_artifact_path(run_id, artifact_name)
        return from_dict(ATTEMPT_ARTIFACT_CLASSES[artifact_name], self._read_json(path))

    def current_intent_ref(self, run_id: str) -> str:
        """Return the authoritative current intent ref for one run."""
        path = self.current_intent_path(run_id)
        artifact_ref = self._artifact_ref_for_exact_path(
            run_id=run_id,
            attempt_no=None,
            artifact_name="intent_current",
            path=path,
        )
        if artifact_ref is None:
            raise FileNotFoundError(f"no current intent ref found for {run_id}")
        return artifact_ref

    def current_architecture_snapshot_ref(self, run_id: str) -> str:
        """Return the authoritative current architecture snapshot ref for one run."""
        path = self.current_architecture_snapshot_path(run_id)
        artifact_ref = self._artifact_ref_for_exact_path(
            run_id=run_id,
            attempt_no=None,
            artifact_name="architecture_snapshot_current",
            path=path,
        )
        if artifact_ref is None:
            raise FileNotFoundError(f"no current architecture snapshot ref found for {run_id}")
        return artifact_ref

    def execution_report_path(self, run_id: str, attempt_no: int) -> Path:
        """Return the ExecutionReport path for one attempt."""
        return self._resolve_attempt_artifact_path(run_id, attempt_no, "execution_report")

    def execution_report_ref(self, run_id: str, attempt_no: int) -> str:
        """Return the authoritative ExecutionReport ref for one attempt."""
        path = self.execution_report_path(run_id, attempt_no)
        artifact_ref = self._artifact_ref_for_exact_path(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name="execution_report",
            path=path,
        )
        if artifact_ref is None:
            raise FileNotFoundError(f"no execution report ref found for {run_id}:{attempt_no}")
        return artifact_ref

    def executor_continuation_checkpoint_ref(self, run_id: str, attempt_no: int) -> str:
        """Return the authoritative executor continuation checkpoint ref for one attempt."""
        bound = self._bound_artifact_ref(run_id, attempt_no, "executor_continuation_checkpoint")
        if bound is not None:
            return bound
        path = self.executor_continuation_checkpoint_path(run_id, attempt_no)
        artifact_ref = self._artifact_ref_for_exact_path(
            run_id=run_id,
            attempt_no=attempt_no,
            artifact_name="executor_continuation_checkpoint",
            path=path,
        )
        if artifact_ref is None:
            raise FileNotFoundError(f"no continuation checkpoint ref found for {run_id}:{attempt_no}")
        return artifact_ref

    def _write_json(self, path: Path, payload: Any) -> None:
        """Write JSON atomically with the repository's canonical formatting rules."""
        path.parent.mkdir(parents=True, exist_ok=True)
        rendered = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True)
        temp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            temp_path.write_text(rendered, encoding="utf-8")
            os.replace(temp_path, path)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)

    def _read_json(self, path: Path) -> Any:
        """Read JSON from disk and return the parsed payload."""
        return json.loads(path.read_text(encoding="utf-8"))

    def _render_markdown_artifact(self, artifact_type: str, payload: dict[str, Any], title: str) -> str:
        """Wrap a JSON payload inside the markdown artifact envelope used by the workspace."""
        metadata = json.dumps({"artifact_type": artifact_type, "payload": payload}, sort_keys=True, ensure_ascii=True)
        return f"<!-- close_claw_artifact {metadata} -->\n# {title}\n"

    def _parse_markdown_artifact(self, path: Path) -> dict[str, Any]:
        """Extract the embedded JSON payload from a markdown artifact envelope."""
        first_line = path.read_text(encoding="utf-8").splitlines()[0]
        prefix = "<!-- close_claw_artifact "
        suffix = " -->"
        if not first_line.startswith(prefix) or not first_line.endswith(suffix):
            raise ValueError(f"invalid markdown artifact header: {path}")
        metadata = json.loads(first_line[len(prefix) : -len(suffix)])
        return metadata["payload"]
