"""Bluetooth proxy routing, health checks, and restart helpers."""

from __future__ import annotations

import logging
import time
from typing import Any

import bleak_retry_connector
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from habluetooth import BluetoothScannerDevice
from homeassistant.components import bluetooth
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .const import ADVERTISEMENT_SILENT_SECONDS

_LOGGER = logging.getLogger(__name__)

_CONF_SOURCE_CONFIG_ENTRY_ID = "source_config_entry_id"


def visible_scanners(
    hass: HomeAssistant, address: str
) -> dict[str, BluetoothScannerDevice]:
    """Return connectable scanners with a cached advertisement, by upper-case source."""
    return {
        scanner_dev.scanner.source.upper(): scanner_dev
        for scanner_dev in bluetooth.async_scanner_devices_by_address(
            hass, address, connectable=True
        )
    }


def heard_recently(scanner_dev: BluetoothScannerDevice, address: str) -> bool:
    """Return True if this scanner heard the meter itself within the silence window.

    Home Assistant keeps a silent device listed for minutes, so being listed
    does not mean the scanner can still hear it.
    """
    timestamps = getattr(scanner_dev.scanner, "discovered_device_timestamps", None)
    last_heard = timestamps.get(address) if isinstance(timestamps, dict) else None
    if last_heard is None:
        # Listed without a timestamp: trust the listing.
        return True
    return time.monotonic() - last_heard <= ADVERTISEMENT_SILENT_SECONDS


def client_class_for_source(
    source: str | None,
) -> type[bleak_retry_connector.BleakClientWithServiceCache]:
    """Return a client class that only connects through `source`.

    Home Assistant's client ignores which scanner a BLEDevice came from and
    routes each connection through the best-scoring one. Only bonded proxies can
    read the meter, so the route has to be restricted. If Home Assistant ever
    renames this hook the override is unused and its default routing applies.
    """
    # Looked up on each call because Home Assistant swaps in its own class.
    base: Any = bleak_retry_connector.BleakClientWithServiceCache
    if not source:
        return base
    target = source.upper()

    class SourcePinnedClient(base):
        """Bleak client restricted to a single scanner."""

        def _async_get_best_available_backend_and_device(self, manager: Any) -> Any:
            address = self._pinned_address
            for scanner_dev in manager.async_scanner_devices_by_address(address, True):
                if scanner_dev.scanner.source.upper() != target:
                    continue
                backend = self._async_get_backend_for_ble_device(
                    manager, scanner_dev.scanner, scanner_dev.ble_device
                )
                if backend is not None:
                    return backend
                raise BleakError(
                    f"Bluetooth proxy {target} has no free connection slot"
                )
            raise BleakError(f"Bluetooth proxy {target} cannot currently see {address}")

        def __init__(self, device: BLEDevice, *args: Any, **kwargs: Any) -> None:
            self._pinned_address = device.address
            super().__init__(device, *args, **kwargs)

    return SourcePinnedClient


def connected_source(client: Any) -> str | None:
    """Return the scanner a connected client really went through, if known."""
    source = getattr(getattr(client, "_connected_scanner", None), "source", None)
    return source if isinstance(source, str) and source else None


def seconds_since_scanner_heard_anything(
    hass: HomeAssistant, source: str
) -> float | None:
    """Return how long a scanner has heard no device at all (None if offline)."""
    scanner = bluetooth.async_scanner_by_source(hass, source)
    return None if scanner is None else scanner.time_since_last_detection()


def find_restart_button(hass: HomeAssistant, source: str) -> str | None:
    """Return the enabled restart button of the device behind a proxy."""
    target = source.upper()
    for entry in hass.config_entries.async_entries("bluetooth"):
        if (entry.unique_id or "").upper() != target:
            continue
        owner_id = entry.data.get(_CONF_SOURCE_CONFIG_ENTRY_ID)
        if not owner_id:
            return None
        for entity in er.async_entries_for_config_entry(er.async_get(hass), owner_id):
            if (
                entity.domain == "button"
                and entity.disabled_by is None
                and (entity.device_class or entity.original_device_class) == "restart"
            ):
                return entity.entity_id
    return None


async def async_press_restart(hass: HomeAssistant, entity_id: str) -> bool:
    """Press a restart button, returning whether Home Assistant accepted it."""
    state = hass.states.get(entity_id)
    if state is None or state.state == STATE_UNAVAILABLE:
        return False
    try:
        await hass.services.async_call(
            "button", "press", {"entity_id": entity_id}, blocking=True
        )
    except HomeAssistantError as err:
        _LOGGER.warning("Could not press %s: %s", entity_id, err)
        return False
    return True
