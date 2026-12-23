"""One local, simulated account. Only closed public candles enter the execution engine."""

import math
import threading
import uuid
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from trad.data import feeds
from trad.data.adjuster import build_causal_adjusted_frame
from trad.data.quotes import instrument, snapshot
from trad.domain.models import Bar, CorporateAction, Instrument
from trad.domain.types import D, MarketType, timeframe_to_ms
from trad.engine.backtester import BacktestResult, run_backtest
from trad.settings import Settings
from trad.strategy.dsl import RuleGroup
from trad.strategy.program import Program

Mode = Literal["live", "replay"]
CRYPTO = (MarketType.CRYPTO_SPOT, MarketType.CRYPTO_PERP)


class Setup(Settings):
    @property
    def selected(self) -> Program:
        if self.program is None:
            raise ValueError("請選擇策略。")
        return self.program


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["pause", "resume", "step", "reset"]
    token: str
    steps: int = Field(default=1, ge=1, le=365)


class Account(BaseModel):
    token: str = Field(default_factory=lambda: uuid.uuid4().hex)
    mode: Mode
    settings: Setup
    instrument: Instrument
    source: str
    created: int
    bars: tuple[Bar, ...]
    actions: tuple[CorporateAction, ...]
    remaining: int = 0
    paused_at: int | None = None
    pauses: tuple[tuple[int, int], ...] = ()

    def enabled(self, opening: int, closing: int) -> bool:
        if self.mode == "replay":
            return True
        if closing <= self.created or (self.paused_at and closing >= self.paused_at):
            return False
        return not any(opening < end and closing >= start for start, end in self.pauses)


def _check_feed(bars: tuple[Bar, ...], inst: Instrument, tf: str, now: int) -> None:
    if not bars or any(b.ts_init > now or b.symbol != inst.symbol or b.timeframe != tf for b in bars):
        raise ValueError("尚無可用的已收盤行情。")
    if any(b.ts_event < a.ts_init for a, b in zip(bars, bars[1:], strict=False)):
        raise ValueError("行情時間重複或順序錯誤，已停止更新。")
    if inst.market in CRYPTO:
        step = timeframe_to_ms(tf)
        if bars[-1].ts_init != now // step * step:
            raise ValueError("行情尚未更新至最近收盤，待資料補齊後重試。")
        if any(b.ts_init - b.ts_event != step for b in bars) or any(
            b.ts_event != a.ts_init for a, b in zip(bars, bars[1:], strict=False)
        ):
            raise ValueError("行情缺少 K 棒，等待完整資料。")


def _actions(actions: tuple[CorporateAction, ...], bars: tuple[Bar, ...]) -> tuple[CorporateAction, ...]:
    return tuple(a for a in actions if bars[0].ts_event < a.ex_ts <= bars[-1].ts_event)


def prepare(settings: Setup, mode: Mode) -> Account:
    if settings.csv is not None or settings.count or settings.start_date or settings.end_date:
        raise ValueError("模擬交易不使用匯入檔或自訂回測區間。")
    tf, asset = settings.timeframe, settings.asset
    inst = instrument(asset) if mode == "replay" else feeds.resolve(asset)
    settings.costs(inst)
    settings.selected.compile()
    warmup = settings.strategy().warmup_bars
    now = feeds.now()
    remaining = 0
    if mode == "replay":
        if tf != "1d":
            raise ValueError("內附行情試跑僅提供日線。")
        history, actions = snapshot(asset)
        remaining = min(364, len(history) - warmup - 1)
        if remaining < 1:
            raise ValueError("內附日線不足以暖機。")
        bars = history[-(remaining + warmup + 1) : -remaining]
        source = "內附日線"
    else:
        history, actions, source = feeds.history(asset, tf, warmup + 1, now // 60000)
        bars = history[-(warmup + 1) :]
        _check_feed(bars, inst, tf, now)
        if len(bars) <= warmup:
            raise ValueError(f"已收盤行情不足，至少需要 {warmup + 1} 根才能啟動。")
    return Account(
        mode=mode,
        settings=settings,
        instrument=inst,
        source=source,
        created=now,
        bars=bars,
        actions=_actions(actions, bars),
        remaining=remaining,
    )


def advance(account: Account, steps: int = 1) -> Account:
    last = account.bars[-1]
    config = account.settings
    if account.mode == "replay":
        if not account.remaining:
            raise ValueError("這次試跑已結束。")
        history, actions = snapshot(config.asset)
        if not any(b.ts_event == last.ts_event and b == last for b in history):
            raise ValueError("內附資料已變更，請重新開始試跑。")
        history = tuple(b for b in history if b.ts_event > last.ts_event)[:steps]
        if not history:
            raise ValueError("沒有可供試跑的日線。")
    else:
        now = feeds.now()
        gap = max(0, now - last.ts_init) // timeframe_to_ms(config.timeframe)
        want = min(3000, max(5, gap + 3))
        history, actions, source = feeds.history(config.asset, config.timeframe, want, now // 60000)
        if source != account.source:
            raise ValueError("行情來源已切換，等待原來源恢復後再繼續。")
        _check_feed(history, account.instrument, config.timeframe, now)
        if not any(b.ts_event == last.ts_event and b.close == last.close for b in history):
            raise ValueError("無法接續前次行情，請檢查行情或重設模擬帳戶。")
        history = tuple(b for b in history if b.ts_event > last.ts_event)
        if not history:
            return account
    added = tuple(a for a in actions if last.ts_event < a.ex_ts <= history[-1].ts_event)
    return account.model_copy(
        update={
            "bars": account.bars + history,
            "actions": account.actions + added,
            "remaining": max(0, account.remaining - len(history)),
        }
    )


def evaluate(account: Account) -> BacktestResult:
    settings = account.settings
    result = run_backtest(
        account.bars,
        settings.strategy(),
        instrument=account.instrument,
        initial_capital=D(settings.capital),
        cost_profile=settings.costs(account.instrument),
        actions=account.actions,
        paper_active=account.enabled,
    )
    if not result.trial_balance.is_balanced:
        raise ValueError("模擬帳戶借貸不平衡，已停止更新。")
    return result


def describe(account: Account) -> dict[str, Any]:
    r = evaluate(account)
    bar = r.bars[-1]
    cfg = account.settings.strategy()
    frame = build_causal_adjusted_frame(r.bars, account.actions)
    ev = r.evaluation

    def operand(key: str, idx: int) -> float | None:
        series = ev.indicator_series.get(key)
        if idx < 0:
            return None
        value = float(series[idx] if series is not None else frame[key][idx])
        return value if math.isfinite(value) else None

    def conditions(group: RuleGroup, prefix: str, i: int) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        rules = account.settings.selected.entry if prefix == "EntryLong" else account.settings.selected.exit
        for leaf, rule in zip(group.conditions, rules.rules, strict=True):
            trace = ev.condition_traces[f"{prefix}: {leaf.display_label()}"]
            rows.append(
                {
                    "ok": bool(trace[i]),
                    "left": operand(rule.left, i),
                    "right": operand(rule.right, i - rule.lag)
                    if isinstance(rule.right, str)
                    else rule.right,
                }
            )
        return rows

    def signals(i: int) -> dict[str, Any]:
        return {
            "entry": bool(ev.entry_long[i]),
            "exit": bool(ev.exit_long[i]),
            "entryChecks": conditions(cfg.entry_long, "EntryLong", i),
            "exitChecks": conditions(cfg.exit_long, "ExitLong", i),
        }

    tb = r.trial_balance
    qty = r.equity_curve[-1].position_qty
    last_order = r.pending_order
    if last_order and any(start >= last_order.ts_submitted for start, _ in account.pauses):
        last_order = None
    complete = account.mode == "replay" and account.remaining == 0
    paused = account.paused_at is not None
    fills = [
        dict(
            time=f.ts_filled,
            side=f.side.value,
            price=str(f.fill_price),
            qty=str(f.qty),
            fee=str(f.commission + f.tax),
            slip=str(f.slippage_cost),
            reason=f.reason,
        )
        for f in reversed(r.fills)
    ]
    return {
        "token": account.token,
        "mode": account.mode,
        "paused": paused,
        "complete": complete,
        "remaining": account.remaining,
        "settings": account.settings.model_dump(mode="json"),
        "created": account.created,
        "source": account.source,
        "currency": r.currency,
        "symbol": r.symbol,
        "precision": max(2, account.instrument.price_decimals)
        if account.mode == "live" and account.settings.asset in feeds.DIRECTORY
        else (6 if r.market in CRYPTO and min(b.low for b in r.bars) < D("10") else 2),
        "closeTime": bar.ts_init,
        "close": str(bar.close),
        "count": len(r.bars) - r.active_start_index - int(account.mode == "live"),
        "nav": str(tb.nav),
        "cash": str(tb.cash_balance),
        "unrealized": str(tb.unrealized_pnl),
        "realized": str(tb.realized_pnl),
        "expenses": str(tb.total_expenses),
        "qty": str(qty),
        "average": str(tb.long_inventory_cost / qty) if qty else None,
        **signals(len(r.bars) - 1),
        "equity": [
            {"time": x.ts_event // 1000, "value": float(x.net_equity)}
            for x in r.equity_curve[r.active_start_index :]
        ],
        "pending": last_order.side.value if last_order and not paused and not complete else None,
        "fills": fills,
        "candles": [
            dict(
                time=b.ts_event // 1000,
                open=float(b.open),
                high=float(b.high),
                low=float(b.low),
                close=float(b.close),
                end=b.ts_init,
                warmup=i < r.active_start_index
                or (account.mode == "live" and b.ts_init <= account.created),
                **signals(i),
            )
            for i, b in enumerate(r.bars[-150:], start=max(0, len(r.bars) - 150))
        ],
    }


class Desk:
    """Persist the exact input prefix, replay it after restart and publish atomic updates."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.RLock()
        self.account: Account | None = None
        self.report: dict[str, Any] | None = None
        self.warning = ""
        self.checked = 0
        self.loaded = False

    def _load(self) -> None:
        if not self.loaded and self.path.exists():
            saved = Account.model_validate_json(self.path.read_bytes())
            self.report = describe(saved)
            self.account = saved
        self.loaded = True

    def read(self) -> dict[str, Any]:
        with self.lock:
            self._load()
            return {"account": self.report, "warning": self.warning, "checked": self.checked}

    def _commit(self, account: Account) -> dict[str, Any]:
        report = describe(account)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(account.model_dump_json(), encoding="utf8")
        temp.replace(self.path)
        self.account, self.report = account, report
        self.warning = ""
        self.checked = feeds.now()
        return self.read()

    def start(self, settings: Setup, mode: Mode) -> dict[str, Any]:
        with self.lock:
            self._load()
            if self.account:
                raise ValueError("已有模擬帳戶，請先重設。")
            return self._commit(prepare(settings, mode))

    def control(self, cmd: Command) -> dict[str, Any]:
        with self.lock:
            self._load()
            prev = self.account
            if not prev or prev.token != cmd.token:
                raise ValueError("模擬帳戶已更新，請重新整理。")
            if cmd.action == "reset":
                self.path.unlink(missing_ok=True)
                self.account, self.report, self.warning, self.checked = None, None, "", 0
                return self.read()
            now = feeds.now()
            if cmd.action == "step" and prev.mode == "replay" and not prev.paused_at:
                new = advance(prev, cmd.steps)
            elif cmd.action == "pause" and prev.mode == "live" and not prev.paused_at:
                new = prev.model_copy(update={"paused_at": now})
            elif cmd.action == "resume" and prev.paused_at:
                pauses = prev.pauses + ((prev.paused_at, now),)
                new = prev.model_copy(update={"paused_at": None, "pauses": pauses})
            else:
                raise ValueError("目前無法執行此操作。")
            new.token = uuid.uuid4().hex
            result = self._commit(new)
            if cmd.action == "resume":
                self.checked = 0
            return result

    def sync(self) -> None:
        with self.lock:
            self._load()
            prev = self.account
            if not prev or prev.mode != "live" or prev.paused_at:
                return
            now = feeds.now()
            if self.checked // 60000 == now // 60000:
                return
            if prev.instrument.market in CRYPTO:
                step = timeframe_to_ms(prev.settings.timeframe)
                if prev.bars[-1].ts_init >= now // step * step:
                    return
            self.checked = now
        try:
            changed = advance(prev)
            with self.lock:
                if self.account is prev:
                    if changed is not prev:
                        self._commit(changed)
                    self.warning = ""
        except (ValueError, ArithmeticError, KeyError, TypeError, IndexError, OSError) as exc:
            with self.lock:
                if self.account is prev:
                    self.warning = str(exc) if isinstance(exc, ValueError) else "同步中斷，將自動重試。"
