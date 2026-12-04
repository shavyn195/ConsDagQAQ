"""CPU-only replay: immutable source, input roundtrip, aliases and DFS scoring."""
from __future__ import annotations
import json
from pathlib import Path
import zipfile
from cctu_coverage_diagnostic import diagnostic_tasks, replace_names, name_pattern
from cctu_order_probe import read_rows,sha
from audit_cctu_order_results import reachability

ROOT=Path(__file__).resolve().parents[2]
P=ROOT/'outputs/cctu_coverage_diagnostic_20261128_v1'


def read(p):return json.loads(p.read_text(encoding='utf8'))


def main():
    # Independent DFS has a known analytical chain answer.
    assert reachability([['a','b'],['b','c']],['a','b','c'])=={('a','b'),('a','c'),('b','c')}
    manifest=read(P/'frozen_panel/manifest.json');deployment=read(P/'deployment.json')
    for name in ['panel','labels']:assert sha(P/f'frozen_panel/{name}.jsonl')==manifest[name+'_sha256']
    panel=read_rows(P/'frozen_panel/panel.jsonl');labels={r['id']:r for r in read_rows(P/'frozen_panel/labels.jsonl')}
    previous={};parent_labels={};groups={};old_decisions=[]
    for folder,key in [('cctu_feasibility_20261128_v1','initial20'),('cctu_prospective_control_20261128_v1','prospective40')]:
        parent=ROOT/'outputs'/folder
        assert sha(parent/'frozen_panel/manifest.json')==manifest['parent_manifests'][folder]
        for r in read_rows(parent/'frozen_panel/panel.jsonl'):previous[r['id']]=r;groups[r['id']]=key
        parent_labels.update({r['id']:r for r in read_rows(parent/'frozen_panel/labels.jsonl')})
    assert labels==parent_labels and len(panel)==len(previous)==60
    for r in panel:assert r=={k:v for k,v in previous[r['id']].items() if k!='clauses'}
    with zipfile.ZipFile(P/'deployed_sources.zip') as z:
        import hashlib
        for name,digest in deployment['files'].items():assert hashlib.sha256(z.read(name)).hexdigest()==digest
    for name,digest in manifest['implementation_sha256'].items():
        assert deployment['files']['scripts/research_followup/'+name]==digest
        assert sha(Path(__file__).parent/name)==digest
    run=P/'run_results';receipt=read(P/'receipt.json');done=read(run/'completion.json');preflight=read(run/'preflight.json')
    for name,digest in receipt.items():assert sha(run/name)==digest
    assert sha(run/'calls.jsonl')==done['calls_sha256'] and done['status']=='complete'
    assert preflight['source_sha256']==manifest['implementation_sha256']['cctu_order_probe.py']
    assert preflight['task_factory_source_sha256']==manifest['implementation_sha256']['cctu_coverage_diagnostic.py']
    assert preflight['manifest_sha256']==sha(P/'frozen_panel/manifest.json')
    reference=read(ROOT/'outputs/cctu_feasibility_20261128_v1/run_results/preflight.json')
    for key in ['model_sha256','loader_sha256','decoding']:assert preflight[key]==reference[key]
    calls=read_rows(run/'calls.jsonl');expected=diagnostic_tasks(panel)
    assert len(calls)==len(expected)==done['calls']==120
    assert all(all(c[k]==v for k,v in t.items()) for c,t in zip(calls,expected))
    lookup={(t['id'],t['arm']):t for t in calls};rows={r['id']:r for r in panel}
    for r in panel:
        named=lookup[r['id'],'tool_blocks'];opaque=lookup[r['id'],'tool_blocks_opaque']
        assert replace_names(opaque['messages'][1]['content'],opaque['alias_to_original'])==named['messages'][1]['content']
        retained={(b['message_index'],li) for b in named['selected_blocks'] for li in range(b['start_line'],b['end_line_exclusive'])}
        for b in named['selected_blocks']:
            lines=r['messages'][b['message_index']]['content'].splitlines()
            assert '\n'.join(lines[b['start_line']:b['end_line_exclusive']])==b['text']
        # Independently check every exact tool-name source line was retained.
        for mi,message in enumerate(r['messages']):
            for li,line in enumerate(message['content'].splitlines()):
                if name_pattern(r['names']).search(line):assert (mi,li) in retained
    decisions=[];cost={}
    for c in calls:
        gold=set(map(tuple,labels[c['id']]['edges']))
        for parser in ['strict','first_json']:
            pred=set();error=None;tail=''
            try:
                if parser=='strict':value=json.loads(c['raw'])
                else:value,end=json.JSONDecoder().raw_decode(c['raw'].lstrip());tail=c['raw'].lstrip()[end:]
                if not isinstance(value,dict) or set(value)!={'edges'} or not isinstance(value['edges'],list):raise ValueError('bad schema')
                raw_closure=reachability(value['edges'],c['names'])
                inverse=c['alias_to_original'];pred={(inverse.get(a,a),inverse.get(b,b)) for a,b in raw_closure}
                direct_edges=[[inverse.get(a,a),inverse.get(b,b)] for a,b in value['edges']]
                assert reachability(direct_edges,rows[c['id']]['names'])==pred
                if c['cap_hit']:raise ValueError('output_cap')
            except (ValueError,KeyError,TypeError) as exc:error=str(exc)
            decisions.append(dict(id=c['id'],panel=groups[c['id']],arm=c['arm'],parser=parser,order=bool(gold),
                exact=error is None and pred==gold,prediction=sorted(pred),extra=sorted(pred-gold),missing=sorted(gold-pred),error=error,trailing_text=tail))
        item=cost.setdefault(c['arm'],dict(calls=0,prompt_tokens=0,output_tokens=0,seconds=0,cap_hits=0))
        item['calls']+=1;item['cap_hits']+=c['cap_hit']
        for k in ['prompt_tokens','output_tokens','seconds']:item[k]+=c[k]
    for folder in ['cctu_evidence_control_20261128_v1','cctu_prospective_control_20261128_v1']:
        for d in read(ROOT/'outputs'/folder/'comparison_decisions.json'):
            if d['arm'] in ['full','evidence_lines']:old_decisions.append(dict(**d,panel=groups[d['id']]))
    all_decisions=old_decisions+decisions;summaries={}
    for group in ['all60','initial20','prospective40']:
        for arm in ['full','evidence_lines','tool_blocks','tool_blocks_opaque']:
            for parser in ['strict','first_json']:
                ds=[d for d in all_decisions if (group=='all60' or d['panel']==group) and d['arm']==arm and d['parser']==parser]
                summaries[group+'/'+arm+'/'+parser]=dict(order_exact=sum(d['exact'] for d in ds if d['order']),order_total=sum(d['order'] for d in ds),
                    none_exact=sum(d['exact'] for d in ds if not d['order']),none_total=sum(not d['order'] for d in ds),
                    invalid=sum(d['error'] is not None for d in ds),none_valid_nonempty=sum(not d['order'] and d['error'] is None and bool(d['prediction']) for d in ds),
                    mismatched_ids=[d['id'] for d in ds if not d['exact']])
    first={(d['id'],d['arm']):d for d in all_decisions if d['parser']=='first_json'}
    discordant=[r['id'] for r in panel if labels[r['id']]['edges'] and
        (first[r['id'],'tool_blocks']['prediction'],first[r['id'],'tool_blocks']['error'])!=(first[r['id'],'tool_blocks_opaque']['prediction'],first[r['id'],'tool_blocks_opaque']['error'])]
    coverage_ids=['151','186','157','189','60','198','197']
    coverage={i:{arm:dict(exact=first[i,arm]['exact'],error=first[i,arm]['error'],extra=first[i,arm]['extra'],missing=first[i,arm]['missing']) for arm in ['full','evidence_lines','tool_blocks','tool_blocks_opaque']} for i in coverage_ids}
    baseline=summaries['prospective40/full/first_json'];new=summaries['prospective40/tool_blocks/first_json']
    paired={}
    for a,b in [('full','tool_blocks'),('tool_blocks','tool_blocks_opaque')]:
        paired[a+'__'+b]={name:[r['id'] for r in panel if (not first[r['id'],a]['exact'] and first[r['id'],b]['exact'] if name=='wins' else first[r['id'],a]['exact'] and not first[r['id'],b]['exact'])] for name in ['wins','losses']}
    result=dict(status='complete_replay_verified',summaries=summaries,cost=cost,elapsed_seconds=done['elapsed_seconds'],
        gates=dict(coverage_development_gate=new['none_exact']-baseline['none_exact']>=4 and new['order_exact']-baseline['order_exact']>=-2,
            name_surface_followup_gate=len(discordant)>=3,order_discordant_ids=discordant),coverage_subset=coverage,paired=paired,
        audit_source_sha256=sha(Path(__file__)),caveats=['All 60 cases exposed; no confirmation claim','Original labels unchanged; known conflicts 81/165 and source contradiction 186','No latency inference against nonconcurrent historical arms'])
    (P/'comparison_audit.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    (P/'comparison_decisions.json').write_text(json.dumps(decisions,indent=2),encoding='utf8')
    print(json.dumps(dict(status=result['status'],summaries={k:v for k,v in summaries.items() if k.endswith('/first_json')},gates=result['gates'],paired=paired,cost=cost),indent=2))

if __name__=='__main__':main()
