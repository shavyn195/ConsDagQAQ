# 2026-11-29：①③复用，②推进

三条主线保持不变：①用户约束小模型解析；②功能/约束奖励分离并改进训练；③带约束标注的数据生成与评价。①③现有权重、数据、留出测试和独立回放直接复用，证据边界见 contributions_1_3_reuse_20261129.md。②不是“抗奖励钻空子”。

## 已完成

- ①cap-binding追加训练全量取回并回放通过。构造收益没有迁移到自然面板，未达到扩seed门槛；停止该配方，保留①既有主表。详见cap_binding_training_readout_20261129.md。
- Beyond ReAct、CARL、GDPO、SOTERIA、SEVerA合计145页提取全文已读，正文/附录覆盖与PDF/text SHA见literature/three_contributions_20261129/reading_manifest.json。Beyond ReAct官方奖励组件7项检查通过；不称完整官方复现。
- 本机4060隔离环境可用：torch2.5.1/cu124、transformers4.57.1、peft0.17.1。真实CUDA矩阵反传与pip依赖检查通过；不设置KMP_DUPLICATE_LIB_OK。torch目录连接到干净缓存，不能在此环境pip重装/卸载torch。

## 正在运行

服务器：outputs/reward_separation_20261129_v1，对应远端/root/consdag_audits/pure-function-constraint-reward-GRPO-20261129-v1。四臂固定24更新、每臂384rollout，基线+四臂360评测；只更新规划器。2026-11-29 12:10 CST前三臂训练完成，第三臂评测中。完成后使用fetch_reward_separation_metrics.py取回小文件及核SHA，再用本机py310运行audit_reward_separation.py。不要重复deploy。

本机：outputs/compiler_reward_separation_20261129_v2，12:12:46 CST启动，启动器PID80424，实际runner PID56912。使用既有0.6B SFT、96训练行、216评测行，基线+四臂共1080评测；四臂各24更新/384rollout。py310环境与GPU锁启动；run.stdout.log/run.stderr.log及results/state.json为状态入口。

本机v1在正式训练之前发现PEFT0.17.1第二adapter载入时bf16转换使reference偏离初始SFT，预检阻止启动。全部注册和诊断保留于v1；独立v2仅修复参考权重精确载入，未更改数据、预算、奖励或门槛。v2真实GPU预检通过：224可训练张量改变，reference不变，峰值分配1.74GB。源码提交0308da4与0fffb09。服务器PEFT0.22.0的CPU同路径检查完全相同，四臂首步KL均0；未发现同一问题。

尚不能宣布奖励分离提高了规划或解析；必须等待四臂完整逐输出回放，分别报告功能、约束、N保持及同预算差异，再按冻结门槛决定扩seed。旧已曝光切分只是探索面板，不称新盲测。

每小时consdag-2实际状态PAUSED，保留当前会话，不擅自恢复；旧日志ACTIVE描述是历史状态。

## 12:42 CST 最新状态（优先于上文启动记录）

①三seed旧结果已全量重算：15,300条、15个seed/split，全部解析与执行指标一致、0差异。报告contribution1_reuse_replay_20261129.md，输出contribution1_reuse_replay_20261129_v1。

②服务器首轮四臂已完成：360评测、1536rollout，完整回放通过。safe四臂均34/48（SFT31/48）、功能71/72、N保持24/24；faithful分别28/27/27/28（SFT29）。分离未胜合并，next_seed_gate=false。完整报告reward_separation_readout_20261129.md。原冻结审计器须用服务器Python3.12运行，原因是本机Python3.10求和导致1.33e−15精度差；没有改评分或容差。audit_reward_on_training_runtime.py已执行成功；不要再deploy原实验。

后继服务器实验已部署，12:41:16取得锁运行：/root/consdag_audits/active-channel-reward-GRPO-20261129-v1；waiter362581/worker362592；本地outputs/active_reward_20261129_v1。只对有变化的通道求平均，active_plain/active_whiten两臂；同96训练行、72评测、各384rollout/24更新，复用前序已冻基线。提交28d86e3，协议active_reward_protocol_20261129.md。manage_active_reward.py仅status，不要再次deploy。完成后fetch_active_reward_metrics.py只取小结果，再audit_active_on_training_runtime.py原审计器CPU回放；审计需前序audit哈希与首批样本一致。两新臂没有结果前不称有效。

本机v2已完成SFT216/216，12:41:53第一臂10/24更新、160rollout，进程56912仍运行，GPU54%/6638MiB。前40组没有组内奖励变化（其中一组所有样本均0.75），提示原训练集已高度拟合，但只属阶段诊断，尚未看完整四臂。reward日志中约−1e−10的KL来自浮点抵消，不作为负KL收益。维持冻结运行和完整结果。

## 2026-11-29 16:05 CST 状态更正（优先于上文运行快照）

三项研究主线继续固定。共同环境版本与双端CPU行为核验已通过：Python 3.10.19、27项共享依赖版本完全一致，torch 2.5.1/cu124、transformers 4.57.1、peft 0.17.1，cuDNN 90100；`pip check`通过。双端同SHA测试验证初始policy/reference参数及输出一致，更新后仅policy改变，reference/base保持不变；有效采样temperature=1、top_p=1、top_k=0，生成scores与同次原始logits一致。报告`common_environment_alignment_20261129.md`和`outputs/environment_alignment_20261129_v1/alignment_summary.json`为依据。服务器新入口为`/root/autodl-tmp/consdag-envs/py310-torch251-cu124-v1/bin/python`，本机为`.venv-consdag-4060-py310/Scripts/python.exe`。操作系统、驱动和GPU仍不同，不宣称跨硬件逐位一致；环境对齐及CPU通过不代替真实模型CUDA检查。

③数据再次确认通过：v5 16,050条、v6 17,100条原验证器均PASS，全部数据SHA与冻结清单和既有训练记录一致；247,927计划、346,517约束判断重跑0差异，48项测试通过。人工语义审核按2026-11-29当前会话用户确认记为`passed_user_confirmed`，不再以旧`pending`/`exported_not_reviewed`历史快照阻塞实验；没有据此虚构审阅人数、样本数或一致率。依据为`dataset_reconfirmation_20261129.md`及`outputs/dataset_reconfirmation_20261129_v1/human_semantic_confirmation.json`，①③原成果继续复用。

②服务器active两臂已于13:07:40 CST完成，新增768 rollout、48更新、144评测；12个小结果文件共12,523,254字节SHA一致。旧训练Python3.12.3上CPU运行未修改的冻结审计器，状态`complete_replay_verified`，首批与原merged_plain一致。active_plain和active_whiten均F71/72、safe34/48、N保持24/24、faithful26/48；相对对应merged/separate的safe、F、N增益均0，faithful损失1–2条；`next_seed_gate=false`，不扩本配方种子。每臂96组中67无变化、22单通道变化、7双通道变化，不把该负结果扩大为否定奖励分离方向。报告`active_reward_readout_20261129.md`；该批为旧环境延续，不能与新共同环境结果硬拼同预算对照。13:08:58服务器GPU释放是当时快照，不表示当前仍空闲。

②本机v2已在12:57:20 CST按采样协议错误停止，`outputs/compiler_reward_separation_20261129_v2/protocol_failure.json`状态为`stopped_protocol_mismatch`。transformers4.57.1把构造配置中的temperature1/top_p1替换成模型默认0.6/0.95；实际采样与未作温度及截断调整的概率计算不一致。全部历史产物保留，不能作为temperature=1、top_p=1（T1）的有效GRPO对照或解析收益证据；其低多样性也不能推断T1下无训练信号。上文“仍运行/维持完整四臂”的指令失效，不恢复v2。详见`compiler_sampling_audit_20261129.md`。

v3修复协议与代码已准备，最终调用显式覆盖采样参数并核验生效配置，保留原模型/数据/预算/奖励及停止门槛。**截至本条写入，v3未启动，待真实模型CUDA检查及主任务运行证据**；CPU环境通过、协议文件存在均不等于训练已开始。收到真实预检/启动记录后再追加PID、时间、进度和结果，不预报成功；v2故障输出不混入v3结果表。本次仅补记文档，没有操作GPU或更改训练文件。

## 2026-11-29 16:12 CST：真实CUDA通过，v3已启动基线评测

双端真实Qwen3-0.6B/v5 seed42模型CUDA采样和一次更新检查已通过，补齐上一条的待检项。模型、adapter、tokenizer、公开样本SHA及提示/指定completion token一致；有效temperature1/top_p1/top_k0，生成scores与同次原始logits最大差0；各224个policy张量更新，reference不变。跨机相同teacher-forcing序列的logp最大绝对差0.4998893738（平均0.1062389374），仅作实测描述，不称数值相同、不事后补设通过阈值。详见`common_real_cuda_parity_20261129.md`及`outputs/environment_alignment_20261129_v1/real_cuda_comparison.json`。这是运行正确性检查，不是奖励分离收益实验。

本机`outputs/compiler_reward_separation_20261129_v3`于16:09:50 CST实际进入运行，`results/state.json`为running、PID82324；job管理PID82504，`job_state.json`登记registration SHA为`ccdf6852c9b9dc252751fd7a47e9c8f64f98473fdcbbbe8192881bdba8f66579`，已与文件实算一致。`panel_identity_receipt.json`确认v2/v3四份训练/评测面板SHA完全一致；`smoke.json`为PASS、224张量更新且reference不变。当前主任务确认仍在SFT基线评测，不能将job字段`training`解释为正式四臂参数更新已完成，也不能提前报解析提升。完成后按安排自动执行逐输出/奖励/优势回放审计，取得完成和审计证据后再发布比较；不要重复启动v3。

服务器4B零更新训练信号普查仍待部署，当前没有该任务的实际进度，不将计划写成已运行。三个创新点和所有冻结门槛保持不变；v2故障输出继续排除在T1及v3有效比较之外。
