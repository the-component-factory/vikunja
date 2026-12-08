"""Tests for the Vikunja integration."""

from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry


async def setup_integration(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set up the Vikunja integration."""
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
