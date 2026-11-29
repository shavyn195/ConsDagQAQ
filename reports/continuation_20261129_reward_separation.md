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
