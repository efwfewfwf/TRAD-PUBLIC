from dataclasses import replace
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from trad.data import feeds
from trad.server import app, load_bars

client = TestClient(app)


def test_journal_reconciles_to_report() -> None:
    for asset in ("BTC", "2330.TW", "AAPL"):
        result = client.post("/api/backtest", json={"asset": asset}).json()
        balance = result["trial_balance"]
        entries = result["journal_entries"]
        assert balance["is_balanced"]
        assert abs(Decimal(balance["nav"]) - Decimal(result["ending_equity"])) <= Decimal("0.0000005")
        assert entries[0]["event_type"] == "CAPITAL_DEPOSIT"
        assert entries[0]["ts_booked"] < result["bars"][0]["ts_event"]
        assert len({e["entry_id"] for e in entries}) == len(entries)
        total = Decimal(0)
        for entry in entries:
            lines = entry["postings"]
            assert all(isinstance(p["debit"], str) and isinstance(p["credit"], str) for p in lines)
            debit = sum(Decimal(p["debit"]) for p in lines)
            assert debit == sum(Decimal(p["credit"]) for p in lines)
            total += debit
        assert total == Decimal(balance["total_debits"]) == Decimal(balance["total_credits"])


def test_journal_without_fills() -> None:
    data = client.post("/api/backtest", json={"count": 20, "capital": 100, "asset": "AAPL"}).json()
    assert not data["trades"]
    entries = data["journal_entries"]
    assert entries[0]["event_type"] == "CAPITAL_DEPOSIT"
    assert all(e["event_type"] == "CASH_INTEREST" for e in entries[1:])
    interest = sum(Decimal(e["postings"][0]["debit"]) for e in entries[1:])
    assert Decimal(data["trial_balance"]["cash_balance"]) == 100 + interest


def test_volume_breakout_enters_after_signal() -> None:
    programs = client.get("/api/catalog").json()["programs"]
    program = next(p for p in programs if p["title"] == "多頭排列帶量突破")
    data = client.post("/api/backtest", json={"program": program}).json()
    bars = load_bars()
    assert data["trades"]
    for trade in data["trades"]:
        i = next(idx for idx, b in enumerate(bars) if b.ts_event == trade["entry"])
        signal = bars[i - 1]
        assert signal.ts_init <= trade["entry"]
        assert signal.close > max(b.high for b in bars[i - 21 : i - 1])
        assert signal.volume > Decimal("1.5") * sum(b.volume for b in bars[i - 50 : i]) / 50
        fast = sum(b.close for b in bars[i - 50 : i]) / 50
        medium = sum(b.close for b in bars[i - 150 : i]) / 150
        slow = sum(b.close for b in bars[i - 200 : i]) / 200
        assert signal.close > fast > medium > slow > sum(b.close for b in bars[i - 220 : i - 20]) / 200


def test_pullback_signals_use_previous_close() -> None:
    programs = client.get("/api/catalog").json()["programs"]
    for title in ("短線回升 · RSI 2", "布林下軌回歸"):
        program = next(p for p in programs if p["title"] == title)
        data = client.post("/api/backtest", json={"program": program}).json()
        bars = data["bars"]
        assert data["trades"]
        for trade in data["trades"]:
            i = next(idx for idx, b in enumerate(bars) if b["ts_event"] == trade["entry"])
            assert i > 0
            signal = bars[i - 1]
            assert signal["ts_init"] <= trade["entry"]
            if title == "短線回升 · RSI 2":
                assert signal["close"] > signal["ma"] and signal["rsi2.value"] < 10
            else:
                assert signal["close"] < signal["band.lower"]
                assert signal["strength.value"] < 26 and signal["rsi.value"] < 38


def test_perpetual_journal_with_funding(monkeypatch: pytest.MonkeyPatch) -> None:
    history = tuple(
        replace(b, funding_rate=Decimal("0.0001"), funding_open_unit=Decimal("0.1"))
        for b in load_bars()[-1320:]
    )

    def fixture(asset: str, tf: str, count: int, minute: int) -> tuple[*feeds.History, str]:
        return history, (), "Binance"

    monkeypatch.setattr(feeds, "history", fixture)
    programs = client.get("/api/catalog").json()["programs"]
    program = next(p for p in programs if p["title"] == "多頭排列帶量突破")
    payload = {"asset": "PERP:BTC/USDT", "program": program, "leverage": 20, "stop": 5}
    data = client.post("/api/backtest", json=payload).json()
    assert data["trades"] and all(1 <= t["leverage"] < 20 for t in data["trades"])
    assert any(e["event_type"] == "FUNDING_EXPENSE" for e in data["journal_entries"])
    tb = data["trial_balance"]
    assert tb["is_balanced"]
    assert abs(Decimal(tb["nav"]) - Decimal(data["ending_equity"])) <= Decimal("0.0000005")
