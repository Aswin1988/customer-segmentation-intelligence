"""Versioned CSV schemas and dataset serialization."""
import csv
import hashlib
from datetime import datetime, time, timezone

SCHEMA_VERSION = "2.0"
SCHEMAS = {
    "customers": ("customer_id", "acquisition_ts", "acquisition_channel"),
    "transactions": (
        "order_id", "customer_id", "order_ts", "category",
        "gross_paise", "discount_paise", "net_paise",
    ),
    "order_status_history": ("order_id", "effective_ts", "status"),
    "digital_events": (
        "event_id", "event_ts", "anonymous_id", "customer_id", "session_id",
        "event_name", "device", "channel",
    ),
    "campaigns": ("exposure_id", "customer_id", "exposure_ts", "channel", "campaign_id"),
    "identity_links": ("anonymous_id", "customer_id", "linked_ts", "valid_until_ts"),
}
ACQUISITION = ("organic", "paid_search", "referral", "direct")
CATEGORIES = ("home", "fashion", "electronics", "grocery")
EVENT_NAMES = ("session_start", "product_view", "search", "add_to_cart")
DEVICES = ("mobile", "desktop", "tablet")
EVENT_CHANNELS = ("direct", "organic", "paid_search", "email")
CAMPAIGN_CHANNELS = ("email", "push")


def midnight(day):
    return datetime.combine(day, time.min, tzinfo=timezone.utc)


def format_ts(value):
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


def write_table(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(columns)
        count = 0
        for count, row in enumerate(rows, 1):
            writer.writerow(row)
    return count


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
