"""Tests for the command actions: send a start or stop and get its outcome back."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.mer.const import DOMAIN
from custom_components.mer.driivz.exceptions import ApiError
from tests.fake_portal import FakePortal
from tests.helpers import fast_commands, setup_integration
from tests.test_button import entity_id_for


async def call(hass: HomeAssistant, action: str, entity_id: str) -> dict[str, Any]:
    response = await hass.services.async_call(
        DOMAIN, action, {"entity_id": entity_id}, blocking=True, return_response=True
    )
    assert response is not None
    return dict(response)


def start_button(hass: HomeAssistant, entry_id: str, socket_id: int) -> str:
    return entity_id_for(hass, f"{entry_id}_socket_{socket_id}_start_charge")


async def test_start_charge_returns_the_outcome(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, portal: FakePortal
) -> None:
    await setup_integration(hass, mock_config_entry)
    fast_commands(mock_config_entry)
    eid = mock_config_entry.entry_id
    portal.charge(11243)  # the charger starts at once; the command's poll sees it
    outcome = await call(hass, "start_charge", start_button(hass, eid, 11243))
    assert portal.calls["start_charge"] == [(11243,)]
    assert outcome["command"] == "start"
    assert outcome["result"] == "charging"
    assert outcome["method"] == "start"
    assert outcome["socket_id"] == 11243
    assert outcome["socket_name"] == "Left"
    assert outcome["message"] is None


async def test_a_rejected_start_returns_the_portals_reason(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, portal: FakePortal
) -> None:
    await setup_integration(hass, mock_config_entry)
    eid = mock_config_entry.entry_id
    portal.fail("start_charge", ApiError("NOT_AUTHORIZED"))
    outcome = await call(hass, "start_charge", start_button(hass, eid, 11243))
    assert outcome["result"] == "rejected"
    assert outcome["message"] == "NOT_AUTHORIZED"


async def test_an_unconfirmed_start_returns_unconfirmed(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, portal: FakePortal
) -> None:
    await setup_integration(hass, mock_config_entry)
    fast_commands(mock_config_entry)
    eid = mock_config_entry.entry_id
    outcome = await call(hass, "start_charge", start_button(hass, eid, 11243))
    assert outcome["result"] == "unconfirmed"


async def test_a_start_where_the_button_is_greyed_out_is_refused_unsent(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, portal: FakePortal
) -> None:
    """Socket 11241 is in use by someone else."""
    await setup_integration(hass, mock_config_entry)
    eid = mock_config_entry.entry_id
    with pytest.raises(ServiceValidationError) as excinfo:
        await call(hass, "start_charge", start_button(hass, eid, 11241))
    assert excinfo.value.translation_key == "start_not_allowed"
    assert portal.calls["start_charge"] == []


async def test_start_charge_takes_only_a_start_button(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, portal: FakePortal
) -> None:
    portal.charge(11242)
    await setup_integration(hass, mock_config_entry)
    eid = mock_config_entry.entry_id
    for entity_id in (entity_id_for(hass, f"{eid}_account_stop_charge"), "button.not_mer"):
        with pytest.raises(ServiceValidationError) as excinfo:
            await call(hass, "start_charge", entity_id)
        assert excinfo.value.translation_key == "not_a_start_button"
    assert portal.calls["stop_charge"] == []


@pytest.mark.parametrize("button", ["account_stop_charge", "station_6041_stop_charge"])
async def test_stop_charge_returns_the_outcome(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, portal: FakePortal, button: str
) -> None:
    portal.charge(11242)
    await setup_integration(hass, mock_config_entry)
    fast_commands(mock_config_entry)
    eid = mock_config_entry.entry_id
    portal.free(11242)  # the charger stops at once; the command's poll sees it
    outcome = await call(hass, "stop_charge", entity_id_for(hass, f"{eid}_{button}"))
    assert portal.calls["stop_charge"] == [(11242,)]
    assert outcome["command"] == "stop"
    assert outcome["result"] == "stopped"
    assert outcome["socket_id"] == 11242


@pytest.mark.parametrize(
    ("button", "refusal"),
    [
        ("account_stop_charge", "no_active_session"),
        ("station_6042_stop_charge", "session_not_here"),
    ],
)
async def test_a_stop_where_the_button_is_greyed_out_is_refused_unsent(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    portal: FakePortal,
    button: str,
    refusal: str,
) -> None:
    """The account's: no session. Charger 6042's: the session is on 6041."""
    if button.startswith("station"):
        portal.charge(11242)
    await setup_integration(hass, mock_config_entry)
    eid = mock_config_entry.entry_id
    with pytest.raises(ServiceValidationError) as excinfo:
        await call(hass, "stop_charge", entity_id_for(hass, f"{eid}_{button}"))
    assert excinfo.value.translation_key == refusal
    assert portal.calls["stop_charge"] == []


async def test_stop_charge_takes_only_a_stop_button(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, portal: FakePortal
) -> None:
    await setup_integration(hass, mock_config_entry)
    eid = mock_config_entry.entry_id
    with pytest.raises(ServiceValidationError) as excinfo:
        await call(hass, "stop_charge", start_button(hass, eid, 11243))
    assert excinfo.value.translation_key == "not_a_stop_button"
    assert portal.calls["start_charge"] == []
