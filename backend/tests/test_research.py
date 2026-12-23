from dataclasses import replace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from trad.analytics.research import drawdown_path, scenarios, walk_forward
from trad.server import Settings, app, simulate
from trad.strategy.program import PROGRAMS

client = TestClient(app)


def test_drawdown_uses_running_peaks_and_recovery() -> None:
    stats = drawdown_path(np.array([100, 115, 150, 90, 140, 155, 145]))
    assert stats["drawdown"] == pytest.approx(-0.40)
    assert (stats["peak"], stats["trough"], stats["recovery"]) == (2, 3, 5)
    assert drawdown_path(np.array([100, 99, 95]))["recovery"] is None


def test_risk_resampling_uses_net_returns() -> None:
    r = simulate(Settings(program=PROGRAMS[3], count=365)).result
    stats = scenarios(r, 60, 5)
    assert stats == scenarios(r, 60, 5)
    assert stats["equity"][-1] == float(r.equity_curve[-1].net_equity)
    assert len(stats["bands"]) == 3 and all(len(x) == 61 for x in stats["bands"])
    for a, b, c in zip(*stats["bands"], strict=True):
        assert a <= b <= c
    assert stats["dd10"] <= stats["median_dd"] <= 0
    assert 0 <= stats["loss"] <= 1
    assert client.post("/api/research", json={"tool": "risk", "count": 20}).status_code == 422


def test_radar_uses_closed_conditions() -> None:
    prog = PROGRAMS[0]
    out = client.post("/api/research", json={"tool": "radar", "program": prog.model_dump()}).json()
    r = simulate(Settings(program=prog, count=96)).result
    assert out["closed"] == r.bars[-1].ts_init and out["offline"]
    assert out["entry"] == bool(r.evaluation.entry_long[-1])
    assert [c["ok"] for c in out["conditions"]] == [
        bool(a[-1]) for a in r.evaluation.condition_traces.values()
    ]


def test_walk_forward_never_selects_on_future_candles() -> None:
    cfg = Settings(count=240, program=PROGRAMS[3])
    run = simulate(cfg)
    original = walk_forward(run.result, cfg, "stop", run.inst, run.dividends)
    folds = original["folds"]
    assert [f["train_size"] for f in folds] == [120, 160, 200]
    assert sum(f["test_size"] for f in folds) == 120
    assert folds[0]["end"] < folds[1]["start"] <= folds[1]["end"] < folds[2]["start"]
    bars = tuple(
        replace(b, high=b.high * 2, close=b.close * 2) if b.ts_event >= folds[1]["start"] else b
        for b in run.bars
    )
    changed = walk_forward(replace(run.result, bars=bars), cfg, "stop", run.inst, run.dividends)
    assert changed["folds"][0] == folds[0]
    assert changed["folds"][1]["samples"] == folds[1]["samples"]
    assert changed["folds"][1]["pick"] == folds[1]["pick"]
    assert client.post("/api/research", json={"tool": "walk", "count": 90}).status_code == 422
