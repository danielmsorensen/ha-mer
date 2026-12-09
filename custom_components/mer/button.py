"""Button platform for Mer."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .commands import RESULT_REJECTED, RESULT_UNCONFIRMED, CommandResult
from .const import DOMAIN
from .coordinator import MerConfigEntry, MerCoordinator
from .entity import START_CHARGE_KEY, MerAccountEntity, MerSocketEntity, MerStationEntity

START_CHARGE = ButtonEntityDescription(key=START_CHARGE_KEY, translation_key="socket_start_charge")
ACCOUNT_STOP_CHARGE = ButtonEntityDescription(
    key="stop_charge", translation_key="account_stop_charge"
)
STATION_STOP_CHARGE = ButtonEntityDescription(
    key="stop_charge", translation_key="station_stop_charge"
)
REFRESH = ButtonEntityDescription(
    key="refresh", translation_key="account_refresh", entity_category=EntityCategory.DIAGNOSTIC
)


async def async_setup_entry(
    hass: HomeAssistant, entry: MerConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    for subentry, station in coordinator.charger_stations():
        entities: list[ButtonEntity] = [
            MerStartChargeButton(coordinator, station.id, socket.id) for socket in station.sockets
        ]
        entities.append(MerStationStopChargeButton(coordinator, station.id))
        async_add_entities(entities, config_subentry_id=subentry.subentry_id)
    async_add_entities([MerAccountStopChargeButton(coordinator), MerRefreshButton(coordinator)])


def _raise_on_failure(coordinator: MerCoordinator, record: CommandResult) -> None:
    """Fail a press that was rejected or not confirmed.

    The press is held open until the charger shows the outcome: the frontend shows a
    spinner, then a tick, or a red cross with the message raised here. The coordinator
    has already recorded the outcome on the "Last command" sensor and fired the event.
    """
    if record.result == RESULT_REJECTED:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="command_failed",
            translation_placeholders={"error": record.message or ""},
        )
    if record.result == RESULT_UNCONFIRMED:
        seconds = coordinator.commands.cadence.timeout_seconds
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="command_unconfirmed",
            translation_placeholders={"seconds": f"{seconds:g}"},
        )


class MerCommandButton(ButtonEntity):
    """A button that sends a command: pressed on a dashboard, or by a command action."""

    coordinator: MerCoordinator

    async def async_command(self) -> CommandResult:
        """Send the command and return its outcome, whatever it is.

        Raises `ServiceValidationError` when the button is greyed out.
        """
        raise NotImplementedError

    async def async_press(self) -> None:
        _raise_on_failure(self.coordinator, await self.async_command())


class MerStartChargeButton(MerSocketEntity, MerCommandButton):
    """Start a charge on this socket."""

    def __init__(self, coordinator: MerCoordinator, station_id: int, socket_id: int) -> None:
        super().__init__(coordinator, station_id, socket_id, START_CHARGE)

    @property
    def available(self) -> bool:
        """Greyed out unless the socket is free (or plugged in and waiting) and a start is allowed.

        One button covers both starts: pressing it picks the normal start or "Charge now"
        from the socket's capabilities, as the web app does. The status says whether the
        socket's state allows a start; the capabilities, re-read shortly after the charger's
        sockets change status and on Refresh now, rule out the rest (see
        `MerData.start_allowed`). Home Assistant has no disabled state for a button,
        so unavailable stands in: the UI greys it out and button.press skips it.
        """
        socket = self.socket
        if not super().available or socket is None:
            return False
        return self.coordinator.data.start_allowed(socket)

    async def async_command(self) -> CommandResult:
        if not self.available:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="start_not_allowed",
                translation_placeholders={"entity_id": self.entity_id},
            )
        return await self.coordinator.async_start_charge(self.station_id, self.socket_id)


class MerAccountStopChargeButton(MerAccountEntity, MerCommandButton):
    """Stop the account's active charge, wherever it is running."""

    def __init__(self, coordinator: MerCoordinator) -> None:
        super().__init__(coordinator, ACCOUNT_STOP_CHARGE)

    @property
    def available(self) -> bool:
        """Greyed out while there is no session of yours to stop."""
        return super().available and self.coordinator.data.active is not None

    async def async_command(self) -> CommandResult:
        active = self.coordinator.data.active
        if active is None:
            # Also guards a session ending between the availability check and the press.
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_active_session"
            )
        return await self.coordinator.async_stop_charge(active.station_id, active.socket_id)


class MerStationStopChargeButton(MerStationEntity, MerCommandButton):
    """Stop the active charge, but only if it is running on this charger."""

    def __init__(self, coordinator: MerCoordinator, station_id: int) -> None:
        super().__init__(coordinator, station_id, STATION_STOP_CHARGE)

    @property
    def available(self) -> bool:
        """Greyed out unless your session is running on this charger."""
        return (
            super().available
            and self.coordinator.data.session_on_station(self.station_id) is not None
        )

    async def async_command(self) -> CommandResult:
        active = self.coordinator.data.session_on_station(self.station_id)
        if active is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="session_not_here"
            )
        return await self.coordinator.async_stop_charge(self.station_id, active.socket_id)


class MerRefreshButton(MerAccountEntity, ButtonEntity):
    """Poll the portal now instead of waiting for the next scheduled poll."""

    def __init__(self, coordinator: MerCoordinator) -> None:
        super().__init__(coordinator, REFRESH)

    @property
    def available(self) -> bool:
        # Pressable after a failed poll too: that is when you are most likely to want it.
        return self.coordinator.data is not None

    async def async_press(self) -> None:
        await self.coordinator.async_refresh_now()
