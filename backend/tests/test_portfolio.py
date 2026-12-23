import json

import pytest
from fastapi.testclient import TestClient

from trad.analytics.portfolio import combine
from trad.server import app

DAY = 86_400_000


def test_combine_waits_for_every_asset_then_averages() -> None:
    a = [(i * DAY, 100.0 * 1.01**i) for i in range(6)]  # +1% every bar from day 0
    b = [(i * DAY, 100.0 * 0.99 ** (i - 2)) for i in range(2, 6)]  # -1% every bar, starts on day 2
    out = combine({"A": a, "B": b}, {"A": a, "B": b}, ann=365)
    assert out["start"] == 2 * DAY
    assert out["times"] == [3 * DAY, 4 * DAY, 5 * DAY]
    assert out["equity"] == pytest.approx([1.0, 1.0, 1.0])  # (+1% + -1%) / 2 each bar
    assert out["equity"] == out["benchmark"]
    assert out["corr"] == pytest.approx(0.0)  # constant returns: no variance, no correlation claim
    assert [y["year"] for y in out["years"]] == [1970]


def test_combine_rejects_no_overlap() -> None:
    a = [(0, 1.0), (DAY, 1.1)]
    b = [(5 * DAY, 1.0), (6 * DAY, 1.1)]
    with pytest.raises(ValueError):
        combine({"A": a, "B": b}, {"A": a, "B": b}, ann=365)


def test_portfolio_endpoint() -> None:
    client = TestClient(app)
    out = client.post("/api/portfolio", json={"assets": ["BTC", "ETH", "SOL"], "years": 1}).json()
    json.dumps(out, allow_nan=False)
    assert [a["asset"] for a in out["assets"]] == ["BTC", "ETH", "SOL"]
    assert all(a["offline"] for a in out["assets"])  # snapshot path: deterministic, no network
    assert len(out["times"]) == len(out["equity"]) == len(out["benchmark"]) > 300
    assert out["times"] == sorted(out["times"])
    assert -1 <= out["corr"] <= 1 and -1 <= out["benchmark_corr"] <= 1
    assert out["strategy_stats"]["drawdown"] <= 0
    assert out["currency"] == "USDT"


@pytest.mark.parametrize(
    "body",
    [
        {"assets": ["BTC"]},
        {"assets": ["BTC", "BTC"]},
        {"assets": ["BTC", "AAPL"]},
        {"assets": ["BTC", "SPOT:ADA/BTC"]},
        {"assets": ["BTC", "ETH"], "csv": "timestamp,open,high,low,close,volume\n"},
        {"assets": ["BTC"] * 9},
    ],
)
def test_portfolio_rejects(body: dict[str, object]) -> None:
    assert TestClient(app).post("/api/portfolio", json=body).status_code == 422


def test_matrix_ignores_flat_returns_and_uses_common_dates() -> None:
    curve = [(i * DAY, v) for i, v in enumerate([1., 1.1, 1.2, 1., 1.3, 1.5])]
    other = [(t, v * 2) for t, v in curve]
    flat = [(t, 1.) for t, _ in curve if t != DAY]
    data = {"A": curve, "B": other, "C": flat}
    matrix = combine(data, data, ann=365)["strategy_matrix"]
    assert matrix["observations"] == 4
    assert matrix["cells"][1][0] == pytest.approx(1.)
    assert matrix["cells"][2] == [None, None, None]
