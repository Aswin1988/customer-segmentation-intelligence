"""Run and publish discovery and chronological M3 experiments."""
import csv
import json
import platform
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
from sklearn.decomposition import PCA
from threadpoolctl import threadpool_info, threadpool_limits

from customer_segmentation.evaluation import (
    MODEL_MEANS, PROFILE_FEATURES, SCORES, internal_scores, population_metrics, profiles,
    rfm_agreement, seed_agreement,
)
from customer_segmentation.modeling import (
    ALGORITHMS, NATIVE, UNASSIGNED, candidates, fit, sample_indices, validate_options,
)
from customer_segmentation.pipeline import OUTPUTS as M2_OUTPUTS
from customer_segmentation.preprocessing import (
    TransformConfig, behavioral_matrix, preprocessing_pipeline,
)
from customer_segmentation.rfm import SEGMENTS
from customer_segmentation.schema import checksum
from customer_segmentation.validation import timestamp

OUTPUTS = {
    "model_metrics.csv": (
        "run_id", "stage", "representation", "algorithm", "setting", "parameters",
        "train_cutoff", "evaluation_cutoff", "status", "fit_customers", "fit_seconds",
        "evaluation_sample_customers", "metric_customers", "metric_clusters", *SCORES,
        "reference_run_id", *(f"reference_{score}" for score in SCORES),
        "population", "assigned", "unassigned", "noise", "noise_pct_of_scored",
        "coverage_pct", "cluster_sizes", "gmm_aic_train", "gmm_bic_train", "gmm_converged",
        "gmm_mean_uncertainty", "gmm_uncertainty_p90", "seed_ari_mean", "seed_ari_min",
        "seed_ari_pairs", "rfm_ari_inliers",
    ),
    "cluster_assignments.csv": (
        "run_id", "cutoff_utc", "customer_id", "cluster", "max_gmm_posterior", "rfm_segment",
    ),
    "cluster_profiles.csv": (
        "run_id", "cutoff_utc", "cluster", "customers", "recognized_revenue_paise",
        "settled_orders", "order_weighted_aov_paise",
        *(f"mean_{feature}" for feature in PROFILE_FEATURES), *MODEL_MEANS, "rfm_counts",
    ),
    "pca_projections.csv": (
        "stage", "representation", "cutoff_utc", "customer_id", "pc1", "pc2",
    ),
}


@dataclass(frozen=True)
class Experiment:
    seeds: tuple = (42, 43, 44)
    cluster_counts: tuple = tuple(range(2, 11))
    algorithms: tuple = tuple(ALGORITHMS)
    representations: tuple = ("cumulative", "exposure")
    sample_limit: int = 1500
    temporal_k: int = 4
    threads: int = 1
    transform: TransformConfig = TransformConfig()

    def __post_init__(self):
        if (not self.seeds or len(set(self.seeds)) != len(self.seeds)
                or any(not 0 <= seed < 2**32 for seed in self.seeds)):
            raise ValueError("provide distinct seeds in [0, 2**32)")
        if (not self.cluster_counts or min(self.cluster_counts) < 2
                or len(set(self.cluster_counts)) != len(self.cluster_counts)
                or self.temporal_k < 2):
            raise ValueError("cluster counts must be distinct integers of at least 2")
        if (not self.algorithms or set(self.algorithms) - ALGORITHMS.keys()
                or len(set(self.algorithms)) != len(self.algorithms)):
            raise ValueError("provide distinct supported algorithms")
        if (not self.representations or set(self.representations) - {"cumulative", "exposure"}
                or len(set(self.representations)) != len(self.representations)):
            raise ValueError("provide distinct supported representations")
        if not 2 <= self.sample_limit <= 3000 or not 1 <= self.threads <= 8:
            raise ValueError("sample limit must be 2–3000 and threads 1–8")


@dataclass(frozen=True)
class Snapshot:
    cutoff: str
    rows: list
    segments: np.ndarray
    revenue: int


def load_snapshots(input_dir, train_cutoff):
    manifest_path = input_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != "1.0" or manifest.get("rules_version") != "m2-rfm-v1":
        raise ValueError("expected an M2 feature and RFM bundle")
    entries = manifest["snapshots"]
    cutoffs = sorted(entries, key=timestamp)
    populated = [cutoff for cutoff in cutoffs if entries[cutoff]["customers"]]
    if not populated or cutoffs[-1] != populated[-1]:
        raise ValueError("the final snapshot must contain customers")
    final = cutoffs[-1]
    if train_cutoff is None and len(populated) > 1:
        train_cutoff = populated[(len(populated) - 1) // 2]
    if train_cutoff is not None and train_cutoff not in populated[:-1]:
        raise ValueError("training cutoff must be populated and strictly before the final snapshot")
    selected = [final] if train_cutoff is None else [final, train_cutoff]

    tables = {}
    for filename in ("customer_features.csv", "rfm_segments.csv"):
        path = input_dir / filename
        if checksum(path) != manifest["tables"][filename]["sha256"]:
            raise ValueError(f"SHA-256 mismatch for {filename}")
        groups = {cutoff: {} for cutoff in selected}
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            if tuple(reader.fieldnames or ()) != M2_OUTPUTS[filename]:
                raise ValueError(f"unexpected schema for {filename}")
            for row in reader:
                group = groups.get(row["cutoff_utc"])
                if group is not None:
                    key = row["customer_id"]
                    if not key or key in group:
                        raise ValueError(f"invalid or duplicate customer key in {filename}")
                    group[key] = row
        tables[filename] = groups

    snapshots = []
    for cutoff in selected:
        features = tables["customer_features.csv"][cutoff]
        segments = tables["rfm_segments.csv"][cutoff]
        keys = sorted(features)
        if features.keys() != segments.keys():
            raise ValueError(f"M2 feature/RFM population mismatch at {cutoff}")
        rows = [features[key] for key in keys]
        labels = np.array([segments[key]["segment"] for key in keys])
        revenue = sum(int(row["observed_monetary_paise"]) for row in rows)
        expected = entries[cutoff]
        if (len(keys) != expected["customers"] or revenue != expected["recognized_revenue_paise"]
                or set(labels) - set(SEGMENTS)):
            raise ValueError(f"M2 snapshot fails reconciliation at {cutoff}")
        snapshots.append(Snapshot(cutoff, rows, labels, revenue))
    return manifest, snapshots[0], snapshots[-1] if train_cutoff else None


def json_cell(value):
    return json.dumps(value, sort_keys=True, allow_nan=False)


def fit_pca(x_train, x_eval):
    dimension = min(x_train.shape[0], x_train.shape[1], 2)
    if not dimension:
        return np.zeros((len(x_eval), 2)), []
    model = PCA(n_components=dimension, svd_solver="full").fit(x_train)
    coordinates = np.pad(model.transform(x_eval), ((0, 0), (0, 2 - dimension)))
    return coordinates, model.explained_variance_ratio_.tolist()


def evaluate_candidate(candidate, experiment, fit_values, evaluation, sample):
    labels = np.full(len(evaluation), UNASSIGNED, dtype=int)
    posterior = [None] * len(evaluation)
    algorithm = candidate.algorithm
    desired = candidate.params.get("n_clusters", candidate.params.get("n_components", 2))
    if not fit_values.shape[1]:
        return labels, posterior, {"status": "no_variable_features", "fit_customers": 0}
    if len(fit_values) < desired:
        return labels, posterior, {"status": "insufficient_fit_rows", "fit_customers": 0}
    seed = experiment.seeds[0]
    model, seconds = fit(candidate, fit_values, seed)
    metrics = {"status": "fitted", "fit_customers": len(fit_values), "fit_seconds": seconds}
    if algorithm in NATIVE:
        labels = model.predict(evaluation)
        seed_labels = [labels[sample]]
        for seed in experiment.seeds[1:]:
            alternate, _ = fit(candidate, fit_values, seed)
            seed_labels.append(alternate.predict(evaluation[sample]))
        metrics.update(seed_agreement(seed_labels))
    else:
        labels[sample] = model.labels_
    if algorithm == "gmm":
        posterior = model.predict_proba(evaluation).max(axis=1)
        uncertainty = 1 - posterior
        metrics.update({
            "gmm_aic_train": model.aic(fit_values), "gmm_bic_train": model.bic(fit_values),
            "gmm_converged": model.converged_, "gmm_mean_uncertainty": np.mean(uncertainty),
            "gmm_uncertainty_p90": np.quantile(uncertainty, 0.90),
        })
    return labels, posterior, metrics


def export_candidate(writers, identifier, snapshot, labels, posterior, matrix):
    totals = [0, 0]
    for profile in profiles(snapshot.rows, labels, snapshot.segments, matrix):
        totals[0] += profile["customers"]
        totals[1] += profile["recognized_revenue_paise"]
        profile["rfm_counts"] = json_cell(profile["rfm_counts"])
        writers["cluster_profiles.csv"].writerow({
            "run_id": identifier, "cutoff_utc": snapshot.cutoff, **profile,
        })
    if totals != [len(snapshot.rows), snapshot.revenue]:
        raise ValueError(f"M3 profile fails reconciliation for {identifier}")
    writers["cluster_assignments.csv"].writerows(
        {"run_id": identifier, "cutoff_utc": snapshot.cutoff,
         "customer_id": row["customer_id"], "cluster": label,
         "max_gmm_posterior": probability, "rfm_segment": segment}
        for row, label, probability, segment in zip(
            snapshot.rows, labels, posterior, snapshot.segments, strict=True,
        )
    )


def write_pca_chart(path, coordinates, labels, explained, title):
    palette = ("#17677b", "#b84a25", "#7046a0", "#398146", "#855418",
               "#2654a3", "#a73976", "#596b30", "#592e34", "#373d48")
    lower = coordinates.min(axis=0)
    span = coordinates.max(axis=0) - lower
    relative = (coordinates - lower) / np.where(span > 0, span, 1)
    relative[:, span == 0] = 0.5
    points = relative * [580, -330] + [70, 405]
    variance = [*explained, 0, 0]
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 850 475" role="img">',
        f"<title>{title}</title>",
        '<rect width="850" height="475" fill="white"/>',
        f'<text x="55" y="35" font-size="19" font-family="sans-serif">{title}</text>',
        '<path d="M 60,65 V 415 H 660" fill="none" stroke="#4a5058"/>',
        f'<text x="320" y="449" font-family="sans-serif">PC1 ({variance[0]:.1%})</text>',
        f'<text transform="translate(25 285) rotate(-90)" font-family="sans-serif">'
        f'PC2 ({variance[1]:.1%})</text>',
    ]
    colors = {label: palette[int(label) % len(palette)] if label >= 0 else "#888888"
              for label in np.unique(labels)}
    parts.extend(
        f'<circle cx="{x:.2f}" cy="{y:.2f}" r="2.6" fill="{colors[label]}" opacity=".55"/>'
        for (x, y), label in zip(points, labels, strict=True)
    )
    for index, (label, color) in enumerate(colors.items()):
        name = f"Cluster {label}" if label >= 0 else "Unassigned"
        y = 80 + index * 21
        parts.append(f'<circle cx="695" cy="{y}" r="4" fill="{color}"/>'
                     f'<text x="709" y="{y + 5}" font-family="sans-serif">{name}</text>')
    parts.append("</svg>")
    path.write_bytes("\n".join(parts).encode("utf-8"))


def run_stage(bundle, writers, stage, representation, train, evaluation, start,
              experiment, options):
    def matrix(snapshot):
        return behavioral_matrix(snapshot.rows, snapshot.cutoff, start, representation,
                                 experiment.transform.min_exposure_days)

    pipeline = preprocessing_pipeline(experiment.transform)
    train_matrix = matrix(train)
    evaluation_matrix = train_matrix if train is evaluation else matrix(evaluation)
    x_train = pipeline.fit_transform(train_matrix)
    x_eval = x_train if train is evaluation else pipeline.transform(evaluation_matrix)
    sample = sample_indices(len(x_eval), experiment.sample_limit, experiment.seeds[0])
    projection, explained = fit_pca(x_train, x_eval)
    writers["pca_projections.csv"].writerows(
        {"stage": stage, "representation": representation, "cutoff_utc": evaluation.cutoff,
         "customer_id": row["customer_id"], "pc1": point[0], "pc2": point[1]}
        for row, point in zip(evaluation.rows, projection, strict=True)
    )
    algorithms = [name for name in ALGORITHMS if name in experiment.algorithms
                  and (stage == "discovery" or name in NATIVE)]
    counts = experiment.cluster_counts if stage == "discovery" else (experiment.temporal_k,)
    sample_values = x_eval[sample]
    grid_values = sample_values if x_eval.shape[1] else np.zeros((len(sample), 1))
    reference_count = min(counts, key=lambda count: (abs(count - 4), count))
    reference = reference_id = None
    for candidate in candidates(algorithms, counts, options, grid_values):
        identifier = f"{stage}/{representation}/{candidate.algorithm}/{candidate.setting}"
        fit_values = x_train if candidate.algorithm in NATIVE else sample_values
        labels, posterior, metrics = evaluate_candidate(
            candidate, experiment, fit_values, x_eval, sample,
        )
        if candidate.algorithm == "kmeans" and candidate.setting == f"k{reference_count}":
            reference, reference_id = labels[sample], identifier
            if metrics["status"] == "fitted":
                write_pca_chart(bundle / f"pca_{stage}_{representation}.svg",
                                projection[sample], reference, explained,
                                f"K-Means k={reference_count} · {stage} · {representation}")
        sample_labels = labels[sample]
        metrics.update(internal_scores(sample_values, sample_labels))
        if reference is not None and candidate.algorithm not in NATIVE:
            mask = sample_labels >= 0
            paired = internal_scores(sample_values[mask], reference[mask])
            metrics.update({f"reference_{score}": paired[score] for score in SCORES})
            metrics["reference_run_id"] = reference_id
        metrics.update(population_metrics(labels))
        metrics["cluster_sizes"] = json_cell(metrics["cluster_sizes"])
        metrics["rfm_ari_inliers"] = rfm_agreement(labels, evaluation.segments)
        writers["model_metrics.csv"].writerow({
            "run_id": identifier, "stage": stage, "representation": representation,
            "algorithm": candidate.algorithm, "setting": candidate.setting,
            "parameters": json_cell(candidate.params), "train_cutoff": train.cutoff,
            "evaluation_cutoff": evaluation.cutoff, "evaluation_sample_customers": len(sample),
            **metrics,
        })
        export_candidate(writers, identifier, evaluation, labels, posterior, evaluation_matrix)
    return pipeline.named_steps["behavior"].metadata() | {
        "train_cutoff": train.cutoff, "evaluation_cutoff": evaluation.cutoff,
        "train_customers": len(train.rows), "evaluation_customers": len(evaluation.rows),
        "pca_explained_variance_ratio": explained,
    }


def write_json(path, payload):
    payload_bytes = (json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
    path.write_bytes(payload_bytes)


def run_segmentation(input_dir, output_dir, experiment=Experiment(), *,
                     train_cutoff=None, options=None):
    started = perf_counter()
    input_dir, output = Path(input_dir), Path(output_dir)
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"output directory already exists: {output}")
    options = options if options is not None else {}
    if not isinstance(options, dict):
        raise ValueError("algorithm options must be a JSON object")
    validate_options(options)
    input_manifest, final, train = load_snapshots(input_dir, train_cutoff)
    start = input_manifest["input_manifest"]["configuration"]["observation_start"] + "T00:00:00Z"
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".m3-", dir=output.parent) as staging:
        bundle = Path(staging) / "bundle"
        bundle.mkdir()
        metadata = {}
        with ExitStack() as stack, threadpool_limits(limits=experiment.threads):
            libraries = threadpool_info()
            for library in libraries:
                library.pop("filepath", None)
            writers = {}
            for filename, columns in OUTPUTS.items():
                stream = stack.enter_context((bundle / filename).open(
                    "w", encoding="utf-8", newline="",
                ))
                writers[filename] = csv.DictWriter(stream, columns, lineterminator="\n")
                writers[filename].writeheader()
            for representation in experiment.representations:
                metadata[f"discovery/{representation}"] = run_stage(
                    bundle, writers, "discovery", representation, final, final, start,
                    experiment, options,
                )
                if train is not None and NATIVE.intersection(experiment.algorithms):
                    metadata[f"temporal/{representation}"] = run_stage(
                        bundle, writers, "temporal", representation, train, final, start,
                        experiment, options,
                    )
        write_json(bundle / "preprocessing_metadata.json", metadata)
        manifest = {
            "schema_version": "1.0", "configuration": asdict(experiment),
            "algorithm_options": options, "observation_start": start,
            "discovery_cutoff": final.cutoff,
            "temporal_train_cutoff": train.cutoff if train else None,
            "input_manifest_sha256": checksum(input_dir / "manifest.json"),
            "input_tables": {name: input_manifest["tables"][name]
                             for name in ("customer_features.csv", "rfm_segments.csv")},
            "python": platform.python_version(), "platform": platform.platform(),
            "packages": {name: version(name) for name in
                         ("numpy", "scipy", "scikit-learn", "joblib", "threadpoolctl")},
            "numerical_libraries": libraries, "tables": {
                path.name: {"sha256": checksum(path), "bytes": path.stat().st_size}
                for path in sorted(bundle.iterdir())
            },
        }
        manifest["elapsed_seconds"] = perf_counter() - started
        write_json(bundle / "manifest.json", manifest)
        if output.exists() or output.is_symlink():
            raise FileExistsError(f"output directory already exists: {output}")
        bundle.rename(output)
    return manifest
