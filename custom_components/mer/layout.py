"""How a Mer config entry is laid out: site subentries, device identifiers, reload inputs.

Device identifiers and the site subentry unique id are stored in users' registries:
never change their format.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.helpers.device_registry import DeviceInfo

from .const import CONF_KNOWN_DRIVERS, CONF_STATION_IDS, DOMAIN, SUBENTRY_TYPE_SITE


def site_subentries(entry: ConfigEntry) -> list[ConfigSubentry]:
    """The entry's charging-site subentries, in the order they were added."""
    return [s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_TYPE_SITE]


def configured_station_ids(entry: ConfigEntry) -> list[int]:
    """Every monitored station id across all sites, in the order they were added."""
    return [int(i) for s in site_subentries(entry) for i in s.data[CONF_STATION_IDS]]


def site_unique_id(site_id: int) -> str:
    return f"site_{site_id}"


def account_identifier(entry_id: str) -> tuple[str, str]:
    return (DOMAIN, f"account_{entry_id}")


def account_device_fields(entry_id: str) -> dict[str, Any]:
    """The account device, which charger devices hang off, as registry fields.

    A plain dict: unpacking a `DeviceInfo` is deprecated now that it is a dataclass.
    """
    return {
        "identifiers": {account_identifier(entry_id)},
        "name": "Mer account",
        "manufacturer": "Mer",
        "model": "Driver account",
    }


def account_device_info(entry_id: str) -> DeviceInfo:
    return DeviceInfo(**account_device_fields(entry_id))


def station_identifier(station_id: int) -> tuple[str, str]:
    return (DOMAIN, f"station_{station_id}")


def is_station_identifier(identifier: tuple[str, str]) -> bool:
    domain, value = identifier
    return domain == DOMAIN and value.startswith("station_")


def what_a_reload_reads(entry: ConfigEntry) -> dict[str, Any]:
    """The entry as setup reads it, less the known drivers, which apply in place."""
    return {
        "data": dict(entry.data),
        "options": {k: v for k, v in entry.options.items() if k != CONF_KNOWN_DRIVERS},
        "subentries": {
            subentry_id: (s.subentry_type, s.title, dict(s.data))
            for subentry_id, s in entry.subentries.items()
        },
    }
