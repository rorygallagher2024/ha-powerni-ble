"""Constants for the Power NI Keypad+ BLE integration."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime, timedelta

DOMAIN = "powerni_ble"

METER_NAME_REGEX = re.compile(r"^((?:[A-Z]{3}\d{5})|(?:B\d{7}))$")

# Microchip/ISSC Transparent UART GATT service and characteristics
SERVICE_UUID = "49535343-fe7d-4ae5-8fa9-9fafd205e455"
NOTIFY_UUID = "49535343-1e4d-4bd9-ba61-23c647249616"
WRITE_UUID = "49535343-8841-43f4-a8d4-ecbe34729bb3"

# Transparent mode control frames
CMD_ENTER_TRANSPARENT = bytes([0x55, 0xBB, 0x01, 0x44])
CMD_KEEPALIVE = bytes([0x55, 0xBB, 0x03, 0x42])
CMD_LEAVE_TRANSPARENT = bytes([0x55, 0xBB, 0x02, 0x43])

RSP_TRANSPARENT_ACK = bytes([0x55, 0xCC, 0x01, 0x33])
RSP_KEEPALIVE_ACK = bytes([0x55, 0xCC, 0x03, 0x31])
RSP_DISCONNECT_ACK = bytes([0x55, 0xCC, 0x02, 0x32])

# LCD keypad query commands
CMD_DISPLAY_RESET = bytes([0xC2, 0x30])
CMD_GET_BALANCE = bytes([0xC2, 0x31])
CMD_PREV_USAGE = bytes([0xC2, 0x32])
CMD_UNIT_RATE = bytes([0xC2, 0x33])
CMD_TOTAL_CONSUMPTION = bytes([0xC2, 0x36])
CMD_TOTAL_UNITS = bytes([0xC2, 0x39])

# 14-day half-hourly energy survey commands & markers
CMD_READ_SURVEY = bytes([0xA0])
CMD_SURVEY_NEXT = bytes([0xF1])
RSP_SURVEY_ACK = 0xFC
RSP_SURVEY_BLOCK_HEADER = 0x8A
RSP_SURVEY_END = 0xFF
SURVEY_BLOCK_SIZE = 10
SURVEY_BLOCKS_PER_DAY = 13
SURVEY_MAX_DAYS = 14
SURVEY_INCREMENTAL_DAYS = 2
SURVEY_KEEPALIVE_EVERY_BLOCKS = 10
SURVEY_SYNC_INTERVAL = timedelta(hours=6)

# Defer scheduled polls when no connectable advertisement has been heard for
# this long (e.g. while the phone app holds the meter's single BLE link),
# then catch up as soon as advertisements resume. After the waiting timeout,
# stop deferring and probe/escalate to error rather than waiting silently.
ADVERTISEMENT_SILENT_SECONDS = 90.0
ADVERTISEMENT_WAITING_TIMEOUT_SECONDS = 1800.0
FAILURE_ADV_RECOVERY_COOLDOWN_SECONDS = 15.0
RSSI_MIN_PUBLISH_INTERVAL_SECONDS = 60.0
RSSI_MEDIAN_WINDOW = 15

# Proxy health. A proxy is "deaf" when it hears no Bluetooth device at all, and
# suspect when other scanners hear the meter but it does not. A meter nobody can
# hear is usually connected to the phone app, so that never triggers a restart.
HEALTH_CHECK_INTERVAL = timedelta(minutes=5)
PROXY_DEAF_SECONDS = 300.0
PROXY_RESTART_DEAF_AFTER_SECONDS = 600.0
PROXY_RESTART_SUSPECT_AFTER_SECONDS = 1800.0
PROXY_RESTART_COOLDOWN_SECONDS = 3600.0
PROXY_RESTART_MAX_ATTEMPTS = 3
PROXY_AUTH_COOLDOWN_SECONDS = 3600.0
PROXY_REPLACE_AFTER_SECONDS = 86400.0
UNREACHABLE_ISSUE_AFTER_SECONDS = 7200.0

# Options
CONF_AUTO_SYNC_HISTORY = "auto_sync_history"
CONF_PROXY_SOURCE = "proxy_source"
CONF_RESTART_PROXY = "restart_proxy"
CONF_SCAN_INTERVAL = "scan_interval"
DEFAULT_AUTO_SYNC_HISTORY = True
DEFAULT_RESTART_PROXY = False
DEFAULT_SCAN_INTERVAL_MINUTES = 15
MIN_SCAN_INTERVAL_MINUTES = 1
MAX_SCAN_INTERVAL_MINUTES = 1440
PAIRING_LEARN_MORE_URL = (
    "https://github.com/rorygallagher2024/ha-powerni-ble"
    "#prerequisites-one-time-6-digit-pin-pairing"
)

TROUBLESHOOTING_URL = (
    "https://github.com/rorygallagher2024/ha-powerni-ble#troubleshooting"
)

# After a failed poll, retry sooner than the normal interval (minutes, per
# consecutive failure). Never slower than the configured interval.
RETRY_BACKOFF_MINUTES = (1, 2, 5)

# Upper bound for one complete connect + read cycle, so a hung BLE operation
# can never hold the connection lock and block later polls.
POLL_TIMEOUT_SECONDS = 180
SURVEY_TIMEOUT_SECONDS = 300

# Retry a transient mid-session BLE drop or protocol timeout once inside the
# same poll after letting the Freedom Unit's BLE radio return to idle.
SESSION_RETRY_ATTEMPTS = 2
SESSION_RETRY_DELAY_SECONDS = 3.0

# Live poll lifecycle states (exposed via the Poll status enum sensor)
POLL_STATUS_IDLE = "idle"
POLL_STATUS_CONNECTING = "connecting"
POLL_STATUS_READING = "reading"
POLL_STATUS_RETRYING = "retrying"
POLL_STATUS_WAITING = "waiting"
POLL_STATUS_ERROR = "error"
POLL_STATUS_OPTIONS: tuple[str, ...] = (
    POLL_STATUS_IDLE,
    POLL_STATUS_CONNECTING,
    POLL_STATUS_READING,
    POLL_STATUS_RETRYING,
    POLL_STATUS_WAITING,
    POLL_STATUS_ERROR,
)


# Groups of readings fetched in one poll. Balance/days-left is read on every
# poll; slow-changing groups are only re-read when they are due, which keeps
# most BLE sessions short.
SECTION_BALANCE = "balance"
SECTION_LIVE = "live"  # current kW load and £/hr
SECTION_UNITS = "units"  # cumulative import kWh
SECTION_EXPORT = "export"  # cumulative export kWh (solar / microgeneration)
SECTION_RATE = "rate"  # active unit rate (GBP/kWh)
SECTION_SPEND = "spend"  # yesterday / last 7 days / last month
ALL_SECTIONS = frozenset(
    {
        SECTION_BALANCE,
        SECTION_LIVE,
        SECTION_UNITS,
        SECTION_EXPORT,
        SECTION_RATE,
        SECTION_SPEND,
    }
)

# Entity keys belonging to each polling section. When every entity in a section
# is disabled in Home Assistant's entity registry, that section is skipped.
SECTION_ENTITY_KEYS: dict[str, tuple[str, ...]] = {
    SECTION_BALANCE: ("balance", "days_left", "last_top_up", "last_top_up_time"),
    SECTION_LIVE: ("current_load_kw", "current_cost_per_hour"),
    SECTION_UNITS: ("total_import_kwh",),
    SECTION_EXPORT: ("total_export_kwh",),
    SECTION_RATE: ("unit_rate",),
    SECTION_SPEND: ("yesterday_cost", "last_7_days_cost", "last_month_cost"),
}
DISABLED_BY_DEFAULT_ENTITY_KEYS: frozenset[str] = frozenset({"total_export_kwh"})

# Maximum age before a slow section is read again.
SECTION_REFRESH_INTERVALS = {
    SECTION_UNITS: timedelta(hours=1),
    SECTION_EXPORT: timedelta(hours=1),
    SECTION_RATE: timedelta(hours=6),
    SECTION_SPEND: timedelta(hours=6),
}


def sections_due(
    now: datetime,
    last_read: Mapping[str, datetime],
    force_full: bool = False,
    enabled: frozenset[str] | None = None,
) -> frozenset[str]:
    """Return the reading groups to fetch on this poll.

    A slow section is due when it has never been read, its refresh interval
    has elapsed, or (for daily spend/tariff figures) the local date has
    changed since it was last read. When `enabled` is provided, sections
    outside it are omitted even on forced refreshes.
    """
    allowed = ALL_SECTIONS if enabled is None else (enabled & ALL_SECTIONS)
    if force_full:
        return allowed
    due = {SECTION_BALANCE, SECTION_LIVE} & allowed
    for section, max_age in SECTION_REFRESH_INTERVALS.items():
        if section not in allowed:
            continue
        last = last_read.get(section)
        if (
            last is None
            or now - last >= max_age
            or (section in (SECTION_SPEND, SECTION_RATE) and now.date() != last.date())
        ):
            due.add(section)
    return frozenset(due)


def retry_interval_minutes(consecutive_failures: int, scan_interval: int) -> int:
    """Return the delay before the next poll given consecutive failures."""
    if consecutive_failures <= 0:
        return scan_interval
    step = min(consecutive_failures, len(RETRY_BACKOFF_MINUTES)) - 1
    return min(RETRY_BACKOFF_MINUTES[step], scan_interval)


def clamp_scan_interval(value: float | int | str | None) -> int:
    """Parse and clamp a poll interval in minutes to the valid range."""
    try:
        minutes = round(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        minutes = DEFAULT_SCAN_INTERVAL_MINUTES
    return max(MIN_SCAN_INTERVAL_MINUTES, min(MAX_SCAN_INTERVAL_MINUTES, minutes))
