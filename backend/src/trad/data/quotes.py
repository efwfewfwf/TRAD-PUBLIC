"""Curated daily price snapshots and in-memory CSV imports."""

import csv
import io
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

from trad.domain.models import Bar, CorporateAction, Instrument
from trad.domain.types import D, MarketType

ASSETS = {
    "BTC": "Bitcoin",
    "ETH": "Ethereum",
    "SOL": "Solana",
    "BNB": "BNB",
    "XRP": "XRP",
    "DOGE": "Dogecoin",
    "2330.TW": "台積電",
    "0050.TW": "元大台灣 50",
    "2317.TW": "鴻海",
    "2454.TW": "聯發科",
    "2308.TW": "台達電",
    "2881.TW": "富邦金",
    "AAPL": "Apple",
    "NVDA": "NVIDIA",
    "MSFT": "Microsoft",
    "TSLA": "Tesla",
    "SPY": "S&P 500",
    "QQQ": "Nasdaq 100",
}
CRYPTO = {"BTC", "ETH", "SOL", "BNB", "XRP", "DOGE"}


def instrument(asset: str) -> Instrument:
    if asset not in ASSETS:
        raise ValueError("請選擇清單內的商品")
    if asset in CRYPTO:
        return Instrument.for_symbol(asset + "/USDT", MarketType.CRYPTO_SPOT)
    if asset.endswith(".TW"):
        return Instrument.for_symbol(asset, MarketType.TW_EQUITY, odd_lot=True)
    return Instrument.for_symbol(asset, MarketType.US_EQUITY)


def read_rows(
    reader: csv.DictReader[str], symbol: str, uploaded: bool
) -> tuple[tuple[Bar, ...], tuple[CorporateAction, ...]]:
    bars: list[Bar] = []
    actions: list[CorporateAction] = []
    clock = int(datetime.now(UTC).timestamp() * 1000)
    for r in reader:
        if uploaded:
            day = r["timestamp"].strip()
            stamp = int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=UTC).timestamp() * 1000)
            init = stamp + 86_400_000
        else:
            stamp, init = int(r["ts_event"]), int(r["ts_init"])
        if init > clock or (bars and stamp < bars[-1].ts_init) or len(bars) >= 10000:
            raise ValueError("日線須已收盤、日期遞增且不重複，最多 10000 根")
        bars.append(
            Bar(
                symbol=symbol,
                timeframe="1d",
                ts_event=stamp,
                ts_init=init,
                open=D(r["open"]),
                high=D(r["high"]),
                low=D(r["low"]),
                close=D(r["close"]),
                volume=D(r["volume"]),
            )
        )
        dividend = D(r.get("dividend") or "0")
        if dividend:
            actions.append(
                CorporateAction(symbol=symbol, ex_ts=stamp, action_type="DIVIDEND", cash_dividend=dividend)
            )
    return tuple(bars), tuple(actions)


@cache
def snapshot(asset: str) -> tuple[tuple[Bar, ...], tuple[CorporateAction, ...]]:
    inst = instrument(asset)
    path = Path(__file__).parents[1] / ("btc_spot.csv" if asset == "BTC" else f"quotes/{asset}.csv")
    with path.open(encoding="ascii") as f:
        return read_rows(csv.DictReader(f), inst.symbol, False)


def uploaded_csv(text: str, symbol: str) -> tuple[tuple[Bar, ...], tuple[CorporateAction, ...]]:
    try:
        return read_rows(csv.DictReader(io.StringIO(text.strip().lstrip("\ufeff"))), symbol, True)
    except (KeyError, AttributeError, TypeError, csv.Error, ArithmeticError, ValueError) as exc:
        raise ValueError("請檢查 CSV 欄名、日期順序、已收盤狀態及 OHLCV 數值") from exc
