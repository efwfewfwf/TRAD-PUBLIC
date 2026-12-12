"""Pure domain entities and value objects for multi-market execution and accounting."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from trad.domain.types import (
    D,
    ExitReason,
    MarketType,
    OrderStatus,
    OrderType,
    RegimeState,
    Side,
    SlippageModelType,
)

InstrumentStatus = Literal["ACTIVE", "DELISTED", "HALTED"]
CorporateActionType = Literal["DIVIDEND", "SPLIT"]
MarginMode = Literal["ISOLATED", "CROSS"]
LeverageMode = Literal["RISK_UNIT_R", "TARGET_LEVERAGE"]
# 逐倉保證金用多少倍掛。MAX＝照最大槓桿（保證金最少、最容易強平）；
# MIN_NEEDED＝交易所槓桿設成「剛好夠用」的整數倍（部位 ÷ 淨值無條件進位，至少 1）。
IsolatedLeverage = Literal["MAX", "MIN_NEEDED"]


def tiered_maintenance_margin_rate(notional: Decimal) -> Decimal:
    """Tiered perpetual maintenance margin rate scaling with position notional."""
    abs_notional = abs(notional)
    if abs_notional <= Decimal("50000"):
        return Decimal("0.004")
    if abs_notional <= Decimal("250000"):
        return Decimal("0.005")
    if abs_notional <= Decimal("1000000"):
        return Decimal("0.010")
    return Decimal("0.025")


@dataclass(frozen=True)
class Instrument:
    symbol: str
    market: MarketType
    quote_currency: str
    lot_size: Decimal
    price_decimals: int
    qty_decimals: int
    annual_periods: int
    is_etf: bool = False
    status: InstrumentStatus = "ACTIVE"

    def __post_init__(self) -> None:
        if not self.symbol.strip():
            raise ValueError("symbol cannot be empty")
        if self.lot_size <= Decimal("0"):
            raise ValueError("lot_size must be positive")
        if self.annual_periods <= 0:
            raise ValueError("annual_periods must be positive")

    @classmethod
    def for_symbol(
        cls,
        symbol: str,
        market: MarketType,
        *,
        is_etf: bool | None = None,
        odd_lot: bool = False,
        status: InstrumentStatus = "ACTIVE",
    ) -> "Instrument":
        clean = symbol.strip().upper()
        if market == MarketType.TW_EQUITY:
            base_code = clean.split(".")[0]
            inferred_etf = base_code.startswith("00") if is_etf is None else is_etf
            return cls(
                symbol=clean,
                market=market,
                quote_currency="TWD",
                lot_size=D("1") if odd_lot else D("1000"),
                price_decimals=2,
                qty_decimals=0,
                annual_periods=252,
                is_etf=inferred_etf,
                status=status,
            )
        if market == MarketType.US_EQUITY:
            return cls(
                symbol=clean,
                market=market,
                quote_currency="USD",
                lot_size=D("0.0001") if odd_lot else D("1"),
                price_decimals=4,
                qty_decimals=4 if odd_lot else 0,
                annual_periods=252,
                is_etf=bool(is_etf),
                status=status,
            )
        # CRYPTO_SPOT or CRYPTO_PERP
        quote = clean.split("/")[1] if "/" in clean else "USDT"
        return cls(
            symbol=clean,
            market=market,
            quote_currency=quote,
            lot_size=D("0.00000001"),
            price_decimals=6,
            qty_decimals=8,
            annual_periods=365,
            is_etf=False,
            status=status,
        )


@dataclass(frozen=True)
class Bar:
    symbol: str
    timeframe: str
    ts_event: int
    ts_init: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    adj_factor: Decimal = Decimal("1")
    is_halted: bool = False
    funding_rate: Decimal | None = None
    funding_open_unit: Decimal | None = None
    funding_later_unit: Decimal = Decimal("0")
    # 永續標記價高低點（幣安強平看標記價、停損看成交價）；None＝沒有資料，強平照成交價判斷
    mark_high: Decimal | None = None
    mark_low: Decimal | None = None

    def __post_init__(self) -> None:
        if self.ts_init <= self.ts_event:
            raise ValueError(
                f"Bitemporal violation: ts_init ({self.ts_init}) must be > ts_event ({self.ts_event})"
            )
        for field_name, val in (
            ("open", self.open),
            ("high", self.high),
            ("low", self.low),
            ("close", self.close),
        ):
            if type(val) is not Decimal or val <= Decimal("0"):
                raise ValueError(f"Bar {field_name} must be a positive Decimal, got {val!r}")
        if self.high < max(self.open, self.close, self.low) or self.low > min(
            self.open, self.close, self.high
        ):
            raise ValueError(
                f"OHLC invariant violated: O={self.open}, H={self.high}, L={self.low}, C={self.close}"
            )
        if type(self.volume) is not Decimal or self.volume < Decimal("0"):
            raise ValueError(f"Bar volume must be non-negative Decimal, got {self.volume!r}")
        if type(self.adj_factor) is not Decimal or self.adj_factor <= Decimal("0"):
            raise ValueError("adj_factor must be positive Decimal")
        for name, mv in (("mark_high", self.mark_high), ("mark_low", self.mark_low)):
            if mv is not None and (type(mv) is not Decimal or mv <= Decimal("0")):
                raise ValueError(f"Bar {name} must be a positive Decimal or None, got {mv!r}")
        if self.mark_high is not None and self.mark_low is not None and self.mark_low > self.mark_high:
            raise ValueError(f"mark_low {self.mark_low} > mark_high {self.mark_high}")


@dataclass(frozen=True)
class CorporateAction:
    symbol: str
    ex_ts: int
    action_type: CorporateActionType
    cash_dividend: Decimal = Decimal("0")
    split_ratio: Decimal = Decimal("1")

    def __post_init__(self) -> None:
        if self.action_type == "DIVIDEND" and self.cash_dividend < Decimal("0"):
            raise ValueError("cash_dividend cannot be negative")
        if self.action_type == "SPLIT" and self.split_ratio <= Decimal("0"):
            raise ValueError("split_ratio must be positive")


@dataclass(frozen=True)
class CostProfile:
    market: MarketType
    commission_rate: Decimal = Decimal("0")
    commission_discount: Decimal = Decimal("1")
    per_share_commission: Decimal = Decimal("0")
    min_commission: Decimal = Decimal("0")
    sell_tax_rate: Decimal = Decimal("0")
    maker_fee_rate: Decimal = Decimal("0")
    taker_fee_rate: Decimal = Decimal("0")
    slippage_model: SlippageModelType = SlippageModelType.FIXED_BPS
    slippage_bps: Decimal = Decimal("5")
    spread_bps: Decimal = Decimal("4")
    impact_eta: Decimal = Decimal("0.10")
    max_volume_participation: Decimal = Decimal("0.05")
    daily_price_limit_pct: Decimal | None = None
    maintenance_margin_rate: Decimal = Decimal("0.005")
    max_leverage: Decimal = Decimal("1")
    annual_borrow_rate: Decimal = Decimal("0.03")
    margin_mode: MarginMode = "ISOLATED"
    leverage_mode: LeverageMode = "RISK_UNIT_R"
    isolated_leverage: IsolatedLeverage = "MAX"
    liquidation_fee_rate: Decimal = Decimal("0.005")
    # annual interest on idle cash, and the risk-free rate Sharpe is measured against.
    # Defaults sit below what a retail account could get in Dec 2026 without lock-up
    # (TW 1-month time deposit ~1.2%, US 3-month T-bill ~4.2%); exchange spot USDT earns nothing
    # unless lent out, so crypto stays at 0. A constant rate over old data is an approximation.
    cash_yield_rate: Decimal = Decimal("0")

    @classmethod
    def for_market(
        cls,
        market: MarketType,
        *,
        is_etf: bool = False,
        day_trade: bool = False,
    ) -> "CostProfile":
        if market == MarketType.TW_EQUITY:
            if is_etf:
                tax = D("0.001")
            elif day_trade:
                tax = D("0.0015")
            else:
                tax = D("0.003")
            return cls(
                market=market,
                commission_rate=D("0.001425"),
                commission_discount=D("0.6"),
                min_commission=D("20"),
                sell_tax_rate=tax,
                slippage_model=SlippageModelType.FIXED_BPS,
                slippage_bps=D("5"),
                daily_price_limit_pct=D("0.10"),
                max_leverage=D("1"),
                cash_yield_rate=D("0.010"),
            )
        if market == MarketType.US_EQUITY:
            return cls(
                market=market,
                per_share_commission=D("0.005"),
                min_commission=D("1.00"),
                sell_tax_rate=D("0.0000278"),
                slippage_model=SlippageModelType.FIXED_BPS,
                slippage_bps=D("3"),
                daily_price_limit_pct=None,
                max_leverage=D("1"),
                cash_yield_rate=D("0.035"),
            )
        if market == MarketType.CRYPTO_SPOT:
            # VIP0 spot fees on Binance / OKX / Bybit are ~0.08-0.10%; default to the honest upper
            # bound so backtests never assume a discount the user may not have.
            return cls(
                market=market,
                maker_fee_rate=D("0.001"),
                taker_fee_rate=D("0.001"),
                slippage_model=SlippageModelType.SQRT_VOLUME_IMPACT,
                slippage_bps=D("5"),
                impact_eta=D("0.10"),
                max_leverage=D("1"),
            )
        # CRYPTO_PERP
        return cls(
            market=market,
            maker_fee_rate=D("0.0002"),
            taker_fee_rate=D("0.0005"),
            slippage_model=SlippageModelType.SQRT_VOLUME_IMPACT,
            slippage_bps=D("4"),
            impact_eta=D("0.10"),
            maintenance_margin_rate=D("0.005"),
            max_leverage=D("3"),
            isolated_leverage="MIN_NEEDED",
        )


@dataclass(frozen=True)
class Order:
    order_id: str
    symbol: str
    side: Side
    order_type: OrderType
    qty: Decimal
    ts_submitted: int
    status: OrderStatus = OrderStatus.PENDING
    limit_price: Decimal | None = None
    stop_price: Decimal | None = None
    reason: str = ""
    is_manual: bool = False


@dataclass(frozen=True)
class Fill:
    fill_id: str
    order_id: str
    symbol: str
    side: Side
    qty: Decimal
    decision_price: Decimal
    fill_price: Decimal
    commission: Decimal
    tax: Decimal
    slippage_cost: Decimal
    ts_filled: int
    reason: str = ""
    is_manual: bool = False


@dataclass(frozen=True)
class RoundTripTrade:
    trade_id: str
    symbol: str
    side: Side
    qty: Decimal
    entry_ts: int
    exit_ts: int
    entry_price: Decimal
    exit_price: Decimal
    gross_pnl: Decimal
    net_pnl: Decimal
    commission: Decimal
    tax: Decimal
    slippage_cost: Decimal
    funding_pnl: Decimal
    mae_pct: Decimal
    mfe_pct: Decimal
    r_multiple: Decimal
    bars_held: int
    entry_regime: RegimeState
    exit_reason: ExitReason
    is_manual: bool = False
    entry_leverage: Decimal = Decimal("1")
    initial_margin: Decimal = Decimal("0")
