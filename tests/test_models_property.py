"""Property tests for artifact schema completeness."""

from __future__ import annotations

from hypothesis import given, strategies as st

from close_claw.serialization import from_dict
from tests.factories import (
    make_context_pack,
    make_contract_pack,
    make_dead_letter_snapshot,
    make_execution_report,
    make_gate_decision,
    make_gate_session,
    make_gatekeeper_briefing,
    make_merge_candidate,
    make_phase_journal_entry,
    make_promotion_report,
    make_run_manifest,
    make_side_effect_marker,
    make_test_pack,
    make_validator_report,
)


ARTIFACT_FACTORIES = [
    ("contract_pack", make_contract_pack),
    ("test_pack", make_test_pack),
    ("merge_candidate", make_merge_candidate),
    ("execution_report", make_execution_report),
    ("validator_report", make_validator_report),
    ("promotion_report", make_promotion_report),
    ("gatekeeper_briefing", make_gatekeeper_briefing),
    ("gate_session", make_gate_session),
    ("gate_decision", make_gate_decision),
    ("context_pack", make_context_pack),
    ("run_manifest", make_run_manifest),
    ("phase_journal", make_phase_journal_entry),
    ("side_effect_marker", make_side_effect_marker),
    ("dead_letter_snapshot", make_dead_letter_snapshot),
]


@given(seed=st.text(alphabet=st.characters(min_codepoint=97, max_codepoint=122), min_size=4, max_size=20))
def test_artifact_schema_contains_required_fields_and_round_trips(seed: str) -> None:
    for _, factory in ARTIFACT_FACTORIES:
        artifact = factory(seed)
        payload = artifact.to_dict()
        assert payload["sha256"]
        assert set(payload.keys()) >= {"sha256"}
        restored = from_dict(type(artifact), payload)
        assert restored.to_dict() == payload
