import dataclasses
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal
from typing import Literal

from trad.domain.types import D

_ONE = Decimal("1")
_ZERO = Decimal("0")


@dataclass(frozen=True)
class LeverageTier:
    """一級風險限額。max_notional=None 代表最後一級沒有上限。"""

    max_notional: Decimal | None
    max_leverage: Decimal
    mmr: Decimal


def _tier_index(tiers: Sequence[LeverageTier], notional: Decimal) -> int:
    if not tiers:
        raise ValueError("empty leverage tier table")
    n = abs(D(notional))
    for i, t in enumerate(tiers):
        if t.max_notional is None or n <= t.max_notional:
            return i
    return len(tiers) - 1


def tier_for(tiers: Sequence[LeverageTier], notional: Decimal) -> LeverageTier:
    return tiers[_tier_index(tiers, notional)]


def max_leverage_for_notional(tiers: Sequence[LeverageTier], notional: Decimal) -> Decimal:
    """這個名目價值最多能開幾倍（部位越大，交易所自動降的上限）。"""
    return tier_for(tiers, notional).max_leverage


def _deduction(tiers: Sequence[LeverageTier], idx: int) -> Decimal:
    ded = _ZERO
    for j in range(idx):
        cap = tiers[j].max_notional
        if cap is None:
            break
        ded += cap * (tiers[j + 1].mmr - tiers[j].mmr)
    return ded


def maintenance_margin(tiers: Sequence[LeverageTier], notional: Decimal) -> Decimal:
    n = abs(D(notional))
    idx = _tier_index(tiers, n)
    return n * tiers[idx].mmr - _deduction(tiers, idx)


def isolated_liquidation_price(
    *,
    side: Literal["LONG", "SHORT"],
    entry: Decimal,
    qty: Decimal,
    leverage: Decimal,
    tiers: Sequence[LeverageTier],
    fee_rate: Decimal = _ZERO,
    margin: Decimal | None = None,
) -> Decimal:
    """逐倉 USDT 本位強平價（fee_rate=0 即幣安官方公式；給 fee_rate 會略保守）。

    margin：倉位實際保證金（回測傳「初始保證金＋已收付資金費」）；沒給就用 entry×qty/leverage。

    多：margin + q(P−E) = qP·mmr − ded + qP·fee → P = (qE − margin − ded) / (q(1 − mmr − fee))
    空：margin + q(E−P) = qP·mmr − ded + qP·fee → P = (qE + margin + ded) / (q(1 + mmr + fee))
    維持率依「強平時的名目價值」所在級距，迭代到級距穩定。
    """
    e, q, lev, f = D(entry), abs(D(qty)), D(leverage), D(fee_rate)
    if e <= _ZERO or q <= _ZERO or lev <= _ZERO:
        raise ValueError("entry, qty and leverage must be positive")
    margin_ = e * q / lev if margin is None else D(margin)
    idx = _tier_index(tiers, e * q)
    price = e
    for _ in range(6):
        mmr, ded = tiers[idx].mmr, _deduction(tiers, idx)
        if side == "LONG":
            price = (q * e - margin_ - ded) / (q * (_ONE - mmr - f))
        else:
            price = (q * e + margin_ + ded) / (q * (_ONE + mmr + f))
        price = max(price, _ZERO)
        new_idx = _tier_index(tiers, price * q)
        if new_idx == idx:
            break
        idx = new_idx
    return price


def floor_mmr(tiers: Sequence[LeverageTier], floor: Decimal) -> tuple[LeverageTier, ...]:
    """維持率不低於 floor。回測拿 BTC 分級表套在所有幣上，山寨幣第一級維持率通常更高，

    所以用成本設定的維持率當下限（比官方 BTC 表保守，揭露）。速算扣除額照新維持率重算。
    """
    f = D(floor)
    return tuple(dataclasses.replace(t, mmr=max(t.mmr, f)) for t in tiers)


def safe_leverage_for_stop(
    *,
    stop_distance: Decimal,
    tiers: Sequence[LeverageTier],
    notional: Decimal,
    fee_rate: Decimal,
    user_cap: Decimal,
) -> Decimal:
    """強平距離 ≥ 2 × 停損距離。回傳整數倍數，至少 1、至多 min(分級上限, 使用者上限)。

    由多單強平距離 d = 1 − (1 − 1/L)/(1 − mmr − fee) ≥ 2s 推得 L ≤ 1 / (1 − (1 − 2s)(1 − mmr − fee))。
    """
    s = D(stop_distance)
    tier = tier_for(tiers, notional)
    keep = (_ONE - 2 * s) * (_ONE - tier.mmr - D(fee_rate))
    denom = _ONE - keep
    raw = _ONE / denom if denom > _ZERO else tier.max_leverage
    lev = min(raw, tier.max_leverage, D(user_cap)).to_integral_value(rounding=ROUND_FLOOR)
    return max(lev, _ONE)


def _t(rows: Sequence[tuple[str | None, str, str]]) -> tuple[LeverageTier, ...]:
    return tuple(
        LeverageTier(max_notional=None if cap is None else D(cap), max_leverage=D(lev), mmr=D(mmr))
        for cap, lev, mmr in rows
    )


BTC_TIERS = _t(
    [
        ("300000", "150", "0.004"),
        ("800000", "100", "0.005"),
        ("3000000", "75", "0.0065"),
        ("12000000", "50", "0.01"),
        ("70000000", "25", "0.02"),
        ("100000000", "20", "0.025"),
        ("230000000", "10", "0.05"),
        ("480000000", "5", "0.10"),
        ("600000000", "4", "0.125"),
        ("800000000", "3", "0.15"),
        (None, "2", "0.25"),
    ]
)
