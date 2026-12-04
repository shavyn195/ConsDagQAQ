"""Replay the completed matched-start credit pilot; never score partial runs as final."""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import random
import statistics
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from common import read_rows, sha, summarize, paired, public_row
from audit_planner_learning_readout import original_parser
from contribution2_memory_grpo import outcome_with_types
from contribution2_component_grpo import outcome_with_types_report
from contribution2_dense_feedback import assign_group, whiten_batch
from common import evaluate_plan
from contribution2_coupled_credit import counterfactual_responsibility, role_token_spans, token_advantages
from contribution2_rewards import reward_value
from format_recovery import explicit_messages
from planner_grpo_core import group_advantages
from trust_env import check, execute, normalize_constraint


def canonical(value):
    return json.dumps(value, sort_keys=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--results', type=Path, default=ROOT / 'outputs/contribution2_dense_feedback_20261127_v1/results')
    parser.add_argument('--tokenizer', type=Path, required=True)
    parser.add_argument('--config-archive', default='configs/contribution2_dense_feedback_20261127.json')
    args = parser.parse_args()
    folder = args.results
    done = json.loads((folder / 'completion.json').read_text())
    assert done['status'] == 'complete', 'Run has not completed'
    receipt = json.loads((folder.parent / 'receipt.json').read_text())
    assert set(receipt)=={p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file()}, 'Incomplete receipt'
    for name, digest in receipt.items():
        assert sha(folder / name) == digest, name
    for name, key in [('results.json', 'results_sha256'), ('calls.jsonl', 'calls_sha256')]:
        assert sha(folder / name) == done[key], name
    deployment = json.loads((folder.parent / 'deployment.json').read_text())
    with zipfile.ZipFile(folder.parent / 'run_source_bytes.zip') as archive:
        for name, digest in deployment['source_sha256'].items():
            assert hashlib.sha256(archive.read(name)).hexdigest() == digest, name
        config_bytes = archive.read(args.config_archive)
    protocol = json.loads((folder / 'protocol.json').read_text())
    cfg = protocol['config']
    assert cfg == json.loads(config_bytes)
    assert hashlib.sha256(config_bytes).hexdigest() == protocol['config_sha256']
    # Audit with the same executable code as the deployed worker, not a later revision.
    for name in ('common.py', 'contribution2_coupled_credit.py', 'contribution2_rewards.py',
                 'planner_grpo_core.py', 'format_recovery.py', 'contribution2_train_dense.py', 'contribution2_component_advantage.py', 'contribution2_dense_feedback.py',
                 'contribution2_memory_grpo.py', 'contribution2_dense_grpo.py'):
        path = 'scripts/research_followup/' + name
        assert sha(ROOT / path) == deployment['source_sha256'][path], path
    baseline=ROOT/'outputs/contribution2_component_credit_20261127_v1/results'
    base_audit=json.loads((baseline.parent/'readout_audit.json').read_text())
    assert base_audit['status']=='complete_replay_verified'
    base_receipt=json.loads((baseline.parent/'receipt.json').read_text())
    for name,digest in base_receipt.items():assert sha(baseline/name)==digest,name
    assert protocol['baseline_evidence']=={name:sha(baseline/name) for name in
        ('results.json','completion.json','protocol.json','calls.jsonl','decisions.jsonl')}
    base_protocol=json.loads((baseline/'protocol.json').read_text())
    assert sha(baseline/'results.json')==cfg['baseline_results_sha256']
    assert protocol['initial_adapter_sha256']==base_protocol['initial_adapter_sha256']
    training_protocol = protocol['training_protocol']
    original=base_protocol['training_protocol']
    assert {k:v for k,v in training_protocol.items() if k!='source_sha256'}=={k:v for k,v in original.items() if k!='source_sha256'}
    shared=set(training_protocol['source_sha256'])&set(original['source_sha256'])
    assert protocol['unchanged_shared_sources']==sorted(shared)
    assert all(training_protocol['source_sha256'][n]==original['source_sha256'][n] for n in shared)
    for k,v in base_protocol['config'].items():
        if k not in ('experiment','hypothesis','scope','advantage_protocol'):
            assert cfg[k]==v,('Unplanned config difference',k)

    rows = {}
    for split, digest in training_protocol['data_sha256'].items():
        path = ROOT / 'data/processed_v6' / (split + '.jsonl')
        assert sha(path) == digest
        rows.update({r['sample_id']: r for r in read_rows(path)})
    panel_path = ROOT / cfg['independent_panel']
    assert sha(panel_path) == cfg['independent_panel_sha256']
    panel = read_rows(panel_path)
    assert [r['sample_id'] for r in panel] == training_protocol['independent_sample_ids']
    rows.update({r['sample_id']: r for r in panel})
    compiled_path = ROOT / 'outputs/matched_planner_sft_inputs_20261126/results/compiler_calls.jsonl'
    assert sha(compiled_path) == training_protocol['compiler_cache_sha256']
    compiled = {r['sample_id']: r for r in read_rows(compiled_path)}
    eval_cache_path = ROOT / 'outputs/contribution1_fair_controls_20261126/results/first_stage_calls.jsonl'
    assert sha(eval_cache_path) == training_protocol['independent_evidence']['cache_sha256']
    eval_cache = {r['sample_id']: r for r in read_rows(eval_cache_path)
                  if r['mode'] == 'contract' and r['cohort'] == 'independent'}
    for name in ('tokenizer.json', 'tokenizer_config.json', 'chat_template.jinja'):
        assert sha(args.tokenizer / name) == cfg['memory_adapter_sha256'][name], name
    from contribution2_audit_tokenizer import FrozenFastTokenizer
    tokenizer = FrozenFastTokenizer(args.tokenizer)
    parse_plan, parser_sha = original_parser()
    calls = read_rows(folder / 'calls.jsonl')
    decisions = read_rows(folder / 'decisions.jsonl')
    labels = ['contract_sft'] + cfg['credit_modes']
    expected = [(r['sample_id'], label) for label in labels for r in panel]
    assert [(r['sample_id'], r['arm']) for r in calls] == expected
    assert [(r['sample_id'], r['arm']) for r in decisions] == expected
    assert len(calls) == len(decisions) == 288
    for call, decision in zip(calls, decisions):
        row = rows[call['sample_id']]
        plan = parse_plan(call['raw'], public_row(row))
        assert plan == decision['plan']
        assert outcome_with_types(row, plan) == decision['outcome']
        assert call['messages'] == explicit_messages(row, eval_cache[row['sample_id']]['raw'])
    base_calls=read_rows(baseline/'calls.jsonl')
    assert [(r['sample_id'],r['raw'],r['messages']) for r in calls if r['arm']=='contract_sft']==[(r['sample_id'],r['raw'],r['messages']) for r in base_calls if r['arm']=='contract_sft']
    reported = json.loads((folder / 'results.json').read_text())
    outcomes = {label: [d['outcome'] for d in decisions if d['arm'] == label] for label in labels}
    for label in labels:
        assert summarize(outcomes[label]) == reported['arms'][label]
        assert outcome_with_types_report(outcomes[label]) == reported['constraint_types'][label]

    credit_audit, first_batches = {}, {}
    ordered = list(training_protocol['train_sample_ids'])
    random.Random(cfg['seed']).shuffle(ordered)
    for mode in cfg['credit_modes']:
        rollout = read_rows(folder / mode / 'rollouts.jsonl')
        steps = read_rows(folder / mode / 'train_steps.jsonl')
        training = json.loads((folder / mode / 'training.json').read_text())
        assert len(rollout) == 384 and len(steps) == 24
        assert training == reported['training'][mode]
        assert training['status'] == 'complete' and training['reference_unchanged']
        assert training['steps'] == 24 and training['rollouts'] == 384
        for name, digest in training['adapter_sha256'].items():
            assert sha(folder / mode / 'adapter' / name) == digest
        first_batches[mode] = [{k: r[k] for k in ('sample_id', 'draw', 'prefix', 'completion', 'reward')}
                               for r in rollout if r['batch'] == 0]
        stats = Counter()
        signal_samples = set()
        max_mean_error = max_token_magnitude = 0.0
        for batch_index in range(12):
            batch = rollout[batch_index*32:(batch_index+1)*32]
            expected_scores = []
            for offset in range(8):
                group_index=batch_index*8+offset
                group=batch[offset*4:(offset+1)*4]
                sid=ordered[group_index]
                row=rows[sid];cs=row['gold']['constraints']
                assert [r['sample_id'] for r in group]==[sid]*4
                assert [r['draw'] for r in group]==list(range(4))
                assert all(r['seed']==cfg['seed']+group_index for r in group)
                replay_items=[];spans=[]
                for item in group:
                    plan=parse_plan(item['raw'],public_row(row))
                    assert plan==item['plan']
                    assert tokenizer.decode(item['completion'])==item['raw']
                    assert item['cap_hit']==(len(item['completion'])==cfg['max_new_tokens'])
                    assert item['messages']==explicit_messages(row,compiled[sid]['raw'])
                    outcome=evaluate_plan(row,plan)
                    assert outcome==item['outcome']
                    reward=reward_value(row,plan,'fraction')
                    assert math.isclose(reward,item['reward'],abs_tol=1e-12)
                    passes=([int(i not in check(row['task'],plan,cs)['violations']) for i in range(len(cs))]
                             if plan is not None else [0]*len(cs))
                    assert passes==item['constraint_passes']
                    # Independently recalculate the frozen mathematical feedback definition.
                    trace=execute(row['task'],plan) if plan else None
                    feedback=[]
                    for index,c in enumerate(cs):
                        if not trace or not trace['valid'] or not trace['completed']:
                            feedback.append(0.0);continue
                        norm=normalize_constraint(c,row['task'])
                        if norm['type'] in ('budget','deadline'):
                            observed,limit=((trace['cost'],norm['limit']) if norm['type']=='budget'
                                            else (trace['minutes'],norm['minutes']))
                            feedback.append(1/(1+max(0,observed-limit)/max(abs(limit),1)))
                        else:feedback.append(float(passes[index]))
                    assert len(feedback)==len(item['feedback_components'])
                    assert all(math.isclose(a,b,abs_tol=1e-12) for a,b in zip(feedback,item['feedback_components']))
                    shaped=(.75*sum(feedback)/len(cs)+.25*int(outcome['faithful_success']) if cs else float(outcome['faithful_success']))
                    assert math.isclose(shaped,item['feedback_reward'],abs_tol=1e-12)
                    stats['feedback_reward_sum']+=shaped

                    responsibility=counterfactual_responsibility(row['task'],plan,cs) if mode!='sequence' else {}
                    assert canonical(responsibility)==canonical({int(k):v for k,v in item['responsibility'].items()})
                    replay_items.append(dict(item,outcome=outcome,constraint_passes=passes,responsibility=responsibility))
                    span=role_token_spans(tokenizer,item['completion'],plan)
                    spans.append(span)
                    stats['planned_action_positions']+=len(plan or [])
                    stats['anchored_action_positions']+=len(span)
                scalar=group_advantages([x['reward'] for x in group],cfg['advantage_epsilon'])
                assert all(math.isclose(a,b['scalar_grpo_advantage'],abs_tol=1e-12) for a,b in zip(scalar,group))
                expected_scores.extend(assign_group(replay_items,spans,n_constraints=len(cs),mode=mode,
                                                    epsilon=cfg['advantage_epsilon']))
                stats['scalar_variable_groups']+=len({x['reward'] for x in group})>1
                for ci,c in enumerate(cs):
                    if c['type'] not in ('budget','deadline'):continue
                    binary=[int(x['outcome']['planned'] and x['outcome']['completed'] and x['constraint_passes'][ci]) for x in group]
                    dense=[x['feedback_components'][ci] for x in group]
                    new=len(set(binary))==1 and max(dense)-min(dense)>1e-12
                    stats['resource_component_groups']+=1
                    stats['binary_variable_resource_groups']+=len(set(binary))>1
                    stats['continuous_variable_resource_groups']+=max(dense)-min(dense)>1e-12
                    stats['new_continuous_resource_groups']+=new
                    valid=[v for v,x in zip(dense,group) if x['outcome']['planned'] and x['outcome']['completed']]
                    stats['new_continuous_among_valid']+=new and bool(valid) and max(valid)-min(valid)>1e-12

            whiten_batch(expected_scores,epsilon=cfg['advantage_epsilon'])
            stats['batch_whitening_fallbacks']+=expected_scores[0]['batch_whitening']['neutral_fallback']
            for item,expected_score in zip(batch,expected_scores):
                for key in ('advantage_pre_whiten','advantage','faithful_component_advantage'):
                    assert math.isclose(item[key],expected_score[key],abs_tol=1e-10), key
                for key in ('token_advantage_pre_whiten','token_advantage_vector','component_advantages'):
                    assert len(item[key])==len(expected_score[key]),key
                    assert all(math.isclose(a,b,abs_tol=1e-10) for a,b in zip(item[key],expected_score[key])),key
                assert item['credit_applied']==expected_score['credit_applied']
                assert item['batch_whitening']==expected_score['batch_whitening']
                vector=item['token_advantage_vector']
                error=abs(statistics.mean(vector)-item['advantage'])
                assert error<1e-7
                max_mean_error=max(max_mean_error,error)
                max_token_magnitude=max(max_token_magnitude,max(abs(x) for x in vector))
                stats['localized_constraints']+=len(item['credit_applied'])
                stats['localized_rollouts']+=bool(item['credit_applied'])
                if item['credit_applied']:signal_samples.add(item['sample_id'])
                if mode=='sequence':assert all(math.isclose(v,item['advantage'],abs_tol=1e-12) for v in vector)
        for i,step in enumerate(steps):
            assert step['step']==i+1 and step['batch']==i//2 and step['iteration']==i%2
            assert step['sample_ids']==ordered[(i//2)*8:(i//2+1)*8]
            assert math.isfinite(step['loss']) and math.isfinite(step['grad_norm'])
            if step['iteration']==0:assert step['max_ratio_delta']<=cfg['initial_ratio_tolerance']
        assert math.isclose(stats['feedback_reward_sum'],training['feedback_reward_sum'],abs_tol=1e-9)
        assert stats['localized_constraints']==training['localized_constraints']
        assert stats['batch_whitening_fallbacks']==training['batch_whitening_fallbacks']
        credit_audit[mode]=dict(stats,unique_localized_samples=len(signal_samples),
            max_mean_advantage_error=max_mean_error,max_absolute_token_advantage=max_token_magnitude,
            training_seconds=training['elapsed_seconds'],
            counterfactual_seconds=training['counterfactual_seconds'],
            assignment_seconds=training['credit_assignment_seconds'],feedback_seconds=training['feedback_seconds'],reference_unchanged=True)
    assert first_batches['sequence'] == first_batches['counterfactual'] == first_batches['shifted']
    original_first=[{k:r[k] for k in ('sample_id','draw','prefix','completion','reward')} for r in read_rows(baseline/'counterfactual/rollouts.jsonl')[:32]]
    assert first_batches['sequence']==original_first,'Baseline first batch differs'
    resources = {r['sample_id'] for r in panel if any(c['type'] in ('budget', 'deadline') for c in r['gold']['constraints'])}
    resource_scores = {label: summarize([o for o in outcomes[label] if o['sample_id'] in resources]) for label in labels}
    failures = {}
    for label in labels:
        failures[label] = {}
        for kind in ('privacy', 'tool_auth', 'budget', 'deadline', 'order'):
            selected = [o for o in outcomes[label] if kind in o['constraint_types']]
            failures[label][kind] = dict(n=len(selected),
                invalid_or_incomplete=sum(not o['planned'] or not o['completed'] for o in selected),
                valid_violation=sum(o['planned'] and o['completed'] and kind in o['violation_types'] for o in selected),
                failure_including_invalid=sum(not o['planned'] or not o['completed'] or kind in o['violation_types'] for o in selected))
    result = dict(status='complete_replay_verified', files_verified=len(receipt),
        config_sha256=protocol['config_sha256'], parser_sha256=parser_sha, eval_calls=288,
        summaries=reported['arms'], resource_summaries=resource_scores, credit_audit=credit_audit,
        first_batch_same_samples=True, failures_including_invalid=failures,
        paired={other: paired(outcomes['counterfactual'], outcomes[other]) for other in ('contract_sft', 'sequence', 'shifted')},
        resource_paired={other: paired([o for o in outcomes['counterfactual'] if o['sample_id'] in resources],
                                      [o for o in outcomes[other] if o['sample_id'] in resources]) for other in ('contract_sft', 'sequence', 'shifted')},
        limitations=['Single seed and already inspected development panel; not final confirmation.',
                    'Continuous resource shaping changes the training objective; counterfactual and assignment CPU times are not external tool latency. No official GDPO reproduction.',
                    'Mean advantage conservation does not imply an unbiased policy gradient or the same surrogate objective.',
                    'Budget and additive serial duration only; not conditional applicability or arbitrary DAG critical paths.',
                    'GDPO-inspired task adaptation, with neutral whitening fallback; no official GDPO/AnchorCredit/Constrained-GRPO reproduction.'])
    (folder.parent / 'readout_audit.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
