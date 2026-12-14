from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from trad.analytics.audit_guards import audit_strategy_lookahead
from trad.data import feeds
from trad.server import Settings, app, load_bars

client = TestClient(app)
perp = "PERP:BTC/USDT"


def stamp(day: str) -> int:
    return int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp()) * 1000


def test_date_window_warmup_and_prefix() -> None:
    payload = {"start_date": "2024-02-01", "end_date": "2024-02-29"}
    response = client.post("/api/backtest", json=payload)
    assert response.status_code == 200, response.text[:250]
    result = response.json()
    assert len(result["bars"]) == 29
    assert result["bars"][0]["ts_event"] == stamp("2024-02-01")
    assert result["bars"][0]["ma"] is not None
    assert result["bars"][-1]["ts_init"] == stamp("2024-03-01")
    assert all(
        stamp("2024-02-01") <= t["entry"] <= t["exit"] < stamp("2024-03-01") for t in result["trades"]
    )
    longer = client.post("/api/backtest", json={**payload, "end_date": "2024-05-01"}).json()
    assert longer["bars"][:29] == result["bars"]


def test_stock_trading_days_and_short_range() -> None:
    window = {"asset": "AAPL", "start_date": "2024-02-03", "end_date": "2024-02-06"}
    response = client.post("/api/backtest", json=window)
    assert response.status_code == 200
    bars = response.json()["bars"]
    assert [b["ts_event"] // feeds.DAY for b in bars] == [
        stamp(day) // feeds.DAY for day in ("2024-02-05", "2024-02-06")
    ]
    weekend = client.post("/api/backtest", json={**window, "end_date": "2024-02-04"})
    assert weekend.status_code == 422 and "收盤" in weekend.json()["detail"]


def test_intraday_older_than_latest_count(monkeypatch: pytest.MonkeyPatch) -> None:
    start = stamp("2024-03-03")
    hour = 3600000

    def fixture(asset: str, tf: str, count: int, minute: int) -> tuple[*feeds.History, str]:
        assert asset == "BTC" and tf == "1h" and count == 175 + 24
        assert minute * 60000 == start + feeds.DAY
        return tuple(
            replace(b, ts_event=start + (i - 175) * hour, ts_init=start + (i - 174) * hour, timeframe=tf)
            for i, b in enumerate(load_bars()[:201])
        ), (), "Binance"

    monkeypatch.setattr(feeds, "history", fixture)
    payload = {"start_date": "2024-03-03", "end_date": "2024-03-03", "timeframe": "1h"}
    response = client.post("/api/backtest", json=payload)
    assert response.status_code == 200
    bars = response.json()["bars"]
    assert len(bars) == 24 and bars[0]["ts_event"] == start
    assert bars[-1]["ts_init"] == start + feeds.DAY


def test_invalid_ranges_and_leverage() -> None:
    for fields in (
        {"start_date": "2024-02-01"},
        {"end_date": "2024-02-01"},
        {"start_date": "2024-02-30", "end_date": "2024-03-31"},
        {"start_date": "2024-03-31", "end_date": "2024-02-01"},
        {"start_date": "2024-01-01", "end_date": "2024-01-31", "count": 40},
        {"start_date": "2024-01-01", "end_date": "2024-01-31", "timeframe": "1m"},
        {"asset": "BTC", "leverage": 2},
        {"asset": "AAPL", "leverage": 2},
        {"asset": "2330.TW", "leverage": 2},
        *({"asset": perp, "leverage": v} for v in [True, 0, -1, 2.5, 21]),
    ):
        assert client.post("/api/backtest", json=fields).status_code == 422


def test_perpetual_position_size_costs_and_margin(monkeypatch: pytest.MonkeyPatch) -> None:
    data = tuple(
        replace(
            b,
            funding_open_unit=Decimal("0.2"),
            funding_later_unit=Decimal("0.1"),
            funding_rate=Decimal("0.0001"),
        )
        for b in load_bars()[-900:]
    )

    def fixture(asset: str, tf: str, count: int, minute: int) -> tuple[*feeds.History, str]:
        return data, (), "Binance"

    monkeypatch.setattr(feeds, "history", fixture)
    payload = {"asset": perp, "count": 725}
    baseline = client.post("/api/backtest", json=payload).json()
    one = client.post("/api/backtest", json={**payload, "leverage": 1})
    assert one.status_code == 200 and one.json() == baseline
    three = client.post("/api/backtest", json={**payload, "leverage": 3}).json()
    assert three["leverage"] == 3 and three["net"] != baseline["net"]
    first, boosted = baseline["trades"][0], three["trades"][0]
    assert first["entry"] == boosted["entry"] and boosted["leverage"] == 3
    assert Decimal(boosted["qty"]) >= 3 * Decimal(first["qty"])
    assert Decimal(boosted["cost"]) > Decimal(first["cost"])
    assert abs(Decimal(boosted["funding"])) > abs(Decimal(first["funding"]))
    assert abs(
        Decimal(boosted["margin"]) * 3 - Decimal(boosted["qty"]) * Decimal(boosted["buy"])
    ) < Decimal("0.0001")
    high = client.post("/api/backtest", json={**payload, "leverage": 20, "stop": 5}).json()
    assert high["trades"] and all(1 <= t["leverage"] < 20 for t in high["trades"])
    assert all(Decimal(t["margin"]) > 0 for t in high["trades"])
    assert audit_strategy_lookahead(data, Settings().strategy()).passed


def test_leveraged_gap_liquidation_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    data = list(load_bars()[-900:])

    def fixture(asset: str, tf: str, count: int, minute: int) -> tuple[*feeds.History, str]:
        return tuple(data), (), "Binance"

    monkeypatch.setattr(feeds, "history", fixture)
    payload = {"asset": perp, "count": 725, "leverage": 3}
    trades = client.post("/api/backtest", json=payload).json()["trades"]
    trade = next(t for t in trades if t["held"] > 2 and t["leverage"] == 3)
    index = next(i for i, b in enumerate(data) if b.ts_event == trade["entry"]) + 1
    crash = data[index]
    price = Decimal(trade["buy"]) / 2
    data[index] = replace(crash, open=price, low=price, high=price, close=price)
    result = client.post("/api/backtest", json=payload).json()
    assert result["liquidations"] == 1
    liquidation = next(t for t in result["trades"] if t["reason"] == "LIQUIDATION")
    assert liquidation["exit"] == crash.ts_event
    assert Decimal(liquidation["net"]) < 0
    assert "SELL" in next(b for b in result["bars"] if b["ts_event"] == crash.ts_event)["actions"]


def test_date_window_today_excludes_unclosed_bar(monkeypatch: pytest.MonkeyPatch) -> None:
    bars = load_bars()
    clock = stamp("2024-03-05") + feeds.DAY // 2
    monkeypatch.setattr(feeds, "now", lambda: clock)
    dates = {"start_date": "2024-03-01", "end_date": "2024-03-05"}
    result = client.post("/api/backtest", json=dates).json()
    assert len(result["bars"]) == 4
    assert result["bars"][-1]["ts_init"] == max(b.ts_init for b in bars if b.ts_init <= clock)
    future = client.post("/api/backtest", json={**dates, "end_date": "2024-03-06"})
    assert future.status_code == 422


def test_csv_warmup_and_date_filtering() -> None:
    rows = ["timestamp,open,high,low,close,volume"]
    for b in load_bars()[:300]:
        day = datetime.fromtimestamp(b.ts_event // 1000, UTC).date().isoformat()
        rows.append(f"{day},{b.open},{b.high},{b.low},{b.close},{b.volume}")
    payload = {"csv": "\n".join(rows), "start_date": "2017-11-15", "end_date": "2018-03-21"}
    response = client.post("/api/backtest", json=payload)
    assert response.status_code == 200
    result = response.json()
    assert result["notices"] and result["bars"][0]["ts_event"] == load_bars()[175].ts_event
    assert result["bars"][-1]["ts_init"] == stamp("2018-03-22")


def test_stock_history_uses_selected_historical_end(monkeypatch: pytest.MonkeyPatch) -> None:
    query: dict[str, object] = {}
    last = stamp("2012-06-01")

    def capture(url: str, **params: object) -> None:
        query.update(params)
        raise ValueError("mock response")

    monkeypatch.setattr(feeds, "fetch", capture)
    with pytest.raises(ValueError, match="mock response"):
        feeds.stock_history(feeds.resolve("AAPL"), "1d", 225, last)
    assert query.get("period2") == last // 1000
    assert "period1" in query and "range" not in query
