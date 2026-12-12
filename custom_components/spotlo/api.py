"""Spotlo server client. The payload shape lives only here."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date, datetime
from functools import wraps

from aiohttp import ClientError, ClientSession, ClientTimeout

from .logic import ForecastDay, ForecastHour, Interval, Prices


TIMEOUT = ClientTimeout(total=30)


class AuthError(Exception):
    pass


class RateLimited(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__(f"rate limited, retry after {retry_after}s")
        self.retry_after = retry_after


class ApiError(Exception):
    pass


class SiteGone(ApiError):
    pass


def _interval(raw: dict) -> Interval:
    return Interval(
        datetime.fromisoformat(raw["start"]),
        datetime.fromisoformat(raw["end"]),
        float(raw["price_kwh"]),
    )


def _hours(raw: dict) -> list[ForecastHour]:
    # The API sends hal/MWh; Home Assistant shows Kč/kWh.
    return [
        ForecastHour(
            datetime.fromisoformat(i["start_utc"]),
            i["p10_hal_mwh"] / 100_000,
            i["p50_hal_mwh"] / 100_000,
            i["p90_hal_mwh"] / 100_000,
        )
        for i in raw["intervals"]
    ]


def _parsed[**P, R](fn: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    @wraps(fn)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await fn(*args, **kwargs)
        except (KeyError, TypeError, ValueError, AttributeError) as err:
            raise ApiError(f"unexpected payload: {type(err).__name__}") from err

    return wrapper


class SpotloApi:
    def __init__(self, session: ClientSession, url: str, api_key: str) -> None:
        self._session = session
        self._url = url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {api_key}"}

    async def _get(self, path: str, params: dict[str, str] | None = None) -> dict:
        try:
            async with self._session.get(
                f"{self._url}/api/v1/integration/{path}",
                params=params,
                headers=self._headers,
                timeout=TIMEOUT,
            ) as r:
                if r.status in (401, 403):
                    raise AuthError
                if r.status == 404:
                    raise SiteGone("site not found")
                if r.status == 429:
                    raise RateLimited(int(r.headers.get("Retry-After", "900")))
                if r.status != 200:
                    raise ApiError(f"HTTP {r.status}")
                return await r.json()
        except (ClientError, TimeoutError, ValueError) as err:
            raise ApiError(type(err).__name__) from err

    @_parsed
    async def sites(self) -> list[tuple[str, str]]:
        data = await self._get("sites")
        return [(s["id"], s["name"]) for s in data["sites"]]

    @_parsed
    async def prices(self, site: str) -> Prices:
        data = await self._get("prices", {"site": site})
        intervals: list[Interval] = []
        windows: list[Interval] = []
        sell: list[Interval] = []
        sell_best: list[Interval] = []
        for day in (data["today"], data["tomorrow"]):
            intervals += [_interval(i) for i in day["intervals"]]
            if day["cheapest_window"]:
                windows.append(_interval(day["cheapest_window"]))
            if feed_in := day.get("feed_in"):
                sell += [_interval(i) for i in feed_in["intervals"]]
                sell_best += [_interval(i) for i in feed_in["best_hours"]]
        return Prices(intervals, windows, sell, sell_best, data.get("timezone"))

    @_parsed
    async def forecast(self) -> tuple[list[ForecastDay], bool]:
        data = await self._get("forecast")
        days = [
            ForecastDay(date.fromisoformat(d["day"]), d["status"], _hours(d)) for d in data["days"]
        ]
        return days, bool(data.get("stale", False))
