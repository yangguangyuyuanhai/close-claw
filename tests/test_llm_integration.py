"""LLM integration tests for backend-driven agent execution."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from close_claw import PipelineRunner
from close_claw.execution_layer import Architect, Executor, Tester as TestDesigner
from close_claw.llm_backend import LLMCompletion
from close_claw.validation_layer import Judge, Validator
from close_claw.workspace import RunWorkspace


class FakeBackend:
    """Deterministic chat backend used to test LLM-enabled flows without network access."""

    def __init__(self, responses: list[dict[str, Any]]) -> None:
        """Store scripted responses that will be consumed in call order."""
        self.responses = list(responses)

    def complete_json(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[LLMCompletion, dict[str, Any]]:
        """Return the next scripted JSON payload plus a normalized completion record."""
        payload = self._next_response("json")
        return self._completion(messages, payload["content"]), payload["payload"]

    def complete_text(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMCompletion:
        """Return the next scripted text payload plus a normalized completion record."""
        payload = self._next_response("text")
        return self._completion(messages, payload["content"])

    def _next_response(self, expected_kind: str) -> dict[str, Any]:
        """Consume the next scripted response and validate its declared kind."""
        if not self.responses:
            raise AssertionError("fake backend ran out of scripted responses")
        payload = self.responses.pop(0)
        if payload["kind"] != expected_kind:
            raise AssertionError(f"expected {expected_kind} response, received {payload['kind']}")
        return payload

    def _completion(self, messages: list[dict[str, Any]], content: str) -> LLMCompletion:
        """Create a normalized completion record with deterministic token counts."""
        return LLMCompletion(
            content=content,
            requested_model="GLM-5.1",
            resolved_model="fake-glm-5.1",
            input_tokens=123,
            output_tokens=45,
            raw_response={"messages": messages, "content": content},
        )


def _task_fields() -> dict[str, object]:
    """Return a stable task payload used by the end-to-end LLM integration test."""
    return {
        "success_criteria": ["tests pass", "docker validation only"],
        "key_constraints": ["python only", "docker validation only"],
        "explicit_non_goals": ["distributed orchestration"],
    }


def _read_latest_supporting_artifact(
    workspace: RunWorkspace,
    run_id: str,
    relative_path: str,
    *,
    max_attempt_no: int,
) -> str:
    """Return the latest matching supporting artifact across all attempts for one run."""
    for attempt_no in range(max_attempt_no, 0, -1):
        path = workspace.attempt_dir(run_id, attempt_no) / "artifacts" / relative_path
        if path.exists():
            return path.read_text(encoding="utf-8")
    raise FileNotFoundError(relative_path)


def test_pipeline_runner_completes_with_llm_enabled_agents() -> None:
    """Verify that a backend-driven pipeline run still respects the full control flow."""
    with TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        workspace = RunWorkspace(root)
        canonical_workspace = root / "canonical"
        backend = FakeBackend(
            [
                {
                    "kind": "json",
                    "content": json.dumps({"startup_instructions": "python src/build_payment_service.py"}),
                    "payload": {"startup_instructions": "python src/build_payment_service.py"},
                },
                {
                    "kind": "json",
                    "content": json.dumps({"recommended_inquiries": ["Is the API path stable?", "Are mocks sufficient?"]}),
                    "payload": {"recommended_inquiries": ["Is the API path stable?", "Are mocks sufficient?"]},
                },
                {
                    "kind": "json",
                    "content": json.dumps({"contract_test_pack": {"test_commands": ["pytest tests/"]}}),
                    "payload": {"contract_test_pack": {"test_commands": ["pytest tests/"]}},
                },
                {
                    "kind": "json",
                    "content": json.dumps({"recommended_inquiries": ["Do blockers map to criteria?", "Any extra probes needed?"]}),
                    "payload": {"recommended_inquiries": ["Do blockers map to criteria?", "Any extra probes needed?"]},
                },
                {
                    "kind": "json",
                    "content": json.dumps(
                        {
                            "change_summary": "LLM-generated payment service",
                            "changed_file_plans": [
                                {
                                    "path": "src/__init__.py",
                                    "operation": "add",
                                    "purpose": "Package marker for generated runtime code.",
                                    "content_guidance": ["Keep the file minimal."],
                                },
                                {
                                    "path": "src/build_payment_service.py",
                                    "operation": "add",
                                    "purpose": "Primary implementation module.",
                                    "content_guidance": ["Return the task goal from main()."],
                                },
                                {
                                    "path": "tests/test_build_payment_service.py",
                                    "operation": "add",
                                    "purpose": "Executable contract tests.",
                                    "content_guidance": ["Use the declared testing strategy only."],
                                },
                            ],
                        }
                    ),
                    "payload": {
                        "change_summary": "LLM-generated payment service",
                        "changed_file_plans": [
                            {
                                "path": "src/__init__.py",
                                "operation": "add",
                                "purpose": "Package marker for generated runtime code.",
                                "content_guidance": ["Keep the file minimal."],
                            },
                            {
                                "path": "src/build_payment_service.py",
                                "operation": "add",
                                "purpose": "Primary implementation module.",
                                "content_guidance": ["Return the task goal from main()."],
                            },
                            {
                                "path": "tests/test_build_payment_service.py",
                                "operation": "add",
                                "purpose": "Executable contract tests.",
                                "content_guidance": ["Use the declared testing strategy only."],
                            },
                        ],
                    },
                },
                {
                    "kind": "text",
                    "content": "\"\"\"GLM generated implementation.\"\"\"\n\n"
                    "def main() -> str:\n"
                    "    return 'Build payment service'\n\n"
                    "if __name__ == '__main__':\n"
                    "    print(main())\n",
                },
                {
                    "kind": "text",
                    "content": "\"\"\"GLM generated tests.\"\"\"\n\n"
                    "from src.build_payment_service import main\n\n"
                    "def test_main_returns_task_goal() -> None:\n"
                    "    assert main() == 'Build payment service'\n",
                },
                {
                    "kind": "json",
                    "content": json.dumps({"confidence": 0.92, "reasoning_summary": "LLM judge confirms the result."}),
                    "payload": {"confidence": 0.92, "reasoning_summary": "LLM judge confirms the result."},
                },
            ]
        )
        runner = PipelineRunner(
            workspace,
            canonical_workspace,
            architect=Architect(backend=backend),
            tester=TestDesigner(backend=backend),
            executor=Executor(canonical_workspace, backend=backend),
            validator=Validator(judge=Judge(backend=backend)),
        )

        outcome = runner.run_task(
            "Build payment service",
            explicit_fields=_task_fields(),
            gate_inputs={
                "architect_gate": [["/approve architect approved"]],
                "tester_gate": [["/approve tester approved"]],
            },
        )

        manifest = workspace.load_run_manifest(outcome.run_id)
        architect_trace = _read_latest_supporting_artifact(
            workspace,
            outcome.run_id,
            "llm_calls/architect_context.json",
            max_attempt_no=outcome.attempt_no,
        )
        tester_trace = _read_latest_supporting_artifact(
            workspace,
            outcome.run_id,
            "llm_calls/tester_context.json",
            max_attempt_no=outcome.attempt_no,
        )
        executor_trace = _read_latest_supporting_artifact(
            workspace,
            outcome.run_id,
            "llm_calls/executor_context.json",
            max_attempt_no=outcome.attempt_no,
        )
        judge_trace = _read_latest_supporting_artifact(
            workspace,
            outcome.run_id,
            "llm_calls/judge_context.json",
            max_attempt_no=outcome.attempt_no,
        )

        assert outcome.status == "succeeded"
        assert manifest.total_token_consumption["architect"] == 168
        assert manifest.total_token_consumption["tester"] == 168
        assert manifest.total_token_consumption["executor"] == 504
        assert manifest.total_token_consumption["judge"] == 168
        assert "fake-glm-5.1" in architect_trace
        assert "fake-glm-5.1" in tester_trace
        assert "fake-glm-5.1" in executor_trace
        assert "fake-glm-5.1" in judge_trace
        assert "generate_implementation_blueprint" in executor_trace
        assert "generate_changed_file:src/build_payment_service.py" in executor_trace
