"""Metadata specifications for all built-in causal technical and quantitative indicators."""

from dataclasses import dataclass
from typing import Literal

IndicatorPane = Literal["overlay", "oscillator"]
IndicatorCategory = Literal["REGIME", "TREND", "VOLATILITY", "MOMENTUM", "VOLUME", "CUSTOM"]


@dataclass(frozen=True)
class IndicatorParamSpec:
    name: str
    label: str
    default: float | int
    min_value: float | int
    max_value: float | int
    step: float | int = 1
    is_int: bool = True


@dataclass(frozen=True)
class IndicatorSpec:
    name: str
    label: str
    category: IndicatorCategory
    pane: IndicatorPane
    outputs: tuple[str, ...]
    params: tuple[IndicatorParamSpec, ...]
    description: str


def _p(
    name: str,
    label: str,
    default: float | int,
    min_v: float | int,
    max_v: float | int,
    step: float | int = 1,
    is_int: bool = True,
) -> IndicatorParamSpec:
    return IndicatorParamSpec(name, label, default, min_v, max_v, step, is_int)


_SPECS_LIST: tuple[IndicatorSpec, ...] = (
    # --- Regime Detection (3) ---
    IndicatorSpec(
        name="HURST",
        label="Hurst Exponent (R/S)",
        category="REGIME",
        pane="oscillator",
        outputs=("value",),
        params=(_p("period", "Lookback", 64, 20, 300),),
        description="Rolling multi-scale R/S Hurst exponent (>0.55 trend, <0.45 mean reversion).",
    ),
    IndicatorSpec(
        name="VARIANCE_RATIO",
        label="Lo-MacKinlay Variance Ratio",
        category="REGIME",
        pane="oscillator",
        outputs=("value",),
        params=(_p("period", "Window", 64, 16, 256), _p("lag_q", "Lag q", 4, 2, 16)),
        description="Rolling Lo-MacKinlay variance ratio (>1 positive serial correlation, <1 reversion).",
    ),
    IndicatorSpec(
        name="REGIME_CLASSIFIER",
        label="4-State Market Regime Code",
        category="REGIME",
        pane="oscillator",
        outputs=("code", "adx", "vol_pct"),
        params=(
            _p("slow_ema", "Trend EMA", 100, 20, 300),
            _p("adx_period", "ADX Period", 14, 5, 50),
            _p("vol_window", "Vol Percentile Window", 60, 20, 250),
        ),
        description="Causal regime score (+1 Bull, -1 Bear, +0.5 High-Vol Chop, -0.5 Low-Vol Squeeze).",
    ),
    # --- Modern Adaptive & Trend (9) ---
    IndicatorSpec(
        name="SMA",
        label="Simple Moving Average",
        category="TREND",
        pane="overlay",
        outputs=("value",),
        params=(_p("period", "Period", 20, 2, 500),),
        description="Causal rolling arithmetic mean of close price.",
    ),
    IndicatorSpec(
        name="EMA",
        label="Exponential Moving Average",
        category="TREND",
        pane="overlay",
        outputs=("value",),
        params=(_p("period", "Period", 20, 2, 500),),
        description="Recursive exponential moving average (alpha = 2 / (N + 1)).",
    ),
    IndicatorSpec(
        name="WMA",
        label="Weighted Moving Average",
        category="TREND",
        pane="overlay",
        outputs=("value",),
        params=(_p("period", "Period", 20, 2, 300),),
        description="Linearly weighted moving average emphasizing recent bars.",
    ),
    IndicatorSpec(
        name="KAMA",
        label="Kaufman Adaptive Moving Average",
        category="TREND",
        pane="overlay",
        outputs=("value", "er"),
        params=(
            _p("er_period", "Efficiency Period", 10, 3, 100),
            _p("fast_period", "Fast Constant", 2, 2, 20),
            _p("slow_period", "Slow Constant", 30, 10, 120),
        ),
        description="Adapts smoothing speed via signal-to-noise Efficiency Ratio.",
    ),
    IndicatorSpec(
        name="KALMAN",
        label="Causal 1D Kalman Filter",
        category="TREND",
        pane="overlay",
        outputs=("value", "slope", "gain"),
        params=(
            _p("process_var", "Process Variance Q", 0.0005, 0.00001, 0.1, 0.0001, False),
            _p("measurement_var", "Measurement Variance R", 0.01, 0.0001, 1.0, 0.001, False),
        ),
        description="Recursive forward state-space price estimator with minimal phase lag.",
    ),
    IndicatorSpec(
        name="SUPER_SMOOTHER",
        label="Ehlers 2-Pole SuperSmoother",
        category="TREND",
        pane="overlay",
        outputs=("value",),
        params=(_p("period", "Cutoff Period", 20, 4, 200),),
        description="John Ehlers DSP 2-pole Butterworth filter eliminating high-frequency aliasing.",
    ),
    IndicatorSpec(
        name="SUPERTREND",
        label="Supertrend (ATR Ratchet)",
        category="TREND",
        pane="overlay",
        outputs=("value", "direction", "upper", "lower"),
        params=(
            _p("period", "ATR Period", 10, 3, 100),
            _p("multiplier", "ATR Multiplier", 3.0, 0.5, 10.0, 0.1, False),
        ),
        description="Dynamic volatility-ratcheted trend line and direction (+1 bull / -1 bear).",
    ),
    IndicatorSpec(
        name="CHANDELIER_EXIT",
        label="Chandelier Exit",
        category="TREND",
        pane="overlay",
        outputs=("long_stop", "short_stop"),
        params=(
            _p("period", "Lookback", 22, 5, 120),
            _p("multiplier", "ATR Multiplier", 3.0, 0.5, 10.0, 0.1, False),
        ),
        description="Chuck LeBeau ATR trailing stop anchored to rolling highest high / lowest low.",
    ),
    IndicatorSpec(
        name="ICHIMOKU",
        label="Ichimoku Kinko Hyo (Causal)",
        category="TREND",
        pane="overlay",
        outputs=("tenkan", "kijun", "senkou_a", "senkou_b"),
        params=(
            _p("tenkan_period", "Tenkan", 9, 3, 50),
            _p("kijun_period", "Kijun", 26, 10, 100),
            _p("senkou_b_period", "Senkou B", 52, 20, 200),
        ),
        description="Strictly causal Ichimoku cloud (Senkou spans displaced forward from past bars).",
    ),
    # --- Volatility & Breakout (5) ---
    IndicatorSpec(
        name="ATR",
        label="Average True Range (Wilder)",
        category="VOLATILITY",
        pane="oscillator",
        outputs=("value",),
        params=(_p("period", "Period", 14, 2, 150),),
        description="Wilder RMA of True Range measuring realized bar volatility.",
    ),
    IndicatorSpec(
        name="BOLLINGER",
        label="Bollinger Bands",
        category="VOLATILITY",
        pane="overlay",
        outputs=("mid", "upper", "lower", "bandwidth", "pct_b"),
        params=(
            _p("period", "Period", 20, 5, 200),
            _p("num_std", "Std Dev", 2.0, 0.5, 5.0, 0.1, False),
        ),
        description="Rolling mean +/- k standard deviations with %B and bandwidth.",
    ),
    IndicatorSpec(
        name="KELTNER",
        label="Keltner Channels",
        category="VOLATILITY",
        pane="overlay",
        outputs=("mid", "upper", "lower"),
        params=(
            _p("ema_period", "EMA Period", 20, 5, 200),
            _p("atr_period", "ATR Period", 20, 5, 200),
            _p("multiplier", "ATR Multiplier", 1.5, 0.5, 5.0, 0.1, False),
        ),
        description="EMA +/- ATR channel used for trend and volatility squeeze detection.",
    ),
    IndicatorSpec(
        name="DONCHIAN",
        label="Donchian Breakout Channels",
        category="VOLATILITY",
        pane="overlay",
        outputs=("upper", "lower", "mid", "breakout_high", "breakout_low"),
        params=(_p("period", "Channel Period", 20, 3, 250),),
        description="Rolling high/low channel plus 1-bar lagged breakout levels for Turtle triggers.",
    ),
    IndicatorSpec(
        name="TTM_SQUEEZE",
        label="TTM Volatility Squeeze",
        category="VOLATILITY",
        pane="oscillator",
        outputs=("momentum", "squeeze_on", "squeeze_fired"),
        params=(
            _p("period", "Lookback", 20, 10, 100),
            _p("bb_std", "BB Std", 2.0, 1.0, 4.0, 0.1, False),
            _p("kc_mult", "KC ATR Mult", 1.5, 0.5, 4.0, 0.1, False),
        ),
        description="Detects Bollinger compression inside Keltner Channels and momentum release.",
    ),
    # --- Momentum & Mean Reversion (7) ---
    IndicatorSpec(
        name="RSI",
        label="Relative Strength Index (Wilder)",
        category="MOMENTUM",
        pane="oscillator",
        outputs=("value",),
        params=(_p("period", "Period", 14, 2, 100),),
        description="Wilder RSI oscillator (set period=2 for Connors RSI-2 dip entries).",
    ),
    IndicatorSpec(
        name="CONNORS_RSI",
        label="Connors Composite RSI (CRSI)",
        category="MOMENTUM",
        pane="oscillator",
        outputs=("value",),
        params=(
            _p("rsi_period", "Price RSI", 3, 2, 20),
            _p("streak_period", "Streak RSI", 2, 2, 20),
            _p("rank_period", "PercentRank Window", 100, 10, 252),
        ),
        description="Composite mean-reversion oscillator averaging Price RSI, Streak RSI, and Return Rank.",
    ),
    IndicatorSpec(
        name="DYNAMIC_ZSCORE",
        label="Volatility-Adaptive Dynamic Z-Score",
        category="MOMENTUM",
        pane="oscillator",
        outputs=("value", "upper_thresh", "lower_thresh"),
        params=(
            _p("period", "Mean Window", 20, 5, 150),
            _p("vol_window", "Vol Regime Window", 60, 20, 250),
        ),
        description="Rolling Z-Score with thresholds expanding dynamically during high-volatility regimes.",
    ),
    IndicatorSpec(
        name="MACD",
        label="MACD",
        category="MOMENTUM",
        pane="oscillator",
        outputs=("macd", "signal", "hist"),
        params=(
            _p("fast", "Fast EMA", 12, 2, 100),
            _p("slow", "Slow EMA", 26, 5, 200),
            _p("signal", "Signal EMA", 9, 2, 50),
        ),
        description="Moving Average Convergence Divergence line, signal, and histogram.",
    ),
    IndicatorSpec(
        name="STOCHASTIC",
        label="Stochastic Oscillator (%K / %D)",
        category="MOMENTUM",
        pane="oscillator",
        outputs=("k", "d"),
        params=(
            _p("k_period", "%K Lookback", 14, 3, 100),
            _p("smooth_k", "%K Smoothing", 3, 1, 20),
            _p("d_period", "%D Smoothing", 3, 1, 20),
        ),
        description="Smoothed Stochastic momentum oscillator.",
    ),
    IndicatorSpec(
        name="ADX",
        label="Average Directional Index (Wilder)",
        category="MOMENTUM",
        pane="oscillator",
        outputs=("value", "plus_di", "minus_di"),
        params=(_p("period", "Period", 14, 5, 100),),
        description="Trend strength ADX alongside directional +DI and -DI.",
    ),
    IndicatorSpec(
        name="CCI",
        label="Commodity Channel Index",
        category="MOMENTUM",
        pane="oscillator",
        outputs=("value",),
        params=(_p("period", "Period", 20, 5, 150),),
        description="Typical price deviation normalized by mean absolute deviation.",
    ),
    # --- Volume & Fair Value (2) ---
    IndicatorSpec(
        name="VWAP_BANDS",
        label="Rolling VWAP & Deviation Bands",
        category="VOLUME",
        pane="overlay",
        outputs=("vwap", "upper", "lower", "zscore"),
        params=(
            _p("period", "Rolling Window", 20, 5, 250),
            _p("num_std", "Band Std", 2.0, 0.5, 4.0, 0.1, False),
        ),
        description="Volume-Weighted Average Price fair-value benchmark with volume-weighted sigma bands.",
    ),
    IndicatorSpec(
        name="OBV",
        label="On-Balance Volume",
        category="VOLUME",
        pane="oscillator",
        outputs=("value", "signal"),
        params=(_p("signal_period", "Signal EMA", 20, 3, 120),),
        description="Cumulative signed volume flow with EMA confirmation line.",
    ),
    IndicatorSpec(
        name="DUAL_THRUST",
        label="Dual Thrust CTA Breakout Bands (vn.py Classic)",
        category="VOLATILITY",
        pane="overlay",
        outputs=("upper", "lower", "range"),
        params=(
            _p("period", "Lookback N", 5, 2, 60),
            _p("k1", "Upper Mult k1", 0.5, 0.1, 2.5, 0.05, False),
            _p("k2", "Lower Mult k2", 0.5, 0.1, 2.5, 0.05, False),
        ),
        description="Michael Chalek / vn.py CTA breakout bands anchored to open +/- k * prior N-bar range.",
    ),
    IndicatorSpec(
        name="ORB_RANGE",
        label="Session / Opening Range Breakout Bands",
        category="VOLATILITY",
        pane="overlay",
        outputs=("high", "low", "mid", "width"),
        params=(_p("window", "Range Window Bars", 8, 2, 96),),
        description="Causal prior N-bar session high, low, midline, and range width for ORB breakouts.",
    ),
    IndicatorSpec(
        name="FUNDING_ZSCORE",
        label="Funding Rate & Crowding Z-Score",
        category="MOMENTUM",
        pane="oscillator",
        outputs=("value",),
        params=(_p("period", "Rolling Window", 30, 6, 240),),
        description="Causal rolling Z-score of perpetual funding rate (or volume-return crowding proxy).",
    ),
    # --- popular trader indicators (TW / US / crypto) ---
    IndicatorSpec(
        name="KDJ",
        label="KD / KDJ 隨機指標（台股 9,3,3）",
        category="MOMENTUM",
        pane="oscillator",
        outputs=("k", "d", "j"),
        params=(
            _p("period", "RSV 週期", 9, 3, 100),
            _p("m1", "K 平滑", 3, 1, 20),
            _p("m2", "D 平滑", 3, 1, 20),
        ),
        description="台股常用 KD：RSV 以 1/3 遞迴平滑，K>D 黃金交叉，K<20 超賣、K>80 超買；J=3K−2D。",
    ),
    IndicatorSpec(
        name="BIAS",
        label="乖離率 BIAS",
        category="MOMENTUM",
        pane="oscillator",
        outputs=("value",),
        params=(_p("period", "均線週期", 20, 2, 400),),
        description="收盤價離 N 日均線的百分比；台股常用來判斷過熱／超跌。",
    ),
    IndicatorSpec(
        name="WILLIAMS_R",
        label="威廉指標 %R",
        category="MOMENTUM",
        pane="oscillator",
        outputs=("value",),
        params=(_p("period", "週期", 14, 2, 200),),
        description="0 到 −100；高於 −20 超買、低於 −80 超賣（Larry Williams）。",
    ),
    IndicatorSpec(
        name="MFI",
        label="資金流量指標 MFI",
        category="VOLUME",
        pane="oscillator",
        outputs=("value",),
        params=(_p("period", "週期", 14, 2, 200),),
        description="帶成交量的 RSI；低於 20 超賣、高於 80 超買。",
    ),
    IndicatorSpec(
        name="STOCH_RSI",
        label="Stochastic RSI",
        category="MOMENTUM",
        pane="oscillator",
        outputs=("k", "d"),
        params=(
            _p("rsi_period", "RSI 週期", 14, 2, 100),
            _p("stoch_period", "Stoch 週期", 14, 2, 100),
            _p("k_smooth", "K 平滑", 3, 1, 20),
            _p("d_smooth", "D 平滑", 3, 1, 20),
        ),
        description="RSI 的隨機指標；加密短線常用，K 上穿 D 且在 20 以下為買點。",
    ),
    IndicatorSpec(
        name="PSAR",
        label="拋物線 SAR",
        category="TREND",
        pane="overlay",
        outputs=("value", "direction"),
        params=(
            _p("step", "加速因子", 0.02, 0.005, 0.2, 0.005, False),
            _p("max_af", "最大加速", 0.2, 0.05, 0.5, 0.01, False),
        ),
        description="Wilder 停損反轉點；direction 1=多、−1=空，可當移動停損。",
    ),
    IndicatorSpec(
        name="AROON",
        label="Aroon 趨勢指標",
        category="TREND",
        pane="oscillator",
        outputs=("up", "down", "osc"),
        params=(_p("period", "週期", 25, 5, 200),),
        description="距離 N 根內最高／最低點的時間；up>70 且 down<30 為強勢多頭。",
    ),
    IndicatorSpec(
        name="HMA",
        label="Hull 移動平均",
        category="TREND",
        pane="overlay",
        outputs=("value",),
        params=(_p("period", "週期", 55, 4, 400),),
        description="低延遲均線；斜率翻正／翻負常被當成短線多空切換。",
    ),
    IndicatorSpec(
        name="DEMA",
        label="雙重指數均線 DEMA",
        category="TREND",
        pane="overlay",
        outputs=("value",),
        params=(_p("period", "週期", 21, 2, 400),),
        description="2×EMA − EMA(EMA)，比 EMA 反應更快。",
    ),
    IndicatorSpec(
        name="TEMA",
        label="三重指數均線 TEMA",
        category="TREND",
        pane="overlay",
        outputs=("value",),
        params=(_p("period", "週期", 21, 2, 400),),
        description="3×EMA − 3×EMA² + EMA³，延遲最小的常用均線。",
    ),
    IndicatorSpec(
        name="VWMA",
        label="成交量加權均線 VWMA",
        category="VOLUME",
        pane="overlay",
        outputs=("value",),
        params=(_p("period", "週期", 20, 2, 400),),
        description="以成交量加權的移動平均；價在 VWMA 之上代表量能支撐多方。",
    ),
    IndicatorSpec(
        name="ROC",
        label="變動率 ROC",
        category="MOMENTUM",
        pane="oscillator",
        outputs=("value",),
        params=(_p("period", "週期", 12, 1, 400),),
        description="N 根前到現在的漲跌百分比（動能）。",
    ),
    IndicatorSpec(
        name="CMF",
        label="蔡金資金流 CMF",
        category="VOLUME",
        pane="oscillator",
        outputs=("value",),
        params=(_p("period", "週期", 20, 2, 200),),
        description="收盤在當根區間的位置 × 量；>0 買盤主導、<0 賣盤主導。",
    ),
    IndicatorSpec(
        name="AWESOME_OSC",
        label="動量震盪 AO（Bill Williams）",
        category="MOMENTUM",
        pane="oscillator",
        outputs=("value",),
        params=(_p("fast", "快線", 5, 2, 50), _p("slow", "慢線", 34, 5, 200)),
        description="中價 5 期與 34 期 SMA 的差；穿越零軸為動能轉向。",
    ),
    IndicatorSpec(
        name="VORTEX",
        label="Vortex 渦旋指標",
        category="TREND",
        pane="oscillator",
        outputs=("plus", "minus"),
        params=(_p("period", "週期", 14, 2, 200),),
        description="VI+ 上穿 VI− 為多頭啟動，反之為空頭。",
    ),
    IndicatorSpec(
        name="TRIX",
        label="TRIX 三重平滑變動率",
        category="MOMENTUM",
        pane="oscillator",
        outputs=("value", "signal"),
        params=(_p("period", "週期", 15, 2, 200), _p("signal", "訊號線", 9, 2, 50)),
        description="三重 EMA 的變動率，過濾雜訊的動能指標。",
    ),
    IndicatorSpec(
        name="ULTIMATE_OSC",
        label="終極震盪指標 UO",
        category="MOMENTUM",
        pane="oscillator",
        outputs=("value",),
        params=(_p("p1", "短", 7, 2, 50), _p("p2", "中", 14, 3, 100), _p("p3", "長", 28, 5, 200)),
        description="三個週期加權的買壓比例；<30 超賣、>70 超買。",
    ),
    IndicatorSpec(
        name="CHOP",
        label="震盪指數 Choppiness",
        category="REGIME",
        pane="oscillator",
        outputs=("value",),
        params=(_p("period", "週期", 14, 5, 200),),
        description=">61.8 盤整（適合均值回歸）、<38.2 趨勢（適合突破）。",
    ),
    IndicatorSpec(
        name="RVOL",
        label="相對成交量 RVOL",
        category="VOLUME",
        pane="oscillator",
        outputs=("value",),
        params=(_p("period", "基準週期", 20, 2, 400),),
        description="本根量 ÷ 前 N 根平均量；當沖／突破交易者用 >1.5～2 確認放量。",
    ),
    IndicatorSpec(
        name="HEIKIN_ASHI",
        label="平均 K 線 Heikin-Ashi",
        category="TREND",
        pane="overlay",
        outputs=("open", "high", "low", "close", "trend"),
        params=(),
        description="平滑後的 K 線；trend 1=紅（多）、−1=綠（空），常用來抱單。",
    ),
    IndicatorSpec(
        name="PIVOT",
        label="樞紐點 Pivot（前 N 根）",
        category="VOLATILITY",
        pane="overlay",
        outputs=("pivot", "r1", "s1", "r2", "s2"),
        params=(_p("period", "取前幾根", 24, 1, 500),),
        description="用前 N 根（不含本根）的高低收算 P、R1/R2、S1/S2；日內交易常用前一日。",
    ),
    IndicatorSpec(
        name="ATR_PCT",
        label="ATR 百分比",
        category="VOLATILITY",
        pane="oscillator",
        outputs=("value",),
        params=(_p("period", "週期", 14, 2, 200),),
        description="ATR ÷ 收盤價 ×100，跨商品比較波動度。",
    ),
)

BUILTIN_INDICATOR_SPECS: dict[str, IndicatorSpec] = {spec.name: spec for spec in _SPECS_LIST}
