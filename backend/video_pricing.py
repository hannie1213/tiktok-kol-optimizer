"""Subscription allowances, pack pricing and estimated provider spend."""
import os
from decimal import Decimal, InvalidOperation


def _usd(name: str, default: str, *, allow_zero: bool = False) -> float:
    try:
        amount = Decimal(os.environ.get(name, default))
        if (amount.is_finite() and 0 <= amount <= 1_000_000 and
                (allow_zero or amount > 0) and amount == amount.quantize(Decimal("0.01"))):
            return float(amount)
    except InvalidOperation:
        pass
    raise ValueError(f"Invalid {name}: expected a USD amount in whole cents")


def policy() -> dict:
    return dict(pro=3, team=12, pack_points=5, pack_myr=20,
                monthly_usd=_usd("VIDEO_MONTHLY_BUDGET_USD", "20", allow_zero=True),
                unit_usd=_usd("VIDEO_COST_PER_5S_USD", "0.25"))
