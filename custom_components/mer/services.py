"""Command actions: start or stop a charge from an automation and get its outcome back.

The buttons are for dashboards. These stand in for pressing one, with the same rules,
and respond with the outcome instead of failing on a rejection or a timeout.
"""

from __future__ import annotations

from functools import partial

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.entity_platform import async_get_platforms
import voluptuous as vol

from .button import (
    MerAccountStopChargeButton,
    MerCommandButton,
    MerStartChargeButton,
    MerStationStopChargeButton,
)
from .const import DOMAIN

SERVICE_START_CHARGE = "start_charge"
SERVICE_STOP_CHARGE = "stop_charge"

_SCHEMA = vol.Schema({vol.Required(ATTR_ENTITY_ID): cv.entity_id})


def async_setup_services(hass: HomeAssistant) -> None:
    """Register the command actions."""
    for service, buttons, wrong in (
        (SERVICE_START_CHARGE, (MerStartChargeButton,), "not_a_start_button"),
        (
            SERVICE_STOP_CHARGE,
            (MerAccountStopChargeButton, MerStationStopChargeButton),
            "not_a_stop_button",
        ),
    ):
        hass.services.async_register(
            DOMAIN,
            service,
            partial(_async_command, buttons, wrong),
            schema=_SCHEMA,
            supports_response=SupportsResponse.ONLY,
        )


async def _async_command(
    buttons: tuple[type[MerCommandButton], ...], wrong: str, call: ServiceCall
) -> ServiceResponse:
    entity_id = call.data[ATTR_ENTITY_ID]
    button = _loaded_button(call.hass, entity_id)
    if not isinstance(button, buttons):
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key=wrong,
            translation_placeholders={"entity_id": entity_id},
        )
    record = await button.async_command()
    return record.as_event_data()


def _loaded_button(hass: HomeAssistant, entity_id: str) -> object | None:
    """The Mer button entity with this id, if its entry is loaded."""
    for platform in async_get_platforms(hass, DOMAIN):
        if platform.domain == BUTTON_DOMAIN and (entity := platform.entities.get(entity_id)):
            return entity
    return None
