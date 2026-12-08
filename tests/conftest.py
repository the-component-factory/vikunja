"""Fixtures for the Vikunja integration tests."""

from collections.abc import Generator
import hashlib
import hmac
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

from aiohttp.hdrs import METH_POST
from aiovikunja import SIGNATURE_HEADER, Info, Notification, Project, Task, User
from homeassistant.components import webhook
from homeassistant.const import (
    CONF_API_TOKEN,
    CONF_URL,
    CONF_VERIFY_SSL,
    CONF_WEBHOOK_ID,
)
from homeassistant.core import HomeAssistant
from homeassistant.util.aiohttp import MockRequest
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.vikunja.const import CONF_USER_ID, DOMAIN

URL = "http://192.168.1.2:3456"
WEBHOOK_ID = "0123456789abcdef"
FIXTURES = Path(__file__).parent / "fixtures"
SECRET = "my-secret"


async def post_webhook(
    hass: HomeAssistant, event_name: str, data: dict[str, Any]
) -> None:
    """Send a signed webhook to Home Assistant, like Vikunja does."""
    body = json.dumps(
        {"event_name": event_name, "time": "2026-12-08T12:00:00Z", "data": data}
    ).encode()
    signature = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    await webhook.async_handle_webhook(
        hass,
        WEBHOOK_ID,
        MockRequest(
            body,
            mock_source="test",
            method=METH_POST,
            headers={SIGNATURE_HEADER: signature},
        ),
    )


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


def load_notifications() -> list[Notification]:
    """Return the notifications from the fixture, of which one is not read."""
    items = json.loads((FIXTURES / "notifications.json").read_text())
    return [Notification.from_dict(item) for item in items]


def load_tasks() -> list[Task]:
    """Return the open tasks from the fixture."""
    items = json.loads((FIXTURES / "tasks.json").read_text())
    return [Task.from_dict(item) for item in items]


@pytest.fixture(autouse=True)
def mock_secret() -> Generator[None]:
    """Use a known webhook secret."""
    with patch(
        "custom_components.vikunja.webhook.secrets.token_hex", return_value=SECRET
    ):
        yield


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
def mock_vikunja_client(hass: HomeAssistant) -> Generator[AsyncMock]:
    """Mock the Vikunja client, which delivers the test webhook."""
    with patch("custom_components.vikunja.VikunjaClient", autospec=True) as mock_client:
        client = mock_client.return_value
        client.get_info.return_value = Info(
            version="v2.8.0", frontend_url="http://192.168.1.2:3456/"
        )
        client.get_user.return_value = User(id=1, username="john", name="John")
        client.get_projects.return_value = load_projects()
        client.get_tasks.return_value = load_tasks()
        client.get_notifications.return_value = load_notifications()

        async def touch_project(project_id: int) -> None:
            await post_webhook(hass, "project.updated", {"project": {"id": project_id}})

        client.touch_project.side_effect = touch_project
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
