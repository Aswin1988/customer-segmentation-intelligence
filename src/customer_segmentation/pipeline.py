"""Run feature and RFM snapshots and publish a reproducible CSV bundle."""
import csv
import json
from collections import defaultdict
from contextlib import ExitStack
from dataclasses import asdict
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from customer_segmentation.features import FEATURE_COLUMNS, KEY, FeatureSource
from customer_segmentation.rfm import (
    RFM, SCORE_COLUMNS, SEGMENT_COLUMNS, SEGMENTS, Thresholds, segment,
)
from customer_segmentation.schema import checksum, format_ts, midnight
from customer_segmentation.validation import timestamp, validate

SUMMARY_COLUMNS = (
    "cutoff_utc", "segment", "customers", "recognized_revenue_paise", "settled_orders",
    "average_order_value_paise", "mean_resolved_sessions", "mean_resolved_events",
    "engagement_customer_share", "mean_tenure_days",
)
OUTPUTS = {
    "customer_features.csv": FEATURE_COLUMNS,
    "rfm_scores.csv": SCORE_COLUMNS,
    "rfm_segments.csv": SEGMENT_COLUMNS,
    "segment_summary.csv": SUMMARY_COLUMNS,
}


def cutoffs_for(start, end, requested, monthly):
    cutoffs = {timestamp(value) for value in requested}
    if monthly:
        boundary = start
        while True:
            year = boundary.year + (boundary.month == 12)
            month = boundary.month % 12 + 1
            if (year, month) > (end.year, end.month):
                break
            boundary = midnight(date(year, month, 1))
            cutoffs.add(boundary)
        cutoffs.add(end)
    if not cutoffs:
        cutoffs.add(end)
    if any(not start <= cutoff <= end for cutoff in cutoffs):
        raise ValueError("cutoffs must be within the exported observation window")
    return sorted(cutoffs)


def summarize(stamp, label, group):
    count = len(group)
    revenue = sum(row["observed_monetary_paise"] for row in group)
    orders = sum(row["observed_frequency"] for row in group)
    means = [
        sum(row[metric] for row in group) / count
        for metric in ("resolved_sessions", "resolved_events", "has_resolved_engagement",
                       "tenure_days")
    ]
    return (stamp, label, count, revenue, orders, revenue / orders if orders else None, *means)


def run_snapshots(input_dir, output_dir, *, cutoffs=(), monthly=False, thresholds_path=None):
    output = Path(output_dir)
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"output directory already exists: {output}")

    input_manifest = validate(input_dir)
    settings = input_manifest["configuration"]
    start, end = (midnight(date.fromisoformat(settings[key]))
                  for key in ("observation_start", "observation_end"))
    moments = cutoffs_for(start, end, cutoffs, monthly)
    thresholds = None
    if thresholds_path is not None:
        config = json.loads(Path(thresholds_path).read_text(encoding="utf-8"))
        try:
            thresholds = Thresholds(**config.get("thresholds", config))
        except (AttributeError, TypeError) as exc:
            raise ValueError("invalid threshold configuration") from exc
        if thresholds.fitted_at_utc is not None:
            if not isinstance(thresholds.fitted_at_utc, str):
                raise ValueError("threshold fit cutoff must be a UTC timestamp")
            if timestamp(thresholds.fitted_at_utc) > moments[0]:
                raise ValueError("threshold fit cutoff is later than the earliest snapshot")

    source = FeatureSource(input_dir, input_manifest)
    manifest = {
        "schema_version": "1.0",
        "rules_version": "m2-rfm-v1",
        "input_manifest": input_manifest,
        "snapshots": {},
        "tables": {},
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".m2-", dir=output.parent) as staging:
        bundle = Path(staging) / "bundle"
        bundle.mkdir()
        with ExitStack() as stack:
            writers = {}
            counts = dict.fromkeys(OUTPUTS, 0)
            for name, columns in OUTPUTS.items():
                path = bundle / name
                stream = stack.enter_context(path.open("w", encoding="utf-8", newline=""))
                writers[name] = csv.writer(stream, lineterminator="\n")
                writers[name].writerow(columns)

            for cutoff in moments:
                stamp = format_ts(cutoff)
                features, journal = source.snapshot(cutoff)
                if thresholds is None:
                    thresholds = Thresholds.fit(features, stamp)
                groups = defaultdict(list)
                for row in features:
                    key = tuple(row[column] for column in KEY)
                    scores = thresholds.scores(row)
                    label = segment(row, scores)
                    groups[label].append(row)
                    writers["customer_features.csv"].writerow(row.values())
                    writers["rfm_scores.csv"].writerow((*key, *(row[c] for c in RFM), *scores))
                    writers["rfm_segments.csv"].writerow((*key, label))

                summaries = [summarize(stamp, label, groups[label])
                             for label in SEGMENTS if label in groups]
                if (sum(row[2] for row in summaries) != len(features)
                        or sum(row[3] for row in summaries) != journal):
                    raise ValueError(f"segment summary fails reconciliation at {stamp}")
                writers["segment_summary.csv"].writerows(summaries)
                for name in ("customer_features.csv", "rfm_scores.csv", "rfm_segments.csv"):
                    counts[name] += len(features)
                counts["segment_summary.csv"] += len(summaries)
                manifest["snapshots"][stamp] = {
                    "customers": len(features), "recognized_revenue_paise": journal,
                    "segment_populations": {row[1]: row[2] for row in summaries},
                }
        manifest["thresholds"] = asdict(thresholds)
        for name, count in counts.items():
            path = bundle / name
            manifest["tables"][name] = {
                "rows": count, "bytes": path.stat().st_size, "sha256": checksum(path),
            }
        payload = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
        (bundle / "manifest.json").write_bytes(payload.encode("utf-8"))
        if output.exists() or output.is_symlink():
            raise FileExistsError(f"output directory already exists: {output}")
        bundle.rename(output)
    return json.loads(payload)
