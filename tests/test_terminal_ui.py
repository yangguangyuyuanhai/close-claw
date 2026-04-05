"""Tests for the interactive terminal UI layer."""

from __future__ import annotations

import io
from argparse import Namespace

from close_claw.cli import _ui_command
from close_claw.models import GateSession, GatekeeperBriefing, utc_now
from close_claw.terminal_ui import TerminalUI


def test_terminal_ui_collects_missing_task_fields() -> None:
    """Verify that the terminal UI prompts for missing task fields and returns a complete payload."""
    output = io.StringIO()
    answers = iter(
        [
            "Build terminal facade",
            "tests pass",
            "",
            "docker validation only",
            "",
            "distributed orchestration",
            "",
        ]
    )
    ui = TerminalUI(input_func=lambda prompt: next(answers), output=output)

    task, explicit_fields = ui.collect_task_spec(
        task=None,
        success_criteria=[],
        key_constraints=[],
        explicit_non_goals=[],
    )

    rendered = output.getvalue()
    assert task == "Build terminal facade"
    assert explicit_fields["success_criteria"] == ["tests pass"]
    assert explicit_fields["key_constraints"] == ["docker validation only"]
    assert explicit_fields["explicit_non_goals"] == ["distributed orchestration"]
    assert "Close Claw Control Console" in rendered
    assert "Mascot" in rendered
    assert "Alien Diner TUI" in rendered
    assert "●" in rendered
    assert "╱┆" in rendered
    assert "╭────────────────╮" in rendered
    assert "\x1b[1;38;5;83m" in rendered


def test_terminal_ui_supports_chinese_copy_and_mascot() -> None:
    """Verify that the terminal UI can switch to Chinese while keeping the mascot visible."""
    output = io.StringIO()
    answers = iter(["构建状态服务", "测试通过", "", "仅在 Docker 验证", "", "网络集成", ""])
    ui = TerminalUI(language="zh", input_func=lambda prompt: next(answers), output=output)

    ui.collect_task_spec(
        task=None,
        success_criteria=[],
        key_constraints=[],
        explicit_non_goals=[],
    )

    rendered = output.getvalue()
    assert "Alien Diner TUI" in rendered
    assert "一只圆润的绿色外星人" in rendered
    assert "●" in rendered
    assert "╱┆" in rendered
    assert "╭────────────────╮" in rendered
    assert "\x1b[1;38;5;83m" in rendered


def test_terminal_ui_gate_interaction_streams_answers_and_terminal_decision() -> None:
    """Verify that the UI can drive a gate session with inquiry, diff, and approval."""
    output = io.StringIO()
    answers = iter(["What changed?", "/diff", "/approve looks good"])
    ui = TerminalUI(input_func=lambda prompt: next(answers), output=output)
    session = GateSession(
        gate_name="architect_gate",
        attempt_no=1,
        status="open",
        briefing_ref="gatekeeper_briefings/architect_gate.md",
        command_history=[],
        question_answer_log=[],
        pending_diff_ref=None,
        supported_commands=["/approve", "/reject", "/edit", "/diff"],
        last_agent_response_ref=None,
        resolved_by=None,
        created_at=utc_now(),
        updated_at=utc_now(),
    )
    briefing = GatekeeperBriefing(
        gate_name="architect_gate",
        attempt_no=1,
        artifact_ref="contract_pack.generated.json",
        where_are_we="architect gate",
        what_is_this="ContractPack awaiting review",
        proposal_summary="Architect proposes a bounded contract for the payment flow.",
        proposal_highlights=["interface path stays stable", "dependencies stay minimal"],
        next_action_summary="Tester will derive executable checks if this gate is approved.",
        what_to_check=["api path", "boundaries"],
        what_happens_next="tester",
        recommended_inquiries=["Should the path remain stable?"],
        tradeoff_notes=["minimal change"],
        risk_flags=["none"],
        evidence_refs=["contract_pack.generated.json"],
        generated_by="steward",
        generated_at=utc_now(),
    )

    def process_input(command: str) -> dict[str, object]:
        if command == "What changed?":
            return {"answer": "The contract keeps scope minimal."}
        if command == "/diff":
            return {"diff": "--- before\n+++ after\n+added review note"}
        return {
            "decision": Namespace(
                decision="approve_as_is",
                route_target="tester",
                review_notes="looks good",
            )
        }

    result = ui.interact(
        run_id="run-1",
        attempt_no=1,
        gate_name="architect_gate",
        session=session,
        briefing=briefing,
        process_input=process_input,
    )

    assert result["decision"].decision == "approve_as_is"
    rendered = output.getvalue()
    assert "Agent Answer" in rendered
    assert "Working Diff" in rendered
    assert "Gate Decision" in rendered


def test_ui_command_uses_interactive_runner_flow(monkeypatch, tmp_path, capsys) -> None:  # noqa: ANN001
    """Verify that the UI command wires the terminal layer into the CLI entry point."""

    class FakeUI:
        """Small terminal UI stub used to isolate CLI wiring in tests."""

        def configure_session(self, **kwargs):  # noqa: ANN003
            return None

        def collect_task_spec(self, **kwargs):  # noqa: ANN003
            return "Build terminal facade", {
                "success_criteria": ["tests pass"],
                "key_constraints": ["docker validation only"],
                "explicit_non_goals": [],
            }

        def handle_event(self, event):  # noqa: ANN001
            return None

        def interact(self, **kwargs):  # noqa: ANN003
            return {"decision": None}

        def render_summary(self, payload):  # noqa: ANN001
            print(f"summary {payload['run_id']}")

    class FakeRunner:
        """Minimal runner stub used to validate CLI wiring without running the full pipeline."""

        def run_task(self, task, *, explicit_fields, clarification_answers=None, gate_inputs=None):  # noqa: ANN001
            return Namespace(
                run_id="run-ui",
                attempt_no=1,
                status="succeeded",
                route_history=[],
                validator_report=None,
                promotion_report=None,
                dead_letter_snapshot=None,
            )

    class FakeWorkspace:
        """Workspace stub used to satisfy the CLI summary builder."""

        def __init__(self, root):  # noqa: ANN001
            self.root = root

        def load_run_manifest(self, run_id):  # noqa: ANN001
            return Namespace(
                current_task_status="succeeded",
                current_attempt_no=1,
                current_intent_version_id="v-1",
                latest_successful_phase="promotion",
                retry_budgets={},
                total_token_consumption={},
            )

        def run_dir(self, run_id):  # noqa: ANN001
            run_dir = self.root / ".runs" / run_id
            (run_dir / "attempts" / "1").mkdir(parents=True, exist_ok=True)
            return run_dir

        def current_architecture_snapshot_path(self, run_id):  # noqa: ANN001
            return self.run_dir(run_id) / "architecture_snapshot.json"

        def current_intent_path(self, run_id):  # noqa: ANN001
            return self.run_dir(run_id) / "intent.md"

    monkeypatch.setattr("close_claw.cli.TerminalUI", lambda language="en": FakeUI())
    monkeypatch.setattr("close_claw.cli._build_runner", lambda *args, **kwargs: FakeRunner())
    monkeypatch.setattr("close_claw.cli.RunWorkspace", FakeWorkspace)

    exit_code = _ui_command(
        Namespace(
            workspace_root=str(tmp_path / "runtime"),
            canonical_workspace=None,
            task=None,
            success_criteria=[],
            key_constraints=[],
            explicit_non_goals=[],
            output="pretty",
            write_output=None,
            backend="glm",
            glm_model="glm-5",
            glm_fallback_model="",
            glm_api_key_env="ZHIPUAI_API_KEY",
            glm_endpoint="https://open.bigmodel.cn/api/paas/v4/chat/completions",
            lang="zh",
        )
    )

    captured = capsys.readouterr().out

    assert exit_code == 0
    assert "summary run-ui" in captured
