"""Build the M5 marketing intelligence bundle from validated M2 and M4 artifacts."""
from collections import Counter
import csv
from dataclasses import asdict
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

import numpy as np
from threadpoolctl import threadpool_limits

from customer_segmentation.m4 import OUTPUTS as M4_OUTPUTS, Settings, Snapshot
from customer_segmentation.marketing_design import ExperimentDesign, Scenario, randomize_customers
from customer_segmentation.marketing_eligibility import COHORTS, MODELS, Screen, replay
from customer_segmentation.marketing_profiles import Rules, profile, ratio
from customer_segmentation.schema import checksum
from customer_segmentation.segmentation import json_cell, load_snapshots, write_json
from customer_segmentation.validation import timestamp


PROFILES = ("model", "segment", "behavioral_label", "label_evidence", "customers",
            "population_share", "recognized_revenue_paise", "revenue_share", "settled_orders",
            "average_order_value_paise", "population_order_weighted_aov_paise",
            "targetable_customers", "feature_distributions", "behavioral_evidence",
            "category_affinity", "posterior_uncertainty", "identity_limit")
COMPARISON = ("model", "eligibility", "customers", "assigned_customers", "revenue_paise",
              "segment_audiences", "largest_segment_revenue_share", "revenue_share_hhi",
              "differentiation_eta_squared", "m4_reference_silhouette", "interpretability",
              "uncertainty", "targetable_customers", "targeting_limitations", "opportunities",
              "sample_feasible_experiments", "experiment_suitability")
OPPORTUNITIES = ("model", "segment", "opportunity", "category", "model_eligibility",
                 "supporting_metric", "observed",
                 "reference_population", "benchmark", "gap", "eligible_customers",
                 "audience_definition", "intervention", "hypothesis", "primary_kpi",
                 "measurement_limitations")
PLAN = ("model", "segment", "opportunity", "category", "model_eligibility",
        "eligible_customers", "baseline", "mde",
        "alpha", "power", "seed", "per_arm", "total_required", "status", "treatment_customers",
        "control_customers", "allocation_sha256", "response_endpoint", "measurement_window_days",
        "analysis")
SCENARIOS = ("model", "segment", "opportunity", "category", "model_eligibility",
             "scenario", "eligible_customers",
             "incremental_response", "baseline_response", "order_value_paise",
             "contribution_margin", "contact_cost_paise", "incentive_cost_paise",
             "incremental_conversions", "incremental_revenue_paise", "marketing_cost_paise",
             "contribution_after_costs_paise", "roi", "break_even_incremental_response",
             "break_even_feasible", "evidence")
OUTPUTS = {
    "marketing_segment_profiles.csv": PROFILES,
    "model_business_comparison.csv": COMPARISON,
    "segment_opportunities.csv": OPPORTUNITIES,
    "experiment_plans.csv": PLAN,
    "opportunity_scenarios.csv": SCENARIOS,
}
SCENARIO_LIFTS = {"low": 0, "base": .02, "high": .04}


def read_m4(directory, source_hash, features_hash):
    report = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if (report.get("schema_version") != "m4-v1"
            or report.get("input_manifest_sha256") != source_hash
            or report.get("input_features_sha256") != features_hash):
        raise ValueError("M4 evidence must come from the supplied M2 bundle")
    tables = {}
    for filename in ("model_comparison.csv", "temporal_metrics.csv", "stability_metrics.csv",
                     "bootstrap_metrics.csv"):
        path = directory / filename
        if checksum(path) != report["tables"][filename]["sha256"]:
            raise ValueError(f"SHA-256 mismatch for M4 {filename}")
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            if tuple(reader.fieldnames or ()) != M4_OUTPUTS[filename]:
                raise ValueError(f"unexpected M4 schema for {filename}")
            tables[filename] = list(reader)
    return report, tables


def plan(row, ids, design):
    count = len(ids) if ids is not None else None
    per_arm = design.per_arm()
    result = {key: row[key] for key in ("model", "segment", "opportunity", "category",
                                       "model_eligibility")}
    result.update(eligible_customers=count, **asdict(design), per_arm=per_arm,
                  total_required=2 * per_arm, treatment_customers=0, control_customers=0,
                  allocation_sha256=None, measurement_window_days=30,
                  response_endpoint=(row["primary_kpi"] if row["opportunity"] !=
                                     "discount_optimization" else "settled purchase incidence"),
                  analysis="Equal arms, two-sided binary approximation, intention to treat. "
                  "Use a concurrent holdout and prevent overlapping experiments.")
    if count is None or count == 0:
        result["status"] = "audience_unavailable"
    elif count < 2 * per_arm:
        result["status"] = "insufficient_audience"
    else:
        # Namespace a fixed seed so alternative opportunities do not reuse a draw.
        identity = [row[key] for key in ("model", "segment", "opportunity", "category")]
        seed = int.from_bytes(sha256(json_cell([design.seed, *identity]).encode()).digest())
        treatment, control = randomize_customers(ids, per_arm, seed)
        result.update(status="sample_feasible", treatment_customers=len(treatment),
                      control_customers=len(control), allocation_sha256=sha256(
                          json_cell([treatment, control]).encode()).hexdigest())
    return result


def business_comparison(model, profiles, opportunities, plans, gate):
    assigned = [row for row in profiles if row["segment"] != "unassigned"]
    rows = assigned or profiles
    sizes = {row["segment"]: row["customers"] for row in profiles}
    revenue_shares = [row["revenue_share"] for row in assigned if row["revenue_share"] is not None]
    metrics = {}
    for key in ("observed_frequency", "observed_recency_days", "observed_aov_paise",
                "resolved_sessions", "observed_monetary_paise"):
        # Final-population variance decomposition is supplied by the profile distribution.
        groups = [row["feature_distributions"][key]["segment"] for row in rows]
        n = sum(group["defined"] for group in groups)
        mean = ratio(sum(group["defined"] * group["mean"] for group in groups if group["defined"]), n)
        between = sum(group["defined"] * (group["mean"] - mean)**2 for group in groups
                      if group["defined"])
        within = sum(group["defined"] * group["variance"] for group in groups if group["defined"])
        metrics[key] = ratio(between, within + between) if assigned else None
    descriptions = {
        MODELS[0]: "Ordered RFM rules with explicit cutpoints and purchase-history labels",
        MODELS[1]: "Nearest transformed center with original-unit group profiles",
        MODELS[2]: "Diagonal mixture components with original-unit profiles and posterior ambiguity",
    }
    feasible = sum(row["status"] == "sample_feasible" for row in plans)
    return dict(model=model, eligibility=gate["status"], customers=sum(sizes.values()),
                assigned_customers=sum(row["customers"] for row in assigned),
                revenue_paise=sum(row["recognized_revenue_paise"] for row in profiles),
                segment_audiences=sizes, largest_segment_revenue_share=max(revenue_shares, default=None),
                revenue_share_hhi=sum(share**2 for share in revenue_shares) if revenue_shares else None,
                differentiation_eta_squared=metrics, m4_reference_silhouette=gate.get("reference_silhouette"),
                interpretability=descriptions[model], uncertainty=(
                    {row["segment"]: row["posterior_uncertainty"] for row in rows}
                    if model == MODELS[2] else "Assignment has no estimated posterior"),
                targetable_customers=sum(row["targetable_customers"] for row in rows),
                targeting_limitations="Observed synthetic IDs only. Consent, contact and inventory unavailable.",
                opportunities=len(opportunities), sample_feasible_experiments=feasible,
                experiment_suitability=("Theoretical sample available for at least one alternative"
                                        if feasible else "No opportunity meets sample requirement"))


def save_tables(bundle, tables):
    for filename, columns in OUTPUTS.items():
        with (bundle / filename).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, columns, lineterminator="\n")
            writer.writeheader()
            for row in tables[filename]:
                writer.writerow({key: json_cell(value) if isinstance(value, (dict, list)) else value
                                 for key, value in row.items()})


def run_marketing(input_dir, output_dir, *, m4_dir=None, models=MODELS, configuration=None):
    source, output = Path(input_dir), Path(output_dir)
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"output directory already exists: {output}")
    if not models or set(models) - set(MODELS) or len(set(models)) != len(models):
        raise ValueError("select distinct supported models")
    models = tuple(model for model in MODELS if model in models)
    configuration = {} if configuration is None else configuration
    if not isinstance(configuration, dict) or configuration.keys() - {
        "screen", "rules", "experiment", "scenarios",
    }:
        raise ValueError("invalid M5 configuration keys")
    try:
        screen = Screen(**configuration.get("screen", {}))
        rules = Rules(**configuration.get("rules", {}))
        design = ExperimentDesign(**configuration.get("experiment", {}))
        overrides = configuration.get("scenarios", {})
        if not isinstance(overrides, dict) or overrides.keys() - SCENARIO_LIFTS.keys():
            raise ValueError("scenario overrides must use low, base or high")
        scenarios = {name: Scenario(**(dict(incremental_response=lift) | overrides.get(name, {})))
                     for name, lift in SCENARIO_LIFTS.items()}
    except TypeError as exc:
        raise ValueError("invalid M5 configuration values") from exc
    lifts = [scenario.incremental_response for scenario in scenarios.values()]
    if lifts != sorted(lifts):
        raise ValueError("scenario response assumptions must be ordered low to high")

    source_hash = checksum(source / "manifest.json")
    m2 = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    features_hash = m2["tables"]["customer_features.csv"]["sha256"]
    m4, tables, m4_hash = None, {}, None
    if any(model != "rfm" for model in models):
        if m4_dir is None:
            raise ValueError("ML selections require --m4-dir with matching evaluation evidence")
        directory = Path(m4_dir)
        m4, tables = read_m4(directory, source_hash, features_hash)
        m4_hash = checksum(directory / "manifest.json")
    train_cutoff = m4["train_cutoff"] if m4 else None
    _, final, train = load_snapshots(source, train_cutoff)
    entries = m2["snapshots"]
    final_entry = entries[final.cutoff]
    if Counter(final.segments) != final_entry["segment_populations"]:
        raise ValueError("RFM segment counts differ from M2 manifest")
    ids = np.array([row["customer_id"] for row in final.rows])
    expected = {}
    settings = Settings(**m4["configuration"]) if m4 else Settings()
    effective_screen = screen.resolve(settings)
    if m4:
        start = m2["input_manifest"]["configuration"]["observation_start"] + "T00:00:00Z"
        evaluation_cutoffs = [key for key in sorted(entries, key=timestamp)
                              if timestamp(key) > timestamp(train_cutoff) and entries[key]["customers"]]
        if (m4["observation_start"] != start or evaluation_cutoffs != m4["evaluation_cutoffs"]
                or not evaluation_cutoffs or evaluation_cutoffs[-1] != final.cutoff):
            raise ValueError("M4 temporal cutoffs do not match M2")
        train = Snapshot(train.cutoff, np.array([row["customer_id"] for row in train.rows]), train.rows)
        for cutoff in evaluation_cutoffs:
            population, previous = entries[cutoff]["customers"], len(train.rows)
            expected.update({(cutoff, cohort): size for cohort, size in zip(
                COHORTS, (population, previous, population - previous), strict=True)})
    final_snapshot = Snapshot(final.cutoff, ids, final.rows)
    results = {filename: [] for filename in OUTPUTS}
    gates = {}
    with threadpool_limits(limits=settings.threads):
        for model in models:
            if model == "rfm":
                labels, posterior = final.segments, None
                gate = dict(status="rule_based_baseline", failures=[], coverage_pct=100,
                            thresholds=m2["thresholds"])
            else:
                def candidate_rows(filename):
                    return [row for row in tables[filename] if row["candidate"] == model]

                comparison = candidate_rows("model_comparison.csv")
                if len(comparison) > 1:
                    raise ValueError(f"duplicate M4 comparison rows for {model}")
                labels, posterior, gate = replay(
                    model, train, final_snapshot, m4, comparison[0] if comparison else {},
                    candidate_rows("temporal_metrics.csv"),
                    candidate_rows("stability_metrics.csv") + candidate_rows("bootstrap_metrics.csv"),
                    expected, effective_screen,
                )
            gates[model] = gate
            profiles, proposals = profile(model, labels, final.rows, posterior, rules)
            if (sum(row["customers"] for row in profiles) != final_entry["customers"]
                    or sum(row["recognized_revenue_paise"] for row in profiles)
                    != final_entry["recognized_revenue_paise"]):
                raise ValueError(f"M5 profiles differ from the M2 ledger for {model}")
            opportunity_rows, plans, simulations = [], [], []
            for row, audience in proposals:
                row["model_eligibility"] = gate["status"]
                opportunity_rows.append(row)
                plans.append(plan(row, ids[audience].tolist(), design))
                keys = {key: row[key] for key in ("model", "segment", "opportunity", "category",
                                                 "model_eligibility",
                                                 "eligible_customers")}
                simulations.extend(dict(**keys, scenario=name, **asdict(scenario),
                                        **scenario.simulate(row["eligible_customers"]),
                                        evidence="assumed_sensitivity")
                                   for name, scenario in scenarios.items())
            results["marketing_segment_profiles.csv"].extend(profiles)
            results["model_business_comparison.csv"].append(
                business_comparison(model, profiles, opportunity_rows, plans, gate))
            results["segment_opportunities.csv"].extend(opportunity_rows)
            results["experiment_plans.csv"].extend(plans)
            results["opportunity_scenarios.csv"].extend(simulations)

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".m5-", dir=output.parent) as staging:
        bundle = Path(staging) / "bundle"
        bundle.mkdir()
        save_tables(bundle, results)
        write_json(bundle / "model_eligibility.json", dict(models=gates, screening=effective_screen,
                                                          final_model_selection="open"))
        manifest = dict(
            schema_version="m5-v1", models=models, evaluation_cutoff=final.cutoff,
            train_cutoff=train_cutoff, input_manifest_sha256=source_hash,
            input_features_sha256=features_hash, m4_manifest_sha256=m4_hash,
            customers=len(ids), recognized_revenue_paise=final.revenue,
            configuration=dict(screen=effective_screen, rules=asdict(rules),
                               experiment=asdict(design),
                               scenarios={key: asdict(value) for key, value in scenarios.items()}),
            python=platform.python_version(), platform=platform.platform(),
            m4_configuration=m4["configuration"] if m4 else None,
            m4_transform=m4["transform"] if m4 else None,
            packages={name: version(name) for name in
                      ("numpy", "scipy", "scikit-learn", "threadpoolctl")},
            tables={path.name: dict(sha256=checksum(path), bytes=path.stat().st_size,
                                    rows=len(results[path.name]) if path.name in results else len(gates))
                    for path in sorted(bundle.iterdir())},
        )
        write_json(bundle / "manifest.json", manifest)
        if output.exists() or output.is_symlink():
            raise FileExistsError(f"output directory already exists: {output}")
        bundle.rename(output)
    return manifest
