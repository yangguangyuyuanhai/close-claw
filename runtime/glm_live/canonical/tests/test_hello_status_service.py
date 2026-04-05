"""Generated tests for hello_status_service."""

from src.hello_status_service import main

def test_main_returns_task_goal() -> None:
    assert main() == 'Build hello status service'
