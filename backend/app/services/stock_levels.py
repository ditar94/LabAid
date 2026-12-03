"""Rules for a reagent's or supply's stock levels: the reorder level and the maximum.

A lab keeps each item between two levels. Below the reorder level
(``low_stock_threshold``) LabAid flags it for ordering; above the maximum
(``max_stock``) it is overstocked, which in a lab means stock likely to
expire before it's used and shelf or fridge space taken up.
"""

from fastapi import HTTPException


def max_stock_error(low_stock_threshold: int | None, max_stock: int | None) -> str | None:
    """Why this pair of levels can't be saved, or None when it can.

    A maximum under the reorder level would flag an item as low and
    overstocked at the same time.
    """
    if max_stock is not None and low_stock_threshold is not None and max_stock < low_stock_threshold:
        return f"Max stock ({max_stock}) can't be below the reorder level ({low_stock_threshold})"
    return None


def check_max_stock(low_stock_threshold: int | None, max_stock: int | None) -> None:
    """Raise a 422 when the levels conflict (see ``max_stock_error``)."""
    error = max_stock_error(low_stock_threshold, max_stock)
    if error:
        raise HTTPException(status_code=422, detail=error)


def is_overstocked(in_stock: int, max_stock: int | None) -> bool:
    """More usable stock on hand than the item's maximum."""
    return max_stock is not None and in_stock > max_stock


def fill_to_max(in_stock: int, max_stock: int | None) -> int | None:
    """Units that bring stock back up to the maximum, or None when no maximum is set."""
    if max_stock is None:
        return None
    return max(1, max_stock - in_stock)
