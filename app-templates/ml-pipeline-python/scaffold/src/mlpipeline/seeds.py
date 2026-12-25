"""The one place randomness is seeded. Estimators also get ``random_state=seed`` (stages/train.py)."""

from __future__ import annotations

import random

import numpy as np


def fix(seed: int) -> np.random.Generator:
    """Seed Python's and NumPy's global generators (for any library that reads them) and return a generator of
    the same seed for code of our own."""
    random.seed(seed)
    np.random.seed(seed)
    return np.random.default_rng(seed)
