"""Exact Decimal Tax Lot tracker supporting FIFO and Moving Weighted Average (zero penny drift)."""

from collections import deque
from dataclasses import dataclass
from decimal import Decimal

from trad.domain.types import CostBasisMethod, D, quantize_decimal


@dataclass
class TaxLot:
    lot_id: str
    symbol: str
    qty: Decimal
    total_cost: Decimal
    ts_opened: int

    @property
    def unit_cost(self) -> Decimal:
        if self.qty == Decimal("0"):
            return Decimal("0")
        return self.total_cost / self.qty


class SymbolLotBook:
    """Tracks either Long inventory lots or Short liability lots for one symbol."""

    def __init__(self, symbol: str, method: CostBasisMethod) -> None:
        self.symbol = symbol
        self.method = method
        self._lots: deque[TaxLot] = deque()
        self._seq = 0

    @property
    def total_qty(self) -> Decimal:
        return sum((lot.qty for lot in self._lots), Decimal("0"))

    @property
    def total_cost(self) -> Decimal:
        return sum((lot.total_cost for lot in self._lots), Decimal("0"))

    @property
    def avg_unit_cost(self) -> Decimal:
        q = self.total_qty
        return Decimal("0") if q == Decimal("0") else self.total_cost / q

    def snapshot_lots(self) -> list[TaxLot]:
        return [
            TaxLot(
                lot_id=lot.lot_id,
                symbol=lot.symbol,
                qty=lot.qty,
                total_cost=lot.total_cost,
                ts_opened=lot.ts_opened,
            )
            for lot in self._lots
        ]

    def add(self, qty: Decimal, cost: Decimal, ts_opened: int) -> None:
        if qty <= Decimal("0"):
            raise ValueError(f"Lot add qty must be positive, got {qty}")
        if cost < Decimal("0"):
            raise ValueError(f"Lot add cost cannot be negative, got {cost}")
        self._seq += 1
        if self.method == CostBasisMethod.MOVING_WEIGHTED_AVG and self._lots:
            pool = self._lots[0]
            pool.qty += qty
            pool.total_cost += cost
        else:
            self._lots.append(
                TaxLot(
                    lot_id=f"{self.symbol}-L{self._seq}",
                    symbol=self.symbol,
                    qty=qty,
                    total_cost=cost,
                    ts_opened=ts_opened,
                )
            )

    def relieve(self, qty: Decimal) -> Decimal:
        """Relieve `qty` from open lots and return exact relieved total cost basis."""
        if qty <= Decimal("0"):
            return Decimal("0")
        avail = self.total_qty
        if qty > avail:
            raise ValueError(f"Cannot relieve {qty} of {self.symbol}; only {avail} open")

        if qty == avail:
            relieved = self.total_cost
            self._lots.clear()
            return relieved

        if self.method == CostBasisMethod.MOVING_WEIGHTED_AVG:
            pool = self._lots[0]
            relieved = quantize_decimal(pool.total_cost * qty / pool.qty, 12)
            pool.qty -= qty
            pool.total_cost -= relieved
            return relieved

        # FIFO
        remaining = qty
        relieved_total = Decimal("0")
        while remaining > Decimal("0") and self._lots:
            head = self._lots[0]
            if remaining >= head.qty:
                relieved_total += head.total_cost
                remaining -= head.qty
                self._lots.popleft()
            else:
                part_cost = quantize_decimal(head.total_cost * remaining / head.qty, 12)
                head.qty -= remaining
                head.total_cost -= part_cost
                relieved_total += part_cost
                remaining = Decimal("0")
        return relieved_total

    def apply_split(self, split_ratio: Decimal) -> None:
        if split_ratio <= Decimal("0"):
            raise ValueError("split_ratio must be positive")
        for lot in self._lots:
            lot.qty = lot.qty * D(split_ratio)
