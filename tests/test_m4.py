import csv
import tempfile
import unittest
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

from customer_segmentation.config import ExperimentConfig
from customer_segmentation.generator import generate
from customer_segmentation.m4 import (
    OUTPUTS, Settings, fit_run, fixture_settings, holdout_indices, pareto, run_evaluation,
    score, shortlist, training_reference,
)
from customer_segmentation.m4_metrics import (
    agreement, align, cohort_masks, divergences, drift_counts, drift_edges, summarize,
)
from customer_segmentation.pipeline import run_snapshots
from customer_segmentation.preprocessing import TransformConfig
from customer_segmentation.schema import checksum

TRAIN = "2025-10-01T00:00:00Z"
FINAL = "2026-01-01T00:00:00Z"


def records(bundle, filename):
    with (bundle / filename).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


class AgreementTests(unittest.TestCase):
    def test_permutation_is_perfect(self):
        left = np.array([0, 0, 1, 1, 2, 2])
        right = np.array([6, 6, 3, 3, 8, 8])
        self.assertEqual(agreement(left, right), dict(ari=1, nmi=1, paired_customers=6))
        rows = list(align(left, right))
        self.assertEqual([(r["reference_cluster"], r["alternate_cluster"]) for r in rows],
                         [(0, 6), (1, 3), (2, 8)])
        self.assertTrue(all(row["jaccard"] == 1 for row in rows))

    def test_maximum_overlap_uses_joint_matching(self):
        left = np.repeat([0, 0, 1], [9, 8, 8])
        right = np.repeat([2, 3, 2], [9, 8, 8])
        rows = list(align(left, right))
        self.assertEqual(sum(row["overlap_customers"] for row in rows), 16)
        self.assertAlmostEqual(rows[0]["jaccard"], 8 / 17)

    def test_missing_clusters_unequal_counts_and_no_artificial_matches(self):
        rows = list(align([0, 0, 1, 1, 1, -2], [6, 6, 6, 9, 9, 8],
                          (0, 1, 2), (6, 8, 9, 10)))
        self.assertEqual(sum(row["reference_customers"] for row in rows), 5)
        self.assertEqual(sum(row["alternate_customers"] for row in rows), 6)
        self.assertEqual(sum(row["reference_unmatched"] for row in rows), 1)
        self.assertEqual(sum(row["alternate_unmatched"] for row in rows), 2)
        self.assertIsNone(next(row for row in rows if row["reference_cluster"] == 2)["jaccard"])
        missing = next(row for row in rows if row["alternate_cluster"] == 8)
        self.assertIsNone(missing["reference_cluster"])
        self.assertEqual(missing["alternate_unmatched"], 1)
        self.assertEqual(list(align([], [])), [])
        with self.assertRaises(ValueError):
            list(align([0], [0, 1]))

    def test_degenerate_scores_and_summaries(self):
        for left, right in (([0, 0, 0], [2, 2, 2]), ([0, 1, 2], [2, 1, 0]),
                            ([-2, -2, -2], [0, 0, 0]), ([], [])):
            result = agreement(np.array(left), np.array(right))
            self.assertIsNone(result["ari"])
            self.assertIsNone(result["nmi"])
        empty = score(np.zeros((0, 0)), np.array([], dtype=int), fixture_settings())
        self.assertIsNone(empty["silhouette"])
        self.assertIsNone(empty["coverage_pct"])
        self.assertEqual(empty["population"], 0)
        stats = summarize([0, None, 1])
        self.assertEqual((stats["mean"], stats["median"], stats["std"]), (.5, .5, .5))
        self.assertEqual((stats["valid"], stats["total"], stats["p05"], stats["p95"]),
                         (2, 3, .05, .95))


class DriftTests(unittest.TestCase):
    def test_known_divergences_and_zero_counts(self):
        p, q = np.array([10, 0]), np.array([0, 10])
        self.assertEqual(divergences(p, p, .5), dict(psi=0, js_divergence=0))
        result = divergences(p, q, .5)
        self.assertAlmostEqual(result["psi"], (20 / 11) * np.log(21))
        self.assertAlmostEqual(result["js_divergence"], 1 + (
            (10.5 / 11) * np.log2(10.5 / 11) + (.5 / 11) * np.log2(.5 / 11)
        ))
        self.assertEqual(divergences(p, np.zeros(2), .5), dict(psi=None, js_divergence=None))

    def test_edges_preserve_extremes_zero_mass_and_missingness(self):
        train = np.array([0.] * 99 + [2., np.nan])
        edges = drift_edges(train, 10)
        np.testing.assert_array_equal(drift_counts(train, edges), [99, 1, 1])
        np.testing.assert_array_equal(drift_counts(np.array([-100, 999, np.nan]), edges), [1, 1, 1])
        constant = drift_edges(np.array([3., 3.]), 10)
        np.testing.assert_array_equal(
            drift_counts(np.array([2., 3., 4., np.nan]), constant), [1, 1, 1, 1],
        )
        np.testing.assert_array_equal(drift_counts(np.array([1., np.nan]), drift_edges(
            np.array([np.nan]), 10)), [1, 1])

    def test_cohorts_partition_by_earlier_snapshot_membership(self):
        masks = cohort_masks(np.array(["A", "B", "C"]), np.array(["D", "B", "A"]))
        np.testing.assert_array_equal(masks["previously_observed"], [True, True, False])
        np.testing.assert_array_equal(masks["newly_acquired"], [False, False, True])


class TrainingTests(unittest.TestCase):
    def test_fit_and_drift_ignore_reference_and_future_values(self):
        settings = Settings(fit_limit=20, reference_limit=10)
        indices, reference = holdout_indices(50, settings)
        self.assertEqual(len(indices), 20)
        self.assertFalse(set(indices) & set(reference))
        raw = np.random.default_rng(8).uniform(0, 10, (50, 4))
        modified = raw.copy()
        modified[reference] += 100_000
        transform = TransformConfig()
        candidate = next(shortlist())
        with threadpool_limits(limits=1):
            base = fit_run(candidate, raw, indices, transform, 42)
            changed = fit_run(candidate, modified, indices, transform, 42)
            historical_labels = base.model.predict(base.transformed_fit)
            drift = training_reference(raw[indices], base.transformed_fit, historical_labels,
                                       3, settings)
            _, _ = base.predict(modified[reference])
            refit = fit_run(candidate, raw, indices[:10].repeat(2), transform, 42)
        first = base.pipeline.named_steps["behavior"].metadata()
        self.assertEqual(first, changed.pipeline.named_steps["behavior"].metadata())
        self.assertNotEqual(first, refit.pipeline.named_steps["behavior"].metadata())
        np.testing.assert_allclose(base.model.cluster_centers_, changed.model.cluster_centers_)
        np.testing.assert_array_equal(drift["edges"][0], drift_edges(raw[indices, 0], 10))

    def test_ablation_relearns_filter_and_constant_features_skip_cleanly(self):
        raw = np.array([[i, i, i / 20, i * i] for i in range(1, 21)])
        candidate = next(shortlist())
        with threadpool_limits(limits=1):
            base = fit_run(candidate, raw, np.arange(20), TransformConfig(), 42)
            ablation = fit_run(candidate, raw, np.arange(20), TransformConfig(), 42,
                               "observed_frequency")
            constant = fit_run(candidate, np.zeros_like(raw), np.arange(20), TransformConfig(), 42)
        self.assertIn("observed_frequency", base.pipeline.named_steps["behavior"].metadata()[
            "retained_features"])
        self.assertIn("resolved_sessions", ablation.pipeline.named_steps["behavior"].metadata()[
            "retained_features"])
        self.assertEqual(constant.status, "no_variable_features")
        np.testing.assert_array_equal(constant.predict(raw)[1], [-2] * len(raw))

    def test_pareto_uses_dominance_and_leaves_missing_objectives_blank(self):
        from customer_segmentation.m4 import MAXIMIZE, MINIMIZE

        row = dict.fromkeys((*MAXIMIZE, *MINIMIZE), .5) | dict(
            status="fitted", temporal_cohorts_expected=2, temporal_cohorts_scored=2,
        )
        stronger = row | {"silhouette": .6}
        cheaper = row | {"fit_seconds": .1}
        incomplete = row | {"temporal_cohorts_scored": 1}
        pareto([row, stronger, cheaper, incomplete])
        self.assertEqual([r["pareto_efficient"] for r in (row, stronger, cheaper, incomplete)],
                         [False, True, True, None])


class EvaluationIntegrationTests(unittest.TestCase):
    def test_monthly_fixture_outputs_are_reproducible_and_reconcile(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            generate(ExperimentConfig(100), root / "source")
            m2 = run_snapshots(root / "source", root / "m2", monthly=True)
            left, right = root / "left", root / "right"
            first = run_evaluation(root / "m2", left, fixture_settings(), train_cutoff=TRAIN)
            second = run_evaluation(root / "m2", right, fixture_settings(), train_cutoff=TRAIN)
            self.assertEqual(first["candidates"], second["candidates"])
            self.assertEqual(len(first["evaluation_cutoffs"]), 3)
            for name, fields in OUTPUTS.items():
                first_rows = records(left, name)
                self.assertTrue(first_rows, name)
                self.assertEqual(tuple(first_rows[0]), fields)
                self.assertEqual(first["tables"][name]["sha256"], checksum(left / name))
                if name != "model_comparison.csv":
                    self.assertEqual(first["tables"][name], second["tables"][name])
                else:
                    volatile = {"fit_seconds", "preprocess_seconds", "predict_seconds",
                                "pareto_efficient"}
                    for a, b in zip(first_rows, records(right, name), strict=True):
                        self.assertEqual({k: v for k, v in a.items() if k not in volatile},
                                         {k: v for k, v in b.items() if k not in volatile})
            comparison = records(left, "model_comparison.csv")
            self.assertEqual(len(comparison), 12)
            self.assertEqual(
                [row["candidate"] for row in comparison if row["algorithm"] == "kmeans"],
                [f"exposure/kmeans/k{i}" for i in range(3, 8)],
            )
            for row in comparison:
                if row["status"] == "descriptive":
                    self.assertEqual(row["assignment_method"], "sample_fit_labels_only")
                    self.assertFalse(row["worst_temporal_silhouette"])
                    self.assertGreater(int(row["unassigned"]), 0)
            temporal = records(left, "temporal_metrics.csv")
            self.assertEqual(len(temporal), 9 * 3 * 3)
            january = {r["cohort"]: r for r in temporal if
                       r["evaluation_cutoff"] == FINAL and r["candidate"] == "exposure/kmeans/k3"}
            self.assertEqual(january["all"]["evidence"], "exploratory_reused_m3")
            trained = m2["snapshots"][TRAIN]["customers"]
            self.assertEqual(int(january["previously_observed"]["population"]), trained)
            self.assertEqual(int(january["newly_acquired"]["population"]), 100 - trained)
            self.assertEqual(float(january["all"]["coverage_pct"]), 100)
            seed_summary = next(r for r in records(left, "stability_metrics.csv")
                                if r["record"] == "summary" and r["metric"] == "ari")
            self.assertEqual(seed_summary["total"], "3")
            resamples = records(left, "bootstrap_metrics.csv")
            self.assertTrue(any(r["method"] == "bootstrap" and r["record"] == "run"
                                and int(r["unique_fit_rows"]) < int(r["fit_rows"])
                                for r in resamples))
            expected = first["fit_split"]["reference_customers"]
            self.assertTrue(all(
                int(r["paired_customers"]) == expected
                for r in resamples if r["metric"] == "ari" and r["record"] == "run"
            ))
            with self.assertRaises(FileExistsError):
                run_evaluation(root / "m2", left, fixture_settings(), train_cutoff=TRAIN)
            with (root / "m2" / "customer_features.csv").open("a", encoding="utf-8") as stream:
                stream.write("\n")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                run_evaluation(root / "m2", root / "bad", fixture_settings(), train_cutoff=TRAIN)
