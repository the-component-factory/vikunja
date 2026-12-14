"""Tests for the Vikunja event platform."""

from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

from aiovikunja import VikunjaError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    load_json_array_fixture,
    snapshot_platform,
)
from syrupy.assertion import SnapshotAssertion

from custom_components.vikunja.const import DOMAIN

from . import setup_integration
from .conftest import post_webhook

INBOX = "event.john_inbox"
GROCERIES = "event.john_groceries"


def _task(task_id: int, **changes: Any) -> dict[str, Any]:
    tasks = load_json_array_fixture("tasks.json", DOMAIN)
    return next(task for task in tasks if task["id"] == task_id) | changes


async def _send(hass: HomeAssistant, event_name: str, data: dict[str, Any]) -> None:
    await post_webhook(hass, event_name, data)
    await hass.async_block_till_done()


@pytest.mark.usefixtures("mock_vikunja_client")
async def test_entities(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test an event entity for each project."""
    with patch("custom_components.vikunja.PLATFORMS", [Platform.EVENT]):
        await setup_integration(hass, mock_config_entry)
    await snapshot_platform(hass, entity_registry, snapshot, mock_config_entry.entry_id)


@pytest.mark.usefixtures("mock_vikunja_client")
@pytest.mark.parametrize(
    ("event_name", "task", "event_type"),
    [
        ("task.created", _task(5), "created"),
        ("task.updated", _task(5), "updated"),
        ("task.updated", _task(5, done=True), "completed"),
        ("task.deleted", _task(5), "deleted"),
        ("task.restored", _task(5), "restored"),
        ("task.reminder.fired", _task(5), "reminder"),
        ("task.overdue", _task(5), "overdue"),
    ],
)
async def test_task_event(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    event_name: str,
    task: dict[str, Any],
    event_type: str,
) -> None:
    """Test that a task event triggers the event entity of its project."""
    freezer.move_to("2026-12-08T12:00:00+00:00")
    await setup_integration(hass, mock_config_entry)
    await _send(hass, event_name, {"task": task, "doer": {"id": 1}})

    state = hass.states.get(GROCERIES)
    assert state
    assert state.state == "2026-12-08T12:00:00.000+00:00"
    assert state.attributes["event_type"] == event_type
    assert state.attributes["title"] == "Bread"
    assert state.attributes["identifier"] == "#1"
    assert state.attributes["task_id"] == 5
    assert state.attributes["due"] is None
    inbox = hass.states.get(INBOX)
    assert inbox
    assert inbox.state == "unknown"


@pytest.mark.usefixtures("mock_vikunja_client")
async def test_update_of_done_task(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test that an update of a task that was done before is no completion."""
    await setup_integration(hass, mock_config_entry)
    await _send(hass, "task.updated", {"task": _task(1, title="Buy oat milk")})
    state = hass.states.get(INBOX)
    assert state
    assert state.attributes["event_type"] == "updated"


@pytest.mark.usefixtures("mock_vikunja_client")
async def test_due_date(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test the due date of a task event."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    await setup_integration(hass, mock_config_entry)
    await _send(hass, "task.overdue", {"task": _task(2)})
    state = hass.states.get(INBOX)
    assert state
    assert state.attributes["due"] == "2026-12-11T09:00:00+01:00"


@pytest.mark.parametrize(
    ("event_name", "data"),
    [
        ("project.updated", {"project": {"id": 2}}),
        ("task.comment.created", {"task": _task(5)}),
        ("task.created", {"task": {"id": 5}}),
        ("task.created", {}),
    ],
)
async def test_no_task_event(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    freezer: FrozenDateTimeFactory,
    event_name: str,
    data: dict[str, Any],
) -> None:
    """Test that other events refresh the data without a task event."""
    await setup_integration(hass, mock_config_entry)
    mock_vikunja_client.get_tasks.reset_mock()
    await _send(hass, event_name, data)
    # The test webhook of the setup started the cooldown of the refresh.
    freezer.tick(timedelta(seconds=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    for entity_id in (INBOX, GROCERIES):
        state = hass.states.get(entity_id)
        assert state
        assert state.state == "unknown"
    mock_vikunja_client.get_tasks.assert_called_once()


async def test_no_entities_without_push(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test that the event entities show up with the first webhook."""
    # Vikunja refuses the test, so the webhooks stay without push.
    mock_vikunja_client.touch_project.side_effect = VikunjaError
    await setup_integration(hass, mock_config_entry)
    assert hass.states.get(INBOX) is None

    await _send(hass, "task.created", {"task": _task(5)})
    assert hass.states.get(INBOX)
    state = hass.states.get(GROCERIES)
    assert state
    assert state.attributes["event_type"] == "created"


async def test_fallback_removes_entities(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test that polling removes the event entities of an earlier setup."""
    mock_config_entry.add_to_hass(hass)
    entity_registry.async_get_or_create(
        "event",
        DOMAIN,
        f"{mock_config_entry.entry_id}_1",
        config_entry=mock_config_entry,
    )
    mock_vikunja_client.touch_project.side_effect = None
    await setup_integration(hass, mock_config_entry)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not [
        entity
        for entity in er.async_entries_for_config_entry(
            entity_registry, mock_config_entry.entry_id
        )
        if entity.domain == "event"
    ]
