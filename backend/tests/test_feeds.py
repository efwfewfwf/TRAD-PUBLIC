from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from trad.data import feeds
from trad.server import app


def test_full_directory() -> None:
    listing = TestClient(app).get("/api/markets").json()
    assert len(listing) > 5000
    assert feeds.resolve("BTC").symbol == "BTC/USDT"
    assert feeds.resolve("US:BTC").quote_currency == "USD"
    for symbol in ("AMD", "6488.TWO", "SPOT:ADA/USDT", "PERP:BTC/USDT", "2330.TW"):
        assert symbol in listing
    with pytest.raises(ValueError):
        feeds.resolve("../bad")
    assert feeds.resolve("PERP:BTC/USDT").quote_currency == "USDT"


def test_no_open_candle_in_history() -> None:
    rows = [[0, "10", "12", "9", "11", "8", 86399999], [86400000, "11", "14", "10", "13", "6", 172799999]]
    bars = feeds.closed_bars(rows, "ADA/USDT", 90000000)
    assert len(bars) == 1 and bars[0].ts_init == 86400000
    live = feeds.preview(rows[-1], 90000000)
    assert live["close"] == 13 and not live["is_final"]
    funded = feeds.attach_funding(
        bars,
        [
            {"fundingTime": 1, "fundingRate": "0.001", "markPrice": "10"},
            {"fundingTime": 28800000, "fundingRate": "0.002", "markPrice": "11"},
            {"fundingTime": 57600000, "fundingRate": "-0.001", "markPrice": "10"},
        ],
    )
    assert funded[0].funding_open_unit == Decimal("0.010")
    assert funded[0].funding_later_unit == Decimal("0.012")
    with pytest.raises(ValueError):
        feeds.attach_funding(bars, [])


def test_save_program_validation() -> None:
    c = TestClient(app)
    p = c.get("/api/catalog").json()["programs"][0]
    p["title"] = "My study"
    assert c.post("/api/strategy", json=p).json()["title"] == "My study"
    p["entry"]["rules"][0]["left"] = "not_here.value"
    assert c.post("/api/strategy", json=p).status_code == 422
    assert c.post("/api/backtest", json={"asset": "PERP:BTC/USDT", "csv": "bad"}).status_code == 422


def test_minute_count_and_causality(monkeypatch: pytest.MonkeyPatch) -> None:
    from dataclasses import replace

    from trad.analytics.audit_guards import audit_strategy_lookahead
    from trad.server import Settings, load_bars
    from trad.strategy.program import PROGRAMS

    data = tuple(
        replace(b, ts_event=i * 900000, ts_init=(i + 1) * 900000, timeframe="15m")
        for i, b in enumerate(load_bars()[-850:])
    )

    def fixture(asset: str, tf: str, count: int, minute: int) -> tuple[*feeds.History, str]:
        assert asset == "BTC" and tf == "15m" and count == 675
        return data, (), "Binance"

    monkeypatch.setattr(feeds, "history", fixture)
    c = TestClient(app)
    payload = {"asset": "BTC", "timeframe": "15m", "count": 500, "program": PROGRAMS[0].model_dump()}
    response = c.post("/api/backtest", json=payload)
    assert response.status_code == 200
    result = response.json()
    assert len(result["bars"]) == 500
    assert result["bars"][0]["ts_event"] == 350 * 900000
    assert result["bars"][-1]["ts_init"] == 850 * 900000
    assert audit_strategy_lookahead(data, Settings.model_validate(payload).strategy()).passed
    for patch in ({"count": 0}, {"count": 3001}, {"timeframe": "2s"}):
        assert c.post("/api/backtest", json={**payload, **patch}).status_code == 422


def test_perp_ledger_and_entry_funding() -> None:
    from dataclasses import replace

    from trad.domain.models import CostProfile
    from trad.engine.backtester import run_backtest
    from trad.server import Settings, load_bars

    inst = feeds.resolve("PERP:BTC/USDT")
    cost = replace(CostProfile.for_market(inst.market), max_leverage=Decimal(1))
    bars = tuple(
        replace(
            b,
            funding_open_unit=Decimal("0.2"),
            funding_later_unit=Decimal("0.1"),
            funding_rate=Decimal("0.0001"),
        )
        for b in load_bars()[-900:]
    )
    result = run_backtest(bars, Settings().strategy(), instrument=inst, cost_profile=cost)
    assert result.trades
    for t in result.trades:
        if t.exit_reason.value == "SIGNAL_EXIT":
            assert t.funding_pnl == -t.qty * Decimal("0.3") * t.bars_held
    assert sum(t.funding_pnl for t in result.trades) < 0
