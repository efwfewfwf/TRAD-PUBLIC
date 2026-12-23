"""Long-only strategies and validated indicator configuration."""

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from trad.indicators.specs import BUILTIN_INDICATOR_SPECS
from trad.strategy.dsl import ConditionLeaf, IndicatorInstance, RuleGroup

NAMES = (
    "SMA",
    "EMA",
    "BOLLINGER",
    "SUPERTREND",
    "ADX",
    "DONCHIAN",
    "MACD",
    "RSI",
    "KDJ",
    "ATR",
    "HMA",
    "KELTNER",
    "CCI",
    "OBV",
    "WILLIAMS_R",
    "MFI",
    "ROC",
    "WMA",
    "KAMA",
    "STOCHASTIC",
)
SPECS = {key: BUILTIN_INDICATOR_SPECS[key] for key in NAMES}


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)


class Formula(Input):
    code: str = Field(min_length=1, max_length=600)
    params: dict[str, float] = Field(default_factory=dict, max_length=12)


class Study(Input):
    name: str
    alias: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,24}$")
    params: dict[str, float | int] = Field(default_factory=dict, max_length=15)
    code: str = Field(default="", max_length=600)
    pane: Literal["overlay", "oscillator"] = "oscillator"

    def instance(self) -> IndicatorInstance:
        if self.name == "FORMULA" and self.code:
            return IndicatorInstance(
                alias=self.alias,
                name=self.name,
                params=self.params,
                formula=self.code,
                formula_pane=self.pane,
            )
        spec = SPECS.get(self.name)
        if not spec or set(self.params) - {p.name for p in spec.params}:
            raise ValueError("指標名稱或參數有誤")
        params = {}
        for p in spec.params:
            v = self.params.get(p.name, p.default)
            if not p.min_value <= v <= p.max_value or (p.is_int and int(v) != v):
                raise ValueError(f"{self.alias} 的 {p.name} 必須在 {p.min_value} 到 {p.max_value} 之間")
            params[p.name] = v
        if self.name == "MACD" and params["fast"] >= params["slow"]:
            raise ValueError("MACD 快線週期須小於慢線")
        return IndicatorInstance(alias=self.alias, name=self.name, params=params)


class Rule(Input):
    left: str
    op: Literal["GT", "LT", "GTE", "LTE", "EQ", "CROSS_ABOVE", "CROSS_BELOW"]
    right: str | float
    lag: int = Field(default=0, ge=0, le=100)


class Group(Input):
    logic: Literal["ALL", "ANY"] = "ALL"
    confirm: int = Field(default=1, ge=1, le=20)
    rules: list[Rule] = Field(min_length=1, max_length=10)

    def build(self, refs: set[str]) -> RuleGroup:
        leaves: list[ConditionLeaf] = []
        for rule in self.rules:
            rhs = rule.right
            if rule.left not in refs or (isinstance(rhs, str) and rhs not in refs):
                raise ValueError("進出場條件引用了未掛載的指標")
            if isinstance(rhs, str):
                ref = f"lag({rule.lag}, {rhs})" if rule.lag else rhs
                leaves.append(ConditionLeaf(left=rule.left, op=rule.op, right_ref=ref))
            elif math.isfinite(rhs):
                leaves.append(ConditionLeaf(left=rule.left, op=rule.op, right_value=rhs))
        return RuleGroup(logic=self.logic, confirm_bars=self.confirm, conditions=leaves)


class Program(Input):
    title: str = Field(min_length=1, max_length=50)
    description: str = Field(default="", max_length=150)
    studies: list[Study] = Field(max_length=12)
    entry: Group
    exit: Group

    def compile(self) -> tuple[list[IndicatorInstance], RuleGroup, RuleGroup, int]:
        refs = {"open", "high", "low", "close", "volume"}
        indicators = [s.instance() for s in self.studies]
        if len({s.alias for s in indicators}) != len(indicators):
            raise ValueError("指標代號不能重複")
        warmup = 50
        for s in indicators:
            if s.alias in refs or s.alias.startswith("chart_"):
                raise ValueError("請更換指標代號")
            outputs = ("value",) if s.formula else SPECS[s.name].outputs
            refs.update(f"{s.alias}.{o}" for o in outputs)
            warmup = max(warmup, 200 if s.formula else max((int(x) for x in s.params.values()), default=0))
        lag = max(r.lag for r in self.entry.rules + self.exit.rules)
        return indicators, self.entry.build(refs), self.exit.build(refs), warmup + lag + 5


def preset(title: str, desc: str, studies: list[Study], entries: list[Rule], exits: list[Rule]) -> Program:
    return Program(
        title=title, description=desc, studies=studies, entry=Group(rules=entries), exit=Group(rules=exits)
    )


def study(alias: str, name: str, **params: float) -> Study:
    return Study(alias=alias, name=name, params=params)


def above(left: str, right: str | float, lag: int = 0) -> Rule:
    return Rule(left=left, op="GT", right=right, lag=lag)


def below(left: str, right: str | float, lag: int = 0) -> Rule:
    return Rule(left=left, op="LT", right=right, lag=lag)


def trend(period: int, lag: int) -> Program:
    return preset(
        f"階段趨勢 · SMA {period}",
        f"站上上揚的 {period} 期均線才進場，跌破走平或下彎均線時出場。",
        [study("trend", "SMA", period=period)],
        [above("close", "trend.value"), above("trend.value", "trend.value", lag)],
        [below("close", "trend.value"), Rule(left="trend.value", op="LTE", right="trend.value", lag=lag)],
    )


PROGRAMS = [
    trend(150, 20),
    trend(200, 30),
    preset(
        "Supertrend + ADX 時序動能",
        "站上 EMA 100、趨勢翻多且 ADX 大於 18 時進場。",
        [
            study("ema", "EMA", period=100),
            study("st", "SUPERTREND", period=10, multiplier=2.6),
            study("adx", "ADX", period=14),
        ],
        [above("close", "ema.value"), above("st.direction", 0), above("adx.value", 18)],
        [below("st.direction", 0)],
    ),
    preset(
        "海龜通道突破",
        "突破前 20 根 K 棒高點買入，跌破前 10 根 K 棒低點賣出。",
        [study("highs", "DONCHIAN", period=20), study("lows", "DONCHIAN", period=10)],
        [above("close", "highs.breakout_high")],
        [below("close", "lows.breakout_low")],
    ),
    preset(
        "RSI 回檔",
        "長期均線上方等待 RSI 低於 35，回升至 60 以上出場。",
        [study("trend", "SMA", period=150), study("rsi", "RSI", period=14)],
        [above("close", "trend.value"), below("rsi.value", 35)],
        [above("rsi.value", 60)],
    ),
    preset(
        "雙均線趨勢",
        "20 期指數均線高於 60 期均線時持有，反轉時離場。",
        [study("fast", "EMA", period=20), study("slow", "EMA", period=60)],
        [above("fast.value", "slow.value")],
        [below("fast.value", "slow.value")],
    ),
]

NEW_PROGRAMS = [
    preset(
        "多頭排列帶量突破",
        "收盤高於 50 期均線，50、150、200 期均線由高至低排列，長線上揚。"
        "突破前 20 根高點且量大於 50 期均量的 1.5 倍才進場，跌破 50 期均線出場。",
        [
            study("fast", "SMA", period=50),
            study("trend", "SMA", period=150),
            study("slow", "SMA", period=200),
            study("dc", "DONCHIAN", period=20),
            Study(alias="volumeGate", name="FORMULA", code="1.5 * sma(volume, 50)"),
        ],
        [
            above("close", "fast.value"),
            above("fast.value", "trend.value"),
            above("trend.value", "slow.value"),
            above("slow.value", "slow.value", 20),
            above("close", "dc.breakout_high"),
            above("volume", "volumeGate.value"),
        ],
        [below("close", "fast.value")],
    ),
    preset(
        "短線回升 · RSI 2",
        "收盤在 200 期均線之上且 RSI 2 低於 10 時進場，收盤回到 5 期均線之上出場。",
        [study("trend", "SMA", period=200), study("fast", "SMA", period=5), study("rsi2", "RSI", period=2)],
        [above("close", "trend.value"), below("rsi2.value", 10)],
        [above("close", "fast.value")],
    ),
    preset(
        "布林下軌回歸",
        "收盤低於 20 期布林下軌、ADX 低於 26 且 RSI 低於 38 時進場，收盤回到中軌或以上出場。",
        [
            study("band", "BOLLINGER", period=20, num_std=1.8),
            study("strength", "ADX", period=14),
            study("rsi", "RSI", period=14),
        ],
        [below("close", "band.lower"), below("strength.value", 26), below("rsi.value", 38)],
        [Rule(left="close", op="GTE", right="band.mid")],
    ),
]
PROGRAMS.extend(NEW_PROGRAMS)
