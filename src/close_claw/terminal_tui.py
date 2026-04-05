"""Full-screen Textual terminal UI for manual close_claw operation.

This module isolates full-screen presentation concerns from the CLI and pipeline:

- `TextualTerminalUI` bridges the pipeline thread with the Textual application.
- `CloseClawTuiApp` owns layout, keyboard interaction, and localized rendering.
- The pipeline still owns orchestration, state transitions, and gate decisions.

Keeping this module separate prevents the CLI or control plane from absorbing
layout code, widget state, or other terminal-specific behavior.
"""

from __future__ import annotations

import json
import threading
import traceback
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rich.console import Group
from rich.text import Text
from textual.app import App, ComposeResult, SystemCommand
from textual.binding import Binding
from textual.command import CommandPalette
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Input, Static

try:
    from textual.widgets import TextArea
except ImportError:  # pragma: no cover - compatibility fallback for older Textual builds.
    TextArea = None  # type: ignore[assignment]

from .localization import Translator
from .mascot_logo import build_mascot_panel


_APP_COPY: dict[str, dict[str, str]] = {
    "en": {
        "subtitle": "Full-screen control console for human review of the AI delivery chain.",
        "intake_title": "Run Intake",
        "intake_help": "Edit the task contract below, then press Start Run. Multi-line fields accept one item per line.",
        "task_label": "Task Goal",
        "criteria_label": "Success Criteria",
        "constraints_label": "Key Constraints",
        "non_goals_label": "Explicit Non-Goals",
        "start_button": "Start Run",
        "toggle_language": "Switch Language",
        "approve_button": "Approve",
        "reject_button": "Reject",
        "diff_button": "Diff",
        "brief_button": "Brief",
        "status_button": "Status",
        "artifacts_button": "Artifacts",
        "command_placeholder_intake": "Finish the intake form, then start the run.",
        "command_placeholder_gate": "Type /approve, /reject, /edit, /diff, or ask a direct review question.",
        "command_placeholder_gate_mode": "Choose /auto-review or /manual-review before the gate continues.",
        "command_placeholder_running": "Type /status, /history, /artifacts, or /help while the pipeline is running.",
        "command_placeholder_intervention": "Type /choose 1, /choose 2, or /choose recommended to continue the approved repair flow.",
        "command_placeholder_final_report": "Type /approve, /reject, /edit, or ask a direct question about the final recovery report.",
        "command_placeholder_idle": "The gate command bar activates when a human review gate opens.",
        "inspector_title": "Inspector",
        "events_title": "Activity Feed",
        "summary_title": "Run Summary",
        "control_chain_title": "Control Chain",
        "gate_title": "Human Gate",
        "status_ready": "Ready for operator intake.",
        "status_running": "Pipeline is running.",
        "status_gate": "Human review gate is waiting for input.",
        "status_gate_mode": "Choose the gate review mode before the run continues.",
        "status_summary": "Run completed. Press q to exit.",
        "status_invalid_task": "Task Goal is required before the run can start.",
        "status_invalid_criteria": "At least one success criterion is required.",
        "status_invalid_constraints": "At least one key constraint is required.",
        "status_busy": "A gate command is already running.",
        "status_no_gate": "No active gate is waiting for input.",
        "status_quit_blocked": "Wait for the run to finish before quitting the TUI.",
        "status_internal_error": "The pipeline raised an internal error. Inspect the summary panel for details.",
        "inspector_idle": "No gate-specific artifacts yet.",
        "summary_pending": "The summary will appear here once the pipeline reaches a terminal state.",
        "local_help": "Local commands: /status, /brief, /history, /artifacts, /help",
        "local_help_intervention": "Intervention commands: /choose 1, /choose 2, /choose recommended, /status, /artifacts",
        "default_approve": "/approve approved from full-screen tui",
        "default_reject": "/reject needs another revision",
        "language_name": "English",
        "artifact_refs": "Artifact References",
        "recent_events": "Recent Events",
        "task_snapshot": "Task Snapshot",
        "command_error": "Command error",
        "command_palette_placeholder": "Search for commands...",
        "progress_banner_label": "Model is processing the task",
        "progress_banner_generation_label": "Model is generating the implementation",
        "control_chain_status_label": "current_status:",
        "control_chain_recent_events_label": "recent_control_events:",
        "control_chain_options_label": "repair_options:",
        "control_chain_evidence_label": "evidence_refs:",
        "control_chain_approval_required_label": "approval_required:",
        "control_chain_repair_stage_label": "repair_stage:",
        "control_chain_auto_scope_label": "auto_scope_reduction_applied:",
        "control_chain_transport_count_label": "consecutive_transport_failures:",
        "control_chain_failure_fingerprint_label": "failure_fingerprint:",
        "control_chain_failure_path_label": "path:",
        "control_chain_failure_patch_index_label": "patch_index:",
        "control_chain_failure_missing_fields_label": "missing_fields:",
        "status_no_intervention": "No active repair approval is waiting for a choice.",
        "status_resolving_intervention": "Applying the approved repair plan and resuming the control chain.",
        "status_final_report": "Final recovery report is waiting for approval.",
        "status_updating_final_report": "Applying the final recovery review command.",
        "briefing_proposal_summary_label": "proposal_summary:",
        "briefing_proposal_highlights_label": "proposal_highlights:",
        "briefing_tradeoff_notes_label": "tradeoff_notes:",
        "briefing_next_action_summary_label": "next_action_summary:",
        "auto_review_button": "AI Auto Review",
        "manual_review_button": "Manual Review",
    },
    "zh": {
        "subtitle": "用于人工审查 AI 交付控制链的全屏终端界面。",
        "intake_title": "运行录入",
        "intake_help": "先检查并编辑下面的任务约束，再点击开始运行。多行字段每行输入一项。",
        "task_label": "任务目标",
        "criteria_label": "成功标准",
        "constraints_label": "关键约束",
        "non_goals_label": "明确非目标",
        "start_button": "开始运行",
        "toggle_language": "切换语言",
        "approve_button": "批准",
        "reject_button": "驳回",
        "diff_button": "差异",
        "brief_button": "简报",
        "status_button": "状态",
        "artifacts_button": "工件",
        "command_placeholder_intake": "先完成录入表单，然后开始运行。",
        "command_placeholder_gate": "输入 /approve、/reject、/edit、/diff，或直接输入审查问题。",
        "command_placeholder_gate_mode": "先选择 /auto-review 或 /manual-review，再继续 Gate。",
        "command_placeholder_running": "控制链运行期间可输入 /status、/history、/artifacts 或 /help。",
        "command_placeholder_intervention": "输入 /choose 1、/choose 2 或 /choose recommended 以继续批准后的修复链。",
        "command_placeholder_final_report": "可输入 /approve、/reject、/edit，或直接追问最终恢复报告。",
        "command_placeholder_idle": "当人工 Gate 打开后，底部命令栏会激活。",
        "inspector_title": "检查面板",
        "events_title": "活动流",
        "summary_title": "运行摘要",
        "control_chain_title": "控制链窗口",
        "gate_title": "人工 Gate",
        "status_ready": "等待人工录入任务。",
        "status_running": "控制链正在运行。",
        "status_gate": "人工审查 Gate 正在等待输入。",
        "status_gate_mode": "请先选择 Gate 审查模式，再继续运行。",
        "status_summary": "运行已结束，按 q 退出界面。",
        "status_invalid_task": "开始运行前必须填写任务目标。",
        "status_invalid_criteria": "至少需要一条成功标准。",
        "status_invalid_constraints": "至少需要一条关键约束。",
        "status_busy": "当前已有一条 Gate 命令在执行。",
        "status_no_gate": "当前没有等待输入的 Gate。",
        "status_quit_blocked": "请等待当前运行结束后再退出全屏界面。",
        "status_internal_error": "控制链发生内部错误，请在摘要面板查看详细信息。",
        "inspector_idle": "当前还没有 Gate 专属工件。",
        "summary_pending": "当控制链进入终态后，摘要会显示在这里。",
        "local_help": "本地命令：/status、/brief、/history、/artifacts、/help",
        "local_help_intervention": "干预命令：/choose 1、/choose 2、/choose recommended、/status、/artifacts",
        "default_approve": "/approve 已在全屏界面批准",
        "default_reject": "/reject 需要再次修订",
        "language_name": "中文",
        "artifact_refs": "工件引用",
        "recent_events": "最近事件",
        "task_snapshot": "任务快照",
        "command_error": "命令错误",
        "command_palette_placeholder": "搜索命令...",
        "progress_banner_label": "模型正在处理中",
        "progress_banner_generation_label": "模型正在生成处理中",
        "control_chain_status_label": "当前状态：",
        "control_chain_recent_events_label": "最近控制链事件：",
        "control_chain_options_label": "修复方案：",
        "control_chain_evidence_label": "证据引用：",
        "control_chain_approval_required_label": "需要批准：",
        "control_chain_repair_stage_label": "修复批准阶段：",
        "control_chain_auto_scope_label": "已执行自动缩范围：",
        "control_chain_transport_count_label": "连续传输失败次数：",
        "control_chain_failure_fingerprint_label": "失败指纹：",
        "control_chain_failure_path_label": "路径：",
        "control_chain_failure_patch_index_label": "Patch 索引：",
        "control_chain_failure_missing_fields_label": "缺失字段：",
        "status_no_intervention": "当前没有等待选择的修复方案。",
        "status_resolving_intervention": "正在应用已批准的修复方案，并恢复控制链运行。",
        "status_final_report": "最终恢复报告正在等待批准。",
        "status_updating_final_report": "正在处理最终恢复报告命令。",
        "briefing_proposal_summary_label": "当前方案摘要：",
        "briefing_proposal_highlights_label": "当前方案要点：",
        "briefing_tradeoff_notes_label": "关键权衡：",
        "briefing_next_action_summary_label": "批准后动作：",
        "auto_review_button": "AI 自动审查",
        "manual_review_button": "人工审查",
    },
}


_ZH_SYSTEM_COMMANDS: dict[tuple[str, str], tuple[str, str]] = {
    ("Theme", "Change the current theme"): ("主题", "切换当前主题"),
    ("Quit", "Quit the application as soon as possible"): ("退出", "尽快退出应用"),
    ("Keys", "Hide the keys and widget help panel"): ("按键帮助", "隐藏按键与部件帮助面板"),
    (
        "Keys",
        "Show help for the focused widget and a summary of available keys",
    ): ("按键帮助", "显示当前焦点部件的帮助和可用按键摘要"),
    ("Minimize", "Minimize the widget and restore to normal size"): ("还原", "取消部件最大化并恢复到常规大小"),
    ("Maximize", "Maximize the focused widget"): ("最大化", "最大化当前聚焦的部件"),
    (
        "Screenshot",
        "Save an SVG 'screenshot' of the current screen",
    ): ("截图", "将当前屏幕保存为 SVG 截图"),
}


def _app_text(language: str, key: str) -> str:
    """Return one localized Textual-app string with English fallback."""
    return _APP_COPY.get(language, _APP_COPY["en"]).get(key, _APP_COPY["en"][key])


@dataclass
class SessionContext:
    """Static session-level values shown before and during a run."""

    workspace_root: str
    canonical_workspace: str
    backend: str
    model: str


@dataclass
class IntakeDefaults:
    """Initial task values loaded into the intake form when the TUI opens."""

    task: str | None
    success_criteria: list[str]
    key_constraints: list[str]
    explicit_non_goals: list[str]


@dataclass
class GateCommandRequest:
    """One gate interaction request bridged from the pipeline thread into the TUI."""

    run_id: str
    attempt_no: int
    gate_name: str
    session: Any
    briefing: Any
    process_input: Callable[[str], dict[str, Any]]
    done: threading.Event = field(default_factory=threading.Event)
    result: dict[str, Any] | None = None


class TextualTerminalUI:
    """Bridge object that lets the pipeline use a Textual full-screen application."""

    is_full_screen = True

    def __init__(self, *, language: str = "en") -> None:
        """Prepare a full-screen UI session using the requested initial language."""
        self.language = language
        self._app: CloseClawTuiApp | None = None
        self._args: Any | None = None
        self._build_runner: Callable[..., Any] | None = None
        self._workspace_factory: Callable[[Path], Any] | None = None
        self._payload_builder: Callable[[Any, Any], dict[str, Any]] | None = None
        self._pipeline_thread: threading.Thread | None = None
        self._payload_to_print: str | None = None
        self._exit_code = 130
        self._closed = threading.Event()

    def run_pipeline_session(
        self,
        args: Any,
        *,
        build_runner: Callable[..., Any],
        workspace_factory: Callable[[Path], Any],
        payload_builder: Callable[[Any, Any], dict[str, Any]],
    ) -> int:
        """Run the full-screen TUI in the main thread and the pipeline in a worker thread."""
        self._args = args
        self._build_runner = build_runner
        self._workspace_factory = workspace_factory
        self._payload_builder = payload_builder
        self._payload_to_print = None
        self._exit_code = 130
        self._closed.clear()
        session_context = SessionContext(
            workspace_root=str(Path(args.workspace_root)),
            canonical_workspace=str(
                Path(args.canonical_workspace)
                if args.canonical_workspace
                else Path(args.workspace_root) / "canonical"
            ),
            backend=args.backend,
            model=args.glm_model if args.backend == "glm" else "stub",
        )
        intake_defaults = IntakeDefaults(
            task=args.task,
            success_criteria=list(args.success_criteria),
            key_constraints=list(args.key_constraints),
            explicit_non_goals=list(args.explicit_non_goals),
        )
        self._app = CloseClawTuiApp(
            controller=self,
            language=self.language,
            session_context=session_context,
            intake_defaults=intake_defaults,
        )
        self._app.run()
        self._closed.set()
        if self._payload_to_print is not None:
            print(self._payload_to_print)
        return self._exit_code

    def launch_pipeline(self, task_goal: str, explicit_fields: dict[str, Any]) -> None:
        """Start the control-system pipeline after the operator submits the intake form."""
        if self._pipeline_thread is not None and self._pipeline_thread.is_alive():
            return
        if self._args is not None:
            self._args.lang = self.language
        self._pipeline_thread = threading.Thread(
            target=self._run_pipeline_worker,
            args=(task_goal, explicit_fields),
            daemon=True,
        )
        self._pipeline_thread.start()

    def resolve_intervention(
        self,
        *,
        run_id: str,
        attempt_no: int,
        option_id: str,
        review_notes: str,
    ) -> None:
        """Resume one intervention-gated run after the operator chooses a Steward-authored option."""
        if self._pipeline_thread is not None and self._pipeline_thread.is_alive():
            return
        if self._args is not None:
            self._args.lang = self.language
        self._pipeline_thread = threading.Thread(
            target=self._run_resolution_worker,
            args=(run_id, attempt_no, option_id, review_notes),
            daemon=True,
        )
        self._pipeline_thread.start()

    def resolve_final_recovery(
        self,
        *,
        run_id: str,
        attempt_no: int,
        input_text: str,
    ) -> None:
        """Process one final recovery report command and optionally resume the pipeline."""
        if self._pipeline_thread is not None and self._pipeline_thread.is_alive():
            return
        if self._args is not None:
            self._args.lang = self.language
        self._pipeline_thread = threading.Thread(
            target=self._run_final_recovery_worker,
            args=(run_id, attempt_no, input_text),
            daemon=True,
        )
        self._pipeline_thread.start()

    def handle_event(self, event: dict[str, Any]) -> None:
        """Forward one pipeline event into the running Textual application."""
        if self._app is None:
            return
        self._app.call_from_thread(self._app.apply_pipeline_event, event)

    def interact(
        self,
        *,
        run_id: str,
        attempt_no: int,
        gate_name: str,
        session: Any,
        briefing: Any,
        process_input: Callable[[str], dict[str, Any]],
    ) -> dict[str, Any]:
        """Open one live human-review gate in the TUI and block until a decision arrives."""
        if self._app is None:
            raise RuntimeError("the Textual app is not running")
        request = GateCommandRequest(
            run_id=run_id,
            attempt_no=attempt_no,
            gate_name=gate_name,
            session=session,
            briefing=briefing,
            process_input=process_input,
        )
        self._app.call_from_thread(self._app.open_gate_request, request)
        while not request.done.wait(timeout=0.1):
            if self._closed.is_set():
                raise KeyboardInterrupt
        return request.result or {}

    def shutdown(self) -> None:
        """Close the Textual application if the CLI exits unexpectedly."""
        if self._app is None:
            return
        try:
            self._app.call_from_thread(self._app.force_exit)
        except RuntimeError:
            return

    def _run_pipeline_worker(self, task_goal: str, explicit_fields: dict[str, Any]) -> None:
        """Build collaborators, execute the pipeline, and publish the terminal payload."""
        if self._args is None or self._build_runner is None or self._workspace_factory is None or self._payload_builder is None:
            raise RuntimeError("the TUI worker was started without pipeline configuration")
        workspace_root = Path(self._args.workspace_root)
        canonical_workspace = (
            Path(self._args.canonical_workspace)
            if self._args.canonical_workspace
            else workspace_root / "canonical"
        )
        workspace_root.mkdir(parents=True, exist_ok=True)
        workspace = self._workspace_factory(workspace_root)
        runner = self._build_runner(
            self._args,
            workspace,
            canonical_workspace,
            gate_driver=self,
            event_sink=self.handle_event,
        )
        try:
            outcome = runner.run_task(task_goal, explicit_fields=explicit_fields)
            payload = self._payload_builder(workspace, outcome)
            if self._args.write_output:
                Path(self._args.write_output).write_text(
                    json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n",
                    encoding="utf-8",
                )
            self._exit_code = 0 if outcome.status == "succeeded" else 1
            if self._args.output == "json":
                self._payload_to_print = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True)
            if self._app is not None:
                self._app.call_from_thread(self._app.show_summary, payload)
        except Exception as exc:  # pragma: no cover - exercised via manual Docker validation.
            error_payload = self._internal_error_payload(workspace, exc)
            self._exit_code = 1
            if self._app is not None:
                self._app.call_from_thread(self._app.show_summary, error_payload, internal_error=True)

    def _run_resolution_worker(
        self,
        run_id: str,
        attempt_no: int,
        option_id: str,
        review_notes: str,
    ) -> None:
        """Resume a human-approved repair flow and publish the resulting terminal payload."""
        if self._args is None or self._build_runner is None or self._workspace_factory is None or self._payload_builder is None:
            raise RuntimeError("the TUI worker was started without pipeline configuration")
        workspace_root = Path(self._args.workspace_root)
        canonical_workspace = (
            Path(self._args.canonical_workspace)
            if self._args.canonical_workspace
            else workspace_root / "canonical"
        )
        workspace_root.mkdir(parents=True, exist_ok=True)
        workspace = self._workspace_factory(workspace_root)
        runner = self._build_runner(
            self._args,
            workspace,
            canonical_workspace,
            gate_driver=self,
            event_sink=self.handle_event,
        )
        try:
            outcome = runner.resolve_intervention(
                run_id,
                option_id=option_id,
                selected_by="human_operator",
                review_notes=review_notes,
                attempt_no=attempt_no,
            )
            payload = self._payload_builder(workspace, outcome)
            if self._args.write_output:
                Path(self._args.write_output).write_text(
                    json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n",
                    encoding="utf-8",
                )
            self._exit_code = 0 if outcome.status == "succeeded" else 1
            if self._args.output == "json":
                self._payload_to_print = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True)
            if self._app is not None:
                self._app.call_from_thread(self._app.show_summary, payload)
        except Exception as exc:  # pragma: no cover - exercised via manual Docker validation.
            error_payload = self._internal_error_payload(workspace, exc)
            self._exit_code = 1
            if self._app is not None:
                self._app.call_from_thread(self._app.show_summary, error_payload, internal_error=True)

    def _run_final_recovery_worker(
        self,
        run_id: str,
        attempt_no: int,
        input_text: str,
    ) -> None:
        """Apply one final recovery command and refresh the summary surface."""
        if self._args is None or self._build_runner is None or self._workspace_factory is None or self._payload_builder is None:
            raise RuntimeError("the TUI worker was started without pipeline configuration")
        workspace_root = Path(self._args.workspace_root)
        canonical_workspace = (
            Path(self._args.canonical_workspace)
            if self._args.canonical_workspace
            else workspace_root / "canonical"
        )
        workspace_root.mkdir(parents=True, exist_ok=True)
        workspace = self._workspace_factory(workspace_root)
        runner = self._build_runner(
            self._args,
            workspace,
            canonical_workspace,
            gate_driver=self,
            event_sink=self.handle_event,
        )
        try:
            outcome = runner.resolve_final_recovery(
                run_id,
                input_text=input_text,
                attempt_no=attempt_no,
            )
            payload = self._payload_builder(workspace, outcome)
            if self._args.write_output:
                Path(self._args.write_output).write_text(
                    json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n",
                    encoding="utf-8",
                )
            self._exit_code = 0 if outcome.status == "succeeded" else 1
            if self._args.output == "json":
                self._payload_to_print = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True)
            if self._app is not None:
                self._app.call_from_thread(self._app.show_summary, payload)
        except Exception as exc:  # pragma: no cover - manual validation path.
            error_payload = self._internal_error_payload(workspace, exc)
            self._exit_code = 1
            if self._app is not None:
                self._app.call_from_thread(self._app.show_summary, error_payload, internal_error=True)

    def _internal_error_payload(self, workspace: Any, exc: Exception) -> dict[str, Any]:
        """Build the most traceable summary possible even when the pipeline exits through an exception."""
        run_dir = self._latest_run_dir(workspace)
        payload = {
            "run_id": "unavailable",
            "current_task_status": "failed",
            "current_attempt_no": 0,
            "latest_successful_phase": "intent_confirmation",
            "run_dir": "unavailable",
            "route_history": [],
            "artifact_paths": {},
            "total_token_consumption": {},
            "validator_report": None,
            "promotion_report": None,
            "internal_error": str(exc),
            "traceback": traceback.format_exc(),
        }
        if run_dir is None:
            return payload

        manifest_path = run_dir / "run_manifest.json"
        phase_journal_path = run_dir / "phase_journal.jsonl"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {**payload, "run_dir": str(run_dir)}

        artifact_paths = {
            "manifest": str(manifest_path),
            "phase_journal": str(phase_journal_path) if phase_journal_path.exists() else None,
        }
        dead_letter_path = run_dir / "dead_letter_snapshot.json"
        if dead_letter_path.exists():
            artifact_paths["dead_letter_snapshot"] = str(dead_letter_path)

        return {
            **payload,
            "run_id": manifest.get("run_id", run_dir.name),
            "current_task_status": manifest.get("current_task_status", "failed"),
            "current_attempt_no": manifest.get("current_attempt_no", 0),
            "latest_successful_phase": manifest.get("latest_successful_phase", "intent_confirmation"),
            "run_dir": str(run_dir),
            "artifact_paths": artifact_paths,
            "total_token_consumption": manifest.get("total_token_consumption", {}),
        }

    def _latest_run_dir(self, workspace: Any) -> Path | None:
        """Return the most recently updated run directory for the active workspace, if any exists."""
        runs_root = Path(workspace.root) / ".runs"
        run_dirs = [path for path in runs_root.glob("run-*") if path.is_dir()]
        if not run_dirs:
            return None
        return max(run_dirs, key=lambda path: path.stat().st_mtime)


class CloseClawTuiApp(App[None]):
    """Full-screen Textual application that renders the control chain for a human operator."""

    CSS = """
    Screen {
        background: #08111a;
        color: #d8e7f4;
    }

    #shell {
        height: 1fr;
        layout: horizontal;
    }

    #left_column {
        width: 36;
        min-width: 32;
        margin: 1 0 1 1;
    }

    #center_column {
        width: 1fr;
        margin: 1 0;
    }

    #right_column {
        width: 38;
        min-width: 32;
        margin: 1 1 1 0;
    }

    .panel {
        border: round #2d6389;
        background: #0c1722;
        margin: 0 1 1 0;
        padding: 1 1;
    }

    #brand_panel {
        height: 22;
    }

    #session_panel {
        height: 9;
    }

    #stage_panel {
        height: 1fr;
    }

    #action_bar {
        height: 3;
        layout: horizontal;
        margin: 0 1 1 0;
    }

    #action_bar Button {
        margin-right: 1;
        min-width: 12;
    }

    #intake_view, #activity_view, #inspector_view {
        height: 1fr;
    }

    #command_bar {
        height: 3;
        margin: 0 1 1 0;
    }

    #command_bar Input {
        width: 1fr;
        color: #f5fbff;
        background: #13202c;
        border: tall #275a7c;
    }

    #command_bar Input:focus {
        color: #ffffff;
        background: #0f1922;
        border: tall #58d1eb;
    }

    #command_hint {
        height: 3;
    }

    .field_label {
        color: #7fc7ff;
        padding-top: 1;
    }

    Input.field_input, TextArea.field_input {
        margin-bottom: 1;
        color: #f5fbff;
        background: #18232e;
        border: tall #275a7c;
    }

    Input.field_input:focus, TextArea.field_input:focus {
        color: #ffffff;
        background: #101a23;
        border: tall #58d1eb;
    }

    TextArea.field_input {
        min-height: 3;
    }

    TextArea.field_input .text-area--cursor {
        color: #ffffff;
        background: #58d1eb;
        text-style: bold;
    }

    TextArea.field_input .text-area--cursor-line {
        background: #132230;
    }

    TextArea.field_input .text-area--selection {
        background: #1d4862;
    }

    TextArea.field_input .text-area--placeholder {
        color: #7f9bb1;
    }
    """

    BINDINGS = [
        Binding("f2", "toggle_language", "Language"),
        Binding("q", "request_quit", "Quit"),
    ]

    STAGE_ORDER = (
        "intent_confirmation",
        "architect",
        "contract_preflight",
        "architect_gate",
        "tester",
        "tester_gate",
        "executor",
        "implementation_preflight",
        "executor_harness",
        "validator",
        "promotion",
    )

    def __init__(
        self,
        *,
        controller: TextualTerminalUI,
        language: str,
        session_context: SessionContext,
        intake_defaults: IntakeDefaults,
    ) -> None:
        """Initialize the full-screen layout with session context and prefilled intake data."""
        super().__init__()
        self.controller = controller
        self.language = language
        self.t = Translator(language)
        self.session_context = session_context
        self.intake_defaults = intake_defaults
        self.stage_states = {stage: "pending" for stage in self.STAGE_ORDER}
        self.run_context: dict[str, Any] = {
            "run_id": self.t.text("pending_marker"),
            "current_attempt_no": 0,
            "current_phase": self.t.text("idle_marker"),
            "current_route": self.t.text("not_selected_marker"),
        }
        self.raw_events: list[dict[str, Any]] = []
        self.current_gate_request: GateCommandRequest | None = None
        self.last_answer: str | None = None
        self.last_diff: str | None = None
        self.last_decision: str | None = None
        self.summary_payload: dict[str, Any] | None = None
        self.internal_error = False
        self.pipeline_running = False
        self.command_busy = False
        self.view_mode = "intake"
        self.status_message = _app_text(language, "status_ready")
        self.progress_frame = 0

    def compose(self) -> ComposeResult:
        """Build the static Textual widget tree used by the full-screen console."""
        yield Header(show_clock=True)
        with Horizontal(id="shell"):
            with Vertical(id="left_column"):
                yield Static(id="brand_panel", classes="panel")
                yield Static(id="session_panel", classes="panel")
                yield Static(id="stage_panel", classes="panel")
            with Vertical(id="center_column"):
                with Horizontal(id="action_bar"):
                    yield Button(id="start_button", variant="success")
                    yield Button(id="approve_button", variant="primary")
                    yield Button(id="reject_button", variant="error")
                    yield Button(id="diff_button", variant="default")
                    yield Button(id="brief_button", variant="default")
                    yield Button(id="status_button", variant="default")
                    yield Button(id="artifacts_button", variant="default")
                    yield Button(id="language_button", variant="warning")
                with VerticalScroll(id="intake_view", classes="panel"):
                    yield Static(id="intake_content")
                    yield Static(id="task_label", classes="field_label")
                    yield Input(id="task_input", classes="field_input")
                    yield Static(id="criteria_label", classes="field_label")
                    yield self._build_multiline_widget("criteria_input")
                    yield Static(id="constraints_label", classes="field_label")
                    yield self._build_multiline_widget("constraints_input")
                    yield Static(id="non_goals_label", classes="field_label")
                    yield self._build_multiline_widget("non_goals_input")
                with VerticalScroll(id="activity_view", classes="panel"):
                    yield Static(id="main_content")
                with Horizontal(id="command_bar"):
                    yield Input(id="command_input")
                yield Static(id="command_hint", classes="panel")
            with Vertical(id="right_column"):
                with VerticalScroll(id="inspector_view", classes="panel"):
                    yield Static(id="inspector_content")
        yield Footer()

    def on_mount(self) -> None:
        """Populate the initial layout once the Textual application is ready."""
        self.title = self.t.text("banner_title")
        self.sub_title = _app_text(self.language, "subtitle")
        self.query_one("#activity_view").display = False
        self._set_gate_controls_enabled(False)
        self._set_local_controls_enabled(False)
        self._set_command_enabled(False, _app_text(self.language, "command_placeholder_intake"))
        self._load_intake_defaults()
        self.set_interval(0.12, self._tick_progress)
        self._refresh_all()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Route button presses to the matching local or gate action."""
        button_id = event.button.id or ""
        if button_id == "start_button":
            self._submit_intake()
            return
        if button_id == "language_button":
            self.action_toggle_language()
            return
        if self.current_gate_request is not None and self._is_gate_mode_prompt(self.current_gate_request):
            if button_id == "approve_button":
                self._dispatch_gate_command("/auto-review")
                return
            if button_id == "reject_button":
                self._dispatch_gate_command("/manual-review")
                return
        if self._active_final_recovery_report() is not None:
            if button_id == "approve_button":
                self._dispatch_gate_command("/approve approved from full-screen tui")
                return
            if button_id == "reject_button":
                self._dispatch_gate_command("/reject rejected from full-screen tui")
                return
        if self._has_active_intervention():
            if button_id == "approve_button":
                self._dispatch_intervention_choice("/choose 1")
                return
            if button_id == "reject_button":
                self._dispatch_intervention_choice("/choose 2")
                return
        if button_id == "approve_button":
            self._dispatch_gate_command(_app_text(self.language, "default_approve"))
            return
        if button_id == "reject_button":
            self._dispatch_gate_command(_app_text(self.language, "default_reject"))
            return
        if button_id == "diff_button":
            self._dispatch_gate_command("/diff")
            return
        if button_id == "brief_button":
            self._dispatch_gate_command("/brief")
            return
        if button_id == "status_button":
            self._dispatch_gate_command("/status")
            return
        if button_id == "artifacts_button":
            self._dispatch_gate_command("/artifacts")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Submit gate commands from the bottom command bar when the user presses Enter."""
        if event.input.id != "command_input":
            return
        command = event.value.strip()
        event.input.value = ""
        if command:
            self._dispatch_gate_command(command)

    def action_toggle_language(self) -> None:
        """Switch the current TUI language and re-render all user-facing panels."""
        self.language = "zh" if self.language == "en" else "en"
        self.controller.language = self.language
        self.t = Translator(self.language)
        self._refresh_all()

    def action_command_palette(self) -> None:
        """Open the command palette with a language-specific search placeholder."""
        if self.use_command_palette and not CommandPalette.is_open(self):
            self.push_screen(
                CommandPalette(
                    placeholder=_app_text(self.language, "command_palette_placeholder"),
                    id="--command-palette",
                )
            )

    def action_request_quit(self) -> None:
        """Only allow quitting when the run is idle or already in a terminal summary view."""
        if self.pipeline_running and self.summary_payload is None:
            self.status_message = _app_text(self.language, "status_quit_blocked")
            self._refresh_all()
            return
        self.exit()

    def get_system_commands(self, screen: Screen[Any]) -> Iterable[SystemCommand]:
        """Return Textual system commands, localizing only their display text in Chinese."""
        for command in super().get_system_commands(screen):
            if self.language != "zh":
                yield command
                continue
            title, help_text = _ZH_SYSTEM_COMMANDS.get(
                (command.title, command.help),
                (command.title, command.help),
            )
            yield SystemCommand(title, help_text, command.callback, command.discover)

    def apply_pipeline_event(self, event: dict[str, Any]) -> None:
        """Reduce one pipeline event into TUI state and refresh the rendered panels."""
        self.raw_events.append(event)
        self.raw_events = self.raw_events[-12:]
        event_name = event["event"]
        if event_name == "task_received":
            self.run_context["run_id"] = event["run_id"]
            self.status_message = self.t.text("queued_message", task_input=event["task_input"])
        elif event_name == "intent_confirmed":
            self.run_context["current_attempt_no"] = event["attempt_no"]
            self.stage_states["intent_confirmation"] = "done"
            self.status_message = self.t.text(
                "intent_message",
                intent_version_id=event["intent_version_id"],
                attempt_no=event["attempt_no"],
            )
        elif event_name == "route_selected":
            self.run_context["current_attempt_no"] = event["attempt_no"]
            self.run_context["current_route"] = event["route_target"]
            self.status_message = self.t.text(
                "route_selected_message",
                source_phase=self.t.phase_label(event["source_phase"]),
                route_target=self.t.route_label(event["route_target"]),
            )
        elif event_name == "phase_started":
            self.run_context["current_attempt_no"] = event["attempt_no"]
            self.run_context["current_phase"] = event["phase_name"]
            self._set_stage_state(event["phase_name"], "running")
            self.status_message = self.t.phase_label(event["phase_name"])
        elif event_name == "gate_opened":
            self.run_context["current_phase"] = event["gate_name"]
            self._set_stage_state(event["gate_name"], "waiting")
            self.view_mode = "gate"
            self.status_message = self.t.text(
                "gate_opened_message",
                gate_name=self.t.phase_label(event["gate_name"]),
                attempt_no=event["attempt_no"],
            )
        elif event_name == "gate_closed":
            self._set_stage_state(
                event["gate_name"],
                "done" if event["decision"] != "reject_for_regen" else "failed",
            )
            self.status_message = self.t.text(
                "gate_closed_message",
                gate_name=self.t.phase_label(event["gate_name"]),
                decision=event["decision"],
            )
        elif event_name == "phase_recorded":
            self._set_stage_state(
                event["phase_name"],
                "done" if event["status"] in {"succeeded", "completed", "approved_by_human"} else "failed",
            )
            self.status_message = self.t.phase_label(event["phase_name"])
        elif event_name == "executor_blueprint_ready":
            self.status_message = self._format_event(event)
        elif event_name == "executor_patch_plan_ready":
            self.status_message = self._format_event(event)
        elif event_name == "executor_file_generated":
            self.status_message = self._format_event(event)
        self._refresh_all()

    def open_gate_request(self, request: GateCommandRequest) -> None:
        """Activate one gate request and enable the command bar for operator input."""
        self.current_gate_request = request
        self.view_mode = "gate"
        self.last_answer = None
        self.last_diff = None
        self.last_decision = None
        self.command_busy = False
        self.pipeline_running = True
        self.status_message = _app_text(
            self.language,
            "status_gate_mode" if self._is_gate_mode_prompt(request) else "status_gate",
        )
        self._set_gate_controls_enabled(True)
        self._set_local_controls_enabled(True)
        self._set_command_enabled(
            True,
            _app_text(
                self.language,
                "command_placeholder_gate_mode" if self._is_gate_mode_prompt(request) else "command_placeholder_gate",
            ),
        )
        self._refresh_all()

    def show_summary(self, payload: dict[str, Any], *, internal_error: bool = False) -> None:
        """Display the terminal summary and allow the operator to exit the full-screen TUI."""
        self.summary_payload = payload
        self.internal_error = internal_error
        self.pipeline_running = False
        self.current_gate_request = None
        self.command_busy = False
        self.view_mode = "chain"
        review_surface = self._current_review_surface_from_payload(payload)
        has_actionable_review = review_surface == "final_report" and not internal_error
        self.status_message = _app_text(
            self.language,
            "status_internal_error"
            if internal_error
            else ("status_final_report" if review_surface == "final_report" else "status_summary"),
        )
        self._set_gate_controls_enabled(has_actionable_review)
        self._set_local_controls_enabled(has_actionable_review)
        self._set_command_enabled(
            has_actionable_review,
            _app_text(
                self.language,
                "command_placeholder_final_report"
                if has_actionable_review
                else "command_placeholder_idle",
            ),
        )
        self._refresh_all()

    def force_exit(self) -> None:
        """Terminate the Textual application from an external shutdown request."""
        self.exit()

    def _build_multiline_widget(self, widget_id: str) -> Any:
        """Create either a TextArea or an Input fallback for multi-line intake fields."""
        if TextArea is None:
            return Input(id=widget_id, classes="field_input")
        return TextArea(id=widget_id, classes="field_input")

    def _load_intake_defaults(self) -> None:
        """Seed the intake widgets with CLI-provided defaults so the operator can edit them."""
        self.query_one("#task_input", Input).value = self.intake_defaults.task or ""
        self._set_multiline_text("criteria_input", "\n".join(self.intake_defaults.success_criteria))
        self._set_multiline_text("constraints_input", "\n".join(self.intake_defaults.key_constraints))
        self._set_multiline_text("non_goals_input", "\n".join(self.intake_defaults.explicit_non_goals))

    def _submit_intake(self) -> None:
        """Validate the intake form, switch to the live control-chain view, and launch the pipeline worker."""
        task_goal = self.query_one("#task_input", Input).value.strip()
        success_criteria = self._parse_multiline(self._get_multiline_text("criteria_input"))
        key_constraints = self._parse_multiline(self._get_multiline_text("constraints_input"))
        explicit_non_goals = self._parse_multiline(self._get_multiline_text("non_goals_input"))
        if not task_goal:
            self.status_message = _app_text(self.language, "status_invalid_task")
            self._refresh_all()
            return
        if not success_criteria:
            self.status_message = _app_text(self.language, "status_invalid_criteria")
            self._refresh_all()
            return
        if not key_constraints:
            self.status_message = _app_text(self.language, "status_invalid_constraints")
            self._refresh_all()
            return
        self.pipeline_running = True
        self.view_mode = "chain"
        self.status_message = _app_text(self.language, "status_running")
        self.query_one("#intake_view").display = False
        self.query_one("#activity_view").display = True
        self.query_one("#start_button", Button).disabled = True
        self._set_local_controls_enabled(True)
        self._set_command_enabled(True, _app_text(self.language, "command_placeholder_running"))
        self._refresh_all()
        self.controller.launch_pipeline(
            task_goal,
            {
                "success_criteria": success_criteria,
                "key_constraints": key_constraints,
                "explicit_non_goals": explicit_non_goals,
            },
        )

    def _dispatch_gate_command(self, command: str) -> None:
        """Handle local TUI commands or forward gate commands to the pipeline bridge."""
        if command in {"/status", "/brief", "/history", "/artifacts", "/help"}:
            self._handle_local_command(command)
            return
        if self._active_final_recovery_report() is not None:
            self._dispatch_final_recovery_command(command)
            return
        if command.startswith("/choose"):
            self._dispatch_intervention_choice(command)
            return
        if self.current_gate_request is None:
            self.status_message = _app_text(self.language, "status_no_gate")
            self._refresh_all()
            return
        if self.command_busy:
            self.status_message = _app_text(self.language, "status_busy")
            self._refresh_all()
            return
        self.command_busy = True
        self._set_command_enabled(False, _app_text(self.language, "command_placeholder_gate"))
        worker = threading.Thread(
            target=self._execute_gate_command,
            args=(self.current_gate_request, command),
            daemon=True,
        )
        worker.start()

    def _execute_gate_command(self, request: GateCommandRequest, command: str) -> None:
        """Execute one gate command outside the UI thread and publish the resulting state changes."""
        try:
            result = request.process_input(command)
        except Exception as exc:  # pragma: no cover - manual validation path.
            result = {"answer": f"{_app_text(self.language, 'command_error')}: {exc}"}
        self.call_from_thread(self._apply_gate_command_result, request, command, result)

    def _apply_gate_command_result(self, request: GateCommandRequest, command: str, result: dict[str, Any]) -> None:
        """Reduce one gate-command response into rendered TUI state and finalize terminal decisions."""
        self.command_busy = False
        request.session = result.get("session", request.session)
        self._set_command_enabled(
            True,
            _app_text(
                self.language,
                "command_placeholder_gate_mode" if self._is_gate_mode_prompt(request) else "command_placeholder_gate",
            ),
        )
        if "answer" in result:
            self.last_answer = str(result["answer"])
            self.view_mode = "answer"
        if "diff" in result:
            self.last_diff = str(result["diff"] or self.t.text("no_pending_diff"))
            self.view_mode = "diff"
        decision = result.get("decision")
        if decision is not None:
            self.last_decision = f"{decision.decision} -> {self.t.route_label(str(decision.route_target))}"
            request.result = result
            request.done.set()
            self.current_gate_request = None
            self._set_gate_controls_enabled(False)
            self._set_local_controls_enabled(self.pipeline_running)
            self._set_command_enabled(
                self.pipeline_running,
                _app_text(
                    self.language,
                    "command_placeholder_running" if self.pipeline_running else "command_placeholder_idle",
                ),
            )
            self.view_mode = "chain"
        self.status_message = command
        self._refresh_all()

    def _dispatch_final_recovery_command(self, command: str) -> None:
        """Route one final recovery report command back into PipelineRunner."""
        report = self._active_final_recovery_report()
        if report is None:
            self.status_message = _app_text(self.language, "status_no_intervention")
            self._refresh_all()
            return
        if self.command_busy:
            self.status_message = _app_text(self.language, "status_busy")
            self._refresh_all()
            return
        attempt_no = self._active_review_attempt_no()
        if attempt_no is None:
            self.status_message = _app_text(self.language, "status_no_intervention")
            self._refresh_all()
            return
        self.command_busy = True
        self.pipeline_running = True
        self.summary_payload = None
        self.status_message = _app_text(self.language, "status_updating_final_report")
        self.view_mode = "chain"
        self._set_gate_controls_enabled(False)
        self._set_local_controls_enabled(True)
        self._set_command_enabled(False, _app_text(self.language, "command_placeholder_running"))
        self._refresh_all()
        self.controller.resolve_final_recovery(
            run_id=str(report.get("run_id", self.run_context["run_id"])),
            attempt_no=attempt_no,
            input_text=command,
        )

    def _handle_local_command(self, command: str) -> None:
        """Apply a local, UI-only command without delegating to the pipeline gate handler."""
        if command == "/status":
            self.view_mode = "chain"
        elif command == "/brief" and self.current_gate_request is not None:
            self.view_mode = "gate"
        elif command == "/history":
            self.view_mode = "history"
        elif command == "/artifacts":
            self.view_mode = "artifacts"
        elif command == "/help":
            self.view_mode = "help"
        self.status_message = command
        self._refresh_all()

    def _dispatch_intervention_choice(self, command: str) -> None:
        """Apply one operator-selected intervention option from either buttons or the command bar."""
        briefing = self._active_intervention_briefing()
        if briefing is None:
            self.status_message = _app_text(self.language, "status_no_intervention")
            self._refresh_all()
            return
        if self.command_busy:
            self.status_message = _app_text(self.language, "status_busy")
            self._refresh_all()
            return
        try:
            option_id, review_notes = self._parse_intervention_choice(command, briefing)
        except ValueError as exc:
            self.status_message = str(exc)
            self._refresh_all()
            return
        run_id = str(briefing.get("run_id", self.run_context["run_id"]))
        attempt_no = int(self.summary_payload.get("review_attempt_no") or self.summary_payload.get("current_attempt_no", self.run_context["current_attempt_no"] or 0))
        self.command_busy = True
        self.pipeline_running = True
        self.summary_payload = None
        self.status_message = _app_text(self.language, "status_resolving_intervention")
        self.view_mode = "chain"
        self._set_gate_controls_enabled(False)
        self._set_local_controls_enabled(True)
        self._set_command_enabled(False, _app_text(self.language, "command_placeholder_running"))
        self._refresh_all()
        self.controller.resolve_intervention(
            run_id=run_id,
            attempt_no=attempt_no,
            option_id=option_id,
            review_notes=review_notes,
        )

    def _parse_intervention_choice(self, command: str, briefing: dict[str, Any]) -> tuple[str, str]:
        """Parse `/choose ...` into a stable option id plus review notes."""
        parts = command.split(maxsplit=2)
        if len(parts) < 2:
            raise ValueError(_app_text(self.language, "command_placeholder_intervention"))
        selector = parts[1].strip().lower()
        options = list(briefing.get("options") or [])
        if selector == "recommended":
            option_id = str(briefing.get("recommended_option_id") or "")
            if not option_id:
                raise ValueError(_app_text(self.language, "status_no_intervention"))
        else:
            if not selector.isdigit():
                raise ValueError(_app_text(self.language, "command_placeholder_intervention"))
            option_index = int(selector) - 1
            if option_index < 0 or option_index >= len(options):
                raise ValueError(_app_text(self.language, "command_placeholder_intervention"))
            option_id = str(options[option_index].get("option_id") or "")
        review_notes = parts[2].strip() if len(parts) > 2 else "selected from interactive TUI"
        return option_id, review_notes

    def _set_gate_controls_enabled(self, enabled: bool) -> None:
        """Enable or disable only gate-decision controls that require an active review phase."""
        for button_id in ("approve_button", "reject_button", "diff_button", "brief_button"):
            self.query_one(f"#{button_id}", Button).disabled = not enabled

    def _set_local_controls_enabled(self, enabled: bool) -> None:
        """Enable or disable read-only local controls that stay safe outside human review gates."""
        for button_id in ("status_button", "artifacts_button"):
            self.query_one(f"#{button_id}", Button).disabled = not enabled

    def _set_command_enabled(self, enabled: bool, placeholder: str) -> None:
        """Enable or disable the command bar while updating its current placeholder copy."""
        command_input = self.query_one("#command_input", Input)
        command_input.disabled = not enabled
        command_input.placeholder = placeholder

    def _refresh_all(self) -> None:
        """Re-render every visible panel after a state mutation or language change."""
        self.title = self.t.text("banner_title")
        self.sub_title = _app_text(self.language, "subtitle")
        self._render_brand_panel()
        self._render_session_panel()
        self._render_stage_panel()
        self._render_intake_panel()
        self._render_main_panel()
        self._render_inspector_panel()
        self._render_button_labels()
        self._sync_action_buttons()
        self.query_one("#command_hint", Static).update(self._command_hint_text())

    def _tick_progress(self) -> None:
        """Advance the animated progress banner without blocking the Textual event loop."""
        self.progress_frame = (self.progress_frame + 1) % 48
        if not self._should_render_progress_banner():
            return
        if self.view_mode == "chain":
            self._render_main_panel()

    def _should_render_progress_banner(self) -> bool:
        """Return whether the operator should see a live progress banner instead of a static idle view."""
        return self.pipeline_running and self.current_gate_request is None and self.summary_payload is None

    def _build_progress_banner_lines(self) -> list[str]:
        """Create an animated, dash-based progress banner for long-running model work."""
        label = self._progress_banner_label()
        banner = f"[cyan]-------------- {label} --------------[/cyan]"
        track_width = 46
        block_width = 10
        track: list[str] = []
        for index in range(track_width):
            if any((self.progress_frame + offset) % track_width == index for offset in range(block_width)):
                track.append("=")
            else:
                track.append("-")
        track_line = f"[bright_cyan]{''.join(track)}[/bright_cyan]"
        return [banner, track_line]

    def _progress_banner_label(self) -> str:
        """Return phase-aware progress copy so long implementation work remains visibly active."""
        current_phase = str(self.run_context.get("current_phase", ""))
        if current_phase in {"executor", "implementation_preflight", "executor_harness"}:
            return _app_text(self.language, "progress_banner_generation_label")
        return _app_text(self.language, "progress_banner_label")

    def _render_brand_panel(self) -> None:
        """Render the mascot panel with a stable, monospace full-screen layout."""
        self.query_one("#brand_panel", Static).update(
            Group(
                Text(self.t.text("banner_title"), style="bold"),
                Text(_app_text(self.language, "subtitle")),
                Text(),
                build_mascot_panel(self.language),
            )
        )

    def _render_session_panel(self) -> None:
        """Render session-level context such as workspace paths and current model."""
        lines = [
            f"[bold]{self.t.text('session_context_title')}[/bold]",
            self.t.text("session_backend", backend=self.session_context.backend),
            self.t.text("session_model", model=self.session_context.model),
            self.t.text("session_workspace_root", workspace_root=self.session_context.workspace_root),
            self.t.text("session_canonical_workspace", canonical_workspace=self.session_context.canonical_workspace),
            "",
            self.t.text("run_hud_run_id", run_id=self.run_context["run_id"]),
        ]
        self.query_one("#session_panel", Static).update("\n".join(lines))

    def _render_stage_panel(self) -> None:
        """Render the ordered phase checklist so operators can scan run progress quickly."""
        lines = [f"[bold]{self.t.text('run_hud_stages')}[/bold]"]
        for stage_name in self.STAGE_ORDER:
            state = self.stage_states.get(stage_name, "pending")
            marker = {
                "pending": "[ ]",
                "running": "[>]",
                "waiting": "[?]",
                "done": "[x]",
                "failed": "[!]",
            }.get(state, "[ ]")
            lines.append(f"{marker} {self.t.stage_label(stage_name)}")
        self.query_one("#stage_panel", Static).update("\n".join(lines))

    def _render_status_panel(self) -> None:
        """Render a compact top-level status strip without duplicating the center control-chain window."""
        lines = [
            self.t.text(
                "run_hud_backend_model",
                backend=self.session_context.backend,
                model=self.session_context.model,
            ),
            self.t.text(
                "run_hud_attempt_phase",
                attempt=self.run_context["current_attempt_no"],
                current_phase=self.t.phase_label(str(self.run_context["current_phase"])),
            ),
            self.t.text(
                "run_hud_route",
                route=self.t.route_label(str(self.run_context["current_route"])),
            ),
            f"{'语言' if self.language == 'zh' else 'language'}: {_app_text(self.language, 'language_name')}",
            self.status_message,
        ]
        if self._should_render_progress_banner():
            lines.extend(self._build_progress_banner_lines())
        self.query_one("#status_panel", Static).update("\n".join(lines))

    def _render_intake_panel(self) -> None:
        """Refresh form labels and helper copy for the run-intake section."""
        self.query_one("#intake_content", Static).update(
            f"[bold]{_app_text(self.language, 'intake_title')}[/bold]\n{_app_text(self.language, 'intake_help')}"
        )
        self.query_one("#task_label", Static).update(_app_text(self.language, "task_label"))
        self.query_one("#criteria_label", Static).update(_app_text(self.language, "criteria_label"))
        self.query_one("#constraints_label", Static).update(_app_text(self.language, "constraints_label"))
        self.query_one("#non_goals_label", Static).update(_app_text(self.language, "non_goals_label"))
        self.query_one("#task_input", Input).placeholder = self.t.text("task_goal_description")

    def _render_main_panel(self) -> None:
        """Render the currently selected center-panel view such as the control chain, briefing, or summary."""
        if self.view_mode == "gate" and self.current_gate_request is not None:
            content = self._format_gate_briefing(self.current_gate_request)
        elif self.view_mode == "diff":
            content = self.last_diff or self.t.text("no_pending_diff")
        elif self.view_mode == "answer":
            content = self.last_answer or _app_text(self.language, "inspector_idle")
        elif self.view_mode == "history":
            content = self._format_event_history()
        elif self.view_mode == "artifacts":
            content = self._format_artifact_refs()
        elif self.view_mode == "help":
            content = self._format_help()
        else:
            content = self._format_control_chain()
        self.query_one("#main_content", Static).update(content)

    def _render_inspector_panel(self) -> None:
        """Render auxiliary data such as task snapshot, artifact refs, and gate metadata."""
        lines = [f"[bold]{_app_text(self.language, 'inspector_title')}[/bold]"]
        lines.extend(self._format_task_snapshot_lines())
        lines.append("")
        lines.append(f"[bold]{_app_text(self.language, 'artifact_refs')}[/bold]")
        lines.extend(self._format_artifact_ref_lines())
        if self.last_decision:
            lines.append("")
            lines.append(f"[bold]{self.t.text('gate_decision_title')}[/bold]")
            lines.append(self.last_decision)
        self.query_one("#inspector_content", Static).update("\n".join(lines))

    def _render_events_panel(self) -> None:
        """Render the latest pipeline events in localized, human-readable form."""
        lines = [f"[bold]{_app_text(self.language, 'events_title')}[/bold]"]
        if not self.raw_events:
            lines.append(self.t.text("recent_events_empty"))
        else:
            for index, event in enumerate(self.raw_events[-10:], start=1):
                lines.append(f"{index}. {self._format_event(event)}")
        self.query_one("#events_content", Static).update("\n".join(lines))

    def _render_button_labels(self) -> None:
        """Refresh all action button labels when the operator switches languages."""
        self.query_one("#start_button", Button).label = _app_text(self.language, "start_button")
        self.query_one("#approve_button", Button).label = _app_text(self.language, "approve_button")
        self.query_one("#reject_button", Button).label = _app_text(self.language, "reject_button")
        self.query_one("#diff_button", Button).label = _app_text(self.language, "diff_button")
        self.query_one("#brief_button", Button).label = _app_text(self.language, "brief_button")
        self.query_one("#status_button", Button).label = _app_text(self.language, "status_button")
        self.query_one("#artifacts_button", Button).label = _app_text(self.language, "artifacts_button")
        self.query_one("#language_button", Button).label = _app_text(self.language, "toggle_language")

    def _sync_action_buttons(self) -> None:
        """Reconfigure action buttons when the TUI is showing a repair-approval briefing."""
        approve_button = self.query_one("#approve_button", Button)
        reject_button = self.query_one("#reject_button", Button)
        diff_button = self.query_one("#diff_button", Button)
        brief_button = self.query_one("#brief_button", Button)
        if self.current_gate_request is not None and self._is_gate_mode_prompt(self.current_gate_request):
            approve_button.display = True
            reject_button.display = True
            diff_button.display = False
            brief_button.display = False
            approve_button.label = _app_text(self.language, "auto_review_button")
            reject_button.label = _app_text(self.language, "manual_review_button")
            approve_button.disabled = self.command_busy
            reject_button.disabled = self.command_busy
            return
        if self._active_final_recovery_report() is not None and self.current_gate_request is None:
            approve_button.display = True
            reject_button.display = True
            diff_button.display = False
            brief_button.display = False
            approve_button.label = _app_text(self.language, "approve_button")
            reject_button.label = _app_text(self.language, "reject_button")
            approve_button.disabled = self.command_busy
            reject_button.disabled = self.command_busy
            return
        briefing = self._active_intervention_briefing()
        if briefing is None or self.current_gate_request is not None:
            approve_button.display = True
            reject_button.display = True
            diff_button.display = True
            brief_button.display = True
            return
        options = list(briefing.get("options") or [])
        approve_button.display = len(options) >= 1
        reject_button.display = len(options) >= 2
        diff_button.display = False
        brief_button.display = False
        if len(options) >= 1:
            approve_button.label = f"1. {options[0].get('title', options[0].get('option_id', 'option-1'))}"
            approve_button.disabled = self.command_busy
        if len(options) >= 2:
            reject_button.label = f"2. {options[1].get('title', options[1].get('option_id', 'option-2'))}"
            reject_button.disabled = self.command_busy

    def _command_hint_text(self) -> str:
        """Return the localized command-hint copy for the currently active TUI mode."""
        if self.current_gate_request is not None and self._is_gate_mode_prompt(self.current_gate_request):
            return _app_text(self.language, "command_placeholder_gate_mode")
        if self._active_final_recovery_report() is not None:
            return _app_text(self.language, "command_placeholder_final_report")
        if self._has_active_intervention():
            return _app_text(self.language, "local_help_intervention")
        return _app_text(self.language, "local_help")

    def _current_review_surface(self) -> str:
        """Return the currently active review surface name."""
        return self._current_review_surface_from_payload(self.summary_payload)

    def _current_review_surface_from_payload(self, payload: dict[str, Any] | None) -> str:
        """Return the summary payload's active review surface."""
        if not isinstance(payload, dict):
            return "none"
        return str(payload.get("review_surface") or "none")

    def _active_review_attempt_no(self) -> int | None:
        """Return the exact attempt number bound to the current actionable review surface."""
        if not isinstance(self.summary_payload, dict):
            return None
        value = self.summary_payload.get("review_attempt_no")
        if value is None:
            return None
        return int(value)

    def _active_final_recovery_report(self) -> dict[str, Any] | None:
        """Return the currently actionable final recovery report, if one is open."""
        if self._current_review_surface() != "final_report":
            return None
        if not isinstance(self.summary_payload, dict):
            return None
        report = self.summary_payload.get("final_recovery_report")
        return report if isinstance(report, dict) else None

    def _active_intervention_briefing(self) -> dict[str, Any] | None:
        """Return the currently visible intervention briefing when the terminal summary is actionable."""
        return self._active_intervention_briefing_from_payload(self.summary_payload)

    def _active_intervention_briefing_from_payload(self, payload: dict[str, Any] | None) -> dict[str, Any] | None:
        """Return the intervention briefing payload when the summary represents a repair-approval state."""
        if not isinstance(payload, dict):
            return None
        if payload.get("review_surface") not in {None, "intervention"}:
            return None
        if payload.get("current_task_status") != "human_intervention_required":
            return None
        briefing = payload.get("intervention_briefing")
        if not isinstance(briefing, dict):
            return None
        if not briefing.get("approval_required", True):
            return None
        return briefing

    def _has_active_intervention(self) -> bool:
        """Return whether the TUI is currently waiting for a repair-approval decision."""
        return self._active_intervention_briefing() is not None

    def _is_gate_mode_prompt(self, request: GateCommandRequest) -> bool:
        """Return whether the current gate request is waiting for review-mode selection."""
        return getattr(request.session, "status", "") == "mode_prompt"

    def _format_control_chain(self) -> str:
        """Create the main control-chain window shown between gates and before the final summary."""
        lines = [
            f"[bold]{_app_text(self.language, 'control_chain_title')}[/bold]",
            self.t.text("run_hud_run_id", run_id=self.run_context["run_id"]),
            self.t.text(
                "run_hud_backend_model",
                backend=self.session_context.backend,
                model=self.session_context.model,
            ),
            self.t.text(
                "run_hud_attempt_phase",
                attempt=self.run_context["current_attempt_no"],
                current_phase=self.t.phase_label(str(self.run_context["current_phase"])),
            ),
            self.t.text(
                "run_hud_route",
                route=self.t.route_label(str(self.run_context["current_route"])),
            ),
            f"{_app_text(self.language, 'control_chain_status_label')} {self.status_message}",
        ]
        if self.summary_payload is not None:
            lines.extend(
                [
                    "",
                    self.t.text("run_summary_status", status=self.summary_payload.get("current_task_status", "failed")),
                    self.t.text("run_summary_attempt", attempt=self.summary_payload.get("current_attempt_no", 0)),
                    self.t.text(
                        "run_summary_latest_successful_phase",
                        phase=self.t.phase_label(str(self.summary_payload.get("latest_successful_phase", "intent_confirmation"))),
                    ),
                    self.t.text("run_summary_run_dir", run_dir=self.summary_payload.get("run_dir", "unavailable")),
                ]
            )
            review_surface = self._current_review_surface()
            if review_surface != "none":
                lines.append(f"review_surface: {review_surface}")
                lines.append(f"review_attempt_no: {self.summary_payload.get('review_attempt_no')}")
            intervention = self.summary_payload.get("intervention_briefing") or {}
            if intervention:
                lines.extend(
                    [
                        "",
                        f"issue_type: {intervention.get('issue_type', 'unknown')}",
                        f"recommended_option_id: {intervention.get('recommended_option_id', 'unknown')}",
                        str(intervention.get("diagnosis_summary", "")),
                    ]
                )
                lines.extend(
                    [
                        f"{_app_text(self.language, 'control_chain_approval_required_label')} {intervention.get('approval_required', False)}",
                        f"{_app_text(self.language, 'control_chain_repair_stage_label')} {intervention.get('repair_stage', False)}",
                    ]
                )
                if intervention.get("consecutive_transport_failures"):
                    lines.append(
                        f"{_app_text(self.language, 'control_chain_transport_count_label')} "
                        f"{intervention.get('consecutive_transport_failures')}"
                    )
                if intervention.get("auto_scope_reduction_applied") is not None:
                    lines.append(
                        f"{_app_text(self.language, 'control_chain_auto_scope_label')} "
                        f"{intervention.get('auto_scope_reduction_applied')}"
                    )
                failure_fingerprint = intervention.get("failure_fingerprint")
                if failure_fingerprint:
                    lines.append(
                        f"{_app_text(self.language, 'control_chain_failure_fingerprint_label')} {failure_fingerprint}"
                    )
                failure_path = intervention.get("failure_focus_path")
                if failure_path:
                    lines.append(f"{_app_text(self.language, 'control_chain_failure_path_label')} {failure_path}")
                patch_index = intervention.get("failure_focus_patch_index")
                if patch_index is not None:
                    lines.append(
                        f"{_app_text(self.language, 'control_chain_failure_patch_index_label')} {patch_index}"
                    )
                missing_fields = intervention.get("failure_focus_missing_fields") or []
                if missing_fields:
                    lines.append(
                        f"{_app_text(self.language, 'control_chain_failure_missing_fields_label')} "
                        f"{', '.join(str(item) for item in missing_fields)}"
                    )
                options = list(intervention.get("options") or [])
                if options:
                    lines.extend(["", _app_text(self.language, "control_chain_options_label")])
                    for index, option in enumerate(options, start=1):
                        lines.append(
                            f"  {index}. {option.get('option_id', 'unknown')} -> "
                            f"{option.get('route_target', 'unknown')}: {option.get('title', '')}"
                        )
                        summary = str(option.get("summary", "")).strip()
                        if summary:
                            lines.append(f"     {summary}")
                evidence_refs = list(intervention.get("evidence_refs") or [])
                if evidence_refs:
                    lines.extend(["", _app_text(self.language, "control_chain_evidence_label")])
                    for evidence_ref in evidence_refs[:6]:
                        lines.append(f"  - {evidence_ref}")
            final_recovery_report = self.summary_payload.get("final_recovery_report") or {}
            if final_recovery_report:
                lines.extend(
                    [
                        "",
                        "[bold]Final Recovery Report[/bold]",
                        f"source_phase: {final_recovery_report.get('source_phase', 'unknown')}",
                        f"recommended_route_target: {final_recovery_report.get('recommended_route_target', 'unknown')}",
                        f"stop_reason: {final_recovery_report.get('stop_reason', '')}",
                        str(final_recovery_report.get("diagnosis_summary", "")),
                        str(final_recovery_report.get("recommended_change_request", "")),
                    ]
                )
            elif self.summary_payload.get("internal_error"):
                lines.extend(
                    [
                        "",
                        str(self.summary_payload.get("internal_error", "")),
                        str(self.summary_payload.get("traceback", "")),
                    ]
                )
        if self.last_decision:
            lines.extend(["", f"last_decision: {self.last_decision}"])
        if self.last_diff:
            diff_preview = "\n".join(str(self.last_diff).splitlines()[:8])
            lines.extend(["", "last_diff_preview:", diff_preview])
        if self._should_render_progress_banner():
            lines.extend(["", *self._build_progress_banner_lines()])
        lines.extend(["", _app_text(self.language, "control_chain_recent_events_label")])
        if self.raw_events:
            lines.extend(
                f"  {index}. {self._format_event(event)}"
                for index, event in enumerate(self.raw_events[-8:], start=1)
            )
        else:
            lines.append(f"  {self.t.text('recent_events_empty')}")
        return "\n".join(lines)

    def _format_gate_briefing(self, request: GateCommandRequest) -> str:
        """Create the detailed main-panel view for the active human gate."""
        briefing = request.briefing
        lines = [
            f"[bold]{_app_text(self.language, 'gate_title')}[/bold]",
            f"{self.t.phase_label(request.gate_name)} | attempt {request.attempt_no}",
            "",
            self.t.text("briefing_where_are_we", value=briefing.where_are_we),
            self.t.text("briefing_what_is_this", value=briefing.what_is_this),
            self.t.text("briefing_artifact_ref", value=briefing.artifact_ref),
            "",
            f"{_app_text(self.language, 'briefing_proposal_summary_label')} {briefing.proposal_summary}",
            "",
            _app_text(self.language, "briefing_proposal_highlights_label"),
            *([f"  - {item}" for item in briefing.proposal_highlights] or [self.t.text("none_marker")]),
            "",
            self.t.text("briefing_what_to_check"),
            *[f"  - {item}" for item in briefing.what_to_check],
            "",
            _app_text(self.language, "briefing_tradeoff_notes_label"),
            *([f"  - {item}" for item in briefing.tradeoff_notes] or [self.t.text("none_marker")]),
            "",
            self.t.text("briefing_recommended_inquiries"),
            *[f"  - {item}" for item in briefing.recommended_inquiries],
            "",
            self.t.text("briefing_risk_flags"),
            *([f"  - {item}" for item in briefing.risk_flags] or [self.t.text("none_marker")]),
            "",
            self.t.text("briefing_what_happens_next", value=self.t.route_label(briefing.what_happens_next)),
            f"{_app_text(self.language, 'briefing_next_action_summary_label')} {briefing.next_action_summary}",
            "",
            self.t.text("briefing_supported_commands", value=", ".join(request.session.supported_commands)),
            _app_text(self.language, "local_help"),
        ]
        if self._is_gate_mode_prompt(request):
            lines.extend(
                [
                    "",
                    "review_modes:",
                    f"  - {_app_text(self.language, 'auto_review_button')}: /auto-review",
                    f"  - {_app_text(self.language, 'manual_review_button')}: /manual-review",
                ]
            )
        return "\n".join(lines)

    def _format_summary(self, payload: dict[str, Any]) -> str:
        """Create the terminal summary view rendered after the pipeline reaches a terminal state."""
        route_history = payload.get("route_history", [])
        artifact_paths = payload.get("artifact_paths", {})
        token_consumption = payload.get("total_token_consumption", {})
        lines = [
            f"[bold]{_app_text(self.language, 'summary_title')}[/bold]",
            self.t.text("run_hud_run_id", run_id=payload.get("run_id", "unavailable")),
            self.t.text("run_summary_status", status=payload.get("current_task_status", "failed")),
            self.t.text("run_summary_attempt", attempt=payload.get("current_attempt_no", 0)),
            self.t.text(
                "run_summary_latest_successful_phase",
                phase=self.t.phase_label(str(payload.get("latest_successful_phase", "intent_confirmation"))),
            ),
            self.t.text("run_summary_run_dir", run_dir=payload.get("run_dir", "unavailable")),
        ]
        if payload.get("internal_error"):
            lines.extend(["", payload["internal_error"], "", payload.get("traceback", "")])
            return "\n".join(lines)
        if route_history:
            lines.append("")
            lines.append(self.t.text("run_summary_route_history"))
            lines.extend(
                f"  - attempt {item['attempt_no']}: {self.t.phase_label(item['source_phase'])} -> {self.t.route_label(item['route_target'])}"
                for item in route_history
            )
        if token_consumption:
            lines.append("")
            lines.append(self.t.text("run_summary_token_consumption"))
            lines.extend(f"  - {role}: {count}" for role, count in sorted(token_consumption.items()))
        if artifact_paths:
            lines.append("")
            lines.append(self.t.text("run_summary_artifacts"))
            lines.extend(f"  - {name}: {value}" for name, value in sorted(artifact_paths.items()) if value)
        review_surface = payload.get("review_surface")
        if review_surface and review_surface != "none":
            lines.extend(
                [
                    "",
                    f"review_surface: {review_surface}",
                    f"review_attempt_no: {payload.get('review_attempt_no')}",
                ]
            )
        intervention = payload.get("intervention_briefing")
        if intervention:
            lines.extend(
                [
                    "",
                    "[bold]Intervention Briefing[/bold]",
                    f"issue_type: {intervention.get('issue_type')}",
                    f"recommended_option_id: {intervention.get('recommended_option_id')}",
                    str(intervention.get("diagnosis_summary", "")),
                ]
            )
            for option in intervention.get("options", []):
                lines.append(
                    f"  - {option['option_id']} -> {option['route_target']}: {option['title']}"
                )
                lines.append(f"    {option['summary']}")
        resolution = payload.get("resolution_decision")
        if resolution:
            lines.extend(
                [
                    "",
                    "[bold]Resolution Decision[/bold]",
                    f"option_id: {resolution.get('option_id')}",
                    f"route_target: {resolution.get('route_target')}",
                    f"selected_by: {resolution.get('selected_by')}",
                ]
            )
        final_recovery = payload.get("final_recovery_report")
        if final_recovery:
            lines.extend(
                [
                    "",
                    "[bold]Final Recovery Report[/bold]",
                    f"source_phase: {final_recovery.get('source_phase')}",
                    f"recommended_route_target: {final_recovery.get('recommended_route_target')}",
                    f"stop_reason: {final_recovery.get('stop_reason')}",
                    str(final_recovery.get("recommended_change_request", "")),
                ]
            )
        promoted_skills = payload.get("promoted_skills", [])
        if promoted_skills:
            lines.append("")
            lines.append("[bold]Promoted Skills[/bold]")
            lines.extend(
                f"  - {skill['skill_id']}: {skill['title']}"
                for skill in promoted_skills
            )
        return "\n".join(lines)

    def _format_help(self) -> str:
        """Create the local help panel for UI-level commands and gate shortcuts."""
        lines = [
            f"[bold]{self.t.text('gate_help_title')}[/bold]",
            self.t.text("gate_help_line_1"),
        ]
        if self.current_gate_request is not None:
            lines.extend(f"  - {command}" for command in self.current_gate_request.session.supported_commands)
        lines.extend(
            [
                _app_text(self.language, "local_help"),
                self.t.text("gate_help_natural_language"),
            ]
        )
        return "\n".join(lines)

    def _format_event_history(self) -> str:
        """Create the detailed event-history view from the most recent pipeline events."""
        lines = [f"[bold]{_app_text(self.language, 'recent_events')}[/bold]"]
        if not self.raw_events:
            lines.append(self.t.text("recent_events_empty"))
            return "\n".join(lines)
        lines.extend(f"{index}. {self._format_event(event)}" for index, event in enumerate(self.raw_events, start=1))
        return "\n".join(lines)

    def _format_artifact_refs(self) -> str:
        """Create the artifact-reference view exposed from the current gate session or summary."""
        lines = [f"[bold]{_app_text(self.language, 'artifact_refs')}[/bold]"]
        lines.extend(self._format_artifact_ref_lines())
        return "\n".join(lines)

    def _format_task_snapshot_lines(self) -> list[str]:
        """Return the current task snapshot so both sidebars and summaries stay consistent."""
        lines = [f"[bold]{_app_text(self.language, 'task_snapshot')}[/bold]"]
        task_goal = self.query_one("#task_input", Input).value.strip()
        lines.append(self.t.text("task_goal_line", task_goal=task_goal or self.t.text("pending_marker")))
        for label, widget_id in (
            (self.t.text("success_criteria_label"), "criteria_input"),
            (self.t.text("key_constraints_label"), "constraints_input"),
            (self.t.text("explicit_non_goals_label"), "non_goals_input"),
        ):
            lines.append(label)
            items = self._parse_multiline(self._get_multiline_text(widget_id))
            lines.extend([f"  - {item}" for item in items] or [self.t.text("none_marker")])
        return lines

    def _format_artifact_ref_lines(self) -> list[str]:
        """Return artifact-reference lines from the active gate or terminal summary payload."""
        if self.current_gate_request is not None:
            request = self.current_gate_request
            return [
                self.t.text("known_artifacts_briefing_ref", briefing_ref=request.session.briefing_ref),
                self.t.text("known_artifacts_artifact_ref", artifact_ref=request.briefing.artifact_ref),
                self.t.text(
                    "known_artifacts_pending_diff",
                    pending_diff_ref=request.session.pending_diff_ref or self.t.text("inline_none"),
                ),
                self.t.text(
                    "known_artifacts_last_response",
                    last_agent_response_ref=request.session.last_agent_response_ref or self.t.text("inline_none"),
                ),
            ]
        if self.summary_payload is not None:
            artifact_paths = self.summary_payload.get("artifact_paths", {})
            return [f"{name}: {value}" for name, value in sorted(artifact_paths.items()) if value] or [self.t.text("no_artifacts")]
        return [_app_text(self.language, "inspector_idle")]

    def _format_event(self, event: dict[str, Any]) -> str:
        """Convert one raw pipeline event into localized activity-feed text."""
        event_name = event["event"]
        if event_name == "task_received":
            return self.t.text("queued_message", task_input=event["task_input"])
        if event_name == "intent_confirmed":
            return self.t.text(
                "intent_message",
                intent_version_id=event["intent_version_id"],
                attempt_no=event["attempt_no"],
            )
        if event_name == "route_selected":
            return self.t.text(
                "route_selected_message",
                source_phase=self.t.phase_label(event["source_phase"]),
                route_target=self.t.route_label(event["route_target"]),
            )
        if event_name == "phase_started":
            return self.t.phase_label(event["phase_name"])
        if event_name == "gate_opened":
            return self.t.text(
                "gate_opened_message",
                gate_name=self.t.phase_label(event["gate_name"]),
                attempt_no=event["attempt_no"],
            )
        if event_name == "gate_closed":
            return self.t.text(
                "gate_closed_message",
                gate_name=self.t.phase_label(event["gate_name"]),
                decision=event["decision"],
            )
        if event_name == "phase_recorded":
            return f"{self.t.phase_label(event['phase_name'])} -> {event['status']}"
        if event_name == "executor_blueprint_ready":
            plan_count = int(event.get("file_plan_count", 0))
            if self.language == "zh":
                return f"Executor 蓝图已生成，共 {plan_count} 个文件计划"
            return f"Executor blueprint ready with {plan_count} file plans"
        if event_name == "executor_patch_plan_ready":
            path = event.get("path", "unknown")
            patch_count = int(event.get("patch_count", 0))
            if self.language == "zh":
                return f"Patch 计划已生成：{path}（{patch_count} 个 patch）"
            return f"Patch plan ready: {path} ({patch_count} patch(es))"
        if event_name == "executor_file_generated":
            path = event.get("path", "unknown")
            attempts = int(event.get("generation_attempts", 0))
            issue_count = int(event.get("issue_count", 0))
            if self.language == "zh":
                return f"文件已生成：{path}（尝试 {attempts} 次，剩余问题 {issue_count}）"
            return f"Generated file: {path} ({attempts} attempt(s), {issue_count} remaining issue(s))"
        return json.dumps(event, ensure_ascii=False)

    def _set_stage_state(self, stage_name: str, state: str) -> None:
        """Update one stage-state marker used by the sidebar progress checklist."""
        if stage_name in self.stage_states:
            self.stage_states[stage_name] = state

    def _parse_multiline(self, text: str) -> list[str]:
        """Parse one multi-line or semicolon-separated field into a clean list of values."""
        if TextArea is None:
            return [item.strip() for item in text.split(";") if item.strip()]
        return [item.strip() for item in text.splitlines() if item.strip()]

    def _get_multiline_text(self, widget_id: str) -> str:
        """Read text from either a TextArea or an Input fallback widget."""
        if TextArea is None:
            return self.query_one(f"#{widget_id}", Input).value
        widget = self.query_one(f"#{widget_id}")
        return str(getattr(widget, "text", ""))

    def _set_multiline_text(self, widget_id: str, value: str) -> None:
        """Write text into either a TextArea or an Input fallback widget."""
        if TextArea is None:
            self.query_one(f"#{widget_id}", Input).value = value.replace("\n", "; ")
            return
        widget = self.query_one(f"#{widget_id}")
        loader = getattr(widget, "load_text", None)
        if callable(loader):
            loader(value)
            return
        setattr(widget, "text", value)
