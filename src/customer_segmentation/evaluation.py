"""Noise-aware internal metrics, seed agreement, and reconciled profiles."""
from collections import Counter
from itertools import combinations
from math import fsum

import numpy as np
from sklearn.metrics import (
    adjusted_rand_score, calinski_harabasz_score, davies_bouldin_score, silhouette_score,
)

from customer_segmentation.modeling import NOISE, UNASSIGNED
from customer_segmentation.preprocessing import FEATURES

SCORES = ("silhouette", "davies_bouldin", "calinski_harabasz")
PROFILE_FEATURES = (
    "observed_frequency", "observed_recency_days", "observed_aov_paise",
    "resolved_sessions", "tenure_days",
)
MODEL_MEANS = tuple(f"mean_model_input_{name}" for name in FEATURES)


def internal_scores(values, labels):
    inliers = labels >= 0
    count = int(inliers.sum())
    clusters = len(np.unique(labels[inliers]))
    scores = dict.fromkeys(SCORES)
    if 2 <= clusters < count:
        x, y = values[inliers], labels[inliers]
        scores = dict(zip(SCORES, (
            silhouette_score(x, y), davies_bouldin_score(x, y),
            calinski_harabasz_score(x, y),
        )))
    return scores | {"metric_customers": count, "metric_clusters": clusters}


def population_metrics(labels):
    sizes = Counter(map(int, labels))
    fitted_or_predicted = len(labels) - sizes[UNASSIGNED]
    return {
        "population": len(labels),
        "assigned": fitted_or_predicted - sizes[NOISE],
        "unassigned": sizes[UNASSIGNED],
        "noise": sizes[NOISE],
        "noise_pct_of_scored": 100 * sizes[NOISE] / fitted_or_predicted
        if fitted_or_predicted else None,
        "coverage_pct": 100 * (fitted_or_predicted - sizes[NOISE]) / len(labels),
        "cluster_sizes": {key: value for key, value in sorted(sizes.items()) if key >= 0},
    }


def seed_agreement(label_runs):
    scores = [adjusted_rand_score(left, right)
              for left, right in combinations(label_runs, 2)]
    return {"seed_ari_mean": fsum(scores) / len(scores) if scores else None,
            "seed_ari_min": min(scores, default=None), "seed_ari_pairs": len(scores)}


def rfm_agreement(labels, segments):
    active = labels >= 0
    if len(np.unique(labels[active])) < 2 or len(set(segments[active])) < 2:
        return None
    return adjusted_rand_score(segments[active], labels[active])


def profiles(rows, labels, segments, matrix):
    groups = {}
    for index, (row, label, segment) in enumerate(zip(rows, labels, segments, strict=True)):
        groups.setdefault(int(label), []).append((row, segment, index))
    for label, group in sorted(groups.items()):
        revenue = sum(int(row["observed_monetary_paise"]) for row, _, _ in group)
        orders = sum(int(row["observed_frequency"]) for row, _, _ in group)
        model_values = matrix[[index for _, _, index in group]]
        yield {
            "cluster": label, "customers": len(group), "recognized_revenue_paise": revenue,
            "settled_orders": orders,
            "order_weighted_aov_paise": revenue / orders if orders else None,
            "rfm_counts": dict(sorted(Counter(segment for _, segment, _ in group).items())),
        } | {f"mean_{name}": mean_defined(row[name] for row, _, _ in group)
             for name in PROFILE_FEATURES} | {
            name: mean_defined(column[~np.isnan(column)])
            for name, column in zip(MODEL_MEANS, model_values.T, strict=True)
        }


def mean_defined(values):
    defined = [float(value) for value in values if value not in ("", None)]
    return fsum(defined) / len(defined) if defined else None
