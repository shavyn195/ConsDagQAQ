from pathlib import Path
import sys
from collections import Counter
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from cm_s13 import views, schedule, format_stats, DIRECT, CHECK
from common.training import epoch_slice


def sample(i):
    plan = '<plan>{"items":[{}]}</plan>'
    return dict(
        id=i,
        system_prompt="schema\n" + DIRECT,
        query="go",
        target=plan,
        target_with_trace="<think>Database cost $2.</think>\n" + plan,
    )


def test_mode_alignment():
    raw = sample(0)
    direct, check = views(raw)
    assert direct["system_prompt"] == raw["system_prompt"]
    assert direct["target_with_trace"] == raw["target"]
    assert check["system_prompt"] == "schema\n" + CHECK
    assert check["target_with_trace"] == "Checks: Database cost $2.\n" + raw["target"]
    assert raw == sample(0)


@pytest.mark.parametrize(
    "bad", ["<think>x</think>\n", "<think><tool_call></think>\n", ""]
)
def test_bad_label_rejected(bad):
    raw = sample(0)
    raw["target_with_trace"] = bad + (raw["target"] if "x" not in bad else "other")
    with pytest.raises(ValueError):
        views(raw)


def test_epoch_coverage():
    n = 1600
    data = schedule([sample(i) for i in range(n)])
    stream = [data[i] for i in epoch_slice(n * 3, 0, n * 3)]
    assert [r["id"] for r in stream] == epoch_slice(n, 0, n * 3)
    assert Counter((r["id"], r["mode"]) for r in stream) == Counter(
        {(i, k): v for i in range(n) for k, v in (("direct", 1), ("check", 2))}
    )


def test_not_crediting_trace_or_tools_as_direct():
    block = sample(0)["target"]
    raw = [block, "Checks: x\n" + block, "</tool_call>" + block, "missing"]
    assert format_stats(
        [dict(response=t, decoded=(i < 3)) for i, t in enumerate(raw)]
    ) == dict(n=4, direct=1, decoded=3, tool=1)
