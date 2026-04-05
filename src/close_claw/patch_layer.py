"""Patch planning and deterministic application helpers for Executor.

This module isolates patch mechanics from orchestration:

- patch plans are explicit data contracts
- patch application is deterministic and auditable
- patch failures surface before sandbox execution

Executor therefore stays focused on generation sequencing instead of turning
into a monolithic editor/validator/applicator class.
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from .models import ChangedFilePatchPlan, FilePatch
from .serialization import from_dict


def _localized(language: str, en: str, zh: str) -> str:
    """Return a localized patch-layer message."""
    return zh if language == "zh" else en


class PatchApplicationError(ValueError):
    """Raised when a generated patch plan cannot be applied deterministically."""

    def __init__(self, *, path: str, patch_id: str, reason: str) -> None:
        """Capture the path, patch id, and deterministic apply failure reason."""
        self.path = path
        self.patch_id = patch_id
        self.reason = reason
        super().__init__(f"Patch application failed for `{path}` at `{patch_id}`: {reason}")


class PatchPayloadShapeError(ValueError):
    """Raised when a raw ChangedFilePatchPlan payload still misses semantic fields after normalization."""

    def __init__(
        self,
        *,
        path: str,
        patch_index: int,
        missing_fields: list[str],
        normalization_applied: bool,
        detail: str | None = None,
        raw_payload: dict[str, Any] | None = None,
        normalized_payload: dict[str, Any] | None = None,
        normalization_notes: list[str] | None = None,
    ) -> None:
        """Capture the failing patch focus so Steward can reason about repeated shape failures."""
        self.path = path
        self.patch_index = patch_index
        self.missing_fields = sorted(missing_fields)
        self.normalization_applied = normalization_applied
        self.detail = detail
        self.raw_payload = deepcopy(raw_payload) if raw_payload is not None else None
        self.normalized_payload = deepcopy(normalized_payload) if normalized_payload is not None else None
        self.normalization_notes = list(normalization_notes or [])
        self.failure_fingerprint = _shape_failure_fingerprint(
            path=path,
            patch_index=patch_index,
            missing_fields=self.missing_fields,
            detail=detail,
        )
        super().__init__(self._build_message())

    def _build_message(self) -> str:
        """Render a stable message that stays compatible with artifact-shape diagnostics."""
        rendered_missing = ", ".join(f"`{field_name}`" for field_name in self.missing_fields)
        suffix = f" failure_fingerprint={self.failure_fingerprint}"
        if self.detail:
            return (
                f"ChangedFilePatchPlan contains an incomplete `patches[{self.patch_index}]` item. "
                f"Each FilePatch must define {rendered_missing}. detail={self.detail}.{suffix}"
            )
        return (
            f"ChangedFilePatchPlan contains an incomplete `patches[{self.patch_index}]` item. "
            f"Each FilePatch must define {rendered_missing}.{suffix}"
        )


class PatchStreamProtocolError(ValueError):
    """Raised when the XML-tagged RFC6902 patch-stream protocol is malformed."""

    def __init__(self, detail: str) -> None:
        """Capture one protocol-level parsing or operation-application failure."""
        self.detail = detail
        super().__init__(f"ChangedFilePatchPlan XML-tagged patch protocol is invalid: {detail}")


@dataclass(frozen=True)
class PatchApplicationResult:
    """Result of applying a patch plan to one file body."""

    content: str
    patch_count: int


@dataclass(frozen=True)
class XmlTaggedOperationStreamState:
    """Finite-state machine state for incrementally decoding XML-tagged RFC6902 operations."""

    partial_buffer: str = ""
    inside_operation: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serialize stream state so continuation checkpoints can persist it."""
        return {
            "partial_buffer": self.partial_buffer,
            "inside_operation": self.inside_operation,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any] | None) -> XmlTaggedOperationStreamState:
        """Hydrate one persisted stream state dictionary."""
        if payload is None:
            return cls()
        expected_keys = {"partial_buffer", "inside_operation"}
        payload_keys = set(payload)
        if payload_keys != expected_keys:
            raise ValueError(
                "xml-tagged operation stream state must contain exactly `partial_buffer` and `inside_operation`"
            )
        return cls(
            partial_buffer=str(payload.get("partial_buffer", "")),
            inside_operation=bool(payload.get("inside_operation", False)),
        )


@dataclass(frozen=True)
class PatchPayloadNormalizationResult:
    """Decoded and normalized per-file patch payload plus its audit metadata."""

    patch_plan: ChangedFilePatchPlan
    raw_payload: dict[str, Any]
    normalized_payload: dict[str, Any]
    normalization_applied: bool
    normalization_notes: list[str]
    failure_fingerprint: str | None


def initial_xml_tagged_operation_stream_state() -> XmlTaggedOperationStreamState:
    """Return the zero state for one XML-tagged RFC6902 operation stream parser."""
    return XmlTaggedOperationStreamState()


def decode_xml_tagged_operation_stream_chunk(
    chunk: str,
    *,
    state: XmlTaggedOperationStreamState | None = None,
) -> tuple[list[dict[str, Any]], XmlTaggedOperationStreamState]:
    """Decode complete XML-tagged RFC6902 operations while retaining partial trailing state.

    The protocol expects each top-level operation to be wrapped as `<op>{...}</op>`.
    Each completed operation body is parsed as one JSON object immediately; any trailing
    incomplete tag or unterminated operation is preserved in the returned FSM state so a
    later continuation chunk can resume decoding exactly where the stream stopped.
    """
    open_tag = "<op>"
    close_tag = "</op>"
    current = state or initial_xml_tagged_operation_stream_state()
    buffer = current.partial_buffer + chunk
    objects: list[dict[str, Any]] = []

    while True:
        stripped = buffer.lstrip()
        if not stripped:
            return objects, XmlTaggedOperationStreamState(partial_buffer="", inside_operation=False)
        if not stripped.startswith(open_tag):
            start_index = stripped.find(open_tag)
            if start_index == -1:
                if open_tag.startswith(stripped):
                    return objects, XmlTaggedOperationStreamState(
                        partial_buffer=stripped,
                        inside_operation=False,
                    )
                raise PatchStreamProtocolError(
                    f"expected the next XML patch item to begin with `{open_tag}`, received `{stripped[:16]}`"
                )
            prefix = stripped[:start_index]
            if prefix.strip():
                raise PatchStreamProtocolError(
                    f"encountered unexpected non-whitespace content before `{open_tag}`"
                )
            stripped = stripped[start_index:]

        close_index = stripped.find(close_tag, len(open_tag))
        if close_index == -1:
            return objects, XmlTaggedOperationStreamState(
                partial_buffer=stripped,
                inside_operation=True,
            )

        body = stripped[len(open_tag) : close_index].strip()
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise PatchStreamProtocolError(
                f"could not parse one XML-tagged RFC6902 operation body: {exc}"
            ) from exc
        if not isinstance(payload, dict):
            raise PatchStreamProtocolError(
                f"each XML-tagged patch item must decode to an object, received {type(payload).__name__}"
            )
        objects.append(payload)
        buffer = stripped[close_index + len(close_tag) :]


def apply_rfc6902_operations(
    document: dict[str, Any],
    operations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Apply a bounded subset of RFC6902 operations to one JSON-like document."""
    updated = deepcopy(document)
    for operation in operations:
        _apply_rfc6902_operation(updated, operation)
    return updated


def decode_changed_file_patch_payload(
    *,
    path: str,
    operation: str,
    purpose: str,
    final_assertions: list[str],
    raw_payload: dict[str, Any],
    merged_payload: dict[str, Any],
    baseline_content: str,
) -> PatchPayloadNormalizationResult:
    """Decode one raw patch payload through normalization and semantic validation."""
    raw_copy = deepcopy(raw_payload)
    normalized_payload = deepcopy(merged_payload)
    normalization_notes: list[str] = []
    normalization_applied = False

    patches = normalized_payload.get("patches")
    if patches is None:
        patches = []
        normalized_payload["patches"] = patches
    if not isinstance(patches, list):
        raise PatchPayloadShapeError(
            path=path,
            patch_index=0,
            missing_fields=["patches"],
            normalization_applied=False,
            detail=f"expected a list of FilePatch objects, received {type(patches).__name__}",
            raw_payload=raw_copy,
            normalized_payload=normalized_payload,
        )

    for patch_index, patch_payload in enumerate(patches):
        if not isinstance(patch_payload, dict):
            raise PatchPayloadShapeError(
                path=path,
                patch_index=patch_index,
                missing_fields=["patches"],
                normalization_applied=False,
                detail=f"expected an object, received {type(patch_payload).__name__}",
                raw_payload=raw_copy,
                normalized_payload=normalized_payload,
            )
        patch_type = str(patch_payload.get("patch_type") or "")
        if patch_type == "replace_entire" and patch_payload.get("target_snippet") is None:
            patch_payload["target_snippet"] = ""
            normalization_applied = True
            normalization_notes.append(
                f"patches[{patch_index}].target_snippet defaulted to an empty string for replace_entire."
            )
        if patch_payload.get("replace_all") is None:
            patch_payload["replace_all"] = False
            normalization_applied = True
            normalization_notes.append(
                f"patches[{patch_index}].replace_all defaulted to false by the patch protocol."
            )
        if not _has_meaningful_value(patch_payload.get("rationale")):
            patch_payload["rationale"] = _default_patch_rationale(
                path=path,
                purpose=purpose,
                patch_type=patch_type or "unknown_patch",
            )
            normalization_applied = True
            normalization_notes.append(
                f"patches[{patch_index}].rationale was synthesized deterministically by the patch protocol."
            )
        missing_fields: list[str] = []
        if not _has_meaningful_value(patch_payload.get("patch_id")):
            missing_fields.append("patch_id")
        if not _has_meaningful_value(patch_payload.get("patch_type")):
            missing_fields.append("patch_type")
        if not _has_meaningful_value(patch_payload.get("new_snippet")):
            missing_fields.append("new_snippet")
        if patch_payload.get("patch_type") != "replace_entire" and not _has_meaningful_value(
            patch_payload.get("target_snippet")
        ):
            missing_fields.append("target_snippet")
        if missing_fields:
            raise PatchPayloadShapeError(
                path=path,
                patch_index=patch_index,
                missing_fields=missing_fields,
                normalization_applied=normalization_applied,
                raw_payload=raw_copy,
                normalized_payload=normalized_payload,
                normalization_notes=normalization_notes,
            )

    patch_plan = from_dict(ChangedFilePatchPlan, normalized_payload)
    if patch_plan.path != path:
        raise PatchPayloadShapeError(
            path=path,
            patch_index=0,
            missing_fields=["path"],
            normalization_applied=normalization_applied,
            detail=f"expected `{path}` but received `{patch_plan.path}`",
            raw_payload=raw_copy,
            normalized_payload=normalized_payload,
            normalization_notes=normalization_notes,
        )
    if patch_plan.operation != operation:
        raise PatchPayloadShapeError(
            path=path,
            patch_index=0,
            missing_fields=["operation"],
            normalization_applied=normalization_applied,
            detail=f"expected `{operation}` but received `{patch_plan.operation}`",
            raw_payload=raw_copy,
            normalized_payload=normalized_payload,
            normalization_notes=normalization_notes,
        )
    if patch_plan.patches == [] and operation != "delete":
        raise PatchPayloadShapeError(
            path=path,
            patch_index=0,
            missing_fields=["patches"],
            normalization_applied=normalization_applied,
            detail="expected at least one patch for a non-delete file plan",
            raw_payload=raw_copy,
            normalized_payload=normalized_payload,
            normalization_notes=normalization_notes,
        )
    if not baseline_content and operation == "add":
        if not any(patch.patch_type == "replace_entire" for patch in patch_plan.patches):
            raise PatchPayloadShapeError(
                path=path,
                patch_index=0,
                missing_fields=["patches"],
                normalization_applied=normalization_applied,
                detail="new files must include one replace_entire patch to seed initial content",
                raw_payload=raw_copy,
                normalized_payload=normalized_payload,
                normalization_notes=normalization_notes,
            )
    return PatchPayloadNormalizationResult(
        patch_plan=patch_plan,
        raw_payload=raw_copy,
        normalized_payload=normalized_payload,
        normalization_applied=normalization_applied,
        normalization_notes=normalization_notes,
        failure_fingerprint=None,
    )


def apply_changed_file_patch_plan(
    patch_plan: ChangedFilePatchPlan,
    *,
    base_content: str,
    language: str,
) -> PatchApplicationResult:
    """Apply one patch plan deterministically and return the assembled file content."""
    content = base_content
    for patch in patch_plan.patches:
        content = _apply_patch(content, patch, path=patch_plan.path, language=language)
    return PatchApplicationResult(content=content, patch_count=len(patch_plan.patches))


def _apply_rfc6902_operation(document: dict[str, Any], operation: dict[str, Any]) -> None:
    """Apply one RFC6902 add/replace/remove operation in place."""
    if not isinstance(operation, dict):
        raise PatchStreamProtocolError(f"expected one RFC6902 operation object, received {type(operation).__name__}")
    op = str(operation.get("op") or "").strip()
    pointer = operation.get("path")
    if op not in {"add", "replace", "remove"}:
        raise PatchStreamProtocolError(f"unsupported RFC6902 op `{op}`")
    if not isinstance(pointer, str) or not pointer.startswith("/"):
        raise PatchStreamProtocolError("each RFC6902 operation must define a JSON Pointer `path`")
    if op in {"add", "replace"} and "value" not in operation:
        raise PatchStreamProtocolError(f"RFC6902 `{op}` operations must define `value`")

    parent, final_segment = _resolve_json_pointer_parent(document, pointer)
    if isinstance(parent, list):
        append_to_end = op == "add" and final_segment == "-"
        index = _parse_list_pointer_segment(final_segment, allow_append=op == "add")
        if op == "add":
            if append_to_end:
                index = len(parent)
            if index > len(parent):
                raise PatchStreamProtocolError(
                    f"cannot add at `{pointer}` because list index {index} is out of bounds"
                )
            parent.insert(index, deepcopy(operation.get("value")))
            return
        if index >= len(parent):
            raise PatchStreamProtocolError(
                f"cannot {op} `{pointer}` because list index {index} does not exist"
            )
        if op == "replace":
            parent[index] = deepcopy(operation.get("value"))
            return
        parent.pop(index)
        return

    if not isinstance(parent, dict):
        raise PatchStreamProtocolError(f"cannot apply RFC6902 op at `{pointer}` because parent is not addressable")

    key = _decode_json_pointer_segment(final_segment)
    if op == "add":
        parent[key] = deepcopy(operation.get("value"))
        return
    if key not in parent:
        raise PatchStreamProtocolError(f"cannot {op} `{pointer}` because the target key does not exist")
    if op == "replace":
        parent[key] = deepcopy(operation.get("value"))
        return
    parent.pop(key, None)


def _resolve_json_pointer_parent(document: dict[str, Any], pointer: str) -> tuple[Any, str]:
    """Resolve the parent container and final segment for one JSON Pointer."""
    segments = pointer.split("/")[1:]
    if not segments:
        raise PatchStreamProtocolError("the root document pointer is not supported by this patch protocol")
    current: Any = document
    for raw_segment in segments[:-1]:
        segment = _decode_json_pointer_segment(raw_segment)
        if isinstance(current, list):
            index = _parse_list_pointer_segment(segment, allow_append=False)
            if index >= len(current):
                raise PatchStreamProtocolError(
                    f"cannot descend through `{pointer}` because list index {index} does not exist"
                )
            current = current[index]
            continue
        if not isinstance(current, dict):
            raise PatchStreamProtocolError(f"cannot descend through `{pointer}` because an intermediate node is not addressable")
        if segment not in current:
            raise PatchStreamProtocolError(
                f"cannot descend through `{pointer}` because key `{segment}` does not exist"
            )
        current = current[segment]
    return current, segments[-1]


def _decode_json_pointer_segment(segment: str) -> str:
    """Decode one RFC6901 JSON Pointer segment."""
    return segment.replace("~1", "/").replace("~0", "~")


def _parse_list_pointer_segment(segment: str, *, allow_append: bool) -> int:
    """Parse one JSON Pointer list index segment."""
    if allow_append and segment == "-":
        return 0
    try:
        index = int(segment)
    except ValueError as exc:
        raise PatchStreamProtocolError(f"expected a numeric list index, received `{segment}`") from exc
    if index < 0:
        raise PatchStreamProtocolError(f"negative list indices are not allowed in JSON Pointer paths: `{segment}`")
    return index


def _apply_patch(content: str, patch: FilePatch, *, path: str, language: str) -> str:
    """Apply one supported patch operation or raise a structured failure."""
    if patch.patch_type == "replace_entire":
        return patch.new_snippet
    if patch.patch_type == "find_replace":
        return _apply_find_replace(content, patch, path=path, language=language)
    if patch.patch_type == "append_after":
        return _apply_append_after(content, patch, path=path, language=language)
    if patch.patch_type == "prepend_before":
        return _apply_prepend_before(content, patch, path=path, language=language)
    raise PatchApplicationError(
        path=path,
        patch_id=patch.patch_id,
        reason=_localized(
            language,
            f"unsupported patch_type `{patch.patch_type}`",
            f"不支持的 patch_type `{patch.patch_type}`",
        ),
    )


def _apply_find_replace(content: str, patch: FilePatch, *, path: str, language: str) -> str:
    """Replace a uniquely identified anchor or all matching anchors."""
    target = patch.target_snippet
    if not target:
        raise PatchApplicationError(
            path=path,
            patch_id=patch.patch_id,
            reason=_localized(language, "target_snippet must not be empty", "target_snippet 不能为空"),
        )
    occurrences = content.count(target)
    if occurrences == 0:
        raise PatchApplicationError(
            path=path,
            patch_id=patch.patch_id,
            reason=_localized(
                language,
                "target_snippet was not found in base content",
                "target_snippet 未在基线内容中找到",
            ),
        )
    if patch.replace_all:
        return content.replace(target, patch.new_snippet)
    if occurrences > 1:
        raise PatchApplicationError(
            path=path,
            patch_id=patch.patch_id,
            reason=_localized(
                language,
                "target_snippet matched multiple locations; supply a narrower anchor or set replace_all",
                "target_snippet 命中了多个位置；请提供更窄的锚点或设置 replace_all",
            ),
        )
    return content.replace(target, patch.new_snippet, 1)


def _apply_append_after(content: str, patch: FilePatch, *, path: str, language: str) -> str:
    """Append new text after one uniquely identified anchor."""
    anchor = patch.target_snippet
    if not anchor:
        raise PatchApplicationError(
            path=path,
            patch_id=patch.patch_id,
            reason=_localized(language, "target_snippet must not be empty", "target_snippet 不能为空"),
        )
    occurrences = content.count(anchor)
    if occurrences == 0:
        raise PatchApplicationError(
            path=path,
            patch_id=patch.patch_id,
            reason=_localized(language, "append_after anchor was not found", "append_after 锚点未找到"),
        )
    if occurrences > 1:
        raise PatchApplicationError(
            path=path,
            patch_id=patch.patch_id,
            reason=_localized(
                language,
                "append_after anchor matched multiple locations; supply a narrower anchor",
                "append_after 锚点命中了多个位置；请提供更窄的锚点",
            ),
        )
    index = content.index(anchor) + len(anchor)
    return content[:index] + patch.new_snippet + content[index:]


def _apply_prepend_before(content: str, patch: FilePatch, *, path: str, language: str) -> str:
    """Insert new text before one uniquely identified anchor."""
    anchor = patch.target_snippet
    if not anchor:
        raise PatchApplicationError(
            path=path,
            patch_id=patch.patch_id,
            reason=_localized(language, "target_snippet must not be empty", "target_snippet 不能为空"),
        )
    occurrences = content.count(anchor)
    if occurrences == 0:
        raise PatchApplicationError(
            path=path,
            patch_id=patch.patch_id,
            reason=_localized(language, "prepend_before anchor was not found", "prepend_before 锚点未找到"),
        )
    if occurrences > 1:
        raise PatchApplicationError(
            path=path,
            patch_id=patch.patch_id,
            reason=_localized(
                language,
                "prepend_before anchor matched multiple locations; supply a narrower anchor",
                "prepend_before 锚点命中了多个位置；请提供更窄的锚点",
            ),
        )
    index = content.index(anchor)
    return content[:index] + patch.new_snippet + content[index:]


def _has_meaningful_value(value: Any) -> bool:
    """Return whether a patch payload field is present with meaningful content."""
    if value is None:
        return False
    if isinstance(value, str):
        return value != ""
    return True


def _default_patch_rationale(*, path: str, purpose: str, patch_type: str) -> str:
    """Generate one deterministic rationale for a mechanically completed patch payload."""
    return (
        f"Patch protocol normalized `{path}` using `{patch_type}` to satisfy `{purpose}` "
        "without broadening the approved implementation scope."
    )


def _shape_failure_fingerprint(
    *,
    path: str,
    patch_index: int,
    missing_fields: list[str],
    detail: str | None,
) -> str:
    """Create a stable fingerprint for one patch-shape failure so Steward can detect repetition."""
    payload = {
        "kind": "executor_patch_shape_failure",
        "path": path,
        "patch_index": patch_index,
        "missing_fields": sorted(missing_fields),
        "detail": detail or "",
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=True).encode("utf-8")).hexdigest()
    return digest[:16]
