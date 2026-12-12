"""Strict Decimal primitives and domain enumerations (zero framework dependencies)."""

from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from enum import StrEnum

_TIMEFRAME_UNITS_MS: dict[str, int] = {
    "m": 60_000,
    "h": 3_600_000,
    "d": 86_400_000,
    "w": 604_800_000,
}


def D(value: Decimal | int | str) -> Decimal:
    """Convert int/str/Decimal into a finite Decimal while strictly rejecting float and bool."""
    if type(value) is bool:
        raise TypeError("bool is forbidden in financial Decimal fields")
    if type(value) is float:
        raise TypeError("float is forbidden in financial Decimal fields; pass str, int, or Decimal")
    if isinstance(value, Decimal):
        result = value
    elif type(value) in (int, str):
        try:
            result = Decimal(value)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid Decimal literal: {value!r}") from exc
    else:
        raise TypeError(f"Unsupported type for Decimal conversion: {type(value).__name__}")
    if not result.is_finite():
        raise ValueError(f"Non-finite Decimal is forbidden: {value!r}")
    return result


def quantize_decimal(
    value: Decimal,
    decimals: int = 8,
    rounding: str = ROUND_HALF_EVEN,
) -> Decimal:
    """Quantize a Decimal to a fixed number of fractional digits."""
    if decimals < 0:
        raise ValueError("decimals must be >= 0")
    quantum = Decimal(1) if decimals == 0 else Decimal(f"1e-{decimals}")
    return value.quantize(quantum, rounding=rounding)


def timeframe_to_ms(timeframe: str) -> int:
    """Parse canonical timeframe strings (e.g., '1m', '15m', '1h', '4h', '1d', '1w') to milliseconds."""
    tf = timeframe.strip().lower()
    if len(tf) < 2:
        raise ValueError(f"Invalid timeframe: {timeframe!r}")
    unit = tf[-1]
    if unit not in _TIMEFRAME_UNITS_MS:
        raise ValueError(f"Unsupported timeframe unit in {timeframe!r}")
    try:
        count = int(tf[:-1])
    except ValueError as exc:
        raise ValueError(f"Invalid timeframe multiplier in {timeframe!r}") from exc
    if count <= 0:
        raise ValueError(f"Timeframe multiplier must be positive in {timeframe!r}")
    return count * _TIMEFRAME_UNITS_MS[unit]


class MarketType(StrEnum):
    TW_EQUITY = "TW_EQUITY"
    US_EQUITY = "US_EQUITY"
    CRYPTO_SPOT = "CRYPTO_SPOT"
    CRYPTO_PERP = "CRYPTO_PERP"


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(StrEnum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP = "STOP"


class OrderStatus(StrEnum):
    PENDING = "PENDING"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


class CostBasisMethod(StrEnum):
    FIFO = "FIFO"
    MOVING_WEIGHTED_AVG = "MOVING_WEIGHTED_AVG"


class SlippageModelType(StrEnum):
    FIXED_BPS = "FIXED_BPS"
    SPREAD_PCT = "SPREAD_PCT"
    SQRT_VOLUME_IMPACT = "SQRT_VOLUME_IMPACT"


class PositionSizingMethod(StrEnum):
    FIXED_FRACTIONAL = "FIXED_FRACTIONAL"
    VOLATILITY_TARGET = "VOLATILITY_TARGET"
    HALF_KELLY = "HALF_KELLY"
    RISK_UNIT_R = "RISK_UNIT_R"


class RegimeState(StrEnum):
    BULL_TREND = "BULL_TREND"
    BEAR_TREND = "BEAR_TREND"
    HIGH_VOL_CHOP = "HIGH_VOL_CHOP"
    LOW_VOL_SQUEEZE = "LOW_VOL_SQUEEZE"


class ExitReason(StrEnum):
    SIGNAL_EXIT = "SIGNAL_EXIT"
    STOP_LOSS = "STOP_LOSS"
    TAKE_PROFIT = "TAKE_PROFIT"
    TRAILING_STOP = "TRAILING_STOP"
    TIME_STOP = "TIME_STOP"
    KILL_SWITCH = "KILL_SWITCH"
    LIQUIDATION = "LIQUIDATION"
    MANUAL = "MANUAL"
