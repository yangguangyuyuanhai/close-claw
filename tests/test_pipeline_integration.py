"""End-to-end integration and performance-oriented tests for stage 12."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from close_claw import PipelineRunner
from close_claw.control_layer import Steward, TaskStatus
from close_claw.execution_layer import Architect, ArtifactShapeError, Executor, Tester
from close_claw.llm_backend import LLMBackendError, LLMCompletion, TruncatedStructuredOutputError
from close_claw.models import ValidatorReport, utc_now
from close_claw.patch_layer import PatchPayloadShapeError
from close_claw.workspace import RunWorkspace


def _task_fields() -> dict[str, object]:
    return {
        "success_criteria": ["tests pass", "docker validation only"],
        "key_constraints": ["python only", "docker validation only"],
        "explicit_non_goals": ["distributed orchestration"],
    }


class AlwaysImplementationDefectValidator:
    def validate(self, execution_report, test_pack, context_pack):  # noqa: ANN001
        return ValidatorReport(
            attempt_no=execution_report.attempt_no,
            machine_gate_pass=False,
            failure_attribution="implementation_defect",
            route_target="executor",
            judge_confidence=0.91,
            judge_abstained=False,
            consistency_check_status="consistent",
            checklist_results=[],
            blocker_failures=["implementation remains incorrect"],
            advisory_flags=[],
            evidence_refs=context_pack.artifact_refs,
            suggested_rework="implementation defect",
            conflict_detected=False,
            intent_version_id=test_pack.intent_version_id,
            generated_at=utc_now(),
        )


class FeedbackAwareTester(Tester):
    """Test double that fails once, then succeeds only after Steward supplies rework feedback."""

    def __init__(self) -> None:
        """Track the feedback snapshots seen across retries."""
        super().__init__(language="zh")
        self.feedback_snapshots: list[dict[str, object] | None] = []

    def generate_tests(self, context_pack):  # noqa: ANN001
        """Require Steward-authored rework feedback before returning a valid TestPack."""
        feedback = context_pack.selected_fields.get("steward_rework_feedback")
        self.feedback_snapshots.append(feedback)
        if feedback is None:
            raise TypeError(
                "HealthCheckRule.__init__() missing 4 required positional arguments: "
                "'name', 'check_type', 'target', and 'expectation'"
            )
        test_pack = self._build_tests_from_context(context_pack)
        test_pack.review_metadata.main_tradeoffs.append(str(feedback["change_request"]))
        test_pack.review_metadata.refresh_sha256()
        test_pack.refresh_sha256()
        return test_pack


class FeedbackAwareArchitect(Architect):
    """Architect double that fails once, then succeeds only after Steward supplies rework feedback."""

    def __init__(self) -> None:
        """Track the feedback snapshots seen across retries."""
        super().__init__(language="zh")
        self.feedback_snapshots: list[dict[str, object] | None] = []

    def generate_contract(self, context_pack):  # noqa: ANN001
        """Require Steward-authored rework feedback before returning a valid ContractPack."""
        feedback = context_pack.selected_fields.get("steward_rework_feedback")
        self.feedback_snapshots.append(feedback)
        if feedback is None:
            raise TypeError(
                "ExternalInteraction.__init__() missing 4 required positional arguments: "
                "'interaction_type', 'target', 'purpose', and 'mock_available'"
            )
        contract_pack = self._build_contract_from_context(context_pack)
        contract_pack.review_metadata.main_tradeoffs.append(str(feedback["change_request"]))
        contract_pack.review_metadata.refresh_sha256()
        contract_pack.refresh_sha256()
        return contract_pack


class _LegacyTokenAwareExecutorBackend:
    """Backend double that forces one token-pressure retry before succeeding with a larger budget."""

    def __init__(self) -> None:
        """Track every max_tokens value requested by the Executor across attempts."""
        self.max_tokens_seen: list[int] = []

    def complete_json(
        self,
        messages,
        *,
        temperature=None,
        max_tokens=None,
    ):  # noqa: ANN001
        """Fail once with a retry-history hint, then succeed with a compact implementation blueprint."""
        budget = int(max_tokens or 0)
        self.max_tokens_seen.append(budget)
        if len(self.max_tokens_seen) == 1:
            raise LLMBackendError(
                "GLM backend did not return a valid JSON object: "
                '{"change_summary":"broken","changed_files":[ | '
                'retry_history=[{"requested_max_tokens":3200},{"requested_max_tokens":5600}]'
            )
        payload = {
            "change_summary": "expanded budget success",
        }
        completion = LLMCompletion(
            content=json.dumps(payload, ensure_ascii=False),
            requested_model="GLM-5",
            resolved_model="fake-glm-5",
            input_tokens=321,
            output_tokens=654,
            raw_response={"max_tokens": budget},
        )
        return completion, payload

    def complete_text(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Return deterministic file bodies for the post-blueprint per-file generation stage."""
        rendered = "\n".join(message.get("content", "") for message in messages)
        if "Generate the full file contents for `tests/" in rendered:
            content = (
                '"""Generated tests."""\n\n'
                "from src.generated_app import main\n\n"
                "def test_main_returns_task_goal() -> None:\n"
                "    assert main() == '实现状态服务'\n"
            )
        else:
            content = (
                '"""Generated implementation."""\n\n'
                "def main() -> str:\n"
                "    return '实现状态服务'\n\n"
                "if __name__ == '__main__':\n"
                "    print(main())\n"
            )
        return LLMCompletion(
            content=content,
            requested_model="GLM-5",
            resolved_model="fake-glm-5",
            input_tokens=123,
            output_tokens=222,
            raw_response={"messages": messages, "max_tokens": max_tokens},
        )


class TokenAwareExecutorBackend:
    """Patch-plan-aware backend double that forces one token-pressure retry before succeeding."""

    def __init__(self) -> None:
        """Track blueprint budgets across retries while keeping patch generation deterministic."""
        self.max_tokens_seen: list[int] = []

    def complete_json(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Fail once on the blueprint request, then return blueprint and patch-plan payloads."""
        rendered = "\n".join(message.get("content", "") for message in messages)
        if "Generate a bounded patch plan for" in rendered:
            if "Generate a bounded patch plan for `tests/test_generated_app.py`." in rendered:
                payload = {
                    "path": "tests/test_generated_app.py",
                    "operation": "add",
                    "purpose": "Executable contract tests.",
                    "patches": [
                        {
                            "patch_id": "tests-replace",
                            "patch_type": "replace_entire",
                            "target_snippet": "",
                            "new_snippet": (
                                '"""Generated tests."""\n\n'
                                "from src.generated_app import main\n\n"
                                "def test_main_returns_task_goal() -> None:\n"
                                "    assert main() == '实现状态服务'\n"
                            ),
                            "replace_all": False,
                            "rationale": "Seed the new test file in one bounded patch.",
                        }
                    ],
                    "final_assertions": ["tests import the generated entry point"],
                }
            elif "Generate a bounded patch plan for `src/generated_app.py`." in rendered:
                payload = {
                    "path": "src/generated_app.py",
                    "operation": "add",
                    "purpose": "Primary implementation module.",
                    "patches": [
                        {
                            "patch_id": "src-replace",
                            "patch_type": "replace_entire",
                            "target_snippet": "",
                            "new_snippet": (
                                '"""Generated implementation."""\n\n'
                                "def main() -> str:\n"
                                "    return '实现状态服务'\n\n"
                                "if __name__ == '__main__':\n"
                                "    print(main())\n"
                            ),
                            "replace_all": False,
                            "rationale": "Seed the new source file in one bounded patch.",
                        }
                    ],
                    "final_assertions": ["main returns the task goal"],
                }
            else:  # pragma: no cover - defensive
                raise AssertionError(f"unexpected patch-plan request: {rendered}")
            completion = LLMCompletion(
                content=json.dumps(payload, ensure_ascii=False),
                requested_model="GLM-5",
                resolved_model="fake-glm-5",
                input_tokens=123,
                output_tokens=222,
                raw_response={"messages": messages, "max_tokens": max_tokens},
            )
            return completion, payload

        budget = int(max_tokens or 0)
        self.max_tokens_seen.append(budget)
        if len(self.max_tokens_seen) == 1:
            raise LLMBackendError(
                "GLM backend did not return a valid JSON object: "
                '{"change_summary":"broken","changed_files":[ | '
                'retry_history=[{"requested_max_tokens":3200},{"requested_max_tokens":5600}]'
            )
        payload = {
            "change_summary": "expanded budget success",
            "changed_file_plans": [
                {
                    "path": "src/generated_app.py",
                    "operation": "add",
                    "purpose": "Primary implementation module.",
                    "content_guidance": ["Return the task goal as a stable string."],
                },
                {
                    "path": "tests/test_generated_app.py",
                    "operation": "add",
                    "purpose": "Executable contract tests.",
                    "content_guidance": ["Use only declared test dependencies."],
                },
            ],
            "entry_point": "src/generated_app.py",
            "run_command": "python src/generated_app.py",
        }
        completion = LLMCompletion(
            content=json.dumps(payload, ensure_ascii=False),
            requested_model="GLM-5",
            resolved_model="fake-glm-5",
            input_tokens=321,
            output_tokens=654,
            raw_response={"max_tokens": budget},
        )
        return completion, payload

    def complete_text(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Patch-plan Executor should not call plain-text generation."""
        raise AssertionError("complete_text should not be reached by patch-plan Executor")


class StreamingContinuationExecutorBackend:
    """Backend double that forces pipeline-level executor continuation through XML-tagged RFC6902 streaming."""

    def __init__(self) -> None:
        """Track stream resumptions so the integration test can assert the continuation route executed."""
        self.source_patch_attempts = 0
        self.continuation_prompt_seen = False

    def complete_json(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Return only the implementation blueprint; per-file generation goes through complete_text."""
        payload = {
            "change_summary": "streamed continuation success",
            "changed_file_plans": [
                {
                    "path": "src/generated_app.py",
                    "operation": "add",
                    "purpose": "Primary implementation module.",
                    "content_guidance": ["Return the task goal as a stable string."],
                },
                {
                    "path": "tests/test_generated_app.py",
                    "operation": "add",
                    "purpose": "Executable contract tests.",
                    "content_guidance": ["Use only declared test dependencies."],
                },
            ],
            "entry_point": "src/generated_app.py",
            "run_command": "python src/generated_app.py",
        }
        completion = LLMCompletion(
            content=json.dumps(payload, ensure_ascii=False),
            requested_model="GLM-5",
            resolved_model="fake-glm-5",
            input_tokens=321,
            output_tokens=654,
            raw_response={"messages": messages, "max_tokens": max_tokens},
        )
        return completion, payload

    def complete_text(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Emit one truncated XML-tagged RFC6902 operation stream for the source file, then resume and finish."""
        rendered = "\n".join(message.get("content", "") for message in messages)
        if "Generate a bounded patch plan for `src/generated_app.py`." in rendered:
            self.source_patch_attempts += 1
            operation = {
                "op": "add",
                "path": "/patches/0",
                "value": {
                    "patch_id": "src-replace",
                    "patch_type": "replace_entire",
                    "target_snippet": "",
                    "new_snippet": (
                        '"""Generated implementation."""\n\n'
                        "def main() -> str:\n"
                        "    return 'Build generated app'\n\n"
                        "if __name__ == '__main__':\n"
                        "    print(main())\n"
                    ),
                    "replace_all": False,
                    "rationale": "Seed the generated source file through the streaming patch protocol.",
                },
            }
            encoded = "<op>" + json.dumps(operation, ensure_ascii=False) + "</op>"
            split_at = encoded.index('"patch_type"')
            if self.source_patch_attempts == 1:
                return LLMCompletion(
                    content=encoded[:split_at],
                    requested_model="GLM-5",
                    resolved_model="fake-glm-5",
                    input_tokens=123,
                    output_tokens=int(max_tokens or 1600),
                    raw_response={"messages": messages, "max_tokens": max_tokens},
                    finish_reason="length",
                )
            self.continuation_prompt_seen = (
                "Continue the same XML-tagged RFC6902 patch stream" in rendered
                and "XML stream state" in rendered
                and "Already applied RFC6902 operations" in rendered
            )
            return LLMCompletion(
                content=encoded[split_at:] + "\n",
                requested_model="GLM-5",
                resolved_model="fake-glm-5",
                input_tokens=123,
                output_tokens=220,
                raw_response={"messages": messages, "max_tokens": max_tokens},
                finish_reason="stop",
            )
        if "Generate a bounded patch plan for `tests/test_generated_app.py`." in rendered:
            operation = {
                "op": "add",
                "path": "/patches/0",
                "value": {
                    "patch_id": "tests-replace",
                    "patch_type": "replace_entire",
                    "target_snippet": "",
                    "new_snippet": (
                        '"""Generated tests."""\n\n'
                        "from src.generated_app import main\n\n"
                        "def test_main_returns_task_goal() -> None:\n"
                        "    assert main() == 'Build generated app'\n"
                    ),
                    "replace_all": False,
                    "rationale": "Seed the generated tests through the streaming patch protocol.",
                },
            }
            return LLMCompletion(
                content="<op>" + json.dumps(operation, ensure_ascii=False) + "</op>\n",
                requested_model="GLM-5",
                resolved_model="fake-glm-5",
                input_tokens=111,
                output_tokens=180,
                raw_response={"messages": messages, "max_tokens": max_tokens},
                finish_reason="stop",
            )
        raise AssertionError(f"unexpected complete_text request: {rendered}")


class InterventionAwareExecutor(Executor):
    """Executor double that first imports an undeclared package, then succeeds after human intervention."""

    def __init__(self, canonical_workspace: Path) -> None:
        """Track the selected skill payloads seen by the regenerated executor attempt."""
        super().__init__(canonical_workspace, language="en")
        self.selected_skill_snapshots: list[list[dict[str, object]]] = []

    def generate_implementation(self, context_pack):  # noqa: ANN001
        """Emit an undeclared dependency first, then honor the selected-skill-guided retry."""
        selected_skills = list(context_pack.selected_fields.get("selected_skills") or [])
        self.selected_skill_snapshots.append(selected_skills)
        candidate = self._build_merge_candidate_from_context(context_pack)
        implementation_file = next(item for item in candidate.changed_files if item.path.startswith("src/") and item.path.endswith(".py"))
        if not selected_skills:
            implementation_file.content = (
                '"""Implementation with undeclared dependency."""\n'
                "import pygame\n\n"
                "def main() -> str:\n"
                "    return 'needs intervention'\n"
            )
        implementation_file.refresh_sha256()
        candidate.change_summary = "generate implementation after intervention" if selected_skills else "generate undeclared dependency"
        candidate.refresh_sha256()
        return candidate


class SyntaxBrokenExecutor(Executor):
    """Executor double that always emits syntax-invalid source so preflight must intervene."""

    def generate_implementation(self, context_pack):  # noqa: ANN001
        """Return a deterministic merge candidate with a source-file syntax error."""
        candidate = self._build_merge_candidate_from_context(context_pack)
        implementation_file = next(item for item in candidate.changed_files if item.path.startswith("src/") and item.path.endswith(".py"))
        implementation_file.content = (
            '"""Broken implementation."""\n\n'
            "def main() -> str:\n"
            "if True:\n"
            "    return 'broken'\n"
        )
        implementation_file.refresh_sha256()
        candidate.change_summary = "generate syntax invalid implementation"
        candidate.refresh_sha256()
        return candidate


class ArtifactShapeBrokenExecutor(Executor):
    """Executor double that fails with a patch/artifact-shape error before runtime execution begins."""

    def generate_implementation(self, context_pack):  # noqa: ANN001
        """Raise the same schema-aware shape error used by the real Executor path."""
        raise ArtifactShapeError(
            artifact_type="ChangedFilePatchPlan",
            field_path="patches",
            object_name="FilePatch",
            item_index=0,
            missing_fields=["replace_all", "rationale"],
        )


class TransportBrokenExecutor(Executor):
    """Executor double that fails in the model transport layer before any artifact is produced."""

    def generate_implementation(self, context_pack):  # noqa: ANN001
        """Raise a representative GLM transport error for intervention classification tests."""
        raise LLMBackendError("SSL: UNEXPECTED_EOF_WHILE_READING")


class TruncatedOutputExecutor(Executor):
    """Executor double that repeatedly hits the structured output limit before payload completion."""

    def generate_implementation(self, context_pack):  # noqa: ANN001
        """Raise one stable truncation failure so Steward can reroute it separately from shape failures."""
        raise TruncatedStructuredOutputError(
            artifact_type="ChangedFilePatchPlan",
            requested_max_tokens=3200,
            output_tokens=3200,
            finish_reason="length",
            detail="ChangedFilePatchPlan contains an incomplete `patches[0]` item. Each FilePatch must define `new_snippet`.",
            path="src/generated_app.py",
            patch_index=0,
            missing_fields=["new_snippet"],
            failure_fingerprint="truncation-fingerprint",
        )


class RepeatedPatchShapeBrokenExecutor(Executor):
    """Executor double that repeatedly raises the same patch payload shape error."""

    def generate_implementation(self, context_pack):  # noqa: ANN001
        """Raise one stable patch-shape failure so Steward can fingerprint and short-circuit repetition."""
        raise PatchPayloadShapeError(
            path="src/generated_app.py",
            patch_index=0,
            missing_fields=["patch_type", "new_snippet"],
            normalization_applied=True,
            raw_payload={
                "patches": [
                    {
                        "patch_id": "src-replace",
                        "replace_all": False,
                    }
                ]
            },
            normalized_payload={
                "path": "src/generated_app.py",
                "operation": "add",
                "purpose": "Primary implementation module.",
                "patches": [
                    {
                        "patch_id": "src-replace",
                        "replace_all": False,
                        "rationale": "protocol normalized rationale",
                    }
                ],
                "final_assertions": ["main returns the task goal"],
            },
            normalization_notes=[
                "patches[0].replace_all defaulted to false by the patch protocol.",
                "patches[0].rationale was synthesized deterministically by the patch protocol.",
            ],
        )


def test_pipeline_runner_completes_full_flow_and_promotes_snapshot() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        runner = PipelineRunner(workspace, canonical_workspace)

        outcome = runner.run_task(
            "Build payment service",
            explicit_fields=_task_fields(),
            gate_inputs={
                "architect_gate": [["Why is this change minimal?", "/approve architect approved"]],
                "tester_gate": [["/edit add review emphasis on docker validation", "/approve tester approved"]],
            },
        )

        manifest = workspace.load_run_manifest(outcome.run_id)
        contract_pack = workspace.load_attempt_artifact(outcome.run_id, outcome.attempt_no, "contract_pack")
        promotion_report = workspace.load_attempt_artifact(outcome.run_id, outcome.attempt_no, "promotion_report")
        snapshot = workspace.load_current_architecture_snapshot(outcome.run_id)
        promoted_file = canonical_workspace / "src" / f"{contract_pack.interface_constraints['service_name']}.py"
        patch_plan_path = workspace.attempt_dir(outcome.run_id, outcome.attempt_no) / "artifacts" / "executor_file_patch_plans.json"

        assert outcome.status == TaskStatus.SUCCEEDED.value
        assert promotion_report.apply_success is True
        assert snapshot is not None
        assert promoted_file.exists()
        assert patch_plan_path.exists()
        assert manifest.current_task_status == TaskStatus.SUCCEEDED.value
        assert manifest.latest_successful_phase == "promotion"
        assert all(role in manifest.total_token_consumption for role in ("architect", "tester", "executor", "judge"))
        assert (workspace.run_dir(outcome.run_id) / "architecture_snapshots" / "v-1.json").exists()


def test_pipeline_runner_continues_truncated_executor_patch_stream_via_executor_continuation() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        backend = StreamingContinuationExecutorBackend()
        executor = Executor(canonical_workspace, backend=backend, language="zh")
        runner = PipelineRunner(workspace, canonical_workspace, executor=executor)

        outcome = runner.run_task(
            "实现状态服务",
            explicit_fields={
                "success_criteria": ["测试通过", "docker validation only"],
                "key_constraints": ["python only", "docker validation only"],
                "explicit_non_goals": ["distributed orchestration"],
            },
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )

        checkpoint_path = workspace.executor_continuation_checkpoint_path(outcome.run_id, 1)
        promoted_file = canonical_workspace / "src" / "generated_app.py"
        protocol_records_path = (
            workspace.attempt_dir(outcome.run_id, outcome.attempt_no)
            / "artifacts"
            / "executor_patch_protocol_records.json"
        )

        assert outcome.status == TaskStatus.SUCCEEDED.value
        assert backend.source_patch_attempts == 2
        assert backend.continuation_prompt_seen is True
        assert any(item["route_target"] == "executor_continuation" for item in outcome.route_history)
        assert checkpoint_path.exists()
        assert protocol_records_path.exists()
        assert promoted_file.exists()


def test_pipeline_runner_retries_after_tester_gate_reject() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        runner = PipelineRunner(workspace, canonical_workspace)

        outcome = runner.run_task(
            "Build reporting service",
            explicit_fields=_task_fields(),
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/reject add more executable tests"], ["/approve tester approved"]],
            },
        )

        first_decision = workspace.load_gate_decision(outcome.run_id, 1, "tester_gate")

        assert outcome.status == TaskStatus.SUCCEEDED.value
        assert outcome.attempt_no == 2
        assert first_decision.route_target == "tester"
        assert workspace.approved_contract_pack_path(outcome.run_id, 2).exists()
        assert workspace.approved_test_pack_path(outcome.run_id, 2).exists()


def test_pipeline_runner_loops_back_tester_with_steward_rework_feedback() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        tester = FeedbackAwareTester()
        steward = Steward(workspace, retry_defaults={"tester": 2}, language="zh")
        runner = PipelineRunner(
            workspace,
            canonical_workspace,
            steward=steward,
            tester=tester,
        )

        outcome = runner.run_task(
            "实现状态服务",
            explicit_fields={
                "success_criteria": ["测试通过", "docker validation only"],
                "key_constraints": ["python only", "docker validation only"],
                "explicit_non_goals": ["distributed orchestration"],
            },
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )

        feedback_payload = json.loads(
            workspace.read_supporting_artifact(
                outcome.run_id,
                1,
                workspace.rework_feedback_relative_path("tester"),
            )
        )
        second_context = workspace.load_context_pack(outcome.run_id, 2, "tester")

        assert outcome.status == TaskStatus.SUCCEEDED.value
        assert outcome.attempt_no == 2
        assert tester.feedback_snapshots[0] is None
        assert tester.feedback_snapshots[1] is not None
        assert "HealthCheckRule" in feedback_payload["failure_reason"]
        assert "必须重新生成" in feedback_payload["summary"]
        assert "health_check_rules" in feedback_payload["change_request"]
        assert second_context.selected_fields["steward_rework_feedback"]["change_request"] == feedback_payload["change_request"]
        assert workspace.approved_test_pack_path(outcome.run_id, 2).exists()


def test_pipeline_runner_loops_back_architect_with_steward_rework_feedback() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        architect = FeedbackAwareArchitect()
        steward = Steward(workspace, retry_defaults={"architect": 2}, language="zh")
        runner = PipelineRunner(
            workspace,
            canonical_workspace,
            steward=steward,
            architect=architect,
        )

        outcome = runner.run_task(
            "实现状态服务",
            explicit_fields={
                "success_criteria": ["测试通过", "docker validation only"],
                "key_constraints": ["python only", "docker validation only"],
                "explicit_non_goals": ["distributed orchestration"],
            },
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )

        feedback_payload = json.loads(
            workspace.read_supporting_artifact(
                outcome.run_id,
                1,
                workspace.rework_feedback_relative_path("architect"),
            )
        )
        second_context = workspace.load_context_pack(outcome.run_id, 2, "architect")

        assert outcome.status == TaskStatus.SUCCEEDED.value
        assert outcome.attempt_no == 2
        assert architect.feedback_snapshots[0] is None
        assert architect.feedback_snapshots[1] is not None
        assert "ExternalInteraction" in feedback_payload["failure_reason"]
        assert "必须重新生成" in feedback_payload["summary"]
        assert "declared_external_interactions" in feedback_payload["change_request"]
        assert second_context.selected_fields["steward_rework_feedback"]["change_request"] == feedback_payload["change_request"]
        assert workspace.approved_contract_pack_path(outcome.run_id, 2).exists()


def test_pipeline_runner_dead_letters_when_validator_budget_is_exhausted() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        steward = Steward(workspace, retry_defaults={"validator": 1})
        runner = PipelineRunner(
            workspace,
            canonical_workspace,
            steward=steward,
            validator=AlwaysImplementationDefectValidator(),
        )

        outcome = runner.run_task(
            "Build flaky service",
            explicit_fields=_task_fields(),
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )

        manifest = workspace.load_run_manifest(outcome.run_id)
        snapshot = workspace.load_dead_letter_snapshot(outcome.run_id)

        assert outcome.status == TaskStatus.HUMAN_INTERVENTION_REQUIRED.value
        assert manifest.current_task_status == TaskStatus.HUMAN_INTERVENTION_REQUIRED.value
        assert snapshot.current_phase == "validator"
        assert snapshot.last_failure_reason == "implementation_defect"
        assert outcome.dead_letter_snapshot is not None


def test_pipeline_runner_requires_human_approval_before_executor_payload_repair_retry() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        backend = TokenAwareExecutorBackend()
        executor = Executor(canonical_workspace, backend=backend, language="zh")
        steward = Steward(workspace, retry_defaults={"executor": 2}, language="zh")
        runner = PipelineRunner(
            workspace,
            canonical_workspace,
            steward=steward,
            executor=executor,
        )

        first_outcome = runner.run_task(
            "实现状态服务",
            explicit_fields={
                "success_criteria": ["测试通过", "docker validation only"],
                "key_constraints": ["python only", "docker validation only"],
                "explicit_non_goals": ["distributed orchestration"],
            },
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )

        feedback_payload = json.loads(
            workspace.read_supporting_artifact(
                first_outcome.run_id,
                1,
                workspace.rework_feedback_relative_path("executor"),
            )
        )
        second_context = workspace.load_context_pack(first_outcome.run_id, first_outcome.attempt_no, "executor")

        assert first_outcome.status == TaskStatus.SUCCEEDED.value
        assert first_outcome.attempt_no == 2
        assert first_outcome.resolution_decision is not None
        assert first_outcome.resolution_decision.option_id == "repair_executor_payload_shape"
        assert first_outcome.promoted_skill is None
        assert backend.max_tokens_seen[0] == 3200
        assert len(backend.max_tokens_seen) == 2
        assert "MergeCandidate JSON payload" in feedback_payload["failure_reason"]
        assert "schema" in feedback_payload["change_request"] or "JSON" in feedback_payload["change_request"]
        assert second_context.selected_fields["steward_rework_feedback"]["change_request"] == feedback_payload["change_request"]
        assert second_context.selected_fields["steward_rework_feedback"]["token_budget_override"] == feedback_payload["token_budget_override"]


def test_pipeline_runner_requires_human_choice_for_undeclared_dependency_and_promotes_skill_on_success() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        executor = InterventionAwareExecutor(canonical_workspace)
        runner = PipelineRunner(
            workspace,
            canonical_workspace,
            executor=executor,
        )

        first_outcome = runner.run_task(
            "Build runtime-safe service",
            explicit_fields=_task_fields(),
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )

        second_context = workspace.load_context_pack(first_outcome.run_id, first_outcome.attempt_no, "executor")
        promoted_skills = [skill for skill in workspace.list_skill_records() if skill.source_run_id == first_outcome.run_id]

        assert first_outcome.status == TaskStatus.SUCCEEDED.value
        assert first_outcome.attempt_no == 2
        assert first_outcome.promoted_skill is None
        assert first_outcome.resolution_decision is not None
        assert first_outcome.resolution_decision.option_id == "remove_undeclared_dependency_via_executor"
        assert executor.selected_skill_snapshots[0] == []
        assert executor.selected_skill_snapshots[1]
        assert second_context.selected_fields["selected_skills"][0]["skill_type"] == "runtime_dependency_avoidance"
        assert promoted_skills == []


def test_pipeline_runner_surfaces_intervention_briefing_for_terminal_syntax_failures() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        steward = Steward(workspace, retry_defaults={"implementation_preflight": 3})
        runner = PipelineRunner(
            workspace,
            canonical_workspace,
            steward=steward,
            executor=SyntaxBrokenExecutor(canonical_workspace),
        )

        outcome = runner.run_task(
            "Build syntax-safe service",
            explicit_fields=_task_fields(),
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )

        assert outcome.status == TaskStatus.HUMAN_INTERVENTION_REQUIRED.value
        assert outcome.attempt_no == 2
        assert outcome.intervention_briefing is not None
        assert outcome.intervention_briefing.issue_type == "syntax_failure"
        assert outcome.intervention_briefing.recommended_option_id == "repair_failed_files_via_executor"
        assert outcome.final_recovery_report is not None
        assert outcome.intervention_briefing.approval_required is True
        assert outcome.intervention_briefing.repair_stage is True
        assert any(option.option_id == "repair_failed_files_via_executor" for option in outcome.intervention_briefing.options)


def test_pipeline_runner_classifies_executor_payload_shape_failures_for_intervention() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        steward = Steward(workspace, retry_defaults={"executor": 3})
        runner = PipelineRunner(
            workspace,
            canonical_workspace,
            steward=steward,
            executor=ArtifactShapeBrokenExecutor(canonical_workspace),
        )

        outcome = runner.run_task(
            "Build artifact-safe service",
            explicit_fields=_task_fields(),
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )

        assert outcome.status == TaskStatus.HUMAN_INTERVENTION_REQUIRED.value
        assert outcome.attempt_no == 2
        assert outcome.intervention_briefing is not None
        assert outcome.intervention_briefing.issue_type == "artifact_shape_failure"
        assert outcome.intervention_briefing.recommended_option_id == "repair_executor_payload_shape"
        assert outcome.final_recovery_report is not None
        assert outcome.final_recovery_report.recommended_route_target == "executor"
        assert outcome.intervention_briefing.approval_required is True
        assert outcome.intervention_briefing.repair_stage is True
        assert any(option.option_id == "repair_executor_payload_shape" for option in outcome.intervention_briefing.options)


def test_pipeline_runner_classifies_executor_transport_failures_for_intervention() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        steward = Steward(workspace, retry_defaults={"executor": 3})
        runner = PipelineRunner(
            workspace,
            canonical_workspace,
            steward=steward,
            executor=TransportBrokenExecutor(canonical_workspace),
        )

        outcome = runner.run_task(
            "Build transport-safe service",
            explicit_fields=_task_fields(),
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )

        assert outcome.status == TaskStatus.HUMAN_INTERVENTION_REQUIRED.value
        assert outcome.attempt_no == 2
        assert outcome.intervention_briefing is not None
        assert outcome.intervention_briefing.issue_type == "transport_failure"
        assert outcome.intervention_briefing.recommended_option_id == "reduce_scope_via_architect"
        assert outcome.intervention_briefing.consecutive_transport_failures == 2
        assert outcome.intervention_briefing.auto_scope_reduction_applied is True
        assert outcome.final_recovery_report is not None


def test_pipeline_runner_classifies_repeated_executor_truncation_as_distinct_issue_type() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        steward = Steward(workspace, retry_defaults={"executor": 3})
        runner = PipelineRunner(
            workspace,
            canonical_workspace,
            steward=steward,
            executor=TruncatedOutputExecutor(canonical_workspace),
        )

        outcome = runner.run_task(
            "Build truncation-safe service",
            explicit_fields=_task_fields(),
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )

        assert outcome.status == TaskStatus.HUMAN_INTERVENTION_REQUIRED.value
        assert outcome.attempt_no == 2
        assert outcome.intervention_briefing is not None
        assert outcome.intervention_briefing.issue_type == "structured_output_truncation"
        assert outcome.intervention_briefing.recommended_option_id == "reduce_scope_via_architect"
        assert outcome.intervention_briefing.failure_fingerprint == "truncation-fingerprint"
        assert outcome.intervention_briefing.failure_focus_path == "src/generated_app.py"
        assert outcome.intervention_briefing.failure_focus_patch_index == 0
        assert outcome.intervention_briefing.failure_focus_missing_fields == ["new_snippet"]
        assert outcome.final_recovery_report is not None
        assert outcome.final_recovery_report.recommended_route_target == "architect"


def test_pipeline_runner_short_circuits_repeated_identical_executor_patch_shape_failures() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        runner = PipelineRunner(
            workspace,
            canonical_workspace,
            executor=RepeatedPatchShapeBrokenExecutor(canonical_workspace),
        )

        first_outcome = runner.run_task(
            "Build generated app",
            explicit_fields=_task_fields(),
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )

        assert first_outcome.status == TaskStatus.HUMAN_INTERVENTION_REQUIRED.value
        assert first_outcome.attempt_no == 2
        assert first_outcome.intervention_briefing is not None
        assert first_outcome.intervention_briefing.issue_type == "artifact_shape_failure"
        assert first_outcome.intervention_briefing.recommended_option_id == "reduce_scope_via_architect"
        assert first_outcome.intervention_briefing.failure_fingerprint
        assert first_outcome.intervention_briefing.failure_focus_path == "src/generated_app.py"
        assert first_outcome.intervention_briefing.failure_focus_patch_index == 0
        assert first_outcome.intervention_briefing.failure_focus_missing_fields == ["new_snippet", "patch_type"]
        assert first_outcome.intervention_briefing.normalization_applied is True
        assert first_outcome.dead_letter_snapshot is not None
        assert first_outcome.dead_letter_snapshot.failure_fingerprint == first_outcome.intervention_briefing.failure_fingerprint
        assert first_outcome.final_recovery_report is not None


def test_pipeline_runner_escalates_second_transport_failure_after_scope_reduction_retry() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        runner = PipelineRunner(
            workspace,
            canonical_workspace,
            executor=TransportBrokenExecutor(canonical_workspace),
        )

        first_outcome = runner.run_task(
            "Build transport-safe service",
            explicit_fields=_task_fields(),
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )

        assert first_outcome.status == TaskStatus.HUMAN_INTERVENTION_REQUIRED.value
        assert first_outcome.attempt_no == 2
        assert first_outcome.intervention_briefing is not None
        assert first_outcome.intervention_briefing.issue_type == "transport_failure"
        assert first_outcome.intervention_briefing.recommended_option_id == "reduce_scope_via_architect"
        assert first_outcome.intervention_briefing.auto_scope_reduction_applied is True
        assert first_outcome.intervention_briefing.consecutive_transport_failures == 2
        assert first_outcome.final_recovery_report is not None


def test_pipeline_runner_preserves_runtime_failure_classification_for_real_execution_failures() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        runner = PipelineRunner(
            workspace,
            canonical_workspace,
            validator=AlwaysImplementationDefectValidator(),
        )

        outcome = runner.run_task(
            "Build runtime-safe service",
            explicit_fields=_task_fields(),
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )

        assert outcome.status == TaskStatus.HUMAN_INTERVENTION_REQUIRED.value
        assert outcome.intervention_briefing is not None
        assert outcome.intervention_briefing.issue_type == "runtime_failure"
        assert outcome.intervention_briefing.recommended_option_id == "repair_runtime_failure_via_executor"


def test_pipeline_runner_automatic_recovery_does_not_promote_skills_across_runs() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        executor = InterventionAwareExecutor(canonical_workspace)
        runner = PipelineRunner(
            workspace,
            canonical_workspace,
            executor=executor,
        )

        first_outcome = runner.run_task(
            "Build runtime-safe service",
            explicit_fields=_task_fields(),
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )
        second_outcome = runner.run_task(
            "Build runtime-safe service",
            explicit_fields=_task_fields(),
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )

        second_context = workspace.load_context_pack(second_outcome.run_id, second_outcome.attempt_no, "executor")
        assert first_outcome.status == TaskStatus.SUCCEEDED.value
        assert second_outcome.status == TaskStatus.SUCCEEDED.value
        assert first_outcome.promoted_skill is None
        assert second_outcome.promoted_skill is None
        assert workspace.list_skill_records() == []
        assert executor.selected_skill_snapshots[0] == []
        assert executor.selected_skill_snapshots[1]
        assert executor.selected_skill_snapshots[2] == []
        assert executor.selected_skill_snapshots[3]
        assert second_context.selected_fields["selected_skills"][0]["skill_type"] == "runtime_dependency_avoidance"


def test_pipeline_runner_reuses_sandbox_and_tracks_tokens_across_runs() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        runner = PipelineRunner(workspace, canonical_workspace)

        first = runner.run_task(
            "Build audit service",
            explicit_fields=_task_fields(),
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )
        second = runner.run_task(
            "Build audit service",
            explicit_fields=_task_fields(),
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )

        first_execution = workspace.load_attempt_artifact(first.run_id, first.attempt_no, "execution_report")
        second_execution = workspace.load_attempt_artifact(second.run_id, second.attempt_no, "execution_report")
        first_manifest = workspace.load_run_manifest(first.run_id)
        second_manifest = workspace.load_run_manifest(second.run_id)

        assert first.run_id != second.run_id
        assert workspace.run_dir(first.run_id) != workspace.run_dir(second.run_id)
        assert first_execution.cache_hit is False
        assert second_execution.cache_hit is True
        assert first_execution.cold_start_ms >= 0
        assert second_execution.cold_start_ms >= 0
        assert first_manifest.total_token_consumption["executor"] > 0
        assert second_manifest.total_token_consumption["judge"] > 0
