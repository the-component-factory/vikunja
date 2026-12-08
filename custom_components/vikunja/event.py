"""Event platform for the Vikunja integration."""

from aiovikunja import Task
from homeassistant.components.event import EventEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import VikunjaConfigEntry
from .entity import VikunjaProjectEntity, async_setup_project_entities, task_due
from .webhook import TASK_EVENT_TYPES, push_signal, task_event_signal

PARALLEL_UPDATES = 0

EVENT_TYPES = [*TASK_EVENT_TYPES.values(), "completed"]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VikunjaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up a task event entity for each project once push works."""

    @callback
    def _async_setup_entities() -> None:
        async_setup_project_entities(
            hass, entry, async_add_entities, Platform.EVENT, VikunjaTaskEventEntity
        )

    # The platform loads before the webhooks start, so push is not known yet.
    entry.async_on_unload(
        async_dispatcher_connect(
            hass, push_signal(entry.entry_id), _async_setup_entities
        )
    )


class VikunjaTaskEventEntity(VikunjaProjectEntity, EventEntity):
    """The task events of a Vikunja project, which the webhooks send."""

    _attr_translation_key = "task"
    _attr_event_types = EVENT_TYPES

    async def async_added_to_hass(self) -> None:
        """Listen to the task events."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                task_event_signal(self.coordinator.config_entry.entry_id),
                self._async_handle_task_event,
            )
        )

    @callback
    def _async_handle_task_event(
        self, project_id: int, event_type: str, task: Task
    ) -> None:
        if project_id != self.project_id:
            return
        due = task_due(task)
        self._trigger_event(
            event_type,
            {
                "task_id": task.id,
                "identifier": task.identifier,
                "title": task.title,
                "done": task.done,
                "due": due.isoformat() if due else None,
            },
        )
        self.async_write_ha_state()
