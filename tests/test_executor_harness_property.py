"""Property-oriented tests for the ExecutorHarness."""

from __future__ import annotations

import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from close_claw.executor_harness import ExecutorHarness
from close_claw.models import (
    ChangedFile,
    ContractTestPack,
    HealthCheckRule,
    IntentJudgePack,
    MergeCandidate,
    RubricItem,
    TestPack as RuntimeTestPack,
    utc_now,
)
from close_claw.workspace import RunWorkspace
from tests.factories import make_contract_pack, make_review_metadata


def _runtime_merge_candidate(script: str, *, command: str = "python app.py", seed: str = "runtime") -> MergeCandidate:
    contract = make_contract_pack(seed)
    return MergeCandidate(
        intent_version_id=contract.intent_version_id,
        base_revision="base-rev",
        base_tree_fingerprint="tree-fp",
        changed_files=[
            ChangedFile(
                path="app.py",
                operation="add",
                content=script,
                diff=None,
            )
        ],
        change_summary="runtime candidate",
        entry_point="app.py",
        run_command=command,
        contract_version_ref="contract_pack.json",
        generated_at=utc_now(),
    )


def _runtime_test_pack(*, commands: list[str] | None = None, health_rules: list[HealthCheckRule] | None = None):
    return RuntimeTestPack(
        intent_version_id="v-20260314-runtime",
        contract_test_pack=ContractTestPack(
            test_files=[],
            test_commands=commands or [],
            health_check_rules=health_rules or [],
            expected_coverage=0.0,
        ),
        intent_judge_pack=IntentJudgePack(
            judge_rubric_checklist=[
                RubricItem(
                    item_id="runtime-rubric",
                    description="runtime execution",
                    severity="BLOCKER",
                    validation_method="evidence",
                )
            ],
            evidence_collection_requirements=["stdout", "stderr"],
        ),
        review_metadata=make_review_metadata("runtime"),
        generated_at=utc_now(),
    )


def test_undeclared_external_egress_is_blocked() -> None:
    script = "\n".join(
        [
            "import socket",
            "socket.create_connection(('example.com', 80), timeout=1)",
            "print('unexpected success')",
        ]
    )
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()
        attempt_no = workspace.create_attempt(run_id)
        harness = ExecutorHarness(workspace, run_id, attempt_no)
        report = harness.execute(
            _runtime_merge_candidate(script, seed="network"),
            _runtime_test_pack(),
            make_contract_pack("network"),
        )

        assert not report.health_check_pass
        assert "PermissionError" in report.evidence_summary.exception_types
        assert "blocked undeclared egress" in report.stderr_summary


def test_log_condensation_preserves_error_signals() -> None:
    script = "\n".join(
        [
            "def crash():",
            "    raise RuntimeError('boom from harness')",
            "for i in range(200):",
            "    print(f'noise-{i}')",
            "crash()",
        ]
    )
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()
        attempt_no = workspace.create_attempt(run_id)
        harness = ExecutorHarness(workspace, run_id, attempt_no)
        report = harness.execute(
            _runtime_merge_candidate(script, seed="logs"),
            _runtime_test_pack(),
            make_contract_pack("logs"),
        )

        assert "RuntimeError" in report.evidence_summary.exception_types
        assert report.evidence_summary.stack_traces
        assert report.evidence_summary.exit_codes == [1]
        assert report.evidence_summary.error_fingerprints
        assert any("RuntimeError" in context for context in report.evidence_summary.key_error_contexts)


def test_environment_reuse_requires_same_fingerprint() -> None:
    script = "print('ok')"
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()

        attempt_one = workspace.create_attempt(run_id)
        report_one = ExecutorHarness(workspace, run_id, attempt_one).execute(
            _runtime_merge_candidate(script, seed="reuse"),
            _runtime_test_pack(),
            make_contract_pack("reuse"),
        )

        attempt_two = workspace.create_attempt(run_id)
        report_two = ExecutorHarness(workspace, run_id, attempt_two).execute(
            _runtime_merge_candidate(script, seed="reuse"),
            _runtime_test_pack(),
            make_contract_pack("reuse"),
        )

        changed_contract = make_contract_pack("reuse")
        changed_contract.dependency_requirements = ["package-different"]
        changed_contract.refresh_sha256()
        attempt_three = workspace.create_attempt(run_id)
        report_three = ExecutorHarness(workspace, run_id, attempt_three).execute(
            _runtime_merge_candidate(script, seed="reuse"),
            _runtime_test_pack(),
            changed_contract,
        )

        assert report_one.cache_hit is False
        assert report_two.cache_hit is True
        assert report_three.cache_hit is False
        assert report_one.cold_start_ms >= 0
        assert report_two.cold_start_ms >= 0


def test_polluted_environment_is_not_reused() -> None:
    script = "import time\ntime.sleep(5)"
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()
        contract = make_contract_pack("polluted")

        attempt_one = workspace.create_attempt(run_id)
        timeout_report = ExecutorHarness(
            workspace,
            run_id,
            attempt_one,
            wall_clock_timeout=0.2,
        ).execute(
            _runtime_merge_candidate(script, seed="polluted"),
            _runtime_test_pack(),
            contract,
        )

        attempt_two = workspace.create_attempt(run_id)
        clean_report = ExecutorHarness(workspace, run_id, attempt_two).execute(
            _runtime_merge_candidate("print('clean run')", seed="polluted"),
            _runtime_test_pack(),
            contract,
        )

        assert timeout_report.health_check_pass is False
        assert clean_report.cache_hit is False


def test_timeout_cleans_process_tree() -> None:
    script = "\n".join(
        [
            "import subprocess",
            "import sys",
            "import time",
            "from pathlib import Path",
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])",
            "Path('child.pid').write_text(str(child.pid), encoding='utf-8')",
            "time.sleep(60)",
        ]
    )
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()
        attempt_no = workspace.create_attempt(run_id)
        harness = ExecutorHarness(workspace, run_id, attempt_no, wall_clock_timeout=1.0)
        harness.execute(
            _runtime_merge_candidate(script, seed="cleanup"),
            _runtime_test_pack(),
            make_contract_pack("cleanup"),
        )

        pid_file = None
        for _ in range(10):
            pid_file = next(harness.cache_root.glob("*/workspace/child.pid"), None)
            if pid_file is not None:
                break
            time.sleep(0.1)

        assert pid_file is not None
        child_pid = int(pid_file.read_text(encoding="utf-8"))
        time.sleep(0.2)
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            child_alive = False
        else:
            child_alive = True

        assert child_alive is False


def test_unreliable_log_condensation_falls_back_to_raw_excerpts() -> None:
    script = "\n".join(
        [
            "import sys",
            "for i in range(500):",
            "    sys.stderr.write(f'neutral-line-{i}\\n')",
            "sys.exit(1)",
        ]
    )
    with TemporaryDirectory() as temp_dir:
        workspace = RunWorkspace(Path(temp_dir))
        run_id = workspace.create_run()
        attempt_no = workspace.create_attempt(run_id)
        harness = ExecutorHarness(workspace, run_id, attempt_no)
        report = harness.execute(
            _runtime_merge_candidate(script, seed="fallback"),
            _runtime_test_pack(),
            make_contract_pack("fallback"),
        )

        assert any(context.startswith("RAW_HEAD:") for context in report.evidence_summary.key_error_contexts)
        assert any(context.startswith("RAW_TAIL:") for context in report.evidence_summary.key_error_contexts)
        assert "RAW_HEAD:" in report.stderr_summary
