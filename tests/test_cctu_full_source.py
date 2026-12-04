import sys
from pathlib import Path
from copy import deepcopy
import json
sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts/research_followup'))
from cctu_typed_extraction import typed_tasks
from cctu_full_source import full_tasks


def test_global_constraint_retained_and_instruction_unchanged():
    row = dict(id='analytic', names=['a'], tools=[dict(name='a')], messages=[dict(role='system', content='Each tool may be used at most once.\n\nDo not fabricate data.'), dict(role='user', content='Please investigate.')])
    parents = typed_tasks([row]); saved = deepcopy(parents)
    old = next(t for t in parents if t['arm'] == 'joint')
    assert old['selected_blocks'] == []
    new = full_tasks(parents, [row])[0]
    assert parents == saved
    assert new['messages'][0] == old['messages'][0] and new['max_new_tokens'] == 768
    material, catalog = new['messages'][1]['content'].split('\nTool catalog:\n')
    assert json.loads(material.removeprefix('Quoted task material:\n')) == '\n\n'.join(m['content'] for m in row['messages'])
    assert json.loads(catalog) == row['tools']
