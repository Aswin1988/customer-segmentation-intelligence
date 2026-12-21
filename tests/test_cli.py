import json
import subprocess
import sys
import unittest


class CLITests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "customer_segmentation", *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_default(self):
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["milestone"], "M0")
        self.assertEqual(data["n_customers"], 20_000)

    def test_override(self):
        result = self.run_cli("--customers", "50", "--seed", "7")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual((data["n_customers"], data["seed"]), (50, 7))

    def test_invalid(self):
        result = self.run_cli("--customers", "0")
        self.assertEqual(result.returncode, 2)
        self.assertIn("positive integer", result.stderr)

    def test_version(self):
        result = self.run_cli("--version")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "0.1.0")
