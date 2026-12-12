"""Strictly causal vector and streaming implementations for all 26 built-in indicators."""

import math
from collections.abc import Mapping
from typing import Any

import numpy as np
import polars as pl

from trad.indicators.specs import BUILTIN_INDICATOR_SPECS

FloatArray = np.ndarray


class StreamingEMA:
    """O(1) incremental Exponential Moving Average verified to < 1e-11 against batch."""

    def __init__(self, period: int) -> None:
        if period < 1:
            raise ValueError("EMA period must be >= 1")
        self.alpha = 2.0 / (period + 1.0)
        self._state: float | None = None

    def update(self, value: float) -> float:
        if not math.isfinite(value):
            return float("nan") if self._state is None else self._state
        if self._state is None:
            self._state = value
        else:
            self._state = self.alpha * value + (1.0 - self.alpha) * self._state
        return self._state


class StreamingKalman:
    """O(1) strictly causal 1D local-level Kalman Filter (zero backward RTS smoothing)."""

    def __init__(self, process_var: float = 5e-4, measurement_var: float = 1e-2) -> None:
        self.q = max(1e-12, float(process_var))
        self.r = max(1e-12, float(measurement_var))
        self._x: float | None = None
        self._p: float = 1.0

    def update(self, z: float) -> float:
        if not math.isfinite(z):
            return float("nan") if self._x is None else self._x
        if self._x is None:
            self._x = z
            self._p = self.r
            return self._x
        p_pred = self._p + self.q
        k_gain = p_pred / (p_pred + self.r)
        self._x = self._x + k_gain * (z - self._x)
        self._p = (1.0 - k_gain) * p_pred
        return self._x


def sma_array(src: FloatArray, period: int) -> FloatArray:
    n = len(src)
    p = max(1, int(period))
    out = np.full(n, np.nan, dtype=np.float64)
    if n < p:
        return out
    acc = 0.0
    nan_count = 0
    for i in range(n):
        v = float(src[i])
        if math.isnan(v):
            nan_count += 1
        else:
            acc += v
        if i >= p:
            old = float(src[i - p])
            if math.isnan(old):
                nan_count -= 1
            else:
                acc -= old
        if i >= p - 1 and nan_count == 0:
            out[i] = acc / p
    return out


def ema_array(src: FloatArray, period: int) -> FloatArray:
    n = len(src)
    p = max(1, int(period))
    alpha = 2.0 / (p + 1.0)
    out = np.full(n, np.nan, dtype=np.float64)
    state: float | None = None
    for i in range(n):
        v = float(src[i])
        if math.isnan(v):
            continue
        state = v if state is None else (alpha * v + (1.0 - alpha) * state)
        out[i] = state
    return out


def rma_array(src: FloatArray, period: int) -> FloatArray:
    """Wilder's smoothing (alpha = 1 / period) seeded causally by initial p-bar average."""
    n = len(src)
    p = max(1, int(period))
    out = np.full(n, np.nan, dtype=np.float64)
    valid_vals: list[float] = []
    state: float | None = None
    for i in range(n):
        v = float(src[i])
        if math.isnan(v):
            continue
        if state is None:
            valid_vals.append(v)
            if len(valid_vals) == p:
                state = sum(valid_vals) / p
                out[i] = state
        else:
            state = (state * (p - 1.0) + v) / p
            out[i] = state
    return out


def wma_array(src: FloatArray, period: int) -> FloatArray:
    n = len(src)
    p = max(1, int(period))
    out = np.full(n, np.nan, dtype=np.float64)
    weights = np.arange(1, p + 1, dtype=np.float64)
    denom = float(weights.sum())
    for i in range(p - 1, n):
        win = src[i - p + 1 : i + 1]
        if not np.isnan(win).any():
            out[i] = float(np.dot(win, weights) / denom)
    return out


def rolling_std_array(src: FloatArray, period: int) -> FloatArray:
    n = len(src)
    p = max(2, int(period))
    out = np.full(n, np.nan, dtype=np.float64)
    for i in range(p - 1, n):
        win = src[i - p + 1 : i + 1]
        if not np.isnan(win).any():
            out[i] = float(np.std(win, ddof=0))
    return out


def rolling_max_array(src: FloatArray, period: int) -> FloatArray:
    n = len(src)
    p = max(1, int(period))
    out = np.full(n, np.nan, dtype=np.float64)
    for i in range(p - 1, n):
        win = src[i - p + 1 : i + 1]
        if not np.isnan(win).any():
            out[i] = float(np.max(win))
    return out


def rolling_min_array(src: FloatArray, period: int) -> FloatArray:
    n = len(src)
    p = max(1, int(period))
    out = np.full(n, np.nan, dtype=np.float64)
    for i in range(p - 1, n):
        win = src[i - p + 1 : i + 1]
        if not np.isnan(win).any():
            out[i] = float(np.min(win))
    return out


def shift_causal_array(src: FloatArray, lag: int) -> FloatArray:
    if lag < 0:
        raise ValueError("Negative lag shift is a look-ahead bias violation")
    n = len(src)
    if lag == 0:
        return src.copy()
    out = np.full(n, np.nan, dtype=np.float64)
    if lag < n:
        out[lag:] = src[: n - lag]
    return out


def true_range_array(high: FloatArray, low: FloatArray, close: FloatArray) -> FloatArray:
    n = len(close)
    tr = np.full(n, np.nan, dtype=np.float64)
    if n == 0:
        return tr
    tr[0] = high[0] - low[0]
    for i in range(1, n):
        pc = close[i - 1]
        tr[i] = max(high[i] - low[i], abs(high[i] - pc), abs(low[i] - pc))
    return tr


def atr_array(high: FloatArray, low: FloatArray, close: FloatArray, period: int) -> FloatArray:
    return rma_array(true_range_array(high, low, close), period)


def rsi_array(src: FloatArray, period: int) -> FloatArray:
    n = len(src)
    p = max(1, int(period))
    gains = np.full(n, np.nan, dtype=np.float64)
    losses = np.full(n, np.nan, dtype=np.float64)
    for i in range(1, n):
        if math.isnan(src[i]) or math.isnan(src[i - 1]):
            continue
        diff = float(src[i] - src[i - 1])
        gains[i] = max(0.0, diff)
        losses[i] = max(0.0, -diff)
    avg_g = rma_array(gains, p)
    avg_l = rma_array(losses, p)
    out = np.full(n, np.nan, dtype=np.float64)
    for i in range(n):
        if math.isnan(avg_g[i]) or math.isnan(avg_l[i]):
            continue
        if avg_l[i] <= 1e-15:
            out[i] = 100.0 if avg_g[i] > 1e-15 else 50.0
        else:
            rs = avg_g[i] / avg_l[i]
            out[i] = 100.0 - (100.0 / (1.0 + rs))
    return out


def adx_arrays(
    high: FloatArray,
    low: FloatArray,
    close: FloatArray,
    period: int,
) -> tuple[FloatArray, FloatArray, FloatArray]:
    n = len(close)
    p = max(2, int(period))
    plus_dm = np.full(n, np.nan, dtype=np.float64)
    minus_dm = np.full(n, np.nan, dtype=np.float64)
    for i in range(1, n):
        up = float(high[i] - high[i - 1])
        down = float(low[i - 1] - low[i])
        plus_dm[i] = up if (up > down and up > 0.0) else 0.0
        minus_dm[i] = down if (down > up and down > 0.0) else 0.0

    atr_v = atr_array(high, low, close, p)
    sm_plus = rma_array(plus_dm, p)
    sm_minus = rma_array(minus_dm, p)

    plus_di = np.full(n, np.nan, dtype=np.float64)
    minus_di = np.full(n, np.nan, dtype=np.float64)
    dx = np.full(n, np.nan, dtype=np.float64)

    for i in range(n):
        if math.isnan(atr_v[i]) or math.isnan(sm_plus[i]) or math.isnan(sm_minus[i]) or atr_v[i] <= 1e-15:
            continue
        pdi = 100.0 * sm_plus[i] / atr_v[i]
        mdi = 100.0 * sm_minus[i] / atr_v[i]
        plus_di[i] = pdi
        minus_di[i] = mdi
        denom = pdi + mdi
        dx[i] = 0.0 if denom <= 1e-15 else 100.0 * abs(pdi - mdi) / denom

    adx_v = rma_array(dx, p)
    return adx_v, plus_di, minus_di


def _rs_stat(returns_slice: FloatArray) -> float:
    m = len(returns_slice)
    if m < 8:
        return float("nan")
    mean_r = float(np.mean(returns_slice))
    std_r = float(np.std(returns_slice, ddof=0))
    if std_r <= 1e-15:
        return 0.5
    dev = np.cumsum(returns_slice - mean_r)
    r_val = float(np.max(dev) - np.min(dev))
    if r_val <= 1e-15:
        return 0.5
    return r_val / std_r


def hurst_array(close: FloatArray, period: int) -> FloatArray:
    """Multi-scale rolling Rescaled-Range (R/S) Hurst Exponent strictly causal on [t-period+1 : t]."""
    n = len(close)
    p = max(20, int(period))
    out = np.full(n, np.nan, dtype=np.float64)
    if n <= p:
        return out

    log_ret = np.full(n, np.nan, dtype=np.float64)
    for i in range(1, n):
        if close[i] > 0.0 and close[i - 1] > 0.0:
            log_ret[i] = math.log(float(close[i]) / float(close[i - 1]))

    scales = sorted({max(8, p // 4), max(12, p // 2), p})
    for i in range(p, n):
        win = log_ret[i - p + 1 : i + 1]
        if np.isnan(win).any():
            continue
        xs: list[float] = []
        ys: list[float] = []
        for s in scales:
            n_chunks = p // s
            if n_chunks < 1:
                continue
            rs_vals: list[float] = []
            for c_idx in range(n_chunks):
                sub = win[p - (c_idx + 1) * s : p - c_idx * s]
                stat = _rs_stat(sub)
                if math.isfinite(stat) and stat > 0.0:
                    rs_vals.append(stat)
            if rs_vals:
                xs.append(math.log(float(s)))
                ys.append(math.log(sum(rs_vals) / len(rs_vals)))
        if len(xs) >= 2:
            x_arr = np.array(xs)
            y_arr = np.array(ys)
            vx = float(np.var(x_arr))
            h_est = float(np.cov(x_arr, y_arr, ddof=0)[0, 1] / vx) if vx > 1e-12 else 0.5
        elif len(xs) == 1 and xs[0] > 0:
            h_est = ys[0] / xs[0]
        else:
            h_est = 0.5
        out[i] = float(np.clip(h_est, 0.05, 0.95))
    return out


def variance_ratio_array(close: FloatArray, period: int, lag_q: int) -> FloatArray:
    """Lo & MacKinlay (1988) unbiased rolling variance ratio VR(q)."""
    n = len(close)
    p = max(16, int(period))
    q = max(2, int(lag_q))
    out = np.full(n, np.nan, dtype=np.float64)
    if n <= p + q:
        return out
    log_p = np.log(np.maximum(close, 1e-12))
    r1 = np.full(n, np.nan, dtype=np.float64)
    rq = np.full(n, np.nan, dtype=np.float64)
    r1[1:] = log_p[1:] - log_p[:-1]
    rq[q:] = log_p[q:] - log_p[:-q]

    for i in range(p + q, n):
        w1 = r1[i - p + 1 : i + 1]
        wq = rq[i - p + q : i + 1]
        if len(wq) < 4 or np.isnan(w1).any() or np.isnan(wq).any():
            continue
        v1 = float(np.var(w1, ddof=1))
        vq = float(np.var(wq, ddof=1))
        out[i] = 1.0 if v1 <= 1e-15 else vq / (q * v1)
    return out


def kama_arrays(
    close: FloatArray,
    er_period: int,
    fast_period: int,
    slow_period: int,
) -> tuple[FloatArray, FloatArray]:
    """Perry Kaufman's Adaptive Moving Average."""
    n = len(close)
    p = max(2, int(er_period))
    fast_sc = 2.0 / (max(2, int(fast_period)) + 1.0)
    slow_sc = 2.0 / (max(3, int(slow_period)) + 1.0)
    kama = np.full(n, np.nan, dtype=np.float64)
    er = np.full(n, np.nan, dtype=np.float64)
    if n <= p:
        return kama, er

    kama[p] = float(close[p])
    for i in range(p, n):
        direction = abs(float(close[i] - close[i - p]))
        volatility = float(np.sum(np.abs(np.diff(close[i - p : i + 1]))))
        er_val = 0.0 if volatility <= 1e-15 else direction / volatility
        er[i] = er_val
        if i > p:
            sc = (er_val * (fast_sc - slow_sc) + slow_sc) ** 2
            kama[i] = kama[i - 1] + sc * (float(close[i]) - kama[i - 1])
    return kama, er


def kalman_arrays(
    close: FloatArray,
    process_var: float,
    measurement_var: float,
) -> tuple[FloatArray, FloatArray, FloatArray]:
    n = len(close)
    val = np.full(n, np.nan, dtype=np.float64)
    slope = np.full(n, np.nan, dtype=np.float64)
    gain = np.full(n, np.nan, dtype=np.float64)
    q = max(1e-12, float(process_var))
    r = max(1e-12, float(measurement_var))
    x: float | None = None
    p = 1.0
    for i in range(n):
        z = float(close[i])
        if math.isnan(z):
            continue
        if x is None:
            x = z
            p = r
            val[i] = x
            slope[i] = 0.0
            gain[i] = 1.0
        else:
            prev_x = x
            p_pred = p + q
            k = p_pred / (p_pred + r)
            x = x + k * (z - x)
            p = (1.0 - k) * p_pred
            val[i] = x
            slope[i] = x - prev_x
            gain[i] = k
    return val, slope, gain


def super_smoother_array(close: FloatArray, period: int) -> FloatArray:
    """John Ehlers (2013) Cycle Analytics for Traders 2-Pole SuperSmoother Filter."""
    n = len(close)
    p = max(4.0, float(period))
    a1 = math.exp(-math.sqrt(2.0) * math.pi / p)
    b1 = 2.0 * a1 * math.cos(math.sqrt(2.0) * math.pi / p)
    c2 = b1
    c3 = -(a1 * a1)
    c1 = 1.0 - c2 - c3
    out = np.full(n, np.nan, dtype=np.float64)
    if n == 0:
        return out
    out[0] = float(close[0])
    if n > 1:
        out[1] = float(close[1])
    for i in range(2, n):
        out[i] = c1 * 0.5 * float(close[i] + close[i - 1]) + c2 * out[i - 1] + c3 * out[i - 2]
    return out


def supertrend_arrays(
    high: FloatArray,
    low: FloatArray,
    close: FloatArray,
    period: int,
    multiplier: float,
) -> tuple[FloatArray, FloatArray, FloatArray, FloatArray]:
    n = len(close)
    atr_v = atr_array(high, low, close, period)
    mult = float(multiplier)
    hl2 = 0.5 * (high + low)
    basic_upper = hl2 + mult * atr_v
    basic_lower = hl2 - mult * atr_v

    final_upper = np.full(n, np.nan, dtype=np.float64)
    final_lower = np.full(n, np.nan, dtype=np.float64)
    st = np.full(n, np.nan, dtype=np.float64)
    direction = np.full(n, np.nan, dtype=np.float64)

    started = False
    for i in range(n):
        if math.isnan(atr_v[i]):
            continue
        if not started:
            final_upper[i] = float(basic_upper[i])
            final_lower[i] = float(basic_lower[i])
            direction[i] = 1.0
            st[i] = final_lower[i]
            started = True
            continue

        bu = float(basic_upper[i])
        bl = float(basic_lower[i])
        pu = final_upper[i - 1]
        pl_v = final_lower[i - 1]
        pc = float(close[i - 1])
        c = float(close[i])

        final_upper[i] = bu if (bu < pu or pc > pu) else pu
        final_lower[i] = bl if (bl > pl_v or pc < pl_v) else pl_v

        prev_dir = direction[i - 1]
        if prev_dir == -1.0 and c > final_upper[i]:
            direction[i] = 1.0
        elif prev_dir == 1.0 and c < final_lower[i]:
            direction[i] = -1.0
        else:
            direction[i] = prev_dir

        st[i] = final_lower[i] if direction[i] == 1.0 else final_upper[i]

    return st, direction, final_upper, final_lower


def ttm_squeeze_arrays(
    high: FloatArray,
    low: FloatArray,
    close: FloatArray,
    period: int,
    bb_std: float,
    kc_mult: float,
) -> tuple[FloatArray, FloatArray, FloatArray]:
    n = len(close)
    p = max(5, int(period))
    bb_mid = sma_array(close, p)
    bb_sd = rolling_std_array(close, p)
    bb_up = bb_mid + float(bb_std) * bb_sd
    bb_lo = bb_mid - float(bb_std) * bb_sd

    kc_mid = ema_array(close, p)
    kc_atr = atr_array(high, low, close, p)
    kc_up = kc_mid + float(kc_mult) * kc_atr
    kc_lo = kc_mid - float(kc_mult) * kc_atr

    hh = rolling_max_array(high, p)
    ll = rolling_min_array(low, p)
    delta = close - 0.5 * (0.5 * (hh + ll) + bb_mid)

    mom = np.full(n, np.nan, dtype=np.float64)
    sq_on = np.full(n, np.nan, dtype=np.float64)
    sq_fired = np.full(n, np.nan, dtype=np.float64)

    x = np.arange(p, dtype=np.float64)
    xm = float(x.mean())
    x_denom = float(np.sum((x - xm) ** 2))

    for i in range(n):
        if not any(math.isnan(v) for v in (bb_up[i], bb_lo[i], kc_up[i], kc_lo[i])):
            on = 1.0 if (bb_up[i] < kc_up[i] and bb_lo[i] > kc_lo[i]) else 0.0
            sq_on[i] = on
            prev_on = sq_on[i - 1] if i > 0 and not math.isnan(sq_on[i - 1]) else 0.0
            sq_fired[i] = 1.0 if (prev_on == 1.0 and on == 0.0) else 0.0
        if i >= p - 1:
            win = delta[i - p + 1 : i + 1]
            if not np.isnan(win).any():
                ym = float(np.mean(win))
                slope = float(np.dot(x - xm, win - ym) / x_denom)
                mom[i] = ym + slope * (p - 1.0 - xm)

    return mom, sq_on, sq_fired


def connors_rsi_array(
    close: FloatArray,
    rsi_period: int,
    streak_period: int,
    rank_period: int,
) -> FloatArray:
    n = len(close)
    r_price = rsi_array(close, max(2, int(rsi_period)))
    streak = np.zeros(n, dtype=np.float64)
    for i in range(1, n):
        if close[i] > close[i - 1]:
            streak[i] = (streak[i - 1] + 1.0) if streak[i - 1] > 0.0 else 1.0
        elif close[i] < close[i - 1]:
            streak[i] = (streak[i - 1] - 1.0) if streak[i - 1] < 0.0 else -1.0
        else:
            streak[i] = 0.0
    r_streak = rsi_array(streak, max(2, int(streak_period)))

    rp = max(5, int(rank_period))
    ret1 = np.full(n, np.nan, dtype=np.float64)
    for i in range(1, n):
        if close[i - 1] > 0:
            ret1[i] = (close[i] - close[i - 1]) / close[i - 1]

    pct_rank = np.full(n, np.nan, dtype=np.float64)
    for i in range(rp + 1, n):
        cur = ret1[i]
        hist = ret1[i - rp : i]
        if not math.isnan(cur) and not np.isnan(hist).any():
            pct_rank[i] = 100.0 * float(np.sum(hist < cur)) / rp

    out = np.full(n, np.nan, dtype=np.float64)
    for i in range(n):
        if not any(math.isnan(v) for v in (r_price[i], r_streak[i], pct_rank[i])):
            out[i] = (r_price[i] + r_streak[i] + pct_rank[i]) / 3.0
    return out


def compute_indicator(
    df: pl.DataFrame,
    name: str,
    params: Mapping[str, float | int] | None = None,
) -> dict[str, FloatArray]:
    """Compute any built-in indicator on an OHLCV Polars DataFrame."""
    key = name.strip().upper()
    cfg = dict(params or {})

    if key not in BUILTIN_INDICATOR_SPECS:
        raise KeyError(f"Unknown indicator: {name!r}")

    spec = BUILTIN_INDICATOR_SPECS[key]
    for p_spec in spec.params:
        cfg.setdefault(p_spec.name, p_spec.default)

    o = df["open"].to_numpy().astype(np.float64, copy=False)
    h = df["high"].to_numpy().astype(np.float64, copy=False)
    low = df["low"].to_numpy().astype(np.float64, copy=False)
    c = df["close"].to_numpy().astype(np.float64, copy=False)
    v = df["volume"].to_numpy().astype(np.float64, copy=False)

    if key == "SMA":
        return {"value": sma_array(c, int(cfg["period"]))}
    if key == "EMA":
        return {"value": ema_array(c, int(cfg["period"]))}
    if key == "WMA":
        return {"value": wma_array(c, int(cfg["period"]))}
    if key == "HURST":
        return {"value": hurst_array(c, int(cfg["period"]))}
    if key == "VARIANCE_RATIO":
        return {"value": variance_ratio_array(c, int(cfg["period"]), int(cfg["lag_q"]))}
    if key == "REGIME_CLASSIFIER":
        from trad.regime.classifier import compute_regime_arrays

        code_arr, adx_v, vol_pct = compute_regime_arrays(
            df,
            slow_ema=int(cfg["slow_ema"]),
            adx_period=int(cfg["adx_period"]),
            vol_window=int(cfg["vol_window"]),
        )
        return {"code": code_arr, "adx": adx_v, "vol_pct": vol_pct}
    if key == "KAMA":
        val, er = kama_arrays(c, int(cfg["er_period"]), int(cfg["fast_period"]), int(cfg["slow_period"]))
        return {"value": val, "er": er}
    if key == "KALMAN":
        val, slp, gn = kalman_arrays(c, float(cfg["process_var"]), float(cfg["measurement_var"]))
        return {"value": val, "slope": slp, "gain": gn}
    if key == "SUPER_SMOOTHER":
        return {"value": super_smoother_array(c, int(cfg["period"]))}
    if key == "SUPERTREND":
        st, d_arr, up, lo = supertrend_arrays(h, low, c, int(cfg["period"]), float(cfg["multiplier"]))
        return {"value": st, "direction": d_arr, "upper": up, "lower": lo}
    if key == "CHANDELIER_EXIT":
        p = int(cfg["period"])
        mult = float(cfg["multiplier"])
        atr_v = atr_array(h, low, c, p)
        hh = rolling_max_array(h, p)
        ll = rolling_min_array(low, p)
        return {"long_stop": hh - mult * atr_v, "short_stop": ll + mult * atr_v}
    if key == "ICHIMOKU":
        tp = int(cfg["tenkan_period"])
        kp = int(cfg["kijun_period"])
        sp = int(cfg["senkou_b_period"])
        tenkan = 0.5 * (rolling_max_array(h, tp) + rolling_min_array(low, tp))
        kijun = 0.5 * (rolling_max_array(h, kp) + rolling_min_array(low, kp))
        # Causal cloud at present bar t was projected kp bars ago!
        senkou_a = shift_causal_array(0.5 * (tenkan + kijun), kp)
        senkou_b_raw = 0.5 * (rolling_max_array(h, sp) + rolling_min_array(low, sp))
        senkou_b = shift_causal_array(senkou_b_raw, kp)
        return {"tenkan": tenkan, "kijun": kijun, "senkou_a": senkou_a, "senkou_b": senkou_b}
    if key == "ATR":
        return {"value": atr_array(h, low, c, int(cfg["period"]))}
    if key == "BOLLINGER":
        p = int(cfg["period"])
        k_std = float(cfg["num_std"])
        mid = sma_array(c, p)
        sd = rolling_std_array(c, p)
        up = mid + k_std * sd
        lo = mid - k_std * sd
        span = up - lo
        bw = np.where(mid > 1e-12, span / mid, np.nan)
        pct_b = np.where(span > 1e-12, (c - lo) / span, 0.5)
        pct_b = np.where(np.isnan(mid), np.nan, pct_b)
        return {"mid": mid, "upper": up, "lower": lo, "bandwidth": bw, "pct_b": pct_b}
    if key == "KELTNER":
        mid = ema_array(c, int(cfg["ema_period"]))
        atr_v = atr_array(h, low, c, int(cfg["atr_period"]))
        m = float(cfg["multiplier"])
        return {"mid": mid, "upper": mid + m * atr_v, "lower": mid - m * atr_v}
    if key == "DONCHIAN":
        p = int(cfg["period"])
        up = rolling_max_array(h, p)
        lo = rolling_min_array(low, p)
        mid = 0.5 * (up + lo)
        return {
            "upper": up,
            "lower": lo,
            "mid": mid,
            "breakout_high": shift_causal_array(up, 1),
            "breakout_low": shift_causal_array(lo, 1),
        }
    if key == "TTM_SQUEEZE":
        mom, sq_on, sq_f = ttm_squeeze_arrays(
            h, low, c, int(cfg["period"]), float(cfg["bb_std"]), float(cfg["kc_mult"])
        )
        return {"momentum": mom, "squeeze_on": sq_on, "squeeze_fired": sq_f}
    if key == "RSI":
        return {"value": rsi_array(c, int(cfg["period"]))}
    if key == "CONNORS_RSI":
        return {
            "value": connors_rsi_array(
                c, int(cfg["rsi_period"]), int(cfg["streak_period"]), int(cfg["rank_period"])
            )
        }
    if key == "DYNAMIC_ZSCORE":
        p = int(cfg["period"])
        vw = max(10, int(cfg["vol_window"]))
        mid = sma_array(c, p)
        sd = rolling_std_array(c, p)
        z = np.where(sd > 1e-12, (c - mid) / sd, 0.0)
        z = np.where(np.isnan(mid) | np.isnan(sd), np.nan, z)
        rel_vol = np.where(mid > 1e-12, sd / mid, np.nan)
        base_vol = sma_array(rel_vol, vw)
        ratio = np.clip(np.where(base_vol > 1e-12, rel_vol / base_vol, 1.0), 0.75, 1.75)
        up_t = np.where(np.isnan(z), np.nan, 2.0 * ratio)
        lo_t = np.where(np.isnan(z), np.nan, -2.0 * ratio)
        return {"value": z, "upper_thresh": up_t, "lower_thresh": lo_t}
    if key == "MACD":
        fast_e = ema_array(c, int(cfg["fast"]))
        slow_e = ema_array(c, int(cfg["slow"]))
        macd_line = fast_e - slow_e
        sig_line = ema_array(macd_line, int(cfg["signal"]))
        return {"macd": macd_line, "signal": sig_line, "hist": macd_line - sig_line}
    if key == "STOCHASTIC":
        kp = int(cfg["k_period"])
        ll = rolling_min_array(low, kp)
        hh = rolling_max_array(h, kp)
        denom = hh - ll
        raw_k = np.where(denom > 1e-12, 100.0 * (c - ll) / denom, 50.0)
        raw_k = np.where(np.isnan(ll) | np.isnan(hh), np.nan, raw_k)
        sm_k = sma_array(raw_k, max(1, int(cfg["smooth_k"])))
        sm_d = sma_array(sm_k, max(1, int(cfg["d_period"])))
        return {"k": sm_k, "d": sm_d}
    if key == "ADX":
        adx_v, pdi, mdi = adx_arrays(h, low, c, int(cfg["period"]))
        return {"value": adx_v, "plus_di": pdi, "minus_di": mdi}
    if key == "CCI":
        p = max(2, int(cfg["period"]))
        tp = (h + low + c) / 3.0
        tp_sma = sma_array(tp, p)
        cci = np.full(len(c), np.nan, dtype=np.float64)
        for i in range(p - 1, len(c)):
            win = tp[i - p + 1 : i + 1]
            if not np.isnan(win).any() and not math.isnan(tp_sma[i]):
                mad = float(np.mean(np.abs(win - tp_sma[i])))
                cci[i] = 0.0 if mad <= 1e-12 else float((tp[i] - tp_sma[i]) / (0.015 * mad))
        return {"value": cci}
    if key == "VWAP_BANDS":
        p = max(2, int(cfg["period"]))
        k_std = float(cfg["num_std"])
        tp = (h + low + c) / 3.0
        n = len(c)
        vwap = np.full(n, np.nan, dtype=np.float64)
        vw_sd = np.full(n, np.nan, dtype=np.float64)
        for i in range(p - 1, n):
            w_tp = tp[i - p + 1 : i + 1]
            w_v = np.maximum(v[i - p + 1 : i + 1], 1e-9)
            v_sum = float(np.sum(w_v))
            mean_vw = float(np.dot(w_tp, w_v) / v_sum)
            var_vw = float(np.dot((w_tp - mean_vw) ** 2, w_v) / v_sum)
            vwap[i] = mean_vw
            vw_sd[i] = math.sqrt(max(0.0, var_vw))
        up = vwap + k_std * vw_sd
        lo = vwap - k_std * vw_sd
        z = np.where(vw_sd > 1e-12, (c - vwap) / vw_sd, 0.0)
        z = np.where(np.isnan(vwap), np.nan, z)
        return {"vwap": vwap, "upper": up, "lower": lo, "zscore": z}
    if key == "OBV":
        n = len(c)
        obv = np.zeros(n, dtype=np.float64)
        for i in range(1, n):
            if c[i] > c[i - 1]:
                obv[i] = obv[i - 1] + v[i]
            elif c[i] < c[i - 1]:
                obv[i] = obv[i - 1] - v[i]
            else:
                obv[i] = obv[i - 1]
        return {"value": obv, "signal": ema_array(obv, int(cfg["signal_period"]))}
    if key == "DUAL_THRUST":
        p = max(2, int(cfg["period"]))
        k1 = float(cfg["k1"])
        k2 = float(cfg["k2"])
        hh = shift_causal_array(rolling_max_array(h, p), 1)
        ll = shift_causal_array(rolling_min_array(low, p), 1)
        hc = shift_causal_array(rolling_max_array(c, p), 1)
        lc = shift_causal_array(rolling_min_array(c, p), 1)
        rng = np.maximum(hh - lc, hc - ll)
        return {"upper": o + k1 * rng, "lower": o - k2 * rng, "range": rng}
    if key == "ORB_RANGE":
        w = max(2, int(cfg["window"]))
        orb_h = shift_causal_array(rolling_max_array(h, w), 1)
        orb_l = shift_causal_array(rolling_min_array(low, w), 1)
        orb_mid = 0.5 * (orb_h + orb_l)
        orb_w = np.maximum(0.0, orb_h - orb_l)
        return {"high": orb_h, "low": orb_l, "mid": orb_mid, "width": orb_w}
    if key == "FUNDING_ZSCORE":
        p = max(5, int(cfg["period"]))
        n = len(c)
        raw_sig = np.full(n, np.nan, dtype=np.float64)
        has_fund = "funding_rate" in df.columns
        if has_fund:
            f_col = df["funding_rate"].to_numpy().astype(np.float64, copy=False)
            last_f = np.nan
            for idx_f in range(n):
                if not math.isnan(float(f_col[idx_f])):
                    last_f = float(f_col[idx_f])
                raw_sig[idx_f] = last_f
        # Fallback to causal volume-weighted return crowding proxy when spot/equity has no funding
        if not has_fund or np.all(np.isnan(raw_sig)):
            prev_c = shift_causal_array(c, 1)
            ret = np.where(prev_c > 1e-12, (c - prev_c) / prev_c, 0.0)
            v_ma = sma_array(np.maximum(v, 1e-9), min(p, max(2, n // 2)))
            v_rel = np.where(v_ma > 1e-12, np.clip(v / v_ma, 0.2, 4.0), 1.0)
            raw_sig = ema_array(ret * v_rel, max(3, p // 4))

        out_z = np.full(n, np.nan, dtype=np.float64)
        for idx_z in range(p - 1, n):
            win_z = raw_sig[idx_z - p + 1 : idx_z + 1]
            valid_w = win_z[~np.isnan(win_z)]
            if len(valid_w) >= max(4, p // 2):
                mu_w = float(np.mean(valid_w))
                sd_w = float(np.std(valid_w, ddof=0))
                out_z[idx_z] = 0.0 if sd_w <= 1e-12 else float((raw_sig[idx_z] - mu_w) / sd_w)
        return {"value": out_z}

    if key in _POPULAR_KEYS:
        from trad.indicators import popular as pop

        return _compute_popular(pop, key, cfg, o, h, low, c, v)

    raise KeyError(f"Unhandled indicator: {key}")


_POPULAR_KEYS = frozenset(
    {
        "KDJ",
        "BIAS",
        "WILLIAMS_R",
        "MFI",
        "STOCH_RSI",
        "PSAR",
        "AROON",
        "HMA",
        "DEMA",
        "TEMA",
        "VWMA",
        "ROC",
        "CMF",
        "AWESOME_OSC",
        "VORTEX",
        "TRIX",
        "ULTIMATE_OSC",
        "CHOP",
        "RVOL",
        "HEIKIN_ASHI",
        "PIVOT",
        "ATR_PCT",
    }
)


def _compute_popular(  # noqa: PLR0911
    pop: Any,
    key: str,
    cfg: dict[str, float | int],
    o: FloatArray,
    h: FloatArray,
    low: FloatArray,
    c: FloatArray,
    v: FloatArray,
) -> dict[str, FloatArray]:
    """熱門指標的分派（實作在 indicators/popular.py）。"""

    def ip(name: str) -> int:
        return int(cfg[name])

    if key == "KDJ":
        k, d, j = pop.kdj(h, low, c, ip("period"), ip("m1"), ip("m2"))
        return {"k": k, "d": d, "j": j}
    if key == "BIAS":
        return {"value": pop.bias(c, ip("period"))}
    if key == "WILLIAMS_R":
        return {"value": pop.williams_r(h, low, c, ip("period"))}
    if key == "MFI":
        return {"value": pop.mfi(h, low, c, v, ip("period"))}
    if key == "STOCH_RSI":
        k, d = pop.stoch_rsi(c, ip("rsi_period"), ip("stoch_period"), ip("k_smooth"), ip("d_smooth"))
        return {"k": k, "d": d}
    if key == "PSAR":
        sar, dirn = pop.parabolic_sar(h, low, float(cfg["step"]), float(cfg["max_af"]))
        return {"value": sar, "direction": dirn}
    if key == "AROON":
        up, dn = pop.aroon(h, low, ip("period"))
        return {"up": up, "down": dn, "osc": up - dn}
    if key == "HMA":
        return {"value": pop.hma(c, ip("period"))}
    if key == "DEMA":
        return {"value": pop.dema(c, ip("period"))}
    if key == "TEMA":
        return {"value": pop.tema(c, ip("period"))}
    if key == "VWMA":
        return {"value": pop.vwma(c, v, ip("period"))}
    if key == "ROC":
        return {"value": pop.roc(c, ip("period"))}
    if key == "CMF":
        return {"value": pop.cmf(h, low, c, v, ip("period"))}
    if key == "AWESOME_OSC":
        return {"value": pop.awesome_osc(h, low, ip("fast"), ip("slow"))}
    if key == "VORTEX":
        plus, minus = pop.vortex(h, low, c, ip("period"))
        return {"plus": plus, "minus": minus}
    if key == "TRIX":
        t, sig = pop.trix(c, ip("period"), ip("signal"))
        return {"value": t, "signal": sig}
    if key == "ULTIMATE_OSC":
        return {"value": pop.ultimate_osc(h, low, c, ip("p1"), ip("p2"), ip("p3"))}
    if key == "CHOP":
        return {"value": pop.choppiness(h, low, c, ip("period"))}
    if key == "RVOL":
        return {"value": pop.rvol(v, ip("period"))}
    if key == "HEIKIN_ASHI":
        ho, hh, hl, hc, tr = pop.heikin_ashi(o, h, low, c)
        return {"open": ho, "high": hh, "low": hl, "close": hc, "trend": tr}
    if key == "PIVOT":
        return pop.pivot_points(h, low, c, ip("period"))
    return {"value": pop.atr_percent(h, low, c, ip("period"))}  # ATR_PCT
