from datetime import datetime
from unittest import TestCase

from customer_segmentation.lifecycle import Order, OrderSnapshot, StatusChange, orders_as_of


def utc(day):
    return datetime.fromisoformat(f"2025-01-{day:02}T00:00:00Z")


class LifecycleTests(TestCase):
    def test_history_and_recognized_revenue_at_exclusive_cutoffs(self):
        orders = [Order(key, utc(day), value) for key, day, value in (
            ("refund", 1, 1200), ("cancel", 1, 500), ("pending", 2, 900),
            ("late", 8, 300),
        )]
        history = [
            StatusChange("refund", utc(1), "created"),
            StatusChange("refund", utc(3), "settled"),
            StatusChange("refund", utc(7), "refunded"),
            StatusChange("cancel", utc(1), "created"),
            StatusChange("cancel", utc(2), "cancelled"),
            StatusChange("pending", utc(2), "created"),
            StatusChange("pending", utc(5), "settled"),
            StatusChange("late", utc(8), "created"),
        ]
        cases = {
            1: {},
            3: {"refund": ("created", 0), "cancel": ("cancelled", 0), "pending": ("created", 0)},
            5: {"refund": ("settled", 1200), "cancel": ("cancelled", 0), "pending": ("created", 0)},
            7: {"refund": ("settled", 1200), "cancel": ("cancelled", 0),
                "pending": ("settled", 900)},
            8: {"refund": ("refunded", 0), "cancel": ("cancelled", 0), "pending": ("settled", 900)},
            9: {"refund": ("refunded", 0), "cancel": ("cancelled", 0),
                "pending": ("settled", 900), "late": ("created", 0)},
        }
        for day, expected in cases.items():
            with self.subTest(day=day):
                cutoff = utc(day)
                snapshot = orders_as_of(orders, reversed(history), cutoff)
                self.assertEqual(snapshot, {
                    name: OrderSnapshot(*values) for name, values in expected.items()
                })
                visible = [change for change in history if change.effective_ts < cutoff]
                self.assertEqual(snapshot, orders_as_of(orders, visible, cutoff))
                journal_total = sum(
                    next(order.net_paise for order in orders if order.order_id == change.order_id)
                    * (1 if change.status == "settled" else -1)
                    for change in visible if change.status in ("settled", "refunded")
                )
                self.assertEqual(sum(order.recognized_paise for order in snapshot.values()),
                                 journal_total)

    def test_naive_cutoff_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "UTC"):
            orders_as_of([], [], datetime(2025, 1, 1))
