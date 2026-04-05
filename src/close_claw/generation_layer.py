"""Generation protocol helpers for bounded file synthesis and validation.

This module centralizes file-level generation semantics that were previously
embedded inside execution orchestration classes:

- normalize declared dependency contracts
- validate generated Python files before sandbox execution
- persist structured telemetry for blueprint/file/patch generation

Keeping these concerns here prevents Executor and ImplementationPreflight from
becoming catch-all classes for validation, retry accounting, and telemetry.
"""

from __future__ import annotations

import ast
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable

if TYPE_CHECKING:
    from .models import ContractPack


def _localized(language: str, en: str, zh: str) -> str:
    """Return a localized message string for human-facing generation findings."""
    return zh if language == "zh" else en


def normalized_dependency_name(raw_dependency: str) -> str:
    """Normalize one dependency declaration to its top-level import name."""
    base = re.split(r"[<>=!\[]", raw_dependency, maxsplit=1)[0].strip().lower()
    return base.replace("-", "_")


def collect_local_python_modules(paths: Iterable[str]) -> set[str]:
    """Collect Python module names that should count as local project imports."""
    return {
        Path(path).stem.lower()
        for path in paths
        if path.startswith("src/") and path.endswith(".py")
    }


def imported_top_level_modules(source: str) -> set[str]:
    """Return top-level imported module names from Python source text."""
    modules: set[str] = set()
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.add(node.module.split(".", 1)[0])
    return modules


@dataclass
class GeneratedFileAttempt:
    """One bounded generation attempt for a single file path."""

    attempt_index: int
    requested_max_tokens: int
    issue_count: int
    patch_count: int = 0
    issues: list[str] = field(default_factory=list)
    normalization_applied: bool = False
    normalization_notes: list[str] = field(default_factory=list)
    failure_fingerprint: str | None = None
    raw_patch_payload: dict[str, Any] | None = None
    normalized_patch_payload: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize one file-generation attempt into stable JSON-like data."""
        return {
            "attempt_index": self.attempt_index,
            "requested_max_tokens": self.requested_max_tokens,
            "issue_count": self.issue_count,
            "patch_count": self.patch_count,
            "issues": list(self.issues),
            "normalization_applied": self.normalization_applied,
            "normalization_notes": list(self.normalization_notes),
            "failure_fingerprint": self.failure_fingerprint,
            "raw_patch_payload": dict(self.raw_patch_payload) if self.raw_patch_payload is not None else None,
            "normalized_patch_payload": (
                dict(self.normalized_patch_payload)
                if self.normalized_patch_payload is not None
                else None
            ),
        }


@dataclass
class GeneratedFileReport:
    """Structured telemetry for one generated file across all local retries."""

    path: str
    operation: str
    attempts: list[GeneratedFileAttempt] = field(default_factory=list)
    final_status: str = "unknown"
    issue_count: int = 0
    patch_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        """Serialize one generated-file report for persistence and UI rendering."""
        return {
            "path": self.path,
            "operation": self.operation,
            "attempts": [attempt.to_dict() for attempt in self.attempts],
            "final_status": self.final_status,
            "issue_count": self.issue_count,
            "patch_count": self.patch_count,
        }


@dataclass
class ExecutorGenerationMetadata:
    """Telemetry captured during blueprint-first implementation generation."""

    blueprint: dict[str, Any]
    file_patch_plans: list[dict[str, Any]] = field(default_factory=list)
    patch_protocol_records: list[dict[str, Any]] = field(default_factory=list)
    file_generation_report: list[GeneratedFileReport] = field(default_factory=list)
    candidate_summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize the full Executor generation metadata bundle."""
        return {
            "blueprint": dict(self.blueprint),
            "file_patch_plans": [dict(item) for item in self.file_patch_plans],
            "patch_protocol_records": [dict(item) for item in self.patch_protocol_records],
            "file_generation_report": [item.to_dict() for item in self.file_generation_report],
            "candidate_summary": dict(self.candidate_summary),
        }


class GeneratedFileValidationError(ValueError):
    """Raised when bounded local regeneration still cannot produce a valid file."""

    def __init__(
        self,
        *,
        path: str,
        issues: list[str],
        attempts: int,
    ) -> None:
        """Capture the file path, final issue set, and bounded retry count."""
        self.path = path
        self.issues = list(issues)
        self.attempts = attempts
        summary = "; ".join(self.issues) if self.issues else "unknown file validation failure"
        super().__init__(
            f"Executor could not generate a valid file for `{path}` after {attempts} attempts: {summary}"
        )


@dataclass(frozen=True)
class PythonFileContract:
    """Static contract used to validate Python files before sandbox execution."""

    runtime_dependencies: frozenset[str]
    test_dependencies: frozenset[str]
    local_modules: frozenset[str]
    language: str = "en"

    @classmethod
    def from_generation_inputs(
        cls,
        *,
        contract_summary: dict[str, Any],
        blueprint_paths: Iterable[str],
        baseline_paths: Iterable[str],
        language: str,
    ) -> PythonFileContract:
        """Build one validation contract from execution-planning inputs."""
        runtime_dependencies = {
            normalized_dependency_name(str(dependency))
            for dependency in contract_summary.get("dependency_requirements", [])
            if str(dependency).strip()
        }
        testing_strategy = contract_summary.get("testing_strategy", {})
        test_dependencies = {
            normalized_dependency_name(str(dependency))
            for dependency in testing_strategy.get("test_dependencies", [])
            if str(dependency).strip()
        }
        local_modules = collect_local_python_modules(list(blueprint_paths) + list(baseline_paths))
        return cls(
            runtime_dependencies=frozenset(runtime_dependencies),
            test_dependencies=frozenset(test_dependencies),
            local_modules=frozenset(local_modules),
            language=language,
        )

    @classmethod
    def from_contract_pack(
        cls,
        *,
        contract_pack: ContractPack,
        changed_paths: Iterable[str],
        language: str,
    ) -> PythonFileContract:
        """Build one validation contract from the approved ContractPack."""
        runtime_dependencies = {
            normalized_dependency_name(dependency)
            for dependency in contract_pack.dependency_requirements
            if dependency.strip()
        }
        test_dependencies = {
            normalized_dependency_name(dependency)
            for dependency in contract_pack.testing_strategy.test_dependencies
            if dependency.strip()
        }
        local_modules = collect_local_python_modules(changed_paths)
        return cls(
            runtime_dependencies=frozenset(runtime_dependencies),
            test_dependencies=frozenset(test_dependencies),
            local_modules=frozenset(local_modules),
            language=language,
        )

    def validate_python_file(self, *, path: str, content: str) -> list[str]:
        """Return syntax and undeclared-import issues for one generated Python file."""
        issues: list[str] = []
        try:
            ast.parse(content)
        except SyntaxError as exc:
            issues.append(
                _localized(
                    self.language,
                    f"syntax error in {path}: {exc}",
                    f"{path} 存在语法错误：{exc}",
                )
            )
            return issues

        undeclared_modules: list[str] = []
        allowed_dependencies = set(self.runtime_dependencies)
        if path.startswith("tests/"):
            allowed_dependencies.update(self.test_dependencies)
        stdlib_modules = {name.lower() for name in getattr(sys, "stdlib_module_names", set())}
        for module_name in sorted(imported_top_level_modules(content)):
            normalized = module_name.lower()
            if normalized in {"src", "tests", "__future__"}:
                continue
            if normalized in self.local_modules:
                continue
            if normalized in stdlib_modules:
                continue
            if normalized in allowed_dependencies:
                continue
            undeclared_modules.append(module_name)
        if undeclared_modules:
            issues.append(
                _localized(
                    self.language,
                    (
                        f"undeclared third-party imports in {path}: "
                        f"{', '.join(undeclared_modules)}. "
                        "Declare them in ContractPack.dependency_requirements or remove them from the implementation."
                    ),
                    (
                        f"未声明第三方依赖：{path} -> {', '.join(undeclared_modules)}。"
                        "请先在 ContractPack.dependency_requirements 中声明，或从实现中移除。"
                    ),
                )
            )
        return issues
