"""Derive a sealed same-budget conditional-reward probe from the C-only runner."""
import ast
import json
from pathlib import Path
from collections import defaultdict
from common import sha,read_rows
from compiler_conditional_advantage import assign_conditional,self_test
from compiler_reward_objective import assign_group

ROOT=Path(__file__).resolve().parents[2]
SCRIPTS=Path(__file__).parent
LOCAL=ROOT/'outputs/compiler_conditional_fixed128_20261129_v1_local'


def replace_once(text,old,new):
    assert text.count(old)==1,old
    return text.replace(old,new)


def main():
    LOCAL.mkdir(exist_ok=False)
    check=self_test()
    manifest=json.loads((ROOT/'outputs/compiler_reward_evidence_20261129_v1/manifest.json').read_text())
    name='results/separate_plain/rollouts.jsonl'
    source=ROOT/'outputs/compiler_reward_evidence_20261129_v1/factorial'/name
    assert sha(source)==manifest['factorial'][name]['sha256']
    groups=defaultdict(list)
    for item in read_rows(source):groups[item['sample_id']].append(item)
    changed=0;signs=0;max_error=0.
    for items in groups.values():
        old=assign_group(items,[],n_constraints=1,mode='sequence',separation='separate')
        new=assign_conditional(items,[],n_constraints=1,mode='sequence')
        a=[r['advantage_pre_whiten'] for r in old];b=[r['advantage_pre_whiten'] for r in new]
        changed+=any(abs(x-y)>1e-10 for x,y in zip(a,b))
        signs+=sum(x*y<0 for x,y in zip(a,b))
        max_error=max(max_error,abs(sum(x*x for x in a)-sum(y*y for y in b)))
    assert changed>=4 and max_error<1e-10
    check.update(registered_reference=manifest['factorial'][name],groups=len(groups),
                 changed_groups=changed,changed_signs=signs,max_group_squared_norm_error=max_error)
    text=(SCRIPTS/'compiler_semantic_only_control.py').read_text(encoding='utf8')
    text=text.replace('compiler_semantic_only_fixed128_20261129_v1','compiler_conditional_fixed128_20261129_v1')
    start=text.index('def assign_semantic(');end=text.index('\ndef verify_parent():')
    text=text[:start]+'''from compiler_conditional_advantage import assign_conditional as assign_semantic, self_test
from compiler_reward_components import reward_value as reward_semantic


def cpu_check():
    print(json.dumps(self_test()))

'''+text[end:]
    text=text.replace("'semantic_control_deployment.json'","'conditional_control_deployment.json'")
    text=text.replace("'semantic_plain'","'conditional_plain'").replace("'semantic_whiten'","'conditional_whiten'")
    text=text.replace("'compiler-qwen3-0.6b-fixed128-semantic-only-ablation'","'compiler-qwen3-0.6b-fixed128-conditional-reward-rms-matched'")
    text=replace_once(text,"assert item['reward']==semantic_f1(row,item['plan'])","assert item['reward']==reward_semantic(row,item['plan'],cfg['reward_mode'])")
    text=text.replace("for baseline in ['merged','separate']:","for baseline in ['merged','separate','semantic']:")
    text=text.replace("records['semantic_'+norm]","records['conditional_'+norm]")
    text=text.replace("comparisons['semantic_minus_'+baseline+'_'+norm]","comparisons['conditional_minus_'+baseline+'_'+norm]")
    text=text.replace("Exploratory semantic-only ablation; no independent novelty or stability claim.","Exploratory conditional reward residual with group RMS matching; no independent novelty or stability claim.")
    target="    for rows in records.values():"
    extra='''    semantic_path=ROOT/'outputs/compiler_semantic_only_fixed128_20261129_v1'
    semantic_audit=json.loads((semantic_path/'audit.json').read_text())
    assert semantic_audit['status']=='complete_replay_verified' and semantic_audit['sft_exact_calibration']
    semantic_calls=read_rows(semantic_path/'results/calls.jsonl')
    semantic_done=json.loads((semantic_path/'results/completion.json').read_text())
    assert sha(semantic_path/'results/calls.jsonl')==semantic_done['calls_sha256']
    assert sha(semantic_path/'results/calls.jsonl')==reg['semantic_calls_sha256']
    for item in semantic_calls:
        if item['arm']!='sft':records['parent_'+item['arm']].append(record(panel[item['sample_id']],item['raw']))
'''
    text=replace_once(text,target,extra+target)
    # The first freshly sampled batch must be identical before any reward-dependent updates.
    target="        for batch in batches.values():"
    extra='''        parent_first=read_rows(PARENT/'results/separate_plain/rollouts.jsonl')[:32]
        compare_fields=['sample_id','draw','raw','prefix','completion','signal']
        assert [{k:r[k] for k in compare_fields} for r in rollout[:32]]==[{k:r[k] for k in compare_fields} for r in parent_first]
'''
    text=replace_once(text,target,extra+target)
    target="    if '--preflight-only' in sys.argv:"
    extra='''    semantic_path=ROOT/'outputs/compiler_semantic_only_fixed128_20261129_v1'
    semantic_audit=json.loads((semantic_path/'audit.json').read_text())
    assert semantic_audit['status']=='complete_replay_verified' and semantic_audit['sft_exact_calibration']
'''
    text=replace_once(text,target,extra+target)
    text=replace_once(text,"        parent_calls_sha256=sha(PARENT/'results/calls.jsonl'),changed_config_keys=sorted(changed),",
        "        parent_calls_sha256=sha(PARENT/'results/calls.jsonl'),semantic_calls_sha256=sha(semantic_path/'results/calls.jsonl'),changed_config_keys=sorted(changed),")
    ast.parse(text)
    path=SCRIPTS/'compiler_conditional_control.py';assert not path.exists();path.write_text(text,encoding='utf8')
    manager=(SCRIPTS/'manage_semantic_only_control.py').read_text(encoding='utf8')
    manager=manager.replace('compiler_semantic_only','compiler_conditional').replace('semantic_control','conditional_control')
    manager=replace_once(manager,"       'reports/compiler_conditional_fixed128_protocol_20261129.md']",
        "       'reports/compiler_conditional_fixed128_protocol_20261129.md',\n       'scripts/research_followup/compiler_conditional_advantage.py']")
    manager=manager.replace('LOCAL.mkdir(exist_ok=False)',"assert LOCAL.is_dir() and not (LOCAL/'deployment.json').exists()")
    ast.parse(manager)
    path=SCRIPTS/'manage_conditional_control.py';assert not path.exists();path.write_text(manager,encoding='utf8')
    check['reference_runner_sha256']=sha(SCRIPTS/'compiler_semantic_only_control.py')
    check['generated_runner_sha256']=sha(SCRIPTS/'compiler_conditional_control.py')
    (LOCAL/'preparation.json').write_text(json.dumps(check,indent=2))
    print(json.dumps(check))


if __name__=='__main__':main()
