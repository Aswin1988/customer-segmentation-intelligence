"""Versioned frozen segmentation models for the migration series."""
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
import json

import numpy as np
from threadpoolctl import threadpool_limits

from customer_segmentation.m4 import Settings, fit_run, identifier, score, shortlist, snapshots
from customer_segmentation.marketing import read_m4
from customer_segmentation.marketing_eligibility import COHORTS, MODELS, Screen, fit_replay, replay
from customer_segmentation.preprocessing import TransformConfig, behavioral_matrix
from customer_segmentation.rfm import Thresholds
from customer_segmentation.schema import checksum, format_ts
from customer_segmentation.validation import timestamp

ABSENT = "absent"
UNASSIGNED = "unassigned"
ROLLING_SEGMENTS = ("no_window_purchase", "lapsed_window_purchase", "recent_acquisition_single_order",
                    "high_rfm_repeat", "other_repeat", "other_single_order")
CLUSTERS = ("cluster_0", "cluster_1", "cluster_2")
GMM = next(candidate for candidate in shortlist() if identifier(candidate) == MODELS[2])


def rolling_matrix(rows, cutoff, start, window, transform):
    # Exposure is capped by both this window's export availability and customer tenure.
    floor = max(start, cutoff - timedelta(days=window))
    return behavioral_matrix(rows, format_ts(cutoff), format_ts(floor), "exposure",
                             transform.min_exposure_days)


def rolling_label(row, thresholds):
    frequency = row["observed_frequency"]
    if not frequency:
        return "no_window_purchase"
    if row["observed_recency_days"] >= row["window_days"] / 2:
        return "lapsed_window_purchase"
    if frequency == 1:
        return "recent_acquisition_single_order" if row["tenure_days"] <= 30 else "other_single_order"
    return "high_rfm_repeat" if min(thresholds.scores(row)) >= 4 else "other_repeat"


def ml_assign(fitted, matrix):
    if fitted is None or fitted.status != "fitted":
        return [(UNASSIGNED, None)] * len(matrix), np.empty((len(matrix), 0)), np.full(len(matrix), -1)
    values, labels = fitted.predict(matrix)
    posterior = fitted.model.predict_proba(values).max(axis=1) if len(matrix) else []
    return [(CLUSTERS[label], float(probability)) for label, probability in
            zip(labels, posterior, strict=True)], values, labels


@dataclass
class RollingModels:
    window: int
    calibration: datetime
    thresholds: Thresholds | None
    fitted: object
    settings: Settings
    transform: TransformConfig
    calibration_rows: int

    @classmethod
    def calibrate(cls, window, cutoff, start, rows, seed):
        settings = Settings(seed=seed)
        transform = TransformConfig()
        complete = np.array([index for index, row in enumerate(rows) if row["complete_window"]],
                            dtype=int)
        thresholds = Thresholds.fit([rows[i] for i in complete], format_ts(cutoff)) if len(complete) else None
        fitted = (fit_run(GMM, rolling_matrix(rows, cutoff, start, window, transform),
                          complete, transform, seed) if len(complete) >= 3 else None)
        return cls(window, cutoff, thresholds, fitted, settings, transform, len(complete))

    @property
    def versions(self):
        stamp = format_ts(self.calibration)
        return (f"rolling-rfm-{self.window}d-v1@{stamp}",
                f"rolling-gmm-diag-k3-{self.window}d-v1@{stamp}")

    def metadata(self):
        rfm, gmm = self.versions
        shared = dict(window_days=self.window, calibration_cutoff=format_ts(self.calibration),
                      calibration_complete_customers=self.calibration_rows)
        return {
            rfm: dict(**shared, representation="rolling-order-value-v1",
                      status="calibrated" if self.thresholds else "no_complete_calibration_rows",
                      thresholds=asdict(self.thresholds) if self.thresholds else None),
            gmm: dict(**shared, representation="rolling-exposure-v1", seed=self.settings.seed,
                      parameters=GMM.params, transform=asdict(self.transform),
                      status=self.fitted.status if self.fitted else "insufficient_complete_calibration_rows",
                      preprocessing=self.fitted.pipeline.named_steps["behavior"].metadata()
                      if self.fitted else None),
        }

    def assign(self, rows, cutoff, start):
        rules = [(rolling_label(row, self.thresholds) if self.thresholds else UNASSIGNED, None)
                 for row in rows]
        matrix = rolling_matrix(rows, cutoff, start, self.window, self.transform)
        mixture, values, labels = ml_assign(self.fitted, matrix)
        return rules, mixture, values, labels


def rolling_quality(rows, values, labels, settings):
    complete = np.array([row["complete_window"] for row in rows], dtype=bool)
    for cohort, mask in (("all", np.ones(len(rows), dtype=bool)),
                         ("complete", complete), ("partial", ~complete)):
        metrics = score(values[mask], labels[mask], settings)
        yield dict(cohort=cohort, **metrics)


@dataclass
class CumulativeModel:
    start: str
    calibration: str
    fitted: object
    transform: TransformConfig
    metadata: dict
    provenance: dict
    stream: object

    @property
    def version(self):
        return f"cumulative-exposure-gmm-diag-k3-m4-v1@{self.calibration}"

    def assign(self, snap, raw_rows):
        if list(raw_rows) != snap.ids.tolist() or any(
                int(row["observed_monetary_paise"]) != raw_rows[key]["cumulative_recognized_paise"]
                for key, row in zip(snap.ids, snap.rows, strict=True)):
            raise ValueError(f"M2 and M6 eligible ledger differ at {snap.cutoff}")
        matrix = snap.matrix(self.start, "exposure", self.transform)
        with threadpool_limits(limits=self.metadata["training_settings"]["threads"]):
            return ml_assign(self.fitted, matrix)[0]


def load_cumulative(m2_dir, m4_dir, raw_manifest, cutoffs):
    """Verify and replay M5's eligible candidate using its M4 evidence and original features."""
    source = Path(m2_dir)
    m2_path = source / "manifest.json"
    m2 = json.loads(m2_path.read_text(encoding="utf-8"))
    if (m2.get("schema_version") != "1.0" or m2.get("rules_version") != "m2-rfm-v1"
            or m2.get("input_manifest") != raw_manifest):
        raise ValueError("cumulative replay requires M2 snapshots from the same validated raw bundle")
    feature_path = source / "customer_features.csv"
    feature_hash = checksum(feature_path)
    if feature_hash != m2["tables"][feature_path.name]["sha256"]:
        raise ValueError("cumulative replay found a mismatched M2 feature checksum")
    m4, tables = read_m4(Path(m4_dir), checksum(m2_path), feature_hash)
    start, train_cutoff = m4["observation_start"], m4["train_cutoff"]
    entries = m2["snapshots"]
    if start != raw_manifest["configuration"]["observation_start"] + "T00:00:00Z":
        raise ValueError("cumulative replay observation start differs from raw bundle")
    later = [key for key in sorted(entries, key=timestamp)
             if timestamp(key) > timestamp(train_cutoff) and entries[key]["customers"]]
    if (not later or later != m4["evaluation_cutoffs"]
            or later[-1] != format_ts(cutoffs[-1])):
        raise ValueError("M4 replay requires matching temporal cutoffs through the end of the export")
    selected = [format_ts(cutoff) for cutoff in cutoffs if cutoff >= timestamp(train_cutoff)]
    if any(key not in entries for key in selected):
        raise ValueError("cumulative replay requires all modeled monthly cutoffs in M2")
    train, final = list(snapshots(feature_path, entries, [train_cutoff, later[-1]]))
    model = MODELS[2]
    by_table = {name: [row for row in rows if row["candidate"] == model]
                for name, rows in tables.items()}
    comparison = by_table["model_comparison.csv"]
    if len(comparison) != 1:
        raise ValueError("cumulative replay requires exactly one M4 GMM comparison")
    expected = {}
    for cutoff in later:
        population, previous = entries[cutoff]["customers"], len(train.rows)
        expected.update({(cutoff, cohort): size for cohort, size in zip(
            COHORTS, (population, previous, population - previous), strict=True)})
    settings = Settings(**m4["configuration"])
    with threadpool_limits(limits=settings.threads):
        trained = fit_replay(model, train, m4)
        fitted, transform, _, _, _ = trained
        _, _, gate = replay(model, train, final, m4, comparison[0], by_table["temporal_metrics.csv"],
                           by_table["bootstrap_metrics.csv"] + by_table["stability_metrics.csv"],
                           expected, Screen().resolve(settings), replay_fit=trained)
    manifest = dict(representation="m4-cumulative-exposure", calibration_cutoff=train_cutoff,
                    status=gate["status"], m5_default_gate=gate, training_settings=asdict(settings),
                    transform=asdict(transform), preprocessing=m4["candidates"][model]["preprocessing"])
    provenance = dict(m2_manifest_sha256=checksum(m2_path), m2_features_sha256=feature_hash,
                      m4_manifest_sha256=checksum(Path(m4_dir) / "manifest.json"))
    return CumulativeModel(start, train_cutoff,
                           fitted if gate["status"] == "eligible_candidate" else None,
                           transform, manifest, provenance, snapshots(feature_path, entries, selected))
