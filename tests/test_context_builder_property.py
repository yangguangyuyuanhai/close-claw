"""Property tests for context pack budgets and evidence-first compression."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from hypothesis import given, strategies as st

from close_claw.context_builder import ContextPackBuilder
from close_claw.workspace import RunWorkspace
from tests.factories import (
    make_contract_pack,
    make_execution_report,
    make_intent_version,
    make_test_pack,
)


@given(
    repeat_count=st.integers(min_value=3_000, max_value=5_000)
)
def test_context_pack_respects_budget_and_preserves_traceback_refs(repeat_count: int) -> None:
    with TemporaryDirectory() as temp_dir:
        log_blob = "budget-log " * repeat_count
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()
        workspace.save_intent_version(run_id, make_intent_version("budget"))
        attempt_no = workspace.create_attempt(run_id)
        workspace.save_attempt_artifact(run_id, attempt_no, "contract_pack", make_contract_pack("budget"))
        workspace.save_attempt_artifact(run_id, attempt_no, "test_pack", make_test_pack("budget"))
        workspace.save_attempt_artifact(
            run_id,
            attempt_no,
            "execution_report",
            make_execution_report("budget", log_blob=log_blob),
        )

        builder = ContextPackBuilder(workspace, budgets={"judge": 512})
        context_pack = builder.build_for_judge(run_id, attempt_no)

        assert context_pack.actual_token_count <= context_pack.token_budget
        assert "judge_rubric_checklist" in context_pack.traceback_refs
        assert "evidence_summary" in context_pack.traceback_refs


@given(
    repeat_count=st.integers(min_value=4_000, max_value=6_000)
)
def test_context_pack_drops_low_value_logs_before_key_evidence(repeat_count: int) -> None:
    with TemporaryDirectory() as temp_dir:
        log_blob = "evidence-log " * repeat_count
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()
        workspace.save_intent_version(run_id, make_intent_version("evidence"))
        attempt_no = workspace.create_attempt(run_id)
        workspace.save_attempt_artifact(run_id, attempt_no, "contract_pack", make_contract_pack("evidence"))
        workspace.save_attempt_artifact(run_id, attempt_no, "test_pack", make_test_pack("evidence"))
        workspace.save_attempt_artifact(
            run_id,
            attempt_no,
            "execution_report",
            make_execution_report("evidence", log_blob=log_blob),
        )

        builder = ContextPackBuilder(workspace, budgets={"judge": 384})
        context_pack = builder.build_for_judge(run_id, attempt_no)

        assert "evidence_summary" in context_pack.selected_fields or any(
            block.section == "evidence_summary" for block in context_pack.summary_blocks + context_pack.excerpt_blocks
        )
        assert "judge_rubric_checklist" in context_pack.selected_fields or any(
            block.section == "judge_rubric_checklist"
            for block in context_pack.summary_blocks + context_pack.excerpt_blocks
        )
        assert any(section in context_pack.omitted_sections for section in ["stdout_summary", "stderr_summary"])


def test_executor_context_uses_frozen_contract_without_legacy_memory_sections() -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()
        workspace.save_intent_version(run_id, make_intent_version("executor-clean"))
        attempt_no = workspace.create_attempt(run_id)
        workspace.freeze_approved_artifact(
            run_id,
            attempt_no,
            "contract_pack",
            make_contract_pack("executor-clean"),
        )
        workspace.freeze_approved_artifact(
            run_id,
            attempt_no,
            "test_pack",
            make_test_pack("executor-clean"),
        )

        builder = ContextPackBuilder(workspace)
        context_pack = builder.build_for_executor(run_id, attempt_no)

        assert "contract_pack" in context_pack.selected_fields
        assert "contract_pack_summary" not in context_pack.selected_fields
        assert "relevant_memories" not in context_pack.selected_fields
        assert context_pack.traceback_refs["contract_pack"].startswith("artifact:")
        assert context_pack.traceback_refs["test_pack"].startswith("artifact:")


def test_executor_context_rejects_attempt_binding_that_drifted_from_frozen_artifact() -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()
        workspace.save_intent_version(run_id, make_intent_version("executor-drift"))
        attempt_one = workspace.create_attempt(run_id)
        workspace.freeze_approved_artifact(
            run_id,
            attempt_one,
            "contract_pack",
            make_contract_pack("executor-clean"),
        )
        workspace.freeze_approved_artifact(
            run_id,
            attempt_one,
            "test_pack",
            make_test_pack("executor-clean"),
        )

        attempt_two = workspace.create_attempt(run_id)
        workspace.save_attempt_artifact(run_id, attempt_two, "contract_pack", make_contract_pack("executor-drifted"))
        workspace.bind_attempt_artifact_from_run(run_id, attempt_two, "test_pack", source_attempt_no=attempt_one)

        builder = ContextPackBuilder(workspace)
        try:
            builder.build_for_executor(run_id, attempt_two)
        except ValueError as exc:
            assert "is not bound to the frozen run artifact" in str(exc)
            assert "contract_pack" in str(exc)
        else:  # pragma: no cover - defensive
            raise AssertionError("expected ValueError for drifted approved artifact binding")
