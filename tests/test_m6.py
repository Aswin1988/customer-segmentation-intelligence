"""M6 point-in-time, migration, frozen-model and output invariants."""
from collections import Counter, defaultdict
import csv
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from customer_segmentation.config import ExperimentConfig
from customer_segmentation.generator import generate
from customer_segmentation.m4 import fixture_settings, run_evaluation
from customer_segmentation.migration import OUTPUTS, run_migration
from customer_segmentation.migration_metrics import Membership, behavioral_signals, transition
from customer_segmentation.migration_models import RollingModels
from customer_segmentation.pipeline import run_snapshots
from customer_segmentation.rolling import LedgerBalance, RollingSource, WindowSnapshot
from customer_segmentation.schema import SCHEMAS, SCHEMA_VERSION, checksum, write_table
from customer_segmentation.validation import timestamp, validate

START = "2025-01-01T00:00:00Z"
CALIBRATION = "2025-07-01T00:00:00Z"
TRAIN = "2025-10-01T00:00:00Z"
FOLLOWUP = "2025-08-01T00:00:00Z"
LOWER_90 = "2025-04-02T00:00:00Z"
FINAL = "2026-01-01T00:00:00Z"


def boundary_bundle(path, future=True):
    path.mkdir()
    just_before = "2025-04-01T23:59:59Z"
    order_rows = [
        ("OLD", "A", just_before, "home", 60, 0, 60),
        ("EDGE", "A", LOWER_90, "home", 110, 10, 100),
        ("LATE", "A", LOWER_90, "home", 200, 0, 200),
    ]
    history = [
        ("OLD", just_before, "created"), ("OLD", LOWER_90, "settled"),
        ("EDGE", LOWER_90, "created"), ("EDGE", "2025-04-02T00:00:01Z", "settled"),
        ("LATE", LOWER_90, "created"),
    ]
    events = [
        ("E0", just_before, "A1", "", "S1", "session_start", "mobile", "direct"),
        ("E1", LOWER_90, "A1", "A", "S1", "search", "mobile", "direct"),
        ("E2", "2025-06-30T23:59:59Z", "B1", "", "S2", "session_start", "mobile", "direct"),
    ]
    links = [("A1", "A", LOWER_90, "")]
    campaigns = [("C0", "A", just_before, "email", "2025-04-email"),
                 ("C1", "A", LOWER_90, "email", "2025-04-email")]
    if future:
        order_rows.append(("NEW", "B", CALIBRATION, "home", 300, 0, 300))
        history.extend([("EDGE", CALIBRATION, "refunded"), ("LATE", CALIBRATION, "settled"),
                        ("NEW", CALIBRATION, "created"),
                        ("NEW", "2025-07-01T00:00:01Z", "settled")])
        links.append(("B1", "B", CALIBRATION, ""))
        events.append(("E3", CALIBRATION, "B1", "B", "S2", "search", "mobile", "direct"))
        campaigns.append(("C2", "B", CALIBRATION, "push", "2025-07-push"))
    data = dict(
        customers=[("A", "2024-12-01T00:00:00Z", "organic"), ("B", CALIBRATION, "organic"),
                   ("C", "2025-06-30T00:00:00Z", "referral")],
        transactions=order_rows, order_status_history=history, digital_events=events,
        identity_links=links, campaigns=campaigns,
    )
    manifest = dict(schema_version=SCHEMA_VERSION, seed=42, tables={},
                    configuration=dict(n_customers=3, seed=42, observation_start="2025-01-01",
                                       observation_end="2026-01-01"))
    for name, columns in SCHEMAS.items():
        file = path / f"{name}.csv"
        count = write_table(file, columns, data[name])
        manifest["tables"][file.name] = dict(rows=count, sha256=checksum(file))
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return RollingSource(path, validate(path))


def read(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


class RollingTests(unittest.TestCase):
    def test_boundaries_exposure_chronology_and_future_invariance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = boundary_bundle(root / "with-future")
            alternative = boundary_bundle(root / "without-future", future=False)
            calibration = timestamp(CALIBRATION)
            start = timestamp(START)
            earlier, later = source.snapshots([calibration, timestamp(FOLLOWUP)], start)
            self.assertEqual(earlier, next(alternative.snapshots([calibration], start)))
            a90, a180 = earlier.rolling[90]["A"], earlier.rolling[180]["A"]
            self.assertEqual(a90["window_start_utc"], LOWER_90)
            self.assertTrue(a90["complete_window"])
            self.assertEqual((a90["observed_monetary_paise"], a180["observed_monetary_paise"],
                              a90["cumulative_recognized_paise"]), (100, 160, 160))
            self.assertEqual((a90["observed_frequency"], a90["observed_recency_days"],
                              a90["observed_aov_paise"]), (1, 90, 100))
            self.assertEqual((a90["discounted_orders"], a90["campaign_exposures"],
                              a90["resolved_events"], a90["resolved_sessions"]), (1, 1, 1, 1))
            self.assertNotIn("B", earlier.rolling[90])
            c = earlier.rolling[180]["C"]
            self.assertEqual(c["observed_days"], 1)
            self.assertTrue(c["acquisition_truncated"])
            self.assertFalse(c["complete_window"])
            self.assertFalse(c["export_truncated"])
            a, b = later.rolling[90]["A"], later.rolling[90]["B"]
            self.assertEqual((a["observed_monetary_paise"], a["cumulative_recognized_paise"],
                              a["period_settled_paise"], a["period_refunded_paise"],
                              a["period_journal_net_paise"]), (0, 260, 200, 100, 100))
            self.assertEqual(a["delta_observed_monetary_paise"], -100)
            self.assertIsNone(a["delta_observed_recency_days"])
            self.assertTrue(b["new_since_previous_cutoff"])
            self.assertEqual((b["resolved_events"], b["campaign_exposures"]), (1, 1))
            self.assertIsNone(b["delta_observed_frequency"])
            first = next(source.snapshots([timestamp("2025-02-01T00:00:00Z")], start))
            self.assertTrue(first.rolling[90]["A"]["export_truncated"])
            self.assertEqual(first.rolling[90]["A"]["window_start_utc"], START)

    def test_signals_distinguish_repeat_reactivation_and_declines(self):
        previous_cutoff, cutoff = timestamp(CALIBRATION), timestamp(FOLLOWUP)
        old_order, new_order = timestamp(START), previous_cutoff

        def frame(stamp, value):
            return dict(cutoff_utc=stamp, acquisition_cohort="2025-01", complete_window=True,
                        observed_frequency=value, resolved_sessions=value)

        previous = WindowSnapshot(previous_cutoff, {w: {"A": frame(CALIBRATION, 4)}
                                                     for w in (90, 180)}, {}, {"A": (1, old_order)})
        current = WindowSnapshot(cutoff, {w: {"A": frame(FOLLOWUP, 2), "B": frame(FOLLOWUP, 0)}
                                         for w in (90, 180)}, {}, {"A": (2, new_order), "B": (1, new_order)})
        signals = list(behavioral_signals(previous, current))
        names = Counter(row["signal"] for row in signals)
        self.assertEqual(names, Counter(first_purchase_activation=1, repeat_purchase=1,
                                        reactivation=1, declining_frequency=2, declining_engagement=2))
        self.assertEqual(next(row for row in signals if row["customer_id"] == "B")[
            "previous_cutoff_utc"], CALIBRATION)


class TransitionTests(unittest.TestCase):
    def test_absence_unassigned_exits_and_financial_reconciliation(self):
        previous = {"A": Membership("cluster_1", 100), "C": Membership("cluster_0", 400)}
        current = {"A": Membership("unassigned", 180), "B": Membership("cluster_1", 300)}
        journal = {"A": LedgerBalance(120, 40), "B": LedgerBalance(300)}
        result = transition(previous, current, journal, dict(A="2024-01", B="2025-06", C="2024-12"))
        self.assertEqual(result.counts, {("cluster_1", "unassigned"): 1,
                                         ("absent", "cluster_1"): 1, ("cluster_0", "absent"): 1})
        counts, probs, cohorts, bridges = result.tables({}, ("cluster_0", "cluster_1", "unassigned"))
        self.assertEqual(len(counts), 16)
        self.assertEqual(sum(row["customers"] for row in cohorts), 3)
        self.assertEqual(sum(row["opening_recognized_paise"] for row in bridges), 500)
        self.assertEqual(sum(row["closing_recognized_paise"] for row in bridges), 480)
        self.assertEqual(sum(row["exit_balance_removed_paise"] for row in bridges), 400)
        entries = [row for row in probs if row["from_segment"] == "absent"]
        self.assertEqual(sum(row["row_probability"] for row in entries), 1)
        missing = [row for row in probs if row["from_segment"] == "unassigned"]
        self.assertTrue(all(row["row_probability"] is None for row in missing))
        with self.assertRaisesRegex(ValueError, "revenue bridge"):
            transition(previous, current, {}, dict(A="2024-01", B="2025-06", C="2024-12"))

    def test_empty_matrices_preserve_schema_and_undefined_rates(self):
        result = transition({}, {}, {}, {})
        counts, probs, cohorts, bridges = result.tables({}, ("unassigned",))
        self.assertEqual(sum(row["customers"] for row in counts), 0)
        self.assertTrue(all(row["row_probability"] is None for row in probs))
        self.assertFalse(cohorts or bridges)


class MigrationIntegrationTests(unittest.TestCase):
    def test_fixture_is_deterministic_and_fits_once_per_window(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            raw, m2, m4 = root / "raw", root / "m2", root / "m4"
            generate(ExperimentConfig(100), raw)
            m2_manifest = run_snapshots(raw, m2, monthly=True)
            run_evaluation(m2, m4, fixture_settings(), train_cutoff=TRAIN)
            with patch.object(RollingModels, "calibrate", wraps=RollingModels.calibrate) as fit:
                first = run_migration(raw, root / "first", m2_dir=m2, m4_dir=m4)
            self.assertEqual([(call.args[0], call.args[1]) for call in fit.call_args_list],
                             [(window, timestamp(CALIBRATION)) for window in (90, 180)])
            second = run_migration(raw, root / "second", m2_dir=m2, m4_dir=m4)
            self.assertEqual(first, second)
            self.assertEqual(first["calibration_cutoff"], CALIBRATION)
            for name, columns in OUTPUTS.items():
                with (root / "first" / name).open(encoding="utf-8", newline="") as handle:
                    reader = csv.DictReader(handle)
                    self.assertEqual(tuple(reader.fieldnames), columns)
                    self.assertEqual(sum(1 for _ in reader), first["tables"][name]["rows"])
            for path in first["visualizations"]:
                self.assertTrue(ElementTree.parse(root / "first" / path).getroot().tag.endswith("svg"))
            for stamp, row in first["snapshots"].items():
                self.assertEqual(row["recognized_revenue_paise"],
                                 m2_manifest["snapshots"][stamp]["recognized_revenue_paise"])
            histories = read(root / "first/customer_segment_history.csv")
            seen = {(row["cutoff_utc"], row["customer_id"], row["model_version"]) for row in histories}
            self.assertEqual(len(seen), len(histories))
            groups = defaultdict(list)
            for row in histories:
                groups[row["model_version"], row["cutoff_utc"]].append(row)
            for (model, stamp), rows in groups.items():
                expected = first["snapshots"][stamp]
                self.assertEqual(len(rows), expected["customers"])
                self.assertEqual(sum(int(row["cumulative_recognized_paise"]) for row in rows),
                                 expected["recognized_revenue_paise"])
                if model.startswith("cumulative"):
                    self.assertTrue(all(row["segment_id"] == "unassigned" for row in rows))
                    self.assertEqual(first["models"][model]["status"], "exploratory_benchmark")
            self.assertTrue(any(row["from_segment"] == "absent" and int(row["customers"]) > 0
                                for row in read(root / "first/segment_transition_counts.csv")))
            with self.assertRaises(FileExistsError):
                run_migration(raw, root / "first")

    def test_small_cohort_and_short_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generate(ExperimentConfig(1), root / "one")
            result = run_migration(root / "one", root / "single")
            self.assertEqual(result["snapshots"][FINAL]["customers"], 1)
            self.assertTrue(all(model["status"] == "insufficient_complete_calibration_rows"
                                for name, model in result["models"].items() if "gmm" in name))
            generate(ExperimentConfig(1, observation_end=date(2025, 2, 2)), root / "short")
            short = run_migration(root / "short", root / "short-output")
            self.assertIsNone(short["calibration_cutoff"])
            self.assertFalse(short["models"])
            self.assertEqual(short["tables"]["segment_transition_counts.csv"]["rows"], 0)
            with self.assertRaisesRegex(ValueError, "180 export days"):
                run_migration(root / "short", root / "bad", calibration_cutoff=CALIBRATION)
