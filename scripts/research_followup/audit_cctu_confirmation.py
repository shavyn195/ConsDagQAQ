"""Verify frozen selection, source labels, inputs, remote outputs and DFS scores."""
import hashlib
import json
from pathlib import Path
import zipfile
from cctu_order_probe import read_rows,sha
from prepare_cctu_coverage_confirmation import confirmation_tasks
from audit_cctu_order_results import reachability

ROOT=Path(__file__).resolve().parents[2]
P=ROOT/'outputs/cctu_coverage_confirmation_20261128_v1'


def read(p):return json.loads(p.read_text(encoding='utf8'))


def main():
    assert reachability([['a','b'],['b','c']],['a','b','c'])=={('a','b'),('b','c'),('a','c')}
    m=read(P/'frozen_panel/manifest.json');deployment=read(P/'deployment.json')
    for name in ['panel','source_panel','labels']:assert sha(P/f'frozen_panel/{name}.jsonl')==m[name+'_sha256']
    source_panel=read_rows(P/'frozen_panel/source_panel.jsonl');labels={r['id']:r for r in read_rows(P/'frozen_panel/labels.jsonl')}
    tasks=read_rows(P/'frozen_panel/panel.jsonl');assert tasks==confirmation_tasks(source_panel)
    base=ROOT/'outputs/cctu_feasibility_20261128_v1';initial=read(base/'frozen_panel/manifest.json')
    parent_path=ROOT/'outputs/cctu_prospective_control_20261128_v1/frozen_panel/manifest.json'
    assert sha(parent_path)==m['parent_manifest_sha256'];parent=read(parent_path)
    data=base/'source/mirror_input_data.jsonl';archive=base/'source/github_main.zip'
    assert sha(data)==m['data_sha256'] and sha(archive)==m['archive_sha256']
    source={str(r['id']):r for r in read_rows(data)}
    strata={True:[],False:[]}
    for g in parent['remaining_reserved_groups']:
        r=source[min(initial['groups'][g],key=int)]
        strata[any(c[:2]==['Behavior','Sequential Dependencies'] for c in r['constraints_list'])].append(g)
    key=lambda g:hashlib.sha256(('cctu-block-confirm-20261128:'+g).encode()).digest()
    selected=sorted(strata[True],key=key)+sorted(strata[False],key=key)[:20]
    assert selected==m['selected_groups'] and len(strata[True])==8
    assert not set(m['selected_ids'])&set(read(ROOT/'outputs/cctu_coverage_diagnostic_20261128_v1/frozen_panel/manifest.json')['selected_ids'])
    with zipfile.ZipFile(archive) as z:
        for r in source_panel:
            original=source[r['id']]
            assert r['messages']==original['messages'] and r['tools']==json.loads(original['tools'])
            edges=[]
            for f in labels[r['id']]['files']:
                b=z.read(f['path']);assert hashlib.sha256(b).hexdigest()==f['sha256']
                for chain in json.loads(b)['order_constraints']:edges.extend([[a,b] for a,b in zip(chain,chain[1:])])
            assert reachability(edges,r['names'])==set(map(tuple,labels[r['id']]['edges']))
    with zipfile.ZipFile(P/'deployed_sources.zip') as z:
        for name,digest in deployment['files'].items():assert hashlib.sha256(z.read(name)).hexdigest()==digest
        assert hashlib.sha256(z.read('scripts/research_followup/cctu_coverage_diagnostic.py')).hexdigest()==m['selector_sha256']
    diagnostic=read(ROOT/'outputs/cctu_coverage_diagnostic_20261128_v1/deployment.json')
    assert m['selector_sha256']==diagnostic['files']['scripts/research_followup/cctu_coverage_diagnostic.py']
    assert sha(Path(__file__).with_name('prepare_cctu_coverage_confirmation.py'))==m['preparer_sha256']
    for name,digest in m['implementation_sha256'].items():assert deployment['files']['scripts/research_followup/'+name]==digest
    out=P/'run_results';done=read(out/'completion.json');preflight=read(out/'preflight.json')
    for name,digest in read(P/'receipt.json').items():assert sha(out/name)==digest
    assert done['status']=='complete' and sha(out/'calls.jsonl')==done['calls_sha256']
    assert preflight['source_sha256']==m['implementation_sha256']['cctu_order_probe.py']
    assert preflight['task_factory_source_sha256']==m['implementation_sha256']['cctu_frozen_tasks.py']
    assert preflight['manifest_sha256']==sha(P/'frozen_panel/manifest.json')
    reference=read(base/'run_results/preflight.json')
    for k in ['model_sha256','loader_sha256','decoding']:assert preflight[k]==reference[k]
    calls=read_rows(out/'calls.jsonl');assert len(calls)==len(tasks)==done['calls']==56
    assert all(all(c[k]==v for k,v in t.items()) for c,t in zip(calls,tasks))
    decisions=[];cost={}
    for c in calls:
        gold=set(map(tuple,labels[c['id']]['edges']))
        for parser in ['strict','first_json']:
            pred=set();error=None;tail=''
            try:
                if parser=='strict':value=json.loads(c['raw'])
                else:value,end=json.JSONDecoder().raw_decode(c['raw'].lstrip());tail=c['raw'].lstrip()[end:]
                if not isinstance(value,dict) or set(value)!={'edges'} or not isinstance(value['edges'],list):raise ValueError('bad schema')
                pred=reachability(value['edges'],c['names'])
                if c['cap_hit']:raise ValueError('output_cap')
            except (ValueError,KeyError,TypeError) as exc:error=str(exc)
            decisions.append(dict(id=c['id'],arm=c['arm'],parser=parser,order=bool(gold),exact=error is None and pred==gold,
                error=error,prediction=sorted(pred),extra=sorted(pred-gold),missing=sorted(gold-pred),trailing_text=tail))
        item=cost.setdefault(c['arm'],dict(calls=0,prompt_tokens=0,output_tokens=0,seconds=0,cap_hits=0))
        item['calls']+=1;item['cap_hits']+=c['cap_hit']
        for k in ['prompt_tokens','output_tokens','seconds']:item[k]+=c[k]
    summaries={}
    for arm in ['full','tool_blocks']:
        for parser in ['strict','first_json']:
            ds=[d for d in decisions if d['arm']==arm and d['parser']==parser]
            summaries[arm+'/'+parser]=dict(order_exact=sum(d['exact'] for d in ds if d['order']),order_total=sum(d['order'] for d in ds),
                none_exact=sum(d['exact'] for d in ds if not d['order']),none_total=sum(not d['order'] for d in ds),
                invalid=sum(d['error'] is not None for d in ds),none_valid_nonempty=sum(not d['order'] and d['error'] is None and bool(d['prediction']) for d in ds),
                mismatched_ids=[d['id'] for d in ds if not d['exact']])
    first={(d['id'],d['arm']):d for d in decisions if d['parser']=='first_json'}
    paired={key:[r['id'] for r in source_panel if (not first[r['id'],'full']['exact'] and first[r['id'],'tool_blocks']['exact'] if key=='wins' else first[r['id'],'full']['exact'] and not first[r['id'],'tool_blocks']['exact'])] for key in ['wins','losses']}
    a=summaries['full/first_json'];b=summaries['tool_blocks/first_json']
    result=dict(status='complete_replay_verified',summaries=summaries,paired=paired,cost=cost,elapsed_seconds=done['elapsed_seconds'],
        gate=dict(passed=b['order_exact']-a['order_exact']>=-1 and b['none_exact']-a['none_exact']>=4,order_exact_delta=b['order_exact']-a['order_exact'],none_correct_delta=b['none_exact']-a['none_exact']),
        remaining_reserved_groups=len(m['remaining_reserved_groups']),remaining_order_groups=0,audit_source_sha256=sha(Path(__file__)),
        caveats=['Same public synthetic benchmark; only 8 new eligible order cases','Original labels unchanged; source conflicts must be audited separately','Ordinary retrieval baseline, no novelty or end-to-end execution claim'])
    (P/'comparison_audit.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    (P/'comparison_decisions.json').write_text(json.dumps(decisions,indent=2),encoding='utf8')
    print(json.dumps(result,indent=2))

if __name__=='__main__':main()
