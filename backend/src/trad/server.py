"""Local multi-market backtesting service."""

import logging
import math
import threading
from collections import defaultdict
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal, NamedTuple

from fastapi import FastAPI, HTTPException
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from trad.analytics.metrics import QuantMetricsReport, compute_quant_metrics
from trad.analytics.portfolio import combine
from trad.analytics.research import Parameter, radar, scenarios, walk_forward
from trad.api.csrf import CrossSiteWriteGuard
from trad.api.heavy import HeavyWorkLimiter
from trad.data import feeds
from trad.data.adjuster import build_causal_adjusted_frame
from trad.data.quotes import ASSETS, instrument, snapshot, uploaded_csv
from trad.domain.annualization import annual_bars
from trad.domain.models import Bar, CorporateAction, Instrument
from trad.domain.types import D, MarketType, timeframe_to_ms
from trad.engine.backtester import BacktestResult, exposure_summary, run_backtest
from trad.indicators.expression import certify
from trad.paper import Command, Desk, Mode, Setup, describe, prepare
from trad.settings import Settings
from trad.strategy.program import NEW_PROGRAMS, PROGRAMS, SPECS, Formula, Program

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


def load_bars() -> tuple[Bar, ...]:
    return snapshot("BTC")[0]


desk = Desk(Path(__file__).resolve().parents[2] / ".paper" / "account.json")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    stop = threading.Event()

    def monitor() -> None:
        while not stop.wait(4):
            try:
                desk.sync()
            except Exception:
                logging.exception("Paper simulation update failed")

    threading.Thread(target=monitor, daemon=True, name="paper-clock").start()
    try:
        yield
    finally:
        stop.set()


app = FastAPI(title="TRAD PUBLIC", openapi_url=None, lifespan=lifespan)
app.add_middleware(
    HeavyWorkLimiter, limit=2, max_waiting=2,
    prefixes=("/api/backtest", "/api/portfolio", "/api/paper/start", "/api/paper/preview", "/api/research"),
)
app.add_middleware(CrossSiteWriteGuard, allowed_origins=[])
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])


@app.get("/api/catalog")
def catalog() -> dict[str, Any]:
    return {
        "assets": ASSETS,
        "snapshot_assets": list(ASSETS),
        "programs": PROGRAMS,
        "new_titles": [program.title for program in NEW_PROGRAMS],
        "specs": SPECS,
    }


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


@app.get("/api/paper")
def paper_status() -> dict[str, Any]:
    try:
        return desk.read()
    except (ValueError, OSError, ArithmeticError, KeyError, TypeError) as exc:
        raise HTTPException(503, detail="無法讀取本機模擬帳戶，請檢查帳戶檔。") from exc


@app.post("/api/paper/preview")
def paper_preview(settings: Setup, mode: Mode) -> dict[str, Any]:
    if settings.program is None:
        raise HTTPException(422, detail="請選擇策略。")
    validate_program(settings.program)
    try:
        return describe(prepare(settings, mode))
    except (ValueError, ArithmeticError, SyntaxError, KeyError, IndexError, TypeError) as exc:
        raise HTTPException(422, detail=str(exc)) from exc


@app.post("/api/paper/start")
def paper_start(settings: Setup, mode: Mode) -> dict[str, Any]:
    if settings.program is None:
        raise HTTPException(422, detail="請選擇策略。")
    validate_program(settings.program)
    try:
        return desk.start(settings, mode)
    except (ValueError, ArithmeticError, SyntaxError, KeyError, IndexError, TypeError) as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(503, detail="無法儲存模擬帳戶，請檢查資料夾權限。") from exc


@app.post("/api/paper/control")
def paper_control(cmd: Command) -> dict[str, Any]:
    try:
        return desk.control(cmd)
    except (ValueError, ArithmeticError, KeyError, TypeError, IndexError) as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(503, detail="無法更新本機模擬帳戶。") from exc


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


class Run(NamedTuple):
    inst: Instrument
    bars: tuple[Bar, ...]
    dividends: tuple[CorporateAction, ...]
    result: BacktestResult
    report: QuantMetricsReport
    online: bool
    offline: bool
    perp: bool
    notices: list[str]
    source: str


def simulate(settings: Settings) -> Run:
    tf = settings.timeframe
    online = settings.online or settings.asset not in ASSETS or tf != "1d"
    inst = feeds.resolve(settings.asset) if online else instrument(settings.asset)
    perp = inst.market == MarketType.CRYPTO_PERP
    if settings.leverage != 1 and not perp:
        raise ValueError("只有永續合約可以調整槓桿。")
    clock = feeds.now()
    window = settings.date_window(clock)
    target = settings.count or settings.years * 365
    crypto = inst.market in (MarketType.CRYPTO_SPOT, MarketType.CRYPTO_PERP)
    if window:
        start, clock = window
        if crypto:
            target = (clock - start) // timeframe_to_ms(tf)
            if target > 3000:
                raise ValueError(f"此區間共有 {target:,} 根，超過 3,000 根。請縮短日期或改用較長週期。")
        else:
            # Include one extra bar to detect overflow after removing non-trading days.
            target = 3001
            if tf == "1d":
                target = min(target, (clock - start + feeds.DAY - 1) // feeds.DAY)
    if settings.csv is not None and (perp or tf != "1d"):
        raise ValueError("CSV 只適用股票或現貨日線，永續須使用交易所資金費。")
    if tf != "1d" and settings.count is None and not window:
        raise ValueError("盤中週期請指定回測根數或日期")
    cfg = settings.strategy()
    for study in cfg.indicators:
        if study.formula:
            check_formula(
                Formula(code=study.formula, params={k: float(v) for k, v in study.params.items()})
            )
    offline = False
    source = ""
    if settings.csv is not None:
        history, dividends = uploaded_csv(settings.csv, inst.symbol)
    elif online:
        want = target + cfg.warmup_bars
        try:
            history, dividends, source = feeds.history(settings.asset, tf, want, clock // 60000)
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
    notices: list[str] = []
    if source == "Yahoo Finance" and inst.market == MarketType.TW_EQUITY and tf == "1d":
        notices.append("FinMind 暫時無法提供台股日線，本次改用 Yahoo Finance。")
    if window:
        history = tuple(b for b in history if b.ts_init <= clock and b.ts_event < clock)
        first_bar = next((i for i, b in enumerate(history) if b.ts_event >= window[0]), len(history))
        size = len(history) - first_bar
        if size > 3000:
            raise ValueError("此區間超過 3,000 根，請縮短日期或改用較長週期。")
        if size < 2:
            raise ValueError("指定日期內不足 2 根已收盤 K 棒。請確認交易日、行情涵蓋範圍或改選較短週期。")
        if first_bar < cfg.warmup_bars:
            if len(history) < cfg.warmup_bars + 2:
                raise ValueError(
                    f"只有 {len(history)} 根已收盤 K 棒，需另有 {cfg.warmup_bars} 根暖機。"
                    "請選較晚日期、較短指標週期或補足歷史資料。"
                )
            notices.append(f"起日前暖機資料不足，前 {cfg.warmup_bars - first_bar} 根僅用於計算指標。")
        bars = history[max(0, first_bar - cfg.warmup_bars) :]
        if bars[-1].ts_init < clock - (feeds.DAY * 4 if not crypto else timeframe_to_ms(tf)):
            notices.append("資料未涵蓋完整迄日，請確認實際回測範圍。")
    else:
        if len(history) < cfg.warmup_bars + 20:
            raise ValueError(
                f"只有 {len(history)} 根已收盤 K 棒，此策略至少需要 {cfg.warmup_bars + 20} 根（含暖機）。"
            )
        if settings.count:
            bars = history[-(settings.count + cfg.warmup_bars) :]
        else:
            cutoff = history[-1].ts_event - settings.years * 365 * feeds.DAY
            start = next(i for i, b in enumerate(history) if b.ts_event > cutoff)
            bars = history[max(0, start - cfg.warmup_bars) :]
    dividends = tuple(a for a in dividends if bars[0].ts_event < a.ex_ts <= bars[-1].ts_event)
    result = run_backtest(
        bars,
        cfg,
        initial_capital=D(settings.capital),
        cost_profile=settings.costs(inst),
        instrument=inst,
        actions=dividends,
    )
    report = compute_quant_metrics(result)
    return Run(inst, bars, dividends, result, report, online, offline, perp, notices, source)


def execute(settings: Settings) -> dict[str, Any]:
    inst, bars, dividends, result, report, online, offline, perp, notices, source = simulate(settings)
    at_close = {b.ts_init: b.ts_event for b in bars}

    def event(ts: int, reason: str) -> int:
        if reason in {"STOP_LOSS", "TAKE_PROFIT", "TRAILING_STOP", "LIQUIDATION"}:
            return at_close[ts]
        return ts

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
                "leverage": int(trade.entry_leverage),
                "margin": str(trade.initial_margin),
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
    # A Donchian study referenced by the rules shows only the referenced outputs, so the plotted
    # line is the one the signal crosses (upper/lower include the current bar and never get crossed).
    prog = settings.program
    used = {x for r in prog.entry.rules + prog.exit.rules for x in (r.left, r.right)} if prog else set()
    traded = {
        s.alias for s in (prog.studies if prog else []) if s.name == "DONCHIAN"
        and any(isinstance(u, str) and u.startswith(s.alias + ".") for u in used)
    }
    for key, arr in arrays.items():
        if key.startswith("chart_"):
            continue
        overlay = result.evaluation.indicator_panes[key] == "overlay"
        if key.split(".")[0] in traded:
            if key not in used:
                continue
        elif key.endswith((".direction", ".er", ".breakout_high", ".breakout_low", ".bandwidth", ".pct_b")):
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
        "trial_balance": {
            key: value if isinstance(value, bool) else format(value, "f")
            for key, value in asdict(result.trial_balance).items()
        },
        "journal_entries": [
            {
                "entry_id": entry.entry_id,
                "ts_booked": entry.ts_booked,
                "event_type": entry.event_type,
                "postings": [
                    {"account": p.account.value, "debit": f"{p.debit:f}", "credit": f"{p.credit:f}"}
                    for p in entry.postings
                ],
            }
            for entry in result.journal_entries
        ],
        "offline": offline,
        "source": source,
        "perp": perp,
        "notices": notices,
        "warmup": result.warmup_bars,
        "leverage": settings.leverage,
        "liquidations": sum(t.exit_reason.value == "LIQUIDATION" for t in result.trades),
        "avg_exposure": exposure_summary(result)["avg_exposure"],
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


class ResearchSettings(Settings):
    tool: Literal["radar", "risk", "walk"]
    parameter: Parameter = "stop"
    horizon: Literal[20, 60, 120, 250] = 60
    block: Literal[1, 5, 10, 20] = 5


@app.post("/api/research")
def research(settings: ResearchSettings) -> dict[str, Any]:
    try:
        if settings.tool == "radar":
            settings = settings.model_copy(update={"csv": None, "start_date": None, "end_date": None,
                                                   "count": 96})
        run = simulate(settings)
        if settings.tool == "radar":
            analysis = radar(run.result)
        elif settings.tool == "risk":
            analysis = scenarios(run.result, settings.horizon, settings.block)
        else:
            analysis = walk_forward(run.result, settings, settings.parameter, run.inst, run.dividends)
        return {
            **analysis, "source": "CSV" if settings.csv else "離線快照" if run.offline else run.source,
            "offline": run.offline, "start": run.bars[run.result.active_start_index].ts_event,
            "end": run.bars[-1].ts_event, "notices": run.notices,
        }
    except (SyntaxError, ValueError, TypeError, ArithmeticError, KeyError, IndexError) as exc:
        raise HTTPException(422, detail=str(exc)) from exc


class PortfolioSettings(Settings):
    assets: list[str] = Field(min_length=2, max_length=8)


@app.post("/api/portfolio")
def portfolio(settings: PortfolioSettings) -> dict[str, Any]:
    try:
        return build_portfolio(settings)
    except (SyntaxError, ValueError, TypeError, ArithmeticError) as exc:
        raise HTTPException(422, detail=str(exc)) from exc


def build_portfolio(settings: PortfolioSettings) -> dict[str, Any]:
    if settings.csv is not None:
        raise ValueError("投資組合不支援 CSV 匯入")
    assets = list(dict.fromkeys(settings.assets))
    if len(assets) < 2:
        raise ValueError("投資組合至少需要 2 個不同標的")
    kinds = {(i.market, i.quote_currency) for i in map(feeds.resolve, assets)}
    if len(kinds) > 1:
        raise ValueError("投資組合的標的須屬於同一市場並使用相同計價幣別，例如都以 USDT 計價")
    market = next(iter(kinds))[0]
    runs = {a: simulate(settings.model_copy(update={"asset": a})) for a in assets}

    def curve(r: Run, bench: bool) -> list[tuple[int, float]]:
        points = r.result.equity_curve[r.result.active_start_index :]
        return [(p.ts_event, float(p.benchmark_equity if bench else p.net_equity)) for p in points]

    combined = combine(
        {a: curve(r, False) for a, r in runs.items()},
        {a: curve(r, True) for a, r in runs.items()},
        annual_bars(market, settings.timeframe),
    )
    return {
        **combined,
        "offline": any(r.offline for r in runs.values()),
        "currency": next(iter(runs.values())).inst.quote_currency,
        "assets": [
            {
                "asset": a,
                "symbol": r.inst.symbol,
                "offline": r.offline,
                "start": r.bars[r.result.active_start_index].ts_event,
                "sharpe": r.report.sharpe_net,
                "net": r.report.net_total_return,
                "drawdown": r.report.max_drawdown_pct,
                "benchmark": r.report.benchmark_total_return,
                "trades": len(r.result.trades),
            }
            for a, r in runs.items()
        ],
    }


dist = Path(__file__).resolve().parents[3] / "frontend" / "dist"
if dist.is_dir():
    app.mount("/", StaticFiles(directory=dist, html=True))
