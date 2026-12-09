"""Sensor platform for Mer."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfEnergy, UnitOfPower, UnitOfTime
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from .commands import COMMAND_RESULTS
from .const import DEFAULT_CURRENCY
from .coordinator import (
    ActiveSession,
    MerConfigEntry,
    MerCoordinator,
    MerData,
)
from .driivz.models import Socket, SocketPrice, Station, Transaction
from .entity import (
    START_CHARGE_KEY,
    STATUS_OPTIONS,
    MerAccountEntity,
    MerSocketEntity,
    MerStationEntity,
    StartButton,
    registry_start_button,
    session_view,
    socket_unique_id,
    socket_view,
    status_option,
)


@dataclass(frozen=True, kw_only=True)
class MerStationSensorDescription(SensorEntityDescription):
    """Sensor reading a Station."""

    value_fn: Callable[[Station], StateType]
    attributes_fn: Callable[[Station], dict[str, Any]] | None = None


@dataclass(frozen=True, kw_only=True)
class MerSocketSensorDescription(SensorEntityDescription):
    """Sensor reading a Socket."""

    value_fn: Callable[[Socket], StateType]
    unit_fn: Callable[[Socket], str | None] | None = None
    attributes_fn: Callable[[MerData, Station, Socket, StartButton], dict[str, Any]] | None = None
    # Its attributes name the socket's start button, so they are rewritten when it registers.
    names_start_button: bool = False


def _socket_status_attributes(
    data: MerData, station: Station, socket: Socket, start_button: StartButton
) -> dict[str, Any]:
    """Name the socket, point at its start button, and say whether it is your session.

    The status alone says "charging" for anyone's car; `my_session` says it is yours.
    `charger`, `socket` and `start_button` let an automation or blueprint work from this
    sensor alone, without knowing how entities are named. `held_back` and `own_start` are
    what the free charger blueprint needs from your session; see CONTEXT.md. `driver_id`
    is whoever is charging on it ("none" when the portal has no account for the
    session), and `driver` your name for them (Known drivers option).
    """
    return {
        **socket_view(station, socket, start_button),
        "my_session": data.session_on_socket(socket.id) is not None,
        "held_back": data.held_back(socket.id),
        "own_start": socket.id in data.own_starts,
        "driver_id": data.driver_id(socket.id),
        "driver": data.driver_name(socket.id),
        "max_power_kw": socket.max_power_kw,
        "connector": socket.socket_type,
    }


def _socket_price_attributes(
    _data: MerData, _station: Station, socket: Socket, _start_button: StartButton
) -> dict[str, Any]:
    """The rest of the driver's tariff on this socket, beside the per-kWh price."""
    if not socket.prices:
        return {}
    price = socket.prices[0]
    return _tariff_attributes(price, price.billing_plan_code)


def _tariff_attributes(price: SocketPrice | None, billing_plan: str | None) -> dict[str, Any]:
    """A tariff beside its per-kWh price: plan, fixed price, per-minute rate and fee."""
    return {
        "billing_plan": billing_plan,
        "fixed_price": price.fix_price if price else None,
        "per_minute_rate": price.plug_in_minute_rate if price else None,
        "transaction_fee": price.transaction_fee if price else None,
    }


def _price_unit(currency: str) -> str:
    return f"{currency}/kWh"


def _socket_price_unit(socket: Socket) -> str:
    """The tariff currency's unit, else the tenant's default (not the account's)."""
    currency = socket.prices[0].currency if socket.prices else None
    return _price_unit(currency or DEFAULT_CURRENCY)


STATION_SENSORS: tuple[MerStationSensorDescription, ...] = (
    MerStationSensorDescription(
        key="status",
        translation_key="station_status",
        device_class=SensorDeviceClass.ENUM,
        options=STATUS_OPTIONS,
        value_fn=lambda station: status_option(station.status),
    ),
    MerStationSensorDescription(
        key="available_sockets",
        translation_key="station_available_sockets",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda station: sum(1 for s in station.sockets if s.is_available),
        attributes_fn=lambda station: {"total_sockets": len(station.sockets)},
    ),
)

SOCKET_SENSORS: tuple[MerSocketSensorDescription, ...] = (
    MerSocketSensorDescription(
        key="status",
        translation_key="socket_status",
        device_class=SensorDeviceClass.ENUM,
        options=STATUS_OPTIONS,
        value_fn=lambda socket: status_option(socket.status),
        attributes_fn=_socket_status_attributes,
        names_start_button=True,
    ),
    MerSocketSensorDescription(
        key="price",
        translation_key="socket_price",
        suggested_display_precision=2,
        value_fn=lambda socket: socket.price_per_kwh,
        unit_fn=_socket_price_unit,
        attributes_fn=_socket_price_attributes,
    ),
)


@dataclass(frozen=True, kw_only=True)
class MerAccountSensorDescription(SensorEntityDescription):
    """Sensor reading the account-wide snapshot."""

    value_fn: Callable[[MerData], StateType | datetime]
    unit_fn: Callable[[MerData], str | None] | None = None
    attributes_fn: Callable[[MerData, StartButton], dict[str, Any]] | None = None
    # Describes the active session: unavailable, not unknown, while there is none.
    requires_session: bool = False


@dataclass(frozen=True, kw_only=True)
class MerCoordinatorSensorDescription(SensorEntityDescription):
    """Sensor reporting on the coordinator itself, not the portal's state.

    Stays available when polls fail: it is how you find out that they are failing.
    """

    value_fn: Callable[[MerCoordinator], StateType | datetime]
    attributes_fn: Callable[[MerCoordinator], dict[str, Any]] | None = None


def _count_sockets(data: MerData, predicate: Callable[[Socket], bool]) -> int:
    """Count sockets across every configured charger that satisfy the predicate."""
    return sum(
        1
        for station in data.configured_stations()
        for socket in station.sockets
        if predicate(socket)
    )


# Aggregates over the chargers you added, on the account device: the "is anything free
# at work" view this integration exists for.
def _free_sockets(data: MerData, start_button: StartButton) -> dict[str, Any]:
    """Every free socket, in charger order, with the entity id of its start button.

    Enough for an automation to name the free sockets or press the first one's
    button without knowing any entity names, plus the totals the count is out of.
    """
    stations = data.configured_stations()
    return {
        "available_sockets": [
            socket_view(station, socket, start_button)
            for station in stations
            for socket in station.sockets
            if socket.is_available
        ],
        "total_sockets": sum(len(station.sockets) for station in stations),
        "chargers": len(stations),
    }


AGGREGATE_SENSORS: tuple[MerAccountSensorDescription, ...] = (
    MerAccountSensorDescription(
        key="available_sockets",
        translation_key="account_available_sockets",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: _count_sockets(data, lambda s: s.is_available),
        attributes_fn=_free_sockets,
    ),
    MerAccountSensorDescription(
        key="sockets_in_use",
        translation_key="account_sockets_in_use",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: _count_sockets(data, lambda s: s.is_in_use),
    ),
)


@dataclass(frozen=True, kw_only=True)
class MerStationSessionSensorDescription(SensorEntityDescription):
    """Sensor mirroring the account's active session onto the charger it is running on."""

    session_fn: Callable[[ActiveSession | None], StateType | datetime]
    unit_fn: Callable[[ActiveSession | None, MerData], str | None] | None = None


def _active_session_name(data: MerData) -> str | None:
    """Where the session is running, as "<charger> <socket>"."""
    if data.active is None:
        return None
    place = session_view(data, data.active)
    return f"{place['charger']} {place['socket']}" if place["charger"] else place["socket"]


def _active_attributes(data: MerData, _start_button: StartButton) -> dict[str, Any]:
    return session_view(data, data.active) if data.active else {}


def _last(data: MerData) -> Transaction | None:
    return data.last_transaction


# The account sensors read `data.active` unconditionally; the charger-device sensors read
# `data.session_on_station(station_id)`, which is `None` unless the session belongs to that
# station. Both variants then share these five functions to pull a value out of whichever
# session (or `None`) they were handed, so the two sensor families never duplicate the logic
# for what a field means -- only how the session is looked up differs.
def _session_energy(session: ActiveSession | None) -> float | None:
    return session.energy_kwh if session else None


def _session_cost(session: ActiveSession | None) -> float | None:
    return session.cost if session else None


def _session_started(session: ActiveSession | None) -> datetime | None:
    return session.started_at if session else None


def _session_price_per_kwh(session: ActiveSession | None) -> float | None:
    return session.price.energy_price if session and session.price else None


def _session_price_unit(session: ActiveSession | None, data: MerData) -> str:
    currency = session.price.currency if session and session.price else None
    return _price_unit(currency or data.currency)


def _session_tariff_attributes(session: ActiveSession | None) -> dict[str, Any]:
    if session is None:
        return {}
    return {"tariff": session.tariff, **_tariff_attributes(session.price, session.billing_plan)}


def _session_rate(session: ActiveSession | None) -> float | None:
    return session.rate_kw if session else None


def _session_duration(session: ActiveSession | None) -> float | None:
    return session.duration.total_seconds() if session and session.duration is not None else None


def _session_currency(session: ActiveSession | None, data: MerData) -> str:
    return session.currency if session and session.currency else data.currency


ACCOUNT_SENSORS: tuple[MerAccountSensorDescription, ...] = (
    MerAccountSensorDescription(
        key="active_session",
        requires_session=True,
        translation_key="active_session",
        value_fn=_active_session_name,
        attributes_fn=_active_attributes,
    ),
    MerAccountSensorDescription(
        key="active_started",
        requires_session=True,
        translation_key="active_started",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda data: _session_started(data.active),
    ),
    MerAccountSensorDescription(
        key="active_energy",
        requires_session=True,
        translation_key="active_energy",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value_fn=lambda data: _session_energy(data.active),
    ),
    MerAccountSensorDescription(
        key="active_cost",
        requires_session=True,
        translation_key="active_cost",
        device_class=SensorDeviceClass.MONETARY,
        suggested_display_precision=2,
        value_fn=lambda data: _session_cost(data.active),
        unit_fn=lambda data: _session_currency(data.active, data),
    ),
    MerAccountSensorDescription(
        key="active_duration",
        requires_session=True,
        translation_key="active_duration",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        # Shown in hours by default; HA converts, and users can still pick another unit.
        # No display precision, so the frontend's duration formatting shows h and min.
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        value_fn=lambda data: _session_duration(data.active),
    ),
    MerAccountSensorDescription(
        key="active_price",
        requires_session=True,
        translation_key="active_price",
        suggested_display_precision=2,
        value_fn=lambda data: _session_price_per_kwh(data.active),
        unit_fn=lambda data: _session_price_unit(data.active, data),
        attributes_fn=lambda data, _b: _session_tariff_attributes(data.active),
    ),
    MerAccountSensorDescription(
        key="active_rate",
        requires_session=True,
        translation_key="active_rate",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        suggested_display_precision=2,
        value_fn=lambda data: _session_rate(data.active),
    ),
    MerAccountSensorDescription(
        key="last_energy",
        translation_key="last_energy",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value_fn=lambda data: _last(data).energy_kwh if _last(data) else None,
    ),
    MerAccountSensorDescription(
        key="last_cost",
        translation_key="last_cost",
        device_class=SensorDeviceClass.MONETARY,
        suggested_display_precision=2,
        value_fn=lambda data: _last(data).cost if _last(data) else None,
        unit_fn=lambda data: data.currency,
    ),
    MerAccountSensorDescription(
        key="last_started",
        translation_key="last_started",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda data: _last(data).started_at if _last(data) else None,
        attributes_fn=lambda data, _b: {"station": _last(data).display_name} if _last(data) else {},
    ),
    MerAccountSensorDescription(
        key="last_command",
        translation_key="last_command",
        device_class=SensorDeviceClass.ENUM,
        entity_category=EntityCategory.DIAGNOSTIC,
        options=list(COMMAND_RESULTS),
        value_fn=lambda data: data.last_command.result if data.last_command else None,
        attributes_fn=lambda data, _b: (
            {
                "command": data.last_command.command,
                "method": data.last_command.method,
                "charger": data.last_command.station_name,
                "socket": data.last_command.socket_name,
                "station_id": data.last_command.station_id,
                "socket_id": data.last_command.socket_id,
                "requested_at": data.last_command.requested_at.isoformat(),
                "finished_at": data.last_command.finished_at.isoformat(),
                "message": data.last_command.message,
            }
            if data.last_command
            else {}
        ),
    ),
    MerAccountSensorDescription(
        key="wallet_balance",
        translation_key="wallet_balance",
        device_class=SensorDeviceClass.MONETARY,
        suggested_display_precision=2,
        value_fn=lambda data: data.wallet.balance if data.wallet else None,
        unit_fn=lambda data: data.currency,
    ),
)


COORDINATOR_SENSORS: tuple[MerCoordinatorSensorDescription, ...] = (
    MerCoordinatorSensorDescription(
        key="last_poll",
        translation_key="last_poll",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda coordinator: coordinator.data.last_poll_at,
        attributes_fn=lambda coordinator: {
            "poll_interval_seconds": (
                int(coordinator.update_interval.total_seconds())
                if coordinator.update_interval
                else None
            ),
            "last_poll_succeeded": coordinator.last_update_success,
            "last_error": (
                None
                if coordinator.last_update_success or coordinator.last_exception is None
                else str(coordinator.last_exception)
            ),
        },
    ),
    MerCoordinatorSensorDescription(
        key="requests_remaining",
        translation_key="requests_remaining",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        # The portal stopped sending the header on 2026-10-06; off for new installs so it
        # doesn't sit at "unknown". It fills in again if the header comes back.
        entity_registry_enabled_default=False,
        value_fn=lambda coordinator: coordinator.client.rate_limit_remaining,
    ),
)


STATION_SESSION_SENSORS: tuple[MerStationSessionSensorDescription, ...] = (
    MerStationSessionSensorDescription(
        key="session_energy",
        translation_key="station_session_energy",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        session_fn=_session_energy,
    ),
    MerStationSessionSensorDescription(
        key="session_cost",
        translation_key="station_session_cost",
        device_class=SensorDeviceClass.MONETARY,
        suggested_display_precision=2,
        session_fn=_session_cost,
        unit_fn=_session_currency,
    ),
    MerStationSessionSensorDescription(
        key="session_rate",
        translation_key="station_session_rate",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        suggested_display_precision=2,
        session_fn=_session_rate,
    ),
    MerStationSessionSensorDescription(
        key="session_started",
        translation_key="station_session_started",
        device_class=SensorDeviceClass.TIMESTAMP,
        session_fn=_session_started,
    ),
    MerStationSessionSensorDescription(
        key="session_duration",
        translation_key="station_session_duration",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        # Shown in hours by default; HA converts, and users can still pick another unit.
        # No display precision, so the frontend's duration formatting shows h and min.
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        session_fn=_session_duration,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: MerConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Create sensors for every configured charger (under its subentry) and the account."""
    coordinator = entry.runtime_data
    for subentry, station in coordinator.charger_stations():
        entities: list[SensorEntity] = []
        entities.extend(
            MerStationSensor(coordinator, station.id, description)
            for description in STATION_SENSORS
        )
        entities.extend(
            MerStationSessionSensor(coordinator, station.id, description)
            for description in STATION_SESSION_SENSORS
        )
        for socket in station.sockets:
            entities.extend(
                MerSocketSensor(coordinator, station.id, socket.id, description)
                for description in SOCKET_SENSORS
            )
        async_add_entities(entities, config_subentry_id=subentry.subentry_id)
    async_add_entities(
        [
            *(
                MerAccountSensor(coordinator, description)
                for description in (*AGGREGATE_SENSORS, *ACCOUNT_SENSORS)
            ),
            *(
                MerCoordinatorSensor(coordinator, description)
                for description in COORDINATOR_SENSORS
            ),
        ]
    )


class MerStationSensor(MerStationEntity, SensorEntity):
    """A sensor describing a charger."""

    entity_description: MerStationSensorDescription

    def __init__(
        self, coordinator: MerCoordinator, station_id: int, description: MerStationSensorDescription
    ) -> None:
        super().__init__(coordinator, station_id, description)

    @property
    def native_value(self) -> StateType:
        station = self.station
        return self.entity_description.value_fn(station) if station else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        station = self.station
        if self.entity_description.attributes_fn is None or station is None:
            return None
        return self.entity_description.attributes_fn(station)


class MerStationSessionSensor(MerStationEntity, SensorEntity):
    """Mirrors the account's active session onto the charger device it is running on."""

    entity_description: MerStationSessionSensorDescription

    def __init__(
        self,
        coordinator: MerCoordinator,
        station_id: int,
        description: MerStationSessionSensorDescription,
    ) -> None:
        super().__init__(coordinator, station_id, description)

    def _session(self) -> ActiveSession | None:
        return self.coordinator.data.session_on_station(self.station_id)

    @property
    def available(self) -> bool:
        """Unavailable, not unknown, while none of your sessions runs on this charger.

        "Unknown" reads as a fault; there is simply nothing to report until you charge
        here. "My session here" on the same device says why.
        """
        return super().available and self._session() is not None

    @property
    def native_value(self) -> StateType | datetime:
        return self.entity_description.session_fn(self._session())

    @property
    def native_unit_of_measurement(self) -> str | None:
        if self.entity_description.unit_fn is not None:
            return self.entity_description.unit_fn(self._session(), self.coordinator.data)
        return self.entity_description.native_unit_of_measurement


class MerSocketSensor(MerSocketEntity, SensorEntity):
    """A sensor describing one socket."""

    entity_description: MerSocketSensorDescription

    def __init__(
        self,
        coordinator: MerCoordinator,
        station_id: int,
        socket_id: int,
        description: MerSocketSensorDescription,
    ) -> None:
        super().__init__(coordinator, station_id, socket_id, description)
        self._start_button = registry_start_button(coordinator.hass, self.entry_id)

    async def async_added_to_hass(self) -> None:
        """Rewrite the status's `start_button` once the button is registered or renamed.

        Home Assistant sets up the sensor and button platforms in parallel, so on a fresh
        install (or a newly added charger) the status can be written before its button
        exists, leaving `start_button` empty until the next update. An offer sent then had
        no button to press; it made the blueprint tests flaky in CI.
        """
        await super().async_added_to_hass()
        if not self.entity_description.names_start_button:
            return
        button_unique_id = socket_unique_id(self.entry_id, self.socket_id, START_CHARGE_KEY)
        registry = er.async_get(self.hass)

        @callback
        def _is_our_button(event_data: er.EventEntityRegistryUpdatedData) -> bool:
            if event_data["action"] not in ("create", "update"):
                return False
            entry = registry.async_get(event_data["entity_id"])
            return entry is not None and entry.unique_id == button_unique_id

        @callback
        def _rewrite(_event: Event[er.EventEntityRegistryUpdatedData]) -> None:
            self.async_write_ha_state()

        self.async_on_remove(
            self.hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED, _rewrite, event_filter=_is_our_button
            )
        )

    @property
    def native_value(self) -> StateType:
        socket = self.socket
        return self.entity_description.value_fn(socket) if socket else None

    @property
    def native_unit_of_measurement(self) -> str | None:
        socket = self.socket
        if self.entity_description.unit_fn is not None and socket is not None:
            return self.entity_description.unit_fn(socket)
        return self.entity_description.native_unit_of_measurement

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        station, socket = self.station, self.socket
        if self.entity_description.attributes_fn is None or station is None or socket is None:
            return None
        return self.entity_description.attributes_fn(
            self.coordinator.data, station, socket, self._start_button
        )


class MerAccountSensor(MerAccountEntity, SensorEntity):
    """A sensor about the driver's account or session."""

    entity_description: MerAccountSensorDescription

    def __init__(
        self, coordinator: MerCoordinator, description: MerAccountSensorDescription
    ) -> None:
        super().__init__(coordinator, description)
        self._start_button = registry_start_button(coordinator.hass, self.entry_id)

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        return (
            not self.entity_description.requires_session or self.coordinator.data.active is not None
        )

    @property
    def native_value(self) -> StateType | datetime:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def native_unit_of_measurement(self) -> str | None:
        if self.entity_description.unit_fn is not None:
            return self.entity_description.unit_fn(self.coordinator.data)
        return self.entity_description.native_unit_of_measurement

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(self.coordinator.data, self._start_button)


class MerCoordinatorSensor(MerAccountEntity, SensorEntity):
    """A diagnostic sensor about the coordinator; available whenever there is data."""

    entity_description: MerCoordinatorSensorDescription

    @property
    def available(self) -> bool:
        return self.coordinator.data is not None

    @property
    def native_value(self) -> StateType | datetime:
        return self.entity_description.value_fn(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(self.coordinator)
