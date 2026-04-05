"""Generated tests for build_payment_service."""

from src.build_payment_service import main

def test_main_returns_task_goal() -> None:
    assert main() == 'Build payment service'
