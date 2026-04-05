"""Property-oriented tests for stage 11 reliability components."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from close_claw.control_layer import Steward
from close_claw.execution_layer import Architect
from close_claw.models import PhaseJournalEntry, utc_now
from close_claw.reliability_layer import RecoveryManager, TokenBudgetMonitor, TraceabilityService
from close_claw.workspace import RunWorkspace
from tests.factories import make_contract_pack, make_phase_journal_entry, make_side_effect_marker


@pytest.mark.parametrize(
    ("side_effect_class", "expected_strategy"),
    [
        ("reversible", "rollback"),
        ("compensatable", "rollback"),
        ("idempotent_only", "human_handoff"),
        ("irreversible_manual", "human_handoff"),
    ],
)
def test_recovery_manager_prevents_replaying_committed_side_effects(
    side_effect_class: str,
    expected_strategy: str,
) -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()
        attempt_no = workspace.create_attempt(run_id)
        entry = make_phase_journal_entry("recovery")
        entry.phase_name = "promotion"
        entry.attempt_no = attempt_no
        entry.status = "failed"
        entry.idempotency_key = "idem-recovery"
        entry.failure_attribution = "promotion failure"
        entry.refresh_sha256()
        workspace.append_phase_journal(run_id, entry)

        marker = make_side_effect_marker("recovery")
        marker.side_effect_class = side_effect_class
        marker.committed = True
        marker.idempotency_key = "idem-recovery"
        marker.commit_timestamp = utc_now()
        marker.rollback_status = "not_attempted"
        marker.refresh_sha256()
        workspace.update_side_effect_markers(run_id, [marker])

        manager = RecoveryManager(workspace)
        plan = manager.plan_recovery(run_id)

        assert manager.should_execute_side_effect(run_id, "idem-recovery") is False
        assert plan["strategy"] == expected_strategy
        assert plan["idempotency_key"] == "idem-recovery"


def test_recovery_manager_replays_when_no_committed_side_effects_exist() -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()
        entry = make_phase_journal_entry("replay")
        entry.phase_name = "executor"
        entry.status = "failed"
        entry.idempotency_key = "idem-replay"
        entry.failure_attribution = "sandbox failed"
        entry.refresh_sha256()
        workspace.append_phase_journal(run_id, entry)

        manager = RecoveryManager(workspace)
        plan = manager.plan_recovery(run_id)

        assert manager.should_execute_side_effect(run_id, "idem-replay") is True
        assert plan["strategy"] == "replay"


def test_traceability_service_returns_artifact_lineage_and_gate_audit() -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        steward = Steward(workspace)
        run = steward.receive_task(
            "Implement payment flow",
            explicit_fields={
                "success_criteria": ["tests pass"],
                "key_constraints": ["docker validation only"],
            },
        )
        steward.confirm_intent(run["run_id"])
        attempt_no = workspace.create_attempt(run["run_id"])
        contract = make_contract_pack("trace")
        contract.interface_constraints["service_name"] = "trace_service"
        contract.interface_constraints["path"] = "/trace"
        contract.refresh_sha256()
        generated_path = workspace.save_attempt_artifact(run["run_id"], attempt_no, "contract_pack_generated", contract)

        workspace.append_phase_journal(
            run["run_id"],
            PhaseJournalEntry(
                phase_name="architect",
                attempt_no=attempt_no,
                status="succeeded",
                input_artifact_refs=[str(workspace.current_intent_path(run["run_id"]))],
                output_artifact_refs=[str(generated_path)],
                intent_version_id=workspace.load_run_manifest(run["run_id"]).current_intent_version_id,
                idempotency_key=f"{run['run_id']}:architect:{attempt_no}",
                failure_attribution=None,
                timestamp=utc_now(),
            ),
        )

        steward.open_gate(
            run["run_id"],
            attempt_no,
            gate_name="architect_gate",
            draft_artifact_name="contract_pack_generated",
            agent=Architect(),
        )
        steward.process_gate_input(
            run["run_id"],
            attempt_no,
            gate_name="architect_gate",
            draft_artifact_name="contract_pack_generated",
            input_text="Why this design?",
            agent=Architect(),
        )
        steward.process_gate_input(
            run["run_id"],
            attempt_no,
            gate_name="architect_gate",
            draft_artifact_name="contract_pack_generated",
            input_text="/edit add compatibility note",
            agent=Architect(),
        )
        steward.process_gate_input(
            run["run_id"],
            attempt_no,
            gate_name="architect_gate",
            draft_artifact_name="contract_pack_generated",
            input_text="/approve approved",
            agent=Architect(),
        )

        traceability = TraceabilityService(workspace)
        lineage = traceability.artifact_lineage(run["run_id"], str(generated_path))
        audit = traceability.gate_audit(run["run_id"], attempt_no, "architect_gate")

        assert lineage[0]["direction"] == "produced"
        assert audit["briefing_ref"]
        assert audit["command_history"]
        assert audit["question_answer_log"]
        assert audit["decision"]["decision"] == "edit_and_approve"
        assert audit["pending_diff_ref"]


def test_token_budget_monitor_updates_manifest_and_phase_journal() -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        steward = Steward(workspace)
        run = steward.receive_task(
            "Implement payment flow",
            explicit_fields={
                "success_criteria": ["tests pass"],
                "key_constraints": ["docker validation only"],
            },
        )
        steward.confirm_intent(run["run_id"])
        attempt_no = workspace.create_attempt(run["run_id"])

        monitor = TokenBudgetMonitor(workspace, budgets={"architect": 100})
        record = monitor.record_usage(
            run["run_id"],
            attempt_no,
            phase_name="architect_context",
            agent_role="architect",
            input_tokens=80,
            output_tokens=40,
        )
        manifest = workspace.load_run_manifest(run["run_id"])
        journal = workspace.load_phase_journal(run["run_id"])
        artifact_payload = json.loads(Path(record["artifact_ref"]).read_text(encoding="utf-8"))

        assert record["warning"] is True
        assert record["compression_triggered"] is True
        assert manifest.total_token_consumption["architect"] == 120
        assert journal[-1].failure_attribution == "token_budget_warning"
        assert artifact_payload["total_tokens"] == 120
        assert artifact_payload["compression_triggered"] is True
