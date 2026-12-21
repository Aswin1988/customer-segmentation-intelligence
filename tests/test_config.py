import unittest
from datetime import date

from customer_segmentation.config import ExperimentConfig


class ConfigTests(unittest.TestCase):
    def test_defaults(self):
        config = ExperimentConfig()
        self.assertEqual(config.n_customers, 20_000)
        self.assertEqual(config.seed, 42)

    def test_valid_override(self):
        self.assertEqual(ExperimentConfig(n_customers=10, seed=0).n_customers, 10)

    def test_invalid_counts(self):
        for count in (0, -1, 1.5, True):
            with self.subTest(count=count), self.assertRaises(ValueError):
                ExperimentConfig(n_customers=count)

    def test_invalid_seeds(self):
        for seed in (-1, 2**32, True, 2.5):
            with self.subTest(seed=seed), self.assertRaises(ValueError):
                ExperimentConfig(seed=seed)

    def test_invalid_window(self):
        for end in (date(2024, 12, 31), date(2025, 1, 1)):
            with self.subTest(end=end), self.assertRaises(ValueError):
                ExperimentConfig(observation_end=end)

    def test_invalid_date_type(self):
        with self.assertRaises(ValueError):
            ExperimentConfig(observation_start="2025-01-01")
