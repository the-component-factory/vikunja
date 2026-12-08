"""Webhooks of Vikunja, which refresh the data at once after a change."""

import asyncio
from contextlib import suppress
import secrets
from typing import Any

from aiohttp.hdrs import METH_POST
from aiohttp.web import Request, Response
from aiovikunja import (
    SIGNATURE_HEADER,
    Task,
    VikunjaError,
    WebhookEvent,
    verify_webhook_signature,
)
from homeassistant.components import cloud, webhook
from homeassistant.const import CONF_WEBHOOK_ID, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import DOMAIN, LOGGER
from .coordinator import VikunjaConfigEntry, VikunjaCoordinator

# The event type of the event entities for each Vikunja task event. An
# update that marks an open task as done is a "completed" event.
TASK_EVENT_TYPES = {
    "task.created": "created",
    "task.updated": "updated",
    "task.deleted": "deleted",
    "task.restored": "restored",
    "task.reminder.fired": "reminder",
    "task.overdue": "overdue",
}

# The events that change the todo lists and the calendars, and the events of
# the event entities.
EVENTS = [*TASK_EVENT_TYPES, "project.updated", "project.deleted"]


def task_event_signal(entry_id: str) -> str:
    """Return the dispatcher signal for the task events of a config entry."""
    return f"{DOMAIN}_{entry_id}_task_event"


# The time that Vikunja gets to deliver a test webhook.
TEST_TIMEOUT = 10


def push_signal(entry_id: str) -> str:
    """Return the dispatcher signal for the first webhook of a config entry."""
    return f"{DOMAIN}_{entry_id}_push"


class VikunjaWebhooks:
    """Keep a Vikunja webhook on each top-level project.

    A webhook of a project also sends the events of its child projects. The
    webhooks use the first URL that works, in this order: the internal URL,
    the external URL and the cloud webhook URL. When no URL works, the
    integration deletes the webhooks and only polls. The coordinator always
    polls, because Vikunja does not send webhooks to private IP addresses by
    default.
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
        self._received = asyncio.Event()
        self._setup_task: asyncio.Task[None] | None = None
        # The kind of URL of the webhooks, for the diagnostics.
        self._url_kind: str | None = None
        # True or False if Vikunja delivered the test webhook, or None
        # without a test.
        self._delivered: bool | None = None
        # True after the first webhook with a valid signature.
        self.push = False

    @property
    def diagnostics(self) -> dict[str, Any]:
        """Return the state of the webhooks, without the URL."""
        return {
            "url_kind": self._url_kind,
            "delivered": self._delivered,
            "push": self.push,
            "projects": len(self._webhooks),
        }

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
        self._entry.async_on_unload(self._async_unload)
        # A test of a URL takes up to TEST_TIMEOUT seconds, so do not delay
        # the setup.
        self._setup_task = self._entry.async_create_background_task(
            self._hass, self._async_add_webhooks(), "vikunja_webhooks_setup"
        )

    def _local_urls(self) -> list[tuple[str, str]]:
        """Return the internal and the external URL, without the cloud."""
        urls: dict[str, str] = {}
        for kind, prefer_external in (("internal", False), ("external", True)):
            with suppress(NoURLAvailableError):
                url = get_url(
                    self._hass, allow_cloud=False, prefer_external=prefer_external
                ) + webhook.async_generate_path(self._webhook_id)
                urls.setdefault(url, kind)
        return list(urls.items())

    @callback
    def _async_fall_back_to_polling(self, reason: str) -> None:
        """Log why push does not work, and remove the event entities."""
        self.push = False
        LOGGER.warning(
            "%s. Changes in Vikunja show in Home Assistant after the next poll."
            " See https://github.com/the-component-factory/vikunja#webhooks",
            reason,
        )
        # The event entities need push. Remove those of an earlier setup.
        entity_registry = er.async_get(self._hass)
        for entity in er.async_entries_for_config_entry(
            entity_registry, self._entry.entry_id
        ):
            if entity.domain == Platform.EVENT:
                entity_registry.async_remove(entity.entity_id)

    async def _async_add_webhooks(self) -> None:
        """Add the webhooks with the first URL that Vikunja can reach."""
        urls = self._local_urls()
        use_cloud = cloud.async_active_subscription(self._hass)
        if not urls and not use_cloud:
            self._async_fall_back_to_polling(
                "Home Assistant has no URL for Vikunja webhooks"
            )
            return
        for index, (url, kind) in enumerate(urls):
            last = index == len(urls) - 1 and not use_cloud
            if await self._async_try_url(url, kind, last=last):
                break
        else:
            try:
                url = await cloud.async_get_or_create_cloudhook(
                    self._hass, self._webhook_id
                )
            except cloud.CloudNotAvailable:
                self._async_fall_back_to_polling(
                    "Vikunja cannot reach Home Assistant, and Home Assistant"
                    " Cloud is not connected"
                )
                return
            await self._async_try_url(url, "cloud", last=True)
        self._entry.async_on_unload(
            self._coordinator.async_add_listener(self._async_projects_updated)
        )

    async def _async_try_url(self, url: str, kind: str, *, last: bool) -> bool:
        """Add the webhooks with a URL. Return False to try the next URL."""
        self._url = url
        self._url_kind = kind
        # When Vikunja refuses webhooks, another URL does not help.
        if not await self._async_sync():
            return True
        self._delivered = await self._async_test()
        # Without a test, the last URL is the best guess. Push starts with
        # its first webhook.
        if self._delivered or (last and self._delivered is None):
            return True
        LOGGER.debug("Vikunja did not deliver a test webhook to %s", url)
        async with self._lock:
            await self._async_delete_webhooks()
        if last:
            self._async_fall_back_to_polling(
                "Vikunja did not deliver a test webhook to Home Assistant"
            )
        return last

    async def _async_test(self) -> bool | None:
        """Return if Vikunja delivers a webhook, or None without a test."""
        if not self._webhooks:
            return None
        self._received.clear()
        try:
            # Vikunja has no test endpoint, but it sends a project.updated
            # event for a project that is saved without changes.
            await self._coordinator.client.touch_project(next(iter(self._webhooks)))
        except VikunjaError as err:
            LOGGER.warning(
                "Unable to test a webhook of Vikunja: %s. Make sure that the"
                " API token has the projects update permission",
                err,
            )
            return None
        try:
            async with asyncio.timeout(TEST_TIMEOUT):
                await self._received.wait()
        except TimeoutError:
            return False
        return True

    async def _async_handle_webhook(
        self, hass: HomeAssistant, webhook_id: str, request: Request
    ) -> Response | None:
        # A cloudhook request is a MockRequest, which has no read().
        body = await request.content.read()
        if not verify_webhook_signature(
            self._secret, body, request.headers.get(SIGNATURE_HEADER, "")
        ):
            LOGGER.debug("Ignoring a webhook request with a wrong signature")
            return Response(status=401)
        self._received.set()
        if not self.push:
            self.push = True
            async_dispatcher_send(hass, push_signal(self._entry.entry_id))
        self._async_dispatch_task_event(body)
        await self._coordinator.async_request_refresh()
        return None

    @callback
    def _async_dispatch_task_event(self, body: bytes) -> None:
        """Send a task event to the event entity of the project of the task."""
        try:
            event = WebhookEvent.from_json(body)
            if (event_type := TASK_EVENT_TYPES.get(event.event_name)) is None:
                return
            task = Task.from_dict(event.data["task"])
        except LookupError, ValueError:
            LOGGER.debug("Ignoring a webhook request without a valid task")
            return
        # Compare with the data before the refresh, which has the old task.
        project_data = self._coordinator.data.get(task.project_id)
        old = project_data.tasks.get(task.id) if project_data else None
        if event_type == "updated" and task.done and old and not old.done:
            event_type = "completed"
        async_dispatcher_send(
            self._hass,
            task_event_signal(self._entry.entry_id),
            task.project_id,
            event_type,
            task,
        )

    @callback
    def _async_projects_updated(self) -> None:
        self._entry.async_create_background_task(
            self._hass, self._async_sync(), "vikunja_webhooks_sync"
        )

    async def _async_sync(self) -> bool:
        """Add a webhook to each new top-level project. Return False on errors."""
        async with self._lock:
            if self._url is None:
                return False
            projects = self._coordinator.data
            top_level = {
                project_id
                for project_id, project_data in projects.items()
                if not project_data.project.is_pseudo_project
                and project_data.project.parent_project_id not in projects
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
                await self._async_delete_webhooks()
                self._async_fall_back_to_polling(
                    f"Unable to add a webhook in Vikunja: {err}. Make sure that"
                    " the API token has the projects_webhooks permissions"
                )
                return False
            return True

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
        if self._setup_task is not None:
            self._setup_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._setup_task
        async with self._lock:
            await self._async_delete_webhooks()

    async def _async_delete_webhooks(self) -> None:
        self._url = None
        self._url_kind = None
        client = self._coordinator.client
        while self._webhooks:
            project_id, webhook_id = self._webhooks.popitem()
            try:
                await client.delete_project_webhook(project_id, webhook_id)
            except VikunjaError as err:
                LOGGER.debug("Unable to delete a webhook in Vikunja: %s", err)
