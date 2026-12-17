"""Tests for the Vikunja sensor platform."""

from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from aiovikunja import VikunjaAuthenticationError, VikunjaError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    snapshot_platform,
)
from syrupy.assertion import SnapshotAssertion

from . import setup_integration
from .conftest import load_tasks

OVERDUE = "sensor.john_overdue_tasks"
DUE_TODAY = "sensor.john_tasks_due_today"
NOTIFICATIONS = "sensor.john_unread_notifications"
AMSTERDAM = ZoneInfo("Europe/Amsterdam")


@pytest.mark.usefixtures("mock_vikunja_client")
async def test_entities(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test the sensors of the account."""
    freezer.move_to("2026-12-08T12:00:00+00:00")
    with patch("custom_components.vikunja.PLATFORMS", [Platform.SENSOR]):
        await setup_integration(hass, mock_config_entry)
    await snapshot_platform(hass, entity_registry, snapshot, mock_config_entry.entry_id)


async def test_counts(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test which open tasks are overdue and which are due today."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    freezer.move_to(datetime(2026, 12, 8, 12, tzinfo=AMSTERDAM))
    done, task_2, task_3, task_4, task_5 = load_tasks()
    mock_vikunja_client.get_tasks.return_value = tasks = [
        # Done tasks do not count.
        replace(done, due_date=datetime(2026, 12, 7, 10, tzinfo=AMSTERDAM)),
        # Overdue since yesterday.
        replace(task_2, due_date=datetime(2026, 12, 7, 10, tzinfo=AMSTERDAM)),
        # Overdue since this morning, and due today.
        replace(task_3, due_date=datetime(2026, 12, 8, 9, tzinfo=AMSTERDAM)),
        # A due date without a time today: due today, not overdue.
        replace(task_4, due_date=datetime(2026, 12, 8, tzinfo=AMSTERDAM)),
        # A due date without a time yesterday: overdue.
        replace(task_5, due_date=datetime(2026, 12, 7, tzinfo=AMSTERDAM)),
    ]
    # A saved filter shows the same tasks again, which do not count twice.
    mock_vikunja_client.get_view_tasks.side_effect = lambda project_id, _view_id: (
        tasks if project_id < 0 else []
    )
    await setup_integration(hass, mock_config_entry)
    assert (state := hass.states.get(OVERDUE))
    assert state.state == "3"
    assert (state := hass.states.get(DUE_TODAY))
    assert state.state == "2"


async def test_notifications_error(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that the todo lists work without access to the notifications."""
    mock_vikunja_client.get_notifications.side_effect = VikunjaError("Forbidden")
    await setup_integration(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    state = hass.states.get(NOTIFICATIONS)
    assert state
    assert state.state == STATE_UNAVAILABLE

    mock_vikunja_client.get_notifications.side_effect = None
    freezer.tick(timedelta(minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    state = hass.states.get(NOTIFICATIONS)
    assert state
    assert state.state == "1"


async def test_notifications_auth_error(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test that a token without the notifications permission works.

    Vikunja answers 401 for a missing permission, like for a token that is
    not valid.
    """
    mock_vikunja_client.get_notifications.side_effect = VikunjaAuthenticationError
    await setup_integration(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert not any(mock_config_entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
    state = hass.states.get(NOTIFICATIONS)
    assert state
    assert state.state == STATE_UNAVAILABLE
