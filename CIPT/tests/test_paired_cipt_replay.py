import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from paired_cipt import check_generated, compare
from ciptlib.edits import script_text
from ciptlib.pairs import synthesize


def perfect(r):
    result = []
    for form in ("implicit","explicit","unconstrained"):
        for side in (("0",) if form=="unconstrained" else ("0","1")):
            target = "baseline" if form=="unconstrained" else ("a" if side=="0" else "b")
            text = script_text(r,target)
            script = json.loads(text)
            result.append(dict(id=r["id"],kind=r["kind"],reversal=r["reversal"],form=form,which=side,
                               accepted=True,success=True,script=script,workflow=r[target],
                               generated=[text],edit_cost=len(script)))
    return result


def test_verify_scripts_and_all_views():
    records = synthesize(6)["pairs"]
    rows = [row for r in records for row in perfect(r)]
    result = check_generated(records,rows)
    for r in result.values():
        assert r["unconstrained_preserved"] == r["implicit_minimum_reversal"] == 1
        assert r["unconstrained_overedit"] == 0
    with pytest.raises(ValueError,match="Incomplete"):
        check_generated(records,rows[:-1])
    with pytest.raises(ValueError,match="script mismatch"):
        check_generated(records,rows[:-1]+[dict(rows[-1],generated=["invalid"])])
    with pytest.raises(ValueError,match="script mismatch"):
        check_generated(records,rows[:-1]+[dict(rows[-1],edit_cost=1)])


def test_paired_readout_retains_compile_failures(tmp_path):
    records = synthesize(5)["pairs"]
    pairs = tmp_path/"pairs.jsonl"
    pairs.write_text("".join(json.dumps(r)+"\n" for r in records),encoding="utf8")
    folder = tmp_path/"seed0"/"eval"
    folder.mkdir(parents=True)
    fp = [{"name":pairs.name,"sha256":hashlib.sha256(pairs.read_bytes()).hexdigest()}]
    (folder.parent/"experiment.identity.json").write_text(json.dumps(dict(seed=0,data=fp)))
    r = records[0]
    for arm in ("planner_sft","cipt"):
        prefs = [dict(id=r["id"],kind=r["kind"],reversal=r["reversal"],form=form,both=True)
                 for form in ("explicit","implicit")]
        gen = perfect(r)
        if arm=="planner_sft":
            gen[-1] = dict(id=r["id"],kind=r["kind"],reversal=r["reversal"],form="unconstrained",
                           which="0",accepted=False,success=False,reason="compile_failure")
        for suffix,rows in (("",prefs),("_generated",gen)):
            value = dict(rows=rows,arm=arm,constraints="predicted",oracle_fallback=False)
            (folder/f"{arm}_predicted{suffix}.json").write_text(json.dumps(value))
    def read():
        return compare(tmp_path,[0],"cipt","planner_sft",draws=4,pairs=pairs)["metrics"]
    assert read()["unconstrained_preserved"]["delta"] == 1
    assert read()["implicit_minimum_reversal"]["delta"] == 0
    pairs.write_bytes(pairs.read_bytes()+b"\n")
    with pytest.raises(ValueError,match="fingerprint"):
        read()
