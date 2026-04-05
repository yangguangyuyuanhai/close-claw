"""Mascot-only Rich and ANSI presentation helpers for close_claw terminal UIs.

This module intentionally owns decorative terminal rendering only:

- `build_mascot_panel` exposes the mascot inside a Rich panel for Textual/full-screen UIs.
- `build_mascot_ansi_lines` exposes ANSI-colored mascot lines for plain terminal fallback.
- `build_demo_screen` and `main` provide a directly runnable showcase without affecting the
  rest of the control system.

Keeping mascot assets here prevents decorative concerns from leaking into the
control plane, pipeline orchestration, or CLI command logic.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from rich.align import Align
from rich.console import Console, Group
from rich.panel import Panel
from rich.text import Text


_ANSI_RESET = "\033[0m"


_ANSI_STYLES: dict[str, str] = {
    "accent": "\033[1;38;5;51m",
    "header": "\033[38;5;255m",
    "header_emphasis": "\033[1;38;5;87m",
    "caption": "\033[38;5;189m",
    "skin": "\033[1;38;5;83m",
    "skin_shadow": "\033[38;5;41m",
    "eye_white": "\033[1;97m",
    "eye_iris": "\033[1;38;5;45m",
    "smile": "\033[1;38;5;203m",
    "utensil": "\033[1;38;5;252m",
    "plate_rim": "\033[1;38;5;252m",
    "plate_fill": "\033[38;5;248m",
    "plate_shadow": "\033[38;5;245m",
    "antenna_tip": "\033[1;38;5;203m",
}


_RICH_STYLES: dict[str, str] = {
    "accent": "bold bright_cyan",
    "header": "bold white",
    "header_soft": "grey85",
    "header_emphasis": "bold bright_cyan",
    "caption": "grey82",
    "skin": "bold bright_green",
    "skin_shadow": "green4",
    "eye_white": "bold white",
    "eye_iris": "bold bright_cyan",
    "smile": "bold red",
    "utensil": "bold grey89",
    "plate_rim": "bold grey89",
    "plate_fill": "grey74",
    "plate_shadow": "grey54",
    "antenna_tip": "bold red",
}


@dataclass(frozen=True)
class StyledChunk:
    """One fixed-width mascot fragment plus its semantic color role."""

    text: str
    style: str | None = None


_CAPTION_TEXT: dict[str, str] = {
    "en": "A lively green alien relaxes in a silver diner plate while raising a tiny fork and knife.",
    "zh": "一只圆润的绿色外星人惬意地坐在银色餐盘里，手举迷你刀叉。",
}


_ART_BLUEPRINT: tuple[tuple[StyledChunk, ...], ...] = (
    (
        StyledChunk("           ", None),
        StyledChunk("●", "antenna_tip"),
        StyledChunk("     ", None),
        StyledChunk("●", "antenna_tip"),
    ),
    (
        StyledChunk("          ", None),
        StyledChunk("╱╲", "skin"),
        StyledChunk("   ", None),
        StyledChunk("╱╲", "skin"),
    ),
    (
        StyledChunk("        ", None),
        StyledChunk("▄██████████▄", "skin"),
    ),
    (
        StyledChunk("      ", None),
        StyledChunk("▄██▓▓▓▓▓▓▓▓▓██▄", "skin"),
    ),
    (
        StyledChunk("     ", None),
        StyledChunk("█▓▓  ", "skin"),
        StyledChunk("▟", "eye_white"),
        StyledChunk("█", "eye_iris"),
        StyledChunk("▙", "eye_white"),
        StyledChunk("  ", None),
        StyledChunk("▟", "eye_white"),
        StyledChunk("█", "eye_iris"),
        StyledChunk("▙", "eye_white"),
        StyledChunk("  ▓▓█", "skin"),
    ),
    (
        StyledChunk("     ", None),
        StyledChunk("█▓▓  ", "skin"),
        StyledChunk("▜", "eye_white"),
        StyledChunk("█", "eye_iris"),
        StyledChunk("▛", "eye_white"),
        StyledChunk("  ", None),
        StyledChunk("▜", "eye_white"),
        StyledChunk("█", "eye_iris"),
        StyledChunk("▛", "eye_white"),
        StyledChunk("  ▓▓█", "skin"),
    ),
    (
        StyledChunk("     ", None),
        StyledChunk("█▓▓▓    ", "skin"),
        StyledChunk("▄▄▄", "skin_shadow"),
        StyledChunk("    ▓▓▓█", "skin"),
    ),
    (
        StyledChunk("    ", None),
        StyledChunk("╱┆", "utensil"),
        StyledChunk("▓▓▓   ", "skin"),
        StyledChunk("▀▔▔▀", "smile"),
        StyledChunk("   ▓▓▓", "skin"),
        StyledChunk("┆╲", "utensil"),
    ),
    (
        StyledChunk("    ", None),
        StyledChunk("╲┆", "utensil"),
        StyledChunk("▓▓▓▓  ", "skin"),
        StyledChunk("▄▄▄▄", "skin_shadow"),
        StyledChunk("  ▓▓▓▓", "skin"),
        StyledChunk("┆╱", "utensil"),
    ),
    (
        StyledChunk("      ", None),
        StyledChunk("▀███▄▄▄▄▄▄▄▄███▀", "skin"),
    ),
    (
        StyledChunk("      ", None),
        StyledChunk("╭────────────────╮", "plate_rim"),
    ),
    (
        StyledChunk("     ", None),
        StyledChunk("╱", "plate_rim"),
        StyledChunk("░░░░░░░░░░░░░░░░", "plate_fill"),
        StyledChunk("╲", "plate_rim"),
    ),
    (
        StyledChunk("     ", None),
        StyledChunk("╲", "plate_rim"),
        StyledChunk("▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄", "plate_shadow"),
        StyledChunk("╱", "plate_rim"),
    ),
)


def _panel_caption(language: str) -> str:
    """Return the localized mascot caption shown under the logo art."""
    return _CAPTION_TEXT.get(language, _CAPTION_TEXT["en"])


def _panel_title() -> str:
    """Return the shared Rich/ANSI mascot panel title."""
    return "Alien Diner TUI"


def _plain_line(segments: Sequence[StyledChunk]) -> str:
    """Return one raw, style-free mascot line."""
    return "".join(chunk.text for chunk in segments)


def _rich_line(segments: Sequence[StyledChunk]) -> Text:
    """Convert one blueprint line into Rich text with semantic styling."""
    line = Text()
    for chunk in segments:
        line.append(chunk.text, style=_RICH_STYLES.get(chunk.style or ""))
    return line


def _ansi_line(segments: Sequence[StyledChunk]) -> str:
    """Convert one blueprint line into ANSI-colored text."""
    output: list[str] = []
    for chunk in segments:
        if chunk.style is None:
            output.append(chunk.text)
            continue
        output.append(_ANSI_STYLES[chunk.style])
        output.append(chunk.text)
        output.append(_ANSI_RESET)
    return "".join(output)


def _center_plain_text(text: str, width: int) -> str:
    """Center one plain text line inside a fixed-width field."""
    padding = max(0, width - len(text))
    left = padding // 2
    right = padding - left
    return f"{' ' * left}{text}{' ' * right}"


def _build_header_text(language: str) -> Text:
    """Build the top demo sentence with a highlighted AI keyword."""
    header = Text(justify="center", no_wrap=True)
    if language == "zh":
        header.append("Close Claw 控制台 ", style=_RICH_STYLES["header"])
        header.append("用于人工审查 ", style=_RICH_STYLES["header_soft"])
        header.append("AI", style=_RICH_STYLES["header_emphasis"])
        header.append(" 交付控制链的全屏终端界面。", style=_RICH_STYLES["header_soft"])
        return header
    header.append("Close Claw console for manual review of the ", style=_RICH_STYLES["header_soft"])
    header.append("AI", style=_RICH_STYLES["header_emphasis"])
    header.append(" delivery control chain in a full-screen terminal interface.", style=_RICH_STYLES["header_soft"])
    return header


def build_mascot_renderable(language: str = "en") -> Group:
    """Build the centered alien-and-plate renderable used inside current mascot containers."""
    caption = _panel_caption(language)
    return Group(
        *[Align.center(_rich_line(line)) for line in _ART_BLUEPRINT],
        Text(),
        Align.center(Text(caption, style=_RICH_STYLES["caption"])),
    )


def build_mascot_panel(language: str = "en") -> Panel:
    """Build the mascot panel used by the full-screen Textual brand area."""
    return Panel.fit(
        build_mascot_renderable(language=language),
        title=Text(_panel_title(), style=_RICH_STYLES["accent"]),
        border_style=_RICH_STYLES["accent"],
        padding=(0, 1),
    )


def build_demo_screen(language: str = "zh") -> Group:
    """Build a self-contained Rich showcase with the top header and centered mascot panel."""
    return Group(
        Align.center(_build_header_text(language)),
        Text(),
        Align.center(build_mascot_panel(language=language)),
    )


def build_mascot_ansi_lines(language: str = "en", *, width: int | None = None) -> list[str]:
    """Build ANSI-colored mascot lines for the plain terminal fallback banner."""
    title = _panel_title()
    caption = _panel_caption(language)
    raw_lines = [_plain_line(line) for line in _ART_BLUEPRINT]
    effective_width = width or max(len(title), len(caption), *(len(line) for line in raw_lines))
    lines: list[str] = [
        f"{_ANSI_STYLES['accent']}{_center_plain_text(title, effective_width)}{_ANSI_RESET}",
        "",
    ]
    for raw_line, segments in zip(raw_lines, _ART_BLUEPRINT, strict=True):
        padding = max(0, effective_width - len(raw_line))
        left = " " * (padding // 2)
        right = " " * (padding - len(left))
        lines.append(f"{left}{_ansi_line(segments)}{right}")
    lines.extend(
        [
            "",
            f"{_ANSI_STYLES['caption']}{_center_plain_text(caption, effective_width)}{_ANSI_RESET}",
        ]
    )
    return lines


def demo_renderables(language: str = "zh") -> Iterable[Group]:
    """Yield the full mascot showcase so `python -m` can render it directly."""
    yield build_demo_screen(language=language)


def main() -> None:
    """Render the standalone mascot showcase directly in the current terminal."""
    console = Console()
    for renderable in demo_renderables():
        console.print(Align.center(renderable, vertical="middle"))


if __name__ == "__main__":
    main()
