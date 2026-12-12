"""Bars per year: the single annualisation factor used by every Sharpe, CAGR and vol target.

- Crypto trades 24/7: 365 days x bars per day.
- Equities, daily bars: 252 sessions a year.
- Equities, bars longer than a day (weekly, ...): calendar time, 365.25 days / bar length.
- Equities, intraday bars: 252 sessions x bars per session, where a trailing partial bar counts
  (TW 09:00-13:30 = 4.5h -> five 1h bars; US 09:30-16:00 = 6.5h -> seven 1h bars).
"""

import math

from trad.domain.types import MarketType, timeframe_to_ms

_DAY_MS = 86_400_000.0
_HOUR_MS = 3_600_000.0
EQUITY_SESSIONS_PER_YEAR = 252.0
SESSION_HOURS: dict[MarketType, float] = {
    MarketType.TW_EQUITY: 4.5,
    MarketType.US_EQUITY: 6.5,
}


def annual_bars(market: MarketType, timeframe: str) -> float:
    try:
        step_ms = float(timeframe_to_ms(timeframe))
    except Exception:
        step_ms = _DAY_MS
    if market in (MarketType.CRYPTO_SPOT, MarketType.CRYPTO_PERP):
        return max(1.0, 365.0 * (_DAY_MS / step_ms))
    if step_ms == _DAY_MS:
        return EQUITY_SESSIONS_PER_YEAR
    if step_ms > _DAY_MS:
        return max(1.0, 365.25 * (_DAY_MS / step_ms))
    session_ms = SESSION_HOURS.get(market, 6.5) * _HOUR_MS
    bars_per_session = math.ceil(session_ms / step_ms - 1e-9)
    return max(1.0, EQUITY_SESSIONS_PER_YEAR * bars_per_session)
