"""Milestone tests for architecture snapshot consumption."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from close_claw.context_builder import ContextPackBuilder
from close_claw.execution_layer import Architect
from tests.factories import make_intent_version, make_snapshot
from close_claw.workspace import RunWorkspace


def test_architect_context_builder_consumes_saved_architecture_snapshot() -> None:
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()
        intent = make_intent_version("arch-milestone")
        intent.task_goal = "Build payments reconciliation engine"
        intent.refresh_sha256()
        workspace.save_intent_version(run_id, intent)
        workspace.save_current_architecture_snapshot(run_id, make_snapshot("arch-milestone"))
        attempt_no = workspace.create_attempt(run_id)

        context = ContextPackBuilder(workspace).build_for_architect(run_id, attempt_no)
        contract = Architect().generate_contract(context)

        assert "current_architecture_snapshot" in context.selected_fields
        assert context.selected_fields["current_architecture_snapshot"]["module_boundaries"] == [
            "module-arch-milestone"
        ]
        assert contract.review_metadata.conflict_with_existing_arch is not None
        assert "IntentVersion takes precedence" in contract.review_metadata.change_necessity_explanation
