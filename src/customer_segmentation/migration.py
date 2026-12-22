"""Create and reconcile monthly rolling features, assignments and migration evidence."""
from collections import defaultdict
from contextlib import ExitStack
import csv
from datetime import date, timedelta
from importlib.metadata import version
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

from threadpoolctl import threadpool_limits

from customer_segmentation.migration_charts import render
from customer_segmentation.migration_metrics import (
    COHORT_COLUMNS, COUNT_COLUMNS, DECLINE_FRACTION, DECLINE_PRIOR_MIN, DORMANT_DAYS,
    PROBABILITY_COLUMNS, PROFILE_COLUMNS, REVENUE_COLUMNS, WARNING_COLUMNS, Membership,
    behavioral_signals, monthly_profiles, transition,
)
from customer_segmentation.migration_models import (
    CLUSTERS, ROLLING_SEGMENTS, UNASSIGNED, RollingModels, load_cumulative, rolling_quality,
)
from customer_segmentation.pipeline import cutoffs_for
from customer_segmentation.rolling import FEATURES, WINDOWS, RollingSource
from customer_segmentation.schema import checksum, format_ts, midnight
from customer_segmentation.segmentation import write_json
from customer_segmentation.validation import timestamp, validate

HISTORY = ("cutoff_utc", "customer_id", "acquisition_cohort", "model_version", "segment_id",
           "assignment_confidence", "window_days", "complete_window", "cumulative_recognized_paise")
QUALITY = ("cutoff_utc", "model_version", "scope", "cohort", "population", "assigned",
           "unassigned", "coverage_pct", "sample_customers", "metric_customers", "metric_clusters",
           "silhouette", "davies_bouldin", "calinski_harabasz")
OUTPUTS = {
    "rolling_customer_features.csv": FEATURES,
    "customer_segment_history.csv": HISTORY,
    "segment_transition_counts.csv": COUNT_COLUMNS,
    "segment_transition_probabilities.csv": PROBABILITY_COLUMNS,
    "monthly_segment_profiles.csv": PROFILE_COLUMNS,
    "acquisition_cohort_migration.csv": COHORT_COLUMNS,
    "revenue_migration.csv": REVENUE_COLUMNS,
    "behavioral_warning_signals.csv": WARNING_COLUMNS,
    "rolling_model_evaluation.csv": QUALITY,
}


class CsvOutputs:
    def __init__(self, bundle, stack):
        self.writers, self.counts = {}, dict.fromkeys(OUTPUTS, 0)
        for name, columns in OUTPUTS.items():
            handle = stack.enter_context((bundle / name).open("w", encoding="utf-8", newline=""))
            writer = csv.DictWriter(handle, columns, lineterminator="\n")
            writer.writeheader()
            self.writers[name] = writer

    def write(self, name, rows):
        for row in rows:
            self.writers[name].writerow(row)
            self.counts[name] += 1


def assign_snapshot(current, start, calibration, cumulative, rolling_models, seed, outputs,
                    metadata):
    stamp = format_ts(current.cutoff)
    assigned = []
    if calibration is not None and current.cutoff >= calibration:
        for window, window_rows in current.rolling.items():
            rows = list(window_rows.values())
            if current.cutoff == calibration:
                models = RollingModels.calibrate(window, calibration, start, rows, seed)
                rolling_models[window] = models
                metadata.update(models.metadata())
            models = rolling_models[window]
            rules, mixture, values, labels = models.assign(rows, current.cutoff, start)
            rfm_version, ml_version = models.versions
            assigned.extend(((rfm_version, (*ROLLING_SEGMENTS, UNASSIGNED), window, rules),
                             (ml_version, (*CLUSTERS, UNASSIGNED), window, mixture)))
            outputs.write("rolling_model_evaluation.csv", (
                dict(cutoff_utc=stamp, model_version=ml_version,
                     scope="calibration_snapshot" if current.cutoff == calibration else "later_snapshot",
                     **{key: metrics[key] for key in QUALITY[3:]})
                for metrics in rolling_quality(rows, values, labels, models.settings)
            ))
    if cumulative is not None and stamp >= cumulative.calibration:
        source_snapshot = next(cumulative.stream, None)
        if source_snapshot is None or source_snapshot.cutoff != stamp:
            raise ValueError("cumulative feature stream is out of step with migration cutoffs")
        labels = cumulative.assign(source_snapshot, current.rolling[90])
        assigned.append((cumulative.version, (*CLUSTERS, UNASSIGNED), None, labels))
    return assigned


def export_series(source, cutoffs, start, calibration, cumulative, seed, outputs):
    rolling_models, metadata = {}, {}
    previous, previous_membership = None, {}
    profiles, migrations, schemes, snapshots = [], defaultdict(list), {}, {}
    if cumulative:
        metadata[cumulative.version] = cumulative.metadata
    for current in source.snapshots(cutoffs, start):
        stamp = format_ts(current.cutoff)
        for rows in current.rolling.values():
            outputs.write("rolling_customer_features.csv", rows.values())
        canonical = current.rolling[90]
        cohorts = {key: row["acquisition_cohort"] for key, row in canonical.items()}
        revenue = sum(row["cumulative_recognized_paise"] for row in canonical.values())
        if previous is not None:
            cohorts.update({key: row["acquisition_cohort"] for key, row in previous.rolling[90].items()})
            outputs.write("behavioral_warning_signals.csv", behavioral_signals(previous, current))
        journal = sum(balance.net for balance in current.journal.values())
        opening = snapshots[format_ts(previous.cutoff)]["recognized_revenue_paise"] if previous else 0
        if opening + journal != revenue:
            raise ValueError(f"snapshot revenue bridge differs from raw journal at {stamp}")
        snapshots[stamp] = dict(customers=len(canonical), recognized_revenue_paise=revenue,
                                period_journal_net_paise=journal,
                                complete_windows={str(window): sum(row["complete_window"]
                                                                  for row in rows.values())
                                                  for window, rows in current.rolling.items()})
        assignments = assign_snapshot(current, start, calibration, cumulative, rolling_models, seed,
                                      outputs, metadata)
        current_membership = {}
        for model, segments, window, labels in assignments:
            schemes[model] = segments
            membership = {key: Membership(label, row["cumulative_recognized_paise"], confidence)
                          for (key, row), (label, confidence) in zip(canonical.items(), labels, strict=True)}
            current_membership[model] = membership
            outputs.write("customer_segment_history.csv", (
                dict(cutoff_utc=stamp, customer_id=key, acquisition_cohort=cohorts[key],
                     model_version=model, segment_id=member.label,
                     assignment_confidence=member.confidence, window_days=window,
                     complete_window=current.rolling[window][key]["complete_window"] if window else None,
                     cumulative_recognized_paise=member.cumulative_paise)
                for key, member in membership.items()
            ))
            linked = None
            if model in previous_membership:
                pair = dict(previous_cutoff_utc=format_ts(previous.cutoff), cutoff_utc=stamp,
                            model_version=model)
                linked = transition(previous_membership[model], membership, current.journal, cohorts)
                counts, probabilities, cohorts_rows, bridges = linked.tables(pair, segments)
                if (sum(row["opening_recognized_paise"] for row in bridges) != opening
                        or sum(row["closing_recognized_paise"] for row in bridges) != revenue
                        or sum(row["period_journal_net_paise"] for row in bridges) != journal
                        or sum(row["period_settled_paise"] for row in bridges)
                        != sum(move.settled for move in current.journal.values())
                        or sum(row["period_refunded_paise"] for row in bridges)
                        != sum(move.refunded for move in current.journal.values())):
                    raise ValueError(f"segment revenue bridge differs from ledger for {model} at {stamp}")
                outputs.write("segment_transition_counts.csv", counts)
                outputs.write("segment_transition_probabilities.csv", probabilities)
                outputs.write("acquisition_cohort_migration.csv", cohorts_rows)
                outputs.write("revenue_migration.csv", bridges)
                migrations[model].append(((pair["previous_cutoff_utc"], stamp), linked.counts))
            segment_rows = list(monthly_profiles(stamp, model, segments, membership,
                                               current.rolling[window or 90], window, linked))
            if (sum(row["customers"] for row in segment_rows) != len(canonical)
                    or sum(row["cumulative_recognized_paise"] for row in segment_rows) != revenue):
                raise ValueError(f"population or revenue differs from ledger for {model} at {stamp}")
            outputs.write("monthly_segment_profiles.csv", segment_rows)
            profiles.extend(segment_rows)
        previous, previous_membership = current, current_membership
    if cumulative is not None and next(cumulative.stream, None) is not None:
        raise ValueError("unconsumed cumulative snapshots")
    return metadata, snapshots, profiles, migrations, schemes


def run_migration(input_dir, output_dir, *, calibration_cutoff=None, m2_dir=None, m4_dir=None,
                  seed=42):
    source_path, output = Path(input_dir), Path(output_dir)
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"output directory already exists: {output}")
    if (m2_dir is None) != (m4_dir is None):
        raise ValueError("provide both --m2-dir and --m4-dir for cumulative replay")
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("rolling model seed must be in [0, 2**32)")
    raw = validate(source_path)
    settings = raw["configuration"]
    start, end = (midnight(date.fromisoformat(settings[key]))
                  for key in ("observation_start", "observation_end"))
    cutoffs = cutoffs_for(start, end, (), True)
    earliest = start + timedelta(days=max(WINDOWS))
    if calibration_cutoff is None:
        calibration = next((cutoff for cutoff in cutoffs if cutoff >= earliest), None)
    else:
        calibration = timestamp(calibration_cutoff)
        if calibration not in cutoffs or calibration < earliest:
            raise ValueError("calibration must be an emitted cutoff with at least 180 export days")
    source = RollingSource(source_path, raw)

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".m6-", dir=output.parent) as staging, ExitStack() as inputs:
        bundle = Path(staging) / "bundle"
        bundle.mkdir()
        cumulative = load_cumulative(m2_dir, m4_dir, raw, cutoffs) if m2_dir is not None else None
        if cumulative:
            inputs.callback(cumulative.stream.close)
        with ExitStack() as stack, threadpool_limits(limits=1):
            outputs = CsvOutputs(bundle, stack)
            metadata, snapshots, profiles, migrations, schemes = export_series(
                source, cutoffs, start, calibration, cumulative, seed, outputs,
            )
        chart_dir = bundle / "visualizations"
        chart_dir.mkdir()
        charts = render(chart_dir, profiles, migrations, schemes)
        result = dict(
            schema_version="m6-v1", observation_start=format_ts(start),
            observation_end=format_ts(end), windows_days=list(WINDOWS), seed=seed,
            cutoffs=[format_ts(cutoff) for cutoff in cutoffs],
            calibration_cutoff=format_ts(calibration) if calibration else None,
            rolling_calibration_status="cutoff_available" if calibration else "export_shorter_than_180_days",
            warning_rules=dict(dormancy_days=DORMANT_DAYS, decline_prior_minimum=DECLINE_PRIOR_MIN,
                               decline_fraction=DECLINE_FRACTION),
            input_manifest_sha256=checksum(source_path / "manifest.json"),
            input_table_sha256={name: details["sha256"] for name, details in raw["tables"].items()},
            cumulative_inputs=cumulative.provenance if cumulative else None,
            models=metadata, snapshots=snapshots, rolling_threads=1,
            python=platform.python_version(), platform=platform.platform(),
            packages={name: version(name) for name in ("numpy", "scikit-learn", "scipy", "threadpoolctl")},
            tables={name: dict(rows=outputs.counts[name], bytes=(bundle / name).stat().st_size,
                               sha256=checksum(bundle / name)) for name in OUTPUTS},
            visualizations={path.relative_to(bundle).as_posix():
                            dict(bytes=path.stat().st_size, sha256=checksum(path)) for path in charts},
        )
        write_json(bundle / "manifest.json", result)
        if output.exists() or output.is_symlink():
            raise FileExistsError(f"output directory already exists: {output}")
        bundle.rename(output)
    return result
