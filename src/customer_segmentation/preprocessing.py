"""Fit point-in-time feature transformations for clustering."""
from dataclasses import dataclass

import numpy as np
from sklearn.base import BaseEstimator, TransformerMixin
from sklearn.pipeline import Pipeline

from customer_segmentation.validation import timestamp

# One representation per behavior. Tenure and cutoff only define exposure.
FEATURES = ("observed_frequency", "resolved_sessions", "observed_recency_days",
            "observed_aov_paise")


@dataclass(frozen=True)
class TransformConfig:
    log: bool = True
    upper_quantile: float = 0.99
    correlation_limit: float = 0.90
    min_exposure_days: float = 30.0
    scale: bool = True

    def __post_init__(self):
        if not 0 < self.upper_quantile <= 1 or not 0 < self.correlation_limit <= 1:
            raise ValueError("quantile and correlation limit must be in (0, 1]")
        if not np.isfinite(self.min_exposure_days) or self.min_exposure_days <= 0:
            raise ValueError("minimum exposure must be positive and finite")


def number(value):
    if value is None or value == "":
        return np.nan
    result = float(value)
    if not np.isfinite(result) or result < 0:
        raise ValueError("modeling inputs must be nonnegative and finite")
    return result


def behavioral_matrix(rows, cutoff, observation_start, representation, min_exposure_days):
    """Build allowlisted columns in modeling units using only this cutoff's dates."""
    window = (timestamp(cutoff) - timestamp(observation_start)).total_seconds() / 86400
    if window < 0 or representation not in ("cumulative", "exposure"):
        raise ValueError("invalid observation window or representation")
    matrix = np.array([[number(row[name]) for name in FEATURES] for row in rows], dtype=float)
    matrix = matrix.reshape(-1, len(FEATURES))
    tenure = np.array([number(row["tenure_days"]) for row in rows])
    if np.isnan(tenure).any():
        raise ValueError("tenure is required to determine observed exposure")
    exposure = np.minimum(tenure, window)
    # A defined zero AOV (zero-net orders) remains zero. Undefined AOV is imputed.
    no_purchase = matrix[:, 0] == 0
    matrix[no_purchase, 2] = exposure[no_purchase]
    matrix[no_purchase, 3] = np.nan
    matrix[:, 3] /= 100  # INR per settled order
    if representation == "exposure":
        matrix[:, :2] *= (30 / np.maximum(exposure, min_exposure_days))[:, None]
        matrix[:, 2] /= np.maximum(exposure, 1)
        matrix[no_purchase, 2] = 1
    return matrix


class BehaviorTransformer(TransformerMixin, BaseEstimator):
    def __init__(self, config=TransformConfig()):
        self.config = config

    def _prepare(self, matrix):
        values = np.minimum(np.where(np.isnan(matrix), self.medians_, matrix), self.caps_)
        if self.config.log:
            values = np.log1p(values)
        return values

    def fit(self, matrix, y=None):
        self.medians_ = np.zeros(len(FEATURES))
        self.caps_ = np.zeros(len(FEATURES))
        for index, column in enumerate(matrix.T):
            defined = column[~np.isnan(column)]
            if defined.size:
                self.medians_[index] = np.median(defined)
                self.caps_[index] = np.quantile(defined, self.config.upper_quantile)
        values = self._prepare(matrix)
        self.means_ = values.mean(axis=0)
        self.scales_ = values.std(axis=0)
        self.kept_ = []
        self.dropped_ = {}
        for index, name in enumerate(FEATURES):
            if self.scales_[index] <= 1e-12:
                self.dropped_[name] = "constant after transformation"
                continue
            correlated = next(
                (prior for prior in self.kept_
                 if abs(np.corrcoef(values[:, prior], values[:, index])[0, 1])
                 > self.config.correlation_limit), None,
            )
            if correlated is None:
                self.kept_.append(index)
            else:
                self.dropped_[name] = f"correlated with {FEATURES[correlated]}"
        return self

    def transform(self, matrix):
        values = self._prepare(matrix)[:, self.kept_]
        if self.config.scale:
            values = (values - self.means_[self.kept_]) / self.scales_[self.kept_]
        return values

    def metadata(self):
        return {
            "input_features": FEATURES,
            "retained_features": [FEATURES[i] for i in self.kept_],
            "dropped_features": self.dropped_,
            "medians": self.medians_.tolist(), "upper_caps": self.caps_.tolist(),
            "means_after_transform": self.means_.tolist(),
            "std_after_transform": self.scales_.tolist(),
        }


def preprocessing_pipeline(config):
    return Pipeline([("behavior", BehaviorTransformer(config))])
