"""Standard institutional Chart of Accounts (COA 1000-5300)."""

from enum import StrEnum


class AccountCategory(StrEnum):
    ASSET = "ASSET"
    LIABILITY = "LIABILITY"
    EQUITY = "EQUITY"
    REVENUE = "REVENUE"
    EXPENSE = "EXPENSE"
    MEMO = "MEMO"


class AccountCode(StrEnum):
    CASH = "1000"
    INVENTORY = "1100"
    MARGIN_COLLATERAL = "1200"
    BORROW_LIABILITY = "2000"
    PAID_IN_CAPITAL = "3000"
    REALIZED_PNL = "4000"
    DIVIDEND_FUNDING_INCOME = "4100"
    COMMISSION_EXPENSE = "5000"
    TAX_EXPENSE = "5100"
    SLIPPAGE_ATTRIBUTION = "5200"
    SLIPPAGE_CONTRA = "5299"
    BORROW_FUNDING_EXPENSE = "5300"


ACCOUNT_CATEGORIES: dict[AccountCode, AccountCategory] = {
    AccountCode.CASH: AccountCategory.ASSET,
    AccountCode.INVENTORY: AccountCategory.ASSET,
    AccountCode.MARGIN_COLLATERAL: AccountCategory.ASSET,
    AccountCode.BORROW_LIABILITY: AccountCategory.LIABILITY,
    AccountCode.PAID_IN_CAPITAL: AccountCategory.EQUITY,
    AccountCode.REALIZED_PNL: AccountCategory.REVENUE,
    AccountCode.DIVIDEND_FUNDING_INCOME: AccountCategory.REVENUE,
    AccountCode.COMMISSION_EXPENSE: AccountCategory.EXPENSE,
    AccountCode.TAX_EXPENSE: AccountCategory.EXPENSE,
    AccountCode.SLIPPAGE_ATTRIBUTION: AccountCategory.MEMO,
    AccountCode.SLIPPAGE_CONTRA: AccountCategory.MEMO,
    AccountCode.BORROW_FUNDING_EXPENSE: AccountCategory.EXPENSE,
}

ACCOUNT_NAMES: dict[AccountCode, str] = {
    AccountCode.CASH: "Cash",
    AccountCode.INVENTORY: "Marketable Inventory (Long Cost Basis)",
    AccountCode.MARGIN_COLLATERAL: "Margin Collateral",
    AccountCode.BORROW_LIABILITY: "Margin & Short Borrow Liability",
    AccountCode.PAID_IN_CAPITAL: "Paid-In Capital",
    AccountCode.REALIZED_PNL: "Realized Trading PnL",
    AccountCode.DIVIDEND_FUNDING_INCOME: "Dividend & Funding Income",
    AccountCode.COMMISSION_EXPENSE: "Commission & Exchange Fee",
    AccountCode.TAX_EXPENSE: "Transaction Tax",
    AccountCode.SLIPPAGE_ATTRIBUTION: "Slippage Attribution (Off-Balance Memo)",
    AccountCode.SLIPPAGE_CONTRA: "Slippage Attribution Contra (Memo)",
    AccountCode.BORROW_FUNDING_EXPENSE: "Borrow & Funding Expense",
}

DEBIT_NORMAL_CATEGORIES: frozenset[AccountCategory] = frozenset(
    {AccountCategory.ASSET, AccountCategory.EXPENSE, AccountCategory.MEMO}
)
