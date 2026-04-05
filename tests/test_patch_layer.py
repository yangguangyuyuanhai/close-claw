"""Focused tests for the patch-application layer."""

from __future__ import annotations

from close_claw.models import ChangedFilePatchPlan, FilePatch
from close_claw.patch_layer import (
    PatchApplicationError,
    PatchPayloadShapeError,
    apply_rfc6902_operations,
    apply_changed_file_patch_plan,
    decode_changed_file_patch_payload,
    decode_xml_tagged_operation_stream_chunk,
)


def test_apply_changed_file_patch_plan_replaces_unique_anchor() -> None:
    """A unique anchor should be replaced deterministically."""
    patch_plan = ChangedFilePatchPlan(
        path="src/example.py",
        operation="modify",
        purpose="Tighten one function body.",
        patches=[
            FilePatch(
                patch_id="replace-main",
                patch_type="find_replace",
                target_snippet="return 'old'\n",
                new_snippet="return 'new'\n",
                replace_all=False,
                rationale="Swap the single return statement.",
            )
        ],
        final_assertions=["main returns new"],
    )

    result = apply_changed_file_patch_plan(
        patch_plan,
        base_content="def main() -> str:\n    return 'old'\n",
        language="en",
    )

    assert result.patch_count == 1
    assert "return 'new'" in result.content


def test_apply_changed_file_patch_plan_rejects_ambiguous_anchor() -> None:
    """A multi-match anchor should fail instead of applying an unsafe patch."""
    patch_plan = ChangedFilePatchPlan(
        path="src/example.py",
        operation="modify",
        purpose="Try to replace one ambiguous anchor.",
        patches=[
            FilePatch(
                patch_id="replace-main",
                patch_type="find_replace",
                target_snippet="print('x')\n",
                new_snippet="print('y')\n",
                replace_all=False,
                rationale="Intentionally ambiguous replacement.",
            )
        ],
        final_assertions=["replacement is deterministic"],
    )

    try:
        apply_changed_file_patch_plan(
            patch_plan,
            base_content="print('x')\nprint('x')\n",
            language="en",
        )
    except PatchApplicationError as exc:
        assert exc.path == "src/example.py"
        assert exc.patch_id == "replace-main"
        assert "multiple locations" in exc.reason
    else:  # pragma: no cover - defensive
        raise AssertionError("expected PatchApplicationError")


def test_decode_changed_file_patch_payload_normalizes_replace_all_and_rationale() -> None:
    """Mechanically derivable patch fields should be completed by the protocol layer with audit notes."""
    raw_payload = {
        "patches": [
            {
                "patch_id": "src-replace",
                "patch_type": "replace_entire",
                "new_snippet": "print('ok')\n",
            }
        ]
    }

    result = decode_changed_file_patch_payload(
        path="src/example.py",
        operation="add",
        purpose="Seed the source file.",
        final_assertions=["file is created"],
        raw_payload=raw_payload,
        merged_payload={
            "path": "src/example.py",
            "operation": "add",
            "purpose": "Seed the source file.",
            "patches": [
                {
                    "patch_id": "src-replace",
                    "patch_type": "replace_entire",
                    "new_snippet": "print('ok')\n",
                }
            ],
            "final_assertions": ["file is created"],
        },
        baseline_content="",
    )

    patch = result.patch_plan.patches[0]
    assert result.normalization_applied is True
    assert any("replace_all" in note for note in result.normalization_notes)
    assert any("rationale" in note for note in result.normalization_notes)
    assert any("target_snippet" in note for note in result.normalization_notes)
    assert patch.replace_all is False
    assert patch.rationale
    assert patch.target_snippet == ""


def test_decode_changed_file_patch_payload_keeps_semantic_required_fields_strict() -> None:
    """Missing semantic patch fields should still raise artifact-shape failures after normalization."""
    raw_payload = {
        "patches": [
            {
                "patch_id": "src-replace",
                "replace_all": False,
                "rationale": "missing semantic fields",
            }
        ]
    }

    try:
        decode_changed_file_patch_payload(
            path="src/example.py",
            operation="modify",
            purpose="Repair one file.",
            final_assertions=["content is valid"],
            raw_payload=raw_payload,
            merged_payload={
                "path": "src/example.py",
                "operation": "modify",
                "purpose": "Repair one file.",
                "patches": [
                    {
                        "patch_id": "src-replace",
                        "replace_all": False,
                        "rationale": "missing semantic fields",
                    }
                ],
                "final_assertions": ["content is valid"],
            },
            baseline_content="print('old')\n",
        )
    except PatchPayloadShapeError as exc:
        assert exc.missing_fields == ["new_snippet", "patch_type", "target_snippet"]
        assert exc.failure_fingerprint
    else:  # pragma: no cover - defensive
        raise AssertionError("expected PatchPayloadShapeError")


def test_decode_xml_tagged_operation_stream_chunk_recovers_one_partial_operation_across_continuations() -> None:
    """The XML-tagged FSM should preserve one incomplete top-level operation until the continuation arrives."""
    first_chunk = '<op>{"op":"add","path":"/patches/0","value":{"patch_id":"src-replace"'
    second_chunk = (
        ',"patch_type":"replace_entire","target_snippet":"","new_snippet":"print(\\"ok\\")\\n",'
        '"replace_all":false,"rationale":"seed file"}}</op>\n'
    )

    operations, state = decode_xml_tagged_operation_stream_chunk(first_chunk)

    assert operations == []
    assert state.inside_operation is True
    assert state.partial_buffer

    resumed_operations, resumed_state = decode_xml_tagged_operation_stream_chunk(second_chunk, state=state)

    assert len(resumed_operations) == 1
    assert resumed_operations[0]["op"] == "add"
    assert resumed_operations[0]["path"] == "/patches/0"
    assert resumed_state.inside_operation is False
    assert resumed_state.partial_buffer == ""


def test_apply_rfc6902_operations_updates_patch_document_incrementally() -> None:
    """RFC 6902 operations should build up the ChangedFilePatchPlan document without a monolithic JSON payload."""
    document = ChangedFilePatchPlan(
        path="src/example.py",
        operation="add",
        purpose="Seed the source file.",
        patches=[],
        final_assertions=["placeholder"],
    ).to_dict()
    operations = [
        {
            "op": "add",
            "path": "/patches/0",
            "value": {
                "patch_id": "src-replace",
                "patch_type": "replace_entire",
                "target_snippet": "",
                "new_snippet": "print('ok')\n",
                "replace_all": False,
                "rationale": "seed file",
            },
        },
        {
            "op": "replace",
            "path": "/final_assertions/0",
            "value": "file is created",
        },
    ]

    updated = apply_rfc6902_operations(document, operations)

    assert updated["patches"][0]["patch_id"] == "src-replace"
    assert updated["patches"][0]["new_snippet"] == "print('ok')\n"
    assert updated["final_assertions"] == ["file is created"]
