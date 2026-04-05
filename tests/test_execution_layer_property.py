"""Property-oriented tests for stage 5 execution-layer components."""

from __future__ import annotations

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from close_claw.execution_layer import (
    ArtifactShapeError,
    Architect,
    ContractPreflight,
    Executor,
    ExecutorContinuationRequired,
    GeneratedFileValidationError,
    ImplementationPreflight,
    Tester,
)
from close_claw.llm_backend import LLMCompletion, TruncatedStructuredOutputError
from close_claw.models import ContextPack, CurrentArchitectureSnapshot, ModuleBoundary, InterfaceDefinition, ExternalInteraction, utc_now
from close_claw.patch_layer import PatchPayloadShapeError
from tests.factories import make_contract_pack, make_intent_version, make_review_metadata, make_test_pack


def _render_messages(messages) -> str:  # noqa: ANN001
    """Collapse chat messages into one string so backend doubles can inspect request intent."""
    return "\n".join(item.get("content", "") for item in messages)


def _requested_patch_path(messages) -> str | None:  # noqa: ANN001
    """Extract the exact file path targeted by one patch-plan request."""
    rendered = _render_messages(messages)
    match = re.search(r"Generate a bounded patch plan for `([^`]+)`\.", rendered)
    if match is None:
        return None
    return str(match.group(1))


def _json_completion(payload: dict[str, object], *, messages, max_tokens=None) -> tuple[LLMCompletion, dict[str, object]]:  # noqa: ANN001
    """Return a deterministic structured completion for blueprint or patch-plan backends."""
    return (
        LLMCompletion(
            content=json.dumps(payload, ensure_ascii=False),
            requested_model="GLM-5",
            resolved_model="fake-glm-5",
            input_tokens=100,
            output_tokens=120,
            raw_response={"messages": messages, "max_tokens": max_tokens},
        ),
        payload,
    )


def _architect_context(task_goal: str, *, with_conflict: bool = False) -> ContextPack:
    intent = make_intent_version("architect")
    intent.task_goal = task_goal
    intent.refresh_sha256()
    snapshot = {}
    if with_conflict:
        arch_snapshot = CurrentArchitectureSnapshot(
            snapshot_version="v-1",
            generated_by="promotion_success",
            module_boundaries=[
                ModuleBoundary(
                    module_name="legacy_module",
                    responsibilities=["legacy behavior"],
                    dependencies=[],
                )
            ],
            interface_definitions=[
                InterfaceDefinition(
                    interface_name="legacy",
                    methods=[{"name": "run"}],
                    contracts=["legacy contract"],
                )
            ],
            data_models={"legacy": ["id"]},
            dependency_graph={"legacy_module": []},
            directory_structure={"src": ["legacy_module"]},
            external_interactions=[
                ExternalInteraction(
                    interaction_type="api_call",
                    target="https://legacy.example",
                    purpose="legacy",
                    mock_available=True,
                )
            ],
            generated_at=utc_now(),
        )
        snapshot = {
            "module_boundaries": [boundary.module_name for boundary in arch_snapshot.module_boundaries],
            "interface_definitions": [definition.interface_name for definition in arch_snapshot.interface_definitions],
        }

    return ContextPack(
        target_agent_role="architect",
        token_budget=1024,
        actual_token_count=256,
        compression_ratio=0.25,
        artifact_refs=["intent.md"],
        selected_fields={
            "intent_version": intent.to_dict(),
            "current_architecture_snapshot": snapshot,
        },
        summary_blocks=[],
        excerpt_blocks=[],
        omitted_sections=[],
        traceback_refs={"intent_version": "intent.md"},
        generated_at=utc_now(),
    )


def _tester_context() -> ContextPack:
    intent = make_intent_version("tester")
    contract = make_contract_pack("tester")
    return ContextPack(
        target_agent_role="tester",
        token_budget=1024,
        actual_token_count=256,
        compression_ratio=0.25,
        artifact_refs=["intent.md", "contract_pack.json"],
        selected_fields={
            "intent_version_summary": {
                "intent_version_id": intent.intent_version_id,
                "task_goal": intent.task_goal,
                "success_criteria": intent.success_criteria,
                "explicit_non_goals": intent.explicit_non_goals,
            },
            "contract_pack": contract.to_dict(),
        },
        summary_blocks=[],
        excerpt_blocks=[],
        omitted_sections=[],
        traceback_refs={"intent_version_summary": "intent.md", "contract_pack": "contract_pack.json"},
        generated_at=utc_now(),
    )


def _executor_context() -> ContextPack:
    intent = make_intent_version("executor")
    contract = make_contract_pack("executor")
    contract.interface_constraints["service_name"] = "build_executor"
    contract.refresh_sha256()
    test_pack = make_test_pack("executor")
    return ContextPack(
        target_agent_role="executor",
        token_budget=1024,
        actual_token_count=256,
        compression_ratio=0.25,
        artifact_refs=["intent.md", "contract_pack.json", "test_pack.json"],
        selected_fields={
            "intent_version_summary": {
                "intent_version_id": intent.intent_version_id,
                "task_goal": intent.task_goal,
            },
            "contract_pack": contract.to_dict(),
            "test_pack": test_pack.to_dict(),
        },
        summary_blocks=[],
        excerpt_blocks=[],
        omitted_sections=[],
        traceback_refs={
            "intent_version_summary": "intent.md",
            "contract_pack": "contract_pack.json",
            "test_pack": "test_pack.json",
        },
        generated_at=utc_now(),
    )


class BlueprintBackend:
    """Backend double that forces Executor to plan first, then generate files one by one."""

    def __init__(self) -> None:
        """Track call ordering so the test can verify blueprint-first generation."""
        self.calls: list[str] = []

    def complete_json(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Return the blueprint first, then one structured patch plan per file."""
        path = _requested_patch_path(messages)
        if path == "src/build_executor.py":
            self.calls.append("patch:src/build_executor.py")
            payload = {
                "path": path,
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
                            "    return 'Build executor'\n\n"
                            "if __name__ == '__main__':\n"
                            "    print(main())\n"
                        ),
                        "replace_all": False,
                        "rationale": "Seed the new source file in one bounded patch.",
                    }
                ],
                "final_assertions": ["Return a stable task string."],
            }
            return _json_completion(payload, messages=messages, max_tokens=max_tokens)
        if path == "tests/test_executor.py":
            self.calls.append("patch:tests/test_executor.py")
            payload = {
                "path": path,
                "operation": "add",
                "purpose": "Executable contract tests.",
                "patches": [
                    {
                        "patch_id": "test-replace",
                        "patch_type": "replace_entire",
                        "target_snippet": "",
                        "new_snippet": (
                            '"""Generated tests."""\n\n'
                            "from src.build_executor import main\n\n"
                            "def test_main_returns_task_goal() -> None:\n"
                            "    assert main() == 'Build executor'\n"
                        ),
                        "replace_all": False,
                        "rationale": "Seed the new test file in one bounded patch.",
                    }
                ],
                "final_assertions": ["Use only declared test dependencies."],
            }
            return _json_completion(payload, messages=messages, max_tokens=max_tokens)

        self.calls.append("blueprint")
        payload = {
            "change_summary": "blueprint driven implementation",
            "changed_file_plans": [
                {
                    "path": "src/build_executor.py",
                    "operation": "add",
                    "purpose": "Primary implementation module.",
                    "content_guidance": ["Return a stable task string."],
                },
                {
                    "path": "tests/test_executor.py",
                    "operation": "add",
                    "purpose": "Executable contract tests.",
                    "content_guidance": ["Use only declared test dependencies."],
                },
            ],
            "entry_point": "src/build_executor.py",
            "run_command": "python src/build_executor.py",
        }
        return _json_completion(payload, messages=messages, max_tokens=max_tokens)

    def complete_text(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Mirror patch-plan payloads through the XML-tagged RFC6902 stream protocol."""
        path = _requested_patch_path(messages)
        if path is None:
            raise AssertionError("complete_text should only be used for per-file patch generation")
        completion, payload = self.complete_json(messages, temperature=temperature, max_tokens=max_tokens)
        operations = [
            "<op>"
            + json.dumps(
                {
                    "op": "add",
                    "path": f"/patches/{index}",
                    "value": patch,
                },
                ensure_ascii=False,
            )
            + "</op>"
            for index, patch in enumerate(payload.get("patches", []))
        ]
        content = ("\n".join(operations) + ("\n" if operations else ""))
        return LLMCompletion(
            content=content,
            requested_model=completion.requested_model,
            resolved_model=completion.resolved_model,
            input_tokens=completion.input_tokens,
            output_tokens=completion.output_tokens,
            raw_response=completion.raw_response,
            finish_reason=completion.finish_reason,
        )


class TruncatingPatchPlanBackend(BlueprintBackend):
    """Backend double that returns a malformed patch payload flagged as token-limit truncation."""

    def complete_json(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Return one incomplete patch-plan payload so Executor must reclassify it as truncation."""
        path = _requested_patch_path(messages)
        if path == "src/build_executor.py":
            payload = {
                "path": path,
                "operation": "add",
                "purpose": "Primary implementation module.",
                "patches": [
                    {
                        "patch_id": "src-replace",
                        "replace_all": False,
                        "rationale": "token limit cut the rest of the patch object",
                    }
                ],
                "final_assertions": ["Return a stable task string."],
            }
            return (
                LLMCompletion(
                    content=json.dumps(payload, ensure_ascii=False),
                    requested_model="GLM-5",
                    resolved_model="fake-glm-5",
                    input_tokens=100,
                    output_tokens=int(max_tokens or 3200),
                    raw_response={"messages": messages, "max_tokens": max_tokens},
                    finish_reason="length",
                ),
                payload,
            )
        return super().complete_json(messages, temperature=temperature, max_tokens=max_tokens)


class ContinuationRepairingPatchPlanBackend(BlueprintBackend):
    """Backend double that requires a continuation prompt before returning a valid patch payload."""

    def __init__(self) -> None:
        """Track whether the second patch attempt received the expected continuation context."""
        super().__init__()
        self.continuation_prompt_seen = False
        self.patch_attempts = 0

    def complete_json(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Emit one truncated patch payload, then require a continuation-aware retry."""
        path = _requested_patch_path(messages)
        if path == "src/build_executor.py":
            self.patch_attempts += 1
            rendered = _render_messages(messages)
            if self.patch_attempts == 1:
                payload = {
                    "path": path,
                    "operation": "add",
                    "purpose": "Primary implementation module.",
                    "patches": [
                        {
                            "patch_id": "src-replace",
                            "replace_all": False,
                            "rationale": "token limit cut the rest of the patch object",
                        }
                    ],
                    "final_assertions": ["Return a stable task string."],
                }
                return (
                    LLMCompletion(
                        content=json.dumps(payload, ensure_ascii=False),
                        requested_model="GLM-5",
                        resolved_model="fake-glm-5",
                        input_tokens=100,
                        output_tokens=int(max_tokens or 1600),
                        raw_response={"messages": messages, "max_tokens": max_tokens},
                        finish_reason="length",
                    ),
                    payload,
                )
            self.continuation_prompt_seen = (
                "Previous partial structured payload for this file" in rendered
                and "ExecutorPromptContext" in rendered
                and "approved_contract" in rendered
            )
            payload = {
                "path": path,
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
                            "    return 'Build executor'\n\n"
                            "if __name__ == '__main__':\n"
                            "    print(main())\n"
                        ),
                        "replace_all": False,
                        "rationale": "Continue the previously truncated patch payload.",
                    }
                ],
                "final_assertions": ["Return a stable task string."],
            }
            return _json_completion(payload, messages=messages, max_tokens=max_tokens)
        return super().complete_json(messages, temperature=temperature, max_tokens=max_tokens)


class StreamingContinuationBackend(BlueprintBackend):
    """Backend double that exercises the XML-tagged RFC6902 stream protocol and FSM continuation path."""

    def __init__(self) -> None:
        """Track per-file stream calls and whether the continuation prompt exposed the namespaced state."""
        super().__init__()
        self.patch_attempts = 0
        self.continuation_prompt_seen = False

    def complete_text(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Emit one truncated XML-tagged RFC6902 operation stream, then finish it on continuation."""
        path = _requested_patch_path(messages)
        rendered = _render_messages(messages)
        if path == "src/build_executor.py":
            self.patch_attempts += 1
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
                        "    return 'Build executor'\n\n"
                        "if __name__ == '__main__':\n"
                        "    print(main())\n"
                    ),
                    "replace_all": False,
                    "rationale": "Seed the new source file in one bounded RFC6902 patch operation.",
                },
            }
            encoded = "<op>" + json.dumps(operation, ensure_ascii=False) + "</op>"
            split_at = encoded.index('"patch_type"')
            if self.patch_attempts == 1:
                return LLMCompletion(
                    content=encoded[:split_at],
                    requested_model="GLM-5",
                    resolved_model="fake-glm-5",
                    input_tokens=100,
                    output_tokens=int(max_tokens or 1600),
                    raw_response={"messages": messages, "max_tokens": max_tokens},
                    finish_reason="length",
                )
            self.continuation_prompt_seen = (
                "Continue the same XML-tagged RFC6902 patch stream" in rendered
                and "Already applied RFC6902 operations" in rendered
                and "XML stream state" in rendered
                and "ExecutorPromptContext" in rendered
                and "approved_contract" in rendered
            )
            return LLMCompletion(
                content=encoded[split_at:] + "\n",
                requested_model="GLM-5",
                resolved_model="fake-glm-5",
                input_tokens=100,
                output_tokens=240,
                raw_response={"messages": messages, "max_tokens": max_tokens},
                finish_reason="stop",
            )
        if path == "tests/test_executor.py":
            operation = {
                "op": "add",
                "path": "/patches/0",
                "value": {
                    "patch_id": "test-replace",
                    "patch_type": "replace_entire",
                    "target_snippet": "",
                    "new_snippet": (
                        '"""Generated tests."""\n\n'
                        "from src.build_executor import main\n\n"
                        "def test_main_returns_task_goal() -> None:\n"
                        "    assert main() == 'Build executor'\n"
                    ),
                    "replace_all": False,
                    "rationale": "Seed the new test file in one bounded RFC6902 patch operation.",
                },
            }
            return LLMCompletion(
                content="<op>" + json.dumps(operation, ensure_ascii=False) + "</op>\n",
                requested_model="GLM-5",
                resolved_model="fake-glm-5",
                input_tokens=90,
                output_tokens=180,
                raw_response={"messages": messages, "max_tokens": max_tokens},
                finish_reason="stop",
            )
        raise AssertionError(f"unexpected complete_text request: {rendered}")


class IncompleteExternalInteractionBackend:
    """Backend double that returns a partial external interaction object."""

    def complete_json(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Return a contract payload that omits required ExternalInteraction fields."""
        payload = {
            "declared_external_interactions": [
                {
                    "target": "https://api.example.com",
                }
            ]
        }
        return (
            LLMCompletion(
                content=json.dumps(payload, ensure_ascii=False),
                requested_model="GLM-5",
                resolved_model="fake-glm-5",
                input_tokens=40,
                output_tokens=60,
                raw_response={"messages": messages},
            ),
            payload,
        )


class IncompleteHealthCheckBackend:
    """Backend double that returns a partial health-check rule object."""

    def complete_json(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Return a test payload that omits required HealthCheckRule fields."""
        payload = {
            "contract_test_pack": {
                "health_check_rules": [
                    {
                        "name": "startup",
                    }
                ]
            }
        }
        return (
            LLMCompletion(
                content=json.dumps(payload, ensure_ascii=False),
                requested_model="GLM-5",
                resolved_model="fake-glm-5",
                input_tokens=40,
                output_tokens=60,
                raw_response={"messages": messages},
            ),
            payload,
        )


class IncompleteBlueprintBackend:
    """Backend double that returns a partial changed-file plan."""

    def complete_json(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Return a blueprint payload that omits required ChangedFilePlan fields."""
        payload = {
            "changed_file_plans": [
                {
                    "path": "src/build_executor.py",
                }
            ]
        }
        return (
            LLMCompletion(
                content=json.dumps(payload, ensure_ascii=False),
                requested_model="GLM-5",
                resolved_model="fake-glm-5",
                input_tokens=40,
                output_tokens=60,
                raw_response={"messages": messages},
            ),
            payload,
        )

    def complete_text(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """This backend should fail before file generation starts."""
        raise AssertionError("complete_text should not be reached when blueprint validation fails")


class RepairingSingleFileBackend:
    """Backend double that repairs one broken file on the second local generation attempt."""

    def __init__(self) -> None:
        """Track how many times each file path was generated."""
        self.file_attempts: dict[str, int] = {}

    def complete_json(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Return the blueprint first, then per-file patch plans that repair locally."""
        path = _requested_patch_path(messages)
        if path == "src/build_executor.py":
            self.file_attempts[path] = self.file_attempts.get(path, 0) + 1
            if self.file_attempts[path] == 1:
                snippet = (
                    '"""Broken implementation."""\n\n'
                    "def main() -> str:\n"
                    "if True:\n"
                    "    return 'Build executor'\n"
                )
            else:
                snippet = (
                    '"""Repaired implementation."""\n\n'
                    "def main() -> str:\n"
                    "    if True:\n"
                    "        return 'Build executor'\n"
                    "    return 'Build executor'\n"
                )
            payload = {
                "path": path,
                "operation": "add",
                "purpose": "Primary implementation module.",
                "patches": [
                    {
                        "patch_id": f"src-replace-{self.file_attempts[path]}",
                        "patch_type": "replace_entire",
                        "target_snippet": "",
                        "new_snippet": snippet,
                        "replace_all": False,
                        "rationale": "Replace the whole file with the latest bounded repair candidate.",
                    }
                ],
                "final_assertions": ["Return a stable task string."],
            }
            return _json_completion(payload, messages=messages, max_tokens=max_tokens)
        if path == "tests/test_executor.py":
            self.file_attempts[path] = self.file_attempts.get(path, 0) + 1
            payload = {
                "path": path,
                "operation": "add",
                "purpose": "Executable contract tests.",
                "patches": [
                    {
                        "patch_id": "tests-replace",
                        "patch_type": "replace_entire",
                        "target_snippet": "",
                        "new_snippet": (
                            '"""Generated tests."""\n\n'
                            "from src.build_executor import main\n\n"
                            "def test_main_returns_task_goal() -> None:\n"
                            "    assert main() == 'Build executor'\n"
                        ),
                        "replace_all": False,
                        "rationale": "Seed the new test file in one bounded patch.",
                    }
                ],
                "final_assertions": ["Use declared pytest dependency only."],
            }
            return _json_completion(payload, messages=messages, max_tokens=max_tokens)

        payload = {
            "change_summary": "repair file locally",
            "changed_file_plans": [
                {
                    "path": "src/build_executor.py",
                    "operation": "add",
                    "purpose": "Primary implementation module.",
                    "content_guidance": ["Return a stable task string."],
                },
                {
                    "path": "tests/test_executor.py",
                    "operation": "add",
                    "purpose": "Executable contract tests.",
                    "content_guidance": ["Use declared pytest dependency only."],
                },
            ],
            "entry_point": "src/build_executor.py",
            "run_command": "python src/build_executor.py",
        }
        return _json_completion(payload, messages=messages, max_tokens=max_tokens)

    def complete_text(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Executor should stay on the structured patch-plan path."""
        raise AssertionError("complete_text should not be reached by patch-plan Executor")


class PermanentlyBrokenSingleFileBackend(RepairingSingleFileBackend):
    """Backend double that never repairs the failing source file."""

    def complete_json(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Return a permanently syntax-invalid source patch while leaving tests valid."""
        path = _requested_patch_path(messages)
        if path == "src/build_executor.py":
            self.file_attempts[path] = self.file_attempts.get(path, 0) + 1
            payload = {
                "path": path,
                "operation": "add",
                "purpose": "Primary implementation module.",
                "patches": [
                    {
                        "patch_id": f"src-replace-{self.file_attempts[path]}",
                        "patch_type": "replace_entire",
                        "target_snippet": "",
                        "new_snippet": (
                            '"""Broken implementation."""\n\n'
                            "def main() -> str:\n"
                            "if True:\n"
                            "    return 'Build executor'\n"
                        ),
                        "replace_all": False,
                        "rationale": "Keep reproducing the same broken source payload.",
                    }
                ],
                "final_assertions": ["Return a stable task string."],
            }
            return _json_completion(payload, messages=messages, max_tokens=max_tokens)
        return super().complete_json(messages, temperature=temperature, max_tokens=max_tokens)


def test_architect_generates_complete_contract_pack() -> None:
    contract_pack = Architect().generate_contract(_architect_context("Build payment orchestration service"))

    assert contract_pack.intent_version_id
    assert contract_pack.interface_constraints
    assert contract_pack.data_constraints
    assert contract_pack.module_boundaries
    assert contract_pack.testing_strategy.test_command
    assert contract_pack.startup_instructions


def test_architect_rejects_incomplete_external_interactions_before_dataclass_rehydration() -> None:
    architect = Architect(backend=IncompleteExternalInteractionBackend())

    try:
        architect.generate_contract(_architect_context("Build payment orchestration service"))
    except ArtifactShapeError as exc:
        assert exc.artifact_type == "ContractPack"
        assert exc.field_path == "declared_external_interactions"
        assert exc.object_name == "ExternalInteraction"
        assert exc.missing_fields == ["interaction_type", "purpose", "mock_available"]
    else:  # pragma: no cover - defensive
        raise AssertionError("expected ArtifactShapeError")


def test_architect_prioritizes_intent_over_conflicting_snapshot() -> None:
    contract_pack = Architect().generate_contract(
        _architect_context("Build payments reconciliation engine", with_conflict=True)
    )

    assert contract_pack.interface_constraints["service_name"] == "build_payments_reconciliation_engine"
    assert contract_pack.review_metadata.conflict_with_existing_arch is not None
    assert "IntentVersion takes precedence" in contract_pack.review_metadata.change_necessity_explanation


def test_architect_localizes_human_review_content_in_chinese_mode() -> None:
    contract_pack = Architect(language="zh").generate_contract(
        _architect_context("Build payments reconciliation engine", with_conflict=True)
    )
    inquiries = Architect(language="zh").provide_recommended_inquiries(contract_pack)
    answer = Architect(language="zh").answer_inquiry("为什么这样划分边界？", contract_pack)

    assert "优先采用意图驱动的边界" in contract_pack.review_metadata.key_design_decisions[0]
    assert "IntentVersion 的优先级高于现有架构快照" in contract_pack.review_metadata.change_necessity_explanation
    assert any("是否" in item for item in inquiries)
    assert "Architect 视角" in answer


def test_contract_preflight_returns_failures_for_invalid_contract() -> None:
    contract = make_contract_pack("preflight")
    contract.dependency_requirements = ["bad dependency !"]
    contract.interface_constraints = {}
    contract.refresh_sha256()

    result = ContractPreflight().validate_contract(contract)

    assert result.passed is False
    assert result.failures


def test_contract_preflight_localizes_findings_in_chinese_mode() -> None:
    contract = make_contract_pack("preflight")
    contract.dependency_requirements = ["bad dependency !"]
    contract.interface_constraints = {}
    contract.declared_external_interactions = []
    contract.refresh_sha256()

    result = ContractPreflight(language="zh").validate_contract(contract)

    assert result.passed is False
    assert any("无效的依赖名称" in item for item in result.failures)
    assert any("必须定义 service_name" in item for item in result.failures)
    assert any("未声明外部交互" in item for item in result.warnings)


def test_tester_generates_dual_pack_and_checklist() -> None:
    test_pack = Tester().generate_tests(_tester_context())

    assert test_pack.contract_test_pack.test_commands
    assert test_pack.intent_judge_pack.judge_rubric_checklist
    assert all(item.severity in {"BLOCKER", "ADVISORY"} for item in test_pack.intent_judge_pack.judge_rubric_checklist)


def test_tester_rejects_incomplete_health_check_rules_before_dataclass_rehydration() -> None:
    tester = Tester(backend=IncompleteHealthCheckBackend())

    try:
        tester.generate_tests(_tester_context())
    except ArtifactShapeError as exc:
        assert exc.artifact_type == "TestPack"
        assert exc.field_path == "contract_test_pack.health_check_rules"
        assert exc.object_name == "HealthCheckRule"
        assert exc.missing_fields == ["check_type", "target", "expectation"]
    else:  # pragma: no cover - defensive
        raise AssertionError("expected ArtifactShapeError")


def test_tester_localizes_human_review_content_in_chinese_mode() -> None:
    test_pack = Tester(language="zh").generate_tests(_tester_context())
    inquiries = Tester(language="zh").provide_recommended_inquiries(test_pack)
    answer = Tester(language="zh").answer_inquiry("为什么这样设置检查项？", test_pack)

    assert "使用 testing_strategy 中定义的契约测试命令" in test_pack.review_metadata.key_design_decisions[0]
    assert "可执行测试和显式 rubric" in test_pack.review_metadata.main_tradeoffs[0]
    assert any("是否" in item for item in inquiries)
    assert "Tester 视角" in answer


def test_executor_emits_baseline_without_touching_canonical_workspace() -> None:
    with TemporaryDirectory() as temp_dir:
        canonical_root = Path(temp_dir)
        sentinel = canonical_root / "sentinel.txt"
        sentinel.write_text("original", encoding="utf-8")
        before = sentinel.read_text(encoding="utf-8")

        merge_candidate = Executor(canonical_root).generate_implementation(_executor_context())

        assert merge_candidate.base_revision
        assert merge_candidate.base_tree_fingerprint
        assert sentinel.read_text(encoding="utf-8") == before


def test_executor_generates_merge_candidate_via_blueprint_then_per_file_content() -> None:
    backend = BlueprintBackend()
    executor = Executor(Path("."), backend=backend)
    merge_candidate = executor.generate_implementation(_executor_context())
    records = executor.drain_llm_call_records()
    metadata = executor.drain_generation_metadata()

    changed_paths = {item.path for item in merge_candidate.changed_files}

    assert backend.calls == ["blueprint", "patch:src/build_executor.py", "patch:tests/test_executor.py"]
    assert merge_candidate.change_summary == "blueprint driven implementation"
    assert "src/build_executor.py" in changed_paths
    assert "tests/test_executor.py" in changed_paths
    assert "src/__init__.py" in changed_paths
    assert any(record["operation"] == "generate_implementation_blueprint" for record in records)
    assert any(record["operation"].startswith("generate_file_patch_plan:src/build_executor.py") for record in records)
    assert metadata is not None
    assert len(metadata.file_patch_plans) == 2
    assert metadata.file_patch_plans[0]["path"] == "src/build_executor.py"


def test_executor_rejects_incomplete_changed_file_plans_before_file_generation() -> None:
    executor = Executor(Path("."), backend=IncompleteBlueprintBackend())

    try:
        executor.generate_implementation(_executor_context())
    except ArtifactShapeError as exc:
        assert exc.artifact_type == "ImplementationBlueprint"
        assert exc.field_path == "changed_file_plans"
        assert exc.object_name == "ChangedFilePlan"
        assert exc.missing_fields == ["operation", "purpose", "content_guidance"]
    else:  # pragma: no cover - defensive
        raise AssertionError("expected ArtifactShapeError")


def test_executor_reclassifies_patch_shape_failures_as_truncation_when_provider_hits_output_limit() -> None:
    executor = Executor(Path("."), backend=TruncatingPatchPlanBackend())

    try:
        executor.generate_implementation(_executor_context())
    except TruncatedStructuredOutputError as exc:
        assert exc.artifact_type == "ChangedFilePatchPlan"
        assert exc.finish_reason == "length"
        assert exc.path == "src/build_executor.py"
        assert exc.patch_index == 0
        assert exc.missing_fields == ["new_snippet", "patch_type", "target_snippet"]
        assert exc.output_tokens > 0
    else:  # pragma: no cover - defensive
        raise AssertionError("expected TruncatedStructuredOutputError")


def test_executor_continues_one_truncated_patch_plan_with_namespaced_prompt_context() -> None:
    backend = StreamingContinuationBackend()
    executor = Executor(Path("."), backend=backend)

    try:
        merge_candidate = executor.generate_implementation(_executor_context())
    except ExecutorContinuationRequired as exc:
        merge_candidate = executor.continue_implementation(
            _executor_context(),
            exc.checkpoint_payload,
            validator_feedback=None,
        )
    else:  # pragma: no cover - defensive
        raise AssertionError("expected ExecutorContinuationRequired")
    implementation_file = next(item for item in merge_candidate.changed_files if item.path == "src/build_executor.py")

    assert backend.patch_attempts == 2
    assert backend.continuation_prompt_seen is True
    assert "return 'Build executor'" in implementation_file.content


def test_executor_uses_xml_tagged_rfc6902_stream_protocol_with_fsm_continuation() -> None:
    backend = StreamingContinuationBackend()
    executor = Executor(Path("."), backend=backend)
    context_pack = _executor_context()

    try:
        executor.generate_implementation(context_pack)
    except ExecutorContinuationRequired as exc:
        merge_candidate = executor.continue_implementation(
            context_pack,
            exc.checkpoint_payload,
            validator_feedback=None,
        )
    else:  # pragma: no cover - defensive
        raise AssertionError("expected ExecutorContinuationRequired")
    metadata = executor.drain_generation_metadata()
    implementation_file = next(item for item in merge_candidate.changed_files if item.path == "src/build_executor.py")

    assert backend.patch_attempts == 2
    assert backend.continuation_prompt_seen is True
    assert "return 'Build executor'" in implementation_file.content
    assert metadata is not None
    assert any(record["protocol"] == "xml_tagged_rfc6902" for record in metadata.patch_protocol_records)
    assert any(
        record["operation"].startswith("continue_file_patch_stream:src/build_executor.py")
        for record in executor.drain_llm_call_records()
    )


def test_executor_rejects_invalid_continuation_checkpoint_with_clear_error() -> None:
    executor = Executor(Path("."), backend=StreamingContinuationBackend())

    try:
        executor.continue_implementation(
            _executor_context(),
            {"kind": "executor_continuation", "pending_file": {}, "pending_plan_index": 0},
            validator_feedback=None,
        )
    except RuntimeError as exc:
        assert "executor continuation checkpoint is invalid" in str(exc)
        assert "approved_contract_ref" in str(exc)
        assert "approved_test_pack_ref" in str(exc)
        assert "generation_id" in str(exc)
        assert "baseline" in str(exc)
        assert "blueprint" in str(exc)
    else:  # pragma: no cover - defensive
        raise AssertionError("expected RuntimeError for invalid continuation checkpoint")


def test_executor_refuses_legacy_patch_protocol_fallback() -> None:
    class LegacyOnlyBackend(BlueprintBackend):
        def complete_text(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
            raise AssertionError("stream protocol unavailable")

    executor = Executor(Path("."), backend=LegacyOnlyBackend())

    try:
        executor.generate_implementation(_executor_context())
    except RuntimeError as exc:
        assert "refusing to fall back to the legacy" in str(exc)
    else:  # pragma: no cover - defensive
        raise AssertionError("expected RuntimeError when stream protocol is unavailable")


def test_executor_legacy_merge_candidate_prompt_uses_namespaced_prompt_context() -> None:
    executor = Executor(Path("."))
    context_pack = _executor_context()
    baseline = executor._build_merge_candidate_from_context(context_pack)

    messages = executor._implementation_messages(
        context_pack,
        baseline,
        validator_feedback=None,
    )
    rendered = _render_messages(messages)

    assert "ExecutorPromptContext" in rendered
    assert "approved_contract" in rendered
    assert "approved_test_pack" in rendered
    assert "ContextPack:" not in rendered


def test_executor_repairs_one_syntax_defect_locally_before_returning_merge_candidate() -> None:
    backend = RepairingSingleFileBackend()
    executor = Executor(Path("."), backend=backend)

    merge_candidate = executor.generate_implementation(_executor_context())
    metadata = executor.drain_generation_metadata()
    implementation_file = next(item for item in merge_candidate.changed_files if item.path == "src/build_executor.py")

    assert "if True:\n        return 'Build executor'" in implementation_file.content
    assert backend.file_attempts["src/build_executor.py"] == 2
    assert metadata is not None
    source_report = next(item for item in metadata.file_generation_report if item.path == "src/build_executor.py")
    assert len(source_report.attempts) == 2
    assert source_report.final_status == "succeeded"
    assert source_report.patch_count == 1


def test_executor_raises_structured_error_when_one_file_never_passes_local_validation() -> None:
    executor = Executor(Path("."), backend=PermanentlyBrokenSingleFileBackend())

    try:
        executor.generate_implementation(_executor_context())
    except GeneratedFileValidationError as exc:
        assert exc.path == "src/build_executor.py"
        assert exc.attempts == 3
        assert exc.issues
    else:  # pragma: no cover - defensive
        raise AssertionError("expected GeneratedFileValidationError")


def test_executor_normalizes_mechanical_patch_fields_before_schema_rehydration() -> None:
    """Executor should complete mechanical patch fields through the protocol layer before building the patch plan."""

    class MissingMechanicalFieldsBackend(BlueprintBackend):
        def complete_json(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
            path = _requested_patch_path(messages)
            if path == "src/build_executor.py":
                payload = {
                    "path": path,
                    "operation": "add",
                    "purpose": "Primary implementation module.",
                    "patches": [
                        {
                            "patch_id": "src-replace",
                            "patch_type": "replace_entire",
                            "new_snippet": (
                                '"""Generated implementation."""\n\n'
                                "def main() -> str:\n"
                                "    return 'Build executor'\n"
                            ),
                        }
                    ],
                    "final_assertions": ["Return a stable task string."],
                }
                return _json_completion(payload, messages=messages, max_tokens=max_tokens)
            if path == "tests/test_executor.py":
                payload = {
                    "path": path,
                    "operation": "add",
                    "purpose": "Executable contract tests.",
                    "patches": [
                        {
                            "patch_id": "tests-replace",
                            "patch_type": "replace_entire",
                            "new_snippet": (
                                '"""Generated tests."""\n\n'
                                "from src.build_executor import main\n\n"
                                "def test_main_returns_task_goal() -> None:\n"
                                "    assert main() == 'Build executor'\n"
                            ),
                        }
                    ],
                    "final_assertions": ["Use declared pytest dependency only."],
                }
                return _json_completion(payload, messages=messages, max_tokens=max_tokens)
            return super().complete_json(messages, temperature=temperature, max_tokens=max_tokens)

    executor = Executor(Path("."), backend=MissingMechanicalFieldsBackend())
    executor.generate_implementation(_executor_context())
    metadata = executor.drain_generation_metadata()

    assert metadata is not None
    protocol_records = metadata.patch_protocol_records
    assert protocol_records
    first_record = next(item for item in protocol_records if item["path"] == "src/build_executor.py")
    assert first_record["normalization_applied"] is True
    assert any("replace_all" in note for note in first_record["normalization_notes"])
    assert any("rationale" in note for note in first_record["normalization_notes"])


def test_executor_patch_shape_failure_fingerprint_is_stable_for_identical_payload_errors() -> None:
    """Repeated identical patch-shape failures should produce the same fingerprint for Steward de-duplication."""
    executor = Executor(Path("."), backend=BlueprintBackend())
    plan = executor._build_blueprint_from_merge_candidate(executor._build_merge_candidate_from_context(_executor_context())).changed_file_plans[0]  # noqa: SLF001
    payload = {
        "path": plan.path,
        "operation": plan.operation,
        "purpose": plan.purpose,
        "patches": [
            {
                "patch_id": "src-replace",
                "replace_all": False,
                "rationale": "missing semantic fields",
            }
        ],
        "final_assertions": ["Return a stable task string."],
    }

    try:
        executor._merge_and_validate_patch_plan_payload(plan, payload, baseline_content="print('old')\n")  # noqa: SLF001
    except PatchPayloadShapeError as first_exc:
        first_fingerprint = first_exc.failure_fingerprint
    else:  # pragma: no cover - defensive
        raise AssertionError("expected first PatchPayloadShapeError")

    try:
        executor._merge_and_validate_patch_plan_payload(plan, payload, baseline_content="print('old')\n")  # noqa: SLF001
    except PatchPayloadShapeError as second_exc:
        assert second_exc.failure_fingerprint == first_fingerprint
    else:  # pragma: no cover - defensive
        raise AssertionError("expected second PatchPayloadShapeError")


def test_implementation_preflight_returns_failures_for_invalid_merge_candidate() -> None:
    contract = make_contract_pack("impl")
    merge_candidate = Executor(Path(".")).generate_implementation(_executor_context())
    merge_candidate.changed_files[0].content = "def broken(:\n"
    merge_candidate.changed_files[0].refresh_sha256()
    merge_candidate.entry_point = "missing.py"
    merge_candidate.refresh_sha256()

    result = ImplementationPreflight().validate_implementation(merge_candidate, contract)

    assert result.passed is False
    assert result.failures


def test_implementation_preflight_rejects_undeclared_third_party_imports() -> None:
    contract = make_contract_pack("impl")
    contract.dependency_requirements = ["pytest", "hypothesis"]
    contract.refresh_sha256()
    merge_candidate = Executor(Path(".")).generate_implementation(_executor_context())
    merge_candidate.changed_files[1].content = (
        '"""Implementation with undeclared dependency."""\n'
        "import pygame\n\n"
        "def main() -> str:\n"
        "    return 'hello'\n"
    )
    merge_candidate.changed_files[1].refresh_sha256()
    merge_candidate.refresh_sha256()

    result = ImplementationPreflight().validate_implementation(merge_candidate, contract)

    assert result.passed is False
    assert any("undeclared third-party imports" in item for item in result.failures)
    assert any("pygame" in item for item in result.failures)


def test_implementation_preflight_allows_declared_test_dependencies_in_test_files() -> None:
    contract = make_contract_pack("impl")
    contract.testing_strategy.test_dependencies = ["pytest"]
    contract.refresh_sha256()
    merge_candidate = Executor(Path(".")).generate_implementation(_executor_context())
    merge_candidate.changed_files.append(
        type(merge_candidate.changed_files[0])(
            path="tests/test_runtime.py",
            operation="add",
            content=(
                '"""Uses declared pytest dependency."""\n'
                "import pytest\n\n"
                "def test_runtime() -> None:\n"
                "    assert pytest.__name__ == 'pytest'\n"
            ),
            diff=None,
        )
    )
    merge_candidate.refresh_sha256()

    result = ImplementationPreflight().validate_implementation(merge_candidate, contract)

    assert result.passed is True


def test_implementation_preflight_localizes_findings_in_chinese_mode() -> None:
    contract = make_contract_pack("impl")
    merge_candidate = Executor(Path(".")).generate_implementation(_executor_context())
    merge_candidate.changed_files[0].content = "def broken(:\n"
    merge_candidate.changed_files[0].refresh_sha256()
    merge_candidate.entry_point = "missing.py"
    merge_candidate.base_revision = ""
    merge_candidate.base_tree_fingerprint = ""
    merge_candidate.refresh_sha256()

    result = ImplementationPreflight(language="zh").validate_implementation(merge_candidate, contract)

    assert result.passed is False
    assert any("entry_point 必须存在于 changed_files 中" in item for item in result.failures)
    assert any("存在语法错误" in item for item in result.failures)
    assert any("必须提供 base_revision" in item for item in result.failures)
