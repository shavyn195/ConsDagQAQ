"""Guards for frozen holdout membership and safe auxiliary-cache reuse."""
import copy
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts/research_followup'))
from contribution1_fair_controls import reusable, validate_panel
from common import read_rows,sha


def test_capped_text_is_never_reused():
    messages=[{'role':'user','content':'Analyze the task.'}]
    assert reusable(dict(messages=messages,cap_hit=False),messages)
    assert not reusable(dict(messages=messages,cap_hit=True),messages)
    assert not reusable(None,messages)


def test_prompt_change_rejects_cache():
    try:reusable(dict(messages=[],cap_hit=False),[{'role':'user','content':'different'}])
    except ValueError:pass
    else:raise AssertionError('Changed prompt must not reuse old inference')


def test_panel_hash_and_full_siblings():
    cfg=json.loads((ROOT/'configs/contribution1_fair_controls_20261126.json').read_text())
    mf=ROOT/cfg['independent_manifest'];pf=ROOT/cfg['independent_panel']
    assert sha(mf)==cfg['independent_manifest_sha256'] and sha(pf)==cfg['independent_panel_sha256']
    rows=read_rows(pf);manifest=json.loads(mf.read_text())
    validate_panel(rows,manifest,[],[])


def test_panel_leakage_rejected():
    cfg=json.loads((ROOT/'configs/contribution1_fair_controls_20261126.json').read_text())
    rows=read_rows(ROOT/cfg['independent_panel']);manifest=json.loads((ROOT/cfg['independent_manifest']).read_text())
    try:validate_panel(rows,manifest,[rows[0]],[])
    except AssertionError:pass
    else:raise AssertionError('Exposed evaluation group must be rejected')
