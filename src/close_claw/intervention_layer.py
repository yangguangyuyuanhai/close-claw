"""Human-intervention diagnosis helpers.

This module keeps remediation analysis separate from the Steward control plane:

- `InterventionAdvisor` inspects failed runtime/execution evidence and drafts options.
- The advisor does not mutate run state, allocate attempts, or route phases.
- Steward remains the sole control-plane owner that decides when these options matter.
"""

from __future__ import annotations

import re
import sys
from typing import Any, Iterable

from .models import (
    ContractPack,
    ExecutionReport,
    InterventionBriefing,
    InterventionOption,
    IntentVersion,
    SkillSeed,
    ValidatorReport,
    utc_now,
)


def _localized(language: str, en: str, zh: str) -> str:
    """Return one human-facing string in the requested language."""
    return zh if language == "zh" else en


class InterventionAdvisor:
    """Inspect failed execution evidence and draft bounded remediation options.

    The advisor is intentionally read-only. It translates failure evidence into
    human-readable diagnosis plus routeable solution options, but it never changes
    manifests, artifacts, or retry budgets on its own.
    """

    def __init__(self, *, language: str = "en") -> None:
        """Store the human-language mode used for intervention briefings."""
        self.language = language

    def build_briefing(
        self,
        *,
        run_id: str,
        attempt_no: int,
        source_phase: str,
        failure_reason: str,
        intent_version: IntentVersion,
        contract_pack: ContractPack | None = None,
        execution_report: ExecutionReport | None = None,
        validator_report: ValidatorReport | None = None,
        evidence_refs: list[str] | None = None,
        diagnostics: dict[str, Any] | None = None,
    ) -> InterventionBriefing:
        """Build a human-facing remediation briefing for one failed attempt."""
        diagnostics = diagnostics or {}
        missing_module = self._missing_module_name(execution_report) or self._undeclared_dependency_name_from_failure_reason(
            failure_reason
        )
        failure_fingerprint = diagnostics.get("failure_fingerprint")
        failure_focus_path = diagnostics.get("path")
        failure_focus_patch_index = diagnostics.get("patch_index")
        failure_focus_missing_fields = list(diagnostics.get("missing_fields", []))
        normalization_applied = diagnostics.get("normalization_applied")
        repeated_shape_failure = bool(diagnostics.get("shape_failure_repeat"))
        approval_required = bool(diagnostics.get("approval_required", True))
        repair_stage = bool(diagnostics.get("repair_stage", True))
        auto_scope_reduction_applied = bool(diagnostics.get("auto_scope_reduction_applied", False))
        consecutive_transport_failures = int(diagnostics.get("consecutive_transport_failures", 0) or 0)
        truncation_detected = bool(diagnostics.get("truncation_detected"))
        requested_max_tokens = diagnostics.get("requested_max_tokens")
        emitted_output_tokens = diagnostics.get("output_tokens")
        finish_reason = diagnostics.get("finish_reason")
        if missing_module and self._is_undeclared_dependency(missing_module, contract_pack):
            options = self._undeclared_dependency_options(missing_module, intent_version)
            issue_type = "undeclared_dependency"
            diagnosis_summary = _localized(
                self.language,
                (
                    f"The run failed because `{missing_module}` was imported at runtime but was not declared in "
                    "`ContractPack.dependency_requirements`. Human review must choose whether to declare that "
                    "dependency in the contract or remove it from the implementation."
                ),
                (
                    f"本次运行失败是因为运行时导入了 `{missing_module}`，但它没有在 "
                    "`ContractPack.dependency_requirements` 中声明。需要由人工决定："
                    "是补充声明该依赖，还是移除这项未声明依赖。"
                ),
            )
        elif self._looks_like_syntax_failure(failure_reason):
            options = self._syntax_failure_options(failure_reason, intent_version)
            issue_type = "syntax_failure"
            diagnosis_summary = _localized(
                self.language,
                (
                    "The implementation loop produced file-level syntax defects. Automation already attempted bounded "
                    "regeneration, so human review should now choose whether to retry only the cited files or reduce "
                    "task scope upstream."
                ),
                (
                    "当前返工链产出了文件级语法缺陷。自动化已经做过有界重生成，"
                    "现在需要由人工决定：是只修复被点名的文件，还是先回到上游缩减任务范围。"
                ),
            )
        elif not (truncation_detected or self._looks_like_structured_output_truncation(failure_reason)) and self._looks_like_artifact_shape_failure(failure_reason):
            options = self._artifact_shape_failure_options(intent_version)
            issue_type = "artifact_shape_failure"
            diagnosis_summary = _localized(
                self.language,
                (
                    "The generation loop failed because the AI produced an incomplete or schema-invalid "
                    "artifact payload. This is a control-plane artifact-shape problem, not a program runtime defect."
                ),
                (
                    "本次失败是因为 AI 产出了不完整或不符合 schema 的工件 payload。"
                    "这属于控制链工件形状错误，不是程序运行时缺陷。"
                ),
            )
            if failure_focus_path:
                focus_summary = _localized(
                    self.language,
                    (
                        f" Latest failure focus: path=`{failure_focus_path}`, patch_index={failure_focus_patch_index}, "
                        f"missing_fields={failure_focus_missing_fields or ['unknown']}."
                    ),
                    (
                        f" 最新失败焦点：path=`{failure_focus_path}`，patch_index={failure_focus_patch_index}，"
                        f"missing_fields={failure_focus_missing_fields or ['unknown']}。"
                    ),
                )
                diagnosis_summary += focus_summary
            if repeated_shape_failure:
                diagnosis_summary += _localized(
                    self.language,
                    " The same artifact-shape fingerprint repeated across consecutive Executor attempts, so automation stopped before burning more retries.",
                    " 相同的工件形状失败指纹已在连续的 Executor 尝试中重复出现，因此自动化在继续消耗更多重试前已停止并转人工处理。",
                )
        elif truncation_detected or self._looks_like_structured_output_truncation(failure_reason):
            options = self._structured_output_truncation_options(source_phase, intent_version)
            issue_type = "structured_output_truncation"
            diagnosis_summary = _localized(
                self.language,
                (
                    "The structured generation loop hit the model output limit before the payload completed. "
                    "This is a physical truncation failure in structured output emission, not a runtime defect."
                ),
                (
                    "本次失败是因为结构化生成在工件输出完成前触达了模型输出上限。"
                    "这属于结构化输出被截断的物理失败，不是程序运行时缺陷。"
                ),
            )
            if finish_reason or requested_max_tokens or emitted_output_tokens:
                diagnosis_summary += _localized(
                    self.language,
                    (
                        f" Provider metadata: finish_reason={finish_reason or 'unknown'}, "
                        f"requested_max_tokens={requested_max_tokens or 'unknown'}, "
                        f"output_tokens={emitted_output_tokens or 'unknown'}."
                    ),
                    (
                        f" 提供方元数据：finish_reason={finish_reason or 'unknown'}，"
                        f"requested_max_tokens={requested_max_tokens or 'unknown'}，"
                        f"output_tokens={emitted_output_tokens or 'unknown'}。"
                    ),
                )
            if failure_focus_path:
                diagnosis_summary += _localized(
                    self.language,
                    (
                        f" Latest truncation focus: path=`{failure_focus_path}`, "
                        f"patch_index={failure_focus_patch_index}, "
                        f"missing_fields={failure_focus_missing_fields or ['unknown']}."
                    ),
                    (
                        f" 最新截断焦点：path=`{failure_focus_path}`，"
                        f"patch_index={failure_focus_patch_index}，"
                        f"missing_fields={failure_focus_missing_fields or ['unknown']}。"
                    ),
                )
            if repeated_shape_failure:
                diagnosis_summary += _localized(
                    self.language,
                    " The same truncated structured payload pattern repeated after bounded recovery, so automation stopped before replaying it again.",
                    " 相同的结构化截断模式在有限恢复后再次出现，因此自动化在继续重放前已停止。"
                )
        elif self._looks_like_transport_failure(failure_reason):
            options = self._transport_failure_options(intent_version)
            issue_type = "transport_failure"
            diagnosis_summary = _localized(
                self.language,
                (
                    "The remediation loop stalled in model transport rather than in schema validation. "
                    "Human review should choose whether to retry a narrower executor task or step back to "
                    "architecture/test design for scope reduction."
                ),
                (
                    "本次返工链卡在模型传输层，而不是工件 schema 校验本身。需要由人工决定："
                    "是继续缩小实现范围后重试 Executor，还是先回到架构/测试层缩减任务范围。"
                ),
            )
            if auto_scope_reduction_applied:
                diagnosis_summary += _localized(
                    self.language,
                    " Steward already tried one scope-reduced Executor regeneration approved by the operator, but transport still failed.",
                    " 系统已经执行过一次经人工批准的缩范围 Executor 重试，但模型传输仍然失败。",
                )
            if consecutive_transport_failures > 0:
                diagnosis_summary += _localized(
                    self.language,
                    f" Consecutive transport failures observed: {consecutive_transport_failures}.",
                    f" 已观察到连续传输失败次数：{consecutive_transport_failures}。",
                )
        else:
            options = self._generic_runtime_options(failure_reason, intent_version, validator_report)
            if self._is_runtime_execution_failure(
                source_phase=source_phase,
                execution_report=execution_report,
                validator_report=validator_report,
            ):
                issue_type = "runtime_failure"
                diagnosis_summary = _localized(
                    self.language,
                    (
                        "The run produced a runtime or validation failure that automation could not safely close on "
                        "its own. Human review must choose whether to repair the implementation directly or revise "
                        "the upstream contract assumptions."
                    ),
                    (
                        "本次运行出现了自动化无法安全闭环的运行时/验证失败。需要由人工决定："
                        "是直接修复实现，还是回到上游契约重新约束运行假设。"
                    ),
                )
            else:
                options = self._artifact_shape_failure_options(intent_version)
                issue_type = "artifact_shape_failure"
                diagnosis_summary = _localized(
                    self.language,
                    (
                        "The failure happened before executable validation completed, and the available evidence "
                        "points at malformed generation artifacts rather than a real runtime defect."
                    ),
                    (
                        "本次失败发生在可执行验证完成之前，现有证据更指向生成工件不合法，"
                        "而不是真正的运行时缺陷。"
                    ),
                )

        recommended_option_id = options[0].option_id
        if issue_type == "artifact_shape_failure" and repeated_shape_failure:
            recommended_option_id = "reduce_scope_via_architect"
        if issue_type == "structured_output_truncation" and repeated_shape_failure:
            recommended_option_id = "reduce_scope_via_architect"
        if issue_type == "transport_failure" and (
            auto_scope_reduction_applied or consecutive_transport_failures >= 2
        ):
            recommended_option_id = "reduce_scope_via_architect"

        return InterventionBriefing(
            run_id=run_id,
            attempt_no=attempt_no,
            source_phase=source_phase,
            issue_type=issue_type,
            failure_reason=failure_reason,
            diagnosis_summary=diagnosis_summary,
            failure_fingerprint=failure_fingerprint,
            failure_focus_path=failure_focus_path,
            failure_focus_patch_index=failure_focus_patch_index,
            failure_focus_missing_fields=failure_focus_missing_fields,
            normalization_applied=normalization_applied,
            approval_required=approval_required,
            repair_stage=repair_stage,
            auto_scope_reduction_applied=auto_scope_reduction_applied,
            consecutive_transport_failures=consecutive_transport_failures,
            recommended_option_id=recommended_option_id,
            options=options,
            evidence_refs=list(evidence_refs or []),
            generated_by="steward",
            generated_at=utc_now(),
        )

    def _artifact_shape_failure_options(self, intent_version: IntentVersion) -> list[InterventionOption]:
        """Return remediation options when the generation loop produced malformed artifact payloads."""
        return [
            InterventionOption(
                option_id="repair_executor_payload_shape",
                title=_localized(
                    self.language,
                    "Repair Executor artifact payload shape",
                    "由 Executor 修复工件 payload 形状",
                ),
                summary=_localized(
                    self.language,
                    "Keep the approved upstream artifacts unchanged and ask Executor to regenerate only the malformed payload slices with complete required fields.",
                    "保持已批准的上游工件不变，只要求 Executor 重生成形状不合法的 payload 切片，并补齐必填字段。",
                ),
                route_target="executor",
                change_request=_localized(
                    self.language,
                    "Regenerate only the malformed artifact payload slices. Every required schema field must be present; do not broaden implementation scope.",
                    "请只重生成形状不合法的工件 payload 切片，必须补齐所有 schema 必填字段，不要扩大实现范围。",
                ),
                rationale=_localized(
                    self.language,
                    "Choose this when the failure is in artifact structure or patch/schema completeness rather than executable behavior.",
                    "当失败点在工件结构、patch 计划或 schema 完整性，而不是程序可执行行为时，应优先走这一路径。",
                ),
                evidence_focus=["artifact payload", "schema completeness", "patch plan shape"],
                skill_seed=SkillSeed(
                    title=_localized(
                        self.language,
                        "Repair malformed generation payloads without expanding scope",
                        "在不扩范围的前提下修复不合法的生成 payload",
                    ),
                    skill_type="artifact_shape_repair",
                    target_roles=["executor"],
                    problem_pattern=_localized(
                        self.language,
                        "Generation produced malformed or incomplete artifact payloads before execution could begin.",
                        "生成链在进入执行前产出了不合法或不完整的工件 payload。",
                    ),
                    resolution_pattern=_localized(
                        self.language,
                        "Regenerate only the malformed payload slices and satisfy the schema exactly before continuing downstream.",
                        "仅重生成不合法的 payload 切片，并先完整满足 schema，再继续进入下游。",
                    ),
                    match_terms=["artifact shape", "schema", "incomplete", "patch plan"],
                    success_signals=["shape validation passed", "executor generation succeeded"],
                ),
            ),
            InterventionOption(
                option_id="reduce_scope_via_architect",
                title=_localized(self.language, "Reduce scope via Architect", "回到 Architect 缩减范围"),
                summary=_localized(
                    self.language,
                    "Route back to Architect if repeated malformed payloads indicate the current delivery slice is still too large or ambiguous.",
                    "如果反复出现不合法 payload，说明当前交付切片仍然过大或过于含混，应回到 Architect 缩减范围。",
                ),
                route_target="architect",
                change_request=_localized(
                    self.language,
                    "Revise the contract into a smaller, clearer implementation slice so downstream generation can satisfy schema constraints reliably.",
                    "请把契约修订为更小、更清晰的实现切片，以便下游生成稳定满足 schema 约束。",
                ),
                rationale=_localized(
                    self.language,
                    "Repeated payload-shape failures often indicate the generation slice is too broad for one bounded loop.",
                    "反复出现 payload 形状失败，通常意味着当前生成切片对单次有界循环来说仍然过大。",
                ),
                evidence_focus=["artifact shape", "retry history", "scope size"],
                skill_seed=None,
            ),
        ]

    def _structured_output_truncation_options(
        self,
        source_phase: str,
        intent_version: IntentVersion,
    ) -> list[InterventionOption]:
        """Return remediation options when a structured payload hit the provider output limit."""
        route_target = source_phase if source_phase in {"architect", "tester", "executor"} else "executor"
        retry_option_id = f"retry_{route_target}_with_smaller_payload"
        return [
            InterventionOption(
                option_id=retry_option_id,
                title=_localized(
                    self.language,
                    f"Retry {route_target.capitalize()} with smaller structured slices",
                    f"以更小的结构化切片重试 {route_target.capitalize()}",
                ),
                summary=_localized(
                    self.language,
                    "Keep the approved upstream artifacts unchanged, but force the next generation loop to emit smaller structured slices so the payload fits inside the model output budget.",
                    "保持已批准的上游工件不变，但强制下一轮生成输出更小的结构化切片，确保 payload 能落在模型输出预算之内。",
                ),
                route_target=route_target,
                change_request=_localized(
                    self.language,
                    "Retry the same role with smaller structured slices, fewer fields per emission, and a tighter bounded payload. Do not expand implementation scope.",
                    "请在不扩大实现范围的前提下，使用更小的结构化切片、更少的单次字段量和更紧的 payload 预算重试当前角色。",
                ),
                rationale=_localized(
                    self.language,
                    "Use this when the current contract is still acceptable and the main problem is that one structured response grew too large to complete.",
                    "当当前契约仍然可接受、主要问题只是单次结构化响应过大而未能完整输出时，应优先选择这一路径。",
                ),
                evidence_focus=["finish_reason=length", "output_tokens", "requested_max_tokens"],
                skill_seed=SkillSeed(
                    title=_localized(
                        self.language,
                        "Shrink structured payload size before retrying generation",
                        "重试前先缩小结构化 payload 体积",
                    ),
                    skill_type="structured_output_budget_repair",
                    target_roles=[route_target],
                    problem_pattern=_localized(
                        self.language,
                        "Structured generation hit the provider output limit before the payload could close cleanly.",
                        "结构化生成在 payload 正常闭合前触达了提供方输出上限。",
                    ),
                    resolution_pattern=_localized(
                        self.language,
                        "Keep the approved scope fixed, but reduce each structured emission to a smaller, more bounded slice before continuing downstream.",
                        "保持已批准范围不变，但将每次结构化输出收缩为更小、更有界的切片后再继续下游流程。",
                    ),
                    match_terms=["finish_reason=length", "output limit", "truncated structured output"],
                    success_signals=["structured payload completed", "shape validation passed"],
                ),
            ),
            InterventionOption(
                option_id="reduce_scope_via_architect",
                title=_localized(self.language, "Reduce scope via Architect", "回到 Architect 缩减范围"),
                summary=_localized(
                    self.language,
                    "Route back to Architect if repeated truncation shows the approved delivery slice is still too large for one bounded structured-generation loop.",
                    "如果截断反复出现，说明当前批准的交付切片对单次有界结构化生成来说仍然过大，应回到 Architect 缩减范围。",
                ),
                route_target="architect",
                change_request=_localized(
                    self.language,
                    "Revise the contract into a smaller, clearer delivery slice so downstream structured generation can complete within the output budget.",
                    "请把契约修订为更小、更清晰的交付切片，以便下游结构化生成能在输出预算内完整结束。",
                ),
                rationale=_localized(
                    self.language,
                    "Repeated truncation is usually a sign that the current slice is too broad, not just that one response was unlucky.",
                    "反复截断通常说明当前切片本身过大，而不只是单次响应运气不好。",
                ),
                evidence_focus=["retry history", "output limit", "structured payload size"],
                skill_seed=None,
            ),
        ]

    def _undeclared_dependency_name_from_failure_reason(self, failure_reason: str) -> str | None:
        """Extract an undeclared dependency name from a preflight-style failure summary."""
        match = re.search(
            r"undeclared third-party imports? in [^:]+:\s*([A-Za-z0-9_.-]+)",
            failure_reason,
            flags=re.IGNORECASE,
        )
        if match is not None:
            return match.group(1)
        match = re.search(
            r"未声明第三方依赖：[^>]+->\s*([A-Za-z0-9_.-]+)",
            failure_reason,
        )
        if match is not None:
            return match.group(1)
        return None

    def _undeclared_dependency_options(
        self,
        missing_module: str,
        intent_version: IntentVersion,
    ) -> list[InterventionOption]:
        """Return remediation options for an undeclared third-party dependency."""
        default_framework_free = any(
            keyword in " ".join(intent_version.key_constraints).lower()
            for keyword in ("no framework", "python only", "不要增加", "不增加", "仅使用python", "使用 python")
        )
        executor_first = InterventionOption(
            option_id="remove_undeclared_dependency_via_executor",
            title=_localized(
                self.language,
                f"Remove undeclared dependency `{missing_module}`",
                f"移除未声明依赖 `{missing_module}`",
            ),
            summary=_localized(
                self.language,
                "Keep the approved contract unchanged and rewrite the implementation to avoid the undeclared package.",
                "保持已批准契约不变，重写实现，避免使用这项未声明的第三方依赖。",
            ),
            route_target="executor",
            change_request=_localized(
                self.language,
                f"Regenerate the implementation without importing `{missing_module}`. "
                "Prefer Python standard-library or already-declared dependencies only.",
                f"请重生成实现，不要再导入 `{missing_module}`。优先使用 Python 标准库或已声明依赖。",
            ),
            rationale=_localized(
                self.language,
                "This keeps contract scope stable and avoids introducing a new runtime dependency unless the human explicitly approves it.",
                "这样可以保持契约范围稳定，避免在未经人工明确批准的情况下引入新的运行时依赖。",
            ),
            evidence_focus=[
                f"ModuleNotFoundError: {missing_module}",
                "dependency_requirements",
                "key_constraints",
            ],
            skill_seed=SkillSeed(
                title=_localized(
                    self.language,
                    "Rewrite implementation to avoid undeclared dependencies",
                    "重写实现以避免未声明依赖",
                ),
                skill_type="runtime_dependency_avoidance",
                target_roles=["executor"],
                problem_pattern=_localized(
                    self.language,
                    f"A generated implementation imported undeclared third-party dependency `{missing_module}`.",
                    f"生成的实现导入了未声明的第三方依赖 `{missing_module}`。",
                ),
                resolution_pattern=_localized(
                    self.language,
                    f"Rewrite the implementation to remove `{missing_module}` and satisfy the existing contract with available runtime capabilities only.",
                    f"重写实现，移除 `{missing_module}`，并仅使用当前可用运行时能力满足既有契约。",
                ),
                match_terms=["undeclared dependency", missing_module, "ModuleNotFoundError", "dependency_requirements"],
                success_signals=[
                    "implementation_preflight passed",
                    "sandbox execution passed",
                    "validator machine gate passed",
                ],
            ),
        )
        architect_option = InterventionOption(
            option_id="declare_missing_dependency_via_architect",
            title=_localized(
                self.language,
                f"Declare `{missing_module}` in the contract",
                f"在契约中声明 `{missing_module}`",
            ),
            summary=_localized(
                self.language,
                "Route back to Architect so the dependency becomes explicit, auditable, and reviewable before new implementation work.",
                "回到 Architect，让这项依赖先进入可审计、可评审的契约层，再继续后续实现。",
            ),
            route_target="architect",
            change_request=_localized(
                self.language,
                f"Revise the ContractPack so `{missing_module}` is explicitly declared in dependency_requirements, "
                "and explain why the runtime dependency is justified before downstream regeneration.",
                f"请修订 ContractPack，将 `{missing_module}` 明确加入 dependency_requirements，"
                "并在继续下游重生成前说明为何这项运行时依赖是必要的。",
            ),
            rationale=_localized(
                self.language,
                "This path is appropriate when the dependency is truly required and should be visible to Tester, ExecutorHarness, and human reviewers.",
                "当这项依赖确实必要时，应先通过契约显式暴露给 Tester、ExecutorHarness 和人工审查者。",
            ),
            evidence_focus=[
                f"ModuleNotFoundError: {missing_module}",
                "ContractPack.dependency_requirements",
                "startup_instructions",
            ],
            skill_seed=SkillSeed(
                title=_localized(
                    self.language,
                    "Declare required runtime dependencies in ContractPack before implementation",
                    "先在 ContractPack 中声明必要运行时依赖，再进入实现",
                ),
                skill_type="contract_dependency_declaration",
                target_roles=["architect"],
                problem_pattern=_localized(
                    self.language,
                    f"Execution required `{missing_module}` but the approved ContractPack did not declare it.",
                    f"执行阶段需要 `{missing_module}`，但已批准的 ContractPack 没有声明它。",
                ),
                resolution_pattern=_localized(
                    self.language,
                    f"Revise the ContractPack first so `{missing_module}` becomes an explicit dependency and downstream roles can validate it before execution.",
                    f"先修订 ContractPack，把 `{missing_module}` 变成显式依赖，再让下游角色在执行前验证它。",
                ),
                match_terms=["dependency_requirements", missing_module, "ContractPack", "runtime dependency"],
                success_signals=[
                    "contract review approved",
                    "sandbox dependency available",
                    "validator machine gate passed",
                ],
            ),
        )
        return [executor_first, architect_option] if default_framework_free else [architect_option, executor_first]

    def _syntax_failure_options(
        self,
        failure_reason: str,
        intent_version: IntentVersion,
    ) -> list[InterventionOption]:
        """Return remediation options when implementation-preflight finds syntax defects."""
        failed_paths = self._syntax_failure_paths(failure_reason)
        rendered_paths = ", ".join(failed_paths) if failed_paths else "the cited generated files"
        executor_option = InterventionOption(
            option_id="repair_failed_files_via_executor",
            title=_localized(
                self.language,
                "Repair only the failed generated files",
                "仅修复失败文件",
            ),
            summary=_localized(
                self.language,
                "Keep the approved contract and test plan, but ask Executor to repair only the files that failed local static validation.",
                "保持已批准契约和测试方案不变，只要求 Executor 修复本地静态校验失败的文件。",
            ),
            route_target="executor",
            change_request=_localized(
                self.language,
                f"Regenerate only these failing files and make them syntactically valid: {rendered_paths}. "
                "Do not broaden scope or rewrite unrelated files.",
                f"请仅重生成这些失败文件，并确保语法正确：{rendered_paths}。不要扩大范围，也不要重写无关文件。",
            ),
            rationale=_localized(
                self.language,
                "This is the narrowest repair path and best matches a file-local generation defect.",
                "这是最窄的修复路径，最适合文件级生成缺陷。",
            ),
            evidence_focus=failed_paths or ["implementation_preflight", "syntax error"],
            skill_seed=SkillSeed(
                title=_localized(
                    self.language,
                    "Repair only syntax-defective generated files",
                    "只修复存在语法缺陷的生成文件",
                ),
                skill_type="targeted_file_repair",
                target_roles=["executor"],
                problem_pattern=_localized(
                    self.language,
                    "Implementation generation produced syntactically invalid source or test files.",
                    "实现生成产出了语法不合法的源码或测试文件。",
                ),
                resolution_pattern=_localized(
                    self.language,
                    "Keep the approved contract and tests fixed, and regenerate only the cited failing files until local static validation passes.",
                    "保持已批准契约和测试方案不变，只重生成被点名的失败文件，直到本地静态校验通过。",
                ),
                match_terms=["syntax error", *failed_paths],
                success_signals=["implementation_preflight passed", "executor_harness passed"],
            ),
        )
        architect_option = InterventionOption(
            option_id="reduce_scope_after_syntax_failure",
            title=_localized(
                self.language,
                "Reduce scope via Architect",
                "回到 Architect 缩减范围",
            ),
            summary=_localized(
                self.language,
                "Route back to Architect if repeated syntax defects suggest the requested delivery slice is too large or ambiguous.",
                "如果反复出现语法缺陷，说明当前交付切片可能过大或过于含混，应回到 Architect 缩减范围。",
            ),
            route_target="architect",
            change_request=_localized(
                self.language,
                "Revise the contract into a smaller implementation slice so downstream generation stays stable and locally valid.",
                "请把契约修订成更小的实现切片，确保下游生成稳定且能通过本地校验。",
            ),
            rationale=_localized(
                self.language,
                "Repeated syntax failures can indicate that the implementation request is too broad for one bounded regeneration loop.",
                "反复出现语法失败，往往意味着当前实现请求对单次有界重生成来说仍然过大。",
            ),
            evidence_focus=failed_paths or ["syntax failure", "implementation scope"],
            skill_seed=None,
        )
        default_framework_free = any(
            keyword in " ".join(intent_version.key_constraints).lower()
            for keyword in ("python only", "仅使用python", "使用 python", "no framework", "不要增加")
        )
        return [executor_option, architect_option] if default_framework_free else [executor_option, architect_option]

    def _transport_failure_options(self, intent_version: IntentVersion) -> list[InterventionOption]:
        """Return remediation options when model transport fails during regeneration."""
        return [
            InterventionOption(
                option_id="retry_executor_with_narrower_scope",
                title=_localized(self.language, "Retry Executor with narrower scope", "缩小范围后重试 Executor"),
                summary=_localized(
                    self.language,
                    "Keep the current contract, but ask Executor to make a smaller, more focused regeneration attempt.",
                    "保持当前契约不变，但要求 Executor 以更小、更聚焦的范围再次生成。",
                ),
                route_target="executor",
                change_request=_localized(
                    self.language,
                    "Regenerate the implementation with a smaller change surface. Prefer the minimal runnable core over optional polish.",
                    "请以更小的改动面重生成实现，优先交付最小可运行核心，而不是可选润色。",
                ),
                rationale=_localized(
                    self.language,
                    "Model transport failures often correlate with oversized or overly ambitious generation requests.",
                    "模型传输失败往往和生成范围过大、目标过重有关。",
                ),
                evidence_focus=["transport failure", "executor regeneration", "retry history"],
                skill_seed=SkillSeed(
                    title=_localized(
                        self.language,
                        "Narrow Executor scope after transport instability",
                        "在传输不稳定后缩小 Executor 生成范围",
                    ),
                    skill_type="executor_scope_reduction",
                    target_roles=["executor"],
                    problem_pattern=_localized(
                        self.language,
                        "Executor regeneration hit model transport failures during large or unstable output generation.",
                        "Executor 在大输出或不稳定生成时遭遇模型传输失败。",
                    ),
                    resolution_pattern=_localized(
                        self.language,
                        "Reduce the implementation scope to the minimum runnable slice before retrying generation.",
                        "重试生成前先把实现范围收缩到最小可运行切片。",
                    ),
                    match_terms=["timeout", "RemoteDisconnected", "executor", "transport"],
                    success_signals=["executor generation succeeded", "implementation preflight passed"],
                ),
            ),
            InterventionOption(
                option_id="reduce_scope_via_architect",
                title=_localized(self.language, "Reduce scope via Architect", "回到 Architect 缩减范围"),
                summary=_localized(
                    self.language,
                    "Route back to Architect so the task scope, interface surface, or dependency plan can be reduced before implementation resumes.",
                    "回到 Architect，让任务范围、接口表面或依赖方案先收缩，再恢复实现。",
                ),
                route_target="architect",
                change_request=_localized(
                    self.language,
                    "Revise the contract to a smaller delivery slice so downstream implementation generation stays stable.",
                    "请把契约修订为更小的交付切片，确保下游实现生成保持稳定。",
                ),
                rationale=_localized(
                    self.language,
                    "When transport instability repeats, scope reduction is safer than unbounded executor retries.",
                    "当传输不稳定反复出现时，回到架构层缩减范围比无限重试 Executor 更安全。",
                ),
                evidence_focus=["transport failure", "task scope", "contract surface"],
                skill_seed=None,
            ),
        ]

    def _generic_runtime_options(
        self,
        failure_reason: str,
        intent_version: IntentVersion,
        validator_report: ValidatorReport | None,
    ) -> list[InterventionOption]:
        """Return remediation options for generic runtime or validation failures."""
        blocker_summary = ", ".join(validator_report.blocker_failures[:3]) if validator_report else failure_reason
        return [
            InterventionOption(
                option_id="repair_runtime_failure_via_executor",
                title=_localized(self.language, "Repair runtime failure in Executor", "由 Executor 修复运行时错误"),
                summary=_localized(
                    self.language,
                    "Keep the approved upstream artifacts and ask Executor to directly repair the cited runtime defect.",
                    "保持已批准的上游工件不变，直接要求 Executor 修复当前运行时缺陷。",
                ),
                route_target="executor",
                change_request=_localized(
                    self.language,
                    f"Regenerate the implementation to fix this runtime failure: {blocker_summary}",
                    f"请重生成实现并修复以下运行时失败：{blocker_summary}",
                ),
                rationale=_localized(
                    self.language,
                    "Use this when the contract is still acceptable and only the implementation is defective.",
                    "当契约仍然成立、只是实现本身有缺陷时，应优先选择这一路径。",
                ),
                evidence_focus=["execution_report", "validator_report", failure_reason],
                skill_seed=SkillSeed(
                    title=_localized(self.language, "Repair runtime defects from execution evidence", "根据执行证据修复运行时缺陷"),
                    skill_type="runtime_defect_repair",
                    target_roles=["executor"],
                    problem_pattern=_localized(
                        self.language,
                        "Sandbox execution or validator evidence exposed an implementation-level runtime defect.",
                        "沙箱执行或 Validator 证据暴露了实现层面的运行时缺陷。",
                    ),
                    resolution_pattern=_localized(
                        self.language,
                        "Regenerate only the implementation slice needed to remove the cited runtime defect while preserving the approved contract and tests.",
                        "仅重生成修复当前运行时缺陷所需的实现切片，同时保持已批准契约和测试不变。",
                    ),
                    match_terms=["runtime error", "validator", "execution_report"],
                    success_signals=["sandbox execution passed", "validator machine gate passed"],
                ),
            ),
            InterventionOption(
                option_id="revise_contract_after_runtime_failure",
                title=_localized(self.language, "Revise contract assumptions", "回到契约层修订运行假设"),
                summary=_localized(
                    self.language,
                    "Route back to Architect when the runtime failure suggests the contract or startup assumptions were incomplete.",
                    "如果运行时失败说明契约或启动假设本身不完整，就回到 Architect 修订上游约束。",
                ),
                route_target="architect",
                change_request=_localized(
                    self.language,
                    f"Revise the contract and startup assumptions in light of this runtime failure: {failure_reason}",
                    f"请根据当前运行时失败修订契约和启动假设：{failure_reason}",
                ),
                rationale=_localized(
                    self.language,
                    "Use this when the failure indicates an upstream design mismatch instead of a local coding bug.",
                    "当失败暴露的是上游设计错位而非单纯编码问题时，应选择这一路径。",
                ),
                evidence_focus=["startup assumptions", "runtime failure", "contract mismatch"],
                skill_seed=None,
            ),
        ]

    def _missing_module_name(self, execution_report: ExecutionReport | None) -> str | None:
        """Extract one missing-module name from execution evidence when present."""
        if execution_report is None:
            return None
        haystacks = [
            execution_report.stderr_summary,
            execution_report.stdout_summary,
            *execution_report.evidence_summary.stack_traces,
            *execution_report.evidence_summary.key_error_contexts,
        ]
        pattern = re.compile(r"No module named ['\"]?([A-Za-z0-9_.-]+)")
        for haystack in haystacks:
            match = pattern.search(haystack)
            if match:
                return match.group(1)
        return None

    def _is_undeclared_dependency(self, module_name: str, contract_pack: ContractPack | None) -> bool:
        """Return whether a missing module looks like an undeclared third-party dependency."""
        if contract_pack is None:
            return False
        if module_name in sys.stdlib_module_names:
            return False
        declared = {dependency.lower() for dependency in contract_pack.dependency_requirements}
        return module_name.lower() not in declared

    def _looks_like_structured_output_truncation(self, failure_reason: str) -> bool:
        """Return whether the failure reason points at provider-side structured output truncation."""
        lowered = failure_reason.lower()
        markers = (
            "finish_reason=length",
            "output was truncated",
            "output limit",
            "requested_max_tokens=",
            "truncated before the structured payload completed",
        )
        return any(marker in lowered for marker in markers)

    def _looks_like_transport_failure(self, failure_reason: str) -> bool:
        """Return whether the failure reason points at model transport instead of code behavior."""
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

    def _looks_like_syntax_failure(self, failure_reason: str) -> bool:
        """Return whether the failure reason points at generated-file syntax defects."""
        lowered = failure_reason.lower()
        return "syntax error in" in lowered or "存在语法错误" in failure_reason

    def _looks_like_artifact_shape_failure(self, failure_reason: str) -> bool:
        """Return whether the failure reason points at malformed generation artifacts or schema payloads."""
        lowered = failure_reason.lower()
        markers = (
            "artifactshapeerror",
            "contains an incomplete",
            "must define",
            "schema-invalid",
            "schema invalid",
            "invalid json",
            "valid json object",
            "patches[",
            "contractpack contains an incomplete",
            "testpack contains an incomplete",
            "changedfilepatchplan contains an incomplete",
            "mergecandidate json payload",
        )
        return any(marker in lowered for marker in markers)

    def _is_runtime_execution_failure(
        self,
        *,
        source_phase: str,
        execution_report: ExecutionReport | None,
        validator_report: ValidatorReport | None,
    ) -> bool:
        """Return whether the available evidence proves the failure happened after code generation reached execution."""
        if source_phase in {"implementation_preflight", "executor_harness", "validator"}:
            return True
        if execution_report is not None:
            return True
        if validator_report is not None:
            return True
        return False

    def _syntax_failure_paths(self, failure_reason: str) -> list[str]:
        """Extract the file paths cited in implementation-preflight syntax failures."""
        seen: list[str] = []
        for match in re.finditer(r"syntax error in ([^:;]+)", failure_reason, flags=re.IGNORECASE):
            path = match.group(1).strip()
            if path and path not in seen:
                seen.append(path)
        for match in re.finditer(r"([A-Za-z0-9_./-]+) 存在语法错误", failure_reason):
            path = match.group(1).strip()
            if path and path not in seen:
                seen.append(path)
        return seen
