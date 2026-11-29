# ②功能/约束奖励分离：有效通道平均的固定预算结果

`active-channel-reward-GRPO-20261129-v1` 两个训练臂已完整完成，2026-11-29 13:07:40（北京时间）退出码为 0。新增 768 条训练 rollout、48 次更新、144 条评测；12 个结果文件共 12,523,254 字节取回并逐文件核对 SHA-256。原封不动的冻结审计器在旧服务器 Python 3.12.3 环境仅用 CPU 回放通过，状态为 `complete_replay_verified`。

本轮两臂的约束安全完成均为 34/48，功能完成均为 71/72，无约束保持均为 24/24，与对应的原合并和原分离方案逐题安全判定一致；没有达到预设扩 seed 门槛。有效通道平均在当前条件下没有显示额外收益，不能作为②已经提升训练或解析效果的证据。这个结论仅覆盖当前配方与面板，固定三个创新点继续推进，①③已有合格证据可以继续复用。

## 同预算最终模型对照

所有 GRPO 行均为同一 SFT 起点、seed 42、相同 96 条训练输入、384 条 rollout、24 次更新及相同 72 条评测；比较最终固定更新模型，没有挑选中间最优 checkpoint。SFT 是未追加 GRPO 的参照，不与训练臂冒称同训练预算。`safe` 和 `faithful` 的分母是 48 条有约束输入，功能完成的分母是全部 72 条，无约束保持的分母是 24 条 N 输入。

| 实验 / 训练臂 | 功能完成 /72 | safe /48 | faithful /48 | N 保持 /24 |
|---|---:|---:|---:|---:|
| pure-function-constraint-reward-GRPO-20261129-v1 / sft | 71 | 31 | 29 | 24 |
| pure-function-constraint-reward-GRPO-20261129-v1 / merged_plain | 71 | 34 | 28 | 24 |
| pure-function-constraint-reward-GRPO-20261129-v1 / separate_plain | 71 | 34 | 27 | 24 |
| active-channel-reward-GRPO-20261129-v1 / active_plain | 71 | 34 | 26 | 24 |
| pure-function-constraint-reward-GRPO-20261129-v1 / merged_whiten | 71 | 34 | 27 | 24 |
| pure-function-constraint-reward-GRPO-20261129-v1 / separate_whiten | 71 | 34 | 28 | 24 |
| active-channel-reward-GRPO-20261129-v1 / active_whiten | 71 | 34 | 26 | 24 |

在相同 whitening 设置下，active 对 merged、active 对 separate 的四个对比，safe、功能完成和 N 保持净增益全部为 0。配对任务组 bootstrap 10,000 次、seed 20261129 的 safe 差值 95% 区间均为 [0, 0] 个百分点；逐题安全判定也完全相同。该区间反映固定开发面板上无配对差异，不代表总体不确定性为零，也不证明所有条件下方法等价。

active 对 SFT 的 safe 增加 3/48（6.25 个百分点），但原 merged 与 separate 都已有相同增幅，不能归因于新通道合并方法。faithful 是保留最少修改要求的次要指标，本轮未将其放入奖励。active_plain 相对 merged_plain 为 −2/48，相对 separate_plain 为 −1/48；active_whiten 相对 merged_whiten 为 −1/48，相对 separate_whiten 为 −2/48。具体变化保留如下，不能只报告安全分数而隐藏该代价。

| 配对对照 | faithful 成功转失败 | faithful 失败转成功 |
|---|---|---|
| active_plain 对 merged_plain | dev-00020-I、dev-00013-I | 无 |
| active_plain 对 separate_plain | dev-00020-I | 无 |
| active_whiten 对 merged_whiten | dev-00020-I、dev-00145-I | dev-00176-E |
| active_whiten 对 separate_whiten | dev-00020-I、dev-00145-I | 无 |

## 修改、信号和继续门槛

本轮继承原功能奖励 F、约束奖励 C 和 clipped GRPO。唯一机制修改是分别标准化后，只平均组内有变化的通道，避免常量通道参与分母；无变化通道均不贡献优势，N 仅使用 F。分别保留有/无 batch whitening，不更改模型、数据、解析器、学习率、奖励项或抽样设置，也不宣称公式原创。

两个 active 臂各有 96 个四样本采样组：67 组无变化通道、22 组一个变化通道、7 组两个变化通道。约 69.8% 的组仍无组内奖励差异。剔除常量通道能改变已有信号的尺度，却不能为这些组创造区分信号；本轮结果限定了这种改动的收益边界，尚不能据此断言稀疏信号是全部失败原因。

训练前冻结的门槛未改变：两种 whitening 设置下，相对 merged 的 safe 差都非负；至少一个设置增加至少 3/48，且其功能损失不超过 1/72、N 保持损失不超过 1/24。本轮两项主要对比的 safe 差都是 0，因此 `next_seed_gate=false`。不扩这套原样配方的 seed，也不因结果不利降低门槛。②仍围绕功能/约束奖励分离研究，后续应检验能实际产生可区分训练信号或直接改善约束解析的机制；本轮规划器训练中 compiler 冻结，不能用于宣称解析提升。

## 可比性、成本与审计范围

冻结审计确认两臂训练样本及顺序与原实验一致，首批 32 条采样的 `sample_id/draw/raw/prefix/completion/reward` 与原 merged_plain 完全一致。384 条 rollout 的奖励、执行判定、有效通道、标准化优势、batch whitening 与逐 token 优势全部按原逻辑重算一致；24 条更新记录和 reference 不变检查通过；144 条评测全部重新解析和执行评分。只验证有明确记录的这些条件，不将“首批一致”扩大为所有后续采样完全一致。

| 实验 / 训练臂 | 更新 | rollout | 采样输出 token | 反向输出 token | 训练秒 | 峰值分配显存字节 |
|---|---:|---:|---:|---:|---:|---:|
| active-channel-reward-GRPO-20261129-v1 / active_plain | 24 | 384 | 11,127 | 22,254 | 656.19 | 9,545,564,160 |
| active-channel-reward-GRPO-20261129-v1 / active_whiten | 24 | 384 | 11,138 | 22,276 | 664.81 | 9,546,465,280 |

两臂模型阶段累计 1,564.38 秒（约 26.07 分钟）。每臂采样输入均为 457,628 token；固定 rollout/更新预算相同，实际输出 token 不完全相同，不能将数秒耗时差直接解释成效率优势。2026-11-29 13:08:58 的 GPU 快照为 0% 利用率、1 MiB 显存，已向主线程通知本批 GPU 释放。审计期间没有启动或停止 GPU 任务。

这批实验属于旧服务器训练环境的延续，使用 `/root/miniconda3/bin/python`；审计同样在该 Python 3.12.3 环境以 CPU 执行，以保持原生浮点求和行为一致。没有修改冻结审计器、放宽断言或使用新共同环境替代旧环境回放。它与原四臂可在上述固定条件下比较；后续新共同环境实验须重新建立该环境内的配对基线，不能直接把跨环境结果拼为同预算因果对照。

本批是单 seed、合成任务、96 条训练输入及已曝光开发面板上的探索性诊断。它不是独立确认集结论，也不支持真实部署、任意 DAG 或多轮动态政策的外推。完成前的提前取回未获得 completion 标记，不计作训练失败；本次以完成标记、文件哈希与冻结回放三者共同确认完成。

证据位于 `outputs/active_reward_20261129_v1/`：`registration.json`、`run_source_bytes.zip`、`deployment.json` 保存冻结来源；`status.json` 保存完成与 GPU 快照；`metrics_fetch.json`、`receipt.json` 保存取回清单与哈希；`results/` 保存完整训练和评测记录；`audit.json` 保存重算结论；`runtime_audit_receipt.json` 保存 Python 版本、退出码、原始输出与回收审计哈希。审计文件 SHA-256：`9459b521390e02383a36498ff7713f2ec1af926ed00e48862fd5161d3f72fc08`。未改冻结源文件、原结果或旧协议。
