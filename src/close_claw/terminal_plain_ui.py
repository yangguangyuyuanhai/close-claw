"""Interactive terminal interface for manually testing the close_claw control system.

This module is a presentation layer only:

- It renders run progress and gate briefings for humans.
- It collects task input and interactive gate commands.
- It does not own routing, artifact persistence, or agent logic.

Keeping the UI here prevents the CLI, pipeline, and control plane from turning into
mixed presentation/business-logic classes.
"""

from __future__ import annotations

import re
import shutil
import textwrap
from typing import Any, Callable, TextIO

from .localization import Translator
from .mascot_logo import build_mascot_ansi_lines


class PlainTerminalUI:
    """Line-oriented terminal presentation layer used for tests and non-TTY fallbacks."""

    ANSI_PATTERN = re.compile(r"\x1b\[[0-9;]*m")
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    BLUE = "\033[38;5;39m"
    CYAN = "\033[38;5;51m"
    GREEN = "\033[38;5;42m"
    YELLOW = "\033[38;5;220m"
    RED = "\033[38;5;203m"
    MAGENTA = "\033[38;5;207m"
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
        language: str = "en",
        input_func: Callable[[str], str] = input,
        output: TextIO | None = None,
    ) -> None:
        """Bind the UI to input/output call sites and a display language."""
        self.language = language
        self.t = Translator(language)
        self.input_func = input_func
        self.output = output
        self._banner_rendered = False
        self._stage_states = {stage: "pending" for stage in self.STAGE_ORDER}
        self._run_context: dict[str, Any] = {}
        self._event_history: list[str] = []

    def configure_session(
        self,
        *,
        workspace_root: str,
        canonical_workspace: str,
        backend: str,
        model: str | None,
    ) -> None:
        """Store and render the high-level session context before the run starts."""
        self._run_context = {
            "workspace_root": workspace_root,
            "canonical_workspace": canonical_workspace,
            "backend": backend,
            "model": model or "stub",
        }
        self.render_banner()
        self._render_panel(
            self.t.text("session_context_title"),
            [
                self.t.text("session_backend", backend=backend),
                self.t.text("session_model", model=model or "stub"),
                self.t.text("session_workspace_root", workspace_root=workspace_root),
                self.t.text("session_canonical_workspace", canonical_workspace=canonical_workspace),
            ],
            tone="muted",
        )

    def collect_task_spec(
        self,
        *,
        task: str | None,
        success_criteria: list[str],
        key_constraints: list[str],
        explicit_non_goals: list[str],
    ) -> tuple[str, dict[str, Any]]:
        """Collect the task goal and task fields interactively when the CLI omitted them."""
        self.render_banner()
        task_goal = task or self._prompt_text(
            self.t.text("task_goal_title"),
            self.t.text("task_goal_description"),
            required=True,
        )
        criteria = success_criteria or self._prompt_list(
            self.t.text("success_criteria_title"),
            self.t.text("success_criteria_description"),
            required=True,
        )
        constraints = key_constraints or self._prompt_list(
            self.t.text("key_constraints_title"),
            self.t.text("key_constraints_description"),
            required=True,
        )
        non_goals = explicit_non_goals or self._prompt_list(
            self.t.text("explicit_non_goals_title"),
            self.t.text("explicit_non_goals_description"),
            required=False,
        )
        self._render_panel(
            self.t.text("task_locked_title"),
            [
                self.t.text("task_goal_line", task_goal=task_goal),
                self.t.text("success_criteria_label"),
                *[f"  - {item}" for item in criteria],
                self.t.text("key_constraints_label"),
                *[f"  - {item}" for item in constraints],
                self.t.text("explicit_non_goals_label"),
                *([f"  - {item}" for item in non_goals] or [self.t.text("none_marker")]),
            ],
            tone="accent",
        )
        return task_goal, {
            "success_criteria": criteria,
            "key_constraints": constraints,
            "explicit_non_goals": non_goals,
        }

    def render_banner(self) -> None:
        """Render the terminal UI banner once at the beginning of an interactive session."""
        if self._banner_rendered:
            return
        self._write()
        self._render_panel(
            self.t.text("banner_title"),
            [
                self.t.text("banner_line_1"),
                self.t.text("banner_line_2"),
                self.t.text("banner_line_3"),
            ],
            tone="accent",
        )
        self._render_ascii_panel(
            self.t.text("mascot_title"),
            build_mascot_ansi_lines(self.language),
            tone="accent",
            content_tone="info",
            preserve_ansi=True,
        )
        self._banner_rendered = True

    def handle_event(self, event: dict[str, Any]) -> None:
        """Render one pipeline event emitted by the orchestration layer."""
        event_name = event["event"]
        if event_name == "task_received":
            self._run_context["run_id"] = event["run_id"]
            self._remember_event(self.t.text("queued_message", task_input=event["task_input"]))
            self._render_status("queued", self.t.text("queued_message", task_input=event["task_input"]), tone="info")
            self._render_dashboard()
            return
        if event_name == "intent_confirmed":
            self._run_context["current_attempt_no"] = event["attempt_no"]
            self._update_stage_state("intent_confirmation", "done")
            self._remember_event(
                self.t.text(
                    "intent_message",
                    intent_version_id=event["intent_version_id"],
                    attempt_no=event["attempt_no"],
                )
            )
            self._render_status(
                "intent",
                self.t.text(
                    "intent_message",
                    intent_version_id=event["intent_version_id"],
                    attempt_no=event["attempt_no"],
                ),
                tone="accent",
            )
            self._render_dashboard()
            return
        if event_name == "route_selected":
            self._run_context["current_attempt_no"] = event["attempt_no"]
            self._run_context["current_route"] = event["route_target"]
            self._remember_event(
                self.t.text(
                    "route_selected_message",
                    source_phase=self.t.phase_label(event["source_phase"]),
                    route_target=self.t.route_label(event["route_target"]),
                )
            )
            self._render_dashboard(compact=True)
            return
        if event_name == "phase_started":
            self._run_context["current_attempt_no"] = event["attempt_no"]
            self._run_context["current_phase"] = event["phase_name"]
            self._update_stage_state(event["phase_name"], "running")
            self._remember_event(self.t.phase_label(event["phase_name"]))
            self._render_status("start", self.t.phase_label(event["phase_name"]), tone="muted")
            self._render_dashboard(compact=True)
            return
        if event_name == "gate_opened":
            self._update_stage_state(event["gate_name"], "waiting")
            self._run_context["current_phase"] = event["gate_name"]
            self._remember_event(
                self.t.text("gate_opened_message", gate_name=self.t.phase_label(event["gate_name"]), attempt_no=event["attempt_no"])
            )
            self._render_status(
                "gate",
                self.t.text("gate_opened_message", gate_name=self.t.phase_label(event["gate_name"]), attempt_no=event["attempt_no"]),
                tone="warning",
            )
            self._render_dashboard()
            return
        if event_name == "gate_closed":
            self._update_stage_state(
                event["gate_name"],
                "done" if event["decision"] != "reject_for_regen" else "failed",
            )
            self._remember_event(
                self.t.text("gate_closed_message", gate_name=self.t.phase_label(event["gate_name"]), decision=event["decision"])
            )
            self._render_status(
                "gate",
                self.t.text("gate_closed_message", gate_name=self.t.phase_label(event["gate_name"]), decision=event["decision"]),
                tone="success" if event["decision"] != "reject_for_regen" else "warning",
            )
            self._render_dashboard()
            return
        if event_name == "phase_recorded":
            tone = "success"
            if event["status"] in {"failed", "rejected_by_human"}:
                tone = "warning"
            if event["status"] in {"human_intervention_required", "dead_lettered"}:
                tone = "error"
            self._update_stage_state(
                event["phase_name"],
                "done" if event["status"] in {"succeeded", "completed", "approved_by_human"} else "failed",
            )
            detail = self.t.phase_label(event["phase_name"])
            if event.get("failure_attribution"):
                detail = f"{detail} ({event['failure_attribution']})"
            self._remember_event(f"{detail} -> {event['status']}")
            self._render_status(event["status"], detail, tone=tone)
            self._render_dashboard(compact=True)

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
        """Drive one human gate interactively until Steward returns a terminal decision."""
        self._render_gate_briefing(run_id, attempt_no, gate_name, briefing, session)
        while True:
            command = self.input_func(f"{gate_name}> ").strip()
            if not command:
                continue
            if command == "/help":
                self._render_gate_help(session.supported_commands)
                continue
            if command == "/status":
                self._render_dashboard()
                continue
            if command == "/brief":
                self._render_gate_briefing(run_id, attempt_no, gate_name, briefing, session)
                continue
            if command == "/history":
                self._render_event_history()
                continue
            if command == "/artifacts":
                self._render_artifacts_panel(briefing, session)
                continue
            result = process_input(command)
            session = result.get("session", session)
            if "answer" in result:
                self._render_panel(self.t.text("agent_answer_title"), [result["answer"]], tone="info")
            if "diff" in result:
                self._render_diff_panel(result["diff"] or self.t.text("no_pending_diff"))
            decision = result.get("decision")
            if decision is None:
                continue
            self._render_panel(
                self.t.text("gate_decision_title"),
                [
                    self.t.text("gate_decision_decision", decision=decision.decision),
                    self.t.text("gate_decision_route_target", route_target=self.t.route_label(str(decision.route_target))),
                    self.t.text("gate_decision_review_notes", review_notes=decision.review_notes),
                ],
                tone="success" if decision.decision != "reject_for_regen" else "warning",
            )
            return result

    def render_summary(self, payload: dict[str, Any]) -> None:
        """Render the final run summary in a compact but human-scannable layout."""
        route_history = payload.get("route_history", [])
        route_lines = [
            f"attempt {item['attempt_no']}: {self.t.phase_label(item['source_phase'])} -> {self.t.route_label(item['route_target'])}"
            for item in route_history
        ] or [self.t.text("attempt_flow_unavailable")]
        token_lines = [
            f"{role}: {count}"
            for role, count in sorted(payload.get("total_token_consumption", {}).items())
        ] or [self.t.text("no_token_data")]
        artifact_lines = [
            f"{name}: {value}"
            for name, value in sorted(payload.get("artifact_paths", {}).items())
            if value
        ] or [self.t.text("no_artifacts")]
        checklist_lines = []
        validator_report = payload.get("validator_report") or {}
        for item in validator_report.get("checklist_results", []):
            marker = "PASS" if item.get("passed") else "FAIL"
            checklist_lines.append(f"{marker} {item.get('item_id')}: {item.get('reasoning')}")
        promotion_report = payload.get("promotion_report") or {}
        planned_changes = promotion_report.get("dry_run_result", {}).get("planned_changes", [])
        self._render_panel(
            self.t.text("run_summary_title"),
            [
                self.t.text("run_hud_run_id", run_id=payload["run_id"]),
                self.t.text("run_summary_status", status=payload["current_task_status"]),
                self.t.text("run_summary_attempt", attempt=payload["current_attempt_no"]),
                self.t.text("run_summary_latest_successful_phase", phase=self.t.phase_label(str(payload["latest_successful_phase"]))),
                self.t.text("run_summary_run_dir", run_dir=payload["run_dir"]),
                self.t.text("run_summary_route_history"),
                *[f"  - {line}" for line in route_lines],
                self.t.text("run_summary_token_consumption"),
                *[f"  - {line}" for line in token_lines],
                self.t.text("run_summary_artifacts"),
                *[f"  - {line}" for line in artifact_lines],
                self.t.text("run_summary_validator_checklist"),
                *([f"  - {line}" for line in checklist_lines] or [f"  - {self.t.text('checklist_none')}"]),
                self.t.text("run_summary_planned_changes"),
                *([f"  - {line}" for line in planned_changes] or [f"  - {self.t.text('checklist_none')}"]),
            ],
            tone="accent",
        )

    def _prompt_text(self, title: str, description: str, *, required: bool) -> str:
        """Prompt for one text field, optionally requiring a non-empty response."""
        self._render_panel(title, [description], tone="info")
        while True:
            value = self.input_func(f"{title}> ").strip()
            if value or not required:
                return value
            self._render_status("input", self.t.text("input_required_message", title=title), tone="warning")

    def _prompt_list(self, title: str, description: str, *, required: bool) -> list[str]:
        """Prompt for a list field by collecting one item per line until blank input."""
        self._render_panel(title, [description], tone="info")
        items: list[str] = []
        while True:
            value = self.input_func(f"{title} item> ").strip()
            if not value:
                if items or not required:
                    return items
                self._render_status("input", self.t.text("list_required_message", title=title), tone="warning")
                continue
            items.append(value)

    def _render_gate_briefing(
        self,
        run_id: str,
        attempt_no: int,
        gate_name: str,
        briefing: Any,
        session: Any,
    ) -> None:
        """Render the GatekeeperBriefing and available commands for one interactive gate."""
        self._render_panel(
            f"{self.t.phase_label(gate_name)} | attempt {attempt_no}",
            [
                self.t.text("run_hud_run_id", run_id=run_id),
                self.t.text("briefing_where_are_we", value=briefing.where_are_we),
                self.t.text("briefing_what_is_this", value=briefing.what_is_this),
                self.t.text("briefing_artifact_ref", value=briefing.artifact_ref),
                self.t.text("briefing_what_to_check"),
                *[f"  - {item}" for item in briefing.what_to_check],
                self.t.text("briefing_recommended_inquiries"),
                *[f"  - {item}" for item in briefing.recommended_inquiries],
                self.t.text("briefing_risk_flags"),
                *([f"  - {item}" for item in briefing.risk_flags] or [self.t.text("none_marker")]),
                self.t.text("briefing_what_happens_next", value=self.t.route_label(briefing.what_happens_next)),
                self.t.text("briefing_supported_commands", value=", ".join(session.supported_commands)),
                self.t.text("briefing_local_commands"),
            ],
            tone="warning",
        )

    def _render_gate_help(self, supported_commands: list[str]) -> None:
        """Render the supported gate command help block."""
        self._render_panel(
            self.t.text("gate_help_title"),
            [
                self.t.text("gate_help_line_1"),
                *[f"  - {command}" for command in supported_commands],
                self.t.text("gate_help_local_commands"),
                "  - /status",
                "  - /brief",
                "  - /history",
                "  - /artifacts",
                self.t.text("gate_help_natural_language"),
            ],
            tone="info",
        )

    def _render_dashboard(self, *, compact: bool = False) -> None:
        """Render the current run HUD with stage states and session context."""
        if not self._run_context:
            return
        stage_lines = [self._format_stage_line(stage) for stage in self.STAGE_ORDER]
        lines = [
            self.t.text("run_hud_run_id", run_id=self._run_context.get("run_id", self.t.text("pending_marker"))),
            self.t.text(
                "run_hud_backend_model",
                backend=self._run_context.get("backend", self.t.text("unknown_marker")),
                model=self._run_context.get("model", self.t.text("unknown_marker")),
            ),
            self.t.text(
                "run_hud_attempt_phase",
                attempt=self._run_context.get("current_attempt_no", 0),
                current_phase=self.t.phase_label(str(self._run_context.get("current_phase", self.t.text("idle_marker")))),
            ),
            self.t.text(
                "run_hud_route",
                route=self.t.route_label(str(self._run_context.get("current_route", self.t.text("not_selected_marker")))),
            ),
            self.t.text("run_hud_stages"),
            *[f"  - {line}" for line in stage_lines],
        ]
        if not compact:
            lines.extend(
                [
                    self.t.text(
                        "run_hud_workspace_root",
                        workspace_root=self._run_context.get("workspace_root", self.t.text("unknown_marker")),
                    ),
                    self.t.text(
                        "run_hud_canonical_workspace",
                        canonical_workspace=self._run_context.get("canonical_workspace", self.t.text("unknown_marker")),
                    ),
                ]
            )
        self._render_panel(self.t.text("run_hud_title"), lines, tone="muted")

    def _format_stage_line(self, stage_name: str) -> str:
        """Render one stage state into a compact status string for the HUD."""
        state = self._stage_states.get(stage_name, "pending")
        marker = {
            "pending": "[ ]",
            "running": "[>]",
            "waiting": "[?]",
            "done": "[x]",
            "failed": "[!]",
        }.get(state, "[ ]")
        return f"{marker} {self.t.stage_label(stage_name)}"

    def _update_stage_state(self, stage_name: str, state: str) -> None:
        """Update the current stage-state map used by the HUD."""
        if stage_name not in self._stage_states:
            return
        self._stage_states[stage_name] = state

    def _remember_event(self, message: str) -> None:
        """Append one short event string to the local UI history buffer."""
        self._event_history.append(message)
        self._event_history = self._event_history[-8:]

    def _render_event_history(self) -> None:
        """Render the most recent UI event history entries."""
        self._render_panel(
            self.t.text("recent_events_title"),
            [f"{index + 1}. {item}" for index, item in enumerate(self._event_history)] or [self.t.text("recent_events_empty")],
            tone="info",
        )

    def _render_artifacts_panel(self, briefing: Any, session: Any) -> None:
        """Render the key artifact references currently visible in the gate session."""
        self._render_panel(
            self.t.text("known_artifacts_title"),
            [
                self.t.text("known_artifacts_briefing_ref", briefing_ref=session.briefing_ref),
                self.t.text("known_artifacts_artifact_ref", artifact_ref=briefing.artifact_ref),
                self.t.text(
                    "known_artifacts_pending_diff",
                    pending_diff_ref=session.pending_diff_ref or self.t.text("inline_none"),
                ),
                self.t.text(
                    "known_artifacts_last_response",
                    last_agent_response_ref=session.last_agent_response_ref or self.t.text("inline_none"),
                ),
            ],
            tone="muted",
        )

    def _render_diff_panel(self, diff_text: str) -> None:
        """Render a colorized diff block that is easier to inspect in the terminal."""
        lines = diff_text.splitlines() or ["no pending diff"]
        width = max(72, min(110, shutil.get_terminal_size((100, 24)).columns))
        inner_width = width - 4
        border = "+" + "-" * (width - 2) + "+"
        self._write(f"{self.YELLOW}{border}{self.RESET}")
        self._write(
            f"{self.YELLOW}| {self.BOLD}{self.t.text('working_diff_title')[:inner_width]:<{inner_width}}{self.RESET}{self.YELLOW} |{self.RESET}"
        )
        self._write(f"{self.YELLOW}|{'-' * (width - 2)}|{self.RESET}")
        for raw_line in lines:
            color = self.YELLOW
            if raw_line.startswith("+") and not raw_line.startswith("+++"):
                color = self.GREEN
            elif raw_line.startswith("-") and not raw_line.startswith("---"):
                color = self.RED
            wrapped = textwrap.wrap(raw_line, width=inner_width) or [""]
            for line in wrapped:
                self._write(f"{color}| {line[:inner_width]:<{inner_width}} |{self.RESET}")
        self._write(f"{self.YELLOW}{border}{self.RESET}")

    def _render_panel(self, title: str, lines: list[str], *, tone: str) -> None:
        """Render a framed text panel using ANSI colors and terminal-width-aware wrapping."""
        color = self._color_for(tone)
        width = max(72, min(110, shutil.get_terminal_size((100, 24)).columns))
        inner_width = width - 4
        wrapped: list[str] = []
        for line in lines:
            if line == "":
                wrapped.append("")
                continue
            wrapped.extend(textwrap.wrap(line, width=inner_width) or [""])
        border = "+" + "-" * (width - 2) + "+"
        self._write(f"{color}{border}{self.RESET}")
        self._write(f"{color}| {self.BOLD}{title[:inner_width]:<{inner_width}}{self.RESET}{color} |{self.RESET}")
        self._write(f"{color}|{'-' * (width - 2)}|{self.RESET}")
        for line in wrapped:
            self._write(f"{color}| {line[:inner_width]:<{inner_width}} |{self.RESET}")
        self._write(f"{color}{border}{self.RESET}")

    def _render_ascii_panel(
        self,
        title: str,
        lines: list[str],
        *,
        tone: str,
        content_tone: str | None = None,
        preserve_ansi: bool = False,
    ) -> None:
        """Render a framed panel without wrapping so ASCII art stays visually intact.

        `preserve_ansi` exists specifically for pre-colored mascot/logo lines. It
        avoids slicing ANSI escape sequences while keeping the border rendering
        behavior unchanged for plain ASCII callers.
        """
        color = self._color_for(tone)
        content_color = self._color_for(content_tone or tone)
        width = max(72, min(110, shutil.get_terminal_size((100, 24)).columns))
        inner_width = width - 4
        border = "+" + "-" * (width - 2) + "+"
        self._write(f"{color}{border}{self.RESET}")
        self._write(f"{color}| {self.BOLD}{title[:inner_width]:<{inner_width}}{self.RESET}{color} |{self.RESET}")
        self._write(f"{color}|{'-' * (width - 2)}|{self.RESET}")
        for line in lines:
            if preserve_ansi:
                padded_line = self._pad_ansi_line(line, inner_width)
                self._write(f"{color}| {padded_line}{self.RESET}{color} |{self.RESET}")
                continue
            self._write(f"{color}| {content_color}{line[:inner_width]:<{inner_width}}{self.RESET}{color} |{self.RESET}")
        self._write(f"{color}{border}{self.RESET}")

    def _pad_ansi_line(self, line: str, width: int) -> str:
        """Pad one ANSI-colored line by visible width without breaking escape codes."""
        visible = self.ANSI_PATTERN.sub("", line)
        padding = max(0, width - len(visible))
        return f"{line}{' ' * padding}"

    def _render_status(self, label: str, message: str, *, tone: str) -> None:
        """Render one compact status line for progress updates."""
        color = self._color_for(tone)
        translated = self.t.status_label(label if label.islower() else label.lower())
        self._write(f"{color}[{translated:>12}] {message}{self.RESET}")

    def _color_for(self, tone: str) -> str:
        """Map a semantic tone label onto an ANSI color sequence."""
        return {
            "info": self.BLUE,
            "accent": self.CYAN,
            "success": self.GREEN,
            "warning": self.YELLOW,
            "error": self.RED,
            "muted": self.DIM + self.MAGENTA,
        }.get(tone, self.RESET)

    def _write(self, line: str = "") -> None:
        """Write one line to the bound output stream."""
        target = self.output
        if target is None:
            print(line)
            return
        target.write(line + "\n")
        target.flush()
