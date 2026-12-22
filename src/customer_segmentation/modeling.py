"""Candidate construction and bounded model fitting."""
from dataclasses import dataclass
from time import perf_counter

import numpy as np
from sklearn.cluster import AgglomerativeClustering, DBSCAN, HDBSCAN, KMeans, MiniBatchKMeans
from sklearn.mixture import GaussianMixture
from sklearn.neighbors import NearestNeighbors

ALGORITHMS = {
    "kmeans": KMeans, "minibatch": MiniBatchKMeans, "gmm": GaussianMixture,
    "agglomerative": AgglomerativeClustering, "dbscan": DBSCAN, "hdbscan": HDBSCAN,
}
NATIVE = frozenset(("kmeans", "minibatch", "gmm"))
NOISE = -1
UNASSIGNED = -2
DEFAULTS = {
    "kmeans": {"n_init": 10},
    "minibatch": {"n_init": 5, "batch_size": 1024},
    "gmm": {"n_init": 2, "reg_covar": 1e-4, "max_iter": 200},
    "agglomerative": {"linkage": "ward"},
    "dbscan": {"n_jobs": 1},
    "hdbscan": {"n_jobs": 1},
}
OPTIONS = {
    "kmeans": {"n_init", "max_iter", "tol", "init", "algorithm"},
    "minibatch": {"n_init", "max_iter", "tol", "init", "batch_size", "reassignment_ratio"},
    "gmm": {"n_init", "max_iter", "tol", "reg_covar", "covariance_type", "init_params"},
    "agglomerative": {"linkage", "metric"},
    "dbscan": {"eps", "min_samples", "metric", "p"},
    "hdbscan": {"min_cluster_size", "min_samples", "metric", "cluster_selection_method",
                "cluster_selection_epsilon", "allow_single_cluster"},
}


@dataclass(frozen=True)
class Candidate:
    algorithm: str
    setting: str
    params: dict

    def estimator(self, seed):
        params = dict(self.params)
        if self.algorithm in NATIVE:
            params["random_state"] = seed
        return ALGORITHMS[self.algorithm](**params)


def validate_options(options):
    for name, params in options.items():
        if name not in OPTIONS or not isinstance(params, dict) or params.keys() - OPTIONS[name]:
            raise ValueError(f"unsupported algorithm options for {name}")
        if params.get("metric") == "precomputed":
            raise ValueError("the clustering input consists of features, not precomputed distances")


def candidates(algorithms, counts, options, fit_sample):
    for name in algorithms:
        params = DEFAULTS[name] | options.get(name, {})
        if name == "dbscan":
            for min_samples in ([params["min_samples"]] if "min_samples" in params else [5, 10]):
                if min_samples > len(fit_sample):
                    continue
                if "eps" in params:
                    yield Candidate(name, f"m{min_samples}", params | {"min_samples": min_samples})
                    continue
                neighbors = NearestNeighbors(n_neighbors=min_samples, n_jobs=1,
                                             metric=params.get("metric", "euclidean"),
                                             p=params.get("p", 2)).fit(fit_sample)
                radii = neighbors.kneighbors(fit_sample)[0][:, -1]
                for quantile in (0.70, 0.90):
                    eps = max(float(np.quantile(radii, quantile)), 1e-8)
                    yield Candidate(name, f"m{min_samples}-q{quantile}", params | {
                        "eps": eps, "min_samples": min_samples,
                    })
        elif name == "hdbscan":
            sizes = ([params["min_cluster_size"]] if "min_cluster_size" in params else
                     sorted({max(5, round(len(fit_sample) * fraction))
                             for fraction in (0.01, 0.03, 0.05)}))
            for size in sizes:
                for minimum in ([params["min_samples"]] if "min_samples" in params else [5, 10]):
                    if size <= len(fit_sample) and (minimum or size) <= len(fit_sample):
                        yield Candidate(name, f"c{size}-m{minimum}", params | {
                            "min_cluster_size": size, "min_samples": minimum,
                        })
        else:
            key = "n_components" if name == "gmm" else "n_clusters"
            for count in counts:
                yield Candidate(name, f"k{count}", params | {key: count})


def sample_indices(population, limit, seed):
    if population <= limit:
        return np.arange(population)
    return np.sort(np.random.default_rng(seed).choice(population, limit, replace=False))


def fit(candidate, values, seed):
    model = candidate.estimator(seed)
    start = perf_counter()
    model.fit(values)
    return model, perf_counter() - start
