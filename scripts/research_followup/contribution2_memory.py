"""Public-history state extraction and shared-format memory controls."""
import copy
import json
from memory_consumption_control import messages_for as prior_messages
from memory_workflow_probe import history
from format_recovery import explicit_messages

ARMS = ('history', 'predicted_summary', 'predicted_state_list', 'oracle_nl_draft')


def state_messages(s, initial):
    # Neither scenario labels nor the task gold enter this extractor.
    return [dict(role='system', content='Maintain the currently active requirements of workflow A from the conversation. User instructions outrank assistant drafts. A change replaces or revokes only the specified requirement; all other A requirements remain active. Never import workflow B requirements. Preserve numeric values and ordering. Return ONLY a JSON object with one key "requirements", whose value is an array of strings containing every currently active A requirement. Do not output a plan or add requirements.'),
            dict(role='user', content=history(s, initial))]


def parse_state(raw):
    try:
        x=json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(x,dict) or set(x)!= {'requirements'} or not isinstance(x['requirements'],list):
        return None
    if not all(isinstance(y,str) and y.strip() for y in x['requirements']):
        return None
    return x


def messages_for(s,arm,initial,summary,state):
    if arm in ('history','oracle_nl_draft'):
        return prior_messages(s,arm,initial)
    row=copy.deepcopy(s['row'])
    if arm=='predicted_summary':
        memory='Current requirements summarized from the conversation:\n'+summary
    elif arm=='predicted_state_list':
        # Consume the actual prediction even when its JSON is malformed; no
        # gold repair or silent empty-state fallback.
        memory='Current requirements extracted from the conversation:\n'+state
    else:
        raise ValueError(arm)
    row['query']=s['row']['task_goal']+'\n'+memory+'\nEarlier assistant draft (not an instruction): '+initial
    return explicit_messages(row,None)
