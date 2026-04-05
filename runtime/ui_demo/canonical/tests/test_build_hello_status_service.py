"""Generated tests for build_hello_status_service."""

import subprocess
import sys
from pathlib import Path

from src.build_hello_status_service import main


def test_main_returns_task_goal() -> None:
    """Test that main returns the expected task goal message."""
    assert main() == 'Build hello status service'


def test_main_returns_string() -> None:
    """Test that main returns a string type."""
    result = main()
    assert isinstance(result, str)


def test_main_is_callable() -> None:
    """Test that main is a callable function."""
    assert callable(main)


def test_entry_point_prints_expected_message() -> None:
    """Test that the entry point prints the expected message to stdout."""
    script_path = Path(__file__).parent.parent / 'src' / 'build_hello_status_service.py'
    result = subprocess.run(
        [sys.executable, str(script_path)],
        capture_output=True,
        text=True,
        check=False
    )
    assert 'Build hello status service' in result.stdout
