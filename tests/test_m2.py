import csv
import json
import tempfile
import unittest
from pathlib import Path

from customer_segmentation.features import FEATURE_COLUMNS, CustomerActivity, FeatureSource
from customer_segmentation.pipeline import run_snapshots
from customer_segmentation.rfm import SEGMENTS, Thresholds, segment
from customer_segmentation.schema import SCHEMAS, SCHEMA_VERSION, checksum, write_table
from customer_segmentation.validation import timestamp, validate

EARLY = "2025-02-01T00:00:00Z"
LATER = "2025-03-01T00:00:00Z"


def write_fixture(path, include_future=True):
    path.mkdir()
    tables = {
        "customers": [
            ("A", "2024-12-01T00:00:00Z", "organic"),
            ("B", EARLY, "organic"),
            ("C", "2025-01-01T00:00:00Z", "organic"),
        ],
        "transactions": [
            ("O1", "A", "2025-01-10T00:00:00Z", "home", 120, 20, 100),
            ("O2", "A", "2025-01-20T00:00:00Z", "fashion", 200, 0, 200),
            ("O3", "A", "2025-01-20T00:00:00Z", "grocery", 300, 0, 300),
        ],
        "order_status_history": [
            ("O1", "2025-01-10T00:00:00Z", "created"),
            ("O1", "2025-01-11T00:00:00Z", "settled"),
            ("O2", "2025-01-20T00:00:00Z", "created"),
            ("O3", "2025-01-20T00:00:00Z", "created"),
            ("O3", "2025-01-21T00:00:00Z", "cancelled"),
        ],
        "identity_links": [
            ("X", "A", "2025-01-31T23:50:00Z", ""),
        ],
        "digital_events": [
            ("E1", "2025-01-31T23:45:00Z", "X", "", "S1", "session_start", "mobile", "direct"),
            ("E2", "2025-01-31T23:50:00Z", "X", "A", "S1", "search", "mobile", "direct"),
            ("E3", "2025-01-31T23:55:00Z", "Y", "", "S2", "session_start", "mobile", "direct"),
        ],
        "campaigns": [
            ("P1", "A", "2025-01-15T00:00:00Z", "email", "2025-01-email"),
        ],
    }
    if include_future:
        tables["transactions"].append(("O4", "B", EARLY, "electronics", 400, 0, 400))
        tables["order_status_history"].extend([
            ("O1", EARLY, "refunded"),
            ("O2", EARLY, "settled"),
            ("O4", EARLY, "created"),
        ])
        tables["identity_links"].append(("Y", "C", EARLY, ""))
        tables["digital_events"].append(
            ("E4", EARLY, "X", "A", "S1", "product_view", "mobile", "direct"),
        )
        tables["campaigns"].append(("P2", "A", EARLY, "push", "2025-02-push"))
    manifest = {
        "schema_version": SCHEMA_VERSION, "seed": 42,
        "configuration": {
            "n_customers": 3, "seed": 42, "observation_start": "2025-01-01",
            "observation_end": "2025-03-01",
        },
        "tables": {},
    }
    for name, columns in SCHEMAS.items():
        file = path / f"{name}.csv"
        count = write_table(file, columns, tables[name])
        manifest["tables"][file.name] = {"rows": count, "sha256": checksum(file)}
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def records(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


class PointInTimeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        write_fixture(self.source)
        self.features = FeatureSource(self.source, validate(self.source))

    def test_cutoff_and_future_input_invariance(self):
        alternative = self.root / "alternative"
        write_fixture(alternative, include_future=False)
        cutoff = timestamp(EARLY)
        earlier, journal = self.features.snapshot(cutoff)
        self.assertEqual((earlier, journal),
                         FeatureSource(alternative, validate(alternative)).snapshot(cutoff))
        self.assertEqual([row["customer_id"] for row in earlier], ["A", "C"])
        a, c = earlier
        self.assertEqual(journal, 100)
        self.assertEqual((a["created_orders"], a["settled_orders"], a["pending_orders"],
                          a["cancelled_orders"], a["refunded_orders"]), (3, 1, 1, 1, 0))
        self.assertEqual((a["resolved_events"], a["resolved_sessions"],
                          a["mean_resolved_session_seconds"]), (1, 1, 0))
        self.assertEqual((a["email_exposures"], a["push_exposures"]), (1, 0))
        self.assertEqual(a["discounted_order_share"], 1)
        self.assertEqual(a["home_settled_orders"], 1)
        self.assertEqual(a["observed_recency_days"], 22)
        self.assertEqual(a["days_to_first_observed_purchase"], 40)
        self.assertIsNone(a["mean_purchase_interval_days"])
        self.assertEqual((c["purchase_metrics_missing"], c["has_resolved_engagement"]), (1, 0))
        for column in ("observed_recency_days", "observed_aov_paise", "engagement_recency_days",
                       "mean_resolved_session_seconds", "campaign_recency_days"):
            self.assertIsNone(c[column])

    def test_after_refund_settlement_and_identity_change(self):
        (a, b, c), journal = self.features.snapshot(timestamp(LATER))
        self.assertEqual((a["observed_frequency"], a["observed_monetary_paise"], journal),
                         (1, 200, 200))
        self.assertEqual((a["refunded_orders"], a["home_settled_orders"],
                          a["fashion_settled_orders"], a["observed_aov_paise"]), (1, 0, 1, 200))
        self.assertEqual(a["observed_recency_days"], 40)
        self.assertEqual((a["resolved_events"], a["digital_active_days"],
                          a["mean_resolved_session_seconds"]), (2, 2, 600))
        self.assertEqual(a["campaign_exposures"], 2)
        self.assertEqual((b["created_orders"], b["pending_orders"], b["observed_frequency"]),
                         (1, 1, 0))
        self.assertEqual(c["resolved_events"], 0)

    def test_csv_reconciliation_determinism_and_threshold_reuse(self):
        monthly = self.root / "monthly"
        repeat = self.root / "repeat"
        later = self.root / "later"
        manifest = run_snapshots(self.source, monthly, monthly=True)
        self.assertEqual(manifest, run_snapshots(self.source, repeat, monthly=True))
        reuse = run_snapshots(self.source, later, thresholds_path=monthly / "manifest.json")
        self.assertEqual(manifest["thresholds"], reuse["thresholds"])
        self.assertEqual(manifest["thresholds"]["fitted_at_utc"], EARLY)
        feature, scores, segments, summary = [
            records(monthly / f"{name}.csv")
            for name in ("customer_features", "rfm_scores", "rfm_segments", "segment_summary")
        ]
        self.assertEqual(tuple(feature[0]), FEATURE_COLUMNS)
        keys = [(row["cutoff_utc"], row["customer_id"]) for row in feature]
        self.assertEqual(len(keys), len(set(keys)))
        for table in (scores, segments):
            self.assertEqual(keys, [(row["cutoff_utc"], row["customer_id"]) for row in table])
        for name in ("rfm_scores.csv", "rfm_segments.csv"):
            self.assertEqual([row for row in records(monthly / name) if row["cutoff_utc"] == LATER],
                             records(later / name))
        self.assertEqual(sum(int(row["customers"]) for row in summary), 5)
        self.assertEqual(sum(int(row["recognized_revenue_paise"]) for row in summary), 300)
        self.assertTrue(all(row["segment"] in SEGMENTS for row in segments))
        self.assertEqual(feature[1]["observed_aov_paise"], "")
        self.assertEqual(scores[1]["r_score"], "0")
        with self.assertRaisesRegex(ValueError, "later than"):
            run_snapshots(self.source, self.root / "invalid", cutoffs=(EARLY,),
                          thresholds_path=self.late_thresholds())

    def test_intraday_cutoff_and_repeat_intervals(self):
        intraday = "2025-01-31T23:55:00Z"
        manifest = run_snapshots(self.source, self.root / "intraday", cutoffs=(intraday,))
        self.assertEqual(list(manifest["snapshots"]), [intraday])
        at_start, journal = self.features.snapshot(timestamp("2025-01-01T00:00:00Z"))
        self.assertEqual(([row["customer_id"] for row in at_start], journal), (["A"], 0))
        purchase_times = [
            timestamp("2025-01-01T00:00:00Z"), timestamp("2025-01-02T00:00:00Z"),
            timestamp("2025-01-07T00:00:00Z"),
        ]
        activity = CustomerActivity(purchase_times=purchase_times, revenue=600)
        row = activity.features("A", purchase_times[0], timestamp(EARLY))
        self.assertEqual((row["mean_purchase_interval_days"], row["repeat_purchaser"],
                          row["observed_aov_paise"]), (3, 1, 200))
        with self.assertRaisesRegex(ValueError, "observation window"):
            run_snapshots(self.source, self.root / "out-of-range",
                          cutoffs=("2025-03-02T00:00:00Z",))

    def late_thresholds(self):
        path = self.root / "late-thresholds.json"
        path.write_text(json.dumps({
            "recency": [1, 2, 3, 4], "frequency": [1, 2, 3, 4],
            "monetary": [1, 2, 3, 4], "fitted_at_utc": LATER,
        }), encoding="utf-8")
        return path


class RFMTests(unittest.TestCase):
    @staticmethod
    def row(recency=10, frequency=1, monetary=100, tenure=40):
        return {
            "observed_recency_days": recency, "observed_frequency": frequency,
            "observed_monetary_paise": monetary, "tenure_days": tenure,
        }

    def test_tied_constant_small_and_empty_calibration(self):
        single = self.row()
        no_purchase = self.row(recency=None, frequency=0, monetary=0)
        for population in ([], [no_purchase], [single], [single] * 5):
            thresholds = Thresholds.fit(population, EARLY)
            self.assertEqual(thresholds.scores(single), (3, 3, 3))
            self.assertEqual(thresholds.scores(no_purchase), (0, 0, 0))
        tied = Thresholds((5, 10, 10, 20), (1, 1, 1, 2), (50, 100, 100, 150))
        self.assertEqual(tied.scores(single), (3, 2, 3))
        self.assertEqual(tied.scores(self.row(1, 5, 500)), (5, 5, 5))
        self.assertEqual(tied.scores(self.row(30, 1, 10)), (1, 2, 1))
        for edges in ((2, 1, 3, 4), (1, 2, 3), (1, 2, 3, float("nan"))):
            with self.assertRaises(ValueError):
                Thresholds(edges, (), ())

    def test_ordered_rules_cover_every_label_and_resolve_overlaps(self):
        cases = (
            (self.row(frequency=2), (4, 4, 4), "Champions"),
            (self.row(frequency=2), (4, 3, 4), "Loyal customers"),
            (self.row(), (4, 4, 4), "Potential loyalists"),
            (self.row(tenure=30), (4, 4, 4), "New customers"),
            (self.row(90, 2), (4, 4, 4), "At-risk customers"),
            (self.row(180, 2), (4, 4, 4), "Dormant customers"),
            (self.row(None, 0, 0), (0, 0, 0), "Non-purchasers"),
        )
        self.assertEqual({label for row, scores, label in cases if segment(row, scores) == label},
                         set(SEGMENTS))
