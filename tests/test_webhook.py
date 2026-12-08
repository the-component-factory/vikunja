"""Tests for the Vikunja webhooks."""

from collections.abc import Generator
from dataclasses import replace
from datetime import timedelta
import hashlib
import hmac
from http import HTTPStatus
import logging
from unittest.mock import AsyncMock, patch

from aiohttp.hdrs import METH_POST
from aiovikunja import SIGNATURE_HEADER, VikunjaError, Webhook
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components import webhook
from homeassistant.components.cloud import CloudNotAvailable
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_WEBHOOK_ID
from homeassistant.core import HomeAssistant
from homeassistant.helpers.network import NoURLAvailableError
from homeassistant.util.aiohttp import MockRequest
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.vikunja.webhook import EVENTS

from . import setup_integration
from .conftest import SECRET, WEBHOOK_ID, load_projects, post_webhook

LOCAL_URL = f"http://homeassistant.local:8123/api/webhook/{WEBHOOK_ID}"
CLOUD_URL = "https://hooks.nabu.casa/abc"
FALLBACK = "Changes in Vikunja show in Home Assistant after the next poll"


@pytest.fixture(autouse=True)
def mock_urls(hass: HomeAssistant) -> None:
    """Give Home Assistant a URL."""
    hass.config.internal_url = "http://homeassistant.local:8123"


@pytest.fixture
def mock_webhooks(mock_vikunja_client: AsyncMock) -> AsyncMock:
    """Let Vikunja create webhooks with the ID of their project plus 100."""
    mock_vikunja_client.get_project_webhooks.return_value = []

    async def create(
        project_id: int, target_url: str, events: list[str], *, secret: str
    ) -> Webhook:
        return Webhook(
            id=project_id + 100,
            project_id=project_id,
            target_url=target_url,
            events=events,
        )

    mock_vikunja_client.create_project_webhook.side_effect = create
    return mock_vikunja_client


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await setup_integration(hass, entry)
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.fixture
def mock_cloud() -> Generator[AsyncMock]:
    """Activate Home Assistant Cloud."""
    with (
        patch(
            "homeassistant.components.cloud.async_active_subscription",
            return_value=True,
        ),
        patch(
            "homeassistant.components.cloud.async_get_or_create_cloudhook",
            return_value=CLOUD_URL,
        ) as mock_cloudhook,
    ):
        yield mock_cloudhook


def _urls(client: AsyncMock) -> list[str]:
    return [call.args[1] for call in client.create_project_webhook.call_args_list]


def _deliver_to(client: AsyncMock, hass: HomeAssistant, url: str) -> None:
    """Let Vikunja deliver the test webhook only to one URL."""

    async def touch_project(project_id: int) -> None:
        if _urls(client)[-1] == url:
            await post_webhook(hass, "project.updated", {"project": {"id": project_id}})

    client.touch_project.side_effect = touch_project


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(timedelta(minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_create_webhooks(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
) -> None:
    """Test a webhook on each project, which unload deletes again."""
    old = Webhook(id=7, project_id=1, target_url=LOCAL_URL, events=EVENTS)
    other = Webhook(id=8, project_id=1, target_url="http://other", events=EVENTS)
    mock_webhooks.get_project_webhooks.side_effect = lambda project_id: (
        [old, other] if project_id == 1 else []
    )
    await _setup(hass, mock_config_entry)

    assert sorted(
        call.args for call in mock_webhooks.create_project_webhook.call_args_list
    ) == [(1, LOCAL_URL, EVENTS), (2, LOCAL_URL, EVENTS)]
    assert mock_webhooks.create_project_webhook.call_args.kwargs == {"secret": SECRET}
    # Only the webhook of an earlier setup is deleted.
    mock_webhooks.delete_project_webhook.assert_called_once_with(1, 7)

    mock_webhooks.delete_project_webhook.reset_mock()
    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    assert sorted(
        call.args for call in mock_webhooks.delete_project_webhook.call_args_list
    ) == [(1, 101), (2, 102)]


async def test_child_project(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
) -> None:
    """Test that a child project uses the webhook of its parent project."""
    inbox, groceries, saved_filter = load_projects()
    mock_webhooks.get_projects.return_value = [
        inbox,
        replace(groceries, parent_project_id=1),
        saved_filter,
    ]
    await _setup(hass, mock_config_entry)
    mock_webhooks.create_project_webhook.assert_called_once_with(
        1, LOCAL_URL, EVENTS, secret=SECRET
    )


def _sign(body: bytes) -> str:
    return hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


async def test_local_webhook_works(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
    mock_cloud: AsyncMock,
) -> None:
    """Test that the local URL stays when Vikunja delivers the test webhook."""
    await _setup(hass, mock_config_entry)
    mock_webhooks.touch_project.assert_called_once()
    assert _urls(mock_webhooks) == [LOCAL_URL, LOCAL_URL]
    mock_webhooks.delete_project_webhook.assert_not_called()
    mock_cloud.assert_not_called()
    assert mock_config_entry.runtime_data.webhooks.push


async def test_cloud_webhook(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
    mock_cloud: AsyncMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test the cloud URL when Vikunja cannot reach the local URL."""
    _deliver_to(mock_webhooks, hass, CLOUD_URL)
    await _setup(hass, mock_config_entry)
    mock_cloud.assert_called_once_with(hass, WEBHOOK_ID)
    assert _urls(mock_webhooks) == [LOCAL_URL, LOCAL_URL, CLOUD_URL, CLOUD_URL]
    assert sorted(
        call.args for call in mock_webhooks.delete_project_webhook.call_args_list
    ) == [(1, 101), (2, 102)]
    assert mock_config_entry.runtime_data.webhooks.push
    assert FALLBACK not in caplog.text


async def test_no_test(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
    mock_cloud: AsyncMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that the last URL stays when Vikunja refuses the test."""
    mock_webhooks.touch_project.side_effect = VikunjaError("Forbidden")
    await _setup(hass, mock_config_entry)
    assert _urls(mock_webhooks) == [LOCAL_URL, LOCAL_URL, CLOUD_URL, CLOUD_URL]
    assert mock_webhooks.delete_project_webhook.call_count == 2
    assert "Unable to test a webhook of Vikunja: Forbidden" in caplog.text
    assert FALLBACK not in caplog.text
    assert not mock_config_entry.runtime_data.webhooks.push


async def test_cloud_not_delivered(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
    mock_cloud: AsyncMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test polling when Vikunja reaches no URL."""
    mock_webhooks.touch_project.side_effect = None
    await _setup(hass, mock_config_entry)
    assert _urls(mock_webhooks) == [LOCAL_URL, LOCAL_URL, CLOUD_URL, CLOUD_URL]
    assert mock_webhooks.delete_project_webhook.call_count == 4
    assert "Vikunja did not deliver a test webhook to Home Assistant" in caplog.text
    assert FALLBACK in caplog.text


async def test_cloud_without_projects(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
    mock_cloud: AsyncMock,
) -> None:
    """Test that the local URL is not tested without a project."""
    mock_webhooks.get_projects.return_value = []
    await _setup(hass, mock_config_entry)
    mock_webhooks.touch_project.assert_not_called()
    mock_cloud.assert_called_once()


async def test_cloud_not_connected(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
    mock_cloud: AsyncMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test no webhooks when the local URL fails and the cloud is offline."""
    mock_webhooks.touch_project.side_effect = None
    mock_cloud.side_effect = CloudNotAvailable
    await _setup(hass, mock_config_entry)
    assert _urls(mock_webhooks) == [LOCAL_URL, LOCAL_URL]
    assert mock_webhooks.delete_project_webhook.call_count == 2
    assert "Home Assistant Cloud is not connected" in caplog.text
    assert FALLBACK in caplog.text


async def test_external_url(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test the external URL, and polling when its test fails too."""
    mock_webhooks.touch_project.side_effect = None
    hass.config.external_url = "https://home.example.com"
    await _setup(hass, mock_config_entry)
    external = f"https://home.example.com/api/webhook/{WEBHOOK_ID}"
    assert _urls(mock_webhooks) == [LOCAL_URL, LOCAL_URL, external, external]
    assert mock_webhooks.touch_project.call_count == 2
    assert mock_webhooks.delete_project_webhook.call_count == 4
    assert FALLBACK in caplog.text


async def test_unload_during_test(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
    mock_cloud: AsyncMock,
) -> None:
    """Test that unload stops the test and deletes the webhooks."""
    mock_webhooks.touch_project.side_effect = None
    with patch("custom_components.vikunja.webhook.TEST_TIMEOUT", 10):
        await setup_integration(hass, mock_config_entry)
    mock_webhooks.touch_project.assert_called_once()
    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    assert mock_webhooks.delete_project_webhook.call_count == 2
    mock_cloud.assert_not_called()


async def test_no_url(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that the integration polls when Home Assistant has no URL."""
    with patch(
        "custom_components.vikunja.webhook.get_url",
        side_effect=NoURLAvailableError,
    ):
        await _setup(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    mock_webhooks.create_project_webhook.assert_not_called()
    assert "Home Assistant has no URL for Vikunja webhooks" in caplog.text
    assert FALLBACK in caplog.text


async def test_create_webhook_error(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that an error deletes the webhooks and stops adding them."""
    created = mock_webhooks.create_project_webhook.side_effect
    mock_webhooks.create_project_webhook.side_effect = [
        await created(1, LOCAL_URL, EVENTS, secret=SECRET),
        VikunjaError("Forbidden"),
    ]
    mock_webhooks.delete_project_webhook.side_effect = VikunjaError
    with caplog.at_level(logging.DEBUG):
        await _setup(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert "Unable to add a webhook in Vikunja: Forbidden" in caplog.text
    assert "Unable to delete a webhook in Vikunja" in caplog.text
    assert FALLBACK in caplog.text
    mock_webhooks.delete_project_webhook.assert_called_once_with(1, 101)

    await _poll(hass, freezer)
    assert mock_webhooks.create_project_webhook.call_count == 2


async def test_new_and_removed_projects(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test a webhook for a new project, and none for a removed project."""
    inbox, groceries, _ = load_projects()
    mock_webhooks.get_projects.return_value = [inbox]
    await _setup(hass, mock_config_entry)
    mock_webhooks.create_project_webhook.assert_called_once()

    mock_webhooks.get_projects.return_value = [groceries]
    await _poll(hass, freezer)
    assert mock_webhooks.create_project_webhook.call_args.args[0] == 2

    # Vikunja deleted the webhook of the deleted project.
    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    mock_webhooks.delete_project_webhook.assert_called_once_with(2, 102)


async def test_receive_webhook(
    hass: HomeAssistant,
    hass_client_no_auth: ClientSessionGenerator,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that a signed webhook refreshes the data."""
    await _setup(hass, mock_config_entry)
    client = await hass_client_no_auth()
    mock_webhooks.get_tasks.reset_mock()
    body = b'{"event_name":"task.created","time":"2026-12-08T12:00:00Z","data":{}}'

    response = await client.post(
        f"/api/webhook/{WEBHOOK_ID}", data=body, headers={SIGNATURE_HEADER: "wrong"}
    )
    assert response.status == HTTPStatus.UNAUTHORIZED
    await hass.async_block_till_done()
    mock_webhooks.get_tasks.assert_not_called()

    response = await client.post(
        f"/api/webhook/{WEBHOOK_ID}",
        data=body,
        headers={SIGNATURE_HEADER: _sign(body)},
    )
    assert response.status == HTTPStatus.OK
    # The test webhook of the setup started the cooldown of the refresh.
    freezer.tick(timedelta(seconds=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    mock_webhooks.get_tasks.assert_called_once()


async def test_receive_cloudhook(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test a webhook that Home Assistant Cloud forwards as a mock request."""
    await _setup(hass, mock_config_entry)
    mock_webhooks.get_tasks.reset_mock()
    body = b'{"event_name":"task.created","time":"2026-12-08T12:00:00Z","data":{}}'
    response = await webhook.async_handle_webhook(
        hass,
        WEBHOOK_ID,
        MockRequest(
            body,
            mock_source="cloud",
            method=METH_POST,
            headers={SIGNATURE_HEADER: _sign(body)},
        ),
    )
    assert response.status == HTTPStatus.OK
    # The test webhook of the setup started the cooldown of the refresh.
    freezer.tick(timedelta(seconds=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    mock_webhooks.get_tasks.assert_called_once()


async def test_remove_entry_cloudhook(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
) -> None:
    """Test that removing the entry deletes the cloud webhook."""
    await _setup(hass, mock_config_entry)
    with (
        patch(
            "homeassistant.components.cloud.async_active_subscription",
            return_value=True,
        ),
        patch(
            "homeassistant.components.cloud.async_delete_cloudhook",
            side_effect=ValueError,
        ) as mock_delete,
    ):
        await hass.config_entries.async_remove(mock_config_entry.entry_id)
    mock_delete.assert_called_once_with(hass, WEBHOOK_ID)


async def test_migrate_webhook_id(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
) -> None:
    """Test that an entry of version 1.1 gets a webhook ID."""
    data = dict(mock_config_entry.data)
    del data[CONF_WEBHOOK_ID]
    entry = MockConfigEntry(domain=mock_config_entry.domain, data=data)
    with patch("custom_components.vikunja.async_generate_id", return_value=WEBHOOK_ID):
        await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.minor_version == 2
    assert entry.data[CONF_WEBHOOK_ID] == WEBHOOK_ID
