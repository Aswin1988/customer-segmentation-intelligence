import csv
import json
import subprocess
import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from customer_segmentation.config import ExperimentConfig
from customer_segmentation.generator import generate
from customer_segmentation.schema import SCHEMAS, checksum
from customer_segmentation.validation import validate


class DatasetTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bundle = self.root / "data"

    def rewrite(self, table, edit):
        manifest_path = self.bundle / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        path = self.bundle / f"{table}.csv"
        with path.open(newline="", encoding="utf-8") as stream:
            reader = csv.reader(stream)
            header = next(reader)
            records = list(reader)
        edit(records)
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(header)
            writer.writerows(records)
        manifest["tables"][path.name] = {"rows": len(records), "sha256": checksum(path)}
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    def test_byte_determinism_and_overwrite_protection(self):
        config = ExperimentConfig(30, 42)
        left = generate(config, self.bundle)
        other = self.root / "repeat"
        self.assertEqual(generate(config, other), left)
        for path in self.bundle.iterdir():
            self.assertEqual(path.read_bytes(), (other / path.name).read_bytes())
        changed = generate(ExperimentConfig(30, 43), self.root / "different")
        self.assertNotEqual(left["tables"], changed["tables"])
        with self.assertRaises(FileExistsError):
            generate(config, self.bundle)
        self.assertEqual(validate(self.bundle), left)

    def test_short_window_and_single_customer(self):
        config = ExperimentConfig(1, 0, date(2025, 1, 1), date(2025, 1, 2))
        manifest = generate(config, self.bundle)
        self.assertEqual(validate(self.bundle), manifest)
        self.assertEqual(manifest["tables"]["identity_links.csv"]["rows"], 0)
        for table, columns in SCHEMAS.items():
            with (self.bundle / f"{table}.csv").open(encoding="utf-8", newline="") as stream:
                self.assertEqual(next(csv.reader(stream)), list(columns))

    def test_checksum_detects_tampering(self):
        generate(ExperimentConfig(30), self.bundle)
        with (self.bundle / "customers.csv").open("ab") as stream:
            stream.write(b"extra\n")
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            validate(self.bundle)

    def test_semantic_failures_even_with_matching_checksum(self):
        def edit_field(index, value):
            return lambda records: records[0].__setitem__(index, value)

        cases = [
            ("customers", lambda rows: rows.append(rows[0]), "duplicate primary"),
            ("transactions", edit_field(1, "unknown"), "foreign key"),
            ("transactions", edit_field(2, "2026-01-01T00:00:00Z"), "outside observation"),
            ("transactions", edit_field(2, "2025-01-01T00:00:00+00:00"), "expected UTC"),
            ("transactions", edit_field(4, "20.50"), "integer paise"),
            ("transactions", edit_field(6, "1"), "financial arithmetic"),
            ("digital_events", lambda rows: rows[1].__setitem__(6, ""), "invalid event"),
            ("digital_events", lambda rows: rows[1].__setitem__(
                6, "desktop" if rows[0][6] == "mobile" else "mobile"
            ), "inconsistent session"),
            ("identity_links", lambda rows: rows.append(rows[0]), "overlapping intervals"),
        ]
        for index, (table, edit, error) in enumerate(cases):
            with self.subTest(error=error):
                self.bundle = self.root / str(index)
                generate(ExperimentConfig(30), self.bundle)
                self.rewrite(table, edit)
                with self.assertRaisesRegex(ValueError, error):
                    validate(self.bundle)

    def test_point_in_time_identity_and_acquisition(self):
        generate(ExperimentConfig(100), self.bundle)
        with (self.bundle / "identity_links.csv").open(encoding="utf-8", newline="") as stream:
            links = {row["anonymous_id"]: row for row in csv.DictReader(stream)}
        with (self.bundle / "digital_events.csv").open(encoding="utf-8", newline="") as stream:
            events = list(csv.DictReader(stream))
        before = [
            index for index, event in enumerate(events)
            if event["anonymous_id"] in links
            and event["event_ts"] < links[event["anonymous_id"]]["linked_ts"]
        ]
        self.assertTrue(before)
        self.assertTrue(all(events[index]["customer_id"] == "" for index in before))
        self.assertTrue(any(event["customer_id"] for event in events))
        index = before[0]
        customer = links[events[index]["anonymous_id"]]["customer_id"]
        self.rewrite("digital_events", lambda rows: rows[index].__setitem__(3, customer))
        with self.assertRaisesRegex(ValueError, "unavailable or inconsistent"):
            validate(self.bundle)

        self.bundle = self.root / "late-acquisition"
        generate(ExperimentConfig(100), self.bundle)

        def delay_acquisition(records):
            for row in records:
                row[1] = "2025-12-31T23:59:59Z"

        self.rewrite("customers", delay_acquisition)
        with self.assertRaisesRegex(ValueError, "precedes acquisition"):
            validate(self.bundle)

    def test_fixture_cli_round_trip(self):
        command = [sys.executable, "-m", "customer_segmentation"]
        for mode, options in (("generate", ["--small-fixture"]), ("validate", [])):
            result = subprocess.run(
                [*command, mode, "--output-dir", str(self.bundle), *options],
                text=True, capture_output=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["configuration"]["n_customers"], 100)

    def test_malformed_status_history(self):
        def bad_transition(rows):
            rows[1][2] = "refunded"

        def duplicate_timestamp(rows):
            rows.insert(1, rows[0][:])

        def repeated_status(rows):
            rows[1][2] = "created"

        def reverse_timestamps(rows):
            rows[1][1] = "2025-01-01T00:00:00Z"

        def remove_history(rows):
            first = rows[0][0]
            rows[:] = [row for row in rows if row[0] != first]

        cases = (
            (bad_transition, "invalid status transition"),
            (duplicate_timestamp, "duplicate or out-of-order"),
            (repeated_status, "invalid status transition"),
            (reverse_timestamps, "duplicate or out-of-order"),
            (remove_history, "missing order history"),
            (lambda rows: rows[0].__setitem__(0, "unknown"), "unknown order foreign key"),
            (lambda rows: rows[1].__setitem__(1, "2026-01-01T00:00:00Z"), "outside observation"),
        )
        for index, (edit, error) in enumerate(cases):
            with self.subTest(edit=edit.__name__, error=error):
                self.bundle = self.root / str(index)
                generate(ExperimentConfig(30), self.bundle)
                self.rewrite("order_status_history", edit)
                with self.assertRaisesRegex(ValueError, error):
                    validate(self.bundle)
