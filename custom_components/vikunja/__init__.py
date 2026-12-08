"""The Vikunja integration."""

from collections.abc import Mapping
from contextlib import suppress
from typing import Any

from aiovikunja import VikunjaClient
from homeassistant.components import cloud
from homeassistant.components.webhook import async_generate_id
from homeassistant.const import (
    CONF_API_TOKEN,
    CONF_URL,
    CONF_VERIFY_SSL,
    CONF_WEBHOOK_ID,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .coordinator import (
    VikunjaConfigEntry,
    VikunjaCoordinator,
    VikunjaData,
    VikunjaNotificationCoordinator,
)
from .services import async_setup_services
from .webhook import VikunjaWebhooks

PLATFORMS = [Platform.CALENDAR, Platform.EVENT, Platform.SENSOR, Platform.TODO]

CONFIG_SCHEMA = cv.empty_config_schema(DOMAIN)


def create_client(hass: HomeAssistant, data: Mapping[str, Any]) -> VikunjaClient:
    """Create a Vikunja client from config entry data."""
    return VikunjaClient(
        data[CONF_URL],
        data[CONF_API_TOKEN],
        session=async_get_clientsession(hass, verify_ssl=data[CONF_VERIFY_SSL]),
    )


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the Vikunja actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: VikunjaConfigEntry) -> bool:
    """Set up Vikunja from a config entry."""
    client = create_client(hass, entry.data)
    coordinator = VikunjaCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    notifications = VikunjaNotificationCoordinator(hass, entry, client)
    # An error leaves the notification sensor unavailable, but does not stop
    # the setup.
    await notifications.async_refresh()
    webhooks = VikunjaWebhooks(hass, entry, coordinator)
    entry.runtime_data = VikunjaData(coordinator, notifications, webhooks)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await webhooks.async_setup()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: VikunjaConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: VikunjaConfigEntry) -> None:
    """Delete the cloud webhook of a removed config entry."""
    if cloud.async_active_subscription(hass):
        # The cloud is not connected, or the entry has no cloud webhook.
        with suppress(cloud.CloudNotAvailable, ValueError):
            await cloud.async_delete_cloudhook(hass, entry.data[CONF_WEBHOOK_ID])


async def async_migrate_entry(hass: HomeAssistant, entry: VikunjaConfigEntry) -> bool:
    """Migrate an old config entry."""
    if entry.minor_version < 2:
        hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, CONF_WEBHOOK_ID: async_generate_id()},
            minor_version=2,
        )
    return True
