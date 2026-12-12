"""常用技術指標（全部因果：第 t 根只用 0..t 的資料）。

台股常用：KDJ、乖離率 BIAS、威廉 %R、MFI。美股／加密常用：StochRSI、Parabolic SAR、Aroon、
Hull MA、DEMA／TEMA、VWMA、ROC、CMF、Awesome Oscillator、Vortex、TRIX、Ultimate Oscillator、
Choppiness、相對成交量 RVOL、Heikin-Ashi、前 N 根樞紐點 Pivot。
"""

import math

import numpy as np

from trad.indicators.builtin import (
    FloatArray,
    atr_array,
    ema_array,
    rolling_max_array,
    rolling_min_array,
    rsi_array,
    shift_causal_array,
    sma_array,
    true_range_array,
    wma_array,
)


def _safe_div(num: FloatArray, den: FloatArray, fill: float) -> FloatArray:
    out = np.where(np.abs(den) > 1e-12, num / np.where(np.abs(den) > 1e-12, den, 1.0), fill)
    return np.where(np.isnan(num) | np.isnan(den), np.nan, out)


def rolling_sum_array(src: FloatArray, period: int) -> FloatArray:
    p = max(1, int(period))
    return sma_array(src, p) * p


def williams_r(h: FloatArray, low: FloatArray, c: FloatArray, period: int) -> FloatArray:
    hh = rolling_max_array(h, period)
    ll = rolling_min_array(low, period)
    return _safe_div(-100.0 * (hh - c), hh - ll, -50.0)


def mfi(h: FloatArray, low: FloatArray, c: FloatArray, v: FloatArray, period: int) -> FloatArray:
    tp = (h + low + c) / 3.0
    flow = tp * v
    prev_tp = shift_causal_array(tp, 1)
    pos = np.where(tp > prev_tp, flow, 0.0)
    neg = np.where(tp < prev_tp, flow, 0.0)
    pos = np.where(np.isnan(prev_tp), np.nan, pos)
    neg = np.where(np.isnan(prev_tp), np.nan, neg)
    ps = rolling_sum_array(pos, period)
    ns = rolling_sum_array(neg, period)
    total = ps + ns
    return _safe_div(100.0 * ps, total, 50.0)


def stoch_rsi(
    c: FloatArray, rsi_period: int, stoch_period: int, k_smooth: int, d_smooth: int
) -> tuple[FloatArray, FloatArray]:
    r = rsi_array(c, rsi_period)
    hh = rolling_max_array(r, stoch_period)
    ll = rolling_min_array(r, stoch_period)
    raw = _safe_div(100.0 * (r - ll), hh - ll, 50.0)
    k = sma_array(raw, max(1, k_smooth))
    d = sma_array(k, max(1, d_smooth))
    return k, d


def kdj(
    h: FloatArray, low: FloatArray, c: FloatArray, period: int, m1: int, m2: int
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """台股 KD（9,3,3）：RSV 以 1/m 遞迴平滑，起始值 50；J = 3K − 2D。"""
    hh = rolling_max_array(h, period)
    ll = rolling_min_array(low, period)
    rsv = _safe_div(100.0 * (c - ll), hh - ll, 50.0)
    n = len(c)
    k = np.full(n, np.nan)
    d = np.full(n, np.nan)
    pk, pd_ = 50.0, 50.0
    a1, a2 = 1.0 / max(1, m1), 1.0 / max(1, m2)
    for i in range(n):
        if math.isnan(rsv[i]):
            continue
        pk = (1.0 - a1) * pk + a1 * rsv[i]
        pd_ = (1.0 - a2) * pd_ + a2 * pk
        k[i], d[i] = pk, pd_
    return k, d, 3.0 * k - 2.0 * d


def parabolic_sar(
    h: FloatArray, low: FloatArray, step: float, max_af: float
) -> tuple[FloatArray, FloatArray]:
    """Wilder SAR. 回傳 (sar, direction)；direction 1 = 多、−1 = 空。第 t 根的 SAR 只用到 t 為止。"""
    n = len(h)
    sar = np.full(n, np.nan)
    direction = np.full(n, np.nan)
    if n < 2:
        return sar, direction
    up = h[1] >= h[0]
    ep = h[1] if up else low[1]
    s = low[0] if up else h[0]
    af = step
    sar[1], direction[1] = s, (1.0 if up else -1.0)
    for i in range(2, n):
        s = s + af * (ep - s)
        if up:
            s = min(s, low[i - 1], low[i - 2])
            if low[i] < s:
                up, s, ep, af = False, ep, low[i], step
            elif h[i] > ep:
                ep, af = h[i], min(max_af, af + step)
        else:
            s = max(s, h[i - 1], h[i - 2])
            if h[i] > s:
                up, s, ep, af = True, ep, h[i], step
            elif low[i] < ep:
                ep, af = low[i], min(max_af, af + step)
        sar[i], direction[i] = s, (1.0 if up else -1.0)
    return sar, direction


def aroon(h: FloatArray, low: FloatArray, period: int) -> tuple[FloatArray, FloatArray]:
    n = len(h)
    p = max(2, int(period))
    up = np.full(n, np.nan)
    dn = np.full(n, np.nan)
    for i in range(p, n):
        wh = h[i - p : i + 1]
        wl = low[i - p : i + 1]
        if np.isnan(wh).any() or np.isnan(wl).any():
            continue
        since_h = p - int(np.flatnonzero(wh == wh.max())[-1])
        since_l = p - int(np.flatnonzero(wl == wl.min())[-1])
        up[i] = 100.0 * (p - since_h) / p
        dn[i] = 100.0 * (p - since_l) / p
    return up, dn


def hma(c: FloatArray, period: int) -> FloatArray:
    p = max(2, int(period))
    half = wma_array(c, max(1, p // 2))
    full = wma_array(c, p)
    return wma_array(2.0 * half - full, max(1, int(math.sqrt(p))))


def _ema_nan_safe(src: FloatArray, period: int) -> FloatArray:
    """EMA 從第一個有效值開始（前面的 NaN 保留），給 DEMA/TEMA/TRIX 疊代用。"""
    out = np.full(len(src), np.nan)
    alpha = 2.0 / (max(1, int(period)) + 1.0)
    state: float | None = None
    for i, x in enumerate(src):
        if math.isnan(x):
            if state is not None:
                out[i] = state
            continue
        state = x if state is None else alpha * x + (1.0 - alpha) * state
        out[i] = state
    return out


def dema(c: FloatArray, period: int) -> FloatArray:
    e1 = ema_array(c, period)
    e2 = _ema_nan_safe(e1, period)
    return 2.0 * e1 - e2


def tema(c: FloatArray, period: int) -> FloatArray:
    e1 = ema_array(c, period)
    e2 = _ema_nan_safe(e1, period)
    e3 = _ema_nan_safe(e2, period)
    return 3.0 * e1 - 3.0 * e2 + e3


def vwma(c: FloatArray, v: FloatArray, period: int) -> FloatArray:
    return _safe_div(rolling_sum_array(c * v, period), rolling_sum_array(v, period), np.nan)


def roc(c: FloatArray, period: int) -> FloatArray:
    prev = shift_causal_array(c, max(1, int(period)))
    return _safe_div(100.0 * (c - prev), prev, 0.0)


def cmf(h: FloatArray, low: FloatArray, c: FloatArray, v: FloatArray, period: int) -> FloatArray:
    mfm = _safe_div((c - low) - (h - c), h - low, 0.0)
    return _safe_div(rolling_sum_array(mfm * v, period), rolling_sum_array(v, period), 0.0)


def bias(c: FloatArray, period: int) -> FloatArray:
    ma = sma_array(c, period)
    return _safe_div(100.0 * (c - ma), ma, 0.0)


def awesome_osc(h: FloatArray, low: FloatArray, fast: int, slow: int) -> FloatArray:
    mid = 0.5 * (h + low)
    return sma_array(mid, fast) - sma_array(mid, slow)


def vortex(h: FloatArray, low: FloatArray, c: FloatArray, period: int) -> tuple[FloatArray, FloatArray]:
    vm_p = np.abs(h - shift_causal_array(low, 1))
    vm_m = np.abs(low - shift_causal_array(h, 1))
    tr = true_range_array(h, low, c)
    tr_s = rolling_sum_array(tr, period)
    return (
        _safe_div(rolling_sum_array(vm_p, period), tr_s, 1.0),
        _safe_div(rolling_sum_array(vm_m, period), tr_s, 1.0),
    )


def trix(c: FloatArray, period: int, signal: int) -> tuple[FloatArray, FloatArray]:
    e3 = _ema_nan_safe(_ema_nan_safe(ema_array(c, period), period), period)
    prev = shift_causal_array(e3, 1)
    t = _safe_div(100.0 * (e3 - prev), prev, 0.0)
    return t, _ema_nan_safe(t, signal)


def ultimate_osc(h: FloatArray, low: FloatArray, c: FloatArray, p1: int, p2: int, p3: int) -> FloatArray:
    prev_c = shift_causal_array(c, 1)
    bp = c - np.fmin(low, prev_c)
    tr = np.fmax(h, prev_c) - np.fmin(low, prev_c)
    bp = np.where(np.isnan(prev_c), np.nan, bp)
    tr = np.where(np.isnan(prev_c), np.nan, tr)
    a1 = _safe_div(rolling_sum_array(bp, p1), rolling_sum_array(tr, p1), 0.5)
    a2 = _safe_div(rolling_sum_array(bp, p2), rolling_sum_array(tr, p2), 0.5)
    a3 = _safe_div(rolling_sum_array(bp, p3), rolling_sum_array(tr, p3), 0.5)
    return 100.0 * (4.0 * a1 + 2.0 * a2 + a3) / 7.0


def choppiness(h: FloatArray, low: FloatArray, c: FloatArray, period: int) -> FloatArray:
    p = max(2, int(period))
    atr1 = true_range_array(h, low, c)
    span = rolling_max_array(h, p) - rolling_min_array(low, p)
    ratio = _safe_div(rolling_sum_array(atr1, p), span, np.nan)
    return np.where(ratio > 0, 100.0 * np.log10(np.where(ratio > 0, ratio, 1.0)) / math.log10(p), np.nan)


def rvol(v: FloatArray, period: int) -> FloatArray:
    """相對成交量：本根量 ÷ 前 N 根平均量（不含本根）。"""
    base = shift_causal_array(sma_array(v, period), 1)
    return _safe_div(v, base, 1.0)


def heikin_ashi(
    o: FloatArray, h: FloatArray, low: FloatArray, c: FloatArray
) -> tuple[FloatArray, FloatArray, FloatArray, FloatArray, FloatArray]:
    n = len(c)
    ha_c = (o + h + low + c) / 4.0
    ha_o = np.full(n, np.nan)
    for i in range(n):
        ha_o[i] = (
            0.5 * (o[i] + c[i]) if i == 0 or math.isnan(ha_o[i - 1]) else 0.5 * (ha_o[i - 1] + ha_c[i - 1])
        )
    ha_h = np.fmax(h, np.fmax(ha_o, ha_c))
    ha_l = np.fmin(low, np.fmin(ha_o, ha_c))
    trend = np.where(ha_c >= ha_o, 1.0, -1.0)
    return ha_o, ha_h, ha_l, ha_c, trend


def pivot_points(h: FloatArray, low: FloatArray, c: FloatArray, period: int) -> dict[str, FloatArray]:
    """樞紐點：用「前 N 根」（不含本根）的高、低、收算 P、R1/R2、S1/S2。"""
    p = max(1, int(period))
    ph = shift_causal_array(rolling_max_array(h, p), 1)
    pl_ = shift_causal_array(rolling_min_array(low, p), 1)
    pc = shift_causal_array(c, 1)
    piv = (ph + pl_ + pc) / 3.0
    return {
        "pivot": piv,
        "r1": 2.0 * piv - pl_,
        "s1": 2.0 * piv - ph,
        "r2": piv + (ph - pl_),
        "s2": piv - (ph - pl_),
    }


def atr_percent(h: FloatArray, low: FloatArray, c: FloatArray, period: int) -> FloatArray:
    return _safe_div(100.0 * atr_array(h, low, c, period), c, np.nan)
