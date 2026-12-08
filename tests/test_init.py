"""Tests for the Vikunja integration setup."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

from aiovikunja import VikunjaAuthenticationError, VikunjaConnectionError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from syrupy.assertion import SnapshotAssertion

from custom_components.vikunja.const import DOMAIN

from . import setup_integration


@pytest.mark.usefixtures("mock_vikunja_client")
async def test_setup_and_unload(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test setting up and unloading the integration."""
    await setup_integration(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED

    await hass.config_entries.async_unload(mock_config_entry.entry_id)
    assert mock_config_entry.state is ConfigEntryState.NOT_LOADED


@pytest.mark.freeze_time("2026-12-08T12:00:00+00:00")
async def test_fetches_recently_done_tasks(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test that the open tasks and the tasks done in the last 7 days load."""
    await setup_integration(hass, mock_config_entry)
    mock_vikunja_client.get_tasks.assert_called_with(
        done=False, done_since=datetime(2026, 12, 1, 12, tzinfo=UTC)
    )


@pytest.mark.usefixtures("mock_vikunja_client")
async def test_device(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the service device of the account."""
    await setup_integration(hass, mock_config_entry)
    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, mock_config_entry.entry_id), mock_config_entry.entry_id
    )
    assert device == snapshot


@pytest.mark.parametrize(
    ("method", "exception", "state"),
    [
        pytest.param(
            "get_info",
            VikunjaConnectionError,
            ConfigEntryState.SETUP_RETRY,
            id="info_offline",
        ),
        pytest.param(
            "get_projects",
            VikunjaConnectionError,
            ConfigEntryState.SETUP_RETRY,
            id="projects_offline",
        ),
        pytest.param(
            "get_tasks",
            VikunjaAuthenticationError,
            ConfigEntryState.SETUP_ERROR,
            id="tasks_invalid_auth",
        ),
    ],
)
async def test_setup_errors(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    method: str,
    exception: type[Exception],
    state: ConfigEntryState,
) -> None:
    """Test that setup retries when offline and stops on a rejected token."""
    getattr(mock_vikunja_client, method).side_effect = exception
    await setup_integration(hass, mock_config_entry)
    assert mock_config_entry.state is state


async def test_update_invalid_auth_starts_reauth(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that a rejected API token during an update starts a reauth flow."""
    await setup_integration(hass, mock_config_entry)
    mock_vikunja_client.get_projects.side_effect = VikunjaAuthenticationError
    freezer.tick(timedelta(minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    flows = hass.config_entries.flow.async_progress()
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == SOURCE_REAUTH
    assert flows[0]["context"]["entry_id"] == mock_config_entry.entry_id
