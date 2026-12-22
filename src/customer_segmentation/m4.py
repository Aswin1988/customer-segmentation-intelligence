"""Run the bounded M4 evaluation on synthetic point-in-time snapshots."""
import csv
import json
import platform
from contextlib import ExitStack
from dataclasses import asdict, dataclass, replace
from importlib.metadata import version
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
from sklearn.neighbors import NearestNeighbors
from threadpoolctl import threadpool_info, threadpool_limits

from customer_segmentation.evaluation import SCORES, internal_scores, population_metrics
from customer_segmentation.m4_metrics import (
    agreement, align, cohort_masks, divergences, drift_counts, drift_edges, summarize,
)
from customer_segmentation.modeling import DEFAULTS, UNASSIGNED, Candidate, fit, sample_indices
from customer_segmentation.pipeline import OUTPUTS as M2_OUTPUTS
from customer_segmentation.preprocessing import (
    FEATURES, TransformConfig, behavioral_matrix, preprocessing_pipeline,
)
from customer_segmentation.schema import checksum
from customer_segmentation.segmentation import json_cell, write_json
from customer_segmentation.validation import timestamp

ALIGNMENT = (
    "candidate", "comparison", "reference_run", "alternate_run", "assignment_method",
    "population", "reference_unassigned", "alternate_unassigned",
    "reference_cluster", "alternate_cluster", "reference_customers", "alternate_customers",
    "overlap_customers", "reference_unmatched", "alternate_unmatched", "jaccard",
)
AGREEMENT = (
    "candidate", "method", "record", "run", "reference_run", "seed", "fit_status",
    "fit_rows", "unique_fit_rows",
    "paired_customers", "metric", "cluster", "value", "valid", "total", "mean",
    "median", "std", "p05", "p95",
)
POPULATION = (
    "population", "assigned", "unassigned", "noise", "noise_pct_of_scored", "coverage_pct",
    "cluster_sizes",
)
SCORED = (*POPULATION, "sample_customers", "metric_customers", "metric_clusters", *SCORES)
DIVERGENCES = ("psi", "js_divergence")
OUTPUTS = {
    "stability_metrics.csv": AGREEMENT,
    "bootstrap_metrics.csv": AGREEMENT,
    "cluster_alignment.csv": ALIGNMENT,
    "temporal_metrics.csv": (
        "candidate", "train_cutoff", "evaluation_cutoff", "evidence", "cohort",
        "assignment_method", *SCORED, "min_cluster_share", "segment_psi",
        "segment_js_divergence", "max_centroid_shift",
    ),
    "drift_metrics.csv": (
        "candidate", "evaluation_cutoff", "cohort", "kind", "feature", "cluster", "edges",
        "reference_counts", "observed_counts", "reference_share", "observed_share",
        "share_delta", "centroid_shift", *DIVERGENCES,
    ),
    "feature_ablation.csv": (
        "candidate", "variant", "representation", "transform", "omitted_feature",
        "masked_reference_customers", "retained_features", *SCORED, "paired_customers",
        "ari", "nmi", "mean_aligned_jaccard", "min_cluster_share",
    ),
    "model_comparison.csv": (
        "candidate", "algorithm", "parameters", "representation", "assignment_method",
        "status", "fit_rows", "fit_seconds", "preprocess_seconds", "predict_seconds",
        "retained_features", *SCORED, "min_cluster_share", "seed_ari_mean",
        "bootstrap_ari_mean", "subsample_ari_mean", "worst_temporal_silhouette",
        "worst_temporal_coverage_pct", "min_temporal_cluster_share",
        "max_temporal_segment_js", "temporal_cohorts_scored", "temporal_cohorts_expected",
        "gmm_converged", "mean_gmm_uncertainty", "behavior_profiles", "interpretability",
        "threshold_failures", "pareto_efficient",
    ),
}


@dataclass(frozen=True)
class Settings:
    seed: int = 42
    seed_repetitions: int = 5
    bootstrap_repetitions: int = 8
    subsample_repetitions: int = 8
    subsample_fraction: float = .8
    reference_fraction: float = .2
    fit_limit: int = 12_000
    reference_limit: int = 1_000
    silhouette_limit: int = 750
    benchmark_limit: int = 750
    threads: int = 1
    drift_bins: int = 10
    smoothing: float = .5
    min_cluster_share: float = .03
    min_coverage_pct: float = 95
    min_resample_ari: float = .75

    def __post_init__(self):
        integer_fields = (
            self.seed, self.seed_repetitions, self.bootstrap_repetitions,
            self.subsample_repetitions, self.fit_limit, self.reference_limit,
            self.silhouette_limit, self.benchmark_limit, self.threads, self.drift_bins,
        )
        if any(type(value) is not int for value in integer_fields):
            raise ValueError("seed, repetitions and resource limits must be integers")
        if not 0 <= self.seed < 2**32:
            raise ValueError("seed must be in [0, 2**32)")
        if not all(2 <= n <= 100 for n in (
            self.seed_repetitions, self.bootstrap_repetitions, self.subsample_repetitions,
        )):
            raise ValueError("each repetition count must be 2–100")
        if not 0 < self.reference_fraction < 1 or not 0 < self.subsample_fraction < 1:
            raise ValueError("reference and subsample fractions must be in (0, 1)")
        if not 7 <= self.fit_limit <= 100_000 or not 2 <= self.reference_limit <= 100_000:
            raise ValueError("fit limit must be 7–100000 and reference limit 2–100000")
        if not all(2 <= n <= 3000 for n in (self.silhouette_limit, self.benchmark_limit)):
            raise ValueError("silhouette and benchmark limits must be 2–3000")
        if not 1 <= self.threads <= 8 or not 2 <= self.drift_bins <= 100:
            raise ValueError("threads must be 1–8 and drift bins 2–100")
        if not np.isfinite(self.smoothing) or self.smoothing <= 0:
            raise ValueError("drift smoothing must be positive and finite")
        if not (0 <= self.min_cluster_share <= 1 and 0 <= self.min_coverage_pct <= 100
                and -1 <= self.min_resample_ari <= 1):
            raise ValueError("invalid selection thresholds")


def fixture_settings():
    return Settings(seed_repetitions=3, bootstrap_repetitions=3, subsample_repetitions=3,
                    fit_limit=100, reference_limit=40, silhouette_limit=80, benchmark_limit=60)


def shortlist():
    for algorithm, counts in (("kmeans", range(3, 8)), ("minibatch", (3, 5)),
                              ("gmm", (3, 5))):
        for count in counts:
            key = "n_components" if algorithm == "gmm" else "n_clusters"
            overrides = {"covariance_type": "diag"} if algorithm == "gmm" else {}
            yield Candidate(algorithm, f"k{count}", DEFAULTS[algorithm] | overrides | {key: count})


def cluster_count(candidate):
    return candidate.params.get("n_clusters", candidate.params.get("n_components"))


def identifier(candidate):
    return f"exposure/{candidate.algorithm}/{candidate.setting}"


@dataclass
class Snapshot:
    cutoff: str
    ids: np.ndarray
    rows: list

    def matrix(self, start, representation, transform):
        return behavioral_matrix(self.rows, self.cutoff, start, representation,
                                 transform.min_exposure_days)


def snapshots(path, entries, selected):
    """Stream M2's cutoff-ordered feature table, retaining one selected month at a time."""
    seen = []
    with path.open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source)
        if tuple(reader.fieldnames or ()) != M2_OUTPUTS[path.name]:
            raise ValueError("unexpected M2 feature schema")
        for cutoff, group in groupby(reader, key=lambda row: row["cutoff_utc"]):
            if cutoff not in selected:
                continue
            fields = ("customer_id", "observed_monetary_paise", "tenure_days", *FEATURES)
            rows = sorted(({key: row[key] for key in fields} for row in group),
                          key=lambda row: row["customer_id"])
            ids = np.array([row["customer_id"] for row in rows], dtype=str)
            if any(not key for key in ids) or len(set(ids)) != len(ids):
                raise ValueError(f"invalid customer keys at {cutoff}")
            entry = entries[cutoff]
            if (len(rows) != entry["customers"] or
                    sum(int(row["observed_monetary_paise"]) for row in rows)
                    != entry["recognized_revenue_paise"]):
                raise ValueError(f"M2 snapshot fails reconciliation at {cutoff}")
            seen.append(cutoff)
            yield Snapshot(cutoff, ids, rows)
    if seen != selected:
        raise ValueError("selected M2 snapshots must be present in chronological order")


def holdout_indices(population, settings):
    order = np.random.default_rng(settings.seed).permutation(population)
    count = min(settings.reference_limit, max(2, round(population * settings.reference_fraction)),
                population - 7)
    return np.sort(order[count:count + settings.fit_limit]), np.sort(order[:count])


def score(values, labels, settings):
    sample = sample_indices(len(labels), settings.silhouette_limit, settings.seed)
    return (population_metrics(labels) if len(labels) else
            dict.fromkeys(POPULATION) | {"population": 0, "assigned": 0, "unassigned": 0,
                                         "noise": 0, "cluster_sizes": {}}) | (
        internal_scores(values[sample], labels[sample]) |
        {"sample_customers": len(sample)}
    )


def counts_for(labels, count):
    return np.array([np.count_nonzero(labels == label) for label in range(count)]
                    + [np.count_nonzero(labels < 0)])


def min_share(labels, count):
    return float(np.min(counts_for(labels, count)[:-1]) / len(labels)) if len(labels) else None


@dataclass
class Fitted:
    pipeline: object
    model: object
    transformed_fit: np.ndarray
    status: str
    preprocess_seconds: float
    fit_seconds: float | None

    def predict(self, raw):
        values = self.pipeline.transform(raw)
        if self.model is None or not len(raw):
            return values, np.full(len(raw), UNASSIGNED, dtype=int)
        return values, self.model.predict(values)


def fit_run(candidate, raw, indices, transform, seed, omitted=None):
    pipeline = preprocessing_pipeline(transform)
    train = raw[indices].copy()
    if omitted is not None:
        train[:, FEATURES.index(omitted)] = np.nan
    start = perf_counter()
    values = pipeline.fit_transform(train)
    preprocessing = perf_counter() - start
    if not values.shape[1]:
        return Fitted(pipeline, None, values, "no_variable_features", preprocessing, None)
    if len(np.unique(values, axis=0)) < cluster_count(candidate):
        return Fitted(pipeline, None, values, "insufficient_unique_fit_rows", preprocessing, None)
    model, seconds = fit(candidate, values, seed)
    status = "fitted" if getattr(model, "converged_", True) else "nonconverged"
    return Fitted(pipeline, model, values, status, preprocessing, seconds)


def write(writers, filename, row):
    writers[filename + ".csv"].writerow({
        key: json_cell(value) if isinstance(value, (dict, tuple, list, np.ndarray))
        else value for key, value in row.items()
    })


def compare(writers, candidate, method, reference_run, alternate_run, left, right,
            count, other_count, assignment_method="separately_refitted_native_predictions"):
    rows = list(align(left, right, range(count), range(other_count)))
    for row in rows:
        write(writers, "cluster_alignment", dict(
            candidate=candidate, comparison=method, reference_run=reference_run,
            alternate_run=alternate_run, assignment_method=assignment_method,
            population=len(left), reference_unassigned=np.count_nonzero(left < 0),
            alternate_unassigned=np.count_nonzero(right < 0), **row,
        ))
    return rows


def stability(writers, candidate, raw, fit_rows, alternate_rows, base_labels, settings,
              transform):
    name, count = identifier(candidate), cluster_count(candidate)
    results = {}
    # Shared, independent method streams make candidate comparisons paired by run.
    for method, repetitions, stream in (
        ("initialization", settings.seed_repetitions - 1, 1),
        ("bootstrap", settings.bootstrap_repetitions, 2),
        ("subsample", settings.subsample_repetitions, 3),
    ):
        rng = np.random.default_rng(np.random.SeedSequence([settings.seed, stream]))
        file = "stability_metrics" if method == "initialization" else "bootstrap_metrics"
        collected = {("ari", None): [], ("nmi", None): [],
                     **{("jaccard", label): [] for label in range(count)}}
        prior = [(0, base_labels)]
        for run in range(1, repetitions + 1):
            seed = (settings.seed + run) % 2**32 if method == "initialization" else settings.seed
            if method == "bootstrap":
                rows = rng.choice(fit_rows, size=len(fit_rows), replace=True)
            elif method == "subsample":
                size = max(1, round(len(fit_rows) * settings.subsample_fraction))
                rows = np.sort(rng.choice(fit_rows, size=size, replace=False))
            else:
                rows = fit_rows
            refit = fit_run(candidate, raw, rows, transform, seed)
            _, labels = refit.predict(raw[alternate_rows])
            alignment = compare(writers, name, method, "base", f"{method}/{run}",
                                base_labels, labels, count, count)
            run_info = dict(candidate=name, method=method, record="run", run=run, seed=seed,
                            fit_status=refit.status, fit_rows=len(rows),
                            unique_fit_rows=len(np.unique(rows)))
            for previous, previous_labels in prior:
                metrics = agreement(previous_labels, labels)
                for metric in ("ari", "nmi"):
                    collected[(metric, None)].append(metrics[metric])
                    write(writers, file, dict(
                        **run_info, reference_run=previous, metric=metric, value=metrics[metric],
                        paired_customers=metrics["paired_customers"],
                    ))
            if method == "initialization":
                prior.append((run, labels))
            for row in alignment:
                cluster = row["reference_cluster"]
                if cluster is not None:
                    value = row["jaccard"]
                    collected[("jaccard", cluster)].append(value)
                    write(writers, file, dict(**run_info, reference_run=0, metric="jaccard",
                                              cluster=cluster, value=value))
        for (metric, cluster), observations in collected.items():
            stats = summarize(observations)
            write(writers, file, dict(candidate=name, method=method, record="summary",
                                      metric=metric, cluster=cluster, **stats))
            if metric == "ari":
                results[method] = stats["mean"]
    return dict(seed_ari_mean=results["initialization"], bootstrap_ari_mean=results["bootstrap"],
                subsample_ari_mean=results["subsample"])


def feature_sensitivity(writers, candidate, base, base_labels, matrices, fit_rows,
                        reference_rows, transform, settings):
    variants = [
        ("baseline", "exposure", transform, None),
        ("cumulative", "cumulative", transform, None),
        ("clip_p95", "exposure", replace(transform, upper_quantile=.95), None),
        ("no_scaling", "exposure", replace(transform, scale=False), None),
        ("exposure_floor_7", "exposure", replace(transform, min_exposure_days=7), None),
        ("exposure_floor_60", "exposure", replace(transform, min_exposure_days=60), None),
        ("digital_resolution_stress", "exposure", transform, None),
        *((f"omit_{feature}", "exposure", transform, feature) for feature in FEATURES),
    ]
    count, name = cluster_count(candidate), identifier(candidate)
    for variant, representation, config, omitted in variants:
        matrix = matrices[representation, config.min_exposure_days]
        reference = matrix[reference_rows]
        masked = 0
        if variant == "digital_resolution_stress":
            rng = np.random.default_rng(np.random.SeedSequence([settings.seed, 4]))
            affected = (rng.random(len(reference)) < .25) & (reference[:, 1] > 0)
            reference[affected, 1] = 0
            masked = int(np.count_nonzero(affected))
        frozen = variant in ("baseline", "digital_resolution_stress")
        model = base if frozen else fit_run(candidate, matrix, fit_rows, config, settings.seed,
                                            omitted)
        if omitted is not None:
            reference[:, FEATURES.index(omitted)] = np.nan
        values, labels = model.predict(reference)
        alignment = compare(
            writers, name, "feature_sensitivity", "base", variant, base_labels, labels,
            count, count, "frozen_native_prediction" if frozen
            else "separately_refitted_native_predictions",
        )
        jaccards = [row["jaccard"] for row in alignment if row["reference_cluster"] is not None]
        write(writers, "feature_ablation", dict(
            candidate=name, variant=variant, representation=representation,
            transform=asdict(config), omitted_feature=omitted,
            masked_reference_customers=masked, retained_features=retained(model),
            **score(values, labels, settings), **agreement(base_labels, labels),
            mean_aligned_jaccard=summarize(jaccards)["mean"],
            min_cluster_share=min_share(labels, count),
        ))


def retained(fitted):
    return fitted.pipeline.named_steps["behavior"].metadata()["retained_features"]


def profiles(raw, values, labels, count):
    result = {}
    for label in range(count):
        mask = labels == label
        means = []
        for column in raw[mask].T:
            defined = column[np.isfinite(column)]
            means.append(float(defined.mean()) if len(defined) else None)
        result[label] = {
            "customers": int(mask.sum()),
            "raw_behavior_means": dict(zip(FEATURES, means, strict=True)),
            "transformed_centroid": values[mask].mean(axis=0).tolist() if mask.any() else None,
        }
    return result


def training_reference(raw, values, labels, count, settings):
    edges = [drift_edges(column, settings.drift_bins) for column in raw.T]
    return dict(
        edges=edges,
        histograms=[drift_counts(column, bins) for column, bins in zip(raw.T, edges, strict=True)],
        counts=counts_for(labels, count),
        profiles=profiles(raw, values, labels, count),
    )


def temporal(writers, candidate, fitted, raw, train_cutoff, cutoff, masks, reference, settings):
    count, name = cluster_count(candidate), identifier(candidate)
    values, labels = fitted.predict(raw)
    results = []
    for cohort, mask in masks.items():
        x, y, matrix = values[mask], labels[mask], raw[mask]
        common = dict(candidate=name, evaluation_cutoff=cutoff, cohort=cohort)
        observed = counts_for(y, count)
        reference_counts = reference["counts"]
        segment = divergences(reference_counts, observed, settings.smoothing)
        write(writers, "drift_metrics", dict(
            **common, kind="segment_distribution", reference_counts=reference_counts.tolist(),
            observed_counts=observed.tolist(), **segment,
        ))
        shifts = []
        for index, label in enumerate([*range(count), "unassigned"]):
            share = observed[index] / len(y) if len(y) else None
            base_share = reference_counts[index] / reference_counts.sum()
            center = reference["profiles"].get(label, {}).get("transformed_centroid")
            current = x[y == label] if label != "unassigned" else x[y < 0]
            shift = float(np.linalg.norm(current.mean(axis=0) - center)) if (
                center is not None and len(current)
            ) else None
            if shift is not None:
                shifts.append(shift)
            write(writers, "drift_metrics", dict(
                **common, kind="cluster", cluster=label,
                reference_counts=reference_counts[index], observed_counts=observed[index],
                reference_share=base_share, observed_share=share,
                share_delta=share - base_share if share is not None else None, centroid_shift=shift,
            ))
        for feature, column, edges, point in zip(
            FEATURES, matrix.T, reference["edges"], reference["histograms"], strict=True,
        ):
            histogram = drift_counts(column, edges)
            write(writers, "drift_metrics", dict(
                **common, kind="feature", feature=feature, edges=edges.tolist(),
                reference_counts=point.tolist(), observed_counts=histogram.tolist(),
                **divergences(point, histogram, settings.smoothing),
            ))
        row = dict(
            **common, train_cutoff=train_cutoff,
            evidence=("exploratory_reused_m3" if cutoff == "2026-01-01T00:00:00Z"
                      else "chronological_diagnostic"),
            assignment_method="frozen_native_prediction", **score(x, y, settings),
            min_cluster_share=min_share(y, count), segment_psi=segment["psi"],
            segment_js_divergence=segment["js_divergence"],
            max_centroid_shift=max(shifts, default=None),
        )
        write(writers, "temporal_metrics", row)
        if cohort != "all" and len(y):
            results.append(row)
    return results


def descriptive_benchmarks(writers, raw, fit_rows, reference_rows, transform, settings):
    limit = min(settings.benchmark_limit, settings.silhouette_limit)
    subset = reference_rows[sample_indices(len(reference_rows), limit, settings.seed)]
    pipeline = preprocessing_pipeline(transform)
    pipeline.fit(raw[fit_rows])
    values = pipeline.transform(raw[subset])
    if len(values) < 2 or not values.shape[1]:
        return
    neighbors = min(5, len(values))
    distances = NearestNeighbors(n_neighbors=neighbors, n_jobs=1).fit(values).kneighbors(values)[0]
    for algorithm, params in (
        ("agglomerative", {"n_clusters": min(4, len(values))}),
        ("dbscan", {"min_samples": neighbors,
                    "eps": max(np.quantile(distances[:, -1], .9), 1e-8)}),
        ("hdbscan", {"min_cluster_size": min(len(values), max(5, round(len(values) * .03))),
                     "min_samples": neighbors}),
    ):
        candidate = Candidate(algorithm, "benchmark", DEFAULTS[algorithm] | params)
        model, seconds = fit(candidate, values, settings.seed)
        labels = np.full(len(raw), UNASSIGNED, dtype=int)
        labels[subset] = model.labels_
        write(writers, "model_comparison", dict(
            candidate=identifier(candidate), algorithm=algorithm, parameters=candidate.params,
            representation="exposure", assignment_method="sample_fit_labels_only",
            status="descriptive", fit_rows=len(subset), fit_seconds=seconds,
            retained_features=pipeline.named_steps["behavior"].metadata()["retained_features"],
            **population_metrics(labels), **internal_scores(values, model.labels_),
            sample_customers=len(subset),
        ))


MAXIMIZE = (
    "silhouette", "bootstrap_ari_mean", "subsample_ari_mean", "worst_temporal_silhouette",
    "worst_temporal_coverage_pct", "min_temporal_cluster_share", "coverage_pct", "min_cluster_share",
)
MINIMIZE = ("max_temporal_segment_js", "fit_seconds")


def pareto(rows):
    objectives = (*MAXIMIZE, *MINIMIZE)

    def complete(row):
        return (row["status"] == "fitted" and row["temporal_cohorts_expected"] > 0
                and row["temporal_cohorts_scored"] == row["temporal_cohorts_expected"]
                and all(row.get(key) is not None for key in objectives))

    def dominates(left, right):
        a = [left[k] for k in MAXIMIZE] + [-left[k] for k in MINIMIZE]
        b = [right[k] for k in MAXIMIZE] + [-right[k] for k in MINIMIZE]
        pairs = list(zip(a, b, strict=True))
        return all(x >= y for x, y in pairs) and any(x > y for x, y in pairs)

    eligible = [row for row in rows if complete(row)]
    for row in rows:
        row["pareto_efficient"] = (not any(dominates(other, row) for other in eligible)
                                   if complete(row) else None)


def temporal_summary(results):
    def extreme(field, reduction):
        return reduction((row[field] for row in results if row[field] is not None), default=None)

    return dict(
        worst_temporal_silhouette=extreme("silhouette", min),
        worst_temporal_coverage_pct=extreme("coverage_pct", min),
        min_temporal_cluster_share=extreme("min_cluster_share", min),
        max_temporal_segment_js=extreme("segment_js_divergence", max),
        temporal_cohorts_scored=sum(row["silhouette"] is not None for row in results),
        temporal_cohorts_expected=len(results),
    )


def threshold_failures(row, settings):
    checks = {
        "coverage_pct": settings.min_coverage_pct,
        "worst_temporal_coverage_pct": settings.min_coverage_pct,
        "min_cluster_share": settings.min_cluster_share,
        "min_temporal_cluster_share": settings.min_cluster_share,
        "bootstrap_ari_mean": settings.min_resample_ari,
        "subsample_ari_mean": settings.min_resample_ari,
    }
    return [f"{key}:undefined" if row[key] is None else key for key, minimum in checks.items()
            if row[key] is None or row[key] < minimum]


def run_evaluation(input_dir, output_dir, settings=Settings(), *, train_cutoff=None):
    started = perf_counter()
    source, output = Path(input_dir), Path(output_dir)
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"output directory already exists: {output}")
    input_manifest = source / "manifest.json"
    manifest = json.loads(input_manifest.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != "1.0" or manifest.get("rules_version") != "m2-rfm-v1":
        raise ValueError("expected an M2 feature bundle")
    entries = manifest["snapshots"]
    populated = [key for key in sorted(entries, key=timestamp) if entries[key]["customers"]]
    if train_cutoff is None and len(populated) >= 2:
        train_cutoff = populated[(len(populated) - 1) // 2]
    if train_cutoff not in populated[:-1] or entries[train_cutoff]["customers"] < 9:
        raise ValueError("M4 needs at least nine training customers and a later populated snapshot")
    selected = [key for key in populated if timestamp(key) >= timestamp(train_cutoff)]
    start = manifest["input_manifest"]["configuration"]["observation_start"] + "T00:00:00Z"
    feature_path = source / "customer_features.csv"
    feature_hash = checksum(feature_path)
    if feature_hash != manifest["tables"][feature_path.name]["sha256"]:
        raise ValueError("SHA-256 mismatch for customer_features.csv")

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".m4-", dir=output.parent) as staging, ExitStack() as inputs:
        bundle = Path(staging) / "bundle"
        bundle.mkdir()
        stream = snapshots(feature_path, entries, selected)
        inputs.callback(stream.close)
        train = next(stream, None)
        if train is None or train.cutoff != train_cutoff:
            raise ValueError("training snapshot missing or out of order")
        with ExitStack() as stack, threadpool_limits(limits=settings.threads):
            writers = {}
            libraries = [{key: value for key, value in lib.items() if key != "filepath"}
                         for lib in threadpool_info()]
            for filename, columns in OUTPUTS.items():
                target = stack.enter_context((bundle / filename).open("w", encoding="utf-8",
                                                                      newline=""))
                writers[filename] = csv.DictWriter(target, columns, lineterminator="\n")
                writers[filename].writeheader()
            metadata, split = evaluate(writers, train, stream, start, settings)
        result = dict(
            schema_version="m4-v1", configuration=asdict(settings),
            transform=asdict(TransformConfig()),
            observation_start=start, train_cutoff=train_cutoff, evaluation_cutoffs=selected[1:],
            input_manifest_sha256=checksum(input_manifest), input_features_sha256=feature_hash,
            fit_split=split, candidates=metadata, python=platform.python_version(),
            platform=platform.platform(), numerical_libraries=libraries,
            packages={name: version(name) for name in
                      ("numpy", "scipy", "scikit-learn", "joblib", "threadpoolctl")},
            tables={path.name: dict(sha256=checksum(path), bytes=path.stat().st_size)
                    for path in sorted(bundle.iterdir())},
            elapsed_seconds=perf_counter() - started,
        )
        write_json(bundle / "manifest.json", result)
        if output.exists() or output.is_symlink():
            raise FileExistsError(f"output directory already exists: {output}")
        bundle.rename(output)
    return result


def evaluate(writers, train, stream, start, settings):
    transform = TransformConfig()
    raw = train.matrix(start, "exposure", transform)
    matrices = {
        ("exposure", 30): raw,
        ("cumulative", 30): train.matrix(start, "cumulative", transform),
        **{("exposure", days): train.matrix(
            start, "exposure", replace(transform, min_exposure_days=days),
        ) for days in (7, 60)},
    }
    fit_rows, reference_rows = holdout_indices(len(raw), settings)
    fitted_runs, comparisons, metadata = {}, {}, {}
    for candidate in shortlist():
        count, name = cluster_count(candidate), identifier(candidate)
        fitted = fit_run(candidate, raw, fit_rows, transform, settings.seed)
        started = perf_counter()
        values, labels = fitted.predict(raw[reference_rows])
        predict_seconds = perf_counter() - started
        if fitted.model is not None:
            fit_labels = fitted.model.predict(fitted.transformed_fit)
        else:
            fit_labels = np.full(len(fit_rows), UNASSIGNED, dtype=int)
        reference = training_reference(
            raw[fit_rows], fitted.transformed_fit, fit_labels, count, settings,
        )
        fitted_runs[name] = candidate, fitted, labels, reference, []
        metadata[name] = dict(parameters=candidate.params,
                              preprocessing=fitted.pipeline.named_steps["behavior"].metadata())
        comparisons[name] = dict(
            candidate=name, algorithm=candidate.algorithm, parameters=candidate.params,
            representation="exposure", assignment_method="native_prediction_on_reference",
            status=fitted.status, fit_rows=len(fit_rows), fit_seconds=fitted.fit_seconds,
            preprocess_seconds=fitted.preprocess_seconds, predict_seconds=predict_seconds,
            retained_features=retained(fitted), **score(values, labels, settings),
            min_cluster_share=min_share(labels, count),
            behavior_profiles=reference["profiles"],
            interpretability=("diagonal Gaussian component means and posterior ambiguity"
                              if candidate.algorithm == "gmm" else
                              "nearest center; inspect original-unit behavior means by cluster"),
            **stability(writers, candidate, raw, fit_rows, reference_rows, labels, settings,
                        transform),
        )
        if candidate.algorithm == "gmm" and fitted.model is not None:
            comparisons[name].update(
                gmm_converged=fitted.model.converged_,
                mean_gmm_uncertainty=1 - fitted.model.predict_proba(values).max(axis=1).mean(),
            )
        feature_sensitivity(writers, candidate, fitted, labels, matrices, fit_rows,
                            reference_rows, transform, settings)

    for i, (name, (candidate, _, labels, _, _)) in enumerate(fitted_runs.items()):
        for other, (alternate, _, other_labels, _, _) in list(fitted_runs.items())[i + 1:]:
            compare(writers, name, "cross_candidate", name, other, labels, other_labels,
                    cluster_count(candidate), cluster_count(alternate))

    for snapshot in stream:
        later = snapshot.matrix(start, "exposure", transform)
        masks = cohort_masks(snapshot.ids, train.ids)
        for candidate, fitted, _, reference, results in fitted_runs.values():
            results.extend(temporal(writers, candidate, fitted, later, train.cutoff,
                                    snapshot.cutoff, masks, reference, settings))

    for name, (*_, results) in fitted_runs.items():
        row = comparisons[name]
        row.update(temporal_summary(results))
        row["threshold_failures"] = threshold_failures(row, settings)
    pareto(list(comparisons.values()))
    for row in comparisons.values():
        write(writers, "model_comparison", row)
    descriptive_benchmarks(writers, raw, fit_rows, reference_rows, transform, settings)
    split = dict(
        population=len(raw), fit_customers=len(fit_rows), reference_customers=len(reference_rows),
        unused_customers=len(raw) - len(fit_rows) - len(reference_rows),
    )
    return metadata, split
