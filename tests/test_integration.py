import asyncio
from datetime import timedelta

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

pytest.importorskip("homeassistant")
BASE = "https://api.test/api/v1/integration"


def payload(now):
    start = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)

    def iv(n):
        return {
            "start": (start + timedelta(hours=n)).isoformat(),
            "end": (start + timedelta(hours=n + 1)).isoformat(),
            "price_kwh": 1 + n,
        }

    def day(intervals, window):
        return {"intervals": intervals, "cheapest_window": window}

    return {
        "today": day([iv(n) for n in range(6)], {**iv(3), "end": iv(4)["end"]}),
        "tomorrow": day([], None),
    }


def selling(now, price=3, best=(2,)):
    data = payload(now)
    start = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)

    def iv(n, p):
        return {
            "start": (start + timedelta(hours=n)).isoformat(),
            "end": (start + timedelta(hours=n + 1)).isoformat(),
            "price_kwh": p,
        }

    data["today"]["feed_in"] = {
        "intervals": [iv(n, price - n) for n in range(6)],
        "best_hours": [iv(n, price - n) for n in best],
    }
    return data


def forecast_payload(days=()):
    return {"issued_at": None, "weather_run": None, "stale": False, "days": list(days)}


def price_calls(mock: AiohttpClientMocker) -> int:
    return sum(1 for call in mock.mock_calls if "/prices" in str(call[1]))


async def setup(hass, mock: AiohttpClientMocker, forecast=None, **kw):
    mock.get(f"{BASE}/prices?site=dum", **kw)
    mock.get(f"{BASE}/forecast", json=forecast or forecast_payload())
    entry = MockConfigEntry(
        domain="spotlo",
        title="Dum",
        data={"url": "https://api.test", "api_key": "sk_secret", "site": "dum"},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_states_and_diagnostics(hass, aioclient_mock, enable_custom_integrations, freezer):
    freezer.move_to("2026-12-10T12:30:00+00:00")  # payload must not cross local midnight
    entry = await setup(hass, aioclient_mock, json=payload(dt_util.utcnow()))
    assert entry.state is ConfigEntryState.LOADED
    assert float(hass.states.get("sensor.dum_price_now").state) == 2
    assert hass.states.get("sensor.dum_lowest_price_today").state == "1.0"
    assert float(hass.states.get("sensor.dum_cheapest_window_price").state) == 4
    assert hass.states.get("binary_sensor.dum_tomorrow_available").state == "off"
    from custom_components.spotlo.diagnostics import async_get_config_entry_diagnostics

    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert "sk_secret" not in str(diag)


async def test_auth_error_starts_reauth(hass, aioclient_mock, enable_custom_integrations):
    entry = await setup(hass, aioclient_mock, status=401)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert any(hass.config_entries.flow.async_progress_by_handler("spotlo"))


async def test_server_down_without_data(hass, aioclient_mock, enable_custom_integrations):
    entry = await setup(hass, aioclient_mock, status=500)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_refreshes_on_the_quarter_hour(
    hass, aioclient_mock, enable_custom_integrations, freezer
):
    freezer.move_to("2026-12-10T08:00:00+00:00")
    await setup(hass, aioclient_mock, json=payload(dt_util.utcnow()))
    assert price_calls(aioclient_mock) == 1

    freezer.move_to("2026-12-10T09:00:05+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert float(hass.states.get("sensor.dum_price_now").state) == 3
    assert price_calls(aioclient_mock) == 1

    freezer.move_to("2026-12-10T14:15:05+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert price_calls(aioclient_mock) == 2


async def test_rate_limited_start_waits_for_retry_after(
    hass, aioclient_mock, enable_custom_integrations, freezer
):
    freezer.move_to("2026-12-10T08:00:00+00:00")
    entry = await setup(hass, aioclient_mock, status=429, headers={"Retry-After": "3600"})
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.dum_price_now").state == "unavailable"

    for at, calls in (("08:30:05", 1), ("09:00:05", 2)):
        freezer.move_to(f"2026-12-10T{at}+00:00")
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
        assert price_calls(aioclient_mock) == calls


SELL = ("sensor.dum_feed_in_price_now", "sensor.dum_next_sell_window_start", "binary_sensor.dum_sell_now")


async def test_no_sell_entities_without_feed_in(hass, aioclient_mock, enable_custom_integrations):
    await setup(hass, aioclient_mock, json=payload(dt_util.utcnow()))
    assert all(hass.states.get(e) is None for e in SELL)


async def test_sell_entities_follow_the_best_hours(
    hass, aioclient_mock, enable_custom_integrations, freezer
):
    freezer.move_to("2026-12-10T08:30:00+00:00")  # hour 0 of the payload is 07:00, now is hour 1
    await setup(hass, aioclient_mock, json=selling(dt_util.utcnow(), price=3, best=(2, 5)))
    # Hour index 1 is running: price 2, best hours are index 2 and 5.
    assert float(hass.states.get(SELL[0]).state) == 2
    assert hass.states.get(SELL[2]).state == "off"
    assert hass.states.get(SELL[1]).state.startswith("2026-12-10T09:00:00")

    freezer.move_to("2026-12-10T09:00:05+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert hass.states.get(SELL[2]).state == "on"
    assert hass.states.get(SELL[1]).state == "unknown"  # the other best hour has a negative price

    freezer.move_to("2026-12-10T10:00:05+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert hass.states.get(SELL[2]).state == "off"

    freezer.move_to("2026-12-10T12:00:05+00:00")  # best hour, but its price is below zero
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert hass.states.get(SELL[0]).state == "-2.0"
    assert hass.states.get(SELL[2]).state == "off"
    assert hass.states.get(SELL[1]).state == "unknown"


async def test_feed_in_price_exposes_sell_intervals(
    hass, aioclient_mock, enable_custom_integrations, freezer
):
    freezer.move_to("2026-12-10T08:30:00+00:00")
    await setup(hass, aioclient_mock, json=selling(dt_util.utcnow(), price=3))
    intervals = hass.states.get(SELL[0]).attributes["intervals"]
    assert [i["price"] for i in intervals] == [3, 2, 1, 0, -1, -2]
    assert set(intervals[0]) == {"start", "end", "price"}


async def test_sell_entities_are_unavailable_without_a_price_for_now(
    hass, aioclient_mock, enable_custom_integrations, freezer
):
    freezer.move_to("2026-12-10T09:30:00+00:00")
    await setup(hass, aioclient_mock, json=selling(dt_util.utcnow(), best=(1,)))
    assert hass.states.get(SELL[2]).state == "on"

    freezer.move_to("2026-12-10T14:00:05+00:00")  # data ends at 14:00, fetch fails
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE}/forecast", json=forecast_payload())
    aioclient_mock.get(f"{BASE}/prices?site=dum", status=500)
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert all(hass.states.get(e).state == "unavailable" for e in SELL)


async def test_sell_entities_survive_feed_in_being_switched_off(
    hass, aioclient_mock, enable_custom_integrations, freezer
):
    freezer.move_to("2026-12-10T09:30:00+00:00")
    await setup(hass, aioclient_mock, json=selling(dt_util.utcnow(), best=(1,)))
    assert hass.states.get(SELL[2]).state == "on"

    freezer.move_to("2026-12-10T16:00:05+00:00")  # idle refetch is due
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE}/forecast", json=forecast_payload())
    aioclient_mock.get(f"{BASE}/prices?site=dum", json=payload(dt_util.utcnow()))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert all(hass.states.get(e).state == "unavailable" for e in SELL)
    assert hass.states.get("sensor.dum_price_now") is not None


async def test_switching_feed_in_off_shows_within_a_quarter_hour(
    hass, aioclient_mock, enable_custom_integrations, freezer
):
    freezer.move_to("2026-12-10T09:30:00+00:00")
    await setup(hass, aioclient_mock, json=selling(dt_util.utcnow(), best=(1,)))
    assert hass.states.get(SELL[2]).state == "on"
    assert price_calls(aioclient_mock) == 1

    freezer.move_to("2026-12-10T09:45:05+00:00")
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE}/forecast", json=forecast_payload())
    aioclient_mock.get(f"{BASE}/prices?site=dum", json=payload(dt_util.utcnow()))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert price_calls(aioclient_mock) == 1
    assert all(hass.states.get(e).state == "unavailable" for e in SELL)


async def test_non_selling_site_is_not_queried_every_tick(
    hass, aioclient_mock, enable_custom_integrations, freezer
):
    freezer.move_to("2026-12-10T09:30:00+00:00")
    await setup(hass, aioclient_mock, json=payload(dt_util.utcnow()))
    freezer.move_to("2026-12-10T09:45:05+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert price_calls(aioclient_mock) == 1


async def test_stuck_server_does_not_delay_the_end_of_a_window(
    hass, aioclient_mock, enable_custom_integrations, freezer
):
    freezer.move_to("2026-12-10T09:30:00+00:00")
    await setup(hass, aioclient_mock, json=selling(dt_util.utcnow(), best=(1,)))
    assert hass.states.get(SELL[2]).state == "on"

    stuck = asyncio.Event()

    async def hang(method, url, data):
        await stuck.wait()

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE}/forecast", json=forecast_payload())
    aioclient_mock.get(f"{BASE}/prices?site=dum", side_effect=hang)
    freezer.move_to("2026-12-10T10:00:05+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    for _ in range(100):  # sleep(0): the frozen clock would never end a timed sleep
        await asyncio.sleep(0)
    assert hass.states.get(SELL[2]).state == "off"
    stuck.set()
    await hass.async_block_till_done()


async def test_deleted_site_drops_the_data(hass, aioclient_mock, enable_custom_integrations, freezer):
    freezer.move_to("2026-12-10T09:30:00+00:00")
    await setup(hass, aioclient_mock, json=selling(dt_util.utcnow(), best=(1,)))
    freezer.move_to("2026-12-10T09:45:05+00:00")
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE}/forecast", json=forecast_payload())
    aioclient_mock.get(f"{BASE}/prices?site=dum", status=404)
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert all(hass.states.get(e).state == "unavailable" for e in (*SELL, "sensor.dum_price_now"))


async def test_revoked_key_drops_the_data_for_good(
    hass, aioclient_mock, enable_custom_integrations, freezer
):
    freezer.move_to("2026-12-10T09:30:00+00:00")
    entry = await setup(hass, aioclient_mock, json=selling(dt_util.utcnow(), best=(1,)))
    freezer.move_to("2026-12-10T09:45:05+00:00")
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE}/forecast", json=forecast_payload())
    aioclient_mock.get(f"{BASE}/prices?site=dum", status=403)
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert any(hass.config_entries.flow.async_progress_by_handler("spotlo"))
    assert hass.states.get(SELL[2]).state == "unavailable"

    assert await async_setup_component(hass, "homeassistant", {})
    await hass.services.async_call(
        "homeassistant", "update_entity", {"entity_id": list(SELL)}, blocking=True
    )
    await hass.async_block_till_done()
    assert all(hass.states.get(e).state == "unavailable" for e in (*SELL, "sensor.dum_price_now"))
    assert entry.runtime_data.data.intervals == []
