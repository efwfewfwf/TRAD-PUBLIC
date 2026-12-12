import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from trad.analytics.audit_guards import audit_strategy_lookahead
from trad.data.adjuster import build_causal_adjusted_frame
from trad.server import Settings, app, load_bars
from trad.strategy.dsl import evaluate_strategy_frame


def test_local_api_boundaries() -> None:
    client = TestClient(app)
    for path in ("/api/unknown", "/api/orders", "/docs", "/.env"):
        assert client.get(path).status_code == 404
    for field in ("custom_strategy", "api_key", "leverage", "allow_short", "source"):
        assert client.post("/api/backtest", json={field: True}).status_code == 422
    assert client.post("/api/backtest", json={"period": 0}).status_code == 422
    assert (
        client.post("/api/backtest", json={}, headers={"Origin": "https://example.com"}).status_code == 403
    )
    assert client.get("/", headers={"Host": "evil.invalid"}).status_code == 400


@pytest.mark.parametrize("period", [150, 200])
def test_signals(period: int) -> None:
    bars = load_bars()
    assert all(b.ts_init == b.ts_event + 86_400_000 for b in bars)
    assert all(a.ts_init == b.ts_event for a, b in zip(bars, bars[1:], strict=False))
    cfg = Settings(period=period).strategy()
    assert not cfg.allow_short
    audit = audit_strategy_lookahead(bars, cfg)
    assert audit.passed and len(audit.cut_points_checked) == 2
    full = evaluate_strategy_frame(build_causal_adjusted_frame(bars, []), cfg)
    prefix = evaluate_strategy_frame(build_causal_adjusted_frame(bars[:700], []), cfg)
    for key, series in prefix.indicator_series.items():
        np.testing.assert_allclose(series, full.indicator_series[key][:700], equal_nan=True)


def test_results() -> None:
    client = TestClient(app)
    result = client.post("/api/backtest", json={}).json()
    json.dumps(result, allow_nan=False)
    assert result["long"] > 0 and result["short"] == 0
    assert result["net"] < result["gross"]
    assert result["gate"] in {"FAIL", "WARN_LOW_SAMPLE", "PASS"}
    assert result["bars"][-1]["ma"] is not None
    assert any(b["actions"] for b in result["bars"])
    changed = client.post("/api/backtest", json={"period": 200, "years": 1}).json()
    assert len(changed["bars"]) == 365
    assert changed["bars"][-1]["ma"] != result["bars"][-1]["ma"]


def test_intraday_stop_marker() -> None:
    from trad.domain.models import Instrument
    from trad.domain.types import MarketType
    from trad.engine.backtester import run_backtest

    settings = Settings(stop=1, years=5)
    strategy = settings.strategy()
    data = load_bars()[-1825 - strategy.warmup_bars :]
    bt = run_backtest(data, strategy, instrument=Instrument.for_symbol("BTC/USDT", MarketType.CRYPTO_SPOT))
    stops = [fill.ts_filled for fill in bt.fills if fill.reason == "STOP_LOSS"]
    assert stops
    report = TestClient(app).post("/api/backtest", json=settings.model_dump()).json()
    sales = {bar["ts_init"] for bar in report["bars"] if "SELL" in bar["actions"]}
    assert set(stops) <= sales


def test_chart_series_and_strategy_filter() -> None:
    client = TestClient(app)
    base = client.post("/api/backtest", json={"years": 1}).json()
    row = base["bars"][-1]
    assert all(
        isinstance(row[k], float)
        for k in ("sma20", "ema20", "upper", "mid", "lower", "rsi", "dif", "dea", "hist", "k", "d", "j")
    )
    assert row["lower"] <= row["mid"] <= row["upper"]
    assert row["hist"] == pytest.approx(row["dif"] - row["dea"])
    assert row["sma20"] == pytest.approx(sum(x["close"] for x in base["bars"][-20:]) / 20)
    assert 0 <= row["rsi"] <= 100
    settings = Settings(average="EMA", rsi_min=55, take_profit=4, cooldown=5)
    cfg = settings.strategy()
    assert cfg.risk_exits.atr_take_profit_mult == 4 and cfg.risk_exits.cooldown_bars == 5
    bars = load_bars()[-900:]
    audit = audit_strategy_lookahead(bars, cfg)
    assert audit.passed and audit.cut_points_checked
    result = evaluate_strategy_frame(build_causal_adjusted_frame(bars, []), cfg)
    rsi = result.indicator_series["chart_strength.value"]
    assert result.entry_long.any() and np.all(rsi[result.entry_long] >= 55)
    assert cfg.indicators[0].name == "EMA"


def test_backtest_inputs_and_cost_floor() -> None:
    client = TestClient(app)
    for key, value in (
        ("capital", 0),
        ("cap", 101),
        ("fee_bps", 9),
        ("slip_bps", 4),
        ("average", "invalid"),
        ("rsi_min", 101),
        ("take_profit", -1),
        ("cooldown", -1),
    ):
        assert client.post("/api/backtest", json={key: value}).status_code == 422
    base = client.post("/api/backtest", json={"capital": 50000}).json()
    assert float(base["ending_equity"]) == pytest.approx(50000 * (1 + base["net"]), abs=0.01)
    costly = client.post("/api/backtest", json={"capital": 50000, "fee_bps": 30, "slip_bps": 15}).json()
    assert costly["net"] < base["net"]
    small = client.post("/api/backtest", json={"capital": 50000, "cap": 5}).json()
    assert small["net"] != base["net"]
    json.dumps(small, allow_nan=False)


def test_markets_and_editor() -> None:
    client = TestClient(app)
    catalog = client.get("/api/catalog").json()
    assert len(catalog["specs"]) >= 16
    assert len(catalog["programs"]) >= 5
    for asset, ccy in [("2330.TW", "TWD"), ("NVDA", "USD"), ("ETH", "USDT")]:
        result = client.post(
            "/api/backtest", json={"asset": asset, "program": catalog["programs"][0]}
        ).json()
        assert result["currency"] == ccy
        assert result["long"] == len(result["trades"]) and result["short"] == 0
        assert result["trades"]
        events = {b["ts_event"] for b in result["bars"]}
        assert all(t["entry"] in events and t["exit"] in events for t in result["trades"])
        assert all(b["ts_event"] < b["ts_init"] for b in result["bars"])
        json.dumps(result, allow_nan=False)
    for program in catalog["programs"]:
        cfg = Settings.model_validate({"program": program}).strategy()
        assert not cfg.allow_short
        bars = load_bars()[-900:]
        audit = audit_strategy_lookahead(bars, cfg)
        assert audit.passed and audit.cut_points_checked
        full = evaluate_strategy_frame(build_causal_adjusted_frame(bars, []), cfg)
        sub = evaluate_strategy_frame(build_causal_adjusted_frame(bars[:600], []), cfg)
        for k, v in sub.indicator_series.items():
            np.testing.assert_allclose(v, full.indicator_series[k][:600], equal_nan=True)
    assert client.post("/api/backtest", json={"asset": "../data"}).status_code == 422
    assert (
        client.post("/api/backtest", json={"csv": "timestamp,open,high,low,close,volume"}).status_code
        == 422
    )


def test_formula_guard() -> None:
    client = TestClient(app)
    for expression in [
        "close[-1]",
        "shift(close,-1)",
        "open('file')",
        "close.__class__",
        "ema(close, 900000)",
    ]:
        assert client.post("/api/formula", json={"code": expression}).status_code == 422
    for expression in [
        "(ema(close,12)-ema(close,26))/atr(14)",
        "def indicator(close):\n    return sma(close, 20)",
    ]:
        response = client.post("/api/formula", json={"code": expression})
        assert response.json()["cuts"] == [120, 180, 230]


def test_csv_and_study_catalog() -> None:
    from datetime import UTC, datetime

    from trad.strategy.program import PROGRAMS, SPECS, Study

    rows = ["timestamp,open,high,low,close,volume"]
    for bar in load_bars()[-500:]:
        day = datetime.fromtimestamp(bar.ts_event // 1000, UTC).date()
        rows.append(f"{day},{bar.open},{bar.high},{bar.low},{bar.close},{bar.volume}")
    client = TestClient(app)
    result = client.post("/api/backtest", json={"csv": "\n".join(rows)}).json()
    assert len(result["bars"]) == 325
    assert client.post("/api/backtest", json={"csv": "\n".join(rows + [rows[-1]])}).status_code == 422
    bars = load_bars()[-800:]
    df = build_causal_adjusted_frame(bars, [])
    for name, spec in SPECS.items():
        program = PROGRAMS[0].model_copy(deep=True)
        program.studies.append(Study(name=name, alias="extra"))
        cfg = Settings(program=program).strategy()
        result_eval = evaluate_strategy_frame(df, cfg)
        prefix = evaluate_strategy_frame(df.head(550), cfg)
        for output in spec.outputs:
            key = "extra." + output
            np.testing.assert_allclose(
                prefix.indicator_series[key], result_eval.indicator_series[key][:550], equal_nan=True
            )
    response = client.post(
        "/api/backtest", json={"asset": "DOGE", "program": PROGRAMS[0].model_dump()}
    ).json()
    assert response["precision"] >= 4
    assert response["trades"] and all("return_on_capital" in t for t in response["trades"])
