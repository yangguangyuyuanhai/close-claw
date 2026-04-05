"""Promotion-layer components for stage 7.

Promotion is the only layer allowed to mutate the canonical workspace:

- It verifies the baseline has not drifted.
- It dry-runs the apply, then performs the real apply.
- It handles regression validation, rollback, and architecture snapshot emission.

Keeping this responsibility isolated prevents Executors or Validators from becoming
write-capable god classes.
"""

from __future__ import annotations

import ast
import hashlib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable

from .models import (
    CurrentArchitectureSnapshot,
    ExternalInteraction,
    InterfaceDefinition,
    MergeCandidate,
    ModuleBoundary,
    PromotionReport,
    SideEffectMarker,
    ValidatorReport,
    utc_now,
)
from .workspace import RunWorkspace


RegressionValidator = Callable[[Path], dict[str, Any]]

_VALID_SIDE_EFFECT_CLASSES = {
    "reversible",
    "compensatable",
    "idempotent_only",
    "irreversible_manual",
}


class Promotion:
    """Promote validated merge candidates into the canonical workspace.

    This class owns safe apply mechanics only. It does not decide whether a phase
    should run next; that remains a control-plane concern.
    """

    def __init__(
        self,
        workspace: RunWorkspace,
        canonical_workspace: str | Path,
        *,
        regression_validator: RegressionValidator | None = None,
    ) -> None:
        """Bind promotion to the workspace and canonical root plus optional regression validator."""
        self.workspace = workspace
        self.canonical_workspace = Path(canonical_workspace)
        self.regression_validator = regression_validator or self._default_regression_validator
        self.canonical_workspace.mkdir(parents=True, exist_ok=True)

    def promote(self, run_id: str, attempt_no: int, validator_report: ValidatorReport) -> PromotionReport:
        """Apply a validated merge candidate, or emit a rollback-aware PromotionReport on failure."""
        merge_candidate = self.workspace.load_merge_candidate(run_id, attempt_no)
        side_effect_markers = self.workspace.load_side_effect_markers(run_id)
        side_effect_ref = str(self.workspace.run_dir(run_id) / "side_effect_markers.json")

        if not validator_report.machine_gate_pass:
            return self._persist_report(
                run_id,
                attempt_no,
                PromotionReport(
                    attempt_no=attempt_no,
                    apply_success=False,
                    baseline_check_pass=False,
                    conflict_detected=False,
                    dry_run_result={"passed": False, "reason": "validator_report_not_approved"},
                    post_apply_validation={},
                    rollback_triggered=False,
                    rollback_success=None,
                    next_state="blocked_by_validator",
                    conflict_summary="validated context is required before promotion",
                    side_effect_markers_ref=side_effect_ref,
                    generated_at=utc_now(),
                ),
            )

        baseline_check_pass = (
            merge_candidate.base_revision == self._base_revision()
            and merge_candidate.base_tree_fingerprint == self._tree_fingerprint()
        )
        if not baseline_check_pass:
            return self._persist_report(
                run_id,
                attempt_no,
                PromotionReport(
                    attempt_no=attempt_no,
                    apply_success=False,
                    baseline_check_pass=False,
                    conflict_detected=True,
                    dry_run_result={"passed": False, "reason": "repo_drift"},
                    post_apply_validation={},
                    rollback_triggered=False,
                    rollback_success=None,
                    next_state="return_to_executor",
                    conflict_summary="canonical workspace drift detected",
                    side_effect_markers_ref=side_effect_ref,
                    generated_at=utc_now(),
                ),
            )

        dry_run_result = self._dry_run_apply(merge_candidate)
        if not dry_run_result["passed"]:
            return self._persist_report(
                run_id,
                attempt_no,
                PromotionReport(
                    attempt_no=attempt_no,
                    apply_success=False,
                    baseline_check_pass=True,
                    conflict_detected=True,
                    dry_run_result=dry_run_result,
                    post_apply_validation={},
                    rollback_triggered=False,
                    rollback_success=None,
                    next_state="return_to_executor",
                    conflict_summary=dry_run_result["reason"],
                    side_effect_markers_ref=side_effect_ref,
                    generated_at=utc_now(),
                ),
            )

        backups = self._apply_merge_candidate(merge_candidate)
        post_apply_validation = self.regression_validator(self.canonical_workspace)
        if post_apply_validation.get("passed", False):
            snapshot_version = self._next_snapshot_version(run_id)
            snapshot = self._build_architecture_snapshot(snapshot_version)
            snapshot_path = self.workspace.save_current_architecture_snapshot(run_id, snapshot)
            post_apply_validation = {
                **post_apply_validation,
                "snapshot_ref": str(snapshot_path),
                "snapshot_version": snapshot.snapshot_version,
            }
            return self._persist_report(
                run_id,
                attempt_no,
                PromotionReport(
                    attempt_no=attempt_no,
                    apply_success=True,
                    baseline_check_pass=True,
                    conflict_detected=False,
                    dry_run_result=dry_run_result,
                    post_apply_validation=post_apply_validation,
                    rollback_triggered=False,
                    rollback_success=None,
                    next_state="completed",
                    conflict_summary=None,
                    side_effect_markers_ref=side_effect_ref,
                    generated_at=utc_now(),
                ),
            )

        rollback_audit = self._rollback(backups)
        side_effect_strategy = self._evaluate_side_effect_strategy(side_effect_markers)
        compensation_results = self._execute_compensation(side_effect_markers, side_effect_strategy)
        post_apply_validation = {
            **post_apply_validation,
            "rollback_audit": rollback_audit,
            "side_effect_handling": side_effect_strategy,
            "compensation_results": compensation_results["results"],
        }

        if side_effect_strategy["automatic_outcome_claimable"]:
            rollback_success = rollback_audit["success"] and compensation_results["passed"]
            next_state = "return_to_executor" if rollback_success else "human_intervention_required"
        else:
            rollback_success = None
            next_state = "human_intervention_required"

        self._record_side_effect_outcome(
            run_id,
            side_effect_markers,
            rollback_audit,
            compensation_results,
            automatic_outcome_claimable=side_effect_strategy["automatic_outcome_claimable"],
        )

        return self._persist_report(
            run_id,
            attempt_no,
            PromotionReport(
                attempt_no=attempt_no,
                apply_success=False,
                baseline_check_pass=True,
                conflict_detected=False,
                dry_run_result=dry_run_result,
                post_apply_validation=post_apply_validation,
                rollback_triggered=True,
                rollback_success=rollback_success,
                next_state=next_state,
                conflict_summary=post_apply_validation.get("reason"),
                side_effect_markers_ref=side_effect_ref,
                generated_at=utc_now(),
            ),
        )

    def rollback(self, promotion_id: str) -> dict[str, Any]:
        """Expose a minimal manual rollback hook placeholder for external callers."""
        return {"promotion_id": promotion_id, "status": "manual"}

    def _persist_report(self, run_id: str, attempt_no: int, report: PromotionReport) -> PromotionReport:
        """Persist and return the final PromotionReport for an attempt."""
        self.workspace.save_attempt_artifact(run_id, attempt_no, "promotion_report", report)
        return report

    def _dry_run_apply(self, merge_candidate: MergeCandidate) -> dict[str, Any]:
        """Apply the change set into a temporary copy of canonical state to catch static conflicts."""
        with tempfile.TemporaryDirectory(
            prefix=f"{self.canonical_workspace.name}-dryrun-",
            dir=self.canonical_workspace.parent,
        ) as temp_dir_name:
            temp_dir = Path(temp_dir_name)
            if self.canonical_workspace.exists():
                shutil.copytree(self.canonical_workspace, temp_dir, dirs_exist_ok=True)
            planned_changes: list[str] = []
            try:
                for changed_file in merge_candidate.changed_files:
                    target = self._resolve_target(temp_dir, changed_file.path)
                    planned_changes.append(changed_file.path)
                    if changed_file.operation == "delete":
                        if not target.exists():
                            return {
                                "passed": False,
                                "reason": f"cannot delete missing file {changed_file.path}",
                                "planned_changes": planned_changes,
                            }
                        target.unlink()
                        continue
                    if changed_file.operation not in {"add", "modify"}:
                        return {
                            "passed": False,
                            "reason": f"unsupported operation {changed_file.operation}",
                            "planned_changes": planned_changes,
                        }
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(changed_file.content or "", encoding="utf-8")
                    if target.suffix == ".py":
                        ast.parse(target.read_text(encoding="utf-8"))
            except (SyntaxError, ValueError) as exc:
                return {
                    "passed": False,
                    "reason": str(exc),
                    "planned_changes": planned_changes,
                }
        return {"passed": True, "planned_changes": planned_changes}

    def _apply_merge_candidate(self, merge_candidate: MergeCandidate) -> dict[str, bytes | None]:
        """Apply the merge candidate to canonical state while recording byte-level backups."""
        backups: dict[str, bytes | None] = {}
        for changed_file in merge_candidate.changed_files:
            target = self._resolve_target(self.canonical_workspace, changed_file.path)
            backups[changed_file.path] = target.read_bytes() if target.exists() else None
            if changed_file.operation == "delete":
                target.unlink(missing_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(changed_file.content or "", encoding="utf-8")
        return backups

    def _rollback(self, backups: dict[str, bytes | None]) -> dict[str, Any]:
        """Restore canonical files from the captured backups after a failed post-apply check."""
        restored_files: list[str] = []
        removed_files: list[str] = []
        failed_paths: list[dict[str, str]] = []
        for relative_path, content in backups.items():
            target = self._resolve_target(self.canonical_workspace, relative_path)
            try:
                if content is None:
                    target.unlink(missing_ok=True)
                    removed_files.append(relative_path)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
                restored_files.append(relative_path)
            except Exception as exc:  # noqa: BLE001
                failed_paths.append({"path": relative_path, "error": str(exc)})
        return {
            "success": not failed_paths,
            "restored_files": restored_files,
            "removed_files": removed_files,
            "failed_paths": failed_paths,
        }

    def _evaluate_side_effect_strategy(self, markers: list[SideEffectMarker]) -> dict[str, Any]:
        """Classify whether recorded side effects allow a fully automatic rollback claim."""
        invalid_classes = sorted(
            {marker.side_effect_class for marker in markers if marker.side_effect_class not in _VALID_SIDE_EFFECT_CLASSES}
        )
        disallowed = [
            marker.side_effect_id
            for marker in markers
            if marker.side_effect_class in {"idempotent_only", "irreversible_manual"}
        ]
        missing_compensation = [
            marker.side_effect_id
            for marker in markers
            if marker.side_effect_class == "compensatable" and not marker.compensation_plan_ref
        ]
        manual_intervention_required = bool(disallowed or invalid_classes or missing_compensation)
        return {
            "manual_intervention_required": manual_intervention_required,
            "automatic_outcome_claimable": not manual_intervention_required,
            "side_effect_classes": [marker.side_effect_class for marker in markers],
            "disallowed_side_effect_ids": disallowed,
            "invalid_classes": invalid_classes,
            "missing_compensation_plan_ids": missing_compensation,
        }

    def _execute_compensation(
        self,
        markers: list[SideEffectMarker],
        strategy: dict[str, Any],
    ) -> dict[str, Any]:
        """Simulate compensation handling for non-reversible side effects after rollback."""
        results: list[dict[str, Any]] = []
        passed = True
        for marker in markers:
            if marker.side_effect_class == "compensatable":
                if marker.compensation_plan_ref:
                    results.append(
                        {
                            "side_effect_id": marker.side_effect_id,
                            "status": "simulated_success",
                            "compensation_plan_ref": marker.compensation_plan_ref,
                        }
                    )
                else:
                    passed = False
                    results.append(
                        {
                            "side_effect_id": marker.side_effect_id,
                            "status": "manual_required",
                            "compensation_plan_ref": None,
                        }
                    )
            elif marker.side_effect_class in {"idempotent_only", "irreversible_manual"}:
                passed = False
                results.append(
                    {
                        "side_effect_id": marker.side_effect_id,
                        "status": "manual_required",
                        "compensation_plan_ref": marker.compensation_plan_ref,
                    }
                )
            elif marker.side_effect_class == "reversible":
                results.append(
                    {
                        "side_effect_id": marker.side_effect_id,
                        "status": "not_needed",
                        "compensation_plan_ref": marker.compensation_plan_ref,
                    }
                )
            else:
                passed = False
                results.append(
                    {
                        "side_effect_id": marker.side_effect_id,
                        "status": "invalid_class",
                        "compensation_plan_ref": marker.compensation_plan_ref,
                    }
                )
        return {
            "passed": passed and strategy["automatic_outcome_claimable"],
            "results": results,
        }

    def _record_side_effect_outcome(
        self,
        run_id: str,
        markers: list[SideEffectMarker],
        rollback_audit: dict[str, Any],
        compensation_results: dict[str, Any],
        *,
        automatic_outcome_claimable: bool,
    ) -> None:
        """Update side-effect markers with the final rollback or compensation outcome."""
        compensation_by_id = {
            item["side_effect_id"]: item
            for item in compensation_results["results"]
        }
        for marker in markers:
            if marker.side_effect_class in {"idempotent_only", "irreversible_manual"}:
                marker.rollback_status = "not_applicable"
                marker.manual_intervention_required = True
            elif marker.side_effect_class == "compensatable":
                result = compensation_by_id.get(marker.side_effect_id, {})
                compensation_ok = result.get("status") == "simulated_success"
                marker.rollback_status = (
                    "succeeded"
                    if automatic_outcome_claimable and rollback_audit["success"] and compensation_ok
                    else "failed"
                )
                marker.manual_intervention_required = marker.rollback_status != "succeeded"
            elif marker.side_effect_class == "reversible":
                marker.rollback_status = (
                    "succeeded"
                    if automatic_outcome_claimable and rollback_audit["success"]
                    else "failed"
                )
                marker.manual_intervention_required = marker.rollback_status != "succeeded"
            else:
                marker.rollback_status = "failed"
                marker.manual_intervention_required = True
            marker.refresh_sha256()
        self.workspace.update_side_effect_markers(run_id, markers)

    def _build_architecture_snapshot(self, snapshot_version: str) -> CurrentArchitectureSnapshot:
        """Scan the canonical workspace and emit the next architecture snapshot artifact."""
        module_boundaries: list[ModuleBoundary] = []
        interface_definitions: list[InterfaceDefinition] = []
        dependency_graph: dict[str, list[str]] = {}
        data_models: dict[str, list[str]] = {}
        directory_structure: dict[str, list[str]] = {}
        external_interactions: list[ExternalInteraction] = []

        for path in sorted(self.canonical_workspace.rglob("*.py")):
            rel = path.relative_to(self.canonical_workspace)
            module_name = rel.with_suffix("").as_posix().replace("/", ".")
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
            imports = []
            methods: list[dict[str, Any]] = []
            classes: list[str] = []
            for node in tree.body:
                if isinstance(node, ast.Import):
                    imports.extend(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imports.append(node.module)
                elif isinstance(node, ast.FunctionDef):
                    methods.append({"name": node.name})
                elif isinstance(node, ast.ClassDef):
                    classes.append(node.name)
            module_boundaries.append(
                ModuleBoundary(
                    module_name=module_name,
                    responsibilities=["python module"],
                    dependencies=imports,
                )
            )
            interface_definitions.append(
                InterfaceDefinition(
                    interface_name=module_name,
                    methods=methods,
                    contracts=["promoted source"],
                )
            )
            dependency_graph[module_name] = imports
            if classes:
                data_models[module_name] = classes
            directory_structure.setdefault(str(rel.parent), []).append(rel.name)
            for url in sorted(set(re.findall(r"https?://[A-Za-z0-9./:_-]+", source))):
                external_interactions.append(
                    ExternalInteraction(
                        interaction_type="api_call",
                        target=url,
                        purpose="source-discovered",
                        mock_available=False,
                    )
                )

        return CurrentArchitectureSnapshot(
            snapshot_version=snapshot_version,
            generated_by="promotion_success",
            module_boundaries=module_boundaries,
            interface_definitions=interface_definitions,
            data_models=data_models,
            dependency_graph=dependency_graph,
            directory_structure=directory_structure,
            external_interactions=external_interactions,
            generated_at=utc_now(),
        )

    def _default_regression_validator(self, root: Path) -> dict[str, Any]:
        """Run the default minimal regression check used after a successful apply."""
        try:
            for path in root.rglob("*.py"):
                ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError as exc:
            return {"passed": False, "reason": str(exc)}
        return {"passed": True}

    def _base_revision(self) -> str:
        """Read the current canonical Git revision to enforce promotion baseline checks."""
        try:
            result = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=self.canonical_workspace,
                check=True,
                capture_output=True,
                text=True,
            )
            return result.stdout.strip()
        except Exception:  # noqa: BLE001
            return "workspace-no-git"

    def _tree_fingerprint(self) -> str:
        """Hash canonical workspace contents so drift can be detected before promotion."""
        digest = hashlib.sha256()
        for path in sorted(self.canonical_workspace.rglob("*")):
            if not path.is_file():
                continue
            if ".git" in path.parts:
                continue
            digest.update(str(path.relative_to(self.canonical_workspace)).encode("utf-8"))
            digest.update(path.read_bytes())
        return digest.hexdigest()

    def _next_snapshot_version(self, run_id: str) -> str:
        """Allocate the next monotonic architecture snapshot version label for a run."""
        snapshots_dir = self.workspace.run_dir(run_id) / "architecture_snapshots"
        version_index = len(list(snapshots_dir.glob("v-*.json"))) + 1
        return f"v-{version_index}"

    def _resolve_target(self, root: Path, relative_path: str) -> Path:
        """Resolve a candidate file path while rejecting escapes outside the canonical root."""
        target = (root / relative_path).resolve()
        try:
            target.relative_to(root.resolve())
        except ValueError as exc:
            raise ValueError(f"path escapes canonical workspace: {relative_path}") from exc
        return target
