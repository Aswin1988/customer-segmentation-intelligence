"""Audit a validated M1.1 bundle and print reproducible distribution summaries as JSON."""
import argparse
import csv
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from customer_segmentation.lifecycle import Order, StatusChange, orders_as_of
from customer_segmentation.schema import SCHEMAS
from customer_segmentation.validation import validate


def percentiles(values):
    """Linear interpolation at p0, p25, p50, p75, p90, p95, p99 and p100."""
    ordered = sorted(values)
    if not ordered:
        return {}
    result = {}
    for percentile in (0, 25, 50, 75, 90, 95, 99, 100):
        index, fraction = divmod((len(ordered) - 1) * percentile, 100)
        upper = min(index + 1, len(ordered) - 1)
        result[f"p{percentile}"] = round(
            (ordered[index] * (100 - fraction) + ordered[upper] * fraction) / 100, 2
        )
    return result


def audit(directory):
    manifest = validate(directory)
    cutoff = datetime.fromisoformat(manifest["configuration"]["observation_end"] + "T00:00:00Z")
    missing = {table: dict.fromkeys(columns, 0) for table, columns in SCHEMAS.items()}

    def table_rows(table):
        with (directory / f"{table}.csv").open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                for column, value in row.items():
                    missing[table][column] += value == ""
                yield row

    tenure = {
        row["customer_id"]: (cutoff - datetime.fromisoformat(row["acquisition_ts"])).days
        for row in table_rows("customers")
    }
    orders, owner = {}, {}
    month = defaultdict(Counter)
    discount_counts = Counter()
    for row in table_rows("transactions"):
        order_id = row["order_id"]
        orders[order_id] = Order(
            order_id, datetime.fromisoformat(row["order_ts"]), int(row["net_paise"])
        )
        owner[order_id] = row["customer_id"]
        month[row["order_ts"][:7]]["created_orders"] += 1
        discount_counts[int(row["discount_paise"])] += 1

    history = []
    for row in table_rows("order_status_history"):
        order_id, status = row["order_id"], row["status"]
        effective = datetime.fromisoformat(row["effective_ts"])
        history.append(StatusChange(order_id, effective, status))
        metrics = month[row["effective_ts"][:7]]
        if status == "settled":
            metrics["settlements"] += 1
            metrics["settlement_paise"] += orders[order_id].net_paise
        elif status == "refunded":
            metrics["refunds"] += 1
            metrics["refund_paise"] += orders[order_id].net_paise

    snapshot = orders_as_of(orders.values(), history, cutoff)
    statuses, recognized, settled = Counter(), Counter(), Counter()
    for order_id, state in snapshot.items():
        statuses[state.status] += 1
        recognized[owner[order_id]] += state.recognized_paise
        settled[owner[order_id]] += state.status == "settled"
    cumulative = 0
    monthly = {}
    period = datetime.fromisoformat(manifest["configuration"]["observation_start"])
    while period.date() < cutoff.date():
        label = period.strftime("%Y-%m")
        metrics = month[label]
        flow = metrics["settlement_paise"] - metrics["refund_paise"]
        cumulative += flow
        monthly[label] = {
            **{key: metrics[key] for key in (
                "created_orders", "settlements", "refunds", "settlement_paise", "refund_paise",
            )},
            "net_flow_paise": flow,
            "cumulative_recognized_paise": cumulative,
        }
        if period.year == cutoff.year and period.month == cutoff.month:
            break
        period = period.replace(
            day=1, year=period.year + (period.month == 12), month=period.month % 12 + 1
        )
    total = sum(recognized.values())
    if total != cumulative:
        raise ValueError("status projection and settlement/refund journal do not reconcile")

    sessions = {}
    resolved_events, resolved_sessions = Counter(), Counter()
    for row in table_rows("digital_events"):
        time = datetime.fromisoformat(row["event_ts"])
        session = row["session_id"]
        first, last = sessions.get(session, (time, time))
        sessions[session] = min(first, time), max(last, time)
        customer = row["customer_id"]
        if customer:
            resolved_events[customer] += 1
            resolved_sessions[customer, session] = 1
    sessions_per_customer = Counter(customer for customer, _ in resolved_sessions)
    for table in ("identity_links", "campaigns"):
        for _ in table_rows(table):
            pass

    frequency = Counter(owner.values())
    return {
        "manifest": manifest,
        "percentiles": {
            "created_orders_per_customer": percentiles(frequency[c] for c in tenure),
            "settled_orders_per_customer": percentiles(settled[c] for c in tenure),
            "recognized_paise_per_customer": percentiles(recognized[c] for c in tenure),
            "tenure_days": percentiles(tenure.values()),
            "session_seconds": percentiles((last - first).total_seconds() for first, last in sessions.values()),
            "resolved_events_per_customer": percentiles(resolved_events[c] for c in tenure),
            "resolved_sessions_per_customer": percentiles(sessions_per_customer[c] for c in tenure),
            "discount_paise_all_orders": percentiles(discount_counts.elements()),
            "discount_paise_discounted_orders": percentiles(
                amount for amount in discount_counts.elements() if amount
            ),
        },
        "customers_without_resolved_events": sum(not resolved_events[c] for c in tenure),
        "discounted_orders": sum(count for amount, count in discount_counts.items() if amount),
        "sessions": len(sessions),
        "missing_by_column": missing,
        "duplicate_records": 0,  # Successful validation enforces unique keys in every CSV.
        "orphaned_foreign_keys": 0,  # Successful validation checks every declared FK.
        "status_at_cutoff": statuses,
        "recognized_paise_at_cutoff": total,
        "monthly": monthly,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(json.dumps(audit(parser.parse_args().directory), indent=2))
