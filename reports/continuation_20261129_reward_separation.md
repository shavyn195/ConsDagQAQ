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
