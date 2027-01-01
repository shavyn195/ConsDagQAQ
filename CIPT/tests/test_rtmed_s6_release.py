from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from freeze_rtmed_s6 import select
import train_s6_5090 as job


def test_selection_uses_source_order_not_loss_or_domain_scores():
    rows = [({"id":str(i),"domain":"retail" if i%2 else "travel"},i) for i in range(1058)]
    rows.extend(({"id":str(i),"domain":"travel"},i) for i in range(1058,1117))
    selected,reserve = select(rows)
    assert len(selected)==1050
    assert reserve == [str(i) for i in range(925,1058,2)]
    assert [i for p,i in selected] == [i for p,i in rows if p["id"] not in reserve]
    assert all(p["id"]==str(i) for p,i in selected)


def test_shared_arms_and_separate_probe():
    matrix = job.matrix
    cfg = matrix.load_device_config(matrix.CFG)
    assert cfg.get("budget.cm_pairs")==1600
    cfg.raw["budget"]["cm_pairs"]=1050
    jobs = matrix.build(cfg,["cmdpo"],[0,1,2],"tokenizer",job.DATA)
    assert len(jobs)==27
    for seed in (0,1,2):
        commands = [cmd for _,i,_,cmd in jobs if i==seed]
        assert len(commands)==9
        for cmd in commands:
            assert cmd[cmd.index("--data")+1]==str(job.DATA)
            assert cmd[cmd.index("--run-root")+1]==f"runs/rtx5090_v1/main/rtmed/seed{seed}"
            assert "--steps" not in cmd
    probe = matrix.build(cfg,["cmdpo"],[0],"tokenizer",job.DATA,probe=True)
    assert len(probe)==2
    assert all(cmd[cmd.index("--steps")+1]=="2" for _,_,_,cmd in probe)


def test_refuse_altered_manifest(monkeypatch,tmp_path):
    monkeypatch.setattr(job,"DATA",tmp_path)
    monkeypatch.chdir(tmp_path)
    (tmp_path/"manifest.json").write_text("{}",encoding="utf8")
    with pytest.raises(ValueError,match="Changed release"):
        job.guard()
    (tmp_path/"PAUSE").touch()
    with pytest.raises(ValueError,match="Paused"):
        job.guard()
