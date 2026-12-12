"""Institutional microstructure fill, Almgren-Chriss slippage, fee, tax, and price-limit rules."""

import math
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, Decimal
from typing import Literal

from trad.domain.models import Bar, CostProfile
from trad.domain.types import (
    D,
    MarketType,
    Side,
    SlippageModelType,
    quantize_decimal,
)

LimitLockSide = Literal["NONE", "LIMIT_UP", "LIMIT_DOWN"]


def is_tw_price_limit_locked(
    bar: Bar,
    *,
    prev_close: Decimal | None,
    limit_pct: Decimal | None,
) -> LimitLockSide:
    """Detect Taiwan Stock Exchange +/-10% locked limit-up or limit-down bars (four-price flat lock)."""
    if prev_close is None or prev_close <= Decimal("0") or limit_pct is None or limit_pct <= Decimal("0"):
        return "NONE"
    is_flat_four_price = bar.open == bar.high == bar.low == bar.close
    if not is_flat_four_price:
        return "NONE"
    # Allow 0.5% tick-size discretization tolerance below exact 10% limit
    threshold = limit_pct - D("0.005")
    up_trigger = prev_close * (Decimal("1") + threshold)
    dn_trigger = prev_close * (Decimal("1") - threshold)
    if bar.close >= up_trigger:
        return "LIMIT_UP"
    if bar.close <= dn_trigger:
        return "LIMIT_DOWN"
    return "NONE"


# TWSE / TPEx tick ladder (升降單位). Stocks and ETFs use different ladders.
_TW_STOCK_TICKS: tuple[tuple[Decimal, Decimal], ...] = (
    (Decimal("10"), Decimal("0.01")),
    (Decimal("50"), Decimal("0.05")),
    (Decimal("100"), Decimal("0.1")),
    (Decimal("500"), Decimal("0.5")),
    (Decimal("1000"), Decimal("1")),
)
_TW_STOCK_TOP_TICK = Decimal("5")
_TW_ETF_TICKS: tuple[tuple[Decimal, Decimal], ...] = ((Decimal("50"), Decimal("0.01")),)
_TW_ETF_TOP_TICK = Decimal("0.05")


def tick_size(market: MarketType, price: Decimal, *, price_decimals: int, is_etf: bool = False) -> Decimal:
    """Minimum price increment at ``price``."""
    if market == MarketType.TW_EQUITY:
        ladder, top = (_TW_ETF_TICKS, _TW_ETF_TOP_TICK) if is_etf else (_TW_STOCK_TICKS, _TW_STOCK_TOP_TICK)
        for upper, tick in ladder:
            if price < upper:
                return tick
        return top
    if market == MarketType.US_EQUITY:
        # Reg NMS Rule 612: $0.01 at or above $1, $0.0001 below.
        return Decimal("0.01") if price >= Decimal("1") else Decimal("0.0001")
    if market in (MarketType.CRYPTO_SPOT, MarketType.CRYPTO_PERP):
        # 加密幣的跳動單位看「當下這個價格」，不看整批資料的最後一根（未來價格不能改寫過去成交）
        d = _crypto_decimals(price)
        return Decimal(1) if d <= 0 else Decimal(f"1e-{d}")
    return Decimal(1) if price_decimals <= 0 else Decimal(f"1e-{price_decimals}")


def _crypto_decimals(price: Decimal) -> int:
    """依報價量級設定小數精度。"""
    p = abs(price)
    if p >= Decimal("10"):
        return 2
    if p >= Decimal("0.1"):
        return 4
    if p >= Decimal("0.001"):
        return 6
    return 8


def round_to_tick(price: Decimal, tick: Decimal, *, side: Side) -> Decimal:
    """Round against the trader: buys up, sells down."""
    steps = (price / tick).to_integral_value(rounding=ROUND_CEILING if side == Side.BUY else ROUND_FLOOR)
    return (steps * tick).normalize() if steps > 0 else tick


def passive_limit_price(*, side: Side, ref_price: Decimal, offset_bps: Decimal, tick: Decimal) -> Decimal:
    """post-only entry price ``offset_bps`` from ``ref_price`` on the passive side.

    Snapped to the tick away from the market (buys down, sells up) so it can rest on the book.
    The backtest and the bots both use this, so they quote the same price.
    """
    off = offset_bps / D("10000")
    raw = ref_price * (Decimal("1") - off) if side == Side.BUY else ref_price * (Decimal("1") + off)
    steps = (raw / tick).to_integral_value(rounding=ROUND_FLOOR if side == Side.BUY else ROUND_CEILING)
    return steps * tick if steps > 0 else tick


def compute_fill_price_and_slippage(
    *,
    side: Side,
    qty: Decimal,
    decision_price: Decimal,
    bar: Bar,
    cost_profile: CostProfile,
    price_decimals: int,
    is_etf: bool = False,
) -> tuple[Decimal, Decimal]:
    """Compute realistic adverse fill price and total explicit slippage cost in quote currency.

    Participation above ``max_volume_participation`` is not free: fixed/spread models assume the
    order is small relative to the bar, so beyond the cap square-root impact is added.
    Participation is not clipped at 100%: an order larger than the bar's volume pays for it.
    """
    base_bps = cost_profile.slippage_bps / D("10000")
    dp_f = max(1e-9, float(decision_price))
    sigma_bar = max(0.0015, float(bar.high - bar.low) / dp_f)
    vol_f = float(bar.volume)
    participation = float(qty) / vol_f if vol_f > 0.0 else 0.25
    impact = D(f"{float(cost_profile.impact_eta) * sigma_bar * math.sqrt(max(0.0, participation)):.10f}")
    over_cap = vol_f > 0.0 and participation > float(cost_profile.max_volume_participation)
    excess_impact = impact if over_cap else Decimal("0")
    if cost_profile.slippage_model == SlippageModelType.FIXED_BPS:
        slip_rate = base_bps + excess_impact
    elif cost_profile.slippage_model == SlippageModelType.SPREAD_PCT:
        slip_rate = base_bps + (cost_profile.spread_bps / D("20000")) + excess_impact
    else:
        # Almgren-Chriss square-root market impact: base_bps + eta * sigma_bar * sqrt(qty / bar_vol)
        slip_rate = base_bps + impact

    if side == Side.BUY:
        raw_fill = decision_price * (Decimal("1") + slip_rate)
    else:
        raw_fill = decision_price * max(Decimal("0.0001"), Decimal("1") - slip_rate)

    tick = tick_size(cost_profile.market, raw_fill, price_decimals=price_decimals, is_etf=is_etf)
    fill_price = round_to_tick(raw_fill, tick, side=side)
    slippage_cost = quantize_decimal(abs(fill_price - decision_price) * qty, 8)
    return fill_price, slippage_cost


def compute_commission_and_tax(
    *,
    side: Side,
    qty: Decimal,
    fill_price: Decimal,
    cost_profile: CostProfile,
    is_maker: bool = False,
) -> tuple[Decimal, Decimal]:
    """Compute market-accurate brokerage commission and transaction/regulatory tax in Decimal."""
    notional = qty * fill_price
    if notional <= Decimal("0"):
        return Decimal("0"), Decimal("0")

    if cost_profile.market == MarketType.TW_EQUITY:
        # Taiwan brokerage convention: floor commission & sell tax to integer TWD, with 20 TWD min fee
        raw_comm = notional * cost_profile.commission_rate * cost_profile.commission_discount
        floored_comm = raw_comm.to_integral_value(rounding=ROUND_DOWN)
        if cost_profile.commission_rate > Decimal("0") or cost_profile.min_commission > Decimal("0"):
            comm = max(cost_profile.min_commission, floored_comm)
        else:
            comm = Decimal("0")
        tax = (
            (notional * cost_profile.sell_tax_rate).to_integral_value(rounding=ROUND_DOWN)
            if side == Side.SELL
            else Decimal("0")
        )
        return comm, tax

    if cost_profile.market == MarketType.US_EQUITY:
        raw_comm = qty * cost_profile.per_share_commission + notional * cost_profile.commission_rate
        if raw_comm > Decimal("0") or cost_profile.min_commission > Decimal("0"):
            comm = quantize_decimal(max(cost_profile.min_commission, raw_comm), 4)
        else:
            comm = Decimal("0")
        tax = (
            quantize_decimal(notional * cost_profile.sell_tax_rate, 4)
            if side == Side.SELL
            else Decimal("0")
        )
        return comm, tax

    # CRYPTO_SPOT or CRYPTO_PERP
    fee_rate = cost_profile.maker_fee_rate if is_maker else cost_profile.taker_fee_rate
    comm = quantize_decimal(notional * fee_rate, 8)
    return comm, Decimal("0")
