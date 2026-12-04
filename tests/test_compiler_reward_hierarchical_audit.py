"""Statistical checks for the paired hierarchical-reward replay audit."""
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/research_followup"))

from audit_compiler_reward_hierarchical_early128_v1 import paired_bootstrap_ci


def test_paired_bootstrap_is_zero_for_identical_group_outcomes():
    # Identical arms must yield an exactly zero paired effect under every
    # resample; independent resampling would incorrectly create uncertainty.
    counts = np.array([[2, 1, 3], [4, 2, 1], [1, 3, 2], [3, 1, 2]])
    assert paired_bootstrap_ci(counts, counts, repetitions=1000) == [0.0, 0.0]


def test_paired_bootstrap_is_deterministic():
    separate = np.array([[2, 1, 3], [4, 2, 1], [1, 3, 2], [3, 1, 2]])
    hierarchical = np.array([[3, 1, 2], [4, 2, 1], [2, 2, 2], [4, 1, 1]])
    assert paired_bootstrap_ci(separate, hierarchical, repetitions=1000) == \
        paired_bootstrap_ci(separate, hierarchical, repetitions=1000)
