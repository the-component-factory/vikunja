"""Tests for the Vikunja config flow."""

from unittest.mock import AsyncMock, patch

from aiovikunja import (
    User,
    VikunjaAuthenticationError,
    VikunjaConnectionError,
    VikunjaError,
)
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import (
    CONF_API_TOKEN,
    CONF_URL,
    CONF_VERIFY_SSL,
    CONF_WEBHOOK_ID,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.vikunja.const import CONF_ADVANCED_SETTINGS, CONF_USER_ID, DOMAIN

from . import setup_integration
from .conftest import URL, WEBHOOK_ID

USER_INPUT = {
    CONF_URL: URL,
    CONF_API_TOKEN: "tk_my-api-token",
    CONF_ADVANCED_SETTINGS: {CONF_VERIFY_SSL: False},
}
OTHER_TOKEN_INPUT = {**USER_INPUT, CONF_API_TOKEN: "tk_other-api-token"}
OTHER_USER = User(id=2, username="jane", name="")


@pytest.mark.usefixtures("mock_setup_entry", "mock_vikunja_client")
async def test_full_flow(hass: HomeAssistant) -> None:
    """Test the full user flow."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {}

    with patch(
        "custom_components.vikunja.config_flow.webhook.async_generate_id",
        return_value=WEBHOOK_ID,
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], USER_INPUT
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "John"
    assert result["data"] == {
        CONF_URL: URL,
        CONF_API_TOKEN: "tk_my-api-token",
        CONF_VERIFY_SSL: False,
        CONF_USER_ID: 1,
        CONF_WEBHOOK_ID: WEBHOOK_ID,
    }


@pytest.mark.usefixtures("mock_setup_entry")
async def test_title_without_name(
    hass: HomeAssistant, mock_vikunja_client: AsyncMock
) -> None:
    """Test that the username is the title when the user has no name."""
    mock_vikunja_client.get_user.return_value = OTHER_USER
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_ADVANCED_SETTINGS: {}}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "jane"
    assert result["data"][CONF_VERIFY_SSL] is True


@pytest.mark.parametrize(
    ("method", "exception", "error"),
    [
        pytest.param(
            "get_user", VikunjaConnectionError, "cannot_connect", id="cannot_connect"
        ),
        pytest.param(
            "get_user", VikunjaAuthenticationError, "invalid_auth", id="invalid_auth"
        ),
        pytest.param(
            "get_tasks",
            VikunjaAuthenticationError,
            "invalid_auth",
            id="no_task_permission",
        ),
        pytest.param("get_projects", VikunjaError, "unknown", id="unknown"),
    ],
)
@pytest.mark.usefixtures("mock_setup_entry")
async def test_flow_errors(
    hass: HomeAssistant,
    mock_vikunja_client: AsyncMock,
    method: str,
    exception: type[Exception],
    error: str,
) -> None:
    """Test that the flow shows an error and can recover."""
    getattr(mock_vikunja_client, method).side_effect = exception
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    getattr(mock_vikunja_client, method).side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_already_configured(
    hass: HomeAssistant,
    mock_vikunja_client: AsyncMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that the same token on the same URL aborts without a connection."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    mock_vikunja_client.get_user.assert_not_called()


@pytest.mark.usefixtures("mock_vikunja_client")
async def test_already_configured_other_token(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test that the same user on the same URL cannot be added twice."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], OTHER_TOKEN_INPUT
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.usefixtures("mock_setup_entry")
async def test_other_user_same_url(
    hass: HomeAssistant,
    mock_vikunja_client: AsyncMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that another user on the same URL gets an entry."""
    mock_config_entry.add_to_hass(hass)
    mock_vikunja_client.get_user.return_value = OTHER_USER
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], OTHER_TOKEN_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_USER_ID] == 2


async def test_reauth_flow(
    hass: HomeAssistant,
    mock_vikunja_client: AsyncMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test entering a new API token after a rejected one."""
    await setup_integration(hass, mock_config_entry)
    result = await mock_config_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    mock_vikunja_client.get_user.side_effect = VikunjaAuthenticationError
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: "tk_wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

    mock_vikunja_client.get_user.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: "tk_new-api-token"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_config_entry.data[CONF_API_TOKEN] == "tk_new-api-token"


async def test_reauth_wrong_account(
    hass: HomeAssistant,
    mock_vikunja_client: AsyncMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that reauth aborts for a token of another user."""
    await setup_integration(hass, mock_config_entry)
    result = await mock_config_entry.start_reauth_flow(hass)
    mock_vikunja_client.get_user.return_value = OTHER_USER
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: "tk_other-user"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert mock_config_entry.data[CONF_API_TOKEN] == "tk_my-api-token"


async def test_reconfigure_flow(
    hass: HomeAssistant,
    mock_vikunja_client: AsyncMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test changing the URL."""
    await setup_integration(hass, mock_config_entry)
    result = await mock_config_entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    reconfigure_input = {
        CONF_URL: "https://todo.example.com",
        CONF_ADVANCED_SETTINGS: {CONF_VERIFY_SSL: False},
    }
    mock_vikunja_client.get_user.side_effect = VikunjaConnectionError
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], reconfigure_input
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}

    mock_vikunja_client.get_user.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], reconfigure_input
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert mock_config_entry.data == {
        CONF_URL: "https://todo.example.com",
        CONF_API_TOKEN: "tk_my-api-token",
        CONF_VERIFY_SSL: False,
        CONF_USER_ID: 1,
        CONF_WEBHOOK_ID: WEBHOOK_ID,
    }


async def test_reconfigure_wrong_account(
    hass: HomeAssistant,
    mock_vikunja_client: AsyncMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Test that reconfigure aborts when the URL is of another account."""
    await setup_integration(hass, mock_config_entry)
    result = await mock_config_entry.start_reconfigure_flow(hass)
    mock_vikunja_client.get_user.return_value = OTHER_USER
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_URL: "https://todo.example.com", CONF_ADVANCED_SETTINGS: {}},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert mock_config_entry.data[CONF_URL] == URL
