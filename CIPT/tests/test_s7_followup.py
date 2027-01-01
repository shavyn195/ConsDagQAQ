from pathlib import Path
import sys
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import s7_followup as f
import s7_supervision as sup


def trip(day,last):
    return dict(domain="travel",id="t",profile=dict(start_date=day,end_date=last,days=3),
                query="Plan a long weekend break.",system_prompt="fixed")


def test_calendar_only_changes_contradictory_phrase():
    a=trip("2027-09-08","2027-09-10")
    b=trip("2027-09-09","2027-09-11")
    assert f.corrected(a)==dict(a,query="Plan a three-day break.")
    assert f.corrected(b)==b
    assert f.corrected(f.corrected(a))==f.corrected(a)
    with pytest.raises(ValueError):
        f.corrected(trip("2027-09-08","2027-09-12"))


def test_outputs_never_receive_a_missing_closing_tag():
    a=trip("2027-09-08","2027-09-10")
    data=[dict(id="t",output='{"items":[]}',finish="length")]
    result=f.score({"prefill":[a]},{"prefill":data})["prefill"]
    assert result["parse_failure"]==result["length_stops"]==1 and result["pr"]==0
    with pytest.raises(ValueError):
        f.score({"free":[a]},{"free":[dict(data[0],id="wrong")]})


def test_wait_for_complete_primary(tmp_path,monkeypatch):
    monkeypatch.setattr(f,"LOG",tmp_path)
    assert not f.primary_ready()
    (tmp_path/"run.rc").write_text("1")
    with pytest.raises(ValueError,match="failed"):
        f.primary_ready()
    (tmp_path/"run.rc").write_text("0")
    (tmp_path/"frozen").mkdir()
    f.write(tmp_path/"frozen/experiment.identity.json",dict(manifest=f.MANIFEST,plan=[]))
    with pytest.raises(ValueError,match="Wrong frozen"):
        f.primary_ready()


def test_wrapper_not_equal_to_parse_failure():
    rows=[dict(domain="retail",response=r) for r in (
        "</tool_call>text<plan>{}</plan>", "<tool_call>{}", "<think>trace</think><plan>{}</plan>")]
    r=sup.wrappers(rows)["retail"]
    assert r["starts_tool"]==2 and r["starts_think"]==1 and r["tool_without_plan"]==1


def test_training_boundaries():
    import torch
    class Mock:
        pad_token_id=0
        eos_token_id=3
        @staticmethod
        def decode(ids,**kwargs):
            return "<plan>x</plan>" if ids==[2] else "wrong"
    batch=dict(input_ids=torch.tensor([[1,2,3,0]]),labels=torch.tensor([[-100,2,3,-100]]),
               response_mask=torch.tensor([[0,1,1,0]]),attention_mask=torch.tensor([[1,1,1,0]]))
    assert sup.check_batch(Mock,batch,0,"<plan>x</plan>",[1])==3
    batch["labels"][0,1]=-100
    with pytest.raises(ValueError,match="Supervised"):
        sup.check_batch(Mock,batch,0,"<plan>x</plan>",[1])
