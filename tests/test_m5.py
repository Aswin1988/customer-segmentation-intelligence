"""M5 eligibility, commercial arithmetic and end-to-end replay tests."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from customer_segmentation.config import ExperimentConfig
from customer_segmentation.generator import generate
from customer_segmentation.m4 import fit_run, fixture_settings, run_evaluation
from customer_segmentation.marketing import OUTPUTS, plan, run_marketing
from customer_segmentation.marketing_design import ExperimentDesign, Scenario, randomize_customers
from customer_segmentation.marketing_eligibility import MODELS, TEMPORAL_METRICS, screen_candidate
from customer_segmentation.marketing_profiles import Rules, distribution, profile, signals
from customer_segmentation.pipeline import run_snapshots

TRAIN = "2025-10-01T00:00:00Z"
FINAL = "2026-01-01T00:00:00Z"


class DesignTests(unittest.TestCase):
    def test_sample_size_and_deterministic_balanced_assignment(self):
        design = ExperimentDesign(baseline=.1, mde=.05)
        self.assertEqual(design.per_arm(), 686)
        ids = [f"C{number}" for number in range(12)]
        treatment, control = randomize_customers(ids, 6, design.seed)
        self.assertEqual(len(treatment), 6)
        self.assertEqual(set(treatment) | set(control), set(ids))
        self.assertFalse(set(treatment) & set(control))
        self.assertEqual((treatment, control), randomize_customers(reversed(ids), 6, design.seed))
        for invalid in (["C1", "C1"], ["C1"], ["", "C2"]):
            with self.assertRaises(ValueError):
                randomize_customers(invalid, 1, design.seed)

    def test_audience_status_and_proxy(self):
        row = dict(model="rfm", segment="A", opportunity="activation", category="",
                   model_eligibility="rule_based_baseline", primary_kpi="first settled order")
        design = ExperimentDesign(baseline=.1, mde=.5)
        self.assertEqual(plan(row, None, design)["status"], "audience_unavailable")
        self.assertEqual(plan(row, ["A"], design)["status"], "insufficient_audience")
        ids = [str(i) for i in range(design.per_arm() * 2)]
        feasible = plan(row, ids, design)
        self.assertEqual(feasible["status"], "sample_feasible")
        self.assertEqual(feasible["allocation_sha256"], plan(row, ids[::-1], design)["allocation_sha256"])
        self.assertEqual(feasible["treatment_customers"], feasible["control_customers"])

    def test_scenario_economics_and_degenerate_costs(self):
        scenario = Scenario(.05, .10, 10_000, .3, 50, 100)
        result = scenario.simulate(1000)
        self.assertEqual(result["incremental_conversions"], 50)
        self.assertEqual(result["incremental_revenue_paise"], 500_000)
        self.assertEqual(result["marketing_cost_paise"], 65_000)
        self.assertEqual(result["contribution_after_costs_paise"], 85_000)
        self.assertAlmostEqual(result["roi"], 85 / 65)
        self.assertAlmostEqual(result["break_even_incremental_response"], 60 / 2900)
        self.assertEqual(scenario.simulate(0)["contribution_after_costs_paise"], 0)
        self.assertIsNone(scenario.simulate(0)["roi"])
        self.assertIsNone(Scenario(0, contribution_margin=0).simulate(10)[
            "break_even_incremental_response"])
        self.assertLess(Scenario(-.01).simulate(100)["incremental_revenue_paise"], 0)
        with self.assertRaises(ValueError):
            Scenario(.99)
        with self.assertRaises(ValueError):
            ExperimentDesign(baseline=0)


class EligibilityTests(unittest.TestCase):
    def setUp(self):
        self.reference = dict(status="fitted", gmm_converged="True", coverage_pct="100",
                              min_cluster_share=".2", silhouette=".3", davies_bouldin="1",
                              calinski_harabasz="100", population="20")
        self.temporal = dict.fromkeys(TEMPORAL_METRICS, ".2") | dict(
            evaluation_cutoff=FINAL, cohort="all", coverage_pct="100", population="20",
            assignment_method="frozen_native_prediction")
        self.runs = [dict(method=method, record="run", metric="ari", run="1", reference_run="0",
                          fit_status="fitted", value=".9", paired_customers="20")
                     for method in ("initialization", "bootstrap", "subsample")]
        self.screen = dict(min_coverage_pct=95, min_cluster_share=.03, min_resample_ari=.75,
                           min_valid_run_share=1)

    def evaluate(self, status="fitted"):
        return screen_candidate(MODELS[2], status, self.reference, [self.temporal],
                                {(FINAL, "all"): 20}, self.runs,
                                dict(initialization=1, bootstrap=1, subsample=1), self.screen, 100)

    def test_eligibility_and_nonconvergence(self):
        self.assertEqual(self.evaluate()["status"], "eligible_candidate")
        self.reference["gmm_converged"] = "False"
        failed = self.evaluate("nonconverged")
        self.assertEqual(failed["status"], "exploratory_benchmark")
        self.assertIn("gmm_convergence", {row["check"] for row in failed["failures"]})

    def test_missing_metrics_failed_runs_and_configurable_coverage(self):
        self.temporal["segment_js_divergence"] = "nan"
        self.temporal["coverage_pct"] = "97"
        self.screen["min_coverage_pct"] = 99
        self.runs[1]["fit_status"] = "nonconverged"
        failed = self.evaluate()
        self.assertEqual(failed["valid_runs"]["bootstrap"]["valid"], 0)
        checks = {row["check"] for row in failed["failures"]}
        self.assertIn(f"temporal/{FINAL}/all/segment_js_divergence", checks)
        self.assertIn(f"temporal/{FINAL}/all/coverage_pct", checks)
        self.assertIn("bootstrap_mean_valid_ari", checks)


class ProfileTests(unittest.TestCase):
    def test_opportunity_audiences_do_not_contradict_behavior(self):
        data = dict(observed_frequency=[0, 1, 1, 2], tenure_days=[60] * 4,
                    observed_recency_days=[np.nan, 3, 120, 5], resolved_sessions=[0, 5, 3, 1],
                    campaign_exposures=[1, 0, 0, 5], discounted_order_share=[np.nan, 1, 0, 0],
                    home_settled_orders=[0, 1, 1, 2], grocery_settled_orders=[0] * 4,
                    fashion_settled_orders=[0] * 4, electronics_settled_orders=[0] * 4)
        masks = signals({key: np.array(value) for key, value in data.items()}, Rules())
        for left, right in (("activation", "repeat_purchase"), ("retention", "repeat_purchase"),
                            ("cross_sell/home", "personalization/home"),
                            ("activation", "discount_optimization")):
            self.assertFalse(np.any(masks[left][1] & masks[right][1]))
        self.assertEqual(masks["activation"][1].tolist(), [True, False, False, False])

    def test_degenerate_population_and_missingness(self):
        self.assertEqual(profile("rfm", np.array([], dtype=str), [], None, Rules()), ([], []))
        self.assertIsNone(distribution(np.array([np.nan]))["mean"])
        self.assertEqual(distribution(np.array([0, np.nan]))["missing"], 1)


class MarketingIntegrationTests(unittest.TestCase):
    def test_verified_fixture_replay_reconciles_and_reproduces(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, evidence = root / "m2", root / "m4"
            generate(ExperimentConfig(100), root / "raw")
            m2 = run_snapshots(root / "raw", source, monthly=True)
            run_evaluation(source, evidence, fixture_settings(), train_cutoff=TRAIN)
            with patch("customer_segmentation.marketing_eligibility.fit_run", wraps=fit_run) as fit:
                first = run_marketing(source, root / "first", m4_dir=evidence)
            second = run_marketing(source, root / "second", m4_dir=evidence)
            self.assertEqual(first, second)
            self.assertEqual(fit.call_count, 2)
            self.assertTrue(all(len(call.args[1]) == m2["snapshots"][TRAIN]["customers"]
                                for call in fit.call_args_list))
            self.assertEqual(first["train_cutoff"], TRAIN)
            self.assertEqual(first["evaluation_cutoff"], FINAL)
            for filename, header in OUTPUTS.items():
                with (root / "first" / filename).open(newline="", encoding="utf-8") as stream:
                    records = csv.DictReader(stream)
                    self.assertEqual(tuple(records.fieldnames), header)
            with (root / "first/marketing_segment_profiles.csv").open(encoding="utf-8") as stream:
                profiles = list(csv.DictReader(stream))
            for model in MODELS:
                rows = [row for row in profiles if row["model"] == model]
                self.assertEqual(sum(int(row["customers"]) for row in rows), first["customers"])
                self.assertEqual(sum(int(row["recognized_revenue_paise"]) for row in rows),
                                 first["recognized_revenue_paise"])
            gates = json.loads((root / "first/model_eligibility.json").read_text())
            self.assertEqual(gates["models"][MODELS[1]]["status"], "exploratory_benchmark")
            self.assertEqual(gates["final_model_selection"], "open")
            rfm = run_marketing(source, root / "rules-only", models=("rfm",))
            self.assertIsNone(rfm["m4_manifest_sha256"])
            with self.assertRaisesRegex(ValueError, "require --m4-dir"):
                run_marketing(source, root / "missing-evidence", models=(MODELS[1],))
