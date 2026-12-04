"""Analytical invariants for source retention and reversible identifier mapping."""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).parents[1]/'scripts/research_followup'))
from cctu_coverage_diagnostic import selected_blocks, diagnostic_tasks, aliases, replace_names


def row():
    return dict(id='analytic',names=['alpha','alphabet','beta'],tools=[dict(name=n,description='Use alpha, not alphabetx.') for n in ['alpha','alphabet','beta']],
        messages=[dict(role='system',content='Generic prose.\n\nalpha must be first.\nbeta must follow it.\n\nNo names here.\n\nUse alphabet concurrently with beta.')])


def test_paragraphs_retain_single_name_and_adjacent_reference():
    # Blank-line boundaries imply exactly two retained paragraphs; no keyword gate.
    blocks=selected_blocks(row())
    assert [b['text'] for b in blocks]==['alpha must be first.\nbeta must follow it.','Use alphabet concurrently with beta.']


def test_alias_roundtrip_and_boundaries():
    r=row();mapping=aliases(r);original=json.dumps(r['messages'])
    assert replace_names(replace_names(original,mapping),{v:k for k,v in mapping.items()})==original
    assert replace_names('alphabetx alpha',mapping)=='alphabetx '+mapping['alpha']
    assert len(set(mapping.values()))==len(mapping)


def test_labels_cannot_change_inputs_and_log_roundtrip():
    r=row();before=diagnostic_tasks([r]);r['clauses']=['beta before alpha'];r['gold']=[['beta','alpha']]
    assert before==diagnostic_tasks([r])
    assert json.loads(json.dumps(before))==before
    tasks={t['arm']:t for t in before};mapping=tasks['tool_blocks_opaque']['alias_to_original']
    assert replace_names(tasks['tool_blocks_opaque']['messages'][1]['content'],mapping)==tasks['tool_blocks']['messages'][1]['content']
