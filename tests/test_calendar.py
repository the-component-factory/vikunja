"""Tests for the Vikunja calendar platform."""

from unittest.mock import patch

from homeassistant.components.calendar import (
    DOMAIN as CALENDAR_DOMAIN,
    SERVICE_GET_EVENTS,
)
from homeassistant.const import ATTR_ENTITY_ID, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant.common import MockConfigEntry, snapshot_platform
from syrupy.assertion import SnapshotAssertion

from . import setup_integration

INBOX = "calendar.john_inbox"
GROCERIES = "calendar.john_groceries"


@pytest.mark.freeze_time("2026-12-09T09:30:00+00:00")
@pytest.mark.usefixtures("mock_vikunja_client")
async def test_entities(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test a calendar for each project, with the current event as state."""
    with patch("custom_components.vikunja.PLATFORMS", [Platform.CALENDAR]):
        await setup_integration(hass, mock_config_entry)
    await snapshot_platform(hass, entity_registry, snapshot, mock_config_entry.entry_id)


@pytest.mark.freeze_time("2026-12-13T00:00:00+00:00")
@pytest.mark.usefixtures("mock_vikunja_client")
async def test_no_next_event(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test that a calendar is off when all events are over."""
    await setup_integration(hass, mock_config_entry)
    state = hass.states.get(INBOX)
    assert state.state == "off"
    assert "message" not in state.attributes


@pytest.mark.usefixtures("mock_vikunja_client")
async def test_get_events(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the events of the tasks with dates in a period."""
    await setup_integration(hass, mock_config_entry)
    result = await hass.services.async_call(
        CALENDAR_DOMAIN,
        SERVICE_GET_EVENTS,
        {
            "start_date_time": "2026-12-09T00:00:00",
            "end_date_time": "2026-12-10T00:00:00",
        },
        target={ATTR_ENTITY_ID: [INBOX, GROCERIES]},
        blocking=True,
        return_response=True,
    )
    assert result == snapshot
    result = await hass.services.async_call(
        CALENDAR_DOMAIN,
        SERVICE_GET_EVENTS,
        {
            "start_date_time": "2026-12-01T00:00:00",
            "end_date_time": "2026-12-31T00:00:00",
        },
        target={ATTR_ENTITY_ID: INBOX},
        blocking=True,
        return_response=True,
    )
    assert result == snapshot
