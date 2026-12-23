"""Read-only diagnostics on the same public execution data used by the chart."""

from typing import Any, Literal

import numpy as np

from trad.domain.models import CorporateAction, Instrument
from trad.domain.types import D
from trad.engine.backtester import BacktestResult, run_backtest
from trad.settings import Settings

Parameter = Literal["stop", "volatility", "cooldown"]


def radar(result: BacktestResult) -> dict[str, Any]:
    ev = result.evaluation
    bar = result.bars[-1]
    return {
        "last": float(bar.close),
        "change": float(bar.close / result.bars[-2].close - 1),
        "closed": bar.ts_init,
        "entry": bool(ev.entry_long[-1]),
        "exit": bool(ev.exit_long[-1]),
        "prior_entry": bool(ev.entry_long[-2]),
        "prior_exit": bool(ev.exit_long[-2]),
        "prices": [float(b.close) for b in result.bars[-32:]],
        "conditions": [{"text": key, "ok": bool(mask[-1])} for key, mask in ev.condition_traces.items()],
    }


def drawdown_path(eq: np.ndarray) -> dict[str, Any]:
    peaks = np.maximum.accumulate(eq)
    dd = eq / peaks - 1
    trough = int(dd.argmin())
    peak = int(np.flatnonzero(eq[: trough + 1] == peaks[trough])[-1])
    recovery = np.flatnonzero(eq[trough:] >= peaks[trough])
    return {
        "drawdown": float(dd[trough]),
        "series": dd.tolist(),
        "peak": peak,
        "trough": trough,
        "recovery": trough + int(recovery[0]) if len(recovery) else None,
    }


def scenarios(result: BacktestResult, horizon: int, block: int) -> dict[str, Any]:
    points = result.equity_curve[result.active_start_index :]
    eq = np.array([float(p.net_equity) for p in points])
    if len(eq) < max(30, 3 * block + 1):
        raise ValueError(f"至少需要 {max(30, 3 * block + 1)} 根有效 K 棒。請拉長區間或縮短抽樣區塊。")
    if np.any(eq <= 0):
        raise ValueError("淨值已降至零或以下，無法以複利重抽報酬。")
    factors = eq[1:] / eq[:-1]
    rng = np.random.default_rng(250)
    starts = rng.integers(0, len(factors) - block + 1, size=(1000, (horizon + block - 1) // block))
    idx = (starts[:, :, None] + np.arange(block)).reshape(1000, -1)[:, :horizon]
    paths = np.column_stack((np.ones(1000), np.cumprod(factors[idx], axis=1)))
    if not np.isfinite(paths).all():
        raise ValueError("路徑超出可計算範圍，請縮短模擬長度。")
    drawdowns = np.min(paths / np.maximum.accumulate(paths, axis=1) - 1, axis=1)
    bands = np.quantile(paths - 1, [0.1, 0.5, 0.9], axis=0)
    return {
        **drawdown_path(eq),
        "times": [p.ts_event for p in points],
        "equity": eq.tolist(),
        "bands": bands.tolist(),
        "loss": float((paths[:, -1] < 1).mean()),
        "median_dd": float(np.median(drawdowns)),
        "dd10": float(np.quantile(drawdowns, 0.1)),
        "flat": bool(np.all(factors == 1)),
        "trades": len(result.trades),
    }


def _grid(cfg: Settings, parameter: Parameter) -> list[float]:
    value, step, low, high = {
        "stop": (cfg.stop, 0.5, 1, 5),
        "volatility": (cfg.volatility, 5, 5, 25),
        "cooldown": (cfg.cooldown, 2, 1, 60),
    }[parameter]
    return sorted({value, max(low, value - step), min(high, value + step)})


def walk_forward(
    result: BacktestResult,
    cfg: Settings,
    parameter: Parameter,
    inst: Instrument,
    actions: tuple[CorporateAction, ...],
) -> dict[str, Any]:
    """Select only on prefixes. Evaluate a fresh account on each subsequent window."""
    warm = result.active_start_index
    n = len(result.bars) - warm
    if n < 120:
        raise ValueError("分段驗證至少需要 120 根有效 K 棒。")
    grid = _grid(cfg, parameter)
    start = n // 2
    folds: list[dict[str, Any]] = []
    for fold in range(3):
        left = start + (n - start) * fold // 3
        right = start + (n - start) * (fold + 1) // 3
        samples: list[dict[str, Any]] = []
        for value in grid:
            variant = cfg.model_copy(update={parameter: value})
            train = run_backtest(
                result.bars[: warm + left],
                variant.strategy(),
                instrument=inst,
                initial_capital=D(cfg.capital),
                cost_profile=cfg.costs(inst),
                actions=tuple(a for a in actions if a.ex_ts <= result.bars[warm + left - 1].ts_event),
            )
            samples.append(
                {
                    "value": value,
                    "trades": len(train.trades),
                    "net": float(train.trial_balance.nav / D(cfg.capital) - 1),
                }
            )
        eligible = [s for s in samples if s["trades"]]
        chosen = (
            max(eligible, key=lambda s: (s["net"], -abs(s["value"] - getattr(cfg, parameter))))
            if eligible
            else None
        )
        pick = chosen["value"] if chosen else getattr(cfg, parameter)
        test_cfg = cfg.model_copy(update={parameter: pick})
        test = run_backtest(
            result.bars[left : warm + right],
            test_cfg.strategy(),
            instrument=inst,
            initial_capital=D(cfg.capital),
            cost_profile=cfg.costs(inst),
            actions=tuple(
                a
                for a in actions
                if result.bars[left].ts_event < a.ex_ts <= result.bars[warm + right - 1].ts_event
            ),
        )
        equity = np.array([float(p.net_equity) for p in test.equity_curve[warm:]])
        folds.append(
            {
                "start": result.bars[warm + left].ts_event,
                "end": result.bars[warm + right - 1].ts_event,
                "train_size": left,
                "test_size": right - left,
                "samples": samples,
                "pick": pick,
                "fallback": chosen is None,
                "net": float(test.trial_balance.nav / D(cfg.capital) - 1),
                "trades": len(test.trades),
                "drawdown": drawdown_path(equity)["drawdown"],
            }
        )
    return {"grid": grid, "folds": folds, "total": float(np.prod([1 + f["net"] for f in folds]) - 1)}
