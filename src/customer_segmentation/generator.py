"""Generate fictional customer activity with independent random streams."""
import json
from bisect import bisect_right
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from itertools import accumulate
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from customer_segmentation.schema import (
    ACQUISITION, CAMPAIGN_CHANNELS, CATEGORIES, DEVICES, EVENT_CHANNELS, EVENT_NAMES,
    SCHEMAS, SCHEMA_VERSION, checksum, format_ts, midnight, write_table,
)


@dataclass(frozen=True)
class Customer:
    identifier: str
    anonymous_id: str
    acquisition: int
    channel: str
    order_rate: float
    session_rate: float
    discount_affinity: float
    dormant_after: int
    link_start: int | None
    link_end: int | None


def population(config, days):
    profile = Random((config.seed << 8) | 1)
    identity = Random((config.seed << 8) | 2)
    anonymous_ids = list(range(1, config.n_customers + 1))
    identity.shuffle(anonymous_ids)
    history = min(730, (config.observation_start - date.min).days)
    for index, anonymous_id in enumerate(anonymous_ids, 1):
        acquisition = (
            -profile.randint(1, history) if profile.random() < .70 and history else profile.randrange(days)
        )
        # Overlapping rate distributions, with no serialized archetype label.
        order_rate, session_rate = profile.choice(((2, 12), (8, 20), (15, 9), (4, 35)))
        order_rate *= profile.lognormvariate(0, .50) if profile.random() >= .17 else 0
        session_rate *= profile.lognormvariate(0, .45) if profile.random() >= .15 else 0
        last_active = days
        if profile.random() < .20:
            last_active = profile.randrange(max(0, acquisition), days) + 1
        linked_day = max(0, acquisition) + identity.randint(1, 90)
        link_start = linked_day if session_rate and linked_day < days else None
        if identity.random() < .23:
            link_start = None
        link_end = None
        if link_start is not None and link_start + 1 < days and identity.random() < .12:
            link_end = identity.randrange(link_start + 1, days)
        yield Customer(
            f"C{index:08d}", f"A{anonymous_id:08d}", acquisition, profile.choice(ACQUISITION), order_rate,
            session_rate, profile.betavariate(1.6, 2.2), last_active, link_start, link_end,
        )


def activity_days(rng, customer, annual_rate, seasonal, *, unique=False):
    first = max(0, customer.acquisition)
    last = customer.dormant_after
    expected = annual_rate * (seasonal[last] - seasonal[first]) / 365
    count = int(expected + rng.random())
    selected = [
        bisect_right(seasonal, rng.uniform(seasonal[first], seasonal[last]), first, last) - 1
        for _ in range(count)
    ]
    return sorted(set(selected) if unique else selected)


def orders(customers, rng, seasonal, ts, history, timing, end):
    order_id = 0
    for customer in customers:
        for day in activity_days(rng, customer, customer.order_rate, seasonal):
            order_id += 1
            category = rng.choice(CATEGORIES)
            gross = rng.randint(250, 8500) * 100
            discount = 0
            if rng.random() < customer.discount_affinity:
                discount = gross * rng.choice((5, 10, 15, 20, 30)) // 100
            outcome = rng.choices(("settled", "cancelled", "refunded"), (93, 4, 3))[0]
            identifier = f"O{order_id:010d}"
            created = ts(day, rng.randrange(86400))
            yield identifier, customer.identifier, created, category, gross, discount, gross - discount
            history.append((identifier, created, "created"))
            created_at = datetime.fromisoformat(created)
            remaining = end - created_at
            if outcome == "cancelled":
                delay = timedelta(minutes=timing.randint(5, 72 * 60))
                if delay < remaining:
                    history.append((identifier, format_ts(created_at + delay), "cancelled"))
            else:
                delay = timedelta(minutes=timing.randint(10, 7 * 24 * 60))
                if delay < remaining:
                    history.append((identifier, format_ts(created_at + delay), "settled"))
                if outcome == "refunded":
                    delay += timedelta(hours=timing.randint(24, 30 * 24))
                    if delay < remaining:
                        history.append((identifier, format_ts(created_at + delay), "refunded"))


def events(customers, rng, seasonal, ts):
    event_id = session_id = 0
    for customer in customers:
        for day in activity_days(rng, customer, customer.session_rate, seasonal, unique=True):
            session_id += 1
            second = rng.randrange(3600, 82800)
            device = rng.choices(DEVICES, (68, 27, 5))[0]
            channel = rng.choice(EVENT_CHANNELS)
            known = (
                customer.link_start is not None
                and customer.link_start <= day
                and (customer.link_end is None or day < customer.link_end)
            )
            for position in range(rng.randint(2, 5)):
                event_id += 1
                name = rng.choice(EVENT_NAMES[1:]) if position else EVENT_NAMES[0]
                yield (
                    f"E{event_id:011d}", ts(day, second), customer.anonymous_id,
                    customer.identifier if known else "", f"S{session_id:010d}", name,
                    device, channel,
                )
                second += rng.randint(15, 240)


def exposures(customers, rng, days, ts):
    exposure_id = 0
    for customer in customers:
        first = max(0, customer.acquisition)
        for day in sorted(rng.sample(range(first, days), rng.randint(0, min(6, days - first)))):
            exposure_id += 1
            channel = rng.choice(CAMPAIGN_CHANNELS)
            timestamp = ts(day, rng.randrange(86400))
            yield (
                f"X{exposure_id:010d}", customer.identifier, timestamp,
                channel, f"{timestamp[:7]}-{channel}",
            )


def generate(config, output_dir):
    """Write a complete bundle, rejecting existing destinations."""
    output = Path(output_dir).absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"output directory already exists: {output}")
    start = midnight(config.observation_start)
    days = (config.observation_end - config.observation_start).days
    seasonal = list(accumulate(
        (1.65 if (config.observation_start + timedelta(days=day)).month in (10, 11, 12)
         else .85 for day in range(days)),
        initial=0,
    ))
    customers = list(population(config, days))

    def ts(day, second=0):
        return format_ts(start + timedelta(days=day, seconds=second))

    history = []
    rows = {
        "customers": ((c.identifier, ts(c.acquisition), c.channel) for c in customers),
        "transactions": orders(
            customers, Random((config.seed << 8) | 3), seasonal, ts,
            history, Random((config.seed << 8) | 6), midnight(config.observation_end),
        ),
        "order_status_history": history,
        "digital_events": events(sorted(customers, key=lambda c: c.anonymous_id), Random((config.seed << 8) | 4), seasonal, ts),
        "campaigns": exposures(customers, Random((config.seed << 8) | 5), days, ts),
        "identity_links": (
            (c.anonymous_id, c.identifier, ts(c.link_start),
             ts(c.link_end) if c.link_end is not None else "")
            for c in customers if c.link_start is not None
        ),
    }
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "seed": config.seed,
        "configuration": asdict(config),
        "tables": {},
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".m1-", dir=output.parent) as staging:
        bundle = Path(staging) / "bundle"
        bundle.mkdir()
        for name, columns in SCHEMAS.items():
            path = bundle / f"{name}.csv"
            manifest["tables"][path.name] = {
                "rows": write_table(path, columns, rows[name]),
                "sha256": checksum(path),
            }
        manifest_text = json.dumps(manifest, default=str, indent=2, sort_keys=True) + "\n"
        (bundle / "manifest.json").write_bytes(manifest_text.encode("utf-8"))
        # Competing generators publish nonempty directories, which cannot replace one another.
        if output.exists() or output.is_symlink():
            raise FileExistsError(f"output directory already exists: {output}")
        bundle.rename(output)
    return json.loads(manifest_text)
