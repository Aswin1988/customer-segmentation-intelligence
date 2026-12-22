"""Descriptive profiles and configurable behavior-based opportunity rules."""
from collections import Counter
from dataclasses import dataclass

import numpy as np

from customer_segmentation.features import FEATURE_COLUMNS
from customer_segmentation.schema import CATEGORIES


@dataclass(frozen=True)
class Rules:
    min_gap: float = .05
    min_audience: int = 1
    lapsed_days: float = 90
    activation_tenure_days: float = 30
    min_posterior: float = .6

    def __post_init__(self):
        if not (np.isfinite(self.lapsed_days) and self.lapsed_days > 0
                and np.isfinite(self.activation_tenure_days) and self.activation_tenure_days >= 0
                and 0 < self.min_gap <= 1 and 0 <= self.min_posterior <= 1
                and type(self.min_audience) is int and self.min_audience > 0):
            raise ValueError("invalid interpretation or opportunity rule settings")


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def measurements(rows):
    return {key: np.array([float(row[key]) if row[key] != "" else np.nan for row in rows])
            for key in FEATURE_COLUMNS[2:]}


def distribution(values):
    defined = values[np.isfinite(values)]
    result = dict(defined=len(defined), missing=len(values) - len(defined),
                  missing_share=ratio(len(values) - len(defined), len(values)),
                  mean=None, p25=None, median=None, p75=None, p90=None, minimum=None,
                  maximum=None, variance=None)
    if len(defined):
        p25, median, p75, p90 = np.quantile(defined, [.25, .5, .75, .9]).tolist()
        result.update(mean=float(defined.mean()), p25=p25, median=median, p75=p75,
                      p90=p90, minimum=float(defined.min()), maximum=float(defined.max()), variance=float(defined.var()))
    return result


def signals(values, rules):
    orders = values["observed_frequency"]
    recency = values["observed_recency_days"]
    tenure = values["tenure_days"]
    sessions = values["resolved_sessions"]
    categories = {category: values[f"{category}_settled_orders"] for category in CATEGORIES}
    breadth = sum((column > 0).astype(int) for column in categories.values())
    everyone = np.ones(len(orders), dtype=bool)
    purchases = orders > 0
    recent = purchases & (recency < rules.lapsed_days)
    return {
        "activation": (everyone, (orders == 0) & (tenure >= rules.activation_tenure_days)),
        "retention": (purchases, purchases & (recency >= rules.lapsed_days)),
        "repeat_purchase": (recent, recent & (orders == 1)),
        "digital_journey": (everyone, sessions == 0),
        "campaign_exposure": (everyone, values["campaign_exposures"] > 0),
        "repeat_purchasers": (purchases, orders > 1),
        "discount_optimization": (purchases, purchases & (values["discounted_order_share"] > .5)),
        **{f"cross_sell/{category}": (recent, recent & (breadth == 1) & (column == 0))
           for category, column in categories.items()},
        **{f"personalization/{category}": (recent, recent & (column > 0) & (column > orders / 2))
           for category, column in categories.items()},
    }


def evidence(masks, subset):
    denominator, qualifying = masks
    n = int(np.count_nonzero(denominator & subset))
    count = int(np.count_nonzero(qualifying & subset))
    return dict(count=count, denominator=n, rate=ratio(count, n))


INTERPRETATIONS = {
    "activation": "Higher share without qualifying purchases",
    "retention": "Higher share of purchasers with older purchases",
    "repeat_purchase": "Higher share of recent purchasers with one order",
    "digital_journey": "Lower resolved digital reach",
    "repeat_purchasers": "Higher repeat-purchaser share",
    "discount_optimization": "Higher share buying mostly discounted orders",
}


def interpret(comparisons, rules):
    candidates = [(gap, key) for key, (_, _, gap) in comparisons.items()
                  if gap is not None and gap >= rules.min_gap
                  and comparisons[key][0]["count"] >= rules.min_audience
                  and (key in INTERPRETATIONS or key.startswith("personalization/"))]
    if not candidates:
        return "Mixed observed behavior", None
    _, key = max(candidates)
    label = INTERPRETATIONS.get(key) or f"More purchasers concentrated in {key.split('/')[1]}"
    return label, key


INTERVENTIONS = {
    "activation": ("Test a first-purchase onboarding message",
                   "Onboarding increases first settled order incidence",
                   "first settled order incidence"),
    "retention": ("Test a non-discount product reminder",
                  "A reminder increases settled purchase incidence among lapsed purchasers",
                  "settled purchase incidence"),
    "repeat_purchase": ("Test a contextual post-purchase follow-up",
                        "A follow-up increases second settled order incidence",
                        "second settled order incidence"),
    "digital_journey": ("Test a simpler account-linking flow when customers return",
                        "The flow increases resolved-session incidence on an intent-to-treat basis",
                        "resolved-session incidence"),
    "cross_sell": ("Test recommendations for the specified unpurchased category",
                   "Recommendations increase first settled purchase incidence in that category",
                   "first settled purchase incidence in category"),
    "personalization": ("Test recommendations in the specified previously purchased category",
                        "Tailoring increases settled purchase incidence in that category",
                        "settled purchase incidence in category"),
    "discount_optimization": ("Test a smaller incentive against the existing offer",
                              "A smaller incentive increases contribution per randomized customer",
                              "contribution per randomized customer"),
}
LIMITATIONS = ("Synthetic observed-window audience only. Contactability, consent and inventory "
               "are unverified. Exposure records provide no campaign response or causal evidence.")


def audience_definition(family, category, rules):
    recent = f"last qualifying order less than {rules.lapsed_days:g} days ago"
    definitions = {
        "activation": f"zero qualifying orders and tenure at least {rules.activation_tenure_days:g} days",
        "retention": f"last qualifying order at least {rules.lapsed_days:g} days ago",
        "repeat_purchase": f"exactly one qualifying order and {recent}",
        "digital_journey": "zero resolved sessions",
        "cross_sell": f"{recent}, exactly one purchased category, and no {category} orders",
        "personalization": f"{recent} and over half of qualifying orders in {category}",
        "discount_optimization": "at least one qualifying order and over half of orders discounted",
    }
    return definitions[family]


def opportunities(model, segment, comparisons, masks, subset, targetable, rules):
    # One category recommendation per family. Resolve ties lexically.
    selected = {}
    for key, (observed, benchmark, gap) in comparisons.items():
        family, _, category = key.partition("/")
        if family not in INTERVENTIONS or gap is None or gap < rules.min_gap:
            continue
        audience = masks[key][1] & subset & targetable
        count = int(audience.sum())
        if count < rules.min_audience:
            continue
        intervention, hypothesis, kpi = INTERVENTIONS[family]
        limitation = LIMITATIONS
        if family == "digital_journey":
            limitation += " A blank identity history can reflect missing attribution."
        if family == "discount_optimization":
            limitation += " Discount use cannot establish sensitivity. Binary power uses a response proxy."
        row = dict(model=model, segment=segment, opportunity=family, category=category,
                   supporting_metric=key, observed=observed, reference_population="all eligible customers",
                   benchmark=benchmark, gap=gap, eligible_customers=count,
                   audience_definition=audience_definition(family, category, rules)
                   + f" within segment, minimum GMM posterior {rules.min_posterior:g} where applicable",
                   intervention=intervention, hypothesis=hypothesis, primary_kpi=kpi,
                   measurement_limitations=limitation)
        if family not in selected or (gap, count, key) > selected[family][0]:
            selected[family] = ((gap, count, key), row, audience)
    return [(row, audience) for _, row, audience in selected.values()]


def profile(model, labels, rows, posterior, rules):
    values = measurements(rows)
    masks = signals(values, rules)
    customers = len(rows)
    everyone = np.ones(customers, dtype=bool)
    targetable = labels != "unassigned"
    if posterior is not None:
        targetable &= posterior >= rules.min_posterior
    benchmark = {key: evidence(mask, everyone) for key, mask in masks.items()}
    overall = {key: distribution(column) for key, column in values.items()}
    total_revenue = sum(int(row["observed_monetary_paise"]) for row in rows)
    profiles, proposals = [], []
    for label, _ in sorted(Counter(labels).items()):
        subset = labels == label
        count = int(subset.sum())
        revenue = sum(int(row["observed_monetary_paise"])
                      for row, include in zip(rows, subset, strict=True) if include)
        orders = int(values["observed_frequency"][subset].sum())
        comparisons = {}
        for key, mask in masks.items():
            observed = evidence(mask, subset)
            reference = benchmark[key]
            gap = (observed["rate"] - reference["rate"]
                   if observed["rate"] is not None and reference["rate"] is not None else None)
            comparisons[key] = observed, reference, gap
        interpretation, driver = interpret(comparisons, rules)
        if label == "unassigned":
            interpretation, driver = "Unassigned customers", None
        features = {}
        for key, column in values.items():
            stats = distribution(column[subset])
            reference_mean = overall[key]["mean"]
            stats["mean_difference"] = (stats["mean"] - reference_mean
                                        if stats["mean"] is not None and reference_mean is not None
                                        else None)
            features[key] = {"segment": stats, "population": overall[key]}
        categories = {}
        for category in CATEGORIES:
            column = values[f"{category}_settled_orders"]
            categories[category] = dict(orders=int(column[subset].sum()),
                                        order_share=ratio(float(column[subset].sum()), orders),
                                        population_order_share=ratio(float(column.sum()),
                                                                     values["observed_frequency"].sum()),
                                        purchaser_reach=evidence(
                                            (values["observed_frequency"] > 0, column > 0), subset),
                                        population_purchaser_reach=evidence(
                                            (values["observed_frequency"] > 0, column > 0), everyone))
        profiles.append(dict(
            model=model, segment=label, behavioral_label=interpretation, label_evidence=driver,
            customers=count, population_share=ratio(count, customers),
            recognized_revenue_paise=revenue, revenue_share=ratio(revenue, total_revenue),
            settled_orders=orders, average_order_value_paise=ratio(revenue, orders),
            population_order_weighted_aov_paise=ratio(total_revenue,
                                                      values["observed_frequency"].sum()),
            targetable_customers=int((subset & targetable).sum()), feature_distributions=features,
            behavioral_evidence={key: dict(observed=a, benchmark=b, gap=gap)
                                 for key, (a, b, gap) in comparisons.items()},
            category_affinity=categories, posterior_uncertainty=(
                distribution(1 - posterior[subset]) if posterior is not None else None),
            identity_limit="Resolved events only. Unresolved activity cannot be attributed.",
        ))
        proposals.extend(opportunities(model, label, comparisons, masks, subset, targetable, rules))
    if (sum(row["customers"] for row in profiles) != customers or
            sum(row["recognized_revenue_paise"] for row in profiles) != total_revenue):
        raise ValueError(f"population or revenue reconciliation failed for {model}")
    return profiles, proposals

