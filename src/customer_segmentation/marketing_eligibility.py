"""Replay M4 fits and screen them using their recorded evaluation evidence."""
from collections import defaultdict
from dataclasses import asdict, dataclass
import json
import math

import numpy as np

from customer_segmentation.m4 import (
    SCORES, Settings, fit_run, holdout_indices, identifier, shortlist,
)
from customer_segmentation.preprocessing import TransformConfig
from customer_segmentation.segmentation import json_cell


MODELS = ("rfm", "exposure/kmeans/k4", "exposure/gmm/k3")
COHORTS = ("all", "previously_observed", "newly_acquired")
TEMPORAL_METRICS = (*SCORES, "coverage_pct", "min_cluster_share", "segment_psi",
                    "segment_js_divergence", "max_centroid_shift")


@dataclass(frozen=True)
class Screen:
    min_coverage_pct: float | None = None
    min_cluster_share: float | None = None
    min_resample_ari: float | None = None
    min_valid_run_share: float = 1

    def resolve(self, settings):
        effective = {key: getattr(settings, key) if value is None else value
                     for key, value in asdict(self).items()}
        if not (0 < effective["min_valid_run_share"] <= 1
                and 0 <= effective["min_coverage_pct"] <= 100
                and 0 <= effective["min_cluster_share"] <= 1
                and -1 <= effective["min_resample_ari"] <= 1):
            raise ValueError("invalid marketing screening thresholds")
        return effective


def finite(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def screen_candidate(model, status, reference, temporal, expected, runs, repetitions, screen,
                     final_coverage):
    failures = []

    def check(key, value, minimum):
        value = finite(value)
        if value is None or value < minimum:
            failures.append(dict(check=key, reason="undefined" if value is None else "below minimum",
                                 value=value, minimum=minimum))

    if status != "fitted" or reference.get("status") != "fitted":
        failures.append(dict(check="successful_fit", replay=status, m4=reference.get("status")))
    if model == MODELS[2] and (status != "fitted" or reference.get("gmm_converged") != "True"):
        failures.append(dict(check="gmm_convergence", reason="convergence not established"))
    coverage_min = screen["min_coverage_pct"]
    share_min = screen["min_cluster_share"]
    check("reference_coverage", reference.get("coverage_pct"), coverage_min)
    check("reference_min_cluster_share", reference.get("min_cluster_share"), share_min)
    check("final_replay_coverage", final_coverage, coverage_min)
    for metric in SCORES:
        check(f"reference/{metric}", reference.get(metric), -1 if metric == "silhouette" else 0)

    by_cohort = defaultdict(list)
    for row in temporal:
        by_cohort[row["evaluation_cutoff"], row["cohort"]].append(row)
    if not expected or set(by_cohort) != set(expected):
        failures.append(dict(check="temporal_cohort_inventory", reason="missing or unexpected cohorts"))
    for (cutoff, cohort), population in expected.items():
        records = by_cohort[cutoff, cohort]
        prefix = f"temporal/{cutoff}/{cohort}"
        if (len(records) != 1 or finite(records[0].get("population")) != population
                or records[0].get("assignment_method") != "frozen_native_prediction"):
            failures.append(dict(check=prefix, reason="missing, duplicate or inconsistent cohort"))
            continue
        if not population:
            continue
        minimums = {"coverage_pct": coverage_min, "min_cluster_share": share_min,
                    "silhouette": -1}
        for metric in TEMPORAL_METRICS:
            check(f"{prefix}/{metric}", records[0].get(metric), minimums.get(metric, 0))

    run_counts = {}
    reference_population = finite(reference.get("population"))
    for method, total in repetitions.items():
        by_run = defaultdict(list)
        for row in runs:
            if row["method"] == method and row["record"] == "run" and row["metric"] == "ari":
                by_run[row["run"]].append(row)
        valid = []
        for run in range(1, total + 1):
            records = by_run[str(run)]
            prior = {str(i) for i in range(run)} if method == "initialization" else {"0"}
            if (reference_population and len(records) == len(prior)
                    and {row["reference_run"] for row in records} == prior
                    and all(row["fit_status"] == "fitted"
                            and finite(row["paired_customers"]) == reference_population
                            and (value := finite(row["value"])) is not None and -1 <= value <= 1
                            for row in records)):
                valid.append([float(row["value"]) for row in records])
        run_counts[method] = dict(valid=len(valid), expected=total)
        check(f"{method}_valid_share", len(valid) / total, screen["min_valid_run_share"])
        if method != "initialization":
            mean = sum(row[0] for row in valid) / len(valid) if valid else None
            run_counts[method]["mean_valid_ari"] = mean
            check(f"{method}_mean_valid_ari", mean, screen["min_resample_ari"])
    return dict(status="exploratory_benchmark" if failures else "eligible_candidate",
                failures=failures, valid_runs=run_counts)


def fit_replay(model, train, manifest):
    """Reconstruct the original candidate from its declared training snapshot."""
    settings = Settings(**manifest["configuration"])
    transform = TransformConfig(**manifest["transform"])
    candidate = next(candidate for candidate in shortlist() if identifier(candidate) == model)
    fitted_metadata = manifest["candidates"][model]
    if candidate.params != fitted_metadata["parameters"]:
        raise ValueError(f"unsupported M4 training parameters for {model}")
    start = manifest["observation_start"]
    training = train.matrix(start, "exposure", transform)
    fit_rows, reference_rows = holdout_indices(len(training), settings)
    split = dict(population=len(training), fit_customers=len(fit_rows),
                 reference_customers=len(reference_rows),
                 unused_customers=len(training) - len(fit_rows) - len(reference_rows))
    if split != manifest["fit_split"]:
        raise ValueError("M4 training split does not match the replay")
    fitted = fit_run(candidate, training, fit_rows, transform, settings.seed)
    metadata = fitted.pipeline.named_steps["behavior"].metadata()
    if json_cell(metadata) != json_cell(fitted_metadata["preprocessing"]):
        raise ValueError(f"fitted preprocessing differs from M4 for {model}")
    return fitted, transform, settings, split, candidate


def replay(model, train, final, manifest, comparison, temporal, runs, expected, screen, *,
           replay_fit=None):
    fitted, transform, settings, split, candidate = (
        fit_replay(model, train, manifest) if replay_fit is None else replay_fit
    )
    start = manifest["observation_start"]
    values, labels = fitted.predict(final.matrix(start, "exposure", transform))
    posterior = None
    if model == MODELS[2] and fitted.model is not None:
        posterior = fitted.model.predict_proba(values).max(axis=1)
    gate = screen_candidate(
        model, fitted.status, comparison, temporal, expected, runs,
        dict(initialization=settings.seed_repetitions - 1,
             bootstrap=settings.bootstrap_repetitions, subsample=settings.subsample_repetitions),
        screen, float(100 * np.mean(labels >= 0)),
    )
    gate.update(m4_status=comparison.get("status"), replay_status=fitted.status,
                m4_threshold_failures=json.loads(comparison["threshold_failures"])
                if comparison.get("threshold_failures") else None,
                reference_silhouette=finite(comparison.get("silhouette")),
                worst_temporal_silhouette=finite(comparison.get("worst_temporal_silhouette")),
                training_split=split, parameters=candidate.params)
    final_record = [row for row in temporal if row["evaluation_cutoff"] == final.cutoff
                    and row["cohort"] == "all"]
    if len(final_record) == 1 and final_record[0]["cluster_sizes"]:
        expected_sizes = json.loads(final_record[0]["cluster_sizes"])
        unique, counts = np.unique(labels[labels >= 0], return_counts=True)
        actual_sizes = {str(label): int(count) for label, count in zip(unique, counts, strict=True)}
        if actual_sizes != expected_sizes:
            gate["status"] = "exploratory_benchmark"
            gate["failures"].append(dict(check="replay_final_cluster_sizes",
                                         expected=expected_sizes, actual=actual_sizes))
    names = np.array([f"cluster_{label}" if label >= 0 else "unassigned" for label in labels])
    return names, posterior, gate
