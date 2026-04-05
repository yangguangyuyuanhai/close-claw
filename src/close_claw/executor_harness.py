"""Sandbox execution harness for merge candidates.

ExecutorHarness owns isolated execution and evidence collection only:

- It materializes a MergeCandidate into a disposable/reusable sandbox.
- It enforces network guardrails and process cleanup.
- It emits structured execution evidence for the Validator.

It intentionally does not route retries, rewrite contracts, or promote changes.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import urlopen

from .models import ContractPack, ExecutionReport, EvidenceSummary, HealthCheckRule, MergeCandidate, TestPack, utc_now
from .workspace import RunWorkspace


@dataclass
class _SandboxEnvironment:
    """Internal description of one prepared sandbox environment instance."""

    sandbox_id: str
    root_dir: Path
    workspace_dir: Path
    guard_dir: Path
    cache_hit: bool
    cold_start_ms: int
    dependency_fingerprint: str
    runtime_signature: str
    manifest_path: Path


@dataclass
class _CommandResult:
    """Internal normalized result of a single command executed inside the sandbox."""

    command: str
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    duration_ms: int
    process: subprocess.Popen[str] | None = None


class ExecutorHarness:
    """Execute merge candidates inside a reusable sandbox workspace.

    This class is purposely scoped to runtime isolation and evidence gathering so the
    rest of the pipeline can reason about execution from structured artifacts.
    """

    def __init__(
        self,
        workspace: RunWorkspace,
        run_id: str,
        attempt_no: int,
        *,
        startup_timeout: float = 1.5,
        probe_timeout: float = 1.5,
        wall_clock_timeout: float = 10.0,
        cold_start_budget_ms: int = 3_000,
    ) -> None:
        """Initialize sandbox budgets, cache roots, and process tracking for one attempt."""
        self.workspace = workspace
        self.run_id = run_id
        self.attempt_no = attempt_no
        self.startup_timeout = startup_timeout
        self.probe_timeout = probe_timeout
        self.wall_clock_timeout = wall_clock_timeout
        self.cold_start_budget_ms = cold_start_budget_ms
        self.cache_root = self.workspace.root / ".sandbox_cache" / "environments"
        self.cache_root.mkdir(parents=True, exist_ok=True)
        self._active_processes: dict[str, list[subprocess.Popen[str]]] = {}

    def execute(
        self,
        merge_candidate: MergeCandidate,
        test_pack: TestPack,
        contract_pack: ContractPack,
    ) -> ExecutionReport:
        """Run the merge candidate inside the sandbox and persist a structured ExecutionReport."""
        environment = self._prepare_environment(merge_candidate, test_pack, contract_pack)
        artifact_dir = self.workspace.attempt_dir(self.run_id, self.attempt_no) / "artifacts"
        artifact_dir.mkdir(parents=True, exist_ok=True)

        self._materialize_merge_candidate(environment.workspace_dir, merge_candidate)
        self._write_network_guard(environment.guard_dir, contract_pack)

        syntax_check_results = self._run_syntax_check(environment.workspace_dir, merge_candidate)
        startup_command = merge_candidate.run_command or self._default_run_command(merge_candidate)
        startup_result = self._run_command(
            startup_command,
            environment,
            timeout=self.wall_clock_timeout,
            keep_alive=bool(test_pack.contract_test_pack.health_check_rules),
        )

        startup_success = startup_result.exit_code == 0 if startup_result.exit_code is not None else not startup_result.timed_out
        probe_samples = self._collect_api_probes(test_pack.contract_test_pack.health_check_rules)
        health_check_pass = all(sample.get("passed", False) for sample in probe_samples) if probe_samples else startup_success

        test_results = self._run_contract_tests(test_pack, environment)
        stdout_log = "\n".join(part for part in [startup_result.stdout, test_results["combined_stdout"]] if part)
        stderr_log = "\n".join(part for part in [startup_result.stderr, test_results["combined_stderr"]] if part)
        evidence_summary = self._build_evidence_summary(
            stdout_log=stdout_log,
            stderr_log=stderr_log,
            startup_result=startup_result,
            probe_samples=probe_samples,
        )

        stdout_artifact = artifact_dir / "stdout.log"
        stderr_artifact = artifact_dir / "stderr.log"
        probes_artifact = artifact_dir / "api_probe_samples.json"
        syntax_artifact = artifact_dir / "syntax_check_results.json"
        tests_artifact = artifact_dir / "basic_test_results.json"
        sandbox_artifact = artifact_dir / "sandbox_manifest.json"

        stdout_artifact.write_text(stdout_log, encoding="utf-8")
        stderr_artifact.write_text(stderr_log, encoding="utf-8")
        probes_artifact.write_text(json.dumps(probe_samples, indent=2, sort_keys=True), encoding="utf-8")
        syntax_artifact.write_text(json.dumps(syntax_check_results, indent=2, sort_keys=True), encoding="utf-8")
        tests_artifact.write_text(json.dumps(test_results, indent=2, sort_keys=True), encoding="utf-8")
        sandbox_artifact.write_text(
            json.dumps(
                {
                    "sandbox_id": environment.sandbox_id,
                    "cache_hit": environment.cache_hit,
                    "cold_start_budget_ms": self.cold_start_budget_ms,
                    "cold_start_ms": environment.cold_start_ms,
                    "dependency_fingerprint": environment.dependency_fingerprint,
                    "runtime_signature": environment.runtime_signature,
                },
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )

        polluted = startup_result.timed_out or test_results["timed_out"] or self._network_violation_detected(stderr_log)
        self._record_environment_state(environment, polluted=polluted)
        self.cleanup(environment.sandbox_id)

        report = ExecutionReport(
            attempt_no=self.attempt_no,
            startup_success=startup_success and syntax_check_results["passed"],
            health_check_pass=health_check_pass and syntax_check_results["passed"] and test_results["passed"],
            stdout_summary=self._condense_log(stdout_log),
            stderr_summary=self._condense_log(stderr_log),
            api_probe_samples=probe_samples,
            syntax_check_results=syntax_check_results,
            basic_test_results=test_results,
            evidence_summary=evidence_summary,
            artifact_index={
                "stdout_log": str(stdout_artifact),
                "stderr_log": str(stderr_artifact),
                "api_probe_samples": str(probes_artifact),
                "syntax_check_results": str(syntax_artifact),
                "basic_test_results": str(tests_artifact),
                "sandbox_manifest": str(sandbox_artifact),
            },
            cold_start_ms=environment.cold_start_ms,
            cache_hit=environment.cache_hit,
            generated_at=utc_now(),
        )
        self.workspace.save_attempt_artifact(self.run_id, self.attempt_no, "execution_report", report)
        return report

    def cleanup(self, sandbox_id: str) -> None:
        """Terminate any still-running processes associated with a sandbox identifier."""
        for process in self._active_processes.pop(sandbox_id, []):
            if process.poll() is None:
                self._terminate_process_tree(process)

    def _prepare_environment(
        self,
        merge_candidate: MergeCandidate,
        test_pack: TestPack,
        contract_pack: ContractPack,
    ) -> _SandboxEnvironment:
        """Create or reuse a sandbox environment based on dependency and runtime fingerprints."""
        start = time.monotonic()
        dependency_fingerprint = self._dependency_fingerprint(merge_candidate, test_pack, contract_pack)
        runtime_signature = self._runtime_signature()
        sandbox_id = dependency_fingerprint[:12]
        root_dir = self.cache_root / sandbox_id
        workspace_dir = root_dir / "workspace"
        guard_dir = root_dir / "guard"
        manifest_path = root_dir / "environment.json"
        cache_hit = False

        if root_dir.exists() and manifest_path.exists():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if (
                manifest.get("dependency_fingerprint") == dependency_fingerprint
                and manifest.get("runtime_signature") == runtime_signature
                and not manifest.get("polluted", False)
            ):
                cache_hit = True
            else:
                shutil.rmtree(root_dir, ignore_errors=True)

        if not root_dir.exists():
            workspace_dir.mkdir(parents=True, exist_ok=True)
            guard_dir.mkdir(parents=True, exist_ok=True)
        else:
            shutil.rmtree(workspace_dir, ignore_errors=True)
            shutil.rmtree(guard_dir, ignore_errors=True)
            workspace_dir.mkdir(parents=True, exist_ok=True)
            guard_dir.mkdir(parents=True, exist_ok=True)

        cold_start_ms = int((time.monotonic() - start) * 1000)
        environment = _SandboxEnvironment(
            sandbox_id=sandbox_id,
            root_dir=root_dir,
            workspace_dir=workspace_dir,
            guard_dir=guard_dir,
            cache_hit=cache_hit,
            cold_start_ms=cold_start_ms,
            dependency_fingerprint=dependency_fingerprint,
            runtime_signature=runtime_signature,
            manifest_path=manifest_path,
        )
        self._record_environment_state(environment, polluted=False)
        return environment

    def _record_environment_state(self, environment: _SandboxEnvironment, *, polluted: bool) -> None:
        """Persist the reusable sandbox state so future attempts can decide on cache safety."""
        environment.manifest_path.write_text(
            json.dumps(
                {
                    "sandbox_id": environment.sandbox_id,
                    "dependency_fingerprint": environment.dependency_fingerprint,
                    "runtime_signature": environment.runtime_signature,
                    "polluted": polluted,
                    "updated_at": utc_now().isoformat(),
                },
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )

    def _materialize_merge_candidate(self, workspace_dir: Path, merge_candidate: MergeCandidate) -> None:
        """Write the proposed changed files into the sandbox workspace directory."""
        for changed_file in merge_candidate.changed_files:
            target = workspace_dir / changed_file.path
            if changed_file.operation == "delete":
                target.unlink(missing_ok=True)
                continue

            target.parent.mkdir(parents=True, exist_ok=True)
            content = changed_file.content or ""
            target.write_text(content, encoding="utf-8")

    def _write_network_guard(self, guard_dir: Path, contract_pack: ContractPack) -> None:
        """Install import-time socket guards and a command supervisor into the sandbox."""
        allowed_hosts = {"localhost", "127.0.0.1", "::1"}
        for interaction in contract_pack.declared_external_interactions:
            allowed_hosts.update(self._targets_to_hosts(interaction.target))

        guard_code = f"""
import os
import socket

_ALLOWED = {{host.strip() for host in os.environ.get("CLOSE_CLAW_ALLOWED_HOSTS", "").split(",") if host.strip()}}
_ALLOWED.update({sorted(allowed_hosts)!r})
_ORIGINAL_CREATE_CONNECTION = socket.create_connection
_ORIGINAL_CONNECT = socket.socket.connect

def _extract_host(address):
    if isinstance(address, tuple):
        return address[0]
    return address

def _guard_host(host):
    if host in _ALLOWED:
        return
    raise PermissionError(f"blocked undeclared egress to {{host}}")

def _guarded_create_connection(address, *args, **kwargs):
    _guard_host(_extract_host(address))
    return _ORIGINAL_CREATE_CONNECTION(address, *args, **kwargs)

def _guarded_connect(self, address):
    _guard_host(_extract_host(address))
    return _ORIGINAL_CONNECT(self, address)

socket.create_connection = _guarded_create_connection
socket.socket.connect = _guarded_connect
"""
        (guard_dir / "sitecustomize.py").write_text(guard_code.strip() + "\n", encoding="utf-8")
        supervisor_code = """
import ctypes
import os
import signal
import subprocess
import sys

child = None
PR_SET_CHILD_SUBREAPER = 36

try:
    libc = ctypes.CDLL(None)
    libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)
except Exception:
    libc = None

def _reap_orphans():
    while True:
        try:
            pid, _status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid <= 0:
            return

def _terminate_child():
    global child
    if child is None or child.poll() is not None:
        _reap_orphans()
        return
    try:
        os.killpg(os.getpgid(child.pid), signal.SIGTERM)
        child.wait(timeout=1.0)
    except subprocess.TimeoutExpired:
        os.killpg(os.getpgid(child.pid), signal.SIGKILL)
        child.wait(timeout=1.0)
    except ProcessLookupError:
        pass
    _reap_orphans()

def _handle_signal(signum, frame):
    _terminate_child()
    sys.exit(143)

signal.signal(signal.SIGTERM, _handle_signal)
signal.signal(signal.SIGINT, _handle_signal)

child = subprocess.Popen(
    sys.argv[1:],
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
    start_new_session=True,
)
stdout, stderr = child.communicate()
_reap_orphans()
sys.stdout.write(stdout)
sys.stderr.write(stderr)
sys.exit(child.returncode)
"""
        (guard_dir / "command_supervisor.py").write_text(supervisor_code.strip() + "\n", encoding="utf-8")

    def _run_syntax_check(self, workspace_dir: Path, merge_candidate: MergeCandidate) -> dict[str, Any]:
        """Parse generated Python files before execution to surface syntax defects early."""
        checked_files: list[str] = []
        failures: list[dict[str, str]] = []
        for changed_file in merge_candidate.changed_files:
            if changed_file.operation == "delete" or not changed_file.path.endswith(".py"):
                continue
            target = workspace_dir / changed_file.path
            checked_files.append(str(target))
            try:
                ast.parse(target.read_text(encoding="utf-8"))
            except SyntaxError as exc:
                failures.append(
                    {
                        "path": changed_file.path,
                        "message": str(exc),
                    }
                )
        return {
            "passed": not failures,
            "checked_files": checked_files,
            "failures": failures,
        }

    def _run_contract_tests(self, test_pack: TestPack, environment: _SandboxEnvironment) -> dict[str, Any]:
        """Execute each contract test command and aggregate pass/fail plus combined logs."""
        command_results: list[dict[str, Any]] = []
        combined_stdout: list[str] = []
        combined_stderr: list[str] = []
        passed = True
        timed_out = False
        for command in test_pack.contract_test_pack.test_commands:
            result = self._run_command(command, environment, timeout=self.wall_clock_timeout)
            command_results.append(
                {
                    "command": command,
                    "exit_code": result.exit_code,
                    "timed_out": result.timed_out,
                    "duration_ms": result.duration_ms,
                }
            )
            if result.stdout:
                combined_stdout.append(result.stdout)
            if result.stderr:
                combined_stderr.append(result.stderr)
            if result.exit_code != 0:
                passed = False
            if result.timed_out:
                timed_out = True
                passed = False
        return {
            "passed": passed,
            "timed_out": timed_out,
            "commands": command_results,
            "combined_stdout": "\n".join(combined_stdout),
            "combined_stderr": "\n".join(combined_stderr),
        }

    def _run_command(
        self,
        command: str,
        environment: _SandboxEnvironment,
        *,
        timeout: float,
        keep_alive: bool = False,
    ) -> _CommandResult:
        """Run one command in the sandbox with guard injection, timeout control, and cleanup hooks."""
        env = os.environ.copy()
        pythonpath_parts = [str(environment.guard_dir), str(environment.workspace_dir)]
        if env.get("PYTHONPATH"):
            pythonpath_parts.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(pythonpath_parts)
        env["CLOSE_CLAW_ALLOWED_HOSTS"] = env.get("CLOSE_CLAW_ALLOWED_HOSTS", "")

        popen_kwargs: dict[str, Any] = {
            "cwd": str(environment.workspace_dir),
            "env": env,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
        }
        command_to_run: str | list[str]
        supervised = os.name != "nt" and not keep_alive
        if os.name == "nt":
            popen_kwargs["shell"] = True
            command_to_run = command
        elif supervised:
            popen_kwargs["shell"] = False
            command_to_run = [sys.executable, str(environment.guard_dir / "command_supervisor.py"), *shlex.split(command)]
        else:
            popen_kwargs["shell"] = False
            command_to_run = shlex.split(command)
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True

        started_at = time.monotonic()
        process = subprocess.Popen(command_to_run, **popen_kwargs)
        self._active_processes.setdefault(environment.sandbox_id, []).append(process)

        try:
            if keep_alive:
                deadline = started_at + self.startup_timeout
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        stdout, stderr = process.communicate()
                        duration_ms = int((time.monotonic() - started_at) * 1000)
                        return _CommandResult(
                            command=command,
                            exit_code=process.returncode,
                            stdout=stdout,
                            stderr=stderr,
                            timed_out=False,
                            duration_ms=duration_ms,
                        )
                    time.sleep(0.05)
                duration_ms = int((time.monotonic() - started_at) * 1000)
                return _CommandResult(
                    command=command,
                    exit_code=None,
                    stdout="",
                    stderr="",
                    timed_out=False,
                    duration_ms=duration_ms,
                    process=process,
                )

            stdout, stderr = process.communicate(timeout=timeout)
            duration_ms = int((time.monotonic() - started_at) * 1000)
            return _CommandResult(
                command=command,
                exit_code=process.returncode,
                stdout=stdout,
                stderr=stderr,
                timed_out=False,
                duration_ms=duration_ms,
            )
        except subprocess.TimeoutExpired:
            if supervised:
                process.terminate()
                try:
                    stdout, stderr = process.communicate(timeout=2.0)
                except subprocess.TimeoutExpired:
                    process.kill()
                    stdout, stderr = process.communicate()
            else:
                self._terminate_process_tree(process)
                stdout, stderr = process.communicate()
            duration_ms = int((time.monotonic() - started_at) * 1000)
            return _CommandResult(
                command=command,
                exit_code=process.returncode,
                stdout=stdout,
                stderr=stderr,
                timed_out=True,
                duration_ms=duration_ms,
            )

    def _collect_api_probes(self, rules: list[HealthCheckRule]) -> list[dict[str, Any]]:
        """Execute post-startup health probes and normalize their results for evidence storage."""
        samples: list[dict[str, Any]] = []
        for rule in rules:
            if rule.check_type != "http":
                samples.append({"name": rule.name, "passed": False, "reason": "unsupported_check_type"})
                continue
            try:
                with urlopen(rule.target, timeout=self.probe_timeout) as response:
                    body = response.read(256).decode("utf-8", errors="replace")
                    expected = int(rule.expectation)
                    passed = response.status == expected
                    samples.append(
                        {
                            "name": rule.name,
                            "target": rule.target,
                            "status": response.status,
                            "passed": passed,
                            "body_excerpt": body,
                        }
                    )
            except Exception as exc:  # noqa: BLE001
                samples.append(
                    {
                        "name": rule.name,
                        "target": rule.target,
                        "passed": False,
                        "error": str(exc),
                    }
                )
        return samples

    def _build_evidence_summary(
        self,
        *,
        stdout_log: str,
        stderr_log: str,
        startup_result: _CommandResult,
        probe_samples: list[dict[str, Any]],
    ) -> EvidenceSummary:
        """Condense raw startup and probe evidence into the structured validator-facing summary."""
        log_text = "\n".join(part for part in [stdout_log, stderr_log] if part)
        exception_types = sorted(set(re.findall(r"\b([A-Z][A-Za-z0-9_]*(?:Error|Exception))\b", log_text)))
        stack_traces = self._extract_stack_traces(log_text)
        exit_codes = [code for code in [startup_result.exit_code] if code is not None]
        probe_failures = [sample.get("error") or sample.get("name") for sample in probe_samples if not sample.get("passed", False)]
        startup_failures = ["command timed out"] if startup_result.timed_out else []
        error_contexts = self._extract_key_error_contexts(log_text)
        if not error_contexts and log_text:
            head = log_text[:512]
            tail = log_text[-512:] if len(log_text) > 512 else log_text
            error_contexts = [f"RAW_HEAD:{head}", f"RAW_TAIL:{tail}"]
        fingerprints = self._error_fingerprints(log_text)
        return EvidenceSummary(
            exception_types=exception_types,
            stack_traces=stack_traces,
            exit_codes=exit_codes,
            probe_failures=probe_failures,
            startup_failures=startup_failures,
            error_fingerprints=fingerprints,
            key_error_contexts=error_contexts,
        )

    def _condense_log(self, log_text: str, max_chars: int = 2048) -> str:
        """Reduce noisy logs to the most relevant contexts while preserving debugging value."""
        if not log_text:
            return ""
        contexts = self._extract_key_error_contexts(log_text)
        if contexts:
            condensed = "\n\n".join(contexts)
            return condensed[:max_chars]
        head = log_text[: max_chars // 2]
        tail = log_text[-max_chars // 2 :] if len(log_text) > max_chars // 2 else ""
        return f"RAW_HEAD:\n{head}\n\nRAW_TAIL:\n{tail}".strip()

    def _extract_key_error_contexts(self, log_text: str) -> list[str]:
        """Extract compact context windows around lines that look like failures."""
        if not log_text:
            return []
        lines = log_text.splitlines()
        anchors = {"error", "exception", "traceback", "failed", "failure"}
        contexts: list[str] = []
        for index, line in enumerate(lines):
            lowered = line.lower()
            if not any(anchor in lowered for anchor in anchors):
                continue
            start = max(0, index - 2)
            end = min(len(lines), index + 3)
            snippet = "\n".join(lines[start:end]).strip()
            if snippet and snippet not in contexts:
                contexts.append(snippet)
        return contexts[:8]

    def _extract_stack_traces(self, log_text: str) -> list[str]:
        """Extract a bounded set of Python traceback blocks from combined logs."""
        traces = []
        pattern = re.compile(r"(Traceback \(most recent call last\):(?:\n.+)+)")
        for match in pattern.finditer(log_text):
            traces.append(match.group(1)[:2000])
        return traces[:4]

    def _error_fingerprints(self, log_text: str) -> dict[str, int]:
        """Hash normalized error lines so repeated failures can be grouped deterministically."""
        fingerprints: dict[str, int] = {}
        for line in log_text.splitlines():
            lowered = line.lower()
            if not any(keyword in lowered for keyword in ["error", "exception", "failed", "traceback"]):
                continue
            normalized = re.sub(r"\d+", "<n>", line.strip())
            if not normalized:
                continue
            digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]
            fingerprints[digest] = fingerprints.get(digest, 0) + 1
        return fingerprints

    def _dependency_fingerprint(
        self,
        merge_candidate: MergeCandidate,
        test_pack: TestPack,
        contract_pack: ContractPack,
    ) -> str:
        """Hash dependency-relevant execution inputs for sandbox cache reuse decisions."""
        payload = {
            "dependency_requirements": contract_pack.dependency_requirements,
            "test_dependencies": contract_pack.testing_strategy.test_dependencies,
            "test_framework": contract_pack.testing_strategy.test_framework,
            "mock_strategy": contract_pack.testing_strategy.mock_strategy,
            "entry_point": merge_candidate.entry_point,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()

    def _runtime_signature(self) -> str:
        """Return the host runtime signature used to validate sandbox cache compatibility."""
        return f"{platform.system()}-{platform.machine()}-{sys.version_info.major}.{sys.version_info.minor}"

    def _targets_to_hosts(self, target: str) -> set[str]:
        """Convert a declared external interaction target into a set of allowed hostnames."""
        parsed = urlparse(target)
        if parsed.hostname:
            return {parsed.hostname}
        if ":" in target and "/" not in target:
            return {target.split(":", 1)[0]}
        return {target}

    def _network_violation_detected(self, stderr_log: str) -> bool:
        """Detect whether the guard blocked undeclared outbound network access."""
        return "blocked undeclared egress" in stderr_log

    def _terminate_process_tree(self, process: subprocess.Popen[str]) -> None:
        """Best-effort terminate a process and any descendants started by sandbox commands."""
        if process.poll() is not None:
            return
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                process_group_id = os.getpgid(process.pid)
                os.killpg(process_group_id, signal.SIGTERM)
                try:
                    process.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    os.killpg(process_group_id, signal.SIGKILL)
                    process.wait(timeout=1.0)
                time.sleep(0.1)
        except ProcessLookupError:
            return

    def _default_run_command(self, merge_candidate: MergeCandidate) -> str:
        """Infer a runnable startup command when the merge candidate omits one."""
        if merge_candidate.entry_point.endswith(".py"):
            return f"python {merge_candidate.entry_point}"
        return merge_candidate.entry_point
