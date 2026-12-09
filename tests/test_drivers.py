"""Who is charging on a socket: the Drivers module, then its wiring to the status sensors."""

from __future__ import annotations

import asyncio

from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mer.const import CONF_KNOWN_DRIVERS
from custom_components.mer.driivz.models import Socket, Station
from custom_components.mer.drivers import DRIVER_NONE, Drivers
from tests.fake_portal import FakePortal
from tests.helpers import fast_commands, setup_integration
from tests.test_sensor import state_by_unique_id

CHARGER, LEFT, RIGHT = 6042, 11243, 11244


def charger(
    left: str = "AVAILABLE", right: str = "AVAILABLE", left_id: str | None = None
) -> Station:
    """Charger A with its two sockets' statuses, and the left one's id as a detail carries it."""
    return Station(
        id=CHARGER,
        caption="Charger A",
        sockets=(
            Socket(id=LEFT, status=left, customer_id=left_id),
            Socket(id=RIGHT, status=right),
        ),
    )


def seen(drivers: Drivers, station: Station, pushed: dict[int, str] | None = None) -> None:
    drivers.seen({station.id: station}, pushed or {})


def test_a_pushed_id_is_the_driver_on_our_sockets_only() -> None:
    drivers = Drivers()
    seen(drivers, charger(left="CHARGING"), {LEFT: "900001", 99999: "900002"})
    assert drivers.answers == {LEFT: "900001"}


def test_only_a_free_socket_forgets_its_driver() -> None:
    drivers = Drivers()
    seen(drivers, charger(left="CHARGING"), {LEFT: "900001"})
    for status in ("CHARGING", "FAULTED", "UNAVAILABLE", "UNKNOWN", "FINISHING"):
        seen(drivers, charger(left=status))  # pushes mostly carry no id: nothing changes
        assert drivers.answers == {LEFT: "900001"}, status
    seen(drivers, charger(left="AVAILABLE"))
    assert drivers.answers == {}


def test_a_push_naming_a_free_socket_leaves_it_free() -> None:
    drivers = Drivers()
    seen(drivers, charger(), {LEFT: "900001"})
    assert drivers.answers == {}


@pytest.mark.parametrize(
    ("left", "left_id", "driver"),
    [
        ("CHARGING", "900001", "900001"),
        # Read and not there: started without a Mer account.
        ("CHARGING", None, DRIVER_NONE),
        ("PAUSED", None, DRIVER_NONE),
        ("FINISHING", None, DRIVER_NONE),
        # Preparing: no one has authenticated, so no one to find yet.
        ("PREPARING", None, None),
        # Any id the detail carries is learned, as from a push.
        ("PREPARING", "900001", "900001"),
        ("FAULTED", "900001", "900001"),
        ("FAULTED", None, None),
        ("AVAILABLE", None, None),
    ],
)
def test_the_charger_detail_names_the_driver_or_none(
    left: str, left_id: str | None, driver: str | None
) -> None:
    drivers = Drivers()
    drivers.read(charger(left=left, left_id=left_id))
    assert drivers.answers.get(LEFT) == driver
    assert RIGHT not in drivers.answers


def test_a_free_socket_in_the_detail_forgets_its_driver() -> None:
    drivers = Drivers()
    seen(drivers, charger(left="CHARGING"), {LEFT: "900001"})
    drivers.read(charger())
    assert drivers.answers == {}


def test_a_pushed_id_replaces_none_and_free_clears_both() -> None:
    drivers = Drivers()
    drivers.read(charger(left="CHARGING"))
    seen(drivers, charger(left="CHARGING"), {LEFT: "900001"})
    assert drivers.answers == {LEFT: "900001"}
    seen(drivers, charger())
    assert drivers.answers == {}


@pytest.mark.parametrize(
    ("left", "needs_lookup"),
    [
        ("CHARGING", True),
        ("OCCUPIED", True),
        ("FINISHING", True),
        ("PREPARING", False),
        ("FAULTED", False),
        ("AVAILABLE", False),
    ],
)
def test_a_session_with_no_driver_needs_a_lookup(left: str, needs_lookup: bool) -> None:
    drivers = Drivers()
    seen(drivers, charger(left=left))
    assert drivers.needs_lookup(charger(left=left)) is needs_lookup


def test_a_lookup_is_once_per_session_found_or_not() -> None:
    drivers = Drivers()
    session = charger(left="CHARGING")
    drivers.read(charger(left="PREPARING"))  # the hourly read before anyone authenticated
    assert drivers.needs_lookup(session)
    drivers.read(session)
    assert not drivers.needs_lookup(session)
    seen(drivers, charger())  # free: the next session is a new one
    assert drivers.needs_lookup(session)


def test_a_pushed_driver_needs_no_lookup() -> None:
    drivers = Drivers()
    seen(drivers, charger(left="CHARGING"), {LEFT: "900001"})
    assert not drivers.needs_lookup(charger(left="CHARGING"))
    assert drivers.needs_lookup(charger(left="CHARGING", right="CHARGING"))


def test_the_detail_is_kept_without_its_ids() -> None:
    """Drivers is the one place they live: a stored detail's would go stale."""
    kept = Drivers().read(charger(left="CHARGING", right="CHARGING", left_id="900001"))
    assert kept == charger(left="CHARGING", right="CHARGING")


# ----- wiring: the socket status sensors' `driver_id` and `driver` -----------------------


@pytest.fixture
def live(portal: FakePortal) -> FakePortal:
    portal.go_live()
    return portal


async def _settle(hass: HomeAssistant) -> None:
    """Let the fake websocket deliver what it was pushed."""
    for _ in range(3):
        await asyncio.sleep(0)
    await hass.async_block_till_done()


def _driver(hass: HomeAssistant, entry: MockConfigEntry, socket_id: int) -> tuple[str, str]:
    state = state_by_unique_id(hass, "sensor", f"{entry.entry_id}_socket_{socket_id}_status")
    return state.attributes["driver_id"], state.attributes["driver"]


def _detail_reads(portal: FakePortal, station_id: int) -> int:
    return sum(1 for call in portal.calls["find_station_by_id"] if call[0] == station_id)


async def test_the_detail_driver_shows_with_your_name_for_them(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, portal: FakePortal
) -> None:
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry,
        options={**mock_config_entry.options, CONF_KNOWN_DRIVERS: {"100001": "Sam"}},
    )
    await setup_integration(hass, mock_config_entry)
    assert _driver(hass, mock_config_entry, 11241) == ("100001", "Sam")
    assert _driver(hass, mock_config_entry, 11242) == (None, None)


async def test_a_pushed_driver_shows_at_once_and_goes_when_the_socket_is_free(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, live: FakePortal
) -> None:
    await setup_integration(hass, mock_config_entry)
    await _settle(hass)
    reads = _detail_reads(live, 6042)

    live.take(11243, status="CHARGING", driver="100002")
    await _settle(hass)
    assert _driver(hass, mock_config_entry, 11243) == ("100002", None)
    assert _detail_reads(live, 6042) == reads

    live.free(11243)
    await _settle(hass)
    assert _driver(hass, mock_config_entry, 11243) == (None, None)


async def test_a_stop_seen_by_its_own_poll_clears_the_driver(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, portal: FakePortal
) -> None:
    """Push down, the stop's poll is first to see the socket free; its driver goes then."""
    portal.charge(11243)
    portal.drivers[11243] = "100009"
    await setup_integration(hass, mock_config_entry)
    fast_commands(mock_config_entry)
    assert _driver(hass, mock_config_entry, 11243) == ("100009", None)

    portal.free(11243)  # the charger stops at once; the stop's poll sees it
    await mock_config_entry.runtime_data.async_stop_charge(6042, 11243)
    await hass.async_block_till_done()
    assert _driver(hass, mock_config_entry, 11243) == (None, None)


async def test_unpushed_drivers_are_looked_up_at_the_next_poll_once(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, portal: FakePortal
) -> None:
    """Every charger's hourly detail is fresh from setup; the lookup reads it anyway."""
    await setup_integration(hass, mock_config_entry)
    coordinator = mock_config_entry.runtime_data
    reads = _detail_reads(portal, 6042)

    portal.take(11243, status="CHARGING", driver="100003", pushed=False)
    portal.take(11244, status="CHARGING", pushed=False)  # no Mer account
    await coordinator.async_refresh()
    assert _detail_reads(portal, 6042) == reads + 1
    assert _driver(hass, mock_config_entry, 11243) == ("100003", None)
    assert _driver(hass, mock_config_entry, 11244) == ("none", None)

    await coordinator.async_refresh()
    assert _detail_reads(portal, 6042) == reads + 1
