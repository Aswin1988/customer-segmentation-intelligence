"""Dashboard contracts and end-to-end Streamlit smoke checks."""
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import warnings

import pandas as pd
from streamlit.testing.v1 import AppTest

from customer_segmentation.dashboard.analytics import (
    BRIDGE_MONEY, history_after_calibration, reconcile_bridge, transition_slice, validate_snapshot,
)
from customer_segmentation.dashboard.app import PAGES
from customer_segmentation.dashboard import data as dashboard_data
from customer_segmentation.dashboard.data import (
    ReportError, csv_chunks, digital_coverage, open_bundle, open_dataset,
)
from customer_segmentation.dashboard.marketing_pages import plan_calculations
from customer_segmentation.dashboard_demo import build_demo
from customer_segmentation.marketing_design import ExperimentDesign, Scenario
from customer_segmentation.schema import checksum, write_table

APP = Path(__file__).resolve().parents[1] / "app/streamlit_app.py"
FINAL = "2026-01-01T00:00:00Z"


class LoaderTests(unittest.TestCase):
    def test_checksums_columns_pagination_and_cache_invalidation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "customers.csv"
            columns = ("customer_id", "acquisition_ts", "acquisition_channel")
            rows = [(f"C{i}", "2025-01-01T00:00:00Z", "direct") for i in range(7)]
            write_table(path, columns, rows)
            manifest = dict(schema_version="2.0", tables={path.name: dict(
                sha256=checksum(path), bytes=path.stat().st_size, rows=len(rows))})
            manifest_path = root / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            raw = open_bundle("raw", root)
            page = raw.read(path.name, ("customer_id",), offset=2, limit=2)
            self.assertEqual(page.customer_id.tolist(), ["C2", "C3"])
            self.assertEqual(raw.read(path.name, ("customer_id",),
                                      where={"acquisition_channel": "direct"}, sample=3).shape, (3, 1))
            with self.assertRaisesRegex(ReportError, "Unsupported columns"):
                raw.read(path.name, ("customer_id", "extra"))
            path.write_bytes(path.read_bytes().replace(b"C2", b"Z2"))
            with self.assertRaisesRegex(ReportError, "Checksum mismatch"):
                raw.read(path.name)
            write_table(path, ("x", *columns[1:]), rows)
            manifest["tables"][path.name].update(sha256=checksum(path), bytes=path.stat().st_size)
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ReportError, "Schema mismatch"):
                open_bundle("raw", root).read(path.name)
            with self.assertRaisesRegex(ReportError, "Missing artifact"):
                open_bundle("raw", root / "missing")

    def test_optional_report_and_incompatible_fingerprints(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(open_dataset({"m6": root / "absent"}), {})
            m2, m3 = root / "m2", root / "m3"
            for path in (m2, m3):
                path.mkdir()
            (m2 / "manifest.json").write_text(json.dumps(dict(
                schema_version="1.0", rules_version="m2-rfm-v1", tables={})), encoding="utf-8")
            (m3 / "manifest.json").write_text(json.dumps(dict(
                schema_version="1.0", input_manifest_sha256="different", tables={})), encoding="utf-8")
            with self.assertRaisesRegex(ReportError, "exact M2"):
                open_dataset({"m2": m2, "m3": m3})

    def test_csv_chunks_close_handles_on_completion_early_exit_and_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "customers.csv"
            columns = ("customer_id", "acquisition_ts", "acquisition_channel")
            rows = [(f"C{i}", "2025-01-01T00:00:00Z", "direct") for i in range(10)]
            write_table(path, columns, rows)
            real_open = Path.open
            handles = []

            def tracking_open(self_path, *args, **kwargs):
                handle = real_open(self_path, *args, **kwargs)
                if self_path in (path, events):
                    handles.append(handle)
                return handle

            events = root / "digital_events.csv"
            write_table(events, ("event_ts", "customer_id"),
                        [("2025-02-01T00:00:00Z", "C0"), ("2025-03-01T00:00:00Z", "")])

            with (patch.object(Path, "open", tracking_open),
                  patch.object(dashboard_data, "CHUNK_ROWS", 2),
                  warnings.catch_warnings(record=True) as caught):
                warnings.simplefilter("always", ResourceWarning)
                # Normal completion
                chunks = list(csv_chunks(path, ("customer_id",)))
                self.assertEqual(len(chunks), 5)
                # Early exit via closing()
                with closing(csv_chunks(path, ("customer_id",))) as stream:
                    self.assertEqual(len(next(stream)), 2)
                # Exception raised mid-iteration
                with self.assertRaisesRegex(RuntimeError, "abort"), \
                        closing(csv_chunks(path, ("customer_id",))) as stream:
                    next(stream)
                    raise RuntimeError("abort")
                # Bounded read_csv early break
                manifest = dict(schema_version="2.0", tables={path.name: dict(
                    sha256=checksum(path), bytes=path.stat().st_size, rows=len(rows))})
                (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
                limited = open_bundle("raw", root).read(path.name, ("customer_id",), limit=1)
                self.assertEqual(limited.customer_id.tolist(), ["C0"])
                # _digital_coverage normal completion and error cleanup
                st = events.stat()
                stamp = (st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                resolved, anonymous = dashboard_data._digital_coverage.__wrapped__(
                    str(events), stamp, checksum(events), "2025-02-15T00:00:00Z")
                self.assertEqual((resolved, anonymous), (1, 0))
                self.assertTrue(all(h.closed for h in handles))
                self.assertGreaterEqual(len(handles), 5)
                resource_warnings = [w for w in caught if issubclass(w.category, ResourceWarning)]
                self.assertEqual(resource_warnings, [])


class EmptyStateTests(unittest.TestCase):
    def test_quality_and_rfm_handle_empty_snapshots_and_cutoffs(self):
        def render_quality():
            from pathlib import Path

            from customer_segmentation.dashboard.customer_pages import quality
            from customer_segmentation.dashboard.data import Bundle

            class NoReadBundle(Bundle):
                def read(self, *args, **kwargs):
                    raise AssertionError("read() must not be called for empty snapshots")

            bundle = NoReadBundle("m2", Path("."), {"snapshots": {}}, "d")
            quality({"m2": bundle})

        def render_cumulative_rfm():
            from pathlib import Path

            from customer_segmentation.dashboard.customer_pages import rfm
            from customer_segmentation.dashboard.data import Bundle

            class NoReadBundle(Bundle):
                def read(self, *args, **kwargs):
                    raise AssertionError("read() must not be called for empty snapshots")

            bundle = NoReadBundle("m2", Path("."), {"snapshots": {}}, "d")
            rfm({"m2": bundle})

        def render_rolling_rfm():
            from pathlib import Path

            from customer_segmentation.dashboard.customer_pages import rfm
            from customer_segmentation.dashboard.data import Bundle

            class NoReadBundle(Bundle):
                def read(self, *args, **kwargs):
                    raise AssertionError("read() must not be called for empty rolling cutoffs")

            m6 = NoReadBundle("m6", Path("."), {
                "models": {"rolling-rfm-90d-v1@2025-07-01T00:00:00Z": {
                    "window_days": 90, "calibration_cutoff": "2025-07-01T00:00:00Z"}},
                "cutoffs": ["2025-02-01T00:00:00Z"],
                "snapshots": {},
            }, "d")
            rfm({"m6": m6})

        def render_rolling_rfm_missing_snapshot():
            from pathlib import Path

            from customer_segmentation.dashboard.customer_pages import rfm
            from customer_segmentation.dashboard.data import Bundle

            class NoReadBundle(Bundle):
                def read(self, *args, **kwargs):
                    raise AssertionError("read() must not be called when snapshot entry is missing")

            m6 = NoReadBundle("m6", Path("."), {
                "models": {"rolling-rfm-90d-v1@2025-07-01T00:00:00Z": {
                    "window_days": 90, "calibration_cutoff": "2025-07-01T00:00:00Z"}},
                "cutoffs": ["2025-08-01T00:00:00Z"],
                "snapshots": {},
            }, "d")
            rfm({"m6": m6})

        for fn, expected in (
            (render_quality, "No feature snapshots are available"),
            (render_cumulative_rfm, "No cumulative RFM snapshots are available"),
            (render_rolling_rfm, "No rolling RFM snapshots are available"),
            (render_rolling_rfm_missing_snapshot, "No rolling RFM snapshots are available"),
        ):
            with self.subTest(view=fn.__name__):
                app = AppTest.from_function(fn, default_timeout=30).run()
                self.assertFalse(app.exception)
                self.assertFalse(app.error, [item.value for item in app.error])
                self.assertTrue(any(expected in item.value for item in app.info))


class AnalyticsTests(unittest.TestCase):
    def test_exact_revenue_reconciliation_and_scoped_transitions(self):
        value = 9_007_199_254_740_995
        frame = pd.DataFrame(dict(customer_id=["A", "B"], observed_monetary_paise=[value, 2]))
        entry = dict(customers=2, recognized_revenue_paise=value + 2)
        validate_snapshot(frame, entry, "observed_monetary_paise")
        with self.assertRaises(ReportError):
            validate_snapshot(frame, entry | {"recognized_revenue_paise": value},
                              "observed_monetary_paise")
        bridge = pd.DataFrame([dict(zip(BRIDGE_MONEY, (value, 10, 5, 5, 0, value + 5), strict=True))])
        self.assertEqual(reconcile_bridge(bridge)["closing_recognized_paise"], value + 5)
        with self.assertRaises(ReportError):
            reconcile_bridge(bridge.assign(period_refunded_paise=4))
        states = pd.DataFrame(dict(from_segment=["absent", "cluster_0"],
                                   to_segment=["unassigned", "cluster_0"], row_probability=[.5, 1.0]))
        self.assertEqual(transition_slice(states, "unassigned").row_probability.tolist(), [.5])

    def test_empty_and_unassigned_history(self):
        self.assertTrue(history_after_calibration(pd.DataFrame(), {}).empty)
        frame = pd.DataFrame(dict(model_version=["GMM", "GMM"],
                                  cutoff_utc=["2025-01-01T00:00:00Z", FINAL],
                                  segment_id=["cluster_0", "unassigned"]))
        result = history_after_calibration(frame, {"GMM": {"calibration_cutoff": FINAL}})
        self.assertEqual(result.segment_id.tolist(), ["unassigned"])

    def test_experiment_plan_uses_m5_functions(self):
        design = ExperimentDesign()
        scenarios = {"Base": Scenario(.02)}
        n, status, rows = plan_calculations(5000, design, scenarios)
        self.assertEqual(n, design.per_arm())
        self.assertEqual(status, "Sample feasible")
        self.assertEqual(rows[0]["roi"], scenarios["Base"].simulate(5000)["roi"])
        self.assertEqual(plan_calculations(None, design, scenarios)[1:], ("Audience unavailable", []))
        self.assertEqual(plan_calculations(100, design, scenarios)[1], "Insufficient audience")


class DashboardSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = tempfile.TemporaryDirectory()
        cls.addClassCleanup(fixture.cleanup)
        cls.root = Path(fixture.name)
        demo = build_demo(cls.root / "demo")
        cls.paths = {kind: str(demo / kind) for kind in ("raw", "m2", "m3", "m4", "m5", "m6")}
        cls.catalog = cls.root / "catalog.json"
        cls.catalog.write_text(json.dumps({"Fixture": cls.paths, "Missing reports": {
            "m2": str(cls.root / "missing")}}), encoding="utf-8")

    def test_every_page_and_selected_controls(self):
        with patch.dict(os.environ, {"CSI_DASHBOARD_CONFIG": str(self.catalog)}):
            app = AppTest.from_file(APP, default_timeout=90).run()
            self.assertEqual(app.metric[0].value, "100")
            for page in PAGES:
                with self.subTest(page=page):
                    app.radio(key="dashboard-page").set_value(page).run()
                    self.assertFalse(app.exception)
                    self.assertFalse(app.error, [value.value for value in app.error])
            app.radio(key="dashboard-page").set_value("Customer Migration").run()
            app.selectbox(key="migration-window").set_value("Cumulative replay").run()
            self.assertFalse(app.error)
            self.assertEqual(app.metric[1].value, "100")
            app.radio(key="dashboard-page").set_value("RFM Segmentation").run()
            app.selectbox(key="rfm-definition").set_value("180-day rolling RFM").run()
            self.assertFalse(app.error)
            app.radio(key="dashboard-page").set_value("Experiment Planner").run()
            self.assertFalse(app.error)
            app.selectbox(key="dashboard-dataset").set_value("Missing reports")
            app.radio(key="dashboard-page").set_value("Executive Overview").run()
            self.assertTrue(any("No report bundles" in item.value for item in app.info))

    def test_fixture_identity_totals_and_verified_join(self):
        data = open_dataset(self.paths)
        raw = data["raw"]
        resolved, anonymous = digital_coverage(raw, FINAL)
        self.assertEqual(resolved + anonymous, raw.manifest["tables"]["digital_events.csv"]["rows"])
        self.assertGreater(anonymous, 0)
        m6, m2 = data["m6"], data["m2"]
        self.assertEqual(m6.manifest["snapshots"][FINAL]["recognized_revenue_paise"],
                         m2.manifest["snapshots"][FINAL]["recognized_revenue_paise"])

