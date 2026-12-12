"""Grid-search strategy skeletons on a daily snapshot, then judge the winner honestly.

Every candidate runs once over the whole history. The first 75% is the development span:
walk-forward selection, CSCV PBO and the Deflated Sharpe all use only that span. The last 25%
is a holdout, read once at the end.

Run from the repo root:
    $env:PYTHONPATH = "backend/src"
    .\\backend\\.venv\\Scripts\\python.exe -m trad.analytics.sweep BTC ETH SPY   # or ALL
"""

import argparse
import csv
import math
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from typing import Any

import numpy as np
from scipy.stats import kurtosis, skew

from trad.analytics.metrics import compute_cscv_pbo, compute_dsr
from trad.data.quotes import ASSETS, CRYPTO, instrument, snapshot
from trad.domain.annualization import annual_bars
from trad.domain.models import CostProfile
from trad.domain.types import D
from trad.engine.backtester import run_backtest
from trad.strategy.dsl import PositionSizingConfig, RiskExitConfig, StrategyConfig
from trad.strategy.program import Program, Rule, Study, above, below, preset, study

Trigger = tuple[str, list[Study], list[Rule], list[Rule]]


def triggers() -> list[Trigger]:
    out: list[Trigger] = []
    for period, entries, exits in ((2, (10, 20), (70,)), (14, (30, 40), (60, 70))):
        for lo in entries:
            for hi in exits:
                rsi = study("rsi", "RSI", period=period)
                out.append(
                    (f"RSI{period}<{lo} >{hi}", [rsi], [below("rsi.value", lo)], [above("rsi.value", hi)])
                )
    for n_in in (20, 55):
        for n_out in (10, 20):
            s = [study("hi", "DONCHIAN", period=n_in), study("lo", "DONCHIAN", period=n_out)]
            out.append((f"Donchian {n_in}/{n_out}", s, [above("close", "hi.breakout_high")],
                        [below("close", "lo.breakout_low")]))
    for fast in (10, 20):
        for slow in (50, 100):
            s = [study("f", "EMA", period=fast), study("s", "EMA", period=slow)]
            out.append(
                (f"EMA {fast}x{slow}", s, [above("f.value", "s.value")], [below("f.value", "s.value")])
            )
    for k in (1.5, 2.0, 2.5):
        b = study("bb", "BOLLINGER", period=20, num_std=k)
        out.append((f"Boll20 {k}σ", [b], [below("close", "bb.lower")], [above("close", "bb.mid")]))
    return out


def candidates() -> list[tuple[str, Program, float]]:
    """Trend filter x trigger x ATR stop. Kept small on purpose: every extra trial raises the bar."""
    out: list[tuple[str, Program, float]] = []
    for flt in (None, 100, 200):
        for name, studies, entry, exit_ in triggers():
            pre = [study("flt", "SMA", period=flt)] if flt else []
            gate = [above("close", "flt.value")] if flt else []
            label = (f"SMA{flt} + " if flt else "") + name
            prog = preset(label[:50], "", pre + studies, gate + entry, exit_)
            for stop in (2.0, 3.0):
                out.append((f"{label} | stop {stop}ATR", prog, stop))
    return out


def config(prog: Program, stop: float) -> StrategyConfig:
    """Same sizing and exits as the web app's defaults (server.Settings.strategy)."""
    indicators, entry, exit_, warmup = prog.compile()
    return StrategyConfig(
        strategy_id="sweep",
        name=prog.title,
        recommended_timeframes=["1d"],
        indicators=indicators,
        entry_long=entry,
        exit_long=exit_,
        warmup_bars=warmup,
        position_sizing=PositionSizingConfig(
            method="VOLATILITY_TARGET", fraction=0.95, target_annual_vol=0.20, atr_period=20
        ),
        risk_exits=RiskExitConfig(atr_stop_mult=stop, cooldown_bars=1),
    )


RunOut = tuple[np.ndarray, np.ndarray, list[int]]


def run_one(job: tuple[str, int]) -> RunOut:
    asset, idx = job
    _, prog, stop = candidates()[idx]
    bars, actions = snapshot(asset)
    inst = instrument(asset)
    # No interest on idle cash: a never-trading candidate would otherwise post a near-riskless return
    # and an absurd Sharpe, winning walk-forward folds and blowing up the DSR trial spread.
    costs = replace(
        CostProfile.for_market(inst.market, is_etf=inst.is_etf), slippage_bps=D(5), cash_yield_rate=D(0)
    )
    if asset in CRYPTO:
        costs = replace(costs, maker_fee_rate=D("0.001"), taker_fee_rate=D("0.001"), max_leverage=D(1))
    res = run_backtest(
        bars, config(prog, stop), initial_capital=D(100000), cost_profile=costs, instrument=inst,
        actions=actions,
    )
    net = np.array([float(p.net_equity) for p in res.equity_curve])
    bench = np.array([float(p.benchmark_equity) for p in res.equity_curve])
    rets = np.concatenate([[0.0], np.diff(net) / net[:-1]])
    bench_rets = np.concatenate([[0.0], np.diff(bench) / np.where(bench[:-1] > 0, bench[:-1], 1.0)])
    exit_ts = {t.exit_ts for t in res.trades}
    exits = [i for i, p in enumerate(res.equity_curve) if p.ts_event in exit_ts or p.ts_init in exit_ts]
    return rets, bench_rets, exits


def sharpe(r: np.ndarray, ann: float) -> float:
    sd = float(np.std(r, ddof=1)) if len(r) > 1 else 0.0
    return float(np.mean(r)) / sd * math.sqrt(ann) if sd > 1e-12 else 0.0


def walk_forward(mat: np.ndarray, train: int, test: int) -> tuple[np.ndarray, list[int]]:
    """Pick the best train-window Sharpe, hold it for the next test window, roll forward."""
    oos: list[np.ndarray] = []
    picks: list[int] = []
    start = 0
    while start + train + test <= len(mat):
        window = mat[start : start + train]
        sd = window.std(axis=0, ddof=1)
        sr = np.where(sd > 1e-12, window.mean(axis=0) / np.where(sd > 1e-12, sd, 1.0), -np.inf)
        k = int(np.argmax(sr))
        picks.append(k)
        oos.append(mat[start + train : start + train + test, k])
        start += test
    return (np.concatenate(oos) if oos else np.zeros(0)), picks


def analyze(asset: str, runs: list[RunOut], warmup: int, args: argparse.Namespace) -> dict[str, Any]:
    n = len(runs)
    mat = np.column_stack([r for r, _, _ in runs])[warmup:]
    bench = runs[0][1][warmup:]
    split = int(len(mat) * 0.75)
    dev, hold = mat[:split], mat[split:]
    ann = annual_bars(instrument(asset).market, "1d")
    dev_trades = np.array([sum(warmup <= i < warmup + split for i in ex) for _, _, ex in runs])
    dev_sr = np.array([sharpe(dev[:, k], ann) for k in range(n)])
    hold_sr = np.array([sharpe(hold[:, k], ann) for k in range(n)])
    eligible = [k for k in range(n) if dev_trades[k] >= args.min_trades]
    pick = max(eligible or range(n), key=lambda k: dev_sr[k])
    wf, _ = walk_forward(dev, args.train, args.test)
    r = dev[:, pick]
    dsr = compute_dsr(
        sr_non_annual=dev_sr[pick] / math.sqrt(ann),
        sample_len=len(r),
        skewness=float(skew(r)),
        excess_kurtosis=float(kurtosis(r)),
        trial_count=n,
        trial_sr_non_annual_std=float(np.std(dev_sr / math.sqrt(ann), ddof=1)),
    )
    return {
        "asset": asset,
        "dev_bars": len(dev),
        "hold_bars": len(hold),
        "dev_sr": dev_sr,
        "hold_sr": hold_sr,
        "dev_trades": dev_trades,
        "dev_ret": np.prod(1 + dev, axis=0) - 1,
        "hold_ret": np.prod(1 + hold, axis=0) - 1,
        "bh_dev": sharpe(bench[:split], ann),
        "bh_hold": sharpe(bench[split:], ann),
        "pick": pick,
        "dsr": dsr,
        "pbo": compute_cscv_pbo(dev),
        "wf": sharpe(wf, ann),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("assets", nargs="+", choices=[*sorted(ASSETS), "ALL"], metavar="ASSET",
                    help="one or more snapshot assets, or ALL")
    ap.add_argument("--train", type=int, default=730, help="walk-forward train bars")
    ap.add_argument("--test", type=int, default=180, help="walk-forward test bars")
    ap.add_argument("--min-trades", type=int, default=20, help="dev-span trades needed to be picked")
    ap.add_argument("--out", default="sweep.csv", help="CSV path")
    args = ap.parse_args()
    assets = sorted(ASSETS) if "ALL" in args.assets else list(dict.fromkeys(args.assets))

    cands = candidates()
    n = len(cands)
    warmup = max(config(p, s).warmup_bars for _, p, s in cands)
    with ProcessPoolExecutor() as pool:
        flat = list(pool.map(run_one, [(a, i) for a in assets for i in range(n)], chunksize=4))
    res = [analyze(a, flat[j * n : (j + 1) * n], warmup, args) for j, a in enumerate(assets)]

    with open(args.out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["asset", "candidate", "dev_sharpe", "holdout_sharpe", "dev_trades", "dev_return",
                    "holdout_return", "bh_dev_sharpe", "bh_holdout_sharpe"])
        for x in res:
            for k in np.argsort(-x["dev_sr"]):
                w.writerow([x["asset"], cands[k][0], f"{x['dev_sr'][k]:.3f}", f"{x['hold_sr'][k]:.3f}",
                            x["dev_trades"][k], f"{x['dev_ret'][k]:.3f}", f"{x['hold_ret'][k]:.3f}",
                            f"{x['bh_dev']:.3f}", f"{x['bh_hold']:.3f}"])

    print(f"{n} candidates x {len(assets)} assets. Sharpe shown as dev [holdout]; B&H = buy and hold.")
    print(f"{'asset':9} {'B&H':>13} {'best on dev':>13} {'DSR':>5} {'PBO':>5} {'WF':>5}  best candidate")
    for x in res:
        k = x["pick"]
        print(f"{x['asset']:9} {x['bh_dev']:5.2f} [{x['bh_hold']:5.2f}] {x['dev_sr'][k]:5.2f} "
              f"[{x['hold_sr'][k]:5.2f}] {x['dsr']:5.2f} {x['pbo']:5.2f} {x['wf']:5.2f}  {cands[k][0]}")

    if len(res) > 1:
        dev_pct = np.array([np.argsort(np.argsort(x["dev_sr"])) / (n - 1) for x in res])
        hold_pct = np.array([np.argsort(np.argsort(x["hold_sr"])) / (n - 1) for x in res])
        trades = np.median([x["dev_trades"] for x in res], axis=0)
        score = np.where(trades >= args.min_trades, dev_pct.mean(axis=0), -1.0)
        def ranks(v: np.ndarray) -> np.ndarray:
            return v.argsort().argsort()

        rho = float(np.corrcoef(ranks(dev_pct.mean(axis=0)), ranks(hold_pct.mean(axis=0)))[0, 1])
        hold = np.array([x["hold_sr"] for x in res])
        bh = np.array([x["bh_hold"] for x in res])[:, None]
        print("\nCross-asset ranking (chosen on dev only; holdout columns are the test):")
        print(f"{'dev pct':>7} {'hold pct':>8} {'med hold SR':>11} {'beat B&H':>8} {'SR>0':>5}  candidate")
        for k in np.argsort(-score)[:8]:
            beat, pos = int((hold[:, k] > bh[:, 0]).sum()), int((hold[:, k] > 0).sum())
            print(f"{dev_pct[:, k].mean():7.2f} {hold_pct[:, k].mean():8.2f} {np.median(hold[:, k]):11.2f} "
                  f"{beat:4d}/{len(res):<3d} {pos:2d}/{len(res):<2d} {cands[k][0]}")
        print(f"Spearman(dev rank, holdout rank) across candidates: {rho:.2f} "
              "(near 0 = past ranking does not carry forward)")
    print(f"Full table: {args.out}")


if __name__ == "__main__":
    main()
