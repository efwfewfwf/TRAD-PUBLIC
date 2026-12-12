"""Declarative JSON Strategy Composer DSL with SHA-256 versioning and live per-bar condition traces."""

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
import polars as pl
from pydantic import BaseModel, Field

from trad.domain.types import RegimeState, timeframe_to_ms
from trad.indicators.builtin import (
    atr_array,
    compute_indicator,
    shift_causal_array,
    sma_array,
)
from trad.indicators.expression import calculate
from trad.indicators.specs import BUILTIN_INDICATOR_SPECS, IndicatorPane
from trad.regime.classifier import classify_market_regime

ConditionOp = Literal[
    "GT",
    "GTE",
    "LT",
    "LTE",
    "EQ",
    "CROSS_ABOVE",
    "CROSS_BELOW",
    "REGIME_IS",
    "SQUEEZE_FIRED",
]
RuleLogic = Literal["ALL", "ANY", "AT_LEAST_N", "WEIGHTED_SCORE"]
SizingMode = Literal["FIXED_FRACTIONAL", "VOLATILITY_TARGET", "HALF_KELLY", "RISK_UNIT_R"]
StrategyTier = Literal["ACTIVE_V2", "RESEARCH", "LEGACY"]  # RESEARCH: 實測沒有優勢，只供研究
EntryOrderType = Literal["MARKET", "LIMIT"]


class IndicatorInstance(BaseModel):
    alias: str
    name: str
    formula: str = ""
    formula_pane: IndicatorPane = "oscillator"
    params: dict[str, float | int] = Field(default_factory=dict)


class ConditionLeaf(BaseModel):
    left: str
    op: ConditionOp
    right_ref: str | None = None
    right_value: float | None = None
    regime_in: list[RegimeState] = Field(default_factory=list)
    weight: float = 1.0
    label: str | None = None

    def display_label(self) -> str:
        if self.label:
            return self.label
        if self.op == "REGIME_IS":
            joined = ",".join(r.value for r in self.regime_in)
            return f"Regime in [{joined}]"
        if self.op == "SQUEEZE_FIRED":
            return f"{self.left} fired"
        rhs = self.right_ref if self.right_ref is not None else str(self.right_value)
        return f"{self.left} {self.op} {rhs}"


class RuleGroup(BaseModel):
    logic: RuleLogic = "ALL"
    conditions: list[ConditionLeaf] = Field(default_factory=list)
    subgroups: list["RuleGroup"] = Field(default_factory=list)
    min_matches: int = 1
    score_threshold: float = 1.0
    weight: float = 1.0
    confirm_bars: int = Field(default=1, ge=1)


RuleGroup.model_rebuild()


class PositionSizingConfig(BaseModel):
    method: SizingMode = "RISK_UNIT_R"
    fraction: float = Field(default=0.90, gt=0.0, le=5.0)
    target_annual_vol: float = Field(default=0.20, gt=0.01, le=2.0)
    risk_per_trade_pct: float = Field(default=0.01, gt=0.0005, le=0.02)
    atr_period: int = Field(default=14, ge=2, le=200)


class RiskExitConfig(BaseModel):
    stop_loss_pct: float | None = Field(default=None, gt=0.0, lt=1.0)
    take_profit_pct: float | None = Field(default=None, gt=0.0, lt=10.0)
    atr_stop_mult: float | None = Field(default=None, gt=0.0, le=20.0)
    atr_take_profit_mult: float | None = Field(default=None, gt=0.0, le=50.0)
    trailing_stop_pct: float | None = Field(default=None, gt=0.0, lt=1.0)
    trailing_atr_mult: float | None = Field(default=None, gt=0.0, le=20.0)
    max_bars_held: int | None = Field(default=None, ge=1, le=5000)
    cooldown_bars: int = Field(default=0, ge=0, le=500)
    max_consecutive_losses_pause: int | None = Field(default=None, ge=1, le=50)
    loss_streak_cooldown_bars: int = Field(default=0, ge=0, le=1000)


class ExecutionConfig(BaseModel):
    """how fresh signal entries are sent. MARKET = taker at the next open (default).

    LIMIT = post-only order ``limit_offset_bps`` away from the signal close on the passive side,
    alive for one bar: fills at the limit with the maker fee only if price trades through it,
    otherwise it expires (no fallback to market). Exits and stop-and-reverse entries stay market.
    """

    entry_order: EntryOrderType = "MARKET"
    limit_offset_bps: float = Field(default=5.0, ge=0.0, le=500.0)


class StrategyConfig(BaseModel):
    strategy_id: str
    name: str
    description: str = ""
    category: str = "CUSTOM"
    tier: StrategyTier = "ACTIVE_V2"
    recommended_timeframes: list[str] = Field(default_factory=lambda: ["1h", "4h", "1d"])
    recommended_regimes: list[RegimeState] = Field(default_factory=list)
    indicators: list[IndicatorInstance] = Field(default_factory=list)
    entry_long: RuleGroup
    exit_long: RuleGroup
    entry_short: RuleGroup | None = None
    exit_short: RuleGroup | None = None
    allow_short: bool = False
    warmup_bars: int = Field(default=60, ge=0, le=1000)
    position_sizing: PositionSizingConfig = Field(default_factory=PositionSizingConfig)
    risk_exits: RiskExitConfig = Field(default_factory=RiskExitConfig)
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig)

    def canonical_dump(self) -> dict[str, Any]:
        """JSON form used for hashing. The default execution is left out so every strategy saved
        with default execution has a stable hash."""
        data = self.model_dump(mode="json")
        if self.execution == ExecutionConfig():
            data.pop("execution", None)
        return data

    def config_hash(self) -> str:
        canonical = json.dumps(self.canonical_dump(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class StrategyEvaluation:
    indicator_series: dict[str, np.ndarray]
    indicator_panes: dict[str, IndicatorPane]
    regimes: list[RegimeState]
    sizing_atr: np.ndarray
    entry_long: np.ndarray
    exit_long: np.ndarray
    entry_short: np.ndarray
    exit_short: np.ndarray
    condition_traces: dict[str, np.ndarray]


_SERIES_FNS = ("lag", "mul", "sma")


def _parse_series_fn(token: str) -> tuple[str, float, str] | None:
    """`lag(20, sma150.value)`、`mul(0.75, dc.upper)`、`sma(50, volume)`：都是因果運算（只看過去）。"""
    low = token.lower()
    for name in _SERIES_FNS:
        if low.startswith(name + "(") and token.endswith(")"):
            head, sep, inner = token[len(name) + 1 : -1].partition(",")
            if not sep or not inner.strip():
                raise ValueError(f"Invalid {name}() syntax {token!r}; expected {name}(N, series)")
            k = float(head.strip())
            if name in ("lag", "sma") and (k != int(k) or not 1 <= k <= 1000):
                raise ValueError(f"{name}() window must be an integer in [1, 1000], got {head!r}")
            if name == "sma" and k < 2:
                raise ValueError("sma() window must be >= 2")
            return name, k, inner.strip()
    return None


def _resolve_operand(
    ref: str,
    env: Mapping[str, np.ndarray],
    n: int,
    htf_resolver: Callable[[str, str], np.ndarray] | None = None,
) -> np.ndarray:
    token = ref.strip()
    fn = _parse_series_fn(token)
    if fn is not None:
        name, k, inner = fn
        series = _resolve_operand(inner, env, n, htf_resolver)
        if name == "lag":
            return shift_causal_array(series, int(k))
        if name == "sma":
            return sma_array(series, int(k))
        return series * k  # mul
    if token.startswith("prev(") and token.endswith(")"):
        inner = token[5:-1].strip()
        return shift_causal_array(_resolve_operand(inner, env, n, htf_resolver), 1)
    if token.lower().startswith("htf(") and token.endswith(")"):
        args_raw = token[4:-1]
        parts = [p.strip().strip("'\"") for p in args_raw.split(",", 1)]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise ValueError(f"Invalid htf() syntax {ref!r}; expected htf(4h, alias.output)")
        if htf_resolver is None:
            return _resolve_operand(parts[1], env, n, None)
        return htf_resolver(parts[0], parts[1])
    if token in env:
        return env[token]
    try:
        scalar = float(token)
        return np.full(n, scalar, dtype=np.float64)
    except ValueError as exc:
        raise KeyError(f"Unknown indicator or price series reference in strategy DSL: {ref!r}") from exc


def _eval_leaf(
    leaf: ConditionLeaf,
    env: Mapping[str, np.ndarray],
    regimes: list[RegimeState],
    n: int,
    htf_resolver: Callable[[str, str], np.ndarray] | None = None,
) -> np.ndarray:
    if leaf.op == "REGIME_IS":
        allowed = set(leaf.regime_in)
        return np.array([r in allowed for r in regimes], dtype=np.bool_)

    lhs = _resolve_operand(leaf.left, env, n, htf_resolver)
    if leaf.op == "SQUEEZE_FIRED":
        return (~np.isnan(lhs)) & (lhs >= 0.5)

    if leaf.right_ref is not None:
        rhs = _resolve_operand(leaf.right_ref, env, n, htf_resolver)
    elif leaf.right_value is not None:
        rhs = np.full(n, float(leaf.right_value), dtype=np.float64)
    else:
        raise ValueError(f"ConditionLeaf {leaf.display_label()} requires right_ref or right_value")

    valid = (~np.isnan(lhs)) & (~np.isnan(rhs))
    out = np.zeros(n, dtype=np.bool_)

    if leaf.op == "GT":
        out[valid] = lhs[valid] > rhs[valid]
    elif leaf.op == "GTE":
        out[valid] = lhs[valid] >= rhs[valid]
    elif leaf.op == "LT":
        out[valid] = lhs[valid] < rhs[valid]
    elif leaf.op == "LTE":
        out[valid] = lhs[valid] <= rhs[valid]
    elif leaf.op == "EQ":
        out[valid] = np.isclose(lhs[valid], rhs[valid], rtol=1e-9, atol=1e-9)
    elif leaf.op == "CROSS_ABOVE":
        prev_l = shift_causal_array(lhs, 1)
        prev_r = shift_causal_array(rhs, 1)
        v2 = valid & (~np.isnan(prev_l)) & (~np.isnan(prev_r))
        out[v2] = (prev_l[v2] <= prev_r[v2]) & (lhs[v2] > rhs[v2])
    elif leaf.op == "CROSS_BELOW":
        prev_l = shift_causal_array(lhs, 1)
        prev_r = shift_causal_array(rhs, 1)
        v2 = valid & (~np.isnan(prev_l)) & (~np.isnan(prev_r))
        out[v2] = (prev_l[v2] >= prev_r[v2]) & (lhs[v2] < rhs[v2])
    return out


def _apply_confirm_bars(mask: np.ndarray, confirm_bars: int) -> np.ndarray:
    k = max(1, int(confirm_bars))
    if k == 1 or len(mask) == 0:
        return mask
    n = len(mask)
    out = np.zeros(n, dtype=np.bool_)
    streak = 0
    for i in range(n):
        if mask[i]:
            streak += 1
            if streak >= k:
                out[i] = True
        else:
            streak = 0
    return out


def _eval_group(
    group: RuleGroup | None,
    env: Mapping[str, np.ndarray],
    regimes: list[RegimeState],
    n: int,
    traces: dict[str, np.ndarray],
    prefix: str,
    htf_resolver: Callable[[str, str], np.ndarray] | None = None,
) -> np.ndarray:
    if group is None or (not group.conditions and not group.subgroups):
        return np.zeros(n, dtype=np.bool_)

    child_masks: list[np.ndarray] = []
    child_weights: list[float] = []

    for leaf in group.conditions:
        arr = _eval_leaf(leaf, env, regimes, n, htf_resolver)
        trace_key = f"{prefix}: {leaf.display_label()}"
        traces[trace_key] = arr
        child_masks.append(arr)
        child_weights.append(float(leaf.weight))

    for s_idx, sub in enumerate(group.subgroups):
        sub_arr = _eval_group(sub, env, regimes, n, traces, f"{prefix}.G{s_idx + 1}", htf_resolver)
        child_masks.append(sub_arr)
        child_weights.append(float(sub.weight))

    stacked = np.vstack([m.astype(np.float64) for m in child_masks])
    if group.logic == "ALL":
        combined = np.all(stacked > 0.5, axis=0)
    elif group.logic == "ANY":
        combined = np.any(stacked > 0.5, axis=0)
    elif group.logic == "AT_LEAST_N":
        req = max(1, min(len(child_masks), int(group.min_matches)))
        combined = np.sum(stacked > 0.5, axis=0) >= req
    else:
        # WEIGHTED_SCORE
        w = np.asarray(child_weights, dtype=np.float64)[:, None]
        scores = np.sum(stacked * w, axis=0)
        combined = scores >= float(group.score_threshold)

    return _apply_confirm_bars(np.asarray(combined, dtype=np.bool_), group.confirm_bars)


def _build_causal_htf_resolver(
    df: pl.DataFrame,
    strategy: StrategyConfig,
    base_env: Mapping[str, np.ndarray],
) -> Callable[[str, str], np.ndarray]:
    """Build causal Higher-Timeframe `htf(tf, ref)` lookup using ONLY completed HTF bars."""
    n = len(df)
    has_ts = "ts_event" in df.columns and "ts_init" in df.columns
    htf_cache: dict[str, tuple[np.ndarray, dict[str, np.ndarray]]] = {}

    def _resolve(tf_str: str, inner_ref: str) -> np.ndarray:
        if n == 0:
            return np.zeros(0, dtype=np.float64)
        if not has_ts or n < 2:
            return _resolve_operand(inner_ref, base_env, n, None)

        target_ms = timeframe_to_ms(tf_str)
        ts_ev = df["ts_event"].to_numpy()
        ts_in = df["ts_init"].to_numpy()
        base_ms = max(1, int(ts_in[0] - ts_ev[0]))
        if target_ms <= base_ms:
            return _resolve_operand(inner_ref, base_env, n, None)

        cache_key = tf_str.strip().lower()
        if cache_key not in htf_cache:
            max_known_ts = int(ts_in[-1])
            buckets = (ts_ev // target_ms) * target_ms
            unique_buckets = np.unique(buckets)
            # Only finalize HTF buckets whose closing boundary `bucket + target_ms <= max_known_ts`
            closed_buckets = unique_buckets[(unique_buckets + target_ms) <= max_known_ts]
            if len(closed_buckets) == 0:
                htf_cache[cache_key] = (np.zeros(0, dtype=np.int64), {})
            else:
                o_col = df["open"].to_numpy()
                h_col = df["high"].to_numpy()
                l_col = df["low"].to_numpy()
                c_col = df["close"].to_numpy()
                v_col = df["volume"].to_numpy()
                f_col = (
                    df["funding_rate"].to_numpy()
                    if "funding_rate" in df.columns
                    else np.full(n, np.nan, dtype=np.float64)
                )

                m_cnt = len(closed_buckets)
                htf_o = np.empty(m_cnt, dtype=np.float64)
                htf_h = np.empty(m_cnt, dtype=np.float64)
                htf_l = np.empty(m_cnt, dtype=np.float64)
                htf_c = np.empty(m_cnt, dtype=np.float64)
                htf_v = np.empty(m_cnt, dtype=np.float64)
                htf_f = np.full(m_cnt, np.nan, dtype=np.float64)
                htf_closes = closed_buckets + target_ms

                for b_idx, b_open in enumerate(closed_buckets):
                    mask_b = buckets == b_open
                    htf_o[b_idx] = float(o_col[mask_b][0])
                    htf_h[b_idx] = float(np.max(h_col[mask_b]))
                    htf_l[b_idx] = float(np.min(l_col[mask_b]))
                    htf_c[b_idx] = float(c_col[mask_b][-1])
                    htf_v[b_idx] = float(np.sum(v_col[mask_b]))
                    f_seg = f_col[mask_b]
                    valid_f = f_seg[~np.isnan(f_seg)]
                    if len(valid_f) > 0:
                        htf_f[b_idx] = float(valid_f[-1])

                htf_df = pl.DataFrame(
                    {
                        "ts_event": closed_buckets,
                        "ts_init": htf_closes,
                        "open": htf_o,
                        "high": htf_h,
                        "low": htf_l,
                        "close": htf_c,
                        "volume": htf_v,
                        "funding_rate": htf_f,
                    }
                )
                htf_env: dict[str, np.ndarray] = {
                    "open": htf_o,
                    "high": htf_h,
                    "low": htf_l,
                    "close": htf_c,
                    "volume": htf_v,
                }
                for inst in strategy.indicators:
                    ind_k = inst.name.strip().upper()
                    outs = compute_indicator(htf_df, ind_k, inst.params)
                    for o_name, o_arr in outs.items():
                        full_k = f"{inst.alias}.{o_name}"
                        htf_env[full_k] = o_arr
                        if o_name == "value":
                            htf_env.setdefault(inst.alias, o_arr)
                htf_cache[cache_key] = (htf_closes, htf_env)

        htf_close_ts, htf_env_map = htf_cache[cache_key]
        if len(htf_close_ts) == 0:
            return np.full(n, np.nan, dtype=np.float64)
        htf_arr = _resolve_operand(inner_ref, htf_env_map, len(htf_close_ts), None)
        mapped_idx = np.searchsorted(htf_close_ts, ts_in, side="right") - 1
        out_mapped = np.full(n, np.nan, dtype=np.float64)
        valid_m = mapped_idx >= 0
        out_mapped[valid_m] = htf_arr[mapped_idx[valid_m]]
        return out_mapped

    return _resolve


def evaluate_strategy_frame(
    df: pl.DataFrame,
    strategy: StrategyConfig,
) -> StrategyEvaluation:
    """Evaluate all strategy indicators, causal market regimes, signals, and per-bar HUD traces."""
    n = len(df)
    o = df["open"].to_numpy().astype(np.float64, copy=False)
    h = df["high"].to_numpy().astype(np.float64, copy=False)
    low = df["low"].to_numpy().astype(np.float64, copy=False)
    c = df["close"].to_numpy().astype(np.float64, copy=False)
    v = df["volume"].to_numpy().astype(np.float64, copy=False)

    env: dict[str, np.ndarray] = {
        "open": o,
        "high": h,
        "low": low,
        "close": c,
        "volume": v,
    }
    indicator_series: dict[str, np.ndarray] = {}
    indicator_panes: dict[str, IndicatorPane] = {}

    for inst in strategy.indicators:
        ind_key = inst.name.strip().upper()
        outputs = (
            {"value": calculate(df, inst.formula, inst.params)}
            if inst.formula
            else compute_indicator(df, ind_key, inst.params)
        )
        pane: IndicatorPane = inst.formula_pane
        if ind_key in BUILTIN_INDICATOR_SPECS:
            pane = BUILTIN_INDICATOR_SPECS[ind_key].pane

        for out_name, arr in outputs.items():
            full_name = f"{inst.alias}.{out_name}"
            env[full_name] = arr
            indicator_series[full_name] = arr
            indicator_panes[full_name] = pane
            if out_name == "value":
                env.setdefault(inst.alias, arr)

    regimes = classify_market_regime(df)
    sizing_atr = atr_array(h, low, c, strategy.position_sizing.atr_period)
    htf_res = _build_causal_htf_resolver(df, strategy, env)

    traces: dict[str, np.ndarray] = {}
    entry_long = _eval_group(strategy.entry_long, env, regimes, n, traces, "EntryLong", htf_res)
    exit_long = _eval_group(strategy.exit_long, env, regimes, n, traces, "ExitLong", htf_res)
    entry_short = (
        _eval_group(strategy.entry_short, env, regimes, n, traces, "EntryShort", htf_res)
        if strategy.allow_short and strategy.entry_short is not None
        else np.zeros(n, dtype=np.bool_)
    )
    exit_short = (
        _eval_group(strategy.exit_short, env, regimes, n, traces, "ExitShort", htf_res)
        if strategy.allow_short and strategy.exit_short is not None
        else np.zeros(n, dtype=np.bool_)
    )

    return StrategyEvaluation(
        indicator_series=indicator_series,
        indicator_panes=indicator_panes,
        regimes=regimes,
        sizing_atr=sizing_atr,
        entry_long=entry_long,
        exit_long=exit_long,
        entry_short=entry_short,
        exit_short=exit_short,
        condition_traces=traces,
    )
