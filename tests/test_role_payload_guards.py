"""Schema-guard tests for role-specific LLM payload validation.

These tests cover the explicit payload guards added around Architect, Tester, and
Executor-blueprint generation. The goal is to fail early with a structured
artifact-shape error instead of leaking raw dataclass-constructor exceptions into
the TUI.
"""

from __future__ import annotations

import json
from pathlib import Path

from close_claw.execution_layer import ArtifactShapeError, Architect, Executor, Tester
from close_claw.llm_backend import LLMCompletion
from close_claw.models import ContextPack, utc_now
from tests.factories import make_contract_pack, make_intent_version, make_test_pack


def _architect_context() -> ContextPack:
    """Build a minimal Architect context with confirmed intent only."""
    intent = make_intent_version("architect-guard")
    return ContextPack(
        target_agent_role="architect",
        token_budget=1024,
        actual_token_count=256,
        compression_ratio=0.25,
        artifact_refs=["intent.md"],
        selected_fields={
            "intent_version": intent.to_dict(),
        },
        summary_blocks=[],
        excerpt_blocks=[],
        omitted_sections=[],
        traceback_refs={"intent_version": "intent.md"},
        generated_at=utc_now(),
    )


def _tester_context() -> ContextPack:
    """Build a minimal Tester context with an approved contract."""
    intent = make_intent_version("tester-guard")
    contract = make_contract_pack("tester-guard")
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
    """Build a minimal Executor context with approved contract and tests."""
    intent = make_intent_version("executor-guard")
    contract = make_contract_pack("executor-guard")
    contract.interface_constraints["service_name"] = "build_executor_guard"
    contract.refresh_sha256()
    test_pack = make_test_pack("executor-guard")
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


class IncompleteExternalInteractionBackend:
    """Return a contract payload with an incomplete ExternalInteraction object."""

    def complete_json(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Emit one malformed external-interaction item."""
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
                raw_response={"messages": messages, "max_tokens": max_tokens},
            ),
            payload,
        )


class IncompleteHealthCheckBackend:
    """Return a test payload with an incomplete HealthCheckRule object."""

    def complete_json(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Emit one malformed health-check rule."""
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
                raw_response={"messages": messages, "max_tokens": max_tokens},
            ),
            payload,
        )


class IncompleteBlueprintBackend:
    """Return an implementation blueprint with an incomplete ChangedFilePlan object."""

    def complete_json(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Emit one malformed changed-file plan."""
        payload = {
            "changed_file_plans": [
                {
                    "path": "src/build_executor_guard.py",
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
                raw_response={"messages": messages, "max_tokens": max_tokens},
            ),
            payload,
        )

    def complete_text(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Blueprint validation should fail before per-file generation starts."""
        raise AssertionError("complete_text should not be called when blueprint validation fails")


def test_architect_rejects_incomplete_external_interactions_before_rehydration() -> None:
    """Architect should raise a structured shape error for partial external-interaction items."""
    architect = Architect(backend=IncompleteExternalInteractionBackend())

    try:
        architect.generate_contract(_architect_context())
    except ArtifactShapeError as exc:
        assert exc.artifact_type == "ContractPack"
        assert exc.field_path == "declared_external_interactions"
        assert exc.object_name == "ExternalInteraction"
        assert exc.missing_fields == ["interaction_type", "purpose", "mock_available"]
    else:  # pragma: no cover - defensive
        raise AssertionError("expected ArtifactShapeError")


def test_tester_rejects_incomplete_health_check_rules_before_rehydration() -> None:
    """Tester should raise a structured shape error for partial health-check rules."""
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


def test_executor_rejects_incomplete_changed_file_plans_before_file_generation() -> None:
    """Executor should reject malformed blueprints before it starts per-file synthesis."""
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
