from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import SpotloConfigEntry, SpotloCoordinator
from .entity import SpotloEntity, add_when_selling
from .logic import ForecastDay, Interval, Prices, current, forecast_average, forecast_window, next_sell_start, next_window, on_day, rank

UNIT = "Kč/kWh"


@dataclass(frozen=True, kw_only=True)
class SpotloSensorDescription(SensorEntityDescription):
    value_fn: Callable[[Prices, datetime], Any]
    series: str = "intervals"


def _today(data: Prices, now: datetime) -> list[Interval]:
    return on_day(data.intervals, dt_util.as_local(now).date(), dt_util.get_default_time_zone())


def _window(data: Prices, now: datetime) -> Interval | None:
    return next_window(data.windows, now)


SENSORS = (
    SpotloSensorDescription(
        key="price_now",
        translation_key="price_now",
        native_unit_of_measurement=UNIT,
        suggested_display_precision=3,
        value_fn=lambda d, n: c.price if (c := current(d.intervals, n)) else None,
    ),
    SpotloSensorDescription(
        key="price_min_today",
        translation_key="price_min_today",
        native_unit_of_measurement=UNIT,
        suggested_display_precision=3,
        value_fn=lambda d, n: min((i.price for i in _today(d, n)), default=None),
    ),
    SpotloSensorDescription(
        key="price_max_today",
        translation_key="price_max_today",
        native_unit_of_measurement=UNIT,
        suggested_display_precision=3,
        value_fn=lambda d, n: max((i.price for i in _today(d, n)), default=None),
    ),
    SpotloSensorDescription(
        key="price_rank_today",
        translation_key="price_rank_today",
        value_fn=lambda d, n: rank(d.intervals, n, dt_util.get_default_time_zone()),
    ),
    SpotloSensorDescription(
        key="cheapest_window_start",
        translation_key="cheapest_window_start",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d, n: w.start if (w := _window(d, n)) else None,
    ),
    SpotloSensorDescription(
        key="cheapest_window_price",
        translation_key="cheapest_window_price",
        native_unit_of_measurement=UNIT,
        suggested_display_precision=3,
        value_fn=lambda d, n: w.price if (w := _window(d, n)) else None,
    ),
)

SELL_SENSORS = (
    SpotloSensorDescription(
        key="feed_in_price_now",
        translation_key="feed_in_price_now",
        native_unit_of_measurement=UNIT,
        suggested_display_precision=3,
        series="sell",
        value_fn=lambda d, n: c.price if (c := current(d.sell, n)) else None,
    ),
    SpotloSensorDescription(
        key="next_sell_window_start",
        translation_key="next_sell_window_start",
        device_class=SensorDeviceClass.TIMESTAMP,
        series="sell",
        value_fn=lambda d, n: next_sell_start(d.sell, d.sell_best, n),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SpotloConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(SpotloSensor(entry.runtime_data, d) for d in SENSORS)
    async_add_entities(ForecastSensor(entry.runtime_data, h) for h in range(1, 8))
    add_when_selling(entry, async_add_entities, lambda c: [SpotloSensor(c, d) for d in SELL_SENSORS])


class SpotloSensor(SpotloEntity, SensorEntity):
    entity_description: SpotloSensorDescription
    # Intervals live in the state attributes of the price sensors only, never in the recorder.
    _unrecorded_attributes = frozenset({"intervals"})

    def __init__(
        self, coordinator: SpotloCoordinator, description: SpotloSensorDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self._series = description.series

    @property
    def native_value(self):
        return self.entity_description.value_fn(self.coordinator.data, dt_util.utcnow())

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.key not in ("price_now", "feed_in_price_now"):
            return None
        return {
            "intervals": [
                {"start": i.start.isoformat(), "end": i.end.isoformat(), "price": i.price}
                for i in getattr(self.coordinator.data, "sell" if self._series == "sell" else "intervals")
            ]
        }


class ForecastSensor(SpotloEntity, SensorEntity):
    """Average estimated price of the day `horizon` days ahead; hourly values with p10/p90 are attributes."""

    _attr_native_unit_of_measurement = UNIT
    _attr_suggested_display_precision = 3
    _unrecorded_attributes = frozenset({"hours"})

    def __init__(self, coordinator: SpotloCoordinator, horizon: int) -> None:
        super().__init__(coordinator, f"forecast_day_{horizon}")
        self._horizon = horizon

    @property
    def _day(self) -> ForecastDay | None:
        zone = (self.coordinator.data.timezone and dt_util.get_time_zone(self.coordinator.data.timezone)) or dt_util.get_time_zone("Europe/Prague")
        target = dt_util.utcnow().astimezone(zone).date() + timedelta(days=self._horizon)
        return next((d for d in self.coordinator.forecast if d.day == target), None)

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success and self._day is not None

    @property
    def native_value(self) -> float | None:
        return day_average if (day := self._day) and (day_average := forecast_average(day)) is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if not (day := self._day):
            return None
        window = forecast_window(day)
        return {
            "day": day.day.isoformat(),
            "status": day.status,
            "price_type": "spot",
            "stale": self.coordinator.forecast_stale,
            "cheapest_window_start": window[0].isoformat() if window else None,
            "cheapest_window_end": window[1].isoformat() if window else None,
            "hours": [
                {"start": h.start.isoformat(), "p10": h.p10, "p50": h.p50, "p90": h.p90}
                for h in day.hours
            ],
        }
