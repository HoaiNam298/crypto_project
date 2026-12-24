from dataclasses import dataclass
from decimal import Decimal, localcontext

from app.domain.analysis import NUMERIC_CONTEXT


@dataclass(frozen=True)
class Outcome:
    return_value: Decimal
    actual: str
    correct: bool | None


def label_outcome(reference, target, direction, delta):
    """One closed-candle horizon; strict price boundaries avoid rounded-return labels."""
    if direction not in {"UP", "DOWN", "ABSTAIN"}:
        raise ValueError("INVALID_DIRECTION")
    if not all(isinstance(x, Decimal) and x.is_finite() for x in (reference, target, delta)):
        raise ValueError("INVALID_EVALUATION_VALUE")
    if reference <= 0 or target <= 0 or not 0 <= delta < 1:
        raise ValueError("INVALID_EVALUATION_VALUE")
    with localcontext(NUMERIC_CONTEXT):
        actual = (
            "UP"
            if target > reference * (1 + delta)
            else "DOWN"
            if target < reference * (1 - delta)
            else "FLAT"
        )
        return Outcome(
            (target - reference) / reference,
            actual,
            None if direction == "ABSTAIN" else direction == actual,
        )
