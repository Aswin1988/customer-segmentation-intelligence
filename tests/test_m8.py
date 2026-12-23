"""M8 deployment readiness, security hardening, and integrity regression tests."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from customer_segmentation import __version__
from customer_segmentation.dashboard.app import catalog, public_error
from customer_segmentation.dashboard.data import (
    CONTRACTS, ReportError, manifest_file, open_dataset, signature, verify_file,
)
from customer_segmentation.schema import write_table

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app" / "streamlit_app.py"


class ManifestAndPathHardeningTests(unittest.TestCase):
    def test_manifest_file_hashes_exact_parsed_bytes_and_propagates_change_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            original = json.dumps({"schema_version": "1.0", "tables": {}}).encode("utf-8")
            path.write_bytes(original)
            stamp = signature(path)
            real_read_bytes = Path.read_bytes
            read_calls = 0

            def counting_read_bytes(self_path):
                nonlocal read_calls
                if self_path == path:
                    read_calls += 1
                return real_read_bytes(self_path)

            manifest_file.clear()
            with patch.object(Path, "read_bytes", counting_read_bytes):
                parsed, digest = manifest_file(str(path), stamp)
            self.assertEqual(read_calls, 1)
            self.assertEqual(parsed, {"schema_version": "1.0", "tables": {}})
            self.assertEqual(digest, hashlib.sha256(original).hexdigest())

            # Simulate file mutation occurring right after read_bytes() before signature recheck.
            manifest_file.clear()
            read_calls = 0

            def mutating_read_bytes(self_path):
                nonlocal read_calls
                data = real_read_bytes(self_path)
                if self_path == path:
                    read_calls += 1
                    self_path.write_bytes(original + b" ")
                return data

            with patch.object(Path, "read_bytes", mutating_read_bytes):
                with self.assertRaisesRegex(ReportError, "changed while it was being read"):
                    manifest_file(str(path), stamp)
            self.assertEqual(read_calls, 1)

            # File is now 1 byte larger, so the original stamp is strictly stale on every OS.
            manifest_file.clear()
            read_calls = 0
            with patch.object(Path, "read_bytes", counting_read_bytes):
                with self.assertRaisesRegex(ReportError, "changed while it was being read"):
                    manifest_file(str(path), stamp)
            self.assertEqual(read_calls, 1)

    def test_verify_file_checks_digest_and_header_in_single_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "customers.csv"
            columns = ("customer_id", "acquisition_ts", "acquisition_channel")
            write_table(path, columns, [("C1", "2025-01-01T00:00:00Z", "direct")])
            expected_digest = hashlib.sha256(path.read_bytes()).hexdigest()
            stamp = signature(path)
            verify_file.clear()
            verify_file(str(path), stamp, expected_digest, stamp[0], columns)
            verify_file.clear()
            with self.assertRaisesRegex(ReportError, "Schema mismatch"):
                verify_file(str(path), stamp, expected_digest, stamp[0], ("wrong",))
            verify_file.clear()
            with self.assertRaisesRegex(ReportError, "Checksum mismatch"):
                verify_file(str(path), stamp, "0" * 64, stamp[0], columns)
            verify_file.clear()
            with self.assertRaisesRegex(ReportError, "size mismatch"):
                verify_file(str(path), stamp, expected_digest, stamp[0] + 5, columns)

    def test_public_error_redacts_paths_and_hides_internal_exceptions(self):
        win_err = ReportError(r"Missing C:\Users\alice\secret\manifest.json")
        self.assertNotIn("alice", public_error(win_err))
        self.assertNotIn(r"C:\Users", public_error(win_err))
        posix_err = ReportError("Bad file /home/alice/private/data.csv")
        self.assertNotIn("/home/alice", public_error(posix_err))
        os_err = FileNotFoundError(r"No such file: D:\private\secret.csv")
        safe = public_error(os_err)
        self.assertNotIn("private", safe)
        self.assertNotIn("secret.csv", safe)


class DeploymentReadinessTests(unittest.TestCase):
    def test_version_metadata_matches_release(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(project["project"]["version"], "1.0.0")
        self.assertEqual(__version__, "1.0.0")

    def test_streamlit_config_disables_telemetry_and_watcher(self):
        config = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
        self.assertFalse(config["browser"]["gatherUsageStats"])
        self.assertTrue(config["server"]["headless"])
        self.assertEqual(config["server"]["fileWatcherType"], "none")

    def test_requirements_txt_matches_uv_lock_core_dependencies(self):
        lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
        locked_versions = {pkg["name"]: pkg["version"] for pkg in lock["package"]}
        reqs = {}
        for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            pkg_part = stripped.split(";", 1)[0].strip()
            if "==" in pkg_part:
                name, ver = pkg_part.split("==", 1)
                reqs[name.strip().lower()] = ver.strip()
        for core in ("numpy", "pandas", "plotly", "scikit-learn", "scipy",
                     "streamlit", "threadpoolctl"):
            self.assertIn(core, reqs)
            self.assertEqual(reqs[core], locked_versions[core])

    def test_src_layout_import_fallback_works_without_editable_install(self):
        code = (
            "from pathlib import Path; import sys; "
            f"src = str(Path({str(ROOT)!r}) / 'src'); "
            "sys.path = [p for p in sys.path if 'customer-segmentation-intelligence' not in p.lower()]; "
            "sys.path.insert(0, src); "
            "import customer_segmentation; "
            "print(customer_segmentation.__version__)"
        )
        result = subprocess.run([sys.executable, "-I", "-c", code],
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "1.0.0")

    def test_hosted_missing_bundle_shows_notice_and_safe_empty_state(self):
        with tempfile.TemporaryDirectory() as directory:
            catalog = Path(directory) / "catalog.json"
            catalog.write_text(json.dumps({
                "Absent demo": {"m2": str(Path(directory) / "nonexistent")},
            }), encoding="utf-8")
            with patch.dict(os.environ, {"CSI_DASHBOARD_CONFIG": str(catalog)}):
                app = AppTest.from_file(APP, default_timeout=60).run()
                self.assertFalse(app.exception)
                self.assertFalse(app.error)
                self.assertTrue(any("Fictional synthetic" in c.value for c in app.caption))
                self.assertTrue(any("No report bundles" in i.value for i in app.info))
                # Experiment Planner remains usable in hypothetical mode with no bundles.
                app.radio(key="dashboard-page").set_value("Experiment Planner").run()
                self.assertFalse(app.exception)
                self.assertFalse(app.error)
                self.assertEqual(app.selectbox(key="experiment-source").options,
                                 ["Hypothetical audience"])

    def test_license_and_citation_metadata(self):
        license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("MIT License", license_text)
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(project["project"]["license"], {"file": "LICENSE"})
        citation = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
        self.assertIn('version: "1.0.0"', citation)
        self.assertIn("license: MIT", citation)

    def test_packaged_fixture_integrity_and_catalog_discovery(self):
        bundle_root = ROOT / "deployment" / "demo-bundle"
        self.assertTrue(bundle_root.is_dir())
        files = [p for p in bundle_root.rglob("*") if p.is_file()]
        total_bytes = sum(p.stat().st_size for p in files)
        self.assertLess(total_bytes, 5 * 1024**2)

        # Auto-discovery without CSI_DASHBOARD_CONFIG points to packaged fixture.
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CSI_DASHBOARD_CONFIG", None)
            discovered = catalog()["Synthetic demo (100)"]
        self.assertEqual(discovered["raw"], bundle_root / "raw")

        # Verify all manifests, checksums, sizes, headers, lineage, and 100-customer bound.
        bundles = open_dataset(discovered)
        self.assertEqual(set(bundles), {"raw", "m2", "m3", "m4", "m5", "m6"})
        for kind, bundle in bundles.items():
            for name in bundle.manifest["tables"]:
                bundle.artifact(name, CONTRACTS[kind][1].get(name))
        self.assertEqual(bundles["raw"].manifest["tables"]["customers.csv"]["rows"], 100)
        final = "2026-01-01T00:00:00Z"
        self.assertEqual(bundles["m2"].manifest["snapshots"][final]["customers"], 100)
        self.assertEqual(bundles["m2"].manifest["snapshots"][final]["recognized_revenue_paise"],
                         bundles["m5"].manifest["recognized_revenue_paise"])
        self.assertEqual(bundles["m2"].manifest["snapshots"][final]["recognized_revenue_paise"],
                         bundles["m6"].manifest["snapshots"][final]["recognized_revenue_paise"])

        # CSI_DASHBOARD_CONFIG override continues to take precedence.
        with tempfile.TemporaryDirectory() as directory:
            cfg = Path(directory) / "catalog.json"
            cfg.write_text(json.dumps({"Custom": {"m2": "alt"}}), encoding="utf-8")
            with patch.dict(os.environ, {"CSI_DASHBOARD_CONFIG": str(cfg)}):
                self.assertEqual(list(catalog()), ["Custom"])

    def test_byte_exact_git_artifact_contract_and_lf_writers(self):
        import numpy as np

        from customer_segmentation.segmentation import write_json, write_pca_chart

        attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("deployment/demo-bundle/** -text", attributes)
        bundle_root = ROOT / "deployment" / "demo-bundle"
        for artifact in sorted(p for p in bundle_root.rglob("*") if p.is_file()):
            self.assertNotIn(b"\r", artifact.read_bytes(), str(artifact.relative_to(ROOT)))

        with tempfile.TemporaryDirectory() as directory:
            json_path = Path(directory) / "sample.json"
            write_json(json_path, {"alpha": 1, "beta": [2, 3]})
            self.assertNotIn(b"\r", json_path.read_bytes())
            self.assertTrue(json_path.read_bytes().endswith(b"\n"))
            svg_path = Path(directory) / "sample.svg"
            write_pca_chart(svg_path, np.array([[0.0, 0.0], [1.0, 1.0]]),
                            [0, 1], [0.5, 0.25], "Title")
            self.assertNotIn(b"\r", svg_path.read_bytes())
