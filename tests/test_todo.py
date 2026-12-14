"""Tests for the Vikunja todo platform."""

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, call, patch

from aiovikunja import VikunjaError, VikunjaNotFoundError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.todo import (
    ATTR_DESCRIPTION,
    ATTR_DUE_DATE,
    ATTR_DUE_DATETIME,
    ATTR_ITEM,
    ATTR_RENAME,
    ATTR_STATUS,
    DOMAIN as TODO_DOMAIN,
    TodoServices,
)
from homeassistant.const import ATTR_ENTITY_ID, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    snapshot_platform,
)
from pytest_homeassistant.typing import WebSocketGenerator
from syrupy.assertion import SnapshotAssertion

from . import setup_integration
from .conftest import load_filter_tasks, load_projects, load_view_tasks

INBOX = "todo.john_inbox"
GROCERIES = "todo.john_groceries"
SAVED_FILTER = "todo.john_my_open_tasks"


async def _poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(timedelta(minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


@pytest.mark.usefixtures("mock_vikunja_client")
async def test_entities(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test a todo entity for each project and each saved filter."""
    with patch("custom_components.vikunja.PLATFORMS", [Platform.TODO]):
        await setup_integration(hass, mock_config_entry)
    await snapshot_platform(hass, entity_registry, snapshot, mock_config_entry.entry_id)


@pytest.mark.usefixtures("mock_vikunja_client")
async def test_get_items(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the open tasks of a project."""
    await setup_integration(hass, mock_config_entry)
    result = await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.GET_ITEMS,
        target={ATTR_ENTITY_ID: INBOX},
        blocking=True,
        return_response=True,
    )
    assert result == snapshot


async def test_create_item(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test creating a task with a due time and a description."""
    await setup_integration(hass, mock_config_entry)
    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.ADD_ITEM,
        {
            ATTR_ITEM: "Buy milk",
            ATTR_DUE_DATETIME: "2026-12-10T18:00:00",
            ATTR_DESCRIPTION: "Full *fat*",
        },
        target={ATTR_ENTITY_ID: GROCERIES},
        blocking=True,
    )
    mock_vikunja_client.create_task.assert_called_once_with(
        2,
        "Buy milk",
        description="<p>Full <em>fat</em></p>",
        due_date=datetime(2026, 12, 10, 18, tzinfo=dt_util.get_default_time_zone()),
    )


async def test_create_item_due_date(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test that a due date without a time becomes midnight."""
    await setup_integration(hass, mock_config_entry)
    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.ADD_ITEM,
        {ATTR_ITEM: "Buy milk", ATTR_DUE_DATE: "2026-12-10"},
        target={ATTR_ENTITY_ID: GROCERIES},
        blocking=True,
    )
    mock_vikunja_client.create_task.assert_called_once_with(
        2,
        "Buy milk",
        description=None,
        due_date=datetime(2026, 12, 10, tzinfo=dt_util.get_default_time_zone()),
    )


async def test_create_item_title_only(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test creating a task with only a title."""
    await setup_integration(hass, mock_config_entry)
    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.ADD_ITEM,
        {ATTR_ITEM: "Buy milk"},
        target={ATTR_ENTITY_ID: GROCERIES},
        blocking=True,
    )
    mock_vikunja_client.create_task.assert_called_once_with(
        2, "Buy milk", description=None, due_date=None
    )


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        pytest.param(
            {ATTR_STATUS: "completed"},
            {"title": "Water all plants", "done": True},
            id="complete",
        ),
        pytest.param(
            {ATTR_RENAME: "Water the plants", ATTR_DUE_DATE: None},
            {"title": "Water the plants", "done": False, "due_date": None},
            id="rename_and_clear_due",
        ),
        pytest.param(
            {ATTR_DESCRIPTION: "Kitchen and **garden**"},
            {
                "title": "Water all plants",
                "done": False,
                "description": "<p>Kitchen and <strong>garden</strong></p>",
            },
            id="description",
        ),
        pytest.param(
            {ATTR_DESCRIPTION: None},
            {"title": "Water all plants", "done": False, "description": ""},
            id="clear_description",
        ),
    ],
)
async def test_update_item(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    changes: dict[str, Any],
    expected: dict[str, Any],
) -> None:
    """Test changing a task."""
    await setup_integration(hass, mock_config_entry)
    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.UPDATE_ITEM,
        {ATTR_ITEM: "Water all plants", **changes},
        target={ATTR_ENTITY_ID: INBOX},
        blocking=True,
    )
    mock_vikunja_client.update_task.assert_called_once_with(2, **expected)


@pytest.mark.parametrize(
    ("changes", "due"),
    [
        # The test adds the time zone of Home Assistant, which is not known
        # here yet.
        pytest.param(
            {ATTR_DUE_DATE: "2026-12-12"},
            datetime(2026, 12, 12),  # noqa: DTZ001
            id="due_date",
        ),
        pytest.param(
            {ATTR_DUE_DATETIME: "2026-12-12T18:30:00"},
            datetime(2026, 12, 12, 18, 30),  # noqa: DTZ001
            id="due_datetime",
        ),
    ],
)
async def test_update_item_due(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    changes: dict[str, Any],
    due: datetime,
) -> None:
    """Test that a due date without a time zone uses the one of Home Assistant."""
    await setup_integration(hass, mock_config_entry)
    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.UPDATE_ITEM,
        {ATTR_ITEM: "Water all plants", **changes},
        target={ATTR_ENTITY_ID: INBOX},
        blocking=True,
    )
    mock_vikunja_client.update_task.assert_called_once_with(
        2,
        title="Water all plants",
        done=False,
        due_date=due.replace(tzinfo=dt_util.get_default_time_zone()),
    )


async def test_uncomplete_item(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test marking a recently done task as not done."""
    await setup_integration(hass, mock_config_entry)
    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.UPDATE_ITEM,
        {ATTR_ITEM: "Buy milk", ATTR_STATUS: "needs_action"},
        target={ATTR_ENTITY_ID: INBOX},
        blocking=True,
    )
    mock_vikunja_client.update_task.assert_called_once_with(
        1, title="Buy milk", done=False
    )


async def test_delete_items(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test deleting tasks."""
    await setup_integration(hass, mock_config_entry)
    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.REMOVE_ITEM,
        {ATTR_ITEM: ["Call plumber", "Pay invoice"]},
        target={ATTR_ENTITY_ID: INBOX},
        blocking=True,
    )
    assert mock_vikunja_client.delete_task.call_args_list == [call(3), call(4)]


async def test_move_item_first(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    hass_ws_client: WebSocketGenerator,
) -> None:
    """Test moving a task to the start of the list view."""
    await setup_integration(hass, mock_config_entry)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "todo/item/move", "entity_id": INBOX, "uid": "3"}
    )
    response = await client.receive_json()
    assert response["success"]
    mock_vikunja_client.set_task_position.assert_called_once_with(3, 1, 2048.0)


@pytest.mark.parametrize(
    ("uid", "previous_uid", "position"),
    [
        pytest.param("2", "4", 12288.0, id="between"),
        pytest.param("2", "3", 49152.0, id="last"),
        pytest.param("4", "1", 49152.0, id="after_done_task"),
    ],
)
async def test_move_item(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    hass_ws_client: WebSocketGenerator,
    uid: str,
    previous_uid: str,
    position: float,
) -> None:
    """Test moving a task after another task in the list view."""
    await setup_integration(hass, mock_config_entry)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": "todo/item/move",
            "entity_id": INBOX,
            "uid": uid,
            "previous_uid": previous_uid,
        }
    )
    response = await client.receive_json()
    assert response["success"]
    mock_vikunja_client.set_task_position.assert_called_once_with(int(uid), 1, position)


async def test_move_item_no_list_view(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    hass_ws_client: WebSocketGenerator,
    snapshot: SnapshotAssertion,
) -> None:
    """Test that a move fails for a project without a list view."""
    mock_vikunja_client.get_projects.return_value = [
        replace(project, views=[]) for project in load_projects()
    ]
    await setup_integration(hass, mock_config_entry)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "todo/item/move", "entity_id": INBOX, "uid": "3"}
    )
    response = await client.receive_json()
    assert not response["success"]
    assert response["error"] == snapshot


async def test_move_item_error(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    hass_ws_client: WebSocketGenerator,
    snapshot: SnapshotAssertion,
) -> None:
    """Test that a move fails on a Vikunja error."""
    mock_vikunja_client.set_task_position.side_effect = VikunjaError
    await setup_integration(hass, mock_config_entry)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "todo/item/move", "entity_id": INBOX, "uid": "3"}
    )
    response = await client.receive_json()
    assert not response["success"]
    assert response["error"] == snapshot


@pytest.mark.parametrize(
    ("method", "service", "data"),
    [
        pytest.param(
            "create_task", TodoServices.ADD_ITEM, {ATTR_ITEM: "Buy milk"}, id="create"
        ),
        pytest.param(
            "update_task",
            TodoServices.UPDATE_ITEM,
            {ATTR_ITEM: "Call plumber", ATTR_STATUS: "completed"},
            id="update",
        ),
        pytest.param(
            "delete_task",
            TodoServices.REMOVE_ITEM,
            {ATTR_ITEM: ["Call plumber"]},
            id="delete",
        ),
    ],
)
async def test_action_errors(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    method: str,
    service: str,
    data: dict[str, Any],
) -> None:
    """Test that a failed change raises an error."""
    await setup_integration(hass, mock_config_entry)
    getattr(mock_vikunja_client, method).side_effect = VikunjaError
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            TODO_DOMAIN, service, data, target={ATTR_ENTITY_ID: INBOX}, blocking=True
        )
    assert err.value.translation_key == "command_failed"


async def test_dynamic_projects(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that removed projects lose their entity and new projects get one."""
    await setup_integration(hass, mock_config_entry)
    inbox, groceries, saved_filter = load_projects()

    mock_vikunja_client.get_projects.return_value = [inbox, saved_filter]
    await _poll(hass, freezer)
    assert hass.states.get(GROCERIES) is None
    assert entity_registry.async_get(GROCERIES) is None
    assert hass.states.get(INBOX).state == "3"

    mock_vikunja_client.get_projects.return_value = [inbox, groceries]
    await _poll(hass, freezer)
    assert hass.states.get(GROCERIES).state == "1"


async def test_project_deleted_during_update(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that a project deleted during an update does not fail the update."""
    await setup_integration(hass, mock_config_entry)
    # The update fetches the views of the inbox, the groceries and the filter.
    mock_vikunja_client.get_view_tasks.side_effect = [
        load_view_tasks(),
        VikunjaNotFoundError,
        load_filter_tasks(),
    ]
    await _poll(hass, freezer)
    assert hass.states.get(GROCERIES) is None
    assert entity_registry.async_get(GROCERIES) is None
    assert hass.states.get(INBOX).state == "3"


async def test_project_renamed(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that the entity follows the title of the project."""
    await setup_integration(hass, mock_config_entry)
    inbox, groceries, _ = load_projects()
    mock_vikunja_client.get_projects.return_value = [
        inbox,
        replace(groceries, title="Shopping"),
    ]
    await _poll(hass, freezer)
    assert hass.states.get(GROCERIES).attributes["friendly_name"] == "John Shopping"


async def test_saved_filter(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test a saved filter, which shows the tasks of several projects."""
    await setup_integration(hass, mock_config_entry)
    result = await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.GET_ITEMS,
        target={ATTR_ENTITY_ID: SAVED_FILTER},
        blocking=True,
        return_response=True,
    )
    assert [item["summary"] for item in result[SAVED_FILTER]["items"]] == [
        "Bread",
        "Water all plants",
    ]

    await hass.services.async_call(
        TODO_DOMAIN,
        TodoServices.UPDATE_ITEM,
        {ATTR_ITEM: "Bread", ATTR_STATUS: "completed"},
        target={ATTR_ENTITY_ID: SAVED_FILTER},
        blocking=True,
    )
    mock_vikunja_client.update_task.assert_called_once_with(5, title="Bread", done=True)

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            TODO_DOMAIN,
            TodoServices.ADD_ITEM,
            {ATTR_ITEM: "Cheese"},
            target={ATTR_ENTITY_ID: SAVED_FILTER},
            blocking=True,
        )
    mock_vikunja_client.create_task.assert_not_called()
