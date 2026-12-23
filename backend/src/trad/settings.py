"""Shared public strategy and execution settings."""

from dataclasses import replace
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from trad.data import feeds
from trad.domain.models import CostProfile, Instrument
from trad.domain.types import D, MarketType
from trad.strategy.dsl import (
    ConditionLeaf,
    IndicatorInstance,
    PositionSizingConfig,
    RiskExitConfig,
    RuleGroup,
    StrategyConfig,
)
from trad.strategy.program import Program


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    asset: str = "BTC"
    online: bool = False
    timeframe: feeds.Interval = "1d"
    count: int | None = Field(default=None, ge=20, le=3000)
    start_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    leverage: int = Field(default=1, ge=1, le=20)
    program: Program | None = None
    csv: str | None = Field(default=None, max_length=1000000)
    years: Literal[1, 3, 5] = 3
    period: int = Field(default=150, ge=50, le=300)
    slope: int = Field(default=20, ge=5, le=60)
    volatility: int = Field(default=20, ge=5, le=25)
    stop: float = Field(default=2.5, ge=1, le=5)

    average: Literal["SMA", "EMA"] = "SMA"
    rsi_min: int | None = Field(default=None, ge=1, le=99)
    take_profit: float | None = Field(default=None, ge=1, le=15)
    cooldown: int = Field(default=1, ge=1, le=60)
    capital: int = Field(default=100000, ge=100, le=10000000)
    cap: int = Field(default=95, ge=1, le=95)
    fee_bps: int = Field(default=10, ge=10, le=100)
    slip_bps: int = Field(default=5, ge=5, le=100)

    def date_window(self, clock: int) -> tuple[int, int] | None:
        if self.start_date is None and self.end_date is None:
            return None
        if not self.start_date or not self.end_date:
            raise ValueError("請同時填入回測起日和迄日。")
        if self.count is not None:
            raise ValueError("回測區間請擇一使用日期或根數。")
        epoch = date(1970, 1, 1)
        try:
            first = (date.fromisoformat(self.start_date) - epoch).days
            last = (date.fromisoformat(self.end_date) - epoch).days
        except ValueError as exc:
            raise ValueError("請輸入有效的日期。") from exc
        if first > last:
            raise ValueError("回測起日不可晚於迄日。")
        if last > clock // feeds.DAY:
            raise ValueError("回測迄日不可晚於今天（UTC）。")
        return first * feeds.DAY, min(clock, (last + 1) * feeds.DAY)

    def strategy(self) -> StrategyConfig:
        ma = "trend.value"
        earlier = f"lag({self.slope}, {ma})"
        entry = [
            ConditionLeaf(left="close", op="GT", right_ref=ma),
            ConditionLeaf(left=ma, op="GT", right_ref=earlier),
        ]
        if self.rsi_min is not None:
            entry.append(ConditionLeaf(left="chart_strength.value", op="GTE", right_value=self.rsi_min))
        indicators = [IndicatorInstance(alias="trend", name=self.average, params={"period": self.period})]
        entry_group = RuleGroup(conditions=entry)
        exit_group = RuleGroup(
            conditions=[
                ConditionLeaf(left="close", op="LT", right_ref=ma),
                ConditionLeaf(left=ma, op="LTE", right_ref=earlier),
            ]
        )
        warmup = self.period + self.slope + 5
        if self.program:
            indicators, entry_group, exit_group, warmup = self.program.compile()
        chart = [
            IndicatorInstance(alias="simple", name="SMA", params={"period": 20}),
            IndicatorInstance(alias="exponential", name="EMA", params={"period": 20}),
            IndicatorInstance(alias="bands", name="BOLLINGER", params={"period": 20, "num_std": 2}),
            IndicatorInstance(alias="strength", name="RSI", params={"period": 14}),
            IndicatorInstance(alias="momentum", name="MACD", params={"fast": 12, "slow": 26, "signal": 9}),
            IndicatorInstance(alias="stoch", name="KDJ", params={"period": 9, "m1": 3, "m2": 3}),
            IndicatorInstance(alias="atr", name="ATR"),
            IndicatorInstance(alias="adx", name="ADX"),
            IndicatorInstance(alias="cci", name="CCI"),
            IndicatorInstance(alias="mfi", name="MFI"),
            IndicatorInstance(alias="will", name="WILLIAMS_R"),
            IndicatorInstance(alias="dc", name="DONCHIAN"),
            IndicatorInstance(alias="hma", name="HMA", params={"period": 20}),
            IndicatorInstance(alias="st", name="SUPERTREND"),
        ]
        for item in chart:
            item.alias = "chart_" + item.alias
        return StrategyConfig(
            strategy_id="daily",
            name=self.program.title if self.program else "長期均線趨勢",
            recommended_timeframes=[self.timeframe],
            indicators=indicators + chart,
            entry_long=entry_group,
            exit_long=exit_group,
            warmup_bars=warmup,
            position_sizing=PositionSizingConfig(
                method="VOLATILITY_TARGET",
                fraction=self.cap / 100,
                target_annual_vol=self.volatility / 100,
                atr_period=20,
            ),
            risk_exits=RiskExitConfig(
                atr_stop_mult=self.stop, atr_take_profit_mult=self.take_profit, cooldown_bars=self.cooldown
            ),
        )

    def costs(self, inst: Instrument) -> CostProfile:
        crypto = inst.market in (MarketType.CRYPTO_SPOT, MarketType.CRYPTO_PERP)
        if self.leverage != 1 and inst.market != MarketType.CRYPTO_PERP:
            raise ValueError("只有永續合約可以調整槓桿。")
        costs = CostProfile.for_market(inst.market, is_etf=inst.is_etf)
        if crypto:
            fee = D(self.fee_bps) / D("10000")
            costs = replace(
                costs,
                maker_fee_rate=fee,
                taker_fee_rate=fee,
                max_leverage=D(self.leverage),
                isolated_leverage="MAX",
            )
        return replace(costs, slippage_bps=D(self.slip_bps))
