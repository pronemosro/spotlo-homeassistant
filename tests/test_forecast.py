from datetime import UTC, datetime, timedelta

from homeassistant.config_entries import ConfigEntryState
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.spotlo.diagnostics import async_get_config_entry_diagnostics
from .test_integration import BASE, forecast_payload, payload, price_calls, setup


def estimate_day(day, p50s):
    start = datetime.fromisoformat(f"{day}T00:00:00+00:00")
    return {
        "day": day,
        "horizon": 1,
        "status": "estimate",
        "intervals": [
            {
                "start_utc": (start + timedelta(hours=n)).isoformat(),
                "length_min": 60,
                "p10_hal_mwh": p - 20000,
                "p50_hal_mwh": p,
                "p90_hal_mwh": p + 20000,
            }
            for n, p in enumerate(p50s)
        ],
    }


def preparing_day(day):
    return {"day": day, "horizon": 2, "status": "preparing", "intervals": []}


def tomorrow(offset=1):
    return (dt_util.now().date() + timedelta(days=offset)).isoformat()


async def test_forecast_sensors(hass, aioclient_mock, enable_custom_integrations, freezer):
    freezer.move_to("2026-12-10T12:30:00+00:00")
    forecast = forecast_payload([estimate_day(tomorrow(), [100000, 300000, 50000, 70000]), preparing_day(tomorrow(2))])
    entry = await setup(hass, aioclient_mock, forecast=forecast, json=payload(dt_util.utcnow()))
    assert entry.state is ConfigEntryState.LOADED

    state = hass.states.get("sensor.dum_forecast_price_tomorrow")
    assert float(state.state) == 1.3  # (1 + 3 + 0.5 + 0.7) / 4
    assert state.attributes["status"] == "estimate"
    assert state.attributes["cheapest_window_start"].startswith(tomorrow() + "T02:00")
    assert state.attributes["cheapest_window_end"].startswith(tomorrow() + "T04:00")
    assert state.attributes["hours"][1] == {
        "start": f"{tomorrow()}T01:00:00+00:00",
        "p10": 2.8,
        "p50": 3.0,
        "p90": 3.2,
    }

    preparing = hass.states.get("sensor.dum_forecast_price_in_2_days")
    assert preparing.state == "unknown"
    assert preparing.attributes["status"] == "preparing"
    assert preparing.attributes["hours"] == []
    assert hass.states.get("sensor.dum_forecast_price_in_3_days").state == "unavailable"

    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["forecast_days"][0] == {"day": tomorrow(), "status": "estimate", "hours": 4}


async def test_forecast_fetch_interval_and_retry_after(
    hass, aioclient_mock, enable_custom_integrations, freezer
):
    freezer.move_to("2026-12-10T08:00:00+00:00")
    await setup(hass, aioclient_mock, json=payload(dt_util.utcnow()))

    def forecast_calls():
        return sum(1 for call in aioclient_mock.mock_calls if "/forecast" in str(call[1]))

    async def tick(at):
        freezer.move_to(f"2026-12-10T{at}+00:00")
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()

    assert forecast_calls() == 1
    await tick("09:00:05")
    assert forecast_calls() == 1
    await tick("11:00:05")
    assert forecast_calls() == 2

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE}/prices?site=dum", json=payload(dt_util.utcnow()))
    aioclient_mock.get(f"{BASE}/forecast", status=429, headers={"Retry-After": "14400"})
    await tick("14:00:05")
    await tick("17:00:05")
    assert aioclient_mock.call_count == 2  # prices and forecast once; the 17:00 tick is held back by Retry-After
    assert hass.states.get("sensor.dum_price_now") is not None


async def test_forecast_failure_keeps_prices_and_retries_soon(
    hass, aioclient_mock, enable_custom_integrations, freezer
):
    freezer.move_to("2026-12-10T08:00:00+00:00")
    entry = await setup(hass, aioclient_mock, json=payload(dt_util.utcnow()))
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE}/prices?site=dum", json=payload(dt_util.utcnow()))
    aioclient_mock.get(f"{BASE}/forecast", status=500)
    freezer.move_to("2026-12-10T11:00:05+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.forecast_failed

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE}/prices?site=dum", json=payload(dt_util.utcnow()))
    aioclient_mock.get(f"{BASE}/forecast", json=forecast_payload([preparing_day(tomorrow())]))
    freezer.move_to("2026-12-10T11:15:05+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert not entry.runtime_data.forecast_failed
    assert hass.states.get("sensor.dum_forecast_price_tomorrow").attributes["status"] == "preparing"


async def test_forecast_day_follows_the_server_time_zone(hass, aioclient_mock, enable_custom_integrations, freezer):
    freezer.move_to("2026-12-10T12:30:00+00:00")
    prices = {**payload(dt_util.utcnow()), "timezone": "Pacific/Auckland"}
    forecast = forecast_payload([estimate_day("2026-12-11", [100000]), estimate_day("2026-12-12", [200000])])
    forecast["stale"] = True
    await setup(hass, aioclient_mock, forecast=forecast, json=prices)

    state = hass.states.get("sensor.dum_forecast_price_tomorrow")
    assert state.attributes["day"] == "2026-12-12"
    assert state.attributes["price_type"] == "spot"
    assert state.attributes["stale"] is True


async def test_forecast_rate_limit_retries_right_after_retry_after(hass, aioclient_mock, enable_custom_integrations, freezer):
    freezer.move_to("2026-12-10T08:00:00+00:00")
    entry = await setup(hass, aioclient_mock, json=payload(dt_util.utcnow()))
    fetched = entry.runtime_data.forecast_fetched_at

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE}/prices?site=dum", json=payload(dt_util.utcnow()))
    aioclient_mock.get(f"{BASE}/forecast", status=429, headers={"Retry-After": "900"})
    freezer.move_to("2026-12-10T11:00:05+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert entry.runtime_data.forecast_fetched_at == fetched

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE}/prices?site=dum", json=payload(dt_util.utcnow()))
    aioclient_mock.get(f"{BASE}/forecast", json=forecast_payload([preparing_day(tomorrow())]))
    freezer.move_to("2026-12-10T11:16:00+00:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert entry.runtime_data.forecast_fetched_at > fetched
    assert hass.states.get("sensor.dum_forecast_price_tomorrow").attributes["status"] == "preparing"


async def test_forecast_with_missing_keys_is_an_api_error(hass, aioclient_mock, enable_custom_integrations, freezer):
    freezer.move_to("2026-12-10T08:00:00+00:00")
    entry = await setup(hass, aioclient_mock, forecast={"days": [{"day": "2026-12-11"}]}, json=payload(dt_util.utcnow()))
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.forecast_failed
    assert entry.runtime_data.forecast == []
