"""Localization helpers for terminal-facing close_claw interfaces.

This module centralizes user-facing copy so presentation layers can switch
languages without scattering conditional branches across CLI and UI code.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


SUPPORTED_LANGUAGES = ("en", "zh")
DEFAULT_LANGUAGE = "en"


_COPY: dict[str, dict[str, Any]] = {
    "en": {
        "banner_title": "Close Claw Control Console",
        "banner_line_1": "Human-facing terminal for the AI development control system.",
        "banner_line_2": "This interface drives the control chain, not a generic chat IDE.",
        "banner_line_3": "Use gate commands like /approve, /reject, /edit, /diff, or ask direct review questions.",
        "mascot_title": "Mascot",
        "mascot_tagline": "Close Claw's mascot: a blue alien resting on a plated dish.",
        "session_context_title": "Session Context",
        "session_backend": "backend: {backend}",
        "session_model": "model: {model}",
        "session_workspace_root": "workspace_root: {workspace_root}",
        "session_canonical_workspace": "canonical_workspace: {canonical_workspace}",
        "task_goal_title": "Task Goal",
        "task_goal_description": "Describe the software outcome the control system should deliver",
        "success_criteria_title": "Success Criteria",
        "success_criteria_description": "Enter one success criterion per line. Submit an empty line when done.",
        "key_constraints_title": "Key Constraints",
        "key_constraints_description": "Enter one implementation constraint per line. Submit an empty line when done.",
        "explicit_non_goals_title": "Explicit Non-Goals",
        "explicit_non_goals_description": "Enter any explicit non-goals. Submit an empty line when done.",
        "task_locked_title": "Task Locked",
        "task_goal_line": "task_goal: {task_goal}",
        "success_criteria_label": "success_criteria:",
        "key_constraints_label": "key_constraints:",
        "explicit_non_goals_label": "explicit_non_goals:",
        "none_marker": "  - (none)",
        "inline_none": "(none)",
        "idle_marker": "(idle)",
        "not_selected_marker": "(not selected)",
        "pending_marker": "(pending)",
        "unknown_marker": "(unknown)",
        "no_pending_diff": "no pending diff",
        "queued_message": "run created for task: {task_input}",
        "intent_message": "intent confirmed as {intent_version_id} on attempt {attempt_no}",
        "route_selected_message": "route selected: {source_phase} -> {route_target}",
        "phase_started_message": "{phase_name}",
        "gate_opened_message": "{gate_name} opened on attempt {attempt_no}",
        "gate_closed_message": "{gate_name} closed with {decision}",
        "input_required_message": "{title} cannot be empty",
        "list_required_message": "{title} requires at least one item",
        "run_hud_title": "Run HUD",
        "run_hud_run_id": "run_id: {run_id}",
        "run_hud_backend_model": "backend: {backend} | model: {model}",
        "run_hud_attempt_phase": "attempt: {attempt} | current_phase: {current_phase}",
        "run_hud_route": "route: {route}",
        "run_hud_stages": "stages:",
        "run_hud_workspace_root": "workspace_root: {workspace_root}",
        "run_hud_canonical_workspace": "canonical_workspace: {canonical_workspace}",
        "control_chain_title": "Control Chain",
        "control_chain_current_status": "current_status: {value}",
        "control_chain_recent_events": "recent_control_events:",
        "gate_help_title": "Gate Help",
        "gate_help_line_1": "Use one of the following commands:",
        "gate_help_local_commands": "Local console commands:",
        "gate_help_natural_language": "Or type a direct review question in natural language.",
        "recent_events_title": "Recent Events",
        "recent_events_empty": "no events yet",
        "known_artifacts_title": "Known Artifacts",
        "known_artifacts_briefing_ref": "briefing_ref: {briefing_ref}",
        "known_artifacts_artifact_ref": "artifact_ref: {artifact_ref}",
        "known_artifacts_pending_diff": "pending_diff_ref: {pending_diff_ref}",
        "known_artifacts_last_response": "last_agent_response_ref: {last_agent_response_ref}",
        "working_diff_title": "Working Diff",
        "agent_answer_title": "Agent Answer",
        "gate_decision_title": "Gate Decision",
        "gate_decision_decision": "decision: {decision}",
        "gate_decision_route_target": "route_target: {route_target}",
        "gate_decision_review_notes": "review_notes: {review_notes}",
        "run_summary_title": "Run Summary",
        "run_summary_status": "status: {status}",
        "run_summary_attempt": "attempt: {attempt}",
        "run_summary_latest_successful_phase": "latest_successful_phase: {phase}",
        "run_summary_run_dir": "run_dir: {run_dir}",
        "run_summary_route_history": "route_history:",
        "run_summary_token_consumption": "token_consumption:",
        "run_summary_artifacts": "artifacts:",
        "run_summary_validator_checklist": "validator_checklist:",
        "run_summary_planned_changes": "planned_changes:",
        "attempt_flow_unavailable": "attempt flow unavailable",
        "no_token_data": "no token data",
        "no_artifacts": "no artifacts",
        "checklist_none": "none",
        "briefing_where_are_we": "where_are_we: {value}",
        "briefing_what_is_this": "what_is_this: {value}",
        "briefing_proposal_summary": "proposal_summary: {value}",
        "briefing_proposal_highlights": "proposal_highlights:",
        "briefing_artifact_ref": "artifact_ref: {value}",
        "briefing_what_to_check": "what_to_check:",
        "briefing_recommended_inquiries": "recommended_inquiries:",
        "briefing_risk_flags": "risk_flags:",
        "briefing_tradeoff_notes": "tradeoff_notes:",
        "briefing_what_happens_next": "what_happens_next: {value}",
        "briefing_next_action_summary": "next_action_summary: {value}",
        "briefing_supported_commands": "supported_commands: {value}",
        "briefing_local_commands": "local commands: /help, /status, /brief, /history, /artifacts",
        "status_label_queued": "QUEUED",
        "status_label_intent": "INTENT",
        "status_label_gate": "GATE",
        "status_label_start": "START",
        "status_label_input": "INPUT",
        "status_label_succeeded": "SUCCEEDED",
        "status_label_completed": "COMPLETED",
        "status_label_approved_by_human": "APPROVED_BY_HUMAN",
        "status_label_rejected_by_human": "REJECTED_BY_HUMAN",
        "status_label_failed": "FAILED",
        "status_label_human_intervention_required": "HUMAN_INTERVENTION_REQUIRED",
        "status_label_dead_lettered": "DEAD_LETTERED",
        "stage_labels": {
            "intent_confirmation": "intent confirmation",
            "architect": "architect",
            "contract_preflight": "contract preflight",
            "architect_gate": "architect gate",
            "tester": "tester",
            "tester_gate": "tester gate",
            "executor": "executor",
            "executor_continuation": "executor continuation",
            "implementation_preflight": "implementation preflight",
            "executor_harness": "executor harness",
            "validator": "validator",
            "promotion": "promotion",
        },
        "route_labels": {
            "architect": "architect",
            "tester": "tester",
            "executor": "executor",
            "executor_continuation": "executor continuation",
            "human": "human",
            "promotion": "promotion",
        },
        "phase_labels": {
            "intent_confirmation": "intent confirmation",
            "architect": "architect",
            "contract_preflight": "contract preflight",
            "architect_gate": "architect gate",
            "tester": "tester",
            "tester_gate": "tester gate",
            "executor": "executor",
            "executor_continuation": "executor continuation",
            "implementation_preflight": "implementation preflight",
            "executor_harness": "executor harness",
            "validator": "validator",
            "promotion": "promotion",
        },
        "generic_requested_model": "requested_model",
        "generic_resolved_model": "resolved_model",
        "generic_input_tokens": "input_tokens",
        "generic_output_tokens": "output_tokens",
        "generic_content": "content",
    },
    "zh": {
        "banner_title": "Close Claw 控制台",
        "banner_line_1": "面向人工审查的 AI 自动化开发控制系统终端界面。",
        "banner_line_2": "这个界面驱动的是控制链路，不是通用聊天式 IDE。",
        "banner_line_3": "可使用 /approve、/reject、/edit、/diff，也可以直接输入审查问题。",
        "mascot_title": "吉祥物",
        "mascot_tagline": "Close Claw 的吉祥物：一位躺在餐盘中的蓝色外星人。",
        "session_context_title": "会话上下文",
        "session_backend": "后端：{backend}",
        "session_model": "模型：{model}",
        "session_workspace_root": "工作区根目录：{workspace_root}",
        "session_canonical_workspace": "canonical 工作区：{canonical_workspace}",
        "task_goal_title": "任务目标",
        "task_goal_description": "请输入系统应交付的软件结果",
        "success_criteria_title": "成功标准",
        "success_criteria_description": "每行输入一条成功标准，空行结束。",
        "key_constraints_title": "关键约束",
        "key_constraints_description": "每行输入一条实现约束，空行结束。",
        "explicit_non_goals_title": "明确非目标",
        "explicit_non_goals_description": "每行输入一条明确非目标，空行结束。",
        "task_locked_title": "任务已锁定",
        "task_goal_line": "任务目标：{task_goal}",
        "success_criteria_label": "成功标准：",
        "key_constraints_label": "关键约束：",
        "explicit_non_goals_label": "明确非目标：",
        "none_marker": "  - （无）",
        "inline_none": "（无）",
        "idle_marker": "（空闲）",
        "not_selected_marker": "（未选择）",
        "pending_marker": "（待定）",
        "unknown_marker": "（未知）",
        "no_pending_diff": "当前没有差异",
        "queued_message": "已为任务创建 run：{task_input}",
        "intent_message": "意图已确认为 {intent_version_id}，attempt 为 {attempt_no}",
        "route_selected_message": "已选择路由：{source_phase} -> {route_target}",
        "phase_started_message": "{phase_name}",
        "gate_opened_message": "{gate_name} 已在 attempt {attempt_no} 打开",
        "gate_closed_message": "{gate_name} 已以 {decision} 结束",
        "input_required_message": "{title} 不能为空",
        "list_required_message": "{title} 至少需要一项",
        "run_hud_title": "运行总览",
        "run_hud_run_id": "run_id：{run_id}",
        "run_hud_backend_model": "后端：{backend} | 模型：{model}",
        "run_hud_attempt_phase": "attempt：{attempt} | 当前阶段：{current_phase}",
        "run_hud_route": "当前路由：{route}",
        "run_hud_stages": "阶段状态：",
        "run_hud_workspace_root": "工作区根目录：{workspace_root}",
        "run_hud_canonical_workspace": "canonical 工作区：{canonical_workspace}",
        "gate_help_title": "Gate 帮助",
        "gate_help_line_1": "可使用以下命令：",
        "gate_help_local_commands": "本地控制台命令：",
        "gate_help_natural_language": "也可以直接输入自然语言审查问题。",
        "recent_events_title": "最近事件",
        "recent_events_empty": "暂无事件",
        "known_artifacts_title": "已知工件",
        "known_artifacts_briefing_ref": "briefing_ref：{briefing_ref}",
        "known_artifacts_artifact_ref": "artifact_ref：{artifact_ref}",
        "known_artifacts_pending_diff": "pending_diff_ref：{pending_diff_ref}",
        "known_artifacts_last_response": "last_agent_response_ref：{last_agent_response_ref}",
        "working_diff_title": "工作差异",
        "agent_answer_title": "代理回答",
        "gate_decision_title": "Gate 决策",
        "gate_decision_decision": "决策：{decision}",
        "gate_decision_route_target": "路由目标：{route_target}",
        "gate_decision_review_notes": "审查备注：{review_notes}",
        "run_summary_title": "运行摘要",
        "run_summary_status": "状态：{status}",
        "run_summary_attempt": "attempt：{attempt}",
        "run_summary_latest_successful_phase": "最近成功阶段：{phase}",
        "run_summary_run_dir": "运行目录：{run_dir}",
        "run_summary_route_history": "路由历史：",
        "run_summary_token_consumption": "Token 消耗：",
        "run_summary_artifacts": "工件：",
        "run_summary_validator_checklist": "Validator 检查项：",
        "run_summary_planned_changes": "计划变更：",
        "attempt_flow_unavailable": "没有可用的 attempt 流转记录",
        "no_token_data": "没有 token 数据",
        "no_artifacts": "没有工件",
        "checklist_none": "无",
        "briefing_where_are_we": "当前位置：{value}",
        "briefing_what_is_this": "当前内容：{value}",
        "briefing_artifact_ref": "工件引用：{value}",
        "briefing_what_to_check": "检查重点：",
        "briefing_recommended_inquiries": "建议追问：",
        "briefing_risk_flags": "风险标记：",
        "briefing_what_happens_next": "下一步：{value}",
        "briefing_supported_commands": "支持命令：{value}",
        "briefing_local_commands": "本地命令：/help、/status、/brief、/history、/artifacts",
        "status_label_queued": "排队",
        "status_label_intent": "意图",
        "status_label_gate": "Gate",
        "status_label_start": "开始",
        "status_label_input": "输入",
        "status_label_succeeded": "成功",
        "status_label_completed": "完成",
        "status_label_approved_by_human": "人工批准",
        "status_label_rejected_by_human": "人工驳回",
        "status_label_failed": "失败",
        "status_label_human_intervention_required": "需要人工介入",
        "status_label_dead_lettered": "死信",
        "stage_labels": {
            "intent_confirmation": "意图确认",
            "architect": "架构设计",
            "contract_preflight": "契约预检",
            "architect_gate": "架构审批 Gate",
            "tester": "测试设计",
            "tester_gate": "测试审批 Gate",
            "executor": "实现生成",
            "executor_continuation": "实现续传",
            "implementation_preflight": "实现预检",
            "executor_harness": "沙箱执行",
            "validator": "验证裁决",
            "promotion": "推广收敛",
        },
        "route_labels": {
            "architect": "架构设计",
            "tester": "测试设计",
            "executor": "实现生成",
            "executor_continuation": "实现续传",
            "human": "人工处理",
            "promotion": "推广收敛",
        },
        "phase_labels": {
            "intent_confirmation": "意图确认",
            "architect": "架构设计",
            "contract_preflight": "契约预检",
            "architect_gate": "架构审批 Gate",
            "tester": "测试设计",
            "tester_gate": "测试审批 Gate",
            "executor": "实现生成",
            "executor_continuation": "实现续传",
            "implementation_preflight": "实现预检",
            "executor_harness": "沙箱执行",
            "validator": "验证裁决",
            "promotion": "推广收敛",
        },
        "generic_requested_model": "请求模型",
        "generic_resolved_model": "实际模型",
        "generic_input_tokens": "输入 Token",
        "generic_output_tokens": "输出 Token",
        "generic_content": "内容",
    },
}


@dataclass(frozen=True)
class Translator:
    """Language-aware accessor for terminal-facing copy and labels."""

    language: str = DEFAULT_LANGUAGE

    def __post_init__(self) -> None:
        """Normalize unsupported language inputs back to the default locale."""
        if self.language not in SUPPORTED_LANGUAGES:
            object.__setattr__(self, "language", DEFAULT_LANGUAGE)

    def text(self, key: str, **values: Any) -> str:
        """Return one localized string and apply string formatting placeholders."""
        template = _COPY[self.language].get(key) or _COPY[DEFAULT_LANGUAGE][key]
        return str(template).format(**values)

    def mapping(self, key: str) -> dict[str, str]:
        """Return one localized mapping such as stage labels or route labels."""
        value = _COPY[self.language].get(key) or _COPY[DEFAULT_LANGUAGE][key]
        return dict(value)

    def stage_label(self, stage_id: str) -> str:
        """Return the localized display label for a pipeline stage identifier."""
        mapping = self.mapping("stage_labels")
        return mapping.get(stage_id, stage_id)

    def route_label(self, route_id: str) -> str:
        """Return the localized display label for a route target identifier."""
        mapping = self.mapping("route_labels")
        return mapping.get(route_id, route_id)

    def phase_label(self, phase_id: str) -> str:
        """Return the localized display label for a phase identifier."""
        mapping = self.mapping("phase_labels")
        return mapping.get(phase_id, phase_id)

    def status_label(self, status_id: str) -> str:
        """Return the localized display label for a status identifier."""
        key = f"status_label_{status_id.lower()}"
        return self.text(key) if key in (_COPY[self.language] | _COPY[DEFAULT_LANGUAGE]) else status_id


def mascot_alien_art() -> list[str]:
    """Return the shared alien-on-a-plate ASCII mascot used by the terminal UI."""
    return [
        "           _.-^-._           ",
        "        .-'  .-.  '-.        ",
        "       /   .'   '.   \\       ",
        "      |   / (o  o) \\   |      ",
        "      |   |   /\\   |   |      ",
        "      |   |  '--'  |   |      ",
        "       \\   '.___.'   /       ",
        "        '._  ___  _.'        ",
        "           / / \\ \\           ",
        "      .---' /___\\ '---.      ",
        "    .'    .-=====-.    '.    ",
        "   /____.'  _____  '.___\\   ",
        "   \\_____________________/   ",
    ]


def mascot_tagline(language: str) -> str:
    """Return the localized mascot caption without depending on terminal encoding quirks."""
    if language == "zh":
        return "Close Claw 的吉祥物：一位躺在餐盘中的蓝色外星人。"
    return "Close Claw's mascot: a blue alien resting on a plated dish."
