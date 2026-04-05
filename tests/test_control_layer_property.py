"""Property-oriented tests for stage 9 control-layer components."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from close_claw.control_layer import RunDriver, Steward, TaskStatus
from close_claw.execution_layer import Architect, Tester
from close_claw.models import PreflightResult, utc_now
from close_claw.workspace import RunWorkspace
from tests.factories import make_contract_pack, make_test_pack, make_validator_report


def test_steward_requires_clarification_and_preserves_intent_versions() -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        steward = Steward(workspace)

        first = steward.receive_task("Implement payment flow")
        second = steward.receive_task("Implement reporting flow")

        assert first["run_id"] != second["run_id"]
        assert first["clarification_required"] is True
        assert {"success_criteria", "key_constraints"} <= set(first["missing_fields"])

        confirmed = steward.confirm_intent(
            first["run_id"],
            success_criteria=["tests pass", "payments visible"],
            key_constraints=["python only", "docker validation only"],
        )
        revised = steward.confirm_intent(
            first["run_id"],
            task_goal="Implement revised payment flow",
            success_criteria=["tests pass", "payments visible", "docs updated"],
            key_constraints=["python only", "docker validation only"],
            version_source="revision",
        )

        versions = list((workspace.run_dir(first["run_id"]) / "intent_versions").glob("v-*.md"))
        manifest = workspace.load_run_manifest(first["run_id"])

        assert confirmed.intent_version_id == "v-1"
        assert revised.intent_version_id == "v-2"
        assert len(versions) == 2
        assert manifest.current_intent_version_id == "v-2"


def test_circuit_breaker_generates_dead_letter_snapshot() -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        steward = Steward(workspace, retry_defaults={"validator": 1})
        run = steward.receive_task(
            "Implement payment flow",
            explicit_fields={
                "success_criteria": ["tests pass"],
                "key_constraints": ["docker validation only"],
            },
        )
        intent = steward.confirm_intent(run["run_id"])
        attempt_no = workspace.create_attempt(run["run_id"])

        result = steward.handle_retryable_failure(
            run["run_id"],
            phase_name="validator",
            attempt_no=attempt_no,
            failure_reason="judge confidence too low",
            intent_version_id=intent.intent_version_id,
        )
        manifest = workspace.load_run_manifest(run["run_id"])
        snapshot = workspace.load_dead_letter_snapshot(run["run_id"])

        assert result["state"] == TaskStatus.HUMAN_INTERVENTION_REQUIRED.value
        assert manifest.current_task_status == TaskStatus.HUMAN_INTERVENTION_REQUIRED.value
        assert snapshot.current_phase == "validator"
        assert snapshot.last_failure_reason == "judge confidence too low"
        assert snapshot.loop_trace


def test_gatekeeper_briefing_and_gate_approval_flow() -> None:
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
        contract = make_contract_pack("gate")
        contract.interface_constraints["service_name"] = "gate_service"
        contract.interface_constraints["path"] = "/gate"
        contract.refresh_sha256()
        workspace.save_attempt_artifact(run["run_id"], attempt_no, "contract_pack_generated", contract)

        session = steward.open_gate(
            run["run_id"],
            attempt_no,
            gate_name="architect_gate",
            draft_artifact_name="contract_pack_generated",
            agent=Architect(),
            preflight_result=PreflightResult(
                passed=True,
                failures=[],
                warnings=["review mock boundaries"],
                generated_at=utc_now(),
            ),
        )
        briefing = workspace.load_gatekeeper_briefing(run["run_id"], attempt_no, "architect_gate")
        ask_result = steward.process_gate_input(
            run["run_id"],
            attempt_no,
            gate_name="architect_gate",
            draft_artifact_name="contract_pack_generated",
            input_text="Why is this boundary minimal?",
            agent=Architect(),
        )
        edit_result = steward.process_gate_input(
            run["run_id"],
            attempt_no,
            gate_name="architect_gate",
            draft_artifact_name="contract_pack_generated",
            input_text="/edit strengthen review focus on compatibility",
            agent=Architect(),
        )
        approve_result = steward.process_gate_input(
            run["run_id"],
            attempt_no,
            gate_name="architect_gate",
            draft_artifact_name="contract_pack_generated",
            input_text="/approve approved after edits",
            agent=Architect(),
        )
        decision = workspace.load_gate_decision(run["run_id"], attempt_no, "architect_gate")
        final_session = workspace.load_gate_session(run["run_id"], attempt_no, "architect_gate")

        assert session.status == "mode_prompt"
        assert briefing.where_are_we
        assert briefing.what_is_this
        assert briefing.proposal_summary
        assert briefing.proposal_highlights
        assert briefing.next_action_summary
        assert briefing.what_to_check
        assert briefing.what_happens_next == "tester"
        assert briefing.recommended_inquiries
        assert "gate_service" in briefing.proposal_summary
        assert any("/gate" in item for item in briefing.proposal_highlights)
        assert "Architect view" in ask_result["answer"]
        assert ask_result["session"].status == "manual_review"
        assert edit_result["session"].status == "pending_edit"
        assert edit_result["diff"]
        assert approve_result["decision"].decision == "edit_and_approve"
        assert decision.route_target == "tester"
        assert final_session.status == "approved"
        assert workspace.approved_contract_pack_path(run["run_id"], attempt_no).exists()


def test_steward_localizes_clarification_and_gate_briefing_in_chinese_mode() -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        steward = Steward(workspace, language="zh")
        run = steward.receive_task("实现支付流程")

        assert run["clarification_required"] is True
        assert run["clarification_questions"][0]["question"] == "任务完成必须满足哪些条件？"
        assert "测试通过" in run["clarification_questions"][0]["recommended_options"]

        steward.confirm_intent(
            run["run_id"],
            task_goal="实现支付流程",
            success_criteria=["测试通过"],
            key_constraints=["仅在 Docker 中验证"],
        )
        attempt_no = workspace.create_attempt(run["run_id"])
        contract = make_contract_pack("gate-zh")
        contract.interface_constraints["service_name"] = "gate_service"
        contract.interface_constraints["path"] = "/gate"
        contract.refresh_sha256()
        workspace.save_attempt_artifact(run["run_id"], attempt_no, "contract_pack_generated", contract)

        steward.open_gate(
            run["run_id"],
            attempt_no,
            gate_name="architect_gate",
            draft_artifact_name="contract_pack_generated",
            agent=Architect(language="zh"),
            preflight_result=PreflightResult(
                passed=True,
                failures=[],
                warnings=["检查 mock 边界"],
                generated_at=utc_now(),
            ),
        )
        briefing = workspace.load_gatekeeper_briefing(run["run_id"], attempt_no, "architect_gate")
        ask_result = steward.process_gate_input(
            run["run_id"],
            attempt_no,
            gate_name="architect_gate",
            draft_artifact_name="contract_pack_generated",
            input_text="为什么这是最小边界？",
            agent=Architect(language="zh"),
        )

        assert briefing.where_are_we == f"当前位于第 {attempt_no} 轮的 architect_gate"
        assert briefing.what_is_this == "ContractPack 正在等待人工审查"
        assert "gate_service" in briefing.proposal_summary
        assert briefing.proposal_highlights
        assert "Tester" in briefing.next_action_summary
        assert briefing.recommended_inquiries
        assert any("是否" in item for item in briefing.recommended_inquiries)
        assert "Architect 视角" in ask_result["answer"]


def test_gatekeeper_briefing_uses_distinct_architect_and_tester_proposal_summaries() -> None:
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
        contract = make_contract_pack("arch")
        contract.interface_constraints["service_name"] = "arch_service"
        contract.interface_constraints["path"] = "/arch"
        contract.refresh_sha256()
        workspace.save_attempt_artifact(run["run_id"], attempt_no, "contract_pack_generated", contract)
        workspace.save_attempt_artifact(run["run_id"], attempt_no, "test_pack_generated", make_test_pack("test"))

        steward.open_gate(
            run["run_id"],
            attempt_no,
            gate_name="architect_gate",
            draft_artifact_name="contract_pack_generated",
            agent=Architect(),
        )
        steward.open_gate(
            run["run_id"],
            attempt_no,
            gate_name="tester_gate",
            draft_artifact_name="test_pack_generated",
            agent=Tester(),
        )

        architect_briefing = workspace.load_gatekeeper_briefing(run["run_id"], attempt_no, "architect_gate")
        tester_briefing = workspace.load_gatekeeper_briefing(run["run_id"], attempt_no, "tester_gate")

        assert "Architect proposes" in architect_briefing.proposal_summary
        assert "Tester proposes" in tester_briefing.proposal_summary
        assert architect_briefing.proposal_summary != tester_briefing.proposal_summary
        assert architect_briefing.next_action_summary != tester_briefing.next_action_summary


def test_gate_reject_creates_new_attempt_and_only_explicit_terminal_commands_close_session() -> None:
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
        workspace.save_attempt_artifact(run["run_id"], attempt_no, "test_pack_generated", make_test_pack("gate-reject"))

        steward.open_gate(
            run["run_id"],
            attempt_no,
            gate_name="tester_gate",
            draft_artifact_name="test_pack_generated",
            agent=Tester(),
        )
        question_result = steward.process_gate_input(
            run["run_id"],
            attempt_no,
            gate_name="tester_gate",
            draft_artifact_name="test_pack_generated",
            input_text="Can we add more health checks?",
            agent=Tester(),
        )
        diff_result = steward.process_gate_input(
            run["run_id"],
            attempt_no,
            gate_name="tester_gate",
            draft_artifact_name="test_pack_generated",
            input_text="/diff",
            agent=Tester(),
        )
        reject_result = steward.process_gate_input(
            run["run_id"],
            attempt_no,
            gate_name="tester_gate",
            draft_artifact_name="test_pack_generated",
            input_text="/reject contract mismatch",
            agent=Tester(),
        )
        session = workspace.load_gate_session(run["run_id"], attempt_no, "tester_gate")

        assert question_result["session"].status == "manual_review"
        assert diff_result["session"].status == "manual_review"
        assert reject_result["new_attempt_no"] == attempt_no + 1
        assert reject_result["decision"].route_target == "architect"
        assert session.status == "rejected"
        assert workspace.attempt_dir(run["run_id"], attempt_no + 1).exists()


def test_stage_context_passing_and_steward_only_control_plane() -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        steward = Steward(workspace)
        driver = RunDriver(steward)
        run = steward.receive_task(
            "Implement payment flow",
            explicit_fields={
                "success_criteria": ["tests pass"],
                "key_constraints": ["docker validation only"],
            },
        )
        steward.confirm_intent(run["run_id"])
        attempt_no = workspace.create_attempt(run["run_id"])

        context = driver.advance(
            run["run_id"],
            attempt_no,
            current_phase="architect_gate",
            next_phase="tester",
            input_artifact_refs=["contract_pack.json"],
            output_artifact_refs=["test_pack.generated.json"],
        )

        assert context["run_dir"] == str(workspace.run_dir(run["run_id"]))
        assert context["attempt_no"] == attempt_no
        assert context["input_artifact_refs"] == ["contract_pack.json"]

        with pytest.raises(PermissionError):
            driver.advance(
                run["run_id"],
                attempt_no,
                current_phase="tester_gate",
                next_phase="executor",
                actor="architect",
            )

        with pytest.raises(PermissionError):
            steward.execute_high_risk_action(action_name="apply", actor="executor")

        workspace.save_attempt_artifact(run["run_id"], attempt_no, "contract_pack_generated", make_contract_pack("cp"))
        with pytest.raises(PermissionError):
            steward.open_gate(
                run["run_id"],
                attempt_no,
                gate_name="architect_gate",
                draft_artifact_name="contract_pack_generated",
                agent=Architect(),
                actor="architect",
            )

        class DummyPromotion:
            def promote(self, run_id: str, attempt_no: int, validator_report):  # noqa: ANN001
                raise AssertionError("should not be reached")

        with pytest.raises(PermissionError):
            steward.trigger_promotion(
                DummyPromotion(),
                run["run_id"],
                attempt_no,
                make_validator_report("cp"),
                actor="validator",
            )


def test_high_risk_action_protocol_runs_required_steps_in_order() -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        steward = Steward(workspace)

        result = steward.execute_high_risk_action(
            action_name="canonical-apply",
            auth_check=lambda: True,
            validate=lambda: True,
            dry_run=lambda: True,
            apply=lambda: True,
            health_check=lambda: False,
            rollback_if_needed=lambda: True,
        )

        assert result["status"] == "rolled_back"
        assert [step["step"] for step in result["step_trace"]] == [
            "plan",
            "auth_check",
            "validate",
            "dry_run",
            "apply",
            "health_check",
            "rollback_if_needed",
        ]


@pytest.mark.parametrize(
    ("classification", "expected_route", "expected_state"),
    [
        ("implementation_change", "executor", TaskStatus.QUEUED.value),
        ("spec_change", "architect", TaskStatus.QUEUED.value),
        ("strategy_change", "human", TaskStatus.HUMAN_INTERVENTION_REQUIRED.value),
        ("stop", "human", TaskStatus.STOPPED_BY_HUMAN.value),
    ],
)
def test_human_rejection_routes_deterministically(
    classification: str,
    expected_route: str,
    expected_state: str,
) -> None:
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
        workspace.create_attempt(run["run_id"])

        result = steward.handle_human_rejection(
            run["run_id"],
            make_validator_report("human-route"),
            rejection_classification=classification,
            revised_intent={
                "task_goal": "Implement revised payment flow",
                "success_criteria": ["tests pass", "docs updated"],
                "key_constraints": ["docker validation only"],
                "explicit_non_goals": [],
            },
        )
        manifest = workspace.load_run_manifest(run["run_id"])

        assert result["route_target"] == expected_route
        assert result["next_state"] == expected_state
        if classification in {"strategy_change", "stop"}:
            assert result["new_attempt_no"] is None
            assert manifest.current_task_status == expected_state
        else:
            assert result["new_attempt_no"] is not None


def test_transport_failure_context_reflects_prior_briefing_and_scope_reduction_choice() -> None:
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
        intent = steward.confirm_intent(run["run_id"])
        attempt_no = workspace.create_attempt(run["run_id"])

        briefing = steward.create_intervention_briefing(
            run["run_id"],
            attempt_no=attempt_no,
            source_phase="executor",
            failure_reason="SSL: UNEXPECTED_EOF_WHILE_READING",
            intent_version=intent,
            diagnostics={
                "approval_required": True,
                "repair_stage": True,
                "consecutive_transport_failures": 1,
            },
        )
        assert briefing.recommended_option_id == "retry_executor_with_narrower_scope"

        decision = steward.choose_intervention_option(
            run["run_id"],
            attempt_no=attempt_no,
            option_id="retry_executor_with_narrower_scope",
            selected_by="integration-test",
            review_notes="retry with reduced scope",
        )

        context = steward.transport_failure_context(
            run["run_id"],
            source_phase="executor",
            before_attempt_no=decision.next_attempt_no,
        )

        assert context["approval_required"] is True
        assert context["repair_stage"] is True
        assert context["auto_scope_reduction_applied"] is True
        assert context["consecutive_transport_failures"] == 2


def test_choose_intervention_option_carries_failure_diagnostics_into_rework_feedback() -> None:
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
        intent = steward.confirm_intent(run["run_id"])
        attempt_no = workspace.create_attempt(run["run_id"])

        briefing = steward.create_intervention_briefing(
            run["run_id"],
            attempt_no=attempt_no,
            source_phase="executor",
            failure_reason="ChangedFilePatchPlan contains an incomplete patch item.",
            intent_version=intent,
            diagnostics={
                "failure_fingerprint": "abc123fingerprint",
                "path": "src/generated_app.py",
                "patch_index": 0,
                "missing_fields": ["patch_type", "new_snippet"],
                "normalization_applied": True,
                "approval_required": True,
                "repair_stage": True,
            },
        )

        decision = steward.choose_intervention_option(
            run["run_id"],
            attempt_no=attempt_no,
            option_id="repair_executor_payload_shape",
            selected_by="integration-test",
            review_notes="repair malformed payload",
        )
        feedback_path = workspace.latest_rework_feedback_path(
            run["run_id"],
            "executor",
            before_attempt_no=decision.next_attempt_no,
        )
        assert feedback_path is not None

        payload = json.loads(feedback_path.read_text(encoding="utf-8"))
        diagnostics = payload["diagnostics"]

        assert briefing.failure_fingerprint == "abc123fingerprint"
        assert diagnostics["failure_fingerprint"] == "abc123fingerprint"
        assert diagnostics["path"] == "src/generated_app.py"
        assert diagnostics["patch_index"] == 0
        assert diagnostics["missing_fields"] == ["patch_type", "new_snippet"]
        assert diagnostics["normalization_applied"] is True
        assert diagnostics["approval_required"] is True
        assert diagnostics["repair_stage"] is True
