"""Property-oriented tests for stage 6 validation components."""

from __future__ import annotations

from close_claw.models import ContextPack, utc_now
from close_claw.validation_layer import Judge, Validator
from tests.factories import make_execution_report, make_test_pack


def _judge_context(*, rubric_items, evidence_summary, contract_test_results_summary):
    return ContextPack(
        target_agent_role="judge",
        token_budget=1024,
        actual_token_count=256,
        compression_ratio=0.25,
        artifact_refs=["execution_report.json", "test_pack.json"],
        selected_fields={
            "intent_version_summary": {
                "intent_version_id": "v-judge",
                "task_goal": "deliver payments reconciliation",
            },
            "judge_rubric_checklist": rubric_items,
            "evidence_summary": evidence_summary,
            "contract_test_results_summary": contract_test_results_summary,
        },
        summary_blocks=[],
        excerpt_blocks=[],
        omitted_sections=[],
        traceback_refs={"judge_rubric_checklist": "test_pack.json"},
        generated_at=utc_now(),
    )


def test_judge_consumes_rubric_item_by_item() -> None:
    context = _judge_context(
        rubric_items=[
            {"item_id": "i1", "description": "payments reconciliation", "severity": "BLOCKER"},
            {"item_id": "i2", "description": "stdout evidence", "severity": "ADVISORY"},
        ],
        evidence_summary={
            "exception_types": [],
            "stack_traces": [],
            "exit_codes": [0],
            "probe_failures": [],
            "startup_failures": [],
            "error_fingerprints": {},
            "key_error_contexts": ["payments reconciliation completed"],
        },
        contract_test_results_summary={"passed": True, "combined_stdout": "stdout evidence"},
    )

    result = Judge().judge(context)

    assert len(result.checklist_results) == 2
    assert {item.item_id for item in result.checklist_results} == {"i1", "i2"}


def test_judge_does_not_compensate_failed_blocker_items() -> None:
    context = _judge_context(
        rubric_items=[
            {"item_id": "blocker", "description": "payments reconciled", "severity": "BLOCKER"},
            {"item_id": "advisory", "description": "runtimeerror logging", "severity": "ADVISORY"},
        ],
        evidence_summary={
            "exception_types": ["RuntimeError"],
            "stack_traces": ["Traceback ..."],
            "exit_codes": [1],
            "probe_failures": [],
            "startup_failures": [],
            "error_fingerprints": {"abc": 1},
            "key_error_contexts": ["RuntimeError while logging"],
        },
        contract_test_results_summary={"passed": False},
    )

    result = Judge().judge(context)

    assert result.machine_gate_pass is False
    assert result.blocker_failures == ["payments reconciled"]
    assert "runtimeerror logging" not in result.blocker_failures


def test_judge_stability_constraints_force_degradation() -> None:
    no_evidence = _judge_context(
        rubric_items=[{"item_id": "i1", "description": "payments", "severity": "BLOCKER"}],
        evidence_summary={},
        contract_test_results_summary={},
    )
    contradictory = _judge_context(
        rubric_items=[{"item_id": "i1", "description": "payments", "severity": "BLOCKER"}],
        evidence_summary={
            "exception_types": [],
            "stack_traces": [],
            "exit_codes": [1],
            "probe_failures": [],
            "startup_failures": [],
            "error_fingerprints": {},
            "key_error_contexts": ["payments complete"],
        },
        contract_test_results_summary={"passed": True},
    )

    no_evidence_result = Judge().judge(no_evidence)
    contradictory_result = Judge().judge(contradictory)

    assert no_evidence_result.abstain is True
    assert no_evidence_result.machine_gate_pass is False
    assert contradictory_result.consistency_check_status == "inconsistent"
    assert contradictory_result.machine_gate_pass is False


def test_validator_runs_contract_chain_before_judge() -> None:
    execution_report = make_execution_report("validator")
    execution_report.basic_test_results = {"passed": True}
    execution_report.syntax_check_results = {"passed": True}
    execution_report.health_check_pass = True
    execution_report.startup_success = True
    execution_report.refresh_sha256()
    test_pack = make_test_pack("validator")
    context = _judge_context(
        rubric_items=[{"item_id": "i1", "description": "context validator", "severity": "BLOCKER"}],
        evidence_summary=execution_report.evidence_summary.to_dict(),
        contract_test_results_summary={"passed": True, "combined_stdout": "context validator"},
    )

    validator = Validator()
    validator.validate(execution_report, test_pack, context)

    assert validator.last_execution_order == ["contract_chain", "judge"]


def test_validator_routes_failure_attribution_to_expected_targets() -> None:
    test_pack = make_test_pack("routes")
    validator = Validator()

    implementation_report = make_execution_report("implementation")
    implementation_report.syntax_check_results = {"passed": False, "failures": [{"path": "x.py"}]}
    implementation_report.basic_test_results = {"passed": False}
    implementation_report.health_check_pass = False
    implementation_report.refresh_sha256()

    test_defect_report = make_execution_report("test_defect")
    test_defect_report.api_probe_samples = [{"reason": "unsupported_check_type", "passed": False}]
    test_defect_report.basic_test_results = {"passed": False}
    test_defect_report.health_check_pass = False
    test_defect_report.refresh_sha256()

    ambiguous_report = make_execution_report("ambiguous")
    ambiguous_report.api_probe_samples = [{"error": "connection timeout", "passed": False}]
    ambiguous_report.evidence_summary.probe_failures = ["timeout"]
    ambiguous_report.basic_test_results = {"passed": False}
    ambiguous_report.health_check_pass = False
    ambiguous_report.refresh_sha256()

    empty_context = _judge_context(rubric_items=[], evidence_summary={}, contract_test_results_summary={})
    implementation_result = validator.validate(implementation_report, test_pack, empty_context)
    test_defect_result = validator.validate(test_defect_report, test_pack, empty_context)
    ambiguous_result = validator.validate(ambiguous_report, test_pack, empty_context)

    assert implementation_result.route_target == "executor"
    assert test_defect_result.route_target == "tester"
    assert ambiguous_result.route_target == "human"


def test_validator_defaults_conflicting_dual_chain_to_contract_defect() -> None:
    execution_report = make_execution_report("conflict")
    execution_report.basic_test_results = {"passed": True}
    execution_report.syntax_check_results = {"passed": True}
    execution_report.health_check_pass = True
    execution_report.startup_success = True
    execution_report.refresh_sha256()
    test_pack = make_test_pack("conflict")
    context = _judge_context(
        rubric_items=[{"item_id": "blocker", "description": "payments reconciled", "severity": "BLOCKER"}],
        evidence_summary=execution_report.evidence_summary.to_dict(),
        contract_test_results_summary={"passed": False},
    )

    result = Validator().validate(execution_report, test_pack, context)

    assert result.failure_attribution == "contract_defect"
    assert result.route_target == "architect"
    assert result.conflict_detected is True
