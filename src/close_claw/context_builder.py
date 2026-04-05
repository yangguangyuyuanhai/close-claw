"""ContextPack builder with role-specific budgets and compression rules.

This module exists to keep prompt-shaping concerns decoupled from agent logic:

- Upstream artifacts stay persisted in full within the workspace.
- Downstream agents only receive budgeted slices tailored to their role.
- Compression decisions live here so generation and validation layers remain simpler.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .models import (
    ContextPack,
    ContractPack,
    CurrentArchitectureSnapshot,
    ExcerptBlock,
    IntentVersion,
    SkillSelectionPlan,
    ResolutionDecision,
    SummaryBlock,
    utc_now,
)
from .serialization import from_dict
from .workspace import RunWorkspace


TOKEN_BUDGETS = {
    "architect": 8_192,
    "tester": 6_144,
    "executor": 10_240,
    "judge": 4_096,
}


@dataclass
class SectionCandidate:
    """Candidate artifact section considered during role-specific context assembly."""

    name: str
    payload: Any
    source_ref: str
    priority: int
    preferred_mode: str
    allow_omit: bool = True


class ContextPackBuilder:
    """Build role-specific ContextPacks from persisted artifacts.

    The builder owns token-budget policy only. It does not generate contracts, tests,
    implementations, or validator decisions.
    """

    def __init__(self, workspace: RunWorkspace, budgets: dict[str, int] | None = None) -> None:
        """Bind the builder to a workspace and merge any caller-supplied token budgets."""
        self.workspace = workspace
        self.budgets = {**TOKEN_BUDGETS, **(budgets or {})}

    def build_for_architect(self, run_id: str, attempt_no: int) -> ContextPack:
        """Assemble only the intent and architecture state the Architect should see."""
        intent = self.workspace.load_current_intent_version(run_id)
        snapshot = self.workspace.load_current_architecture_snapshot(run_id)
        sections = [
            SectionCandidate(
                name="intent_version",
                payload=intent.to_dict(),
                source_ref=self.workspace.current_intent_ref(run_id),
                priority=100,
                preferred_mode="full",
                allow_omit=False,
            )
        ]
        if snapshot is not None:
            sections.append(
                SectionCandidate(
                    name="current_architecture_snapshot",
                    payload=self._snapshot_summary(snapshot),
                    source_ref=self.workspace.current_architecture_snapshot_ref(run_id),
                    priority=60,
                    preferred_mode="full",
                )
            )
        self._append_rework_feedback_section(
            sections,
            run_id,
            attempt_no,
            target_role="architect",
        )
        self._append_selected_skills_section(
            sections,
            run_id,
            attempt_no,
            target_role="architect",
        )
        self._append_relevant_memories_section(
            sections,
            run_id,
            attempt_no,
            target_role="architect",
        )
        return self._build_context_pack("architect", run_id, attempt_no, sections)

    def build_for_tester(self, run_id: str, attempt_no: int) -> ContextPack:
        """Assemble the approved contract plus intent summary for the Tester role."""
        intent = self.workspace.load_current_intent_version(run_id)
        contract_ref = self._validated_frozen_attempt_artifact_ref(run_id, attempt_no, "contract_pack")
        contract = self.workspace.load_frozen_approved_artifact(run_id, "contract_pack")
        sections = [
            SectionCandidate(
                name="intent_version_summary",
                payload=self._intent_summary(intent),
                source_ref=self.workspace.current_intent_ref(run_id),
                priority=70,
                preferred_mode="summary",
                allow_omit=False,
            ),
            SectionCandidate(
                name="contract_pack",
                payload=contract.to_dict(),
                source_ref=contract_ref,
                priority=100,
                preferred_mode="full",
                allow_omit=False,
            ),
        ]
        self._append_rework_feedback_section(sections, run_id, attempt_no, target_role="tester")
        self._append_selected_skills_section(sections, run_id, attempt_no, target_role="tester")
        self._append_relevant_memories_section(sections, run_id, attempt_no, target_role="tester")
        return self._build_context_pack("tester", run_id, attempt_no, sections)

    def build_for_executor(self, run_id: str, attempt_no: int) -> ContextPack:
        """Assemble only the approved contract, tests, and current repair guidance for the Executor role."""
        intent = self.workspace.load_current_intent_version(run_id)
        contract_ref = self._validated_frozen_attempt_artifact_ref(run_id, attempt_no, "contract_pack")
        test_pack_ref = self._validated_frozen_attempt_artifact_ref(run_id, attempt_no, "test_pack")
        contract = self.workspace.load_frozen_approved_artifact(run_id, "contract_pack")
        test_pack = self.workspace.load_frozen_approved_artifact(run_id, "test_pack")
        sections = [
            SectionCandidate(
                name="intent_version_summary",
                payload=self._intent_summary(intent),
                source_ref=self.workspace.current_intent_ref(run_id),
                priority=70,
                preferred_mode="summary",
                allow_omit=False,
            ),
            SectionCandidate(
                name="contract_pack",
                payload=contract.to_dict(),
                source_ref=contract_ref,
                priority=100,
                preferred_mode="full",
                allow_omit=False,
            ),
            SectionCandidate(
                name="test_pack",
                payload=test_pack.to_dict(),
                source_ref=test_pack_ref,
                priority=95,
                preferred_mode="full",
                allow_omit=False,
            ),
        ]
        self._append_rework_feedback_section(sections, run_id, attempt_no, target_role="executor")
        self._append_selected_skills_section(sections, run_id, attempt_no, target_role="executor")
        return self._build_context_pack("executor", run_id, attempt_no, sections)

    def build_for_judge(self, run_id: str, attempt_no: int) -> ContextPack:
        """Assemble execution evidence and rubrics for the independent judge chain."""
        intent = self.workspace.load_current_intent_version(run_id)
        test_pack_ref = self._validated_frozen_attempt_artifact_ref(run_id, attempt_no, "test_pack")
        test_pack = self.workspace.load_frozen_approved_artifact(run_id, "test_pack")
        execution_report = self.workspace.load_attempt_artifact(run_id, attempt_no, "execution_report")
        sections = [
            SectionCandidate(
                name="intent_version_summary",
                payload=self._intent_summary(intent),
                source_ref=self.workspace.current_intent_ref(run_id),
                priority=70,
                preferred_mode="summary",
                allow_omit=False,
            ),
            SectionCandidate(
                name="judge_rubric_checklist",
                payload=[item.to_dict() for item in test_pack.intent_judge_pack.judge_rubric_checklist],
                source_ref=test_pack_ref,
                priority=100,
                preferred_mode="full",
                allow_omit=False,
            ),
            SectionCandidate(
                name="evidence_summary",
                payload=execution_report.evidence_summary.to_dict(),
                source_ref=self.workspace.execution_report_ref(run_id, attempt_no),
                priority=100,
                preferred_mode="full",
                allow_omit=False,
            ),
            SectionCandidate(
                name="contract_test_results_summary",
                payload=execution_report.basic_test_results,
                source_ref=self.workspace.execution_report_ref(run_id, attempt_no),
                priority=50,
                preferred_mode="summary",
            ),
            SectionCandidate(
                name="stdout_summary",
                payload=execution_report.stdout_summary,
                source_ref=self.workspace.execution_report_ref(run_id, attempt_no),
                priority=10,
                preferred_mode="summary",
            ),
            SectionCandidate(
                name="stderr_summary",
                payload=execution_report.stderr_summary,
                source_ref=self.workspace.execution_report_ref(run_id, attempt_no),
                priority=10,
                preferred_mode="summary",
            ),
        ]
        return self._build_context_pack("judge", run_id, attempt_no, sections)

    def _validated_frozen_attempt_artifact_ref(self, run_id: str, attempt_no: int, artifact_name: str) -> str:
        """Return the approved artifact ref only when the attempt binding matches the frozen run binding.

        This keeps downstream prompt assembly pinned to the run-level single source of truth instead
        of silently accepting an attempt-scoped drifted artifact.
        """
        if artifact_name == "contract_pack":
            attempt_ref = self.workspace.approved_contract_pack_ref(run_id, attempt_no)
        elif artifact_name == "test_pack":
            attempt_ref = self.workspace.approved_test_pack_ref(run_id, attempt_no)
        else:
            raise KeyError(f"unsupported frozen artifact name: {artifact_name}")
        frozen_ref = self.workspace.frozen_approved_artifact_ref(run_id, artifact_name)
        if attempt_ref != frozen_ref:
            raise ValueError(
                f"attempt {attempt_no} artifact `{artifact_name}` is not bound to the frozen run artifact: "
                f"{attempt_ref} != {frozen_ref}"
            )
        return frozen_ref

    def _build_context_pack(
        self,
        role: str,
        run_id: str,
        attempt_no: int,
        sections: list[SectionCandidate],
    ) -> ContextPack:
        """Shrink a set of candidate sections into a persisted ContextPack within budget."""
        token_budget = self.budgets[role]
        original_sections = {section.name: self._stringify_payload(section.payload) for section in sections}
        original_tokens = sum(self._estimate_tokens(text) for text in original_sections.values()) or 1

        selected_fields: dict[str, Any] = {}
        summary_blocks: list[SummaryBlock] = []
        excerpt_blocks: list[ExcerptBlock] = []
        omitted_sections: list[str] = []
        traceback_refs = {section.name: section.source_ref for section in sections}

        for section in sections:
            selected_fields[section.name] = section.payload

        while True:
            actual_tokens = self._pack_token_count(selected_fields, summary_blocks, excerpt_blocks)
            if actual_tokens <= token_budget:
                break

            if self._omit_low_value_section(sections, selected_fields, summary_blocks, omitted_sections):
                continue

            if self._summarize_full_section(selected_fields, summary_blocks, sections):
                continue

            if self._excerpt_largest_summary(summary_blocks, excerpt_blocks):
                continue

            self._clip_to_budget(summary_blocks, excerpt_blocks, token_budget, selected_fields)
            break

        actual_tokens = self._pack_token_count(selected_fields, summary_blocks, excerpt_blocks)
        context_pack = ContextPack(
            target_agent_role=role,
            token_budget=token_budget,
            actual_token_count=actual_tokens,
            compression_ratio=round(actual_tokens / original_tokens, 4),
            artifact_refs=sorted({section.source_ref for section in sections}),
            selected_fields=selected_fields,
            summary_blocks=summary_blocks,
            excerpt_blocks=excerpt_blocks,
            omitted_sections=omitted_sections,
            traceback_refs=traceback_refs,
            generated_at=utc_now(),
        )
        self.workspace.save_context_pack(run_id, attempt_no, context_pack)
        return context_pack

    def _omit_low_value_section(
        self,
        sections: list[SectionCandidate],
        selected_fields: dict[str, Any],
        summary_blocks: list[SummaryBlock],
        omitted_sections: list[str],
    ) -> bool:
        """Drop the lowest-priority optional section before using more destructive compression."""
        for section in sorted(sections, key=lambda item: item.priority):
            if not section.allow_omit:
                continue
            if section.name in selected_fields:
                selected_fields.pop(section.name, None)
                omitted_sections.append(section.name)
                return True
            for index, block in enumerate(summary_blocks):
                if block.section == section.name:
                    summary_blocks.pop(index)
                    omitted_sections.append(section.name)
                    return True
        return False

    def _summarize_full_section(
        self,
        selected_fields: dict[str, Any],
        summary_blocks: list[SummaryBlock],
        sections: list[SectionCandidate],
    ) -> bool:
        """Replace one large full section with a summary block to save prompt budget."""
        for section in sorted(sections, key=lambda item: item.priority):
            if section.name not in selected_fields:
                continue
            full_text = self._stringify_payload(selected_fields[section.name])
            if self._estimate_tokens(full_text) < 128:
                continue
            summary_text = self._summarize(selected_fields.pop(section.name))
            summary_blocks.append(
                SummaryBlock(
                    section=section.name,
                    summary=summary_text,
                    token_count=self._estimate_tokens(summary_text),
                )
            )
            return True
        return False

    def _excerpt_largest_summary(
        self,
        summary_blocks: list[SummaryBlock],
        excerpt_blocks: list[ExcerptBlock],
    ) -> bool:
        """Replace the largest summary with an excerpt when summaries still exceed budget."""
        if not summary_blocks:
            return False

        largest = max(summary_blocks, key=lambda block: block.token_count)
        if largest.token_count <= 64:
            return False

        excerpt = largest.summary[:512]
        excerpt_blocks.append(
            ExcerptBlock(
                section=largest.section,
                excerpt=excerpt,
                line_range=(1, min(12, excerpt.count("\n") + 1)),
                token_count=self._estimate_tokens(excerpt),
            )
        )
        summary_blocks.remove(largest)
        return True

    def _clip_to_budget(
        self,
        summary_blocks: list[SummaryBlock],
        excerpt_blocks: list[ExcerptBlock],
        token_budget: int,
        selected_fields: dict[str, Any],
    ) -> None:
        """Hard-trim summaries or excerpts until the final serialized payload fits the budget."""
        while self._pack_token_count(selected_fields, summary_blocks, excerpt_blocks) > token_budget:
            if excerpt_blocks:
                largest_excerpt = max(excerpt_blocks, key=lambda block: block.token_count)
                largest_excerpt.excerpt = largest_excerpt.excerpt[: max(128, len(largest_excerpt.excerpt) // 2)]
                largest_excerpt.token_count = self._estimate_tokens(largest_excerpt.excerpt)
                largest_excerpt.refresh_sha256()
                continue
            if summary_blocks:
                largest_summary = max(summary_blocks, key=lambda block: block.token_count)
                largest_summary.summary = largest_summary.summary[: max(128, len(largest_summary.summary) // 2)]
                largest_summary.token_count = self._estimate_tokens(largest_summary.summary)
                largest_summary.refresh_sha256()
                continue
            break

    def _pack_token_count(
        self,
        selected_fields: dict[str, Any],
        summary_blocks: list[SummaryBlock],
        excerpt_blocks: list[ExcerptBlock],
    ) -> int:
        """Estimate the total token load of the current ContextPack representation."""
        total = self._estimate_tokens(json.dumps(selected_fields, sort_keys=True, ensure_ascii=True))
        total += sum(block.token_count for block in summary_blocks)
        total += sum(block.token_count for block in excerpt_blocks)
        return total

    def _estimate_tokens(self, text: str) -> int:
        """Use a coarse character-based approximation to keep budgeting deterministic."""
        return max(1, (len(text) + 3) // 4)

    def _stringify_payload(self, payload: Any) -> str:
        """Render arbitrary payloads into a stable text form for budgeting and summaries."""
        if isinstance(payload, str):
            return payload
        return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True)

    def _summarize(self, payload: Any) -> str:
        """Produce a compact single-block summary from a larger payload."""
        text = self._stringify_payload(payload)
        compact = " ".join(text.split())
        return compact[:512]

    def _intent_summary(self, intent: IntentVersion) -> dict[str, Any]:
        """Project an IntentVersion down to the fields downstream roles actually need."""
        return {
            "intent_version_id": intent.intent_version_id,
            "task_goal": intent.task_goal,
            "success_criteria": intent.success_criteria,
            "key_constraints": intent.key_constraints,
            "explicit_non_goals": intent.explicit_non_goals,
        }

    def _contract_summary(self, contract: ContractPack) -> dict[str, Any]:
        """Project a ContractPack down to execution-relevant constraints and boundaries."""
        return {
            "intent_version_id": contract.intent_version_id,
            "interface_constraints": contract.interface_constraints,
            "module_boundaries": contract.module_boundaries,
            "dependency_requirements": contract.dependency_requirements,
            "testing_strategy": contract.testing_strategy.to_dict(),
            "declared_external_interactions": [
                interaction.to_dict() for interaction in contract.declared_external_interactions
            ],
        }

    def _snapshot_summary(self, snapshot: CurrentArchitectureSnapshot) -> dict[str, Any]:
        """Project the architecture snapshot into a lightweight architect-facing summary."""
        return {
            "snapshot_version": snapshot.snapshot_version,
            "module_boundaries": [boundary.module_name for boundary in snapshot.module_boundaries],
            "interfaces": [definition.interface_name for definition in snapshot.interface_definitions],
            "dependency_graph": snapshot.dependency_graph,
            "external_interactions": [
                interaction.target for interaction in snapshot.external_interactions
            ],
        }

    def _append_rework_feedback_section(
        self,
        sections: list[SectionCandidate],
        run_id: str,
        attempt_no: int,
        *,
        target_role: str,
    ) -> None:
        """Attach the latest Steward-authored rework feedback for one downstream role when present."""
        rework_feedback_path = self.workspace.latest_rework_feedback_path(
            run_id,
            target_role,
            before_attempt_no=max(0, attempt_no - 1),
        )
        if rework_feedback_path is None:
            return
        sections.append(
            SectionCandidate(
                name="steward_rework_feedback",
                payload=json.loads(rework_feedback_path.read_text(encoding="utf-8")),
                source_ref=str(rework_feedback_path),
                priority=95,
                preferred_mode="full",
                allow_omit=False,
            )
        )

    def _append_selected_skills_section(
        self,
        sections: list[SectionCandidate],
        run_id: str,
        attempt_no: int,
        *,
        target_role: str,
    ) -> None:
        """Attach the Steward-selected skill bundle for this role, with intervention fallback."""
        plan_path = self.workspace.latest_skill_selection_plan_path(
            run_id,
            target_role,
            before_attempt_no=attempt_no,
        )
        if plan_path is not None:
            plan = from_dict(SkillSelectionPlan, json.loads(plan_path.read_text(encoding="utf-8")))
            if plan.selected_skills:
                skill_records = []
                for selection in plan.selected_skills:
                    try:
                        skill_records.append(self.workspace.load_skill_record(selection.skill_id).to_dict())
                    except FileNotFoundError:
                        continue
                if skill_records:
                    sections.append(
                        SectionCandidate(
                            name="selected_skills",
                            payload=skill_records,
                            source_ref=str(plan_path),
                            priority=90,
                            preferred_mode="full",
                            allow_omit=False,
                        )
                    )
                    return
        resolution_path = self.workspace.latest_resolution_decision_path(
            run_id,
            before_attempt_no=max(0, attempt_no - 1),
        )
        if resolution_path is None:
            return
        resolution = from_dict(ResolutionDecision, json.loads(resolution_path.read_text(encoding="utf-8")))
        if resolution.skill_seed is None or target_role not in resolution.skill_seed.target_roles:
            return
        sections.append(
            SectionCandidate(
                name="selected_skills",
                payload=[resolution.skill_seed.to_dict()],
                source_ref=str(resolution_path),
                priority=90,
                preferred_mode="full",
                allow_omit=False,
            )
        )

    def _append_relevant_memories_section(
        self,
        sections: list[SectionCandidate],
        run_id: str,
        attempt_no: int,
        *,
        target_role: str,
    ) -> None:
        """Attach the memory snippets retrieved by Steward for this role attempt."""
        plan_path = self.workspace.latest_skill_selection_plan_path(
            run_id,
            target_role,
            before_attempt_no=attempt_no,
        )
        if plan_path is None:
            return
        plan = from_dict(SkillSelectionPlan, json.loads(plan_path.read_text(encoding="utf-8")))
        if not plan.retrieved_memories:
            return
        sections.append(
            SectionCandidate(
                name="relevant_memories",
                payload=[memory.to_dict() for memory in plan.retrieved_memories],
                source_ref=str(plan_path),
                priority=85,
                preferred_mode="summary",
                allow_omit=True,
            )
        )
