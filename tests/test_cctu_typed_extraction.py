import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parents[1]/'scripts/research_followup'))
from cctu_typed_extraction import typed_tasks,COMMON


def test_same_source_and_equal_total_generation_ceiling():
    row=dict(id='analytic',names=['a','b'],tools=[dict(name='a'),dict(name='b')],messages=[dict(role='system',content='a before b\n\na and b run together.')])
    tasks=typed_tasks([row]);lookup={t['arm']:t for t in tasks}
    # Protocol equality: three 256-token ceilings sum to one 768-token ceiling.
    assert sum(t['max_new_tokens'] for t in tasks if t['arm']!='joint')==lookup['joint']['max_new_tokens']==768
    assert len({t['messages'][1]['content'] for t in tasks})==1
    assert all(t['messages'][0]['content'].startswith(COMMON) for t in tasks)
    row['clauses']=['b before a'];row['gold']={'max_calls':{'a':5}}
    assert tasks==typed_tasks([row])
