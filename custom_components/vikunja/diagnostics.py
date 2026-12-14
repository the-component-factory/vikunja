"""Diagnostics support for the Vikunja integration."""

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_API_TOKEN, CONF_URL, CONF_WEBHOOK_ID
from homeassistant.core import HomeAssistant

from .const import CONF_USER_ID
from .coordinator import VikunjaConfigEntry

TO_REDACT = {
    CONF_API_TOKEN,
    CONF_URL,
    CONF_USER_ID,
    CONF_WEBHOOK_ID,
    "description",
    "name",
    "title",
    "username",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: VikunjaConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data.coordinator
    return {
        "entry_data": async_redact_data(entry.data, TO_REDACT),
        "version": coordinator.version,
        "webhooks": entry.runtime_data.webhooks.diagnostics,
        "projects": [
            async_redact_data(
                {
                    "project": data.project.to_dict(),
                    "tasks": [task.to_dict() for task in data.tasks.values()],
                },
                TO_REDACT,
            )
            for data in coordinator.data.values()
        ],
    }
