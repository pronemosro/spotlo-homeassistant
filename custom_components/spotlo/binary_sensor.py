from __future__ import annotations

from datetime import timedelta

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import SpotloConfigEntry, SpotloCoordinator
from .entity import SpotloEntity, add_when_selling
from .logic import has_day, selling_now


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SpotloConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([TomorrowAvailable(entry.runtime_data)])
    add_when_selling(entry, async_add_entities, lambda c: [SellNow(c)])


class TomorrowAvailable(SpotloEntity, BinarySensorEntity):
    def __init__(self, coordinator: SpotloCoordinator) -> None:
        super().__init__(coordinator, "tomorrow_available")

    @property
    def is_on(self) -> bool:
        tz = dt_util.get_default_time_zone()
        return has_day(
            self.coordinator.data.intervals, dt_util.now().date() + timedelta(days=1), tz
        )


class SellNow(SpotloEntity, BinarySensorEntity):
    """On during one of the server's best selling hours while the feed-in price is positive."""

    _series = "sell"

    def __init__(self, coordinator: SpotloCoordinator) -> None:
        super().__init__(coordinator, "sell_now")

    @property
    def is_on(self) -> bool:
        d = self.coordinator.data
        return selling_now(d.sell, d.sell_best, dt_util.utcnow()) is True
