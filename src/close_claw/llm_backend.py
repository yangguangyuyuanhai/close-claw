"""LLM backend integration for close_claw.

This module isolates external model invocation from the rest of the system:

- Agents consume a backend interface instead of owning HTTP details directly.
- Transport concerns stay here so Architect/Tester/Executor/Judge can remain role-focused.
- Trace records are collected separately so orchestration can audit model usage.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def utc_now_iso() -> str:
    """Return an ISO-8601 timestamp for lightweight trace records."""
    return datetime.now(timezone.utc).isoformat()


class LLMBackendError(RuntimeError):
    """Raised when an external LLM backend fails."""


@dataclass
class LLMCompletion:
    """Normalized completion payload returned from an external model backend."""

    content: str
    requested_model: str
    resolved_model: str
    input_tokens: int
    output_tokens: int
    raw_response: dict[str, Any]
    finish_reason: str | None = None


class TruncatedStructuredOutputError(LLMBackendError):
    """Raised when a structured model response hit the output limit before the payload completed."""

    def __init__(
        self,
        *,
        artifact_type: str,
        requested_max_tokens: int | None,
        output_tokens: int,
        finish_reason: str | None,
        detail: str,
        retry_history: list[dict[str, Any]] | None = None,
        path: str | None = None,
        patch_index: int | None = None,
        missing_fields: list[str] | None = None,
        failure_fingerprint: str | None = None,
    ) -> None:
        """Capture the physical truncation metadata so the control chain can classify it upstream."""
        self.artifact_type = artifact_type
        self.requested_max_tokens = requested_max_tokens
        self.output_tokens = output_tokens
        self.finish_reason = finish_reason
        self.detail = detail
        self.retry_history = list(retry_history or [])
        self.path = path
        self.patch_index = patch_index
        self.missing_fields = list(missing_fields or [])
        self.failure_fingerprint = failure_fingerprint
        super().__init__(self._build_message())

    def _build_message(self) -> str:
        """Render a stable control-plane-friendly summary for truncation failures."""
        segments = [
            f"{self.artifact_type} output was truncated before the structured payload completed.",
        ]
        if self.finish_reason:
            segments.append(f"finish_reason={self.finish_reason}.")
        if self.requested_max_tokens is not None:
            segments.append(f"requested_max_tokens={self.requested_max_tokens}.")
        if self.output_tokens:
            segments.append(f"output_tokens={self.output_tokens}.")
        if self.path:
            segments.append(f"path=`{self.path}`.")
        if self.patch_index is not None:
            segments.append(f"patch_index={self.patch_index}.")
        if self.missing_fields:
            segments.append(f"missing_fields={self.missing_fields}.")
        segments.append(self.detail)
        return " ".join(segment for segment in segments if segment)


@dataclass
class GLMBackendConfig:
    """Transport and model configuration for the GLM backend adapter."""

    api_key: str
    api_model: str = "glm-5"
    fallback_api_model: str | None = None
    product_label: str = "GLM-5"
    endpoint: str = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
    temperature: float = 0.2
    max_tokens: int = 4096
    timeout_seconds: float = 90.0
    thinking_type: str = "disabled"
    max_retries: int = 2
    retry_backoff_seconds: float = 1.0
    json_parse_retry_attempts: int = 2
    json_retry_max_tokens: int = 12_288
    json_retry_growth_factor: float = 1.75
    json_retry_min_increment: int = 1_024


class GLMBackend:
    """HTTP adapter for Zhipu BigModel chat completions.

    This class only knows how to send requests and normalize responses. It does not
    decide prompts, routing, artifact schemas, or retry policy.
    """

    def __init__(self, config: GLMBackendConfig) -> None:
        """Store backend configuration so callers can reuse one transport adapter."""
        self.config = config

    @classmethod
    def from_env(
        cls,
        *,
        api_key_env: str = "ZHIPUAI_API_KEY",
        api_model: str = "glm-5",
        fallback_api_model: str | None = None,
        product_label: str = "GLM-5",
        endpoint: str = "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        temperature: float = 0.2,
        max_tokens: int = 4096,
        timeout_seconds: float = 90.0,
        thinking_type: str = "disabled",
        max_retries: int = 2,
        retry_backoff_seconds: float = 1.0,
        json_parse_retry_attempts: int = 2,
        json_retry_max_tokens: int = 12_288,
        json_retry_growth_factor: float = 1.75,
        json_retry_min_increment: int = 1_024,
    ) -> "GLMBackend":
        """Build a backend from environment variables so API keys stay out of source control."""
        api_key = os.environ.get(api_key_env) or os.environ.get("ZAI_API_KEY") or os.environ.get("BIGMODEL_API_KEY")
        if not api_key:
            raise LLMBackendError(f"missing API key in environment variable {api_key_env}")
        return cls(
            GLMBackendConfig(
                api_key=api_key,
                api_model=api_model,
                fallback_api_model=fallback_api_model,
                product_label=product_label,
                endpoint=endpoint,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout_seconds=timeout_seconds,
                thinking_type=thinking_type,
                max_retries=max_retries,
                retry_backoff_seconds=retry_backoff_seconds,
                json_parse_retry_attempts=json_parse_retry_attempts,
                json_retry_max_tokens=json_retry_max_tokens,
                json_retry_growth_factor=json_retry_growth_factor,
                json_retry_min_increment=json_retry_min_increment,
            )
        )

    def complete_text(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMCompletion:
        """Request a free-form text completion while preserving token/accounting metadata."""
        return self._request(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=None,
        )

    def complete_json(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[LLMCompletion, dict[str, Any]]:
        """Request a JSON object and retry with a larger bounded token budget when output looks truncated."""
        requested_max_tokens = self.config.max_tokens if max_tokens is None else max_tokens
        current_max_tokens = requested_max_tokens
        attempt_history: list[dict[str, Any]] = []
        last_error: LLMBackendError | None = None

        for retry_index in range(self.config.json_parse_retry_attempts + 1):
            completion = self._request(
                messages,
                temperature=temperature,
                max_tokens=current_max_tokens,
                response_format={"type": "json_object"},
            )
            try:
                payload = self._extract_json_object(completion.content)
            except LLMBackendError as exc:
                last_error = exc
                attempt_history.append(
                    {
                        "attempt_index": retry_index,
                        "requested_max_tokens": current_max_tokens,
                        "resolved_model": completion.resolved_model,
                        "input_tokens": completion.input_tokens,
                        "output_tokens": completion.output_tokens,
                        "parse_error": str(exc),
                    }
                )
                if not self._should_retry_json_parse(completion, requested_max_tokens=current_max_tokens, retry_index=retry_index):
                    raise self._finalize_json_parse_error(exc, attempt_history) from exc
                current_max_tokens = self._next_json_retry_max_tokens(current_max_tokens)
                continue

            if not attempt_history:
                return completion, payload

            attempt_history.append(
                {
                    "attempt_index": retry_index,
                    "requested_max_tokens": current_max_tokens,
                    "resolved_model": completion.resolved_model,
                    "input_tokens": completion.input_tokens,
                    "output_tokens": completion.output_tokens,
                    "parse_error": None,
                }
            )
            return self._combine_json_retry_completion(completion, attempt_history), payload

        if last_error is None:  # pragma: no cover - defensive guard
            raise LLMBackendError("GLM backend JSON parsing failed without an explicit error")
        raise self._finalize_json_parse_error(last_error, attempt_history)

    def _request(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None,
        max_tokens: int | None,
        response_format: dict[str, Any] | None,
    ) -> LLMCompletion:
        """Execute one chat completion HTTP request and normalize the provider response."""
        return self._request_with_model(
            self.config.api_model,
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
        )

    def _request_with_model(
        self,
        api_model: str,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None,
        max_tokens: int | None,
        response_format: dict[str, Any] | None,
        retry_count: int = 0,
    ) -> LLMCompletion:
        """Execute one request against a concrete provider model code."""
        payload: dict[str, Any] = {
            "model": api_model,
            "messages": messages,
            "temperature": self.config.temperature if temperature is None else temperature,
            "max_tokens": self.config.max_tokens if max_tokens is None else max_tokens,
            "thinking": {"type": self.config.thinking_type},
        }
        if response_format is not None:
            payload["response_format"] = response_format

        request = Request(
            self.config.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.config.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.config.timeout_seconds) as response:
                raw_body = response.read().decode("utf-8")
        except HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            if self._should_retry_with_fallback(exc.code, body, attempted_model=api_model):
                return self._request_with_model(
                    self.config.fallback_api_model or api_model,
                    messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_format=response_format,
                    retry_count=retry_count,
                )
            raise LLMBackendError(f"GLM backend HTTP {exc.code}: {body}") from exc
        except URLError as exc:
            if self._should_retry_network_error(exc, retry_count=retry_count):
                time.sleep(self.config.retry_backoff_seconds * (retry_count + 1))
                return self._request_with_model(
                    api_model,
                    messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_format=response_format,
                    retry_count=retry_count + 1,
                )
            raise LLMBackendError(f"GLM backend connection failed: {exc}") from exc

        data = json.loads(raw_body)
        choices = data.get("choices") or []
        if not choices:
            raise LLMBackendError(f"GLM backend returned no choices: {data}")
        message = choices[0].get("message") or {}
        content = message.get("content")
        if isinstance(content, list):
            content = "".join(
                item.get("text", "")
                for item in content
                if isinstance(item, dict)
            )
        if not isinstance(content, str) or not content.strip():
            raise LLMBackendError(f"GLM backend returned empty content: {data}")
        usage = data.get("usage") or {}
        choice = choices[0] or {}
        return LLMCompletion(
            content=content.strip(),
            requested_model=self.config.product_label,
            resolved_model=data.get("model", self.config.api_model),
            input_tokens=int(usage.get("prompt_tokens", 0)),
            output_tokens=int(usage.get("completion_tokens", 0)),
            raw_response=data,
            finish_reason=choice.get("finish_reason"),
        )

    def _should_retry_with_fallback(self, status_code: int, body: str, *, attempted_model: str) -> bool:
        """Return whether the failure looks like an unsupported model code and should try the fallback."""
        fallback_model = self.config.fallback_api_model
        if not fallback_model or fallback_model == attempted_model:
            return False
        if status_code not in {400, 403, 404}:
            return False
        lowered = body.lower()
        return (
            "model" in lowered
            or "模型" in body
            or "无权访问" in body
            or "not allowed" in lowered
            or "unauthorized" in lowered
        )

    def _should_retry_network_error(self, error: URLError, *, retry_count: int) -> bool:
        """Return whether a transient transport error should be retried."""
        if retry_count >= self.config.max_retries:
            return False
        reason = str(getattr(error, "reason", error)).lower()
        return any(
            marker in reason
            for marker in ("timed out", "timeout", "unexpected eof", "connection reset", "temporary failure")
        )

    def _extract_json_object(self, content: str) -> dict[str, Any]:
        """Recover the first valid JSON object from raw model text output."""
        stripped = content.strip()
        candidates = [stripped]
        if "```" in stripped:
            for chunk in stripped.split("```"):
                chunk = chunk.strip()
                if not chunk:
                    continue
                if chunk.startswith("json"):
                    chunk = chunk[4:].strip()
                candidates.append(chunk)
        for candidate in candidates:
            try:
                parsed = json.loads(candidate)
            except json.JSONDecodeError:
                start = candidate.find("{")
                end = candidate.rfind("}")
                if start == -1 or end == -1 or end <= start:
                    continue
                try:
                    parsed = json.loads(candidate[start : end + 1])
                except json.JSONDecodeError:
                    continue
            if isinstance(parsed, dict):
                return parsed
        raise LLMBackendError(f"GLM backend did not return a valid JSON object: {content}")

    def _should_retry_json_parse(
        self,
        completion: LLMCompletion,
        *,
        requested_max_tokens: int,
        retry_index: int,
    ) -> bool:
        """Return whether a malformed JSON response should get one larger bounded retry."""
        if retry_index >= self.config.json_parse_retry_attempts:
            return False
        if requested_max_tokens >= self.config.json_retry_max_tokens:
            return False
        return self._looks_like_truncated_json_output(
            completion.content,
            output_tokens=completion.output_tokens,
            requested_max_tokens=requested_max_tokens,
        )

    def _next_json_retry_max_tokens(self, current_max_tokens: int) -> int:
        """Return the next bounded token budget used when retrying a truncated JSON response."""
        grown = int(current_max_tokens * self.config.json_retry_growth_factor)
        increased = max(current_max_tokens + self.config.json_retry_min_increment, grown)
        return min(self.config.json_retry_max_tokens, increased)

    def _combine_json_retry_completion(
        self,
        completion: LLMCompletion,
        attempt_history: list[dict[str, Any]],
    ) -> LLMCompletion:
        """Aggregate retry token usage into the final completion while keeping provider metadata intact."""
        raw_response = dict(completion.raw_response)
        raw_response["close_claw_json_retry_history"] = attempt_history
        return LLMCompletion(
            content=completion.content,
            requested_model=completion.requested_model,
            resolved_model=completion.resolved_model,
            input_tokens=sum(int(item.get("input_tokens", 0)) for item in attempt_history),
            output_tokens=sum(int(item.get("output_tokens", 0)) for item in attempt_history),
            raw_response=raw_response,
            finish_reason=completion.finish_reason,
        )

    def _finalize_json_parse_error(
        self,
        error: LLMBackendError,
        attempt_history: list[dict[str, Any]],
    ) -> LLMBackendError:
        """Attach bounded retry history to the terminal JSON-parse failure."""
        if not attempt_history:
            return error
        if self._attempt_history_looks_truncated(attempt_history):
            last_attempt = attempt_history[-1]
            return TruncatedStructuredOutputError(
                artifact_type="JSON object",
                requested_max_tokens=int(last_attempt.get("requested_max_tokens", 0) or 0) or None,
                output_tokens=int(last_attempt.get("output_tokens", 0)),
                finish_reason="length",
                detail=str(error),
                retry_history=attempt_history,
            )
        return LLMBackendError(f"{error} | retry_history={json.dumps(attempt_history, ensure_ascii=False)}")

    def _attempt_history_looks_truncated(self, attempt_history: list[dict[str, Any]]) -> bool:
        """Return whether the recorded JSON-parse retries look like repeated output-budget exhaustion."""
        if not attempt_history:
            return False
        for attempt in attempt_history:
            requested = int(attempt.get("requested_max_tokens", 0) or 0)
            emitted = int(attempt.get("output_tokens", 0) or 0)
            if requested > 0 and emitted >= max(256, int(requested * 0.85)):
                return True
        return False

    def _looks_like_truncated_json_output(
        self,
        content: str,
        *,
        output_tokens: int,
        requested_max_tokens: int,
    ) -> bool:
        """Heuristically detect when the provider likely stopped mid-JSON due to output budget pressure."""
        stripped = content.strip()
        if not stripped:
            return False
        json_like = (
            stripped.startswith("{")
            or stripped.startswith("```json")
            or '"changed_files"' in stripped
            or '"contract_test_pack"' in stripped
            or '"health_check_rules"' in stripped
        )
        if not json_like:
            return False
        if not self._json_delimiters_balanced(stripped):
            return True
        return output_tokens >= max(256, int(requested_max_tokens * 0.85))

    def _json_delimiters_balanced(self, text: str) -> bool:
        """Return whether braces, brackets, and string delimiters are closed in a JSON-like payload."""
        stack: list[str] = []
        in_string = False
        escape = False
        for char in text:
            if in_string:
                if escape:
                    escape = False
                    continue
                if char == "\\":
                    escape = True
                    continue
                if char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char in "{[":
                stack.append(char)
            elif char == "}":
                if not stack or stack.pop() != "{":
                    return False
            elif char == "]":
                if not stack or stack.pop() != "[":
                    return False
        return not in_string and not stack


def completion_hit_token_limit(
    completion: LLMCompletion,
    *,
    requested_max_tokens: int | None = None,
) -> bool:
    """Return whether one normalized completion likely stopped because it hit the output budget."""
    if completion.finish_reason == "length":
        return True
    budget = requested_max_tokens
    if budget is None:
        raw_budget = completion.raw_response.get("max_tokens")
        if isinstance(raw_budget, int):
            budget = raw_budget
    if budget is None:
        retry_history = completion.raw_response.get("close_claw_json_retry_history")
        if isinstance(retry_history, list) and retry_history:
            budget = int(retry_history[-1].get("requested_max_tokens", 0) or 0) or None
    if budget is None:
        return False
    return completion.output_tokens >= max(256, int(int(budget) * 0.85))


class LLMTracingMixin:
    """Collect trace records for LLM-backed agent calls.

    The mixin keeps tracing separate from role logic so agents can opt into auditing
    without inheriting transport or orchestration responsibilities.
    """

    def __init__(self) -> None:
        """Initialize an in-memory trace buffer for the current process."""
        self._llm_call_records: list[dict[str, Any]] = []

    def _record_llm_call(
        self,
        *,
        agent_role: str,
        operation: str,
        messages: list[dict[str, Any]],
        completion: LLMCompletion,
        parsed_payload: Any | None,
    ) -> None:
        """Append one structured LLM call record for later persistence by the pipeline."""
        self._llm_call_records.append(
            {
                "agent_role": agent_role,
                "operation": operation,
                "created_at": utc_now_iso(),
                "requested_model": completion.requested_model,
                "resolved_model": completion.resolved_model,
                "input_tokens": completion.input_tokens,
                "output_tokens": completion.output_tokens,
                "messages": messages,
                "response_content": completion.content,
                "parsed_payload": parsed_payload,
                "raw_response": completion.raw_response,
            }
        )

    def drain_llm_call_records(self) -> list[dict[str, Any]]:
        """Return and clear buffered trace records so callers can persist them exactly once."""
        records = list(self._llm_call_records)
        self._llm_call_records.clear()
        return records


class ChatCompletionBackend(Protocol):
    """Protocol implemented by structured chat-completion backends used by the role agents."""

    def complete_text(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMCompletion:
        """Return a free-form text completion plus token/accounting metadata."""
        ...

    def complete_json(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[LLMCompletion, dict[str, Any]]:
        """Return a JSON completion plus the parsed dictionary payload."""
        ...


def merge_json_payload(base: Any, overrides: Any) -> Any:
    """Recursively merge JSON-like dictionaries while replacing non-dict values wholesale."""
    if isinstance(base, dict) and isinstance(overrides, dict):
        merged = dict(base)
        for key, value in overrides.items():
            merged[key] = merge_json_payload(base.get(key), value) if key in base else value
        return merged
    return overrides
