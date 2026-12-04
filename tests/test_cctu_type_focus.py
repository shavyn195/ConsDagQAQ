import sys
from pathlib import Path
from copy import deepcopy
sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts/research_followup'))
from cctu_type_focus import focused_tasks, DEFINITIONS, HEADER
from cctu_typed_extraction import typed_tasks


def test_only_irrelevant_definition_deletions():
    row = dict(id='analytic', names=['a', 'b'], tools=[dict(name='a'), dict(name='b')], messages=[dict(role='system', content='a before b')])
    old = typed_tasks([row])
    saved = deepcopy(old)
    new = focused_tasks(old)
    # Experimental invariant: three unchanged 256 ceilings, unchanged evidence and suffix.
    assert old == saved and len(new) == 3
    for task in new:
        parent = next(t for t in old if t['arm'] == task['arm'])
        assert task['messages'][1] == parent['messages'][1]
        assert {k: v for k, v in task.items() if k != 'messages'} == {k: v for k, v in parent.items() if k != 'messages'}
        text = task['messages'][0]['content']
        assert HEADER not in text
        assert text.split('\n')[-1] == parent['messages'][0]['content'].split('\n')[-1]
        for arm, sentences in DEFINITIONS.items():
            assert all((sentence in text) == (arm == task['arm']) for sentence in sentences)
        assert task['max_new_tokens'] == 256
