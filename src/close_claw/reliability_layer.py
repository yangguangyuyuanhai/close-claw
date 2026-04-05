"""Reliability-layer components for recovery, traceability, and token budgets."""

from __future__ import annotations

import json
from typing import Any

from .models import PhaseJournalEntry, utc_now
from .workspace import RunWorkspace


TOKEN_BUDGETS = {
    "architect": 8_192,
    "tester": 6_144,
    "executor": 10_240,
    "judge": 4_096,
}


class RecoveryManager:
    """Plan safe recovery actions from persisted phase and side-effect state.

    RecoveryManager only decides what can be safely replayed, skipped, rolled back,
    or handed to a human. It does not perform the recovery action itself.
    """

    def __init__(self, workspace: RunWorkspace) -> None:
        """Bind recovery planning to the persisted run workspace."""
        self.workspace = workspace

    def should_execute_side_effect(self, run_id: str, idempotency_key: str) -> bool:
        """Return whether a side effect with the same idempotency key is still safe to run."""
        markers = self.workspace.load_side_effect_markers(run_id)
        return not any(marker.committed and marker.idempotency_key == idempotency_key for marker in markers)

    def plan_recovery(self, run_id: str) -> dict[str, Any]:
        """Inspect journal and side-effect state to choose the safest recovery strategy."""
        journal = self.workspace.load_phase_journal(run_id)
        if not journal:
            return {"strategy": "replay", "reason": "empty_phase_journal", "idempotency_key": None}

        latest = journal[-1]
        markers = [
            marker
            for marker in self.workspace.load_side_effect_markers(run_id)
            if marker.idempotency_key == latest.idempotency_key and marker.committed
        ]
        if latest.status in {"succeeded", "approved_by_human", "completed", "skipped"}:
            return self._plan(latest, "skip", "phase already completed")
        if not markers:
            return self._plan(latest, "replay", "no committed side effects")
        if any(marker.side_effect_class in {"idempotent_only", "irreversible_manual"} for marker in markers):
            return self._plan(latest, "human_handoff", "manual side effect recovery required")
        if any(marker.rollback_status == "succeeded" for marker in markers):
            return self._plan(latest, "skip", "side effects already reconciled")
        if any(marker.side_effect_class in {"reversible", "compensatable"} for marker in markers):
            return self._plan(latest, "rollback", "committed reversible side effects detected")
        return self._plan(latest, "human_handoff", "unable to determine safe recovery path")

    def _plan(self, latest: PhaseJournalEntry, strategy: str, reason: str) -> dict[str, Any]:
        """Normalize recovery decisions into one stable payload shape."""
        return {
            "strategy": strategy,
            "reason": reason,
            "phase_name": latest.phase_name,
            "attempt_no": latest.attempt_no,
            "idempotency_key": latest.idempotency_key,
            "intent_version_id": latest.intent_version_id,
        }


class TraceabilityService:
    """Provide lineage and audit views over persisted journal and gate artifacts.

    This service is read-only by design so reporting concerns stay decoupled from the
    writers that create manifests, phase journal entries, and gate artifacts.
    """

    def __init__(self, workspace: RunWorkspace) -> None:
        """Bind audit queries to the persisted workspace."""
        self.workspace = workspace

    def artifact_lineage(self, run_id: str, artifact_ref: str) -> list[dict[str, Any]]:
        """Return every phase that produced or consumed the target artifact."""
        lineage: list[dict[str, Any]] = []
        for entry in self.workspace.load_phase_journal(run_id):
            if artifact_ref in entry.output_artifact_refs:
                lineage.append(
                    {
                        "phase_name": entry.phase_name,
                        "status": entry.status,
                        "direction": "produced",
                        "attempt_no": entry.attempt_no,
                    }
                )
            if artifact_ref in entry.input_artifact_refs:
                lineage.append(
                    {
                        "phase_name": entry.phase_name,
                        "status": entry.status,
                        "direction": "consumed",
                        "attempt_no": entry.attempt_no,
                    }
                )
        return lineage

    def gate_audit(self, run_id: str, attempt_no: int, gate_name: str) -> dict[str, Any]:
        """Return a consolidated audit view for one human approval gate session."""
        session = self.workspace.load_gate_session(run_id, attempt_no, gate_name)
        briefing = self.workspace.load_gatekeeper_briefing(run_id, attempt_no, gate_name)
        audit = {
            "briefing_ref": session.briefing_ref,
            "recommended_inquiries": briefing.recommended_inquiries,
            "command_history": session.command_history,
            "question_answer_log": [item.to_dict() for item in session.question_answer_log],
            "pending_diff_ref": session.pending_diff_ref,
            "last_agent_response_ref": session.last_agent_response_ref,
        }
        decision_path = self.workspace.attempt_dir(run_id, attempt_no) / "gate_decisions" / f"{gate_name}.json"
        if decision_path.exists():
            decision = self.workspace.load_gate_decision(run_id, attempt_no, gate_name)
            audit["decision"] = decision.to_dict()
        return audit


class TokenBudgetMonitor:
    """Track per-agent token usage and emit budget warnings with traceable artifacts.

    Token accounting is isolated here so pipeline orchestration does not become the
    owner of budget policy, manifest mutation, and artifact emission all at once.
    """

    def __init__(self, workspace: RunWorkspace, budgets: dict[str, int] | None = None) -> None:
        """Bind token accounting to a workspace and merge custom role budgets."""
        self.workspace = workspace
        self.budgets = {**TOKEN_BUDGETS, **(budgets or {})}

    def record_usage(
        self,
        run_id: str,
        attempt_no: int,
        *,
        phase_name: str,
        agent_role: str,
        input_tokens: int,
        output_tokens: int,
    ) -> dict[str, Any]:
        """Persist one token-usage observation and roll it up into the run manifest."""
        if agent_role not in self.budgets:
            raise KeyError(f"unsupported agent role: {agent_role}")

        total_tokens = input_tokens + output_tokens
        warning = total_tokens > self.budgets[agent_role]
        payload = {
            "agent_role": agent_role,
            "phase_name": phase_name,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": total_tokens,
            "budget": self.budgets[agent_role],
            "warning": warning,
            "compression_triggered": warning,
            "recorded_at": utc_now().isoformat(),
        }
        artifact_path = self.workspace.write_supporting_artifact(
            run_id,
            attempt_no,
            f"token_usage/{phase_name}_{agent_role}.json",
            json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True),
        )

        manifest = self.workspace.load_run_manifest(run_id)
        manifest.total_token_consumption[agent_role] = manifest.total_token_consumption.get(agent_role, 0) + total_tokens
        manifest.updated_at = utc_now()
        self.workspace.save_run_manifest(run_id, manifest)

        self.workspace.append_phase_journal(
            run_id,
            PhaseJournalEntry(
                phase_name=phase_name,
                attempt_no=attempt_no,
                status="token_observed",
                input_artifact_refs=[],
                output_artifact_refs=[str(artifact_path)],
                intent_version_id=manifest.current_intent_version_id,
                idempotency_key=f"{run_id}:{phase_name}:{agent_role}:tokens",
                failure_attribution="token_budget_warning" if warning else None,
                timestamp=utc_now(),
            ),
        )
        return {**payload, "artifact_ref": str(artifact_path)}
