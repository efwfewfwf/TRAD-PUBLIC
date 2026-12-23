"""Discrete-event bitemporal backtest engine coupled to the CPA Decimal double-entry ledger."""

import dataclasses
import math
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal
from typing import Literal

import numpy as np

from trad.accounting.coa import AccountCode
from trad.accounting.ledger import (
    DoubleEntryLedger,
    JournalEntry,
    TrialBalanceReport,
)
from trad.data.adjuster import build_causal_adjusted_frame
from trad.domain.annualization import annual_bars
from trad.domain.models import (
    Bar,
    CorporateAction,
    CostProfile,
    Fill,
    Instrument,
    Order,
    RoundTripTrade,
    tiered_maintenance_margin_rate,
)
from trad.domain.types import (
    CostBasisMethod,
    D,
    ExitReason,
    MarketType,
    OrderStatus,
    OrderType,
    RegimeState,
    Side,
    quantize_decimal,
    timeframe_to_ms,
)
from trad.engine.execution import (
    LimitLockSide,
    compute_commission_and_tax,
    compute_fill_price_and_slippage,
    is_tw_price_limit_locked,
    passive_limit_price,
    round_to_tick,
    tick_size,
)
from trad.risk.gate import PreTradeRiskGate, RiskConfig
from trad.strategy.dsl import (
    StrategyConfig,
    StrategyEvaluation,
    evaluate_strategy_frame,
)
from trad.venues.rules import (
    BTC_TIERS,
    floor_mmr,
    isolated_liquidation_price,
    safe_leverage_for_stop,
)

_YEAR_MS = 365 * 86_400_000


@dataclass(frozen=True)
class ManualOrderInstruction:
    bar_index: int
    side: Side
    qty_pct: float = 0.90
    flatten: bool = False


@dataclass(frozen=True)
class EquityPoint:
    ts_event: int
    ts_init: int
    raw_close: Decimal
    gross_equity: Decimal
    net_equity: Decimal
    benchmark_equity: Decimal
    cash: Decimal
    position_qty: Decimal
    drawdown_pct: Decimal
    regime: RegimeState
    in_warmup: bool


@dataclass
class _ActivePositionTracker:
    trade_seq: int
    symbol: str
    side: Side
    qty: Decimal
    entry_ts: int
    entry_bar_idx: int
    entry_price: Decimal
    entry_commission: Decimal
    entry_tax: Decimal
    entry_slippage: Decimal
    entry_regime: RegimeState
    initial_stop_distance: Decimal
    stop_price: Decimal | None
    tp_price: Decimal | None
    trailing_pct: Decimal | None
    trailing_atr_dist: Decimal | None
    highest_seen: Decimal
    lowest_seen: Decimal
    initial_margin: Decimal = Decimal("0")
    entry_leverage: Decimal = Decimal("1")
    funding_pnl: Decimal = Decimal("0")
    dividend_pnl: Decimal = Decimal("0")
    is_manual: bool = False
    # filled by a resting limit somewhere inside entry_bar_idx (when is unknown)
    limit_fill: bool = False


@dataclass
class _PendingOrder:
    order: Order
    exit_reason: ExitReason
    is_entry: bool
    atr_at_signal: float
    reverse_entry_side: Side | None = None
    reverse_entry_qty: Decimal = Decimal("0")
    limit_price: Decimal | None = None  # post-only entry, alive for the next bar only
    wait_bars: int = 0  # opens to skip before this order may fill


@dataclass(frozen=True)
class BacktestResult:
    run_id: str
    symbol: str
    market: MarketType
    timeframe: str
    currency: str
    initial_capital: Decimal
    cost_basis: CostBasisMethod
    strategy_id: str
    strategy_name: str
    strategy_hash: str
    warmup_bars: int
    active_start_index: int
    bars: tuple[Bar, ...]
    evaluation: StrategyEvaluation
    orders: tuple[Order, ...]
    fills: tuple[Fill, ...]
    trades: tuple[RoundTripTrade, ...]
    equity_curve: tuple[EquityPoint, ...]
    journal_entries: tuple[JournalEntry, ...]
    trial_balance: TrialBalanceReport
    # how same-bar stop-vs-target conflicts were resolved ("PESSIMISTIC" or "INTRABAR_1M").
    intrabar_resolution: str = "PESSIMISTIC"
    intrabar_resolved_bars: int = 0
    # take-profit limit orders fill only when price trades THROUGH the limit by >= 1 tick.
    limit_fill_policy: str = "TRADE_THROUGH"
    # share of 8h funding windows in the active sample that carry a funding rate.
    # None for non-perp markets. Below 0.95 the honesty gate treats costs as incomplete.
    funding_coverage_pct: float | None = None
    # annual rate paid on idle cash, and the total interest booked over the active sample.
    cash_yield_rate: float = 0.0
    cash_interest_total: Decimal = Decimal("0")
    # entry order type, and how many limit entries were sent / expired without a fill.
    entry_order: str = "MARKET"
    limit_entries_placed: int = 0
    limit_entries_unfilled: int = 0
    # how many times the drawdown kill switch flattened the account
    kill_switch_trips: int = 0
    pending_order: Order | None = None


FUNDING_WINDOW_MS = 8 * 3_600_000


def funding_coverage(bars: Sequence[Bar]) -> float:
    """Fraction of funding windows (max(bar, 8h)) spanned by ``bars`` with >= 1 funding rate.

    Measured per window, not per bar: on 1h data only one bar in eight carries a settlement.
    """
    if not bars:
        return 0.0
    step = max(FUNDING_WINDOW_MS, timeframe_to_ms(bars[0].timeframe))
    first = bars[0].ts_event // step
    last = bars[-1].ts_event // step
    total = int(last - first + 1)
    funded = {b.ts_event // step for b in bars if b.funding_rate is not None}
    return min(1.0, len(funded) / total) if total > 0 else 0.0


def _limit_tick(price_decimals: int) -> Decimal:
    return Decimal(1) if price_decimals <= 0 else Decimal(f"1e-{price_decimals}")


def _first_hit_in_subbars(
    sub_bars: Sequence[Bar], *, side: Side, stop: Decimal, target: Decimal, tick: Decimal
) -> Literal["STOP", "TARGET"]:
    """Walk finer bars in time order; the level touched first wins. Ambiguous sub-bar -> STOP."""
    for sb in sub_bars:
        if side == Side.BUY:
            stop_hit = sb.low <= stop
            tgt_hit = sb.open >= target or sb.high >= target + tick
        else:
            stop_hit = sb.high >= stop
            tgt_hit = sb.open <= target or sb.low <= target - tick
        if stop_hit:
            return "STOP"
        if tgt_hit:
            return "TARGET"
    return "STOP"


def _compute_desired_entry_qty(
    *,
    strategy: StrategyConfig,
    instrument: Instrument,
    cost_profile: CostProfile,
    nav: Decimal,
    raw_close: Decimal,
    adj_close: float,
    adj_atr: float,
    recent_trades: Sequence[RoundTripTrade],
    timeframe: str = "1d",
) -> Decimal:
    qty = _desired_qty_before_liq_cap(
        strategy=strategy,
        instrument=instrument,
        cost_profile=cost_profile,
        nav=nav,
        raw_close=raw_close,
        adj_close=adj_close,
        adj_atr=adj_atr,
        recent_trades=recent_trades,
        timeframe=timeframe,
    )
    if (
        instrument.market != MarketType.CRYPTO_PERP
        or cost_profile.leverage_mode == "TARGET_LEVERAGE"
        or qty <= Decimal("0")
    ):
        return qty
    rx = strategy.risk_exits
    cands: list[Decimal] = []
    if rx.stop_loss_pct is not None:
        cands.append(D(f"{rx.stop_loss_pct:.10f}"))
    if rx.atr_stop_mult is not None and math.isfinite(adj_atr) and adj_atr > 0 and adj_close > 0:
        cands.append(D(f"{rx.atr_stop_mult * adj_atr / adj_close:.10f}"))
    stop = min(max(min(cands) if cands else D("0.05"), D("0.003")), D("0.5"))
    cap = cost_profile.max_leverage
    scale_margin = strategy.position_sizing.method == "VOLATILITY_TARGET" and (
        cost_profile.isolated_leverage == "MAX" and cost_profile.margin_mode == "ISOLATED"
    )
    # The volatility budget sizes margin. Use the largest possible tier before rounding lots.
    notional = qty * raw_close * (cap if scale_margin else D(1))
    lev = safe_leverage_for_stop(
        stop_distance=stop,
        tiers=floor_mmr(BTC_TIERS, cost_profile.maintenance_margin_rate),
        notional=notional,
        fee_rate=cost_profile.taker_fee_rate,
        user_cap=cap,
    )
    return min(qty * lev if scale_margin else qty, nav * lev / raw_close)


def _desired_qty_before_liq_cap(
    *,
    strategy: StrategyConfig,
    instrument: Instrument,
    cost_profile: CostProfile,
    nav: Decimal,
    raw_close: Decimal,
    adj_close: float,
    adj_atr: float,
    recent_trades: Sequence[RoundTripTrade],
    timeframe: str = "1d",
) -> Decimal:
    if nav <= Decimal("0") or raw_close <= Decimal("0"):
        return Decimal("0")

    sizing = strategy.position_sizing
    frac = D(f"{sizing.fraction:.6f}")

    if instrument.market == MarketType.CRYPTO_PERP and cost_profile.leverage_mode == "TARGET_LEVERAGE":
        target_lev = max(Decimal("1"), cost_profile.max_leverage)
        notional_dec = nav * target_lev * D("0.90")
        return notional_dec / raw_close

    if sizing.method == "RISK_UNIT_R":
        rex = strategy.risk_exits
        atr_pct = (
            (adj_atr / adj_close)
            if (math.isfinite(adj_atr) and adj_atr > 1e-9 and adj_close > 1e-9)
            else 0.02
        )
        stop_candidates: list[float] = []
        if rex.stop_loss_pct is not None and rex.stop_loss_pct > 0:
            stop_candidates.append(float(rex.stop_loss_pct))
        if rex.atr_stop_mult is not None and rex.atr_stop_mult > 0:
            stop_candidates.append(float(rex.atr_stop_mult) * atr_pct)
        stop_dist_pct = min(stop_candidates) if stop_candidates else max(0.005, 2.0 * atr_pct)
        stop_dist_pct = max(0.002, stop_dist_pct)

        risk_pct = min(0.02, max(0.0005, float(sizing.risk_per_trade_pct)))
        raw_leverage = risk_pct / stop_dist_pct

        # Liquidation distance MUST be >= 2x stop-loss distance
        mmr = float(cost_profile.maintenance_margin_rate)
        max_safe_lev = 1.0 / max(1e-6, 2.0 * stop_dist_pct + mmr)
        market_max_lev = max(1.0, float(cost_profile.max_leverage))
        eff_lev = min(raw_leverage, float(sizing.fraction), max_safe_lev, market_max_lev)
        notional = float(nav) * max(0.0, eff_lev)
        return D(f"{notional / float(raw_close):.10f}")

    if (
        sizing.method == "VOLATILITY_TARGET"
        and math.isfinite(adj_atr)
        and adj_atr > 1e-9
        and adj_close > 1e-9
    ):
        raw_atr = raw_close * D(str(adj_atr / adj_close))
        if raw_atr > D("0.000000001"):
            # per-bar target = annual target / sqrt(bars per year of *this* timeframe).
            per_bar_target_vol = sizing.target_annual_vol / math.sqrt(
                annual_bars(instrument.market, timeframe)
            )
            risk_budget = nav * D(str(per_bar_target_vol))
            return min(risk_budget / raw_atr, nav * frac / raw_close)

    if sizing.method == "HALF_KELLY" and len(recent_trades) >= 10:
        wins = [float(t.net_pnl) for t in recent_trades if t.net_pnl > 0]
        losses = [abs(float(t.net_pnl)) for t in recent_trades if t.net_pnl < 0]
        if wins and losses:
            win_p = len(wins) / len(recent_trades)
            payoff = (sum(wins) / len(wins)) / (sum(losses) / len(losses))
            if payoff > 1e-9:
                kelly = max(0.05, min(float(frac), 0.5 * (win_p - (1.0 - win_p) / payoff)))
                return (nav * D(f"{kelly:.6f}")) / raw_close

    return (nav * frac) / raw_close


class _BacktestRunner:
    """Modular discrete-event runner preventing monolithic CFG blowup while preserving exact invariants."""

    def __init__(
        self,
        *,
        window_bars: list[Bar],
        strategy: StrategyConfig,
        inst: Instrument,
        actions: Sequence[CorporateAction],
        cost: CostProfile,
        effective_risk: RiskConfig,
        init_cap: Decimal,
        basis: CostBasisMethod,
        start_ts: int | None,
        manual_orders: Sequence[ManualOrderInstruction],
        allow_equity_short: bool = False,
        run_id: str | None,
        intrabar_bars: Mapping[int, Sequence[Bar]] | None = None,
        fill_delay_bars: int = 0,
    ) -> None:
        self.window_bars = window_bars
        self.fill_delay_bars = max(0, int(fill_delay_bars))
        self.intrabar_bars = intrabar_bars or {}
        self.intrabar_resolved = 0
        self.limit_tick = _limit_tick(inst.price_decimals)
        self.strategy = strategy
        self.inst = inst
        self.cost = cost
        self.effective_risk = effective_risk
        self.risk_gate = PreTradeRiskGate(effective_risk)
        self.init_cap = init_cap
        self.basis = basis
        self.allow_equity_short = allow_equity_short
        # spot crypto cannot be shorted without a margin loan the engine does not model.
        self.can_short = (
            strategy.allow_short
            and inst.market != MarketType.CRYPTO_SPOT
            and (inst.market not in (MarketType.TW_EQUITY, MarketType.US_EQUITY) or allow_equity_short)
        )
        self.run_id = run_id or f"RUN-{uuid.uuid4().hex[:10].upper()}"

        first_bar = window_bars[0]
        self.ledger = DoubleEntryLedger(currency=inst.quote_currency, cost_basis=basis)
        self.ledger.deposit_capital(init_cap, ts_booked=first_bar.ts_event)

        adj_df = build_causal_adjusted_frame(window_bars, actions)
        self.adj_closes: np.ndarray = adj_df["close"].to_numpy()
        self.evaluation = evaluate_strategy_frame(adj_df, strategy)

        active_start = min(len(window_bars) - 1, max(0, strategy.warmup_bars))
        if start_ts is not None:
            for idx_b, b in enumerate(window_bars):
                if b.ts_event >= start_ts:
                    active_start = max(active_start, idx_b)
                    break
        self.active_start_idx = active_start
        self.cash_interest_total = Decimal("0")
        self.limit_placed = 0
        self.limit_unfilled = 0
        self.bench_anchor_adj = float(self.adj_closes[active_start]) if len(self.adj_closes) > 0 else 1.0

        self.sorted_actions = sorted(
            [a for a in actions if a.ex_ts > first_bar.ts_event],
            key=lambda a: (a.ex_ts, 0 if a.action_type == "SPLIT" else 1),
        )
        self.act_cursor = 0
        self.manual_by_idx: dict[int, list[ManualOrderInstruction]] = {}
        for mo in manual_orders:
            self.manual_by_idx.setdefault(mo.bar_index, []).append(mo)

        self.orders: list[Order] = []
        self.fills: list[Fill] = []
        self.trades: list[RoundTripTrade] = []
        self.equity_curve: list[EquityPoint] = []

        self.pending: _PendingOrder | None = None
        self.active_pos: _ActivePositionTracker | None = None
        self.peak_nav = init_cap
        # the kill switch measures drawdown from its own peak, which re-arms after a pause
        self.kill_peak_nav = init_cap
        self.kill_tripped_idx: int | None = None
        self.kill_switch_trips = 0
        self.last_exit_bar_idx = -10_000
        self.consecutive_losses = 0
        self.protection_pause_until_idx = -1
        # 逐倉強平價用幣安分級表（官方公式、不含費）；
        # 維持率不低於成本設定（BTC 表套在山寨幣上偏樂觀）
        self.liq_tiers = floor_mmr(BTC_TIERS, self.cost.maintenance_margin_rate)
        # 這根的資金費已在開盤前入帳（避免開盤後再收一次）
        self.funded_ts = -1
        self.order_seq = 0
        self.fill_seq = 0
        self.trade_seq = 0

    def _next_order_id(self) -> str:
        self.order_seq += 1
        return f"ORD-{self.order_seq:05d}"

    def _close_active_position(
        self,
        *,
        bar: Bar,
        bar_idx: int,
        decision_px: Decimal,
        reason: ExitReason,
        ts_fill: int,
        order_ref_id: str,
        is_manual_exit: bool = False,
        worst_fill_px: Decimal | None = None,
    ) -> None:
        pos = self.active_pos
        if pos is None:
            return
        exit_side = Side.SELL if pos.side == Side.BUY else Side.BUY
        fill_px, slip_cost = compute_fill_price_and_slippage(
            side=exit_side,
            qty=pos.qty,
            decision_price=decision_px,
            bar=bar,
            cost_profile=self.cost,
            price_decimals=self.inst.price_decimals,
            is_etf=self.inst.is_etf,
        )
        if worst_fill_px is not None:
            # 暴跌 K 棒的停損成交價不比 worst_fill_px 好（多出來的算滑價）
            tick = tick_size(self.cost.market, worst_fill_px, price_decimals=self.inst.price_decimals)
            w = round_to_tick(worst_fill_px, tick, side=exit_side)
            fill_px = min(fill_px, w) if exit_side == Side.SELL else max(fill_px, w)
            slip_cost = quantize_decimal(abs(fill_px - decision_px) * pos.qty, 8)
        comm, tax = compute_commission_and_tax(
            side=exit_side,
            qty=pos.qty,
            fill_price=fill_px,
            cost_profile=self.cost,
            is_maker=False,
        )
        if reason == ExitReason.LIQUIDATION and self.cost.liquidation_fee_rate > Decimal("0"):
            liq_fee = quantize_decimal(pos.qty * fill_px * self.cost.liquidation_fee_rate, 8)
            comm = comm + liq_fee
        self.fill_seq += 1
        exit_fill = Fill(
            fill_id=f"FILL-{self.fill_seq:05d}",
            order_id=order_ref_id,
            symbol=self.inst.symbol,
            side=exit_side,
            qty=pos.qty,
            decision_price=decision_px,
            fill_price=fill_px,
            commission=comm,
            tax=tax,
            slippage_cost=slip_cost,
            ts_filled=ts_fill,
            reason=reason.value,
            is_manual=is_manual_exit or pos.is_manual,
        )
        self.fills.append(exit_fill)
        _, realized_delta = self.ledger.book_fill(exit_fill)

        total_comm = pos.entry_commission + comm
        total_tax = pos.entry_tax + tax
        total_slip = pos.entry_slippage + slip_cost
        gross_pnl = realized_delta + total_slip + pos.dividend_pnl + pos.funding_pnl
        net_pnl = realized_delta - total_comm - total_tax + pos.dividend_pnl + pos.funding_pnl

        ep = pos.entry_price
        if pos.side == Side.BUY:
            mae_pct = (min(pos.lowest_seen, fill_px) - ep) / ep
            mfe_pct = (max(pos.highest_seen, fill_px) - ep) / ep
        else:
            mae_pct = (ep - max(pos.highest_seen, fill_px)) / ep
            mfe_pct = (ep - min(pos.lowest_seen, fill_px)) / ep

        risk_denom = pos.initial_stop_distance * pos.qty
        r_mult = (net_pnl / risk_denom) if risk_denom > Decimal("0") else Decimal("0")

        self.trade_seq += 1
        self.trades.append(
            RoundTripTrade(
                trade_id=f"TRD-{self.trade_seq:04d}",
                symbol=self.inst.symbol,
                side=pos.side,
                qty=pos.qty,
                entry_ts=pos.entry_ts,
                exit_ts=ts_fill,
                entry_price=ep,
                exit_price=fill_px,
                gross_pnl=quantize_decimal(gross_pnl, 6),
                net_pnl=quantize_decimal(net_pnl, 6),
                commission=total_comm,
                tax=total_tax,
                slippage_cost=total_slip,
                funding_pnl=pos.funding_pnl,
                entry_leverage=pos.entry_leverage,
                initial_margin=pos.initial_margin,
                mae_pct=quantize_decimal(min(Decimal("0"), mae_pct), 6),
                mfe_pct=quantize_decimal(max(Decimal("0"), mfe_pct), 6),
                r_multiple=quantize_decimal(r_mult, 4),
                bars_held=max(1, bar_idx - pos.entry_bar_idx),
                entry_regime=pos.entry_regime,
                exit_reason=reason,
                is_manual=is_manual_exit or pos.is_manual,
            )
        )
        self.active_pos = None
        self.last_exit_bar_idx = bar_idx

        # Consecutive-loss streak pause guard
        if net_pnl < Decimal("0"):
            self.consecutive_losses += 1
            max_streak = self.strategy.risk_exits.max_consecutive_losses_pause
            pause_bars = self.strategy.risk_exits.loss_streak_cooldown_bars
            if max_streak is not None and pause_bars > 0 and self.consecutive_losses >= max_streak:
                self.protection_pause_until_idx = max(
                    self.protection_pause_until_idx,
                    bar_idx + pause_bars,
                )
                self.consecutive_losses = 0
        elif net_pnl > Decimal("0"):
            self.consecutive_losses = 0

    def _apply_corporate_actions(self, bar: Bar) -> None:
        while (
            self.act_cursor < len(self.sorted_actions)
            and self.sorted_actions[self.act_cursor].ex_ts <= bar.ts_event
        ):
            act = self.sorted_actions[self.act_cursor]
            entry_ca = self.ledger.book_corporate_action(act)
            pos = self.active_pos
            if pos is not None:
                if act.action_type == "SPLIT" and act.split_ratio > Decimal("0"):
                    sr = act.split_ratio
                    pos.qty = pos.qty * sr
                    pos.entry_price = pos.entry_price / sr
                    pos.initial_stop_distance = pos.initial_stop_distance / sr
                    pos.highest_seen = pos.highest_seen / sr
                    pos.lowest_seen = pos.lowest_seen / sr
                    if pos.stop_price is not None:
                        pos.stop_price = pos.stop_price / sr
                    if pos.tp_price is not None:
                        pos.tp_price = pos.tp_price / sr
                    if pos.trailing_atr_dist is not None:
                        pos.trailing_atr_dist = pos.trailing_atr_dist / sr
                elif act.action_type == "DIVIDEND" and entry_ca is not None:
                    div_amt = pos.qty * act.cash_dividend
                    pos.dividend_pnl += div_amt if pos.side == Side.BUY else -div_amt
            self.act_cursor += 1

    def _execute_open_pending(self, bar: Bar, bar_idx: int, lock_state: LimitLockSide) -> None:
        pend = self.pending
        if pend is not None and pend.wait_bars > 0:  # 單還在路上，這根開盤不成交
            pend.wait_bars -= 1
            return
        if pend is not None and pend.limit_price is not None:
            self._execute_limit_entry(bar, bar_idx, pend, pend.limit_price)
            return
        if pend is None or bar.is_halted:
            return
        ord_obj = pend.order
        blocked = (ord_obj.side == Side.BUY and lock_state == "LIMIT_UP") or (
            ord_obj.side == Side.SELL and lock_state == "LIMIT_DOWN"
        )
        if blocked:
            return

        if not pend.is_entry and self.active_pos is not None:
            self._close_active_position(
                bar=bar,
                bar_idx=bar_idx,
                decision_px=bar.open,
                reason=pend.exit_reason,
                ts_fill=bar.ts_event,
                order_ref_id=ord_obj.order_id,
                is_manual_exit=ord_obj.is_manual,
            )
            # Causal Next-Bar Open Stop-And-Reverse (SAR)
            if pend.reverse_entry_side is not None and pend.reverse_entry_qty > Decimal("0"):
                rev_blocked = (pend.reverse_entry_side == Side.BUY and lock_state == "LIMIT_UP") or (
                    pend.reverse_entry_side == Side.SELL and lock_state == "LIMIT_DOWN"
                )
                if not rev_blocked:
                    tb_after = self.ledger.verify_trial_balance({self.inst.symbol: bar.open})
                    app_rev_q, rev_gate = self.risk_gate.filter_entry_qty(
                        desired_qty=pend.reverse_entry_qty,
                        price=bar.open,
                        nav=tb_after.nav,
                        peak_nav=self.kill_peak_nav,
                        lot_size=self.inst.lot_size,
                        qty_decimals=self.inst.qty_decimals,
                    )
                    if app_rev_q > Decimal("0") and rev_gate == "OK":
                        rev_ord = Order(
                            order_id=self._next_order_id(),
                            symbol=self.inst.symbol,
                            side=pend.reverse_entry_side,
                            order_type=OrderType.MARKET,
                            qty=app_rev_q,
                            ts_submitted=ord_obj.ts_submitted,
                            reason="SIGNAL_REVERSE_ENTRY",
                        )
                        self.orders.append(rev_ord)
                        self._fill_entry(
                            bar,
                            bar_idx,
                            _PendingOrder(
                                order=rev_ord,
                                exit_reason=ExitReason.SIGNAL_EXIT,
                                is_entry=True,
                                atr_at_signal=pend.atr_at_signal,
                            ),
                        )
            self.pending = None
            return

        if pend.is_entry and self.active_pos is None:
            self._fill_entry(bar, bar_idx, pend)
        self.pending = None

    def _entry_tick(self, price: Decimal) -> Decimal:
        return tick_size(
            self.inst.market, price, price_decimals=self.inst.price_decimals, is_etf=self.inst.is_etf
        )

    def _execute_limit_entry(self, bar: Bar, bar_idx: int, pend: _PendingOrder, px: Decimal) -> None:
        """a post-only limit entry rests for this one bar.

        An open already through the limit means the order would have taken liquidity when sent,
        so post-only rejects it. Otherwise it fills at the limit (maker fee, no slippage) only if
        price trades through it by a tick, the same rule as take-profit limits.
        """
        self.pending = None
        buy = pend.order.side == Side.BUY
        tick = self._entry_tick(px)
        rests = bar.open > px if buy else bar.open < px
        through = bar.low <= px - tick if buy else bar.high >= px + tick
        can_fill = not bar.is_halted and self.active_pos is None and rests and through
        if can_fill and self._fill_entry(bar, bar_idx, pend, limit_px=px):
            return
        self.limit_unfilled += 1
        for k in range(len(self.orders) - 1, -1, -1):
            if self.orders[k].order_id == pend.order.order_id:
                self.orders[k] = dataclasses.replace(self.orders[k], status=OrderStatus.CANCELLED)
                break

    def _fill_entry(
        self, bar: Bar, bar_idx: int, pend: _PendingOrder, *, limit_px: Decimal | None = None
    ) -> bool:
        """Fill an entry at the open (market) or at ``limit_px`` (resting limit). True if filled."""
        ord_obj = pend.order
        # an entry cannot take more than max_volume_participation of the bar's volume;
        # the rest is cancelled (bars without volume data are left uncapped).
        if bar.volume > Decimal("0"):
            cap_qty = self.risk_gate.round_to_lot(
                bar.volume * self.cost.max_volume_participation,
                lot_size=self.inst.lot_size,
                qty_decimals=self.inst.qty_decimals,
            )
            if ord_obj.qty > cap_qty:
                if cap_qty <= Decimal("0"):
                    return False
                ord_obj = dataclasses.replace(ord_obj, qty=cap_qty)
        is_maker = limit_px is not None
        if limit_px is None:
            decision_px = bar.open
            fill_px, slip_cost = compute_fill_price_and_slippage(
                side=ord_obj.side,
                qty=ord_obj.qty,
                decision_price=decision_px,
                bar=bar,
                cost_profile=self.cost,
                price_decimals=self.inst.price_decimals,
                is_etf=self.inst.is_etf,
            )
        else:
            decision_px, fill_px, slip_cost = limit_px, limit_px, Decimal("0")
        comm, tax = compute_commission_and_tax(
            side=ord_obj.side,
            qty=ord_obj.qty,
            fill_price=fill_px,
            cost_profile=self.cost,
            is_maker=is_maker,
        )
        max_cash = self.ledger.account_balance(AccountCode.CASH)
        exec_qty = ord_obj.qty
        rex = self.strategy.risk_exits
        adj_c_prev = float(self.adj_closes[max(0, bar_idx - 1)])
        raw_atr = (
            quantize_decimal(fill_px * D(str(pend.atr_at_signal / adj_c_prev)), 8)
            if (math.isfinite(pend.atr_at_signal) and pend.atr_at_signal > 0 and adj_c_prev > 0)
            else fill_px * D("0.02")
        )
        stop_px, tp_px = self._compute_initial_barriers(ord_obj.side, fill_px, raw_atr)
        init_stop_dist = abs(fill_px - stop_px) if stop_px is not None else raw_atr * D("2")
        trail_pct = D(f"{rex.trailing_stop_pct:.6f}") if rex.trailing_stop_pct else None
        trail_atr = raw_atr * D(f"{rex.trailing_atr_mult:.6f}") if rex.trailing_atr_mult else None

        eff_entry_lev = max(Decimal("1"), self.cost.max_leverage)
        if (
            self.inst.market == MarketType.CRYPTO_PERP
            and self.cost.margin_mode == "ISOLATED"
            and self.cost.isolated_leverage == "MAX"
            and self.strategy.position_sizing.method == "VOLATILITY_TARGET"
        ):
            # Recheck at execution in case a gap changed the notional tier or cash requirement.
            if fill_px <= 0 or init_stop_dist * 2 >= fill_px:
                return False
            eff_entry_lev = safe_leverage_for_stop(
                stop_distance=init_stop_dist / fill_px,
                tiers=self.liq_tiers,
                notional=exec_qty * fill_px,
                fee_rate=self.cost.taker_fee_rate,
                user_cap=eff_entry_lev,
            )
            budget = min(
                max_cash * D(str(self.strategy.position_sizing.fraction)),
                max_cash - comm - tax,
            )
            allowed = self.risk_gate.round_to_lot(
                budget * eff_entry_lev / fill_px,
                lot_size=self.inst.lot_size,
                qty_decimals=self.inst.qty_decimals,
            )
            if allowed < exec_qty:
                exec_qty = allowed
                comm, tax = compute_commission_and_tax(
                    side=ord_obj.side, qty=exec_qty, fill_price=fill_px,
                    cost_profile=self.cost, is_maker=is_maker,
                )
                slip_cost = quantize_decimal(abs(fill_px - decision_px) * exec_qty, 8)
        elif ord_obj.side == Side.BUY and self.cost.max_leverage <= Decimal("1"):
            needed = exec_qty * fill_px + comm + tax
            if needed > max_cash and fill_px > Decimal("0"):
                affordable = max(Decimal("0"), (max_cash - comm - tax) * D("0.998")) / fill_px
                exec_qty = self.risk_gate.round_to_lot(
                    affordable, lot_size=self.inst.lot_size, qty_decimals=self.inst.qty_decimals
                )
                comm, tax = compute_commission_and_tax(
                    side=ord_obj.side,
                    qty=exec_qty,
                    fill_price=fill_px,
                    cost_profile=self.cost,
                    is_maker=is_maker,
                )
                slip_cost = quantize_decimal(abs(fill_px - decision_px) * exec_qty, 8)

        if exec_qty <= Decimal("0"):
            return False

        self.fill_seq += 1
        entry_fill = Fill(
            fill_id=f"FILL-{self.fill_seq:05d}",
            order_id=ord_obj.order_id,
            symbol=self.inst.symbol,
            side=ord_obj.side,
            qty=exec_qty,
            decision_price=decision_px,
            fill_price=fill_px,
            commission=comm,
            tax=tax,
            slippage_cost=slip_cost,
            ts_filled=bar.ts_event,
            reason=ord_obj.reason,
            is_manual=ord_obj.is_manual,
        )
        self.fills.append(entry_fill)
        self.ledger.book_fill(entry_fill)

        if self.cost.isolated_leverage == "MIN_NEEDED" and max_cash > Decimal("0"):
            need = (exec_qty * fill_px / max_cash).to_integral_value(rounding=ROUND_CEILING)
            eff_entry_lev = min(eff_entry_lev, max(Decimal("1"), need))
        init_margin = (
            quantize_decimal((exec_qty * fill_px) / eff_entry_lev, 8)
            if self.inst.market == MarketType.CRYPTO_PERP
            else exec_qty * fill_px
        )

        self.active_pos = _ActivePositionTracker(
            trade_seq=self.trade_seq + 1,
            symbol=self.inst.symbol,
            side=ord_obj.side,
            qty=exec_qty,
            entry_ts=bar.ts_event,
            entry_bar_idx=bar_idx,
            entry_price=fill_px,
            entry_commission=comm,
            entry_tax=tax,
            entry_slippage=slip_cost,
            entry_regime=self.evaluation.regimes[max(0, bar_idx - 1)],
            initial_stop_distance=max(D("0.0001"), init_stop_dist),
            stop_price=stop_px,
            tp_price=tp_px,
            trailing_pct=trail_pct,
            trailing_atr_dist=trail_atr,
            highest_seen=fill_px,
            lowest_seen=fill_px,
            initial_margin=init_margin,
            entry_leverage=eff_entry_lev,
            is_manual=ord_obj.is_manual,
            limit_fill=is_maker,
        )
        return True

    def _compute_initial_barriers(
        self,
        side: Side,
        fill_px: Decimal,
        raw_atr: Decimal,
    ) -> tuple[Decimal | None, Decimal | None]:
        rex = self.strategy.risk_exits
        stop_px: Decimal | None = None
        tp_px: Decimal | None = None
        if side == Side.BUY:
            if rex.stop_loss_pct is not None:
                stop_px = fill_px * (Decimal("1") - D(f"{rex.stop_loss_pct:.6f}"))
            if rex.atr_stop_mult is not None:
                atr_sl = fill_px - raw_atr * D(f"{rex.atr_stop_mult:.6f}")
                stop_px = max(stop_px, atr_sl) if stop_px is not None else atr_sl
            if rex.take_profit_pct is not None:
                tp_px = fill_px * (Decimal("1") + D(f"{rex.take_profit_pct:.6f}"))
            if rex.atr_take_profit_mult is not None:
                atr_tp = fill_px + raw_atr * D(f"{rex.atr_take_profit_mult:.6f}")
                tp_px = min(tp_px, atr_tp) if tp_px is not None else atr_tp
        else:
            if rex.stop_loss_pct is not None:
                stop_px = fill_px * (Decimal("1") + D(f"{rex.stop_loss_pct:.6f}"))
            if rex.atr_stop_mult is not None:
                atr_sl = fill_px + raw_atr * D(f"{rex.atr_stop_mult:.6f}")
                stop_px = min(stop_px, atr_sl) if stop_px is not None else atr_sl
            if rex.take_profit_pct is not None:
                tp_px = fill_px * (Decimal("1") - D(f"{rex.take_profit_pct:.6f}"))
            if rex.atr_take_profit_mult is not None:
                atr_tp = fill_px - raw_atr * D(f"{rex.atr_take_profit_mult:.6f}")
                if atr_tp > Decimal("0"):
                    tp_px = max(tp_px, atr_tp) if tp_px is not None else atr_tp
        return stop_px, tp_px

    def _check_intrabar_exits(self, bar: Bar, bar_idx: int, lock_state: LimitLockSide) -> None:
        pos = self.active_pos
        if pos is None or bar.is_halted:
            return
        if (pos.side == Side.BUY and lock_state == "LIMIT_DOWN") or (
            pos.side == Side.SELL and lock_state == "LIMIT_UP"
        ):
            return

        eff_stop, is_trailing = self._effective_stop(pos)
        is_long = pos.side == Side.BUY
        stop_touched = eff_stop is not None and (bar.low <= eff_stop if is_long else bar.high >= eff_stop)
        crash_liq_px: Decimal | None = None

        # 1. Crypto Perp Maintenance Margin Liquidation (Tiered MMR + Isolated vs Cross)
        # 照價格路徑——開盤已越過強平價才先強平；
        # 停損在強平價之前且這根碰到，就是停損先成交。
        if self.inst.market == MarketType.CRYPTO_PERP and self.cost.max_leverage > Decimal("1"):
            # 強平看標記價（沒有資料就用成交價，較悲觀）；停損仍看成交價
            if is_long:
                worst_px = bar.low if bar.mark_low is None else bar.mark_low
            else:
                worst_px = bar.high if bar.mark_high is None else bar.mark_high
            worst_notional = pos.qty * worst_px
            tier_mmr = max(
                self.cost.maintenance_margin_rate,
                tiered_maintenance_margin_rate(worst_notional),
            )
            maint_req = worst_notional * tier_mmr
            worst_tb = self.ledger.verify_trial_balance({self.inst.symbol: worst_px})

            liquidated = False
            liq_decision_px = worst_px
            if self.cost.margin_mode == "ISOLATED":
                liq_px = isolated_liquidation_price(
                    side="LONG" if is_long else "SHORT",
                    entry=pos.entry_price,
                    qty=pos.qty,
                    leverage=pos.entry_leverage,
                    tiers=self.liq_tiers,
                    margin=pos.initial_margin + pos.funding_pnl,
                )
                crossed = worst_px <= liq_px if is_long else worst_px >= liq_px
                if crossed or worst_tb.nav <= maint_req:
                    open_beyond = bar.open <= liq_px if is_long else bar.open >= liq_px
                    stop_before = eff_stop is not None and (
                        eff_stop > liq_px if is_long else eff_stop < liq_px
                    )
                    if stop_touched and stop_before and not open_beyond:
                        crash_liq_px = liq_px if crossed else None
                    else:
                        liquidated = True
                        # 第六次稽核：逐倉強平保證金整筆拿不回來——只看標記價越過、成交價低點沒到時
                        # 也用強平價成交（不拿成交價低點當成交價）；開盤已越過就用開盤價
                        liq_decision_px = min(bar.open, liq_px) if is_long else max(bar.open, liq_px)
            elif worst_tb.nav <= maint_req:
                liquidated = not (
                    eff_stop is not None
                    and stop_touched
                    and self._cross_solvent_at_stop(pos, bar, eff_stop)
                )

            if liquidated:
                oid = self._next_order_id()
                exit_side = Side.SELL if pos.side == Side.BUY else Side.BUY
                self.orders.append(
                    Order(
                        oid,
                        self.inst.symbol,
                        exit_side,
                        OrderType.STOP,
                        pos.qty,
                        bar.ts_event,
                        OrderStatus.FILLED,
                        stop_price=liq_decision_px,
                        reason="LIQUIDATION",
                    )
                )
                self._close_active_position(
                    bar=bar,
                    bar_idx=bar_idx,
                    decision_px=liq_decision_px,
                    reason=ExitReason.LIQUIDATION,
                    ts_fill=bar.ts_init,
                    order_ref_id=oid,
                )
                self.pending = None
                return

        # 2. Stop-Loss / Trailing-Stop / Take-Profit (Pessimistic SL priority + gap-through open)
        # on the bar a resting limit filled, the high/low may have come before the fill:
        # the stop still counts, the take-profit does not.
        tp_live = not (pos.limit_fill and pos.entry_bar_idx == bar_idx)
        if pos.side == Side.BUY:
            tp_hit = (
                tp_live
                and pos.tp_price is not None
                and (bar.open >= pos.tp_price or bar.high >= pos.tp_price + self.limit_tick)
            )
            stop_hit = eff_stop is not None and bar.low <= eff_stop
            target_first = (
                stop_hit
                and tp_hit
                and eff_stop is not None
                and pos.tp_price is not None
                and bar.open > eff_stop
                and self._intrabar_target_first(bar, Side.BUY, eff_stop, pos.tp_price)
            )
            if eff_stop is not None and stop_hit and not target_first:
                trigger_px = min(bar.open, eff_stop)
                reason = ExitReason.TRAILING_STOP if is_trailing else ExitReason.STOP_LOSS
                oid = self._next_order_id()
                self.orders.append(
                    Order(
                        oid,
                        self.inst.symbol,
                        Side.SELL,
                        OrderType.STOP,
                        pos.qty,
                        bar.ts_event,
                        OrderStatus.FILLED,
                        stop_price=eff_stop,
                        reason=reason.value,
                    )
                )
                self._close_active_position(
                    bar=bar,
                    bar_idx=bar_idx,
                    decision_px=trigger_px,
                    reason=reason,
                    ts_fill=bar.ts_init,
                    order_ref_id=oid,
                    worst_fill_px=None if crash_liq_px is None else (trigger_px + crash_liq_px) / 2,
                )
                self.pending = None
                return

            if pos.tp_price is not None and tp_hit:
                trigger_px = max(bar.open, pos.tp_price)
                oid = self._next_order_id()
                self.orders.append(
                    Order(
                        oid,
                        self.inst.symbol,
                        Side.SELL,
                        OrderType.LIMIT,
                        pos.qty,
                        bar.ts_event,
                        OrderStatus.FILLED,
                        limit_price=pos.tp_price,
                        reason=ExitReason.TAKE_PROFIT.value,
                    )
                )
                self._close_active_position(
                    bar=bar,
                    bar_idx=bar_idx,
                    decision_px=trigger_px,
                    reason=ExitReason.TAKE_PROFIT,
                    ts_fill=bar.ts_init,
                    order_ref_id=oid,
                )
                self.pending = None
                return
        else:
            tp_hit = (
                tp_live
                and pos.tp_price is not None
                and (bar.open <= pos.tp_price or bar.low <= pos.tp_price - self.limit_tick)
            )
            stop_hit = eff_stop is not None and bar.high >= eff_stop
            target_first = (
                stop_hit
                and tp_hit
                and eff_stop is not None
                and pos.tp_price is not None
                and bar.open < eff_stop
                and self._intrabar_target_first(bar, Side.SELL, eff_stop, pos.tp_price)
            )
            if eff_stop is not None and stop_hit and not target_first:
                trigger_px = max(bar.open, eff_stop)
                reason = ExitReason.TRAILING_STOP if is_trailing else ExitReason.STOP_LOSS
                oid = self._next_order_id()
                self.orders.append(
                    Order(
                        oid,
                        self.inst.symbol,
                        Side.BUY,
                        OrderType.STOP,
                        pos.qty,
                        bar.ts_event,
                        OrderStatus.FILLED,
                        stop_price=eff_stop,
                        reason=reason.value,
                    )
                )
                self._close_active_position(
                    bar=bar,
                    bar_idx=bar_idx,
                    decision_px=trigger_px,
                    reason=reason,
                    ts_fill=bar.ts_init,
                    order_ref_id=oid,
                    worst_fill_px=None if crash_liq_px is None else (trigger_px + crash_liq_px) / 2,
                )
                self.pending = None
                return

            if pos.tp_price is not None and tp_hit:
                trigger_px = min(bar.open, pos.tp_price)
                oid = self._next_order_id()
                self.orders.append(
                    Order(
                        oid,
                        self.inst.symbol,
                        Side.BUY,
                        OrderType.LIMIT,
                        pos.qty,
                        bar.ts_event,
                        OrderStatus.FILLED,
                        limit_price=pos.tp_price,
                        reason=ExitReason.TAKE_PROFIT.value,
                    )
                )
                self._close_active_position(
                    bar=bar,
                    bar_idx=bar_idx,
                    decision_px=trigger_px,
                    reason=ExitReason.TAKE_PROFIT,
                    ts_fill=bar.ts_init,
                    order_ref_id=oid,
                )
                self.pending = None

    def _intrabar_target_first(self, bar: Bar, side: Side, stop: Decimal, target: Decimal) -> bool:
        """with finer bars for this bar, decide stop-vs-target order by the real path."""
        subs = self.intrabar_bars.get(bar.ts_event)
        if not subs:
            return False
        ordered = sorted(
            (sb for sb in subs if bar.ts_event <= sb.ts_event < bar.ts_init), key=lambda b: b.ts_event
        )
        if not ordered:
            return False
        self.intrabar_resolved += 1
        first = _first_hit_in_subbars(ordered, side=side, stop=stop, target=target, tick=self.limit_tick)
        return first == "TARGET"

    def _effective_stop(self, pos: "_ActivePositionTracker") -> tuple[Decimal | None, bool]:
        """固定停損與移動停損取較緊者；回傳 (有效停損價, 是否為已過進場價的移動停損)。"""
        eff_stop = pos.stop_price
        is_trailing = False
        if pos.side == Side.BUY:
            if pos.trailing_pct is not None:
                tr_p = pos.highest_seen * (Decimal("1") - pos.trailing_pct)
                if eff_stop is None or tr_p > eff_stop:
                    eff_stop = tr_p
                    is_trailing = tr_p > pos.entry_price
            if pos.trailing_atr_dist is not None:
                tr_a = pos.highest_seen - pos.trailing_atr_dist
                if eff_stop is None or tr_a > eff_stop:
                    eff_stop = tr_a
                    is_trailing = tr_a > pos.entry_price
        else:
            if pos.trailing_pct is not None:
                tr_p = pos.lowest_seen * (Decimal("1") + pos.trailing_pct)
                if eff_stop is None or tr_p < eff_stop:
                    eff_stop = tr_p
                    is_trailing = tr_p < pos.entry_price
            if pos.trailing_atr_dist is not None:
                tr_a = pos.lowest_seen + pos.trailing_atr_dist
                if eff_stop is None or tr_a < eff_stop:
                    eff_stop = tr_a
                    is_trailing = tr_a < pos.entry_price
        return eff_stop, is_trailing

    def _cross_solvent_at_stop(self, pos: "_ActivePositionTracker", bar: Bar, eff_stop: Decimal) -> bool:
        """全倉：開盤與停損觸發價時帳戶淨值都還高於維持保證金，停損就先成交。"""
        trigger = min(bar.open, eff_stop) if pos.side == Side.BUY else max(bar.open, eff_stop)
        for px in (bar.open, trigger):
            notional = pos.qty * px
            mmr = max(self.cost.maintenance_margin_rate, tiered_maintenance_margin_rate(notional))
            if self.ledger.verify_trial_balance({self.inst.symbol: px}).nav <= notional * mmr:
                return False
        return True

    def _book_pre_open_funding(self, bar: Bar) -> None:
        """這根的資金費算給開盤前持有的部位、用開盤價，在開盤成交之前入帳。"""
        pos = self.active_pos
        if pos is None or self.inst.market != MarketType.CRYPTO_PERP or bar.funding_rate is None:
            return
        signed_qty = pos.qty if pos.side == Side.BUY else -pos.qty
        unit = bar.funding_open_unit if bar.funding_open_unit is not None else bar.open * bar.funding_rate
        funding_cash = quantize_decimal(-(signed_qty * unit), 8)
        if funding_cash != Decimal("0"):
            self.ledger.book_funding(funding_cash, ts_booked=bar.ts_event, symbol=self.inst.symbol)
            pos.funding_pnl += funding_cash
        self.funded_ts = bar.ts_event

    def _update_excursions_and_funding(self, bar: Bar, bar_idx: int) -> None:
        pos = self.active_pos
        if pos is None:
            return
        # a limit-fill bar's favourable extreme may predate the fill; never credit it.
        fresh_limit = pos.limit_fill and pos.entry_bar_idx == bar_idx
        if not (fresh_limit and pos.side == Side.BUY):
            pos.highest_seen = max(pos.highest_seen, bar.high)
        if not (fresh_limit and pos.side == Side.SELL):
            pos.lowest_seen = min(pos.lowest_seen, bar.low)
        if self.inst.market == MarketType.CRYPTO_PERP and bar.funding_rate is not None:
            if bar.funding_open_unit is None and self.funded_ts == bar.ts_event:
                return  # 開盤前已收過這根
            signed_qty = pos.qty if pos.side == Side.BUY else -pos.qty
            unit = (bar.funding_later_unit if bar.funding_open_unit is not None
                    else bar.close * bar.funding_rate)
            funding_cash = quantize_decimal(-(signed_qty * unit), 8)
            if funding_cash != Decimal("0"):
                self.ledger.book_funding(funding_cash, ts_booked=bar.ts_init, symbol=self.inst.symbol)
                pos.funding_pnl += funding_cash
        elif (
            self.inst.market in (MarketType.TW_EQUITY, MarketType.US_EQUITY)
            and pos.side == Side.SELL
            and self.cost.annual_borrow_rate > Decimal("0")
        ):
            # Accrue borrow fee by the bar's real duration (calendar-year basis), not once per bar:
            # charging a daily rate on every 1h bar overstated borrow cost ~24x on intraday data.
            bar_ms = max(1, bar.ts_init - bar.ts_event)
            daily_borrow = quantize_decimal(
                (pos.qty * bar.close * self.cost.annual_borrow_rate * D(bar_ms)) / D(_YEAR_MS),
                8,
            )
            if daily_borrow > Decimal("0"):
                self.ledger.book_funding(-daily_borrow, ts_booked=bar.ts_init, symbol=self.inst.symbol)
                pos.funding_pnl -= daily_borrow

    def _accrue_cash_interest(self, bar_idx: int) -> None:
        """pay interest on idle cash for the calendar time since the previous bar close.

        Only after the first active bar (warm-up earns nothing, so equity starts at initial capital).
        The base is cash net of short-sale proceeds owed back (borrow liability), floored at zero:
        a short's proceeds are collateral and earn nothing for the account.
        """
        rate = self.cost.cash_yield_rate
        if rate <= Decimal("0") or bar_idx <= self.active_start_idx:
            return
        bar = self.window_bars[bar_idx]
        elapsed_ms = bar.ts_init - self.window_bars[bar_idx - 1].ts_init
        if elapsed_ms <= 0:
            return
        idle = self.ledger.account_balance(AccountCode.CASH) - self.ledger.account_balance(
            AccountCode.BORROW_LIABILITY
        )
        if idle <= Decimal("0"):
            return
        interest = quantize_decimal((idle * rate * D(elapsed_ms)) / D(_YEAR_MS), 8)
        if self.ledger.book_cash_interest(interest, ts_booked=bar.ts_init) is not None:
            self.cash_interest_total += interest

    def _record_bar_close(self, bar: Bar, bar_idx: int) -> TrialBalanceReport:
        tb = self.ledger.verify_trial_balance({self.inst.symbol: bar.close})
        if tb.nav > self.peak_nav:
            self.peak_nav = tb.nav
        if tb.nav > self.kill_peak_nav:
            self.kill_peak_nav = tb.nav
        dd_pct = self.risk_gate.current_drawdown_pct(nav=tb.nav, peak_nav=self.peak_nav)

        cum_friction = (
            self.ledger.account_balance(AccountCode.COMMISSION_EXPENSE)
            + self.ledger.account_balance(AccountCode.TAX_EXPENSE)
            + self.ledger.account_balance(AccountCode.SLIPPAGE_ATTRIBUTION)
        )
        gross_eq = tb.nav + cum_friction
        if bar_idx < self.active_start_idx or self.bench_anchor_adj <= 1e-12:
            bench_eq = self.init_cap
        else:
            bench_ratio = float(self.adj_closes[bar_idx]) / self.bench_anchor_adj
            bench_eq = quantize_decimal(self.init_cap * D(f"{bench_ratio:.10f}"), 6)

        self.equity_curve.append(
            EquityPoint(
                ts_event=bar.ts_event,
                ts_init=bar.ts_init,
                raw_close=bar.close,
                gross_equity=quantize_decimal(gross_eq, 6),
                net_equity=quantize_decimal(tb.nav, 6),
                benchmark_equity=bench_eq,
                cash=quantize_decimal(tb.cash_balance, 6),
                position_qty=self.ledger.position_qty(self.inst.symbol),
                drawdown_pct=quantize_decimal(dd_pct, 6),
                regime=self.evaluation.regimes[bar_idx],
                in_warmup=(bar_idx < self.active_start_idx),
            )
        )
        return tb

    def _queue_order_for_next_open(
        self,
        *,
        side: Side,
        qty: Decimal,
        ts_submitted: int,
        reason: str,
        exit_reason: ExitReason,
        is_entry: bool,
        atr_at_signal: float = 0.0,
        is_manual: bool = False,
        reverse_entry_side: Side | None = None,
        reverse_entry_qty: Decimal = Decimal("0"),
        limit_price: Decimal | None = None,
    ) -> None:
        ord_obj = Order(
            order_id=self._next_order_id(),
            symbol=self.inst.symbol,
            side=side,
            order_type=OrderType.MARKET if limit_price is None else OrderType.LIMIT,
            qty=qty,
            ts_submitted=ts_submitted,
            limit_price=limit_price,
            reason=reason,
            is_manual=is_manual,
        )
        self.orders.append(ord_obj)
        if limit_price is not None:
            self.limit_placed += 1
        self.pending = _PendingOrder(
            order=ord_obj,
            exit_reason=exit_reason,
            is_entry=is_entry,
            atr_at_signal=atr_at_signal,
            reverse_entry_side=reverse_entry_side,
            reverse_entry_qty=reverse_entry_qty,
            limit_price=limit_price,
            wait_bars=0 if is_manual else self.fill_delay_bars,
        )

    def _generate_bar_close_signals(self, bar: Bar, bar_idx: int, tb: TrialBalanceReport) -> None:
        if bar_idx < self.active_start_idx:
            return

        # 1. Manual Replay Intervention
        if bar_idx in self.manual_by_idx:
            mo = self.manual_by_idx[bar_idx][-1]
            pos = self.active_pos
            if mo.flatten and pos is not None:
                self._queue_order_for_next_open(
                    side=Side.SELL if pos.side == Side.BUY else Side.BUY,
                    qty=pos.qty,
                    ts_submitted=bar.ts_init,
                    reason="MANUAL_FLATTEN",
                    exit_reason=ExitReason.MANUAL,
                    is_entry=False,
                    is_manual=True,
                )
                return
            if pos is None and not mo.flatten:
                desired_q = (tb.nav * D(f"{mo.qty_pct:.4f}")) / bar.close
                app_q, _ = self.risk_gate.filter_entry_qty(
                    desired_qty=desired_q,
                    price=bar.close,
                    nav=tb.nav,
                    peak_nav=self.kill_peak_nav,
                    lot_size=self.inst.lot_size,
                    qty_decimals=self.inst.qty_decimals,
                )
                if app_q > Decimal("0"):
                    self._queue_order_for_next_open(
                        side=mo.side,
                        qty=app_q,
                        ts_submitted=bar.ts_init,
                        reason="MANUAL_ENTRY",
                        exit_reason=ExitReason.MANUAL,
                        is_entry=True,
                        atr_at_signal=float(self.evaluation.sizing_atr[bar_idx]),
                        is_manual=True,
                    )
                    return

        if self.pending is not None:
            return

        pos = self.active_pos
        if pos is not None:
            exit_side = Side.SELL if pos.side == Side.BUY else Side.BUY
            if self.effective_risk.flatten_on_kill_switch and self.risk_gate.is_kill_switch_triggered(
                nav=tb.nav, peak_nav=self.kill_peak_nav
            ):
                self._queue_order_for_next_open(
                    side=exit_side,
                    qty=pos.qty,
                    ts_submitted=bar.ts_init,
                    reason=ExitReason.KILL_SWITCH.value,
                    exit_reason=ExitReason.KILL_SWITCH,
                    is_entry=False,
                )
                return

            want_rev_short = (
                pos.side == Side.BUY
                and self.can_short
                and bool(self.evaluation.entry_short[bar_idx])
                and not bool(self.evaluation.entry_long[bar_idx])
            )
            want_rev_long = pos.side == Side.SELL and bool(self.evaluation.entry_long[bar_idx])
            should_signal_exit = (
                (pos.side == Side.BUY and bool(self.evaluation.exit_long[bar_idx]))
                or (pos.side == Side.SELL and bool(self.evaluation.exit_short[bar_idx]))
                or want_rev_short
                or want_rev_long
            )

            max_b = self.strategy.risk_exits.max_bars_held
            bars_in_trade = bar_idx - pos.entry_bar_idx + 1
            if max_b is not None and bars_in_trade >= max_b and not (want_rev_short or want_rev_long):
                self._queue_order_for_next_open(
                    side=exit_side,
                    qty=pos.qty,
                    ts_submitted=bar.ts_init,
                    reason=ExitReason.TIME_STOP.value,
                    exit_reason=ExitReason.TIME_STOP,
                    is_entry=False,
                )
            elif should_signal_exit:
                rev_side: Side | None = (
                    Side.SELL if want_rev_short else (Side.BUY if want_rev_long else None)
                )
                rev_qty = Decimal("0")
                if rev_side is not None:
                    rev_qty = _compute_desired_entry_qty(
                        strategy=self.strategy,
                        instrument=self.inst,
                        cost_profile=self.cost,
                        nav=tb.nav,
                        raw_close=bar.close,
                        adj_close=float(self.adj_closes[bar_idx]),
                        adj_atr=float(self.evaluation.sizing_atr[bar_idx]),
                        recent_trades=self.trades,
                        timeframe=bar.timeframe,
                    )
                self._queue_order_for_next_open(
                    side=exit_side,
                    qty=pos.qty,
                    ts_submitted=bar.ts_init,
                    reason=ExitReason.SIGNAL_EXIT.value,
                    exit_reason=ExitReason.SIGNAL_EXIT,
                    is_entry=False,
                    atr_at_signal=float(self.evaluation.sizing_atr[bar_idx]),
                    reverse_entry_side=rev_side,
                    reverse_entry_qty=rev_qty,
                )
            return

        # after a kill-switch trip, stay flat for `kill_switch_rearm_bars`, then re-arm from
        # the current NAV. None keeps the old behaviour (stopped for the rest of the run).
        rearm = self.effective_risk.kill_switch_rearm_bars
        if self.risk_gate.is_kill_switch_triggered(nav=tb.nav, peak_nav=self.kill_peak_nav):
            if self.kill_tripped_idx is None:
                self.kill_tripped_idx = bar_idx
                self.kill_switch_trips += 1
            if rearm is None or bar_idx - self.kill_tripped_idx < rearm:
                return
            self.kill_peak_nav = tb.nav
            self.kill_tripped_idx = None

        # Flat -> Check post-exit cooldown and consecutive-loss protection pause
        if bar_idx - self.last_exit_bar_idx < self.strategy.risk_exits.cooldown_bars:
            return
        if bar_idx < self.protection_pause_until_idx:
            return

        want_long = bool(self.evaluation.entry_long[bar_idx])
        want_short = self.can_short and bool(self.evaluation.entry_short[bar_idx]) and not want_long
        if not (want_long or want_short):
            return

        side = Side.BUY if want_long else Side.SELL
        desired_qty = _compute_desired_entry_qty(
            strategy=self.strategy,
            instrument=self.inst,
            cost_profile=self.cost,
            nav=tb.nav,
            raw_close=bar.close,
            adj_close=float(self.adj_closes[bar_idx]),
            adj_atr=float(self.evaluation.sizing_atr[bar_idx]),
            recent_trades=self.trades,
            timeframe=bar.timeframe,
        )
        approved_qty, gate_reason = self.risk_gate.filter_entry_qty(
            desired_qty=desired_qty,
            price=bar.close,
            nav=tb.nav,
            peak_nav=self.kill_peak_nav,
            lot_size=self.inst.lot_size,
            qty_decimals=self.inst.qty_decimals,
        )
        if approved_qty > Decimal("0") and gate_reason == "OK":
            ex = self.strategy.execution
            limit_px = (
                passive_limit_price(
                    side=side,
                    ref_price=bar.close,
                    offset_bps=D(f"{ex.limit_offset_bps:.4f}"),
                    tick=self._entry_tick(bar.close),
                )
                if ex.entry_order == "LIMIT"
                else None
            )
            self._queue_order_for_next_open(
                side=side,
                qty=approved_qty,
                ts_submitted=bar.ts_init,
                reason="SIGNAL_ENTRY",
                exit_reason=ExitReason.SIGNAL_EXIT,
                is_entry=True,
                atr_at_signal=float(self.evaluation.sizing_atr[bar_idx]),
                limit_price=limit_px,
            )

    def run(self, paper_active: Callable[[int, int], bool] | None = None) -> BacktestResult:
        for i, bar in enumerate(self.window_bars):
            prev_close = self.window_bars[i - 1].close if i > 0 else None
            self._apply_corporate_actions(bar)
            lock_state: LimitLockSide = (
                is_tw_price_limit_locked(
                    bar, prev_close=prev_close, limit_pct=self.cost.daily_price_limit_pct
                )
                if self.inst.market == MarketType.TW_EQUITY
                else "NONE"
            )
            self._book_pre_open_funding(bar)
            enabled = paper_active is None or paper_active(bar.ts_event, bar.ts_init)
            # A pause between sessions can cancel a pending order even without intervening candles.
            if paper_active and self.pending and not paper_active(
                self.pending.order.ts_submitted, bar.ts_event
            ):
                self.pending = None
            if enabled:
                self._execute_open_pending(bar, i, lock_state)
                self._check_intrabar_exits(bar, i, lock_state)
            else:
                self.pending = None
            self._update_excursions_and_funding(bar, i)
            self._accrue_cash_interest(i)
            tb = self._record_bar_close(bar, i)
            # Paper sessions expose the last decision before a future open is available.
            if enabled and (paper_active is not None or i < len(self.window_bars) - 1):
                self._generate_bar_close_signals(bar, i, tb)

        final_tb = self.ledger.verify_trial_balance({self.inst.symbol: self.window_bars[-1].close})
        return BacktestResult(
            run_id=self.run_id,
            symbol=self.inst.symbol,
            market=self.inst.market,
            timeframe=self.window_bars[0].timeframe,
            currency=self.inst.quote_currency,
            initial_capital=self.init_cap,
            cost_basis=self.basis,
            strategy_id=self.strategy.strategy_id,
            strategy_name=self.strategy.name,
            strategy_hash=self.strategy.config_hash(),
            warmup_bars=self.strategy.warmup_bars,
            active_start_index=self.active_start_idx,
            bars=tuple(self.window_bars),
            evaluation=self.evaluation,
            orders=tuple(self.orders),
            fills=tuple(self.fills),
            trades=tuple(self.trades),
            equity_curve=tuple(self.equity_curve),
            journal_entries=self.ledger.entries,
            trial_balance=final_tb,
            intrabar_resolution="INTRABAR_1M" if self.intrabar_bars else "PESSIMISTIC",
            intrabar_resolved_bars=self.intrabar_resolved,
            funding_coverage_pct=(
                funding_coverage(self.window_bars[self.active_start_idx :])
                if self.inst.market == MarketType.CRYPTO_PERP
                else None
            ),
            cash_yield_rate=float(self.cost.cash_yield_rate),
            cash_interest_total=self.cash_interest_total,
            entry_order=self.strategy.execution.entry_order,
            limit_entries_placed=self.limit_placed,
            limit_entries_unfilled=self.limit_unfilled,
            kill_switch_trips=self.kill_switch_trips,
            pending_order=self.pending.order if paper_active and self.pending else None,
        )


def exposure_summary(result: "BacktestResult") -> dict[str, float]:
    """倉位實際用了多少資金。time_in_market＝有倉的根數比例；
    avg_exposure＝有倉時 |持倉市值| ÷ 淨值 的平均（1.0 = 全額、0.3 = 只下三成）。"""
    pts = [p for p in result.equity_curve if not p.in_warmup]
    if not pts:
        return {"time_in_market": 0.0, "avg_exposure": 0.0, "max_exposure": 0.0}
    held = [
        abs(float(p.position_qty) * float(p.raw_close)) / float(p.net_equity)
        for p in pts
        if p.position_qty != 0 and p.net_equity > 0
    ]
    return {
        "time_in_market": len(held) / len(pts),
        "avg_exposure": (sum(held) / len(held)) if held else 0.0,
        "max_exposure": max(held) if held else 0.0,
    }


def run_backtest(
    bars: Sequence[Bar],
    strategy: StrategyConfig,
    *,
    instrument: Instrument | None = None,
    actions: Sequence[CorporateAction] = (),
    cost_profile: CostProfile | None = None,
    risk_config: RiskConfig | None = None,
    initial_capital: Decimal | None = None,
    cost_basis: CostBasisMethod | None = None,
    start_ts: int | None = None,
    end_ts: int | None = None,
    manual_orders: Sequence[ManualOrderInstruction] = (),
    allow_equity_short: bool = False,
    run_id: str | None = None,
    intrabar_bars: Mapping[int, Sequence[Bar]] | None = None,
    fill_delay_bars: int = 0,
    paper_active: Callable[[int, int], bool] | None = None,
) -> BacktestResult:
    """Execute a strict bitemporal event-driven backtest backed by CPA double-entry accounting."""
    if not bars:
        raise ValueError("Cannot run backtest on empty bars sequence")

    window_bars = [b for b in bars if (end_ts is None or b.ts_event <= end_ts)]
    if not window_bars:
        raise ValueError("No bars remain within specified end_ts range")

    first_bar = window_bars[0]
    inst = instrument or Instrument.for_symbol(first_bar.symbol, MarketType.US_EQUITY)
    cost = cost_profile or CostProfile.for_market(inst.market, is_etf=inst.is_etf)
    effective_risk = risk_config or RiskConfig(max_leverage=cost.max_leverage)
    default_cap = D("1000000") if inst.market == MarketType.TW_EQUITY else D("100000")
    init_cap = D(initial_capital) if initial_capital is not None else default_cap
    basis = cost_basis or (
        CostBasisMethod.MOVING_WEIGHTED_AVG if inst.market == MarketType.TW_EQUITY else CostBasisMethod.FIFO
    )

    runner = _BacktestRunner(
        window_bars=window_bars,
        strategy=strategy,
        inst=inst,
        actions=actions,
        cost=cost,
        effective_risk=effective_risk,
        init_cap=init_cap,
        basis=basis,
        start_ts=start_ts,
        manual_orders=manual_orders,
        allow_equity_short=allow_equity_short,
        run_id=run_id,
        intrabar_bars=intrabar_bars,
        fill_delay_bars=fill_delay_bars,
    )
    return runner.run(paper_active)
