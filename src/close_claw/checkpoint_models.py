"""Validated models for persisted executor continuation checkpoints."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .models import ChangedFile, ChangedFilePatchPlan, ChangedFilePlan, ImplementationBlueprint, MergeCandidate
from .patch_layer import XmlTaggedOperationStreamState
from .serialization import from_dict


class ExecutorPendingFileStateModel(BaseModel):
    """Strongly typed per-file continuation state persisted between truncated generations."""

    model_config = ConfigDict(extra="forbid")

    plan: dict[str, Any]
    baseline_file: dict[str, Any] | None = None
    baseline_content: str = ""
    file_count: int
    total_budget: int
    attempt_index: int
    attempt_reports: list[dict[str, Any]] = Field(default_factory=list)
    patch_protocol_records: list[dict[str, Any]] = Field(default_factory=list)
    previous_content: str | None = None
    previous_issues: list[str] = Field(default_factory=list)
    patch_document: dict[str, Any] = Field(default_factory=dict)
    stream_state: dict[str, Any] = Field(default_factory=dict)
    applied_operations: list[dict[str, Any]] = Field(default_factory=list)
    continuation_count: int = 0
    requested_max_tokens: int | None = None

    @model_validator(mode="after")
    def _validate_nested_state(self) -> ExecutorPendingFileStateModel:
        """Ensure the persisted file-level state can be rehydrated before it hits disk."""
        from_dict(ChangedFilePlan, self.plan)
        if self.baseline_file is not None:
            from_dict(ChangedFile, self.baseline_file)
        XmlTaggedOperationStreamState.from_dict(self.stream_state)
        return self


class ExecutorContinuationCheckpointModel(BaseModel):
    """Validated top-level checkpoint used by the executor continuation route."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["executor_continuation"]
    approved_contract_ref: str
    approved_test_pack_ref: str
    generation_id: str
    baseline: dict[str, Any]
    blueprint: dict[str, Any]
    pending_file: ExecutorPendingFileStateModel
    pending_plan_index: int
    completed_changed_files: list[dict[str, Any]] = Field(default_factory=list)
    completed_patch_plans: list[dict[str, Any]] = Field(default_factory=list)
    patch_protocol_records: list[dict[str, Any]] = Field(default_factory=list)
    file_generation_report: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_nested_artifacts(self) -> ExecutorContinuationCheckpointModel:
        """Fail fast if the checkpoint cannot restore the baseline and blueprint state."""
        if not self.approved_contract_ref:
            raise ValueError("executor continuation checkpoint must include approved_contract_ref")
        if not self.approved_test_pack_ref:
            raise ValueError("executor continuation checkpoint must include approved_test_pack_ref")
        if not self.generation_id:
            raise ValueError("executor continuation checkpoint must include generation_id")
        baseline = from_dict(MergeCandidate, self.baseline)
        blueprint = from_dict(ImplementationBlueprint, self.blueprint)
        pending_plan = from_dict(ChangedFilePlan, self.pending_file.plan)
        for item in self.completed_changed_files:
            from_dict(ChangedFile, item)
        for item in self.completed_patch_plans:
            from_dict(ChangedFilePatchPlan, item)

        blueprint_paths = [plan.path for plan in blueprint.changed_file_plans]
        if not blueprint_paths:
            raise ValueError("executor continuation checkpoint blueprint must contain at least one file plan")
        if not 0 <= self.pending_plan_index < len(blueprint_paths):
            raise ValueError(
                f"pending_plan_index {self.pending_plan_index} is out of range for blueprint length {len(blueprint_paths)}"
            )
        expected_pending_path = blueprint_paths[self.pending_plan_index]
        if pending_plan.path != expected_pending_path:
            raise ValueError(
                "pending_plan_index does not match pending_file.plan.path: "
                f"expected {expected_pending_path!r}, got {pending_plan.path!r}"
            )
        baseline_paths = {item.path for item in baseline.changed_files}
        if pending_plan.path not in baseline_paths:
            raise ValueError(f"pending file path {pending_plan.path!r} is not present in the baseline merge candidate")
        return self


def validate_executor_continuation_checkpoint_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize one executor continuation checkpoint payload before persistence or resume."""
    return ExecutorContinuationCheckpointModel.model_validate(payload).model_dump(mode="python")
