"""Pure interval logic, no Home Assistant imports."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo

CHEAPEST_AFTER = (13, 30)


@dataclass(frozen=True)
class Interval:
    start: datetime
    end: datetime
    price: float


@dataclass(frozen=True)
class Prices:
    intervals: list[Interval]
    windows: list[Interval]
    # Feed-in price intervals and the server's best selling hours; empty when the site does not sell.
    sell: list[Interval] = field(default_factory=list)
    sell_best: list[Interval] = field(default_factory=list)
    timezone: str | None = None


@dataclass(frozen=True)
class ForecastHour:
    start: datetime
    p10: float
    p50: float
    p90: float


@dataclass(frozen=True)
class ForecastDay:
    day: date
    status: str
    hours: list[ForecastHour]


def forecast_average(day: ForecastDay) -> float | None:
    return sum(h.p50 for h in day.hours) / len(day.hours) if day.status == "estimate" and day.hours else None


def forecast_window(day: ForecastDay, length: int = 2) -> tuple[datetime, datetime] | None:
    """Consecutive hours with the lowest average median estimate; None for a day without estimate."""
    hours = day.hours if day.status == "estimate" else []
    if len(hours) < length:
        return None
    best = min(range(len(hours) - length + 1), key=lambda i: sum(h.p50 for h in hours[i : i + length]))
    return hours[best].start, hours[best + length - 1].start + timedelta(hours=1)


def current(intervals: list[Interval], now: datetime) -> Interval | None:
    return next((i for i in intervals if i.start <= now < i.end), None)


def on_day(intervals: list[Interval], day: date, tz: tzinfo) -> list[Interval]:
    return [i for i in intervals if i.start.astimezone(tz).date() == day]


def has_day(intervals: list[Interval], day: date, tz: tzinfo) -> bool:
    return bool(on_day(intervals, day, tz))


def rank(intervals: list[Interval], now: datetime, tz: tzinfo) -> int | None:
    cur = current(intervals, now)
    if cur is None:
        return None
    today = on_day(intervals, now.astimezone(tz).date(), tz)
    return 1 + sum(1 for i in today if i.price < cur.price)


def next_window(windows: list[Interval], now: datetime) -> Interval | None:
    """First server-provided cheapest window that has not ended yet."""
    return min((w for w in windows if w.end > now), key=lambda w: w.start, default=None)


def selling_now(sell: list[Interval], best: list[Interval], now: datetime) -> bool | None:
    """None when no feed-in price covers now; never True without one."""
    cur = current(sell, now)
    if cur is None:
        return None
    return cur.price > 0 and current(best, now) is not None


def next_sell_start(sell: list[Interval], best: list[Interval], now: datetime) -> datetime | None:
    """Start of the next stretch where selling_now would switch on: positive price inside a best hour."""
    on = [i for i in sell if i.price > 0 and current(best, i.start) is not None]
    return min((i.start for i in on if i.start > now and not any(o.end == i.start for o in on)), default=None)


def should_fetch_forecast(
    now: datetime,
    fetched_at: datetime | None,
    retry_after: datetime | None,
    failed: bool,
    *,
    refetch: timedelta,
    failure_refetch: timedelta,
) -> bool:
    if retry_after is not None and now < retry_after:
        return False
    return fetched_at is None or now - fetched_at >= (failure_refetch if failed else refetch)


def should_fetch(
    now: datetime,
    tz: tzinfo,
    intervals: list[Interval],
    fetched_at: datetime | None,
    retry_after: datetime | None,
    *,
    min_refetch: timedelta,
    failure_refetch: timedelta,
    idle_refetch: timedelta,
    selling: bool = False,
) -> bool:
    if retry_after is not None and now < retry_after:
        return False
    if fetched_at is None:
        return True
    age = now - fetched_at
    if current(intervals, now) is None:
        return age >= failure_refetch
    if selling:
        return age >= min_refetch
    local = now.astimezone(tz)
    tomorrow = local.date() + timedelta(days=1)
    if (local.hour, local.minute) >= CHEAPEST_AFTER and not has_day(intervals, tomorrow, tz):
        return age >= min_refetch
    return age >= idle_refetch
