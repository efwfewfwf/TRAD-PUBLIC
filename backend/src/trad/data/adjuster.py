"""Causal CRSP-style forward total-return price adjustment for indicators (zero future leakage)."""

from collections.abc import Sequence

import numpy as np
import polars as pl

from trad.domain.models import Bar, CorporateAction


def build_causal_adjusted_frame(
    bars: Sequence[Bar],
    actions: Sequence[CorporateAction] = (),
) -> pl.DataFrame:
    """Build a Polars DataFrame with strictly causal adjusted OHLCV alongside raw prices.

    Uses forward cumulative total-return multipliers anchored at bar 0:
    - Only corporate actions with `prev_ts < ex_ts <= current_ts` update the cumulative factor.
    - Guarantees 100% truncation invariance (`adj[:k] == build(bars[:k])`) even when future
      splits or dividends exist after index `k`.
    """
    n = len(bars)
    if n == 0:
        return pl.DataFrame(
            schema={
                "ts_event": pl.Int64,
                "ts_init": pl.Int64,
                "open": pl.Float64,
                "high": pl.Float64,
                "low": pl.Float64,
                "close": pl.Float64,
                "volume": pl.Float64,
                "raw_open": pl.Float64,
                "raw_high": pl.Float64,
                "raw_low": pl.Float64,
                "raw_close": pl.Float64,
                "raw_volume": pl.Float64,
                "cum_adj_factor": pl.Float64,
                "funding_rate": pl.Float64,
            }
        )

    sorted_actions = sorted(actions, key=lambda a: (a.ex_ts, 0 if a.action_type == "SPLIT" else 1))
    act_idx = 0
    num_actions = len(sorted_actions)

    ts_event_arr = np.empty(n, dtype=np.int64)
    ts_init_arr = np.empty(n, dtype=np.int64)
    raw_o = np.empty(n, dtype=np.float64)
    raw_h = np.empty(n, dtype=np.float64)
    raw_l = np.empty(n, dtype=np.float64)
    raw_c = np.empty(n, dtype=np.float64)
    raw_v = np.empty(n, dtype=np.float64)
    price_mult = np.empty(n, dtype=np.float64)
    vol_mult = np.empty(n, dtype=np.float64)
    funding_arr = np.full(n, np.nan, dtype=np.float64)

    # Skip actions strictly at or before bar 0 (already reflected in bar 0's raw price)
    first_ts = bars[0].ts_event
    while act_idx < num_actions and sorted_actions[act_idx].ex_ts <= first_ts:
        act_idx += 1

    cum_price_factor = 1.0
    cum_vol_factor = 1.0

    for i, bar in enumerate(bars):
        if i > 0:
            prev_raw_close = raw_c[i - 1]
            while act_idx < num_actions and sorted_actions[act_idx].ex_ts <= bar.ts_event:
                act = sorted_actions[act_idx]
                if act.ex_ts > bars[i - 1].ts_event:
                    if act.action_type == "SPLIT":
                        ratio = float(act.split_ratio)
                        if ratio > 0.0:
                            cum_price_factor *= ratio
                            cum_vol_factor /= ratio
                            prev_raw_close /= ratio
                    elif act.action_type == "DIVIDEND":
                        div = float(act.cash_dividend)
                        if 0.0 < div < prev_raw_close:
                            cum_price_factor *= prev_raw_close / (prev_raw_close - div)
                act_idx += 1

        ts_event_arr[i] = bar.ts_event
        ts_init_arr[i] = bar.ts_init
        raw_o[i] = float(bar.open)
        raw_h[i] = float(bar.high)
        raw_l[i] = float(bar.low)
        raw_c[i] = float(bar.close)
        raw_v[i] = float(bar.volume)
        price_mult[i] = cum_price_factor
        vol_mult[i] = cum_vol_factor
        if bar.funding_rate is not None:
            funding_arr[i] = float(bar.funding_rate)

    return pl.DataFrame(
        {
            "ts_event": ts_event_arr,
            "ts_init": ts_init_arr,
            "open": raw_o * price_mult,
            "high": raw_h * price_mult,
            "low": raw_l * price_mult,
            "close": raw_c * price_mult,
            "volume": raw_v * vol_mult,
            "raw_open": raw_o,
            "raw_high": raw_h,
            "raw_low": raw_l,
            "raw_close": raw_c,
            "raw_volume": raw_v,
            "cum_adj_factor": price_mult,
            "funding_rate": funding_arr,
        }
    )
