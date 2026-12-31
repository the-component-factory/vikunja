"""Data update coordinator for the Vikunja integration."""

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

from aiovikunja import (
    Notification,
    Project,
    Task,
    VikunjaAuthenticationError,
    VikunjaClient,
    VikunjaError,
    VikunjaNotFoundError,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import DOMAIN, LOGGER

if TYPE_CHECKING:
    from .webhook import VikunjaWebhooks

# The todo lists show the tasks that were done in this period, so that the
# user can mark them as not done again.
COMPLETED_TASKS_PERIOD = timedelta(days=7)

type VikunjaConfigEntry = ConfigEntry[VikunjaData]


@dataclass(frozen=True)
class VikunjaData:
    """The runtime data of a config entry."""

    coordinator: VikunjaCoordinator
    notifications: VikunjaNotificationCoordinator
    webhooks: VikunjaWebhooks


@dataclass(frozen=True)
class ProjectData:
    """A project with its open tasks and its recently done tasks.

    The tasks are in the order of the list view of the project, with the done
    tasks last. A saved filter or the favorites have the tasks of their list
    view.
    """

    project: Project
    tasks: dict[int, Task]
    # The position of each task in the list view. Vikunja keeps the order of
    # tasks for each view, and the list view shows only the open tasks.
    positions: dict[int, float]


class VikunjaCoordinator(DataUpdateCoordinator[dict[int, ProjectData]]):
    """Poll the projects and the tasks of the Vikunja user."""

    config_entry: VikunjaConfigEntry
    version: str

    def __init__(
        self, hass: HomeAssistant, entry: VikunjaConfigEntry, client: VikunjaClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=1),
        )
        self.client = client

    async def _async_setup(self) -> None:
        try:
            self.version = (await self.client.get_info()).version
        except VikunjaError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="update_failed"
            ) from err

    async def _async_update_data(self) -> dict[int, ProjectData]:
        try:
            projects = await self.client.get_projects()
            tasks = await self.client.get_tasks(
                done=False, done_since=dt_util.utcnow() - COMPLETED_TASKS_PERIOD
            )
            view_tasks = {
                project.id: await self._async_get_view_tasks(project)
                for project in projects
            }
        except VikunjaAuthenticationError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except VikunjaError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="update_failed"
            ) from err
        project_tasks: dict[int, list[Task]] = {project.id: [] for project in projects}
        for task in tasks:
            # The tasks of archived projects have no project here.
            if task.project_id in project_tasks:
                project_tasks[task.project_id].append(task)
        data = {}
        for project in projects:
            if (project_view_tasks := view_tasks[project.id]) is None:
                continue
            positions = {task.id: task.position for task in project_view_tasks}
            if project.is_pseudo_project:
                # A saved filter or the favorites show the tasks of other
                # projects, which only the view of the filter has.
                ordered = project_view_tasks
            else:
                ordered = sorted(
                    project_tasks[project.id],
                    key=lambda task: (
                        task.done,
                        positions.get(task.id, float("inf")),
                        task.id,
                    ),
                )
            data[project.id] = ProjectData(
                project=project,
                tasks={task.id: task for task in ordered},
                positions=positions,
            )
        return data

    async def _async_get_view_tasks(self, project: Project) -> list[Task] | None:
        """Return the tasks of the list view of a project, in view order.

        Return None if the project is gone.
        """
        if (view := project.list_view) is None:
            return []
        try:
            return await self.client.get_view_tasks(project.id, view.id)
        except VikunjaNotFoundError:
            # The project was deleted after the project list was fetched.
            return None


class VikunjaNotificationCoordinator(DataUpdateCoordinator[list[Notification]]):
    """Poll the notifications of the Vikunja user.

    A separate coordinator keeps the todo lists working for an API token
    without the notifications permission. Vikunja answers 401 for a missing
    permission, so a rejected request only makes the sensor unavailable. The
    todo coordinator starts the reauthentication for a token that is not valid.
    """

    config_entry: VikunjaConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: VikunjaConfigEntry, client: VikunjaClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_notifications",
            update_interval=timedelta(minutes=1),
        )
        self.client = client

    async def _async_update_data(self) -> list[Notification]:
        try:
            return await self.client.get_notifications()
        except VikunjaError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="update_failed"
            ) from err
