"""The Power NI Keypad+ BLE integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, CONF_NAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .coordinator import (
    STORE_VERSION,
    PowerNIDataUpdateCoordinator,
    pairing_issue_id_for_address,
    unreachable_issue_id_for_address,
)

PowerNIConfigEntry = ConfigEntry[PowerNIDataUpdateCoordinator]

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
]


async def async_setup_entry(hass: HomeAssistant, entry: PowerNIConfigEntry) -> bool:
    """Set up Power NI Keypad+ BLE from a config entry."""
    address = (entry.data.get(CONF_ADDRESS) or entry.unique_id or "").upper()
    name = entry.data.get(CONF_NAME) or entry.title or f"Power NI {address}"

    coordinator = PowerNIDataUpdateCoordinator(hass, entry, address, name)
    await coordinator.async_load_stored_state()
    entry.async_on_unload(coordinator.async_start_advertisement_listener())
    entry.async_on_unload(coordinator.async_start_health_monitor())
    # Load even if this read fails, so retries, alerts, and proxy recovery keep
    # running when Home Assistant restarts during an outage.
    await coordinator.async_refresh()

    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_update_listener(hass: HomeAssistant, entry: PowerNIConfigEntry) -> None:
    """Apply updated options without reloading entities."""
    await entry.runtime_data.async_apply_options()


async def async_unload_entry(hass: HomeAssistant, entry: PowerNIConfigEntry) -> bool:
    """Unload a config entry."""
    await entry.runtime_data.async_shutdown_ble()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete persisted state and any open repair issues when removed."""
    address = (entry.data.get(CONF_ADDRESS) or entry.unique_id or "").upper()
    if address:
        ir.async_delete_issue(hass, DOMAIN, pairing_issue_id_for_address(address))
        ir.async_delete_issue(hass, DOMAIN, unreachable_issue_id_for_address(address))
        locks: dict[str, object] | None = hass.data.get(f"{DOMAIN}_locks")
        if locks is not None:
            locks.pop(address, None)
    await Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}").async_remove()
