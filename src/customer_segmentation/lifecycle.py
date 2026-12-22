"""Point-in-time transaction projection from an append-only status history."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable

ALLOWED_TRANSITIONS = {
    "created": frozenset(("settled", "cancelled")),
    "settled": frozenset(("refunded",)),
    "cancelled": frozenset(),
    "refunded": frozenset(),
}


@dataclass(frozen=True, slots=True)
class Order:
    order_id: str
    order_ts: datetime
    net_paise: int


@dataclass(frozen=True, slots=True)
class StatusChange:
    order_id: str
    effective_ts: datetime
    status: str


@dataclass(frozen=True, slots=True)
class OrderSnapshot:
    status: str
    recognized_paise: int


def orders_as_of(
    orders: Iterable[Order], history: Iterable[StatusChange], cutoff: datetime,
) -> dict[str, OrderSnapshot]:
    """Project validated ledger rows using only timestamps strictly before a UTC cutoff.

    The result includes created orders that are pending, cancelled or refunded. Orders
    created at or after the cutoff are absent. History may be supplied in any order.
    """
    if cutoff.utcoffset() != timedelta(0):
        raise ValueError("cutoff must be a timezone-aware UTC datetime")
    visible = {order.order_id: order for order in orders if order.order_ts < cutoff}
    latest = {}
    for change in history:
        if change.effective_ts < cutoff and change.order_id in visible:
            previous = latest.get(change.order_id)
            if previous is None or previous.effective_ts < change.effective_ts:
                latest[change.order_id] = change

    snapshot = {}
    for order_id, order in visible.items():
        if order_id not in latest:
            raise ValueError(f"missing visible status history for {order_id}")
        status = latest[order_id].status
        snapshot[order_id] = OrderSnapshot(status, order.net_paise if status == "settled" else 0)
    return snapshot
