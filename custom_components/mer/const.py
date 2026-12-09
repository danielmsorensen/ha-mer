"""Constants for the Mer integration."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.const import Platform

DOMAIN = "mer"

CONF_BASE_URL = "base_url"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_SEARCH = "search"
# Options: your names for the customer ids seen charging, {customer id: name}.
CONF_KNOWN_DRIVERS = "known_drivers"
# A socket's driver_id once its charger's detail was read and had no customer id: the
# session wasn't started from a Mer account (e.g. another provider's card).
DRIVER_NONE = "none"

# Each charging site with monitored chargers is a config subentry of this type on the
# account entry, so the integration page groups a site's chargers together. Its data
# holds the site id and name and the ids of the chargers monitored there.
SUBENTRY_TYPE_SITE = "site"
CONF_SITE_ID = "site_id"
CONF_SITE_NAME = "site_name"
CONF_STATION_IDS = "station_ids"
# Version 2 entries had one subentry per charger; kept for the migration only.
LEGACY_SUBENTRY_TYPE_CHARGER = "charger"
LEGACY_CONF_STATION_ID = "station_id"

DEFAULT_BASE_URL = "https://driver.uk.mer.eco"
# The UK tenant's currency, for money and price units when the portal names none.
DEFAULT_CURRENCY = "GBP"
DEFAULT_SCAN_INTERVAL = 60
MIN_SCAN_INTERVAL = 30
MAX_SCAN_INTERVAL = 600

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SENSOR,
    Platform.SWITCH,
]

WALLET_REFRESH = timedelta(minutes=15)
DETAIL_REFRESH = timedelta(hours=1)
HISTORY_LOOKBACK = timedelta(days=30)
# Fired with the outcome of every start/stop command, for automations to notify on.
EVENT_COMMAND_RESULT = "mer_command_result"
# A charger's socket capabilities are re-read this long after one of its sockets
# changes status, so a burst of changes costs one request.
CAPABILITY_REFRESH_DELAY_SECONDS = 5
# While the push channel is connected, socket status arrives instantly, so the poll
# only has to cover wallet, history and details; it drops to this interval.
PUSH_POLL_INTERVAL_SECONDS = 300
PUSH_RECONNECT_MIN_SECONDS = 5
PUSH_RECONNECT_MAX_SECONDS = 300
# The portal broadcasts roughly one status change a second across its whole
# network, so a connection that has said nothing for this long is dead even if TCP
# is still up; it is dropped and re-opened after a fresh login.
PUSH_SILENCE_TIMEOUT_SECONDS = 180
RATE_LIMIT_SKIP_THRESHOLD = 1
RATE_LIMIT_WARN_INTERVAL = timedelta(hours=1)
