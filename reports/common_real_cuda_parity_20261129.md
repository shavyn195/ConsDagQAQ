# 双端真实模型 CUDA 核验

2026-11-29，本机RTX4060 Laptop与服务器RTX4080 SUPER均通过同一Qwen3-0.6B/v5 seed42适配器的一次采样及训练更新检查。共享运行环境版本未变，两端同源smoke脚本未改。

模型、adapter、tokenizer与公开样本SHA完全相同，提示token和人工指定completion token也完全相同。公开样本来自v2训练面板首条train-00095-E，仅保留query/catalog/task/spec_version，不带gold或样本标记。

| 文件 | 两端共同SHA256 |
|---|---|
| model.safetensors | f47f71177f32bcd101b7573ec9171e6a57f4f4d31148d38e382306f42996874b |
| adapter_model.safetensors | d2c7ca40760f4d2df54eef0e87b7b3a601ba3c177d2e52434745f8bc7729adda |
| tokenizer.json | aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4 |
| same_row.json | 9aa25ac1cf6f07b22c8eb71c40c2aead0d09a239b913e583dfba129332485d8f |

两端最终采样配置均temperature1、top_p1、top_k0，实际scores与原始logits最大差0。参考模型初始相同且更新后不变；两端均224个policy张量发生更新，峰值显存分别1930500096与1931916800字节。

相同前缀/后缀的10个teacher-forcing token logp跨机最大绝对差0.4998893738，平均绝对差0.1062389374。这些数字仅作描述，未事后设定或修改跨机误差阈值；两张卡不承诺位级相同。此次采样token相同：True。

服务器外层run_v6_relay.GpuLock于2026-11-29T08:07:18.339349+00:00获取、2026-11-29T08:07:28.172848+00:00释放；子进程在锁内传入CONSDAG_PARITY_LOCK_HELD=1并继承锁FD。退出后重新获取并关闭锁成功，GPU回到1MiB且无计算进程。smoke只更新内存模型，没有写回原权重，没有正式训练。

4B资产已核：模型`/root/ConsDagV6Frozen/models/Qwen3-4B`；adapter`/root/ConsDagV6Frozen/outputs/e1/Qwen3-4B-v5-seed42/adapter`。适配器SHA为fe8896b645a20371964fbaa4f75bd04d7afefcd9ea5d00b8a17b54d4a26a890c，metrics SHA为6bd04120fb868e09bf2ddc5df8d8b18dd617f9d018d6993d527618c457c95013。metadata记seed42、v5、3epoch、bf16，全部五个数据切分SHA与本机冻结v5一致。模型各分片、tokenizer、配置完整哈希见server_model_assets.json。

证据均保存在outputs/environment_alignment_20261129_v1：real_cuda_comparison.json、cuda_smoke_server.json、parity_local_real_cuda_v1.json、server_cuda_lock_record.json、server_cuda_deploy.json、server_model_assets.json。
