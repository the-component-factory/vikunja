"""Todo platform for the Vikunja integration."""

from datetime import date, datetime, time, timedelta
from typing import Any

from aiovikunja import (
    Label,
    RepeatMode,
    Task,
    TaskChanges,
    TaskPriority,
    VikunjaClient,
    VikunjaError,
    html_to_markdown,
    markdown_to_html,
)
from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import VikunjaConfigEntry, VikunjaCoordinator
from .entity import VikunjaProjectEntity, async_setup_project_entities, task_due
from .services import PRIORITIES, REPEAT_MODES

PARALLEL_UPDATES = 0

# The space after the last task, for a task that moves to the end.
POSITION_STEP = 65536.0

PRIORITY_NAMES: dict[int, str] = {
    priority: name for name, priority in PRIORITIES.items()
}
REPEAT_MODE_NAMES = {mode: name for name, mode in REPEAT_MODES.items()}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VikunjaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up a todo list for each Vikunja project."""
    async_setup_project_entities(
        hass,
        entry,
        async_add_entities,
        Platform.TODO,
        VikunjaTodoListEntity,
        pseudo_projects=True,
    )


def _vikunja_due(due: date | datetime | None) -> datetime | None:
    """Return a due date from Home Assistant as a time for Vikunja."""
    if due is None or isinstance(due, datetime):
        return due
    return datetime.combine(due, time.min, dt_util.get_default_time_zone())


def _todo_item(task: Task) -> TodoItem:
    return TodoItem(
        summary=task.title,
        uid=str(task.id),
        status=TodoItemStatus.COMPLETED if task.done else TodoItemStatus.NEEDS_ACTION,
        due=task_due(task),
        description=html_to_markdown(task.description) or None,
    )


def _task_response(task: Task) -> dict[str, Any]:
    due = task_due(task)
    return {
        "id": task.id,
        "identifier": task.identifier,
        "title": task.title,
        "description": html_to_markdown(task.description) or None,
        "done": task.done,
        "due": due.isoformat() if due else None,
        "priority": PRIORITY_NAMES.get(task.priority),
        "labels": [label.title for label in task.labels],
        "assignees": [user.username for user in task.assignees],
        "reminders": [
            dt_util.as_local(reminder).isoformat() for reminder in task.reminders
        ],
        "repeat_interval": int(task.repeat_after.total_seconds()),
        "repeat_mode": REPEAT_MODE_NAMES[task.repeat_mode] if _repeats(task) else None,
    }


def _repeats(task: Task) -> bool:
    """Return if Vikunja repeats a task when it is done."""
    return bool(task.repeat_after) or task.repeat_mode is RepeatMode.MONTHLY


async def _async_get_user_ids(client: VikunjaClient, usernames: list[str]) -> list[int]:
    """Return the IDs of the users with these usernames."""
    user_ids = []
    for username in usernames:
        # The search also matches names and parts of usernames.
        users = await client.search_users(username)
        user = next(
            (user for user in users if user.username.casefold() == username.casefold()),
            None,
        )
        if user is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="user_not_found",
                translation_placeholders={"username": username},
            )
        user_ids.append(user.id)
    return user_ids


async def _async_get_labels(client: VikunjaClient, titles: list[str]) -> list[Label]:
    """Return the labels with these titles, and create those that do not exist."""
    existing = {label.title.casefold(): label for label in await client.get_labels()}
    labels = []
    for title in titles:
        if (label := existing.get(title.casefold())) is None:
            label = await client.create_label(title)
            existing[title.casefold()] = label
        labels.append(label)
    return labels


class VikunjaTodoListEntity(VikunjaProjectEntity, TodoListEntity):
    """The open and recently done tasks of a Vikunja project."""

    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.SET_DUE_DATE_ON_ITEM
        | TodoListEntityFeature.SET_DUE_DATETIME_ON_ITEM
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
        | TodoListEntityFeature.MOVE_TODO_ITEM
    )

    def __init__(self, coordinator: VikunjaCoordinator, project_id: int) -> None:
        """Initialize the todo list."""
        super().__init__(coordinator, project_id)
        if coordinator.data[project_id].project.is_pseudo_project:
            # A saved filter has no project to add tasks to, and its order
            # comes from its filter.
            self._attr_supported_features &= ~(
                TodoListEntityFeature.CREATE_TODO_ITEM
                | TodoListEntityFeature.MOVE_TODO_ITEM
            )

    @property
    def todo_items(self) -> list[TodoItem] | None:
        """Return the open and recently done tasks of the project."""
        if project_data := self.project_data:
            return [_todo_item(task) for task in project_data.tasks.values()]
        return None

    async def async_create_todo_item(self, item: TodoItem) -> None:
        """Create a task in the project."""
        try:
            await self.coordinator.client.create_task(
                self.project_id,
                item.summary or "",
                description=markdown_to_html(item.description)
                if item.description
                else None,
                due_date=_vikunja_due(item.due),
            )
        except VikunjaError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_failed"
            ) from err
        await self.coordinator.async_request_refresh()

    async def async_create_task(  # noqa: PLR0913
        self,
        *,
        item: str,
        description: str | None = None,
        due_date: date | None = None,
        due_datetime: datetime | None = None,
        priority: TaskPriority | None = None,
        labels: list[str] | None = None,
        reminders: list[datetime] | None = None,
        repeat_interval: timedelta | None = None,
        repeat_mode: RepeatMode | None = None,
        assignees: list[str] | None = None,
    ) -> None:
        """Create a task with the fields that the todo actions do not have."""
        client = self.coordinator.client
        try:
            # Check the users before the task exists.
            user_ids = await _async_get_user_ids(client, assignees or [])
            task = await client.create_task(
                self.project_id,
                item,
                description=markdown_to_html(description) if description else None,
                due_date=_vikunja_due(due_datetime or due_date),
                priority=priority,
                reminders=reminders,
                repeat_after=repeat_interval,
                repeat_mode=repeat_mode,
            )
            if labels:
                for label in await _async_get_labels(client, labels):
                    await client.add_label_to_task(task.id, label.id)
            if user_ids:
                await client.set_task_assignees(task.id, user_ids)
        except VikunjaError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_failed"
            ) from err
        await self.coordinator.async_request_refresh()

    async def async_get_tasks(self) -> ServiceResponse:
        """Return the tasks with the fields that the todo actions do not have."""
        project_data = self.project_data
        tasks = project_data.tasks.values() if project_data else []
        return {"tasks": [_task_response(task) for task in tasks]}

    async def async_update_task(  # noqa: PLR0913
        self,
        *,
        item: str,
        priority: TaskPriority | None = None,
        labels: list[str] | None = None,
        reminders: list[datetime] | None = None,
        repeat_interval: timedelta | None = None,
        repeat_mode: RepeatMode | None = None,
        assignees: list[str] | None = None,
    ) -> None:
        """Change the fields of a task that the todo actions do not have."""
        task = self._find_task(item)
        changes = TaskChanges()
        if priority is not None:
            changes["priority"] = priority
        if reminders is not None:
            changes["reminders"] = reminders
        if repeat_interval is not None:
            changes["repeat_after"] = repeat_interval
        if repeat_mode is not None:
            changes["repeat_mode"] = repeat_mode
        client = self.coordinator.client
        try:
            # Check the users before the task changes.
            user_ids = (
                await _async_get_user_ids(client, assignees)
                if assignees is not None
                else None
            )
            if changes:
                await client.update_task(task.id, **changes)
            if labels is not None:
                await client.set_task_labels(
                    task.id,
                    [label.id for label in await _async_get_labels(client, labels)],
                )
            if user_ids is not None:
                await client.set_task_assignees(task.id, user_ids)
        except VikunjaError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_failed"
            ) from err
        await self.coordinator.async_request_refresh()

    async def async_add_comment(self, *, item: str, comment: str) -> None:
        """Add a comment in Markdown to a task."""
        task = self._find_task(item)
        try:
            await self.coordinator.client.add_task_comment(
                task.id, markdown_to_html(comment)
            )
        except VikunjaError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_failed"
            ) from err

    async def async_move_to_bucket(self, *, item: str, bucket: str) -> None:
        """Move a task to a bucket of the kanban view of its project."""
        task = self._find_task(item)
        # In a saved filter, the task is in the kanban view of its own project.
        project_data = self.coordinator.data.get(task.project_id)
        if project_data is None or (view := project_data.project.kanban_view) is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_kanban_view"
            )
        client = self.coordinator.client
        try:
            buckets = await client.get_buckets(task.project_id, view.id)
            target = next(
                (
                    candidate
                    for candidate in buckets
                    if candidate.title.casefold() == bucket.casefold()
                ),
                None,
            )
            if target is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="bucket_not_found",
                    translation_placeholders={
                        "bucket": bucket,
                        "buckets": ", ".join(candidate.title for candidate in buckets),
                    },
                )
            await client.move_task_to_bucket(
                task.project_id, view.id, target.id, task.id
            )
        except VikunjaError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_failed"
            ) from err
        # A move to the done bucket marks the task as done.
        await self.coordinator.async_request_refresh()

    def _find_task(self, item: str) -> Task:
        """Return the task with this ID or title, like the todo actions do."""
        if project_data := self.project_data:
            for task in project_data.tasks.values():
                if item in (str(task.id), task.title):
                    return task
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="task_not_found",
            translation_placeholders={"item": item},
        )

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Change a task. Home Assistant sends all fields of the item."""
        # The service schema requires the uid of an item in this list.
        assert item.uid is not None  # noqa: S101
        task = self.coordinator.data[self.project_id].tasks[int(item.uid)]
        changes = TaskChanges(
            title=item.summary or "",
            done=item.status == TodoItemStatus.COMPLETED,
        )
        # Send the description and the due date only when they change. The
        # conversion to Markdown and to a date can lose detail of the
        # Vikunja value.
        current = _todo_item(task)
        if item.description != current.description:
            changes["description"] = markdown_to_html(item.description or "")
        if item.due != current.due:
            changes["due_date"] = _vikunja_due(item.due)
        try:
            await self.coordinator.client.update_task(int(item.uid), **changes)
        except VikunjaError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_failed"
            ) from err
        await self.coordinator.async_request_refresh()

    async def async_move_todo_item(
        self, uid: str, previous_uid: str | None = None
    ) -> None:
        """Move a task after another task in the list view of the project."""
        project_data = self.coordinator.data[self.project_id]
        if (view := project_data.project.list_view) is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_list_view"
            )
        positions = project_data.positions
        order = [task_id for task_id in project_data.tasks if task_id in positions]
        task_id = int(uid)
        if task_id in order:
            order.remove(task_id)
        if previous_uid is None:
            index = 0
        elif int(previous_uid) in order:
            index = order.index(int(previous_uid)) + 1
        else:
            # The list view does not show done tasks, so put the task last.
            index = len(order)
        before = positions[order[index - 1]] if index > 0 else 0.0
        after = (
            positions[order[index]] if index < len(order) else before + POSITION_STEP
        )
        try:
            await self.coordinator.client.set_task_position(
                task_id, view.id, (before + after) / 2
            )
        except VikunjaError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_failed"
            ) from err
        await self.coordinator.async_request_refresh()

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        """Delete tasks."""
        try:
            for uid in uids:
                await self.coordinator.client.delete_task(int(uid))
        except VikunjaError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_failed"
            ) from err
        await self.coordinator.async_request_refresh()
