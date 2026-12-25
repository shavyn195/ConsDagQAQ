import json
import random
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from cmdpo import schema, synthesis
from cmdpo.rtmed import one_item, propose


def test_one_item():
    a = [1, 2, 3]
    for b in ([1, 2], [2, 3], [1, 3], [1, 4, 3], [1, 2, 3, 3]):
        assert one_item(a, b) and one_item(b, a)
    for b in (a, [1], [2, 1, 3], [3, 4], [1, 4, 5, 3]):
        assert not one_item(a, b)


def test_strict_rejects_omitted_travel_times():
    pair = synthesis.make_pair(synthesis.build_instance(0), random.Random(0))
    plan, _ = schema.parse_plan(pair["chosen"]["text"])
    for item in plan.items:
        item.start_time = item.end_time = None
    for strict, expected in [(True, "editor_robustness"), (False, "accepted")]:
        with patch("common.tongyi_judge.cached_complete", side_effect=[
                "A getaway.", pair["rejected"]["text"], "<rationale>Fix.</rationale>" + plan.render()]):
            assert propose("travel", 0, SimpleNamespace(model="mock"),
                           strict_travel=strict)["status"] == expected


def test_protocol_isolation_and_matched_control(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    from run_reproduction import rtmed_protocol
    from verify_local import commands
    names = set()
    for gen in ("original", "rtmed_strict_v13", "rtmed_one_v13"):
        (tmp_path/"manifest.json").write_text(json.dumps(dict(mode="minimal", generation=gen)))
        names.update(rtmed_protocol(tmp_path, paired) for paired in (True, False))
    assert len(names) == 6
    jobs = dict(commands(["cipt_tuned"], 0))
    assert jobs["cipt_cipt"] == jobs["cipt_noflip"][:-3]
    assert jobs["cipt_noflip"][-3:] == ["--no-flip", "--label", "cipt_noflip"]
    assert "--preference-lr" not in dict(commands(["cipt_release"], 0))["cipt_cipt"]
