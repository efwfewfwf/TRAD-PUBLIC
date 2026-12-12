"""Academic & institutional quant metrics (GIPS, Lopez de Prado PSR/DSR/PBO, Carver, Van Tharp)."""

import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from itertools import combinations
from typing import Any, Literal

import numpy as np
from scipy.stats import norm

from trad.domain.annualization import annual_bars
from trad.domain.models import RoundTripTrade
from trad.domain.types import ExitReason, MarketType, RegimeState, Side, timeframe_to_ms
from trad.engine.backtester import BacktestResult

_YEAR_MS = 365.0 * 86_400_000.0

EULER_MASCHERONI = 0.5772156649015329


def _finite(val: float, default: float = 0.0) -> float:
    return float(val) if math.isfinite(val) else default


@dataclass(frozen=True)
class RegimePerformanceRow:
    regime: RegimeState
    bars_count: int
    time_share_pct: float
    bar_return_contribution: float
    trades_count: int
    win_rate: float
    profit_factor: float
    avg_trade_net_pnl: float


@dataclass(frozen=True)
class MonthlyReturnCell:
    year: int
    month: int
    return_pct: float


@dataclass(frozen=True)
class WeekdayReturnRow:
    weekday: int
    weekday_name: str
    bars_count: int
    avg_return_pct: float
    positive_bar_rate: float


@dataclass(frozen=True)
class DirectionalTradeStats:
    """TradingView Strategy Tester style directional Long vs Short split."""

    side: str
    trades_count: int
    win_rate: float
    payoff_ratio: float
    profit_factor: float
    gross_pnl: float
    net_pnl: float
    expectancy: float
    avg_r_multiple: float
    avg_bars_held: float
    trades_per_week: float
    max_consecutive_wins: int
    max_consecutive_losses: int


@dataclass(frozen=True)
class GatekeeperVerdict:
    """Honest Out-of-Sample & Edge/Cost quality gatekeeper."""

    status: Literal["PASS", "WARN_LOW_SAMPLE", "FAIL"]
    oos_profit_factor: float
    oos_trades_count: int
    edge_to_cost_ratio: float
    edge_to_cost_threshold: float
    checks: dict[str, bool]
    failed_reasons: tuple[str, ...]


@dataclass(frozen=True)
class QuantMetricsReport:
    # GIPS & Benchmark Returns
    gross_total_return: float
    net_total_return: float
    benchmark_total_return: float
    active_return: float
    gross_cagr: float
    net_cagr: float
    benchmark_cagr: float
    alpha_annual: float
    beta: float
    information_ratio: float
    exposure_pct: float
    turnover_annual: float

    # Risk-Adjusted & Drawdown
    sharpe_gross: float
    sharpe_net: float
    benchmark_sharpe: float
    sortino_net: float
    calmar_net: float
    omega_ratio: float
    tail_ratio: float
    max_drawdown_pct: float
    avg_drawdown_pct: float
    max_drawdown_duration_bars: int
    ulcer_index: float
    martin_upi_ratio: float
    recovery_factor: float

    # Tail & Distribution
    var_95: float
    cvar_95: float
    var_99: float
    cvar_99: float
    skewness: float
    excess_kurtosis: float

    # Lopez de Prado & Bailey Overfitting Guard
    psr: float
    dsr: float
    trial_count: int
    in_sample_return: float
    in_sample_sharpe: float
    out_of_sample_return: float
    out_of_sample_sharpe: float
    oos_degradation_ratio: float

    # Trade-Level & Execution Quality
    total_trades: int
    win_rate: float
    payoff_ratio: float
    profit_factor: float
    expectancy: float
    avg_r_multiple: float
    sqn: float
    kelly_fraction: float
    half_kelly_fraction: float
    max_consecutive_wins: int
    max_consecutive_losses: int
    avg_bars_held: float
    avg_mae_pct: float
    avg_mfe_pct: float
    edge_ratio: float

    # CPA Cost Drag Attribution
    total_commission: float
    total_tax: float
    total_slippage: float
    total_funding: float
    cost_drag_pct: float
    edge_to_cost_ratio: float

    # Directional Long vs Short Breakdown & Honest OOS Gatekeeper
    long_stats: DirectionalTradeStats
    short_stats: DirectionalTradeStats
    gatekeeper: GatekeeperVerdict

    # Breakdowns
    triple_barrier_counts: dict[str, int]
    regime_breakdown: tuple[RegimePerformanceRow, ...]
    monthly_returns: tuple[MonthlyReturnCell, ...]
    weekday_returns: tuple[WeekdayReturnRow, ...]

    # Sharpe, Sortino, IS/OOS Sharpe and Jensen alpha are measured in excess of this
    # annual risk-free rate (the cost profile's idle-cash yield), accrued by calendar time.
    risk_free_annual: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_psr(
    *,
    sr_non_annual: float,
    sr_benchmark_non_annual: float,
    sample_len: int,
    skewness: float,
    excess_kurtosis: float,
) -> float:
    """Bailey & Lopez de Prado (2012) Probabilistic Sharpe Ratio correcting for fat tails & skewness."""
    if sample_len < 3:
        return 0.5
    pearson_kurt = 3.0 + excess_kurtosis
    var_term = (
        1.0 - skewness * sr_non_annual + 0.25 * (pearson_kurt - 1.0) * (sr_non_annual * sr_non_annual)
    )
    denom = math.sqrt(max(1e-9, var_term))
    z = (sr_non_annual - sr_benchmark_non_annual) * math.sqrt(float(sample_len - 1)) / denom
    return _finite(float(norm.cdf(z)), 0.5)


def compute_dsr(
    *,
    sr_non_annual: float,
    sample_len: int,
    skewness: float,
    excess_kurtosis: float,
    trial_count: int,
    trial_sr_non_annual_std: float,
) -> float:
    """Bailey & Lopez de Prado (2014) Deflated Sharpe Ratio correcting for selection bias."""
    n_trials = max(1, int(trial_count))
    if n_trials <= 1:
        return compute_psr(
            sr_non_annual=sr_non_annual,
            sr_benchmark_non_annual=0.0,
            sample_len=sample_len,
            skewness=skewness,
            excess_kurtosis=excess_kurtosis,
        )
    sigma_sr = max(1e-6, float(trial_sr_non_annual_std))
    p1 = max(1e-9, min(1.0 - 1e-9, 1.0 - 1.0 / n_trials))
    p2 = max(1e-9, min(1.0 - 1e-9, 1.0 - 1.0 / (n_trials * math.e)))
    expected_max_sr = sigma_sr * (
        (1.0 - EULER_MASCHERONI) * float(norm.ppf(p1)) + EULER_MASCHERONI * float(norm.ppf(p2))
    )
    return compute_psr(
        sr_non_annual=sr_non_annual,
        sr_benchmark_non_annual=expected_max_sr,
        sample_len=sample_len,
        skewness=skewness,
        excess_kurtosis=excess_kurtosis,
    )


def compute_cscv_pbo(returns_matrix: np.ndarray, n_splits: int = 8) -> float:
    """Bailey, Borwein, Lopez de Prado & Zhu (2017) Combinatorial Symmetric Cross-Validation PBO."""
    mat = np.asarray(returns_matrix, dtype=np.float64)
    if mat.ndim != 2:
        return 0.0
    t_len, n_configs = mat.shape
    if n_configs < 2 or t_len < 16:
        return 0.0

    s = min(int(n_splits), t_len // 4)
    if s % 2 == 1:
        s -= 1
    s = max(4, min(10, s))
    if t_len < s * 2:
        return 0.0

    chunks = np.array_split(mat, s, axis=0)
    block_n = np.array([len(ch) for ch in chunks], dtype=np.float64)
    block_sum = np.vstack([np.sum(ch, axis=0) for ch in chunks])
    block_sq = np.vstack([np.sum(ch * ch, axis=0) for ch in chunks])

    half = s // 2
    all_idx = set(range(s))
    overfit_count = 0
    total_combos = 0

    for train_tuple in combinations(range(s), half):
        train_idx = list(train_tuple)
        test_idx = list(all_idx.difference(train_tuple))

        n_tr = float(np.sum(block_n[train_idx]))
        n_te = float(np.sum(block_n[test_idx]))
        if n_tr < 2 or n_te < 2:
            continue

        mu_tr = np.sum(block_sum[train_idx], axis=0) / n_tr
        var_tr = np.maximum(1e-16, (np.sum(block_sq[train_idx], axis=0) / n_tr) - mu_tr * mu_tr)
        sr_tr = np.where(var_tr > 1e-15, mu_tr / np.sqrt(var_tr), 0.0)

        mu_te = np.sum(block_sum[test_idx], axis=0) / n_te
        var_te = np.maximum(1e-16, (np.sum(block_sq[test_idx], axis=0) / n_te) - mu_te * mu_te)
        sr_te = np.where(var_te > 1e-15, mu_te / np.sqrt(var_te), 0.0)

        best_k = int(np.argmax(sr_tr))
        best_oos_sr = sr_te[best_k]
        # Relative rank in (0, 1); tie-averaged so zero-return ties center cleanly at 0.5
        less = float(np.sum(sr_te < best_oos_sr))
        equal = float(np.sum(np.isclose(sr_te, best_oos_sr, rtol=1e-12, atol=1e-12)))
        rank_pos = less + 0.5 * (equal + 1.0)
        omega = min(1.0 - 1e-6, max(1e-6, rank_pos / (n_configs + 1.0)))
        logit = math.log(omega / (1.0 - omega))
        if logit <= 0.0:
            overfit_count += 1
        total_combos += 1

    if total_combos == 0:
        return 0.0
    return _finite(overfit_count / total_combos, 0.0)


def _series_sharpe(rets: np.ndarray, ann_factor: float) -> float:
    if len(rets) < 2:
        return 0.0
    sd = float(np.std(rets, ddof=1))
    if sd <= 1e-12 or not math.isfinite(sd):
        return 0.0
    return _finite((float(np.mean(rets)) / sd) * math.sqrt(ann_factor), 0.0)


def _sample_moments(rets: np.ndarray) -> tuple[float, float]:
    n = len(rets)
    if n < 4:
        return 0.0, 0.0
    mu = float(np.mean(rets))
    sd = float(np.std(rets, ddof=0))
    if sd <= 1e-12:
        return 0.0, 0.0
    z = (rets - mu) / sd
    skew = float(np.mean(z**3))
    ex_kurt = float(np.mean(z**4) - 3.0)
    return _finite(skew, 0.0), _finite(ex_kurt, 0.0)


def _annual_bars_for_timeframe(market: MarketType, timeframe: str) -> float:
    """Kept for existing callers; the single definition lives in ``domain.annualization``."""
    return annual_bars(market, timeframe)


def _compute_directional_stats(
    side_label: str,
    subset: Sequence[RoundTripTrade],
    elapsed_weeks: float,
) -> DirectionalTradeStats:
    cnt = len(subset)
    if cnt == 0:
        return DirectionalTradeStats(
            side=side_label,
            trades_count=0,
            win_rate=0.0,
            payoff_ratio=0.0,
            profit_factor=0.0,
            gross_pnl=0.0,
            net_pnl=0.0,
            expectancy=0.0,
            avg_r_multiple=0.0,
            avg_bars_held=0.0,
            trades_per_week=0.0,
            max_consecutive_wins=0,
            max_consecutive_losses=0,
        )
    pnls = np.array([float(t.net_pnl) for t in subset], dtype=np.float64)
    g_pnls = np.array([float(t.gross_pnl) for t in subset], dtype=np.float64)
    wins = pnls[pnls > 0.0]
    losses = np.abs(pnls[pnls < 0.0])
    wr = float(len(wins)) / cnt
    avg_w = float(np.mean(wins)) if len(wins) > 0 else 0.0
    avg_l = float(np.mean(losses)) if len(losses) > 0 else 0.0
    payoff = _finite(avg_w / avg_l, 0.0) if avg_l > 1e-9 else (10.0 if avg_w > 0 else 0.0)
    sum_w = float(np.sum(wins))
    sum_l = float(np.sum(losses))
    pf = _finite(sum_w / sum_l, 0.0) if sum_l > 1e-9 else (10.0 if sum_w > 0 else 0.0)
    r_vals = np.array([float(t.r_multiple) for t in subset], dtype=np.float64)

    cw = cl = max_cw = max_cl = 0
    for p_v in pnls:
        if p_v > 0:
            cw += 1
            cl = 0
            max_cw = max(max_cw, cw)
        elif p_v < 0:
            cl += 1
            cw = 0
            max_cl = max(max_cl, cl)
        else:
            cw = cl = 0

    return DirectionalTradeStats(
        side=side_label,
        trades_count=cnt,
        win_rate=_finite(wr),
        payoff_ratio=_finite(payoff),
        profit_factor=_finite(pf),
        gross_pnl=_finite(float(np.sum(g_pnls))),
        net_pnl=_finite(float(np.sum(pnls))),
        expectancy=_finite(float(np.mean(pnls))),
        avg_r_multiple=_finite(float(np.mean(r_vals))),
        avg_bars_held=_finite(float(np.mean([t.bars_held for t in subset]))),
        trades_per_week=_finite(cnt / max(1.0 / 7.0, elapsed_weeks)),
        max_consecutive_wins=max_cw,
        max_consecutive_losses=max_cl,
    )


def gatekeeper_status_from_checks(
    checks: Mapping[str, bool], *, trial_count: int
) -> Literal["PASS", "WARN_LOW_SAMPLE", "FAIL"]:
    """Determine the status from out-of-sample checks.

    ``WARN_LOW_SAMPLE`` is reserved for "core edge looks fine but the evidence is thin": too few
    OOS trades, or DSR missing on a *single* pre-committed trial. Once more than one trial was
    run in the family, a failed DSR means the best result is plausibly selection luck: FAIL.
    """
    if all(checks.values()):
        return "PASS"
    core_ok = (
        checks["oos_sharpe_ok"] and checks["oos_pf_ok"] and checks["mdd_ok"] and checks["edge_cost_ok"]
    )
    if not core_ok:
        return "FAIL"
    if not checks["dsr_ok"] and int(trial_count) > 1:
        return "FAIL"
    return "WARN_LOW_SAMPLE"


def compute_quant_metrics(
    result: BacktestResult,
    *,
    trial_count: int = 1,
    trial_sharpes: Sequence[float] | None = None,
) -> QuantMetricsReport:
    """Compute the complete institutional & academic quantitative metrics report."""
    ann_periods = _annual_bars_for_timeframe(result.market, result.timeframe)
    active_pts = [pt for pt in result.equity_curve if not pt.in_warmup]
    if len(active_pts) < 2:
        active_pts = list(result.equity_curve)

    net_eq = np.array([float(pt.net_equity) for pt in active_pts], dtype=np.float64)
    gross_eq = np.array([float(pt.gross_equity) for pt in active_pts], dtype=np.float64)
    bench_eq = np.array([float(pt.benchmark_equity) for pt in active_pts], dtype=np.float64)
    n_pts = len(net_eq)

    init_net = max(1e-9, net_eq[0])
    init_gross = max(1e-9, gross_eq[0])
    init_bench = max(1e-9, bench_eq[0])

    net_total_ret = (net_eq[-1] / init_net) - 1.0
    gross_total_ret = (gross_eq[-1] / init_gross) - 1.0
    bench_total_ret = (bench_eq[-1] / init_bench) - 1.0
    active_ret = net_total_ret - bench_total_ret

    periods_elapsed = max(1.0, float(n_pts - 1))
    years = periods_elapsed / ann_periods

    def _cagr(tot_ret: float) -> float:
        if tot_ret <= -0.999999 or years <= 1e-6:
            return -1.0 if tot_ret <= -0.999999 else 0.0
        if years < 0.05:
            return _finite(tot_ret / max(years, 1.0 / ann_periods), 0.0)
        return _finite(((1.0 + tot_ret) ** (1.0 / years)) - 1.0, 0.0)

    net_cagr = _cagr(net_total_ret)
    gross_cagr = _cagr(gross_total_ret)
    bench_cagr = _cagr(bench_total_ret)

    net_rets = np.diff(net_eq) / np.maximum(1e-9, net_eq[:-1]) if n_pts >= 2 else np.zeros(0)
    gross_rets = np.diff(gross_eq) / np.maximum(1e-9, gross_eq[:-1]) if n_pts >= 2 else np.zeros(0)
    bench_rets = np.diff(bench_eq) / np.maximum(1e-9, bench_eq[:-1]) if n_pts >= 2 else np.zeros(0)

    # the risk-free return each bar could have earned in cash, by its calendar duration
    # (weekends and holidays included), so a book sitting in cash scores a Sharpe near zero.
    rf_annual = max(0.0, float(getattr(result, "cash_yield_rate", 0.0)))
    if n_pts >= 2 and rf_annual > 0.0:
        ts_arr = np.array([pt.ts_init for pt in active_pts], dtype=np.float64)
        rf_rets = rf_annual * np.maximum(0.0, np.diff(ts_arr)) / _YEAR_MS
    else:
        rf_rets = np.zeros(max(0, n_pts - 1))
    net_ex = net_rets - rf_rets
    gross_ex = gross_rets - rf_rets
    bench_ex = bench_rets - rf_rets

    sharpe_net = _series_sharpe(net_ex, ann_periods)
    sharpe_gross = _series_sharpe(gross_ex, ann_periods)
    bench_sharpe = _series_sharpe(bench_ex, ann_periods)

    # Sortino (downside semi-deviation below the risk-free return)
    if len(net_ex) >= 2:
        downside = np.minimum(0.0, net_ex)
        down_sd = math.sqrt(float(np.mean(downside * downside)))
        sortino_net = (
            _finite((float(np.mean(net_ex)) / down_sd) * math.sqrt(ann_periods), 0.0)
            if down_sd > 1e-12
            else (10.0 if float(np.mean(net_ex)) > 1e-9 else 0.0)
        )
    else:
        sortino_net = 0.0

    # Alpha, Beta, Information Ratio vs Buy & Hold Benchmark
    beta = 0.0
    alpha_annual = 0.0
    info_ratio = 0.0
    if len(net_rets) >= 3 and len(bench_rets) == len(net_rets):
        var_b = float(np.var(bench_rets, ddof=1))
        if var_b > 1e-14:
            cov_nb = float(np.cov(net_rets, bench_rets, ddof=1)[0, 1])
            beta = _finite(cov_nb / var_b, 0.0)
        # Jensen alpha on excess returns (equals the raw form when the risk-free rate is 0).
        alpha_bar = float(np.mean(net_ex)) - beta * float(np.mean(bench_ex))
        alpha_annual = _finite(alpha_bar * ann_periods, 0.0)
        diff_r = net_rets - bench_rets
        te = float(np.std(diff_r, ddof=1))
        if te > 1e-12:
            info_ratio = _finite((float(np.mean(diff_r)) / te) * math.sqrt(ann_periods), 0.0)

    # Drawdown, Ulcer Index, Martin/UPI, Calmar, Recovery
    peaks = np.maximum.accumulate(net_eq)
    dds = np.where(peaks > 1e-9, (peaks - net_eq) / peaks, 0.0)
    max_dd = float(np.max(dds)) if len(dds) > 0 else 0.0
    avg_dd = float(np.mean(dds)) if len(dds) > 0 else 0.0
    ulcer_idx = math.sqrt(float(np.mean(dds * dds))) if len(dds) > 0 else 0.0

    cur_dur = 0
    max_dur = 0
    for d_val in dds:
        if d_val > 1e-9:
            cur_dur += 1
            max_dur = max(max_dur, cur_dur)
        else:
            cur_dur = 0

    calmar_net = _finite(net_cagr / max_dd, 0.0) if max_dd > 1e-6 else 0.0
    martin_upi = _finite(net_cagr / ulcer_idx, 0.0) if ulcer_idx > 1e-6 else 0.0
    recovery_factor = _finite(net_total_ret / max_dd, 0.0) if max_dd > 1e-6 else 0.0

    # Omega, Tail Ratio, VaR/CVaR, Skewness, Excess Kurtosis
    if len(net_rets) >= 5:
        gains_sum = float(np.sum(np.maximum(0.0, net_rets)))
        loss_sum = float(np.sum(np.maximum(0.0, -net_rets)))
        omega = (
            _finite(gains_sum / loss_sum, 10.0) if loss_sum > 1e-12 else (10.0 if gains_sum > 0 else 1.0)
        )

        p95 = float(np.percentile(net_rets, 95))
        p05 = float(np.percentile(net_rets, 5))
        p01 = float(np.percentile(net_rets, 1))
        tail_ratio = _finite(p95 / abs(p05), 0.0) if abs(p05) > 1e-12 else 0.0
        var_95 = _finite(p05, 0.0)
        tail_05 = net_rets[net_rets <= p05]
        cvar_95 = _finite(float(np.mean(tail_05)) if len(tail_05) > 0 else p05, 0.0)
        var_99 = _finite(p01, 0.0)
        tail_01 = net_rets[net_rets <= p01]
        cvar_99 = _finite(float(np.mean(tail_01)) if len(tail_01) > 0 else p01, 0.0)
        skew, ex_kurt = _sample_moments(net_rets)
    else:
        omega, tail_ratio, var_95, cvar_95, var_99, cvar_99, skew, ex_kurt = (
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
        )

    # Exposure & Turnover
    exposed_bars = sum(1 for pt in active_pts if pt.position_qty != 0)
    exposure_pct = _finite(exposed_bars / max(1, len(active_pts)), 0.0)
    traded_notional = sum(float(f.qty * f.fill_price) for f in result.fills)
    avg_nav = max(1e-9, float(np.mean(net_eq)))
    turnover_ann = _finite((traded_notional / avg_nav) / max(years, 1.0 / ann_periods), 0.0)

    # PSR & DSR
    sr_non_ann = sharpe_net / math.sqrt(ann_periods)
    psr_val = compute_psr(
        sr_non_annual=sr_non_ann,
        sr_benchmark_non_annual=0.0,
        sample_len=len(net_rets),
        skewness=skew,
        excess_kurtosis=ex_kurt,
    )
    if trial_sharpes and len(trial_sharpes) >= 2:
        trial_non_ann_sd = float(
            np.std(np.asarray(trial_sharpes, dtype=np.float64) / math.sqrt(ann_periods), ddof=1)
        )
    else:
        trial_non_ann_sd = max(0.05, 1.0 / math.sqrt(max(2.0, float(len(net_rets)))))
    dsr_val = compute_dsr(
        sr_non_annual=sr_non_ann,
        sample_len=len(net_rets),
        skewness=skew,
        excess_kurtosis=ex_kurt,
        trial_count=trial_count,
        trial_sr_non_annual_std=trial_non_ann_sd,
    )

    # Automatic 70% In-Sample vs 30% Out-of-Sample Split Reality Check
    split_k = max(2, int(len(net_eq) * 0.70))
    if len(net_eq) >= 10 and split_k < len(net_eq) - 2:
        is_ret = (net_eq[split_k] / max(1e-9, net_eq[0])) - 1.0
        oos_ret = (net_eq[-1] / max(1e-9, net_eq[split_k])) - 1.0
        is_sr = _series_sharpe(net_ex[:split_k], ann_periods)
        oos_sr = _series_sharpe(net_ex[split_k:], ann_periods)
        deg = _finite(oos_sr / is_sr, 0.0) if abs(is_sr) > 1e-6 else 0.0
    else:
        is_ret, oos_ret, is_sr, oos_sr, deg = net_total_ret, 0.0, sharpe_net, 0.0, 0.0

    # Trade-level Diagnostics
    trades = result.trades
    n_trades = len(trades)
    tb_counts: dict[str, int] = {r.value: 0 for r in ExitReason}
    for tr in trades:
        tb_counts[tr.exit_reason.value] = tb_counts.get(tr.exit_reason.value, 0) + 1

    if n_trades > 0:
        pnls = np.array([float(t.net_pnl) for t in trades], dtype=np.float64)
        wins = pnls[pnls > 0.0]
        losses = np.abs(pnls[pnls < 0.0])
        win_rate = float(len(wins)) / n_trades
        avg_win = float(np.mean(wins)) if len(wins) > 0 else 0.0
        avg_loss = float(np.mean(losses)) if len(losses) > 0 else 0.0
        payoff = _finite(avg_win / avg_loss, 0.0) if avg_loss > 1e-9 else (10.0 if avg_win > 0 else 0.0)
        sum_w = float(np.sum(wins))
        sum_l = float(np.sum(losses))
        pf = _finite(sum_w / sum_l, 0.0) if sum_l > 1e-9 else (10.0 if sum_w > 0 else 0.0)
        expectancy = float(np.mean(pnls))

        r_arr = np.array([float(t.r_multiple) for t in trades], dtype=np.float64)
        avg_r = float(np.mean(r_arr))
        r_sd = float(np.std(r_arr, ddof=1)) if n_trades >= 2 else 0.0
        sqn = _finite(math.sqrt(min(100.0, float(n_trades))) * (avg_r / r_sd), 0.0) if r_sd > 1e-9 else 0.0

        if payoff > 1e-9 and 0.0 < win_rate < 1.0:
            kelly = _finite(max(0.0, min(1.0, win_rate - (1.0 - win_rate) / payoff)), 0.0)
        elif win_rate >= 1.0 and n_trades >= 3:
            kelly = 0.50
        else:
            kelly = 0.0
        half_kelly = 0.5 * kelly

        cw = cl = max_cw = max_cl = 0
        for p_v in pnls:
            if p_v > 0:
                cw += 1
                cl = 0
                max_cw = max(max_cw, cw)
            elif p_v < 0:
                cl += 1
                cw = 0
                max_cl = max(max_cl, cl)
            else:
                cw = cl = 0

        avg_held = float(np.mean([t.bars_held for t in trades]))
        avg_mae = float(np.mean([abs(float(t.mae_pct)) for t in trades]))
        avg_mfe = float(np.mean([float(t.mfe_pct) for t in trades]))
        edge_ratio = _finite(avg_mfe / avg_mae, 0.0) if avg_mae > 1e-9 else (5.0 if avg_mfe > 0 else 0.0)
    else:
        (
            win_rate,
            payoff,
            pf,
            expectancy,
            avg_r,
            sqn,
            kelly,
            half_kelly,
            max_cw,
            max_cl,
            avg_held,
            avg_mae,
            avg_mfe,
            edge_ratio,
        ) = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0, 0, 0.0, 0.0, 0.0, 0.0)

    # Cost attribution & Edge-to-Cost Ratio
    tot_comm = sum(float(f.commission) for f in result.fills)
    tot_tax = sum(float(f.tax) for f in result.fills)
    tot_slip = sum(float(f.slippage_cost) for f in result.fills)
    tot_fund = sum(float(t.funding_pnl) for t in trades)
    cost_drag = max(0.0, gross_total_ret - net_total_ret)

    total_friction = tot_comm + tot_tax + tot_slip + max(0.0, -tot_fund)
    if n_trades > 0:
        avg_gross_edge = float(np.mean([float(t.gross_pnl) for t in trades]))
        avg_rt_cost = total_friction / n_trades
        edge_to_cost = (
            _finite(avg_gross_edge / avg_rt_cost, 0.0)
            if avg_rt_cost > 1e-9
            else (10.0 if avg_gross_edge > 0 else 0.0)
        )
    else:
        edge_to_cost = 0.0

    elapsed_ms = max(1, active_pts[-1].ts_event - active_pts[0].ts_event) if len(active_pts) >= 2 else 1
    elapsed_weeks = max(1.0 / 7.0, elapsed_ms / (7.0 * 86_400_000.0))
    long_trades = [t for t in trades if t.side == Side.BUY]
    short_trades = [t for t in trades if t.side == Side.SELL]
    long_stats = _compute_directional_stats("LONG", long_trades, elapsed_weeks)
    short_stats = _compute_directional_stats("SHORT", short_trades, elapsed_weeks)

    # Out-of-sample checks
    split_ts = active_pts[min(len(active_pts) - 1, split_k)].ts_event if active_pts else 0
    oos_trades = [t for t in trades if t.exit_ts >= split_ts]
    oos_cnt = len(oos_trades)
    if oos_cnt > 0:
        oos_pnls = [float(t.net_pnl) for t in oos_trades]
        oos_w = sum(x for x in oos_pnls if x > 0)
        oos_l = sum(abs(x) for x in oos_pnls if x < 0)
        oos_pf = _finite(oos_w / oos_l, 0.0) if oos_l > 1e-9 else (10.0 if oos_w > 0 else 0.0)
    else:
        oos_pf = 0.0

    try:
        tf_ms = timeframe_to_ms(result.timeframe)
    except Exception:
        tf_ms = 86_400_000
    ec_thresh = 3.0 if tf_ms <= 300_000 else 2.0

    checks = {
        "oos_sharpe_ok": oos_sr >= 1.0,
        "oos_pf_ok": oos_pf >= 1.30,
        "mdd_ok": max_dd <= 0.25,
        "dsr_ok": dsr_val >= 0.90,
        "edge_cost_ok": edge_to_cost >= ec_thresh,
        "sample_ok": oos_cnt >= 15,
    }
    reasons: list[str] = []
    if not checks["oos_sharpe_ok"]:
        reasons.append(f"樣本外淨 Sharpe ({oos_sr:.2f}) 低於門檻 1.00")
    if not checks["oos_pf_ok"]:
        reasons.append(f"樣本外獲利因子 ({oos_pf:.2f}) 低於門檻 1.30")
    if not checks["mdd_ok"]:
        reasons.append(f"最大回撤 ({max_dd * 100:.1f}%) 超過上限 25.0%")
    if not checks["dsr_ok"]:
        reasons.append(f"校正夏普機率 DSR ({dsr_val * 100:.1f}%) 低於 90.0%")
    if not checks["edge_cost_ok"]:
        reasons.append(f"優勢/成本比 ({edge_to_cost:.2f}x) 低於門檻 {ec_thresh:.1f}x")
    if not checks["sample_ok"]:
        reasons.append(f"樣本外成交筆數 ({oos_cnt} 筆) 少於統計門檻 15 筆")

    gk_status = gatekeeper_status_from_checks(checks, trial_count=trial_count)
    if not checks["dsr_ok"] and trial_count > 1:
        reasons.append(f"已試 {int(trial_count)} 組參數/策略，DSR 未過代表最佳結果可能只是挑出來的運氣")

    gatekeeper = GatekeeperVerdict(
        status=gk_status,
        oos_profit_factor=_finite(oos_pf),
        oos_trades_count=oos_cnt,
        edge_to_cost_ratio=_finite(edge_to_cost),
        edge_to_cost_threshold=ec_thresh,
        checks=checks,
        failed_reasons=tuple(reasons),
    )

    # 4-State Market Regime Breakdown
    regime_rows: list[RegimePerformanceRow] = []
    for reg in (
        RegimeState.BULL_TREND,
        RegimeState.BEAR_TREND,
        RegimeState.HIGH_VOL_CHOP,
        RegimeState.LOW_VOL_SQUEEZE,
    ):
        reg_bar_indices = [idx for idx, pt in enumerate(active_pts) if pt.regime == reg]
        b_cnt = len(reg_bar_indices)
        t_share = b_cnt / max(1, len(active_pts))
        bar_contrib = 0.0
        for idx_pt in reg_bar_indices:
            if idx_pt > 0:
                bar_contrib += float(net_rets[idx_pt - 1])

        reg_trades = [t for t in trades if t.entry_regime == reg]
        rt_cnt = len(reg_trades)
        if rt_cnt > 0:
            rt_pnls = [float(t.net_pnl) for t in reg_trades]
            rt_wins = [x for x in rt_pnls if x > 0]
            rt_loss = [abs(x) for x in rt_pnls if x < 0]
            rt_wr = len(rt_wins) / rt_cnt
            rt_pf = (sum(rt_wins) / sum(rt_loss)) if sum(rt_loss) > 1e-9 else (5.0 if rt_wins else 0.0)
            rt_avg = sum(rt_pnls) / rt_cnt
        else:
            rt_wr, rt_pf, rt_avg = 0.0, 0.0, 0.0

        regime_rows.append(
            RegimePerformanceRow(
                regime=reg,
                bars_count=b_cnt,
                time_share_pct=_finite(t_share, 0.0),
                bar_return_contribution=_finite(bar_contrib, 0.0),
                trades_count=rt_cnt,
                win_rate=_finite(rt_wr, 0.0),
                profit_factor=_finite(rt_pf, 0.0),
                avg_trade_net_pnl=_finite(rt_avg, 0.0),
            )
        )

    # Monthly Returns Matrix & Weekday Seasonality
    month_buckets: dict[tuple[int, int], list[float]] = {}
    weekday_buckets: dict[int, list[float]] = {d: [] for d in range(7)}
    for idx_r, r_val in enumerate(net_rets):
        dt = datetime.fromtimestamp(active_pts[idx_r + 1].ts_event / 1000.0, tz=UTC)
        month_buckets.setdefault((dt.year, dt.month), []).append(float(r_val))
        weekday_buckets[dt.weekday()].append(float(r_val))

    monthly_cells: list[MonthlyReturnCell] = []
    for (yr, mo), r_list in sorted(month_buckets.items()):
        comp = float(np.prod(1.0 + np.asarray(r_list, dtype=np.float64)) - 1.0)
        monthly_cells.append(MonthlyReturnCell(year=yr, month=mo, return_pct=_finite(comp, 0.0)))

    day_names = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    weekday_rows: list[WeekdayReturnRow] = []
    for wd in range(7):
        vals = weekday_buckets[wd]
        if not vals:
            continue
        arr_w = np.asarray(vals, dtype=np.float64)
        weekday_rows.append(
            WeekdayReturnRow(
                weekday=wd,
                weekday_name=day_names[wd],
                bars_count=len(vals),
                avg_return_pct=_finite(float(np.mean(arr_w)), 0.0),
                positive_bar_rate=_finite(float(np.mean(arr_w > 0.0)), 0.0),
            )
        )

    return QuantMetricsReport(
        gross_total_return=_finite(gross_total_ret),
        net_total_return=_finite(net_total_ret),
        benchmark_total_return=_finite(bench_total_ret),
        active_return=_finite(active_ret),
        gross_cagr=_finite(gross_cagr),
        net_cagr=_finite(net_cagr),
        benchmark_cagr=_finite(bench_cagr),
        alpha_annual=_finite(alpha_annual),
        beta=_finite(beta),
        information_ratio=_finite(info_ratio),
        exposure_pct=_finite(exposure_pct),
        turnover_annual=_finite(turnover_ann),
        sharpe_gross=_finite(sharpe_gross),
        sharpe_net=_finite(sharpe_net),
        benchmark_sharpe=_finite(bench_sharpe),
        sortino_net=_finite(sortino_net),
        calmar_net=_finite(calmar_net),
        omega_ratio=_finite(omega),
        tail_ratio=_finite(tail_ratio),
        max_drawdown_pct=_finite(max_dd),
        avg_drawdown_pct=_finite(avg_dd),
        max_drawdown_duration_bars=max_dur,
        ulcer_index=_finite(ulcer_idx),
        martin_upi_ratio=_finite(martin_upi),
        recovery_factor=_finite(recovery_factor),
        var_95=_finite(var_95),
        cvar_95=_finite(cvar_95),
        var_99=_finite(var_99),
        cvar_99=_finite(cvar_99),
        skewness=_finite(skew),
        excess_kurtosis=_finite(ex_kurt),
        psr=_finite(psr_val, 0.5),
        dsr=_finite(dsr_val, 0.5),
        trial_count=max(1, int(trial_count)),
        in_sample_return=_finite(is_ret),
        in_sample_sharpe=_finite(is_sr),
        out_of_sample_return=_finite(oos_ret),
        out_of_sample_sharpe=_finite(oos_sr),
        oos_degradation_ratio=_finite(deg),
        total_trades=n_trades,
        win_rate=_finite(win_rate),
        payoff_ratio=_finite(payoff),
        profit_factor=_finite(pf),
        expectancy=_finite(expectancy),
        avg_r_multiple=_finite(avg_r),
        sqn=_finite(sqn),
        kelly_fraction=_finite(kelly),
        half_kelly_fraction=_finite(half_kelly),
        max_consecutive_wins=max_cw,
        max_consecutive_losses=max_cl,
        avg_bars_held=_finite(avg_held),
        avg_mae_pct=_finite(avg_mae),
        avg_mfe_pct=_finite(avg_mfe),
        edge_ratio=_finite(edge_ratio),
        total_commission=_finite(tot_comm),
        total_tax=_finite(tot_tax),
        total_slippage=_finite(tot_slip),
        total_funding=_finite(tot_fund),
        cost_drag_pct=_finite(cost_drag),
        edge_to_cost_ratio=_finite(edge_to_cost),
        long_stats=long_stats,
        short_stats=short_stats,
        gatekeeper=gatekeeper,
        triple_barrier_counts=tb_counts,
        regime_breakdown=tuple(regime_rows),
        monthly_returns=tuple(monthly_cells),
        risk_free_annual=_finite(rf_annual),
        weekday_returns=tuple(weekday_rows),
    )
