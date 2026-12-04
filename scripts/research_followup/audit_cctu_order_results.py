"""Independent DFS closure replay of saved CCTU predictions, on CPU only."""
import hashlib
import json
from pathlib import Path
import zipfile
import argparse
import ast
from cctu_order_probe import tasks_for, evidence_tasks, paired_tasks

ROOT=Path(__file__).resolve().parents[2]
BASE=ROOT/'outputs/cctu_feasibility_20261128_v1'
EVIDENCE=ROOT/'outputs/cctu_evidence_control_20261128_v1'

def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p):return json.loads(p.read_text(encoding='utf8'))
def rows(p):return [json.loads(l) for l in p.read_text(encoding='utf8').splitlines()]

def reachability(edges,names):
    adjacency={n:set() for n in names}
    for edge in edges:
        if not isinstance(edge,list) or len(edge)!=2 or any(n not in adjacency for n in edge):raise ValueError('invalid edge')
        adjacency[edge[0]].add(edge[1])
    found=set()
    for start in names:
        todo=list(adjacency[start]);visited=set()
        while todo:
            nxt=todo.pop()
            if nxt==start:raise ValueError('cycle')
            if nxt in visited:continue
            visited.add(nxt);found.add((start,nxt));todo.extend(adjacency[nxt])
    return found

def main(prospective=False):
    # Analytically known two-edge chain checks the independent implementation.
    assert reachability([['a','b'],['b','c']],['a','b','c'])=={('a','b'),('a','c'),('b','c')}
    target=ROOT/'outputs/cctu_prospective_control_20261128_v1' if prospective else EVIDENCE
    panel_dir=(target if prospective else BASE)/'frozen_panel'
    panel=rows(panel_dir/'panel.jsonl');labels={r['id']:r for r in rows(panel_dir/'labels.jsonl')}
    manifest=read(panel_dir/'manifest.json')
    assert digest(panel_dir/'panel.jsonl')==manifest['panel_sha256'] and digest(panel_dir/'labels.jsonl')==manifest['labels_sha256']
    if prospective:
        previous=read(BASE/'frozen_panel/manifest.json')
        assert set(manifest['selected_groups'])<=set(previous['reserved_groups'])
        assert not set(manifest['selected_ids'])&set(previous['selected_ids'])
        # Verify retrieval function and instruction really froze before new cases.
        def frozen_parts(root):
            with zipfile.ZipFile(root/'deployed_sources.zip') as z:
                source=z.read('scripts/research_followup/cctu_order_probe.py').decode()
            tree=ast.parse(source)
            return [ast.dump(n,include_attributes=False) for n in tree.body if
                isinstance(n,ast.FunctionDef) and n.name=='evidence_tasks' or
                isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='INSTRUCTION' for t in n.targets)]
        assert frozen_parts(target)==frozen_parts(EVIDENCE)
    source={str(r['id']):r for r in rows(BASE/'source/mirror_input_data.jsonl')}
    with zipfile.ZipFile(BASE/'source/github_main.zip') as z:
        for r in panel:
            pairs=[]
            for item in labels[r['id']]['files']:
                b=z.read(item['path']);assert hashlib.sha256(b).hexdigest()==item['sha256']
                for chain in json.loads(b)['order_constraints']:
                    pairs.extend([[a,b] for a,b in zip(chain,chain[1:])])
            assert reachability(pairs,r['names'])==set(map(tuple,labels[r['id']]['edges']))
            assert source[r['id']]['messages']==r['messages'] and json.loads(source[r['id']]['tools'])==r['tools']
    decisions=[];cost={};preflights=[]
    experiments=[(target,paired_tasks(panel))] if prospective else [(BASE,tasks_for(panel)),(EVIDENCE,evidence_tasks(panel))]
    for root,expected in experiments:
        out=root/'run_results';done=read(out/'completion.json');receipt=read(root/'receipt.json');deployment=read(root/'deployment.json')
        for name,sha in receipt.items():assert digest(out/name)==sha,name
        assert done['status']=='complete' and digest(out/'calls.jsonl')==done['calls_sha256']
        preflight=read(out/'preflight.json');preflights.append(preflight)
        assert preflight['source_sha256']==deployment['files']['scripts/research_followup/cctu_order_probe.py']
        calls=rows(out/'calls.jsonl');assert len(calls)==len(expected)==done['calls']
        for c,t in zip(calls,expected):
            assert all(c[k]==v for k,v in t.items()),(c['id'],c['arm'],'input mismatch')
            gold=set(map(tuple,labels[c['id']]['edges']))
            for parser in ['strict','first_json']:
                error=None;pred=set();tail=''
                try:
                    if parser=='strict':value=json.loads(c['raw'])
                    else:value,end=json.JSONDecoder().raw_decode(c['raw'].lstrip());tail=c['raw'].lstrip()[end:]
                    if not isinstance(value,dict) or set(value)!={'edges'}:raise ValueError('bad schema')
                    pred=reachability(value['edges'],c['names'])
                    if c['cap_hit']:raise ValueError('output cap')
                except (ValueError,TypeError,KeyError) as e:error=str(e)
                decisions.append(dict(id=c['id'],arm=c['arm'],parser=parser,order=bool(gold),exact=error is None and pred==gold,
                    error=error,prediction=sorted(pred),extra=sorted(pred-gold),missing=sorted(gold-pred),trailing_text=tail))
            item=cost.setdefault(c['arm'],dict(calls=0,prompt_tokens=0,output_tokens=0,seconds=0))
            item['calls']+=1
            for k in ['prompt_tokens','output_tokens','seconds']:item[k]+=c[k]
    reference=read(BASE/'run_results/preflight.json')
    for preflight in preflights:
        assert preflight['model_sha256']==reference['model_sha256']
        assert preflight['loader_sha256']==reference['loader_sha256'] and preflight['decoding']==reference['decoding']
    summaries={}
    for arm in cost:
        for parser in ['strict','first_json']:
            selected=[d for d in decisions if d['arm']==arm and d['parser']==parser]
            summaries[arm+'/'+parser]=dict(order_exact=sum(d['exact'] for d in selected if d['order']),order_total=sum(d['order'] for d in selected),
                none_exact=sum(d['exact'] for d in selected if not d['order']),none_total=sum(not d['order'] for d in selected),
                invalid=sum(d['error'] is not None for d in selected),
                mismatched_ids=[d['id'] for d in selected if not d['exact']])
    result=dict(status='audit_passed',summaries=summaries,cost=cost,all_original_outputs_preserved=True,
        scoring_source_sha256=digest(Path(__file__)),tests='independent DFS chain invariant and source/checker/hash/input replay',
        caveats=['Original-label scoring preserved; source/label conflicts require separate case audit',
                 'first_json was posthoc for original 40 calls, preregistered for 20 evidence calls',
                 'Prospective check uses 40 unseen same-benchmark cases' if prospective else 'all comparisons are exploratory on the same 20 cases'])
    (target/'comparison_audit.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    (target/'comparison_decisions.json').write_text(json.dumps(decisions,indent=2),encoding='utf8')
    print(json.dumps(result,indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--prospective',action='store_true');a=p.parse_args();main(a.prospective)
