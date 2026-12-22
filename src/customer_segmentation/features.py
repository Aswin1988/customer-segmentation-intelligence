"""Observed-window customer features from a validated synthetic bundle."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from customer_segmentation.lifecycle import Order, StatusChange, orders_as_of
from customer_segmentation.schema import CAMPAIGN_CHANNELS, CATEGORIES, SCHEMAS, format_ts
from customer_segmentation.validation import rows

KEY = ("cutoff_utc", "customer_id")
FEATURE_COLUMNS = KEY + (
    "tenure_days", "observed_recency_days", "observed_frequency", "observed_monetary_paise",
    "observed_aov_paise", "created_orders", "settled_orders", "pending_orders",
    "cancelled_orders", "refunded_orders", "mean_purchase_interval_days", "repeat_purchaser",
    "days_to_first_observed_purchase", "discounted_orders", "discounted_order_share",
) + tuple(f"{category}_settled_orders" for category in CATEGORIES) + (
    "resolved_events", "resolved_sessions", "digital_active_days", "engagement_recency_days",
    "mean_resolved_session_seconds", "has_resolved_engagement", "purchase_metrics_missing",
    "purchase_interval_missing", "campaign_exposures", "campaign_recency_days",
) + tuple(f"{channel}_exposures" for channel in CAMPAIGN_CHANNELS)


def elapsed_days(later, earlier):
    return (later - earlier).total_seconds() / 86400


@dataclass
class CustomerActivity:
    orders: Counter = field(default_factory=Counter)
    purchase_times: list = field(default_factory=list)
    categories: Counter = field(default_factory=Counter)
    revenue: int = 0
    discounted_orders: int = 0
    events: int = 0
    sessions: dict = field(default_factory=dict)
    active_days: set = field(default_factory=set)
    last_event: datetime | None = None
    exposures: Counter = field(default_factory=Counter)
    last_exposure: datetime | None = None

    def record_event(self, session, moment):
        first, last = self.sessions.get(session, (moment, moment))
        self.sessions[session] = min(first, moment), max(last, moment)
        self.events += 1
        self.active_days.add(moment.date())
        self.last_event = max(self.last_event or moment, moment)

    def features(self, customer_id, acquired, cutoff):
        frequency = len(self.purchase_times)
        first = min(self.purchase_times) if frequency else None
        last = max(self.purchase_times) if frequency else None
        duration = sum((end - start).total_seconds() for start, end in self.sessions.values())
        values = (
            format_ts(cutoff), customer_id, elapsed_days(cutoff, acquired),
            elapsed_days(cutoff, last) if frequency else None,
            frequency, self.revenue, self.revenue / frequency if frequency else None,
            self.orders.total(), frequency, self.orders["created"], self.orders["cancelled"],
            self.orders["refunded"],
            elapsed_days(last, first) / (frequency - 1) if frequency > 1 else None,
            int(frequency > 1), elapsed_days(first, acquired) if frequency else None,
            self.discounted_orders, self.discounted_orders / frequency if frequency else None,
            *(self.categories[category] for category in CATEGORIES),
            self.events, len(self.sessions), len(self.active_days),
            elapsed_days(cutoff, self.last_event) if self.events else None,
            duration / len(self.sessions) if self.sessions else None,
            int(bool(self.events)), int(not frequency), int(frequency < 2),
            self.exposures.total(),
            elapsed_days(cutoff, self.last_exposure) if self.last_exposure else None,
            *(self.exposures[channel] for channel in CAMPAIGN_CHANNELS),
        )
        return dict(zip(FEATURE_COLUMNS, values, strict=True))


class FeatureSource:
    """Load ledger data once and stream event rows for each requested cutoff."""

    def __init__(self, directory, manifest):
        self.directory = Path(directory)
        self.manifest = manifest
        self.customers = {
            customer: datetime.fromisoformat(acquired)
            for customer, acquired, _ in self.table("customers")
        }
        self.orders = {}
        for order_id, customer, moment, category, _, discount, net in self.table("transactions"):
            order = Order(order_id, datetime.fromisoformat(moment), int(net))
            self.orders[order_id] = (order, customer, category, int(discount))
        self.history = [
            StatusChange(order, datetime.fromisoformat(moment), status)
            for order, moment, status in self.table("order_status_history")
        ]

    def table(self, name):
        filename = f"{name}.csv"
        for _, row in rows(self.directory / filename, SCHEMAS[name],
                           self.manifest["tables"][filename]["rows"]):
            yield row

    def snapshot(self, cutoff):
        if cutoff.utcoffset() != timedelta(0) or cutoff.microsecond:
            raise ValueError("cutoff must be a whole-second UTC timestamp")
        stamp = format_ts(cutoff)
        activities = {
            customer: CustomerActivity()
            for customer, acquired in self.customers.items() if acquired < cutoff
        }
        projected = orders_as_of((entry[0] for entry in self.orders.values()), self.history, cutoff)
        for order_id, state in projected.items():
            order, customer, category, discount = self.orders[order_id]
            activity = activities[customer]
            activity.orders[state.status] += 1
            activity.revenue += state.recognized_paise
            if state.status == "settled":
                activity.purchase_times.append(order.order_ts)
                activity.categories[category] += 1
                activity.discounted_orders += int(discount > 0)

        # Validation establishes the recorded customer ID at event time. Blank IDs stay blank.
        for _, moment, _, customer, session, *_ in self.table("digital_events"):
            if customer in activities and moment < stamp:
                activities[customer].record_event(session, datetime.fromisoformat(moment))
        for _, customer, moment, channel, _ in self.table("campaigns"):
            if customer in activities and moment < stamp:
                activity = activities[customer]
                activity.exposures[channel] += 1
                exposure = datetime.fromisoformat(moment)
                activity.last_exposure = max(activity.last_exposure or exposure, exposure)

        features = [
            activities[customer].features(customer, self.customers[customer], cutoff)
            for customer in sorted(activities)
        ]
        journal = defaultdict(int)
        for change in self.history:
            if change.effective_ts < cutoff and change.status in ("settled", "refunded"):
                order, customer, _, _ = self.orders[change.order_id]
                journal[customer] += order.net_paise * (1 if change.status == "settled" else -1)
        if any(row["observed_monetary_paise"] != journal[row["customer_id"]] for row in features):
            raise ValueError(f"customer recognized revenue differs from journal at {stamp}")
        return features, sum(journal.values())
