"""Long-term memory indexing and retrieval services.

This module keeps episodic memory behavior separate from the control plane:

- `MemoryIndexer` turns failed runs and successful interventions into durable memories.
- `MemoryRetriever` finds the most relevant memories for a downstream role.
- Steward decides when memories are indexed and when retrieval results are injected.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from .models import (
    InterventionBriefing,
    IntentVersion,
    MemoryRecord,
    MemorySnippet,
    ResolutionDecision,
    SkillRecord,
    utc_now,
)


def _slugify(value: str) -> str:
    """Return a filesystem-safe slug used in generated memory identifiers."""
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "memory"


def _tokenize(text: str) -> set[str]:
    """Tokenize free-form text into lowercase alphanumeric keywords."""
    return {
        token
        for token in re.findall(r"[a-z0-9_]{2,}", text.lower())
        if token not in {"with", "from", "that", "this", "into", "only", "must", "should"}
    }


class MemoryIndexer:
    """Materialize durable episodic memories from intervention and recovery outcomes."""

    def incident_from_briefing(self, briefing: InterventionBriefing) -> MemoryRecord:
        """Create an incident memory from a human-intervention briefing."""
        option_roles = {
            option.route_target
            for option in briefing.options
        }
        keywords = sorted(
            _tokenize(briefing.failure_reason)
            | _tokenize(briefing.diagnosis_summary)
            | _tokenize(" ".join(option.title for option in briefing.options))
        )
        return MemoryRecord(
            memory_id=f"incident-{briefing.run_id}-{briefing.attempt_no}-{_slugify(briefing.source_phase)}",
            memory_type="incident",
            source_run_id=briefing.run_id,
            source_attempt_no=briefing.attempt_no,
            source_phase=briefing.source_phase,
            target_roles=sorted(option_roles) or ["architect", "tester", "executor"],
            summary=briefing.diagnosis_summary,
            problem_pattern=briefing.failure_reason,
            resolution_summary="Human review required. See intervention options for bounded remediation paths.",
            linked_skill_ids=[],
            keywords=keywords,
            evidence_refs=list(briefing.evidence_refs),
            outcome="human_intervention_required",
            created_at=utc_now(),
        )

    def success_from_resolution(
        self,
        resolution: ResolutionDecision,
        *,
        skill: SkillRecord | None,
    ) -> MemoryRecord:
        """Create a success memory after a human-selected resolution path completes."""
        linked_skill_ids = [skill.skill_id] if skill is not None else []
        keywords = sorted(
            _tokenize(resolution.change_request)
            | _tokenize(resolution.review_notes)
            | _tokenize(resolution.option_id)
        )
        return MemoryRecord(
            memory_id=f"resolution-{resolution.run_id}-{resolution.next_attempt_no}-{_slugify(resolution.option_id)}",
            memory_type="resolution_success",
            source_run_id=resolution.run_id,
            source_attempt_no=resolution.next_attempt_no,
            source_phase=resolution.route_target,
            target_roles=list(resolution.skill_seed.target_roles) if resolution.skill_seed is not None else [resolution.route_target],
            summary=f"Human-selected option `{resolution.option_id}` succeeded via `{resolution.route_target}`.",
            problem_pattern=resolution.change_request,
            resolution_summary=resolution.review_notes or resolution.change_request,
            linked_skill_ids=linked_skill_ids,
            keywords=keywords,
            evidence_refs=[resolution.validator_feedback_ref] if resolution.validator_feedback_ref else [],
            outcome="succeeded",
            created_at=utc_now(),
        )


class MemoryRetriever:
    """Retrieve the most relevant long-term memories for one downstream role and task."""

    def __init__(self, *, max_memories: int = 4) -> None:
        """Store the retrieval cap used to keep role context within budget."""
        self.max_memories = max_memories

    def retrieve(
        self,
        *,
        target_role: str,
        source_phase: str,
        intent_version: IntentVersion,
        memories: Iterable[MemoryRecord],
        query_fragments: Iterable[str] = (),
        linked_skill_ids: Iterable[str] = (),
    ) -> list[MemorySnippet]:
        """Return the most relevant memories for one role and the current intent."""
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
        linked_ids = set(linked_skill_ids)
        ranked: list[tuple[float, MemoryRecord]] = []
        for memory in memories:
            if target_role not in memory.target_roles and "all" not in memory.target_roles:
                continue
            memory_terms = set(memory.keywords) | _tokenize(memory.problem_pattern) | _tokenize(memory.summary)
            overlap = len(query_terms & memory_terms)
            if overlap == 0 and not linked_ids.intersection(memory.linked_skill_ids):
                continue
            relevance = overlap / max(1, len(query_terms))
            if source_phase == memory.source_phase:
                relevance += 0.15
            if linked_ids.intersection(memory.linked_skill_ids):
                relevance += 0.2
            ranked.append((min(relevance, 1.0), memory))

        ranked.sort(key=lambda item: item[0], reverse=True)
        return [
            MemorySnippet(
                memory_id=memory.memory_id,
                memory_type=memory.memory_type,
                summary=memory.summary,
                relevance_score=round(score, 4),
                source_phase=memory.source_phase,
                linked_skill_ids=list(memory.linked_skill_ids),
                evidence_refs=list(memory.evidence_refs),
            )
            for score, memory in ranked[: self.max_memories]
        ]
