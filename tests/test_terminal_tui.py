"""Headless tests for the full-screen Textual terminal UI."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from textual.command import CommandInput
from textual.widgets import Button
from close_claw.terminal_tui import (
    CloseClawTuiApp,
    GateCommandRequest,
    IntakeDefaults,
    SessionContext,
    TextualTerminalUI,
)
from tests.factories import make_gatekeeper_briefing


class _ControllerStub:
    """Small controller stub used to observe intake submission in headless TUI tests."""

    def __init__(self, language: str = "en") -> None:
        """Store the active language and the last intake payload submitted by the app."""
        self.language = language
        self.launched: tuple[str, dict[str, object]] | None = None
        self.resolved: tuple[str, int, str, str] | None = None
        self.final_recovery: tuple[str, int, str] | None = None

    def launch_pipeline(self, task_goal: str, explicit_fields: dict[str, object]) -> None:
        """Capture the intake payload instead of starting a real pipeline thread."""
        self.launched = (task_goal, explicit_fields)

    def resolve_intervention(
        self,
        *,
        run_id: str,
        attempt_no: int,
        option_id: str,
        review_notes: str,
    ) -> None:
        """Capture one TUI-selected intervention option instead of resuming a real run."""
        self.resolved = (run_id, attempt_no, option_id, review_notes)

    def resolve_final_recovery(
        self,
        *,
        run_id: str,
        attempt_no: int,
        input_text: str,
    ) -> None:
        """Capture one final recovery review command instead of running the pipeline."""
        self.final_recovery = (run_id, attempt_no, input_text)


def test_textual_tui_mounts_with_prefilled_intake() -> None:
    """Verify that the full-screen TUI mounts and loads the initial intake defaults."""

    async def scenario() -> None:
        controller = _ControllerStub()
        app = CloseClawTuiApp(
            controller=controller,
            language="en",
            session_context=SessionContext(
                workspace_root="/app/runtime/tui",
                canonical_workspace="/app/runtime/tui/canonical",
                backend="glm",
                model="glm-5",
            ),
            intake_defaults=IntakeDefaults(
                task="Build terminal facade",
                success_criteria=["tests pass"],
                key_constraints=["docker validation only"],
                explicit_non_goals=["network integrations"],
            ),
        )

        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.query_one("#task_input").value == "Build terminal facade"
            assert "Start Run" in str(app.query_one("#start_button").label)
            assert app.query_one("#command_input").disabled is True
            assert len(list(app.query("#status_panel"))) == 0
            assert len(list(app.query("#events_view"))) == 0

    asyncio.run(scenario())


def test_textual_tui_supports_runtime_language_switch_and_intake_submit() -> None:
    """Verify that the full-screen TUI can switch language and submit the intake form."""

    async def scenario() -> None:
        controller = _ControllerStub(language="en")
        app = CloseClawTuiApp(
            controller=controller,
            language="en",
            session_context=SessionContext(
                workspace_root="/app/runtime/tui",
                canonical_workspace="/app/runtime/tui/canonical",
                backend="glm",
                model="glm-5",
            ),
            intake_defaults=IntakeDefaults(
                task="Build status service",
                success_criteria=["tests pass"],
                key_constraints=["python only"],
                explicit_non_goals=["network integrations"],
            ),
        )

        async with app.run_test() as pilot:
            await pilot.pause()
            app.action_toggle_language()
            await pilot.pause()
            assert controller.language == "zh"
            assert "开始运行" in str(app.query_one("#start_button").label)
            await pilot.click("#start_button")
            await pilot.pause()
            assert controller.launched is not None
            task_goal, explicit_fields = controller.launched
            assert task_goal == "Build status service"
            assert explicit_fields["success_criteria"] == ["tests pass"]
            assert explicit_fields["key_constraints"] == ["python only"]

    asyncio.run(scenario())


def test_textual_tui_applies_high_contrast_styles_to_intake_fields() -> None:
    """Verify that the intake widgets use explicit high-contrast colors instead of theme defaults."""

    async def scenario() -> None:
        controller = _ControllerStub()
        app = CloseClawTuiApp(
            controller=controller,
            language="en",
            session_context=SessionContext(
                workspace_root="/app/runtime/tui",
                canonical_workspace="/app/runtime/tui/canonical",
                backend="glm",
                model="glm-5",
            ),
            intake_defaults=IntakeDefaults(
                task="Build status service",
                success_criteria=["tests pass"],
                key_constraints=["python only"],
                explicit_non_goals=["network integrations"],
            ),
        )

        async with app.run_test() as pilot:
            await pilot.pause()
            task_input = app.query_one("#task_input")
            criteria_input = app.query_one("#criteria_input")
            command_input = app.query_one("#command_input")

            assert task_input.styles.color.hex == "#F5FBFF"
            assert task_input.styles.background.hex == "#18232E"
            assert criteria_input.styles.color.hex == "#F5FBFF"
            assert criteria_input.styles.background.hex == "#18232E"
            assert command_input.styles.color.hex == "#F5FBFF"
            assert command_input.styles.background.hex == "#13202C"

    asyncio.run(scenario())


def test_textual_tui_localizes_command_palette_placeholder_in_chinese() -> None:
    """Verify that the command palette search placeholder is localized in the Chinese UI."""

    async def scenario() -> None:
        controller = _ControllerStub(language="zh")
        app = CloseClawTuiApp(
            controller=controller,
            language="zh",
            session_context=SessionContext(
                workspace_root="/app/runtime/tui",
                canonical_workspace="/app/runtime/tui/canonical",
                backend="glm",
                model="glm-5",
            ),
            intake_defaults=IntakeDefaults(
                task="Build status service",
                success_criteria=["tests pass"],
                key_constraints=["python only"],
                explicit_non_goals=["network integrations"],
            ),
        )

        async with app.run_test() as pilot:
            await pilot.pause()
            app.action_command_palette()
            await pilot.pause()
            command_input = app.screen.query_one(CommandInput)
            assert command_input.placeholder == "搜索命令..."

    asyncio.run(scenario())


def test_textual_tui_localizes_system_command_titles_and_help_in_chinese() -> None:
    """Verify that Textual system commands are translated in the Chinese UI."""

    async def scenario() -> None:
        controller = _ControllerStub(language="zh")
        app = CloseClawTuiApp(
            controller=controller,
            language="zh",
            session_context=SessionContext(
                workspace_root="/app/runtime/tui",
                canonical_workspace="/app/runtime/tui/canonical",
                backend="glm",
                model="glm-5",
            ),
            intake_defaults=IntakeDefaults(
                task="Build status service",
                success_criteria=["tests pass"],
                key_constraints=["python only"],
                explicit_non_goals=["network integrations"],
            ),
        )

        async with app.run_test() as pilot:
            await pilot.pause()
            commands = list(app.get_system_commands(app.screen))
            titles = {command.title for command in commands}
            help_texts = {command.help for command in commands}

            assert "按键帮助" in titles
            assert "退出" in titles
            assert "截图" in titles
            assert "显示当前焦点部件的帮助和可用按键摘要" in help_texts
            assert "尽快退出应用" in help_texts

    asyncio.run(scenario())


def test_textual_terminal_ui_uses_current_language_when_launching_pipeline(monkeypatch) -> None:  # noqa: ANN001
    """Verify that toggling the TUI language updates the worker args before the run starts."""

    class _ThreadStub:
        """Capture thread construction without starting a real worker thread."""

        def __init__(self, *, target=None, args=(), daemon=None):  # noqa: ANN001
            self.target = target
            self.args = args
            self.daemon = daemon

        def is_alive(self) -> bool:
            """Pretend the worker is not already running."""
            return False

        def start(self) -> None:
            """Skip real background execution in this unit test."""

    monkeypatch.setattr("close_claw.terminal_tui.threading.Thread", _ThreadStub)

    ui = TextualTerminalUI(language="en")
    ui.language = "zh"
    ui._args = SimpleNamespace(lang="en")  # noqa: SLF001

    ui.launch_pipeline("构建状态服务", {"success_criteria": ["测试通过"]})

    assert ui._args.lang == "zh"  # noqa: SLF001


def test_textual_tui_keeps_local_controls_active_while_pipeline_runs() -> None:
    """Verify that non-gate runs stay interactive with local controls and a phase-aware progress banner."""

    async def scenario() -> None:
        controller = _ControllerStub(language="zh")
        app = CloseClawTuiApp(
            controller=controller,
            language="zh",
            session_context=SessionContext(
                workspace_root="/app/runtime/tui",
                canonical_workspace="/app/runtime/tui/canonical",
                backend="glm",
                model="glm-5",
            ),
            intake_defaults=IntakeDefaults(
                task="实现状态服务",
                success_criteria=["测试通过"],
                key_constraints=["仅在 Docker 中验证"],
                explicit_non_goals=["网络集成"],
            ),
        )

        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.click("#start_button")
            await pilot.pause()
            app.apply_pipeline_event(
                {
                    "event": "phase_started",
                    "attempt_no": 1,
                    "phase_name": "executor",
                }
            )
            await pilot.pause()
            progress_before = app._build_progress_banner_lines()

            assert app._should_render_progress_banner() is True
            assert "模型正在生成处理中" in progress_before[0]
            assert app.query_one("#command_input").disabled is False
            assert app.query_one("#status_button").disabled is False
            assert app.query_one("#artifacts_button").disabled is False
            assert app.query_one("#approve_button").disabled is True
            assert app.query_one("#reject_button").disabled is True

            app._dispatch_gate_command("/artifacts")
            await pilot.pause()
            assert app.view_mode == "artifacts"

            app._tick_progress()
            await pilot.pause()
            progress_after = app._build_progress_banner_lines()

            assert progress_before != progress_after
            assert "模型正在生成处理中" in progress_after[0]
            assert app.query_one("#command_input").disabled is False

    asyncio.run(scenario())


def test_textual_tui_formats_executor_patch_plan_event_in_chinese() -> None:
    """Verify that patch-plan progress is rendered as a human-readable localized event."""

    async def scenario() -> None:
        controller = _ControllerStub(language="zh")
        app = CloseClawTuiApp(
            controller=controller,
            language="zh",
            session_context=SessionContext(
                workspace_root="/app/runtime/tui",
                canonical_workspace="/app/runtime/tui/canonical",
                backend="glm",
                model="glm-5",
            ),
            intake_defaults=IntakeDefaults(
                task="",
                success_criteria=[],
                key_constraints=[],
                explicit_non_goals=[],
            ),
        )

        async with app.run_test() as pilot:
            await pilot.pause()
            message = app._format_event(
                {
                    "event": "executor_patch_plan_ready",
                    "path": "src/generated_app.py",
                    "patch_count": 2,
                }
            )
            assert "Patch 计划已生成" in message
            assert "src/generated_app.py" in message

    asyncio.run(scenario())


def test_textual_tui_defaults_to_control_chain_view_instead_of_dashboard() -> None:
    """Verify that the center panel defaults to the control-chain view once a run starts."""

    async def scenario() -> None:
        controller = _ControllerStub(language="en")
        app = CloseClawTuiApp(
            controller=controller,
            language="en",
            session_context=SessionContext(
                workspace_root="/app/runtime/tui",
                canonical_workspace="/app/runtime/tui/canonical",
                backend="glm",
                model="glm-5",
            ),
            intake_defaults=IntakeDefaults(
                task="Build status service",
                success_criteria=["tests pass"],
                key_constraints=["python only"],
                explicit_non_goals=["network integrations"],
            ),
        )

        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.click("#start_button")
            await pilot.pause()
            rendered = app._format_control_chain()

            assert app.view_mode == "chain"
            assert "Control Chain" in rendered
            assert "Run Dashboard" not in rendered
            assert "backend: glm" in rendered
            assert "current_status:" in rendered

    asyncio.run(scenario())


def test_textual_tui_status_command_returns_to_control_chain_view() -> None:
    """Verify that /status returns the operator to the control-chain view rather than a dashboard view."""

    async def scenario() -> None:
        controller = _ControllerStub(language="en")
        app = CloseClawTuiApp(
            controller=controller,
            language="en",
            session_context=SessionContext(
                workspace_root="/app/runtime/tui",
                canonical_workspace="/app/runtime/tui/canonical",
                backend="glm",
                model="glm-5",
            ),
            intake_defaults=IntakeDefaults(
                task="Build status service",
                success_criteria=["tests pass"],
                key_constraints=["python only"],
                explicit_non_goals=["network integrations"],
            ),
        )

        async with app.run_test() as pilot:
            await pilot.pause()
            app.view_mode = "artifacts"
            app._handle_local_command("/status")
            await pilot.pause()

            assert app.view_mode == "chain"
            assert "Control Chain" in app._format_control_chain()

    asyncio.run(scenario())


def test_textual_tui_gate_briefing_renders_proposal_summary_highlights_and_next_step() -> None:
    """Verify that gate briefings render the AI proposal summary, tradeoffs, and next-step summary."""

    async def scenario() -> None:
        controller = _ControllerStub(language="en")
        app = CloseClawTuiApp(
            controller=controller,
            language="en",
            session_context=SessionContext(
                workspace_root="/app/runtime/tui",
                canonical_workspace="/app/runtime/tui/canonical",
                backend="glm",
                model="glm-5",
            ),
            intake_defaults=IntakeDefaults(
                task="Build status service",
                success_criteria=["tests pass"],
                key_constraints=["python only"],
                explicit_non_goals=["network integrations"],
            ),
        )

        briefing = make_gatekeeper_briefing("gate-briefing")
        request = GateCommandRequest(
            run_id="run-demo",
            attempt_no=1,
            gate_name="architect_gate",
            session=SimpleNamespace(supported_commands=["/approve", "/reject", "/diff", "/brief"]),
            briefing=briefing,
            process_input=lambda command: {"answer": command},
        )

        async with app.run_test() as pilot:
            await pilot.pause()
            app.current_gate_request = request
            app.view_mode = "gate"
            await pilot.pause()
            rendered = app._format_gate_briefing(request)

            assert "proposal_summary:" in rendered
            assert briefing.proposal_summary in rendered
            assert "proposal_highlights:" in rendered
            assert "highlight-a" in rendered
            assert "tradeoff_notes:" in rendered
            assert "next_action_summary:" in rendered
            assert briefing.next_action_summary in rendered

    asyncio.run(scenario())


def test_textual_tui_chinese_control_chain_and_gate_labels_match_localized_view() -> None:
    """Verify that the Chinese TUI exposes the control-chain and proposal labels instead of English dashboard copy."""

    async def scenario() -> None:
        controller = _ControllerStub(language="zh")
        app = CloseClawTuiApp(
            controller=controller,
            language="zh",
            session_context=SessionContext(
                workspace_root="/app/runtime/tui",
                canonical_workspace="/app/runtime/tui/canonical",
                backend="glm",
                model="glm-5",
            ),
            intake_defaults=IntakeDefaults(
                task="",
                success_criteria=[],
                key_constraints=[],
                explicit_non_goals=[],
            ),
        )
        briefing = make_gatekeeper_briefing("gate-zh")
        request = GateCommandRequest(
            run_id="run-demo",
            attempt_no=1,
            gate_name="architect_gate",
            session=SimpleNamespace(supported_commands=["/approve", "/reject"]),
            briefing=briefing,
            process_input=lambda command: {"answer": command},
        )

        async with app.run_test() as pilot:
            await pilot.pause()
            app.current_gate_request = request
            app.view_mode = "gate"
            await pilot.pause()
            rendered = app._format_gate_briefing(request)

            assert "控制链窗口" in app._format_control_chain()
            assert "当前方案摘要：" in rendered
            assert "当前方案要点：" in rendered
            assert "批准后动作：" in rendered

    asyncio.run(scenario())


def test_textual_tui_renders_intervention_details_inside_control_chain_window() -> None:
    """Verify that terminal intervention details are rendered in the control-chain window."""

    async def scenario() -> None:
        controller = _ControllerStub(language="en")
        app = CloseClawTuiApp(
            controller=controller,
            language="en",
            session_context=SessionContext(
                workspace_root="/app/runtime/tui",
                canonical_workspace="/app/runtime/tui/canonical",
                backend="glm",
                model="glm-5",
            ),
            intake_defaults=IntakeDefaults(
                task="Build status service",
                success_criteria=["tests pass"],
                key_constraints=["python only"],
                explicit_non_goals=["network integrations"],
            ),
        )

        async with app.run_test() as pilot:
            await pilot.pause()
            app.show_summary(
                {
                    "run_id": "run-demo",
                    "current_task_status": "human_intervention_required",
                    "current_attempt_no": 2,
                    "latest_successful_phase": "tester_gate",
                    "run_dir": "/app/runtime/tui/.runs/run-demo",
                    "intervention_briefing": {
                        "issue_type": "artifact_shape_failure",
                        "recommended_option_id": "reduce_scope_via_architect",
                        "diagnosis_summary": "The same patch-shape fingerprint repeated.",
                        "failure_fingerprint": "abc123fingerprint",
                        "failure_focus_path": "src/generated_app.py",
                        "failure_focus_patch_index": 0,
                        "failure_focus_missing_fields": ["patch_type", "new_snippet"],
                        "approval_required": True,
                        "repair_stage": True,
                        "options": [
                            {
                                "option_id": "repair_executor_payload_shape",
                                "route_target": "executor",
                                "title": "Repair executor payload shape",
                                "summary": "Regenerate only the malformed payload slices.",
                            }
                        ],
                        "evidence_refs": ["/tmp/evidence-a.json"],
                    },
                }
            )
            await pilot.pause()
            rendered = app._format_control_chain()

            assert app.view_mode == "chain"
            assert "issue_type: artifact_shape_failure" in rendered
            assert "recommended_option_id: reduce_scope_via_architect" in rendered
            assert "failure_fingerprint: abc123fingerprint" in rendered
            assert "path: src/generated_app.py" in rendered
            assert "patch_index: 0" in rendered
            assert "missing_fields: patch_type, new_snippet" in rendered
            assert "approval_required: True" in rendered
            assert "repair_options:" in rendered
            assert "/tmp/evidence-a.json" in rendered

    asyncio.run(scenario())


def test_textual_tui_routes_final_recovery_commands_from_command_bar() -> None:
    """Verify that final recovery summaries keep the command bar active and route review commands."""

    async def scenario() -> None:
        controller = _ControllerStub(language="en")
        app = CloseClawTuiApp(
            controller=controller,
            language="en",
            session_context=SessionContext(
                workspace_root="/app/runtime/tui",
                canonical_workspace="/app/runtime/tui/canonical",
                backend="glm",
                model="glm-5",
            ),
            intake_defaults=IntakeDefaults(
                task="Build status service",
                success_criteria=["tests pass"],
                key_constraints=["python only"],
                explicit_non_goals=["network integrations"],
            ),
        )

        payload = {
            "run_id": "run-demo",
            "current_task_status": "human_intervention_required",
            "current_attempt_no": 4,
            "review_surface": "final_report",
            "review_attempt_no": 4,
            "latest_successful_phase": "tester_gate",
            "run_dir": "/app/runtime/tui/.runs/run-demo",
            "final_recovery_report": {
                "run_id": "run-demo",
                "source_phase": "executor",
                "diagnosis_summary": "Transport failed before runtime execution.",
                "recommended_route_target": "architect",
                "recommended_change_request": "Reduce scope before retrying the executor chain.",
                "stop_reason": "Transport failure persisted after bounded auto-recovery.",
                "evidence_refs": ["/tmp/evidence-a.json"],
            },
        }

        async with app.run_test() as pilot:
            await pilot.pause()
            app.show_summary(payload)
            await pilot.pause()

            assert app.query_one("#command_input").disabled is False

            app._dispatch_gate_command("/approve approved from tui")
            await pilot.pause()

            assert controller.final_recovery == (
                "run-demo",
                4,
                "/approve approved from tui",
            )
            assert app.summary_payload is None
            assert app.pipeline_running is True
            assert app.query_one("#command_input").disabled is True

    asyncio.run(scenario())


def test_textual_tui_routes_final_recovery_buttons_to_review_commands() -> None:
    """Verify that approve/reject buttons submit final recovery review commands."""

    async def scenario() -> None:
        controller = _ControllerStub(language="en")
        app = CloseClawTuiApp(
            controller=controller,
            language="en",
            session_context=SessionContext(
                workspace_root="/app/runtime/tui",
                canonical_workspace="/app/runtime/tui/canonical",
                backend="glm",
                model="glm-5",
            ),
            intake_defaults=IntakeDefaults(
                task="Build status service",
                success_criteria=["tests pass"],
                key_constraints=["python only"],
                explicit_non_goals=["network integrations"],
            ),
        )

        payload = {
            "run_id": "run-demo",
            "current_task_status": "human_intervention_required",
            "current_attempt_no": 3,
            "review_surface": "final_report",
            "review_attempt_no": 3,
            "latest_successful_phase": "tester_gate",
            "run_dir": "/app/runtime/tui/.runs/run-demo",
            "final_recovery_report": {
                "run_id": "run-demo",
                "source_phase": "executor",
                "diagnosis_summary": "Patch payload is missing required semantic fields.",
                "recommended_route_target": "architect",
                "recommended_change_request": "Reduce scope and retry with a smaller executor slice.",
                "stop_reason": "Repeated patch-shape failure fingerprint after bounded recovery.",
            },
        }

        async with app.run_test() as pilot:
            await pilot.pause()
            app.show_summary(payload)
            await pilot.pause()

            assert "Approve" in str(app.query_one("#approve_button").label)
            assert "Reject" in str(app.query_one("#reject_button").label)
            assert app.query_one("#approve_button", Button).disabled is False
            assert app.query_one("#reject_button", Button).disabled is False

            app.on_button_pressed(Button.Pressed(app.query_one("#approve_button", Button)))
            await pilot.pause()
            assert controller.final_recovery == (
                "run-demo",
                3,
                "/approve approved from full-screen tui",
            )

            app.show_summary(payload)
            await pilot.pause()
            app.on_button_pressed(Button.Pressed(app.query_one("#reject_button", Button)))
            await pilot.pause()
            assert controller.final_recovery == (
                "run-demo",
                3,
                "/reject rejected from full-screen tui",
            )

    asyncio.run(scenario())


def test_textual_tui_keeps_non_intervention_summary_read_only() -> None:
    """Verify that ordinary terminal summaries do not enable the intervention command path."""

    async def scenario() -> None:
        controller = _ControllerStub(language="en")
        app = CloseClawTuiApp(
            controller=controller,
            language="en",
            session_context=SessionContext(
                workspace_root="/app/runtime/tui",
                canonical_workspace="/app/runtime/tui/canonical",
                backend="glm",
                model="glm-5",
            ),
            intake_defaults=IntakeDefaults(
                task="Build status service",
                success_criteria=["tests pass"],
                key_constraints=["python only"],
                explicit_non_goals=["network integrations"],
            ),
        )

        async with app.run_test() as pilot:
            await pilot.pause()
            app.show_summary(
                {
                    "run_id": "run-demo",
                    "current_task_status": "failed",
                    "current_attempt_no": 1,
                    "latest_successful_phase": "tester_gate",
                    "run_dir": "/app/runtime/tui/.runs/run-demo",
                }
            )
            await pilot.pause()

            assert app.query_one("#command_input").disabled is True
            assert controller.resolved is None

    asyncio.run(scenario())
