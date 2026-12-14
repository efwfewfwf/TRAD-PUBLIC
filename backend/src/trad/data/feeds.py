"""Public market data only. Forming candles never enter the execution history."""

import json
import time
from dataclasses import replace
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from trad.data.quotes import ASSETS, CRYPTO, instrument
from trad.domain.models import Bar, CorporateAction, Instrument
from trad.domain.types import D, MarketType, timeframe_to_ms

Interval = Literal["1m", "5m", "15m", "30m", "1h", "4h", "1d"]
DIRECTORY: dict[str, list[str]] = json.loads(Path(__file__).with_name("directory.json").read_text("utf8"))
SPOT = "https://data-api.binance.vision/api/v3/"
PERP = "https://fapi.binance.com/fapi/v1/"
STOCK = "https://query1.finance.yahoo.com/v8/finance/chart/"
FINMIND = "https://api.finmindtrade.com/api/v4/data"
DAY = 86400000
HOUR = 3600000
EPOCH = date(1970, 1, 1).toordinal()
History = tuple[tuple[Bar, ...], tuple[CorporateAction, ...]]


def now() -> int:
    return time.time_ns() // 1000000


def resolve(asset: str) -> Instrument:
    if asset not in DIRECTORY:
        return instrument(asset)
    info = DIRECTORY[asset]
    if len(info) == 3:
        kind = MarketType.CRYPTO_PERP if asset.startswith("PERP:") else MarketType.CRYPTO_SPOT
        pair = asset + "/USDT" if asset in CRYPTO else asset.split(":")[1]
        step, tick = D(info[1]), D(info[2])
        return replace(
            Instrument.for_symbol(pair, kind),
            lot_size=step,
            qty_decimals=max(0, -int(step.normalize().as_tuple().exponent)),
            price_decimals=max(0, -int(tick.normalize().as_tuple().exponent)),
        )
    tw = asset.endswith((".TW", ".TWO"))
    return Instrument.for_symbol(
        asset.removeprefix("US:"), MarketType.TW_EQUITY if tw else MarketType.US_EQUITY, odd_lot=tw
    )


def fetch(url: str, **params: Any) -> Any:
    req = Request(url + "?" + urlencode(params), headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urlopen(req, timeout=9) as f:
            return json.load(f, parse_float=Decimal)
    except (OSError, ValueError) as exc:
        raise ValueError("行情來源暫時無法提供此標的或週期，請稍後重試或改選其他週期。") from exc


def market_rows() -> dict[str, str]:
    return {**{k: v[0] for k, v in DIRECTORY.items()}, **ASSETS}


def closed_bars(rows: list[list[Any]], symbol: str, clock: int, tf: str = "1d") -> tuple[Bar, ...]:
    return tuple(
        Bar(
            symbol=symbol,
            timeframe=tf,
            ts_event=int(r[0]),
            ts_init=int(r[6]) + 1,
            open=D(r[1]),
            high=D(r[2]),
            low=D(r[3]),
            close=D(r[4]),
            volume=D(r[5]),
        )
        for r in rows
        if int(r[6]) + 1 <= clock and D(r[3]) > 0
    )


def preview(row: list[Any], clock: int) -> dict[str, Any]:
    return dict(
        ts_event=row[0],
        time=row[0] // 1000,
        ts_init=clock,
        ends=int(row[6]) + 1,
        open=float(row[1]),
        high=float(row[2]),
        low=float(row[3]),
        close=float(row[4]),
        volume=float(row[5]),
        is_final=int(row[6]) < clock,
        actions=[],
        hist=None,
    )


def attach_funding(bars: tuple[Bar, ...], events: list[dict[str, Any]]) -> tuple[Bar, ...]:
    # Settlement timestamps can trail the nominal hour by a few milliseconds.
    if not bars:
        return ()
    times = [int(e["fundingTime"]) // 60000 * 60000 for e in events]
    start, end = bars[0].ts_event, bars[-1].ts_init
    bounds = [start, *[t for t in times if start <= t < end], end]
    if any(b - a > 28800000 for a, b in zip(bounds, bounds[1:], strict=False)) or (
        not times and end - start >= 28800000
    ):
        raise ValueError("歷史資金費資料缺漏，暫停永續回測。")
    result: list[Bar] = []
    j = 0
    for b in bars:
        opening = later = rate = D(0)
        while j < len(events) and times[j] < b.ts_init:
            if times[j] >= b.ts_event:
                r = D(events[j]["fundingRate"])
                rate += r
                unit = r * D(events[j].get("markPrice") or b.open)
                if times[j] == b.ts_event:
                    opening += unit
                else:
                    later += unit
            j += 1
        result.append(replace(b, funding_rate=rate, funding_open_unit=opening, funding_later_unit=later))
    return tuple(result)


def funding(symbol: str, start: int, end: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    while start < end:
        chunk = fetch(PERP + "fundingRate", symbol=symbol, startTime=start, endTime=end - 1, limit=1000)
        if not chunk:
            break
        out.extend(chunk)
        if len(chunk) < 1000:
            break
        start = int(chunk[-1]["fundingTime"]) + 1
    return out


def crypto_history(inst: Instrument, tf: str, count: int, clock: int) -> History:
    perp = inst.market == MarketType.CRYPTO_PERP
    ticker = inst.symbol.replace("/", "")
    url = (PERP if perp else SPOT) + "klines"
    end = clock // timeframe_to_ms(tf) * timeframe_to_ms(tf) - 1
    rows: list[list[Any]] = []
    while len(rows) < count:
        limit = min(count - len(rows), 1000)
        chunk = fetch(url, symbol=ticker, interval=tf, endTime=end, limit=limit)
        if not chunk:
            break
        rows = chunk + rows
        if len(chunk) < limit:
            break
        end = int(chunk[0][0]) - 1
    bars = closed_bars(rows, inst.symbol, clock, tf)
    if perp and bars:
        bars = attach_funding(bars, funding(ticker, bars[0].ts_event, bars[-1].ts_init))
    return bars, ()


def yahoo(symbol: str, tf: str, short: bool, *, period: tuple[int, int] | None = None) -> dict[str, Any]:
    if tf == "4h":
        raise ValueError("股票盤中週期最高可選 1 小時。")
    span = {"1m": "7d", "1h": "2y", "1d": "10y"}.get(tf, "60d")
    bounds: dict[str, str | int] = {"range": ("5d" if tf == "1d" else "1d") if short else span}
    if period is not None:
        bounds = {"period1": period[0], "period2": period[1]}
    data = fetch(STOCK + symbol, interval=tf, events="div,splits", **bounds)
    result = data["chart"]["result"]
    if not result or not result[0].get("timestamp"):
        raise ValueError("該標的沒有可用 K 棒")
    return result[0]


def stock_rows(data: dict[str, Any], inst: Instrument, tf: str) -> list[list[Any]]:
    q = data["indicators"]["quote"][0]
    tw = inst.market == MarketType.TW_EQUITY
    session = (270 if tw else 390) * 60000
    current = data["meta"]["currentTradingPeriod"]["regular"]
    out: list[list[Any]] = []
    opening = 0
    day = -1
    for i, stamp in enumerate(data["timestamp"]):
        vals = [q[k][i] for k in ("open", "high", "low", "close", "volume")]
        if None in vals or min(vals[:4]) <= 0:
            continue
        t = int(stamp) * 1000
        if day != t // DAY:
            day = t // DAY
            opening = t
            if day == current["start"] // 86400:
                opening = current["start"] * 1000
        if t < opening or t >= opening + session:
            continue
        # Yahoo sometimes appends a separate last-trade point inside the current interval.
        if (t - opening) % timeframe_to_ms(tf):
            continue
        o, h, low, c, v = map(D, vals)
        end = min(t + timeframe_to_ms(tf), opening + session)
        out.append([t, o, max(h, o, c), min(low, o, c), c, v, end - 1])
    if not out:
        raise ValueError("沒有可用的股票行情")
    return out


def stock_history(inst: Instrument, tf: str, count: int, clock: int) -> History:
    period = None
    if tf == "1d" and (clock // DAY < now() // DAY or count > 2200):
        # Anchor older daily queries to the requested end. Allow for weekends and holidays.
        first = max(0, clock - (count * 2 + 30) * DAY)
        period = (first // 1000, clock // 1000)
    data = yahoo(inst.symbol, tf, False, period=period)
    rows = stock_rows(data, inst, tf)
    bars = closed_bars(rows, inst.symbol, clock, tf)[-count:]
    dividends = {
        int(d["date"]) // 86400: D(d["amount"])
        for d in data.get("events", {}).get("dividends", {}).values()
    }
    actions: list[CorporateAction] = []
    for b in bars:
        div = dividends.pop(b.ts_event // DAY, None)
        if div:
            actions.append(
                CorporateAction(
                    symbol=inst.symbol, ex_ts=b.ts_event, action_type="DIVIDEND", cash_dividend=div
                )
            )
    return bars, tuple(actions)


@lru_cache(maxsize=64)
def finmind(dataset: str, code: str, hour: int) -> list[dict[str, Any]]:
    # Whole history per stock, refreshed at most hourly: backtests slice it instead of spending
    # the anonymous quota on every parameter change.
    data = fetch(FINMIND, dataset=dataset, data_id=code, start_date="1990-01-01")
    if data.get("status") != 200:
        raise ValueError(data.get("msg") or "FinMind 暫時無法提供資料")
    rows: list[dict[str, Any]] = data["data"]
    return rows


def finmind_history(inst: Instrument, count: int, clock: int) -> History:
    """Taiwan daily bars from FinMind, stamped like Yahoo: 09:00-13:30 Asia/Taipei."""
    code = inst.symbol.split(".")[0]
    hour = now() // HOUR
    rows: list[list[Any]] = []
    for p in finmind("TaiwanStockPrice", code, hour):
        o, h, low, c, v = (D(p[k]) for k in ("open", "max", "min", "close", "Trading_Volume"))
        if min(o, h, low, c) <= 0:
            continue
        t = (date.fromisoformat(p["date"]).toordinal() - EPOCH) * DAY + HOUR
        rows.append([t, o, max(h, o, c), min(low, o, c), c, v, t + 270 * 60000 - 1])
    bars = closed_bars(rows, inst.symbol, clock)[-count:]
    if not bars:
        raise ValueError("FinMind 沒有可用的日 K")
    days = {b.ts_event // DAY: b.ts_event for b in bars}
    actions: list[CorporateAction] = []
    for e in finmind("TaiwanStockDividendResult", code, hour):
        ts = days.get(date.fromisoformat(e["date"]).toordinal() - EPOCH)
        if ts is None:
            continue
        if "權" in e["stock_or_cache_dividend"]:
            # Stock dividends lower the share price like a split; a combined 權息 event is booked
            # wholly as a split, which keeps position value continuous.
            ratio = D(e["before_price"]) / D(e["after_price"])
            act = CorporateAction(symbol=inst.symbol, ex_ts=ts, action_type="SPLIT", split_ratio=ratio)
        else:
            cash = D(e["stock_and_cache_dividend"])
            act = CorporateAction(symbol=inst.symbol, ex_ts=ts, action_type="DIVIDEND", cash_dividend=cash)
        actions.append(act)
    return bars, tuple(actions)


@lru_cache(maxsize=24)
def history(asset: str, tf: str, count: int, minute: int) -> tuple[*History, str]:
    inst = resolve(asset)
    clock = minute * 60000
    if inst.market in (MarketType.CRYPTO_SPOT, MarketType.CRYPTO_PERP):
        return (*crypto_history(inst, tf, count, clock), "Binance")
    if inst.market == MarketType.TW_EQUITY and tf == "1d":
        try:
            return (*finmind_history(inst, count, clock), "FinMind")
        except (ValueError, KeyError, TypeError, ArithmeticError):
            pass
    return (*stock_history(inst, tf, count, clock), "Yahoo Finance")


@lru_cache(maxsize=64)
def quote(asset: str, tf: str, bucket: int) -> dict[str, Any]:
    inst = resolve(asset)
    if inst.market in (MarketType.CRYPTO_SPOT, MarketType.CRYPTO_PERP):
        url = PERP if inst.market == MarketType.CRYPTO_PERP else SPOT
        ticker = inst.symbol.replace("/", "")
        rows = fetch(url + "klines", symbol=ticker, interval=tf, limit=2)
        if not rows:
            raise ValueError("沒有最新報價")
        last = fetch(url + "trades", symbol=ticker, limit=1)[-1]
        ts = int(last["time"])
        price = D(last["price"])
        active = True
    else:
        data = yahoo(inst.symbol, tf, True)
        rows = stock_rows(data, inst, tf)
        meta = data["meta"]
        ts = meta["regularMarketTime"] * 1000
        price = D(meta["regularMarketPrice"])
        regular = meta["currentTradingPeriod"]["regular"]
        active = regular["start"] <= now() // 1000 < regular["end"]
    row = rows[-1]
    clock = now()
    if row[0] <= ts <= row[6]:
        row[4] = price
        row[2] = max(D(row[2]), price)
        row[3] = min(D(row[3]), price)
    return {
        "asset": asset,
        "tf": tf,
        "price": str(price),
        "timestamp": ts,
        "active": active,
        "bar": preview(row, clock),
        "previous": rows[-2][0] if len(rows) > 1 else None,
    }
