"""Data contracts for the close_claw control system.

This module is intentionally kept as a pure contract layer:

- Each dataclass defines a persisted artifact or in-memory handoff payload.
- Classes in this file should not own orchestration, I/O, routing, or sandbox logic.
- Fingerprints are enforced here so every upper layer can trust artifact integrity.

Keeping the artifact schema separate from control, execution, and promotion logic
prevents "god classes" where state, behavior, and persistence become entangled.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .serialization import ArtifactIntegrityError, compute_sha256, to_primitive


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


@dataclass
class FingerprintedModel:
    """Base contract for artifacts that must be content-addressable and auditable."""

    sha256: str = field(default="", kw_only=True)

    def __post_init__(self) -> None:
        """Validate any supplied fingerprint and compute the canonical fingerprint on construction."""
        expected = compute_sha256(self)
        if self.sha256 and self.sha256 != expected:
            raise ArtifactIntegrityError(
                f"{self.__class__.__name__} sha256 mismatch: {self.sha256} != {expected}"
            )
        self.sha256 = expected

    def refresh_sha256(self) -> None:
        """Recompute the artifact fingerprint after in-memory mutation."""
        self.sha256 = compute_sha256(self)

    def to_dict(self) -> dict[str, Any]:
        """Convert the dataclass tree into a JSON-safe payload for persistence."""
        return to_primitive(self)


@dataclass
class IntentVersion(FingerprintedModel):
    """Frozen intent contract confirmed by human review before downstream execution."""

    intent_version_id: str
    task_goal: str
    success_criteria: list[str]
    key_constraints: list[str]
    explicit_non_goals: list[str]
    version_source: str
    generated_at: datetime


@dataclass
class TestingStrategy(FingerprintedModel):
    """Executable testing contract attached to a contract pack."""

    test_framework: str
    test_command: str
    test_dependencies: list[str]
    mock_strategy: str
    mock_config: dict[str, Any]


@dataclass
class ReviewMetadata(FingerprintedModel):
    """Human-review guidance attached to contract and test artifacts."""

    key_design_decisions: list[str]
    main_tradeoffs: list[str]
    recommended_review_focus: list[str]
    conflict_with_existing_arch: str | None
    change_necessity_explanation: str | None
    new_modified_unchanged_markers: dict[str, str]


@dataclass
class ExternalInteraction(FingerprintedModel):
    """Declared outbound dependency that the harness and reviewers must account for."""

    interaction_type: str
    target: str
    purpose: str
    mock_available: bool


@dataclass
class ContractPack(FingerprintedModel):
    """Architect output that constrains implementation boundaries and interfaces."""

    intent_version_id: str
    interface_constraints: dict[str, Any]
    data_constraints: dict[str, Any]
    module_boundaries: dict[str, Any]
    dependency_requirements: list[str]
    testing_strategy: TestingStrategy
    declared_external_interactions: list[ExternalInteraction]
    startup_instructions: str
    review_metadata: ReviewMetadata
    generated_at: datetime


@dataclass
class HealthCheckRule(FingerprintedModel):
    """Probe definition used by the sandbox harness after startup."""

    name: str
    check_type: str
    target: str
    expectation: str


@dataclass
class ContractTestPack(FingerprintedModel):
    """Machine-executable contract validation chain produced by the Tester."""

    test_files: list[str]
    test_commands: list[str]
    health_check_rules: list[HealthCheckRule]
    expected_coverage: float


@dataclass
class RubricItem(FingerprintedModel):
    """One intent-level acceptance criterion for the judge chain."""

    item_id: str
    description: str
    severity: str
    validation_method: str


@dataclass
class IntentJudgePack(FingerprintedModel):
    """Intent validation rubric kept independent from executable tests."""

    judge_rubric_checklist: list[RubricItem]
    evidence_collection_requirements: list[str]


@dataclass
class TestPack(FingerprintedModel):
    """Tester output combining executable tests and judge-facing acceptance rubrics."""

    intent_version_id: str
    contract_test_pack: ContractTestPack
    intent_judge_pack: IntentJudgePack
    review_metadata: ReviewMetadata
    generated_at: datetime


@dataclass
class ChangedFile(FingerprintedModel):
    """Single file delta inside a merge candidate."""

    path: str
    operation: str
    content: str | None
    diff: str | None


@dataclass
class ChangedFilePlan(FingerprintedModel):
    """Per-file generation plan used before assembling a final MergeCandidate.

    This keeps Executor generation granular: the model first decides *which* files
    should change and *why*, then generates each file independently. The plan is
    capability data only; it does not mutate any workspace directly.
    """

    path: str
    operation: str
    purpose: str
    content_guidance: list[str]


@dataclass
class FilePatch(FingerprintedModel):
    """One bounded text patch applied to a single file body.

    Patch objects make implementation synthesis auditable and restartable:
    Executor can regenerate only the failing patch plan instead of rewriting an
    entire file or the whole MergeCandidate payload.
    """

    patch_id: str
    patch_type: str
    target_snippet: str
    new_snippet: str
    replace_all: bool
    rationale: str


@dataclass
class ChangedFilePatchPlan(FingerprintedModel):
    """Patch-level realization plan for one ChangedFilePlan.

    The blueprint decides *which files* should change. A ChangedFilePatchPlan
    then decides *how one file* should be transformed through bounded text
    patches before the final ChangedFile content is assembled.
    """

    path: str
    operation: str
    purpose: str
    patches: list[FilePatch]
    final_assertions: list[str]


@dataclass
class ImplementationBlueprint(FingerprintedModel):
    """Executor-side file plan that is later materialized into ChangedFile items.

    The blueprint exists to reduce large single-shot JSON payloads. It preserves
    the MergeCandidate contract while allowing Executor to generate one file at a
    time under Steward-controlled retries and token budgets.
    """

    intent_version_id: str
    change_summary: str
    entry_point: str
    run_command: str
    changed_file_plans: list[ChangedFilePlan]
    contract_version_ref: str
    generated_at: datetime


@dataclass
class MergeCandidate(FingerprintedModel):
    """Executor output that proposes a workspace mutation without applying it."""

    intent_version_id: str
    base_revision: str
    base_tree_fingerprint: str
    changed_files: list[ChangedFile]
    change_summary: str
    entry_point: str
    run_command: str
    contract_version_ref: str
    generated_at: datetime


@dataclass
class EvidenceSummary(FingerprintedModel):
    """Condensed execution evidence extracted from sandbox logs and probes."""

    exception_types: list[str]
    stack_traces: list[str]
    exit_codes: list[int]
    probe_failures: list[str]
    startup_failures: list[str]
    error_fingerprints: dict[str, int]
    key_error_contexts: list[str]


@dataclass
class ExecutionReport(FingerprintedModel):
    """Structured sandbox execution result used by Validator and Promotion."""

    attempt_no: int
    startup_success: bool
    health_check_pass: bool
    stdout_summary: str
    stderr_summary: str
    api_probe_samples: list[dict[str, Any]]
    syntax_check_results: dict[str, Any]
    basic_test_results: dict[str, Any]
    evidence_summary: EvidenceSummary
    artifact_index: dict[str, str]
    cold_start_ms: int
    cache_hit: bool
    generated_at: datetime


@dataclass
class ChecklistResult(FingerprintedModel):
    """Per-rubric evaluation result emitted by the judge chain."""

    item_id: str
    passed: bool
    severity: str
    evidence_refs: list[str]
    reasoning: str


@dataclass
class ValidatorReport(FingerprintedModel):
    """Validator routing decision that merges contract truth and intent truth."""

    attempt_no: int
    machine_gate_pass: bool
    failure_attribution: str | None
    route_target: str | None
    judge_confidence: float
    judge_abstained: bool
    consistency_check_status: str
    checklist_results: list[ChecklistResult]
    blocker_failures: list[str]
    advisory_flags: list[str]
    evidence_refs: list[str]
    suggested_rework: str
    conflict_detected: bool
    intent_version_id: str
    generated_at: datetime


@dataclass
class PromotionReport(FingerprintedModel):
    """Promotion outcome describing apply, regression, and rollback behavior."""

    attempt_no: int
    apply_success: bool
    baseline_check_pass: bool
    conflict_detected: bool
    dry_run_result: dict[str, Any]
    post_apply_validation: dict[str, Any]
    rollback_triggered: bool
    rollback_success: bool | None
    next_state: str
    conflict_summary: str | None
    side_effect_markers_ref: str
    generated_at: datetime


@dataclass
class GatekeeperBriefing(FingerprintedModel):
    """Human-facing review brief for an Architect or Tester gate."""

    gate_name: str
    attempt_no: int
    artifact_ref: str
    where_are_we: str
    what_is_this: str
    proposal_summary: str
    proposal_highlights: list[str]
    next_action_summary: str
    what_to_check: list[str]
    what_happens_next: str
    recommended_inquiries: list[str]
    tradeoff_notes: list[str]
    risk_flags: list[str]
    evidence_refs: list[str]
    generated_by: str
    generated_at: datetime


@dataclass
class QuestionAnswer(FingerprintedModel):
    """One inquiry/response exchange captured during a human gate session."""

    question: str
    answer: str
    timestamp: datetime


@dataclass
class GateSession(FingerprintedModel):
    """Persisted state of a gate REPL session so retries remain auditable."""

    gate_name: str
    attempt_no: int
    status: str
    briefing_ref: str
    command_history: list[str]
    question_answer_log: list[QuestionAnswer]
    pending_diff_ref: str | None
    supported_commands: list[str]
    last_agent_response_ref: str | None
    resolved_by: str | None
    created_at: datetime
    updated_at: datetime


@dataclass
class GateDecision(FingerprintedModel):
    """Terminal human decision recorded at the end of a gate session."""

    gate_name: str
    attempt_no: int
    decision: str
    route_target: str | None
    input_artifact_ref: str
    approved_artifact_ref: str
    review_notes: str
    reviewed_by: str
    decided_at: datetime


@dataclass
class GateReviewRecommendation(FingerprintedModel):
    """Steward-authored auto-review recommendation for one gate session."""

    gate_name: str
    attempt_no: int
    recommended_decision: str
    route_target: str | None
    rationale: str
    generated_by: str
    generated_at: datetime


@dataclass
class SummaryBlock(FingerprintedModel):
    """Budget-reduced summary of an upstream artifact section."""

    section: str
    summary: str
    token_count: int


@dataclass
class ExcerptBlock(FingerprintedModel):
    """Short excerpt retained when even summarized context exceeds the budget."""

    section: str
    excerpt: str
    line_range: tuple[int, int] | None
    token_count: int


@dataclass
class ContextPack(FingerprintedModel):
    """Budgeted prompt payload for a single agent role.

    A ContextPack intentionally carries only the minimum set of selected fields,
    summaries, excerpts, and back-references needed by one downstream role.
    """

    target_agent_role: str
    token_budget: int
    actual_token_count: int
    compression_ratio: float
    artifact_refs: list[str]
    selected_fields: dict[str, Any]
    summary_blocks: list[SummaryBlock]
    excerpt_blocks: list[ExcerptBlock]
    omitted_sections: list[str]
    traceback_refs: dict[str, str]
    generated_at: datetime


@dataclass
class RunManifest(FingerprintedModel):
    """Top-level mutable run state owned by the Steward control plane."""

    run_id: str
    current_attempt_no: int
    current_task_status: str
    current_intent_version_id: str
    canonical_workspace_id: str
    latest_successful_phase: str | None
    last_dead_letter_summary: str | None
    retry_budgets: dict[str, int]
    total_token_consumption: dict[str, int]
    created_at: datetime
    updated_at: datetime


@dataclass
class PhaseJournalEntry(FingerprintedModel):
    """Append-only audit record for every phase transition and notable side event."""

    phase_name: str
    attempt_no: int
    status: str
    input_artifact_refs: list[str]
    output_artifact_refs: list[str]
    intent_version_id: str
    idempotency_key: str
    failure_attribution: str | None
    timestamp: datetime


@dataclass
class SideEffectMarker(FingerprintedModel):
    """Trace record for external side effects that may require dedupe or recovery."""

    side_effect_id: str
    side_effect_type: str
    target_object: str
    side_effect_class: str
    idempotency_key: str
    committed: bool
    commit_timestamp: datetime | None
    compensation_plan_ref: str | None
    rollback_status: str | None
    manual_intervention_required: bool
    attempt_no: int
    created_at: datetime


@dataclass
class LoopTrace(FingerprintedModel):
    """Compact failure breadcrumb used inside dead-letter snapshots."""

    phase: str
    attempt_no: int
    failure_reason: str
    timestamp: datetime


@dataclass
class DeadLetterSnapshot(FingerprintedModel):
    """Failure snapshot emitted when automation must stop for human intervention."""

    run_id: str
    attempt_no: int
    current_phase: str
    retry_count: int
    loop_trace: list[LoopTrace]
    last_failure_reason: str
    key_log_summary: str
    recommended_intervention_point: str
    intent_version_id: str
    created_at: datetime
    failure_fingerprint: str | None = None


@dataclass
class SkillSeed(FingerprintedModel):
    """Reusable skill pattern captured from a successful human-selected resolution.

    SkillSeed is intentionally capability-only data. It describes a repeatable method
    that may be injected into future agent ContextPacks, but it does not carry
    control-plane authority or direct workspace mutation privileges.
    """

    title: str
    skill_type: str
    target_roles: list[str]
    problem_pattern: str
    resolution_pattern: str
    match_terms: list[str]
    success_signals: list[str]


@dataclass
class InterventionOption(FingerprintedModel):
    """One Steward-reviewed remediation option presented during human intervention.

    Each option keeps the resolution path explicit: which downstream role should act,
    what change request that role should receive, and which reusable skill pattern can
    be promoted if the human-approved option later succeeds.
    """

    option_id: str
    title: str
    summary: str
    route_target: str
    change_request: str
    rationale: str
    evidence_focus: list[str]
    skill_seed: SkillSeed | None


@dataclass
class InterventionBriefing(FingerprintedModel):
    """Human-facing remediation briefing generated after runtime or dependency failures.

    This artifact is the dead-letter companion for actionable next steps. It gives the
    operator a diagnosis summary plus a bounded list of Steward-authored solution
    options instead of exposing only raw stack traces.
    """

    run_id: str
    attempt_no: int
    source_phase: str
    issue_type: str
    failure_reason: str
    diagnosis_summary: str
    recommended_option_id: str
    options: list[InterventionOption]
    evidence_refs: list[str]
    generated_by: str
    generated_at: datetime
    failure_fingerprint: str | None = None
    failure_focus_path: str | None = None
    failure_focus_patch_index: int | None = None
    failure_focus_missing_fields: list[str] = field(default_factory=list)
    normalization_applied: bool | None = None
    approval_required: bool = True
    repair_stage: bool = True
    auto_scope_reduction_applied: bool = False
    consecutive_transport_failures: int = 0


@dataclass
class ResolutionDecision(FingerprintedModel):
    """Human-selected intervention option that resumes the pipeline through Steward.

    ResolutionDecision records which remediation path the human chose, which new
    attempt number Steward allocated, and whether the resulting solution should be
    promoted into the skill layer after a successful run.
    """

    run_id: str
    source_attempt_no: int
    next_attempt_no: int
    source_phase: str
    option_id: str
    route_target: str
    change_request: str
    selected_by: str
    review_notes: str
    carry_skill_forward: bool
    skill_seed: SkillSeed | None
    validator_feedback_ref: str | None
    selected_at: datetime


@dataclass
class FinalRecoveryReport(FingerprintedModel):
    """Terminal recovery report emitted after automation stops auto-rerouting."""

    run_id: str
    attempt_no: int
    source_phase: str
    failure_reason: str
    diagnosis_summary: str
    auto_recovery_summary: str
    stop_reason: str
    recommended_route_target: str
    recommended_change_request: str
    recommended_option_id: str | None
    evidence_refs: list[str]
    generated_by: str
    generated_at: datetime


@dataclass
class FinalRecoverySession(FingerprintedModel):
    """Persisted interactive session state for one final recovery report."""

    run_id: str
    attempt_no: int
    status: str
    report_ref: str
    command_history: list[str]
    question_answer_log: list[QuestionAnswer]
    supported_commands: list[str]
    last_agent_response_ref: str | None
    resolved_by: str | None
    created_at: datetime
    updated_at: datetime


@dataclass
class FinalRecoveryDecision(FingerprintedModel):
    """Terminal human decision recorded against one final recovery report."""

    run_id: str
    attempt_no: int
    decision: str
    route_target: str | None
    change_request: str
    review_notes: str
    reviewed_by: str
    decided_at: datetime


@dataclass
class SkillRecord(FingerprintedModel):
    """Persisted reusable skill promoted from a successful intervention resolution.

    SkillRecord belongs to the ability layer, not the control plane. Agents may
    consume it as contextual guidance, while Steward remains responsible for deciding
    when that guidance is injected or ignored.
    """

    skill_id: str
    title: str
    skill_type: str
    source_run_id: str
    source_attempt_no: int
    source_option_id: str
    target_roles: list[str]
    problem_pattern: str
    resolution_pattern: str
    match_terms: list[str]
    success_signals: list[str]
    status: str
    created_at: datetime


@dataclass
class SkillScorecard(FingerprintedModel):
    """Aggregated governance metrics for one promoted skill.

    Scorecards are the governance view of a skill, not the skill definition itself.
    They accumulate observed outcome data across runs so Steward can decide whether
    a skill stays active, should be deprioritized, or must be retired.
    """

    skill_id: str
    status: str
    total_uses: int
    success_count: int
    failure_count: int
    human_intervention_count: int
    total_input_tokens: int
    total_output_tokens: int
    total_retry_count: int
    total_gate_rejections: int
    average_selection_score: float
    effectiveness_score: float
    retirement_recommended: bool
    rationale: str
    updated_at: datetime


@dataclass
class MemoryRecord(FingerprintedModel):
    """Persisted long-term episodic memory distilled from run outcomes.

    MemoryRecord captures reusable operational context such as incidents, successful
    interventions, and recurring implementation patterns. It remains read-only for
    downstream agents; Steward decides when a memory becomes relevant.
    """

    memory_id: str
    memory_type: str
    source_run_id: str
    source_attempt_no: int
    source_phase: str
    target_roles: list[str]
    summary: str
    problem_pattern: str
    resolution_summary: str
    linked_skill_ids: list[str]
    keywords: list[str]
    evidence_refs: list[str]
    outcome: str
    created_at: datetime


@dataclass
class MemorySnippet(FingerprintedModel):
    """Budget-safe memory retrieval result injected into a role-specific ContextPack."""

    memory_id: str
    memory_type: str
    summary: str
    relevance_score: float
    source_phase: str
    linked_skill_ids: list[str]
    evidence_refs: list[str]


@dataclass
class SkillSelection(FingerprintedModel):
    """One skill chosen by Steward for a specific role attempt.

    SkillSelection records why a skill was chosen, its governance score at the time
    of selection, and the specific memory evidence that made it relevant.
    """

    skill_id: str
    title: str
    skill_type: str
    selection_score: float
    governance_score: float
    match_score: float
    selection_reason: str
    source_skill_ref: str
    supporting_memory_ids: list[str]


@dataclass
class SkillSelectionPlan(FingerprintedModel):
    """Steward-authored plan describing which skills and memories a role may use.

    This plan is the only sanctioned bridge from the governance layer into agent
    context. It keeps selection, combination, and retrieval decisions explicit and
    auditable per role and per attempt.
    """

    run_id: str
    attempt_no: int
    target_role: str
    source_phase: str
    selection_basis: str
    combination_strategy: str
    selected_skills: list[SkillSelection]
    retrieved_memories: list[MemorySnippet]
    generated_by: str
    generated_at: datetime


@dataclass
class SkillUsageRecord(FingerprintedModel):
    """Observed outcome for one skill use in one role attempt.

    Usage records are append-only governance evidence. They allow scorecards to be
    recomputed without mutating historical run artifacts and keep scoring logic
    separate from the skill definition itself.
    """

    usage_id: str
    skill_id: str
    run_id: str
    attempt_no: int
    target_role: str
    source_phase: str
    selection_score: float
    match_score: float
    governance_score: float
    supporting_memory_ids: list[str]
    status: str
    success: bool | None
    retry_count: int
    gate_rejections: int
    input_tokens: int
    output_tokens: int
    outcome_summary: str
    selected_at: datetime
    resolved_at: datetime | None


@dataclass
class ModuleBoundary(FingerprintedModel):
    """Architecture-snapshot view of one module and its responsibilities."""

    module_name: str
    responsibilities: list[str]
    dependencies: list[str]


@dataclass
class InterfaceDefinition(FingerprintedModel):
    """Architecture-snapshot view of an externally meaningful module interface."""

    interface_name: str
    methods: list[dict[str, Any]]
    contracts: list[str]


@dataclass
class CurrentArchitectureSnapshot(FingerprintedModel):
    """Promotion-produced snapshot of the canonical workspace architecture state."""

    snapshot_version: str
    generated_by: str
    module_boundaries: list[ModuleBoundary]
    interface_definitions: list[InterfaceDefinition]
    data_models: dict[str, Any]
    dependency_graph: dict[str, list[str]]
    directory_structure: dict[str, Any]
    external_interactions: list[ExternalInteraction]
    generated_at: datetime


@dataclass
class PreflightResult(FingerprintedModel):
    """Static validation result returned before expensive execution begins."""

    passed: bool
    failures: list[str]
    warnings: list[str]
    generated_at: datetime


@dataclass
class JudgeResult(FingerprintedModel):
    """Judge-chain result before the Validator converts it into routing decisions."""

    score: float
    machine_gate_pass: bool
    confidence: float
    abstain: bool
    consistency_check_status: str
    reasoning_summary: str
    checklist_results: list[ChecklistResult]
    blocker_failures: list[str]
    advisory_flags: list[str]
    failed_intent_items: list[str]
    evidence_refs: list[str]
    suggested_rework: str
    generated_at: datetime
