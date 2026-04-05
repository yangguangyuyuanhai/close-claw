"""Facade over the close_claw terminal interfaces.

This module keeps the CLI decoupled from concrete terminal implementations:

- `PlainTerminalUI` provides deterministic line-oriented behavior for tests and
  non-interactive environments.
- `TextualTerminalUI` provides the full-screen TUI used for manual operator review.

The facade chooses the appropriate implementation at runtime so callers do not need
to know which terminal backend is active.
"""

from __future__ import annotations

import sys
from typing import Any, Callable, TextIO

from .terminal_plain_ui import PlainTerminalUI


class TerminalUI:
    """Select and proxy the appropriate terminal UI implementation."""

    def __init__(
        self,
        *,
        language: str = "en",
        input_func: Callable[[str], str] = input,
        output: TextIO | None = None,
    ) -> None:
        """Choose a full-screen or plain terminal implementation for this session."""
        self._delegate = self._build_delegate(
            language=language,
            input_func=input_func,
            output=output,
        )

    @property
    def is_full_screen(self) -> bool:
        """Expose whether the active implementation is the full-screen TUI."""
        return bool(getattr(self._delegate, "is_full_screen", False))

    def configure_session(
        self,
        *,
        workspace_root: str,
        canonical_workspace: str,
        backend: str,
        model: str | None,
    ) -> None:
        """Forward session configuration to the active terminal implementation."""
        self._delegate.configure_session(
            workspace_root=workspace_root,
            canonical_workspace=canonical_workspace,
            backend=backend,
            model=model,
        )

    def collect_task_spec(
        self,
        *,
        task: str | None,
        success_criteria: list[str],
        key_constraints: list[str],
        explicit_non_goals: list[str],
    ) -> tuple[str, dict[str, Any]]:
        """Collect task inputs using the active terminal implementation."""
        return self._delegate.collect_task_spec(
            task=task,
            success_criteria=success_criteria,
            key_constraints=key_constraints,
            explicit_non_goals=explicit_non_goals,
        )

    def handle_event(self, event: dict[str, Any]) -> None:
        """Forward one pipeline event to the active terminal implementation."""
        self._delegate.handle_event(event)

    def interact(
        self,
        *,
        run_id: str,
        attempt_no: int,
        gate_name: str,
        session: Any,
        briefing: Any,
        process_input: Callable[[str], dict[str, Any]],
    ) -> dict[str, Any]:
        """Drive one gate interaction through the active terminal implementation."""
        return self._delegate.interact(
            run_id=run_id,
            attempt_no=attempt_no,
            gate_name=gate_name,
            session=session,
            briefing=briefing,
            process_input=process_input,
        )

    def render_summary(self, payload: dict[str, Any]) -> None:
        """Render the final run summary through the active terminal implementation."""
        self._delegate.render_summary(payload)

    def run_pipeline_session(self, *args: Any, **kwargs: Any) -> int:
        """Launch the full-screen terminal workflow when supported by the delegate."""
        runner = getattr(self._delegate, "run_pipeline_session", None)
        if runner is None:
            raise RuntimeError("the active terminal implementation does not support full-screen runs")
        return runner(*args, **kwargs)

    def shutdown(self) -> None:
        """Allow the active implementation to release terminal resources if needed."""
        shutdown = getattr(self._delegate, "shutdown", None)
        if shutdown is not None:
            shutdown()

    def _build_delegate(
        self,
        *,
        language: str,
        input_func: Callable[[str], str],
        output: TextIO | None,
    ) -> Any:
        """Choose the TUI in interactive TTY sessions and plain mode everywhere else."""
        if output is not None or input_func is not input:
            return PlainTerminalUI(language=language, input_func=input_func, output=output)
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            return PlainTerminalUI(language=language, input_func=input_func, output=output)
        try:
            from .terminal_tui import TextualTerminalUI
        except ImportError:
            return PlainTerminalUI(language=language, input_func=input_func, output=output)
        return TextualTerminalUI(language=language)
