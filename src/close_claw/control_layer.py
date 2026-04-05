"""Control-layer components for stage 9.

This module defines the single control plane described in the PRD:

- Steward owns run state transitions, retry budgets, human gates, and escalation.
- GateAgent is the narrow protocol implemented by role-specific drafting agents.
- RunDriver is a tiny adapter that keeps phase advancement routed through Steward.

Generation, execution, validation, persistence, and promotion stay in other modules
to prevent the control plane from turning into an all-knowing god object.
"""

from __future__ import annotations

import difflib
import json
from enum import Enum
from typing import Any, Callable, Protocol

from .models import (
    ContractPack,
    DeadLetterSnapshot,
    FinalRecoveryDecision,
    FinalRecoveryReport,
    FinalRecoverySession,
    GateDecision,
    GateReviewRecommendation,
    GateSession,
    GatekeeperBriefing,
    InterventionBriefing,
    IntentVersion,
    LoopTrace,
    MemoryRecord,
    PhaseJournalEntry,
    PreflightResult,
    PromotionReport,
    QuestionAnswer,
    ResolutionDecision,
    SkillRecord,
    SkillScorecard,
    SkillSelectionPlan,
    SkillUsageRecord,
    TestPack,
    ExecutionReport,
    ValidatorReport,
    utc_now,
)
from .intervention_layer import InterventionAdvisor
from .memory_layer import MemoryIndexer, MemoryRetriever
from .serialization import from_dict
from .skill_layer import SkillPromoter, SkillRetirementPolicy, SkillScorer, SkillSelector
from .workspace import ATTEMPT_FILE_MAP, RunWorkspace


class TaskStatus(str, Enum):
    """Run lifecycle states used by the MVP control plane."""

    QUEUED = "queued"
    CLARIFICATION_REQUIRED = "clarification_required"
    INTENT_DRAFT_READY = "intent_draft_ready"
    INTENT_CONFIRMED = "intent_confirmed"
    WAITING_FOR_HUMAN_APPROVAL = "waiting_for_human_approval"
    APPROVED_BY_HUMAN = "approved_by_human"
    REJECTED_BY_HUMAN = "rejected_by_human"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    HUMAN_INTERVENTION_REQUIRED = "human_intervention_required"
    STOPPED_BY_HUMAN = "stopped_by_human"


def _localized(language: str, en: str, zh: str) -> str:
    """Return a control-layer string in the requested human language."""
    return zh if language == "zh" else en


class GateAgent(Protocol):
    """Minimal Gate agent contract used by the control layer.

    This protocol keeps human-gate collaboration decoupled from concrete agent classes.
    """

    def provide_recommended_inquiries(self, draft: Any) -> list[str]:
        """Return the top human-review questions for the supplied draft artifact."""
        ...

    def answer_inquiry(self, question: str, draft: Any) -> str:
        """Answer one human question about the supplied draft artifact."""
        ...

    def revise_draft(self, edit_request: str, draft: Any) -> Any:
        """Return a revised draft after a human edit request during gate review."""
        ...


class Steward:
    """Single control-plane coordinator for run state and human gates.

    Steward is the only class allowed to drive run-state transitions. It intentionally
    does not generate contracts, tests, implementations, or promotion side effects.
    """

    def __init__(
        self,
        workspace: RunWorkspace,
        *,
        retry_defaults: dict[str, int] | None = None,
        language: str = "en",
        intervention_advisor: InterventionAdvisor | None = None,
        skill_promoter: SkillPromoter | None = None,
        skill_selector: SkillSelector | None = None,
        skill_scorer: SkillScorer | None = None,
        skill_retirement_policy: SkillRetirementPolicy | None = None,
        memory_indexer: MemoryIndexer | None = None,
        memory_retriever: MemoryRetriever | None = None,
    ) -> None:
        """Bind the control plane to a workspace and initialize retry-budget defaults."""
        self.workspace = workspace
        self.language = language
        self.intervention_advisor = intervention_advisor or InterventionAdvisor(language=language)
        self.skill_promoter = skill_promoter or SkillPromoter()
        self.memory_retriever = memory_retriever or MemoryRetriever()
        self.skill_selector = skill_selector or SkillSelector(self.memory_retriever)
        self.skill_scorer = skill_scorer or SkillScorer()
        self.skill_retirement_policy = skill_retirement_policy or SkillRetirementPolicy()
        self.memory_indexer = memory_indexer or MemoryIndexer()
        self.retry_defaults = retry_defaults or {
            "architect": 3,
            "tester": 3,
            "executor": 3,
            "contract_preflight": 3,
            "implementation_preflight": 3,
            "validator": 3,
            "promotion": 3,
        }

    def receive_task(
        self,
        task_input: str,
        *,
        explicit_fields: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create a run, draft the initial intent payload, and determine if clarification is required."""
        run_id = self.workspace.create_run(current_task_status=TaskStatus.QUEUED.value)
        manifest = self.workspace.load_run_manifest(run_id)
        manifest.retry_budgets = dict(self.retry_defaults)

        payload = explicit_fields or {}
        draft = {
            "task_goal": payload.get("task_goal") or task_input.strip(),
            "success_criteria": list(payload.get("success_criteria", [])),
            "key_constraints": list(payload.get("key_constraints", [])),
            "explicit_non_goals": list(payload.get("explicit_non_goals", [])),
        }
        missing_fields = [
            field_name
            for field_name in ("task_goal", "success_criteria", "key_constraints")
            if not draft[field_name]
        ]
        clarification_questions = [
            self._clarification_question(field_name)
            for field_name in missing_fields
        ]
        manifest.current_task_status = (
            TaskStatus.CLARIFICATION_REQUIRED.value
            if missing_fields
            else TaskStatus.INTENT_DRAFT_READY.value
        )
        manifest.updated_at = utc_now()
        self.workspace.save_run_manifest(run_id, manifest)
        self._write_intent_draft(run_id, draft, missing_fields)
        return {
            "run_id": run_id,
            "clarification_required": bool(missing_fields),
            "missing_fields": missing_fields,
            "clarification_questions": clarification_questions,
            "intent_draft": draft,
        }

    def confirm_intent(
        self,
        run_id: str,
        *,
        task_goal: str | None = None,
        success_criteria: list[str] | None = None,
        key_constraints: list[str] | None = None,
        explicit_non_goals: list[str] | None = None,
        version_source: str = "human_confirmed",
    ) -> IntentVersion:
        """Freeze the current intent into a versioned artifact that downstream phases can trust."""
        draft = self._read_intent_draft(run_id)
        version_count = len(list((self.workspace.run_dir(run_id) / "intent_versions").glob("v-*.md"))) + 1
        intent_version = IntentVersion(
            intent_version_id=f"v-{version_count}",
            task_goal=task_goal or draft.get("task_goal", ""),
            success_criteria=list(success_criteria or draft.get("success_criteria", [])),
            key_constraints=list(key_constraints or draft.get("key_constraints", [])),
            explicit_non_goals=list(explicit_non_goals or draft.get("explicit_non_goals", [])),
            version_source=version_source,
            generated_at=utc_now(),
        )
        self.workspace.save_intent_version(run_id, intent_version)
        manifest = self.workspace.load_run_manifest(run_id)
        manifest.current_task_status = TaskStatus.INTENT_CONFIRMED.value
        manifest.updated_at = utc_now()
        self.workspace.save_run_manifest(run_id, manifest)
        self.workspace.append_phase_journal(
            run_id,
            PhaseJournalEntry(
                phase_name="intent_confirmation",
                attempt_no=manifest.current_attempt_no,
                status=TaskStatus.SUCCEEDED.value,
                input_artifact_refs=[str(self.workspace.current_intent_path(run_id))],
                output_artifact_refs=[str(self.workspace.current_intent_path(run_id))],
                intent_version_id=intent_version.intent_version_id,
                idempotency_key=f"{run_id}:intent:{intent_version.intent_version_id}",
                failure_attribution=None,
                timestamp=utc_now(),
            ),
        )
        return intent_version

    def set_retry_budgets(self, run_id: str, budgets: dict[str, int]) -> None:
        """Override per-phase retry budgets for one run."""
        manifest = self.workspace.load_run_manifest(run_id)
        manifest.retry_budgets.update(budgets)
        manifest.updated_at = utc_now()
        self.workspace.save_run_manifest(run_id, manifest)

    def handle_retryable_failure(
        self,
        run_id: str,
        *,
        phase_name: str,
        attempt_no: int,
        failure_reason: str,
        intent_version_id: str,
    ) -> dict[str, Any]:
        """Consume retry budget for a failed phase and choose retry or dead-letter escalation."""
        manifest = self.workspace.load_run_manifest(run_id)
        remaining = manifest.retry_budgets.get(phase_name, self.retry_defaults.get(phase_name, 1))
        remaining -= 1
        manifest.retry_budgets[phase_name] = remaining
        manifest.updated_at = utc_now()
        self.workspace.append_phase_journal(
            run_id,
            PhaseJournalEntry(
                phase_name=phase_name,
                attempt_no=attempt_no,
                status=TaskStatus.FAILED.value,
                input_artifact_refs=[],
                output_artifact_refs=[],
                intent_version_id=intent_version_id,
                idempotency_key=f"{run_id}:{phase_name}:{attempt_no}:failure",
                failure_attribution=failure_reason,
                timestamp=utc_now(),
            ),
        )
        if remaining >= 0:
            self.workspace.save_run_manifest(run_id, manifest)
        if remaining > 0:
            return {
                "state": "retrying",
                "remaining_retries": remaining,
                "next_attempt_no": self.workspace.create_attempt(run_id),
            }

        manifest.current_task_status = TaskStatus.HUMAN_INTERVENTION_REQUIRED.value
        manifest.last_dead_letter_summary = failure_reason
        self.workspace.save_run_manifest(run_id, manifest)
        snapshot = self._build_dead_letter_snapshot(
            run_id,
            attempt_no=attempt_no,
            phase_name=phase_name,
            failure_reason=failure_reason,
            intent_version_id=intent_version_id,
        )
        self.workspace.save_dead_letter_snapshot(run_id, snapshot)
        self.workspace.append_phase_journal(
            run_id,
            PhaseJournalEntry(
                phase_name=phase_name,
                attempt_no=attempt_no,
                status="dead_lettered",
                input_artifact_refs=[],
                output_artifact_refs=[str(self.workspace.run_dir(run_id) / "dead_letter_snapshot.json")],
                intent_version_id=intent_version_id,
                idempotency_key=f"{run_id}:{phase_name}:{attempt_no}:dead-letter",
                failure_attribution=failure_reason,
                timestamp=utc_now(),
            ),
        )
        return {
            "state": TaskStatus.HUMAN_INTERVENTION_REQUIRED.value,
            "remaining_retries": 0,
            "dead_letter_snapshot": snapshot,
        }

    def escalate_to_human_intervention(
        self,
        run_id: str,
        *,
        attempt_no: int,
        phase_name: str,
        failure_reason: str,
        intent_version_id: str,
        diagnostics: dict[str, Any] | None = None,
        actor: str = "steward",
    ) -> DeadLetterSnapshot:
        """Force a run into human intervention state without consuming retry budget."""
        self._assert_control_plane(actor)
        manifest = self.workspace.load_run_manifest(run_id)
        manifest.current_task_status = TaskStatus.HUMAN_INTERVENTION_REQUIRED.value
        manifest.last_dead_letter_summary = failure_reason
        manifest.updated_at = utc_now()
        self.workspace.save_run_manifest(run_id, manifest)
        snapshot = self._build_dead_letter_snapshot(
            run_id,
            attempt_no=attempt_no,
            phase_name=phase_name,
            failure_reason=failure_reason,
            intent_version_id=intent_version_id,
            diagnostics=diagnostics or {},
        )
        snapshot_path = self.workspace.save_dead_letter_snapshot(run_id, snapshot)
        self.workspace.append_phase_journal(
            run_id,
            PhaseJournalEntry(
                phase_name=phase_name,
                attempt_no=attempt_no,
                status=TaskStatus.HUMAN_INTERVENTION_REQUIRED.value,
                input_artifact_refs=[],
                output_artifact_refs=[str(snapshot_path)],
                intent_version_id=intent_version_id,
                idempotency_key=f"{run_id}:{phase_name}:{attempt_no}:human-intervention",
                failure_attribution=failure_reason,
                timestamp=utc_now(),
            ),
        )
        return snapshot

    def issue_rework_feedback(
        self,
        run_id: str,
        *,
        attempt_no: int,
        source_phase: str,
        target_role: str,
        failure_reason: str,
        intent_version_id: str,
        evidence_refs: list[str] | None = None,
        token_budget_override: int | None = None,
        change_request_override: str | None = None,
        summary_override: str | None = None,
        diagnostics: dict[str, Any] | None = None,
        skill_payloads: list[dict[str, Any]] | None = None,
        actor: str = "steward",
    ) -> dict[str, Any]:
        """Persist a Steward-authored loop-back summary that explains why regeneration is required."""
        self._assert_control_plane(actor)
        payload = {
            "target_role": target_role,
            "source_phase": source_phase,
            "attempt_no": attempt_no,
            "failure_reason": failure_reason,
            "summary": summary_override or self._rework_feedback_summary(target_role, source_phase, failure_reason),
            "change_request": change_request_override or self._rework_feedback_change_request(target_role, failure_reason),
            "evidence_refs": list(evidence_refs or []),
            "token_budget_override": token_budget_override,
            "diagnostics": dict(diagnostics or {}),
            "selected_skills": list(skill_payloads or []),
            "generated_by": "steward",
            "generated_at": utc_now().isoformat(),
        }
        path = self.workspace.write_supporting_artifact(
            run_id,
            attempt_no,
            self.workspace.rework_feedback_relative_path(target_role),
            json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        )
        self.workspace.append_phase_journal(
            run_id,
            PhaseJournalEntry(
                phase_name=f"{source_phase}_rework_feedback",
                attempt_no=attempt_no,
                status="recorded",
                input_artifact_refs=list(evidence_refs or []),
                output_artifact_refs=[str(path)],
                intent_version_id=intent_version_id,
                idempotency_key=f"{run_id}:{source_phase}:{attempt_no}:{target_role}:rework-feedback",
                failure_attribution=failure_reason,
                timestamp=utc_now(),
            ),
        )
        return {"payload": payload, "path": path}

    def has_repeated_failure_fingerprint(
        self,
        run_id: str,
        *,
        target_role: str,
        source_phase: str,
        failure_fingerprint: str,
        before_attempt_no: int,
        actor: str = "steward",
    ) -> bool:
        """Return whether the latest loop-back payload already recorded the same failure fingerprint."""
        self._assert_control_plane(actor)
        previous = self.workspace.latest_rework_feedback_path(
            run_id,
            target_role,
            before_attempt_no=before_attempt_no,
        )
        if previous is None:
            return False
        payload = json.loads(previous.read_text(encoding="utf-8"))
        diagnostics = payload.get("diagnostics", {})
        return (
            payload.get("target_role") == target_role
            and payload.get("source_phase") == source_phase
            and diagnostics.get("failure_fingerprint") == failure_fingerprint
        )

    def transport_failure_context(
        self,
        run_id: str,
        *,
        source_phase: str,
        before_attempt_no: int,
        actor: str = "steward",
    ) -> dict[str, Any]:
        """Return the recent transport-failure history that should shape the next repair briefing."""
        self._assert_control_plane(actor)
        consecutive_transport_failures = 1
        auto_scope_reduction_applied = False

        briefing_path = self.workspace.latest_intervention_briefing_path(
            run_id,
            before_attempt_no=before_attempt_no,
        )
        if briefing_path is not None:
            previous_briefing = from_dict(
                InterventionBriefing,
                json.loads(briefing_path.read_text(encoding="utf-8")),
            )
            if (
                previous_briefing.source_phase == source_phase
                and previous_briefing.issue_type == "transport_failure"
            ):
                consecutive_transport_failures = (
                    max(previous_briefing.consecutive_transport_failures, 1) + 1
                )

        resolution_path = self.workspace.latest_resolution_decision_path(
            run_id,
            before_attempt_no=before_attempt_no,
        )
        if resolution_path is not None:
            resolution = from_dict(
                ResolutionDecision,
                json.loads(resolution_path.read_text(encoding="utf-8")),
            )
            auto_scope_reduction_applied = (
                resolution.source_phase == source_phase
                and resolution.option_id == "retry_executor_with_narrower_scope"
            )

        return {
            "approval_required": True,
            "repair_stage": True,
            "auto_scope_reduction_applied": auto_scope_reduction_applied,
            "consecutive_transport_failures": consecutive_transport_failures,
        }

    def create_intervention_briefing(
        self,
        run_id: str,
        *,
        attempt_no: int,
        source_phase: str,
        failure_reason: str,
        intent_version: IntentVersion,
        contract_pack: ContractPack | None = None,
        execution_report: ExecutionReport | None = None,
        validator_report: ValidatorReport | None = None,
        evidence_refs: list[str] | None = None,
        diagnostics: dict[str, Any] | None = None,
        actor: str = "steward",
    ) -> InterventionBriefing:
        """Generate and persist a human-intervention briefing for one failed attempt."""
        self._assert_control_plane(actor)
        briefing = self.intervention_advisor.build_briefing(
            run_id=run_id,
            attempt_no=attempt_no,
            source_phase=source_phase,
            failure_reason=failure_reason,
            intent_version=intent_version,
            contract_pack=contract_pack,
            execution_report=execution_report,
            validator_report=validator_report,
            evidence_refs=evidence_refs or [],
            diagnostics=diagnostics or {},
        )
        path = self.workspace.save_intervention_briefing(run_id, attempt_no, briefing)
        self.workspace.append_phase_journal(
            run_id,
            PhaseJournalEntry(
                phase_name=f"{source_phase}_intervention_briefing",
                attempt_no=attempt_no,
                status="recorded",
                input_artifact_refs=list(evidence_refs or []),
                output_artifact_refs=[str(path)],
                intent_version_id=intent_version.intent_version_id,
                idempotency_key=f"{run_id}:{source_phase}:{attempt_no}:intervention-briefing",
                failure_attribution=failure_reason,
                timestamp=utc_now(),
            ),
        )
        self.record_intervention_memory(
            run_id,
            attempt_no=attempt_no,
            briefing=briefing,
            actor=actor,
        )
        return briefing

    def prepare_skill_selection(
        self,
        run_id: str,
        *,
        attempt_no: int,
        target_role: str,
        source_phase: str,
        actor: str = "steward",
    ) -> SkillSelectionPlan:
        """Choose the role-specific skill and memory bundle for one attempt before generation begins."""
        self._assert_control_plane(actor)
        existing_path = self.workspace.attempt_dir(run_id, attempt_no) / "artifacts" / self.workspace.skill_selection_plan_relative_path(target_role)
        if existing_path.exists():
            return self.workspace.load_skill_selection_plan(run_id, attempt_no, target_role)
        intent_version = self.workspace.load_current_intent_version(run_id)
        scorecards = {
            scorecard.skill_id: scorecard
            for scorecard in self.workspace.list_skill_scorecards()
        }
        plan = self.skill_selector.select_plan(
            run_id=run_id,
            attempt_no=attempt_no,
            target_role=target_role,
            source_phase=source_phase,
            intent_version=intent_version,
            skills=self.workspace.list_skill_records(),
            scorecards=scorecards,
            memories=self.workspace.list_memory_records(),
            query_fragments=self._skill_query_fragments(run_id, attempt_no, target_role),
        )
        path = self.workspace.save_skill_selection_plan(run_id, attempt_no, plan)
        for usage in self.skill_selector.initialize_usage_records(plan):
            self.workspace.save_skill_usage_record(usage)
        self.workspace.append_phase_journal(
            run_id,
            PhaseJournalEntry(
                phase_name=f"{target_role}_skill_selection",
                attempt_no=attempt_no,
                status="recorded",
                input_artifact_refs=[str(self.workspace.current_intent_path(run_id))],
                output_artifact_refs=[str(path)],
                intent_version_id=intent_version.intent_version_id,
                idempotency_key=f"{run_id}:{attempt_no}:{target_role}:skill-selection",
                failure_attribution=None,
                timestamp=utc_now(),
            ),
        )
        return plan

    def record_skill_outcome(
        self,
        run_id: str,
        *,
        attempt_no: int,
        target_role: str,
        source_phase: str,
        success: bool,
        outcome_summary: str,
        retry_count: int = 0,
        gate_rejections: int = 0,
        input_tokens: int = 0,
        output_tokens: int = 0,
        actor: str = "steward",
    ) -> list[SkillUsageRecord]:
        """Finalize selected skill usage records and refresh governance scorecards."""
        self._assert_control_plane(actor)
        plan_path = self.workspace.attempt_dir(run_id, attempt_no) / "artifacts" / self.workspace.skill_selection_plan_relative_path(target_role)
        if not plan_path.exists():
            return []
        plan = self.workspace.load_skill_selection_plan(run_id, attempt_no, target_role)
        usage_records = self._load_usage_records_for_plan(plan)
        finalized = self.skill_selector.finalize_usage_records(
            usage_records,
            success=success,
            outcome_summary=outcome_summary,
            retry_count=retry_count,
            gate_rejections=gate_rejections,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        for usage in finalized:
            self.workspace.save_skill_usage_record(usage)
            skill = self.workspace.load_skill_record(usage.skill_id)
            scorecard = self.skill_scorer.recompute_scorecard(
                skill,
                self.workspace.list_skill_usage_records(skill_id=usage.skill_id),
            )
            status, retirement_recommended, rationale = self.skill_retirement_policy.classify(scorecard)
            scorecard.status = status
            scorecard.retirement_recommended = retirement_recommended
            scorecard.rationale = f"{scorecard.rationale}; {rationale}"
            scorecard.refresh_sha256()
            self.workspace.save_skill_scorecard(scorecard)
            if skill.status != status:
                skill.status = status
                self.workspace.save_skill_record(skill)
        self.workspace.append_phase_journal(
            run_id,
            PhaseJournalEntry(
                phase_name=f"{target_role}_skill_outcome",
                attempt_no=attempt_no,
                status="recorded",
                input_artifact_refs=[str(plan_path)],
                output_artifact_refs=[str(self.workspace.skill_scorecards_dir)],
                intent_version_id=self.workspace.load_run_manifest(run_id).current_intent_version_id,
                idempotency_key=f"{run_id}:{attempt_no}:{target_role}:skill-outcome",
                failure_attribution=None if success else outcome_summary,
                timestamp=utc_now(),
            ),
        )
        return finalized

    def record_intervention_memory(
        self,
        run_id: str,
        *,
        attempt_no: int,
        briefing: InterventionBriefing,
        actor: str = "steward",
    ) -> MemoryRecord:
        """Persist a long-term incident memory from one intervention briefing."""
        self._assert_control_plane(actor)
        memory = self.memory_indexer.incident_from_briefing(briefing)
        path = self.workspace.save_memory_record(memory)
        self.workspace.append_phase_journal(
            run_id,
            PhaseJournalEntry(
                phase_name="memory_incident_recorded",
                attempt_no=attempt_no,
                status="recorded",
                input_artifact_refs=[str(self.workspace.attempt_dir(run_id, attempt_no) / "artifacts" / self.workspace.intervention_briefing_relative_path())],
                output_artifact_refs=[str(path)],
                intent_version_id=self.workspace.load_run_manifest(run_id).current_intent_version_id,
                idempotency_key=f"{run_id}:{attempt_no}:memory:incident",
                failure_attribution=briefing.failure_reason,
                timestamp=utc_now(),
            ),
        )
        return memory

    def record_resolution_memory(
        self,
        resolution: ResolutionDecision,
        *,
        final_attempt_no: int,
        skill: SkillRecord | None,
        actor: str = "steward",
    ) -> MemoryRecord:
        """Persist a long-term success memory after a human-selected resolution works."""
        self._assert_control_plane(actor)
        memory = self.memory_indexer.success_from_resolution(resolution, skill=skill)
        path = self.workspace.save_memory_record(memory)
        self.workspace.append_phase_journal(
            resolution.run_id,
            PhaseJournalEntry(
                phase_name="memory_resolution_recorded",
                attempt_no=final_attempt_no,
                status="recorded",
                input_artifact_refs=[
                    str(
                        self.workspace.attempt_dir(
                            resolution.run_id,
                            resolution.source_attempt_no,
                        )
                        / "artifacts"
                        / self.workspace.resolution_decision_relative_path()
                    )
                ],
                output_artifact_refs=[str(path)],
                intent_version_id=self.workspace.load_run_manifest(resolution.run_id).current_intent_version_id,
                idempotency_key=f"{resolution.run_id}:{final_attempt_no}:memory:resolution",
                failure_attribution=None,
                timestamp=utc_now(),
            ),
        )
        return memory

    def _build_resolution_decision_from_option(
        self,
        run_id: str,
        *,
        attempt_no: int,
        option_id: str,
        selected_by: str,
        review_notes: str,
        actor: str,
        carry_skill_forward: bool,
    ) -> ResolutionDecision:
        """Persist one selected intervention option and allocate the next attempt."""
        briefing = self.workspace.load_intervention_briefing(run_id, attempt_no)
        option = next((item for item in briefing.options if item.option_id == option_id), None)
        if option is None:
            raise ValueError(f"unknown intervention option: {option_id}")
        manifest = self.workspace.load_run_manifest(run_id)
        validator_feedback_ref = None
        latest_validator_path = self.workspace.latest_attempt_artifact_path(
            run_id,
            "validator_report",
            before_attempt_no=attempt_no,
        )
        if latest_validator_path is not None:
            validator_feedback_ref = str(latest_validator_path)
        decision = ResolutionDecision(
            run_id=run_id,
            source_attempt_no=attempt_no,
            next_attempt_no=0,
            source_phase=briefing.source_phase,
            option_id=option.option_id,
            route_target=option.route_target,
            change_request=option.change_request,
            selected_by=selected_by,
            review_notes=review_notes,
            carry_skill_forward=carry_skill_forward,
            skill_seed=option.skill_seed,
            validator_feedback_ref=validator_feedback_ref,
            selected_at=utc_now(),
        )
        decision_path = self.workspace.save_resolution_decision(run_id, attempt_no, decision)
        feedback = self.issue_rework_feedback(
            run_id,
            attempt_no=attempt_no,
            source_phase=briefing.source_phase,
            target_role=option.route_target,
            failure_reason=briefing.failure_reason,
            intent_version_id=manifest.current_intent_version_id,
            evidence_refs=list(briefing.evidence_refs) + [str(decision_path)],
            change_request_override=option.change_request,
            summary_override=_localized(
                self.language,
                f"Steward recorded human intervention option `{option.option_id}` for `{option.route_target}`.",
                f"Steward 已记录人工选择的干预方案 `{option.option_id}`，目标角色为 `{option.route_target}`。",
            ),
            diagnostics={
                "failure_fingerprint": briefing.failure_fingerprint,
                "path": briefing.failure_focus_path,
                "patch_index": briefing.failure_focus_patch_index,
                "missing_fields": list(briefing.failure_focus_missing_fields),
                "normalization_applied": briefing.normalization_applied,
                "approval_required": briefing.approval_required,
                "repair_stage": briefing.repair_stage,
                "auto_scope_reduction_applied": briefing.auto_scope_reduction_applied,
                "consecutive_transport_failures": briefing.consecutive_transport_failures,
            },
            skill_payloads=[option.skill_seed.to_dict()] if option.skill_seed is not None else None,
            actor=actor,
        )
        next_attempt_no = self.workspace.create_attempt(run_id)
        decision.next_attempt_no = next_attempt_no
        decision.refresh_sha256()
        self.workspace.save_resolution_decision(run_id, attempt_no, decision)
        self.workspace.append_phase_journal(
            run_id,
            PhaseJournalEntry(
                phase_name="human_intervention_resolution",
                attempt_no=attempt_no,
                status="selected",
                input_artifact_refs=[str(decision_path), str(feedback["path"])],
                output_artifact_refs=[str(self.workspace.attempt_dir(run_id, next_attempt_no))],
                intent_version_id=manifest.current_intent_version_id,
                idempotency_key=f"{run_id}:human_intervention:{attempt_no}:{option.option_id}",
                failure_attribution=briefing.failure_reason,
                timestamp=utc_now(),
            ),
        )
        return decision

    def choose_intervention_option(
        self,
        run_id: str,
        *,
        attempt_no: int,
        option_id: str,
        selected_by: str,
        review_notes: str,
        actor: str = "steward",
        carry_skill_forward: bool = True,
    ) -> ResolutionDecision:
        """Persist the human-selected intervention option and prepare the next attempt."""
        self._assert_control_plane(actor)
        return self._build_resolution_decision_from_option(
            run_id,
            attempt_no=attempt_no,
            option_id=option_id,
            selected_by=selected_by,
            review_notes=review_notes,
            actor=actor,
            carry_skill_forward=carry_skill_forward,
        )

    def auto_choose_intervention_option(
        self,
        run_id: str,
        *,
        attempt_no: int,
        actor: str = "steward",
    ) -> ResolutionDecision:
        """Automatically apply the Steward-recommended intervention option for one attempt."""
        self._assert_control_plane(actor)
        briefing = self.workspace.load_intervention_briefing(run_id, attempt_no)
        return self._build_resolution_decision_from_option(
            run_id,
            attempt_no=attempt_no,
            option_id=briefing.recommended_option_id,
            selected_by="steward_auto",
            review_notes=_localized(
                self.language,
                f"Automatically applied recommended option `{briefing.recommended_option_id}`.",
                f"已自动应用推荐方案 `{briefing.recommended_option_id}`。",
            ),
            actor=actor,
            carry_skill_forward=False,
        )

    def should_stop_auto_recovery(
        self,
        run_id: str,
        *,
        attempt_no: int,
        briefing: InterventionBriefing,
        actor: str = "steward",
    ) -> bool:
        """Return whether automation should stop rerouting and open a final recovery report."""
        self._assert_control_plane(actor)
        if briefing.issue_type == "transport_failure" and briefing.auto_scope_reduction_applied:
            return True
        if briefing.issue_type == "structured_output_truncation":
            return briefing.recommended_option_id == "reduce_scope_via_architect"
        if briefing.issue_type == "artifact_shape_failure" and briefing.failure_fingerprint:
            return briefing.recommended_option_id == "reduce_scope_via_architect"
        previous_resolution_path = self.workspace.latest_resolution_decision_path(
            run_id,
            before_attempt_no=max(0, attempt_no - 1),
        )
        if previous_resolution_path is None:
            return False
        previous_resolution = from_dict(
            ResolutionDecision,
            json.loads(previous_resolution_path.read_text(encoding="utf-8")),
        )
        return (
            previous_resolution.source_phase == briefing.source_phase
            and previous_resolution.option_id == briefing.recommended_option_id
            and previous_resolution.route_target
            == next(
                (
                    option.route_target
                    for option in briefing.options
                    if option.option_id == briefing.recommended_option_id
                ),
                None,
            )
        )

    def create_final_recovery_report(
        self,
        run_id: str,
        *,
        attempt_no: int,
        source_phase: str,
        failure_reason: str,
        dead_letter_snapshot: DeadLetterSnapshot,
        intervention_briefing: InterventionBriefing | None = None,
        stop_reason: str,
        actor: str = "steward",
    ) -> FinalRecoveryReport:
        """Generate and persist the terminal recovery report shown after auto-recovery stops."""
        self._assert_control_plane(actor)
        route_target = dead_letter_snapshot.recommended_intervention_point
        if route_target not in {"architect", "tester", "executor"}:
            route_target = {
                "contract_preflight": "architect",
                "architect": "architect",
                "tester": "tester",
                "implementation_preflight": "executor",
                "validator": "executor",
                "promotion": "executor",
            }.get(source_phase, "architect")
        change_request = _localized(
            self.language,
            "Review the latest failed step, narrow scope if needed, and retry through the same control chain.",
            "请复核最近失败的阶段，必要时收窄范围，再沿原控制链重试。",
        )
        recommended_option_id = None
        evidence_refs = [str(self.workspace.run_dir(run_id) / "dead_letter_snapshot.json")]
        diagnosis_summary = failure_reason
        auto_recovery_summary = _localized(
            self.language,
            "Automation exhausted its bounded reroute policy and stopped before repeating the same recovery loop again.",
            "自动恢复已耗尽有界改道策略，系统在重复相同恢复循环前主动停止。",
        )
        if intervention_briefing is not None:
            recommended_option_id = intervention_briefing.recommended_option_id
            diagnosis_summary = intervention_briefing.diagnosis_summary
            evidence_refs = list(dict.fromkeys(list(intervention_briefing.evidence_refs) + evidence_refs))
            recommended_option = next(
                (option for option in intervention_briefing.options if option.option_id == recommended_option_id),
                None,
            )
            if recommended_option is not None:
                route_target = recommended_option.route_target
                change_request = recommended_option.change_request
        else:
            latest_rework_path = self.workspace.latest_rework_feedback_path(
                run_id,
                route_target or source_phase,
                before_attempt_no=attempt_no,
            )
            if latest_rework_path is not None:
                payload = json.loads(latest_rework_path.read_text(encoding="utf-8"))
                route_target = str(payload.get("target_role") or route_target or "architect")
                change_request = str(payload.get("change_request") or change_request)
                evidence_refs.append(str(latest_rework_path))
        report = FinalRecoveryReport(
            run_id=run_id,
            attempt_no=attempt_no,
            source_phase=source_phase,
            failure_reason=failure_reason,
            diagnosis_summary=diagnosis_summary,
            auto_recovery_summary=auto_recovery_summary,
            stop_reason=stop_reason,
            recommended_route_target=route_target or "architect",
            recommended_change_request=change_request,
            recommended_option_id=recommended_option_id,
            evidence_refs=list(dict.fromkeys(evidence_refs)),
            generated_by="steward",
            generated_at=utc_now(),
        )
        path = self.workspace.save_final_recovery_report(run_id, attempt_no, report)
        session = FinalRecoverySession(
            run_id=run_id,
            attempt_no=attempt_no,
            status="open",
            report_ref=str(path),
            command_history=[],
            question_answer_log=[],
            supported_commands=["/approve", "/reject", "/edit"],
            last_agent_response_ref=None,
            resolved_by=None,
            created_at=utc_now(),
            updated_at=utc_now(),
        )
        self.workspace.save_final_recovery_session(run_id, attempt_no, session)
        self.workspace.append_phase_journal(
            run_id,
            PhaseJournalEntry(
                phase_name="final_recovery_report",
                attempt_no=attempt_no,
                status="recorded",
                input_artifact_refs=report.evidence_refs,
                output_artifact_refs=[str(path)],
                intent_version_id=self.workspace.load_run_manifest(run_id).current_intent_version_id,
                idempotency_key=f"{run_id}:final-recovery:{attempt_no}",
                failure_attribution=failure_reason,
                timestamp=utc_now(),
            ),
        )
        return report

    def process_final_recovery_input(
        self,
        run_id: str,
        attempt_no: int,
        *,
        input_text: str,
        actor: str = "steward",
        reviewed_by: str = "human",
    ) -> dict[str, Any]:
        """Process one final recovery report command or free-form question."""
        self._assert_control_plane(actor)
        session = self.workspace.load_final_recovery_session(run_id, attempt_no)
        report = self.workspace.load_final_recovery_report(run_id, attempt_no)
        session.command_history.append(input_text)
        session.updated_at = utc_now()

        if input_text.startswith("/approve"):
            decision = FinalRecoveryDecision(
                run_id=run_id,
                attempt_no=attempt_no,
                decision="approved",
                route_target=report.recommended_route_target,
                change_request=report.recommended_change_request,
                review_notes=input_text.removeprefix("/approve").strip() or "approved",
                reviewed_by=reviewed_by,
                decided_at=utc_now(),
            )
            self.workspace.save_final_recovery_decision(run_id, attempt_no, decision)
            session.status = "approved"
            session.resolved_by = reviewed_by
            session.supported_commands = []
            self.workspace.save_final_recovery_session(run_id, attempt_no, session)
            self._update_manifest_status(run_id, TaskStatus.APPROVED_BY_HUMAN)
            return {"decision": decision, "session": session, "report": report}

        if input_text.startswith("/reject"):
            decision = FinalRecoveryDecision(
                run_id=run_id,
                attempt_no=attempt_no,
                decision="rejected",
                route_target=None,
                change_request=report.recommended_change_request,
                review_notes=input_text.removeprefix("/reject").strip() or "rejected",
                reviewed_by=reviewed_by,
                decided_at=utc_now(),
            )
            self.workspace.save_final_recovery_decision(run_id, attempt_no, decision)
            session.status = "rejected"
            session.resolved_by = reviewed_by
            session.supported_commands = []
            self.workspace.save_final_recovery_session(run_id, attempt_no, session)
            self._update_manifest_status(run_id, TaskStatus.STOPPED_BY_HUMAN)
            return {"decision": decision, "session": session, "report": report}

        if input_text.startswith("/edit"):
            edit_request = input_text.removeprefix("/edit").strip()
            lowered = edit_request.lower()
            if "architect" in lowered:
                report.recommended_route_target = "architect"
            elif "tester" in lowered:
                report.recommended_route_target = "tester"
            elif "executor" in lowered:
                report.recommended_route_target = "executor"
            if edit_request:
                report.recommended_change_request = _localized(
                    self.language,
                    f"{report.recommended_change_request} Revised per operator request: {edit_request}",
                    f"{report.recommended_change_request} 已按操作员要求修订：{edit_request}",
                )
            report.generated_at = utc_now()
            report.refresh_sha256()
            self.workspace.save_final_recovery_report(run_id, attempt_no, report)
            response = _localized(
                self.language,
                f"Updated recommendation: route `{report.recommended_route_target}` with revised change request.",
                f"建议已更新：路由为 `{report.recommended_route_target}`，并已修订变更请求。",
            )
            response_path = self.workspace.write_supporting_artifact(
                run_id,
                attempt_no,
                "final_recovery.answer.txt",
                response,
            )
            session.last_agent_response_ref = str(response_path)
            session.updated_at = utc_now()
            self.workspace.save_final_recovery_session(run_id, attempt_no, session)
            return {"session": session, "report": report, "answer": response}

        answer = _localized(
            self.language,
            (
                f"Failure: {report.failure_reason}\n"
                f"Stop reason: {report.stop_reason}\n"
                f"Recommended route: {report.recommended_route_target}\n"
                f"Recommended change request: {report.recommended_change_request}"
            ),
            (
                f"当前问题：{report.failure_reason}\n"
                f"停止原因：{report.stop_reason}\n"
                f"建议路由：{report.recommended_route_target}\n"
                f"建议变更请求：{report.recommended_change_request}"
            ),
        )
        response_path = self.workspace.write_supporting_artifact(
            run_id,
            attempt_no,
            "final_recovery.answer.txt",
            answer,
        )
        session.question_answer_log.append(
            QuestionAnswer(question=input_text, answer=answer, timestamp=utc_now())
        )
        session.last_agent_response_ref = str(response_path)
        session.updated_at = utc_now()
        self.workspace.save_final_recovery_session(run_id, attempt_no, session)
        return {"session": session, "report": report, "answer": answer}

    def promote_resolution_skill(
        self,
        resolution: ResolutionDecision,
        *,
        final_attempt_no: int,
        actor: str = "steward",
    ) -> SkillRecord | None:
        """Materialize a reusable skill after a human-selected resolution succeeds."""
        self._assert_control_plane(actor)
        skill = self.skill_promoter.materialize_skill(
            resolution=resolution,
            final_attempt_no=final_attempt_no,
        )
        if skill is None:
            return None
        self.workspace.save_skill_record(skill)
        seeded_usage = SkillUsageRecord(
            usage_id=f"seed-{skill.skill_id}-{resolution.run_id}-{final_attempt_no}",
            skill_id=skill.skill_id,
            run_id=resolution.run_id,
            attempt_no=final_attempt_no,
            target_role=resolution.route_target,
            source_phase=resolution.source_phase,
            selection_score=1.0,
            match_score=1.0,
            governance_score=1.0,
            supporting_memory_ids=[],
            status="succeeded",
            success=True,
            retry_count=0,
            gate_rejections=0,
            input_tokens=0,
            output_tokens=0,
            outcome_summary="successful human-selected intervention promoted into reusable skill",
            selected_at=resolution.selected_at,
            resolved_at=utc_now(),
        )
        self.workspace.save_skill_usage_record(seeded_usage)
        scorecard = self.skill_scorer.recompute_scorecard(
            skill,
            self.workspace.list_skill_usage_records(skill_id=skill.skill_id),
        )
        status, retirement_recommended, rationale = self.skill_retirement_policy.classify(scorecard)
        scorecard.status = status
        scorecard.retirement_recommended = retirement_recommended
        scorecard.rationale = f"{scorecard.rationale}; {rationale}"
        self.workspace.save_skill_scorecard(scorecard)
        self.record_resolution_memory(
            resolution,
            final_attempt_no=final_attempt_no,
            skill=skill,
            actor=actor,
        )
        return skill

    def plan_token_expansion(
        self,
        *,
        target_role: str,
        failure_reason: str,
        current_requested_max_tokens: int,
        actor: str = "steward",
    ) -> int | None:
        """Judge whether the next regeneration attempt should start with a larger token budget."""
        self._assert_control_plane(actor)
        if not self._looks_like_token_pressure_failure(failure_reason):
            return None
        attempted_max_tokens = self._extract_highest_requested_max_tokens(failure_reason) or current_requested_max_tokens
        caps = {
            "architect": 8_192,
            "tester": 8_192,
            "executor": 12_288,
            "judge": 6_144,
        }
        cap = caps.get(target_role, max(current_requested_max_tokens, attempted_max_tokens))
        proposed = max(attempted_max_tokens + 1_024, int(attempted_max_tokens * 1.35))
        if proposed <= current_requested_max_tokens:
            return None
        return min(cap, proposed)

    def advance_phase(
        self,
        run_id: str,
        attempt_no: int,
        *,
        current_phase: str,
        next_phase: str,
        actor: str = "steward",
        input_artifact_refs: list[str] | None = None,
        output_artifact_refs: list[str] | None = None,
    ) -> dict[str, Any]:
        """Advance the run manifest and phase journal into the next queued phase."""
        self._assert_control_plane(actor)
        manifest = self.workspace.load_run_manifest(run_id)
        manifest.current_task_status = next_phase
        manifest.updated_at = utc_now()
        self.workspace.save_run_manifest(run_id, manifest)
        self.workspace.append_phase_journal(
            run_id,
            PhaseJournalEntry(
                phase_name=next_phase,
                attempt_no=attempt_no,
                status=TaskStatus.QUEUED.value,
                input_artifact_refs=list(input_artifact_refs or []),
                output_artifact_refs=list(output_artifact_refs or []),
                intent_version_id=manifest.current_intent_version_id,
                idempotency_key=f"{run_id}:{current_phase}:{next_phase}:{attempt_no}",
                failure_attribution=None,
                timestamp=utc_now(),
            ),
        )
        return self.build_stage_context(
            run_id,
            attempt_no,
            input_artifact_refs=input_artifact_refs or [],
            output_artifact_refs=output_artifact_refs or [],
        )

    def build_stage_context(
        self,
        run_id: str,
        attempt_no: int,
        *,
        input_artifact_refs: list[str],
        output_artifact_refs: list[str],
    ) -> dict[str, Any]:
        """Return a lightweight stage context payload for synchronous orchestration callers."""
        return {
            "run_dir": str(self.workspace.run_dir(run_id)),
            "attempt_no": attempt_no,
            "input_artifact_refs": list(input_artifact_refs),
            "output_artifact_refs": list(output_artifact_refs),
        }

    def open_gate(
        self,
        run_id: str,
        attempt_no: int,
        *,
        gate_name: str,
        draft_artifact_name: str,
        agent: GateAgent,
        actor: str = "steward",
        preflight_result: PreflightResult | None = None,
    ) -> GateSession:
        """Open a human approval gate and persist the briefing plus initial session state."""
        self._assert_control_plane(actor)
        draft = self._load_gate_draft(run_id, attempt_no, gate_name, draft_artifact_name)
        briefing = self._build_gatekeeper_briefing(
            run_id,
            attempt_no,
            gate_name=gate_name,
            draft_artifact_name=draft_artifact_name,
            draft=draft,
            agent=agent,
            preflight_result=preflight_result,
        )
        briefing_path = self.workspace.save_gatekeeper_briefing(run_id, attempt_no, briefing)
        session = GateSession(
            gate_name=gate_name,
            attempt_no=attempt_no,
            status="mode_prompt",
            briefing_ref=str(briefing_path),
            command_history=[],
            question_answer_log=[],
            pending_diff_ref=None,
            supported_commands=["/auto-review", "/manual-review"],
            last_agent_response_ref=None,
            resolved_by=None,
            created_at=utc_now(),
            updated_at=utc_now(),
        )
        self.workspace.save_gate_session(run_id, attempt_no, session)
        manifest = self.workspace.load_run_manifest(run_id)
        manifest.current_task_status = TaskStatus.WAITING_FOR_HUMAN_APPROVAL.value
        manifest.updated_at = utc_now()
        self.workspace.save_run_manifest(run_id, manifest)
        self.workspace.append_phase_journal(
            run_id,
            PhaseJournalEntry(
                phase_name=gate_name,
                attempt_no=attempt_no,
                status=TaskStatus.WAITING_FOR_HUMAN_APPROVAL.value,
                input_artifact_refs=[briefing.artifact_ref],
                output_artifact_refs=[str(briefing_path)],
                intent_version_id=manifest.current_intent_version_id,
                idempotency_key=f"{run_id}:{gate_name}:{attempt_no}:open",
                failure_attribution=None,
                timestamp=utc_now(),
            ),
        )
        return session

    def process_gate_input(
        self,
        run_id: str,
        attempt_no: int,
        *,
        gate_name: str,
        draft_artifact_name: str,
        input_text: str,
        agent: GateAgent,
        actor: str = "steward",
        reviewed_by: str = "human",
    ) -> dict[str, Any]:
        """Process one human gate input and update gate/session/decision artifacts accordingly."""
        self._assert_control_plane(actor)
        session = self.workspace.load_gate_session(run_id, attempt_no, gate_name)
        draft = self._load_gate_draft(run_id, attempt_no, gate_name, draft_artifact_name)
        session.command_history.append(input_text)
        session.updated_at = utc_now()

        if session.status == "mode_prompt":
            if input_text.startswith("/auto-review"):
                recommendation = self.recommend_gate_review(
                    run_id,
                    attempt_no,
                    gate_name=gate_name,
                    draft_artifact_name=draft_artifact_name,
                    session=session,
                    actor=actor,
                )
                decision = self._apply_gate_review_recommendation(
                    run_id,
                    attempt_no,
                    gate_name=gate_name,
                    draft_artifact_name=draft_artifact_name,
                    draft=draft,
                    session=session,
                    recommendation=recommendation,
                )
                return {
                    "decision": decision,
                    "session": session,
                    "recommendation": recommendation,
                    "new_attempt_no": (
                        self.workspace.create_attempt(run_id)
                        if decision.decision == "reject_for_regen"
                        else None
                    ),
                }

            if not input_text.startswith("/manual-review"):
                session = self._enter_manual_gate_review(run_id, attempt_no, session)
            else:
                session = self._enter_manual_gate_review(run_id, attempt_no, session)
                return {"session": session, "mode": "manual_review"}

        if input_text.startswith("/suggest") or input_text.startswith("/recommend"):
            recommendation = self.recommend_gate_review(
                run_id,
                attempt_no,
                gate_name=gate_name,
                draft_artifact_name=draft_artifact_name,
                session=session,
                actor=actor,
            )
            response = _localized(
                self.language,
                (
                    f"Suggested gate decision: {recommendation.recommended_decision}\n"
                    f"Route target: {recommendation.route_target}\n"
                    f"Rationale: {recommendation.rationale}"
                ),
                (
                    f"建议的 Gate 决策：{recommendation.recommended_decision}\n"
                    f"后续路由：{recommendation.route_target}\n"
                    f"原因：{recommendation.rationale}"
                ),
            )
            response_path = self.workspace.write_supporting_artifact(
                run_id,
                attempt_no,
                f"{gate_name}.recommendation.txt",
                response,
            )
            session.last_agent_response_ref = str(response_path)
            self.workspace.save_gate_session(run_id, attempt_no, session)
            return {
                "session": session,
                "answer": response,
                "recommendation": recommendation,
            }

        if input_text.startswith("/approve"):
            approved_artifact_name = self._approved_artifact_name_for_gate(gate_name)
            self.workspace.freeze_approved_artifact(run_id, attempt_no, approved_artifact_name, draft)
            decision = GateDecision(
                gate_name=gate_name,
                attempt_no=attempt_no,
                decision="edit_and_approve" if session.pending_diff_ref else "approve_as_is",
                route_target=self._next_route_for_gate(gate_name),
                input_artifact_ref=self._artifact_ref(run_id, attempt_no, draft_artifact_name),
                approved_artifact_ref=self._artifact_ref(run_id, attempt_no, approved_artifact_name),
                review_notes=input_text.removeprefix("/approve").strip() or "approved",
                reviewed_by=reviewed_by,
                decided_at=utc_now(),
            )
            self.workspace.save_gate_decision(run_id, attempt_no, decision)
            session.status = "approved"
            session.resolved_by = reviewed_by
            self.workspace.save_gate_session(run_id, attempt_no, session)
            self._update_manifest_status(run_id, TaskStatus.APPROVED_BY_HUMAN)
            return {"decision": decision, "session": session, "new_attempt_no": None}

        if input_text.startswith("/reject"):
            route_target = self._reject_route_for_gate(gate_name, input_text)
            decision = GateDecision(
                gate_name=gate_name,
                attempt_no=attempt_no,
                decision="reject_for_regen",
                route_target=route_target,
                input_artifact_ref=self._artifact_ref(run_id, attempt_no, draft_artifact_name),
                approved_artifact_ref="",
                review_notes=input_text.removeprefix("/reject").strip() or "rejected",
                reviewed_by=reviewed_by,
                decided_at=utc_now(),
            )
            self.workspace.save_gate_decision(run_id, attempt_no, decision)
            session.status = "rejected"
            session.resolved_by = reviewed_by
            self.workspace.save_gate_session(run_id, attempt_no, session)
            self._update_manifest_status(run_id, TaskStatus.REJECTED_BY_HUMAN)
            new_attempt_no = self.workspace.create_attempt(run_id)
            return {"decision": decision, "session": session, "new_attempt_no": new_attempt_no}

        if input_text.startswith("/diff"):
            diff_text = self._current_gate_diff(run_id, attempt_no, gate_name, draft_artifact_name)
            if session.pending_diff_ref is None:
                diff_path = self.workspace.write_supporting_artifact(
                    run_id,
                    attempt_no,
                    f"{gate_name}.diff.txt",
                    diff_text,
                )
                session.pending_diff_ref = str(diff_path)
            self.workspace.save_gate_session(run_id, attempt_no, session)
            return {"session": session, "diff": diff_text}

        if input_text.startswith("/edit") or self._is_edit_request(input_text):
            edit_request = input_text.removeprefix("/edit").strip() if input_text.startswith("/edit") else input_text
            original_json = self._serialize_artifact(draft)
            revised_draft = agent.revise_draft(edit_request, draft)
            revised_json = self._serialize_artifact(revised_draft)
            diff_text = "\n".join(
                difflib.unified_diff(
                    original_json.splitlines(),
                    revised_json.splitlines(),
                    fromfile="before",
                    tofile="after",
                    lineterm="",
                )
            )
            draft_path = self.workspace.write_supporting_artifact(
                run_id,
                attempt_no,
                f"{gate_name}.working.json",
                revised_json,
            )
            diff_path = self.workspace.write_supporting_artifact(
                run_id,
                attempt_no,
                f"{gate_name}.diff.txt",
                diff_text or "no changes",
            )
            session.status = "pending_edit"
            session.pending_diff_ref = str(diff_path)
            session.last_agent_response_ref = str(draft_path)
            self.workspace.save_gate_session(run_id, attempt_no, session)
            refreshed_briefing = self._build_gatekeeper_briefing(
                run_id,
                attempt_no,
                gate_name=gate_name,
                draft_artifact_name=draft_artifact_name,
                draft=revised_draft,
                agent=agent,
                preflight_result=None,
            )
            refreshed_path = self.workspace.save_gatekeeper_briefing(run_id, attempt_no, refreshed_briefing)
            session.briefing_ref = str(refreshed_path)
            self.workspace.save_gate_session(run_id, attempt_no, session)
            return {"session": session, "diff": diff_text}

        answer = agent.answer_inquiry(input_text, draft)
        response_path = self.workspace.write_supporting_artifact(
            run_id,
            attempt_no,
            f"{gate_name}.answer.txt",
            answer,
        )
        session.question_answer_log.append(
            QuestionAnswer(
                question=input_text,
                answer=answer,
                timestamp=utc_now(),
            )
        )
        session.last_agent_response_ref = str(response_path)
        self.workspace.save_gate_session(run_id, attempt_no, session)
        return {"session": session, "answer": answer}

    def recommend_gate_review(
        self,
        run_id: str,
        attempt_no: int,
        *,
        gate_name: str,
        draft_artifact_name: str,
        session: GateSession | None = None,
        actor: str = "steward",
    ) -> GateReviewRecommendation:
        """Produce a deterministic Steward recommendation for AI auto-review or manual suggestion."""
        self._assert_control_plane(actor)
        active_session = session or self.workspace.load_gate_session(run_id, attempt_no, gate_name)
        briefing = self.workspace.load_gatekeeper_briefing(run_id, attempt_no, gate_name)
        draft = self._load_gate_draft(run_id, attempt_no, gate_name, draft_artifact_name)
        recommendation_decision = "edit_and_approve" if active_session.pending_diff_ref else "approve_as_is"
        route_target = self._next_route_for_gate(gate_name)
        rendered_risks = " ".join(briefing.risk_flags).lower()
        if any(marker in rendered_risks for marker in ("blocker", "fatal", "unsafe", "regression")):
            recommendation_decision = "reject_for_regen"
            route_target = self._reject_route_for_gate(gate_name, rendered_risks)
        rationale = _localized(
            self.language,
            (
                f"Steward recommends `{recommendation_decision}` for `{gate_name}`. "
                f"The current draft keeps the proposal focused on: {briefing.proposal_summary}"
            ),
            (
                f"Steward 建议在 `{gate_name}` 执行 `{recommendation_decision}`。"
                f"当前草案聚焦于：{briefing.proposal_summary}"
            ),
        )
        if active_session.pending_diff_ref:
            rationale = _localized(
                self.language,
                f"{rationale} A pending working diff already exists and should be approved if accepted.",
                f"{rationale} 当前已有待审工作副本 diff，如认可该修改可直接批准。",
            )
        recommendation = GateReviewRecommendation(
            gate_name=gate_name,
            attempt_no=attempt_no,
            recommended_decision=recommendation_decision,
            route_target=route_target,
            rationale=rationale,
            generated_by="steward",
            generated_at=utc_now(),
        )
        self.workspace.save_gate_review_recommendation(run_id, attempt_no, recommendation)
        return recommendation

    def _enter_manual_gate_review(
        self,
        run_id: str,
        attempt_no: int,
        session: GateSession,
    ) -> GateSession:
        """Switch one gate session from the blocking mode picker into manual review."""
        session.status = "manual_review"
        session.supported_commands = ["/approve", "/reject", "/edit", "/diff", "/suggest"]
        session.updated_at = utc_now()
        self.workspace.save_gate_session(run_id, attempt_no, session)
        return session

    def _apply_gate_review_recommendation(
        self,
        run_id: str,
        attempt_no: int,
        *,
        gate_name: str,
        draft_artifact_name: str,
        draft: ContractPack | TestPack,
        session: GateSession,
        recommendation: GateReviewRecommendation,
    ) -> GateDecision:
        """Convert an auto-review recommendation into the persisted gate decision."""
        approved_artifact_ref = ""
        if recommendation.recommended_decision != "reject_for_regen":
            approved_artifact_name = self._approved_artifact_name_for_gate(gate_name)
            self.workspace.freeze_approved_artifact(run_id, attempt_no, approved_artifact_name, draft)
            approved_artifact_ref = self._artifact_ref(run_id, attempt_no, approved_artifact_name)
        decision = GateDecision(
            gate_name=gate_name,
            attempt_no=attempt_no,
            decision=recommendation.recommended_decision,
            route_target=recommendation.route_target,
            input_artifact_ref=self._artifact_ref(run_id, attempt_no, draft_artifact_name),
            approved_artifact_ref=approved_artifact_ref,
            review_notes=recommendation.rationale,
            reviewed_by="steward_auto",
            decided_at=utc_now(),
        )
        self.workspace.save_gate_decision(run_id, attempt_no, decision)
        session.status = "rejected" if decision.decision == "reject_for_regen" else "approved"
        session.resolved_by = "steward_auto"
        session.supported_commands = []
        session.updated_at = utc_now()
        self.workspace.save_gate_session(run_id, attempt_no, session)
        self._update_manifest_status(
            run_id,
            TaskStatus.REJECTED_BY_HUMAN if decision.decision == "reject_for_regen" else TaskStatus.APPROVED_BY_HUMAN,
        )
        return decision

    def execute_high_risk_action(
        self,
        *,
        action_name: str,
        actor: str = "steward",
        auth_check: Callable[[], bool] | None = None,
        validate: Callable[[], bool] | None = None,
        dry_run: Callable[[], bool] | None = None,
        apply: Callable[[], bool] | None = None,
        health_check: Callable[[], bool] | None = None,
        rollback_if_needed: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Run the mandatory high-risk action protocol in the PRD-defined order."""
        self._assert_control_plane(actor)
        step_trace: list[dict[str, Any]] = [{"step": "plan", "ok": True, "action_name": action_name}]

        def _run_step(step_name: str, fn: Callable[[], bool] | None, *, default: bool = True) -> bool:
            """Execute one protocol step and capture its outcome in the high-risk trace."""
            if fn is None:
                step_trace.append({"step": step_name, "ok": default, "skipped": True})
                return default
            ok = bool(fn())
            step_trace.append({"step": step_name, "ok": ok})
            return ok

        if not _run_step("auth_check", auth_check):
            return {"status": "blocked", "step_trace": step_trace}
        if not _run_step("validate", validate):
            return {"status": "blocked", "step_trace": step_trace}
        if not _run_step("dry_run", dry_run):
            return {"status": "blocked", "step_trace": step_trace}
        if not _run_step("apply", apply):
            return {"status": "failed", "step_trace": step_trace}
        if _run_step("health_check", health_check):
            return {"status": "completed", "step_trace": step_trace}
        rollback_ok = _run_step("rollback_if_needed", rollback_if_needed, default=False)
        return {
            "status": "rolled_back" if rollback_ok else TaskStatus.HUMAN_INTERVENTION_REQUIRED.value,
            "step_trace": step_trace,
        }

    def handle_human_rejection(
        self,
        run_id: str,
        validator_report: ValidatorReport,
        *,
        rejection_classification: str,
        revised_intent: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Route a human rejection into the appropriate next control-plane destination."""
        manifest = self.workspace.load_run_manifest(run_id)
        if rejection_classification == "implementation_change":
            new_attempt_no = self.workspace.create_attempt(run_id)
            return {
                "route_target": "executor",
                "next_state": TaskStatus.QUEUED.value,
                "new_attempt_no": new_attempt_no,
                "intent_version_id": manifest.current_intent_version_id,
            }
        if rejection_classification == "spec_change":
            revised = revised_intent or self._read_intent_draft(run_id)
            intent = self.confirm_intent(
                run_id,
                task_goal=revised.get("task_goal"),
                success_criteria=revised.get("success_criteria"),
                key_constraints=revised.get("key_constraints"),
                explicit_non_goals=revised.get("explicit_non_goals"),
                version_source="human_rejection_spec_change",
            )
            new_attempt_no = self.workspace.create_attempt(run_id)
            return {
                "route_target": "architect",
                "next_state": TaskStatus.QUEUED.value,
                "new_attempt_no": new_attempt_no,
                "intent_version_id": intent.intent_version_id,
            }
        if rejection_classification == "strategy_change":
            self._update_manifest_status(run_id, TaskStatus.HUMAN_INTERVENTION_REQUIRED)
            return {
                "route_target": "human",
                "next_state": TaskStatus.HUMAN_INTERVENTION_REQUIRED.value,
                "new_attempt_no": None,
                "intent_version_id": manifest.current_intent_version_id,
            }
        if rejection_classification == "stop":
            self._update_manifest_status(run_id, TaskStatus.STOPPED_BY_HUMAN)
            return {
                "route_target": "human",
                "next_state": TaskStatus.STOPPED_BY_HUMAN.value,
                "new_attempt_no": None,
                "intent_version_id": manifest.current_intent_version_id,
            }
        raise ValueError(f"unsupported rejection classification: {rejection_classification}")

    def trigger_promotion(
        self,
        promotion: Any,
        run_id: str,
        attempt_no: int,
        validator_report: ValidatorReport,
        *,
        actor: str = "steward",
    ) -> PromotionReport:
        """Invoke promotion through the single control-plane authority."""
        self._assert_control_plane(actor)
        return promotion.promote(run_id, attempt_no, validator_report)

    def _assert_control_plane(self, actor: str) -> None:
        """Reject attempts to drive state transitions from outside the Steward control plane."""
        if actor != "steward":
            raise PermissionError("only the steward control plane may drive this action")

    def _clarification_question(self, field_name: str) -> dict[str, Any]:
        """Return the stock clarification prompt used when required intent fields are missing."""
        templates = {
            "task_goal": {
                "question": _localized(
                    self.language,
                    "What concrete outcome should the system deliver?",
                    "系统应交付什么具体结果？",
                ),
                "recommended_options": (
                    ["Expose a feature", "Fix a defect", "Refine a workflow"]
                    if self.language != "zh"
                    else ["交付一个功能", "修复一个缺陷", "优化一条流程"]
                ),
                "default": _localized(self.language, "Expose a feature", "交付一个功能"),
            },
            "success_criteria": {
                "question": _localized(
                    self.language,
                    "Which conditions must be true for this task to count as complete?",
                    "任务完成必须满足哪些条件？",
                ),
                "recommended_options": (
                    ["Tests pass", "Behavior is visible", "No regression in Docker"]
                    if self.language != "zh"
                    else ["测试通过", "行为可见", "Docker 中无回归"]
                ),
                "default": _localized(self.language, "Tests pass", "测试通过"),
            },
            "key_constraints": {
                "question": _localized(
                    self.language,
                    "Which constraints must the implementation obey?",
                    "实现必须遵守哪些约束？",
                ),
                "recommended_options": (
                    ["Python only", "Docker-only validation", "No host mutations"]
                    if self.language != "zh"
                    else ["仅使用 Python", "仅在 Docker 中验证", "不得修改宿主机"]
                ),
                "default": _localized(self.language, "Docker-only validation", "仅在 Docker 中验证"),
            },
        }
        return {"field": field_name, **templates[field_name]}

    def _rework_feedback_summary(self, target_role: str, source_phase: str, failure_reason: str) -> str:
        """Create the human- and agent-readable summary attached to a loop-back request."""
        return _localized(
            self.language,
            (
                f"Steward loop-back summary: `{source_phase}` produced an invalid `{target_role}` artifact. "
                f"Regeneration is required because: {failure_reason}"
            ),
            (
                f"Steward 回流摘要：`{source_phase}` 产出的 `{target_role}` 工件无效。"
                f"必须重新生成，原因是：{failure_reason}"
            ),
        )

    def _rework_feedback_change_request(self, target_role: str, failure_reason: str) -> str:
        """Create the specific regeneration request that Steward sends to the next target role."""
        if "ExternalInteraction.__init__()" in failure_reason or (
            "declared_external_interactions" in failure_reason
            and "interaction_type" in failure_reason
            and "mock_available" in failure_reason
        ):
            return _localized(
                self.language,
                "Regenerate `declared_external_interactions` using only complete objects. "
                "Every ExternalInteraction must define `interaction_type`, `target`, `purpose`, and `mock_available`. "
                "If no outbound interaction is justified, return an empty list instead of partial objects.",
                "请重新生成 `declared_external_interactions`，且只能输出完整对象。"
                "每个 ExternalInteraction 都必须包含 `interaction_type`、`target`、`purpose`、`mock_available`。"
                "如果没有合理的外部交互，请返回空列表，而不是半截对象。",
            )
        if "ChangedFilePlan" in failure_reason and "changed_file_plans" in failure_reason:
            return _localized(
                self.language,
                "Regenerate `changed_file_plans` using only complete objects. "
                "Every ChangedFilePlan must define `path`, `operation`, `purpose`, and `content_guidance`. "
                "Use a compact file plan instead of partial blueprint entries.",
                "请重新生成 `changed_file_plans`，且只能输出完整对象。"
                "每个 ChangedFilePlan 都必须包含 `path`、`operation`、`purpose`、`content_guidance`。"
                "请输出紧凑的文件计划，而不是半截蓝图条目。",
            )
        if "HealthCheckRule.__init__()" in failure_reason or (
            "health_check_rules" in failure_reason and "HealthCheckRule" in failure_reason
        ):
            return _localized(
                self.language,
                "Regenerate `contract_test_pack.health_check_rules` using only complete objects. "
                "Every HealthCheckRule must define `name`, `check_type`, `target`, and `expectation`. "
                "If you cannot justify a health-check probe, return an empty list instead of partial objects.",
                "请重新生成 `contract_test_pack.health_check_rules`，且只能输出完整对象。"
                "每个 HealthCheckRule 都必须包含 `name`、`check_type`、`target`、`expectation`。"
                "如果无法证明需要健康检查，请返回空列表，而不是半截对象。",
            )
        if "MergeCandidate JSON payload" in failure_reason or "MergeCandidate" in failure_reason and "JSON" in failure_reason:
            return _localized(
                self.language,
                "Regenerate the `MergeCandidate` as one complete JSON object. "
                "Do not stream partial file content or stop mid-file. "
                "Every response must preserve `changed_files`, `entry_point`, `run_command`, `base_revision`, "
                "and `base_tree_fingerprint`.",
                "请将 `MergeCandidate` 重新生成为一个完整的 JSON 对象。"
                "不要输出半截文件内容，也不要在文件中途停止。"
                "每次响应都必须保留 `changed_files`、`entry_point`、`run_command`、`base_revision` "
                "和 `base_tree_fingerprint`。",
            )
        return _localized(
            self.language,
            f"Regenerate the `{target_role}` artifact so it fully satisfies the persisted schema. Failure detail: {failure_reason}",
            f"请重新生成 `{target_role}` 工件，并确保它完整满足持久化 schema。失败详情：{failure_reason}",
        )

    def _looks_like_token_pressure_failure(self, failure_reason: str) -> bool:
        """Return whether the failure looks like output truncation or another token-budget exhaustion symptom."""
        lowered = failure_reason.lower()
        return (
            "did not return a valid json object" in lowered
            or "truncated" in lowered
            or "retry_history=" in lowered
            or "max_tokens" in lowered
            or "token" in lowered and "json" in lowered
        )

    def _extract_highest_requested_max_tokens(self, failure_reason: str) -> int | None:
        """Extract the largest tried max_tokens value from the backend retry-history suffix when present."""
        marker = "retry_history="
        index = failure_reason.find(marker)
        if index == -1:
            return None
        payload = failure_reason[index + len(marker) :].strip()
        try:
            history = json.loads(payload)
        except json.JSONDecodeError:
            return None
        requested = [
            int(item.get("requested_max_tokens", 0))
            for item in history
            if isinstance(item, dict) and item.get("requested_max_tokens")
        ]
        return max(requested) if requested else None

    def _write_intent_draft(self, run_id: str, draft: dict[str, Any], missing_fields: list[str]) -> None:
        """Persist the mutable intent draft that exists before human confirmation."""
        payload = {
            "draft": draft,
            "missing_fields": missing_fields,
            "generated_at": utc_now().isoformat(),
        }
        metadata = json.dumps(payload, sort_keys=True, ensure_ascii=True)
        self.workspace.current_intent_path(run_id).write_text(
            f"<!-- close_claw_intent_draft {metadata} -->\n# Intent Draft\n",
            encoding="utf-8",
        )

    def _read_intent_draft(self, run_id: str) -> dict[str, Any]:
        """Load the mutable pre-confirmation intent draft from the workspace pointer file."""
        first_line = self.workspace.current_intent_path(run_id).read_text(encoding="utf-8").splitlines()[0]
        prefix = "<!-- close_claw_intent_draft "
        suffix = " -->"
        if first_line.startswith(prefix) and first_line.endswith(suffix):
            metadata = json.loads(first_line[len(prefix) : -len(suffix)])
            return metadata["draft"]
        return {}

    def _build_dead_letter_snapshot(
        self,
        run_id: str,
        *,
        attempt_no: int,
        phase_name: str,
        failure_reason: str,
        intent_version_id: str,
        diagnostics: dict[str, Any] | None = None,
    ) -> DeadLetterSnapshot:
        """Construct a replayable dead-letter snapshot from the phase journal and current failure."""
        loop_trace = [
            LoopTrace(
                phase=entry.phase_name,
                attempt_no=entry.attempt_no,
                failure_reason=entry.failure_attribution or entry.status,
                timestamp=entry.timestamp,
            )
            for entry in self.workspace.load_phase_journal(run_id)
            if entry.failure_attribution or entry.status in {TaskStatus.FAILED.value, "dead_lettered"}
        ]
        if not loop_trace:
            loop_trace = [
                LoopTrace(
                    phase=phase_name,
                    attempt_no=attempt_no,
                    failure_reason=failure_reason,
                    timestamp=utc_now(),
                )
            ]
        return DeadLetterSnapshot(
            run_id=run_id,
            attempt_no=attempt_no,
            current_phase=phase_name,
            retry_count=len(loop_trace),
            loop_trace=loop_trace,
            last_failure_reason=failure_reason,
            key_log_summary=failure_reason,
            recommended_intervention_point=phase_name,
            intent_version_id=intent_version_id,
            failure_fingerprint=(diagnostics or {}).get("failure_fingerprint"),
            created_at=utc_now(),
        )

    def _build_gatekeeper_briefing(
        self,
        run_id: str,
        attempt_no: int,
        *,
        gate_name: str,
        draft_artifact_name: str,
        draft: ContractPack | TestPack,
        agent: GateAgent,
        preflight_result: PreflightResult | None,
    ) -> GatekeeperBriefing:
        """Build the human-facing gate briefing from the draft artifact and review metadata."""
        review_metadata = getattr(draft, "review_metadata", None)
        what_to_check = list(getattr(review_metadata, "recommended_review_focus", []))
        if not what_to_check and preflight_result is not None:
            what_to_check.extend(preflight_result.failures or preflight_result.warnings)
        if not what_to_check:
            what_to_check = (
                ["schema completeness", "boundary alignment", "downstream impact"]
                if self.language != "zh"
                else ["模式完整性", "边界一致性", "下游影响"]
            )
        risk_flags = list(preflight_result.failures if preflight_result else [])
        risk_flags.extend(preflight_result.warnings if preflight_result else [])
        conflict_flag = getattr(review_metadata, "conflict_with_existing_arch", None)
        if conflict_flag:
            risk_flags.append(conflict_flag)
        tradeoff_notes = list(getattr(review_metadata, "main_tradeoffs", [])) or [
            _localized(self.language, "Review intent/contract alignment", "检查意图与契约是否一致")
        ]
        proposal_summary = self._gate_proposal_summary(gate_name, draft)
        proposal_highlights = self._gate_proposal_highlights(draft)
        next_action_summary = self._gate_next_action_summary(gate_name, draft)
        return GatekeeperBriefing(
            gate_name=gate_name,
            attempt_no=attempt_no,
            artifact_ref=self._artifact_ref(run_id, attempt_no, draft_artifact_name),
            where_are_we=_localized(
                self.language,
                f"{gate_name} for attempt {attempt_no}",
                f"当前位于第 {attempt_no} 轮的 {gate_name}",
            ),
            what_is_this=_localized(
                self.language,
                f"{draft.__class__.__name__} awaiting human review",
                f"{draft.__class__.__name__} 正在等待人工审查",
            ),
            proposal_summary=proposal_summary,
            proposal_highlights=proposal_highlights,
            next_action_summary=next_action_summary,
            what_to_check=what_to_check,
            what_happens_next=self._next_route_for_gate(gate_name),
            recommended_inquiries=agent.provide_recommended_inquiries(draft)[:5],
            tradeoff_notes=tradeoff_notes,
            risk_flags=risk_flags,
            evidence_refs=[self._artifact_ref(run_id, attempt_no, draft_artifact_name)],
            generated_by="steward",
            generated_at=utc_now(),
        )

    def _gate_proposal_summary(self, gate_name: str, draft: ContractPack | TestPack) -> str:
        """Summarize the current AI-authored proposal so human reviewers can scan intent quickly."""
        if isinstance(draft, ContractPack):
            service_name = str(draft.interface_constraints.get("service_name", "service"))
            method = str(draft.interface_constraints.get("method", "UNKNOWN"))
            path = str(draft.interface_constraints.get("path", "/"))
            module_count = len(draft.module_boundaries)
            dependency_count = len(draft.dependency_requirements)
            return _localized(
                self.language,
                (
                    f"Architect proposes `{service_name}` behind `{method} {path}` with "
                    f"{module_count} bounded module area(s) and {dependency_count} declared runtime dependency(ies)."
                ),
                (
                    f"Architect 当前方案是为 `{service_name}` 设计 `{method} {path}` 接口，"
                    f"并给出 {module_count} 个受边界约束的模块区域与 {dependency_count} 项显式运行时依赖。"
                ),
            )

        health_check_count = len(draft.contract_test_pack.health_check_rules)
        rubric_count = len(draft.intent_judge_pack.judge_rubric_checklist)
        command_count = len(draft.contract_test_pack.test_commands)
        return _localized(
            self.language,
            (
                f"Tester proposes {len(draft.contract_test_pack.test_files)} executable test file(s), "
                f"{command_count} test command(s), {health_check_count} health check(s), and "
                f"{rubric_count} intent rubric item(s) for the approved contract."
            ),
            (
                f"Tester 当前方案为已批准契约设计了 {len(draft.contract_test_pack.test_files)} 个可执行测试文件、"
                f"{command_count} 条测试命令、{health_check_count} 个健康检查以及 {rubric_count} 条意图验收 rubric。"
            ),
        )

    def _gate_proposal_highlights(self, draft: ContractPack | TestPack) -> list[str]:
        """Extract the most review-relevant proposal details from one gate artifact."""
        if isinstance(draft, ContractPack):
            service_name = str(draft.interface_constraints.get("service_name", "service"))
            method = str(draft.interface_constraints.get("method", "UNKNOWN"))
            path = str(draft.interface_constraints.get("path", "/"))
            entry_function = str(draft.interface_constraints.get("entry_function", "main"))
            boundary_keys = self._preview_values(draft.module_boundaries.keys())
            dependencies = self._preview_values(draft.dependency_requirements)
            external_targets = self._preview_values(
                interaction.target for interaction in draft.declared_external_interactions
            )
            return [
                _localized(
                    self.language,
                    f"Interface: `{service_name}` exposes `{method} {path}` via `{entry_function}`.",
                    f"接口：`{service_name}` 通过 `{entry_function}` 暴露 `{method} {path}`。",
                ),
                _localized(
                    self.language,
                    f"Module boundaries: {boundary_keys}.",
                    f"模块边界：{boundary_keys}。",
                ),
                _localized(
                    self.language,
                    f"Declared dependencies: {dependencies}.",
                    f"显式依赖：{dependencies}。",
                ),
                _localized(
                    self.language,
                    f"External interactions: {external_targets}.",
                    f"外部交互：{external_targets}。",
                ),
                _localized(
                    self.language,
                    f"Startup assumptions: {draft.startup_instructions}.",
                    f"启动假设：{draft.startup_instructions}。",
                ),
            ]

        health_checks = self._preview_values(
            f"{rule.name}@{rule.target}" for rule in draft.contract_test_pack.health_check_rules
        )
        rubric_items = self._preview_values(
            item.description for item in draft.intent_judge_pack.judge_rubric_checklist
        )
        evidence_needs = self._preview_values(draft.intent_judge_pack.evidence_collection_requirements)
        return [
            _localized(
                self.language,
                f"Test files: {self._preview_values(draft.contract_test_pack.test_files)}.",
                f"测试文件：{self._preview_values(draft.contract_test_pack.test_files)}。",
            ),
            _localized(
                self.language,
                f"Test commands: {self._preview_values(draft.contract_test_pack.test_commands)}.",
                f"测试命令：{self._preview_values(draft.contract_test_pack.test_commands)}。",
            ),
            _localized(
                self.language,
                f"Health checks: {health_checks}.",
                f"健康检查：{health_checks}。",
            ),
            _localized(
                self.language,
                f"Acceptance rubric: {rubric_items}.",
                f"验收 rubric：{rubric_items}。",
            ),
            _localized(
                self.language,
                f"Evidence requirements: {evidence_needs}.",
                f"证据要求：{evidence_needs}。",
            ),
        ]

    def _gate_next_action_summary(self, gate_name: str, draft: ContractPack | TestPack) -> str:
        """Describe what downstream role will do if the human approves the current proposal."""
        if gate_name == "architect_gate":
            service_name = (
                str(draft.interface_constraints.get("service_name", "service"))
                if isinstance(draft, ContractPack)
                else "service"
            )
            return _localized(
                self.language,
                (
                    f"If approved, Tester will derive executable tests and an intent rubric for "
                    f"`{service_name}` without expanding the contract scope."
                ),
                f"如果批准，Tester 将围绕 `{service_name}` 生成可执行测试与意图 rubric，且不会擅自扩大契约范围。",
            )

        return _localized(
            self.language,
            "If approved, Executor will implement against this fixed validation surface and preserve the approved contract.",
            "如果批准，Executor 将在保持已批准契约不变的前提下，按照这套固定验证面生成实现。",
        )

    def _preview_values(self, values: Any, *, limit: int = 3) -> str:
        """Render a bounded, human-readable preview of iterable values for briefings."""
        items = [str(item).strip() for item in values if str(item).strip()]
        if not items:
            return _localized(self.language, "(none)", "（无）")
        preview = items[:limit]
        if len(items) > limit:
            preview.append(
                _localized(self.language, f"+{len(items) - limit} more", f"另有 {len(items) - limit} 项")
            )
        return ", ".join(preview)

    def _load_gate_draft(
        self,
        run_id: str,
        attempt_no: int,
        gate_name: str,
        draft_artifact_name: str,
    ) -> ContractPack | TestPack:
        """Load the gate draft, preferring a working copy created by prior edits."""
        working_path = self.workspace.attempt_dir(run_id, attempt_no) / "artifacts" / f"{gate_name}.working.json"
        artifact_cls = {
            "contract_pack_generated": ContractPack,
            "test_pack_generated": TestPack,
        }[draft_artifact_name]
        if working_path.exists():
            return from_dict(artifact_cls, json.loads(working_path.read_text(encoding="utf-8")))
        return self.workspace.load_attempt_artifact(run_id, attempt_no, draft_artifact_name)

    def _skill_query_fragments(self, run_id: str, attempt_no: int, target_role: str) -> list[str]:
        """Collect failure and review fragments that should influence skill and memory retrieval."""
        fragments: list[str] = []
        rework_path = self.workspace.latest_rework_feedback_path(
            run_id,
            target_role,
            before_attempt_no=max(0, attempt_no - 1),
        )
        if rework_path is not None:
            payload = json.loads(rework_path.read_text(encoding="utf-8"))
            fragments.extend(
                [
                    str(payload.get("failure_reason", "")),
                    str(payload.get("change_request", "")),
                    str(payload.get("summary", "")),
                ]
            )
        resolution_path = self.workspace.latest_resolution_decision_path(
            run_id,
            before_attempt_no=max(0, attempt_no - 1),
        )
        if resolution_path is not None:
            decision = from_dict(
                ResolutionDecision,
                json.loads(resolution_path.read_text(encoding="utf-8")),
            )
            fragments.extend([decision.change_request, decision.review_notes, decision.option_id])
        return [fragment for fragment in fragments if fragment]

    def _load_usage_records_for_plan(self, plan: SkillSelectionPlan) -> list[SkillUsageRecord]:
        """Load the usage records previously seeded for one skill selection plan."""
        usages: list[SkillUsageRecord] = []
        for selection in plan.selected_skills:
            matches = [
                usage
                for usage in self.workspace.list_skill_usage_records(skill_id=selection.skill_id)
                if usage.run_id == plan.run_id
                and usage.attempt_no == plan.attempt_no
                and usage.target_role == plan.target_role
            ]
            if matches:
                usages.append(matches[-1])
        return usages

    def _serialize_artifact(self, artifact: ContractPack | TestPack) -> str:
        """Render a gate artifact into stable JSON for diffs and working-copy persistence."""
        return json.dumps(artifact.to_dict(), indent=2, sort_keys=True, ensure_ascii=True)

    def _artifact_ref(self, run_id: str, attempt_no: int, artifact_name: str) -> str:
        """Resolve a logical artifact name into its persisted workspace path."""
        return str(self.workspace.artifact_path(run_id, attempt_no, artifact_name))

    def _approved_artifact_name_for_gate(self, gate_name: str) -> str:
        """Map each gate to the canonical artifact name written after approval."""
        return {
            "architect_gate": "contract_pack",
            "tester_gate": "test_pack",
        }[gate_name]

    def _next_route_for_gate(self, gate_name: str) -> str:
        """Return the downstream phase unlocked by a successful gate approval."""
        return {
            "architect_gate": "tester",
            "tester_gate": "executor",
        }[gate_name]

    def _reject_route_for_gate(self, gate_name: str, input_text: str) -> str:
        """Infer the regeneration target when a human rejects a gate artifact."""
        if gate_name == "architect_gate":
            return "architect"
        if "contract" in input_text.lower():
            return "architect"
        return "tester"

    def _current_gate_diff(
        self,
        run_id: str,
        attempt_no: int,
        gate_name: str,
        draft_artifact_name: str,
    ) -> str:
        """Render the diff between the original draft and the current working copy."""
        original = self.workspace.load_attempt_artifact(run_id, attempt_no, draft_artifact_name)
        revised = self._load_gate_draft(run_id, attempt_no, gate_name, draft_artifact_name)
        original_json = self._serialize_artifact(original)
        revised_json = self._serialize_artifact(revised)
        diff_lines = difflib.unified_diff(
            original_json.splitlines(),
            revised_json.splitlines(),
            fromfile="generated",
            tofile="working",
            lineterm="",
        )
        diff_text = "\n".join(diff_lines)
        return diff_text or "no pending diff"

    def _is_edit_request(self, text: str) -> bool:
        """Heuristically detect natural-language edit requests in the gate REPL."""
        lowered = text.lower()
        return any(keyword in lowered for keyword in ("edit", "change", "update", "revise"))

    def _update_manifest_status(self, run_id: str, status: TaskStatus) -> None:
        """Update only the run status field while preserving the rest of the manifest."""
        manifest = self.workspace.load_run_manifest(run_id)
        manifest.current_task_status = status.value
        manifest.updated_at = utc_now()
        self.workspace.save_run_manifest(run_id, manifest)


class RunDriver:
    """Minimal synchronous run driver that enforces Steward-only transitions.

    RunDriver exists so higher-level orchestration can ask for phase advancement
    without learning Steward internals.
    """

    def __init__(self, steward: Steward) -> None:
        """Bind the adapter to the sole control-plane instance."""
        self.steward = steward

    def advance(
        self,
        run_id: str,
        attempt_no: int,
        *,
        current_phase: str,
        next_phase: str,
        actor: str = "steward",
        input_artifact_refs: list[str] | None = None,
        output_artifact_refs: list[str] | None = None,
    ) -> dict[str, Any]:
        """Delegate one phase transition request to the Steward control plane."""
        return self.steward.advance_phase(
            run_id,
            attempt_no,
            current_phase=current_phase,
            next_phase=next_phase,
            actor=actor,
            input_artifact_refs=input_artifact_refs,
            output_artifact_refs=output_artifact_refs,
        )
