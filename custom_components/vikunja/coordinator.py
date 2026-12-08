"""Data update coordinator for the Vikunja integration."""

from dataclasses import dataclass
from datetime import timedelta

from aiovikunja import (
    Project,
    Task,
    VikunjaAuthenticationError,
    VikunjaClient,
    VikunjaError,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import DOMAIN, LOGGER

# The todo lists show the tasks that were done in this period, so that the
# user can mark them as not done again.
COMPLETED_TASKS_PERIOD = timedelta(days=7)

type VikunjaConfigEntry = ConfigEntry[VikunjaCoordinator]


@dataclass(frozen=True)
class ProjectData:
    """A project with its open tasks and its recently done tasks."""

    project: Project
    tasks: dict[int, Task]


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
        except VikunjaAuthenticationError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except VikunjaError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="update_failed"
            ) from err
        # Saved filters and the favorites show tasks of other projects.
        data = {
            project.id: ProjectData(project=project, tasks={})
            for project in projects
            if not project.is_pseudo_project
        }
        for task in tasks:
            # The tasks of archived projects have no project here.
            if project_data := data.get(task.project_id):
                project_data.tasks[task.id] = task
        return data
