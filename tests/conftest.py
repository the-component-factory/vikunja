"""Fixtures for the Vikunja integration tests."""

from collections.abc import Generator
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiovikunja import Info, Project, Task, User
from homeassistant.const import (
    CONF_API_TOKEN,
    CONF_URL,
    CONF_VERIFY_SSL,
    CONF_WEBHOOK_ID,
)
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.vikunja.const import CONF_USER_ID, DOMAIN

URL = "http://192.168.1.2:3456"
WEBHOOK_ID = "0123456789abcdef"
FIXTURES = Path(__file__).parent / "fixtures"


def load_projects() -> list[Project]:
    """Return the projects from the fixture."""
    items = json.loads((FIXTURES / "projects.json").read_text())
    return [Project.from_dict(item) for item in items]


def load_view_tasks() -> list[Task]:
    """Return the tasks of the list view of the inbox from the fixture."""
    items = json.loads((FIXTURES / "view_tasks.json").read_text())
    return [Task.from_dict(item) for item in items]


def load_filter_tasks() -> list[Task]:
    """Return the tasks of the list view of the saved filter.

    A filter view shows the tasks of several projects, in its own order.
    """
    tasks = {task.id: task for task in load_tasks()}
    return [tasks[5], tasks[2]]


def load_tasks() -> list[Task]:
    """Return the open tasks from the fixture."""
    items = json.loads((FIXTURES / "tasks.json").read_text())
    return [Task.from_dict(item) for item in items]


@pytest.fixture(autouse=True)
def mock_test_timeout() -> Generator[None]:
    """Let a test of a webhook URL fail at once, unless it got a webhook."""
    with patch("custom_components.vikunja.webhook.TEST_TIMEOUT", 0):
        yield


@pytest.fixture
def mock_setup_entry() -> Generator[AsyncMock]:
    """Override async_setup_entry."""
    with patch(
        "custom_components.vikunja.async_setup_entry", return_value=True
    ) as mock_setup:
        yield mock_setup


@pytest.fixture
def mock_vikunja_client() -> Generator[AsyncMock]:
    """Mock the Vikunja client."""
    with patch("custom_components.vikunja.VikunjaClient", autospec=True) as mock_client:
        client = mock_client.return_value
        client.get_info.return_value = Info(
            version="v2.8.0", frontend_url="http://192.168.1.2:3456/"
        )
        client.get_user.return_value = User(id=1, username="john", name="John")
        client.get_projects.return_value = load_projects()
        client.get_tasks.return_value = load_tasks()
        client.get_view_tasks.side_effect = lambda project_id, _view_id: (
            load_filter_tasks() if project_id < 0 else load_view_tasks()
        )
        yield client


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """Return a Vikunja config entry."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="John",
        entry_id="01JVIKUNJA00000000000000000",
        minor_version=2,
        data={
            CONF_URL: URL,
            CONF_API_TOKEN: "tk_my-api-token",
            CONF_VERIFY_SSL: True,
            CONF_USER_ID: 1,
            CONF_WEBHOOK_ID: WEBHOOK_ID,
        },
    )
