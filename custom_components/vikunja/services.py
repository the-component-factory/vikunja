"""Actions for the Vikunja integration."""

from enum import StrEnum

from aiovikunja import TaskPriority
from homeassistant.components.todo import DOMAIN as TODO_DOMAIN
from homeassistant.core import HomeAssistant, SupportsResponse, callback
from homeassistant.helpers import config_validation as cv, service
from homeassistant.util import dt as dt_util
import probatio

from .const import DOMAIN


class VikunjaService(StrEnum):
    """Action names for Vikunja."""

    CREATE_TASK = "create_task"
    GET_TASKS = "get_tasks"
    UPDATE_TASK = "update_task"


class VikunjaServiceArgument(StrEnum):
    """Action field names for Vikunja."""

    DESCRIPTION = "description"
    DUE_DATE = "due_date"
    DUE_DATETIME = "due_datetime"
    ITEM = "item"
    LABELS = "labels"
    PRIORITY = "priority"
    REMINDERS = "reminders"


PRIORITIES = {
    "low": TaskPriority.LOW,
    "medium": TaskPriority.MEDIUM,
    "high": TaskPriority.HIGH,
    "urgent": TaskPriority.URGENT,
    "do_now": TaskPriority.DO_NOW,
}

SERVICE_CREATE_TASK_SCHEMA = probatio.All(
    cv.make_entity_service_schema(
        {
            probatio.Required(VikunjaServiceArgument.ITEM): probatio.All(
                cv.string, str.strip, probatio.NonEmpty()
            ),
            probatio.Optional(VikunjaServiceArgument.DESCRIPTION): cv.string,
            probatio.Optional(VikunjaServiceArgument.DUE_DATE): cv.date,
            probatio.Optional(VikunjaServiceArgument.DUE_DATETIME): probatio.All(
                cv.datetime, dt_util.as_local
            ),
            probatio.Optional(VikunjaServiceArgument.PRIORITY): probatio.All(
                probatio.In(PRIORITIES), PRIORITIES.get
            ),
            probatio.Optional(VikunjaServiceArgument.LABELS): probatio.All(
                probatio.EnsureList(),
                [probatio.All(cv.string, str.strip, probatio.NonEmpty())],
            ),
            probatio.Optional(VikunjaServiceArgument.REMINDERS): probatio.All(
                probatio.EnsureList(), [probatio.All(cv.datetime, dt_util.as_local)]
            ),
        }
    ),
    probatio.AtMostOne(
        VikunjaServiceArgument.DUE_DATE.value,
        VikunjaServiceArgument.DUE_DATETIME.value,
    ),
)

SERVICE_UPDATE_TASK_SCHEMA = probatio.All(
    cv.make_entity_service_schema(
        {
            probatio.Required(VikunjaServiceArgument.ITEM): probatio.All(
                cv.string, str.strip, probatio.NonEmpty()
            ),
            probatio.Optional(VikunjaServiceArgument.PRIORITY): probatio.All(
                probatio.In(PRIORITIES), PRIORITIES.get
            ),
            # An empty list removes all labels or reminders.
            probatio.Optional(VikunjaServiceArgument.LABELS): probatio.All(
                probatio.EnsureList(),
                [probatio.All(cv.string, str.strip, probatio.NonEmpty())],
            ),
            probatio.Optional(VikunjaServiceArgument.REMINDERS): probatio.All(
                probatio.EnsureList(), [probatio.All(cv.datetime, dt_util.as_local)]
            ),
        }
    ),
    cv.has_at_least_one_key(
        VikunjaServiceArgument.PRIORITY.value,
        VikunjaServiceArgument.LABELS.value,
        VikunjaServiceArgument.REMINDERS.value,
    ),
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the Vikunja actions."""
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        VikunjaService.CREATE_TASK,
        entity_domain=TODO_DOMAIN,
        schema=SERVICE_CREATE_TASK_SCHEMA,
        func="async_create_task",
    )
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        VikunjaService.GET_TASKS,
        entity_domain=TODO_DOMAIN,
        schema=None,
        func="async_get_tasks",
        supports_response=SupportsResponse.ONLY,
    )
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        VikunjaService.UPDATE_TASK,
        entity_domain=TODO_DOMAIN,
        schema=SERVICE_UPDATE_TASK_SCHEMA,
        func="async_update_task",
    )
