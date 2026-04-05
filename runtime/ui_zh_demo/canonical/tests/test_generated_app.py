"""Generated tests for generated_app."""

import subprocess
import sys
from src.generated_app import main

def test_main_returns_task_goal() -> None:
    """Test that main returns the expected task goal string."""
    assert main() == '构建问候状态服务'

def test_main_prints_expected_message() -> None:
    """Test that entry point prints the expected message to stdout."""
    result = subprocess.run(
        [sys.executable, 'src/generated_app.py'],
        capture_output=True,
        text=True,
        check=False
    )
    assert result.stdout.strip() == '构建问候状态服务'
