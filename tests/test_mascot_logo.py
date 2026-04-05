"""Tests for the mascot presentation helpers."""

from __future__ import annotations

from rich.console import Console

from close_claw.mascot_logo import build_demo_screen, build_mascot_ansi_lines, build_mascot_panel


def test_mascot_logo_builds_ansi_lines_with_expected_logo_features() -> None:
    """Verify that the plain-terminal mascot keeps its title, block-art eyes, and ANSI colors."""
    rendered = "\n".join(build_mascot_ansi_lines("en"))

    assert "Alien Diner TUI" in rendered
    assert "▟" in rendered
    assert "┆" in rendered
    assert "╭────────────────╮" in rendered
    assert "\x1b[1;38;5;83m" in rendered


def test_mascot_logo_builds_rich_panel_without_render_errors() -> None:
    """Verify that the Rich mascot panel can render to a console buffer."""
    console = Console(record=True, width=88)
    console.print(build_mascot_panel("en"))
    rendered = console.export_text()

    assert "Alien Diner TUI" in rendered
    assert "▟█▙" in rendered
    assert "╭────────────────╮" in rendered


def test_mascot_logo_demo_screen_renders_localized_header() -> None:
    """Verify that the standalone demo screen includes the requested Chinese header copy."""
    console = Console(record=True, width=120)
    console.print(build_demo_screen("zh"))
    rendered = console.export_text()

    assert "Close Claw 控制台" in rendered
    assert "AI" in rendered
    assert "Alien Diner TUI" in rendered
