"""Reusable RFM cutpoints and ordered, mutually exclusive segment rules."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from math import isfinite
from statistics import quantiles

from customer_segmentation.features import KEY

RFM = ("observed_recency_days", "observed_frequency", "observed_monetary_paise")
SCORE_COLUMNS = KEY + RFM + ("r_score", "f_score", "m_score")
SEGMENT_COLUMNS = KEY + ("segment",)
SEGMENTS = (
    "Champions", "Loyal customers", "Potential loyalists", "New customers",
    "At-risk customers", "Dormant customers", "Non-purchasers",
)


@dataclass(frozen=True)
class Thresholds:
    recency: tuple
    frequency: tuple
    monetary: tuple
    fitted_at_utc: str | None = None

    def __post_init__(self):
        for field in ("recency", "frequency", "monetary"):
            edges = tuple(getattr(self, field))
            if (len(edges) not in (0, 4)
                    or any(type(edge) not in (int, float) or not isfinite(edge) or edge < 0
                           for edge in edges)
                    or tuple(sorted(edges)) != edges):
                raise ValueError(f"{field} requires four sorted nonnegative cutpoints or []")
            object.__setattr__(self, field, edges)

    @classmethod
    def fit(cls, features, cutoff):
        purchasers = [row for row in features if row["observed_frequency"]]
        edges = []
        for metric in RFM:
            values = [row[metric] for row in purchasers]
            if not values:
                edges.append(())
            elif min(values) == max(values):
                edges.append((values[0],) * 4)
            else:
                edges.append(tuple(quantiles(values, n=5, method="inclusive")))
        return cls(*edges, fitted_at_utc=cutoff)

    def scores(self, row):
        if not row["observed_frequency"]:
            return (0, 0, 0)
        return (
            6 - ascending_score(row[RFM[0]], self.recency),
            ascending_score(row[RFM[1]], self.frequency),
            ascending_score(row[RFM[2]], self.monetary),
        )


def ascending_score(value, edges):
    if not edges:
        return 3
    return 1 + (bisect_left(edges, value) + bisect_right(edges, value)) // 2


def segment(row, scores):
    r, f, m = scores
    frequency = row["observed_frequency"]
    if not frequency:
        return "Non-purchasers"
    recency = row["observed_recency_days"]
    if recency >= 180:
        return "Dormant customers"
    if recency >= 90:
        return "At-risk customers"
    if frequency == 1 and row["tenure_days"] <= 30:
        return "New customers"
    if frequency > 1 and min(r, f, m) >= 4:
        return "Champions"
    if frequency > 1 and f >= 3:
        return "Loyal customers"
    return "Potential loyalists"
