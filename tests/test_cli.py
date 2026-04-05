"""CLI tests for the close_claw package."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from close_claw.cli import _build_runner, main
from close_claw.llm_backend import LLMCompletion
from close_claw.models import (
    InterventionBriefing,
    InterventionOption,
    MemoryRecord,
    ResolutionDecision,
    SkillRecord,
    SkillScorecard,
    SkillSeed,
    utc_now,
)
from close_claw.workspace import RunWorkspace


class _SmokeBackend:
    """Minimal backend stub used to test the CLI smoke-test command."""

    def complete_text(self, messages, *, temperature=None, max_tokens=None):  # noqa: ANN001
        """Return a normalized completion payload for the CLI smoke test."""
        return LLMCompletion(
            content="smoke ok",
            requested_model="GLM-5.1",
            resolved_model="fake-glm-5.1",
            input_tokens=12,
            output_tokens=6,
            raw_response={"messages": messages},
        )


def test_cli_run_executes_pipeline_and_writes_output_file(capsys) -> None:  # noqa: ANN001
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        output_path = root / "result.json"
        exit_code = main(
            [
                "run",
                "--workspace-root",
                str(root / "runtime"),
                "--task",
                "Build payment service",
                "--success-criteria",
                "tests pass",
                "--key-constraints",
                "python only",
                "--key-constraints",
                "docker validation only",
                "--architect-gate-command",
                "/approve architect approved",
                "--tester-gate-command",
                "/approve tester approved",
                "--output",
                "json",
                "--write-output",
                str(output_path),
            ]
        )

        captured = json.loads(capsys.readouterr().out)
        written = json.loads(output_path.read_text(encoding="utf-8"))

        assert exit_code == 0
        assert captured["current_task_status"] == "succeeded"
        assert captured["artifact_paths"]["architecture_snapshot"] is not None
        assert written["run_id"] == captured["run_id"]


def test_cli_run_accepts_nested_gate_inputs_json_for_retry_flow(capsys) -> None:  # noqa: ANN001
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        gate_inputs = json.dumps(
            {
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/reject add more executable tests"], ["/approve tester approved"]],
            }
        )
        exit_code = main(
            [
                "run",
                "--workspace-root",
                str(root / "runtime"),
                "--task",
                "Build reporting service",
                "--success-criteria",
                "tests pass",
                "--key-constraints",
                "python only",
                "--key-constraints",
                "docker validation only",
                "--gate-inputs-json",
                gate_inputs,
                "--output",
                "json",
            ]
        )

        captured = json.loads(capsys.readouterr().out)

        assert exit_code == 0
        assert captured["current_task_status"] == "succeeded"
        assert captured["current_attempt_no"] == 2
        assert captured["final_attempt_no"] == 2


def test_cli_show_run_prints_persisted_summary(capsys) -> None:  # noqa: ANN001
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        runtime_root = root / "runtime"
        run_exit_code = main(
            [
                "run",
                "--workspace-root",
                str(runtime_root),
                "--task",
                "Build audit service",
                "--success-criteria",
                "tests pass",
                "--key-constraints",
                "python only",
                "--key-constraints",
                "docker validation only",
                "--architect-gate-command",
                "/approve architect approved",
                "--tester-gate-command",
                "/approve tester approved",
                "--output",
                "json",
            ]
        )
        run_payload = json.loads(capsys.readouterr().out)

        show_exit_code = main(
            [
                "show-run",
                "--workspace-root",
                str(runtime_root),
                "--run-id",
                run_payload["run_id"],
                "--output",
                "json",
            ]
        )
        show_payload = json.loads(capsys.readouterr().out)

        assert run_exit_code == 0
        assert show_exit_code == 0
        assert show_payload["run_id"] == run_payload["run_id"]
        assert show_payload["current_task_status"] == "succeeded"
        assert show_payload["artifact_paths"]["manifest"].endswith("run_manifest.json")


def test_cli_show_run_includes_intervention_and_promoted_skill_payloads(capsys) -> None:  # noqa: ANN001
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root / "runtime")
        run_id = workspace.create_run(current_task_status="human_intervention_required")
        attempt_no = workspace.create_attempt(run_id)
        manifest = workspace.load_run_manifest(run_id)
        manifest.current_task_status = "human_intervention_required"
        manifest.current_intent_version_id = "v-1"
        workspace.save_run_manifest(run_id, manifest)
        briefing = InterventionBriefing(
            run_id=run_id,
            attempt_no=attempt_no,
            source_phase="implementation_preflight",
            issue_type="undeclared_dependency",
            failure_reason="missing pygame",
            diagnosis_summary="dependency missing",
            recommended_option_id="remove_undeclared_dependency_via_executor",
            options=[
                InterventionOption(
                    option_id="remove_undeclared_dependency_via_executor",
                    title="Remove pygame",
                    summary="rewrite implementation without pygame",
                    route_target="executor",
                    change_request="remove pygame",
                    rationale="stay framework-free",
                    evidence_focus=["pygame", "dependency_requirements"],
                    skill_seed=SkillSeed(
                        title="Avoid undeclared dependencies",
                        skill_type="runtime_dependency_avoidance",
                        target_roles=["executor"],
                        problem_pattern="generated code imported undeclared dependency",
                        resolution_pattern="rewrite using stdlib only",
                        match_terms=["pygame", "undeclared dependency"],
                        success_signals=["preflight passed"],
                    ),
                )
            ],
            evidence_refs=["artifacts/implementation_preflight.json"],
            generated_by="steward",
            generated_at=utc_now(),
        )
        decision = ResolutionDecision(
            run_id=run_id,
            source_attempt_no=attempt_no,
            next_attempt_no=attempt_no + 1,
            source_phase="implementation_preflight",
            option_id="remove_undeclared_dependency_via_executor",
            route_target="executor",
            change_request="remove pygame",
            selected_by="tester",
            review_notes="prefer stdlib",
            carry_skill_forward=True,
            skill_seed=briefing.options[0].skill_seed,
            validator_feedback_ref=None,
            selected_at=utc_now(),
        )
        skill = SkillRecord(
            skill_id="runtime-dependency-avoidance-avoid-undeclared-dependencies",
            title="Avoid undeclared dependencies",
            skill_type="runtime_dependency_avoidance",
            source_run_id=run_id,
            source_attempt_no=2,
            source_option_id=decision.option_id,
            target_roles=["executor"],
            problem_pattern="generated code imported undeclared dependency",
            resolution_pattern="rewrite using stdlib only",
            match_terms=["pygame", "undeclared dependency"],
            success_signals=["preflight passed"],
            status="active",
            created_at=utc_now(),
        )
        workspace.save_intervention_briefing(run_id, attempt_no, briefing)
        workspace.save_resolution_decision(run_id, attempt_no, decision)
        workspace.save_skill_record(skill)

        exit_code = main(
            [
                "show-run",
                "--workspace-root",
                str(root / "runtime"),
                "--run-id",
                run_id,
                "--output",
                "json",
            ]
        )

        payload = json.loads(capsys.readouterr().out)

        assert exit_code == 0
        assert payload["intervention_briefing"]["issue_type"] == "undeclared_dependency"
        assert payload["resolution_decision"]["option_id"] == "remove_undeclared_dependency_via_executor"
        assert payload["promoted_skills"][0]["skill_id"] == skill.skill_id
        assert payload["artifact_paths"]["intervention_briefing"].endswith("intervention_briefing.json")
        assert payload["artifact_paths"]["resolution_decision"].endswith("resolution_decision.json")


def test_cli_show_skills_and_memory_render_governance_payloads(capsys) -> None:  # noqa: ANN001
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root / "runtime")
        skill = SkillRecord(
            skill_id="runtime-dependency-avoidance",
            title="Avoid undeclared dependencies",
            skill_type="runtime_dependency_avoidance",
            source_run_id="run-skill",
            source_attempt_no=2,
            source_option_id="remove_undeclared_dependency_via_executor",
            target_roles=["executor"],
            problem_pattern="generated code imported undeclared dependency",
            resolution_pattern="rewrite using stdlib only",
            match_terms=["pygame", "undeclared dependency"],
            success_signals=["preflight passed"],
            status="active",
            created_at=utc_now(),
        )
        scorecard = SkillScorecard(
            skill_id=skill.skill_id,
            status="active",
            total_uses=2,
            success_count=2,
            failure_count=0,
            human_intervention_count=0,
            total_input_tokens=300,
            total_output_tokens=120,
            total_retry_count=0,
            total_gate_rejections=0,
            average_selection_score=0.9,
            effectiveness_score=0.93,
            retirement_recommended=False,
            rationale="seeded from successful intervention",
            updated_at=utc_now(),
        )
        memory = MemoryRecord(
            memory_id="resolution-run-skill-2-runtime-skill",
            memory_type="resolution_success",
            source_run_id="run-skill",
            source_attempt_no=2,
            source_phase="executor",
            target_roles=["executor"],
            summary="Human-selected stdlib rewrite succeeded.",
            problem_pattern="remove pygame dependency",
            resolution_summary="rewrite using stdlib only",
            linked_skill_ids=[skill.skill_id],
            keywords=["pygame", "stdlib", "success"],
            evidence_refs=["attempts/2/artifacts/resolution_decision.json"],
            outcome="succeeded",
            created_at=utc_now(),
        )
        workspace.save_skill_record(skill)
        workspace.save_skill_scorecard(scorecard)
        workspace.save_memory_record(memory)

        skills_exit_code = main(
            [
                "show-skills",
                "--workspace-root",
                str(root / "runtime"),
                "--output",
                "json",
            ]
        )
        skills_payload = json.loads(capsys.readouterr().out)

        memory_exit_code = main(
            [
                "show-memory",
                "--workspace-root",
                str(root / "runtime"),
                "--output",
                "json",
            ]
        )
        memory_payload = json.loads(capsys.readouterr().out)

        assert skills_exit_code == 0
        assert memory_exit_code == 0
        assert skills_payload["skill_count"] == 1
        assert skills_payload["skills"][0]["scorecard"]["effectiveness_score"] == 0.93
        assert memory_payload["memory_count"] == 1
        assert memory_payload["memories"][0]["linked_skill_ids"] == [skill.skill_id]


def test_cli_llm_smoke_uses_backend(capsys, monkeypatch) -> None:  # noqa: ANN001
    """Verify that the CLI can invoke the configured backend directly for smoke testing."""
    monkeypatch.setattr("close_claw.cli._build_backend", lambda args: _SmokeBackend())  # noqa: ARG005

    exit_code = main(
        [
            "llm-smoke",
            "--backend",
            "glm",
            "--prompt",
            "say hello",
            "--output",
            "json",
        ]
    )

    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert payload["resolved_model"] == "fake-glm-5.1"
    assert payload["content"] == "smoke ok"


def test_cli_build_runner_passes_language_only_to_chinese_mode_overrides() -> None:
    with TemporaryDirectory() as temp_dir:
        runtime_root = Path(temp_dir) / "runtime"
        workspace = RunWorkspace(runtime_root)
        args = argparse.Namespace(
            backend="stub",
            lang="zh",
        )

        runner = _build_runner(args, workspace, runtime_root / "canonical")

        assert runner.steward.language == "zh"
        assert runner.architect.language == "zh"
        assert runner.tester.language == "zh"
        assert runner.contract_preflight.language == "zh"
        assert runner.implementation_preflight.language == "zh"
