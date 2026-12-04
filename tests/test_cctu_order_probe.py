"""Hand-constructed relation cases; no fitted expected values."""
import importlib.util
from pathlib import Path
import pytest
import json

spec=importlib.util.spec_from_file_location('probe',Path(__file__).parents[1]/'scripts/research_followup/cctu_order_probe.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

def test_transitive_equivalence():
    # A before B and B before C entails A before C by transitivity.
    assert m.closure([['a','b'],['b','c']],['a','b','c'])==[('a','b'),('a','c'),('b','c')]
    assert m.closure([['a','b'],['a','c'],['b','c']],['a','b','c'])==m.closure([['a','b'],['b','c']],['a','b','c'])

@pytest.mark.parametrize('edges',[[['a','a']],[['a','z']],[['a','b'],['b','a']]])
def test_invalid_edges(edges):
    with pytest.raises(ValueError):m.closure(edges,['a','b'])

def test_strict_output_and_empty():
    assert m.parse_prediction('{"edges":[]}', ['a'])==[]
    with pytest.raises(ValueError):m.parse_prediction('```json\n{"edges":[]}\n```',['a'])
    with pytest.raises(ValueError):m.parse_prediction('{"edges":[],"extra":1}',['a'])

def test_lexical_direction_and_no_mention_inference():
    # Explicit after reverses the mentioned order; unconnected mentions assert none.
    assert m.lexical('`b` must be called after `a`',['a','b'])==[('a','b')]
    assert m.lexical('Tools: `a`, `b`',['a','b'])==[]

def test_task_json_roundtrip():
    # Logging JSON changes tuples to lists; audit inputs must survive roundtrip.
    task=m.tasks_for([dict(id='test',names=['a','b'],tools=[],messages=[{'role':'user','content':'`a` before `b`'}],clauses=['`a` before `b`'])])
    assert json.loads(json.dumps(task))==task

def test_evidence_retrieval_has_no_annotation_input():
    # A declared order passes; two unconnected mentions do not. Gold is absent.
    row=dict(id='test',names=['a','b'],tools=[],messages=[{'role':'user','content':'a before b\na and b\n'}])
    t=m.evidence_tasks([row])[0]
    assert t['selected_lines']==[dict(message_index=0,line_index=0,text='a before b')]
    row['clauses']=['b before a']
    assert m.evidence_tasks([row])[0]==t
