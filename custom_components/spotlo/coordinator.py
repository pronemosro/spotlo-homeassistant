from __future__ import annotations

import logging
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import ApiError, AuthError, RateLimited, SiteGone, SpotloApi
from .const import CONF_SITE, DOMAIN, FAILURE_REFETCH, FORECAST_REFETCH, IDLE_REFETCH, MIN_REFETCH
from .logic import ForecastDay, Prices, should_fetch, should_fetch_forecast

_LOGGER = logging.getLogger(__name__)

type SpotloConfigEntry = ConfigEntry[SpotloCoordinator]


class SpotloCoordinator(DataUpdateCoordinator[Prices]):
    """Refreshed on the quarter hour; hits the server only when should_fetch says so."""

    config_entry: SpotloConfigEntry

    def __init__(self, hass: HomeAssistant, entry: SpotloConfigEntry, api: SpotloApi) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=None)
        self.api = api
        self.site: str = entry.data[CONF_SITE]
        self.fetched_at: datetime | None = None
        self.retry_after: datetime | None = None
        self.data = Prices([], [])
        self.forecast: list[ForecastDay] = []
        self.forecast_fetched_at: datetime | None = None
        self.forecast_failed = False
        self.forecast_stale = False

    async def _async_update_data(self) -> Prices:
        prices = await self._update_prices()
        await self._update_forecast()
        return prices

    async def _update_forecast(self) -> None:
        now = dt_util.utcnow()
        if not should_fetch_forecast(
            now,
            self.forecast_fetched_at,
            self.retry_after,
            self.forecast_failed,
            refetch=FORECAST_REFETCH,
            failure_refetch=FAILURE_REFETCH,
        ):
            return
        previous = self.forecast_fetched_at, self.forecast_failed
        self.forecast_fetched_at = now
        self.forecast_failed = False
        try:
            self.forecast, self.forecast_stale = await self.api.forecast()
        except AuthError as err:
            self.data = Prices([], [])
            self.forecast = []
            raise ConfigEntryAuthFailed from err
        except RateLimited as err:
            self.forecast_fetched_at, self.forecast_failed = previous
            self.retry_after = now + timedelta(seconds=err.retry_after)
            _LOGGER.warning("Rate limited, next request after %s", self.retry_after)
        except ApiError as err:
            self.forecast_failed = True
            _LOGGER.warning("Fetching forecast failed: %s", err)

    async def _update_prices(self) -> Prices:
        now = dt_util.utcnow()
        if not should_fetch(
            now,
            dt_util.get_default_time_zone(),
            self.data.intervals,
            self.fetched_at,
            self.retry_after,
            min_refetch=MIN_REFETCH,
            failure_refetch=FAILURE_REFETCH,
            idle_refetch=IDLE_REFETCH,
            selling=bool(self.data.sell),
        ):
            return self.data
        self.fetched_at = now
        try:
            prices = await self.api.prices(self.site)
        except AuthError as err:
            # Cleared so that update_entity cannot revive entities with data the key no longer may read.
            self.data = Prices([], [])
            raise ConfigEntryAuthFailed from err
        except SiteGone as err:
            self.data = Prices([], [])
            self.forecast = []
            raise UpdateFailed(str(err)) from err
        except RateLimited as err:
            self.retry_after = now + timedelta(seconds=err.retry_after)
            _LOGGER.warning("Rate limited, next request after %s", self.retry_after)
        except ApiError as err:
            _LOGGER.warning("Fetching prices failed: %s", err)
            if not self.data.intervals:
                raise UpdateFailed(str(err)) from err
        else:
            self.retry_after = None
            return prices
        return self.data
