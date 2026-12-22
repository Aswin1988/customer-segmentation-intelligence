"""Validate a generated CSV bundle and its reproducibility manifest."""
import csv
import json
import re
from bisect import bisect_right
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from customer_segmentation.config import ExperimentConfig
from customer_segmentation.lifecycle import ALLOWED_TRANSITIONS
from customer_segmentation.schema import (
    ACQUISITION, CAMPAIGN_CHANNELS, CATEGORIES, DEVICES, EVENT_CHANNELS, EVENT_NAMES,
    SCHEMAS, SCHEMA_VERSION, checksum, midnight,
)

SESSION_GAP = timedelta(minutes=30)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def timestamp(value):
    require(bool(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value)),
            f"expected UTC timestamp, got {value!r}")
    return datetime.fromisoformat(value)


def paise(value):
    require(bool(re.fullmatch(r"0|[1-9][0-9]*", value)), "expected nonnegative integer paise")
    return int(value)


def rows(path, columns, expected):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        require(next(reader, None) == list(columns), f"{path.name}: incorrect header")
        count = 0
        for count, row in enumerate(reader, 1):
            require(len(row) == len(columns), f"{path.name}:{count + 1}: incorrect field count")
            yield count + 1, row
        require(count == expected, f"{path.name}: incorrect row count")


def validate(output_dir):
    """Return the verified manifest, or raise ValueError for an invalid dataset."""
    try:
        return _validate(Path(output_dir))
    except (OSError, TypeError, KeyError, AttributeError, OverflowError, csv.Error) as exc:
        raise ValueError(f"invalid dataset: {exc}") from exc


def _validate(output):
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    require(manifest["schema_version"] == SCHEMA_VERSION, "unsupported schema version")
    settings = dict(manifest["configuration"])
    for field in ("observation_start", "observation_end"):
        settings[field] = date.fromisoformat(settings[field])
    config = ExperimentConfig(**settings)
    require(type(manifest["seed"]) is int and manifest["seed"] == config.seed, "seed mismatch")
    start, end = midnight(config.observation_start), midnight(config.observation_end)
    require(set(manifest["tables"]) == {f"{name}.csv" for name in SCHEMAS}, "incorrect tables")

    def table(name):
        path = output / f"{name}.csv"
        metadata = manifest["tables"][path.name]
        require(type(metadata["rows"]) is int and metadata["rows"] >= 0, "invalid row count")
        require(checksum(path) == metadata["sha256"], f"{path.name}: SHA-256 mismatch")
        yield from rows(path, SCHEMAS[name], metadata["rows"])

    def key(identifier, seen):
        require(identifier and identifier not in seen, "empty or duplicate primary key")
        seen.add(identifier)

    def observed(raw, customer_id=""):
        moment = timestamp(raw)
        require(start <= moment < end, "timestamp outside observation window")
        if customer_id:
            require(customer_id in customers, "unknown customer foreign key")
            require(moment >= customers[customer_id], "activity precedes acquisition")
        return moment

    def customer_timestamp(raw, customer_id):
        require(bool(customer_id), "missing customer foreign key")
        return observed(raw, customer_id)

    customers = {}
    seen = set()
    for line, (customer_id, raw, channel) in table("customers"):
        try:
            key(customer_id, seen)
            moment = timestamp(raw)
            require(moment < end, "acquisition must precede observation end")
            require(channel in ACQUISITION, "invalid acquisition channel")
            customers[customer_id] = moment
        except ValueError as exc:
            raise ValueError(f"customers.csv:{line}: {exc}") from exc
    require(len(customers) == config.n_customers, "customer count differs from configuration")

    orders = {}
    for line, (order_id, customer_id, raw, category, gross, discount, net) in table("transactions"):
        try:
            require(order_id and order_id not in orders, "empty or duplicate primary key")
            order_ts = customer_timestamp(raw, customer_id)
            require(category in CATEGORIES, "invalid category")
            gross, discount, net = map(paise, (gross, discount, net))
            require(gross > 0 and net == gross - discount, "incorrect financial arithmetic")
            orders[order_id] = order_ts
        except ValueError as exc:
            raise ValueError(f"transactions.csv:{line}: {exc}") from exc

    latest = {}
    for line, (order_id, raw, status) in table("order_status_history"):
        try:
            require(order_id in orders, "unknown order foreign key")
            effective = observed(raw)
            if order_id in latest:
                previous_effective, previous_status = latest[order_id]
                require(effective > previous_effective,
                        "duplicate or out-of-order status timestamp")
                require(status in ALLOWED_TRANSITIONS[previous_status],
                        f"invalid status transition {previous_status} -> {status}")
            else:
                require(status == "created" and effective == orders[order_id],
                        "history must begin with created at order_ts")
            latest[order_id] = (effective, status)
        except ValueError as exc:
            raise ValueError(f"order_status_history.csv:{line}: {exc}") from exc
    require(len(latest) == len(orders), "order_status_history.csv: missing order history")

    seen = set()
    for line, (exposure_id, customer_id, raw, channel, campaign) in table("campaigns"):
        try:
            key(exposure_id, seen)
            customer_timestamp(raw, customer_id)
            require(channel in CAMPAIGN_CHANNELS and campaign == f"{raw[:7]}-{channel}",
                    "invalid campaign channel or identifier")
        except ValueError as exc:
            raise ValueError(f"campaigns.csv:{line}: {exc}") from exc

    intervals = defaultdict(list)
    for line, (anonymous, customer_id, raw_start, raw_end) in table("identity_links"):
        try:
            require(bool(anonymous), "missing anonymous ID")
            linked = customer_timestamp(raw_start, customer_id)
            expires = timestamp(raw_end) if raw_end else end
            require(linked < expires <= end, "invalid identity interval end")
            intervals[anonymous].append((linked, expires, customer_id))
        except ValueError as exc:
            raise ValueError(f"identity_links.csv:{line}: {exc}") from exc
    starts = {}
    for anonymous, links in intervals.items():
        links.sort()
        require(all(left[1] <= right[0] for left, right in zip(links, links[1:])),
                f"identity_links.csv: overlapping intervals for {anonymous}")
        starts[anonymous] = [link[0] for link in links]

    seen = set()
    sessions = {}
    for line, (event_id, raw, anonymous, customer_id, session, name, device, channel) in table(
        "digital_events"
    ):
        try:
            key(event_id, seen)
            moment = observed(raw, customer_id)
            require(bool(session and anonymous), "missing session or anonymous ID")
            require(name in EVENT_NAMES and device in DEVICES and channel in EVENT_CHANNELS,
                    "invalid event name, device or channel")
            index = bisect_right(starts.get(anonymous, ()), moment) - 1
            expected = ""
            if index >= 0:
                _, expires, mapped_customer = intervals[anonymous][index]
                if moment < expires:
                    expected = mapped_customer
            require(customer_id == expected, "identity is unavailable or inconsistent at event time")
            signature = (anonymous, device, channel)
            previous, activity = sessions.setdefault(session, (signature, []))
            require(signature == previous, "inconsistent session identity, device or channel")
            activity.append((moment, name))
        except ValueError as exc:
            raise ValueError(f"digital_events.csv:{line}: {exc}") from exc

    by_anonymous = defaultdict(list)
    for session, ((anonymous, _, _), activity) in sessions.items():
        activity.sort()
        first, last = activity[0][0], activity[-1][0]
        require([moment for moment, name in activity if name == "session_start"] == [first],
                f"digital_events.csv: missing, duplicate or late session start in {session}")
        require(all(right[0] - left[0] < SESSION_GAP for left, right in zip(activity, activity[1:])),
                f"digital_events.csv: inactivity within {session}")
        by_anonymous[anonymous].append((first, last))
    for anonymous, sessions_for_id in by_anonymous.items():
        sessions_for_id.sort()
        require(all(right[0] - left[1] >= SESSION_GAP
                    for left, right in zip(sessions_for_id, sessions_for_id[1:])),
                f"digital_events.csv: overlapping or prematurely split sessions for {anonymous}")
    return manifest
