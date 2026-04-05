"""Skill governance and long-term memory tests."""

from __future__ import annotations

from close_claw.memory_layer import MemoryRetriever
from close_claw.models import MemoryRecord, SkillRecord, SkillUsageRecord, utc_now
from close_claw.skill_layer import SkillRetirementPolicy, SkillScorer, SkillSelector
from tests.factories import make_intent_version


def _skill(
    skill_id: str,
    *,
    title: str,
    skill_type: str,
    status: str = "active",
    target_roles: list[str] | None = None,
    match_terms: list[str] | None = None,
) -> SkillRecord:
    return SkillRecord(
        skill_id=skill_id,
        title=title,
        skill_type=skill_type,
        source_run_id="run-seed",
        source_attempt_no=1,
        source_option_id="option-seed",
        target_roles=target_roles or ["executor"],
        problem_pattern="generated code imported undeclared dependency",
        resolution_pattern="rewrite using stdlib only and avoid undeclared dependencies",
        match_terms=match_terms or ["pygame", "dependency", "runtime"],
        success_signals=["preflight passed"],
        status=status,
        created_at=utc_now(),
    )


def _usage(
    skill_id: str,
    *,
    success: bool | None,
    status: str,
    retry_count: int = 0,
    gate_rejections: int = 0,
    input_tokens: int = 100,
    output_tokens: int = 100,
) -> SkillUsageRecord:
    return SkillUsageRecord(
        usage_id=f"{skill_id}-{status}-{success}",
        skill_id=skill_id,
        run_id="run-seed",
        attempt_no=1,
        target_role="executor",
        source_phase="executor",
        selection_score=0.8,
        match_score=0.8,
        governance_score=0.7,
        supporting_memory_ids=[],
        status=status,
        success=success,
        retry_count=retry_count,
        gate_rejections=gate_rejections,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        outcome_summary="human_intervention_required" if success is False else "succeeded",
        selected_at=utc_now(),
        resolved_at=utc_now() if success is not None else None,
    )


def test_skill_selector_prefers_relevant_non_retired_diverse_skills_and_memories() -> None:
    selector = SkillSelector(MemoryRetriever(max_memories=3), max_skills=3)
    intent = make_intent_version("runtime-service")
    skills = [
        _skill(
            "runtime-dependency",
            title="Avoid undeclared dependencies",
            skill_type="runtime_dependency_avoidance",
            match_terms=["pygame", "dependency", "undeclared"],
        ),
        _skill(
            "json-shape-guard",
            title="Guard merge candidate JSON shape",
            skill_type="json_schema_guard",
            match_terms=["json", "mergecandidate", "truncated"],
        ),
        _skill(
            "runtime-dependency-retired",
            title="Old dependency workaround",
            skill_type="runtime_dependency_avoidance",
            status="retired",
            match_terms=["pygame", "dependency"],
        ),
    ]
    memories = [
        MemoryRecord(
            memory_id="incident-runtime-1",
            memory_type="incident",
            source_run_id="run-old",
            source_attempt_no=2,
            source_phase="implementation_preflight",
            target_roles=["executor"],
            summary="Undeclared pygame import blocked implementation preflight.",
            problem_pattern="pygame import undeclared dependency",
            resolution_summary="rewrite using stdlib only",
            linked_skill_ids=["runtime-dependency"],
            keywords=["pygame", "dependency", "preflight"],
            evidence_refs=["attempts/2/artifacts/implementation_preflight.json"],
            outcome="human_intervention_required",
            created_at=utc_now(),
        )
    ]
    plan = selector.select_plan(
        run_id="run-new",
        attempt_no=1,
        target_role="executor",
        source_phase="executor",
        intent_version=intent,
        skills=skills,
        scorecards={},
        memories=memories,
        query_fragments=["remove pygame dependency and keep runtime safe"],
    )

    assert plan.selected_skills
    assert plan.selected_skills[0].skill_id == "runtime-dependency"
    assert "incident-runtime-1" in plan.selected_skills[0].supporting_memory_ids
    assert all(selection.skill_id != "runtime-dependency-retired" for selection in plan.selected_skills)
    assert len({selection.skill_type for selection in plan.selected_skills}) == len(plan.selected_skills)
    assert plan.retrieved_memories[0].memory_id == "incident-runtime-1"


def test_skill_scorer_ignores_unresolved_usage_and_retirement_policy_retires_poor_skill() -> None:
    skill = _skill("runtime-dependency", title="Avoid undeclared dependencies", skill_type="runtime_dependency_avoidance")
    scorecard = SkillScorer().recompute_scorecard(
        skill,
        [
            _usage(skill.skill_id, success=None, status="selected"),
            _usage(skill.skill_id, success=False, status="failed", retry_count=2, gate_rejections=1, input_tokens=5000, output_tokens=4000),
            _usage(skill.skill_id, success=False, status="failed", retry_count=1, gate_rejections=1, input_tokens=4800, output_tokens=3900),
            _usage(skill.skill_id, success=False, status="failed", retry_count=2, gate_rejections=1, input_tokens=5200, output_tokens=4100),
            _usage(skill.skill_id, success=False, status="failed", retry_count=1, gate_rejections=1, input_tokens=5100, output_tokens=4050),
        ],
    )
    status, retirement_recommended, rationale = SkillRetirementPolicy().classify(scorecard)

    assert scorecard.total_uses == 4
    assert scorecard.failure_count == 4
    assert scorecard.effectiveness_score < 0.35
    assert status == "retired"
    assert retirement_recommended is True
    assert "retired" in rationale


def test_memory_retriever_returns_phase_and_keyword_relevant_snippets() -> None:
    retriever = MemoryRetriever(max_memories=2)
    intent = make_intent_version("runtime-memory")
    memories = [
        MemoryRecord(
            memory_id="incident-1",
            memory_type="incident",
            source_run_id="run-old",
            source_attempt_no=1,
            source_phase="executor",
            target_roles=["executor"],
            summary="Executor previously failed because pygame was undeclared.",
            problem_pattern="undeclared pygame import",
            resolution_summary="use stdlib only",
            linked_skill_ids=["runtime-dependency"],
            keywords=["pygame", "undeclared", "runtime"],
            evidence_refs=["evidence-1"],
            outcome="human_intervention_required",
            created_at=utc_now(),
        ),
        MemoryRecord(
            memory_id="resolution-1",
            memory_type="resolution_success",
            source_run_id="run-old",
            source_attempt_no=2,
            source_phase="executor",
            target_roles=["executor"],
            summary="Human-selected stdlib rewrite succeeded.",
            problem_pattern="remove pygame dependency",
            resolution_summary="stdlib rewrite",
            linked_skill_ids=["runtime-dependency"],
            keywords=["pygame", "stdlib", "success"],
            evidence_refs=["evidence-2"],
            outcome="succeeded",
            created_at=utc_now(),
        ),
    ]

    snippets = retriever.retrieve(
        target_role="executor",
        source_phase="executor",
        intent_version=intent,
        memories=memories,
        query_fragments=["rewrite runtime implementation without pygame"],
        linked_skill_ids=["runtime-dependency"],
    )

    assert len(snippets) == 2
    assert snippets[0].memory_id in {"incident-1", "resolution-1"}
    assert all(snippet.source_phase == "executor" for snippet in snippets)
    assert any("runtime-dependency" in snippet.linked_skill_ids for snippet in snippets)
