"""Property-oriented tests for stage 7 promotion behavior."""

from __future__ import annotations

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory

from hypothesis import given, strategies as st

from close_claw.models import ChangedFile, MergeCandidate, utc_now
from close_claw.promotion_layer import Promotion
from close_claw.workspace import RunWorkspace
from tests.factories import make_intent_version, make_side_effect_marker, make_validator_report


def _tree_fingerprint(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if ".git" in path.parts:
            continue
        digest.update(str(path.relative_to(root)).encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _merge_candidate(
    canonical_workspace: Path,
    *,
    changed_files: list[ChangedFile],
    seed: str = "promotion",
) -> MergeCandidate:
    intent = make_intent_version(seed)
    return MergeCandidate(
        intent_version_id=intent.intent_version_id,
        base_revision="workspace-no-git",
        base_tree_fingerprint=_tree_fingerprint(canonical_workspace),
        changed_files=changed_files,
        change_summary=f"promotion change {seed}",
        entry_point=changed_files[0].path,
        run_command="python src/app.py",
        contract_version_ref="contract_pack.json",
        generated_at=utc_now(),
    )


def test_promotion_rejects_stale_baselines_and_routes_back_to_executor() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root / "run_workspace")
        canonical_workspace = root / "canonical_workspace"
        (canonical_workspace / "src").mkdir(parents=True, exist_ok=True)
        (canonical_workspace / "src" / "existing.py").write_text("print('base')\n", encoding="utf-8")

        run_id = workspace.create_run()
        attempt_no = workspace.create_attempt(run_id)
        candidate = _merge_candidate(
            canonical_workspace,
            changed_files=[
                ChangedFile(
                    path="src/promoted.py",
                    operation="add",
                    content="print('promoted')\n",
                    diff=None,
                )
            ],
            seed="stale",
        )
        candidate.base_tree_fingerprint = "stale-fingerprint"
        candidate.refresh_sha256()
        workspace.save_merge_candidate(run_id, attempt_no, candidate)

        result = Promotion(workspace, canonical_workspace).promote(run_id, attempt_no, make_validator_report("stale"))

        assert result.apply_success is False
        assert result.baseline_check_pass is False
        assert result.next_state == "return_to_executor"
        assert result.dry_run_result["reason"] == "repo_drift"
        assert not (canonical_workspace / "src" / "promoted.py").exists()


def test_promotion_runs_dry_run_and_regression_validation_before_success() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root / "run_workspace")
        canonical_workspace = root / "canonical_workspace"
        (canonical_workspace / "src").mkdir(parents=True, exist_ok=True)
        (canonical_workspace / "src" / "existing.py").write_text(
            "import math\n\n\ndef keep() -> int:\n    return 1\n",
            encoding="utf-8",
        )

        run_id = workspace.create_run()
        attempt_no = workspace.create_attempt(run_id)
        candidate = _merge_candidate(
            canonical_workspace,
            changed_files=[
                ChangedFile(
                    path="src/promoted.py",
                    operation="add",
                    content="def promoted() -> str:\n    return 'ok'\n",
                    diff=None,
                )
            ],
            seed="success",
        )
        workspace.save_merge_candidate(run_id, attempt_no, candidate)

        calls: list[Path] = []

        def regression_validator(root_path: Path) -> dict[str, object]:
            calls.append(root_path)
            assert (root_path / "src" / "promoted.py").exists()
            return {"passed": True, "validator": "executed"}

        promotion = Promotion(workspace, canonical_workspace, regression_validator=regression_validator)
        result = promotion.promote(run_id, attempt_no, make_validator_report("success"))
        saved_report = workspace.load_attempt_artifact(run_id, attempt_no, "promotion_report")
        snapshot = workspace.load_current_architecture_snapshot(run_id)

        assert len(calls) == 1
        assert result.apply_success is True
        assert result.rollback_triggered is False
        assert result.dry_run_result["passed"] is True
        assert result.post_apply_validation["validator"] == "executed"
        assert (canonical_workspace / "src" / "promoted.py").read_text(encoding="utf-8") == (
            "def promoted() -> str:\n    return 'ok'\n"
        )
        assert snapshot is not None
        assert snapshot.snapshot_version == "v-1"
        assert (workspace.run_dir(run_id) / "architecture_snapshots" / "v-1.json").exists()
        assert saved_report.sha256 == result.sha256


@given(side_effect_class=st.sampled_from(["idempotent_only", "irreversible_manual"]))
def test_promotion_disallows_automatic_success_claim_for_non_reversible_side_effects(
    side_effect_class: str,
) -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root / "run_workspace")
        canonical_workspace = root / "canonical_workspace"
        (canonical_workspace / "src").mkdir(parents=True, exist_ok=True)
        (canonical_workspace / "src" / "existing.py").write_text("print('base')\n", encoding="utf-8")

        run_id = workspace.create_run()
        attempt_no = workspace.create_attempt(run_id)
        marker = make_side_effect_marker(side_effect_class)
        marker.side_effect_class = side_effect_class
        marker.committed = True
        marker.commit_timestamp = utc_now()
        marker.refresh_sha256()
        workspace.update_side_effect_markers(run_id, [marker])

        candidate = _merge_candidate(
            canonical_workspace,
            changed_files=[
                ChangedFile(
                    path="src/promoted.py",
                    operation="add",
                    content="print('promoted')\n",
                    diff=None,
                )
            ],
            seed=side_effect_class,
        )
        workspace.save_merge_candidate(run_id, attempt_no, candidate)

        promotion = Promotion(
            workspace,
            canonical_workspace,
            regression_validator=lambda _: {"passed": False, "reason": "smoke check failed"},
        )
        result = promotion.promote(run_id, attempt_no, make_validator_report(side_effect_class))
        updated_marker = workspace.load_side_effect_markers(run_id)[0]

        assert result.apply_success is False
        assert result.rollback_triggered is True
        assert result.rollback_success is None
        assert result.next_state == "human_intervention_required"
        assert result.post_apply_validation["rollback_audit"]["success"] is True
        assert result.post_apply_validation["side_effect_handling"]["manual_intervention_required"] is True
        assert updated_marker.manual_intervention_required is True
        assert updated_marker.rollback_status == "not_applicable"
        assert not (canonical_workspace / "src" / "promoted.py").exists()


def test_promotion_rollback_is_auditable_and_restores_workspace() -> None:
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root / "run_workspace")
        canonical_workspace = root / "canonical_workspace"
        (canonical_workspace / "src").mkdir(parents=True, exist_ok=True)
        original_path = canonical_workspace / "src" / "existing.py"
        original_content = "print('base')\n"
        original_path.write_text(original_content, encoding="utf-8")

        run_id = workspace.create_run()
        attempt_no = workspace.create_attempt(run_id)
        marker = make_side_effect_marker("reversible")
        marker.side_effect_class = "reversible"
        marker.committed = True
        marker.commit_timestamp = utc_now()
        marker.refresh_sha256()
        workspace.update_side_effect_markers(run_id, [marker])

        candidate = _merge_candidate(
            canonical_workspace,
            changed_files=[
                ChangedFile(
                    path="src/existing.py",
                    operation="modify",
                    content="print('broken after apply')\n",
                    diff=None,
                )
            ],
            seed="rollback",
        )
        workspace.save_merge_candidate(run_id, attempt_no, candidate)

        promotion = Promotion(
            workspace,
            canonical_workspace,
            regression_validator=lambda _: {"passed": False, "reason": "post apply validation failed"},
        )
        result = promotion.promote(run_id, attempt_no, make_validator_report("rollback"))
        updated_marker = workspace.load_side_effect_markers(run_id)[0]
        audit = result.post_apply_validation["rollback_audit"]

        assert result.apply_success is False
        assert result.rollback_triggered is True
        assert result.rollback_success is True
        assert result.next_state == "return_to_executor"
        assert original_path.read_text(encoding="utf-8") == original_content
        assert audit["success"] is True
        assert audit["restored_files"] == ["src/existing.py"]
        assert audit["failed_paths"] == []
        assert updated_marker.rollback_status == "succeeded"
        assert updated_marker.manual_intervention_required is False
