"""Equal-weight portfolio of per-asset equity curves.

Each asset is its own sleeve. From the first bar on which every asset has data, the portfolio
return of a bar is the mean return of the sleeves that have that bar. That is a rebalance on
every bar whose trading cost is not charged.
"""

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import numpy as np

Curve = Sequence[tuple[int, float]]  # (ts_event ms, equity), ascending


def _returns(curve: Curve) -> dict[int, float]:
    return {t: b / a - 1 for (_, a), (t, b) in zip(curve, curve[1:], strict=False) if a > 0}


def _sharpe(r: np.ndarray, ann: float) -> float:
    sd = float(np.std(r, ddof=1)) if len(r) > 1 else 0.0
    return float(np.mean(r)) / sd * math.sqrt(ann) if sd > 1e-12 else 0.0


def _drawdown(equity: np.ndarray) -> float:
    return float((equity / np.maximum.accumulate(equity) - 1).min()) if len(equity) else 0.0


def _stats(r: np.ndarray, ann: float) -> dict[str, float]:
    equity = np.cumprod(1 + r)
    years = len(r) / ann
    total = float(equity[-1]) if len(equity) else 1.0
    return {
        "sharpe": _sharpe(r, ann),
        "cagr": total ** (1 / years) - 1 if years > 0 and total > 0 else 0.0,
        "vol": float(np.std(r, ddof=1) * math.sqrt(ann)) if len(r) > 1 else 0.0,
        "drawdown": _drawdown(equity),
        "total": total - 1,
    }


def _mean_corr(cols: list[dict[int, float]], times: list[int]) -> float:
    shared = [t for t in times if all(t in c for c in cols)]
    if len(shared) < 3:
        return 0.0
    m = np.array([[c[t] for t in shared] for c in cols])
    m = m[m.std(axis=1) > 1e-12]
    if len(m) < 2:
        return 0.0
    corr = np.corrcoef(m)
    return float(corr[~np.eye(len(m), dtype=bool)].mean())


def _matrix(cols: list[dict[int, float]], times: list[int]) -> dict[str, Any]:
    shared = [t for t in times if all(t in c for c in cols)]
    cells: list[list[float | None]] = [[None for _ in cols] for _ in cols]
    if len(shared) >= 3:
        samples = np.array([[c[t] for t in shared] for c in cols])
        varying = np.flatnonzero(samples.std(axis=1) > 1e-12)
        if len(varying):
            corr = np.atleast_2d(np.corrcoef(samples[varying]))
            for i, a in enumerate(varying):
                for j, b in enumerate(varying):
                    cells[int(a)][int(b)] = float(corr[i, j])
    return {"observations": len(shared), "cells": cells}


def combine(strategy: Mapping[str, Curve], benchmark: Mapping[str, Curve], ann: float) -> dict[str, Any]:
    names = list(strategy)
    strat = [_returns(strategy[n]) for n in names]
    hold = [_returns(benchmark[n]) for n in names]
    start = max(strategy[n][0][0] for n in names)
    times = sorted({t for c in strat for t in c if t > start})
    if len(times) < 2:
        raise ValueError("各標的重疊的區間太短，無法組成投資組合")

    def mean(cols: list[dict[int, float]]) -> np.ndarray:
        return np.array([np.mean([c[t] for c in cols if t in c]) for t in times])

    p, h = mean(strat), mean(hold)
    years: dict[int, list[int]] = defaultdict(list)
    for i, t in enumerate(times):
        years[datetime.fromtimestamp(t / 1000, UTC).year].append(i)
    return {
        "start": start,
        "times": times,
        "equity": np.cumprod(1 + p).tolist(),
        "benchmark": np.cumprod(1 + h).tolist(),
        "strategy_stats": _stats(p, ann),
        "benchmark_stats": _stats(h, ann),
        "strategy_matrix": _matrix(strat, times),
        "benchmark_matrix": _matrix(hold, times),
        "corr": _mean_corr(strat, times),
        "benchmark_corr": _mean_corr(hold, times),
        "years": [
            {"year": y, "ret": float(np.prod(1 + p[idx]) - 1), "bh": float(np.prod(1 + h[idx]) - 1)}
            for y, idx in sorted(years.items())
        ],
    }
