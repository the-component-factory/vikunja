"""Sensor platform for the Vikunja integration."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime

from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import (
    VikunjaConfigEntry,
    VikunjaCoordinator,
    VikunjaNotificationCoordinator,
)
from .entity import VikunjaEntity, task_due

PARALLEL_UPDATES = 0


def _is_overdue(due: date | datetime, now: datetime) -> bool:
    # A due date without a time is overdue only after that day.
    if isinstance(due, datetime):
        return due < now
    return due < now.date()


def _is_due_today(due: date | datetime, now: datetime) -> bool:
    if isinstance(due, datetime):
        due = due.date()
    return due == now.date()


@dataclass(frozen=True, kw_only=True)
class VikunjaSensorEntityDescription(SensorEntityDescription):
    """Describes a sensor that counts the open tasks with a due date."""

    is_counted: Callable[[date | datetime, datetime], bool]


SENSORS = (
    VikunjaSensorEntityDescription(
        key="overdue_tasks",
        translation_key="overdue_tasks",
        state_class=SensorStateClass.MEASUREMENT,
        is_counted=_is_overdue,
    ),
    VikunjaSensorEntityDescription(
        key="tasks_due_today",
        translation_key="tasks_due_today",
        state_class=SensorStateClass.MEASUREMENT,
        is_counted=_is_due_today,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VikunjaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Vikunja sensors."""
    coordinator = entry.runtime_data.coordinator
    async_add_entities(
        [
            *(
                VikunjaTaskCountSensor(coordinator, description)
                for description in SENSORS
            ),
            VikunjaNotificationSensor(entry.runtime_data.notifications),
        ]
    )


class VikunjaTaskCountSensor(VikunjaEntity, SensorEntity):
    """Counts the open tasks of all projects by their due date."""

    entity_description: VikunjaSensorEntityDescription

    def __init__(
        self,
        coordinator: VikunjaCoordinator,
        description: VikunjaSensorEntityDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> int:
        """Return the number of open tasks."""
        now = dt_util.now()
        return sum(
            1
            for project_data in self.coordinator.data.values()
            # Saved filters show tasks of other projects again.
            if not project_data.project.is_pseudo_project
            for task in project_data.tasks.values()
            if not task.done
            and (due := task_due(task)) is not None
            and self.entity_description.is_counted(due, now)
        )


class VikunjaNotificationSensor(
    CoordinatorEntity[VikunjaNotificationCoordinator], SensorEntity
):
    """Counts the notifications that the user did not read."""

    _attr_has_entity_name = True
    _attr_translation_key = "unread_notifications"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: VikunjaNotificationCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_unread_notifications"
        # The other entities of the account set the details of the device.
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry_id)})

    @property
    def native_value(self) -> int:
        """Return the number of unread notifications."""
        return sum(
            1 for notification in self.coordinator.data if notification.read_at is None
        )
