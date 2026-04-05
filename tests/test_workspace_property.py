"""Property tests for run workspace layout and attempt isolation."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

from hypothesis import given, strategies as st
from pydantic import ValidationError

from close_claw.models import ChangedFilePlan, ImplementationBlueprint, MemoryRecord, utc_now
from close_claw.workspace import RunWorkspace
from tests.factories import make_contract_pack, make_intent_version, make_merge_candidate


@given(run_count=st.integers(min_value=2, max_value=5))
def test_run_workspace_creates_unique_run_directories(run_count: int) -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        run_ids = [workspace.create_run() for _ in range(run_count)]

        assert len(set(run_ids)) == run_count
        for run_id in run_ids:
            run_dir = workspace.run_dir(run_id)
            assert (run_dir / "intent.md").exists()
            assert (run_dir / "intent_versions").is_dir()
            assert (run_dir / "attempts").is_dir()
            assert (run_dir / "run_manifest.json").exists()
            assert (run_dir / "phase_journal.jsonl").exists()
            assert (run_dir / "side_effect_markers.json").exists()


@given(seed=st.text(alphabet=st.characters(min_codepoint=97, max_codepoint=122), min_size=4, max_size=20))
def test_attempt_artifacts_are_isolated_across_retries(seed: str) -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()
        workspace.save_intent_version(run_id, make_intent_version(seed))

        attempt_one = workspace.create_attempt(run_id)
        artifact_one = make_contract_pack(f"{seed}-one")
        path_one = workspace.save_attempt_artifact(run_id, attempt_one, "contract_pack_generated", artifact_one)
        snapshot_one = path_one.read_text(encoding="utf-8")

        attempt_two = workspace.create_attempt(run_id)
        artifact_two = make_contract_pack(f"{seed}-two")
        path_two = workspace.save_attempt_artifact(run_id, attempt_two, "contract_pack_generated", artifact_two)

        assert attempt_one != attempt_two
        assert path_one != path_two
        assert path_one.read_text(encoding="utf-8") == snapshot_one
        assert path_two.read_text(encoding="utf-8") != snapshot_one
        assert workspace.attempt_dir(run_id, attempt_one).is_dir()
        assert workspace.attempt_dir(run_id, attempt_two).is_dir()


def test_run_workspace_initializes_state_database() -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))

        assert workspace.state_db_path.exists()

        with sqlite3.connect(workspace.state_db_path) as connection:
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }

        assert "run_manifests" in tables
        assert "artifact_records" in tables
        assert "attempt_artifact_bindings" in tables
        assert "run_artifact_bindings" in tables
        assert "memory_records" in tables


def test_approved_attempt_artifacts_resolve_from_database_binding() -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()
        workspace.save_intent_version(run_id, make_intent_version("binding"))

        attempt_one = workspace.create_attempt(run_id)
        source_contract = make_contract_pack("source")
        source_path = workspace.save_attempt_artifact(run_id, attempt_one, "contract_pack", source_contract)

        attempt_two = workspace.create_attempt(run_id)
        misleading_path = workspace.attempt_dir(run_id, attempt_two) / "contract_pack.json"
        misleading_contract = make_contract_pack("misleading")
        workspace._write_json(misleading_path, misleading_contract.to_dict())

        with sqlite3.connect(workspace.state_db_path) as connection:
            artifact_ref = connection.execute(
                """
                SELECT artifact_ref
                FROM artifact_records
                WHERE run_id = ? AND attempt_no = ? AND artifact_name = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (run_id, attempt_one, "contract_pack"),
            ).fetchone()[0]

        workspace._bind_attempt_artifact_ref(
            run_id,
            attempt_two,
            "contract_pack",
            str(artifact_ref),
            source_attempt_no=attempt_one,
        )

        resolved_path = workspace.approved_contract_pack_path(run_id, attempt_two)
        resolved_contract = workspace.load_attempt_artifact(run_id, attempt_two, "contract_pack")

        assert resolved_path == source_path
        assert resolved_contract.dependency_requirements == source_contract.dependency_requirements
        assert resolved_contract.dependency_requirements != misleading_contract.dependency_requirements


def test_memory_records_load_from_database_after_file_is_removed() -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        memory = MemoryRecord(
            memory_id="memory-db-only",
            memory_type="incident",
            source_run_id="run-1",
            source_attempt_no=2,
            source_phase="executor",
            target_roles=["executor"],
            summary="payload shape failed",
            problem_pattern="oversized patch output",
            resolution_summary="shrink the patch scope",
            linked_skill_ids=[],
            keywords=["payload", "shape"],
            evidence_refs=["attempts/2/artifacts/intervention_briefing.json"],
            outcome="pending",
            created_at=utc_now(),
        )
        path = workspace.save_memory_record(memory)
        path.unlink()

        loaded = workspace.load_memory_record(memory.memory_id)
        listed = workspace.list_memory_records()

        assert loaded.memory_id == memory.memory_id
        assert any(item.memory_id == memory.memory_id for item in listed)


def test_frozen_approved_artifacts_resolve_for_future_attempts_without_copying() -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()
        workspace.save_intent_version(run_id, make_intent_version("frozen"))

        attempt_one = workspace.create_attempt(run_id)
        source_contract = make_contract_pack("frozen-source")
        source_path = workspace.freeze_approved_artifact(run_id, attempt_one, "contract_pack", source_contract)

        attempt_two = workspace.create_attempt(run_id)
        resolved_path = workspace.approved_contract_pack_path(run_id, attempt_two)
        loaded_contract = workspace.load_attempt_artifact(run_id, attempt_two, "contract_pack")

        assert resolved_path == source_path
        assert loaded_contract.dependency_requirements == source_contract.dependency_requirements
        assert not (workspace.attempt_dir(run_id, attempt_two) / "contract_pack.json").exists()


def test_executor_continuation_checkpoint_resolves_from_database_binding() -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()
        workspace.save_intent_version(run_id, make_intent_version("continuation"))

        attempt_one = workspace.create_attempt(run_id)
        baseline = make_merge_candidate("continuation")
        pending_plan = ChangedFilePlan(
            path=baseline.changed_files[0].path,
            operation=baseline.changed_files[0].operation,
            purpose="Primary implementation module.",
            content_guidance=["Keep the file minimal."],
        )
        blueprint = ImplementationBlueprint(
            intent_version_id=baseline.intent_version_id,
            change_summary=baseline.change_summary,
            entry_point=baseline.entry_point,
            run_command=baseline.run_command,
            changed_file_plans=[pending_plan],
            contract_version_ref=baseline.contract_version_ref,
            generated_at=utc_now(),
        )
        first_payload = {
            "kind": "executor_continuation",
            "approved_contract_ref": "artifact:contract",
            "approved_test_pack_ref": "artifact:test-pack",
            "generation_id": "generation-1",
            "baseline": baseline.to_dict(),
            "blueprint": blueprint.to_dict(),
            "pending_file": {
                "plan": pending_plan.to_dict(),
                "baseline_file": baseline.changed_files[0].to_dict(),
                "baseline_content": baseline.changed_files[0].content or "",
                "file_count": 1,
                "total_budget": 1600,
                "attempt_index": 1,
                "attempt_reports": [],
                "patch_protocol_records": [],
                "previous_content": None,
                "previous_issues": [],
                "patch_document": {
                    "path": pending_plan.path,
                    "operation": pending_plan.operation,
                    "purpose": pending_plan.purpose,
                    "patches": [],
                    "final_assertions": list(pending_plan.content_guidance),
                },
                "stream_state": {
                    "partial_buffer": "",
                    "inside_operation": False,
                },
                "applied_operations": [],
                "continuation_count": 0,
                "requested_max_tokens": 1600,
            },
            "pending_plan_index": 0,
            "completed_changed_files": [],
            "completed_patch_plans": [],
            "patch_protocol_records": [],
            "file_generation_report": [],
        }
        first_path = workspace.save_executor_continuation_checkpoint(run_id, attempt_one, first_payload)

        second_payload = dict(first_payload)
        second_payload["pending_file"] = dict(first_payload["pending_file"])
        second_payload["pending_file"]["continuation_count"] = 1
        second_path = workspace.save_executor_continuation_checkpoint(run_id, attempt_one, second_payload)
        loaded_payload = workspace.load_executor_continuation_checkpoint(run_id, attempt_one)
        resolved_path = workspace.executor_continuation_checkpoint_path(run_id, attempt_one)

        assert first_path == second_path
        assert resolved_path == second_path
        assert loaded_payload["pending_plan_index"] == 0
        assert loaded_payload["pending_file"]["continuation_count"] == 1


def test_executor_continuation_checkpoint_rejects_missing_baseline() -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()
        workspace.save_intent_version(run_id, make_intent_version("continuation"))

        attempt_one = workspace.create_attempt(run_id)

        try:
            workspace.save_executor_continuation_checkpoint(
                run_id,
                attempt_one,
                {
                    "kind": "executor_continuation",
                    "pending_file": {},
                    "pending_plan_index": 0,
                },
            )
        except ValidationError:
            pass
        else:  # pragma: no cover - defensive
            raise AssertionError("expected ValidationError for incomplete continuation checkpoint payload")
