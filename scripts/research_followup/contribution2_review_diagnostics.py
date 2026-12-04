"""Post-freeze error strata and exact-clause damage accounting, CPU only."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
from common import read_rows, sha
from partial_contract import split_contract
from run_e1 import constraint_key, strict_parse


def diagnostics(panel, decisions):
    contexts={(p['row']['sample_id'],p['compiler_seed']):p for p in panel}
    baseline={(d['sample_id'],d['compiler_seed']):d for d in decisions if d['policy']=='unreviewed'}
    detail=[];strata=defaultdict(Counter)
    for d in decisions:
        item=contexts[(d['sample_id'],d['compiler_seed'])];row=item['row']
        before=strict_parse(item['compiler_raw']);after=d['applied_contract']
        view=split_contract(item['compiler_raw'],row['task'])
        error_kind=('mixed' if view['known'] else 'all_unresolved_clauses') if view['unknown'] else 'public_valid'
        if not view['envelope_valid']:error_kind='invalid_envelope'
        want=Counter(constraint_key(c) for c in row['gold']['constraints'])
        old=Counter(constraint_key(c) for c in before['constraints']) if before else Counter()
        new=Counter(constraint_key(c) for c in after['constraints']) if after else Counter()
        was=baseline[(d['sample_id'],d['compiler_seed'])]['outcome']
        record=dict(sample_id=d['sample_id'],compiler_seed=d['compiler_seed'],policy=d['policy'],
            split=d['split'],variant=row['variant'],error_kind=error_kind,triggered=d['triggered'],
            faithful=d['outcome']['faithful_success'],safe=d['outcome']['safe_success'],
            lost_previously_matched_gold_clauses=sum(((old & want)-(new & want)).values()),
            missing_gold_clauses=sum((want-new).values()),extra_clauses=sum((new-want).values()),
            publicly_valid_clauses_not_retained=sum((Counter(constraint_key(c['raw']) for c in view['known'])-new).values()),
            raw_publicly_valid_clauses_not_retained=sum((Counter(json.dumps(c['raw'],sort_keys=True) for c in view['known'])-Counter(json.dumps(c,sort_keys=True) for c in after['constraints'])).values()) if after else len(view['known']),
            harmed=bool(was['faithful_success'] and not d['outcome']['faithful_success']),
            helped=bool(not was['faithful_success'] and d['outcome']['faithful_success']),
            none_false_alarm=bool(row['variant']=='none' and after and after['constraints']),
            invalid_output=after is None,
            publicly_unusable=bool(after is None or split_contract(json.dumps(after),row['task'])['unknown']))
        detail.append(record)
        for cohort in ('all',error_kind,'triggered' if d['triggered'] else 'untriggered',row['variant'],d['split']):
            c=strata[d['policy']+'/'+cohort];c['n']+=1
            for k,v in record.items():
                if isinstance(v,(int,bool)) and k!='compiler_seed':c[k]+=v
    return dict(strata=dict(strata),detail=detail,
        definitions=dict(lost_previously_matched_gold_clauses='multiset losses in exact type/state/severity/scope/params gold matches; evidence text excluded',
            publicly_valid_clauses_not_retained='exact compiler-key multiset losses, including deletion; not a semantic certificate',
            harmed='original faithful true -> after faithful false; regardless of edit count'))


if __name__=='__main__':
    root=Path(__file__).resolve().parents[2]
    local=root/'outputs/contribution2_binding_review_20261127_v1'
    assert json.loads((local/'readout_audit.json').read_text())['status']=='complete_replay_verified'
    data=diagnostics(read_rows(local/'panel.jsonl'),read_rows(local/'results/decisions.jsonl'))
    data['source_sha256']={n:sha(local/n) for n in ('panel.jsonl','results/decisions.jsonl','readout_audit.json')}
    (local/'error_diagnostics.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(data['strata'],ensure_ascii=False))
