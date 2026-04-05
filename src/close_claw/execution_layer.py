"""Execution-layer components for stages 5.1-5.10.

This module keeps generation and static preflight logic separated by role:

- Architect defines contracts and declared boundaries.
- Tester turns those contracts into machine-verifiable checks and judge rubrics.
- Executor proposes implementation deltas without mutating the canonical workspace.
- Preflight classes reject malformed artifacts before sandbox execution.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from copy import deepcopy
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .checkpoint_models import validate_executor_continuation_checkpoint_payload
from .generation_layer import (
    ExecutorGenerationMetadata,
    GeneratedFileAttempt,
    GeneratedFileReport,
    GeneratedFileValidationError,
    PythonFileContract,
)
from .llm_backend import (
    ChatCompletionBackend,
    LLMCompletion,
    LLMTracingMixin,
    TruncatedStructuredOutputError,
    completion_hit_token_limit,
    merge_json_payload,
)
from .models import (
    ChangedFile,
    ChangedFilePlan,
    ChangedFilePatchPlan,
    ContextPack,
    ContractPack,
    ContractTestPack,
    ExternalInteraction,
    FilePatch,
    ImplementationBlueprint,
    IntentJudgePack,
    MergeCandidate,
    PreflightResult,
    ReviewMetadata,
    RubricItem,
    TestPack,
    TestingStrategy,
    ValidatorReport,
    utc_now,
)
from .patch_layer import (
    PatchApplicationError,
    PatchPayloadNormalizationResult,
    PatchPayloadShapeError,
    PatchStreamProtocolError,
    XmlTaggedOperationStreamState,
    apply_changed_file_patch_plan,
    apply_rfc6902_operations,
    decode_changed_file_patch_payload,
    decode_xml_tagged_operation_stream_chunk,
    initial_xml_tagged_operation_stream_state,
)
from .serialization import from_dict


def _slugify(value: str, fallback: str = "generated_app") -> str:
    """Convert a free-form task string into a filesystem- and identifier-safe service slug."""
    slug = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    return slug or fallback


def _selected(context_pack: ContextPack, key: str, default: Any = None) -> Any:
    """Read one selected field from a ContextPack with a caller-supplied fallback."""
    return context_pack.selected_fields.get(key, default)


def _selected_contract_pack(context_pack: ContextPack) -> dict[str, Any]:
    """Return the authoritative approved contract payload for executor-side generation."""
    contract_pack = _selected(context_pack, "contract_pack")
    if isinstance(contract_pack, dict):
        return contract_pack
    return {}


def _maybe_reclassify_truncated_output(
    exc: Exception,
    *,
    completion: LLMCompletion,
    artifact_type: str,
    requested_max_tokens: int,
) -> Exception:
    """Upgrade malformed structured payload failures into explicit token-limit exceptions when warranted."""
    if not completion_hit_token_limit(completion, requested_max_tokens=requested_max_tokens):
        return exc
    if isinstance(exc, PatchPayloadShapeError):
        return TruncatedStructuredOutputError(
            artifact_type=artifact_type,
            requested_max_tokens=requested_max_tokens,
            output_tokens=completion.output_tokens,
            finish_reason=completion.finish_reason,
            detail=str(exc),
            path=exc.path,
            patch_index=exc.patch_index,
            missing_fields=list(exc.missing_fields),
            failure_fingerprint=exc.failure_fingerprint,
        )
    if isinstance(exc, ArtifactShapeError):
        return TruncatedStructuredOutputError(
            artifact_type=artifact_type,
            requested_max_tokens=requested_max_tokens,
            output_tokens=completion.output_tokens,
            finish_reason=completion.finish_reason,
            detail=str(exc),
            patch_index=exc.item_index,
            missing_fields=list(exc.missing_fields),
        )
    return TruncatedStructuredOutputError(
        artifact_type=artifact_type,
        requested_max_tokens=requested_max_tokens,
        output_tokens=completion.output_tokens,
        finish_reason=completion.finish_reason,
        detail=str(exc),
    )


def _drop_sha_fields(value: Any) -> Any:
    """Remove embedded sha256 fields from JSON-like payloads before rehydrating artifacts."""
    if isinstance(value, dict):
        return {
            key: _drop_sha_fields(item)
            for key, item in value.items()
            if key != "sha256"
        }
    if isinstance(value, list):
        return [_drop_sha_fields(item) for item in value]
    return value


def _render_payload(value: Any) -> str:
    """Render a JSON-like payload into stable text for LLM prompts."""
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False)


def _executor_generation_id(
    *,
    approved_contract_ref: str,
    approved_test_pack_ref: str,
    blueprint: ImplementationBlueprint,
    pending_plan_index: int,
) -> str:
    """Return the deterministic generation anchor for one executor continuation checkpoint."""
    payload = {
        "approved_contract_ref": approved_contract_ref,
        "approved_test_pack_ref": approved_test_pack_ref,
        "blueprint": _drop_sha_fields(blueprint.to_dict()),
        "pending_plan_index": pending_plan_index,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=True).encode("utf-8")).hexdigest()


class ArtifactShapeError(ValueError):
    """Raised when an LLM payload violates a required nested artifact schema before rehydration.

    This explicit error keeps role-specific schema validation separate from dataclass construction,
    so Steward can reason about the failure as an artifact-shape problem instead of surfacing a raw
    Python constructor exception to the operator.
    """

    def __init__(
        self,
        *,
        artifact_type: str,
        field_path: str,
        object_name: str,
        missing_fields: list[str] | None = None,
        item_index: int | None = None,
        detail: str | None = None,
    ) -> None:
        """Capture the failing artifact path and missing field set for later summarization."""
        self.artifact_type = artifact_type
        self.field_path = field_path
        self.object_name = object_name
        self.missing_fields = list(missing_fields or [])
        self.item_index = item_index
        self.detail = detail
        super().__init__(self._build_message())

    def _build_message(self) -> str:
        """Render a stable human-readable message for logging and Steward summaries."""
        path = self.field_path
        if self.item_index is not None:
            path = f"{path}[{self.item_index}]"
        if self.missing_fields:
            rendered_missing = ", ".join(f"`{field}`" for field in self.missing_fields)
            return (
                f"{self.artifact_type} contains an incomplete `{path}` item. "
                f"Each {self.object_name} must define {rendered_missing}."
            )
        if self.detail:
            return f"{self.artifact_type} has an invalid `{path}` value: {self.detail}"
        return f"{self.artifact_type} has an invalid `{path}` value."


class ExecutorContinuationRequired(RuntimeError):
    """Raised when Executor must resume a truncated per-file patch stream in a continuation node."""

    def __init__(
        self,
        *,
        checkpoint_payload: dict[str, Any],
        path: str,
        attempt_index: int,
        continuation_count: int,
        requested_max_tokens: int,
        output_tokens: int,
        finish_reason: str | None,
        detail: str,
    ) -> None:
        """Capture the persisted continuation payload and its truncation metadata."""
        self.checkpoint_payload = dict(checkpoint_payload)
        self.path = path
        self.attempt_index = attempt_index
        self.continuation_count = continuation_count
        self.requested_max_tokens = requested_max_tokens
        self.output_tokens = output_tokens
        self.finish_reason = finish_reason
        self.detail = detail
        super().__init__(self._build_message())

    def _build_message(self) -> str:
        """Render a stable message for phase routing and trace artifacts."""
        segments = [
            f"Executor patch stream continuation required for `{self.path}`.",
            f"attempt_index={self.attempt_index}.",
            f"continuation_count={self.continuation_count}.",
            f"requested_max_tokens={self.requested_max_tokens}.",
            f"output_tokens={self.output_tokens}.",
        ]
        if self.finish_reason:
            segments.append(f"finish_reason={self.finish_reason}.")
        segments.append(self.detail)
        return " ".join(segments)


class _LegacyPatchProtocolFallback(RuntimeError):
    """Internal sentinel used when a backend only supports legacy JSON patch-plan generation."""


def _lookup_nested(payload: dict[str, Any], field_path: str) -> Any:
    """Resolve one dot-delimited field path inside a JSON-like payload."""
    current: Any = payload
    for segment in field_path.split("."):
        if not isinstance(current, dict) or segment not in current:
            return None
        current = current[segment]
    return current


def _field_has_value(value: Any) -> bool:
    """Return whether a required field is meaningfully present for schema-guard purposes."""
    if value is None:
        return False
    if isinstance(value, str):
        return value != ""
    return True


def _validate_required_object_list(
    payload: dict[str, Any],
    *,
    artifact_type: str,
    field_path: str,
    object_name: str,
    required_fields: tuple[str, ...],
) -> None:
    """Require every item in one nested object list to be complete before dataclass rehydration."""
    items = _lookup_nested(payload, field_path)
    if items is None:
        return
    if not isinstance(items, list):
        raise ArtifactShapeError(
            artifact_type=artifact_type,
            field_path=field_path,
            object_name=object_name,
            detail=f"expected a list of {object_name} objects",
        )
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise ArtifactShapeError(
                artifact_type=artifact_type,
                field_path=field_path,
                object_name=object_name,
                item_index=index,
                detail=f"expected an object, received {type(item).__name__}",
            )
        missing_fields = [
            field_name
            for field_name in required_fields
            if not _field_has_value(item.get(field_name))
        ]
        if missing_fields:
            raise ArtifactShapeError(
                artifact_type=artifact_type,
                field_path=field_path,
                object_name=object_name,
                item_index=index,
                missing_fields=missing_fields,
            )


def _validate_contract_payload_shape(payload: dict[str, Any]) -> None:
    """Validate the nested ContractPack payload shape before dataclass rehydration."""
    _validate_required_object_list(
        payload,
        artifact_type="ContractPack",
        field_path="declared_external_interactions",
        object_name="ExternalInteraction",
        required_fields=("interaction_type", "target", "purpose", "mock_available"),
    )


def _validate_test_payload_shape(payload: dict[str, Any]) -> None:
    """Validate the nested TestPack payload shape before dataclass rehydration."""
    _validate_required_object_list(
        payload,
        artifact_type="TestPack",
        field_path="contract_test_pack.health_check_rules",
        object_name="HealthCheckRule",
        required_fields=("name", "check_type", "target", "expectation"),
    )


def _validate_blueprint_payload_shape(payload: dict[str, Any]) -> None:
    """Validate the nested ImplementationBlueprint payload shape before dataclass rehydration."""
    _validate_required_object_list(
        payload,
        artifact_type="ImplementationBlueprint",
        field_path="changed_file_plans",
        object_name="ChangedFilePlan",
        required_fields=("path", "operation", "purpose", "content_guidance"),
    )


def _validate_patch_plan_payload_shape(payload: dict[str, Any]) -> None:
    """Validate one per-file patch-plan payload before dataclass rehydration."""
    patches = _lookup_nested(payload, "patches")
    if patches is None:
        return
    if not isinstance(patches, list):
        raise ArtifactShapeError(
            artifact_type="ChangedFilePatchPlan",
            field_path="patches",
            object_name="FilePatch",
            detail="expected a list of FilePatch objects",
        )
    for index, item in enumerate(patches):
        if not isinstance(item, dict):
            raise ArtifactShapeError(
                artifact_type="ChangedFilePatchPlan",
                field_path="patches",
                object_name="FilePatch",
                item_index=index,
                detail=f"expected an object, received {type(item).__name__}",
            )
        missing_fields = [
            field_name
            for field_name in ("patch_id", "patch_type", "target_snippet", "new_snippet", "replace_all", "rationale")
            if field_name not in item or item[field_name] is None
        ]
        if item.get("patch_type") != "replace_entire" and not _field_has_value(item.get("target_snippet")):
            if "target_snippet" not in missing_fields:
                missing_fields.append("target_snippet")
        if not _field_has_value(item.get("patch_id")) and "patch_id" not in missing_fields:
            missing_fields.append("patch_id")
        if not _field_has_value(item.get("patch_type")) and "patch_type" not in missing_fields:
            missing_fields.append("patch_type")
        if not _field_has_value(item.get("rationale")) and "rationale" not in missing_fields:
            missing_fields.append("rationale")
        if missing_fields:
            raise ArtifactShapeError(
                artifact_type="ChangedFilePatchPlan",
                field_path="patches",
                object_name="FilePatch",
                item_index=index,
                missing_fields=missing_fields,
            )


def _generated_file_attempt_from_payload(payload: dict[str, Any]) -> GeneratedFileAttempt:
    """Hydrate one serialized GeneratedFileAttempt dictionary."""
    return GeneratedFileAttempt(
        attempt_index=int(payload.get("attempt_index", 0) or 0),
        requested_max_tokens=int(payload.get("requested_max_tokens", 0) or 0),
        issue_count=int(payload.get("issue_count", 0) or 0),
        patch_count=int(payload.get("patch_count", 0) or 0),
        issues=list(payload.get("issues") or []),
        normalization_applied=bool(payload.get("normalization_applied", False)),
        normalization_notes=list(payload.get("normalization_notes") or []),
        failure_fingerprint=payload.get("failure_fingerprint"),
        raw_patch_payload=payload.get("raw_patch_payload"),
        normalized_patch_payload=payload.get("normalized_patch_payload"),
    )


def _generated_file_report_from_payload(payload: dict[str, Any]) -> GeneratedFileReport:
    """Hydrate one serialized GeneratedFileReport dictionary."""
    return GeneratedFileReport(
        path=str(payload.get("path", "")),
        operation=str(payload.get("operation", "")),
        attempts=[_generated_file_attempt_from_payload(item) for item in payload.get("attempts", [])],
        final_status=str(payload.get("final_status", "unknown")),
        issue_count=int(payload.get("issue_count", 0) or 0),
        patch_count=int(payload.get("patch_count", 0) or 0),
    )


def _localized(language: str, en: str, zh: str) -> str:
    """Return a localized string for human-facing execution-layer text."""
    return zh if language == "zh" else en


def _human_language_instruction(language: str) -> str:
    """Return a prompt directive that pins human-facing prose to one language."""
    return _localized(
        language,
        "All human-readable prose fields must be written in English.",
        "All human-readable prose fields must be written in Simplified Chinese.",
    )


def _selected_skill_instruction(context_pack: ContextPack, language: str) -> str:
    """Explain how selected skill payloads should influence downstream agent behavior."""
    selected_skills = _selected(context_pack, "selected_skills") or []
    if not selected_skills:
        return ""
    return _localized(
        language,
        "If `selected_skills` is present, treat it as reusable capability guidance approved by Steward. "
        "Use it to shape method, checks, and implementation tactics, but do not treat it as permission to bypass "
        "contracts, gates, validation, or promotion.",
        "如果存在 `selected_skills`，必须将其视为由 Steward 批准的可复用能力指导。"
        "你可以用它来调整方法、检查点和实现策略，但绝不能把它当成绕过契约、Gate、验证链或 Promotion 的许可。",
    )


def _tester_rework_instruction(context_pack: ContextPack, language: str) -> str:
    """Return prompt guidance when Steward has attached a loop-back summary for Tester regeneration."""
    if _selected(context_pack, "steward_rework_feedback") is None:
        return ""
    return _localized(
        language,
        "If `steward_rework_feedback` is present, treat it as authoritative control-plane feedback. "
        "Fix the cited schema or validation issue before adding optional refinements.",
        "如果存在 `steward_rework_feedback`，必须将其视为控制面的权威返工说明。"
        "请先修复其中指出的 schema 或验证问题，再考虑任何可选优化。",
    )


def _architect_rework_instruction(context_pack: ContextPack, language: str) -> str:
    """Return prompt guidance when Steward has attached a loop-back summary for Architect regeneration."""
    if _selected(context_pack, "steward_rework_feedback") is None:
        return ""
    return _localized(
        language,
        "If `steward_rework_feedback` is present, treat it as authoritative control-plane feedback. "
        "Fix the cited contract-schema or boundary-definition issue before adding optional refinements.",
        "如果存在 `steward_rework_feedback`，必须将其视为控制面的权威返工说明。"
        "请先修复其中指出的契约 schema 或边界定义问题，再考虑任何可选优化。",
    )


def _executor_rework_instruction(context_pack: ContextPack, language: str) -> str:
    """Return prompt guidance when Steward has attached a loop-back summary for Executor regeneration."""
    if _selected(context_pack, "steward_rework_feedback") is None:
        return ""
    return _localized(
        language,
        "If `steward_rework_feedback` is present, treat it as authoritative control-plane feedback. "
        "Fix the cited implementation-generation or JSON-shape issue before adding optional refinements.",
        "如果存在 `steward_rework_feedback`，必须将其视为控制面的权威返工说明。"
        "请先修复其中指出的实现生成或 JSON 结构问题，再考虑任何可选优化。",
    )


def _rework_token_budget_override(context_pack: ContextPack, default_max_tokens: int) -> int:
    """Return a Steward-approved token override for the next regeneration attempt when one exists."""
    feedback = _selected(context_pack, "steward_rework_feedback") or {}
    override = feedback.get("token_budget_override")
    if isinstance(override, int) and override > default_max_tokens:
        return override
    return default_max_tokens


def _traceback_ref(context_pack: ContextPack, key: str) -> str | None:
    """Return one persisted source reference for a context field when available."""
    value = context_pack.traceback_refs.get(key)
    return str(value) if value else None


def _architect_prompt_context(context_pack: ContextPack) -> dict[str, Any]:
    """Project the Architect prompt down to explicit namespaces instead of raw selected_fields."""
    prompt_context: dict[str, Any] = {
        "architect_scratchpad": {
            "intent_version": _selected(context_pack, "intent_version", {}),
            "current_architecture_snapshot": _selected(context_pack, "current_architecture_snapshot", {}),
        }
    }
    if _selected(context_pack, "steward_rework_feedback") is not None:
        prompt_context["architect_rework_feedback"] = _selected(context_pack, "steward_rework_feedback")
    if _selected(context_pack, "selected_skills"):
        prompt_context["selected_skills"] = _selected(context_pack, "selected_skills")
    if _selected(context_pack, "relevant_memories"):
        prompt_context["relevant_memories"] = _selected(context_pack, "relevant_memories")
    prompt_context["traceback_refs"] = {
        key: value
        for key, value in {
            "intent_version": _traceback_ref(context_pack, "intent_version"),
            "current_architecture_snapshot": _traceback_ref(context_pack, "current_architecture_snapshot"),
        }.items()
        if value is not None
    }
    return prompt_context


def _tester_prompt_context(context_pack: ContextPack) -> dict[str, Any]:
    """Project the Tester prompt down to approved artifacts plus tester-local controls."""
    prompt_context: dict[str, Any] = {
        "intent_version_summary": _selected(context_pack, "intent_version_summary", {}),
        "approved_contract": _selected(context_pack, "contract_pack", {}),
        "approved_contract_ref": _traceback_ref(context_pack, "contract_pack"),
    }
    if _selected(context_pack, "steward_rework_feedback") is not None:
        prompt_context["tester_rework_feedback"] = _selected(context_pack, "steward_rework_feedback")
    if _selected(context_pack, "selected_skills"):
        prompt_context["selected_skills"] = _selected(context_pack, "selected_skills")
    if _selected(context_pack, "relevant_memories"):
        prompt_context["relevant_memories"] = _selected(context_pack, "relevant_memories")
    return prompt_context


def _executor_prompt_context(context_pack: ContextPack) -> dict[str, Any]:
    """Project the Executor prompt down to explicit approved artifacts and executor-local controls."""
    prompt_context: dict[str, Any] = {
        "intent_version_summary": _selected(context_pack, "intent_version_summary", {}),
        "approved_contract": _selected_contract_pack(context_pack),
        "approved_contract_ref": _traceback_ref(context_pack, "contract_pack"),
        "approved_test_pack": _selected(context_pack, "test_pack", {}),
        "approved_test_pack_ref": _traceback_ref(context_pack, "test_pack"),
    }
    if _selected(context_pack, "steward_rework_feedback") is not None:
        prompt_context["executor_rework_feedback"] = _selected(context_pack, "steward_rework_feedback")
    if _selected(context_pack, "selected_skills"):
        prompt_context["selected_skills"] = _selected(context_pack, "selected_skills")
    if _selected(context_pack, "relevant_memories"):
        prompt_context["relevant_memories"] = _selected(context_pack, "relevant_memories")
    return prompt_context


def _validate_tester_prompt_context(prompt_context: dict[str, Any]) -> None:
    """Fail fast if the Tester prompt lost the approved contract namespace."""
    approved_contract = prompt_context.get("approved_contract")
    if not isinstance(approved_contract, dict) or not approved_contract.get("interface_constraints"):
        raise ValueError("Tester prompt context is missing a valid approved_contract namespace")
    if not prompt_context.get("approved_contract_ref"):
        raise ValueError("Tester prompt context is missing approved_contract_ref; legacy summary fallback is forbidden")


def _validate_architect_prompt_context(prompt_context: dict[str, Any]) -> None:
    """Fail fast if the Architect prompt lost its isolated scratchpad namespace."""
    scratchpad = prompt_context.get("architect_scratchpad")
    if not isinstance(scratchpad, dict):
        raise ValueError("Architect prompt context is missing architect_scratchpad")
    intent_version = scratchpad.get("intent_version")
    if not isinstance(intent_version, dict) or not intent_version.get("intent_version_id"):
        raise ValueError("Architect prompt context is missing a valid intent_version inside architect_scratchpad")


def _validate_executor_prompt_context(prompt_context: dict[str, Any]) -> None:
    """Fail fast if the Executor prompt lost the approved contract/test namespaces."""
    approved_contract = prompt_context.get("approved_contract")
    approved_test_pack = prompt_context.get("approved_test_pack")
    if not isinstance(approved_contract, dict) or not approved_contract.get("interface_constraints"):
        raise ValueError("Executor prompt context is missing a valid approved_contract namespace")
    if not prompt_context.get("approved_contract_ref"):
        raise ValueError("Executor prompt context is missing approved_contract_ref; legacy summary fallback is forbidden")
    if not isinstance(approved_test_pack, dict) or not approved_test_pack.get("contract_test_pack"):
        raise ValueError("Executor prompt context is missing a valid approved_test_pack namespace")
    if not prompt_context.get("approved_test_pack_ref"):
        raise ValueError("Executor prompt context is missing approved_test_pack_ref; legacy summary fallback is forbidden")


def _python_file_static_issues(
    *,
    path: str,
    content: str,
    runtime_dependencies: set[str],
    test_dependencies: set[str],
    local_modules: set[str],
    language: str,
) -> list[str]:
    """Return syntax and undeclared-import issues for one generated Python file.

    The helper is shared by Executor file-local repair loops and ImplementationPreflight
    so both stages enforce the same static contract before sandbox execution.
    """
    issues: list[str] = []
    try:
        ast.parse(content)
    except SyntaxError as exc:
        issues.append(
            _localized(
                language,
                f"syntax error in {path}: {exc}",
                f"{path} 存在语法错误：{exc}",
            )
        )
        return issues

    undeclared_modules: list[str] = []
    allowed_dependencies = set(runtime_dependencies)
    if path.startswith("tests/"):
        allowed_dependencies.update(test_dependencies)
    stdlib_modules = {name.lower() for name in getattr(sys, "stdlib_module_names", set())}
    for module_name in sorted(_imported_top_level_modules(content)):
        normalized = module_name.lower()
        if normalized in {"src", "tests", "__future__"}:
            continue
        if normalized in local_modules:
            continue
        if normalized in stdlib_modules:
            continue
        if normalized in allowed_dependencies:
            continue
        undeclared_modules.append(module_name)
    if undeclared_modules:
        issues.append(
            _localized(
                language,
                (
                    f"undeclared third-party imports in {path}: "
                    f"{', '.join(undeclared_modules)}. "
                    "Declare them in ContractPack.dependency_requirements or remove them from the implementation."
                ),
                (
                    f"未声明第三方依赖：{path} -> {', '.join(undeclared_modules)}。"
                    "请先在 ContractPack.dependency_requirements 中声明，或从实现中移除。"
                ),
            )
        )
    return issues


class Architect(LLMTracingMixin):
    """Generate ContractPacks from the confirmed intent and current architecture summary.

    Architect owns boundary design only. It does not execute code, run tests, or write
    into the canonical workspace.
    """

    def __init__(self, backend: ChatCompletionBackend | None = None, *, language: str = "en") -> None:
        """Bind an optional structured LLM backend while keeping deterministic fallback support."""
        super().__init__()
        self.backend = backend
        self.language = language

    def generate_contract(self, context_pack: ContextPack) -> ContractPack:
        """Produce a contract artifact that constrains downstream testing and implementation."""
        baseline = self._build_contract_from_context(context_pack)
        if self.backend is None:
            return baseline
        return self._generate_contract_with_backend(context_pack, baseline)

    def _build_contract_from_context(self, context_pack: ContextPack) -> ContractPack:
        """Build the baseline deterministic ContractPack from the available context."""
        intent = _selected(context_pack, "intent_version") or _selected(context_pack, "intent_version_summary", {})
        snapshot = _selected(context_pack, "current_architecture_snapshot", {})
        task_goal = intent.get(
            "task_goal",
            _localized(self.language, "Implement requested change", "实现所请求的变更"),
        )
        service_name = _slugify(task_goal)
        snapshot_modules = {str(item).lower() for item in snapshot.get("module_boundaries", [])}
        conflict = service_name not in snapshot_modules and bool(snapshot_modules)

        interface_constraints = {
            "service_name": service_name,
            "entry_function": "main",
            "path": f"/{service_name}",
            "method": "POST",
        }
        data_constraints = {
            "required_inputs": intent.get("key_constraints", []),
            "success_criteria": intent.get("success_criteria", []),
        }
        module_boundaries = {
            service_name: {
                "responsibilities": [task_goal],
                "dependencies": sorted(snapshot_modules) if snapshot_modules else [],
                "change_type": "new" if conflict else "minimal_change",
            }
        }
        dependency_requirements = ["pytest"]
        testing_strategy = TestingStrategy(
            test_framework="pytest",
            test_command="pytest tests/",
            test_dependencies=["pytest", "hypothesis"],
            mock_strategy="stub",
            mock_config={"network_policy": "deny_by_default"},
        )
        declared_external_interactions = self._derive_external_interactions(task_goal)
        review_metadata = ReviewMetadata(
            key_design_decisions=[
                _localized(
                    self.language,
                    f"Favor intent-driven boundary `{service_name}`",
                    f"优先采用意图驱动的边界 `{service_name}`",
                )
            ],
            main_tradeoffs=[
                _localized(
                    self.language,
                    "Prefer minimal change unless intent conflicts with current architecture",
                    "除非意图与当前架构冲突，否则优先最小化改动",
                )
            ],
            recommended_review_focus=[
                _localized(self.language, "API path", "接口路径"),
                _localized(self.language, "data mapping", "数据映射"),
                _localized(self.language, "mock boundaries", "Mock 边界"),
            ],
            conflict_with_existing_arch=(
                _localized(
                    self.language,
                    f"Intent targets `{service_name}` but snapshot modules are {sorted(snapshot_modules)}",
                    f"意图目标是 `{service_name}`，但当前快照模块为 {sorted(snapshot_modules)}",
                )
                if conflict
                else None
            ),
            change_necessity_explanation=(
                _localized(
                    self.language,
                    "IntentVersion takes precedence over the existing architecture snapshot.",
                    "IntentVersion 的优先级高于现有架构快照。",
                )
                if conflict
                else _localized(
                    self.language,
                    "Existing architecture can absorb the change with minimal structural impact.",
                    "现有架构可以以最小结构影响吸收该变更。",
                )
            ),
            new_modified_unchanged_markers={service_name: "new" if conflict else "modified"},
        )
        return ContractPack(
            intent_version_id=intent.get("intent_version_id", "unknown-intent"),
            interface_constraints=interface_constraints,
            data_constraints=data_constraints,
            module_boundaries=module_boundaries,
            dependency_requirements=dependency_requirements,
            testing_strategy=testing_strategy,
            declared_external_interactions=declared_external_interactions,
            startup_instructions=f"python src/{service_name}.py",
            review_metadata=review_metadata,
            generated_at=utc_now(),
        )

    def _generate_contract_with_backend(
        self,
        context_pack: ContextPack,
        baseline: ContractPack,
    ) -> ContractPack:
        """Ask the configured backend to refine the baseline contract without changing ownership boundaries."""
        messages = self._contract_messages(context_pack, baseline)
        requested_max_tokens = _rework_token_budget_override(context_pack, 2400)
        completion, llm_payload = self.backend.complete_json(
            messages,
            temperature=0.1,
            max_tokens=requested_max_tokens,
        )
        self._record_llm_call(
            agent_role="architect",
            operation="generate_contract",
            messages=messages,
            completion=completion,
            parsed_payload=llm_payload,
        )
        merged_payload = merge_json_payload(_drop_sha_fields(baseline.to_dict()), _drop_sha_fields(llm_payload))
        try:
            _validate_contract_payload_shape(merged_payload)
        except ArtifactShapeError as exc:
            raise _maybe_reclassify_truncated_output(
                exc,
                completion=completion,
                artifact_type="ContractPack",
                requested_max_tokens=requested_max_tokens,
            ) from exc
        return from_dict(ContractPack, merged_payload)

    def _contract_messages(self, context_pack: ContextPack, baseline: ContractPack) -> list[dict[str, str]]:
        """Build the role-specific prompt used when refining a ContractPack through the backend."""
        skill_instruction = _selected_skill_instruction(context_pack, self.language)
        rework_instruction = _architect_rework_instruction(context_pack, self.language)
        prompt_context = _architect_prompt_context(context_pack)
        _validate_architect_prompt_context(prompt_context)
        return [
            {
                "role": "system",
                "content": (
                    "You are the Architect in an AI development control system. "
                    "Return only a JSON object that refines a ContractPack. "
                    "Do not generate implementation code. Preserve the control-system philosophy: "
                    "contract before implementation, explicit boundaries, docker-first validation, "
                    "deny undeclared external interactions, and favor minimal change unless intent conflicts. "
                    "If `declared_external_interactions` is present, every item must be a complete object with "
                    "`interaction_type`, `target`, `purpose`, and `mock_available`. "
                    "If there are no external interactions to declare, return an empty list instead of partial objects. "
                    f"{skill_instruction} "
                    f"{rework_instruction} "
                    f"{_human_language_instruction(self.language)}"
                ),
            },
            {
                "role": "user",
                "content": (
                    "Refine the baseline ContractPack using this ContextPack.\n"
                    "Only return fields that belong to ContractPack or its nested objects.\n"
                    "If a field in the baseline is already appropriate, you may omit it.\n"
                    "Do not emit partial nested objects. In particular, `declared_external_interactions` must contain "
                    "only complete ExternalInteraction objects, or be an empty list.\n"
                    "Only use the explicit namespaces provided below. Do not reconstruct discarded historical discussion.\n"
                    f"{skill_instruction}\n"
                    f"{rework_instruction}\n"
                    f"{_human_language_instruction(self.language)}\n\n"
                    f"ArchitectPromptContext:\n{_render_payload(_drop_sha_fields(prompt_context))}\n\n"
                    f"Baseline ContractPack:\n{_render_payload(_drop_sha_fields(baseline.to_dict()))}"
                ),
            },
        ]

    def provide_recommended_inquiries(self, draft: ContractPack) -> list[str]:
        """Suggest the highest-value human review questions for an Architect gate."""
        if self.backend is not None:
            return self._recommended_inquiries_with_backend(draft)
        return [
            _localized(
                self.language,
                f"Should `{draft.interface_constraints['path']}` stay stable for downstream clients?",
                f"`{draft.interface_constraints['path']}` 是否需要对下游调用方保持稳定？",
            ),
            _localized(
                self.language,
                "Are any dependencies better replaced with stubs or fakes?",
                "是否有依赖更适合替换为 stub 或 fake？",
            ),
            _localized(
                self.language,
                "Do the module boundaries align with the current ownership model?",
                "这些模块边界是否符合当前的职责划分？",
            ),
        ]

    def answer_inquiry(self, question: str, draft: ContractPack) -> str:
        """Answer one human review question about the current contract draft."""
        if self.backend is not None:
            return self._answer_inquiry_with_backend(question, draft)
        return _localized(
            self.language,
            (
                f"Architect view: `{draft.interface_constraints['service_name']}` exists to satisfy intent "
                f"`{draft.intent_version_id}`. Inquiry received: {question}"
            ),
            (
                f"Architect 视角：`{draft.interface_constraints['service_name']}` 用于满足意图版本 "
                f"`{draft.intent_version_id}`。收到的问题：{question}"
            ),
        )

    def revise_draft(self, edit_request: str, draft: ContractPack) -> ContractPack:
        """Apply a lightweight contract revision during gate-time human collaboration."""
        if self.backend is not None:
            return self._revise_draft_with_backend(edit_request, draft)
        draft.review_metadata.recommended_review_focus.append(edit_request)
        draft.review_metadata.refresh_sha256()
        draft.startup_instructions = f"{draft.startup_instructions}  # revised: {edit_request}"
        draft.refresh_sha256()
        return draft

    def _recommended_inquiries_with_backend(self, draft: ContractPack) -> list[str]:
        """Ask the backend for higher-signal review questions about the current contract draft."""
        messages = [
            {
                "role": "system",
                "content": (
                    "You are helping a human review a ContractPack. "
                    "Return JSON with one key `recommended_inquiries`, containing 3-5 concise review questions. "
                    f"{_human_language_instruction(self.language)}"
                ),
            },
            {
                "role": "user",
                "content": _render_payload(_drop_sha_fields(draft.to_dict())),
            },
        ]
        completion, payload = self.backend.complete_json(messages, temperature=0.1, max_tokens=500)
        self._record_llm_call(
            agent_role="architect",
            operation="provide_recommended_inquiries",
            messages=messages,
            completion=completion,
            parsed_payload=payload,
        )
        inquiries = [str(item).strip() for item in payload.get("recommended_inquiries", []) if str(item).strip()]
        return inquiries[:5] or [
            _localized(
                self.language,
                f"Should `{draft.interface_constraints['path']}` stay stable for downstream clients?",
                f"`{draft.interface_constraints['path']}` 是否需要对下游调用方保持稳定？",
            ),
            _localized(
                self.language,
                "Are any dependencies better replaced with stubs or fakes?",
                "是否有依赖更适合替换为 stub 或 fake？",
            ),
            _localized(
                self.language,
                "Do the module boundaries align with the current ownership model?",
                "这些模块边界是否符合当前的职责划分？",
            ),
        ]

    def _answer_inquiry_with_backend(self, question: str, draft: ContractPack) -> str:
        """Ask the backend to answer a human's contract-review question using the draft artifact."""
        messages = [
            {
                "role": "system",
                "content": (
                    "You are the Architect explaining a ContractPack to a human reviewer. "
                    "Answer concisely and stay within the contract-design scope. "
                    f"{_human_language_instruction(self.language)}"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Question:\n{question}\n\n"
                    f"ContractPack:\n{_render_payload(_drop_sha_fields(draft.to_dict()))}"
                ),
            },
        ]
        completion = self.backend.complete_text(messages, temperature=0.1, max_tokens=700)
        self._record_llm_call(
            agent_role="architect",
            operation="answer_inquiry",
            messages=messages,
            completion=completion,
            parsed_payload=None,
        )
        return completion.content

    def _revise_draft_with_backend(self, edit_request: str, draft: ContractPack) -> ContractPack:
        """Ask the backend to revise the ContractPack in response to a human edit request."""
        messages = [
            {
                "role": "system",
                "content": (
                    "You are revising a ContractPack after human feedback. "
                    "Return only a JSON object containing the revised ContractPack fields. "
                    f"{_human_language_instruction(self.language)}"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Edit request:\n{edit_request}\n\n"
                    f"Current ContractPack:\n{_render_payload(_drop_sha_fields(draft.to_dict()))}"
                ),
            },
        ]
        completion, payload = self.backend.complete_json(messages, temperature=0.1, max_tokens=1800)
        self._record_llm_call(
            agent_role="architect",
            operation="revise_draft",
            messages=messages,
            completion=completion,
            parsed_payload=payload,
        )
        merged_payload = merge_json_payload(_drop_sha_fields(draft.to_dict()), _drop_sha_fields(payload))
        return from_dict(ContractPack, merged_payload)

    def _derive_external_interactions(self, task_goal: str) -> list[ExternalInteraction]:
        """Extract declared external URLs from the task goal so the harness can guard egress."""
        urls = re.findall(r"https?://[A-Za-z0-9./:_-]+", task_goal)
        return [
            ExternalInteraction(
                interaction_type="api_call",
                target=url,
                purpose="intent-declared integration",
                mock_available=True,
            )
            for url in urls
        ]


class ContractPreflight:
    """Perform static validation for ContractPacks before human review and execution.

    ContractPreflight is intentionally narrow: it validates shape and obvious static
    hazards, but it does not make product-value decisions.
    """

    REQUIRED_FIELDS = (
        "intent_version_id",
        "interface_constraints",
        "data_constraints",
        "module_boundaries",
        "dependency_requirements",
        "testing_strategy",
        "declared_external_interactions",
        "startup_instructions",
    )

    def __init__(self, *, language: str = "en") -> None:
        """Store the output language used for human-facing preflight findings."""
        self.language = language

    def validate_contract(self, contract_pack: ContractPack) -> PreflightResult:
        """Reject incomplete or structurally invalid contract artifacts before they propagate."""
        failures: list[str] = []
        warnings: list[str] = []

        for field_name in self.REQUIRED_FIELDS:
            value = getattr(contract_pack, field_name)
            if value in (None, ""):
                failures.append(
                    _localized(
                        self.language,
                        f"missing required field: {field_name}",
                        f"缺少必填字段：{field_name}",
                    )
                )
                continue
            if field_name != "declared_external_interactions" and value in ({}, []):
                failures.append(
                    _localized(
                        self.language,
                        f"missing required field: {field_name}",
                        f"缺少必填字段：{field_name}",
                    )
                )

        if contract_pack.testing_strategy.test_framework not in {"pytest", "unittest"}:
            failures.append(
                _localized(
                    self.language,
                    "unsupported test framework",
                    "不支持的测试框架",
                )
            )

        for dependency in contract_pack.dependency_requirements:
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", dependency):
                failures.append(
                    _localized(
                        self.language,
                        f"invalid dependency name: {dependency}",
                        f"无效的依赖名称：{dependency}",
                    )
                )

        if not contract_pack.declared_external_interactions:
            warnings.append(
                _localized(
                    self.language,
                    "no declared external interactions; harness will deny all outbound traffic",
                    "未声明外部交互；执行沙箱将拒绝所有出站流量",
                )
            )

        if "service_name" not in contract_pack.interface_constraints:
            failures.append(
                _localized(
                    self.language,
                    "interface_constraints must define service_name",
                    "interface_constraints 必须定义 service_name",
                )
            )

        return PreflightResult(
            passed=not failures,
            failures=failures,
            warnings=warnings,
            generated_at=utc_now(),
        )


class Tester(LLMTracingMixin):
    """Generate contract tests and judge rubrics from the approved contract.

    Tester owns validation design, not implementation or routing.
    """

    __test__ = False

    def __init__(self, backend: ChatCompletionBackend | None = None, *, language: str = "en") -> None:
        """Bind an optional structured LLM backend while keeping deterministic fallback support."""
        super().__init__()
        self.backend = backend
        self.language = language

    def generate_tests(self, context_pack: ContextPack) -> TestPack:
        """Produce the executable and judge-facing validation chains for the current contract."""
        baseline = self._build_tests_from_context(context_pack)
        if self.backend is None:
            return baseline
        return self._generate_tests_with_backend(context_pack, baseline)

    def _build_tests_from_context(self, context_pack: ContextPack) -> TestPack:
        """Build the baseline deterministic TestPack from intent and approved contract context."""
        intent = _selected(context_pack, "intent_version_summary", {})
        contract = _selected(context_pack, "contract_pack", {})
        service_name = contract.get("interface_constraints", {}).get("service_name", "generated_app")
        contract_test_pack = ContractTestPack(
            test_files=[f"tests/test_{service_name}.py"],
            test_commands=[contract.get("testing_strategy", {}).get("test_command", "pytest tests/")],
            health_check_rules=[],
            expected_coverage=0.8,
        )
        rubric_items = [
            RubricItem(
                item_id=f"blocker-{index}",
                description=item,
                severity="BLOCKER",
                validation_method="evidence",
            )
            for index, item in enumerate(intent.get("success_criteria", []), start=1)
        ]
        rubric_items.extend(
            RubricItem(
                item_id=f"advisory-{index}",
                description=item,
                severity="ADVISORY",
                validation_method="inspection",
            )
            for index, item in enumerate(intent.get("explicit_non_goals", []), start=1)
        )
        if not rubric_items:
            rubric_items.append(
                RubricItem(
                    item_id="blocker-default",
                    description=intent.get(
                        "task_goal",
                        _localized(self.language, "deliver requested behavior", "交付所请求的行为"),
                    ),
                    severity="BLOCKER",
                    validation_method="evidence",
                )
            )
        intent_judge_pack = IntentJudgePack(
            judge_rubric_checklist=rubric_items,
            evidence_collection_requirements=["stdout", "stderr", "api_probe_samples", "basic_test_results"],
        )
        return TestPack(
            intent_version_id=intent.get("intent_version_id", "unknown-intent"),
            contract_test_pack=contract_test_pack,
            intent_judge_pack=intent_judge_pack,
            review_metadata=ReviewMetadata(
                key_design_decisions=[
                    _localized(
                        self.language,
                        "Use the contract test command from testing_strategy",
                        "使用 testing_strategy 中定义的契约测试命令",
                    )
                ],
                main_tradeoffs=[
                    _localized(
                        self.language,
                        "Bias toward executable tests and explicit rubrics",
                        "优先采用可执行测试和显式 rubric",
                    )
                ],
                recommended_review_focus=[
                    _localized(self.language, "coverage threshold", "覆盖率阈值"),
                    _localized(self.language, "rubric severities", "rubric 严重级别"),
                    _localized(self.language, "probe targets", "探针目标"),
                ],
                conflict_with_existing_arch=None,
                change_necessity_explanation=None,
                new_modified_unchanged_markers={"tests": "new"},
            ),
            generated_at=utc_now(),
        )

    def _generate_tests_with_backend(self, context_pack: ContextPack, baseline: TestPack) -> TestPack:
        """Ask the backend to refine the baseline TestPack while preserving the dual validation chain."""
        messages = self._test_messages(context_pack, baseline)
        requested_max_tokens = _rework_token_budget_override(context_pack, 2200)
        completion, llm_payload = self.backend.complete_json(
            messages,
            temperature=0.1,
            max_tokens=requested_max_tokens,
        )
        self._record_llm_call(
            agent_role="tester",
            operation="generate_tests",
            messages=messages,
            completion=completion,
            parsed_payload=llm_payload,
        )
        merged_payload = merge_json_payload(_drop_sha_fields(baseline.to_dict()), _drop_sha_fields(llm_payload))
        try:
            _validate_test_payload_shape(merged_payload)
        except ArtifactShapeError as exc:
            raise _maybe_reclassify_truncated_output(
                exc,
                completion=completion,
                artifact_type="TestPack",
                requested_max_tokens=requested_max_tokens,
            ) from exc
        return from_dict(TestPack, merged_payload)

    def _test_messages(self, context_pack: ContextPack, baseline: TestPack) -> list[dict[str, str]]:
        """Build the role-specific prompt used when refining a TestPack through the backend."""
        rework_instruction = _tester_rework_instruction(context_pack, self.language)
        skill_instruction = _selected_skill_instruction(context_pack, self.language)
        prompt_context = _tester_prompt_context(context_pack)
        _validate_tester_prompt_context(prompt_context)
        return [
            {
                "role": "system",
                "content": (
                    "You are the Tester in an AI development control system. "
                    "Return only a JSON object that refines a TestPack. "
                    "Preserve the dual chain: executable contract tests and independent intent-judge rubric. "
                    f"{rework_instruction} "
                    f"{skill_instruction} "
                    f"{_human_language_instruction(self.language)}"
                ),
            },
            {
                "role": "user",
                "content": (
                    "Refine the baseline TestPack using this ContextPack.\n"
                    "Only return fields that belong to TestPack or its nested objects.\n"
                    "Only use the explicit namespaces provided below. Treat `approved_contract` as the single source of truth.\n"
                    f"{rework_instruction}\n"
                    f"{skill_instruction}\n"
                    f"{_human_language_instruction(self.language)}\n\n"
                    f"TesterPromptContext:\n{_render_payload(_drop_sha_fields(prompt_context))}\n\n"
                    f"Baseline TestPack:\n{_render_payload(_drop_sha_fields(baseline.to_dict()))}"
                ),
            },
        ]

    def provide_recommended_inquiries(self, draft: TestPack) -> list[str]:
        """Suggest the highest-value human review questions for a Tester gate."""
        if self.backend is not None:
            return self._recommended_inquiries_with_backend(draft)
        return [
            _localized(
                self.language,
                "Do the BLOCKER rubric items map 1:1 to success criteria?",
                "BLOCKER 级 rubric 是否与成功标准一一对应？",
            ),
            _localized(
                self.language,
                "Are the health checks pointed at the right probe targets?",
                "健康检查是否指向正确的探针目标？",
            ),
            _localized(
                self.language,
                "Should any evidence requirement be upgraded to an executable test?",
                "是否应把某些证据要求升级为可执行测试？",
            ),
        ]

    def answer_inquiry(self, question: str, draft: TestPack) -> str:
        """Answer one human review question about the current test plan."""
        if self.backend is not None:
            return self._answer_inquiry_with_backend(question, draft)
        return _localized(
            self.language,
            f"Tester view: {len(draft.intent_judge_pack.judge_rubric_checklist)} rubric items generated. Inquiry: {question}",
            f"Tester 视角：当前已生成 {len(draft.intent_judge_pack.judge_rubric_checklist)} 条 rubric。收到的问题：{question}",
        )

    def revise_draft(self, edit_request: str, draft: TestPack) -> TestPack:
        """Apply a lightweight test-plan revision during gate-time human collaboration."""
        if self.backend is not None:
            return self._revise_draft_with_backend(edit_request, draft)
        draft.review_metadata.recommended_review_focus.append(edit_request)
        draft.review_metadata.refresh_sha256()
        draft.refresh_sha256()
        return draft

    def _recommended_inquiries_with_backend(self, draft: TestPack) -> list[str]:
        """Ask the backend for high-value human review questions about the current TestPack."""
        messages = [
            {
                "role": "system",
                "content": (
                    "You are helping a human review a TestPack. "
                    "Return JSON with one key `recommended_inquiries`, containing 3-5 concise review questions. "
                    f"{_human_language_instruction(self.language)}"
                ),
            },
            {
                "role": "user",
                "content": _render_payload(_drop_sha_fields(draft.to_dict())),
            },
        ]
        completion, payload = self.backend.complete_json(messages, temperature=0.1, max_tokens=500)
        self._record_llm_call(
            agent_role="tester",
            operation="provide_recommended_inquiries",
            messages=messages,
            completion=completion,
            parsed_payload=payload,
        )
        inquiries = [str(item).strip() for item in payload.get("recommended_inquiries", []) if str(item).strip()]
        return inquiries[:5] or [
            _localized(
                self.language,
                "Do the BLOCKER rubric items map 1:1 to success criteria?",
                "BLOCKER 级 rubric 是否与成功标准一一对应？",
            ),
            _localized(
                self.language,
                "Are the health checks pointed at the right probe targets?",
                "健康检查是否指向正确的探针目标？",
            ),
            _localized(
                self.language,
                "Should any evidence requirement be upgraded to an executable test?",
                "是否应把某些证据要求升级为可执行测试？",
            ),
        ]

    def _answer_inquiry_with_backend(self, question: str, draft: TestPack) -> str:
        """Ask the backend to answer a human's question about the current TestPack."""
        messages = [
            {
                "role": "system",
                "content": (
                    "You are the Tester explaining a TestPack to a human reviewer. "
                    "Answer concisely and stay within validation-design scope. "
                    f"{_human_language_instruction(self.language)}"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Question:\n{question}\n\n"
                    f"TestPack:\n{_render_payload(_drop_sha_fields(draft.to_dict()))}"
                ),
            },
        ]
        completion = self.backend.complete_text(messages, temperature=0.1, max_tokens=700)
        self._record_llm_call(
            agent_role="tester",
            operation="answer_inquiry",
            messages=messages,
            completion=completion,
            parsed_payload=None,
        )
        return completion.content

    def _revise_draft_with_backend(self, edit_request: str, draft: TestPack) -> TestPack:
        """Ask the backend to revise the TestPack in response to human feedback."""
        messages = [
            {
                "role": "system",
                "content": (
                    "You are revising a TestPack after human feedback. "
                    "Return only a JSON object containing the revised TestPack fields. "
                    f"{_human_language_instruction(self.language)}"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Edit request:\n{edit_request}\n\n"
                    f"Current TestPack:\n{_render_payload(_drop_sha_fields(draft.to_dict()))}"
                ),
            },
        ]
        completion, payload = self.backend.complete_json(messages, temperature=0.1, max_tokens=1800)
        self._record_llm_call(
            agent_role="tester",
            operation="revise_draft",
            messages=messages,
            completion=completion,
            parsed_payload=payload,
        )
        merged_payload = merge_json_payload(_drop_sha_fields(draft.to_dict()), _drop_sha_fields(payload))
        return from_dict(TestPack, merged_payload)


class Executor(LLMTracingMixin):
    """Generate MergeCandidates without mutating the canonical workspace.

    Executor is intentionally constrained to proposal generation. Only Promotion may
    apply these changes to the canonical workspace.
    """

    def __init__(
        self,
        canonical_workspace: str | Path,
        backend: ChatCompletionBackend | None = None,
        *,
        language: str = "en",
    ) -> None:
        """Bind the Executor to canonical baseline state, backend, and human-language mode."""
        super().__init__()
        self.canonical_workspace = Path(canonical_workspace)
        self.backend = backend
        self.language = language
        self._last_generation_metadata: ExecutorGenerationMetadata | None = None

    def generate_implementation(self, context_pack: ContextPack) -> MergeCandidate:
        """Generate a fresh implementation proposal from the approved contract and tests."""
        baseline = self._build_merge_candidate_from_context(context_pack)
        if self.backend is None:
            self._last_generation_metadata = ExecutorGenerationMetadata(
                blueprint=self._build_blueprint_from_merge_candidate(baseline).to_dict(),
                file_patch_plans=[item.to_dict() for item in self._deterministic_patch_plans_from_candidate(baseline)],
                patch_protocol_records=[],
                file_generation_report=self._deterministic_generation_reports_from_candidate(baseline),
                candidate_summary={
                    "entry_point": baseline.entry_point,
                    "run_command": baseline.run_command,
                    "change_summary": baseline.change_summary,
                    "changed_file_count": len(baseline.changed_files),
                },
            )
            return baseline
        return self._generate_implementation_with_backend(context_pack, baseline, validator_feedback=None)

    def continue_implementation(
        self,
        context_pack: ContextPack,
        checkpoint_payload: dict[str, Any],
        *,
        validator_feedback: ValidatorReport | None,
    ) -> MergeCandidate:
        """Resume a previously truncated per-file patch stream from a persisted checkpoint."""
        if self.backend is None:
            raise ValueError("Executor continuation requires an LLM backend")
        return self._continue_implementation_with_backend(
            context_pack,
            checkpoint_payload,
            validator_feedback=validator_feedback,
        )

    def _build_merge_candidate_from_context(self, context_pack: ContextPack) -> MergeCandidate:
        """Build the baseline deterministic MergeCandidate from the approved upstream artifacts."""
        contract = _selected_contract_pack(context_pack)
        intent = _selected(context_pack, "intent_version_summary", {})
        test_pack = _selected(context_pack, "test_pack", {})
        service_name = contract.get("interface_constraints", {}).get("service_name", "generated_app")
        base_revision = self._base_revision()
        base_tree_fingerprint = self._tree_fingerprint()
        task_goal = intent.get("task_goal", "generated implementation")
        application_content = "\n".join(
            [
                f'"""Autogenerated implementation for {service_name}."""',
                "",
                "def main() -> str:",
                f"    return {task_goal!r}",
                "",
                "if __name__ == '__main__':",
                "    print(main())",
            ]
        )
        test_file_paths = test_pack.get("contract_test_pack", {}).get("test_files", [f"tests/test_{service_name}.py"])
        changed_files = [
            ChangedFile(
                path="src/__init__.py",
                operation="add",
                content='"""Generated runtime package."""\n',
                diff=None,
            ),
            ChangedFile(
                path=f"src/{service_name}.py",
                operation="add",
                content=application_content + "\n",
                diff=None,
            ),
        ]
        for test_file_path in test_file_paths:
            test_content = "\n".join(
                [
                    f'"""Generated tests for {service_name}."""',
                    "",
                    f"from src.{service_name} import main",
                    "",
                    "def test_main_returns_task_goal() -> None:",
                    f"    assert main() == {task_goal!r}",
                ]
            )
            changed_files.append(
                ChangedFile(
                    path=test_file_path,
                    operation="add",
                    content=test_content + "\n",
                    diff=None,
                )
            )
        return MergeCandidate(
            intent_version_id=intent.get("intent_version_id", "unknown-intent"),
            base_revision=base_revision,
            base_tree_fingerprint=base_tree_fingerprint,
            changed_files=changed_files,
            change_summary=f"Generate implementation scaffold for {service_name}",
            entry_point=f"src/{service_name}.py",
            run_command=f"python src/{service_name}.py",
            contract_version_ref="contract_pack.json",
            generated_at=utc_now(),
        )

    def _build_blueprint_from_merge_candidate(self, baseline: MergeCandidate) -> ImplementationBlueprint:
        """Project a baseline MergeCandidate into a smaller file-plan blueprint.

        This mirrors the reference pattern used by tool-driven coding systems: first
        decide a small set of file operations, then generate each file in isolation
        instead of forcing one large JSON payload to carry every file body at once.
        """
        return ImplementationBlueprint(
            intent_version_id=baseline.intent_version_id,
            change_summary=baseline.change_summary,
            entry_point=baseline.entry_point,
            run_command=baseline.run_command,
            changed_file_plans=[
                ChangedFilePlan(
                    path=changed_file.path,
                    operation=changed_file.operation,
                    purpose=self._planned_file_purpose(changed_file.path),
                    content_guidance=self._baseline_content_guidance(changed_file.path),
                )
                for changed_file in baseline.changed_files
            ],
            contract_version_ref=baseline.contract_version_ref,
            generated_at=utc_now(),
        )

    def _planned_file_purpose(self, path: str) -> str:
        """Describe why one file exists so per-file generation stays narrow and auditable."""
        if path == "src/__init__.py":
            return "Package marker for generated runtime code."
        if path.startswith("src/"):
            return "Implementation entrypoint or supporting source module."
        if path.startswith("tests/"):
            return "Executable contract test file."
        return "Generated project file."

    def _baseline_content_guidance(self, path: str) -> list[str]:
        """Return deterministic file-shape hints used when the model plans file generation."""
        if path == "src/__init__.py":
            return ["Keep the file minimal.", "Do not add runtime logic to __init__.py."]
        if path.startswith("src/"):
            return [
                "Keep implementation minimal and aligned with the approved contract.",
                "Only import third-party runtime packages declared in dependency_requirements.",
            ]
        if path.startswith("tests/"):
            return [
                "Follow the approved testing_strategy and contract_test_pack.",
                "Only import third-party test packages declared in testing_strategy.test_dependencies.",
            ]
        return ["Keep the file focused on the approved contract."]

    def revise_implementation(self, feedback: ValidatorReport, context_pack: ContextPack) -> MergeCandidate:
        """Regenerate the implementation while incorporating validator-supplied rework guidance."""
        if self.backend is not None:
            baseline = self._build_merge_candidate_from_context(context_pack)
            return self._generate_implementation_with_backend(context_pack, baseline, validator_feedback=feedback)
        candidate = self.generate_implementation(context_pack)
        note = feedback.suggested_rework or "validator feedback"
        candidate.changed_files[0].content += f"# revision note: {note}\n"
        candidate.changed_files[0].refresh_sha256()
        candidate.change_summary = f"{candidate.change_summary}; revised for feedback"
        candidate.refresh_sha256()
        return candidate

    def _deterministic_patch_plans_from_candidate(
        self,
        candidate: MergeCandidate,
    ) -> list[ChangedFilePatchPlan]:
        """Translate the deterministic fallback candidate into explicit patch-plan metadata."""
        patch_plans: list[ChangedFilePatchPlan] = []
        for changed_file in candidate.changed_files:
            purpose = (
                "Package marker for generated runtime files."
                if changed_file.path == "src/__init__.py"
                else "Primary implementation module."
                if changed_file.path.startswith("src/")
                else "Executable contract tests."
                if changed_file.path.startswith("tests/")
                else "Generated file."
            )
            if changed_file.operation == "delete" or changed_file.content is None:
                patch_plans.append(
                    ChangedFilePatchPlan(
                        path=changed_file.path,
                        operation=changed_file.operation,
                        purpose=purpose,
                        patches=[],
                        final_assertions=["Matches deterministic fallback delete operation."],
                    )
                )
                continue
            patch_plans.append(
                ChangedFilePatchPlan(
                    path=changed_file.path,
                    operation=changed_file.operation,
                    purpose=purpose,
                    patches=[
                        FilePatch(
                            patch_id=f"{changed_file.path}:replace_entire",
                            patch_type="replace_entire",
                            target_snippet="",
                            new_snippet=changed_file.content,
                            replace_all=False,
                            rationale="Deterministic fallback synthesized the full file without LLM patch planning.",
                        )
                    ],
                    final_assertions=["Matches the deterministic fallback MergeCandidate."],
                )
            )
        return patch_plans

    def _deterministic_generation_reports_from_candidate(
        self,
        candidate: MergeCandidate,
    ) -> list[GeneratedFileReport]:
        """Emit generation telemetry for the deterministic fallback path."""
        reports: list[GeneratedFileReport] = []
        for changed_file in candidate.changed_files:
            reports.append(
                GeneratedFileReport(
                    path=changed_file.path,
                    operation=changed_file.operation,
                    attempts=[],
                    final_status="deterministic_fallback",
                    issue_count=0,
                    patch_count=0 if changed_file.operation == "delete" or changed_file.content is None else 1,
                )
            )
        return reports

    def _generate_implementation_with_backend(
        self,
        context_pack: ContextPack,
        baseline: MergeCandidate,
        *,
        validator_feedback: ValidatorReport | None,
    ) -> MergeCandidate:
        """Ask the backend to refine implementation in two stages without writing canonical state.

        Stage 1 produces a compact `ImplementationBlueprint`.
        Stage 2 generates each file body independently.

        This avoids the previous failure mode where one large JSON response had to carry
        every file body and frequently truncated or timed out in the transport layer.
        """
        blueprint = self._generate_implementation_blueprint(
            context_pack,
            baseline,
            validator_feedback=validator_feedback,
        )
        changed_files, file_patch_plans, patch_protocol_records, file_generation_report = (
            self._generate_changed_files_from_blueprint(
            context_pack,
            baseline,
            blueprint,
            validator_feedback=validator_feedback,
            )
        )
        candidate = MergeCandidate(
            intent_version_id=baseline.intent_version_id,
            base_revision=baseline.base_revision,
            base_tree_fingerprint=baseline.base_tree_fingerprint,
            changed_files=changed_files,
            change_summary=blueprint.change_summary,
            entry_point=blueprint.entry_point,
            run_command=blueprint.run_command,
            contract_version_ref=baseline.contract_version_ref,
            generated_at=utc_now(),
        )
        candidate.refresh_sha256()
        self._last_generation_metadata = ExecutorGenerationMetadata(
            blueprint=blueprint.to_dict(),
            file_patch_plans=[item.to_dict() for item in file_patch_plans],
            patch_protocol_records=patch_protocol_records,
            file_generation_report=file_generation_report,
            candidate_summary={
                "entry_point": candidate.entry_point,
                "run_command": candidate.run_command,
                "change_summary": candidate.change_summary,
                "changed_file_count": len(candidate.changed_files),
            },
        )
        return candidate

    def _continue_implementation_with_backend(
        self,
        context_pack: ContextPack,
        checkpoint_payload: dict[str, Any],
        *,
        validator_feedback: ValidatorReport | None,
    ) -> MergeCandidate:
        """Resume implementation generation from an executor continuation checkpoint."""
        try:
            checkpoint_payload = validate_executor_continuation_checkpoint_payload(checkpoint_payload)
        except ValidationError as exc:
            raise RuntimeError(
                "executor continuation checkpoint is invalid; expected validated fields "
                "`approved_contract_ref`, `approved_test_pack_ref`, `generation_id`, "
                "`baseline`, `blueprint`, `pending_file`, and `pending_plan_index` before resume"
            ) from exc

        baseline = from_dict(MergeCandidate, checkpoint_payload["baseline"])
        blueprint = from_dict(ImplementationBlueprint, checkpoint_payload["blueprint"])
        changed_files = [from_dict(ChangedFile, item) for item in checkpoint_payload.get("completed_changed_files", [])]
        file_patch_plans = [
            from_dict(ChangedFilePatchPlan, item)
            for item in checkpoint_payload.get("completed_patch_plans", [])
        ]
        patch_protocol_records = list(checkpoint_payload.get("patch_protocol_records") or [])
        file_generation_report = [
            _generated_file_report_from_payload(item)
            for item in checkpoint_payload.get("file_generation_report", [])
        ]

        pending_state = dict(checkpoint_payload["pending_file"])
        pending_plan_index = int(checkpoint_payload["pending_plan_index"])
        prompt_context = _executor_prompt_context(context_pack)
        _validate_executor_prompt_context(prompt_context)
        approved_contract_ref = str(prompt_context["approved_contract_ref"])
        approved_test_pack_ref = str(prompt_context["approved_test_pack_ref"])
        if checkpoint_payload["approved_contract_ref"] != approved_contract_ref:
            raise RuntimeError(
                "executor continuation checkpoint contract ref drift detected; refusing to resume with a stale contract binding"
            )
        if checkpoint_payload["approved_test_pack_ref"] != approved_test_pack_ref:
            raise RuntimeError(
                "executor continuation checkpoint test pack ref drift detected; refusing to resume with a stale test-pack binding"
            )
        expected_generation_id = _executor_generation_id(
            approved_contract_ref=approved_contract_ref,
            approved_test_pack_ref=approved_test_pack_ref,
            blueprint=blueprint,
            pending_plan_index=pending_plan_index,
        )
        if checkpoint_payload["generation_id"] != expected_generation_id:
            raise RuntimeError(
                "executor continuation generation anchor mismatch detected; refusing to resume from a drifted checkpoint"
            )
        contract_summary = _selected_contract_pack(context_pack)
        validation_contract = PythonFileContract.from_generation_inputs(
            contract_summary=contract_summary,
            blueprint_paths=[plan.path for plan in blueprint.changed_file_plans if plan.operation != "delete"],
            baseline_paths=[item.path for item in baseline.changed_files if item.operation != "delete"],
            language=self.language,
        )

        changed_file, patch_plan, protocol_records, file_report = self._generate_single_changed_file_from_state(
            context_pack,
            pending_state,
            validator_feedback=validator_feedback,
            validation_contract=validation_contract,
        )
        changed_files.append(changed_file)
        file_patch_plans.append(patch_plan)
        patch_protocol_records.extend(protocol_records)
        file_generation_report.append(file_report)

        resumed = self._continue_remaining_blueprint_files(
            context_pack,
            baseline,
            blueprint,
            start_index=pending_plan_index + 1,
            validator_feedback=validator_feedback,
            validation_contract=validation_contract,
        )
        changed_files.extend(resumed[0])
        file_patch_plans.extend(resumed[1])
        patch_protocol_records.extend(resumed[2])
        file_generation_report.extend(resumed[3])

        candidate = MergeCandidate(
            intent_version_id=baseline.intent_version_id,
            base_revision=baseline.base_revision,
            base_tree_fingerprint=baseline.base_tree_fingerprint,
            changed_files=changed_files,
            change_summary=blueprint.change_summary,
            entry_point=blueprint.entry_point,
            run_command=blueprint.run_command,
            contract_version_ref=baseline.contract_version_ref,
            generated_at=utc_now(),
        )
        candidate.refresh_sha256()
        self._last_generation_metadata = ExecutorGenerationMetadata(
            blueprint=blueprint.to_dict(),
            file_patch_plans=[item.to_dict() for item in file_patch_plans],
            patch_protocol_records=patch_protocol_records,
            file_generation_report=file_generation_report,
            candidate_summary={
                "entry_point": candidate.entry_point,
                "run_command": candidate.run_command,
                "change_summary": candidate.change_summary,
                "changed_file_count": len(candidate.changed_files),
            },
        )
        return candidate

    def _generate_single_changed_file_from_state(
        self,
        context_pack: ContextPack,
        state: dict[str, Any],
        *,
        validator_feedback: ValidatorReport | None,
        validation_contract: PythonFileContract,
    ) -> tuple[ChangedFile, ChangedFilePatchPlan, list[dict[str, Any]], GeneratedFileReport]:
        """Dispatch one persisted file-generation state through the streaming continuation path."""
        return self._generate_single_changed_file_from_state_streaming(
            context_pack,
            state,
            validator_feedback=validator_feedback,
            validation_contract=validation_contract,
        )

    def _generate_implementation_blueprint(
        self,
        context_pack: ContextPack,
        baseline: MergeCandidate,
        *,
        validator_feedback: ValidatorReport | None,
    ) -> ImplementationBlueprint:
        """Generate a compact file-plan blueprint before synthesizing full file bodies."""
        baseline_blueprint = self._build_blueprint_from_merge_candidate(baseline)
        requested_max_tokens = _rework_token_budget_override(context_pack, 3200)
        partial_payload: dict[str, Any] | None = None
        for attempt_index in range(1, 3):
            messages = self._implementation_blueprint_messages(
                context_pack,
                baseline_blueprint,
                validator_feedback=validator_feedback,
                previous_partial_payload=partial_payload,
                attempt_index=attempt_index,
            )
            completion, payload = self.backend.complete_json(
                messages,
                temperature=0.1,
                max_tokens=requested_max_tokens if attempt_index == 1 else min(4096, requested_max_tokens + 512),
            )
            self._record_llm_call(
                agent_role="executor",
                operation=(
                    "continue_implementation_blueprint"
                    if partial_payload is not None
                    else "revise_implementation_blueprint"
                    if validator_feedback is not None
                    else "generate_implementation_blueprint"
                ),
                messages=messages,
                completion=completion,
                parsed_payload=payload,
            )
            merged_source = merge_json_payload(
                _drop_sha_fields(baseline_blueprint.to_dict()),
                _drop_sha_fields(partial_payload or {}),
            )
            merged_payload = merge_json_payload(
                merged_source,
                _drop_sha_fields(payload),
            )
            try:
                _validate_blueprint_payload_shape(merged_payload)
            except ArtifactShapeError as exc:
                reclassified = _maybe_reclassify_truncated_output(
                    exc,
                    completion=completion,
                    artifact_type="ImplementationBlueprint",
                    requested_max_tokens=requested_max_tokens,
                )
                if isinstance(reclassified, TruncatedStructuredOutputError) and attempt_index < 2:
                    partial_payload = merged_payload
                    continue
                raise reclassified from exc
            blueprint = from_dict(ImplementationBlueprint, merged_payload)
            return self._normalize_blueprint(blueprint, baseline_blueprint, context_pack)
        raise RuntimeError("implementation blueprint generation exhausted local truncation recovery")

    def _implementation_blueprint_messages(
        self,
        context_pack: ContextPack,
        baseline_blueprint: ImplementationBlueprint,
        *,
        validator_feedback: ValidatorReport | None,
        previous_partial_payload: dict[str, Any] | None,
        attempt_index: int,
    ) -> list[dict[str, str]]:
        """Build the prompt that asks the backend for file-level planning only."""
        rework_instruction = _executor_rework_instruction(context_pack, self.language)
        skill_instruction = _selected_skill_instruction(context_pack, self.language)
        prompt_context = _executor_prompt_context(context_pack)
        _validate_executor_prompt_context(prompt_context)
        feedback_text = (
            _render_payload(_drop_sha_fields(validator_feedback.to_dict()))
            if validator_feedback is not None
            else "null"
        )
        partial_payload_text = (
            _render_payload(_drop_sha_fields(previous_partial_payload))
            if previous_partial_payload is not None
            else "null"
        )
        continuation_instruction = (
            "The previous blueprint attempt appears to have been truncated. Complete the same ImplementationBlueprint and preserve already-correct file plans.\n"
            if previous_partial_payload is not None
            else ""
        )
        return [
            {
                "role": "system",
                "content": (
                    "You are the Executor in an AI development control system. "
                    "Return only a JSON object that refines an ImplementationBlueprint. "
                    "Do not inline full file contents. Plan only metadata, file paths, and concise content guidance. "
                    "Keep the file set minimal, stay inside src/ or tests/, and respect approved contract and test artifacts. "
                    f"{_human_language_instruction(self.language)} "
                    f"{rework_instruction} "
                    f"{skill_instruction}"
                ),
            },
            {
                "role": "user",
                "content": (
                    "Refine the baseline ImplementationBlueprint using this ContextPack.\n"
                    f"Attempt index: {attempt_index}\n"
                    "Only return ImplementationBlueprint fields or nested ChangedFilePlan objects.\n"
                    "Do not return full file contents.\n"
                    "Source files may only rely on ContractPack.dependency_requirements.\n"
                    "Test files may additionally rely on ContractPack.testing_strategy.test_dependencies.\n"
                    "Only use the explicit namespaces provided below. Treat `approved_contract` and `approved_test_pack` as the only approved upstream artifacts.\n"
                    f"{continuation_instruction}"
                    f"{rework_instruction}\n"
                    f"{skill_instruction}\n"
                    f"{_human_language_instruction(self.language)}\n\n"
                    f"ExecutorPromptContext:\n{_render_payload(_drop_sha_fields(prompt_context))}\n\n"
                    f"Validator feedback:\n{feedback_text}\n\n"
                    f"Previous partial ImplementationBlueprint payload:\n{partial_payload_text}\n\n"
                    f"Baseline ImplementationBlueprint:\n{_render_payload(_drop_sha_fields(baseline_blueprint.to_dict()))}"
                ),
            },
        ]

    def _normalize_blueprint(
        self,
        blueprint: ImplementationBlueprint,
        baseline_blueprint: ImplementationBlueprint,
        context_pack: ContextPack,
    ) -> ImplementationBlueprint:
        """Repair missing mandatory file plans so later stages keep the MergeCandidate contract."""
        allowed_operations = {"add", "modify", "delete"}
        baseline_map = {plan.path: plan for plan in baseline_blueprint.changed_file_plans}
        normalized: dict[str, ChangedFilePlan] = {}
        for plan in blueprint.changed_file_plans:
            if not (plan.path.startswith("src/") or plan.path.startswith("tests/")):
                continue
            fallback = baseline_map.get(plan.path)
            operation = plan.operation if plan.operation in allowed_operations else (fallback.operation if fallback else "add")
            normalized[plan.path] = ChangedFilePlan(
                path=plan.path,
                operation=operation,
                purpose=plan.purpose or (fallback.purpose if fallback else self._planned_file_purpose(plan.path)),
                content_guidance=list(plan.content_guidance or (fallback.content_guidance if fallback else [])),
            )

        blueprint.change_summary = blueprint.change_summary or baseline_blueprint.change_summary
        blueprint.entry_point = (
            blueprint.entry_point
            if blueprint.entry_point.startswith("src/")
            else baseline_blueprint.entry_point
        )
        blueprint.run_command = blueprint.run_command or baseline_blueprint.run_command

        required_paths = {baseline_blueprint.entry_point}
        test_pack = _selected(context_pack, "test_pack", {})
        contract_tests = test_pack.get("contract_test_pack", {})
        required_paths.update(contract_tests.get("test_files", []))
        if any(path.startswith("src/") and path.endswith(".py") for path in normalized):
            required_paths.add("src/__init__.py")

        for required_path in required_paths:
            if required_path not in normalized and required_path in baseline_map:
                normalized[required_path] = baseline_map[required_path]

        blueprint.changed_file_plans = list(
            sorted(
                normalized.values(),
                key=lambda plan: (0 if plan.path.startswith("src/") else 1, plan.path),
            )
        )
        blueprint.refresh_sha256()
        return blueprint

    def _generate_changed_files_from_blueprint(
        self,
        context_pack: ContextPack,
        baseline: MergeCandidate,
        blueprint: ImplementationBlueprint,
        *,
        validator_feedback: ValidatorReport | None,
    ) -> tuple[list[ChangedFile], list[ChangedFilePatchPlan], list[dict[str, Any]], list[GeneratedFileReport]]:
        """Generate each ChangedFile independently and keep per-file patch telemetry."""
        baseline_map = {changed_file.path: changed_file for changed_file in baseline.changed_files}
        file_count = max(1, len(blueprint.changed_file_plans))
        total_budget = _rework_token_budget_override(context_pack, 3200)
        contract_summary = _selected_contract_pack(context_pack)
        prompt_context = _executor_prompt_context(context_pack)
        _validate_executor_prompt_context(prompt_context)
        approved_contract_ref = str(prompt_context["approved_contract_ref"])
        approved_test_pack_ref = str(prompt_context["approved_test_pack_ref"])
        validation_contract = PythonFileContract.from_generation_inputs(
            contract_summary=contract_summary,
            blueprint_paths=[plan.path for plan in blueprint.changed_file_plans if plan.operation != "delete"],
            baseline_paths=[item.path for item in baseline.changed_files if item.operation != "delete"],
            language=self.language,
        )
        generated: list[ChangedFile] = []
        patch_plans: list[ChangedFilePatchPlan] = []
        patch_protocol_records: list[dict[str, Any]] = []
        report: list[GeneratedFileReport] = []
        for plan_index, plan in enumerate(blueprint.changed_file_plans):
            baseline_file = baseline_map.get(plan.path)
            if plan.operation == "delete":
                generated.append(
                    ChangedFile(
                        path=plan.path,
                        operation="delete",
                        content=None,
                        diff=None,
                    )
                )
                patch_plans.append(
                    ChangedFilePatchPlan(
                        path=plan.path,
                        operation=plan.operation,
                        purpose=plan.purpose,
                        patches=[],
                        final_assertions=list(plan.content_guidance),
                    )
                )
                report.append(
                    GeneratedFileReport(
                        path=plan.path,
                        operation=plan.operation,
                        attempts=[],
                        final_status="deleted",
                        issue_count=0,
                    )
                )
                continue
            if plan.path == "src/__init__.py" and baseline_file is not None and baseline_file.content:
                changed_file = ChangedFile(
                    path=plan.path,
                    operation=plan.operation,
                    content=baseline_file.content,
                    diff=None,
                )
                changed_file.refresh_sha256()
                generated.append(changed_file)
                report.append(
                    GeneratedFileReport(
                        path=plan.path,
                        operation=plan.operation,
                        attempts=[],
                        final_status="reused_baseline",
                        issue_count=0,
                    )
                )
                continue
            try:
                changed_file, patch_plan, protocol_records, file_report = self._generate_single_changed_file(
                    context_pack,
                    plan,
                    baseline_file=baseline_file,
                    validator_feedback=validator_feedback,
                    file_count=file_count,
                    total_budget=total_budget,
                    validation_contract=validation_contract,
                )
            except ExecutorContinuationRequired as exc:
                checkpoint_payload = dict(exc.checkpoint_payload)
                checkpoint_payload.update(
                    {
                        "kind": "executor_continuation",
                        "approved_contract_ref": approved_contract_ref,
                        "approved_test_pack_ref": approved_test_pack_ref,
                        "generation_id": _executor_generation_id(
                            approved_contract_ref=approved_contract_ref,
                            approved_test_pack_ref=approved_test_pack_ref,
                            blueprint=blueprint,
                            pending_plan_index=plan_index,
                        ),
                        "baseline": _drop_sha_fields(baseline.to_dict()),
                        "blueprint": _drop_sha_fields(blueprint.to_dict()),
                        "pending_plan_index": plan_index,
                        "completed_changed_files": [_drop_sha_fields(item.to_dict()) for item in generated],
                        "completed_patch_plans": [_drop_sha_fields(item.to_dict()) for item in patch_plans],
                        "patch_protocol_records": list(patch_protocol_records),
                        "file_generation_report": [item.to_dict() for item in report],
                    }
                )
                raise ExecutorContinuationRequired(
                    checkpoint_payload=checkpoint_payload,
                    path=exc.path,
                    attempt_index=exc.attempt_index,
                    continuation_count=exc.continuation_count,
                    requested_max_tokens=exc.requested_max_tokens,
                    output_tokens=exc.output_tokens,
                    finish_reason=exc.finish_reason,
                    detail=exc.detail,
                ) from exc
            generated.append(changed_file)
            patch_plans.append(patch_plan)
            patch_protocol_records.extend(protocol_records)
            report.append(file_report)
        return generated, patch_plans, patch_protocol_records, report

    def _continue_remaining_blueprint_files(
        self,
        context_pack: ContextPack,
        baseline: MergeCandidate,
        blueprint: ImplementationBlueprint,
        *,
        start_index: int,
        validator_feedback: ValidatorReport | None,
        validation_contract: PythonFileContract,
    ) -> tuple[list[ChangedFile], list[ChangedFilePatchPlan], list[dict[str, Any]], list[GeneratedFileReport]]:
        """Resume blueprint materialization from one arbitrary file-plan index."""
        baseline_map = {changed_file.path: changed_file for changed_file in baseline.changed_files}
        file_count = max(1, len(blueprint.changed_file_plans))
        total_budget = _rework_token_budget_override(context_pack, 3200)
        prompt_context = _executor_prompt_context(context_pack)
        _validate_executor_prompt_context(prompt_context)
        approved_contract_ref = str(prompt_context["approved_contract_ref"])
        approved_test_pack_ref = str(prompt_context["approved_test_pack_ref"])
        generated: list[ChangedFile] = []
        patch_plans: list[ChangedFilePatchPlan] = []
        patch_protocol_records: list[dict[str, Any]] = []
        report: list[GeneratedFileReport] = []

        for relative_index, plan in enumerate(blueprint.changed_file_plans[start_index:], start=start_index):
            baseline_file = baseline_map.get(plan.path)
            if plan.operation == "delete":
                generated.append(
                    ChangedFile(
                        path=plan.path,
                        operation="delete",
                        content=None,
                        diff=None,
                    )
                )
                patch_plans.append(
                    ChangedFilePatchPlan(
                        path=plan.path,
                        operation=plan.operation,
                        purpose=plan.purpose,
                        patches=[],
                        final_assertions=list(plan.content_guidance),
                    )
                )
                report.append(
                    GeneratedFileReport(
                        path=plan.path,
                        operation=plan.operation,
                        attempts=[],
                        final_status="deleted",
                        issue_count=0,
                    )
                )
                continue
            if plan.path == "src/__init__.py" and baseline_file is not None and baseline_file.content:
                changed_file = ChangedFile(
                    path=plan.path,
                    operation=plan.operation,
                    content=baseline_file.content,
                    diff=None,
                )
                changed_file.refresh_sha256()
                generated.append(changed_file)
                report.append(
                    GeneratedFileReport(
                        path=plan.path,
                        operation=plan.operation,
                        attempts=[],
                        final_status="reused_baseline",
                        issue_count=0,
                    )
                )
                continue
            try:
                changed_file, patch_plan, protocol_records, file_report = self._generate_single_changed_file(
                    context_pack,
                    plan,
                    baseline_file=baseline_file,
                    validator_feedback=validator_feedback,
                    file_count=file_count,
                    total_budget=total_budget,
                    validation_contract=validation_contract,
                )
            except ExecutorContinuationRequired as exc:
                checkpoint_payload = dict(exc.checkpoint_payload)
                checkpoint_payload.update(
                    {
                        "kind": "executor_continuation",
                        "approved_contract_ref": approved_contract_ref,
                        "approved_test_pack_ref": approved_test_pack_ref,
                        "generation_id": _executor_generation_id(
                            approved_contract_ref=approved_contract_ref,
                            approved_test_pack_ref=approved_test_pack_ref,
                            blueprint=blueprint,
                            pending_plan_index=relative_index,
                        ),
                        "baseline": _drop_sha_fields(baseline.to_dict()),
                        "blueprint": _drop_sha_fields(blueprint.to_dict()),
                        "pending_plan_index": relative_index,
                        "completed_changed_files": [_drop_sha_fields(item.to_dict()) for item in generated],
                        "completed_patch_plans": [_drop_sha_fields(item.to_dict()) for item in patch_plans],
                        "patch_protocol_records": list(patch_protocol_records),
                        "file_generation_report": [item.to_dict() for item in report],
                    }
                )
                raise ExecutorContinuationRequired(
                    checkpoint_payload=checkpoint_payload,
                    path=exc.path,
                    attempt_index=exc.attempt_index,
                    continuation_count=exc.continuation_count,
                    requested_max_tokens=exc.requested_max_tokens,
                    output_tokens=exc.output_tokens,
                    finish_reason=exc.finish_reason,
                    detail=exc.detail,
                ) from exc
            generated.append(changed_file)
            patch_plans.append(patch_plan)
            patch_protocol_records.extend(protocol_records)
            report.append(file_report)
        return generated, patch_plans, patch_protocol_records, report

    def _generate_single_changed_file(
        self,
        context_pack: ContextPack,
        plan: ChangedFilePlan,
        *,
        baseline_file: ChangedFile | None,
        validator_feedback: ValidatorReport | None,
        file_count: int,
        total_budget: int,
        validation_contract: PythonFileContract,
    ) -> tuple[ChangedFile, ChangedFilePatchPlan, list[dict[str, Any]], GeneratedFileReport]:
        """Generate one file through the required XML-tagged RFC6902 stream protocol."""
        try:
            return self._generate_single_changed_file_streaming(
                context_pack,
                plan,
                baseline_file=baseline_file,
                validator_feedback=validator_feedback,
                file_count=file_count,
                total_budget=total_budget,
                validation_contract=validation_contract,
            )
        except _LegacyPatchProtocolFallback as exc:
            raise RuntimeError(
                "executor patch stream protocol did not trigger; refusing to fall back to the legacy "
                "single-object ChangedFilePatchPlan path"
            ) from exc

    def _new_single_file_generation_state(
        self,
        plan: ChangedFilePlan,
        *,
        baseline_file: ChangedFile | None,
        baseline_content: str,
        file_count: int,
        total_budget: int,
    ) -> dict[str, Any]:
        """Create the persisted state payload for one XML-tagged per-file patch generation."""
        baseline_patch_plan = ChangedFilePatchPlan(
            path=plan.path,
            operation=plan.operation,
            purpose=plan.purpose,
            patches=[],
            final_assertions=list(plan.content_guidance),
        )
        return {
            "plan": _drop_sha_fields(plan.to_dict()),
            "baseline_file": _drop_sha_fields(baseline_file.to_dict()) if baseline_file is not None else None,
            "baseline_content": baseline_content,
            "file_count": file_count,
            "total_budget": total_budget,
            "attempt_index": 1,
            "attempt_reports": [],
            "patch_protocol_records": [],
            "previous_content": None,
            "previous_issues": [],
            "patch_document": _drop_sha_fields(baseline_patch_plan.to_dict()),
            "stream_state": initial_xml_tagged_operation_stream_state().to_dict(),
            "applied_operations": [],
            "continuation_count": 0,
            "requested_max_tokens": None,
        }

    def _generate_single_changed_file_streaming(
        self,
        context_pack: ContextPack,
        plan: ChangedFilePlan,
        *,
        baseline_file: ChangedFile | None,
        validator_feedback: ValidatorReport | None,
        file_count: int,
        total_budget: int,
        validation_contract: PythonFileContract,
    ) -> tuple[ChangedFile, ChangedFilePatchPlan, list[dict[str, Any]], GeneratedFileReport]:
        """Generate one file through the XML-tagged RFC6902 stream protocol."""
        state = self._new_single_file_generation_state(
            plan,
            baseline_file=baseline_file,
            baseline_content=self._baseline_content_for_patch(plan.path, baseline_file),
            file_count=file_count,
            total_budget=total_budget,
        )
        return self._generate_single_changed_file_from_state_streaming(
            context_pack,
            state,
            validator_feedback=validator_feedback,
            validation_contract=validation_contract,
        )

    def _generate_single_changed_file_from_state_streaming(
        self,
        context_pack: ContextPack,
        state: dict[str, Any],
        *,
        validator_feedback: ValidatorReport | None,
        validation_contract: PythonFileContract,
    ) -> tuple[ChangedFile, ChangedFilePatchPlan, list[dict[str, Any]], GeneratedFileReport]:
        """Resume or complete one streaming XML-tagged RFC6902 file-generation state machine."""
        max_attempts = 3
        max_continuations = 3
        plan = from_dict(ChangedFilePlan, state["plan"])
        baseline_file_payload = state.get("baseline_file")
        baseline_file = None if baseline_file_payload is None else from_dict(ChangedFile, baseline_file_payload)
        baseline_content = str(state.get("baseline_content", ""))
        file_count = int(state.get("file_count", 1) or 1)
        total_budget = int(state.get("total_budget", 3200) or 3200)
        attempt_index = int(state.get("attempt_index", 1) or 1)
        attempt_reports = [
            _generated_file_attempt_from_payload(item)
            for item in state.get("attempt_reports", [])
        ]
        patch_protocol_records = list(state.get("patch_protocol_records") or [])
        previous_content = state.get("previous_content")
        previous_issues = list(state.get("previous_issues") or [])
        patch_document = deepcopy(state.get("patch_document") or {})
        stream_state = XmlTaggedOperationStreamState.from_dict(state.get("stream_state"))
        applied_operations = list(state.get("applied_operations") or [])
        continuation_count = int(state.get("continuation_count", 0) or 0)
        requested_max_tokens = state.get("requested_max_tokens")

        while attempt_index <= max_attempts:
            if requested_max_tokens is None:
                requested_max_tokens = self._single_file_retry_max_tokens(
                    self._single_file_max_tokens(plan, file_count=file_count, total_budget=total_budget),
                    retry_index=attempt_index - 1,
                )
            messages = self._single_file_patch_plan_messages(
                context_pack,
                plan,
                baseline_file=baseline_file,
                validator_feedback=validator_feedback,
                file_validation_feedback=previous_issues,
                previous_attempt_content=previous_content,
                previous_partial_document=patch_document if (applied_operations or stream_state.partial_buffer) else None,
                previous_stream_state=stream_state,
                applied_operations=applied_operations,
                attempt_index=attempt_index,
                continuation_count=continuation_count,
            )
            iteration = self._complete_patch_protocol_iteration(
                context_pack,
                plan,
                messages=messages,
                baseline_content=baseline_content,
                patch_document=patch_document,
                stream_state=stream_state,
                applied_operations=applied_operations,
                requested_max_tokens=int(requested_max_tokens),
                attempt_index=attempt_index,
                continuation_count=continuation_count,
            )
            patch_protocol_records.append(iteration["patch_protocol_record"])

            if iteration["state"] == "continue":
                next_continuation_count = continuation_count + 1
                if next_continuation_count > max_continuations:
                    raise TruncatedStructuredOutputError(
                        artifact_type="ChangedFilePatchPlan",
                        requested_max_tokens=int(requested_max_tokens),
                        output_tokens=int(iteration["output_tokens"]),
                        finish_reason=iteration["finish_reason"],
                        detail="Executor patch stream exceeded the continuation budget before the file plan completed.",
                        path=plan.path,
                        patch_index=0,
                    )
                pending_state = {
                    "plan": _drop_sha_fields(plan.to_dict()),
                    "baseline_file": _drop_sha_fields(baseline_file.to_dict()) if baseline_file is not None else None,
                    "baseline_content": baseline_content,
                    "file_count": file_count,
                    "total_budget": total_budget,
                    "attempt_index": attempt_index,
                    "attempt_reports": [item.to_dict() for item in attempt_reports],
                    "patch_protocol_records": list(patch_protocol_records),
                    "previous_content": previous_content,
                    "previous_issues": list(previous_issues),
                    "patch_document": deepcopy(iteration["patch_document"]),
                    "stream_state": iteration["stream_state"].to_dict(),
                    "applied_operations": list(iteration["applied_operations"]),
                    "continuation_count": next_continuation_count,
                    "requested_max_tokens": self._single_file_retry_max_tokens(
                        int(requested_max_tokens),
                        retry_index=next_continuation_count,
                    ),
                }
                raise ExecutorContinuationRequired(
                    checkpoint_payload={"pending_file": pending_state},
                    path=plan.path,
                    attempt_index=attempt_index,
                    continuation_count=next_continuation_count,
                    requested_max_tokens=int(requested_max_tokens),
                    output_tokens=int(iteration["output_tokens"]),
                    finish_reason=iteration["finish_reason"],
                    detail=str(iteration["detail"]),
                )

            normalization_result: PatchPayloadNormalizationResult = iteration["normalization_result"]
            patch_plan = normalization_result.patch_plan
            patch_document = deepcopy(iteration["patch_document"])
            stream_state = iteration["stream_state"]
            applied_operations = list(iteration["applied_operations"])
            continuation_count = 0

            try:
                patch_result = apply_changed_file_patch_plan(
                    patch_plan,
                    base_content=baseline_content,
                    language=self.language,
                )
            except PatchApplicationError as exc:
                issues = [str(exc)]
                attempt_reports.append(
                    GeneratedFileAttempt(
                        attempt_index=attempt_index,
                        requested_max_tokens=int(requested_max_tokens),
                        issue_count=len(issues),
                        patch_count=len(patch_plan.patches),
                        issues=list(issues),
                        normalization_applied=normalization_result.normalization_applied,
                        normalization_notes=list(normalization_result.normalization_notes),
                        failure_fingerprint=normalization_result.failure_fingerprint,
                        raw_patch_payload=dict(normalization_result.raw_payload),
                        normalized_patch_payload=dict(normalization_result.normalized_payload),
                    )
                )
                previous_content = None
                previous_issues = issues
                attempt_index += 1
                requested_max_tokens = None
                patch_document = _drop_sha_fields(
                    ChangedFilePatchPlan(
                        path=plan.path,
                        operation=plan.operation,
                        purpose=plan.purpose,
                        patches=[],
                        final_assertions=list(plan.content_guidance),
                    ).to_dict()
                )
                stream_state = initial_xml_tagged_operation_stream_state()
                applied_operations = []
                continue

            content = patch_result.content
            issues = self._validate_generated_file_content(
                path=plan.path,
                content=content,
                validation_contract=validation_contract,
            )
            attempt_reports.append(
                GeneratedFileAttempt(
                    attempt_index=attempt_index,
                    requested_max_tokens=int(requested_max_tokens),
                    issue_count=len(issues),
                    patch_count=patch_result.patch_count,
                    issues=list(issues),
                    normalization_applied=normalization_result.normalization_applied,
                    normalization_notes=list(normalization_result.normalization_notes),
                    failure_fingerprint=normalization_result.failure_fingerprint,
                    raw_patch_payload=dict(normalization_result.raw_payload),
                    normalized_patch_payload=dict(normalization_result.normalized_payload),
                )
            )
            if not issues:
                changed_file = ChangedFile(
                    path=plan.path,
                    operation=plan.operation,
                    content=content if content.endswith("\n") else content + "\n",
                    diff=None,
                )
                changed_file.refresh_sha256()
                return (
                    changed_file,
                    patch_plan,
                    patch_protocol_records,
                    GeneratedFileReport(
                        path=plan.path,
                        operation=plan.operation,
                        attempts=list(attempt_reports),
                        final_status="succeeded",
                        issue_count=0,
                        patch_count=patch_result.patch_count,
                    ),
                )

            previous_content = content
            previous_issues = issues
            attempt_index += 1
            requested_max_tokens = None
            patch_document = _drop_sha_fields(
                ChangedFilePatchPlan(
                    path=plan.path,
                    operation=plan.operation,
                    purpose=plan.purpose,
                    patches=[],
                    final_assertions=list(plan.content_guidance),
                ).to_dict()
            )
            stream_state = initial_xml_tagged_operation_stream_state()
            applied_operations = []

        raise GeneratedFileValidationError(
            path=plan.path,
            issues=previous_issues,
            attempts=max_attempts,
        )

    def _generate_single_changed_file_legacy(
        self,
        context_pack: ContextPack,
        plan: ChangedFilePlan,
        *,
        baseline_file: ChangedFile | None,
        validator_feedback: ValidatorReport | None,
        file_count: int,
        total_budget: int,
        validation_contract: PythonFileContract,
    ) -> tuple[ChangedFile, ChangedFilePatchPlan, list[dict[str, Any]], GeneratedFileReport]:
        """Generate one file through the legacy single-object ChangedFilePatchPlan protocol."""
        max_attempts = 3
        attempt_reports: list[GeneratedFileAttempt] = []
        patch_protocol_records: list[dict[str, Any]] = []
        previous_content: str | None = None
        previous_issues: list[str] = []
        previous_partial_payload: dict[str, Any] | None = None
        baseline_content = self._baseline_content_for_patch(plan.path, baseline_file)
        for attempt_index in range(1, max_attempts + 1):
            requested_max_tokens = self._single_file_retry_max_tokens(
                self._single_file_max_tokens(plan, file_count=file_count, total_budget=total_budget),
                retry_index=attempt_index - 1,
            )
            messages = self._single_file_patch_plan_messages(
                context_pack,
                plan,
                baseline_file=baseline_file,
                validator_feedback=validator_feedback,
                file_validation_feedback=previous_issues,
                previous_attempt_content=previous_content,
                previous_partial_payload=previous_partial_payload,
                attempt_index=attempt_index,
            )
            completion, payload = self.backend.complete_json(
                messages,
                temperature=0.1,
                max_tokens=requested_max_tokens,
            )
            self._record_llm_call(
                agent_role="executor",
                operation=f"generate_file_patch_plan:{plan.path}:attempt_{attempt_index}",
                messages=messages,
                completion=completion,
                parsed_payload=payload,
            )
            try:
                normalization_result = self._merge_and_validate_patch_plan_payload(
                    plan,
                    payload,
                    baseline_content=baseline_content,
                )
            except PatchPayloadShapeError as exc:
                patch_protocol_records.append(
                    {
                        "path": plan.path,
                        "attempt_index": attempt_index,
                        "raw_payload": dict(exc.raw_payload or {}),
                        "normalized_payload": dict(exc.normalized_payload or {}),
                        "normalization_applied": exc.normalization_applied,
                        "normalization_notes": list(exc.normalization_notes),
                        "failure_fingerprint": exc.failure_fingerprint,
                        "patch_index": exc.patch_index,
                        "missing_fields": list(exc.missing_fields),
                    }
                )
                issues = [str(exc)]
                attempt_reports.append(
                    GeneratedFileAttempt(
                        attempt_index=attempt_index,
                        requested_max_tokens=requested_max_tokens,
                        issue_count=len(issues),
                        patch_count=0,
                        issues=list(issues),
                        normalization_applied=exc.normalization_applied,
                        normalization_notes=list(exc.normalization_notes),
                        failure_fingerprint=exc.failure_fingerprint,
                        raw_patch_payload=dict(exc.raw_payload or {}),
                        normalized_patch_payload=dict(exc.normalized_payload or {}),
                    )
                )
                previous_content = None
                previous_issues = issues
                reclassified = _maybe_reclassify_truncated_output(
                    exc,
                    completion=completion,
                    artifact_type="ChangedFilePatchPlan",
                    requested_max_tokens=requested_max_tokens,
                )
                if isinstance(reclassified, TruncatedStructuredOutputError) and attempt_index < max_attempts:
                    previous_partial_payload = dict(exc.normalized_payload or payload or {})
                    continue
                raise reclassified from exc
            patch_plan = normalization_result.patch_plan
            previous_partial_payload = None
            patch_protocol_records.append(
                {
                    "path": plan.path,
                    "attempt_index": attempt_index,
                    "raw_payload": dict(normalization_result.raw_payload),
                    "normalized_payload": dict(normalization_result.normalized_payload),
                    "normalization_applied": normalization_result.normalization_applied,
                    "normalization_notes": list(normalization_result.normalization_notes),
                    "failure_fingerprint": normalization_result.failure_fingerprint,
                    "patch_index": None,
                    "missing_fields": [],
                }
            )
            try:
                patch_result = apply_changed_file_patch_plan(
                    patch_plan,
                    base_content=baseline_content,
                    language=self.language,
                )
            except PatchApplicationError as exc:
                issues = [str(exc)]
                attempt_reports.append(
                    GeneratedFileAttempt(
                        attempt_index=attempt_index,
                        requested_max_tokens=requested_max_tokens,
                        issue_count=len(issues),
                        patch_count=len(patch_plan.patches),
                        issues=list(issues),
                        normalization_applied=normalization_result.normalization_applied,
                        normalization_notes=list(normalization_result.normalization_notes),
                        failure_fingerprint=normalization_result.failure_fingerprint,
                        raw_patch_payload=dict(normalization_result.raw_payload),
                        normalized_patch_payload=dict(normalization_result.normalized_payload),
                    )
                )
                previous_content = None
                previous_issues = issues
                continue
            content = patch_result.content
            issues = self._validate_generated_file_content(
                path=plan.path,
                content=content,
                validation_contract=validation_contract,
            )
            attempt_reports.append(
                GeneratedFileAttempt(
                    attempt_index=attempt_index,
                    requested_max_tokens=requested_max_tokens,
                    issue_count=len(issues),
                    patch_count=patch_result.patch_count,
                    issues=list(issues),
                    normalization_applied=normalization_result.normalization_applied,
                    normalization_notes=list(normalization_result.normalization_notes),
                    failure_fingerprint=normalization_result.failure_fingerprint,
                    raw_patch_payload=dict(normalization_result.raw_payload),
                    normalized_patch_payload=dict(normalization_result.normalized_payload),
                )
            )
            if not issues:
                changed_file = ChangedFile(
                    path=plan.path,
                    operation=plan.operation,
                    content=content if content.endswith("\n") else content + "\n",
                    diff=None,
                )
                changed_file.refresh_sha256()
                return (
                    changed_file,
                    patch_plan,
                    patch_protocol_records,
                    GeneratedFileReport(
                        path=plan.path,
                        operation=plan.operation,
                        attempts=list(attempt_reports),
                        final_status="succeeded",
                        issue_count=0,
                        patch_count=patch_result.patch_count,
                    ),
                )
            previous_content = content
            previous_issues = issues
        raise GeneratedFileValidationError(
            path=plan.path,
            issues=previous_issues,
            attempts=max_attempts,
        )

    def _complete_patch_protocol_iteration(
        self,
        context_pack: ContextPack,
        plan: ChangedFilePlan,
        *,
        messages: list[dict[str, str]],
        baseline_content: str,
        patch_document: dict[str, Any],
        stream_state: XmlTaggedOperationStreamState,
        applied_operations: list[dict[str, Any]],
        requested_max_tokens: int,
        attempt_index: int,
        continuation_count: int,
    ) -> dict[str, Any]:
        """Request one patch-protocol chunk and either finish or persist FSM continuation state."""
        assert self.backend is not None  # noqa: S101 - Executor streaming path requires a backend
        operation_name = (
            f"continue_file_patch_stream:{plan.path}:attempt_{attempt_index}:continuation_{continuation_count + 1}"
            if continuation_count > 0 or stream_state.partial_buffer
            else f"generate_file_patch_stream:{plan.path}:attempt_{attempt_index}"
        )
        try:
            completion = self.backend.complete_text(
                messages,
                temperature=0.1,
                max_tokens=requested_max_tokens,
            )
        except (AssertionError, AttributeError, NotImplementedError) as exc:
            raise _LegacyPatchProtocolFallback(str(exc)) from exc

        try:
            operations, next_stream_state = decode_xml_tagged_operation_stream_chunk(
                completion.content,
                state=stream_state,
            )
            next_patch_document = apply_rfc6902_operations(patch_document, operations)
        except PatchStreamProtocolError as exc:
            raise ArtifactShapeError(
                artifact_type="ChangedFilePatchProtocol",
                field_path="operations",
                object_name="JsonPatchOperation",
                detail=str(exc),
            ) from exc

        parsed_payload = {
            "protocol": "xml_tagged_rfc6902",
            "operation_count": len(operations),
            "operations": operations,
            "continuation_pending": bool(next_stream_state.partial_buffer),
        }
        self._record_llm_call(
            agent_role="executor",
            operation=operation_name,
            messages=messages,
            completion=completion,
            parsed_payload=parsed_payload,
        )

        protocol_record = {
            "path": plan.path,
            "attempt_index": attempt_index,
            "protocol": "xml_tagged_rfc6902",
            "continuation_count": continuation_count,
            "requested_max_tokens": requested_max_tokens,
            "finish_reason": completion.finish_reason,
            "output_tokens": completion.output_tokens,
            "chunk_operation_count": len(operations),
            "operations": operations,
            "raw_payload": {
                "operations": list(applied_operations) + list(operations),
                "partial_buffer": next_stream_state.partial_buffer,
            },
            "normalized_payload": deepcopy(next_patch_document),
            "normalization_applied": False,
            "normalization_notes": [
                "XML-tagged RFC6902 stream protocol applied incrementally before final ChangedFilePatchPlan validation."
            ],
            "failure_fingerprint": None,
            "patch_index": None,
            "missing_fields": [],
        }

        if next_stream_state.partial_buffer:
            return {
                "state": "continue",
                "patch_protocol_record": protocol_record,
                "patch_document": next_patch_document,
                "stream_state": next_stream_state,
                "applied_operations": list(applied_operations) + list(operations),
                "output_tokens": completion.output_tokens,
                "finish_reason": completion.finish_reason,
                "detail": "the XML-tagged patch stream ended with one incomplete `<op>` RFC6902 item",
            }

        normalization_result = decode_changed_file_patch_payload(
            path=plan.path,
            operation=plan.operation,
            purpose=plan.purpose,
            final_assertions=list(plan.content_guidance),
            raw_payload=deepcopy(next_patch_document),
            merged_payload=deepcopy(next_patch_document),
            baseline_content=baseline_content,
        )
        protocol_record["normalization_applied"] = normalization_result.normalization_applied
        protocol_record["normalization_notes"] = list(normalization_result.normalization_notes)
        protocol_record["normalized_payload"] = dict(normalization_result.normalized_payload)
        return {
            "state": "complete",
            "normalization_result": normalization_result,
            "patch_protocol_record": protocol_record,
            "patch_document": next_patch_document,
            "stream_state": next_stream_state,
            "applied_operations": list(applied_operations) + list(operations),
        }

    def _single_file_patch_plan_messages(
        self,
        context_pack: ContextPack,
        plan: ChangedFilePlan,
        *,
        baseline_file: ChangedFile | None,
        validator_feedback: ValidatorReport | None,
        file_validation_feedback: list[str],
        previous_attempt_content: str | None,
        previous_partial_payload: dict[str, Any] | None = None,
        previous_partial_document: dict[str, Any] | None = None,
        previous_stream_state: XmlTaggedOperationStreamState | None = None,
        applied_operations: list[dict[str, Any]] | None = None,
        attempt_index: int = 1,
        continuation_count: int = 0,
    ) -> list[dict[str, str]]:
        """Build the prompt that asks the backend for a bounded patch plan for one file."""
        prompt_context = _executor_prompt_context(context_pack)
        _validate_executor_prompt_context(prompt_context)
        approved_contract = prompt_context["approved_contract"]
        dependencies = approved_contract.get("dependency_requirements", [])
        testing_strategy = approved_contract.get("testing_strategy", {})
        allowed_test_dependencies = testing_strategy.get("test_dependencies", [])
        feedback_text = (
            _render_payload(_drop_sha_fields(validator_feedback.to_dict()))
            if validator_feedback is not None
            else "null"
        )
        baseline_content = self._baseline_content_for_patch(plan.path, baseline_file)
        existing_context = self._existing_file_prompt_context(plan.path)
        local_feedback = _render_payload(file_validation_feedback) if file_validation_feedback else "[]"
        previous_attempt = previous_attempt_content if previous_attempt_content is not None else "(none)"
        effective_partial_document = previous_partial_document if previous_partial_document is not None else previous_partial_payload
        partial_payload_text = (
            _render_payload(_drop_sha_fields(effective_partial_document))
            if effective_partial_document is not None
            else "null"
        )
        stream_state_text = (
            _render_payload(previous_stream_state.to_dict())
            if previous_stream_state is not None
            else "null"
        )
        applied_operations_text = _render_payload(applied_operations) if applied_operations else "[]"
        continuation_instruction = (
            "The previous attempt was truncated. Continue the same XML-tagged RFC6902 patch stream without restarting, repeating, or replacing already-applied operations.\n"
            if effective_partial_document is not None
            else ""
        )
        return [
            {
                "role": "system",
                "content": (
                    "You are the Executor in an AI development control system. "
                    "Return only XML-tagged RFC 6902 operations. "
                    "Wrap each operation as `<op>{...}</op>`. "
                    "Do not return a top-level array, Markdown fences, prose, or a full ChangedFilePatchPlan object. "
                    "Target the baseline ChangedFilePatchPlan document supplied by the user. "
                    "Prefer small anchored patches over full rewrites. "
                    "Use `replace_entire` only when the file is new or when smaller anchored edits would be unstable. "
                    "Allowed patch types inside `/patches/*` are `replace_entire`, `find_replace`, `append_after`, and `prepend_before`. "
                    "If local feedback is supplied, fix only the cited patch-application or static-validation issues in this file. "
                    f"{_human_language_instruction(self.language)}"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Generate a bounded patch plan for `{plan.path}`.\n"
                    f"Attempt index: {attempt_index}\n"
                    f"Operation: {plan.operation}\n"
                    f"Purpose: {plan.purpose}\n"
                    f"Content guidance: {_render_payload(plan.content_guidance)}\n"
                    f"Allowed runtime dependencies: {_render_payload(dependencies)}\n"
                    f"Allowed test-only dependencies: {_render_payload(allowed_test_dependencies)}\n"
                    f"Testing framework: {testing_strategy.get('test_framework', 'pytest')}\n"
                    f"Continuation count: {continuation_count}\n"
                    "Source files must not import undeclared third-party runtime packages.\n"
                    "Test files may import only declared test dependencies.\n\n"
                    f"{continuation_instruction}"
                    "Only use the explicit namespaces below. Treat `approved_contract` and `approved_test_pack` as the only approved upstream artifacts.\n\n"
                    f"ExecutorPromptContext:\n{_render_payload(_drop_sha_fields(prompt_context))}\n\n"
                    f"Validator feedback:\n{feedback_text}\n\n"
                    f"Previous local patch/apply/validation feedback for this file:\n{local_feedback}\n\n"
                    f"Baseline ChangedFilePatchPlan document:\n{_render_payload(_drop_sha_fields(ChangedFilePatchPlan(path=plan.path, operation=plan.operation, purpose=plan.purpose, patches=[], final_assertions=list(plan.content_guidance)).to_dict()))}\n\n"
                    f"Current accumulated ChangedFilePatchPlan document:\n{partial_payload_text}\n\n"
                    f"Already applied RFC6902 operations:\n{applied_operations_text}\n\n"
                    f"XML stream state:\n{stream_state_text}\n\n"
                    f"Previous assembled content for this file:\n{previous_attempt}\n\n"
                    f"Baseline file content to patch:\n{baseline_content or '(empty)'}\n\n"
                    f"Existing canonical file context:\n{existing_context}\n\n"
                    "Return one XML item per operation in the form `<op>{...}</op>`.\n"
                    "Each `<op>` body must be one RFC 6902 operation object with keys like `op`, `path`, and `value`.\n"
                    "Do not return the whole ChangedFilePatchPlan object directly.\n"
                    "Use JSON Pointer paths such as `/patches/0` or `/final_assertions/0`.\n"
                    "The completed document must still satisfy the ChangedFilePatchPlan contract: `path`, `operation`, `purpose`, `patches`, `final_assertions`.\n"
                    "Each patch object under `/patches/*` must define `patch_id`, `patch_type`, `target_snippet`, `new_snippet`, `replace_all`, and `rationale`."
                ),
            },
        ]

    def _single_file_max_tokens(self, plan: ChangedFilePlan, *, file_count: int, total_budget: int) -> int:
        """Allocate a bounded per-file output budget from the Executor retry budget."""
        if plan.path == "src/__init__.py":
            return 300
        weight = 3 if plan.path.startswith("src/") else 2 if plan.path.startswith("tests/") else 1
        weight_sum = max(1, file_count * 2)
        suggested = max(700, int(total_budget * weight / weight_sum))
        if plan.path.startswith("src/"):
            suggested = max(suggested, 1200)
        return min(max(400, suggested), 2800)

    def _single_file_retry_max_tokens(self, base_tokens: int, *, retry_index: int) -> int:
        """Return a bounded max_tokens override for a single-file local repair retry."""
        if retry_index <= 0:
            return base_tokens
        grown = int(base_tokens * (1 + (0.2 * retry_index)))
        return min(4096, max(base_tokens + (retry_index * 256), grown))

    def _baseline_content_for_patch(self, path: str, baseline_file: ChangedFile | None) -> str:
        """Return the deterministic base content that one patch plan should transform."""
        if baseline_file is not None and baseline_file.content is not None:
            return baseline_file.content
        full_path = self.canonical_workspace / path
        if full_path.exists() and full_path.is_file():
            return full_path.read_text(encoding="utf-8")
        return ""

    def _merge_and_validate_patch_plan_payload(
        self,
        plan: ChangedFilePlan,
        payload: dict[str, Any],
        *,
        baseline_content: str,
    ) -> PatchPayloadNormalizationResult:
        """Merge, normalize, and validate one per-file patch payload before local apply."""
        baseline_patch_plan = ChangedFilePatchPlan(
            path=plan.path,
            operation=plan.operation,
            purpose=plan.purpose,
            patches=[],
            final_assertions=list(plan.content_guidance),
        )
        merged_payload = merge_json_payload(
            _drop_sha_fields(baseline_patch_plan.to_dict()),
            _drop_sha_fields(payload),
        )
        return decode_changed_file_patch_payload(
            path=plan.path,
            operation=plan.operation,
            purpose=plan.purpose,
            final_assertions=list(plan.content_guidance),
            raw_payload=_drop_sha_fields(payload),
            merged_payload=merged_payload,
            baseline_content=baseline_content,
        )

    def _validate_generated_file_content(
        self,
        *,
        path: str,
        content: str,
        validation_contract: PythonFileContract,
    ) -> list[str]:
        """Run file-local static validation before the MergeCandidate is assembled."""
        if not path.endswith(".py"):
            return []
        return validation_contract.validate_python_file(path=path, content=content)

    def _normalize_generated_file_content(self, content: str) -> str:
        """Strip common Markdown wrappers so file synthesis remains robust to light formatting drift."""
        stripped = content.strip()
        if stripped.startswith("```"):
            fence_lines = stripped.splitlines()
            if len(fence_lines) >= 3 and fence_lines[-1].strip() == "```":
                return "\n".join(fence_lines[1:-1]).strip("\n")
        return stripped

    def _existing_file_prompt_context(self, path: str) -> str:
        """Return a bounded snapshot of the current canonical file when a path already exists."""
        full_path = self.canonical_workspace / path
        if not full_path.exists() or not full_path.is_file():
            return "(file does not currently exist)"
        content = full_path.read_text(encoding="utf-8")
        lines = content.splitlines()
        if len(lines) <= 240 and len(content) <= 12_000:
            return content
        head = "\n".join(lines[:120])
        tail = "\n".join(lines[-120:])
        return (
            f"{head}\n"
            "\n... (truncated existing file context) ...\n\n"
            f"{tail}"
        )

    def drain_generation_metadata(self) -> ExecutorGenerationMetadata | None:
        """Return and clear the latest blueprint/file-generation metadata captured by Executor."""
        metadata = self._last_generation_metadata
        self._last_generation_metadata = None
        return metadata

    def _implementation_messages(
        self,
        context_pack: ContextPack,
        baseline: MergeCandidate,
        *,
        validator_feedback: ValidatorReport | None,
    ) -> list[dict[str, str]]:
        """Build the legacy whole-candidate prompt retained for compatibility helpers.

        The active backend path now uses blueprint planning plus per-file generation.
        This prompt builder remains available for tests or future fallback paths.
        """
        contract_summary = _selected_contract_pack(context_pack)
        testing_strategy = contract_summary.get("testing_strategy", {})
        rework_instruction = _executor_rework_instruction(context_pack, self.language)
        skill_instruction = _selected_skill_instruction(context_pack, self.language)
        feedback_text = (
            _render_payload(_drop_sha_fields(validator_feedback.to_dict()))
            if validator_feedback is not None
            else "null"
        )
        prompt_context = _executor_prompt_context(context_pack)
        _validate_executor_prompt_context(prompt_context)
        return [
            {
                "role": "system",
                "content": (
                    "You are the Executor in an AI development control system. "
                    "Return only a JSON object that refines a MergeCandidate. "
                    "You must not claim to write the canonical workspace directly. "
                    f"Generate only minimal Python source and tests that satisfy the approved contract and test plan. "
                    f"Use the declared testing framework `{testing_strategy.get('test_framework', 'pytest')}` "
                    "and do not introduce undeclared third-party dependencies. "
                    f"{_human_language_instruction(self.language)} "
                    f"{rework_instruction} "
                    f"{skill_instruction}"
                ),
            },
            {
                "role": "user",
                "content": (
                    "Refine the baseline MergeCandidate using this ContextPack.\n"
                    "Only return MergeCandidate fields or nested ChangedFile objects.\n"
                    "Every changed file path must stay inside src/ or tests/.\n"
                    "Generated Python must be syntactically valid.\n"
                    "Only use the explicit namespaces provided below. Treat `approved_contract` and `approved_test_pack` as the only approved upstream artifacts.\n"
                    f"{rework_instruction}\n"
                    f"{skill_instruction}\n"
                    f"{_human_language_instruction(self.language)}\n\n"
                    f"ExecutorPromptContext:\n{_render_payload(_drop_sha_fields(prompt_context))}\n\n"
                    f"Validator feedback:\n{feedback_text}\n\n"
                    f"Baseline MergeCandidate:\n{_render_payload(_drop_sha_fields(baseline.to_dict()))}"
                ),
            },
        ]

    def _base_revision(self) -> str:
        """Capture the current canonical Git revision used as the promotion baseline."""
        try:
            result = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=self.canonical_workspace,
                check=True,
                capture_output=True,
                text=True,
            )
            return result.stdout.strip()
        except Exception:  # noqa: BLE001
            return "workspace-no-git"

    def _tree_fingerprint(self) -> str:
        """Hash the canonical workspace tree so promotion can detect baseline drift."""
        digest = hashlib.sha256()
        if not self.canonical_workspace.exists():
            digest.update(b"missing-workspace")
            return digest.hexdigest()
        for path in sorted(self.canonical_workspace.rglob("*")):
            if not path.is_file():
                continue
            if ".git" in path.parts:
                continue
            digest.update(str(path.relative_to(self.canonical_workspace)).encode("utf-8"))
            digest.update(path.read_bytes())
        return digest.hexdigest()


class ImplementationPreflight:
    """Perform static checks on generated MergeCandidates before sandbox execution.

    This class only validates implementation shape and obvious workspace hazards.
    Runtime behavior remains the responsibility of ExecutorHarness.
    """

    def __init__(self, *, language: str = "en") -> None:
        """Store the output language used for human-facing implementation findings."""
        self.language = language

    def validate_implementation(self, merge_candidate: MergeCandidate, contract_pack: ContractPack) -> PreflightResult:
        """Reject malformed merge candidates before the sandbox spends time executing them."""
        failures: list[str] = []
        warnings: list[str] = []
        changed_paths = {item.path for item in merge_candidate.changed_files if item.operation != "delete"}
        validation_contract = PythonFileContract.from_contract_pack(
            contract_pack=contract_pack,
            changed_paths=changed_paths,
            language=self.language,
        )
        if merge_candidate.entry_point not in changed_paths:
            failures.append(
                _localized(
                    self.language,
                    "entry_point must exist in changed_files",
                    "entry_point 必须存在于 changed_files 中",
                )
            )

        for changed_file in merge_candidate.changed_files:
            if changed_file.operation == "delete" or changed_file.content is None:
                continue
            if changed_file.path.endswith(".py"):
                failures.extend(validation_contract.validate_python_file(path=changed_file.path, content=changed_file.content))
            if changed_file.path.startswith("../"):
                failures.append(
                    _localized(
                        self.language,
                        f"path escapes workspace: {changed_file.path}",
                        f"路径逃逸出工作区：{changed_file.path}",
                    )
                )

        expected_service_name = contract_pack.interface_constraints.get("service_name")
        if expected_service_name and expected_service_name not in merge_candidate.entry_point:
            warnings.append(
                _localized(
                    self.language,
                    "entry_point does not embed the contract service_name",
                    "entry_point 未包含契约中的 service_name",
                )
            )

        if merge_candidate.base_revision in ("", None):
            failures.append(
                _localized(
                    self.language,
                    "base_revision is required",
                    "必须提供 base_revision",
                )
            )
        if merge_candidate.base_tree_fingerprint in ("", None):
            failures.append(
                _localized(
                    self.language,
                    "base_tree_fingerprint is required",
                    "必须提供 base_tree_fingerprint",
                )
            )

        return PreflightResult(
            passed=not failures,
            failures=failures,
            warnings=warnings,
            generated_at=utc_now(),
        )
