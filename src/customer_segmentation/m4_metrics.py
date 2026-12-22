"""M4 agreement, holdout summaries and training-defined drift metrics."""
import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.spatial.distance import jensenshannon
from sklearn.metrics import adjusted_rand_score, normalized_mutual_info_score


def align(reference, alternate, reference_clusters=(), alternate_clusters=()):
    """Match positive overlaps on the same customers, retaining empty and unmatched labels."""
    reference, alternate = np.asarray(reference), np.asarray(alternate)
    if reference.ndim != 1 or reference.shape != alternate.shape:
        raise ValueError("alignment requires corresponding one-dimensional assignments")
    left = sorted(set(reference[reference >= 0]) | set(reference_clusters))
    right = sorted(set(alternate[alternate >= 0]) | set(alternate_clusters))
    overlap = np.zeros((len(left), len(right)), dtype=int)
    left_index = {label: i for i, label in enumerate(left)}
    right_index = {label: i for i, label in enumerate(right)}
    for a, b in zip(reference, alternate, strict=True):
        if a >= 0 and b >= 0:
            overlap[left_index[a], right_index[b]] += 1
    pairs = {i: j for i, j in zip(*linear_sum_assignment(overlap, maximize=True))
             if overlap[i, j] > 0}
    assigned = set(pairs.values())
    for i, label in enumerate(left):
        j = pairs.get(i)
        other = right[j] if j is not None else None
        a = int(np.count_nonzero(reference == label))
        b = int(np.count_nonzero(alternate == other)) if other is not None else 0
        shared = int(overlap[i, j]) if j is not None else 0
        yield alignment_row(label, other, a, b, shared)
    for j, label in enumerate(right):
        if j not in assigned:
            yield alignment_row(None, label, 0, int(np.count_nonzero(alternate == label)), 0)


def alignment_row(left, right, a, b, shared):
    union = a + b - shared
    return dict(reference_cluster=left, alternate_cluster=right, reference_customers=a,
                alternate_customers=b, overlap_customers=shared,
                reference_unmatched=a - shared, alternate_unmatched=b - shared,
                jaccard=shared / union if union else None)


def agreement(reference, alternate):
    mask = (reference >= 0) & (alternate >= 0)
    left, right = reference[mask], alternate[mask]
    if any(not 2 <= len(np.unique(labels)) < len(labels) for labels in (left, right)):
        return dict(ari=None, nmi=None, paired_customers=len(left))
    return dict(ari=adjusted_rand_score(left, right),
                nmi=normalized_mutual_info_score(left, right), paired_customers=len(left))


def summarize(values):
    valid = [value for value in values if value is not None]
    result = dict.fromkeys(("mean", "median", "std", "p05", "p95"))
    if valid:
        result.update(mean=np.mean(valid), median=np.median(valid), std=np.std(valid),
                      p05=np.quantile(valid, .05), p95=np.quantile(valid, .95))
    return dict(valid=len(valid), total=len(values), **result)


def drift_edges(values, bins):
    """Interior training quantiles; the outer bins extend to infinity."""
    defined = values[np.isfinite(values)]
    if not len(defined):
        return np.array([])
    low, high = np.min(defined), np.max(defined)
    if low == high:
        return np.array([low, np.nextafter(high, np.inf)])
    quantiles = np.quantile(defined, np.arange(1, bins) / bins)
    return np.unique(np.maximum(quantiles, np.nextafter(low, np.inf)))


def drift_counts(values, edges):
    finite = np.isfinite(values)
    bins = np.searchsorted(edges, values[finite], side="right")
    counts = np.bincount(bins, minlength=len(edges) + 1)
    return np.append(counts, np.count_nonzero(~finite))


def divergences(reference, observed, smoothing):
    if not reference.sum() or not observed.sum():
        return dict(psi=None, js_divergence=None)
    p = (reference + smoothing) / (reference.sum() + smoothing * len(reference))
    q = (observed + smoothing) / (observed.sum() + smoothing * len(observed))
    return dict(psi=float(np.sum((q - p) * np.log(q / p))),
                js_divergence=float(jensenshannon(p, q, base=2) ** 2))


def cohort_masks(ids, known_ids):
    seen = np.isin(ids, known_ids)
    return {"all": np.ones(len(ids), dtype=bool), "previously_observed": seen,
            "newly_acquired": ~seen}
