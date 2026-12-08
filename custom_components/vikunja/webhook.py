"""Webhooks of Vikunja, which refresh the data at once after a change."""

import asyncio
import secrets

from aiohttp.hdrs import METH_POST
from aiohttp.web import Request, Response
from aiovikunja import SIGNATURE_HEADER, VikunjaError, verify_webhook_signature
from homeassistant.components import cloud, webhook
from homeassistant.const import CONF_WEBHOOK_ID
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.network import NoURLAvailableError

from .const import DOMAIN, LOGGER
from .coordinator import VikunjaConfigEntry, VikunjaCoordinator

# The events that change the todo lists and the calendars.
EVENTS = [
    "task.created",
    "task.updated",
    "task.deleted",
    "project.updated",
    "project.deleted",
]


class VikunjaWebhooks:
    """Keep a Vikunja webhook on each top-level project.

    A webhook of a project also sends the events of its child projects. The
    coordinator keeps polling, because Vikunja does not send webhooks to
    private IP addresses by default.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: VikunjaConfigEntry,
        coordinator: VikunjaCoordinator,
    ) -> None:
        """Initialize the webhooks."""
        self._hass = hass
        self._entry = entry
        self._coordinator = coordinator
        self._webhook_id: str = entry.data[CONF_WEBHOOK_ID]
        # Vikunja never sends a secret back, so a new secret for each setup
        # is enough.
        self._secret = secrets.token_hex(32)
        self._url: str | None = None
        # The Vikunja webhook ID for each project ID.
        self._webhooks: dict[int, int] = {}
        self._lock = asyncio.Lock()

    async def async_setup(self) -> None:
        """Receive webhooks and add them to the projects in Vikunja."""
        webhook.async_register(
            self._hass,
            DOMAIN,
            self._entry.title,
            self._webhook_id,
            self._async_handle_webhook,
            allowed_methods=[METH_POST],
        )
        self._entry.async_on_unload(
            lambda: webhook.async_unregister(self._hass, self._webhook_id)
        )
        try:
            self._url = await self._async_get_url()
        except NoURLAvailableError:
            LOGGER.warning(
                "Home Assistant has no URL for Vikunja webhooks. Changes in"
                " Vikunja show after the next poll"
            )
            return
        self._entry.async_on_unload(self._async_unload)
        self._entry.async_on_unload(
            self._coordinator.async_add_listener(self._async_projects_updated)
        )
        await self._async_sync()

    async def _async_get_url(self) -> str:
        if cloud.async_active_subscription(self._hass):
            try:
                return await cloud.async_get_or_create_cloudhook(
                    self._hass, self._webhook_id
                )
            except cloud.CloudNotAvailable:
                LOGGER.debug("Home Assistant Cloud is not connected")
        return webhook.async_generate_url(self._hass, self._webhook_id)

    async def _async_handle_webhook(
        self, hass: HomeAssistant, webhook_id: str, request: Request
    ) -> Response | None:
        body = await request.read()
        if not verify_webhook_signature(
            self._secret, body, request.headers.get(SIGNATURE_HEADER, "")
        ):
            LOGGER.debug("Ignoring a webhook request with a wrong signature")
            return Response(status=401)
        await self._coordinator.async_request_refresh()
        return None

    @callback
    def _async_projects_updated(self) -> None:
        self._entry.async_create_background_task(
            self._hass, self._async_sync(), "vikunja_webhooks_sync"
        )

    async def _async_sync(self) -> None:
        """Add a webhook to each new top-level project."""
        async with self._lock:
            if self._url is None:
                return
            projects = self._coordinator.data
            top_level = {
                project_id
                for project_id, project_data in projects.items()
                if project_data.project.parent_project_id not in projects
            }
            # Vikunja deletes the webhooks of a deleted project.
            for project_id in set(self._webhooks) - top_level:
                del self._webhooks[project_id]
            try:
                for project_id in top_level - set(self._webhooks):
                    self._webhooks[project_id] = await self._async_create_webhook(
                        project_id, self._url
                    )
            except VikunjaError as err:
                LOGGER.warning(
                    "Unable to add a webhook in Vikunja: %s. Make sure that the"
                    " API token has the projects_webhooks permissions. Changes"
                    " in Vikunja show after the next poll",
                    err,
                )
                await self._async_delete_webhooks()

    async def _async_create_webhook(self, project_id: int, url: str) -> int:
        client = self._coordinator.client
        # Delete the webhooks that an earlier setup could not delete.
        for old in await client.get_project_webhooks(project_id):
            if old.target_url == url:
                await client.delete_project_webhook(project_id, old.id)
        created = await client.create_project_webhook(
            project_id, url, EVENTS, secret=self._secret
        )
        return created.id

    async def _async_unload(self) -> None:
        async with self._lock:
            await self._async_delete_webhooks()

    async def _async_delete_webhooks(self) -> None:
        self._url = None
        client = self._coordinator.client
        while self._webhooks:
            project_id, webhook_id = self._webhooks.popitem()
            try:
                await client.delete_project_webhook(project_id, webhook_id)
            except VikunjaError as err:
                LOGGER.debug("Unable to delete a webhook in Vikunja: %s", err)
