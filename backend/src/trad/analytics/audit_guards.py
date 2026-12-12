"""Strategy-level lookahead bias detector and recursive indicator warmup auditor."""

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from trad.data.adjuster import build_causal_adjusted_frame
from trad.domain.models import Bar, CorporateAction
from trad.strategy.dsl import StrategyConfig, evaluate_strategy_frame

_RECURSIVE_INDICATORS: frozenset[str] = frozenset(
    {
        "EMA",
        "KAMA",
        "KALMAN",
        "SUPER_SMOOTHER",
        "SUPERTREND",
        "RSI",
        "CONNORS_RSI",
        "MACD",
        "ADX",
        "ATR",
        "KELTNER",
        "OBV",
    }
)


@dataclass(frozen=True)
class LookaheadAuditReport:
    passed: bool
    cut_points_checked: tuple[int, ...]
    leaking_conditions: tuple[str, ...]
    first_divergence_bar: int | None
    message: str


@dataclass(frozen=True)
class WarmupAuditReport:
    passed: bool
    configured_warmup_bars: int
    recommended_warmup_bars: int
    max_tail_drift: float
    message: str


def audit_strategy_lookahead(
    bars: Sequence[Bar],
    strategy: StrategyConfig,
    *,
    actions: Sequence[CorporateAction] = (),
    cut_ratios: tuple[float, ...] = (0.55, 0.78),
) -> LookaheadAuditReport:
    """Freqtrade-inspired `lookahead-analysis` across the entire strategy pipeline.

    Re-evaluates the full strategy on truncated bar prefixes and checks every entry/exit signal
    plus every individual HUD condition trace for future-data leakage.
    """
    n = len(bars)
    min_len = max(20, strategy.warmup_bars + 5)
    if n < min_len + 5:
        return LookaheadAuditReport(
            passed=True,
            cut_points_checked=(),
            leaking_conditions=(),
            first_divergence_bar=None,
            message="樣本長度不足以執行多切點截斷比對，略過檢查。",
        )

    full_df = build_causal_adjusted_frame(bars, actions)
    full_eval = evaluate_strategy_frame(full_df, strategy)

    cuts = tuple(sorted({max(min_len, min(n - 2, int(n * r))) for r in cut_ratios}))
    leaking: list[str] = []
    first_bad: int | None = None

    for cut in cuts:
        sub_df = build_causal_adjusted_frame(bars[:cut], actions)
        sub_eval = evaluate_strategy_frame(sub_df, strategy)

        for sig_name, full_arr, sub_arr in (
            ("EntryLong", full_eval.entry_long[:cut], sub_eval.entry_long),
            ("ExitLong", full_eval.exit_long[:cut], sub_eval.exit_long),
            ("EntryShort", full_eval.entry_short[:cut], sub_eval.entry_short),
            ("ExitShort", full_eval.exit_short[:cut], sub_eval.exit_short),
        ):
            diff_idx = np.flatnonzero(full_arr != sub_arr)
            if len(diff_idx) > 0:
                idx0 = int(diff_idx[0])
                first_bad = idx0 if first_bad is None else min(first_bad, idx0)
                if sig_name not in leaking:
                    leaking.append(sig_name)

        for trace_key, full_tr in full_eval.condition_traces.items():
            sub_tr = sub_eval.condition_traces.get(trace_key)
            if sub_tr is None:
                continue
            diff_tr = np.flatnonzero(full_tr[:cut] != sub_tr)
            if len(diff_tr) > 0:
                idx_t = int(diff_tr[0])
                first_bad = idx_t if first_bad is None else min(first_bad, idx_t)
                if trace_key not in leaking:
                    leaking.append(trace_key)

    if leaking:
        short_list = ", ".join(leaking[:4])
        return LookaheadAuditReport(
            passed=False,
            cut_points_checked=cuts,
            leaking_conditions=tuple(leaking),
            first_divergence_bar=first_bad,
            message=f"偵測到未來函數洩漏！首個變動 K 線 #{first_bad}，異常條件：{short_list}",
        )

    return LookaheadAuditReport(
        passed=True,
        cut_points_checked=cuts,
        leaking_conditions=(),
        first_divergence_bar=None,
        message=f"通過策略級多切點未來函數檢查（切點 {cuts} 訊號 100% 一致）。",
    )


def audit_recursive_warmup(
    bars: Sequence[Bar],
    strategy: StrategyConfig,
    *,
    actions: Sequence[CorporateAction] = (),
    rel_tolerance: float = 0.005,
) -> WarmupAuditReport:
    """Freqtrade-inspired `recursive-analysis` verifying indicator warmup convergence."""
    max_period = 14
    has_recursive = False
    for inst in strategy.indicators:
        if inst.name.strip().upper() in _RECURSIVE_INDICATORS:
            has_recursive = True
        for pv in inst.params.values():
            if pv >= 2:
                max_period = max(max_period, int(pv))

    rec_warmup = max_period * 3 if has_recursive else max_period + 5
    n = len(bars)
    if n < max(60, rec_warmup + 25):
        ok = strategy.warmup_bars >= max_period
        return WarmupAuditReport(
            passed=ok,
            configured_warmup_bars=strategy.warmup_bars,
            recommended_warmup_bars=max(strategy.warmup_bars, rec_warmup),
            max_tail_drift=0.0,
            message="已依遞迴指標週期估算建議暖機長度。",
        )

    full_df = build_causal_adjusted_frame(bars, actions)
    full_eval = evaluate_strategy_frame(full_df, strategy)

    # Slice starting `configured_warmup + 20` bars from the end and compare last 15 bars
    tail_window = min(n - 10, max(35, strategy.warmup_bars + 20))
    tail_df = build_causal_adjusted_frame(bars[-tail_window:], actions)
    tail_eval = evaluate_strategy_frame(tail_df, strategy)

    max_drift = 0.0
    check_len = min(15, tail_window - max(1, strategy.warmup_bars))
    if check_len >= 3:
        for key, f_arr in full_eval.indicator_series.items():
            t_arr = tail_eval.indicator_series.get(key)
            if t_arr is None:
                continue
            f_seg = f_arr[-check_len:]
            t_seg = t_arr[-check_len:]
            valid = (~np.isnan(f_seg)) & (~np.isnan(t_seg))
            if np.any(valid):
                denom = np.maximum(1.0, np.abs(f_seg[valid]))
                rel_err = float(np.max(np.abs(f_seg[valid] - t_seg[valid]) / denom))
                max_drift = max(max_drift, rel_err)

    passed = max_drift <= rel_tolerance and strategy.warmup_bars >= max_period
    msg = (
        f"遞迴指標暖機收斂正常（尾端相對誤差 {max_drift:.4%}）。"
        if passed
        else f"建議將暖機隔離提高至 {rec_warmup} 根以消除遞迴初值漂移（目前誤差 {max_drift:.4%}）。"
    )
    return WarmupAuditReport(
        passed=passed,
        configured_warmup_bars=strategy.warmup_bars,
        recommended_warmup_bars=max(strategy.warmup_bars, rec_warmup),
        max_tail_drift=max_drift,
        message=msg,
    )
