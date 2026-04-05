"""End-to-end pipeline orchestration for stage 12.

PipelineRunner wires together the decoupled role components defined elsewhere:

- Steward owns state transitions and gates.
- ContextPackBuilder controls prompt/input shaping.
- Architect/Tester/Executor/Judge/Promotion each keep their own focused role.

This module should orchestrate calls between those collaborators, not absorb their
business rules into one monolithic class.
"""

from __future__ import annotations

import json
import traceback
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .context_builder import ContextPackBuilder
from .control_layer import RunDriver, Steward, TaskStatus
from .execution_layer import (
    ArtifactShapeError,
    Architect,
    ContractPreflight,
    ExecutorContinuationRequired,
    Executor,
    GeneratedFileValidationError,
    ImplementationPreflight,
    Tester,
)
from .executor_harness import ExecutorHarness
from .llm_backend import TruncatedStructuredOutputError
from .models import (
    ContextPack,
    ContractPack,
    DeadLetterSnapshot,
    ExecutionReport,
    FinalRecoveryReport,
    GateSession,
    GatekeeperBriefing,
    InterventionBriefing,
    MergeCandidate,
    PhaseJournalEntry,
    PreflightResult,
    PromotionReport,
    ResolutionDecision,
    SkillRecord,
    ValidatorReport,
    utc_now,
)
from .promotion_layer import Promotion
from .patch_layer import PatchPayloadShapeError
from .reliability_layer import TokenBudgetMonitor
from .serialization import from_dict
from .validation_layer import Validator
from .workspace import RunWorkspace


GateInputProvider = Callable[
    [str, int, GateSession, GatekeeperBriefing],
    Sequence[str],
]
PipelineEventSink = Callable[[dict[str, Any]], None]


class GateInteractionDriver(Protocol):
    """Protocol for interactive gate drivers that manage human review loops in real time."""

    def interact(
        self,
        *,
        run_id: str,
        attempt_no: int,
        gate_name: str,
        session: GateSession,
        briefing: GatekeeperBriefing,
        process_input: Callable[[str], dict[str, Any]],
    ) -> dict[str, Any]:
        """Drive one gate session until a terminal decision is produced."""
        ...


@dataclass
class PipelineOutcome:
    """Terminal result for an orchestrated run returned to the CLI or caller."""

    run_id: str
    attempt_no: int
    status: str
    route_history: list[dict[str, Any]] = field(default_factory=list)
    validator_report: ValidatorReport | None = None
    promotion_report: PromotionReport | None = None
    dead_letter_snapshot: DeadLetterSnapshot | None = None
    intervention_briefing: InterventionBriefing | None = None
    final_recovery_report: FinalRecoveryReport | None = None
    resolution_decision: ResolutionDecision | None = None
    promoted_skill: SkillRecord | None = None


class PipelineRunner:
    """Wire all MVP components into a single end-to-end execution flow.

    PipelineRunner coordinates phase order and retry loops, but leaves persistence,
    state transitions, generation, validation, and promotion to dedicated classes.
    """

    def __init__(
        self,
        workspace: RunWorkspace,
        canonical_workspace: str | Path,
        *,
        steward: Steward | None = None,
        context_builder: ContextPackBuilder | None = None,
        architect: Architect | None = None,
        contract_preflight: ContractPreflight | None = None,
        tester: Tester | None = None,
        executor: Executor | None = None,
        implementation_preflight: ImplementationPreflight | None = None,
        validator: Validator | None = None,
        promotion: Promotion | None = None,
        token_monitor: TokenBudgetMonitor | None = None,
        harness_factory: Callable[[RunWorkspace, str, int], ExecutorHarness] | None = None,
        gate_driver: GateInteractionDriver | None = None,
        event_sink: PipelineEventSink | None = None,
    ) -> None:
        """Compose the pipeline from swappable collaborators and sensible defaults."""
        self.workspace = workspace
        self.canonical_workspace = Path(canonical_workspace)
        self.steward = steward or Steward(workspace)
        self.context_builder = context_builder or ContextPackBuilder(workspace)
        self.architect = architect or Architect()
        self.contract_preflight = contract_preflight or ContractPreflight()
        self.tester = tester or Tester()
        self.executor = executor or Executor(self.canonical_workspace, language=self.steward.language)
        self.implementation_preflight = implementation_preflight or ImplementationPreflight()
        self.validator = validator or Validator()
        self.promotion = promotion or Promotion(workspace, self.canonical_workspace)
        self.token_monitor = token_monitor or TokenBudgetMonitor(workspace)
        self.run_driver = RunDriver(self.steward)
        self.harness_factory = harness_factory or (
            lambda workspace, run_id, attempt_no: ExecutorHarness(workspace, run_id, attempt_no)
        )
        self.gate_driver = gate_driver
        self.event_sink = event_sink

    def run_task(
        self,
        task_input: str,
        *,
        explicit_fields: dict[str, Any] | None = None,
        clarification_answers: dict[str, Any] | None = None,
        gate_inputs: GateInputProvider | Mapping[str, Any] | None = None,
    ) -> PipelineOutcome:
        """Run one task through the full control-system chain until success or human stop."""
        intake = self.steward.receive_task(task_input, explicit_fields=explicit_fields)
        run_id = intake["run_id"]
        self._emit_event(
            "task_received",
            run_id=run_id,
            task_input=task_input,
            explicit_fields=explicit_fields or {},
        )
        intent_payload = dict(intake["intent_draft"])
        if intake["clarification_required"]:
            if clarification_answers is None:
                raise ValueError("clarification required before the pipeline can continue")
            intent_payload.update(clarification_answers)
        self.steward.confirm_intent(
            run_id,
            task_goal=intent_payload.get("task_goal"),
            success_criteria=intent_payload.get("success_criteria"),
            key_constraints=intent_payload.get("key_constraints"),
            explicit_non_goals=intent_payload.get("explicit_non_goals"),
        )
        attempt_no = self.workspace.create_attempt(run_id)
        self._emit_event(
            "intent_confirmed",
            run_id=run_id,
            attempt_no=attempt_no,
            intent_version_id=self.workspace.load_run_manifest(run_id).current_intent_version_id,
        )
        return self._run_from_route(
            run_id,
            attempt_no=attempt_no,
            route="architect",
            previous_phase="intent_confirmation",
            gate_inputs=gate_inputs,
            validator_feedback=None,
            resolution_decision=None,
        )

    def resolve_intervention(
        self,
        run_id: str,
        *,
        option_id: str,
        selected_by: str,
        review_notes: str,
        gate_inputs: GateInputProvider | Mapping[str, Any] | None = None,
        attempt_no: int | None = None,
    ) -> PipelineOutcome:
        """Resume a human-intervention run after the operator chooses one Steward-authored option."""
        manifest = self.workspace.load_run_manifest(run_id)
        source_attempt_no = attempt_no or manifest.current_attempt_no
        decision = self.steward.choose_intervention_option(
            run_id,
            attempt_no=source_attempt_no,
            option_id=option_id,
            selected_by=selected_by,
            review_notes=review_notes,
        )
        self._prime_attempt_for_route(
            run_id,
            from_attempt_no=source_attempt_no,
            to_attempt_no=decision.next_attempt_no,
            route_target=decision.route_target,
        )
        return self._run_from_route(
            run_id,
            attempt_no=decision.next_attempt_no,
            route=decision.route_target,
            previous_phase="human_intervention_resolution",
            gate_inputs=gate_inputs,
            validator_feedback=self._validator_feedback_from_resolution(decision),
            resolution_decision=decision,
        )

    def resolve_final_recovery(
        self,
        run_id: str,
        *,
        input_text: str,
        gate_inputs: GateInputProvider | Mapping[str, Any] | None = None,
        attempt_no: int | None = None,
    ) -> PipelineOutcome:
        """Process one final recovery report command and optionally resume the pipeline."""
        manifest = self.workspace.load_run_manifest(run_id)
        source_attempt_no = attempt_no or manifest.current_attempt_no
        result = self.steward.process_final_recovery_input(
            run_id,
            source_attempt_no,
            input_text=input_text,
        )
        decision = result.get("decision")
        if decision is None:
            updated_manifest = self.workspace.load_run_manifest(run_id)
            return PipelineOutcome(
                run_id=run_id,
                attempt_no=source_attempt_no,
                status=updated_manifest.current_task_status,
                final_recovery_report=result.get("report"),
            )
        if decision.decision == "rejected":
            return PipelineOutcome(
                run_id=run_id,
                attempt_no=source_attempt_no,
                status=TaskStatus.STOPPED_BY_HUMAN.value,
                final_recovery_report=result.get("report"),
            )
        return self._resume_from_final_recovery_decision(
            run_id,
            source_attempt_no=source_attempt_no,
            route_target=str(decision.route_target or "architect"),
            change_request=str(decision.change_request),
            gate_inputs=gate_inputs,
        )

    def _run_from_route(
        self,
        run_id: str,
        *,
        attempt_no: int,
        route: str,
        previous_phase: str,
        gate_inputs: GateInputProvider | Mapping[str, Any] | None,
        validator_feedback: ValidatorReport | None,
        resolution_decision: ResolutionDecision | None,
    ) -> PipelineOutcome:
        """Drive the pipeline loop from an already-selected route until success or human stop."""
        route_history: list[dict[str, Any]] = []

        while True:
            route_history.append(
                {
                    "attempt_no": attempt_no,
                    "route_target": route,
                    "source_phase": previous_phase,
                }
            )
            self._emit_event(
                "route_selected",
                run_id=run_id,
                attempt_no=attempt_no,
                route_target=route,
                source_phase=previous_phase,
            )
            if route == "architect":
                result = self._run_architect_flow(run_id, attempt_no, previous_phase, gate_inputs)
            elif route == "tester":
                result = self._run_tester_flow(run_id, attempt_no, previous_phase, gate_inputs)
            elif route == "executor":
                result = self._run_executor_flow(
                    run_id,
                    attempt_no,
                    previous_phase,
                    validator_feedback=validator_feedback,
                )
            elif route == "executor_continuation":
                result = self._run_executor_continuation_flow(
                    run_id,
                    attempt_no,
                    previous_phase,
                    validator_feedback=validator_feedback,
                )
            else:
                raise ValueError(f"unsupported route target: {route}")

            if result["state"] == "continue":
                previous_phase = result["source_phase"]
                route = result["route_target"]
                validator_feedback = result.get("validator_feedback")
                continue

            if result["state"] == "retry":
                self._prime_attempt_for_route(
                    run_id,
                    from_attempt_no=attempt_no,
                    to_attempt_no=result["attempt_no"],
                    route_target=result["route_target"],
                )
                previous_phase = result["source_phase"]
                route = result["route_target"]
                attempt_no = result["attempt_no"]
                validator_feedback = result.get("validator_feedback")
                resolution_decision = result.get("resolution_decision", resolution_decision)
                continue

            if result["state"] == "success":
                promoted_skill = None
                if resolution_decision is not None and resolution_decision.carry_skill_forward:
                    promoted_skill = self.steward.promote_resolution_skill(
                        resolution_decision,
                        final_attempt_no=attempt_no,
                    )
                return PipelineOutcome(
                    run_id=run_id,
                    attempt_no=attempt_no,
                    status=TaskStatus.SUCCEEDED.value,
                    route_history=route_history,
                    validator_report=result["validator_report"],
                    promotion_report=result["promotion_report"],
                    resolution_decision=resolution_decision,
                    promoted_skill=promoted_skill,
                )

            if result["state"] == "human":
                return PipelineOutcome(
                    run_id=run_id,
                    attempt_no=attempt_no,
                    status=TaskStatus.HUMAN_INTERVENTION_REQUIRED.value,
                    route_history=route_history,
                    validator_report=result.get("validator_report"),
                    promotion_report=result.get("promotion_report"),
                    dead_letter_snapshot=result["dead_letter_snapshot"],
                    intervention_briefing=result.get("intervention_briefing"),
                    final_recovery_report=result.get("final_recovery_report"),
                    resolution_decision=resolution_decision,
                )

            raise ValueError(f"unsupported pipeline state: {result['state']}")

    def _run_architect_flow(
        self,
        run_id: str,
        attempt_no: int,
        previous_phase: str,
        gate_inputs: GateInputProvider | Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        """Execute the Architect phase, its preflight, and the Architect human gate."""
        generated_path = self.workspace.attempt_dir(run_id, attempt_no) / "contract_pack.generated.json"
        self._advance_phase(
            run_id,
            attempt_no,
            current_phase=previous_phase,
            next_phase="architect",
            input_artifact_refs=[str(self.workspace.current_intent_path(run_id))],
            output_artifact_refs=[str(generated_path)],
        )
        self.steward.prepare_skill_selection(
            run_id,
            attempt_no=attempt_no,
            target_role="architect",
            source_phase="architect",
        )
        context_pack = self.context_builder.build_for_architect(run_id, attempt_no)
        try:
            contract_pack = self.architect.generate_contract(context_pack)
        except Exception as exc:
            return self._handle_architect_generation_failure(
                run_id,
                attempt_no,
                context_pack=context_pack,
                exc=exc,
            )
        contract_path = self.workspace.save_attempt_artifact(run_id, attempt_no, "contract_pack_generated", contract_pack)
        architect_tokens = self._record_agent_activity(
            run_id,
            attempt_no,
            phase_name="architect_context",
            agent_role="architect",
            context_pack=context_pack,
            output_artifact=contract_pack,
            agent=self.architect,
        )
        self._record_phase_event(
            run_id,
            attempt_no,
            phase_name="architect",
            status="succeeded",
            input_artifact_refs=context_pack.artifact_refs,
            output_artifact_refs=[str(contract_path)],
        )

        preflight_path = self.workspace.attempt_dir(run_id, attempt_no) / "artifacts" / "contract_preflight.json"
        self._advance_phase(
            run_id,
            attempt_no,
            current_phase="architect",
            next_phase="contract_preflight",
            input_artifact_refs=[str(contract_path)],
            output_artifact_refs=[str(preflight_path)],
        )
        preflight_result = self.contract_preflight.validate_contract(contract_pack)
        preflight_path = self._persist_supporting_json(
            run_id,
            attempt_no,
            "contract_preflight.json",
            preflight_result.to_dict(),
        )
        if not preflight_result.passed:
            self.steward.record_skill_outcome(
                run_id,
                attempt_no=attempt_no,
                target_role="architect",
                source_phase="architect",
                success=False,
                outcome_summary="; ".join(preflight_result.failures) or "contract preflight failed",
                retry_count=1,
                input_tokens=architect_tokens["input_tokens"],
                output_tokens=architect_tokens["output_tokens"],
            )
            retry = self.steward.handle_retryable_failure(
                run_id,
                phase_name="contract_preflight",
                attempt_no=attempt_no,
                failure_reason="; ".join(preflight_result.failures) or "contract preflight failed",
                intent_version_id=contract_pack.intent_version_id,
            )
            if retry["state"] == "retrying":
                return {
                    "state": "retry",
                    "attempt_no": retry["next_attempt_no"],
                    "route_target": "architect",
                    "source_phase": "contract_preflight",
                    "validator_feedback": None,
                }
            return self._final_recovery_result(
                run_id,
                attempt_no,
                phase_name="contract_preflight",
                failure_reason="; ".join(preflight_result.failures) or "contract preflight failed",
                dead_letter_snapshot=retry["dead_letter_snapshot"],
                validator_report=None,
                promotion_report=None,
                stop_reason=(
                    "Contract preflight exhausted its retry budget."
                    if self.steward.language == "en"
                    else "Contract preflight 已耗尽重试预算。"
                ),
            )

        self._record_phase_event(
            run_id,
            attempt_no,
            phase_name="contract_preflight",
            status="succeeded",
            input_artifact_refs=[str(contract_path)],
            output_artifact_refs=[str(preflight_path)],
        )
        gate_result = self._run_gate(
            run_id,
            attempt_no,
            gate_name="architect_gate",
            draft_artifact_name="contract_pack_generated",
            agent=self.architect,
            preflight_result=preflight_result,
            gate_inputs=gate_inputs,
        )
        if gate_result["state"] == "approved":
            self.steward.record_skill_outcome(
                run_id,
                attempt_no=attempt_no,
                target_role="architect",
                source_phase="architect",
                success=True,
                outcome_summary="architect gate approved",
                input_tokens=architect_tokens["input_tokens"],
                output_tokens=architect_tokens["output_tokens"],
            )
            return {
                "state": "continue",
                "route_target": "tester",
                "source_phase": "architect_gate",
                "validator_feedback": None,
            }
        self.steward.record_skill_outcome(
            run_id,
            attempt_no=attempt_no,
            target_role="architect",
            source_phase="architect",
            success=False,
            outcome_summary="architect gate rejected for regeneration",
            gate_rejections=1,
            input_tokens=architect_tokens["input_tokens"],
            output_tokens=architect_tokens["output_tokens"],
        )
        return {
            "state": "retry",
            "attempt_no": gate_result["attempt_no"],
            "route_target": gate_result["route_target"],
            "source_phase": "architect_gate",
            "validator_feedback": None,
        }

    def _run_tester_flow(
        self,
        run_id: str,
        attempt_no: int,
        previous_phase: str,
        gate_inputs: GateInputProvider | Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        """Execute the Tester phase and the Tester human gate on the approved contract."""
        generated_path = self.workspace.attempt_dir(run_id, attempt_no) / "test_pack.generated.json"
        self._advance_phase(
            run_id,
            attempt_no,
            current_phase=previous_phase,
            next_phase="tester",
            input_artifact_refs=[str(self.workspace.approved_contract_pack_path(run_id, attempt_no))],
            output_artifact_refs=[str(generated_path)],
        )
        self.steward.prepare_skill_selection(
            run_id,
            attempt_no=attempt_no,
            target_role="tester",
            source_phase="tester",
        )
        context_pack = self.context_builder.build_for_tester(run_id, attempt_no)
        try:
            test_pack = self.tester.generate_tests(context_pack)
        except Exception as exc:
            return self._handle_tester_generation_failure(
                run_id,
                attempt_no,
                context_pack=context_pack,
                exc=exc,
            )
        test_path = self.workspace.save_attempt_artifact(run_id, attempt_no, "test_pack_generated", test_pack)
        tester_tokens = self._record_agent_activity(
            run_id,
            attempt_no,
            phase_name="tester_context",
            agent_role="tester",
            context_pack=context_pack,
            output_artifact=test_pack,
            agent=self.tester,
        )
        self._record_phase_event(
            run_id,
            attempt_no,
            phase_name="tester",
            status="succeeded",
            input_artifact_refs=context_pack.artifact_refs,
            output_artifact_refs=[str(test_path)],
        )

        gate_result = self._run_gate(
            run_id,
            attempt_no,
            gate_name="tester_gate",
            draft_artifact_name="test_pack_generated",
            agent=self.tester,
            preflight_result=None,
            gate_inputs=gate_inputs,
        )
        if gate_result["state"] == "approved":
            self.steward.record_skill_outcome(
                run_id,
                attempt_no=attempt_no,
                target_role="tester",
                source_phase="tester",
                success=True,
                outcome_summary="tester gate approved",
                input_tokens=tester_tokens["input_tokens"],
                output_tokens=tester_tokens["output_tokens"],
            )
            return {
                "state": "continue",
                "route_target": "executor",
                "source_phase": "tester_gate",
                "validator_feedback": None,
            }
        self.steward.record_skill_outcome(
            run_id,
            attempt_no=attempt_no,
            target_role="tester",
            source_phase="tester",
            success=False,
            outcome_summary="tester gate rejected for regeneration",
            gate_rejections=1,
            input_tokens=tester_tokens["input_tokens"],
            output_tokens=tester_tokens["output_tokens"],
        )
        return {
            "state": "retry",
            "attempt_no": gate_result["attempt_no"],
            "route_target": gate_result["route_target"],
            "source_phase": "tester_gate",
            "validator_feedback": None,
        }

    def _handle_architect_generation_failure(
        self,
        run_id: str,
        attempt_no: int,
        *,
        context_pack: ContextPack,
        exc: Exception,
    ) -> dict[str, Any]:
        """Convert Architect generation exceptions into Steward-managed loop-back feedback instead of raw crashes."""
        llm_records = self._persist_agent_traces(run_id, attempt_no, phase_name="architect_context_failed", agent=self.architect)
        input_tokens = sum(int(record.get("input_tokens", 0)) for record in llm_records) if llm_records else context_pack.actual_token_count
        output_tokens = sum(int(record.get("output_tokens", 0)) for record in llm_records)
        self.token_monitor.record_usage(
            run_id,
            attempt_no,
            phase_name="architect_context_failed",
            agent_role="architect",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        trace_path = self.workspace.write_supporting_artifact(
            run_id,
            attempt_no,
            "architect_generation_exception.txt",
            traceback.format_exc(),
        )
        evidence_refs = list(context_pack.artifact_refs)
        evidence_refs.append(str(trace_path))
        if llm_records:
            evidence_refs.append(
                str(self.workspace.attempt_dir(run_id, attempt_no) / "artifacts" / "llm_calls" / "architect_context_failed.json")
            )
        manifest = self.workspace.load_run_manifest(run_id)
        failure_reason = self._summarize_architect_generation_failure(exc)
        token_budget_override = self.steward.plan_token_expansion(
            target_role="architect",
            failure_reason=str(exc),
            current_requested_max_tokens=2400,
        )
        self.steward.record_skill_outcome(
            run_id,
            attempt_no=attempt_no,
            target_role="architect",
            source_phase="architect",
            success=False,
            outcome_summary=failure_reason,
            retry_count=1,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        self.steward.issue_rework_feedback(
            run_id,
            attempt_no=attempt_no,
            source_phase="architect",
            target_role="architect",
            failure_reason=failure_reason,
            intent_version_id=manifest.current_intent_version_id,
            evidence_refs=evidence_refs,
            token_budget_override=token_budget_override,
        )
        retry = self.steward.handle_retryable_failure(
            run_id,
            phase_name="architect",
            attempt_no=attempt_no,
            failure_reason=failure_reason,
            intent_version_id=manifest.current_intent_version_id,
        )
        if retry["state"] == "retrying":
            return {
                "state": "retry",
                "attempt_no": retry["next_attempt_no"],
                "route_target": "architect",
                "source_phase": "architect",
                "validator_feedback": None,
            }
        return self._final_recovery_result(
            run_id,
            attempt_no,
            phase_name="architect",
            failure_reason=failure_reason,
            dead_letter_snapshot=retry["dead_letter_snapshot"],
            validator_report=None,
            promotion_report=None,
            stop_reason=(
                "Architect exhausted its retry budget while regenerating the contract."
                if self.steward.language == "en"
                else "Architect 在重生成 contract 时已耗尽重试预算。"
            ),
        )

    def _handle_tester_generation_failure(
        self,
        run_id: str,
        attempt_no: int,
        *,
        context_pack: ContextPack,
        exc: Exception,
    ) -> dict[str, Any]:
        """Convert Tester generation exceptions into Steward-managed loop-back feedback instead of raw crashes."""
        llm_records = self._persist_agent_traces(run_id, attempt_no, phase_name="tester_context_failed", agent=self.tester)
        input_tokens = sum(int(record.get("input_tokens", 0)) for record in llm_records) if llm_records else context_pack.actual_token_count
        output_tokens = sum(int(record.get("output_tokens", 0)) for record in llm_records)
        self.token_monitor.record_usage(
            run_id,
            attempt_no,
            phase_name="tester_context_failed",
            agent_role="tester",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        trace_path = self.workspace.write_supporting_artifact(
            run_id,
            attempt_no,
            "tester_generation_exception.txt",
            traceback.format_exc(),
        )
        evidence_refs = list(context_pack.artifact_refs)
        evidence_refs.append(str(trace_path))
        if llm_records:
            evidence_refs.append(
                str(self.workspace.attempt_dir(run_id, attempt_no) / "artifacts" / "llm_calls" / "tester_context_failed.json")
            )
        manifest = self.workspace.load_run_manifest(run_id)
        failure_reason = self._summarize_tester_generation_failure(exc)
        token_budget_override = self.steward.plan_token_expansion(
            target_role="tester",
            failure_reason=str(exc),
            current_requested_max_tokens=2200,
        )
        self.steward.record_skill_outcome(
            run_id,
            attempt_no=attempt_no,
            target_role="tester",
            source_phase="tester",
            success=False,
            outcome_summary=failure_reason,
            retry_count=1,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        self.steward.issue_rework_feedback(
            run_id,
            attempt_no=attempt_no,
            source_phase="tester",
            target_role="tester",
            failure_reason=failure_reason,
            intent_version_id=manifest.current_intent_version_id,
            evidence_refs=evidence_refs,
            token_budget_override=token_budget_override,
        )
        retry = self.steward.handle_retryable_failure(
            run_id,
            phase_name="tester",
            attempt_no=attempt_no,
            failure_reason=failure_reason,
            intent_version_id=manifest.current_intent_version_id,
        )
        if retry["state"] == "retrying":
            return {
                "state": "retry",
                "attempt_no": retry["next_attempt_no"],
                "route_target": "tester",
                "source_phase": "tester",
                "validator_feedback": None,
            }
        return self._final_recovery_result(
            run_id,
            attempt_no,
            phase_name="tester",
            failure_reason=failure_reason,
            dead_letter_snapshot=retry["dead_letter_snapshot"],
            validator_report=None,
            promotion_report=None,
            stop_reason=(
                "Tester exhausted its retry budget while regenerating the test pack."
                if self.steward.language == "en"
                else "Tester 在重生成 test pack 时已耗尽重试预算。"
            ),
        )

    def _run_executor_flow(
        self,
        run_id: str,
        attempt_no: int,
        previous_phase: str,
        *,
        validator_feedback: ValidatorReport | None,
    ) -> dict[str, Any]:
        """Execute implementation generation, sandbox validation, routing, and promotion."""
        merge_manifest_path = self.workspace.attempt_dir(run_id, attempt_no) / "merge_candidate" / "manifest.json"
        self._advance_phase(
            run_id,
            attempt_no,
            current_phase=previous_phase,
            next_phase="executor",
            input_artifact_refs=[
                str(self.workspace.approved_contract_pack_path(run_id, attempt_no)),
                str(self.workspace.approved_test_pack_path(run_id, attempt_no)),
            ],
            output_artifact_refs=[str(merge_manifest_path)],
        )
        self.steward.prepare_skill_selection(
            run_id,
            attempt_no=attempt_no,
            target_role="executor",
            source_phase="executor",
        )
        context_pack = self.context_builder.build_for_executor(run_id, attempt_no)
        try:
            if validator_feedback is None:
                merge_candidate = self.executor.generate_implementation(context_pack)
            else:
                merge_candidate = self.executor.revise_implementation(validator_feedback, context_pack)
        except ExecutorContinuationRequired as exc:
            self._persist_executor_continuation_checkpoint(
                run_id,
                attempt_no,
                exc.checkpoint_payload,
            )
            return {
                "state": "continue",
                "route_target": "executor_continuation",
                "source_phase": "executor",
                "validator_feedback": validator_feedback,
            }
        except Exception as exc:
            return self._handle_executor_generation_failure(
                run_id,
                attempt_no,
                context_pack=context_pack,
                validator_feedback=validator_feedback,
                exc=exc,
            )
        return self._complete_executor_flow_from_merge_candidate(
            run_id,
            attempt_no,
            generation_phase_name="executor",
            activity_phase_name="executor_context",
            context_pack=context_pack,
            merge_candidate=merge_candidate,
            validator_feedback=validator_feedback,
        )
        merge_path = self.workspace.save_attempt_artifact(run_id, attempt_no, "merge_candidate", merge_candidate)
        self._persist_executor_generation_metadata(run_id, attempt_no)
        executor_tokens = self._record_agent_activity(
            run_id,
            attempt_no,
            phase_name="executor_context",
            agent_role="executor",
            context_pack=context_pack,
            output_artifact=merge_candidate,
            agent=self.executor,
        )
        self._record_phase_event(
            run_id,
            attempt_no,
            phase_name="executor",
            status="succeeded",
            input_artifact_refs=context_pack.artifact_refs,
            output_artifact_refs=[str(merge_path)],
        )

        contract_pack = self.workspace.load_attempt_artifact(run_id, attempt_no, "contract_pack")
        preflight_path = self.workspace.attempt_dir(run_id, attempt_no) / "artifacts" / "implementation_preflight.json"
        self._advance_phase(
            run_id,
            attempt_no,
            current_phase="executor",
            next_phase="implementation_preflight",
            input_artifact_refs=[str(merge_path), str(self.workspace.approved_contract_pack_path(run_id, attempt_no))],
            output_artifact_refs=[str(preflight_path)],
        )
        preflight_result = self.implementation_preflight.validate_implementation(merge_candidate, contract_pack)
        preflight_path = self._persist_supporting_json(
            run_id,
            attempt_no,
            "implementation_preflight.json",
            preflight_result.to_dict(),
        )
        if not preflight_result.passed:
            failure_reason = "; ".join(preflight_result.failures) or "implementation preflight failed"
            self.steward.record_skill_outcome(
                run_id,
                attempt_no=attempt_no,
                target_role="executor",
                source_phase="executor",
                success=False,
                outcome_summary=failure_reason,
                retry_count=1,
                input_tokens=executor_tokens["input_tokens"],
                output_tokens=executor_tokens["output_tokens"],
            )
            if self._should_open_intervention_for_implementation_preflight(preflight_result):
                return self._human_intervention_result(
                    run_id,
                    attempt_no,
                    phase_name="implementation_preflight",
                    failure_reason=failure_reason,
                    intent_version_id=merge_candidate.intent_version_id,
                    contract_pack=contract_pack,
                    execution_report=None,
                    validator_report=validator_feedback,
                    evidence_refs=[
                        str(merge_path),
                        str(preflight_path),
                        str(self.workspace.approved_contract_pack_path(run_id, attempt_no)),
                    ],
                )
            retry = self.steward.handle_retryable_failure(
                run_id,
                phase_name="implementation_preflight",
                attempt_no=attempt_no,
                failure_reason=failure_reason,
                intent_version_id=merge_candidate.intent_version_id,
            )
            if retry["state"] == "retrying":
                return {
                    "state": "retry",
                    "attempt_no": retry["next_attempt_no"],
                    "route_target": "executor",
                    "source_phase": "implementation_preflight",
                    "validator_feedback": validator_feedback,
                }
            if self._should_offer_terminal_intervention_for_implementation_preflight(preflight_result):
                return self._human_intervention_result(
                    run_id,
                    attempt_no,
                    phase_name="implementation_preflight",
                    failure_reason=failure_reason,
                    intent_version_id=merge_candidate.intent_version_id,
                    contract_pack=contract_pack,
                    execution_report=None,
                    validator_report=validator_feedback,
                    evidence_refs=[
                        str(merge_path),
                        str(preflight_path),
                        str(self.workspace.approved_contract_pack_path(run_id, attempt_no)),
                    ],
                    dead_letter_snapshot=retry["dead_letter_snapshot"],
                )
            return self._final_recovery_result(
                run_id,
                attempt_no,
                phase_name="implementation_preflight",
                failure_reason=failure_reason,
                dead_letter_snapshot=retry["dead_letter_snapshot"],
                validator_report=None,
                promotion_report=None,
                stop_reason=(
                    "Implementation preflight exhausted its retry budget."
                    if self.steward.language == "en"
                    else "Implementation preflight 已耗尽重试预算。"
                ),
            )

        self._record_phase_event(
            run_id,
            attempt_no,
            phase_name="implementation_preflight",
            status="succeeded",
            input_artifact_refs=[str(merge_path)],
            output_artifact_refs=[str(preflight_path)],
        )

        execution_report_path = self.workspace.execution_report_path(run_id, attempt_no)
        self._advance_phase(
            run_id,
            attempt_no,
            current_phase="implementation_preflight",
            next_phase="executor_harness",
            input_artifact_refs=[
                str(merge_path),
                str(self.workspace.approved_test_pack_path(run_id, attempt_no)),
                str(self.workspace.approved_contract_pack_path(run_id, attempt_no)),
            ],
            output_artifact_refs=[str(execution_report_path)],
        )
        test_pack = self.workspace.load_attempt_artifact(run_id, attempt_no, "test_pack")
        harness = self.harness_factory(self.workspace, run_id, attempt_no)
        execution_report = harness.execute(merge_candidate, test_pack, contract_pack)
        self._record_phase_event(
            run_id,
            attempt_no,
            phase_name="executor_harness",
            status="succeeded" if execution_report.health_check_pass else "failed",
            input_artifact_refs=[str(merge_path)],
            output_artifact_refs=[str(execution_report_path)],
            failure_attribution=None if execution_report.health_check_pass else "sandbox execution failed",
        )

        validator_report_path = self.workspace.attempt_dir(run_id, attempt_no) / "validator_report.json"
        self._advance_phase(
            run_id,
            attempt_no,
            current_phase="executor_harness",
            next_phase="validator",
            input_artifact_refs=[str(execution_report_path), str(self.workspace.approved_test_pack_path(run_id, attempt_no))],
            output_artifact_refs=[str(validator_report_path)],
        )
        judge_context = self.context_builder.build_for_judge(run_id, attempt_no)
        validator_report = self.validator.validate(execution_report, test_pack, judge_context)
        validator_report_path = self.workspace.save_attempt_artifact(run_id, attempt_no, "validator_report", validator_report)
        self._record_agent_activity(
            run_id,
            attempt_no,
            phase_name="judge_context",
            agent_role="judge",
            context_pack=judge_context,
            output_artifact=validator_report,
            agent=getattr(self.validator, "judge", None),
        )
        self._record_phase_event(
            run_id,
            attempt_no,
            phase_name="validator",
            status="succeeded" if validator_report.machine_gate_pass else "failed",
            input_artifact_refs=judge_context.artifact_refs,
            output_artifact_refs=[str(validator_report_path)],
            failure_attribution=validator_report.failure_attribution,
        )

        if not validator_report.machine_gate_pass:
            self.steward.record_skill_outcome(
                run_id,
                attempt_no=attempt_no,
                target_role="executor",
                source_phase="executor",
                success=False,
                outcome_summary=validator_report.failure_attribution or validator_report.suggested_rework or "validator failed",
                retry_count=1,
                input_tokens=executor_tokens["input_tokens"],
                output_tokens=executor_tokens["output_tokens"],
            )
            if self._should_open_intervention_for_runtime_failure(execution_report, validator_report):
                return self._human_intervention_result(
                    run_id,
                    attempt_no,
                    phase_name="validator",
                    failure_reason=validator_report.failure_attribution or validator_report.suggested_rework or "validator failed",
                    intent_version_id=validator_report.intent_version_id,
                    contract_pack=contract_pack,
                    execution_report=execution_report,
                    validator_report=validator_report,
                    evidence_refs=[
                        str(merge_path),
                        str(execution_report_path),
                        str(validator_report_path),
                    ],
                )

            if validator_report.route_target == "human":
                dead_letter = self.steward.escalate_to_human_intervention(
                    run_id,
                    attempt_no=attempt_no,
                    phase_name="validator",
                    failure_reason=validator_report.suggested_rework,
                    intent_version_id=validator_report.intent_version_id,
                )
                return self._final_recovery_result(
                    run_id,
                    attempt_no,
                    phase_name="validator",
                    failure_reason=validator_report.suggested_rework or "validator requested human review",
                    dead_letter_snapshot=dead_letter,
                    validator_report=validator_report,
                    promotion_report=None,
                    stop_reason=(
                        "Validator explicitly routed the run to human review."
                        if self.steward.language == "en"
                        else "Validator 明确要求人工接管。"
                    ),
                )

            retry = self.steward.handle_retryable_failure(
                run_id,
                phase_name="validator",
                attempt_no=attempt_no,
                failure_reason=validator_report.failure_attribution or "validator failed",
                intent_version_id=validator_report.intent_version_id,
            )
            if retry["state"] == "retrying":
                return {
                    "state": "retry",
                    "attempt_no": retry["next_attempt_no"],
                    "route_target": validator_report.route_target,
                    "source_phase": "validator",
                    "validator_feedback": validator_report if validator_report.route_target == "executor" else None,
                }
            return self._final_recovery_result(
                run_id,
                attempt_no,
                phase_name="validator",
                failure_reason=validator_report.failure_attribution or "validator failed",
                dead_letter_snapshot=retry["dead_letter_snapshot"],
                validator_report=validator_report,
                promotion_report=None,
                stop_reason=(
                    "Validator exhausted its retry budget."
                    if self.steward.language == "en"
                    else "Validator 已耗尽重试预算。"
                ),
            )

        promotion_report_path = self.workspace.attempt_dir(run_id, attempt_no) / "promotion_report.json"
        self._advance_phase(
            run_id,
            attempt_no,
            current_phase="validator",
            next_phase="promotion",
            input_artifact_refs=[str(merge_path), str(validator_report_path)],
            output_artifact_refs=[str(promotion_report_path)],
        )
        promotion_report = self.steward.trigger_promotion(
            self.promotion,
            run_id,
            attempt_no,
            validator_report,
        )
        self._record_phase_event(
            run_id,
            attempt_no,
            phase_name="promotion",
            status="completed" if promotion_report.apply_success else "failed",
            input_artifact_refs=[str(merge_path), str(validator_report_path)],
            output_artifact_refs=[str(promotion_report_path)],
            failure_attribution=None if promotion_report.apply_success else promotion_report.conflict_summary,
        )
        if promotion_report.apply_success:
            manifest = self.workspace.load_run_manifest(run_id)
            manifest.current_task_status = TaskStatus.SUCCEEDED.value
            manifest.latest_successful_phase = "promotion"
            manifest.updated_at = utc_now()
            self.workspace.save_run_manifest(run_id, manifest)
            self.steward.record_skill_outcome(
                run_id,
                attempt_no=attempt_no,
                target_role="executor",
                source_phase="executor",
                success=True,
                outcome_summary="promotion succeeded",
                input_tokens=executor_tokens["input_tokens"],
                output_tokens=executor_tokens["output_tokens"],
            )
            return {
                "state": "success",
                "validator_report": validator_report,
                "promotion_report": promotion_report,
            }

        if promotion_report.next_state == "return_to_executor":
            self.steward.record_skill_outcome(
                run_id,
                attempt_no=attempt_no,
                target_role="executor",
                source_phase="executor",
                success=False,
                outcome_summary=promotion_report.conflict_summary or "promotion failed",
                retry_count=1,
                input_tokens=executor_tokens["input_tokens"],
                output_tokens=executor_tokens["output_tokens"],
            )
            retry = self.steward.handle_retryable_failure(
                run_id,
                phase_name="promotion",
                attempt_no=attempt_no,
                failure_reason=promotion_report.conflict_summary or "promotion failed",
                intent_version_id=validator_report.intent_version_id,
            )
            if retry["state"] == "retrying":
                return {
                    "state": "retry",
                    "attempt_no": retry["next_attempt_no"],
                    "route_target": "executor",
                    "source_phase": "promotion",
                    "validator_feedback": None,
                }
            return self._final_recovery_result(
                run_id,
                attempt_no,
                phase_name="promotion",
                failure_reason=promotion_report.conflict_summary or "promotion failed",
                dead_letter_snapshot=retry["dead_letter_snapshot"],
                validator_report=validator_report,
                promotion_report=promotion_report,
                stop_reason=(
                    "Promotion exhausted its retry budget while returning to executor."
                    if self.steward.language == "en"
                    else "Promotion 在回退 executor 前已耗尽重试预算。"
                ),
            )

        self.steward.record_skill_outcome(
            run_id,
            attempt_no=attempt_no,
            target_role="executor",
            source_phase="executor",
            success=False,
            outcome_summary=promotion_report.conflict_summary or promotion_report.next_state,
            retry_count=1,
            input_tokens=executor_tokens["input_tokens"],
            output_tokens=executor_tokens["output_tokens"],
        )
        dead_letter = self.steward.escalate_to_human_intervention(
            run_id,
            attempt_no=attempt_no,
            phase_name="promotion",
            failure_reason=promotion_report.conflict_summary or promotion_report.next_state,
            intent_version_id=validator_report.intent_version_id,
        )
        return self._final_recovery_result(
            run_id,
            attempt_no,
            phase_name="promotion",
            failure_reason=promotion_report.conflict_summary or promotion_report.next_state,
            dead_letter_snapshot=dead_letter,
            validator_report=validator_report,
            promotion_report=promotion_report,
            stop_reason=(
                "Promotion cannot continue on the original chain without manual approval."
                if self.steward.language == "en"
                else "Promotion 无法沿原链路继续，必须等待人工批准。"
            ),
        )

    def _run_executor_continuation_flow(
        self,
        run_id: str,
        attempt_no: int,
        previous_phase: str,
        *,
        validator_feedback: ValidatorReport | None,
    ) -> dict[str, Any]:
        """Resume one truncated executor generation stream from a persisted checkpoint."""
        checkpoint_path = self.workspace.executor_continuation_checkpoint_path(run_id, attempt_no)
        merge_manifest_path = self.workspace.attempt_dir(run_id, attempt_no) / "merge_candidate" / "manifest.json"
        self._advance_phase(
            run_id,
            attempt_no,
            current_phase=previous_phase,
            next_phase="executor_continuation",
            input_artifact_refs=[
                self.workspace.approved_contract_pack_ref(run_id, attempt_no),
                self.workspace.approved_test_pack_ref(run_id, attempt_no),
                self.workspace.executor_continuation_checkpoint_ref(run_id, attempt_no),
            ],
            output_artifact_refs=[str(merge_manifest_path)],
        )
        context_pack = self.context_builder.build_for_executor(run_id, attempt_no)
        checkpoint_payload = self._load_executor_continuation_checkpoint(run_id, attempt_no)
        try:
            merge_candidate = self.executor.continue_implementation(
                context_pack,
                checkpoint_payload,
                validator_feedback=validator_feedback,
            )
        except ExecutorContinuationRequired as exc:
            self._persist_executor_continuation_checkpoint(
                run_id,
                attempt_no,
                exc.checkpoint_payload,
            )
            return {
                "state": "continue",
                "route_target": "executor_continuation",
                "source_phase": "executor_continuation",
                "validator_feedback": validator_feedback,
            }
        except Exception as exc:
            return self._handle_executor_generation_failure(
                run_id,
                attempt_no,
                context_pack=context_pack,
                validator_feedback=validator_feedback,
                exc=exc,
            )
        return self._complete_executor_flow_from_merge_candidate(
            run_id,
            attempt_no,
            generation_phase_name="executor_continuation",
            activity_phase_name="executor_continuation_context",
            context_pack=context_pack,
            merge_candidate=merge_candidate,
            validator_feedback=validator_feedback,
        )

    def _persist_executor_continuation_checkpoint(
        self,
        run_id: str,
        attempt_no: int,
        checkpoint_payload: dict[str, Any],
    ) -> Path:
        """Persist one executor continuation checkpoint through the workspace registry."""
        return self.workspace.save_executor_continuation_checkpoint(run_id, attempt_no, checkpoint_payload)

    def _load_executor_continuation_checkpoint(
        self,
        run_id: str,
        attempt_no: int,
    ) -> dict[str, Any]:
        """Load one executor continuation checkpoint payload from the workspace registry."""
        return self.workspace.load_executor_continuation_checkpoint(run_id, attempt_no)

    def _complete_executor_flow_from_merge_candidate(
        self,
        run_id: str,
        attempt_no: int,
        *,
        generation_phase_name: str,
        activity_phase_name: str,
        context_pack: ContextPack,
        merge_candidate: MergeCandidate,
        validator_feedback: ValidatorReport | None,
    ) -> dict[str, Any]:
        """Run the shared executor tail after implementation generation succeeds."""
        merge_path = self.workspace.save_attempt_artifact(run_id, attempt_no, "merge_candidate", merge_candidate)
        self._persist_executor_generation_metadata(run_id, attempt_no)
        executor_tokens = self._record_agent_activity(
            run_id,
            attempt_no,
            phase_name=activity_phase_name,
            agent_role="executor",
            context_pack=context_pack,
            output_artifact=merge_candidate,
            agent=self.executor,
        )
        self._record_phase_event(
            run_id,
            attempt_no,
            phase_name=generation_phase_name,
            status="succeeded",
            input_artifact_refs=context_pack.artifact_refs,
            output_artifact_refs=[str(merge_path)],
        )

        contract_pack = self.workspace.load_attempt_artifact(run_id, attempt_no, "contract_pack")
        preflight_path = self.workspace.attempt_dir(run_id, attempt_no) / "artifacts" / "implementation_preflight.json"
        self._advance_phase(
            run_id,
            attempt_no,
            current_phase=generation_phase_name,
            next_phase="implementation_preflight",
            input_artifact_refs=[str(merge_path), str(self.workspace.approved_contract_pack_path(run_id, attempt_no))],
            output_artifact_refs=[str(preflight_path)],
        )
        preflight_result = self.implementation_preflight.validate_implementation(merge_candidate, contract_pack)
        preflight_path = self._persist_supporting_json(
            run_id,
            attempt_no,
            "implementation_preflight.json",
            preflight_result.to_dict(),
        )
        if not preflight_result.passed:
            failure_reason = "; ".join(preflight_result.failures) or "implementation preflight failed"
            self.steward.record_skill_outcome(
                run_id,
                attempt_no=attempt_no,
                target_role="executor",
                source_phase="executor",
                success=False,
                outcome_summary=failure_reason,
                retry_count=1,
                input_tokens=executor_tokens["input_tokens"],
                output_tokens=executor_tokens["output_tokens"],
            )
            if self._should_open_intervention_for_implementation_preflight(preflight_result):
                return self._human_intervention_result(
                    run_id,
                    attempt_no,
                    phase_name="implementation_preflight",
                    failure_reason=failure_reason,
                    intent_version_id=merge_candidate.intent_version_id,
                    contract_pack=contract_pack,
                    execution_report=None,
                    validator_report=validator_feedback,
                    evidence_refs=[
                        str(merge_path),
                        str(preflight_path),
                        str(self.workspace.approved_contract_pack_path(run_id, attempt_no)),
                    ],
                )
            retry = self.steward.handle_retryable_failure(
                run_id,
                phase_name="implementation_preflight",
                attempt_no=attempt_no,
                failure_reason=failure_reason,
                intent_version_id=merge_candidate.intent_version_id,
            )
            if retry["state"] == "retrying":
                return {
                    "state": "retry",
                    "attempt_no": retry["next_attempt_no"],
                    "route_target": "executor",
                    "source_phase": "implementation_preflight",
                    "validator_feedback": validator_feedback,
                }
            if self._should_offer_terminal_intervention_for_implementation_preflight(preflight_result):
                return self._human_intervention_result(
                    run_id,
                    attempt_no,
                    phase_name="implementation_preflight",
                    failure_reason=failure_reason,
                    intent_version_id=merge_candidate.intent_version_id,
                    contract_pack=contract_pack,
                    execution_report=None,
                    validator_report=validator_feedback,
                    evidence_refs=[
                        str(merge_path),
                        str(preflight_path),
                        str(self.workspace.approved_contract_pack_path(run_id, attempt_no)),
                    ],
                    dead_letter_snapshot=retry["dead_letter_snapshot"],
                )
            return self._final_recovery_result(
                run_id,
                attempt_no,
                phase_name="implementation_preflight",
                failure_reason=failure_reason,
                dead_letter_snapshot=retry["dead_letter_snapshot"],
                validator_report=None,
                promotion_report=None,
                stop_reason=(
                    "Implementation preflight exhausted its retry budget."
                    if self.steward.language == "en"
                    else "Implementation preflight 宸茶€楀敖閲嶈瘯棰勭畻銆?"
                ),
            )

        self._record_phase_event(
            run_id,
            attempt_no,
            phase_name="implementation_preflight",
            status="succeeded",
            input_artifact_refs=[str(merge_path)],
            output_artifact_refs=[str(preflight_path)],
        )

        execution_report_path = self.workspace.execution_report_path(run_id, attempt_no)
        self._advance_phase(
            run_id,
            attempt_no,
            current_phase="implementation_preflight",
            next_phase="executor_harness",
            input_artifact_refs=[
                str(merge_path),
                str(self.workspace.approved_test_pack_path(run_id, attempt_no)),
                str(self.workspace.approved_contract_pack_path(run_id, attempt_no)),
            ],
            output_artifact_refs=[str(execution_report_path)],
        )
        test_pack = self.workspace.load_attempt_artifact(run_id, attempt_no, "test_pack")
        harness = self.harness_factory(self.workspace, run_id, attempt_no)
        execution_report = harness.execute(merge_candidate, test_pack, contract_pack)
        self._record_phase_event(
            run_id,
            attempt_no,
            phase_name="executor_harness",
            status="succeeded" if execution_report.health_check_pass else "failed",
            input_artifact_refs=[str(merge_path)],
            output_artifact_refs=[str(execution_report_path)],
            failure_attribution=None if execution_report.health_check_pass else "sandbox execution failed",
        )

        validator_report_path = self.workspace.attempt_dir(run_id, attempt_no) / "validator_report.json"
        self._advance_phase(
            run_id,
            attempt_no,
            current_phase="executor_harness",
            next_phase="validator",
            input_artifact_refs=[str(execution_report_path), str(self.workspace.approved_test_pack_path(run_id, attempt_no))],
            output_artifact_refs=[str(validator_report_path)],
        )
        judge_context = self.context_builder.build_for_judge(run_id, attempt_no)
        validator_report = self.validator.validate(execution_report, test_pack, judge_context)
        validator_report_path = self.workspace.save_attempt_artifact(run_id, attempt_no, "validator_report", validator_report)
        self._record_agent_activity(
            run_id,
            attempt_no,
            phase_name="judge_context",
            agent_role="judge",
            context_pack=judge_context,
            output_artifact=validator_report,
            agent=getattr(self.validator, "judge", None),
        )
        self._record_phase_event(
            run_id,
            attempt_no,
            phase_name="validator",
            status="succeeded" if validator_report.machine_gate_pass else "failed",
            input_artifact_refs=judge_context.artifact_refs,
            output_artifact_refs=[str(validator_report_path)],
            failure_attribution=validator_report.failure_attribution,
        )

        if not validator_report.machine_gate_pass:
            self.steward.record_skill_outcome(
                run_id,
                attempt_no=attempt_no,
                target_role="executor",
                source_phase="executor",
                success=False,
                outcome_summary=validator_report.failure_attribution or validator_report.suggested_rework or "validator failed",
                retry_count=1,
                input_tokens=executor_tokens["input_tokens"],
                output_tokens=executor_tokens["output_tokens"],
            )
            if self._should_open_intervention_for_runtime_failure(execution_report, validator_report):
                return self._human_intervention_result(
                    run_id,
                    attempt_no,
                    phase_name="validator",
                    failure_reason=validator_report.failure_attribution or validator_report.suggested_rework or "validator failed",
                    intent_version_id=validator_report.intent_version_id,
                    contract_pack=contract_pack,
                    execution_report=execution_report,
                    validator_report=validator_report,
                    evidence_refs=[
                        str(merge_path),
                        str(execution_report_path),
                        str(validator_report_path),
                    ],
                )

            if validator_report.route_target == "human":
                dead_letter = self.steward.escalate_to_human_intervention(
                    run_id,
                    attempt_no=attempt_no,
                    phase_name="validator",
                    failure_reason=validator_report.suggested_rework,
                    intent_version_id=validator_report.intent_version_id,
                )
                return self._final_recovery_result(
                    run_id,
                    attempt_no,
                    phase_name="validator",
                    failure_reason=validator_report.suggested_rework or "validator requested human review",
                    dead_letter_snapshot=dead_letter,
                    validator_report=validator_report,
                    promotion_report=None,
                    stop_reason=(
                        "Validator explicitly routed the run to human review."
                        if self.steward.language == "en"
                        else "Validator 鏄庣‘瑕佹眰浜哄伐鎺ョ銆?"
                    ),
                )

            retry = self.steward.handle_retryable_failure(
                run_id,
                phase_name="validator",
                attempt_no=attempt_no,
                failure_reason=validator_report.failure_attribution or "validator failed",
                intent_version_id=validator_report.intent_version_id,
            )
            if retry["state"] == "retrying":
                return {
                    "state": "retry",
                    "attempt_no": retry["next_attempt_no"],
                    "route_target": validator_report.route_target,
                    "source_phase": "validator",
                    "validator_feedback": validator_report if validator_report.route_target == "executor" else None,
                }
            return self._final_recovery_result(
                run_id,
                attempt_no,
                phase_name="validator",
                failure_reason=validator_report.failure_attribution or "validator failed",
                dead_letter_snapshot=retry["dead_letter_snapshot"],
                validator_report=validator_report,
                promotion_report=None,
                stop_reason=(
                    "Validator exhausted its retry budget."
                    if self.steward.language == "en"
                    else "Validator 宸茶€楀敖閲嶈瘯棰勭畻銆?"
                ),
            )

        promotion_report_path = self.workspace.attempt_dir(run_id, attempt_no) / "promotion_report.json"
        self._advance_phase(
            run_id,
            attempt_no,
            current_phase="validator",
            next_phase="promotion",
            input_artifact_refs=[str(merge_path), str(validator_report_path)],
            output_artifact_refs=[str(promotion_report_path)],
        )
        promotion_report = self.steward.trigger_promotion(
            self.promotion,
            run_id,
            attempt_no,
            validator_report,
        )
        self._record_phase_event(
            run_id,
            attempt_no,
            phase_name="promotion",
            status="completed" if promotion_report.apply_success else "failed",
            input_artifact_refs=[str(merge_path), str(validator_report_path)],
            output_artifact_refs=[str(promotion_report_path)],
            failure_attribution=None if promotion_report.apply_success else promotion_report.conflict_summary,
        )
        if promotion_report.apply_success:
            manifest = self.workspace.load_run_manifest(run_id)
            manifest.current_task_status = TaskStatus.SUCCEEDED.value
            manifest.latest_successful_phase = "promotion"
            manifest.updated_at = utc_now()
            self.workspace.save_run_manifest(run_id, manifest)
            self.steward.record_skill_outcome(
                run_id,
                attempt_no=attempt_no,
                target_role="executor",
                source_phase="executor",
                success=True,
                outcome_summary="promotion succeeded",
                input_tokens=executor_tokens["input_tokens"],
                output_tokens=executor_tokens["output_tokens"],
            )
            return {
                "state": "success",
                "validator_report": validator_report,
                "promotion_report": promotion_report,
            }

        if promotion_report.next_state == "return_to_executor":
            self.steward.record_skill_outcome(
                run_id,
                attempt_no=attempt_no,
                target_role="executor",
                source_phase="executor",
                success=False,
                outcome_summary=promotion_report.conflict_summary or "promotion failed",
                retry_count=1,
                input_tokens=executor_tokens["input_tokens"],
                output_tokens=executor_tokens["output_tokens"],
            )
            retry = self.steward.handle_retryable_failure(
                run_id,
                phase_name="promotion",
                attempt_no=attempt_no,
                failure_reason=promotion_report.conflict_summary or "promotion failed",
                intent_version_id=validator_report.intent_version_id,
            )
            if retry["state"] == "retrying":
                return {
                    "state": "retry",
                    "attempt_no": retry["next_attempt_no"],
                    "route_target": "executor",
                    "source_phase": "promotion",
                    "validator_feedback": None,
                }
            return self._final_recovery_result(
                run_id,
                attempt_no,
                phase_name="promotion",
                failure_reason=promotion_report.conflict_summary or "promotion failed",
                dead_letter_snapshot=retry["dead_letter_snapshot"],
                validator_report=validator_report,
                promotion_report=promotion_report,
                stop_reason=(
                    "Promotion exhausted its retry budget while returning to executor."
                    if self.steward.language == "en"
                    else "Promotion 鍦ㄥ洖閫€ executor 鍓嶅凡鑰楀敖閲嶈瘯棰勭畻銆?"
                ),
            )

        self.steward.record_skill_outcome(
            run_id,
            attempt_no=attempt_no,
            target_role="executor",
            source_phase="executor",
            success=False,
            outcome_summary=promotion_report.conflict_summary or promotion_report.next_state,
            retry_count=1,
            input_tokens=executor_tokens["input_tokens"],
            output_tokens=executor_tokens["output_tokens"],
        )
        dead_letter = self.steward.escalate_to_human_intervention(
            run_id,
            attempt_no=attempt_no,
            phase_name="promotion",
            failure_reason=promotion_report.conflict_summary or promotion_report.next_state,
            intent_version_id=validator_report.intent_version_id,
        )
        return self._final_recovery_result(
            run_id,
            attempt_no,
            phase_name="promotion",
            failure_reason=promotion_report.conflict_summary or promotion_report.next_state,
            dead_letter_snapshot=dead_letter,
            validator_report=validator_report,
            promotion_report=promotion_report,
            stop_reason=(
                "Promotion cannot continue on the original chain without manual approval."
                if self.steward.language == "en"
                else "Promotion 鏃犳硶娌垮師閾捐矾缁х画锛屽繀椤荤瓑寰呬汉宸ユ壒鍑嗐€?"
            ),
        )

    def _handle_executor_generation_failure(
        self,
        run_id: str,
        attempt_no: int,
        *,
        context_pack: ContextPack,
        validator_feedback: ValidatorReport | None,
        exc: Exception,
    ) -> dict[str, Any]:
        """Convert Executor generation exceptions into Steward-managed loop-back feedback instead of raw crashes."""
        llm_records = self._persist_agent_traces(run_id, attempt_no, phase_name="executor_context_failed", agent=self.executor)
        input_tokens = sum(int(record.get("input_tokens", 0)) for record in llm_records) if llm_records else context_pack.actual_token_count
        output_tokens = sum(int(record.get("output_tokens", 0)) for record in llm_records)
        self.token_monitor.record_usage(
            run_id,
            attempt_no,
            phase_name="executor_context_failed",
            agent_role="executor",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        trace_path = self.workspace.write_supporting_artifact(
            run_id,
            attempt_no,
            "executor_generation_exception.txt",
            traceback.format_exc(),
        )
        evidence_refs = list(context_pack.artifact_refs)
        evidence_refs.append(str(trace_path))
        if llm_records:
            evidence_refs.append(
                str(self.workspace.attempt_dir(run_id, attempt_no) / "artifacts" / "llm_calls" / "executor_context_failed.json")
            )
        manifest = self.workspace.load_run_manifest(run_id)
        failure_reason = self._summarize_executor_generation_failure(exc)
        diagnostics = self._executor_failure_diagnostics(exc)
        if diagnostics:
            diagnostics["shape_failure_repeat"] = False
            failure_fingerprint = diagnostics.get("failure_fingerprint")
            if isinstance(failure_fingerprint, str) and failure_fingerprint:
                diagnostics["shape_failure_repeat"] = self.steward.has_repeated_failure_fingerprint(
                    run_id,
                    target_role="executor",
                    source_phase="executor",
                    failure_fingerprint=failure_fingerprint,
                    before_attempt_no=attempt_no,
                )
            diagnostics_path = self._persist_supporting_json(
                run_id,
                attempt_no,
                "executor_patch_protocol_failure.json",
                diagnostics,
            )
            evidence_refs.append(str(diagnostics_path))
        if self._looks_like_transport_failure_reason(failure_reason):
            diagnostics = {
                **diagnostics,
                **self.steward.transport_failure_context(
                    run_id,
                    source_phase="executor",
                    before_attempt_no=attempt_no,
                ),
            }
        token_budget_override = self.steward.plan_token_expansion(
            target_role="executor",
            failure_reason=str(exc),
            current_requested_max_tokens=3200,
        )
        self.steward.record_skill_outcome(
            run_id,
            attempt_no=attempt_no,
            target_role="executor",
            source_phase="executor",
            success=False,
            outcome_summary=failure_reason,
            retry_count=1,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        if self._should_open_intervention_for_executor_failure(exc, failure_reason):
            contract_pack = self.workspace.load_attempt_artifact(run_id, attempt_no, "contract_pack")
            return self._human_intervention_result(
                run_id,
                attempt_no,
                phase_name="executor",
                failure_reason=failure_reason,
                intent_version_id=manifest.current_intent_version_id,
                contract_pack=contract_pack,
                execution_report=None,
                validator_report=validator_feedback,
                evidence_refs=evidence_refs,
                diagnostics=diagnostics,
            )
        self.steward.issue_rework_feedback(
            run_id,
            attempt_no=attempt_no,
            source_phase="executor",
            target_role="executor",
            failure_reason=failure_reason,
            intent_version_id=manifest.current_intent_version_id,
            evidence_refs=evidence_refs,
            token_budget_override=token_budget_override,
            diagnostics=diagnostics,
        )
        retry = self.steward.handle_retryable_failure(
            run_id,
            phase_name="executor",
            attempt_no=attempt_no,
            failure_reason=failure_reason,
            intent_version_id=manifest.current_intent_version_id,
        )
        if retry["state"] == "retrying":
            return {
                "state": "retry",
                "attempt_no": retry["next_attempt_no"],
                "route_target": "executor",
                "source_phase": "executor",
                "validator_feedback": validator_feedback,
            }
        contract_pack = self.workspace.load_attempt_artifact(run_id, attempt_no, "contract_pack")
        return self._human_intervention_result(
            run_id,
            attempt_no,
            phase_name="executor",
            failure_reason=failure_reason,
            intent_version_id=manifest.current_intent_version_id,
            contract_pack=contract_pack,
            execution_report=None,
            validator_report=validator_feedback,
            evidence_refs=evidence_refs,
            dead_letter_snapshot=retry["dead_letter_snapshot"],
            diagnostics=diagnostics,
        )

    def _should_open_intervention_for_implementation_preflight(self, preflight_result: PreflightResult) -> bool:
        """Return whether Steward should stop for a human solution on implementation preflight failures."""
        rendered = " ".join(preflight_result.failures).lower()
        markers = (
            "undeclared third-party imports",
            "未声明的第三方导入",
            "syntax error in",
            "存在语法错误",
        )
        return any(marker in rendered for marker in markers)

    def _should_offer_terminal_intervention_for_implementation_preflight(self, preflight_result: PreflightResult) -> bool:
        """Return whether an exhausted implementation-preflight loop should still surface intervention options."""
        rendered = " ".join(preflight_result.failures).lower()
        markers = (
            "undeclared third-party imports",
            "未声明第三方依赖",
            "syntax error in",
            "存在语法错误",
        )
        return any(marker in rendered for marker in markers)

    def _should_open_intervention_for_runtime_failure(
        self,
        execution_report: Any,
        validator_report: ValidatorReport,
    ) -> bool:
        """Return whether a runtime or validation failure should open a Steward intervention briefing."""
        if not execution_report.health_check_pass:
            return True
        rendered = " ".join(
            filter(
                None,
                [
                    validator_report.failure_attribution or "",
                    validator_report.suggested_rework or "",
                    " ".join(validator_report.blocker_failures),
                ],
            )
        ).lower()
        runtime_markers = (
            "runtime",
            "implementation_defect",
            "module not found",
            "modulenotfounderror",
            "importerror",
            "traceback",
        )
        return any(marker in rendered for marker in runtime_markers)

    def _human_intervention_result(
        self,
        run_id: str,
        attempt_no: int,
        *,
        phase_name: str,
        failure_reason: str,
        intent_version_id: str,
        contract_pack: ContractPack | None,
        execution_report: ExecutionReport | None,
        validator_report: ValidatorReport | None,
        evidence_refs: list[str],
        dead_letter_snapshot: DeadLetterSnapshot | None = None,
        diagnostics: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Auto-apply a Steward intervention unless bounded recovery should stop."""
        diagnostics = {
            "approval_required": True,
            "repair_stage": True,
            **(diagnostics or {}),
        }
        dead_letter = dead_letter_snapshot or self.steward.escalate_to_human_intervention(
            run_id,
            attempt_no=attempt_no,
            phase_name=phase_name,
            failure_reason=failure_reason,
            intent_version_id=intent_version_id,
            diagnostics=diagnostics,
        )
        if (
            dead_letter_snapshot is not None
            and diagnostics
            and diagnostics.get("failure_fingerprint")
            and dead_letter.failure_fingerprint is None
        ):
            dead_letter.failure_fingerprint = str(diagnostics["failure_fingerprint"])
            self.workspace.save_dead_letter_snapshot(run_id, dead_letter)
        briefing = self.steward.create_intervention_briefing(
            run_id,
            attempt_no=attempt_no,
            source_phase=phase_name,
            failure_reason=failure_reason,
            intent_version=self.workspace.load_current_intent_version(run_id),
            contract_pack=contract_pack,
            execution_report=execution_report,
            validator_report=validator_report,
            evidence_refs=evidence_refs + [str(self.workspace.run_dir(run_id) / "dead_letter_snapshot.json")],
            diagnostics=diagnostics,
        )
        self._emit_event(
            "intervention_briefing_created",
            run_id=run_id,
            attempt_no=attempt_no,
            source_phase=phase_name,
            issue_type=briefing.issue_type,
            recommended_option_id=briefing.recommended_option_id,
        )
        if self.steward.should_stop_auto_recovery(
            run_id,
            attempt_no=attempt_no,
            briefing=briefing,
        ):
            report = self.steward.create_final_recovery_report(
                run_id,
                attempt_no=attempt_no,
                source_phase=phase_name,
                failure_reason=failure_reason,
                dead_letter_snapshot=dead_letter,
                intervention_briefing=briefing,
                stop_reason=self._auto_recovery_stop_reason(briefing),
            )
            self._emit_event(
                "final_recovery_report_created",
                run_id=run_id,
                attempt_no=attempt_no,
                source_phase=phase_name,
                route_target=report.recommended_route_target,
            )
            return {
                "state": "human",
                "dead_letter_snapshot": dead_letter,
                "validator_report": validator_report,
                "promotion_report": None,
                "intervention_briefing": briefing,
                "final_recovery_report": report,
            }

        decision = self.steward.auto_choose_intervention_option(
            run_id,
            attempt_no=attempt_no,
        )
        self._emit_event(
            "intervention_auto_applied",
            run_id=run_id,
            attempt_no=attempt_no,
            source_phase=phase_name,
            option_id=decision.option_id,
            route_target=decision.route_target,
        )
        return {
            "state": "retry",
            "attempt_no": decision.next_attempt_no,
            "route_target": decision.route_target,
            "source_phase": "human_intervention_resolution",
            "validator_feedback": self._validator_feedback_from_resolution(decision),
            "resolution_decision": decision,
        }

    def _validator_feedback_from_resolution(self, resolution: ResolutionDecision) -> ValidatorReport | None:
        """Load prior validator feedback when a human-selected resolution routes back through Executor."""
        if resolution.route_target != "executor" or not resolution.validator_feedback_ref:
            return None
        path = Path(resolution.validator_feedback_ref)
        if not path.exists():
            return None
        return from_dict(ValidatorReport, json.loads(path.read_text(encoding="utf-8")))

    def _validator_feedback_for_route(self, run_id: str, *, route_target: str, before_attempt_no: int) -> ValidatorReport | None:
        """Load the latest validator feedback when rerouting directly back into Executor."""
        if route_target != "executor":
            return None
        validator_path = self.workspace.latest_attempt_artifact_path(
            run_id,
            "validator_report",
            before_attempt_no=before_attempt_no,
        )
        if validator_path is None or not validator_path.exists():
            return None
        return from_dict(ValidatorReport, json.loads(validator_path.read_text(encoding="utf-8")))

    def _resume_from_final_recovery_decision(
        self,
        run_id: str,
        *,
        source_attempt_no: int,
        route_target: str,
        change_request: str,
        gate_inputs: GateInputProvider | Mapping[str, Any] | None,
    ) -> PipelineOutcome:
        """Resume the original control chain after a human approves the final recovery report."""
        manifest = self.workspace.load_run_manifest(run_id)
        report = self.workspace.load_final_recovery_report(run_id, source_attempt_no)
        decision_path = (
            self.workspace.attempt_dir(run_id, source_attempt_no)
            / "artifacts"
            / self.workspace.final_recovery_decision_relative_path()
        )
        self.steward.issue_rework_feedback(
            run_id,
            attempt_no=source_attempt_no,
            source_phase=report.source_phase,
            target_role=route_target,
            failure_reason=report.failure_reason,
            intent_version_id=manifest.current_intent_version_id,
            evidence_refs=list(report.evidence_refs) + [str(decision_path)],
            change_request_override=change_request,
            summary_override=(
                f"Final recovery approval resumed the run through `{route_target}`."
                if self.steward.language == "en"
                else f"最终恢复报告已获批准，系统将沿 `{route_target}` 继续执行。"
            ),
        )
        next_attempt_no = self.workspace.create_attempt(run_id)
        self._prime_attempt_for_route(
            run_id,
            from_attempt_no=source_attempt_no,
            to_attempt_no=next_attempt_no,
            route_target=route_target,
        )
        return self._run_from_route(
            run_id,
            attempt_no=next_attempt_no,
            route=route_target,
            previous_phase="final_recovery_approval",
            gate_inputs=gate_inputs,
            validator_feedback=self._validator_feedback_for_route(
                run_id,
                route_target=route_target,
                before_attempt_no=source_attempt_no,
            ),
            resolution_decision=None,
        )

    def _final_recovery_result(
        self,
        run_id: str,
        attempt_no: int,
        *,
        phase_name: str,
        failure_reason: str,
        dead_letter_snapshot: DeadLetterSnapshot,
        validator_report: ValidatorReport | None,
        promotion_report: PromotionReport | None,
        stop_reason: str,
    ) -> dict[str, Any]:
        """Convert a dead-lettered failure into the terminal final recovery surface."""
        report = self.steward.create_final_recovery_report(
            run_id,
            attempt_no=attempt_no,
            source_phase=phase_name,
            failure_reason=failure_reason,
            dead_letter_snapshot=dead_letter_snapshot,
            intervention_briefing=None,
            stop_reason=stop_reason,
        )
        self._emit_event(
            "final_recovery_report_created",
            run_id=run_id,
            attempt_no=attempt_no,
            source_phase=phase_name,
            route_target=report.recommended_route_target,
        )
        return {
            "state": "human",
            "dead_letter_snapshot": dead_letter_snapshot,
            "validator_report": validator_report,
            "promotion_report": promotion_report,
            "final_recovery_report": report,
        }

    def _auto_recovery_stop_reason(self, briefing: InterventionBriefing) -> str:
        """Explain why the pipeline stopped auto-rerouting and opened the final report."""
        if briefing.issue_type == "structured_output_truncation":
            return (
                "Structured output hit the model output limit again after bounded recovery."
                if self.steward.language == "en"
                else "缁撴瀯鍖栬緭鍑哄湪鏈夐檺鎭㈠鍚庡啀娆″懡涓簡妯″瀷杈撳嚭闀垮害闄愬埗銆€?"
            )
        if briefing.issue_type == "transport_failure" and briefing.auto_scope_reduction_applied:
            return (
                "Transport failure persisted after the executor scope was already reduced."
                if self.steward.language == "en"
                else "Executor 已经执行过缩范围后，transport failure 仍持续出现。"
            )
        if briefing.issue_type == "artifact_shape_failure" and briefing.failure_fingerprint:
            return (
                "The same payload-shape failure fingerprint repeated after bounded recovery."
                if self.steward.language == "en"
                else "同一 payload shape failure fingerprint 在有限恢复后再次出现。"
            )
        return (
            "Automation detected a repeated recovery loop and stopped before replaying it again."
            if self.steward.language == "en"
            else "系统检测到恢复链路开始重复循环，因此在再次重放前停止。"
        )

    def _summarize_executor_generation_failure(self, exc: Exception) -> str:
        """Convert raw Executor exceptions into concise Steward-facing retry reasons."""
        if isinstance(exc, TruncatedStructuredOutputError):
            return str(exc)
        if isinstance(exc, ArtifactShapeError):
            return str(exc)
        if isinstance(exc, PatchPayloadShapeError):
            return str(exc)
        if isinstance(exc, GeneratedFileValidationError):
            return str(exc)
        message = str(exc).strip() or exc.__class__.__name__
        if "did not return a valid JSON object" in message:
            return (
                "Executor returned a truncated or invalid MergeCandidate JSON payload. "
                "Regenerate the implementation as one complete JSON object, preserving required MergeCandidate fields "
                "such as changed_files, entry_point, run_command, base_revision, and base_tree_fingerprint."
            )
        return message

    def _should_open_intervention_for_executor_failure(self, exc: Exception, failure_reason: str) -> bool:
        """Return whether the Executor failure should stop for a human-approved repair plan."""
        if isinstance(exc, (TruncatedStructuredOutputError, ArtifactShapeError, PatchPayloadShapeError, GeneratedFileValidationError)):
            return True
        lowered = failure_reason.lower()
        if self._looks_like_transport_failure_reason(failure_reason):
            return True
        return (
            "valid json object" in lowered
            or "mergecandidate json payload" in lowered
            or "truncated or invalid" in lowered
        )

    def _looks_like_transport_failure_reason(self, failure_reason: str) -> bool:
        """Return whether an Executor failure happened in provider transport rather than artifact semantics."""
        lowered = failure_reason.lower()
        markers = (
            "timed out",
            "remote end closed connection",
            "transport",
            "connection reset",
            "remote disconnected",
            "unexpected_eof_while_reading",
            "ssl",
            "urlopen error",
        )
        return any(marker in lowered for marker in markers)

    def _executor_failure_diagnostics(self, exc: Exception) -> dict[str, Any]:
        """Extract structured diagnostics for Executor failures that can drive intervention routing."""
        if isinstance(exc, TruncatedStructuredOutputError):
            return {
                "path": exc.path,
                "patch_index": exc.patch_index,
                "missing_fields": list(exc.missing_fields),
                "failure_fingerprint": exc.failure_fingerprint,
                "truncation_detected": True,
                "requested_max_tokens": exc.requested_max_tokens,
                "output_tokens": exc.output_tokens,
                "finish_reason": exc.finish_reason,
                "detail": exc.detail,
            }
        if not isinstance(exc, PatchPayloadShapeError):
            return {}
        return {
            "path": exc.path,
            "patch_index": exc.patch_index,
            "missing_fields": list(exc.missing_fields),
            "normalization_applied": exc.normalization_applied,
            "normalization_notes": list(exc.normalization_notes),
            "failure_fingerprint": exc.failure_fingerprint,
            "raw_payload": dict(exc.raw_payload or {}),
            "normalized_payload": dict(exc.normalized_payload or {}),
            "detail": exc.detail,
        }

    def _summarize_architect_generation_failure(self, exc: Exception) -> str:
        """Normalize an Architect generation exception into a concise schema-aware failure reason."""
        if isinstance(exc, TruncatedStructuredOutputError):
            return str(exc)
        if isinstance(exc, ArtifactShapeError):
            return str(exc)
        if isinstance(exc, TypeError) and "ExternalInteraction.__init__()" in str(exc):
            return (
                "Generated ContractPack contains incomplete `declared_external_interactions` items. "
                "Each ExternalInteraction must include `interaction_type`, `target`, `purpose`, and `mock_available`."
            )
        message = str(exc).strip() or exc.__class__.__name__
        if "did not return a valid JSON object" in message:
            return (
                "Architect returned a truncated or invalid ContractPack JSON payload. "
                "Regenerate the contract as one complete JSON object, preserving required ContractPack fields "
                "such as interface_constraints, data_constraints, module_boundaries, dependency_requirements, "
                "testing_strategy, declared_external_interactions, and review_metadata."
            )
        return f"{exc.__class__.__name__}: {exc}"

    def _run_gate(
        self,
        run_id: str,
        attempt_no: int,
        *,
        gate_name: str,
        draft_artifact_name: str,
        agent: Architect | Tester,
        preflight_result: PreflightResult | None,
        gate_inputs: GateInputProvider | Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        """Open a gate, feed scripted inputs, and return the resulting approval state."""
        session = self.steward.open_gate(
            run_id,
            attempt_no,
            gate_name=gate_name,
            draft_artifact_name=draft_artifact_name,
            agent=agent,
            preflight_result=preflight_result,
        )
        self._persist_agent_traces(run_id, attempt_no, phase_name=f"{gate_name}_open", agent=agent)
        briefing = self.workspace.load_gatekeeper_briefing(run_id, attempt_no, gate_name)
        self._emit_event(
            "gate_opened",
            run_id=run_id,
            attempt_no=attempt_no,
            gate_name=gate_name,
            briefing_ref=briefing.artifact_ref,
        )
        if self.gate_driver is not None:
            result = self.gate_driver.interact(
                run_id=run_id,
                attempt_no=attempt_no,
                gate_name=gate_name,
                session=session,
                briefing=briefing,
                process_input=lambda command: self.steward.process_gate_input(
                    run_id,
                    attempt_no,
                    gate_name=gate_name,
                    draft_artifact_name=draft_artifact_name,
                    input_text=command,
                    agent=agent,
                ),
            )
            self._persist_agent_traces(run_id, attempt_no, phase_name=f"{gate_name}_interactive", agent=agent)
            decision = result.get("decision")
            if decision is None:
                raise ValueError(f"{gate_name} interactive driver did not produce a terminal decision")
            return self._finalize_gate_result(
                run_id,
                attempt_no,
                gate_name=gate_name,
                draft_artifact_name=draft_artifact_name,
                briefing=briefing,
                result=result,
            )
        commands = self._gate_commands(gate_inputs, gate_name, attempt_no, session, briefing)
        for index, command in enumerate(commands, start=1):
            result = self.steward.process_gate_input(
                run_id,
                attempt_no,
                gate_name=gate_name,
                draft_artifact_name=draft_artifact_name,
                input_text=command,
                agent=agent,
            )
            self._persist_agent_traces(run_id, attempt_no, phase_name=f"{gate_name}_input_{index}", agent=agent)
            decision = result.get("decision")
            if decision is None:
                continue
            return self._finalize_gate_result(
                run_id,
                attempt_no,
                gate_name=gate_name,
                draft_artifact_name=draft_artifact_name,
                briefing=briefing,
                result=result,
            )
        raise ValueError(f"{gate_name} did not receive a terminal /approve or /reject command")

    def _finalize_gate_result(
        self,
        run_id: str,
        attempt_no: int,
        *,
        gate_name: str,
        draft_artifact_name: str,
        briefing: GatekeeperBriefing,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        """Convert a terminal gate result into the pipeline's routing state and audit records."""
        decision = result["decision"]
        decision_path = self.workspace.attempt_dir(run_id, attempt_no) / "gate_decisions" / f"{gate_name}.json"
        output_refs = [str(decision_path)]
        if decision.approved_artifact_ref:
            output_refs.append(decision.approved_artifact_ref)
        self._record_phase_event(
            run_id,
            attempt_no,
            phase_name=gate_name,
            status=TaskStatus.APPROVED_BY_HUMAN.value
            if decision.decision != "reject_for_regen"
            else TaskStatus.REJECTED_BY_HUMAN.value,
            input_artifact_refs=[briefing.artifact_ref],
            output_artifact_refs=output_refs,
            failure_attribution=None if decision.decision != "reject_for_regen" else decision.review_notes,
        )
        self._emit_event(
            "gate_closed",
            run_id=run_id,
            attempt_no=attempt_no,
            gate_name=gate_name,
            decision=decision.decision,
            route_target=decision.route_target,
        )
        if decision.decision == "reject_for_regen":
            return {
                "state": "rejected",
                "attempt_no": result["new_attempt_no"],
                "route_target": decision.route_target,
            }
        return {"state": "approved"}

    def _gate_commands(
        self,
        gate_inputs: GateInputProvider | Mapping[str, Any] | None,
        gate_name: str,
        attempt_no: int,
        session: GateSession,
        briefing: GatekeeperBriefing,
    ) -> list[str]:
        """Resolve the scripted command list for one gate session and attempt."""
        if gate_inputs is None:
            return ["/auto-review"]
        if callable(gate_inputs):
            return list(gate_inputs(gate_name, attempt_no, session, briefing))
        commands = gate_inputs.get(gate_name)
        if commands is None:
            return ["/auto-review"]
        if isinstance(commands, list) and commands and isinstance(commands[0], list):
            next_commands = commands.pop(0)
            return list(next_commands)
        if isinstance(commands, tuple) and commands and isinstance(commands[0], list):
            return list(commands[0])
        return list(commands)

    def _prime_attempt_for_route(
        self,
        run_id: str,
        *,
        from_attempt_no: int,
        to_attempt_no: int,
        route_target: str,
    ) -> None:
        """Bind approved upstream artifacts into a new attempt before rerouting downstream work."""
        if route_target in {"tester", "executor"}:
            try:
                self.workspace.bind_attempt_artifact_from_run(
                    run_id,
                    to_attempt_no,
                    "contract_pack",
                    source_attempt_no=from_attempt_no,
                )
            except FileNotFoundError:
                contract_pack = self.workspace.load_attempt_artifact(run_id, from_attempt_no, "contract_pack")
                self.workspace.save_attempt_artifact(
                    run_id,
                    to_attempt_no,
                    "contract_pack",
                    contract_pack,
                    source_attempt_no=from_attempt_no,
                )
        if route_target == "executor":
            try:
                self.workspace.bind_attempt_artifact_from_run(
                    run_id,
                    to_attempt_no,
                    "test_pack",
                    source_attempt_no=from_attempt_no,
                )
            except FileNotFoundError:
                test_pack = self.workspace.load_attempt_artifact(run_id, from_attempt_no, "test_pack")
                self.workspace.save_attempt_artifact(
                    run_id,
                    to_attempt_no,
                    "test_pack",
                    test_pack,
                    source_attempt_no=from_attempt_no,
                )

    def _record_agent_activity(
        self,
        run_id: str,
        attempt_no: int,
        phase_name: str,
        agent_role: str,
        context_pack: ContextPack,
        output_artifact: Any,
        agent: Any,
    ) -> dict[str, int]:
        """Persist agent traces, record token usage, and return the observed token totals."""
        llm_records = self._persist_agent_traces(run_id, attempt_no, phase_name=phase_name, agent=agent)
        if llm_records:
            input_tokens = sum(int(record.get("input_tokens", 0)) for record in llm_records)
            output_tokens = sum(int(record.get("output_tokens", 0)) for record in llm_records)
        else:
            input_tokens = context_pack.actual_token_count
            output_tokens = self._estimate_tokens(output_artifact)
        self.token_monitor.record_usage(
            run_id,
            attempt_no,
            phase_name=phase_name,
            agent_role=agent_role,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        return {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
        }

    def _advance_phase(
        self,
        run_id: str,
        attempt_no: int,
        *,
        current_phase: str,
        next_phase: str,
        input_artifact_refs: list[str],
        output_artifact_refs: list[str],
    ) -> None:
        """Advance the control plane and emit a UI-friendly phase-start event."""
        self.run_driver.advance(
            run_id,
            attempt_no,
            current_phase=current_phase,
            next_phase=next_phase,
            input_artifact_refs=input_artifact_refs,
            output_artifact_refs=output_artifact_refs,
        )
        self._emit_event(
            "phase_started",
            run_id=run_id,
            attempt_no=attempt_no,
            phase_name=next_phase,
            source_phase=current_phase,
        )

    def _persist_agent_traces(
        self,
        run_id: str,
        attempt_no: int,
        *,
        phase_name: str,
        agent: Any,
    ) -> list[dict[str, Any]]:
        """Persist buffered LLM call traces for one agent if the agent exposes them."""
        drain = getattr(agent, "drain_llm_call_records", None)
        if drain is None:
            return []
        records = list(drain())
        if not records:
            return []
        self._persist_supporting_json(
            run_id,
            attempt_no,
            f"llm_calls/{phase_name}.json",
            {"phase_name": phase_name, "records": records},
        )
        return records

    def _persist_executor_generation_metadata(self, run_id: str, attempt_no: int) -> None:
        """Persist Executor blueprint/file-generation metadata and emit granular progress events."""
        drain = getattr(self.executor, "drain_generation_metadata", None)
        if drain is None:
            return
        metadata = drain()
        if not metadata:
            return
        blueprint = metadata.blueprint
        if isinstance(blueprint, dict):
            self._persist_supporting_json(
                run_id,
                attempt_no,
                "executor_blueprint.json",
                blueprint,
            )
            self._emit_event(
                "executor_blueprint_ready",
                run_id=run_id,
                attempt_no=attempt_no,
                file_plan_count=len(blueprint.get("changed_file_plans", [])),
            )
        file_patch_plans = metadata.file_patch_plans
        if file_patch_plans:
            self._persist_supporting_json(
                run_id,
                attempt_no,
                "executor_file_patch_plans.json",
                {"files": list(file_patch_plans)},
            )
            for item in file_patch_plans:
                self._emit_event(
                    "executor_patch_plan_ready",
                    run_id=run_id,
                    attempt_no=attempt_no,
                    path=item.get("path", "unknown"),
                    operation=item.get("operation", "unknown"),
                    patch_count=len(item.get("patches", [])),
                )
        patch_protocol_records = metadata.patch_protocol_records
        if patch_protocol_records:
            self._persist_supporting_json(
                run_id,
                attempt_no,
                "executor_patch_protocol_records.json",
                {"records": list(patch_protocol_records)},
            )
        file_generation_report = metadata.file_generation_report
        if file_generation_report:
            self._persist_supporting_json(
                run_id,
                attempt_no,
                "executor_file_generation_report.json",
                {"files": [item.to_dict() for item in file_generation_report]},
            )
            for item in file_generation_report:
                self._emit_event(
                    "executor_file_generated",
                    run_id=run_id,
                    attempt_no=attempt_no,
                    path=item.path,
                    final_status=item.final_status,
                    generation_attempts=len(item.attempts),
                    issue_count=item.issue_count,
                )

    def _estimate_tokens(self, payload: Any) -> int:
        """Estimate token count from serialized payload length when no backend usage is available."""
        if hasattr(payload, "to_dict"):
            rendered = json.dumps(payload.to_dict(), sort_keys=True, ensure_ascii=True)
        else:
            rendered = json.dumps(payload, sort_keys=True, ensure_ascii=True)
        return max(1, (len(rendered) + 3) // 4)

    def _persist_supporting_json(
        self,
        run_id: str,
        attempt_no: int,
        relative_path: str,
        payload: dict[str, Any],
    ) -> Path:
        """Persist one ad hoc JSON artifact under the attempt artifacts directory."""
        return self.workspace.write_supporting_artifact(
            run_id,
            attempt_no,
            relative_path,
            json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True),
        )

    def _summarize_tester_generation_failure(self, exc: Exception) -> str:
        """Normalize a Tester generation exception into a concise schema-aware failure reason."""
        if isinstance(exc, TruncatedStructuredOutputError):
            return str(exc)
        if isinstance(exc, ArtifactShapeError):
            return str(exc)
        if isinstance(exc, TypeError) and "HealthCheckRule.__init__()" in str(exc):
            return (
                "Generated TestPack contains incomplete `contract_test_pack.health_check_rules` items. "
                "Each HealthCheckRule must include `name`, `check_type`, `target`, and `expectation`."
            )
        message = str(exc).strip() or exc.__class__.__name__
        if "did not return a valid JSON object" in message:
            return (
                "Tester returned a truncated or invalid TestPack JSON payload. "
                "Regenerate the test design as one complete JSON object, preserving required TestPack fields "
                "such as contract_test_pack, intent_judge_pack, and review_metadata."
            )
        return f"{exc.__class__.__name__}: {exc}"

    def _record_phase_event(
        self,
        run_id: str,
        attempt_no: int,
        *,
        phase_name: str,
        status: str,
        input_artifact_refs: list[str],
        output_artifact_refs: list[str],
        failure_attribution: str | None = None,
    ) -> None:
        """Append one phase journal record and update latest-successful-phase when appropriate."""
        manifest = self.workspace.load_run_manifest(run_id)
        if status in {"succeeded", TaskStatus.APPROVED_BY_HUMAN.value, "completed"}:
            manifest.latest_successful_phase = phase_name
        manifest.updated_at = utc_now()
        self.workspace.save_run_manifest(run_id, manifest)
        self.workspace.append_phase_journal(
            run_id,
            PhaseJournalEntry(
                phase_name=phase_name,
                attempt_no=attempt_no,
                status=status,
                input_artifact_refs=input_artifact_refs,
                output_artifact_refs=output_artifact_refs,
                intent_version_id=manifest.current_intent_version_id,
                idempotency_key=f"{run_id}:{phase_name}:{attempt_no}:{status}",
                failure_attribution=failure_attribution,
                timestamp=utc_now(),
            ),
        )
        self._emit_event(
            "phase_recorded",
            run_id=run_id,
            attempt_no=attempt_no,
            phase_name=phase_name,
            status=status,
            failure_attribution=failure_attribution,
        )

    def _emit_event(self, event: str, **payload: Any) -> None:
        """Emit a pipeline event to the optional UI/event subscriber."""
        if self.event_sink is None:
            return
        self.event_sink({"event": event, **payload})
