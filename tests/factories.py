"""Shared test factories."""

from __future__ import annotations

from close_claw.models import (
    ChecklistResult,
    ContractPack,
    ContractTestPack,
    CurrentArchitectureSnapshot,
    EvidenceSummary,
    ExecutionReport,
    ExternalInteraction,
    HealthCheckRule,
    IntentJudgePack,
    IntentVersion,
    InterfaceDefinition,
    MergeCandidate,
    ModuleBoundary,
    ReviewMetadata,
    RubricItem,
    SideEffectMarker,
    TestPack,
    TestingStrategy,
    ChangedFile,
    ValidatorReport,
    PromotionReport,
    GatekeeperBriefing,
    GateSession,
    GateDecision,
    QuestionAnswer,
    ContextPack,
    SummaryBlock,
    ExcerptBlock,
    RunManifest,
    PhaseJournalEntry,
    DeadLetterSnapshot,
    LoopTrace,
    utc_now,
)


def make_intent_version(seed: str = "seed") -> IntentVersion:
    return IntentVersion(
        intent_version_id=f"v-20260314-{seed[:8]}",
        task_goal=f"Build {seed}",
        success_criteria=[f"ship {seed}", "tests pass"],
        key_constraints=["python only", "filesystem bus"],
        explicit_non_goals=["distributed scheduling"],
        version_source="initial",
        generated_at=utc_now(),
    )


def make_review_metadata(seed: str = "seed") -> ReviewMetadata:
    return ReviewMetadata(
        key_design_decisions=[f"decision {seed}"],
        main_tradeoffs=[f"tradeoff {seed}"],
        recommended_review_focus=[f"focus {seed}"],
        conflict_with_existing_arch=None,
        change_necessity_explanation="needed for mvp",
        new_modified_unchanged_markers={"core": "new"},
    )


def make_testing_strategy(seed: str = "seed") -> TestingStrategy:
    return TestingStrategy(
        test_framework="pytest",
        test_command="pytest tests/",
        test_dependencies=[f"dep-{seed}"],
        mock_strategy="stub",
        mock_config={"port": 8080},
    )


def make_external_interaction(seed: str = "seed") -> ExternalInteraction:
    return ExternalInteraction(
        interaction_type="api_call",
        target=f"https://service-{seed}.example",
        purpose="fetch config",
        mock_available=True,
    )


def make_contract_pack(seed: str = "seed") -> ContractPack:
    intent = make_intent_version(seed)
    return ContractPack(
        intent_version_id=intent.intent_version_id,
        interface_constraints={"api": {"path": f"/{seed}", "method": "GET"}},
        data_constraints={"entity": {"required": ["id"]}},
        module_boundaries={"core": {"owns": ["context"]}},
        dependency_requirements=[f"package-{seed}"],
        testing_strategy=make_testing_strategy(seed),
        declared_external_interactions=[make_external_interaction(seed)],
        startup_instructions=f"run {seed}",
        review_metadata=make_review_metadata(seed),
        generated_at=utc_now(),
    )


def make_test_pack(seed: str = "seed") -> TestPack:
    contract = make_contract_pack(seed)
    return TestPack(
        intent_version_id=contract.intent_version_id,
        contract_test_pack=ContractTestPack(
            test_files=[f"tests/test_{seed}.py"],
            test_commands=["pytest tests/"],
            health_check_rules=[
                HealthCheckRule(
                    name="health",
                    check_type="http",
                    target="/health",
                    expectation="200",
                )
            ],
            expected_coverage=0.85,
        ),
        intent_judge_pack=IntentJudgePack(
            judge_rubric_checklist=[
                RubricItem(
                    item_id=f"rubric-{seed}",
                    description=f"verify {seed}",
                    severity="BLOCKER",
                    validation_method="evidence",
                )
            ],
            evidence_collection_requirements=["stdout", "stderr", "tests"],
        ),
        review_metadata=make_review_metadata(seed),
        generated_at=utc_now(),
    )


def make_execution_report(seed: str = "seed", *, log_blob: str | None = None) -> ExecutionReport:
    blob = log_blob or (f"log-{seed} " * 20)
    return ExecutionReport(
        attempt_no=1,
        startup_success=True,
        health_check_pass=True,
        stdout_summary=blob,
        stderr_summary=blob,
        api_probe_samples=[{"path": "/health", "status": 200}],
        syntax_check_results={"passed": True},
        basic_test_results={"passed": True, "cases": [seed]},
        evidence_summary=EvidenceSummary(
            exception_types=["none"],
            stack_traces=[],
            exit_codes=[0],
            probe_failures=[],
            startup_failures=[],
            error_fingerprints={},
            key_error_contexts=[f"context {seed}"],
        ),
        artifact_index={"stdout": "artifacts/stdout.log"},
        cold_start_ms=1200,
        cache_hit=False,
        generated_at=utc_now(),
    )


def make_merge_candidate(seed: str = "seed") -> MergeCandidate:
    intent = make_intent_version(seed)
    return MergeCandidate(
        intent_version_id=intent.intent_version_id,
        base_revision="abc123",
        base_tree_fingerprint="tree-123",
        changed_files=[
            ChangedFile(
                path=f"src/{seed}.py",
                operation="add",
                content="print('ok')\n",
                diff=None,
            )
        ],
        change_summary=f"change {seed}",
        entry_point=f"src/{seed}.py",
        run_command="python -m module",
        contract_version_ref="contract_pack.json",
        generated_at=utc_now(),
    )


def make_validator_report(seed: str = "seed") -> ValidatorReport:
    intent = make_intent_version(seed)
    return ValidatorReport(
        attempt_no=1,
        machine_gate_pass=True,
        failure_attribution=None,
        route_target=None,
        judge_confidence=0.9,
        judge_abstained=False,
        consistency_check_status="consistent",
        checklist_results=[
            ChecklistResult(
                item_id=f"rubric-{seed}",
                passed=True,
                severity="BLOCKER",
                evidence_refs=["execution_report.json"],
                reasoning="ok",
            )
        ],
        blocker_failures=[],
        advisory_flags=[],
        evidence_refs=["execution_report.json"],
        suggested_rework="none",
        conflict_detected=False,
        intent_version_id=intent.intent_version_id,
        generated_at=utc_now(),
    )


def make_promotion_report(seed: str = "seed") -> PromotionReport:
    return PromotionReport(
        attempt_no=1,
        apply_success=True,
        baseline_check_pass=True,
        conflict_detected=False,
        dry_run_result={"ok": True},
        post_apply_validation={"ok": True},
        rollback_triggered=False,
        rollback_success=None,
        next_state="completed",
        conflict_summary=None,
        side_effect_markers_ref="side_effect_markers.json",
        generated_at=utc_now(),
    )


def make_snapshot(seed: str = "seed") -> CurrentArchitectureSnapshot:
    return CurrentArchitectureSnapshot(
        snapshot_version="v-1",
        generated_by="promotion_success",
        module_boundaries=[
            ModuleBoundary(
                module_name=f"module-{seed}",
                responsibilities=["context"],
                dependencies=["shared"],
            )
        ],
        interface_definitions=[
            InterfaceDefinition(
                interface_name=f"iface-{seed}",
                methods=[{"name": "run"}],
                contracts=["must return report"],
            )
        ],
        data_models={"IntentVersion": ["task_goal"]},
        dependency_graph={"module": ["shared"]},
        directory_structure={"src": ["close_claw"]},
        external_interactions=[make_external_interaction(seed)],
        generated_at=utc_now(),
    )


def make_gatekeeper_briefing(seed: str = "seed") -> GatekeeperBriefing:
    return GatekeeperBriefing(
        gate_name="architect_gate",
        attempt_no=1,
        artifact_ref="contract_pack.generated.json",
        where_are_we="architect gate",
        what_is_this=f"briefing {seed}",
        proposal_summary=f"proposal summary {seed}",
        proposal_highlights=["highlight-a", "highlight-b"],
        next_action_summary="tester will derive executable checks",
        what_to_check=["scope", "risk"],
        what_happens_next="tester",
        recommended_inquiries=["why this tradeoff"],
        tradeoff_notes=["simple over clever"],
        risk_flags=["schema drift"],
        evidence_refs=["contract_pack.generated.json"],
        generated_by="architect",
        generated_at=utc_now(),
    )


def make_gate_session(seed: str = "seed") -> GateSession:
    return GateSession(
        gate_name="architect_gate",
        attempt_no=1,
        status="open",
        briefing_ref="gatekeeper_briefings/architect_gate.md",
        command_history=["/diff"],
        question_answer_log=[
            QuestionAnswer(
                question=f"question {seed}",
                answer="answer",
                timestamp=utc_now(),
            )
        ],
        pending_diff_ref=None,
        supported_commands=["/approve", "/reject", "/edit", "/diff"],
        last_agent_response_ref=None,
        resolved_by=None,
        created_at=utc_now(),
        updated_at=utc_now(),
    )


def make_gate_decision(seed: str = "seed") -> GateDecision:
    return GateDecision(
        gate_name="architect_gate",
        attempt_no=1,
        decision="approve_as_is",
        route_target="tester",
        input_artifact_ref="contract_pack.generated.json",
        approved_artifact_ref="contract_pack.json",
        review_notes=f"looks good {seed}",
        reviewed_by="human",
        decided_at=utc_now(),
    )


def make_context_pack(seed: str = "seed") -> ContextPack:
    return ContextPack(
        target_agent_role="architect",
        token_budget=1000,
        actual_token_count=200,
        compression_ratio=0.2,
        artifact_refs=["intent.md"],
        selected_fields={"seed": seed},
        summary_blocks=[SummaryBlock(section="seed", summary=seed, token_count=1)],
        excerpt_blocks=[ExcerptBlock(section="seed", excerpt=seed, line_range=(1, 1), token_count=1)],
        omitted_sections=[],
        traceback_refs={"seed": "intent.md"},
        generated_at=utc_now(),
    )


def make_run_manifest(seed: str = "seed") -> RunManifest:
    intent = make_intent_version(seed)
    return RunManifest(
        run_id=f"run-{seed}",
        current_attempt_no=1,
        current_task_status="queued",
        current_intent_version_id=intent.intent_version_id,
        canonical_workspace_id="canonical",
        latest_successful_phase=None,
        last_dead_letter_summary=None,
        retry_budgets={"architect": 3},
        total_token_consumption={"architect": 100},
        created_at=utc_now(),
        updated_at=utc_now(),
    )


def make_phase_journal_entry(seed: str = "seed") -> PhaseJournalEntry:
    intent = make_intent_version(seed)
    return PhaseJournalEntry(
        phase_name="architect",
        attempt_no=1,
        status="queued",
        input_artifact_refs=["intent.md"],
        output_artifact_refs=["contract_pack.generated.json"],
        intent_version_id=intent.intent_version_id,
        idempotency_key=f"idem-{seed}",
        failure_attribution=None,
        timestamp=utc_now(),
    )


def make_side_effect_marker(seed: str = "seed") -> SideEffectMarker:
    return SideEffectMarker(
        side_effect_id=f"side-{seed}",
        side_effect_type="api_call",
        target_object="service",
        side_effect_class="reversible",
        idempotency_key=f"idem-{seed}",
        committed=False,
        commit_timestamp=None,
        compensation_plan_ref=None,
        rollback_status="not_attempted",
        manual_intervention_required=False,
        attempt_no=1,
        created_at=utc_now(),
    )


def make_dead_letter_snapshot(seed: str = "seed") -> DeadLetterSnapshot:
    intent = make_intent_version(seed)
    return DeadLetterSnapshot(
        run_id=f"run-{seed}",
        attempt_no=1,
        current_phase="architect",
        retry_count=3,
        loop_trace=[
            LoopTrace(
                phase="architect",
                attempt_no=1,
                failure_reason="preflight failed",
                timestamp=utc_now(),
            )
        ],
        last_failure_reason="preflight failed",
        key_log_summary="summary",
        recommended_intervention_point="architect",
        intent_version_id=intent.intent_version_id,
        created_at=utc_now(),
    )
