from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import SpotloCoordinator
from .logic import current


class SpotloEntity(CoordinatorEntity[SpotloCoordinator]):
    _attr_has_entity_name = True
    # Which interval series must cover the present moment for the entity to be available.
    _series = "intervals"

    def __init__(self, coordinator: SpotloCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.config_entry.entry_id)},
            name=coordinator.config_entry.title,
        )

    @property
    def available(self) -> bool:
        # Last known data only counts while it still covers the present moment.
        return (
            super().available
            and current(getattr(self.coordinator.data, self._series), dt_util.utcnow()) is not None
        )


def add_when_selling(entry, add, make) -> None:
    """Adds the feed-in entities once the server reports feed-in for the site, also after setup."""
    coordinator = entry.runtime_data
    added = False

    def check() -> None:
        nonlocal added
        if not added and coordinator.data.sell:
            added = True
            add(make(coordinator))

    check()
    entry.async_on_unload(coordinator.async_add_listener(check))
