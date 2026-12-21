# CIPT 统一代码底座决策

## 结论：选 **CM-DPO 线**（`cmd-dpo/cmdpo`）作为 CIPT 的统一代码底座。

评估时间：2026-12-21（① CM-DPO 与 ② CC-OPD 的核心机制均已实现并通过单元测试之后）。

## 评估维度

| 维度 | CM-DPO 线 | CC-OPD 线 | 结论 |
|---|---|---|---|
| 任务域与 CIPT workflow planning 的接近度 | 面向**带硬/软约束的序列决策**（旅行计划 = 带约束的 itinerary），约束有符号验证器、违反有严重度；与 CIPT 的"约束下工作流规划 + 验证器判翻转"同构 | 面向**单轮指令跟随**（IFEval 类），约束是文本 rubric，无序列决策、无执行器 | CM-DPO 更接近 |
| 训练框架与 CIPT 目标的匹配度 | 离线成对偏好 + 冻结 reference 的 DPO 框架；CIPT 的 Eq.5–7（paired DPO + flip margin + JS invariance）正是建立在该框架上，`cm_dpo_loss` 可直接扩展 | 在线 RL（rollout → teacher 多上下文打分 → token 级 PPO）；CIPT 不需要在线 rollout，且 PPO 的方差对 CIPT 的"配对翻转"信号没有帮助 | CM-DPO 更易扩展 |
| 单卡适配成本 | policy + frozen reference 两个模型，无 rollout、无 vLLM 依赖，显存与时间可控 | 每条响应需 teacher 在 \|C\|+1 个上下文上前向，再加 rollout 与 PPO；单卡吞吐是主要瓶颈，且官方 verl/vLLM 栈与 CUDA 13 镜像不兼容 | CM-DPO 成本更低 |
| 可复用组件 | schema 严格解析、符号验证器 + 严重度、最小编辑配对构造、SFT→DPO 两阶段训练、断点续训 | HIR 渲染、LOO 打分、token 级 PPO（CIPT 不使用） | CM-DPO 可复用最多 |

## 具体复用方式

- `cipt/ciptlib/objective.py` 在 `cmdpo/objective.py` 的 `dpo_delta` 基础上实现 Eq.5–7；训练循环复用 `common/training.py`（优化器、梯度累积、LoRA adapter + optimizer state 断点）。
- `cipt/ciptlib/train.py` 复用 CM-DPO 的"冻结 reference + LoRA policy"两阶段结构：先训 compiler（LoRA SFT），冻结后再训 planner。
- 公平比较：CM-DPO 与 CC-OPD 作为 baseline 移植到 CIPT 的工作流任务与数据上（见 `EXPERIMENT_PLAN.md`），各自官方 benchmark 的结果只作辅助证据。

## 不选 CC-OPD 线的原因

CC-OPD 的核心价值在 token 级反事实 reward shaping，它依赖在线 rollout 与 teacher 多次打分，这与 CIPT 的离线配对范式不兼容；若以其为底座，CIPT 的三个组件都要在 PPO 循环内重新实现，且单卡成本显著更高。
