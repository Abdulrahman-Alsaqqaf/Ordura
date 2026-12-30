"""Settlement cycles of the simulated operation (`training_history`), under the restaurant's own agreement.

Read-only. It never creates a Settlement or a payment, and the real statements never include these amounts.
A cycle that ended before today counts as paid, because the simulation has no late payments.
"""
from datetime import timedelta
from decimal import Decimal

from backend.app.services.settlement_automation import ADEN, commission, next_close

# The restaurant's share excludes the courier fee, which the simulation keeps at one value.
COURIER_FEE = 550


def settlement_cycles(rows, *, source_code: str, rate: Decimal, day: int, today) -> list[dict]:
    """Newest cycle first. `ends_on` is the last day that the cycle includes."""
    ends, amounts = {}, {}
    for row in rows:
        if row.source_code != source_code:
            continue
        local_day = row.placed_at.astimezone(ADEN).date()
        if local_day not in ends:
            ends[local_day] = (next_close(row.placed_at, day) - timedelta(days=1)).date()
        amounts.setdefault(ends[local_day], []).append(Decimal(row.total_amount - COURIER_FEE))
    cycles = []
    for ends_on in sorted(amounts, reverse=True):
        gross, fee = sum(amounts[ends_on]), commission(amounts[ends_on], rate)
        cycles.append({"ends_on": ends_on, "orders_count": len(amounts[ends_on]), "gross_amount": gross,
                       "commission_amount": fee, "net_amount": gross - fee, "is_paid": ends_on < today})
    return cycles
