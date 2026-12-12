import importlib.util
import pathlib
import sys
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

spec = importlib.util.spec_from_file_location(
    "logic", pathlib.Path(__file__).parent.parent / "custom_components/spotlo/logic.py"
)
L = importlib.util.module_from_spec(spec)
sys.modules["logic"] = L
spec.loader.exec_module(L)

PRAGUE = ZoneInfo("Europe/Prague")
KW = {
    "min_refetch": timedelta(minutes=15),
    "failure_refetch": timedelta(minutes=5),
    "idle_refetch": timedelta(hours=6),
}


def hours(start, prices, step=timedelta(hours=1)):
    return [L.Interval(start + step * n, start + step * (n + 1), p) for n, p in enumerate(prices)]


def local(*a):
    return datetime(*a, tzinfo=PRAGUE)


def test_current_and_rank():
    d = hours(local(2026, 12, 10), [3, 1, 2])
    now = local(2026, 12, 10, 2, 30)
    assert L.current(d, now).price == 2
    assert L.rank(d, now, PRAGUE) == 2
    assert L.current(d, local(2026, 12, 10, 3)) is None


def test_dst_day_lengths():
    spring = hours(datetime(2026, 3, 28, 23, tzinfo=UTC), [1] * 23)  # 23 h day
    assert len(L.on_day(spring, local(2026, 3, 29).date(), PRAGUE)) == 23
    start = datetime(2026, 10, 24, 22, tzinfo=UTC)  # 25 h day
    autumn = hours(start, [1] * 25)
    assert len(L.on_day(autumn, local(2026, 10, 25).date(), PRAGUE)) == 25
    assert not L.has_day(autumn, local(2026, 10, 26).date(), PRAGUE)


def test_next_window_skips_finished():
    w = hours(local(2026, 12, 10), [1, 2, 3], step=timedelta(hours=2))
    assert L.next_window(w, local(2026, 12, 10, 1)).price == 1
    assert L.next_window(w, local(2026, 12, 10, 3)).price == 2
    assert L.next_window(w, local(2026, 12, 11)) is None


def test_should_fetch_rules():
    day = hours(local(2026, 12, 10), [1] * 24)
    tomorrow = hours(local(2026, 12, 11), [1] * 24)
    f = lambda now, data, at, retry=None: L.should_fetch(now, PRAGUE, data, at, retry, **KW)
    morning = local(2026, 12, 10, 9)
    assert f(morning, [], None)
    assert not f(morning, day, morning - timedelta(hours=1))  # tomorrow not due yet
    assert f(morning, day, morning - timedelta(hours=7))
    after = local(2026, 12, 10, 13, 30)
    assert not f(after, day, after - timedelta(minutes=10))  # limit friendly
    assert f(after, day, after - timedelta(minutes=16))  # tomorrow missing
    assert not f(after, day + tomorrow, after - timedelta(hours=1))
    assert not f(after, day, after - timedelta(hours=1), retry=after + timedelta(minutes=1))
    assert f(local(2026, 12, 11, 0, 5), day, local(2026, 12, 10, 23, 55))  # no data for now


def test_selling_now_needs_a_best_hour_and_a_positive_price():
    sell = hours(local(2026, 12, 10), [-1, 5, 6, 7])
    best = [sell[1], sell[3]]
    f = lambda h, m=0: L.selling_now(sell, best, local(2026, 12, 10, h, m))
    assert f(0) is False  # negative price, not a best hour
    assert f(1) is True and f(1, 59) is True
    assert f(2) is False  # not a best hour
    assert f(3) is True
    assert f(4) is None  # no price for now
    assert L.selling_now(hours(local(2026, 12, 10), [-2]), hours(local(2026, 12, 10), [-2]), local(2026, 12, 10, 0, 30)) is False
    assert L.selling_now(sell, [], local(2026, 12, 10, 1)) is False


def test_selling_now_across_midnight_and_dst():
    night = hours(datetime(2026, 3, 28, 23, tzinfo=UTC), [4] * 23)  # 23 h day
    best = night[-1:]
    assert L.selling_now(night, best, night[-1].start) is True
    assert L.selling_now(night, best, night[-1].end) is None  # tomorrow missing
    autumn = hours(datetime(2026, 10, 24, 22, tzinfo=UTC), [4] * 25)
    assert L.selling_now(autumn, autumn[3:5], autumn[4].start + timedelta(minutes=30)) is True
    assert L.selling_now(autumn, autumn[3:5], autumn[5].start) is False


def test_next_sell_start_merges_adjacent_hours():
    h = hours(local(2026, 12, 10), [1] * 24)
    best = [h[18], h[17], h[7]]
    now = local(2026, 12, 10, 0)
    assert L.next_sell_start(h, best, now) == h[7].start
    assert L.next_sell_start(h, best, h[7].start) == h[17].start  # a running window is not next
    assert L.next_sell_start(h, best, h[17].start + timedelta(minutes=5)) is None  # 18:00 continues 17:00
    assert L.next_sell_start(h, [], now) is None


def test_next_sell_start_ignores_non_positive_prices():
    now = local(2026, 12, 10, 0)
    negative = hours(local(2026, 12, 10), [-1] * 24)
    assert L.next_sell_start(negative, negative[3:6], now) is None
    # The best hour 03:00 is positive only from 03:30; selling_now switches on then.
    q = hours(local(2026, 12, 10, 3), [-1, -1, 2, 2], step=timedelta(minutes=15))
    best = [L.Interval(q[0].start, q[3].end, 0)]
    assert L.next_sell_start(q, best, now) == q[2].start
    assert L.selling_now(q, best, q[2].start) is True
    assert L.next_sell_start(q, best, q[2].start) is None


def test_should_fetch_every_tick_while_selling():
    day = hours(local(2026, 12, 10), [1] * 24)
    now = local(2026, 12, 10, 9)
    f = lambda sell, ago, retry=None: L.should_fetch(now, PRAGUE, day, now - ago, retry, selling=sell, **KW)
    assert not f(False, timedelta(minutes=15))
    assert f(True, timedelta(minutes=15))
    assert not f(True, timedelta(minutes=5))
    assert not f(True, timedelta(minutes=15), retry=now + timedelta(minutes=1))


def test_forecast_average_and_window():
    t0 = datetime(2026, 12, 11, 0, tzinfo=UTC)
    hs = [L.ForecastHour(t0 + timedelta(hours=n), p - 1, p, p + 1) for n, p in enumerate([4, 1, 2, 9])]
    day = L.ForecastDay(t0.date(), "estimate", hs)
    assert L.forecast_average(day) == 4
    assert L.forecast_window(day) == (t0 + timedelta(hours=1), t0 + timedelta(hours=3))
    preparing = L.ForecastDay(t0.date(), "preparing", [])
    assert L.forecast_average(preparing) is None and L.forecast_window(preparing) is None


def test_should_fetch_forecast():
    now = datetime(2026, 12, 11, 12, tzinfo=UTC)
    kw = {"refetch": timedelta(hours=3), "failure_refetch": timedelta(minutes=5)}
    assert L.should_fetch_forecast(now, None, None, False, **kw)
    assert not L.should_fetch_forecast(now, now - timedelta(hours=2), None, False, **kw)
    assert L.should_fetch_forecast(now, now - timedelta(hours=3), None, False, **kw)
    assert L.should_fetch_forecast(now, now - timedelta(minutes=5), None, True, **kw)
    assert not L.should_fetch_forecast(now, None, now + timedelta(minutes=1), False, **kw)
