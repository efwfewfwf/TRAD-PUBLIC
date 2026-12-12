"""Local multi-market backtesting service."""

import math
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from trad.analytics.metrics import compute_quant_metrics
from trad.api.csrf import CrossSiteWriteGuard
from trad.api.heavy import HeavyWorkLimiter
from trad.data import feeds
from trad.data.adjuster import build_causal_adjusted_frame
from trad.data.quotes import ASSETS, instrument, snapshot, uploaded_csv
from trad.domain.models import Bar, CostProfile
from trad.domain.types import D, MarketType
from trad.engine.backtester import run_backtest
from trad.indicators.expression import certify
from trad.strategy.dsl import (
    ConditionLeaf,
    IndicatorInstance,
    PositionSizingConfig,
    RiskExitConfig,
    RuleGroup,
    StrategyConfig,
)
from trad.strategy.program import PROGRAMS, SPECS, Formula, Program

SERIES = {
    "sma20": "simple.value",
    "ema20": "exponential.value",
    "upper": "bands.upper",
    "lower": "bands.lower",
    "mid": "bands.mid",
    "rsi": "strength.value",
    "dif": "momentum.macd",
    "dea": "momentum.signal",
    "hist": "momentum.hist",
    "k": "stoch.k",
    "d": "stoch.d",
    "j": "stoch.j",
    "atr": "atr.value",
    "adx": "adx.value",
    "cci": "cci.value",
    "mfi": "mfi.value",
    "will": "will.value",
    "dcHigh": "dc.upper",
    "dcLow": "dc.lower",
    "hma": "hma.value",
    "st": "st.value",
}


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    asset: str = "BTC"
    online: bool = False
    timeframe: feeds.Interval = "1d"
    count: int | None = Field(default=None, ge=20, le=3000)
    program: Program | None = None
    csv: str | None = Field(default=None, max_length=1000000)
    years: Literal[1, 3, 5] = 3
    period: int = Field(default=150, ge=50, le=300)
    slope: int = Field(default=20, ge=5, le=60)
    volatility: int = Field(default=20, ge=5, le=25)
    stop: float = Field(default=2.5, ge=1, le=5)

    average: Literal["SMA", "EMA"] = "SMA"
    rsi_min: int | None = Field(default=None, ge=1, le=99)
    take_profit: float | None = Field(default=None, ge=1, le=15)
    cooldown: int = Field(default=1, ge=1, le=60)
    capital: int = Field(default=100000, ge=100, le=10000000)
    cap: int = Field(default=95, ge=1, le=95)
    fee_bps: int = Field(default=10, ge=10, le=100)
    slip_bps: int = Field(default=5, ge=5, le=100)

    def strategy(self) -> StrategyConfig:
        ma = "trend.value"
        earlier = f"lag({self.slope}, {ma})"
        entry = [
            ConditionLeaf(left="close", op="GT", right_ref=ma),
            ConditionLeaf(left=ma, op="GT", right_ref=earlier),
        ]
        if self.rsi_min is not None:
            entry.append(ConditionLeaf(left="chart_strength.value", op="GTE", right_value=self.rsi_min))
        indicators = [IndicatorInstance(alias="trend", name=self.average, params={"period": self.period})]
        entry_group = RuleGroup(conditions=entry)
        exit_group = RuleGroup(
            conditions=[
                ConditionLeaf(left="close", op="LT", right_ref=ma),
                ConditionLeaf(left=ma, op="LTE", right_ref=earlier),
            ]
        )
        warmup = self.period + self.slope + 5
        if self.program:
            indicators, entry_group, exit_group, warmup = self.program.compile()
        chart = [
            IndicatorInstance(alias="simple", name="SMA", params={"period": 20}),
            IndicatorInstance(alias="exponential", name="EMA", params={"period": 20}),
            IndicatorInstance(alias="bands", name="BOLLINGER", params={"period": 20, "num_std": 2}),
            IndicatorInstance(alias="strength", name="RSI", params={"period": 14}),
            IndicatorInstance(alias="momentum", name="MACD", params={"fast": 12, "slow": 26, "signal": 9}),
            IndicatorInstance(alias="stoch", name="KDJ", params={"period": 9, "m1": 3, "m2": 3}),
            IndicatorInstance(alias="atr", name="ATR"),
            IndicatorInstance(alias="adx", name="ADX"),
            IndicatorInstance(alias="cci", name="CCI"),
            IndicatorInstance(alias="mfi", name="MFI"),
            IndicatorInstance(alias="will", name="WILLIAMS_R"),
            IndicatorInstance(alias="dc", name="DONCHIAN"),
            IndicatorInstance(alias="hma", name="HMA", params={"period": 20}),
            IndicatorInstance(alias="st", name="SUPERTREND"),
        ]
        for item in chart:
            item.alias = "chart_" + item.alias
        return StrategyConfig(
            strategy_id="daily",
            name=self.program.title if self.program else "長期均線趨勢",
            recommended_timeframes=[self.timeframe],
            indicators=indicators + chart,
            entry_long=entry_group,
            exit_long=exit_group,
            warmup_bars=warmup,
            position_sizing=PositionSizingConfig(
                method="VOLATILITY_TARGET",
                fraction=self.cap / 100,
                target_annual_vol=self.volatility / 100,
                atr_period=20,
            ),
            risk_exits=RiskExitConfig(
                atr_stop_mult=self.stop, atr_take_profit_mult=self.take_profit, cooldown_bars=self.cooldown
            ),
        )


def load_bars() -> tuple[Bar, ...]:
    return snapshot("BTC")[0]


app = FastAPI(title="TRAD PUBLIC", openapi_url=None)
app.add_middleware(HeavyWorkLimiter, limit=2, max_waiting=2, prefixes=("/api/backtest",))
app.add_middleware(CrossSiteWriteGuard, allowed_origins=[])
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])


@app.get("/api/catalog")
def catalog() -> dict[str, Any]:
    return {"assets": ASSETS, "programs": PROGRAMS, "specs": SPECS}


@app.get("/api/markets")
def markets() -> dict[str, str]:
    return feeds.market_rows()


@app.get("/api/quote")
def quote(asset: str, tf: feeds.Interval = "1d") -> dict[str, Any]:
    try:
        return feeds.quote(asset, tf, feeds.now() // 1000)
    except (ValueError, TypeError, IndexError, KeyError, ArithmeticError) as exc:
        raise HTTPException(503, detail="報價暫時中斷") from exc


@app.post("/api/strategy")
def validate_program(program: Program) -> Program:
    try:
        if not program.title.strip():
            raise ValueError("請輸入策略名稱")
        studies, _, _, _ = program.compile()
        for s in studies:
            if s.formula:
                check_formula(Formula(code=s.formula, params={k: float(v) for k, v in s.params.items()}))
        return program
    except (ValueError, ArithmeticError, TypeError) as exc:
        raise HTTPException(422, detail=str(exc)) from exc


@app.post("/api/formula")
def check_formula(formula: Formula) -> dict[str, list[int]]:
    try:
        return {
            "cuts": certify(build_causal_adjusted_frame(load_bars()[:260]), formula.code, formula.params)
        }
    except (SyntaxError, ValueError, TypeError, ArithmeticError) as exc:
        raise HTTPException(422, detail=str(exc)) from exc


@app.post("/api/backtest")
def backtest(settings: Settings) -> dict[str, Any]:
    try:
        return execute(settings)
    except (SyntaxError, ValueError, TypeError, ArithmeticError) as exc:
        raise HTTPException(422, detail=str(exc)) from exc


def execute(settings: Settings) -> dict[str, Any]:
    tf = settings.timeframe
    online = settings.online or settings.asset not in ASSETS or tf != "1d"
    inst = feeds.resolve(settings.asset) if online else instrument(settings.asset)
    perp = inst.market == MarketType.CRYPTO_PERP
    if settings.csv is not None and (perp or tf != "1d"):
        raise ValueError("CSV 只適用股票或現貨日線，永續須使用交易所資金費。")
    if tf != "1d" and settings.count is None:
        raise ValueError("盤中週期請指定回測根數")
    cfg = settings.strategy()
    for study in cfg.indicators:
        if study.formula:
            check_formula(
                Formula(code=study.formula, params={k: float(v) for k, v in study.params.items()})
            )
    offline = False
    if settings.csv is not None:
        history, dividends = uploaded_csv(settings.csv, inst.symbol)
    elif online:
        want = (settings.count or settings.years * 365) + cfg.warmup_bars
        try:
            history, dividends = feeds.history(settings.asset, tf, want, feeds.now() // 60000)
        except (ValueError, IndexError, KeyError, TypeError, ArithmeticError) as exc:
            if tf != "1d" or settings.asset not in ASSETS:
                raise ValueError(
                    str(exc) if isinstance(exc, ValueError) else "無法取得行情，請重試。"
                ) from exc
            history, dividends = snapshot(settings.asset)
            offline = True
    else:
        history, dividends = snapshot(settings.asset)
        offline = True
    available = len(history) - cfg.warmup_bars
    if available < 20:
        raise ValueError(
            f"只有 {len(history)} 根已收盤 K 棒，此策略至少需要 {cfg.warmup_bars + 20} 根（含暖機）。"
        )
    if settings.count:
        bars = history[-(settings.count + cfg.warmup_bars) :]
    else:
        cutoff = history[-1].ts_event - settings.years * 365 * 86400000
        start = next(i for i, b in enumerate(history) if b.ts_event > cutoff)
        bars = history[max(0, start - cfg.warmup_bars) :]
    dividends = tuple(a for a in dividends if bars[0].ts_event < a.ex_ts <= bars[-1].ts_event)
    costs = CostProfile.for_market(inst.market, is_etf=inst.is_etf)
    if inst.market in (MarketType.CRYPTO_SPOT, MarketType.CRYPTO_PERP):
        fee = D(settings.fee_bps) / D("10000")
        costs = replace(costs, maker_fee_rate=fee, taker_fee_rate=fee, max_leverage=D(1))
    result = run_backtest(
        bars,
        cfg,
        initial_capital=D(settings.capital),
        cost_profile=replace(costs, slippage_bps=D(settings.slip_bps)),
        instrument=inst,
        actions=dividends,
    )
    report = compute_quant_metrics(result)
    at_close = {b.ts_init: b.ts_event for b in bars}

    def event(ts: int, reason: str) -> int:
        return at_close[ts] if reason in {"STOP_LOSS", "TAKE_PROFIT", "TRAILING_STOP"} else ts

    actions: dict[int, list[str]] = defaultdict(list)
    for fill in result.fills:
        actions[event(fill.ts_filled, fill.reason)].append(fill.side.value)
    equity = {p.ts_event: p.net_equity for p in result.equity_curve}
    percentages: dict[int, float] = {}
    trades = []
    for trade in result.trades:
        exit_event = event(trade.exit_ts, trade.exit_reason.value)
        percentages[exit_event] = float(trade.net_pnl / result.initial_capital)
        trades.append(
            {
                "id": trade.trade_id,
                "return_on_capital": percentages[exit_event],
                "entry": trade.entry_ts,
                "exit": exit_event,
                "buy": str(trade.entry_price),
                "sell": str(trade.exit_price),
                "qty": str(trade.qty),
                "net": str(trade.net_pnl),
                "funding": str(trade.funding_pnl),
                "cost": str(trade.commission + trade.tax + trade.slippage_cost),
                "mae": str(trade.mae_pct),
                "mfe": str(trade.mfe_pct),
                "r": str(trade.r_multiple),
                "equity": str(equity[exit_event]),
                "reason": trade.exit_reason.value,
                "held": trade.bars_held,
                "regime": trade.entry_regime.value,
            }
        )
    arrays = result.evaluation.indicator_series
    series = {label: arrays["chart_" + key] for label, key in SERIES.items()}
    levels = {"sma20", "ema20", "upper", "lower", "mid", "dcHigh", "dcLow", "hma", "st"}
    factors = build_causal_adjusted_frame(bars, dividends)["cum_adj_factor"].to_numpy()
    custom = []
    for key, arr in arrays.items():
        if key.startswith("chart_"):
            continue
        overlay = result.evaluation.indicator_panes[key] == "overlay"
        if key.endswith((".direction", ".er", ".breakout_high", ".breakout_low", ".bandwidth", ".pct_b")):
            continue
        if overlay:
            levels.add(key)
        custom.append({"key": key, "overlay": overlay})
        series[key] = arr
    series["ma"] = arrays.get("trend.value", series["sma20"])
    levels.add("ma")

    def values(i: int) -> dict[str, float | None]:
        return {
            k: float(arr[i] / factors[i] if k in levels else arr[i]) if math.isfinite(arr[i]) else None
            for k, arr in series.items()
        }

    return {
        "trades": trades,
        "offline": offline,
        "perp": perp,
        "precision": max(2, inst.price_decimals)
        if online and settings.asset in feeds.DIRECTORY
        else (6 if inst.market == MarketType.CRYPTO_SPOT and min(b.low for b in bars) < D("10") else 2),
        "custom": custom,
        "currency": inst.quote_currency,
        "symbol": inst.symbol,
        "benchmark": report.benchmark_total_return,
        "sharpe": report.sharpe_net,
        "sortino": report.sortino_net,
        "cagr": report.net_cagr,
        "profit_factor": report.profit_factor,
        "payoff": report.payoff_ratio,
        "bars": [
            {
                "ts_event": bar.ts_event,
                "ts_init": bar.ts_init,
                "time": bar.ts_event // 1000,
                "open": float(bar.open),
                "high": float(bar.high),
                "low": float(bar.low),
                "close": float(bar.close),
                "volume": float(bar.volume),
                **values(i),
                "actions": actions[bar.ts_event],
                "percent": percentages.get(bar.ts_event),
            }
            for i, bar in enumerate(bars)
            if i >= result.active_start_index
        ],
        "ending_equity": str(result.equity_curve[-1].net_equity),
        "gross": report.gross_total_return,
        "net": report.net_total_return,
        "drawdown": report.max_drawdown_pct,
        "win": report.win_rate,
        "long": report.long_stats.trades_count,
        "short": report.short_stats.trades_count,
        "edge": report.edge_to_cost_ratio,
        "gate": report.gatekeeper.status,
        "reasons": report.gatekeeper.failed_reasons,
    }


dist = Path(__file__).resolve().parents[3] / "frontend" / "dist"
if dist.is_dir():
    app.mount("/", StaticFiles(directory=dist, html=True))
