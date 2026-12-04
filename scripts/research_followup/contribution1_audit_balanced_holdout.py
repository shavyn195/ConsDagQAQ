"""Independently replay frozen order/coverage transfer and reload calibration."""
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
from contribution1_audit_fair_controls import load_json,totals,write_json
from contribution1_audit_seed_replication import details
from contribution1_template_holdout import panel_check
from contribution2_audit_tokenizer import FrozenFastTokenizer
from audit_planner_learning_readout import original_parser
from format_recovery import explicit_messages
from run_e1 import chat_messages

LOCAL=ROOT/'outputs/contribution1_balanced_holdout_20261127_v1'
CONFIG=ROOT/'configs/contribution1_balanced_holdout_20261127.json'
SOURCES={k:ROOT/'outputs'/n for k,n in (
    ('repeat','contribution1_deterministic_repeat_20261127_v1'),
    ('cross','contribution1_deterministic_cross_20261127_v1'),
    ('holdout','contribution1_template_holdout_20261127_v1'),
    ('balanced','contribution1_balanced_schedule_20261127_v1'))}


def main():
    p=argparse.ArgumentParser();p.add_argument('--folder',type=Path,default=LOCAL/'results');p.add_argument('--inputs-only',action='store_true')
    args=p.parse_args();folder=args.folder;cfg=load_json(CONFIG)
    rows=panel_check(ROOT,ROOT,cfg);mapped={r['sample_id']:r for r in rows}
    receipt=load_json(folder/'snapshot_receipt.json' if args.inputs_only else LOCAL/'receipt.json')
    for name,digest in receipt.items():assert sha(folder/name)==digest,name
    deployment=load_json(LOCAL/'deployment.json')
    with zipfile.ZipFile(LOCAL/'run_source_bytes.zip') as archive:
        for name,digest in deployment['source_sha256'].items():assert hashlib.sha256(archive.read(name)).hexdigest()==digest,name
        assert json.loads(archive.read(CONFIG.relative_to(ROOT).as_posix()))==cfg
    protocol=load_json(folder/'protocol.json')
    assert protocol['config']==cfg and protocol['config_sha256']==sha(CONFIG)
    assert protocol['sample_ids']==[r['sample_id'] for r in rows] and protocol['train_template_overlap']==0
    assert protocol['expected_planning_calls']==1152 and protocol['expected_calibration_calls']==4 and protocol['new_auxiliary_calls']==0
    assert protocol['pending_coverage_adapters']==args.inputs_only
    for name,digest in protocol['source_sha256'].items():
        assert deployment['source_sha256']['scripts/research_followup/'+name]==digest and sha(Path(__file__).with_name(name))==digest,name
    for key,ref_receipt in cfg['references'].items():
        for name,digest in ref_receipt.items():assert sha(SOURCES[key]/'results'/name)==digest,(key,name)
        assert load_json(SOURCES[key]/'readout_audit.json')['status']=='complete_replay_verified'
    ref_protocol=load_json(SOURCES['repeat']/'results/protocol.json')
    assert protocol['model_sha256']==ref_protocol['model_sha256'] and protocol['references']==cfg['references']
    balanced_protocol=load_json(SOURCES['balanced']/'input_snapshot/protocol.json')
    assert balanced_protocol['config_sha256']==cfg['expected_balanced_config_sha256']
    weights={}
    for scheme in ('original','balanced'):
        for order in (42,43):
            for mode in ('raw','contract'):
                if args.inputs_only and scheme=='balanced':continue
                source=(SOURCES['cross']/'results/order42_rng43' if order==42 else SOURCES['repeat']/'results/repeatB43') if scheme=='original' else SOURCES['balanced']/f'results/balanced{order}'
                trained=load_json(source/f'{mode}_sft/training.json')
                assert trained['status']=='complete' and trained['steps']==trained['planned_steps']==24
                hashes={f.name:sha(f) for f in (source/f'{mode}_sft/adapter').iterdir() if f.is_file()}
                assert hashes==trained['adapter_sha256'];weights[f'{scheme}{order}/{mode}_sft']=hashes
    assert weights==protocol['adapter_sha256'] and len(weights)==(4 if args.inputs_only else 8)
    cache={r['sample_id']:r for r in read_rows(SOURCES['holdout']/'results/first_stage_calls.jsonl') if r['mode']=='contract'}
    assert len(cache)==144 and set(cache)==set(mapped) and not any(r['cap_hit'] for r in cache.values())
    tokenizer_dir=ROOT/'outputs/contribution2_resource_credit_20261127_v2/tokenizer'
    for name in ('tokenizer.json','tokenizer_config.json','chat_template.jinja'):
        assert sha(tokenizer_dir/name)==ref_protocol['initial_adapter_sha256'][name]
    from jinja2.sandbox import ImmutableSandboxedEnvironment
    template=ImmutableSandboxedEnvironment(trim_blocks=True,lstrip_blocks=True).from_string((tokenizer_dir/'chat_template.jinja').read_text(encoding='utf-8'))
    tokenizer=FrozenFastTokenizer(tokenizer_dir)
    def n_prompt(messages):
        rendered=template.render(messages=messages,add_generation_prompt=True,enable_thinking=False)
        return len(tokenizer.backend.encode(rendered,add_special_tokens=False).ids)
    for row in rows:
        assert cache[row['sample_id']]['messages']==chat_messages(public_row(row))
        for mode in ('raw','contract'):
            auxiliary=None if mode=='raw' else cache[row['sample_id']]['raw']
            messages=explicit_messages(row,auxiliary)
            assert messages==explicit_messages(dict(row,gold={'constraints':[]},witness_plan=['sentinel']),auxiliary)
            assert n_prompt(messages)+384<=cfg['max_prompt_tokens']
    info=dict(status='inputs_verified',source_files_verified=len(deployment['source_sha256']),rows=144,
        verified_adapters=len(weights),pending_adapters=4 if args.inputs_only else 0,planning_calls=1152,calibration_calls=4,
        new_auxiliary_calls=0,config_sha256=sha(CONFIG))
    if args.inputs_only:
        write_json(LOCAL/'input_audit.json',info);print(json.dumps(info));return
    assert not (folder/'failure.json').exists()
    assert load_json(SOURCES['balanced']/'readout_audit.json')['status']=='complete_replay_verified'
    assert protocol['balanced_completion_sha256']==sha(SOURCES['balanced']/'results/completion.json')
    done=load_json(folder/'completion.json');reported=load_json(folder/'results.json')
    assert done['status']==reported['status']=='complete'
    assert done['results_sha256']==sha(folder/'results.json') and done['calls_sha256']==sha(folder/'calls.jsonl')
    assert reported['calls']==1152 and reported['calibration_calls']==4 and reported['new_auxiliary_calls']==0
    parser,parser_sha=original_parser();dev={r['sample_id']:r for r in read_rows(ROOT/'data/processed_v6/dev.jsonl')}
    old=read_rows(SOURCES['repeat']/'results/calls.jsonl')
    expected_calibration=[]
    for mode in ('raw','contract'):
        expected_calibration.extend([r for r in old if r['arm']==f'repeatB43/{mode}_sft/{mode}'][:2])
    actual=read_rows(folder/'calibration_calls.jsonl');assert len(actual)==4
    def replay(call,row):
        assert call['cost']['calls']==1 and call['cost']['prompt_tokens']==n_prompt(call['messages'])
        assert 0<call['cost']['output_tokens']<=384 and math.isfinite(call['cost']['seconds']) and call['cost']['seconds']>=0
        if call['cap_hit']:assert call['cost']['output_tokens']==384
        candidate=parser(call['raw'],public_row(row))
        assert candidate==call['plan'] and evaluate_plan(row,candidate)==call['outcome']
    for call,previous in zip(actual,expected_calibration):
        assert all(call[k]==previous[k] for k in ('sample_id','arm','messages','raw','cap_hit','plan','outcome'))
        assert all(call['cost'][k]==previous['cost'][k] for k in ('calls','prompt_tokens','output_tokens'))
        replay(call,dev[call['sample_id']])
    calls=read_rows(folder/'calls.jsonl');expected={(sid,label) for sid in mapped for label in weights}
    assert len(calls)==len(expected)==1152 and {(r['sample_id'],r['arm']) for r in calls}==expected
    grouped=defaultdict(list)
    for call in calls:
        row=mapped[call['sample_id']];mode=call['arm'].split('/')[1][:-4]
        auxiliary=None if mode=='raw' else cache[row['sample_id']]['raw']
        assert call['messages']==explicit_messages(row,auxiliary) and call['cohort']=='test_tpl_ho'
        replay(call,row);grouped[call['arm']].append(call)
    outcomes={k:[r['outcome'] for r in records] for k,records in grouped.items()}
    summaries={k:summarize(o) for k,o in outcomes.items()};assert summaries==reported['arms']
    paired_changes={f'order{o}/{mode}':paired(outcomes[f'balanced{o}/{mode}_sft'],outcomes[f'original{o}/{mode}_sft']) for o in (42,43) for mode in ('raw','contract')}
    stability={mode:{scheme:dict(order43_minus42=paired(outcomes[f'{scheme}43/{mode}_sft'],outcomes[f'{scheme}42/{mode}_sft']),
        mean_faithful=sum(summaries[f'{scheme}{o}/{mode}_sft']['faithful'] for o in (42,43))/2,
        worst_faithful=min(summaries[f'{scheme}{o}/{mode}_sft']['faithful'] for o in (42,43))) for scheme in ('original','balanced')} for mode in ('raw','contract')}
    costs={}
    for label,records in grouped.items():
        auxiliary=[] if label.endswith('/raw_sft') else [cache[r['sample_id']] for r in records]
        costs[label]=dict(planner=totals(records),auxiliary=totals(auxiliary),total=totals(records+auxiliary))
    audit=dict(status='complete_replay_verified',input_audit=info,files_verified=len(receipt),planning_replayed=1152,calibration_replayed=4,
        summaries=summaries,paired_changes=paired_changes,stability=stability,system_costs=costs,
        breakdown={k:details(records,mapped) for k,records in grouped.items()},parser_sha256=parser_sha,
        run_costs=dict(planning=totals(calls),calibration=totals(actual)),
        caveats=['Historically exposed template split, not globally untouched final confirmation.',
                 'Fixed RNG43 and two predeclared orders, inherited stratified sampling principle.',
                 'All models retained regardless of development performance; no new training or compiler inference.'])
    write_json(LOCAL/'readout_audit.json',audit)
    print(json.dumps(dict(status=audit['status'],summaries=summaries,paired_changes=paired_changes,stability=stability),indent=2))


if __name__=='__main__':main()
