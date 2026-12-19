"""The functions of the wall panel of a zone controller, through a real Home Assistant.

The ducted unit has Quiet, X-Fan and Energy Saving in columns of its own. They
use the entities of the existing features: the Quiet fan mode, the X-Fan and
Power Save switches. The two limits of Energy Saving are numbers. See
docs/protocol.md.
"""

import pytest

from custom_components.gree_custom.const import DOMAIN
from custom_components.gree_custom.coordinator import GreeCoordinator
from homeassistant.components.climate import DOMAIN as CLIMATE_DOMAIN
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from tests.config_flow.conftest import GreeEnv, add_entry
from tests.fakes.zone import FakeZoneController

COOL, AUTO = 1, 5


async def add_controller(
    hass: HomeAssistant, gree: GreeEnv
) -> tuple[FakeZoneController, ConfigEntry, GreeCoordinator]:
    """Add the ducted unit and the zones with the default options, in Cool."""
    controller = FakeZoneController()
    for unit in controller.units.values():
        unit["Mod"] = COOL
    gree.devices["zone_controller"] = controller
    host = await gree.start_udp(controller)
    entry = await add_entry(
        hass, ["local"], [controller.ac_unit, *controller.zone_macs], [host]
    )
    ac_unit = next(
        c
        for c in entry.runtime_data.values()
        if c.device.mac_address == controller.ac_unit
    )
    return controller, entry, ac_unit


def entity_id(hass: HomeAssistant, domain: str, unique_id: str) -> str:
    """Return the entity id of an entity by its unique id."""
    found = er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)
    assert found is not None, unique_id
    return found


def unique_ids(hass: HomeAssistant, entry: ConfigEntry, mac: str) -> set[str]:
    """Return the unique id of every entity of one unit."""
    return {
        e.unique_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.unique_id.startswith(f"{mac}_")
    }


async def refresh(hass: HomeAssistant, coordinator: GreeCoordinator) -> None:
    """One poll of the ducted unit."""
    await coordinator.async_refresh()
    await hass.async_block_till_done()


async def test_the_ducted_unit_gets_the_entities_of_the_panel_functions(
    hass: HomeAssistant, gree: GreeEnv
) -> None:
    """With the default options of a new device. The zones get none of them."""
    controller, entry, _ = await add_controller(hass, gree)
    ac_unit = controller.ac_unit

    assert {
        f"{ac_unit}_xfan",
        f"{ac_unit}_powersave",
        f"{ac_unit}_powersave_cool_limit",
        f"{ac_unit}_powersave_heat_limit",
    } <= unique_ids(hass, entry, ac_unit)
    climate = hass.states.get(entity_id(hass, CLIMATE_DOMAIN, f"{ac_unit}_hvac"))
    assert climate is not None
    assert {"quiet", "turbo"} <= set(climate.attributes["fan_modes"])

    for zone in controller.zone_macs:
        assert not {"xfan", "powersave"} & {
            unique_id.removeprefix(f"{zone}_")
            for unique_id in unique_ids(hass, entry, zone)
        }


async def test_quiet_is_a_fan_mode_of_the_ducted_unit(
    hass: HomeAssistant, gree: GreeEnv
) -> None:
    """It goes out as Quier 1, and shows as the fan mode."""
    controller, _, coordinator = await add_controller(hass, gree)
    climate = entity_id(hass, CLIMATE_DOMAIN, f"{controller.ac_unit}_hvac")

    await hass.services.async_call(
        CLIMATE_DOMAIN,
        "set_fan_mode",
        {ATTR_ENTITY_ID: climate, "fan_mode": "quiet"},
        blocking=True,
    )
    await refresh(hass, coordinator)

    assert controller.units[controller.ac_unit]["Quier"] == 1
    assert hass.states.get(climate).attributes["fan_mode"] == "quiet"


async def test_auto_is_refused_while_power_save_is_on(
    hass: HomeAssistant, gree: GreeEnv
) -> None:
    """With a message. The controller does not take Auto then, and nothing goes out."""
    controller, _, coordinator = await add_controller(hass, gree)
    controller.units[controller.ac_unit]["EnSvSt"] = 1
    await refresh(hass, coordinator)
    controller.reset_record()

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            "set_hvac_mode",
            {
                ATTR_ENTITY_ID: entity_id(
                    hass, CLIMATE_DOMAIN, f"{controller.ac_unit}_hvac"
                ),
                "hvac_mode": "auto",
            },
            blocking=True,
        )

    assert err.value.translation_domain == DOMAIN
    assert err.value.translation_key == "auto_energy_saving"
    assert not any(pack.get("t") == "cmd" for pack in controller.packs)
    assert controller.units[controller.ac_unit]["Mod"] == COOL


async def test_power_save_is_unavailable_in_auto_only(
    hass: HomeAssistant, gree: GreeEnv
) -> None:
    """Turned on in Auto, the controller leaves Auto for Heat."""
    controller, _, coordinator = await add_controller(hass, gree)
    switch = entity_id(hass, SWITCH_DOMAIN, f"{controller.ac_unit}_powersave")
    assert hass.states.get(switch).state == "off"

    controller.units[controller.ac_unit]["Mod"] = AUTO
    await refresh(hass, coordinator)
    assert hass.states.get(switch).state == STATE_UNAVAILABLE

    controller.units[controller.ac_unit]["Mod"] = 2
    await refresh(hass, coordinator)
    await hass.services.async_call(
        SWITCH_DOMAIN, "turn_on", {ATTR_ENTITY_ID: switch}, blocking=True
    )

    assert controller.units[controller.ac_unit]["EnSvSt"] == 1
    assert hass.states.get(switch).state == "on"


async def test_a_power_save_limit_is_a_number(
    hass: HomeAssistant, gree: GreeEnv
) -> None:
    """In the unit of the controller, from 16 to 30 °C, in whole degrees."""
    controller, _, _ = await add_controller(hass, gree)
    number = entity_id(
        hass, NUMBER_DOMAIN, f"{controller.ac_unit}_powersave_cool_limit"
    )
    state = hass.states.get(number)
    assert state.state == "16.0"
    assert (state.attributes["min"], state.attributes["max"]) == (16, 30)
    assert state.attributes["step"] == 1

    await hass.services.async_call(
        NUMBER_DOMAIN,
        "set_value",
        {ATTR_ENTITY_ID: number, "value": 24},
        blocking=True,
    )

    assert controller.units[controller.ac_unit]["CoolSvStTemMin"] == 24 - 16
    assert hass.states.get(number).state == "24.0"
