"""Pre-trade risk gate and portfolio drawdown Kill Switch (independent of strategy logic)."""

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

from trad.domain.types import D


@dataclass(frozen=True)
class RiskConfig:
    max_position_pct: Decimal = Decimal("0.95")
    max_leverage: Decimal = Decimal("1.0")
    # 預設回撤門檻為 100%，可由呼叫端設定。
    max_drawdown_kill_switch_pct: Decimal = Decimal("1")
    flatten_on_kill_switch: bool = True
    # 熔斷後空手幾根再從當下淨值重新計算回撤；None = 熔斷後整段不再進場。
    kill_switch_rearm_bars: int | None = None


class PreTradeRiskGate:
    """Enforces position caps, leverage ceilings, lot rounding, and Kill Switch breakers."""

    def __init__(self, config: RiskConfig | None = None) -> None:
        self.config = config or RiskConfig()

    def current_drawdown_pct(self, *, nav: Decimal, peak_nav: Decimal) -> Decimal:
        if peak_nav <= Decimal("0") or nav >= peak_nav:
            return Decimal("0")
        return (peak_nav - nav) / peak_nav

    def is_kill_switch_triggered(self, *, nav: Decimal, peak_nav: Decimal) -> bool:
        dd = self.current_drawdown_pct(nav=D(nav), peak_nav=D(peak_nav))
        return dd >= self.config.max_drawdown_kill_switch_pct

    def round_to_lot(self, qty: Decimal, *, lot_size: Decimal, qty_decimals: int) -> Decimal:
        if qty <= Decimal("0") or lot_size <= Decimal("0"):
            return Decimal("0")
        lots = (qty / lot_size).to_integral_value(rounding=ROUND_DOWN)
        rounded = lots * lot_size
        quantum = Decimal(1) if qty_decimals == 0 else Decimal(f"1e-{qty_decimals}")
        return rounded.quantize(quantum, rounding=ROUND_DOWN)

    def filter_entry_qty(
        self,
        *,
        desired_qty: Decimal,
        price: Decimal,
        nav: Decimal,
        peak_nav: Decimal,
        lot_size: Decimal,
        qty_decimals: int,
    ) -> tuple[Decimal, str]:
        if desired_qty <= Decimal("0") or price <= Decimal("0") or nav <= Decimal("0"):
            return Decimal("0"), "ZERO_OR_NEGATIVE_INPUT"

        if self.is_kill_switch_triggered(nav=nav, peak_nav=peak_nav):
            return Decimal("0"), "KILL_SWITCH_MAX_DRAWDOWN"

        effective_cap_pct = self.config.max_position_pct * self.config.max_leverage
        max_notional = nav * effective_cap_pct
        max_qty_allowed = max_notional / price
        capped = min(D(desired_qty), max_qty_allowed)
        final_qty = self.round_to_lot(capped, lot_size=lot_size, qty_decimals=qty_decimals)
        if final_qty <= Decimal("0"):
            return Decimal("0"), "BELOW_MINIMUM_LOT_SIZE"
        return final_qty, "OK"
