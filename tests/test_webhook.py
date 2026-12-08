"""Tests for the Vikunja webhooks."""

from collections.abc import Generator
from dataclasses import replace
from datetime import timedelta
import hashlib
import hmac
from http import HTTPStatus
import logging
from unittest.mock import AsyncMock, patch

from aiovikunja import SIGNATURE_HEADER, VikunjaError, Webhook
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.cloud import CloudNotAvailable
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_WEBHOOK_ID
from homeassistant.core import HomeAssistant
from homeassistant.helpers.network import NoURLAvailableError
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.typing import ClientSessionGenerator

from custom_components.vikunja.webhook import EVENTS

from . import setup_integration
from .conftest import WEBHOOK_ID, load_projects

LOCAL_URL = f"http://homeassistant.local:8123/api/webhook/{WEBHOOK_ID}"
CLOUD_URL = "https://hooks.nabu.casa/abc"
SECRET = "my-secret"


@pytest.fixture(autouse=True)
def mock_urls(hass: HomeAssistant) -> Generator[None]:
    """Give Home Assistant a URL and use a known secret."""
    hass.config.internal_url = "http://homeassistant.local:8123"
    with patch(
        "custom_components.vikunja.webhook.secrets.token_hex", return_value=SECRET
    ):
        yield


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
    await setup_integration(hass, mock_config_entry)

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
    await setup_integration(hass, mock_config_entry)
    mock_webhooks.create_project_webhook.assert_called_once_with(
        1, LOCAL_URL, EVENTS, secret=SECRET
    )


async def test_cloud_webhook(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
) -> None:
    """Test the cloud URL when Home Assistant Cloud is active."""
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
        await setup_integration(hass, mock_config_entry)
    mock_cloudhook.assert_called_once_with(hass, WEBHOOK_ID)
    assert {
        call.args[1] for call in mock_webhooks.create_project_webhook.call_args_list
    } == {CLOUD_URL}


async def test_cloud_not_connected(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
) -> None:
    """Test the local URL when Home Assistant Cloud is not connected."""
    with (
        patch(
            "homeassistant.components.cloud.async_active_subscription",
            return_value=True,
        ),
        patch(
            "homeassistant.components.cloud.async_get_or_create_cloudhook",
            side_effect=CloudNotAvailable,
        ),
    ):
        await setup_integration(hass, mock_config_entry)
    assert {
        call.args[1] for call in mock_webhooks.create_project_webhook.call_args_list
    } == {LOCAL_URL}


async def test_no_url(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that the integration polls when Home Assistant has no URL."""
    with patch(
        "homeassistant.components.webhook.async_generate_url",
        side_effect=NoURLAvailableError,
    ):
        await setup_integration(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    mock_webhooks.create_project_webhook.assert_not_called()
    assert "Home Assistant has no URL for Vikunja webhooks" in caplog.text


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
        await setup_integration(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert "Unable to add a webhook in Vikunja: Forbidden" in caplog.text
    assert "Unable to delete a webhook in Vikunja" in caplog.text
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
    await setup_integration(hass, mock_config_entry)
    mock_webhooks.create_project_webhook.assert_called_once()

    mock_webhooks.get_projects.return_value = [groceries]
    await _poll(hass, freezer)
    assert mock_webhooks.create_project_webhook.call_args.args[0] == 2

    # Vikunja deleted the webhook of the deleted project.
    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    mock_webhooks.delete_project_webhook.assert_called_once_with(2, 102)


def _sign(body: bytes) -> str:
    return hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


async def test_receive_webhook(
    hass: HomeAssistant,
    hass_client_no_auth: ClientSessionGenerator,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
) -> None:
    """Test that a signed webhook refreshes the data."""
    await setup_integration(hass, mock_config_entry)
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
    await hass.async_block_till_done()
    mock_webhooks.get_tasks.assert_called_once()


async def test_remove_entry_cloudhook(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_webhooks: AsyncMock,
) -> None:
    """Test that removing the entry deletes the cloud webhook."""
    await setup_integration(hass, mock_config_entry)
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
        await setup_integration(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.minor_version == 2
    assert entry.data[CONF_WEBHOOK_ID] == WEBHOOK_ID
