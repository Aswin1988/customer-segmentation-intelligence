"""Synthetic experiment design and assumption-driven opportunity economics."""
from dataclasses import dataclass
import math
import random
from statistics import NormalDist


@dataclass(frozen=True)
class ExperimentDesign:
    baseline: float = .05
    mde: float = .02
    alpha: float = .05
    power: float = .8
    seed: int = 42

    def __post_init__(self):
        if not (0 < self.baseline < self.baseline + self.mde < 1
                and 0 < self.alpha < 1 and self.alpha < self.power < 1
                and type(self.seed) is int):
            raise ValueError("invalid experiment probabilities, MDE or seed")

    def per_arm(self):
        p, q = self.baseline, self.baseline + self.mde
        pooled = (p + q) / 2
        normal = NormalDist()
        critical = -normal.inv_cdf(self.alpha / 2)
        power = normal.inv_cdf(self.power)
        return math.ceil((critical * math.sqrt(2 * pooled * (1 - pooled))
                          + power * math.sqrt(p * (1 - p) + q * (1 - q)))**2
                         / self.mde**2)


def randomize_customers(customer_ids, per_arm, seed):
    """Return balanced treatment and control samples without replacement."""
    ids = sorted(customer_ids)
    if len(ids) != len(set(ids)) or any(not key for key in ids):
        raise ValueError("randomization requires unique nonempty customer IDs")
    if type(per_arm) is not int or per_arm < 1 or len(ids) < 2 * per_arm:
        raise ValueError("insufficient audience or invalid allocation size")
    selected = random.Random(seed).sample(ids, 2 * per_arm)
    return tuple(selected[:per_arm]), tuple(selected[per_arm:])


@dataclass(frozen=True)
class Scenario:
    incremental_response: float
    baseline_response: float = .05
    order_value_paise: float = 400_000
    contribution_margin: float = .3
    contact_cost_paise: float = 1_000
    incentive_cost_paise: float = 0

    def __post_init__(self):
        if not (0 <= self.baseline_response <= 1
                and -self.baseline_response <= self.incremental_response <= 1 - self.baseline_response
                and 0 <= self.contribution_margin <= 1):
            raise ValueError("invalid scenario rates")
        if any(not math.isfinite(value) or value < 0 for value in
               (self.order_value_paise, self.contact_cost_paise, self.incentive_cost_paise)):
            raise ValueError("scenario costs and order value must be finite and nonnegative")

    def simulate(self, audience):
        if type(audience) is not int or audience < 0:
            raise ValueError("audience must be a nonnegative integer")
        lift = self.incremental_response
        conversions = audience * lift
        revenue = conversions * self.order_value_paise
        cost = audience * (self.contact_cost_paise
                           + (self.baseline_response + lift) * self.incentive_cost_paise)
        contribution = revenue * self.contribution_margin - cost
        net_value = self.order_value_paise * self.contribution_margin - self.incentive_cost_paise
        fixed = self.contact_cost_paise + self.baseline_response * self.incentive_cost_paise
        breakeven = 0.0 if fixed == 0 else fixed / net_value if net_value > 0 else None
        return dict(incremental_conversions=conversions, incremental_revenue_paise=revenue,
                    marketing_cost_paise=cost, contribution_after_costs_paise=contribution,
                    roi=contribution / cost if cost else None,
                    break_even_incremental_response=breakeven if audience else None,
                    break_even_feasible=(breakeven is not None
                                         and breakeven <= 1 - self.baseline_response)
                    if audience else None)
