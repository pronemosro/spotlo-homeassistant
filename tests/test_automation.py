"""Runs the example automations from the README against fake entities."""

import asyncio
import pathlib
import re
from datetime import timedelta

import pytest
import yaml
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

pytest.importorskip("homeassistant")

SIGNAL = "binary_sensor.misto_sell_now"
BATTERY = "sensor.baterie_stav_nabiti"
SWITCH = "switch.stridac_prodej"
README = pathlib.Path(__file__).parent.parent / "README.md"


def example():
    block = re.search(r"```yaml\nautomation:\n(.*?)```", README.read_text(), re.S).group(1)
    return yaml.safe_load("automation:\n" + block)["automation"]


async def build(hass, signal="off", switch="off", battery="80"):
    calls = []
    fail = {"turn_on": False}

    def handler(name):
        async def call(service):
            calls.append(name)
            if fail.get(name):
                raise HomeAssistantError("inverter refused")
            hass.states.async_set(SWITCH, "on" if name == "turn_on" else "off")

        return call

    for name in ("turn_on", "turn_off"):
        hass.services.async_register("switch", name, handler(name))
    hass.states.async_set(SWITCH, switch)
    hass.states.async_set(SIGNAL, signal)
    hass.states.async_set(BATTERY, battery)
    assert await async_setup_component(hass, "automation", {"automation": example()})
    await settle(hass)
    return calls, fail


async def stop(hass):
    await hass.services.async_call(
        "automation", "turn_off", {"entity_id": "all", "stop_actions": True}, blocking=True
    )


@pytest.fixture
async def rig(hass):
    calls, fail = await build(hass)
    yield hass, calls, fail
    await stop(hass)


async def settle(hass):
    # block_till_done would wait out the running automation's own timeout; sleep(0) ignores the frozen clock.
    for _ in range(100):
        await asyncio.sleep(0)


async def test_normal_run(rig):
    hass, calls, _ = rig
    hass.states.async_set(SIGNAL, "on")
    await settle(hass)
    assert calls == ["turn_on"]
    hass.states.async_set(SIGNAL, "off")
    await settle(hass)
    assert calls[0] == "turn_on" and hass.states.get(SWITCH).state == "off"


@pytest.mark.parametrize("battery", ["20", "30", "unavailable", "unknown"])
async def test_low_or_missing_battery_does_not_start_selling(rig, battery):
    hass, calls, _ = rig
    hass.states.async_set(BATTERY, battery)
    hass.states.async_set(SIGNAL, "on")
    await settle(hass)
    assert "turn_on" not in calls


@pytest.mark.parametrize("state", ["unavailable", "unknown", "off"])
async def test_signal_leaving_on_stops_selling(rig, state):
    hass, calls, _ = rig
    hass.states.async_set(SIGNAL, "on")
    await settle(hass)
    hass.states.async_set(SIGNAL, state)
    await settle(hass)
    assert calls.count("turn_on") == 1 and hass.states.get(SWITCH).state == "off"


async def test_failed_turn_on_does_not_break_the_run(rig):
    hass, calls, fail = rig
    fail["turn_on"] = True
    hass.states.async_set(SIGNAL, "on")
    await settle(hass)
    hass.states.async_set(SIGNAL, "off")
    await settle(hass)
    assert calls.count("turn_on") == 1 and hass.states.get(SWITCH).state == "off"


@pytest.mark.parametrize("signal", ["off", "unavailable", "unknown"])
async def test_safety_at_startup_with_selling_in_progress(hass, signal):
    hass.set_state(CoreState.not_running)
    calls, _ = await build(hass, signal=signal, switch="on")
    assert calls == []
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await settle(hass)
    assert calls == ["turn_off"]
    assert hass.states.get(SWITCH).state == "off"
    await stop(hass)


async def test_safety_leaves_a_healthy_run_alone_and_stops_on_battery(rig):
    hass, calls, _ = rig
    hass.states.async_set(SIGNAL, "on")
    await settle(hass)
    await settle(hass)
    assert calls == ["turn_on"]
    for value in ("unavailable", "25"):
        calls.clear()
        hass.states.async_set(SWITCH, "on")
        hass.states.async_set(BATTERY, value)
        await settle(hass)
        assert calls and set(calls) == {"turn_off"}
        assert hass.states.get(SWITCH).state == "off"
        hass.states.async_set(BATTERY, "80")
        await settle(hass)


async def test_safety_runs_every_minute(rig, freezer):
    hass, calls, _ = rig
    hass.states.async_set(SWITCH, "on")
    hass.states.async_set(SIGNAL, "unavailable")
    calls.clear()
    freezer.tick(timedelta(minutes=1))
    async_fire_time_changed(hass, dt_util.utcnow())
    await settle(hass)
    assert calls and set(calls) == {"turn_off"}
    assert hass.states.get(SWITCH).state == "off"


async def test_time_limit_ends_a_run_that_never_sees_the_signal_leave(rig, freezer):
    hass, calls, _ = rig
    hass.states.async_set(SIGNAL, "on")
    await settle(hass)
    freezer.tick(timedelta(hours=3, minutes=6))
    async_fire_time_changed(hass, dt_util.utcnow())
    await settle(hass)
    assert calls.count("turn_on") == 1 and hass.states.get(SWITCH).state == "off"
