"""Replay frozen template-heldout evaluation; no new model inference."""
import argparse
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from common import evaluate_plan,paired,public_row,read_rows,sha,summarize
from contribution1_audit_fair_controls import SOURCES,load_json,totals,write_json
from contribution1_audit_seed_replication import details
from contribution1_template_holdout import panel_check
from contribution2_audit_tokenizer import FrozenFastTokenizer
from audit_matched_planner_readout import interaction_ci
from audit_planner_learning_readout import original_parser
from format_recovery import explicit_messages
from matched_content_controls import first_messages
from run_e1 import chat_messages,score,strict_parse

LOCAL=ROOT/'outputs/contribution1_template_holdout_20261127_v1'
CONFIG=ROOT/'configs/contribution1_template_holdout_20261127.json'
REPLICATION=ROOT/'outputs/contribution1_seed_replication_20261127_v1/results'
FAIR=ROOT/'outputs/contribution1_fair_controls_20261126/results'


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--folder',type=Path,default=LOCAL/'results')
    p.add_argument('--inputs-only',action='store_true')
    a=p.parse_args();folder=a.folder;cfg=load_json(CONFIG)
    rows=panel_check(ROOT,ROOT,cfg);mapped={r['sample_id']:r for r in rows}
    deployment=load_json(LOCAL/'deployment.json')
    with zipfile.ZipFile(LOCAL/'run_source_bytes.zip') as z:
        for name,digest in deployment['source_sha256'].items():
            assert hashlib.sha256(z.read(name)).hexdigest()==digest
        assert json.loads(z.read(CONFIG.relative_to(ROOT).as_posix()))==cfg
    protocol=load_json(folder/'protocol.json')
    assert protocol['config']==cfg and protocol['config_sha256']==sha(CONFIG)
    assert protocol['sample_ids']==[r['sample_id'] for r in rows]
    assert protocol['template_train_overlap']==0
    for name,digest in protocol['source_sha256'].items():
        assert digest==deployment['source_sha256']['scripts/research_followup/'+name]
        assert sha(Path(__file__).with_name(name))==digest,name
    sources=dict(SOURCES,fair=FAIR)
    for key,receipt in cfg['source_receipts'].items():
        for name,digest in receipt.items():assert sha(sources[key]/name)==digest,(key,name)
    original=load_json(FAIR/'protocol.json')
    for name in ('common.py','format_recovery.py','matched_content_controls.py'):
        assert protocol['source_sha256'][name]==original['source_sha256'][name]
    assert protocol['model_sha256']==load_json(SOURCES['parent']/'protocol.json')['model_sha256']
    assert protocol['compiler_sha256']==load_json(SOURCES['fixed']/'protocol.json')['adapter_sha256']
    assert protocol['replication_completion_sha256']==sha(REPLICATION/'completion.json')
    assert load_json(REPLICATION/'protocol.json')['config_sha256']==cfg['expected_replication_config_sha256']
    weights={}
    for seed in cfg['continuation_seeds']:
        for mode in cfg['modes']:
            label=f'seed{seed}/{mode}_sft'
            source=((FAIR if mode=='generic' else SOURCES['matched'])/f'{mode}_sft') if seed==42 else REPLICATION/label
            trained=load_json(source/'training.json')
            assert trained['status']=='complete' and trained['steps']==trained['planned_steps']==24
            weights[label]=trained['adapter_sha256']
    assert protocol['adapter_sha256']==weights and len(weights)==9
    tokenizer_dir=ROOT/'outputs/contribution2_resource_credit_20261127_v2/tokenizer'
    tokenizer_hashes=load_json(SOURCES['parent']/'training.json')['adapter_sha256']
    for name in ('tokenizer.json','tokenizer_config.json','chat_template.jinja'):
        assert sha(tokenizer_dir/name)==tokenizer_hashes[name]
    from jinja2.sandbox import ImmutableSandboxedEnvironment
    template=ImmutableSandboxedEnvironment(trim_blocks=True,lstrip_blocks=True).from_string((tokenizer_dir/'chat_template.jinja').read_text(encoding='utf-8'))
    tokenizer=FrozenFastTokenizer(tokenizer_dir)
    def n_prompt(messages):
        rendered=template.render(messages=messages,add_generation_prompt=True,enable_thinking=False)
        return len(tokenizer.backend.encode(rendered,add_special_tokens=False).ids)
    for row in rows:
        for mode in ('contract','generic'):
            messages=chat_messages(public_row(row)) if mode=='contract' else first_messages(row,mode)
            assert n_prompt(messages)+cfg['first_stage_max_new_tokens']<=cfg['max_prompt_tokens']
    info=dict(status='inputs_verified',groups=48,rows=144,adapters=9,train_template_overlap=0,
              config_sha256=sha(CONFIG),source_files_verified=len(deployment['source_sha256']))
    if a.inputs_only:
        receipt=load_json(folder/'snapshot_receipt.json')
        for name,digest in receipt.items():assert sha(folder/name)==digest
        write_json(LOCAL/'input_audit.json',info);print(json.dumps(info));return
    receipt=load_json(LOCAL/'receipt.json')
    for name,digest in receipt.items():assert sha(folder/name)==digest,name
    assert not (folder/'failure.json').exists()
    done=load_json(folder/'completion.json');results=load_json(folder/'results.json')
    assert done['status']==results['status']=='complete'
    assert done['results_sha256']==sha(folder/'results.json') and done['calls_sha256']==sha(folder/'calls.jsonl')
    auxiliary=read_rows(folder/'first_stage_calls.jsonl')
    cache={(r['sample_id'],r['mode']):r for r in auxiliary}
    assert len(cache)==len(auxiliary)==288
    assert set(cache)=={(r['sample_id'],m) for r in rows for m in ('contract','generic')}
    for (sid,mode),record in cache.items():
        row=mapped[sid]
        messages=chat_messages(public_row(row)) if mode=='contract' else first_messages(row,mode)
        assert record['messages']==messages and record['cohort']=='test_tpl_ho'
        assert record['cost']['prompt_tokens']==n_prompt(messages)
        assert record['cost']['calls']==1 and 0<record['cost']['output_tokens']<=2048
        assert math.isfinite(record['cost']['seconds']) and record['cost']['seconds']>=0
        if record['cap_hit']:assert record['cost']['output_tokens']==2048
    auxiliary_done=load_json(folder/'first_stage_complete.json')
    assert auxiliary_done['records']==288 and auxiliary_done['sha256']==sha(folder/'first_stage_calls.jsonl')
    caps={m:sum(r['cap_hit'] for r in auxiliary if r['mode']==m) for m in ('contract','generic')}
    assert auxiliary_done['caps']==caps
    calls=read_rows(folder/'calls.jsonl')
    expected={(s,r['sample_id'],f'seed{s}/'+arm) for s in cfg['continuation_seeds'] for r in rows for arm in cfg['arms']}
    assert len(calls)==2160 and len({(r['seed'],r['sample_id'],r['arm']) for r in calls})==2160
    assert {(r['seed'],r['sample_id'],r['arm']) for r in calls}==expected
    assert results['calls']==2160 and results['auxiliary_calls']==288
    parser,parser_sha=original_parser();grouped=defaultdict(list)
    for call in calls:
        row=mapped[call['sample_id']];condition=call['arm'].split('/')[-1]
        text=None if condition=='raw' else cache[(row['sample_id'],condition)]['raw']
        messages=explicit_messages(row,text)
        assert call['messages']==messages and call['cohort']=='test_tpl_ho'
        assert call['cost']['calls']==1 and call['cost']['prompt_tokens']==n_prompt(messages)
        assert 0<call['cost']['output_tokens']<=384
        assert math.isfinite(call['cost']['seconds']) and call['cost']['seconds']>=0
        if call['cap_hit']:assert call['cost']['output_tokens']==384
        candidate=parser(call['raw'],public_row(row))
        assert candidate==call['plan'] and evaluate_plan(row,candidate)==call['outcome']
        grouped[call['arm']].append(call)
    summaries={};contrasts={};interactions={};breakdown={};costs={}
    for seed in cfg['continuation_seeds']:
        prefix=f'seed{seed}/'
        outcomes={arm:[r['outcome'] for r in grouped[prefix+arm]] for arm in cfg['arms']}
        summaries[str(seed)]={arm:summarize(rs) for arm,rs in outcomes.items()}
        contrasts[str(seed)]={f'contract_sft/contract minus {arm}':paired(outcomes['contract_sft/contract'],outcomes[arm]) for arm in cfg['arms'] if arm!='contract_sft/contract'}
        contrasts[str(seed)]['raw_sft/contract minus raw_sft/raw']=paired(outcomes['raw_sft/contract'],outcomes['raw_sft/raw'])
        interactions[str(seed)]=interaction_ci(outcomes,'sft')
        interactions[str(seed)]['meaning']='Crossed input/training interaction on template holdout; fixed weights, exploratory task-group interval.'
        for arm in cfg['arms']:
            key=prefix+arm;records=grouped[key]
            assert results['arms'][key]==summaries[str(seed)][arm]
            breakdown[key]=details(records,mapped)
            mode=arm.split('/')[-1]
            first=[] if mode=='raw' else [cache[(r['sample_id'],mode)] for r in records]
            costs[key]=dict(planner=totals(records),auxiliary=totals(first),total=totals(records+first))
    raw=[cache[(r['sample_id'],'contract')]['raw'] for r in rows]
    compiler=score(rows,[strict_parse(t) for t in raw],raw)
    audit=dict(status='complete_replay_verified',input_audit=info,config_sha256=sha(CONFIG),parser_sha256=parser_sha,
        result_files_verified=len(receipt),auxiliary_replayed=288,planning_replayed=2160,
        summaries=summaries,paired_contrasts=contrasts,interactions=interactions,breakdown=breakdown,
        residual_auxiliary_caps=caps,compiler_fields=compiler,system_costs=costs,
        run_costs=dict(auxiliary=totals(auxiliary),planning=totals(calls)),
        caveats=[cfg['scope'],'Historically exposed compiler evaluation split; not globally untouched final testing.',
                 'No independent human free-form language validation.','Shared tasks across seeds; group uncertainty is not seed uncertainty.',
                 'Shared auxiliary costs counted per system; original training/compiler costs are additional.',
                 'Residual caps, if any, are retained confounds.'])
    write_json(LOCAL/'readout_audit.json',audit)
    print(json.dumps(dict(status=audit['status'],summaries=summaries,contrasts=contrasts,caps=caps),indent=2))


if __name__=='__main__':main()
