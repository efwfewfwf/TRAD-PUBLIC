"""Causal 4-state market regime classifier (Bull Trend, Bear Trend, High-Vol Chop, Low-Vol Squeeze)."""

import math

import numpy as np
import polars as pl

from trad.domain.types import RegimeState
from trad.indicators.builtin import (
    adx_arrays,
    atr_array,
    ema_array,
    ttm_squeeze_arrays,
)


def compute_regime_arrays(
    df: pl.DataFrame,
    *,
    slow_ema: int = 100,
    adx_period: int = 14,
    vol_window: int = 60,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return regime code (+1.0 Bull, -1.0 Bear, +0.5 Chop, -0.5 Squeeze), ADX, and Vol Pct."""
    h = df["high"].to_numpy().astype(np.float64, copy=False)
    low = df["low"].to_numpy().astype(np.float64, copy=False)
    c = df["close"].to_numpy().astype(np.float64, copy=False)
    n = len(c)

    fast_e = ema_array(c, max(10, slow_ema // 4))
    slow_e = ema_array(c, max(20, slow_ema))
    adx_v, _, _ = adx_arrays(h, low, c, max(5, adx_period))
    atr_v = atr_array(h, low, c, max(5, adx_period))
    _, sq_on, _ = ttm_squeeze_arrays(h, low, c, 20, 2.0, 1.5)

    atr_pct = np.where(c > 1e-12, atr_v / c, np.nan)
    vw = max(15, int(vol_window))
    vol_pct = np.full(n, np.nan, dtype=np.float64)
    code = np.full(n, 0.5, dtype=np.float64)

    for i in range(n):
        start = max(0, i - vw + 1)
        hist = atr_pct[start : i + 1]
        valid = hist[~np.isnan(hist)]
        cur_atr = atr_pct[i]
        vp = 0.5
        if len(valid) >= 5 and not math.isnan(cur_atr):
            vp = float(np.sum(valid <= cur_atr)) / len(valid)
        vol_pct[i] = vp

        is_sq = (not math.isnan(sq_on[i]) and sq_on[i] == 1.0) or (
            vp <= 0.28 and (math.isnan(adx_v[i]) or adx_v[i] < 21.0)
        )
        if is_sq:
            code[i] = -0.5
            continue

        fe = fast_e[i]
        se = slow_e[i]
        prev_se = slow_e[max(0, i - 5)]
        slope_pct = (
            0.0
            if (math.isnan(se) or math.isnan(prev_se) or abs(prev_se) < 1e-12)
            else (se - prev_se) / prev_se
        )
        adx_cur = 15.0 if math.isnan(adx_v[i]) else float(adx_v[i])

        trending = adx_cur >= 20.0 or abs(slope_pct) >= 0.008
        if trending and not math.isnan(se) and not math.isnan(fe):
            if c[i] >= se and fe >= se * 0.998:
                code[i] = 1.0
            elif c[i] < se and fe <= se * 1.002:
                code[i] = -1.0
            else:
                code[i] = 0.5
        else:
            code[i] = 0.5

    return code, adx_v, vol_pct


def classify_market_regime(
    df: pl.DataFrame,
    *,
    slow_ema: int = 100,
    adx_period: int = 14,
    vol_window: int = 60,
) -> list[RegimeState]:
    """Classify every bar causally into one of 4 institutional RegimeState values."""
    codes, _, _ = compute_regime_arrays(df, slow_ema=slow_ema, adx_period=adx_period, vol_window=vol_window)
    out: list[RegimeState] = []
    for v in codes:
        if v == 1.0:
            out.append(RegimeState.BULL_TREND)
        elif v == -1.0:
            out.append(RegimeState.BEAR_TREND)
        elif v == -0.5:
            out.append(RegimeState.LOW_VOL_SQUEEZE)
        else:
            out.append(RegimeState.HIGH_VOL_CHOP)
    return out
