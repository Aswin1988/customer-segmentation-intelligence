import csv
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import numpy as np

from customer_segmentation.config import ExperimentConfig
from customer_segmentation.evaluation import internal_scores, population_metrics, seed_agreement
from customer_segmentation.generator import generate
from customer_segmentation.modeling import ALGORITHMS, NATIVE, sample_indices
from customer_segmentation.pipeline import run_snapshots
from customer_segmentation.preprocessing import (
    TransformConfig, behavioral_matrix, preprocessing_pipeline,
)
from customer_segmentation.schema import checksum
from customer_segmentation.segmentation import OUTPUTS, Experiment, run_segmentation

START = "2025-01-01T00:00:00Z"
TRAIN = "2025-10-01T00:00:00Z"
FINAL = "2026-01-01T00:00:00Z"


def read_csv(bundle, name):
    with (bundle / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


class PreprocessingTests(unittest.TestCase):
    def test_exposure_structural_zeros_and_allowlist(self):
        row = {"tenure_days": 15, "observed_frequency": 3, "resolved_sessions": 6,
               "observed_recency_days": 5, "observed_aov_paise": 200,
               "customer_id": "A", "segment": "Champions", "m_score": 5}
        no_purchase = row | {"tenure_days": 700, "observed_frequency": 0,
                             "resolved_sessions": 0, "observed_aov_paise": "",
                             "observed_recency_days": ""}
        rows = [row, no_purchase, row | {"tenure_days": 60, "observed_aov_paise": 0}]
        raw = behavioral_matrix(rows, TRAIN, START, "cumulative", 30)
        exposure = behavioral_matrix(rows, TRAIN, START, "exposure", 30)
        np.testing.assert_allclose(raw, [[3, 6, 5, 2], [0, 0, 273, np.nan], [3, 6, 5, 0]])
        np.testing.assert_allclose(exposure, [
            [3, 6, 1 / 3, 2], [0, 0, 1, np.nan], [1.5, 3, 1 / 12, 0],
        ])
        changed = row | {"customer_id": "B", "segment": "Other", "m_score": 1,
                         "latent_archetype": "ignored", "observed_monetary_paise": 999}
        np.testing.assert_array_equal(raw[:1], behavioral_matrix(
            [changed], TRAIN, START, "cumulative", 30,
        ))

    def test_fitted_imputation_caps_correlation_and_constant_features(self):
        earlier = np.array([[0, 0, np.nan, np.nan], [1, 2, np.nan, 12],
                            [2, 4, np.nan, 12], [3, 6, np.nan, 12]])
        transform = preprocessing_pipeline(TransformConfig(log=False, upper_quantile=0.75))
        transformed = transform.fit_transform(earlier)
        fitted = transform.named_steps["behavior"]
        before = fitted.metadata()
        self.assertEqual(before["retained_features"], ["observed_frequency"])
        self.assertEqual(before["upper_caps"], [2.25, 4.5, 0.0, 12.0])
        np.testing.assert_allclose(transformed.mean(axis=0), 0, atol=1e-12)
        later = transform.transform(np.array([[10000, 10000, 5, 29], [np.nan] * 4]))
        self.assertEqual(before, fitted.metadata())
        self.assertTrue(np.isfinite(later).all())
        np.testing.assert_allclose(later[:1], transformed[-1:])
        self.assertEqual(preprocessing_pipeline(TransformConfig()).fit_transform(
            np.zeros((3, 4)),
        ).shape, (3, 0))


class EvaluationTests(unittest.TestCase):
    def test_invalid_conditions_and_noise_exclusion(self):
        values = np.array([[0], [0.2], [5], [5.3], [100], [-100]])
        for labels in ([-1] * 6, [0] * 6, list(range(6))):
            self.assertIsNone(internal_scores(values, np.array(labels))["silhouette"])
        labels = np.array([0, 0, 1, 1, -1, -2])
        self.assertEqual(internal_scores(values, labels), internal_scores(values[:4], labels[:4]))
        population = population_metrics(labels)
        self.assertEqual(population["cluster_sizes"], {0: 2, 1: 2})
        self.assertEqual(population["noise_pct_of_scored"], 20)
        self.assertAlmostEqual(population["coverage_pct"], 100 * 4 / 6)
        self.assertEqual(population_metrics(np.full(4, -2))["noise_pct_of_scored"], None)
        self.assertEqual(seed_agreement([[0, 0, 1], [1, 1, 0]])["seed_ari_mean"], 1)
        np.testing.assert_array_equal(sample_indices(100, 25, 42), sample_indices(100, 25, 42))


class ExperimentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        generate(ExperimentConfig(55), cls.root / "source")
        cls.m2 = cls.root / "m2"
        run_snapshots(cls.root / "source", cls.m2, cutoffs=(TRAIN, FINAL))

    def test_all_algorithms_reconcile_and_repeat(self):
        experiment = Experiment(seeds=(42, 43), cluster_counts=(2, 4), temporal_k=2,
                                sample_limit=25, representations=("exposure",))
        left, right = self.root / "left", self.root / "right"
        first = run_segmentation(self.m2, left, experiment, train_cutoff=TRAIN)
        repeat = run_segmentation(self.m2, right, experiment)
        for name, metadata in first["tables"].items():
            if name != "model_metrics.csv":
                self.assertEqual(metadata, repeat["tables"][name], name)
        for name, schema in OUTPUTS.items():
            self.assertEqual(tuple(read_csv(left, name)[0]), schema)
        metrics = read_csv(left, "model_metrics.csv")
        other = read_csv(right, "model_metrics.csv")
        for a, b in zip(metrics, other, strict=True):
            a.pop("fit_seconds")
            b.pop("fit_seconds")
            self.assertEqual(a, b)
        self.assertEqual({row["algorithm"] for row in metrics}, set(ALGORITHMS))
        self.assertEqual(
            {row["algorithm"] for row in metrics if row["stage"] == "temporal"}, NATIVE,
        )
        self.assertTrue(all(row["gmm_bic_train"] and row["gmm_mean_uncertainty"]
                            for row in metrics if row["algorithm"] == "gmm"))
        self.assertTrue(all(row["seed_ari_pairs"] == "1"
                            for row in metrics if row["algorithm"] in NATIVE))
        assignments = Counter((row["run_id"], int(row["cluster"]))
                              for row in read_csv(left, "cluster_assignments.csv"))
        profile_rows = read_csv(left, "cluster_profiles.csv")
        for model in metrics:
            run_id = model["run_id"]
            selected = [row for row in profile_rows if row["run_id"] == run_id]
            self.assertEqual(sum(int(row["customers"]) for row in selected), 55)
            self.assertEqual(sum(int(row["recognized_revenue_paise"]) for row in selected),
                             json.loads((self.m2 / "manifest.json").read_text())
                             ["snapshots"][FINAL]["recognized_revenue_paise"])
            for row in selected:
                self.assertEqual(int(row["customers"]), assignments[run_id, int(row["cluster"])])
                self.assertEqual(int(row["customers"]), sum(json.loads(row["rfm_counts"]).values()))
            if model["algorithm"] not in NATIVE:
                self.assertEqual(model["unassigned"], "30")

    def test_temporal_preprocessor_is_invariant_to_later_features(self):
        revised = self.root / "revised"
        revised.mkdir()
        source_path = self.m2 / "customer_features.csv"
        output_path = revised / source_path.name
        with source_path.open(encoding="utf-8", newline="") as source, output_path.open(
            "w", encoding="utf-8", newline="",
        ) as output:
            reader = csv.DictReader(source)
            writer = csv.DictWriter(output, reader.fieldnames)
            writer.writeheader()
            for row in reader:
                if row["cutoff_utc"] == FINAL:
                    row["resolved_sessions"] = str(10000 + int(row["resolved_sessions"]))
                writer.writerow(row)
        manifest = json.loads((self.m2 / "manifest.json").read_text())
        manifest["tables"][source_path.name]["sha256"] = checksum(output_path)
        (revised / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (revised / "rfm_segments.csv").write_bytes((self.m2 / "rfm_segments.csv").read_bytes())
        experiment = Experiment(seeds=(42,), cluster_counts=(2,), algorithms=("kmeans",),
                                representations=("cumulative",), temporal_k=2)
        metadata = []
        for source, name in ((self.m2, "original-result"), (revised, "revised-result")):
            destination = self.root / name
            run_segmentation(source, destination, experiment, train_cutoff=TRAIN)
            metadata.append(json.loads((destination / "preprocessing_metadata.json").read_text()))
        self.assertEqual(metadata[0]["temporal/cumulative"], metadata[1]["temporal/cumulative"])
        self.assertNotEqual(
            metadata[0]["discovery/cumulative"], metadata[1]["discovery/cumulative"],
        )
        with self.assertRaisesRegex(ValueError, "strictly before"):
            run_segmentation(self.m2, self.root / "invalid", experiment, train_cutoff=FINAL)
