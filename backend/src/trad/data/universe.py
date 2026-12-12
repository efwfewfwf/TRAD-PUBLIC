"""Refresh the bundled market directory from public sources."""

import csv
import io
import json
import re
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen


def fetch(url: str) -> bytes:
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=25) as f:
        return f.read()


def collect() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for perp, url in [
        (
            False,
            "https://data-api.binance.vision/api/v3/exchangeInfo?symbolStatus=TRADING&showPermissionSets=false",
        ),
        (True, "https://fapi.binance.com/fapi/v1/exchangeInfo"),
    ]:
        for s in json.loads(fetch(url))["symbols"]:
            if s["status"] != "TRADING" or (perp and s["contractType"] != "PERPETUAL"):
                continue
            base, quote = s["baseAsset"], s["quoteAsset"]
            if not perp and not s.get("isSpotTradingAllowed", True):
                continue
            if s["symbol"] != base + quote:
                continue
            filters: dict[str, Any] = {f["filterType"]: f for f in s["filters"]}
            label = ("PERP:" if perp else "SPOT:") + base + "/" + quote
            if not perp and quote == "USDT" and base in ("BTC", "ETH", "SOL", "BNB", "XRP", "DOGE"):
                label = base
            out[label] = ["Binance", filters["LOT_SIZE"]["stepSize"], filters["PRICE_FILTER"]["tickSize"]]
    tw = json.loads(fetch("https://api.finmindtrade.com/api/v4/data?dataset=TaiwanStockInfo"))["data"]
    for stock in sorted(tw, key=lambda s: s["date"]):
        if stock["type"] in ("twse", "tpex") and re.fullmatch("[0-9A-Z]{4,7}", stock["stock_id"]):
            out[stock["stock_id"] + (".TW" if stock["type"] == "twse" else ".TWO")] = [stock["stock_name"]]
    raw = fetch("https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqtraded.txt").decode("utf-8", "replace")
    for r in csv.DictReader(io.StringIO(raw), delimiter="|"):
        if (
            r["Test Issue"] == "N"
            and r["Nasdaq Traded"] == "Y"
            and re.fullmatch("[A-Z0-9.-]+", r["Symbol"])
        ):
            ticker = r["Symbol"].replace(".", "-")
            out[("US:" if ticker in out else "") + ticker] = [r["Security Name"]]
    return out


if __name__ == "__main__":
    entries = collect()
    print(
        len(entries),
        [sum(k.startswith(p) for k in entries) for p in ("PERP:", "SPOT:")],
        sum(k.endswith((".TW", ".TWO")) for k in entries),
    )
    assert len(entries) > 7000 and "6488.TWO" in entries and "PERP:BTC/USDT" in entries
    Path(__file__).with_name("directory.json").write_text(
        json.dumps(entries, ensure_ascii=False), encoding="utf8"
    )
