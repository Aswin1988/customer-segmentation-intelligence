"""Customer-level transitions, financial bridges and descriptive signals."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import product

from customer_segmentation.features import elapsed_days
from customer_segmentation.migration_models import ABSENT, UNASSIGNED
from customer_segmentation.schema import format_ts


PAIR = ("previous_cutoff_utc", "cutoff_utc", "model_version")
CELL = ("from_segment", "to_segment")
COUNT_COLUMNS = (*PAIR, *CELL, "customers")
PROBABILITY_COLUMNS = (*COUNT_COLUMNS, "origin_customers", "row_probability",
                       "same_segment_retention")
COHORT_COLUMNS = (*PAIR, "acquisition_cohort", *CELL, "customers", "origin_customers",
                  "row_probability")
REVENUE_COLUMNS = (*COUNT_COLUMNS, "population_flow", "opening_recognized_paise",
                   "period_settled_paise", "period_refunded_paise", "period_journal_net_paise",
                   "exit_balance_removed_paise", "closing_recognized_paise")
PROFILE_COLUMNS = (
    "cutoff_utc", "model_version", "segment_id", "customers", "population_share",
    "cumulative_recognized_paise", "cumulative_revenue_share", "window_days",
    "rolling_order_value_paise", "rolling_orders", "complete_window_customers",
    "assignment_confidence_mean", "same_segment_retained", "same_segment_retention",
    "segment_entries_from_other", "segment_exits_to_other", "new_customer_entries",
    "customer_exits_from_population",
)
WARNING_COLUMNS = ("previous_cutoff_utc", "cutoff_utc", "customer_id", "acquisition_cohort",
                   "window_days", "signal", "metric", "previous_value", "current_value")
DORMANT_DAYS = 90
DECLINE_PRIOR_MIN = 2
DECLINE_FRACTION = .5


@dataclass(frozen=True, slots=True)
class Membership:
    label: str
    cumulative_paise: int
    confidence: float | None = None


@dataclass
class Transition:
    counts: Counter
    cohorts: Counter
    bridges: list

    def tables(self, pair, segments):
        axes = (*segments, ABSENT)
        origins = Counter()
        for (left, _), count in self.counts.items():
            origins[left] += count
        counts, probabilities = [], []
        for left, right in product(axes, repeat=2):
            number = self.counts[left, right]
            row = dict(**pair, from_segment=left, to_segment=right, customers=number)
            counts.append(row)
            probability = number / origins[left] if origins[left] else None
            probabilities.append(dict(**row, origin_customers=origins[left],
                                      row_probability=probability,
                                      same_segment_retention=probability
                                      if left == right and left not in (ABSENT, UNASSIGNED) else None))
        cohort_origins = Counter()
        for (cohort, left, _), count in self.cohorts.items():
            cohort_origins[cohort, left] += count
        cohorts = [dict(**pair, acquisition_cohort=cohort, from_segment=left, to_segment=right,
                        customers=count, origin_customers=cohort_origins[cohort, left],
                        row_probability=count / cohort_origins[cohort, left])
                   for (cohort, left, right), count in sorted(self.cohorts.items())]
        return counts, probabilities, cohorts, [pair | row for row in self.bridges]


def transition(previous, current, journal, acquisitions):
    """Connect the union of eligible keys and reconcile each exact-paise bridge."""
    if set(journal) - (previous.keys() | current.keys()):
        raise ValueError("journal includes a customer outside both migration snapshots")
    zero = Membership(ABSENT, 0)
    counts = Counter()
    cohorts = Counter()
    cells = defaultdict(lambda: [0, 0, 0, 0, 0])
    if any(item.label == ABSENT for state in (previous, current) for item in state.values()):
        raise ValueError("absent is reserved for customers outside a snapshot")
    for key in sorted(previous.keys() | current.keys()):
        opening, closing = previous.get(key, zero), current.get(key, zero)
        cell = opening.label, closing.label
        counts[cell] += 1
        cohorts[acquisitions[key], *cell] += 1
        movement = journal.get(key)
        settled, refunded = (movement.settled, movement.refunded) if movement else (0, 0)
        balance = opening.cumulative_paise + settled - refunded
        removed = balance if closing.label == ABSENT else 0
        if balance - removed != closing.cumulative_paise:
            raise ValueError(f"customer revenue bridge does not reconcile for {key}")
        cell_balance = cells[cell]
        for index, value in enumerate((opening.cumulative_paise, settled, refunded,
                                       removed, closing.cumulative_paise)):
            cell_balance[index] += value
    expected_open = Counter(item.label for item in previous.values())
    expected_close = Counter(item.label for item in current.values())
    actual_open, actual_close = Counter(), Counter()
    for (left, right), count in counts.items():
        if left != ABSENT:
            actual_open[left] += count
        if right != ABSENT:
            actual_close[right] += count
    if (actual_open != expected_open or actual_close != expected_close
            or sum(cohorts.values()) != sum(counts.values())):
        raise ValueError("migration customer counts do not reconcile")
    bridges = []
    for (left, right), (opening, settled, refunded, removed, closing) in sorted(cells.items()):
        net = settled - refunded
        if opening + net - removed != closing:
            raise ValueError("transition revenue bridge does not reconcile")
        bridges.append(dict(
            from_segment=left, to_segment=right, customers=counts[left, right],
            population_flow="entrant" if left == ABSENT else "exit" if right == ABSENT else "existing",
            opening_recognized_paise=opening, period_settled_paise=settled,
            period_refunded_paise=refunded, period_journal_net_paise=net,
            exit_balance_removed_paise=removed, closing_recognized_paise=closing,
        ))
    return Transition(counts, cohorts, bridges)


def monthly_profiles(stamp, model, segments, membership, rolling, window, migration):
    groups = defaultdict(list)
    for key, item in membership.items():
        groups[item.label].append(key)
    revenue = sum(item.cumulative_paise for item in membership.values())
    counts = migration.counts if migration is not None else None
    for segment in segments:
        keys = groups[segment]
        customers = len(keys)
        balance = sum(membership[key].cumulative_paise for key in keys)
        confidence = [membership[key].confidence for key in keys
                      if membership[key].confidence is not None]
        slice_rows = [rolling[key] for key in keys] if window else []
        result = dict(
            cutoff_utc=stamp, model_version=model, segment_id=segment, customers=customers,
            population_share=customers / len(membership) if membership else None,
            cumulative_recognized_paise=balance,
            cumulative_revenue_share=balance / revenue if revenue else None, window_days=window,
            rolling_order_value_paise=sum(row["observed_monetary_paise"] for row in slice_rows)
            if window else None,
            rolling_orders=sum(row["observed_frequency"] for row in slice_rows) if window else None,
            complete_window_customers=sum(row["complete_window"] for row in slice_rows)
            if window else None,
            assignment_confidence_mean=sum(confidence) / len(confidence) if confidence else None,
        )
        if counts is not None:
            retained = counts[segment, segment]
            origin = sum(counts[segment, other] for other in (*segments, ABSENT))
            result.update(
                same_segment_retained=retained if segment != UNASSIGNED else None,
                same_segment_retention=retained / origin if origin and segment != UNASSIGNED else None,
                segment_entries_from_other=sum(counts[other, segment] for other in segments
                                               if other != segment),
                segment_exits_to_other=sum(counts[segment, other] for other in segments
                                           if other != segment),
                new_customer_entries=counts[ABSENT, segment],
                customer_exits_from_population=counts[segment, ABSENT],
            )
        yield result


def behavioral_signals(previous, current):
    """Emit triggered flags without attributing them to the clustering models."""
    prior_cutoff, cutoff = previous.cutoff, current.cutoff
    for key, row in current.rolling[90].items():
        common = dict(previous_cutoff_utc=format_ts(prior_cutoff), cutoff_utc=row["cutoff_utc"],
                      customer_id=key, acquisition_cohort=row["acquisition_cohort"])
        count, last = current.lifetime.get(key, (0, None))
        prior_count, prior_last = previous.lifetime.get(key, (0, None))
        age = elapsed_days(cutoff, last) if last is not None else None
        prior_age = elapsed_days(prior_cutoff, prior_last) if prior_last is not None else None
        prior_dormant = prior_age is not None and prior_age >= DORMANT_DAYS
        for threshold, name in ((1, "first_purchase_activation"), (2, "repeat_purchase")):
            if prior_count < threshold <= count:
                yield dict(**common, signal=name, metric="historical_settlements",
                           previous_value=prior_count, current_value=count)
        if age is not None and age >= DORMANT_DAYS and not prior_dormant:
            yield dict(**common, signal="dormancy_onset", metric="days_since_latest_settled_order_creation",
                       previous_value=prior_age, current_value=age)
        if prior_dormant and last >= prior_cutoff and age < DORMANT_DAYS and count > prior_count:
            yield dict(**common, signal="reactivation", metric="days_since_latest_settled_order_creation",
                       previous_value=prior_age, current_value=age)
        for window, rows in current.rolling.items():
            past = previous.rolling[window].get(key)
            present = rows[key]
            if past is None or not past["complete_window"] or not present["complete_window"]:
                continue
            for metric, name in (("observed_frequency", "declining_frequency"),
                                 ("resolved_sessions", "declining_engagement")):
                opening, closing = past[metric], present[metric]
                if opening >= DECLINE_PRIOR_MIN and closing <= opening * (1 - DECLINE_FRACTION):
                    yield dict(**common, window_days=window, signal=name, metric=metric,
                               previous_value=opening, current_value=closing)
