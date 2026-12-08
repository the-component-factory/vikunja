"""Base entity for the Vikunja integration."""

from collections.abc import Callable
from datetime import date, datetime, time

from aiovikunja import Task
from homeassistant.const import CONF_URL, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import ProjectData, VikunjaConfigEntry, VikunjaCoordinator


def task_due(task: Task) -> date | datetime | None:
    """Return the due date of a task for Home Assistant.

    Vikunja always stores a time. A due time of midnight in the time zone of
    Home Assistant means a due date without a time.
    """
    if task.due_date is None:
        return None
    due = dt_util.as_local(task.due_date)
    return due.date() if due.time() == time.min else due


class VikunjaEntity(CoordinatorEntity[VikunjaCoordinator]):
    """Base class for the entities of a Vikunja account."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: VikunjaCoordinator, key: str) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Vikunja",
            model="Vikunja",
            sw_version=coordinator.version,
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=entry.data[CONF_URL],
        )


class VikunjaProjectEntity(VikunjaEntity):
    """Base class for the entities of a Vikunja project."""

    def __init__(self, coordinator: VikunjaCoordinator, project_id: int) -> None:
        """Initialize the entity."""
        super().__init__(coordinator, str(project_id))
        self.project_id = project_id

    @property
    def available(self) -> bool:
        """Return if the project still exists."""
        return super().available and self.project_id in self.coordinator.data

    @property
    def name(self) -> str | None:
        """Return the title of the project, which can change in Vikunja."""
        if project_data := self.project_data:
            return project_data.project.title
        return None

    @property
    def project_data(self) -> ProjectData | None:
        """Return the project and its tasks, or None if the project is gone."""
        return self.coordinator.data.get(self.project_id)


def async_setup_project_entities(  # noqa: PLR0913
    hass: HomeAssistant,
    entry: VikunjaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    platform: Platform,
    entity_factory: Callable[[VikunjaCoordinator, int], Entity],
    *,
    pseudo_projects: bool = False,
) -> None:
    """Add an entity for each new project and remove those of gone projects.

    Give pseudo_projects to also add entities for the saved filters and the
    favorites.
    """
    coordinator = entry.runtime_data.coordinator
    entity_registry = er.async_get(hass)
    known_projects: set[int] = set()

    @callback
    def _async_update_projects() -> None:
        current = {
            project_id
            for project_id, project_data in coordinator.data.items()
            if pseudo_projects or not project_data.project.is_pseudo_project
        }
        async_add_entities(
            entity_factory(coordinator, project_id)
            for project_id in current - known_projects
        )
        for project_id in known_projects - current:
            if entity_id := entity_registry.async_get_entity_id(
                platform, DOMAIN, f"{entry.entry_id}_{project_id}"
            ):
                entity_registry.async_remove(entity_id)
        known_projects.clear()
        known_projects.update(current)

    _async_update_projects()
    entry.async_on_unload(coordinator.async_add_listener(_async_update_projects))
