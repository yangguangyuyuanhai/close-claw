"""Validation-layer components for stage 6.

The validation layer stays separate from execution and promotion so it can act as an
independent routing authority:

- Judge focuses on intent-level rubric evaluation.
- Validator combines contract truth and judge truth into one route decision.
- Neither class mutates the canonical workspace.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .llm_backend import ChatCompletionBackend, LLMTracingMixin, merge_json_payload
from .models import ChecklistResult, ContextPack, ExecutionReport, JudgeResult, TestPack, ValidatorReport, utc_now
from .serialization import from_dict


_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "that",
    "this",
    "into",
    "must",
    "should",
    "have",
    "return",
    "build",
    "verify",
    "deliver",
}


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


class Judge(LLMTracingMixin):
    """Rule-based judge that consumes rubric items one by one.

    Judge is intentionally scoped to evidence interpretation. It does not perform
    sandbox execution, promotion, or retry management.
    """

    def __init__(self, backend: ChatCompletionBackend | None = None) -> None:
        """Bind an optional structured LLM backend while keeping deterministic fallback support."""
        super().__init__()
        self.backend = backend

    def judge(self, context_pack: ContextPack) -> JudgeResult:
        """Evaluate intent rubric items against the supplied execution evidence pack."""
        baseline = self._judge_deterministically(context_pack)
        if self.backend is None:
            return baseline
        return self._judge_with_backend(context_pack, baseline)

    def _judge_deterministically(self, context_pack: ContextPack) -> JudgeResult:
        """Evaluate judge rubrics using the built-in deterministic evidence matcher."""
        rubric_items = context_pack.selected_fields.get("judge_rubric_checklist", [])
        evidence_summary = context_pack.selected_fields.get("evidence_summary", {})
        contract_test_summary = context_pack.selected_fields.get("contract_test_results_summary", {})
        intent_summary = context_pack.selected_fields.get("intent_version_summary", {})

        evidence_blob = json.dumps(
            {
                "intent": intent_summary,
                "evidence_summary": evidence_summary,
                "contract_test_results_summary": contract_test_summary,
            },
            sort_keys=True,
            ensure_ascii=True,
        ).lower()
        basic_tests_passed = bool(contract_test_summary.get("passed", True))
        exceptions_present = bool(evidence_summary.get("exception_types"))
        exit_codes = evidence_summary.get("exit_codes", [])
        fatal_exit = any(code not in (0, None) for code in exit_codes)
        has_evidence = bool(evidence_summary or contract_test_summary)
        checklist_results: list[ChecklistResult] = []
        blocker_failures: list[str] = []
        advisory_flags: list[str] = []
        failed_intent_items: list[str] = []

        for item in rubric_items:
            description = item.get("description", "")
            severity = item.get("severity", "ADVISORY")
            matched = self._description_matches_evidence(description, evidence_blob)
            passed = matched or (has_evidence and basic_tests_passed and not exceptions_present and not fatal_exit)
            reasoning = (
                "Evidence matches the rubric item."
                if passed
                else "Evidence does not prove the rubric item."
            )
            result = ChecklistResult(
                item_id=item.get("item_id", "unknown-item"),
                passed=passed,
                severity=severity,
                evidence_refs=context_pack.artifact_refs,
                reasoning=reasoning,
            )
            checklist_results.append(result)
            if not passed and severity == "BLOCKER":
                blocker_failures.append(description)
                failed_intent_items.append(item.get("item_id", "unknown-item"))
            elif not passed:
                advisory_flags.append(description)

        total_items = max(1, len(checklist_results))
        passed_items = sum(1 for item in checklist_results if item.passed)
        score = int((passed_items / total_items) * 100)
        abstain = not has_evidence or not rubric_items
        contradictory = basic_tests_passed and fatal_exit
        consistency_check_status = "inconsistent" if contradictory else "consistent"
        confidence = 0.95 if score == 100 else 0.8 if blocker_failures else 0.55 if advisory_flags else 0.4
        if abstain:
            confidence = 0.0
        machine_gate_pass = not blocker_failures and not abstain and confidence >= 0.7 and consistency_check_status == "consistent"
        suggested_rework = blocker_failures[0] if blocker_failures else (advisory_flags[0] if advisory_flags else "none")
        reasoning_summary = (
            "All blocker items satisfied."
            if machine_gate_pass
            else "Blocker items failed or stability constraints were not met."
        )
        return JudgeResult(
            score=score,
            machine_gate_pass=machine_gate_pass,
            confidence=confidence,
            abstain=abstain,
            consistency_check_status=consistency_check_status,
            reasoning_summary=reasoning_summary,
            checklist_results=checklist_results,
            blocker_failures=blocker_failures,
            advisory_flags=advisory_flags,
            failed_intent_items=failed_intent_items,
            evidence_refs=context_pack.artifact_refs,
            suggested_rework=suggested_rework,
            generated_at=utc_now(),
        )

    def _judge_with_backend(self, context_pack: ContextPack, baseline: JudgeResult) -> JudgeResult:
        """Ask the backend to refine the baseline judge assessment while keeping routing logic external."""
        messages = self._judge_messages(context_pack, baseline)
        completion, llm_payload = self.backend.complete_json(messages, temperature=0.1, max_tokens=2200)
        self._record_llm_call(
            agent_role="judge",
            operation="judge",
            messages=messages,
            completion=completion,
            parsed_payload=llm_payload,
        )
        merged_payload = merge_json_payload(_drop_sha_fields(baseline.to_dict()), _drop_sha_fields(llm_payload))
        return from_dict(JudgeResult, merged_payload)

    def _judge_messages(self, context_pack: ContextPack, baseline: JudgeResult) -> list[dict[str, str]]:
        """Build the role-specific prompt used when refining a JudgeResult through the backend."""
        return [
            {
                "role": "system",
                "content": (
                    "You are the Judge in an AI development control system. "
                    "Return only a JSON object that refines a JudgeResult. "
                    "Base your assessment on the supplied evidence, include stability signals, "
                    "and stay independent from implementation generation."
                ),
            },
            {
                "role": "user",
                "content": (
                    "Refine the baseline JudgeResult using this evaluation context.\n"
                    "Only return fields that belong to JudgeResult or nested ChecklistResult items.\n\n"
                    f"Evaluation context:\n{json.dumps(_drop_sha_fields(context_pack.selected_fields), indent=2, sort_keys=True, ensure_ascii=False)}\n\n"
                    f"Baseline JudgeResult:\n{json.dumps(_drop_sha_fields(baseline.to_dict()), indent=2, sort_keys=True, ensure_ascii=False)}"
                ),
            },
        ]

    def _description_matches_evidence(self, description: str, evidence_blob: str) -> bool:
        """Check whether meaningful rubric tokens appear in the available evidence text."""
        tokens = [
            token
            for token in re.findall(r"[a-zA-Z0-9_]+", description.lower())
            if len(token) > 2 and token not in _STOPWORDS
        ]
        if not tokens:
            return False
        return all(token in evidence_blob for token in tokens)


class Validator:
    """Evaluate contract truth first, then intent truth via the judge.

    Validator owns routing decisions only. It does not retry phases itself and it does
    not rewrite artifacts; those responsibilities stay with the Steward and Executor.
    """

    def __init__(self, judge: Judge | None = None) -> None:
        """Bind the Validator to a judge implementation while keeping the judge swappable."""
        self.judge = judge or Judge()
        self.last_execution_order: list[str] = []

    def validate(self, execution_report: ExecutionReport, test_pack: TestPack, context_pack: ContextPack) -> ValidatorReport:
        """Run contract checks first, then judge checks, and convert the result into routing state."""
        self.last_execution_order = ["contract_chain"]
        contract_pass = self._contract_chain_passes(execution_report)
        if not contract_pass:
            attribution = self.attribute_failure(execution_report, test_pack)
            route_target = self._route_for(attribution)
            return ValidatorReport(
                attempt_no=execution_report.attempt_no,
                machine_gate_pass=False,
                failure_attribution=attribution,
                route_target=route_target,
                judge_confidence=0.0,
                judge_abstained=True,
                consistency_check_status="not_checked",
                checklist_results=[],
                blocker_failures=[],
                advisory_flags=[],
                evidence_refs=list(execution_report.artifact_index.values()),
                suggested_rework=attribution.replace("_", " "),
                conflict_detected=False,
                intent_version_id=test_pack.intent_version_id,
                generated_at=utc_now(),
            )

        self.last_execution_order.append("judge")
        judge_result = self.judge.judge(context_pack)
        if judge_result.abstain or judge_result.confidence < 0.7 or judge_result.consistency_check_status != "consistent":
            return ValidatorReport(
                attempt_no=execution_report.attempt_no,
                machine_gate_pass=False,
                failure_attribution="ambiguous_or_environmental",
                route_target="human",
                judge_confidence=judge_result.confidence,
                judge_abstained=judge_result.abstain,
                consistency_check_status=judge_result.consistency_check_status,
                checklist_results=judge_result.checklist_results,
                blocker_failures=judge_result.blocker_failures,
                advisory_flags=judge_result.advisory_flags,
                evidence_refs=judge_result.evidence_refs,
                suggested_rework=judge_result.suggested_rework,
                conflict_detected=bool(judge_result.blocker_failures),
                intent_version_id=test_pack.intent_version_id,
                generated_at=utc_now(),
            )

        if judge_result.blocker_failures:
            return ValidatorReport(
                attempt_no=execution_report.attempt_no,
                machine_gate_pass=False,
                failure_attribution="contract_defect",
                route_target="architect",
                judge_confidence=judge_result.confidence,
                judge_abstained=judge_result.abstain,
                consistency_check_status=judge_result.consistency_check_status,
                checklist_results=judge_result.checklist_results,
                blocker_failures=judge_result.blocker_failures,
                advisory_flags=judge_result.advisory_flags,
                evidence_refs=judge_result.evidence_refs,
                suggested_rework="contract and intent are misaligned",
                conflict_detected=True,
                intent_version_id=test_pack.intent_version_id,
                generated_at=utc_now(),
            )

        return ValidatorReport(
            attempt_no=execution_report.attempt_no,
            machine_gate_pass=True,
            failure_attribution=None,
            route_target=None,
            judge_confidence=judge_result.confidence,
            judge_abstained=judge_result.abstain,
            consistency_check_status=judge_result.consistency_check_status,
            checklist_results=judge_result.checklist_results,
            blocker_failures=[],
            advisory_flags=judge_result.advisory_flags,
            evidence_refs=judge_result.evidence_refs,
            suggested_rework="none",
            conflict_detected=False,
            intent_version_id=test_pack.intent_version_id,
            generated_at=utc_now(),
        )

    def attribute_failure(self, execution_report: ExecutionReport, test_pack: TestPack) -> str:
        """Classify a failed execution so the control plane can route the next attempt correctly."""
        if execution_report.syntax_check_results.get("failures"):
            return "implementation_defect"
        if execution_report.basic_test_results.get("timed_out"):
            return "ambiguous_or_environmental"
        if any(sample.get("reason") == "unsupported_check_type" for sample in execution_report.api_probe_samples):
            return "test_defect"
        if any("invalid" in sample.get("error", "").lower() for sample in execution_report.api_probe_samples):
            return "test_defect"
        if execution_report.evidence_summary.startup_failures or not execution_report.startup_success:
            return "implementation_defect"
        if execution_report.evidence_summary.probe_failures:
            return "ambiguous_or_environmental"
        if execution_report.evidence_summary.exception_types or any(code not in (0, None) for code in execution_report.evidence_summary.exit_codes):
            return "implementation_defect"
        if not execution_report.basic_test_results.get("passed", True):
            return "contract_defect" if not test_pack.contract_test_pack.test_commands else "implementation_defect"
        return "ambiguous_or_environmental"

    def _contract_chain_passes(self, execution_report: ExecutionReport) -> bool:
        """Return whether the machine-verifiable execution chain is green end to end."""
        return (
            execution_report.startup_success
            and execution_report.health_check_pass
            and execution_report.syntax_check_results.get("passed", False)
            and execution_report.basic_test_results.get("passed", False)
        )

    def _route_for(self, attribution: str) -> str:
        """Map failure attribution categories onto the next control-plane destination."""
        return {
            "implementation_defect": "executor",
            "test_defect": "tester",
            "contract_defect": "architect",
            "ambiguous_or_environmental": "human",
        }[attribution]
