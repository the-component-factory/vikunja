"""Calendar platform for the Vikunja integration."""

from datetime import date, datetime, timedelta

from aiovikunja import Task, html_to_markdown
from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import VikunjaConfigEntry
from .entity import VikunjaProjectEntity, async_setup_project_entities, task_due

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VikunjaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up a calendar for each Vikunja project."""
    async_setup_project_entities(
        hass, entry, async_add_entities, Platform.CALENDAR, VikunjaCalendarEntity
    )


def _calendar_event(task: Task) -> CalendarEvent | None:
    """Return the event of a task, or None for a task without dates.

    A task with a start and an end date spans that period. Otherwise the event
    is at the due time, or all day on a due date without a time.
    """
    if task.start_date and task.end_date and task.start_date <= task.end_date:
        start: date | datetime = dt_util.as_local(task.start_date)
        end: date | datetime = dt_util.as_local(task.end_date)
    elif (due := task_due(task)) is not None:
        start = due
        end = due if isinstance(due, datetime) else due + timedelta(days=1)
    else:
        return None
    return CalendarEvent(
        start=start,
        end=end,
        summary=task.title,
        description=html_to_markdown(task.description) or None,
        uid=str(task.id),
    )


class VikunjaCalendarEntity(VikunjaProjectEntity, CalendarEntity):
    """The tasks with dates of a Vikunja project."""

    def _events(self) -> list[CalendarEvent]:
        if (project_data := self.project_data) is None:
            return []
        events = [_calendar_event(task) for task in project_data.tasks.values()]
        return sorted(
            (event for event in events if event is not None),
            key=lambda event: event.start_datetime_local,
        )

    @property
    def event(self) -> CalendarEvent | None:
        """Return the current or next event."""
        now = dt_util.now()
        return next(
            (event for event in self._events() if event.end_datetime_local >= now),
            None,
        )

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Return the events in a period."""
        return [
            event
            for event in self._events()
            if event.start_datetime_local < end_date
            and event.end_datetime_local >= start_date
        ]
