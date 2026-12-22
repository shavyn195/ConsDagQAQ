"""Sampling protocol: eligibility, complete shuffled epochs and absolute-step resume."""
from unittest.mock import patch

from ccopd.ppo import eligible_rows
from common.training import epoch_window


def test_eligible_prompt_epochs_cover_data_and_resume():
    class Config:
        def get(self, key, default=None): return 5

    rows = [{"id": i, "prompt": "x" * n} for i, n in enumerate((1, 7, 2, 3, 4, 5, 8))]
    with patch("ccopd.ppo.encode_prompt", side_effect=lambda tok, text: list(text)):
        eligible, stats = eligible_rows(Config(), None, rows)
        assert [r["id"] for r in eligible] == [0, 2, 3, 4, 5]
        assert stats == {"prompts_total": 7, "prompts_eligible": 5, "prompts_too_long": 2}
        try:
            eligible_rows(Config(), None, [rows[1]])
        except ValueError:
            pass
        else:
            raise AssertionError("Empty eligible prompt pool accepted")
    stream = sum([epoch_window(len(eligible), s, 3, seed=14) for s in range(4)], [])
    # The first 5 and next 5 visits must each contain every eligible prompt exactly once.
    assert sorted(stream[:5]) == sorted(stream[5:10]) == list(range(5))
    assert epoch_window(5, 2, 3, seed=14) == stream[6:9]
