"""Serialization and hashing utilities for artifact dataclasses."""

from __future__ import annotations

import json
import types
from dataclasses import fields, is_dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, TypeVar, Union, get_args, get_origin, get_type_hints


T = TypeVar("T")


class ArtifactIntegrityError(ValueError):
    """Raised when a persisted artifact does not match its fingerprint."""


def to_primitive(value: Any, *, exclude_sha: bool = False) -> Any:
    """Convert a dataclass tree into JSON-safe primitives."""
    if is_dataclass(value):
        result: dict[str, Any] = {}
        for field_info in fields(value):
            if exclude_sha and field_info.name == "sha256":
                continue
            result[field_info.name] = to_primitive(
                getattr(value, field_info.name),
                exclude_sha=exclude_sha,
            )
        return result

    if isinstance(value, datetime):
        return value.isoformat()

    if isinstance(value, Path):
        return str(value)

    if isinstance(value, tuple):
        return [to_primitive(item, exclude_sha=exclude_sha) for item in value]

    if isinstance(value, list):
        return [to_primitive(item, exclude_sha=exclude_sha) for item in value]

    if isinstance(value, dict):
        return {
            str(key): to_primitive(item, exclude_sha=exclude_sha)
            for key, item in value.items()
        }

    return value


def canonical_json(value: Any, *, exclude_sha: bool = False) -> str:
    """Serialize primitives in a stable form for hashing."""
    return json.dumps(
        to_primitive(value, exclude_sha=exclude_sha),
        sort_keys=True,
        ensure_ascii=True,
        separators=(",", ":"),
    )


def compute_sha256(value: Any) -> str:
    """Compute the canonical sha256 fingerprint for a dataclass tree."""
    return sha256(canonical_json(value, exclude_sha=True).encode("utf-8")).hexdigest()


def _convert_value(expected_type: Any, value: Any) -> Any:
    """Recursively coerce persisted JSON values back into the annotated Python types."""
    if value is None:
        return None

    origin = get_origin(expected_type)
    args = get_args(expected_type)

    if expected_type is Any:
        return value

    if expected_type is datetime:
        return datetime.fromisoformat(value)

    if origin is list:
        inner_type = args[0] if args else Any
        return [_convert_value(inner_type, item) for item in value]

    if origin is dict:
        key_type = args[0] if args else Any
        value_type = args[1] if len(args) > 1 else Any
        return {
            _convert_value(key_type, key): _convert_value(value_type, item)
            for key, item in value.items()
        }

    if origin is tuple:
        if not args:
            return tuple(value)
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(_convert_value(args[0], item) for item in value)
        return tuple(
            _convert_value(arg, item) for arg, item in zip(args, value, strict=False)
        )

    if origin in (Union, types.UnionType):
        non_none_args = [arg for arg in args if arg is not type(None)]
        if len(non_none_args) == 1:
            return _convert_value(non_none_args[0], value)

    if isinstance(expected_type, type) and is_dataclass(expected_type):
        return from_dict(expected_type, value)

    return value


def from_dict(cls: type[T], payload: dict[str, Any]) -> T:
    """Rehydrate a dataclass from a JSON payload."""
    hints = get_type_hints(cls)
    kwargs: dict[str, Any] = {}
    for field_info in fields(cls):
        if field_info.name not in payload:
            continue
        kwargs[field_info.name] = _convert_value(
            hints.get(field_info.name, field_info.type),
            payload[field_info.name],
        )
    return cls(**kwargs)
