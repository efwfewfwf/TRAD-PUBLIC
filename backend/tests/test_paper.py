from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from trad import server
from trad.data import feeds
from trad.data.quotes import snapshot
from trad.domain.types import D
from trad.paper import Account, Command, Desk, Setup, advance, describe, evaluate, prepare
from trad.strategy.program import PROGRAMS, above, below, preset

ALWAYS = preset("測試進場", "", [], [above("close", 0)], [below("close", 0)])


def test_replay_matches_public_backtest_and_fill_timing() -> None:
    settings = Setup(program=PROGRAMS[3], fee_bps=19, slip_bps=9)
    account = prepare(settings, "replay")
    assert not evaluate(account).fills
    full = advance(account, 364)
    replay = evaluate(full)
    normal = server.simulate(settings.model_copy(update={"count": 365})).result
    assert replay.fills and replay.bars == normal.bars
    assert replay.fills == normal.fills
    assert replay.equity_curve == normal.equity_curve
    assert replay.trial_balance == normal.trial_balance
    assert replay.journal_entries == normal.journal_entries
    entry = replay.fills[0]
    idx = next(i for i, bar in enumerate(replay.bars) if bar.ts_event == entry.ts_filled)
    prefix = full.model_copy(update={"bars": full.bars[:idx], "remaining": 1})
    signal = describe(prefix)
    assert signal["pending"] == "BUY" and not signal["fills"]
    assert signal["entry"] and all(c["ok"] for c in signal["entryChecks"])
    assert evaluate(advance(prefix)).fills[0] == entry


def test_replay_controls_and_persistence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "account.json"
    monkeypatch.setattr(server, "desk", Desk(path))
    client = TestClient(server.app)
    body = {"asset": "BTC", "program": ALWAYS.model_dump(mode="json")}
    assert client.get("/api/paper").json()["account"] is None
    assert client.post("/api/paper/preview?mode=replay", json=body).status_code == 200
    assert not path.exists()
    start = client.post("/api/paper/start?mode=replay", json=body)
    assert start.status_code == 200
    assert client.post("/api/paper/start?mode=replay", json=body).status_code == 422
    acc = start.json()["account"]
    assert acc["pending"] == "BUY" and not acc["fills"]
    cmd = {"token": acc["token"], "action": "step"}
    next_account = client.post("/api/paper/control", json=cmd).json()["account"]
    assert len(next_account["fills"]) >= 1
    assert client.post("/api/paper/control", json=cmd).status_code == 422
    assert Desk(path).read()["account"] == next_account
    assert (
        client.post("/api/paper/control", json={"token": acc["token"], "action": "reset"}).status_code
        == 422
    )
    reset = client.post("/api/paper/control", json={"token": next_account["token"], "action": "reset"})
    assert reset.json()["account"] is None and not path.exists()


def test_live_no_prestart_fills_gap_and_pause(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bars = snapshot("BTC")[0][-100:]
    index = 72
    broken = False

    def history(asset: str, tf: str, count: int, minute: int) -> tuple[*feeds.History, str]:
        if broken:
            return bars[index - count : index - 2] + (bars[index - 1],), (), "Binance"
        return bars[index - count : index], (), "Binance"

    monkeypatch.setattr(feeds, "now", lambda: bars[index - 1].ts_init + 500)
    monkeypatch.setattr(feeds, "history", history)
    desk = Desk(tmp_path / "paper.json")
    config = Setup(program=ALWAYS, stop=5)
    initial = desk.start(config, "live")["account"]
    assert initial["count"] == 0 and not initial["pending"] and not initial["fills"]
    index += 1
    desk.sync()
    pending = desk.read()["account"]
    assert pending["pending"] == "BUY" and not pending["fills"]
    paused = desk.control(Command(action="pause", token=pending["token"]))["account"]
    index += 2
    desk.sync()
    assert desk.read()["account"] == paused
    desk.control(Command(action="resume", token=paused["token"]))
    desk.sync()
    assert not desk.read()["account"]["fills"]
    index += 2
    desk.sync()
    assert not desk.read()["account"]["fills"]
    assert desk.read()["account"]["pending"] == "BUY"
    index += 1
    broken = True
    desk.sync()
    assert desk.read()["warning"] and not desk.read()["account"]["fills"]
    index += 1
    broken = False
    desk.sync()
    synced = desk.read()
    assert not synced["warning"] and synced["account"]["fills"]
    assert synced["account"]["fills"][-1]["time"] == bars[index - 2].ts_event
    desk.sync()
    assert desk.read() == synced
    assert Desk(desk.path).read()["account"] == synced["account"]


def test_no_live_snapshot_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(asset: str, tf: str, count: int, minute: int) -> tuple[*feeds.History, str]:
        raise ValueError("行情中斷")

    monkeypatch.setattr(feeds, "history", missing)
    with pytest.raises(ValueError, match="行情中斷"):
        prepare(Setup(program=ALWAYS), "live")
    with pytest.raises(ValueError):
        prepare(Setup(program=ALWAYS, csv="test"), "live")
    with pytest.raises(ValueError):
        prepare(Setup(program=ALWAYS, leverage=2), "live")


def test_perpetual_paper_funding_and_reload() -> None:
    config = Setup(asset="PERP:BTC/USDT", program=ALWAYS, leverage=3, stop=5)
    bars = snapshot("BTC")[0][-65:]
    account = Account(
        mode="live",
        settings=config,
        instrument=feeds.resolve(config.asset),
        source="Binance",
        created=bars[54].ts_init,
        bars=tuple(replace(b, funding_rate=D("0.001"), funding_open_unit=D("0.01")) for b in bars),
        actions=(),
    )
    result = evaluate(account)
    assert result.trial_balance.is_balanced
    assert any(e.event_type == "FUNDING_EXPENSE" for e in result.journal_entries)
    assert describe(Account.model_validate_json(account.model_dump_json())) == describe(account)


def test_inspecting_a_candle_matches_the_original_signal() -> None:
    prefix = advance(prepare(Setup(program=PROGRAMS[0]), "replay"), 45)
    previous = describe(prefix)
    later = describe(advance(prefix, 20))
    candle = next(c for c in later["candles"] if c["end"] == previous["closeTime"])
    for key in ("entry", "exit", "entryChecks", "exitChecks"):
        assert candle[key] == previous[key]
    assert not candle["warmup"]
    assert later["equity"][-1]["value"] == pytest.approx(float(later["nav"]), abs=0.000001)


def test_pause_between_sessions_cancels_pending_order() -> None:
    settings = Setup(program=ALWAYS, asset="AAPL")
    bars = snapshot("AAPL")[0][-100:]
    warm = settings.strategy().warmup_bars
    split = next(i for i in range(warm + 1, len(bars)) if bars[i].ts_event > bars[i - 1].ts_init + 2000)
    start = bars[split - 1].ts_init
    account = Account(
        mode="live",
        settings=settings,
        instrument=feeds.resolve(settings.asset),
        source="Yahoo Finance",
        created=start - 100,
        bars=bars[:split],
        actions=(),
    )
    assert describe(account)["pending"] == "BUY"
    account.pauses = ((start + 100, start + 200),)
    assert describe(account)["pending"] is None
    account.bars = bars[: split + 1]
    r = describe(account)
    assert not r["fills"] and r["pending"] == "BUY"
