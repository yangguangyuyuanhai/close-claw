"""Unit tests for GLM backend retry behavior and JSON parsing robustness."""

from __future__ import annotations

from close_claw.llm_backend import GLMBackend, GLMBackendConfig, LLMCompletion


def test_glm_backend_retries_truncated_json_with_larger_max_tokens(monkeypatch) -> None:  # noqa: ANN001
    """Verify that malformed JSON likely caused by truncation gets one larger bounded retry."""

    backend = GLMBackend(
        GLMBackendConfig(
            api_key="test-key",
            json_parse_retry_attempts=2,
            json_retry_max_tokens=9_000,
            json_retry_growth_factor=1.75,
            json_retry_min_increment=1_024,
        )
    )
    requested_budgets: list[int] = []
    responses = [
        LLMCompletion(
            content='{"change_summary":"broken","changed_files":[',
            requested_model="GLM-5",
            resolved_model="glm-5",
            input_tokens=400,
            output_tokens=3_000,
            raw_response={"attempt": 1},
        ),
        LLMCompletion(
            content='{"change_summary":"fixed","changed_files":[]}',
            requested_model="GLM-5",
            resolved_model="glm-5",
            input_tokens=420,
            output_tokens=800,
            raw_response={"attempt": 2},
        ),
    ]

    def fake_request(messages, *, temperature, max_tokens, response_format):  # noqa: ANN001
        requested_budgets.append(int(max_tokens))
        return responses.pop(0)

    monkeypatch.setattr(backend, "_request", fake_request)

    completion, payload = backend.complete_json(
        [{"role": "user", "content": "return merge candidate"}],
        temperature=0.1,
        max_tokens=3_200,
    )

    assert requested_budgets == [3_200, 5_600]
    assert payload["change_summary"] == "fixed"
    assert completion.input_tokens == 820
    assert completion.output_tokens == 3_800
    assert len(completion.raw_response["close_claw_json_retry_history"]) == 2
