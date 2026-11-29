"""CPU replay of conditional outputs/credit and training-only field diagnostics."""
from collections import Counter, defaultdict
import json
import sys
from pathlib import Path
from common import sha, read_rows
from audit_compiler_reward import record, summarize
from compiler_reward_components import parse_plan, outcome_vector, reward_value, evaluate_plan
from compiler_conditional_advantage import assign_conditional
from reward_separation_objective import scale_batch
from run_e1 import constraint_key, core_key

ROOT = Path(__file__).resolve().parents[2]
LOCAL = ROOT/'outputs/compiler_reward_evidence_20261129_v1'


def strict_f1(row, parsed):
    if parsed is None:
        return 0.
    pred = Counter(constraint_key(c) for c in parsed['constraints'])
    gold = Counter(constraint_key(c) for c in row['gold']['constraints'])
    d = sum(pred.values()) + sum(gold.values())
    return 2*sum((pred & gold).values())/d if d else 1.


def main():
    if sys.version_info[:3] != (3,10,19):
        raise RuntimeError('Exact floating-point replay requires the registered Python 3.10.19; use .venv-consdag-4060-py310/Scripts/python.exe')
    manifest = json.loads((LOCAL/'manifest.json').read_text())
    for label, files in manifest.items():
        for name, value in files.items():
            assert sha(LOCAL/label/name) == value['sha256'], (label, name)
    folder = LOCAL/'conditional'
    reg = json.loads((folder/'registration.json').read_text())
    for name, digest in reg['additions_sha256'].items():
        assert sha(ROOT/name) == digest, name
    parent_reg = json.loads((LOCAL/'factorial/registration.json').read_text())
    for name, digest in parent_reg['source_sha256'].items():
        assert sha(ROOT/name) == digest, name
    rows = {r['sample_id']:r for p in (folder/'panel').glob('*.jsonl') for r in read_rows(p)}
    calls = read_rows(folder/'results/calls.jsonl')
    assert len(calls) == 648
    assert sha(folder/'results/calls.jsonl') == json.loads((folder/'results/completion.json').read_text())['calls_sha256']
    records = defaultdict(list)
    for item in calls:
        row = rows[item['sample_id']]
        assert parse_plan(item['raw']) == item['parsed']
        assert outcome_vector(row,item['parsed']) == item['signal']
        rebuilt = record(row,item['raw'])
        assert rebuilt['outcome'] == item['outcome']
        records[item['arm']].append(rebuilt)
    audit = json.loads((folder/'audit.json').read_text())
    summaries = {}
    for arm, items in records.items():
        assert len(items) == len({r['sample_id'] for r in items}) == 216
        summaries[arm] = summarize(items)
        assert summaries[arm] == audit['summaries'][arm]
    oldcalls = read_rows(LOCAL/'factorial/results/calls.jsonl')
    assert {r['sample_id']:r['raw'] for r in calls if r['arm']=='sft'} == {r['sample_id']:r['raw'] for r in oldcalls if r['arm']=='sft'}
    first = read_rows(LOCAL/'factorial/results/separate_plain/rollouts.jsonl')[:32]
    fields = ['sample_id','draw','raw','prefix','completion','signal']
    training = {}
    for arm in ['conditional_plain','conditional_whiten']:
        path = folder/'results'/arm
        rollouts = read_rows(path/'rollouts.jsonl')
        assert len(rollouts) == 384
        assert [{k:r[k] for k in fields} for r in rollouts[:32]] == [{k:r[k] for k in fields} for r in first]
        batches = defaultdict(list)
        for item in rollouts:
            row = rows[item['sample_id']]
            assert parse_plan(item['raw']) == item['plan']
            assert outcome_vector(row,item['plan']) == item['signal']
            assert reward_value(row,item['plan'],'compiler_function_semantics') == item['reward']
            assert evaluate_plan(row,item['plan']) == item['outcome']
            batches[item['batch']].append(item)
        for batch in batches.values():
            groups = defaultdict(list)
            for item in batch:
                groups[item['sample_id']].append(item)
            rebuilt = []
            for group in groups.values():
                assert len(group) == 4
                fresh = assign_conditional(group,[],n_constraints=1,mode='sequence')
                for old,new in zip(group,fresh):
                    assert all(old[k] == v for k,v in new.items())
                    rebuilt.append(dict(old,**new))
            scale_batch(rebuilt,epsilon=1e-4,enabled=arm.endswith('_whiten'))
            assert all(a['advantage']==b['advantage'] and a['token_advantage_vector']==b['token_advantage_vector'] for a,b in zip(batch,rebuilt))
        summary = json.loads((path/'training.json').read_text())
        assert summary['steps'] == len(read_rows(path/'train_steps.jsonl')) == 24
        assert summary['reference_unchanged'] and summary['status']=='complete'
        training[arm] = summary
    # Training rollouts only: diagnose missing target fields before proposing a reward change.
    diagnostic = {}
    for label in ['factorial','semantic','conditional']:
        for path in sorted((LOCAL/label/'results').glob('*/rollouts.jsonl')):
            items = read_rows(path); groups = defaultdict(list); counts = Counter()
            mismatches = Counter()
            for item in items:
                row=rows[item['sample_id']]; parsed=item['plan']
                c=item['signal']['semantic']; s=strict_f1(row,parsed)
                counts['rollouts']+=1
                counts['core_strict_different']+=abs(c-s)>1e-12
                counts['core_perfect_strict_imperfect']+=c==1. and s<1.
                groups[item['sample_id']].append((c,s))
                if parsed is not None:
                    for p in parsed['constraints']:
                        matches=[g for g in row['gold']['constraints'] if core_key(g)==core_key(p)]
                        if len(matches)==1:
                            g=matches[0]
                            for k in ['state','severity','scope']:
                                # For scope use the established order-invariant canonical key.
                                idx={'state':1,'severity':2,'scope':3}[k]
                                mismatches[k]+=constraint_key(p)[idx]!=constraint_key(g)[idx]
            counts['groups']=len(groups)
            counts['core_constant_strict_variable_groups']=sum(len({c for c,s in g})==1 and len({s for c,s in g})>1 for g in groups.values())
            counts['strict_variable_groups']=sum(len({s for c,s in g})>1 for g in groups.values())
            diagnostic[label+'/'+path.parent.name]=dict(counts=counts,core_matched_field_mismatches=mismatches)
    result=dict(status='PASS',python=sys.version.split()[0],eval_calls=648,rollouts_replayed=768,sft_exact_calibration=True,
                first_batch_equal=True,summaries=summaries,training=training,training_field_diagnostic=diagnostic)
    (LOCAL/'conditional_local_replay.json').write_text(json.dumps(result,indent=2))
    print(json.dumps({k:v for k,v in result.items() if k not in ['training','summaries']},indent=2))


if __name__=='__main__':main()
