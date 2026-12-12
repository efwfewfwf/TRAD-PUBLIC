"""CPA-grade Double-Entry Bookkeeping Ledger with Daily Trial Balance & NAV Reconciliation."""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from trad.accounting.coa import (
    ACCOUNT_CATEGORIES,
    DEBIT_NORMAL_CATEGORIES,
    AccountCategory,
    AccountCode,
)
from trad.accounting.lots import SymbolLotBook
from trad.domain.models import CorporateAction, Fill
from trad.domain.types import CostBasisMethod, D, Side


class AccountingIntegrityError(RuntimeError):
    """Raised immediately whenever double-entry balance, NAV identity, or Tax Lot parity fails."""


@dataclass(frozen=True)
class Posting:
    account: AccountCode
    currency: str
    debit: Decimal
    credit: Decimal
    symbol: str | None = None

    def __post_init__(self) -> None:
        if type(self.debit) is not Decimal or type(self.credit) is not Decimal:
            raise AccountingIntegrityError("Posting amounts must be strict Decimal")
        if self.debit < Decimal("0") or self.credit < Decimal("0"):
            raise AccountingIntegrityError("Posting debit/credit must be non-negative")
        if self.debit > Decimal("0") and self.credit > Decimal("0"):
            raise AccountingIntegrityError("Single posting line cannot carry both debit and credit")


@dataclass(frozen=True)
class JournalEntry:
    entry_id: str
    ts_booked: int
    event_type: str
    description: str
    postings: tuple[Posting, ...]
    ref_id: str | None = None
    reverses_entry_id: str | None = None

    def __post_init__(self) -> None:
        if not self.postings:
            raise AccountingIntegrityError("JournalEntry must contain at least two postings")
        total_debit = sum((p.debit for p in self.postings), Decimal("0"))
        total_credit = sum((p.credit for p in self.postings), Decimal("0"))
        if total_debit != total_credit:
            raise AccountingIntegrityError(
                f"Unbalanced JournalEntry {self.entry_id}: debit={total_debit} != credit={total_credit}"
            )


@dataclass(frozen=True)
class TrialBalanceReport:
    is_balanced: bool
    total_debits: Decimal
    total_credits: Decimal
    cash_balance: Decimal
    long_inventory_cost: Decimal
    short_borrow_basis: Decimal
    long_market_value: Decimal
    short_market_value: Decimal
    unrealized_pnl: Decimal
    realized_pnl: Decimal
    dividend_funding_income: Decimal
    total_expenses: Decimal
    slippage_attribution: Decimal
    nav: Decimal


class DoubleEntryLedger:
    """Append-only double-entry general ledger with FIFO / Moving Weighted Average sub-ledgers."""

    def __init__(
        self,
        currency: str = "USD",
        cost_basis: CostBasisMethod = CostBasisMethod.FIFO,
    ) -> None:
        self.currency = currency.upper()
        self.cost_basis = cost_basis
        self._entries: list[JournalEntry] = []
        self._debits: dict[AccountCode, Decimal] = {code: Decimal("0") for code in AccountCode}
        self._credits: dict[AccountCode, Decimal] = {code: Decimal("0") for code in AccountCode}
        self._long_lots: dict[str, SymbolLotBook] = {}
        self._short_lots: dict[str, SymbolLotBook] = {}
        self._seq = 0

    @property
    def entries(self) -> tuple[JournalEntry, ...]:
        return tuple(self._entries)

    def _next_entry_id(self) -> str:
        self._seq += 1
        return f"JE-{self._seq:06d}"

    def _long_book(self, symbol: str) -> SymbolLotBook:
        sym = symbol.upper()
        if sym not in self._long_lots:
            self._long_lots[sym] = SymbolLotBook(sym, self.cost_basis)
        return self._long_lots[sym]

    def _short_book(self, symbol: str) -> SymbolLotBook:
        sym = symbol.upper()
        if sym not in self._short_lots:
            self._short_lots[sym] = SymbolLotBook(sym, self.cost_basis)
        return self._short_lots[sym]

    def position_qty(self, symbol: str) -> Decimal:
        sym = symbol.upper()
        long_q = self._long_lots[sym].total_qty if sym in self._long_lots else Decimal("0")
        short_q = self._short_lots[sym].total_qty if sym in self._short_lots else Decimal("0")
        return long_q - short_q

    def position_avg_cost(self, symbol: str) -> Decimal:
        sym = symbol.upper()
        if sym in self._long_lots and self._long_lots[sym].total_qty > Decimal("0"):
            return self._long_lots[sym].avg_unit_cost
        if sym in self._short_lots and self._short_lots[sym].total_qty > Decimal("0"):
            return self._short_lots[sym].avg_unit_cost
        return Decimal("0")

    def account_balance(self, account: AccountCode) -> Decimal:
        cat = ACCOUNT_CATEGORIES[account]
        dr = self._debits[account]
        cr = self._credits[account]
        if cat in DEBIT_NORMAL_CATEGORIES:
            return dr - cr
        return cr - dr

    def _record_entry(
        self,
        *,
        ts_booked: int,
        event_type: str,
        description: str,
        postings: list[Posting],
        ref_id: str | None = None,
        reverses_entry_id: str | None = None,
    ) -> JournalEntry:
        active_postings = tuple(p for p in postings if p.debit > Decimal("0") or p.credit > Decimal("0"))
        entry = JournalEntry(
            entry_id=self._next_entry_id(),
            ts_booked=ts_booked,
            event_type=event_type,
            description=description,
            postings=active_postings,
            ref_id=ref_id,
            reverses_entry_id=reverses_entry_id,
        )
        self._entries.append(entry)
        for p in entry.postings:
            self._debits[p.account] += p.debit
            self._credits[p.account] += p.credit
        return entry

    def deposit_capital(
        self, amount: Decimal, *, ts_booked: int, note: str = "Initial Capital"
    ) -> JournalEntry:
        amt = D(amount)
        if amt <= Decimal("0"):
            raise ValueError("Capital deposit amount must be positive")
        return self._record_entry(
            ts_booked=ts_booked,
            event_type="CAPITAL_DEPOSIT",
            description=note,
            postings=[
                Posting(AccountCode.CASH, self.currency, debit=amt, credit=Decimal("0")),
                Posting(AccountCode.PAID_IN_CAPITAL, self.currency, debit=Decimal("0"), credit=amt),
            ],
        )

    def book_fill(self, fill: Fill) -> tuple[JournalEntry, Decimal]:
        """Book an executed order Fill and return `(journal_entry, gross_realized_pnl_delta)`."""
        sym = fill.symbol.upper()
        qty = D(fill.qty)
        price = D(fill.fill_price)
        comm = D(fill.commission)
        tax = D(fill.tax)
        slip = D(fill.slippage_cost)
        notional = qty * price

        postings: list[Posting] = []
        gross_realized = Decimal("0")

        if fill.side == Side.BUY:
            short_book = self._short_book(sym)
            cover_qty = min(short_book.total_qty, qty)
            open_long_qty = qty - cover_qty

            relieved_short = short_book.relieve(cover_qty) if cover_qty > Decimal("0") else Decimal("0")
            if cover_qty > Decimal("0"):
                gross_realized = relieved_short - (cover_qty * price)

            new_long_cost = open_long_qty * price
            if open_long_qty > Decimal("0"):
                self._long_book(sym).add(open_long_qty, new_long_cost, fill.ts_filled)

            cash_out = notional + comm + tax
            if relieved_short > Decimal("0"):
                postings.append(
                    Posting(
                        AccountCode.BORROW_LIABILITY,
                        self.currency,
                        debit=relieved_short,
                        credit=Decimal("0"),
                        symbol=sym,
                    )
                )
            if new_long_cost > Decimal("0"):
                postings.append(
                    Posting(
                        AccountCode.INVENTORY,
                        self.currency,
                        debit=new_long_cost,
                        credit=Decimal("0"),
                        symbol=sym,
                    )
                )
            if comm > Decimal("0"):
                postings.append(
                    Posting(
                        AccountCode.COMMISSION_EXPENSE,
                        self.currency,
                        debit=comm,
                        credit=Decimal("0"),
                        symbol=sym,
                    )
                )
            if tax > Decimal("0"):
                postings.append(
                    Posting(
                        AccountCode.TAX_EXPENSE, self.currency, debit=tax, credit=Decimal("0"), symbol=sym
                    )
                )
            if cash_out > Decimal("0"):
                postings.append(
                    Posting(
                        AccountCode.CASH, self.currency, debit=Decimal("0"), credit=cash_out, symbol=sym
                    )
                )
        else:
            # SELL
            long_book = self._long_book(sym)
            close_long_qty = min(long_book.total_qty, qty)
            open_short_qty = qty - close_long_qty

            relieved_long = (
                long_book.relieve(close_long_qty) if close_long_qty > Decimal("0") else Decimal("0")
            )
            if close_long_qty > Decimal("0"):
                gross_realized = (close_long_qty * price) - relieved_long

            new_short_basis = open_short_qty * price
            if open_short_qty > Decimal("0"):
                self._short_book(sym).add(open_short_qty, new_short_basis, fill.ts_filled)

            net_cash_delta = notional - comm - tax
            if net_cash_delta > Decimal("0"):
                postings.append(
                    Posting(
                        AccountCode.CASH,
                        self.currency,
                        debit=net_cash_delta,
                        credit=Decimal("0"),
                        symbol=sym,
                    )
                )
            elif net_cash_delta < Decimal("0"):
                postings.append(
                    Posting(
                        AccountCode.CASH,
                        self.currency,
                        debit=Decimal("0"),
                        credit=-net_cash_delta,
                        symbol=sym,
                    )
                )
            if comm > Decimal("0"):
                postings.append(
                    Posting(
                        AccountCode.COMMISSION_EXPENSE,
                        self.currency,
                        debit=comm,
                        credit=Decimal("0"),
                        symbol=sym,
                    )
                )
            if tax > Decimal("0"):
                postings.append(
                    Posting(
                        AccountCode.TAX_EXPENSE, self.currency, debit=tax, credit=Decimal("0"), symbol=sym
                    )
                )
            if relieved_long > Decimal("0"):
                postings.append(
                    Posting(
                        AccountCode.INVENTORY,
                        self.currency,
                        debit=Decimal("0"),
                        credit=relieved_long,
                        symbol=sym,
                    )
                )
            if new_short_basis > Decimal("0"):
                postings.append(
                    Posting(
                        AccountCode.BORROW_LIABILITY,
                        self.currency,
                        debit=Decimal("0"),
                        credit=new_short_basis,
                        symbol=sym,
                    )
                )

        if gross_realized > Decimal("0"):
            postings.append(
                Posting(
                    AccountCode.REALIZED_PNL,
                    self.currency,
                    debit=Decimal("0"),
                    credit=gross_realized,
                    symbol=sym,
                )
            )
        elif gross_realized < Decimal("0"):
            postings.append(
                Posting(
                    AccountCode.REALIZED_PNL,
                    self.currency,
                    debit=-gross_realized,
                    credit=Decimal("0"),
                    symbol=sym,
                )
            )

        if slip > Decimal("0"):
            postings.append(
                Posting(
                    AccountCode.SLIPPAGE_ATTRIBUTION,
                    self.currency,
                    debit=slip,
                    credit=Decimal("0"),
                    symbol=sym,
                )
            )
            postings.append(
                Posting(
                    AccountCode.SLIPPAGE_CONTRA, self.currency, debit=Decimal("0"), credit=slip, symbol=sym
                )
            )

        entry = self._record_entry(
            ts_booked=fill.ts_filled,
            event_type=f"FILL_{fill.side.value}",
            description=f"{fill.side.value} {qty} {sym} @ {price}",
            postings=postings,
            ref_id=fill.fill_id,
        )
        return entry, gross_realized

    def book_corporate_action(self, action: CorporateAction) -> JournalEntry | None:
        sym = action.symbol.upper()
        pos = self.position_qty(sym)
        if pos == Decimal("0"):
            return None

        if action.action_type == "SPLIT":
            if sym in self._long_lots:
                self._long_lots[sym].apply_split(action.split_ratio)
            if sym in self._short_lots:
                self._short_lots[sym].apply_split(action.split_ratio)
            return None

        # DIVIDEND
        amount = abs(pos) * D(action.cash_dividend)
        if amount <= Decimal("0"):
            return None
        if pos > Decimal("0"):
            return self._record_entry(
                ts_booked=action.ex_ts,
                event_type="CASH_DIVIDEND",
                description=f"Cash dividend {action.cash_dividend}/sh on {pos} {sym}",
                postings=[
                    Posting(AccountCode.CASH, self.currency, debit=amount, credit=Decimal("0"), symbol=sym),
                    Posting(
                        AccountCode.DIVIDEND_FUNDING_INCOME,
                        self.currency,
                        debit=Decimal("0"),
                        credit=amount,
                        symbol=sym,
                    ),
                ],
            )
        # Short position pays manufactured dividend
        return self._record_entry(
            ts_booked=action.ex_ts,
            event_type="MANUFACTURED_DIVIDEND_EXPENSE",
            description=f"Short dividend expense {action.cash_dividend}/sh on {pos} {sym}",
            postings=[
                Posting(
                    AccountCode.BORROW_FUNDING_EXPENSE,
                    self.currency,
                    debit=amount,
                    credit=Decimal("0"),
                    symbol=sym,
                ),
                Posting(AccountCode.CASH, self.currency, debit=Decimal("0"), credit=amount, symbol=sym),
            ],
        )

    def book_funding(self, amount: Decimal, *, ts_booked: int, symbol: str) -> JournalEntry | None:
        """Book perpetual swap funding payment (positive = income received, negative = expense paid)."""
        amt = D(amount)
        if amt == Decimal("0"):
            return None
        sym = symbol.upper()
        if amt > Decimal("0"):
            return self._record_entry(
                ts_booked=ts_booked,
                event_type="FUNDING_INCOME",
                description=f"Perp funding income on {sym}",
                postings=[
                    Posting(AccountCode.CASH, self.currency, debit=amt, credit=Decimal("0"), symbol=sym),
                    Posting(
                        AccountCode.DIVIDEND_FUNDING_INCOME,
                        self.currency,
                        debit=Decimal("0"),
                        credit=amt,
                        symbol=sym,
                    ),
                ],
            )
        loss = -amt
        return self._record_entry(
            ts_booked=ts_booked,
            event_type="FUNDING_EXPENSE",
            description=f"Perp funding expense on {sym}",
            postings=[
                Posting(
                    AccountCode.BORROW_FUNDING_EXPENSE,
                    self.currency,
                    debit=loss,
                    credit=Decimal("0"),
                    symbol=sym,
                ),
                Posting(AccountCode.CASH, self.currency, debit=Decimal("0"), credit=loss, symbol=sym),
            ],
        )

    def book_cash_interest(self, amount: Decimal, *, ts_booked: int) -> JournalEntry | None:
        """interest earned on idle cash (Dr cash, Cr dividend/funding income)."""
        amt = D(amount)
        if amt <= Decimal("0"):
            return None
        return self._record_entry(
            ts_booked=ts_booked,
            event_type="CASH_INTEREST",
            description="Interest on idle cash",
            postings=[
                Posting(AccountCode.CASH, self.currency, debit=amt, credit=Decimal("0")),
                Posting(AccountCode.DIVIDEND_FUNDING_INCOME, self.currency, debit=Decimal("0"), credit=amt),
            ],
        )

    def book_reversing_entry(self, entry_id: str, *, ts_booked: int, reason: str) -> JournalEntry:
        """Create an immutable SOX-compliant red-ink reversing entry swapping debits and credits."""
        target = next((e for e in self._entries if e.entry_id == entry_id), None)
        if target is None:
            raise KeyError(f"JournalEntry not found: {entry_id}")
        reversed_postings = [
            Posting(
                account=p.account,
                currency=p.currency,
                debit=p.credit,
                credit=p.debit,
                symbol=p.symbol,
            )
            for p in target.postings
        ]
        return self._record_entry(
            ts_booked=ts_booked,
            event_type="REVERSING_ENTRY",
            description=f"Reversal of {entry_id}: {reason}",
            postings=reversed_postings,
            reverses_entry_id=entry_id,
        )

    def verify_trial_balance(self, mark_prices: Mapping[str, Decimal]) -> TrialBalanceReport:
        """Perform 3-way CPA hard audit: Debits == Credits, Lot Cost == GL, and NAV Asset == Equity."""
        total_debits = sum(self._debits.values(), Decimal("0"))
        total_credits = sum(self._credits.values(), Decimal("0"))
        if total_debits != total_credits:
            raise AccountingIntegrityError(
                f"Trial balance out of balance: debits={total_debits} != credits={total_credits}"
            )

        # Memo slippage pair must net to zero
        memo_net = (
            self._debits[AccountCode.SLIPPAGE_ATTRIBUTION] - self._credits[AccountCode.SLIPPAGE_CONTRA]
        )
        if memo_net != Decimal("0"):
            raise AccountingIntegrityError(f"Slippage memo accounts unaligned: {memo_net}")

        lot_long_cost = sum((b.total_cost for b in self._long_lots.values()), Decimal("0"))
        gl_long_cost = self.account_balance(AccountCode.INVENTORY)
        if lot_long_cost != gl_long_cost:
            raise AccountingIntegrityError(
                f"Long Tax Lots cost ({lot_long_cost}) != GL 1100 Inventory ({gl_long_cost})"
            )

        lot_short_basis = sum((b.total_cost for b in self._short_lots.values()), Decimal("0"))
        gl_short_basis = self.account_balance(AccountCode.BORROW_LIABILITY)
        if lot_short_basis != gl_short_basis:
            raise AccountingIntegrityError(
                f"Short Tax Lots basis ({lot_short_basis}) != GL 2000 Liability ({gl_short_basis})"
            )

        long_mv = Decimal("0")
        for sym, book in self._long_lots.items():
            q = book.total_qty
            if q > Decimal("0"):
                if sym.upper() not in {k.upper() for k in mark_prices}:
                    raise AccountingIntegrityError(f"Missing mark price for held long symbol {sym}")
                mp = next(D(v) for k, v in mark_prices.items() if k.upper() == sym.upper())
                long_mv += q * mp

        short_mv = Decimal("0")
        for sym, book in self._short_lots.items():
            q = book.total_qty
            if q > Decimal("0"):
                mp = next(D(v) for k, v in mark_prices.items() if k.upper() == sym.upper())
                short_mv += q * mp

        cash = self.account_balance(AccountCode.CASH)
        collateral = self.account_balance(AccountCode.MARGIN_COLLATERAL)
        paid_in = self.account_balance(AccountCode.PAID_IN_CAPITAL)
        realized = self.account_balance(AccountCode.REALIZED_PNL)
        div_funding_inc = self.account_balance(AccountCode.DIVIDEND_FUNDING_INCOME)
        expenses = (
            self.account_balance(AccountCode.COMMISSION_EXPENSE)
            + self.account_balance(AccountCode.TAX_EXPENSE)
            + self.account_balance(AccountCode.BORROW_FUNDING_EXPENSE)
        )
        unrealized = (long_mv - gl_long_cost) + (gl_short_basis - short_mv)

        nav_asset_side = cash + collateral + long_mv - short_mv
        nav_equity_side = paid_in + realized + div_funding_inc - expenses + unrealized
        if nav_asset_side != nav_equity_side:
            raise AccountingIntegrityError(
                f"NAV mismatch: Asset ({nav_asset_side}) != Equity ({nav_equity_side})"
            )

        # Ensure non-memo categories strictly satisfy Assets == Liabilities + Equity + Revenues - Expenses
        bs_assets = cash + collateral + gl_long_cost
        bs_claims = gl_short_basis + paid_in + realized + div_funding_inc - expenses
        if bs_assets != bs_claims:
            raise AccountingIntegrityError(
                f"Accounting equation violated: Assets ({bs_assets}) != Claims ({bs_claims})"
            )
        _ = AccountCategory

        return TrialBalanceReport(
            is_balanced=True,
            total_debits=total_debits,
            total_credits=total_credits,
            cash_balance=cash,
            long_inventory_cost=gl_long_cost,
            short_borrow_basis=gl_short_basis,
            long_market_value=long_mv,
            short_market_value=short_mv,
            unrealized_pnl=unrealized,
            realized_pnl=realized,
            dividend_funding_income=div_funding_inc,
            total_expenses=expenses,
            slippage_attribution=self.account_balance(AccountCode.SLIPPAGE_ATTRIBUTION),
            nav=nav_asset_side,
        )
