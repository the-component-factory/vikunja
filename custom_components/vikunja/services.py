"""Actions for the Vikunja integration."""

from enum import StrEnum

from aiovikunja import RepeatMode, TaskPriority
from homeassistant.components.todo import DOMAIN as TODO_DOMAIN
from homeassistant.core import HomeAssistant, SupportsResponse, callback
from homeassistant.helpers import config_validation as cv, service
from homeassistant.util import dt as dt_util
import probatio

from .const import DOMAIN


class VikunjaService(StrEnum):
    """Action names for Vikunja."""

    ADD_COMMENT = "add_comment"
    CREATE_TASK = "create_task"
    GET_TASKS = "get_tasks"
    MOVE_TO_BUCKET = "move_to_bucket"
    UPDATE_TASK = "update_task"


class VikunjaServiceArgument(StrEnum):
    """Action field names for Vikunja."""

    ASSIGNEES = "assignees"
    BUCKET = "bucket"
    COMMENT = "comment"
    DESCRIPTION = "description"
    DUE_DATE = "due_date"
    DUE_DATETIME = "due_datetime"
    ITEM = "item"
    LABELS = "labels"
    PRIORITY = "priority"
    REMINDERS = "reminders"
    REPEAT_INTERVAL = "repeat_interval"
    REPEAT_MODE = "repeat_mode"


PRIORITIES = {
    "low": TaskPriority.LOW,
    "medium": TaskPriority.MEDIUM,
    "high": TaskPriority.HIGH,
    "urgent": TaskPriority.URGENT,
    "do_now": TaskPriority.DO_NOW,
}

REPEAT_MODES = {
    "from_due_date": RepeatMode.DEFAULT,
    "monthly": RepeatMode.MONTHLY,
    "from_completion": RepeatMode.FROM_CURRENT_DATE,
}

ITEM_FIELD = {
    probatio.Required(VikunjaServiceArgument.ITEM): probatio.All(
        cv.string, str.strip, probatio.NonEmpty()
    ),
}

# The fields of a task that the todo actions do not have. In update_task, an
# empty list removes all labels or reminders.
TASK_FIELDS = {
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
    probatio.Optional(VikunjaServiceArgument.ASSIGNEES): probatio.All(
        probatio.EnsureList(),
        [probatio.All(cv.string, str.strip, probatio.NonEmpty())],
    ),
    # Zero stops the repeats.
    probatio.Optional(VikunjaServiceArgument.REPEAT_INTERVAL): cv.positive_time_period,
    probatio.Optional(VikunjaServiceArgument.REPEAT_MODE): probatio.All(
        probatio.In(REPEAT_MODES), REPEAT_MODES.get
    ),
}

SERVICE_ADD_COMMENT_SCHEMA = cv.make_entity_service_schema(
    {
        **ITEM_FIELD,
        probatio.Required(VikunjaServiceArgument.COMMENT): probatio.All(
            cv.string, str.strip, probatio.NonEmpty()
        ),
    }
)

SERVICE_MOVE_TO_BUCKET_SCHEMA = cv.make_entity_service_schema(
    {
        **ITEM_FIELD,
        probatio.Required(VikunjaServiceArgument.BUCKET): probatio.All(
            cv.string, str.strip, probatio.NonEmpty()
        ),
    }
)

SERVICE_CREATE_TASK_SCHEMA = probatio.All(
    cv.make_entity_service_schema(
        {
            **ITEM_FIELD,
            probatio.Optional(VikunjaServiceArgument.DESCRIPTION): cv.string,
            probatio.Optional(VikunjaServiceArgument.DUE_DATE): cv.date,
            probatio.Optional(VikunjaServiceArgument.DUE_DATETIME): probatio.All(
                cv.datetime, dt_util.as_local
            ),
            **TASK_FIELDS,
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
            **ITEM_FIELD,
            **TASK_FIELDS,
        }
    ),
    cv.has_at_least_one_key(
        VikunjaServiceArgument.ASSIGNEES.value,
        VikunjaServiceArgument.PRIORITY.value,
        VikunjaServiceArgument.LABELS.value,
        VikunjaServiceArgument.REMINDERS.value,
        VikunjaServiceArgument.REPEAT_INTERVAL.value,
        VikunjaServiceArgument.REPEAT_MODE.value,
    ),
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the Vikunja actions."""
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        VikunjaService.ADD_COMMENT,
        entity_domain=TODO_DOMAIN,
        schema=SERVICE_ADD_COMMENT_SCHEMA,
        func="async_add_comment",
    )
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
        VikunjaService.MOVE_TO_BUCKET,
        entity_domain=TODO_DOMAIN,
        schema=SERVICE_MOVE_TO_BUCKET_SCHEMA,
        func="async_move_to_bucket",
    )
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        VikunjaService.UPDATE_TASK,
        entity_domain=TODO_DOMAIN,
        schema=SERVICE_UPDATE_TASK_SCHEMA,
        func="async_update_task",
    )
