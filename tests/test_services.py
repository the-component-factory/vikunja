"""Tests for the Vikunja actions."""

from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

from aiovikunja import Bucket, Label, RepeatMode, Task, TaskPriority, User, VikunjaError
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util
import probatio
import pytest
from pytest_homeassistant.common import MockConfigEntry
from syrupy.assertion import SnapshotAssertion

from custom_components.vikunja.const import DOMAIN

from . import setup_integration
from .conftest import load_projects, load_tasks

INBOX = "todo.john_inbox"
GROCERIES = "todo.john_groceries"


@pytest.fixture
def created_task() -> Task:
    """Return the task that Vikunja creates."""
    return load_tasks()[0]


async def test_create_task(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    created_task: Task,
) -> None:
    """Test creating a task with all fields."""
    mock_vikunja_client.create_task.return_value = created_task
    mock_vikunja_client.get_labels.return_value = [
        Label(id=5, title="Home", description="", hex_color="")
    ]
    mock_vikunja_client.create_label.return_value = Label(
        id=6, title="Urgent", description="", hex_color=""
    )
    await setup_integration(hass, mock_config_entry)
    await hass.services.async_call(
        DOMAIN,
        "create_task",
        {
            "item": "Replace the filter",
            "description": "Use the *new* filter",
            "due_datetime": "2026-12-10T18:00:00",
            "priority": "do_now",
            "labels": ["home", "Urgent"],
            "reminders": ["2026-12-10T09:00:00"],
            "repeat_interval": {"days": 14},
            "repeat_mode": "from_completion",
        },
        target={ATTR_ENTITY_ID: GROCERIES},
        blocking=True,
    )
    time_zone = dt_util.get_default_time_zone()
    mock_vikunja_client.create_task.assert_called_once_with(
        2,
        "Replace the filter",
        description="<p>Use the <em>new</em> filter</p>",
        due_date=datetime(2026, 12, 10, 18, tzinfo=time_zone),
        priority=TaskPriority.DO_NOW,
        reminders=[datetime(2026, 12, 10, 9, tzinfo=time_zone)],
        repeat_after=timedelta(days=14),
        repeat_mode=RepeatMode.FROM_CURRENT_DATE,
    )
    mock_vikunja_client.create_label.assert_called_once_with("Urgent")
    assert [
        call.args for call in mock_vikunja_client.add_label_to_task.call_args_list
    ] == [(created_task.id, 5), (created_task.id, 6)]


async def test_create_task_due_date(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    created_task: Task,
) -> None:
    """Test that a due date without a time becomes midnight."""
    mock_vikunja_client.create_task.return_value = created_task
    await setup_integration(hass, mock_config_entry)
    await hass.services.async_call(
        DOMAIN,
        "create_task",
        {"item": "Replace the filter", "due_date": "2026-12-10"},
        target={ATTR_ENTITY_ID: GROCERIES},
        blocking=True,
    )
    mock_vikunja_client.create_task.assert_called_once_with(
        2,
        "Replace the filter",
        description=None,
        due_date=datetime(2026, 12, 10, tzinfo=dt_util.get_default_time_zone()),
        priority=None,
        reminders=None,
        repeat_after=None,
        repeat_mode=None,
    )
    mock_vikunja_client.get_labels.assert_not_called()


async def test_create_task_due_date_and_datetime(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test that a due date and a due time cannot be given together."""
    await setup_integration(hass, mock_config_entry)
    with pytest.raises(probatio.Invalid):
        await hass.services.async_call(
            DOMAIN,
            "create_task",
            {
                "item": "Replace the filter",
                "due_date": "2026-12-10",
                "due_datetime": "2026-12-10T18:00:00",
            },
            target={ATTR_ENTITY_ID: GROCERIES},
            blocking=True,
        )
    mock_vikunja_client.create_task.assert_not_called()


async def test_create_task_error(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test an error of Vikunja."""
    mock_vikunja_client.create_task.side_effect = VikunjaError
    await setup_integration(hass, mock_config_entry)
    with pytest.raises(HomeAssistantError) as exc_info:
        await hass.services.async_call(
            DOMAIN,
            "create_task",
            {"item": "Replace the filter"},
            target={ATTR_ENTITY_ID: GROCERIES},
            blocking=True,
        )
    assert exc_info.value.translation_key == "command_failed"


async def test_get_tasks(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the tasks of todo lists with their Vikunja fields."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    await setup_integration(hass, mock_config_entry)
    response = await hass.services.async_call(
        DOMAIN,
        "get_tasks",
        target={ATTR_ENTITY_ID: [INBOX, GROCERIES]},
        blocking=True,
        return_response=True,
    )
    assert response == snapshot


@pytest.mark.parametrize("item", ["2", "Water all plants"])
async def test_update_task(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    item: str,
) -> None:
    """Test changing the priority, the labels and the reminders of a task."""
    mock_vikunja_client.get_labels.return_value = [
        Label(id=5, title="Home", description="", hex_color="")
    ]
    mock_vikunja_client.create_label.return_value = Label(
        id=6, title="Urgent", description="", hex_color=""
    )
    await setup_integration(hass, mock_config_entry)
    await hass.services.async_call(
        DOMAIN,
        "update_task",
        {
            "item": item,
            "priority": "high",
            "labels": ["home", "Urgent"],
            "reminders": ["2026-12-10T09:00:00"],
            "repeat_interval": "00:00:00",
            "repeat_mode": "monthly",
        },
        target={ATTR_ENTITY_ID: INBOX},
        blocking=True,
    )
    mock_vikunja_client.update_task.assert_called_once_with(
        2,
        priority=TaskPriority.HIGH,
        reminders=[datetime(2026, 12, 10, 9, tzinfo=dt_util.get_default_time_zone())],
        repeat_after=timedelta(0),
        repeat_mode=RepeatMode.MONTHLY,
    )
    mock_vikunja_client.set_task_labels.assert_called_once_with(2, [5, 6])


async def test_update_task_clear_labels(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test that an empty list removes all labels, without other changes."""
    await setup_integration(hass, mock_config_entry)
    await hass.services.async_call(
        DOMAIN,
        "update_task",
        {"item": "2", "labels": []},
        target={ATTR_ENTITY_ID: INBOX},
        blocking=True,
    )
    mock_vikunja_client.update_task.assert_not_called()
    mock_vikunja_client.set_task_labels.assert_called_once_with(2, [])


async def test_update_task_without_changes(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test that the action needs a field to change."""
    await setup_integration(hass, mock_config_entry)
    with pytest.raises(probatio.Invalid):
        await hass.services.async_call(
            DOMAIN,
            "update_task",
            {"item": "2"},
            target={ATTR_ENTITY_ID: INBOX},
            blocking=True,
        )


async def test_update_task_not_found(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test a task that is not in the todo list."""
    await setup_integration(hass, mock_config_entry)
    with pytest.raises(ServiceValidationError) as exc_info:
        await hass.services.async_call(
            DOMAIN,
            "update_task",
            {"item": "Bread", "priority": "low"},
            target={ATTR_ENTITY_ID: INBOX},
            blocking=True,
        )
    assert exc_info.value.translation_key == "task_not_found"
    mock_vikunja_client.update_task.assert_not_called()


async def test_update_task_error(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test an error of Vikunja."""
    mock_vikunja_client.update_task.side_effect = VikunjaError
    await setup_integration(hass, mock_config_entry)
    with pytest.raises(HomeAssistantError) as exc_info:
        await hass.services.async_call(
            DOMAIN,
            "update_task",
            {"item": "2", "priority": "low"},
            target={ATTR_ENTITY_ID: INBOX},
            blocking=True,
        )
    assert exc_info.value.translation_key == "command_failed"


async def test_add_comment(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test adding a comment in Markdown to a task."""
    await setup_integration(hass, mock_config_entry)
    await hass.services.async_call(
        DOMAIN,
        "add_comment",
        {"item": "Water all plants", "comment": "Done at **14:32**"},
        target={ATTR_ENTITY_ID: INBOX},
        blocking=True,
    )
    mock_vikunja_client.add_task_comment.assert_called_once_with(
        2, "<p>Done at <strong>14:32</strong></p>"
    )


async def test_add_comment_error(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test an error of Vikunja."""
    mock_vikunja_client.add_task_comment.side_effect = VikunjaError
    await setup_integration(hass, mock_config_entry)
    with pytest.raises(HomeAssistantError) as exc_info:
        await hass.services.async_call(
            DOMAIN,
            "add_comment",
            {"item": "2", "comment": "Done"},
            target={ATTR_ENTITY_ID: INBOX},
            blocking=True,
        )
    assert exc_info.value.translation_key == "command_failed"


async def test_assignees(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    created_task: Task,
) -> None:
    """Test assigning a new task and removing all assignees of a task."""
    mock_vikunja_client.create_task.return_value = created_task
    mock_vikunja_client.search_users.return_value = [
        User(id=3, username="johnny", name="Johnny"),
        User(id=1, username="john", name="John"),
    ]
    await setup_integration(hass, mock_config_entry)
    await hass.services.async_call(
        DOMAIN,
        "create_task",
        {"item": "Replace the filter", "assignees": ["John"]},
        target={ATTR_ENTITY_ID: GROCERIES},
        blocking=True,
    )
    mock_vikunja_client.search_users.assert_called_once_with("John")
    mock_vikunja_client.set_task_assignees.assert_called_once_with(created_task.id, [1])

    mock_vikunja_client.set_task_assignees.reset_mock()
    await hass.services.async_call(
        DOMAIN,
        "update_task",
        {"item": "2", "assignees": []},
        target={ATTR_ENTITY_ID: INBOX},
        blocking=True,
    )
    mock_vikunja_client.update_task.assert_not_called()
    mock_vikunja_client.set_task_assignees.assert_called_once_with(2, [])


@pytest.mark.parametrize(
    ("action", "data"),
    [
        ("create_task", {"item": "Replace the filter"}),
        ("update_task", {"item": "2", "priority": "low"}),
    ],
)
async def test_assignee_not_found(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
    action: str,
    data: dict[str, str],
) -> None:
    """Test that an unknown user stops the action before any change."""
    mock_vikunja_client.search_users.return_value = [
        User(id=3, username="johnny", name="Johnny")
    ]
    await setup_integration(hass, mock_config_entry)
    with pytest.raises(ServiceValidationError) as exc_info:
        await hass.services.async_call(
            DOMAIN,
            action,
            {**data, "assignees": ["john"]},
            target={ATTR_ENTITY_ID: INBOX},
            blocking=True,
        )
    assert exc_info.value.translation_key == "user_not_found"
    mock_vikunja_client.create_task.assert_not_called()
    mock_vikunja_client.update_task.assert_not_called()


BUCKETS = [
    Bucket(id=1, title="To-Do", project_view_id=12, position=100),
    Bucket(id=2, title="Doing", project_view_id=12, position=200),
]


async def test_move_to_bucket(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test moving a task of a saved filter in the kanban view of its project."""
    mock_vikunja_client.get_buckets.return_value = BUCKETS
    await setup_integration(hass, mock_config_entry)
    await hass.services.async_call(
        DOMAIN,
        "move_to_bucket",
        {"item": "Bread", "bucket": "doing"},
        target={ATTR_ENTITY_ID: "todo.john_my_open_tasks"},
        blocking=True,
    )
    mock_vikunja_client.get_buckets.assert_called_once_with(2, 12)
    mock_vikunja_client.move_task_to_bucket.assert_called_once_with(2, 12, 2, 5)


async def test_move_to_unknown_bucket(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test a bucket that the kanban view does not have."""
    mock_vikunja_client.get_buckets.return_value = BUCKETS
    await setup_integration(hass, mock_config_entry)
    with pytest.raises(ServiceValidationError) as exc_info:
        await hass.services.async_call(
            DOMAIN,
            "move_to_bucket",
            {"item": "Bread", "bucket": "Done"},
            target={ATTR_ENTITY_ID: GROCERIES},
            blocking=True,
        )
    assert exc_info.value.translation_key == "bucket_not_found"
    assert exc_info.value.translation_placeholders == {
        "bucket": "Done",
        "buckets": "To-Do, Doing",
    }
    mock_vikunja_client.move_task_to_bucket.assert_not_called()


async def test_move_without_kanban_view(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test a project without a kanban view."""
    mock_vikunja_client.get_projects.return_value = [
        replace(project, views=[]) for project in load_projects()
    ]
    await setup_integration(hass, mock_config_entry)
    with pytest.raises(ServiceValidationError) as exc_info:
        await hass.services.async_call(
            DOMAIN,
            "move_to_bucket",
            {"item": "Bread", "bucket": "Doing"},
            target={ATTR_ENTITY_ID: GROCERIES},
            blocking=True,
        )
    assert exc_info.value.translation_key == "no_kanban_view"
    mock_vikunja_client.get_buckets.assert_not_called()


async def test_move_to_bucket_error(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_vikunja_client: AsyncMock,
) -> None:
    """Test an error of Vikunja."""
    mock_vikunja_client.get_buckets.side_effect = VikunjaError
    await setup_integration(hass, mock_config_entry)
    with pytest.raises(HomeAssistantError) as exc_info:
        await hass.services.async_call(
            DOMAIN,
            "move_to_bucket",
            {"item": "Bread", "bucket": "Doing"},
            target={ATTR_ENTITY_ID: GROCERIES},
            blocking=True,
        )
    assert exc_info.value.translation_key == "command_failed"
