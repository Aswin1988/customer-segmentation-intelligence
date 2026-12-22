"""Point-in-time window projections and an independent settlement journal."""
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from customer_segmentation.features import FeatureSource, elapsed_days
from customer_segmentation.lifecycle import orders_as_of
from customer_segmentation.schema import format_ts

WINDOWS = (90, 180)
METRICS = (
    "observed_recency_days", "observed_frequency", "observed_monetary_paise",
    "observed_aov_paise", "resolved_sessions", "resolved_events", "digital_active_days",
    "sessions_per_30_observed_days", "discounted_orders", "discounted_order_share",
    "campaign_exposures",
)
FEATURES = (
    "cutoff_utc", "window_days", "customer_id", "acquisition_utc", "acquisition_cohort",
    "window_start_utc", "observed_days", "complete_window", "export_truncated",
    "acquisition_truncated", "new_since_previous_cutoff", "tenure_days", *METRICS,
    "cumulative_recognized_paise", "period_settled_paise", "period_refunded_paise",
    "period_journal_net_paise", *(f"delta_{metric}" for metric in METRICS),
)


@dataclass(slots=True)
class WindowActivity:
    orders: int = 0
    value: int = 0
    discounts: int = 0
    latest: datetime | None = None

    def add(self, created, net, discount):
        self.orders += 1
        self.value += net
        self.discounts += int(discount > 0)
        self.latest = max(self.latest or created, created)


@dataclass(slots=True)
class LedgerBalance:
    settled: int = 0
    refunded: int = 0
    lifetime_settlements: int = 0
    latest_settled_creation: datetime | None = None

    @property
    def net(self):
        return self.settled - self.refunded


@dataclass
class WindowSnapshot:
    cutoff: datetime
    rolling: dict
    journal: dict
    lifetime: dict


class RollingSource(FeatureSource):
    """Index observed activity once and project both windows in chronological order."""

    def __init__(self, directory, manifest):
        super().__init__(directory, manifest)
        self.events = defaultdict(list)
        self.campaigns = defaultdict(list)
        # The validator establishes each event's recorded, effective-time identity.
        for _, raw, _, customer, session, *_ in self.table("digital_events"):
            if customer:
                self.events[customer].append((raw, session))
        for _, customer, raw, *_ in self.table("campaigns"):
            self.campaigns[customer].append(raw)
        for values in (*self.events.values(), *self.campaigns.values()):
            values.sort()
        self.movements = sorted(
            (change for change in self.history if change.status in ("settled", "refunded")),
            key=lambda change: (change.effective_ts, change.order_id),
        )

    def snapshots(self, cutoffs, start):
        cursor = 0
        cumulative = defaultdict(LedgerBalance)
        previous = None
        previous_rows = {}
        for cutoff in cutoffs:
            if cutoff < start or (previous is not None and cutoff <= previous):
                raise ValueError("rolling cutoffs must increase within the observation export")
            period = defaultdict(LedgerBalance)
            # The opening audit covers the export up to the first emitted cutoff.
            while cursor < len(self.movements) and self.movements[cursor].effective_ts < cutoff:
                change = self.movements[cursor]
                order, customer, _, _ = self.orders[change.order_id]
                balance, movement = cumulative[customer], period[customer]
                if change.status == "settled":
                    balance.settled += order.net_paise
                    movement.settled += order.net_paise
                    balance.lifetime_settlements += 1
                    latest = balance.latest_settled_creation or order.order_ts
                    balance.latest_settled_creation = max(latest, order.order_ts)
                else:
                    balance.refunded += order.net_paise
                    movement.refunded += order.net_paise
                cursor += 1
            rolling = self.project(cutoff, start, previous, previous_rows, cumulative, period)
            lifetime = {key: (balance.lifetime_settlements, balance.latest_settled_creation)
                        for key, balance in cumulative.items()}
            yield WindowSnapshot(cutoff, rolling, period, lifetime)
            previous, previous_rows = cutoff, rolling

    def project(self, cutoff, start, previous, previous_rows, cumulative, period):
        customers = {key: acquired for key, acquired in sorted(self.customers.items())
                     if acquired < cutoff}
        floors = {window: cutoff - timedelta(days=window) for window in WINDOWS}
        starts = {window: {key: max(floor, start, acquired)
                           for key, acquired in customers.items()}
                  for window, floor in floors.items()}
        activity = {window: defaultdict(WindowActivity) for window in WINDOWS}
        recognized = defaultdict(int)
        projected = orders_as_of((entry[0] for entry in self.orders.values()), self.history, cutoff)
        for order_id, state in projected.items():
            if state.status != "settled":
                continue
            order, customer, _, discount = self.orders[order_id]
            recognized[customer] += state.recognized_paise
            for window in WINDOWS:
                if order.order_ts >= starts[window][customer]:
                    activity[window][customer].add(order.order_ts, state.recognized_paise, discount)
        if (set(cumulative) - customers.keys() or any(
                recognized.get(key, 0) != balance.net for key, balance in cumulative.items())
                or any(value != cumulative[key].net for key, value in recognized.items())):
            raise ValueError(f"lifecycle and independent journal differ at {format_ts(cutoff)}")

        stamp = format_ts(cutoff)
        rolling = {window: {} for window in WINDOWS}
        for key, acquired in customers.items():
            events = self.events.get(key, ())
            campaigns = self.campaigns.get(key, ())
            event_end = bisect_left(events, (stamp,))
            campaign_end = bisect_left(campaigns, stamp)
            movement = period.get(key)
            for window in WINDOWS:
                floor = floors[window]
                lower = starts[window][key]
                lower_stamp = format_ts(lower)
                visible = events[bisect_left(events, (lower_stamp,), hi=event_end):event_end]
                sessions = len({session for _, session in visible})
                observed_days = elapsed_days(cutoff, lower)
                orders = activity[window][key]
                metrics = dict(
                    observed_recency_days=elapsed_days(cutoff, orders.latest) if orders.orders else None,
                    observed_frequency=orders.orders, observed_monetary_paise=orders.value,
                    observed_aov_paise=orders.value / orders.orders if orders.orders else None,
                    resolved_sessions=sessions, resolved_events=len(visible),
                    digital_active_days=len({moment[:10] for moment, _ in visible}),
                    sessions_per_30_observed_days=sessions * 30 / observed_days,
                    discounted_orders=orders.discounts,
                    discounted_order_share=orders.discounts / orders.orders if orders.orders else None,
                    campaign_exposures=campaign_end - bisect_left(campaigns, lower_stamp, hi=campaign_end),
                )
                row = dict(
                    cutoff_utc=stamp, window_days=window, customer_id=key,
                    acquisition_utc=format_ts(acquired), acquisition_cohort=acquired.strftime("%Y-%m"),
                    window_start_utc=lower_stamp, observed_days=observed_days,
                    complete_window=lower == floor, export_truncated=floor < start,
                    acquisition_truncated=floor < acquired,
                    new_since_previous_cutoff=previous is not None and acquired >= previous,
                    tenure_days=elapsed_days(cutoff, acquired), **metrics,
                    cumulative_recognized_paise=recognized.get(key, 0),
                    period_settled_paise=movement.settled if movement else 0,
                    period_refunded_paise=movement.refunded if movement else 0,
                    period_journal_net_paise=movement.net if movement else 0,
                )
                before = previous_rows.get(window, {}).get(key)
                for metric, value in metrics.items():
                    prior = before[metric] if before is not None else None
                    row[f"delta_{metric}"] = value - prior if value is not None and prior is not None else None
                rolling[window][key] = row
        return rolling
