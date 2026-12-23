"""Tests for proxy routing, fallback, automatic restart, and outage alerts."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from habluetooth import usage
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.powerni_ble import coordinator as coord_mod
from custom_components.powerni_ble import proxy as proxy_mod
from custom_components.powerni_ble.const import (
    DOMAIN,
    PROXY_AUTH_COOLDOWN_SECONDS,
    PROXY_REPLACE_AFTER_SECONDS,
    PROXY_RESTART_COOLDOWN_SECONDS,
    PROXY_RESTART_MAX_ATTEMPTS,
    UNREACHABLE_ISSUE_AFTER_SECONDS,
)
from custom_components.powerni_ble.coordinator import (
    PowerNIDataUpdateCoordinator,
    unreachable_issue_id_for_address,
)
from tests.helpers import (
    TEST_ADDRESS,
    TEST_NAME,
    TEST_PROXY_SOURCE,
    TEST_PROXY_SOURCE_2,
    make_config_entry,
    make_sample_meter_data,
    make_scanner_device,
)

PRIMARY = TEST_PROXY_SOURCE
BACKUP = TEST_PROXY_SOURCE_2
UNPAIRED = "33:44:55:66:77:88"
RESTART_BUTTON = "button.hall_proxy_restart"


class Radio:
    """Simulated clock and set of proxies, each hearing the meter or not."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.now = 10_000.0
        self.meter_heard: dict[str, float] = {}
        self.anything_heard: dict[str, float] = {}
        self.presses: list[str] = []

    def hears_meter(self, *sources: str) -> None:
        for source in sources:
            self.meter_heard[source] = self.now
            self.anything_heard[source] = self.now

    def hears_others(self, *sources: str) -> None:
        for source in sources:
            self.anything_heard[source] = self.now

    def scanners(self, *_args: Any, **_kwargs: Any) -> list[Any]:
        found = []
        for source, heard_at in self.meter_heard.items():
            if self.now - heard_at > 195:
                continue
            device = make_scanner_device(source=source, scanner_name=f"proxy-{source}")
            device.scanner.discovered_device_timestamps = {TEST_ADDRESS: heard_at}
            found.append(device)
        return found

    def scanner(self, _hass: HomeAssistant, source: str) -> Any:
        if source not in self.anything_heard:
            return None
        return SimpleNamespace(
            name=f"proxy-{source}",
            source=source,
            time_since_last_detection=lambda: self.now - self.anything_heard[source],
        )


@pytest.fixture
def radio(hass: HomeAssistant):
    """Drive the clock and Bluetooth visibility for proxy and coordinator code."""
    sim = Radio(hass)
    clock = SimpleNamespace(monotonic=lambda: sim.now)
    with (
        patch.object(coord_mod, "time", clock),
        patch.object(proxy_mod, "time", clock),
        patch.object(
            proxy_mod.bluetooth, "async_scanner_devices_by_address", sim.scanners
        ),
        patch.object(proxy_mod.bluetooth, "async_scanner_by_source", sim.scanner),
        patch.object(
            proxy_mod.bluetooth, "async_ble_device_from_address", return_value=None
        ),
    ):
        yield sim


def _coordinator(
    hass: HomeAssistant, *, paired: tuple[str, ...] = (PRIMARY,), **options: Any
) -> PowerNIDataUpdateCoordinator:
    entry = make_config_entry(options={"proxy_source": PRIMARY, **options})
    entry.add_to_hass(hass)
    coord = PowerNIDataUpdateCoordinator(hass, entry, TEST_ADDRESS, TEST_NAME)
    coord._paired_sources = list(paired)
    return coord


def _add_proxy_device(hass: HomeAssistant, radio: Radio) -> None:
    """Register an ESPHome proxy with a restart button and a decoy button."""
    owner = MockConfigEntry(domain="esphome", entry_id="esphome_owner")
    owner.add_to_hass(hass)
    MockConfigEntry(
        domain="bluetooth",
        unique_id=PRIMARY,
        data={"source_config_entry_id": owner.entry_id},
    ).add_to_hass(hass)
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "button",
        "esphome",
        "decoy",
        config_entry=owner,
        suggested_object_id="hall_proxy_factory_reset",
    )
    registry.async_get_or_create(
        "button",
        "esphome",
        "restart",
        config_entry=owner,
        suggested_object_id="hall_proxy_restart",
        original_device_class="restart",
    )
    hass.states.async_set(RESTART_BUTTON, "unknown")

    async def _press(call: ServiceCall) -> None:
        radio.presses.append(call.data["entity_id"])

    hass.services.async_register("button", "press", _press)


async def _run(
    coord: PowerNIDataUpdateCoordinator,
    radio: Radio,
    minutes: int,
    *,
    meter: tuple[str, ...] = (),
    others: tuple[str, ...] = (),
) -> None:
    """Advance the clock, running the health check every five minutes."""
    for _ in range(minutes // 5):
        radio.now += 300
        radio.hears_meter(*meter)
        radio.hears_others(*others)
        await coord._async_check_health()


async def test_connection_is_restricted_to_requested_proxy() -> None:
    """The real Home Assistant client must not reroute to a stronger proxy."""
    strong = make_scanner_device(source=UNPAIRED, rssi=-50)
    weak = make_scanner_device(source=PRIMARY, rssi=-80)
    manager = SimpleNamespace(
        async_scanner_devices_by_address=lambda _addr, _connectable: [strong, weak]
    )
    with (
        patch.object(
            proxy_mod.bleak_retry_connector,
            "BleakClientWithServiceCache",
            usage.HaBleakClientWithServiceCache,
        ),
        patch("habluetooth.wrappers.get_manager", return_value=manager),
        patch.object(
            usage.HaBleakClientWithServiceCache,
            "_async_get_backend_for_ble_device",
            lambda _self, _manager, scanner, _device: scanner.source,
        ),
    ):
        client: Any = proxy_mod.client_class_for_source(PRIMARY)(weak.ble_device)
        assert client._async_get_best_available_backend_and_device(manager) == PRIMARY
        gone: Any = proxy_mod.client_class_for_source(BACKUP)(weak.ble_device)
        with pytest.raises(BleakError, match="cannot currently see"):
            gone._async_get_best_available_backend_and_device(manager)


async def test_fallback_only_uses_paired_proxies(
    hass: HomeAssistant, radio: Radio
) -> None:
    """A silent primary hands over to a paired proxy, never to an unpaired one."""
    coord = _coordinator(hass, paired=(PRIMARY, BACKUP))
    radio.hears_meter(PRIMARY, BACKUP, UNPAIRED)
    assert coord._candidate_sources() == [PRIMARY, BACKUP]

    # Still listed by Home Assistant, but not heard for over 90 seconds.
    radio.now += 120
    radio.hears_meter(BACKUP, UNPAIRED)
    assert coord._candidate_sources() == [BACKUP, PRIMARY]
    assert coord._fallback_ready() is True

    radio.now += 300
    radio.hears_meter(UNPAIRED)
    assert coord._candidate_sources() == []
    assert coord._get_ble_device() is None


async def test_failed_connection_alternates_between_proxies(
    hass: HomeAssistant, radio: Radio
) -> None:
    """If the primary hears the meter but cannot connect, retries try the fallback."""
    coord = _coordinator(hass, paired=(PRIMARY, BACKUP))
    radio.hears_meter(PRIMARY, BACKUP)
    used: list[str | None] = []

    async def _connect(_device: Any, route: str | None, _cb: Any) -> Any:
        used.append(route)
        if route == PRIMARY:
            raise BleakError("connect timeout")
        client = MagicMock(is_connected=True, disconnect=AsyncMock())
        return client

    with (
        patch.object(coord, "_async_connect", _connect),
        patch.object(
            coord_mod,
            "async_read_meter",
            AsyncMock(return_value=make_sample_meter_data()),
        ),
        patch.object(coord, "_maybe_schedule_survey_sync"),
    ):
        with pytest.raises(UpdateFailed):
            await coord._async_update_data()
        await coord._async_update_data()

    assert used == [PRIMARY, BACKUP]
    assert coord.primary_source == PRIMARY
    assert coord._last_used_source == BACKUP


async def test_rejected_fallback_goes_last_until_cooldown_expires(
    hass: HomeAssistant, radio: Radio
) -> None:
    """A proxy that failed pairing is not preferred again for a while."""
    coord = _coordinator(hass, paired=(PRIMARY, BACKUP, UNPAIRED))
    coord._auth_failed_at[BACKUP] = radio.now
    radio.hears_meter(BACKUP, UNPAIRED)
    assert coord._candidate_sources() == [UNPAIRED, BACKUP]

    radio.now += PROXY_AUTH_COOLDOWN_SECONDS
    radio.hears_meter(BACKUP, UNPAIRED)
    assert coord._candidate_sources() == [BACKUP, UNPAIRED]


async def test_polls_through_fallback_instead_of_waiting(
    hass: HomeAssistant, radio: Radio
) -> None:
    """A silent primary defers polls only when no fallback hears the meter."""
    coord = _coordinator(hass, paired=(PRIMARY, BACKUP))
    coord.data = make_sample_meter_data()
    coord._last_adv_monotonic = radio.now
    radio.now += 300
    poll = AsyncMock(return_value=make_sample_meter_data())
    with (
        patch.object(coord, "_async_poll", poll),
        patch.object(coord, "_maybe_schedule_survey_sync"),
    ):
        await coord._async_update_data()
        poll.assert_not_awaited()
        radio.hears_meter(BACKUP)
        await coord._async_update_data()
        poll.assert_awaited_once()


async def test_deaf_proxy_is_restarted_and_recovers(
    hass: HomeAssistant, radio: Radio
) -> None:
    """Replay of the real outage: the proxy stays online but hears nothing."""
    _add_proxy_device(hass, radio)
    coord = _coordinator(hass, restart_proxy=True)
    radio.hears_meter(PRIMARY)
    await _run(coord, radio, 10, meter=(PRIMARY,))
    assert radio.presses == []

    await _run(coord, radio, 10)
    assert radio.presses == []
    await _run(coord, radio, 10)
    assert radio.presses == [RESTART_BUTTON]

    await _run(coord, radio, 10, meter=(PRIMARY,))
    assert coord._proxy_fault_since is None
    assert coord._proxy_restart_count == 0


async def test_restart_attempts_are_limited(hass: HomeAssistant, radio: Radio) -> None:
    """Restarts are spaced out and stop after the attempt limit."""
    _add_proxy_device(hass, radio)
    coord = _coordinator(hass, restart_proxy=True)
    radio.hears_meter(PRIMARY)
    await _run(coord, radio, 60)
    assert len(radio.presses) == 1
    await _run(coord, radio, int(PROXY_RESTART_COOLDOWN_SECONDS * 10 // 60))
    assert len(radio.presses) == PROXY_RESTART_MAX_ATTEMPTS


async def test_restart_when_only_this_proxy_lost_the_meter(
    hass: HomeAssistant, radio: Radio
) -> None:
    """A proxy that hears other devices waits longer, and needs another witness."""
    _add_proxy_device(hass, radio)
    coord = _coordinator(hass, restart_proxy=True)
    radio.hears_meter(PRIMARY)
    await _run(coord, radio, 30, meter=(UNPAIRED,), others=(PRIMARY,))
    assert radio.presses == []
    await _run(coord, radio, 10, meter=(UNPAIRED,), others=(PRIMARY,))
    assert radio.presses == [RESTART_BUTTON]


async def test_phone_app_does_not_trigger_restart(
    hass: HomeAssistant, radio: Radio
) -> None:
    """When nobody hears the meter it is probably connected to the phone app."""
    _add_proxy_device(hass, radio)
    coord = _coordinator(hass, restart_proxy=True)
    radio.hears_meter(PRIMARY)
    await _run(coord, radio, 600, others=(PRIMARY, BACKUP))
    assert radio.presses == []


async def test_restart_is_opt_in_and_skips_active_polls(
    hass: HomeAssistant, radio: Radio
) -> None:
    """Nothing is restarted by default or while a poll holds the connection."""
    _add_proxy_device(hass, radio)
    coord = _coordinator(hass)
    radio.hears_meter(PRIMARY)
    await _run(coord, radio, 60)
    assert radio.presses == []

    coord.restart_proxy = True
    async with coord._connect_lock:
        await _run(coord, radio, 60)
    assert radio.presses == []
    await _run(coord, radio, 5)
    assert radio.presses == [RESTART_BUTTON]


@pytest.mark.parametrize("problem", ["missing", "unavailable", "error"])
async def test_restart_failures_do_not_count(
    hass: HomeAssistant, radio: Radio, problem: str
) -> None:
    """A press that could not happen must not use up an attempt."""
    if problem != "missing":
        _add_proxy_device(hass, radio)
    if problem == "unavailable":
        hass.states.async_set(RESTART_BUTTON, "unavailable")
    if problem == "error":
        hass.services.async_remove("button", "press")
    coord = _coordinator(hass, restart_proxy=True)
    radio.hears_meter(PRIMARY)
    await _run(coord, radio, 60)
    assert coord._proxy_restart_count == 0


async def test_unreachable_alert_lifecycle(hass: HomeAssistant, radio: Radio) -> None:
    """Failed reads raise an alert after two hours and a good read clears it."""
    coord = _coordinator(hass)
    issue_id = unreachable_issue_id_for_address(TEST_ADDRESS)
    registry = ir.async_get(hass)
    radio.hears_others(PRIMARY)
    coord._record_result(False)

    await _run(
        coord, radio, int(UNREACHABLE_ISSUE_AFTER_SECONDS // 60) - 5, others=(PRIMARY,)
    )
    assert registry.async_get_issue(DOMAIN, issue_id) is None
    await _run(coord, radio, 5, others=(PRIMARY,))
    issue = registry.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_key == "meter_unreachable"
    assert issue.severity is ir.IssueSeverity.ERROR

    coord._record_result(True)
    assert registry.async_get_issue(DOMAIN, issue_id) is None


async def test_alert_names_faulty_proxy_even_if_fallback_works(
    hass: HomeAssistant, radio: Radio
) -> None:
    """A dead main proxy is reported although readings continue."""
    coord = _coordinator(hass, paired=(PRIMARY, BACKUP))
    issue_id = unreachable_issue_id_for_address(TEST_ADDRESS)
    radio.hears_meter(PRIMARY)
    await _run(coord, radio, 130, meter=(BACKUP,))
    coord._record_result(True)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_key == "proxy_not_hearing"
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.translation_placeholders is not None
    assert PRIMARY in issue.translation_placeholders["proxy"]

    await _run(coord, radio, 5, meter=(PRIMARY,))
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_paired_proxies_persist_and_sticky_choice_survives_outage(
    hass: HomeAssistant, radio: Radio
) -> None:
    """Fallback use keeps the sticky proxy for a day, and pairings are stored."""
    coord = _coordinator(hass, paired=(), proxy_source="")
    coord._record_working_source(PRIMARY)
    coord._proxy_fault_since = radio.now
    coord._record_working_source(BACKUP)
    assert coord.primary_source == PRIMARY

    await coord._store.async_save(coord._stored_state())
    reloaded = PowerNIDataUpdateCoordinator(
        hass, coord.config_entry, TEST_ADDRESS, TEST_NAME
    )
    await reloaded.async_load_stored_state()
    assert reloaded._paired_sources == [PRIMARY, BACKUP]

    radio.now += PROXY_REPLACE_AFTER_SECONDS
    coord._record_working_source(BACKUP)
    assert coord.primary_source == BACKUP
    await coord._store.async_save(coord._stored_state())


async def test_setup_during_outage_still_loads(hass: HomeAssistant) -> None:
    """Restarting Home Assistant mid-outage must keep retries and alerts alive."""
    entry = make_config_entry()
    entry.add_to_hass(hass)
    with patch.object(
        PowerNIDataUpdateCoordinator,
        "_async_poll",
        AsyncMock(side_effect=UpdateFailed("not visible")),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        assert entry.runtime_data._failing_since is not None
        balance = er.async_get(hass).async_get_entity_id(
            "sensor", DOMAIN, f"{TEST_ADDRESS}_balance"
        )
        assert balance is not None
        state = hass.states.get(balance)
        assert state is not None
        assert state.state == "unavailable"
        assert await hass.config_entries.async_unload(entry.entry_id)
