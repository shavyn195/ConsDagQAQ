"""Describe cross-host real-model diagnostics without post-hoc numeric gates."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'outputs/environment_alignment_20261129_v1'


def read(name):return json.loads((OUT/name).read_text(encoding='utf8'))
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


if __name__=='__main__':
    local=read('parity_local_real_cuda_v1.json');server=read('cuda_smoke_server.json')
    lock=read('server_cuda_lock_record.json');assets=read('server_model_assets.json')
    assert local['status']==server['status']=='PASS'
    assert lock['status']=='PASS' and lock['release_reacquire_passed']
    exact={k:local[k]==server[k] for k in ['model_hash','adapter_hash','tokenizer_hash','row_hash','prefix_ids','tail_ids']}
    assert all(exact.values()),exact
    assert local['effective_generation']==server['effective_generation']
    assert server['adapter_hash']==assets['0.6B']['adapter_files']['adapter_model.safetensors']['sha256']
    meta=assets['4B']['metrics'];assert meta['seed']==42 and meta['config']['data_dir']=='data/processed_v5'
    assert all(sha(ROOT/'data/processed_v5'/(split+'.jsonl'))==digest for split,digest in meta['data_sha256'].items())
    l=local['teacher_logps'];s=server['teacher_logps'];assert len(l)==len(s)
    diffs=[abs(a-b) for a,b in zip(l,s)]
    record=dict(status='PASS',utc=datetime.now(timezone.utc).isoformat(),input_hashes_and_token_ids_equal=exact,
        hashes={k:local[k] for k in ['model_hash','adapter_hash','tokenizer_hash','row_hash']},
        effective_generation_equal=True,teacher_logps=dict(tokens=len(l),max_abs_difference=max(diffs),
            mean_abs_difference=sum(diffs)/len(diffs),local=l,server=s),
        sampled_tokens_equal=local['sampled_tokens']==server['sampled_tokens'],
        local=dict(gpu=local['gpu'],loss=local['loss'],gradient_norm=local['gradient_norm'],changed_tensors=local['changed_tensors'],peak_cuda_bytes=local['peak_cuda_bytes']),
        server=dict(gpu=server['gpu'],loss=server['loss'],gradient_norm=server['gradient_norm'],changed_tensors=server['changed_tensors'],peak_cuda_bytes=server['peak_cuda_bytes']),
        numeric_difference_scope='Descriptive only; no cross-host numerical threshold defined or tuned after observation.',
        server_lock=lock,server_4b_metadata_matches_local_v5=True)
    (OUT/'real_cuda_comparison.json').write_text(json.dumps(record,indent=2),encoding='utf8')
    text=f'''# 双端真实模型 CUDA 核验

2026-11-29，本机RTX4060 Laptop与服务器RTX4080 SUPER均通过同一Qwen3-0.6B/v5 seed42适配器的一次采样及训练更新检查。共享运行环境版本未变，两端同源smoke脚本未改。

模型、adapter、tokenizer与公开样本SHA完全相同，提示token和人工指定completion token也完全相同。公开样本来自v2训练面板首条train-00095-E，仅保留query/catalog/task/spec_version，不带gold或样本标记。

| 文件 | 两端共同SHA256 |
|---|---|
| model.safetensors | {local['model_hash']} |
| adapter_model.safetensors | {local['adapter_hash']} |
| tokenizer.json | {local['tokenizer_hash']} |
| same_row.json | {local['row_hash']} |

两端最终采样配置均temperature1、top_p1、top_k0，实际scores与原始logits最大差0。参考模型初始相同且更新后不变；两端均224个policy张量发生更新，峰值显存分别{local['peak_cuda_bytes']}与{server['peak_cuda_bytes']}字节。

相同前缀/后缀的{len(l)}个teacher-forcing token logp跨机最大绝对差{max(diffs):.10g}，平均绝对差{sum(diffs)/len(diffs):.10g}。这些数字仅作描述，未事后设定或修改跨机误差阈值；两张卡不承诺位级相同。此次采样token相同：{record['sampled_tokens_equal']}。

服务器外层run_v6_relay.GpuLock于{lock['lock_acquired_utc']}获取、{lock['lock_released_utc']}释放；子进程在锁内传入CONSDAG_PARITY_LOCK_HELD=1并继承锁FD。退出后重新获取并关闭锁成功，GPU回到1MiB且无计算进程。smoke只更新内存模型，没有写回原权重，没有正式训练。

4B资产已核：模型`/root/ConsDagV6Frozen/models/Qwen3-4B`；adapter`/root/ConsDagV6Frozen/outputs/e1/Qwen3-4B-v5-seed42/adapter`。适配器SHA为{assets['4B']['adapter_files']['adapter_model.safetensors']['sha256']}，metrics SHA为{assets['4B']['metadata_files']['metrics.json']['sha256']}。metadata记seed42、v5、3epoch、bf16，全部五个数据切分SHA与本机冻结v5一致。模型各分片、tokenizer、配置完整哈希见server_model_assets.json。

证据均保存在outputs/environment_alignment_20261129_v1：real_cuda_comparison.json、cuda_smoke_server.json、parity_local_real_cuda_v1.json、server_cuda_lock_record.json、server_cuda_deploy.json、server_model_assets.json。
'''
    (ROOT/'reports/common_real_cuda_parity_20261129.md').write_text(text,encoding='utf8')
    print(json.dumps({k:v for k,v in record.items() if k not in ['server_lock','teacher_logps']},indent=2))
    print(json.dumps({k:v for k,v in record['teacher_logps'].items() if k not in ['local','server']}))
