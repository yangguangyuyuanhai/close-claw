"""Skill governance services.

This module keeps reusable ability governance separate from control-plane routing:

- `SkillPromoter` turns one successful human-selected resolution into a reusable skill.
- `SkillSelector` chooses bounded skill combinations for a specific role attempt.
- `SkillScorer` recomputes governance scorecards from observed usage records.
- `SkillRetirementPolicy` translates scorecards into lifecycle status updates.

Steward remains the only class allowed to decide when these services are used.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from .memory_layer import MemoryRetriever
from .models import (
    IntentVersion,
    MemoryRecord,
    ResolutionDecision,
    SkillRecord,
    SkillScorecard,
    SkillSelection,
    SkillSelectionPlan,
    SkillUsageRecord,
    utc_now,
)


def _slugify(value: str) -> str:
    """Return a filesystem-safe slug used in generated identifiers."""
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "generated-skill"


def _tokenize(text: str) -> set[str]:
    """Tokenize free-form text into lowercase alphanumeric keywords."""
    return {
        token
        for token in re.findall(r"[a-z0-9_]{2,}", text.lower())
        if token not in {"with", "from", "that", "this", "into", "only", "must", "should"}
    }


class SkillPromoter:
    """Promote successful intervention decisions into reusable skill artifacts."""

    def materialize_skill(
        self,
        *,
        resolution: ResolutionDecision,
        final_attempt_no: int,
    ) -> SkillRecord | None:
        """Build a SkillRecord when the chosen resolution carried a reusable skill seed."""
        if not resolution.carry_skill_forward or resolution.skill_seed is None:
            return None
        skill_seed = resolution.skill_seed
        skill_id = f"{_slugify(skill_seed.skill_type)}-{_slugify(skill_seed.title)}"
        return SkillRecord(
            skill_id=skill_id,
            title=skill_seed.title,
            skill_type=skill_seed.skill_type,
            source_run_id=resolution.run_id,
            source_attempt_no=final_attempt_no,
            source_option_id=resolution.option_id,
            target_roles=list(skill_seed.target_roles),
            problem_pattern=skill_seed.problem_pattern,
            resolution_pattern=skill_seed.resolution_pattern,
            match_terms=list(skill_seed.match_terms),
            success_signals=list(skill_seed.success_signals),
            status="active",
            created_at=utc_now(),
        )

    def resolution_to_context_skill(self, resolution: ResolutionDecision, *, target_role: str) -> list[dict[str, object]]:
        """Return the selected skill payload when it applies to the requested downstream role."""
        skill_seed = resolution.skill_seed
        if skill_seed is None:
            return []
        if target_role not in skill_seed.target_roles:
            return []
        return [skill_seed.to_dict()]


class SkillSelector:
    """Choose bounded, auditable skill combinations for one role attempt."""

    def __init__(self, memory_retriever: MemoryRetriever | None = None, *, max_skills: int = 3) -> None:
        """Bind the selector to a memory retriever and a hard cap on selected skills."""
        self.memory_retriever = memory_retriever or MemoryRetriever()
        self.max_skills = max_skills

    def select_plan(
        self,
        *,
        run_id: str,
        attempt_no: int,
        target_role: str,
        source_phase: str,
        intent_version: IntentVersion,
        skills: Iterable[SkillRecord],
        scorecards: dict[str, SkillScorecard],
        memories: Iterable[MemoryRecord],
        query_fragments: Iterable[str] = (),
    ) -> SkillSelectionPlan:
        """Build one role-specific selection plan from active skills and relevant memories."""
        query_text = " ".join(
            [
                intent_version.task_goal,
                " ".join(intent_version.success_criteria),
                " ".join(intent_version.key_constraints),
                " ".join(intent_version.explicit_non_goals),
                source_phase,
                target_role,
                *query_fragments,
            ]
        )
        query_terms = _tokenize(query_text)
        candidate_skills = [
            skill
            for skill in skills
            if target_role in skill.target_roles and skill.status != "retired"
        ]
        retrieved_memories = self.memory_retriever.retrieve(
            target_role=target_role,
            source_phase=source_phase,
            intent_version=intent_version,
            memories=memories,
            query_fragments=query_fragments,
        )
        ranked = [
            self._rank_skill(
                skill,
                scorecards.get(skill.skill_id),
                query_terms=query_terms,
                retrieved_memories=retrieved_memories,
            )
            for skill in candidate_skills
        ]
        ranked = [item for item in ranked if item is not None]
        ranked.sort(key=lambda item: item.selection_score, reverse=True)
        selected_skills = self._compose_skill_combination(ranked)
        selection_basis = (
            "Steward selected skills using current intent, role-specific relevance, governance scorecards, "
            "and long-term memory retrieval."
        )
        combination_strategy = (
            "Prefer top scored skills, diversify by skill_type, exclude retired skills, and cap the bundle at "
            f"{self.max_skills} items."
        )
        return SkillSelectionPlan(
            run_id=run_id,
            attempt_no=attempt_no,
            target_role=target_role,
            source_phase=source_phase,
            selection_basis=selection_basis,
            combination_strategy=combination_strategy,
            selected_skills=selected_skills,
            retrieved_memories=retrieved_memories,
            generated_by="steward",
            generated_at=utc_now(),
        )

    def initialize_usage_records(self, plan: SkillSelectionPlan) -> list[SkillUsageRecord]:
        """Create append-only usage records for every selected skill in one plan."""
        usage_records: list[SkillUsageRecord] = []
        for selection in plan.selected_skills:
            usage_records.append(
                SkillUsageRecord(
                    usage_id=self._usage_id(
                        run_id=plan.run_id,
                        attempt_no=plan.attempt_no,
                        target_role=plan.target_role,
                        skill_id=selection.skill_id,
                    ),
                    skill_id=selection.skill_id,
                    run_id=plan.run_id,
                    attempt_no=plan.attempt_no,
                    target_role=plan.target_role,
                    source_phase=plan.source_phase,
                    selection_score=selection.selection_score,
                    match_score=selection.match_score,
                    governance_score=selection.governance_score,
                    supporting_memory_ids=list(selection.supporting_memory_ids),
                    status="selected",
                    success=None,
                    retry_count=0,
                    gate_rejections=0,
                    input_tokens=0,
                    output_tokens=0,
                    outcome_summary="selected by steward",
                    selected_at=utc_now(),
                    resolved_at=None,
                )
            )
        return usage_records

    def finalize_usage_records(
        self,
        usage_records: Iterable[SkillUsageRecord],
        *,
        success: bool,
        outcome_summary: str,
        retry_count: int,
        gate_rejections: int,
        input_tokens: int,
        output_tokens: int,
    ) -> list[SkillUsageRecord]:
        """Close selected usage records with observed outcome data for scoring."""
        finalized: list[SkillUsageRecord] = []
        for usage in usage_records:
            usage.status = "succeeded" if success else "failed"
            usage.success = success
            usage.retry_count = retry_count
            usage.gate_rejections = gate_rejections
            usage.input_tokens = input_tokens
            usage.output_tokens = output_tokens
            usage.outcome_summary = outcome_summary
            usage.resolved_at = utc_now()
            usage.refresh_sha256()
            finalized.append(usage)
        return finalized

    def _rank_skill(
        self,
        skill: SkillRecord,
        scorecard: SkillScorecard | None,
        *,
        query_terms: set[str],
        retrieved_memories: list,
    ) -> SkillSelection | None:
        """Compute one bounded skill ranking entry for a role attempt."""
        skill_terms = (
            _tokenize(skill.title)
            | _tokenize(skill.problem_pattern)
            | _tokenize(skill.resolution_pattern)
            | {_slugify(term).replace("-", "_") for term in skill.match_terms}
        )
        overlap_terms = sorted(query_terms & skill_terms)
        linked_memory_ids = [
            memory.memory_id
            for memory in retrieved_memories
            if skill.skill_id in memory.linked_skill_ids or query_terms.intersection(_tokenize(memory.summary))
        ]
        match_score = min(1.0, len(overlap_terms) / max(1, min(len(query_terms), 6)))
        governance_score = scorecard.effectiveness_score if scorecard is not None else 0.55
        if scorecard is not None and scorecard.status == "probation":
            governance_score *= 0.85
        memory_boost = min(0.2, 0.05 * len(linked_memory_ids))
        selection_score = round(min(1.0, 0.6 * governance_score + 0.3 * match_score + memory_boost), 4)
        if selection_score < 0.28 and not linked_memory_ids:
            return None
        reason_parts = []
        if overlap_terms:
            reason_parts.append(f"matched terms: {', '.join(overlap_terms[:5])}")
        if scorecard is not None:
            reason_parts.append(f"governance score: {scorecard.effectiveness_score}")
        if linked_memory_ids:
            reason_parts.append(f"memory support: {', '.join(linked_memory_ids)}")
        return SkillSelection(
            skill_id=skill.skill_id,
            title=skill.title,
            skill_type=skill.skill_type,
            selection_score=selection_score,
            governance_score=round(governance_score, 4),
            match_score=round(match_score, 4),
            selection_reason="; ".join(reason_parts) or "selected by steward governance",
            source_skill_ref=skill.skill_id,
            supporting_memory_ids=linked_memory_ids,
        )

    def _compose_skill_combination(self, ranked: list[SkillSelection]) -> list[SkillSelection]:
        """Choose a bounded, type-diverse skill bundle from ranked candidates."""
        selected: list[SkillSelection] = []
        seen_types: set[str] = set()
        for selection in ranked:
            if selection.skill_type in seen_types:
                continue
            selected.append(selection)
            seen_types.add(selection.skill_type)
            if len(selected) >= self.max_skills:
                return selected
        for selection in ranked:
            if selection in selected:
                continue
            selected.append(selection)
            if len(selected) >= self.max_skills:
                break
        return selected

    def _usage_id(self, *, run_id: str, attempt_no: int, target_role: str, skill_id: str) -> str:
        """Return a deterministic filesystem-safe usage identifier."""
        return _slugify(f"{run_id}-{attempt_no}-{target_role}-{skill_id}")


class SkillScorer:
    """Recompute governance scorecards from observed skill-usage history."""

    def recompute_scorecard(self, skill: SkillRecord, usage_records: Iterable[SkillUsageRecord]) -> SkillScorecard:
        """Aggregate usage outcomes into one governance scorecard."""
        records = [
            record
            for record in usage_records
            if record.success is not None or record.status in {"succeeded", "failed"}
        ]
        total_uses = len(records)
        success_count = sum(1 for record in records if record.success is True)
        failure_count = sum(1 for record in records if record.success is False)
        human_intervention_count = sum(
            1
            for record in records
            if "human_intervention" in record.outcome_summary.lower()
        )
        total_input_tokens = sum(record.input_tokens for record in records)
        total_output_tokens = sum(record.output_tokens for record in records)
        total_retry_count = sum(record.retry_count for record in records)
        total_gate_rejections = sum(record.gate_rejections for record in records)
        average_selection_score = (
            round(sum(record.selection_score for record in records) / total_uses, 4)
            if total_uses
            else 0.0
        )
        success_rate = success_count / max(1, total_uses)
        retry_rate = total_retry_count / max(1, total_uses)
        gate_rejection_rate = total_gate_rejections / max(1, total_uses)
        average_token_cost = (total_input_tokens + total_output_tokens) / max(1, total_uses)
        token_efficiency = max(0.0, 1.0 - min(1.0, average_token_cost / 6000))
        effectiveness_score = round(
            0.55 * success_rate
            + 0.15 * (1.0 - min(1.0, retry_rate))
            + 0.15 * (1.0 - min(1.0, gate_rejection_rate))
            + 0.15 * token_efficiency,
            4,
        )
        rationale = (
            f"success_rate={round(success_rate, 4)}, retry_rate={round(retry_rate, 4)}, "
            f"gate_rejection_rate={round(gate_rejection_rate, 4)}, average_token_cost={round(average_token_cost, 2)}"
        )
        return SkillScorecard(
            skill_id=skill.skill_id,
            status=skill.status,
            total_uses=total_uses,
            success_count=success_count,
            failure_count=failure_count,
            human_intervention_count=human_intervention_count,
            total_input_tokens=total_input_tokens,
            total_output_tokens=total_output_tokens,
            total_retry_count=total_retry_count,
            total_gate_rejections=total_gate_rejections,
            average_selection_score=average_selection_score,
            effectiveness_score=effectiveness_score,
            retirement_recommended=False,
            rationale=rationale,
            updated_at=utc_now(),
        )


class SkillRetirementPolicy:
    """Translate governance scorecards into explicit lifecycle status decisions."""

    def classify(self, scorecard: SkillScorecard) -> tuple[str, bool, str]:
        """Return the next skill status plus whether retirement should be recommended."""
        if scorecard.total_uses >= 4 and (
            scorecard.effectiveness_score < 0.35
            or (scorecard.success_count / max(1, scorecard.total_uses)) <= 0.25
        ):
            return "retired", True, "retired because repeated usage produced low effectiveness"
        if scorecard.total_uses >= 2 and scorecard.effectiveness_score < 0.5:
            return "probation", False, "probation because effectiveness is below the active threshold"
        return "active", False, "active because observed effectiveness is acceptable"
