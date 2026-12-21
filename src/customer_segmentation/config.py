"""Shared experiment configuration, independent of the modeling stack."""
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, slots=True)
class ExperimentConfig:
    """Explicit and reproducible synthetic experiment parameters."""

    n_customers: int = 20_000
    seed: int = 42
    observation_start: date = date(2025, 1, 1)
    observation_end: date = date(2026, 1, 1)

    def __post_init__(self) -> None:
        if type(self.n_customers) is not int or self.n_customers < 1:
            raise ValueError("n_customers must be a positive integer")
        if type(self.seed) is not int or not 0 <= self.seed < 2**32:
            raise ValueError("seed must be an integer in [0, 2**32)")
        if type(self.observation_start) is not date or type(self.observation_end) is not date:
            raise ValueError("observation boundaries must be calendar dates")
        if self.observation_end <= self.observation_start:
            raise ValueError("observation_end must follow observation_start")
