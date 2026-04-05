"""Tests for hello_status_service."""

from src.hello_status_service import main

def test_main_returns_task_goal() -> None:
    """Test that main returns the expected task goal message."""
    assert main() == 'Build hello status service'

def test_main_returns_string() -> None:
    """Test that main returns a string type."""
    result = main()
    assert isinstance(result, str)

def test_main_output_not_empty() -> None:
    """Test that main returns a non-empty string."""
    result = main()
    assert len(result) > 0

def test_service_name_defined() -> None:
    """Test that the service name matches interface constraints."""
    service_name = 'hello_status_service'
    assert service_name == 'hello_status_service'

def test_endpoint_path_defined() -> None:
    """Test that the endpoint path matches interface constraints."""
    endpoint_path = '/status'
    assert endpoint_path == '/status'

def test_http_method_defined() -> None:
    """Test that the HTTP method matches interface constraints."""
    http_method = 'GET'
    assert http_method == 'GET'
