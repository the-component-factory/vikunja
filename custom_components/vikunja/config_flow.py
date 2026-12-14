"""Config flow for the Vikunja integration."""

from collections.abc import Mapping
from typing import Any

from aiovikunja import (
    User,
    VikunjaAuthenticationError,
    VikunjaConnectionError,
    VikunjaError,
)
from homeassistant.components import webhook
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import (
    CONF_API_TOKEN,
    CONF_URL,
    CONF_VERIFY_SSL,
    CONF_WEBHOOK_ID,
)
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import probatio

from . import create_client
from .const import CONF_ADVANCED_SETTINGS, CONF_USER_ID, DOMAIN, LOGGER

ADVANCED_SETTINGS_SECTION = section(
    probatio.Schema({probatio.Required(CONF_VERIFY_SSL, default=True): bool}),
    {"collapsed": True},
)

URL_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.URL))
API_TOKEN_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

STEP_USER_DATA_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_URL): URL_SELECTOR,
        probatio.Required(CONF_API_TOKEN): API_TOKEN_SELECTOR,
        probatio.Required(CONF_ADVANCED_SETTINGS): ADVANCED_SETTINGS_SECTION,
    }
)

STEP_RECONFIGURE_DATA_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_URL): URL_SELECTOR,
        probatio.Required(CONF_ADVANCED_SETTINGS): ADVANCED_SETTINGS_SECTION,
    }
)

STEP_REAUTH_DATA_SCHEMA = probatio.Schema(
    {probatio.Required(CONF_API_TOKEN): API_TOKEN_SELECTOR}
)


class VikunjaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Vikunja."""

    MINOR_VERSION = 2

    async def _async_validate(
        self, data: Mapping[str, Any]
    ) -> tuple[User | None, dict[str, str]]:
        """Check that Vikunja is reachable and accepts the API token.

        The token must be able to read the projects and the tasks, so this
        fetches them too.
        """
        client = create_client(self.hass, data)
        try:
            user = await client.get_user()
            await client.get_projects()
            await client.get_tasks(done=False)
        except VikunjaAuthenticationError:
            return None, {"base": "invalid_auth"}
        except VikunjaConnectionError:
            return None, {"base": "cannot_connect"}
        except VikunjaError:
            LOGGER.exception("Unexpected error")
            return None, {"base": "unknown"}
        return user, {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the user step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {
                CONF_URL: user_input[CONF_URL],
                CONF_API_TOKEN: user_input[CONF_API_TOKEN],
                CONF_VERIFY_SSL: user_input[CONF_ADVANCED_SETTINGS][CONF_VERIFY_SSL],
            }
            # The same token on the same URL is the same account, so this
            # needs no connection to Vikunja.
            self._async_abort_entries_match(
                {CONF_URL: data[CONF_URL], CONF_API_TOKEN: data[CONF_API_TOKEN]}
            )
            user, errors = await self._async_validate(data)
            if user is not None:
                # Vikunja has no unique ID, and user IDs repeat across servers.
                # The URL and the user together identify the account.
                self._async_abort_entries_match(
                    {CONF_URL: data[CONF_URL], CONF_USER_ID: user.id}
                )
                return self.async_create_entry(
                    title=user.name or user.username,
                    data={
                        **data,
                        CONF_USER_ID: user.id,
                        CONF_WEBHOOK_ID: webhook.async_generate_id(),
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                STEP_USER_DATA_SCHEMA, user_input
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle a rejected API token."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new API token."""
        errors: dict[str, str] = {}
        reauth_entry = self._get_reauth_entry()
        if user_input is not None:
            user, errors = await self._async_validate(
                {**reauth_entry.data, **user_input}
            )
            if user is not None:
                if user.id != reauth_entry.data[CONF_USER_ID]:
                    return self.async_abort(reason="wrong_account")
                return self.async_update_reload_and_abort(
                    reauth_entry, data_updates=user_input
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=STEP_REAUTH_DATA_SCHEMA,
            description_placeholders={"name": reauth_entry.title},
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the URL of Vikunja."""
        errors: dict[str, str] = {}
        reconfigure_entry = self._get_reconfigure_entry()
        if user_input is not None:
            data_updates = {
                CONF_URL: user_input[CONF_URL],
                CONF_VERIFY_SSL: user_input[CONF_ADVANCED_SETTINGS][CONF_VERIFY_SSL],
            }
            user, errors = await self._async_validate(
                {**reconfigure_entry.data, **data_updates}
            )
            if user is not None:
                # A token is valid on one server only, so a new URL with the
                # same user ID can only be the same server.
                if user.id != reconfigure_entry.data[CONF_USER_ID]:
                    return self.async_abort(reason="wrong_account")
                return self.async_update_reload_and_abort(
                    reconfigure_entry, data_updates=data_updates
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                STEP_RECONFIGURE_DATA_SCHEMA,
                user_input
                or {
                    CONF_URL: reconfigure_entry.data[CONF_URL],
                    CONF_ADVANCED_SETTINGS: {
                        CONF_VERIFY_SSL: reconfigure_entry.data[CONF_VERIFY_SSL]
                    },
                },
            ),
            description_placeholders={"name": reconfigure_entry.title},
            errors=errors,
        )
