"""Command-line interface for close_claw.

The CLI is a thin delivery surface over the orchestrated pipeline:

- Argument parsing and presentation stay here.
- Artifact orchestration stays in PipelineRunner.
- Persistence stays in RunWorkspace.

This separation keeps the terminal interface from absorbing control-plane behavior.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .control_layer import Steward
from .execution_layer import Architect, ContractPreflight, Executor, ImplementationPreflight, Tester
from .llm_backend import GLMBackend
from .localization import Translator
from .pipeline import PipelineOutcome, PipelineRunner
from .terminal_ui import TerminalUI
from .validation_layer import Judge, Validator
from .workspace import RunWorkspace


def build_parser() -> argparse.ArgumentParser:
    """Define the public CLI contract and all supported subcommands/arguments."""
    parser = argparse.ArgumentParser(prog="close-claw", description="AI development control system MVP CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="Run the full control-system pipeline for one task")
    run_parser.add_argument("--workspace-root", required=True, help="Root directory for run artifacts")
    run_parser.add_argument(
        "--canonical-workspace",
        help="Canonical workspace path. Defaults to <workspace-root>/canonical",
    )
    run_parser.add_argument("--task", required=True, help="Natural-language task goal")
    run_parser.add_argument(
        "--success-criteria",
        action="append",
        default=[],
        help="Success criterion. Repeat the flag for multiple items.",
    )
    run_parser.add_argument(
        "--key-constraints",
        action="append",
        default=[],
        help="Constraint the system must obey. Repeat the flag for multiple items.",
    )
    run_parser.add_argument(
        "--explicit-non-goals",
        action="append",
        default=[],
        help="Explicit non-goal. Repeat the flag for multiple items.",
    )
    run_parser.add_argument(
        "--architect-gate-command",
        action="append",
        default=[],
        help="Command fed to the architect gate. Repeat to script a session.",
    )
    run_parser.add_argument(
        "--tester-gate-command",
        action="append",
        default=[],
        help="Command fed to the tester gate. Repeat to script a session.",
    )
    run_parser.add_argument(
        "--gate-inputs-json",
        help="JSON mapping for gate inputs. Supports nested lists for retries.",
    )
    run_parser.add_argument(
        "--gate-inputs-file",
        help="Path to a JSON file containing gate inputs. Overrides inline gate command flags.",
    )
    run_parser.add_argument(
        "--output",
        choices=("pretty", "json"),
        default="pretty",
        help="Output format for the final run summary.",
    )
    run_parser.add_argument(
        "--write-output",
        help="Optional file path to persist the final run summary as JSON.",
    )
    _add_backend_arguments(run_parser)
    _add_language_argument(run_parser)

    show_parser = subparsers.add_parser("show-run", help="Inspect a persisted run")
    show_parser.add_argument("--workspace-root", required=True, help="Root directory for run artifacts")
    show_parser.add_argument("--run-id", required=True, help="Run identifier to inspect")
    show_parser.add_argument(
        "--output",
        choices=("pretty", "json"),
        default="pretty",
        help="Output format.",
    )
    _add_language_argument(show_parser)

    show_skills_parser = subparsers.add_parser(
        "show-skills",
        help="Inspect promoted skills, governance scorecards, and recent usage summaries",
    )
    show_skills_parser.add_argument("--workspace-root", required=True, help="Root directory for run artifacts")
    show_skills_parser.add_argument(
        "--output",
        choices=("pretty", "json"),
        default="pretty",
        help="Output format.",
    )
    _add_language_argument(show_skills_parser)

    show_memory_parser = subparsers.add_parser(
        "show-memory",
        help="Inspect persisted long-term memories recorded by Steward",
    )
    show_memory_parser.add_argument("--workspace-root", required=True, help="Root directory for run artifacts")
    show_memory_parser.add_argument(
        "--output",
        choices=("pretty", "json"),
        default="pretty",
        help="Output format.",
    )
    _add_language_argument(show_memory_parser)

    resolve_parser = subparsers.add_parser(
        "resolve-run",
        help="Choose one Steward intervention option and resume the run from that route",
    )
    resolve_parser.add_argument("--workspace-root", required=True, help="Root directory for run artifacts")
    resolve_parser.add_argument("--run-id", required=True, help="Run identifier to resume")
    resolve_parser.add_argument("--option-id", required=True, help="Intervention option identifier to apply")
    resolve_parser.add_argument(
        "--attempt-no",
        type=int,
        help="Source attempt number that owns the intervention briefing. Defaults to the run's current attempt.",
    )
    resolve_parser.add_argument(
        "--selected-by",
        default="human_operator",
        help="Human reviewer identifier recorded on the intervention resolution artifact.",
    )
    resolve_parser.add_argument(
        "--review-notes",
        default="",
        help="Short audit note explaining why this intervention option was chosen.",
    )
    resolve_parser.add_argument(
        "--canonical-workspace",
        help="Canonical workspace path. Defaults to <workspace-root>/canonical",
    )
    resolve_parser.add_argument(
        "--architect-gate-command",
        action="append",
        default=[],
        help="Command fed to the architect gate if the resumed route opens it.",
    )
    resolve_parser.add_argument(
        "--tester-gate-command",
        action="append",
        default=[],
        help="Command fed to the tester gate if the resumed route opens it.",
    )
    resolve_parser.add_argument(
        "--gate-inputs-json",
        help="JSON mapping for gate inputs. Supports nested lists for retries.",
    )
    resolve_parser.add_argument(
        "--gate-inputs-file",
        help="Path to a JSON file containing gate inputs. Overrides inline gate command flags.",
    )
    resolve_parser.add_argument(
        "--output",
        choices=("pretty", "json"),
        default="pretty",
        help="Output format for the resumed run summary.",
    )
    resolve_parser.add_argument(
        "--write-output",
        help="Optional file path to persist the final resumed run summary as JSON.",
    )
    _add_backend_arguments(resolve_parser)
    _add_language_argument(resolve_parser)

    smoke_parser = subparsers.add_parser("llm-smoke", help="Call the configured LLM backend directly")
    smoke_parser.add_argument("--prompt", required=True, help="Prompt sent to the configured backend")
    smoke_parser.add_argument(
        "--output",
        choices=("pretty", "json"),
        default="pretty",
        help="Output format.",
    )
    _add_backend_arguments(smoke_parser, include_stub=False)
    _add_language_argument(smoke_parser)

    ui_parser = subparsers.add_parser("ui", help="Launch the interactive terminal control console")
    ui_parser.add_argument("--workspace-root", required=True, help="Root directory for run artifacts")
    ui_parser.add_argument(
        "--canonical-workspace",
        help="Canonical workspace path. Defaults to <workspace-root>/canonical",
    )
    ui_parser.add_argument("--task", help="Natural-language task goal. If omitted, the UI prompts for it.")
    ui_parser.add_argument(
        "--success-criteria",
        action="append",
        default=[],
        help="Success criterion. Repeat the flag for multiple items.",
    )
    ui_parser.add_argument(
        "--key-constraints",
        action="append",
        default=[],
        help="Constraint the system must obey. Repeat the flag for multiple items.",
    )
    ui_parser.add_argument(
        "--explicit-non-goals",
        action="append",
        default=[],
        help="Explicit non-goal. Repeat the flag for multiple items.",
    )
    ui_parser.add_argument(
        "--output",
        choices=("pretty", "json"),
        default="pretty",
        help="Final summary format after the interactive session completes.",
    )
    ui_parser.add_argument(
        "--write-output",
        help="Optional file path to persist the final run summary as JSON.",
    )
    _add_backend_arguments(ui_parser)
    _add_language_argument(ui_parser)
    ui_parser.set_defaults(backend="glm")

    return parser


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments and dispatch to the selected subcommand handler."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "run":
        return _run_command(args)
    if args.command == "show-run":
        return _show_run_command(args)
    if args.command == "show-skills":
        return _show_skills_command(args)
    if args.command == "show-memory":
        return _show_memory_command(args)
    if args.command == "resolve-run":
        return _resolve_run_command(args)
    if args.command == "llm-smoke":
        return _llm_smoke_command(args)
    if args.command == "ui":
        return _ui_command(args)
    parser.error(f"unsupported command: {args.command}")
    return 2


def _run_command(args: argparse.Namespace) -> int:
    """Execute one end-to-end pipeline run from CLI arguments and emit the final summary."""
    workspace_root = Path(args.workspace_root)
    workspace_root.mkdir(parents=True, exist_ok=True)
    canonical_workspace = Path(args.canonical_workspace) if args.canonical_workspace else workspace_root / "canonical"
    workspace = RunWorkspace(workspace_root)
    runner = _build_runner(args, workspace, canonical_workspace)
    explicit_fields = {
        "success_criteria": list(args.success_criteria),
        "key_constraints": list(args.key_constraints),
        "explicit_non_goals": list(args.explicit_non_goals),
    }
    outcome = runner.run_task(
        args.task,
        explicit_fields=explicit_fields,
        gate_inputs=_load_gate_inputs(args),
    )
    payload = _pipeline_outcome_payload(workspace, outcome)
    _emit_payload(payload, output_mode=args.output, output_path=args.write_output, language=args.lang)
    return 0 if outcome.status == "succeeded" else 1


def _show_run_command(args: argparse.Namespace) -> int:
    """Load a persisted run summary and print it in the requested output format."""
    workspace = RunWorkspace(Path(args.workspace_root))
    payload = _run_summary_payload(workspace, args.run_id)
    _emit_payload(payload, output_mode=args.output, output_path=None, language=args.lang)
    return 0


def _show_skills_command(args: argparse.Namespace) -> int:
    """Load persisted skill governance artifacts and render them for inspection."""
    workspace = RunWorkspace(Path(args.workspace_root))
    payload = _skills_payload(workspace)
    _emit_payload(payload, output_mode=args.output, output_path=None, language=args.lang)
    return 0


def _show_memory_command(args: argparse.Namespace) -> int:
    """Load persisted long-term memories and render them for inspection."""
    workspace = RunWorkspace(Path(args.workspace_root))
    payload = _memory_payload(workspace)
    _emit_payload(payload, output_mode=args.output, output_path=None, language=args.lang)
    return 0


def _resolve_run_command(args: argparse.Namespace) -> int:
    """Choose one intervention option for a persisted run and resume the pipeline from that route."""
    workspace_root = Path(args.workspace_root)
    workspace_root.mkdir(parents=True, exist_ok=True)
    canonical_workspace = Path(args.canonical_workspace) if args.canonical_workspace else workspace_root / "canonical"
    workspace = RunWorkspace(workspace_root)
    runner = _build_runner(args, workspace, canonical_workspace)
    outcome = runner.resolve_intervention(
        args.run_id,
        option_id=args.option_id,
        selected_by=args.selected_by,
        review_notes=args.review_notes,
        gate_inputs=_load_gate_inputs(args),
        attempt_no=args.attempt_no,
    )
    payload = _pipeline_outcome_payload(workspace, outcome)
    _emit_payload(payload, output_mode=args.output, output_path=args.write_output, language=args.lang)
    return 0 if outcome.status == "succeeded" else 1


def _llm_smoke_command(args: argparse.Namespace) -> int:
    """Call the configured backend directly and print a normalized smoke-test payload."""
    backend = _build_backend(args)
    completion = backend.complete_text(
        [
            {
                "role": "user",
                "content": args.prompt,
            }
        ],
        temperature=0.1,
        max_tokens=400,
    )
    payload = {
        "requested_model": completion.requested_model,
        "resolved_model": completion.resolved_model,
        "input_tokens": completion.input_tokens,
        "output_tokens": completion.output_tokens,
        "content": completion.content,
    }
    _emit_payload(payload, output_mode=args.output, output_path=None, language=args.lang)
    return 0


def _ui_command(args: argparse.Namespace) -> int:
    """Launch the interactive terminal UI and run the pipeline with live gate interaction."""
    ui = TerminalUI(language=args.lang)
    if getattr(ui, "is_full_screen", False):
        try:
            return ui.run_pipeline_session(
                args,
                build_runner=_build_runner,
                workspace_factory=RunWorkspace,
                payload_builder=_pipeline_outcome_payload,
            )
        finally:
            shutdown = getattr(ui, "shutdown", None)
            if shutdown is not None:
                shutdown()
    workspace_root = Path(args.workspace_root)
    canonical_workspace = Path(args.canonical_workspace) if args.canonical_workspace else workspace_root / "canonical"
    ui.configure_session(
        workspace_root=str(workspace_root),
        canonical_workspace=str(canonical_workspace),
        backend=args.backend,
        model=(args.glm_model if args.backend == "glm" else None),
    )
    try:
        task, explicit_fields = ui.collect_task_spec(
            task=args.task,
            success_criteria=list(args.success_criteria),
            key_constraints=list(args.key_constraints),
            explicit_non_goals=list(args.explicit_non_goals),
        )
    except KeyboardInterrupt:
        print()
        return 130

    workspace_root.mkdir(parents=True, exist_ok=True)
    workspace = RunWorkspace(workspace_root)
    runner = _build_runner(
        args,
        workspace,
        canonical_workspace,
        gate_driver=ui,
        event_sink=ui.handle_event,
    )
    try:
        outcome = runner.run_task(task, explicit_fields=explicit_fields)
    except KeyboardInterrupt:
        print()
        return 130

    payload = _pipeline_outcome_payload(workspace, outcome)
    if args.write_output:
        Path(args.write_output).write_text(
            json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n",
            encoding="utf-8",
        )
    if args.output == "json":
        print(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True))
    else:
        ui.render_summary(payload)
    try:
        return 0 if outcome.status == "succeeded" else 1
    finally:
        shutdown = getattr(ui, "shutdown", None)
        if shutdown is not None:
            shutdown()


def _add_backend_arguments(parser: argparse.ArgumentParser, *, include_stub: bool = True) -> None:
    """Attach shared backend-selection arguments to a CLI subcommand parser."""
    parser.add_argument(
        "--backend",
        choices=("stub", "glm") if include_stub else ("glm",),
        default="stub" if include_stub else "glm",
        help="Agent backend to use for AI-role phases.",
    )
    parser.add_argument(
        "--glm-model",
        default="glm-5",
        help="Provider model code to request from GLM-compatible chat completions.",
    )
    parser.add_argument(
        "--glm-fallback-model",
        default="",
        help="Optional fallback provider model code when the primary code is unsupported.",
    )
    parser.add_argument(
        "--glm-api-key-env",
        default="ZHIPUAI_API_KEY",
        help="Environment variable that stores the GLM API key.",
    )
    parser.add_argument(
        "--glm-endpoint",
        default="https://open.bigmodel.cn/api/paas/v4/chat/completions",
        help="GLM chat completions endpoint.",
    )


def _add_language_argument(parser: argparse.ArgumentParser) -> None:
    """Attach the shared terminal language selector to a CLI subcommand parser."""
    parser.add_argument(
        "--lang",
        choices=("en", "zh"),
        default="en",
        help="Language for human-facing terminal output.",
    )


def _build_backend(args: argparse.Namespace) -> GLMBackend:
    """Instantiate the configured GLM backend from CLI arguments and environment variables."""
    return GLMBackend.from_env(
        api_key_env=args.glm_api_key_env,
        api_model=args.glm_model,
        fallback_api_model=args.glm_fallback_model or None,
        endpoint=args.glm_endpoint,
    )


def _build_runner(
    args: argparse.Namespace,
    workspace: RunWorkspace,
    canonical_workspace: Path,
    *,
    gate_driver: Any | None = None,
    event_sink: Any | None = None,
) -> PipelineRunner:
    """Compose a PipelineRunner whose role agents use the backend selected on the CLI."""
    steward = Steward(workspace, language=args.lang)
    contract_preflight = ContractPreflight(language=args.lang)
    implementation_preflight = ImplementationPreflight(language=args.lang)
    if args.backend == "stub":
        return PipelineRunner(
            workspace,
            canonical_workspace,
            steward=steward,
            architect=Architect(language=args.lang),
            contract_preflight=contract_preflight,
            tester=Tester(language=args.lang),
            implementation_preflight=implementation_preflight,
            gate_driver=gate_driver,
            event_sink=event_sink,
        )

    backend = _build_backend(args)
    return PipelineRunner(
        workspace,
        canonical_workspace,
        steward=steward,
        architect=Architect(backend=backend, language=args.lang),
        contract_preflight=contract_preflight,
        tester=Tester(backend=backend, language=args.lang),
        executor=Executor(canonical_workspace, backend=backend, language=args.lang),
        implementation_preflight=implementation_preflight,
        validator=Validator(judge=Judge(backend=backend)),
        gate_driver=gate_driver,
        event_sink=event_sink,
    )


def _load_gate_inputs(args: argparse.Namespace) -> dict[str, Any] | None:
    """Normalize gate-input arguments from files, inline JSON, or repeated CLI flags."""
    if args.gate_inputs_file:
        return _normalize_gate_inputs(json.loads(Path(args.gate_inputs_file).read_text(encoding="utf-8")))
    if args.gate_inputs_json:
        return _normalize_gate_inputs(json.loads(args.gate_inputs_json))

    gate_inputs: dict[str, Any] = {}
    if args.architect_gate_command:
        gate_inputs["architect_gate"] = [list(args.architect_gate_command)]
    if args.tester_gate_command:
        gate_inputs["tester_gate"] = [list(args.tester_gate_command)]
    return gate_inputs or None


def _normalize_gate_inputs(payload: Any) -> dict[str, Any]:
    """Validate the user-supplied gate input payload against supported gate names."""
    if not isinstance(payload, dict):
        raise ValueError("gate inputs must be a JSON object")
    normalized: dict[str, Any] = {}
    for gate_name, commands in payload.items():
        if gate_name not in {"architect_gate", "tester_gate"}:
            raise ValueError(f"unsupported gate name: {gate_name}")
        if not isinstance(commands, list):
            raise ValueError(f"gate input for {gate_name} must be a list")
        normalized[gate_name] = commands
    return normalized


def _pipeline_outcome_payload(workspace: RunWorkspace, outcome: PipelineOutcome) -> dict[str, Any]:
    """Merge the persisted run summary with the terminal PipelineOutcome details."""
    payload = _run_summary_payload(workspace, outcome.run_id)
    payload["final_attempt_no"] = outcome.attempt_no
    payload["route_history"] = outcome.route_history
    validator_report = getattr(outcome, "validator_report", None)
    promotion_report = getattr(outcome, "promotion_report", None)
    dead_letter_snapshot = getattr(outcome, "dead_letter_snapshot", None)
    intervention_briefing = getattr(outcome, "intervention_briefing", None)
    final_recovery_report = getattr(outcome, "final_recovery_report", None)
    resolution_decision = getattr(outcome, "resolution_decision", None)
    promoted_skill = getattr(outcome, "promoted_skill", None)
    payload["validator_report"] = validator_report.to_dict() if validator_report else None
    payload["promotion_report"] = promotion_report.to_dict() if promotion_report else None
    payload["dead_letter_snapshot"] = (
        dead_letter_snapshot.to_dict()
        if dead_letter_snapshot
        else None
    )
    payload["intervention_briefing"] = (
        intervention_briefing.to_dict()
        if intervention_briefing
        else payload.get("intervention_briefing")
    )
    payload["final_recovery_report"] = (
        final_recovery_report.to_dict()
        if final_recovery_report
        else payload.get("final_recovery_report")
    )
    payload["resolution_decision"] = (
        resolution_decision.to_dict()
        if resolution_decision
        else payload.get("resolution_decision")
    )
    payload["promoted_skill"] = (
        promoted_skill.to_dict()
        if promoted_skill
        else payload.get("promoted_skill")
    )
    return payload


def _run_summary_payload(workspace: RunWorkspace, run_id: str) -> dict[str, Any]:
    """Build the stable summary payload returned by CLI inspection commands."""
    manifest = workspace.load_run_manifest(run_id)
    attempts_dir = workspace.run_dir(run_id) / "attempts"
    attempts = sorted(int(path.name) for path in attempts_dir.iterdir() if path.is_dir())
    snapshot_path = workspace.current_architecture_snapshot_path(run_id)
    dead_letter_path = workspace.run_dir(run_id) / "dead_letter_snapshot.json"
    latest_intervention = getattr(workspace, "latest_intervention_briefing_path", None)
    latest_resolution = getattr(workspace, "latest_resolution_decision_path", None)
    latest_final_recovery = getattr(workspace, "latest_final_recovery_report_path", None)
    list_skills = getattr(workspace, "list_skill_records", None)
    intervention_path = latest_intervention(run_id) if callable(latest_intervention) else None
    resolution_path = latest_resolution(run_id) if callable(latest_resolution) else None
    final_recovery_path = latest_final_recovery(run_id) if callable(latest_final_recovery) else None
    promoted_skills = (
        [skill.to_dict() for skill in list_skills() if skill.source_run_id == run_id]
        if callable(list_skills)
        else []
    )
    review_payload = _current_review_surface_payload(workspace, run_id, manifest)
    payload = {
        "run_id": run_id,
        "workspace_root": str(workspace.root),
        "run_dir": str(workspace.run_dir(run_id)),
        "current_task_status": manifest.current_task_status,
        "current_attempt_no": manifest.current_attempt_no,
        "current_intent_version_id": manifest.current_intent_version_id,
        "latest_successful_phase": manifest.latest_successful_phase,
        "retry_budgets": manifest.retry_budgets,
        "total_token_consumption": manifest.total_token_consumption,
        "attempts": attempts,
        "artifact_paths": {
            "intent": str(workspace.current_intent_path(run_id)),
            "manifest": str(workspace.run_dir(run_id) / "run_manifest.json"),
            "phase_journal": str(workspace.run_dir(run_id) / "phase_journal.jsonl"),
            "architecture_snapshot": str(snapshot_path) if snapshot_path.exists() else None,
            "dead_letter_snapshot": str(dead_letter_path) if dead_letter_path.exists() else None,
            "intervention_briefing": str(intervention_path) if intervention_path is not None else None,
            "resolution_decision": str(resolution_path) if resolution_path is not None else None,
            "final_recovery_report": str(final_recovery_path) if final_recovery_path is not None else None,
        },
        "intervention_briefing": (
            workspace.load_intervention_briefing(run_id, int(intervention_path.parent.parent.name)).to_dict()
            if intervention_path is not None and hasattr(workspace, "load_intervention_briefing")
            else None
        ),
        "resolution_decision": (
            workspace.load_resolution_decision(run_id, int(resolution_path.parent.parent.name)).to_dict()
            if resolution_path is not None and hasattr(workspace, "load_resolution_decision")
            else None
        ),
        "final_recovery_report": (
            workspace.load_final_recovery_report(run_id, int(final_recovery_path.parent.parent.name)).to_dict()
            if final_recovery_path is not None and hasattr(workspace, "load_final_recovery_report")
            else None
        ),
        "promoted_skills": promoted_skills,
        "promoted_skill": promoted_skills[-1] if promoted_skills else None,
        **review_payload,
    }
    if dead_letter_path.exists():
        payload["dead_letter_snapshot"] = workspace.load_dead_letter_snapshot(run_id).to_dict()
    return payload


def _current_review_surface_payload(
    workspace: RunWorkspace,
    run_id: str,
    manifest: Any,
) -> dict[str, Any]:
    """Bind the current actionable review surface to the exact owning attempt."""
    payload: dict[str, Any] = {
        "review_surface": "none",
        "review_attempt_no": None,
        "available_review_modes": [],
        "gate_name": None,
        "gate_session": None,
        "gate_briefing": None,
    }
    attempt_no = int(manifest.current_attempt_no or 0)
    if manifest.current_task_status == "waiting_for_human_approval":
        gate_payload = _current_gate_review_payload(workspace, run_id, attempt_no)
        if gate_payload is not None:
            payload.update(gate_payload)
        return payload
    if manifest.current_task_status == "human_intervention_required":
        report_path = (
            workspace.attempt_dir(run_id, attempt_no)
            / "artifacts"
            / workspace.final_recovery_report_relative_path()
        )
        if report_path.exists():
            session_path = (
                workspace.attempt_dir(run_id, attempt_no)
                / "artifacts"
                / workspace.final_recovery_session_relative_path()
            )
            payload.update(
                {
                    "review_surface": "final_report",
                    "review_attempt_no": attempt_no,
                    "final_recovery_report": workspace.load_final_recovery_report(run_id, attempt_no).to_dict(),
                    "final_recovery_session": (
                        workspace.load_final_recovery_session(run_id, attempt_no).to_dict()
                        if session_path.exists()
                        else None
                    ),
                }
            )
    return payload


def _current_gate_review_payload(
    workspace: RunWorkspace,
    run_id: str,
    attempt_no: int,
) -> dict[str, Any] | None:
    """Load the unresolved gate review surface for the current attempt, if any exists."""
    unresolved: list[tuple[str, Any]] = []
    for gate_name in ("architect_gate", "tester_gate"):
        session_path = workspace.attempt_dir(run_id, attempt_no) / "gate_sessions" / f"{gate_name}.json"
        if not session_path.exists():
            continue
        session = workspace.load_gate_session(run_id, attempt_no, gate_name)
        if session.status in {"approved", "rejected"}:
            continue
        unresolved.append((gate_name, session))
    if not unresolved:
        return None
    gate_name, session = sorted(unresolved, key=lambda item: item[1].updated_at, reverse=True)[0]
    briefing = workspace.load_gatekeeper_briefing(run_id, attempt_no, gate_name)
    return {
        "review_surface": "gate_mode_prompt" if session.status == "mode_prompt" else "gate_manual",
        "review_attempt_no": attempt_no,
        "available_review_modes": [
            {"mode": "ai_auto_review", "command": "/auto-review"},
            {"mode": "human_review", "command": "/manual-review"},
        ],
        "gate_name": gate_name,
        "gate_session": session.to_dict(),
        "gate_briefing": briefing.to_dict(),
    }


def _skills_payload(workspace: RunWorkspace) -> dict[str, Any]:
    """Build a stable inspection payload for promoted skills and their governance scorecards."""
    skills = workspace.list_skill_records()
    scorecards = {
        scorecard.skill_id: scorecard
        for scorecard in workspace.list_skill_scorecards()
    }
    usages = workspace.list_skill_usage_records()
    usage_by_skill: dict[str, list[dict[str, Any]]] = {}
    for usage in usages:
        usage_by_skill.setdefault(usage.skill_id, []).append(usage.to_dict())
    return {
        "workspace_root": str(workspace.root),
        "skill_count": len(skills),
        "skills": [
            {
                **skill.to_dict(),
                "scorecard": scorecards.get(skill.skill_id).to_dict() if scorecards.get(skill.skill_id) else None,
                "usage_count": len(usage_by_skill.get(skill.skill_id, [])),
                "recent_usage": usage_by_skill.get(skill.skill_id, [])[-3:],
            }
            for skill in skills
        ],
    }


def _memory_payload(workspace: RunWorkspace) -> dict[str, Any]:
    """Build a stable inspection payload for long-term memories."""
    memories = workspace.list_memory_records()
    return {
        "workspace_root": str(workspace.root),
        "memory_count": len(memories),
        "memories": [memory.to_dict() for memory in memories],
    }


def _emit_payload(
    payload: dict[str, Any],
    *,
    output_mode: str,
    output_path: str | None,
    language: str,
) -> None:
    """Render the payload to stdout and optionally persist the JSON form to disk."""
    rendered = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True)
    if output_path:
        Path(output_path).write_text(rendered + "\n", encoding="utf-8")
    if output_mode == "json":
        print(rendered)
        return
    if "run_id" in payload:
        print(_pretty_payload(payload, language=language))
        return
    if "skill_count" in payload and "skills" in payload:
        print(_pretty_skill_payload(payload, language=language))
        return
    if "memory_count" in payload and "memories" in payload:
        print(_pretty_memory_payload(payload, language=language))
        return
    print(_pretty_generic_payload(payload, language=language))


def _pretty_payload(payload: dict[str, Any], *, language: str) -> str:
    """Render a concise human-readable terminal summary from the run payload."""
    t = Translator(language)
    lines = [
        t.text("run_hud_run_id", run_id=payload["run_id"]),
        t.text("run_summary_status", status=payload["current_task_status"]),
        t.text("run_summary_attempt", attempt=payload["current_attempt_no"]),
        f"intent_version: {payload['current_intent_version_id']}",
        t.text("run_summary_latest_successful_phase", phase=t.phase_label(str(payload["latest_successful_phase"]))),
        t.text("run_summary_run_dir", run_dir=payload["run_dir"]),
    ]
    attempts = payload.get("attempts", [])
    if attempts:
        lines.append(f"attempts: {', '.join(str(item) for item in attempts)}")
    token_consumption = payload.get("total_token_consumption", {})
    if token_consumption:
        lines.append(t.text("run_summary_token_consumption"))
        for role, count in sorted(token_consumption.items()):
            lines.append(f"  {role}: {count}")
    artifact_paths = payload.get("artifact_paths", {})
    if artifact_paths:
        lines.append(t.text("run_summary_artifacts"))
        for name, value in artifact_paths.items():
            if value:
                lines.append(f"  {name}: {value}")
    intervention = payload.get("intervention_briefing")
    if intervention:
        lines.append("intervention_issue_type: " + str(intervention.get("issue_type")))
        lines.append("intervention_recommended_option_id: " + str(intervention.get("recommended_option_id")))
        for option in intervention.get("options", []):
            lines.append(f"  option {option['option_id']}: {option['route_target']} | {option['title']}")
    review_surface = payload.get("review_surface")
    if review_surface and review_surface != "none":
        lines.append(f"review_surface: {review_surface}")
        lines.append(f"review_attempt_no: {payload.get('review_attempt_no')}")
    final_recovery = payload.get("final_recovery_report")
    if final_recovery:
        lines.append("final_recovery_route_target: " + str(final_recovery.get("recommended_route_target")))
        lines.append("final_recovery_stop_reason: " + str(final_recovery.get("stop_reason")))
    resolution = payload.get("resolution_decision")
    if resolution:
        lines.append("resolution_option_id: " + str(resolution.get("option_id")))
        lines.append("resolution_route_target: " + str(resolution.get("route_target")))
    promoted_skills = payload.get("promoted_skills", [])
    if promoted_skills:
        lines.append("promoted_skills:")
        for skill in promoted_skills:
            lines.append(f"  - {skill['skill_id']}: {skill['title']}")
    return "\n".join(lines)


def _pretty_generic_payload(payload: dict[str, Any], *, language: str) -> str:
    """Render a generic human-readable payload for non-run commands such as smoke tests."""
    t = Translator(language)
    key_map = {
        "requested_model": t.text("generic_requested_model"),
        "resolved_model": t.text("generic_resolved_model"),
        "input_tokens": t.text("generic_input_tokens"),
        "output_tokens": t.text("generic_output_tokens"),
        "content": t.text("generic_content"),
    }
    return "\n".join(f"{key_map.get(key, key)}: {value}" for key, value in payload.items())


def _pretty_skill_payload(payload: dict[str, Any], *, language: str) -> str:
    """Render a concise human-readable summary for the skill governance store."""
    header = "技能库" if language == "zh" else "Skills"
    count_label = "技能数" if language == "zh" else "skill_count"
    status_label = "状态" if language == "zh" else "status"
    score_label = "治理分" if language == "zh" else "effectiveness"
    usage_label = "使用次数" if language == "zh" else "usage_count"
    lines = [f"{header}:", f"{count_label}: {payload['skill_count']}"]
    for skill in payload.get("skills", []):
        scorecard = skill.get("scorecard") or {}
        lines.append(
            f"- {skill['skill_id']} | {skill['title']} | {status_label}: {skill['status']} | "
            f"{score_label}: {scorecard.get('effectiveness_score', 0)} | {usage_label}: {skill.get('usage_count', 0)}"
        )
    return "\n".join(lines)


def _pretty_memory_payload(payload: dict[str, Any], *, language: str) -> str:
    """Render a concise human-readable summary for long-term memory records."""
    header = "长期记忆" if language == "zh" else "Memories"
    count_label = "记忆数" if language == "zh" else "memory_count"
    lines = [f"{header}:", f"{count_label}: {payload['memory_count']}"]
    for memory in payload.get("memories", []):
        lines.append(
            f"- {memory['memory_id']} | {memory['memory_type']} | {memory['source_phase']} | {memory['summary']}"
        )
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
