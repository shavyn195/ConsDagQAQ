> 当前入口为 [V13 真实编辑与独立世界对照](docs/REPRODUCTION_V13.md)。另见 [V12 环境与基准](docs/REPRODUCTION_V12.md)。
> 历史记录见 [V11 本机验收、失败样本与正式命令](docs/REPRODUCTION_V11.md)。更新了损失归一化、断点检查和评测恢复逻辑。正式 RT-MED 清单尚缺，未做 A800 验证。
> [V10 论文核对和数据审计](docs/REPRODUCTION_V10.md) · [V9 教师与训练对照](docs/CM_CC_REPRODUCTION_V9.md) · [V7 公式对照](docs/PAPER_ALIGNMENT_V7.md)。下方为历史记录。

# 旧版执行口径（2026-12-23）

正式数据与运行根已升级，请先阅读 [v4 验收与命令](docs/PAPER_ALIGNMENT_V4.md)。`scripts/run_reproduction.py` 生成 seeds 0/1/2 的训练、消融及已接外部评测计划；`--execute` 才执行。服务器 GPU 尚不可用，不应把计划当作结果。CIPT 同工作流主比较/机制三组对照及其余 LLM judge benchmarks 尚未完成。

以下为历史实验计划，旧数据规模/路径不再生效。

---

# 实验计划（CIPT/EXPERIMENT_PLAN.md）

> 2026-12-22 更新：执行口径以 [paper_alignment_v2](docs/PAPER_ALIGNMENT_V2.md) 为准。新编排隔离设备/模式/seed，CIPT 默认 predicted，生成评测与候选偏好分开报告；canonical-only 版本省略 invariance/noinv。下文中的旧路径及 evidence-conditioned 完整方法是历史计划或未来工作，不表示当前已完成。同任务移植与等预算机制对照仍是 CIPT 主比较的前置条件。

> 目标硬件：A800-80GB 单卡（¥5.59/时）。本阶段只开发代码，下表 GPU 时长为**估算**，租卡后先跑 `--stage smoke`（≤30 分钟）用实测速度修正。
> 更新：2026-12-21。

## 1. 运行顺序

| 阶段 | 在哪里 | 做什么 | 入口 |
|---|---|---|---|
| 开发（无卡/CPU） | 开发机 / 服务器无卡模式 | 单元测试、数据合成、dry-run、同步代码 | `python scripts/run_tests.py all`；`python scripts/sync_to_server.py` |
| GPU 冒烟（≤30 分钟） | A800 | 三条线各跑 8 步，验证环境、显存、端到端 | `bash run_all.sh --stage smoke --device a800` |
| 缩减探针 | A800 | CM-DPO：1 seed 跑通并看 held-out PR；CC-OPD：缩减规模看 reward 趋势；据此定正式规模 | `bash run_all.sh --stage cmdpo --device a800` 等 |
| 正式实验 | A800 | 三方法 + 消融 + 对照，≥3 seeds | `bash run_all.sh --stage all --device a800` |

冒烟通过的标准：三线各 8 步无报错、loss/reward 有限、adapter 与 optimizer state 已保存并能续训。

## 2. 并行策略（单卡下的现实并行）

| 类别 | 任务 | 方式 |
|---|---|---|
| CPU 可并行（与 GPU 训练同时进行） | DCCG 数据合成、CIPT 配对构造、HIR 渲染、评测预处理、compiler 指标统计 | `nohup` 后台，或无卡模式提前完成 |
| GPU 串行 | SFT → DPO / PPO / CIPT 训练 | 必须串行；同一时刻只跑一个训练 |
| 训练间隙 | 批量推理评测（greedy 解码 / vLLM 批处理） | 每个训练阶段结束后立即评测，再启动下一个训练 |
| 可放后台 nohup | 全部训练与评测（`run_all.sh` 自带 fail-fast 与断点） | 日志在 `logs/<stage>/<timestamp>/`，TensorBoard 6006 |
| 需要盯守 | 冒烟阶段、每个正式 run 的前 10 步（看 loss 是否有限、显存是否够） | 看完再放手 |

## 3. checkpoint / 断点续训

- 每个训练每 10% 进度保存一次：LoRA adapter + optimizer state + scheduler state + step（`common/training.save_checkpoint`），**不保存全参 checkpoint**。
- 中断后重新执行同一命令，自动从最近 checkpoint 继续（`load_checkpoint`）；`run_stage.py` 对已完成且代码未变的步骤自动跳过。
- 只保留最优与最后一个 checkpoint（评测后按 held-out 指标保留最优 adapter）。

## 4. 多 seed 与统计要求

| 实验 | seeds | 报告 | 检验 |
|---|---|---|---|
| 主对比：CIPT vs CM-DPO vs CC-OPD（移植到 CIPT 任务） | ≥3 | mean ± std | 配对 bootstrap（按样本重采样 10,000 次）或 t 检验，报告 p 值与效应量 |
| 关键消融：去 flip margin、去 invariance | ≥3 | mean ± std | 同上 |
| 次要消融：去 paired DPO、λ 敏感性、ρ 敏感性 | 1（趋势） | 点估计 | 不做显著性声明 |
| CM-DPO / CC-OPD 各自复现的数值对齐 | 1–3 | 绝对差 | 与论文差 ≤5 个百分点视为方向一致，否则分析原因 |

## 5. 公平比较协议（强制）

1. **同 backbone**：CIPT、CM-DPO、CC-OPD 在 CIPT 工作流任务上统一使用 Qwen3-4B-Instruct-2507（或统一的 LoRA backbone），LoRA rank=16 / alpha=32 对齐。
2. **同 benchmark**：CIPT 的 held-out 配对集（翻转准确率 acc_0 / acc_1 / both）与工作流可行性通过率；三方法用同一评测集、同一执行器。
3. **等数据量**：三方法训练样本数相同（CIPT 配对样本；CM-DPO 用同一批配对作为 (chosen, rejected)，严重度取约束违反数；CC-OPD 用同一批工作流的请求做蒸馏，约束为 compiler 输出）。
4. **等训练预算**：相同的 optimizer step 数与有效 batch（32）；训练 token 数在文档中列表声明。
5. **同解码参数**：评测统一 greedy（T=0）；CC-OPD 训练期 rollout 保持 T=1.0 / top-p=1.0（论文设置），但评测与其它方法一致。
6. CM-DPO 与 CC-OPD 在各自官方 benchmark（TravelPlanner / IFEval 类）上的结果只作**辅助证据**，不作为"CIPT 更好"的论据。

| 方法 | LoRA rank/alpha | 有效 batch | 训练 token 数（对齐方式） | epochs/steps |
|---|---|---|---|---|
| CIPT | 16/32 | 32 | 与配对样本量一致（SFT 预热同额） | 与下行一致 |
| CM-DPO（移植） | 16/32 | 32 | 同上 | 同 CIPT 的 step 数 |
| CC-OPD（移植） | 16/32 | 32（每 step 32 条工作流响应） | 同上 | 同 CIPT 的 step 数 |

## 6. 机制对照实验（排除"数据增量"解释，强制）

等样本量三组对照，数据量相同：

| 组 | 数据 | 标签 | 目的 |
|---|---|---|---|
| (a) 普通偏好对 DPO | 同一工作流的 a/b 对，但约束上下文相同（不做干预） | 可行性 | 检验"只是多了偏好数据"的解释 |
| (b) 随机约束扰动 + DPO | 约束随机改动（不保证翻转），不用 flip 标签 | 可行性 | 检验"任意约束变化"是否足够 |
| (c) 完整 CIPT | 验证器确认的单约束干预 + flip margin + invariance | 翻转 | — |

若 (c) 不显著优于 (a)(b)，必须如实报告"收益不来自 intervention-certified reversal"。(a)(b) 通过 `cipt/scripts/run_cipt.py --no-flip --no-inv` 与随机扰动数据（`pairs.synthesize` 的 `random` 模式，待实现，列入下一步）构造。

## 7. 裁判循环性隔离

- 执行器 + 约束检查器既是训练标签来源又可能被用作评测裁判。评测阶段使用**独立裁判**：gold 约束（compiler 输出被 gold 替换）与人工抽检 ≥100 条配对样本（核对 a/b 可行性标签）。
- 统计 compiler 相对 gold 的精确率/召回率（`compiler_metrics`）与假翻转率：在预测约束下"看似翻转"但 gold 下不成立的样本占比（`retention.json` 的丢弃率与其分母）。
- 人工抽检结果写入 `cipt/docs/`（GPU 阶段完成）。

## 8. OOD 与敏感性

| 实验 | 设置 | 指标 |
|---|---|---|
| OOD：未见约束组合 | 训练只用 forbid/must_use 干预，评测只用 ordering 干预（或反之） | 翻转准确率 |
| OOD：新任务世界 | 评测使用不同随机种子的工具目录（成本/时长/角色分布不同） | 翻转准确率、可行性通过率 |
| λ 敏感性 | µ ∈ {0.5, 1, 2}，λ_f ∈ {0, 0.5, 1, 2}，λ_i ∈ {0, 0.5, 1, 2} | 翻转准确率曲线 |
| ρ 敏感性（CC-OPD） | ρ ∈ {0.25, 0.5, 1.0} | reward / 评测分 |
| 失败案例定性分析 | 各抽 ≥50 条失败样本，人工归类 | compiler 错标 / verifier 漏检 / 搜索失败 各占比 |

## 9. run_all.sh 接口

```bash
bash run_all.sh --stage {demo|smoke|cmdpo|ccopd|cipt|eval|all} --device {rtx4060|a800} [--force] [--with-teacher] [--seed N]
```

- `--stage demo`：本机 4060（tiny 模型）；`smoke` 起为 A800 配置（每步 8 个 optimizer step）。
- 预检：环境 lock（默认告警，`--strict-lock` 升级为失败）、GPU、磁盘（系统盘 >80% 报警、数据盘预算与余量）、代码 hash；任一失败不启动训练。
- 幂等：`runs/<stage>/<step>.done` 记录代码 hash，已完成且代码未变的步骤跳过；训练内部按 checkpoint 续训。
- 日志：`logs/<stage>/<timestamp>/<step>.log` + TensorBoard（自动在 6006 端口启动）。

## 10. 预算表（估算，¥5.59/时）

| 项 | 估算 GPU 小时 | 说明 |
|---|---|---|
| 冒烟 smoke | 0.5 | 三线各 8 步 |
| CM-DPO 探针 + 数值对齐（1 seed） | 4 | SFT ≈1.4h + DPO ≈1.6h + 评测 0.5h（Qwen3-4B LoRA，seq 2048，batch 32；backbone 偏离论文见 deviation A20） |
| CM-DPO 正式（3 seeds，含 vanilla DPO 对照） | 18 | 每次 ≈4h，另加 DPO 对照 |
| CC-OPD 缩减探针（1 seed）：256 轨迹/step × 150 步 | 11 | 每步 rollout + teacher 打分 ≈4.5 分钟（待实测） |
| CC-OPD 对照 vanilla OPD（1 seed） | 11 | 同规模 |
| CC-OPD 正式（3 seeds × 2 方法） | 66 | 同探针规模 |
| GRPO-IR teacher 自训（可选） | 10 | 500 步，64×8 rollout |
| CIPT：compiler + planner SFT + 训练（1 seed） | 3 | 4B 模型，配对样本 1500 |
| CIPT 消融（去 flip / 去 inv / 去 pair）+ 机制对照 (a)(b) | 15 | 各 1 seed |
| 三方法主对比（3 seeds） | 27 | 每方法每 seed ≈3h |
| OOD + λ 敏感性 | 10 | 1 seed 网格 |
| 合计（不含可选 teacher） | ≈166h ≈ ¥928 | 含 teacher ≈176h ≈ ¥984 |

若预算紧张，优先级：冒烟 → CM-DPO 探针 → CIPT 主对比（3 seeds）→ CC-OPD 探针 → 消融。论文原始规模（CC-OPD 1024 轨迹 × 1500 步 ≈ 450 GPU 小时/次）不做。

## 11. 风险与回滚

| 风险 | 触发条件 | 回滚方案 |
|---|---|---|
| CC-OPD teacher 自训超预算 | GRPO-IR 10h 内 reward 无上升 | 降级为 self-distillation（teacher = student 初始权重），记录偏差（B2） |
| CM-DPO LoRA 学习率过小 | DPO 阶段 acc 无变化 | `lora.lr_scale` 调到 10/100 重跑探针，记录（A15） |
| CM-DPO 数据合成超预算 | 接受率 <40% | 缩减样本量或放宽破坏层级，记录（A3） |
| verl/vLLM 与 CUDA 13 镜像不兼容 | vLLM 导入失败 | 自动退回 HF generate（B8）；评测时间变长 |
| flash-attn 编译失败 | 租卡后编译报错 | 保持 SDPA（hardware/a800/device.yaml 默认） |
| 显存不足 | OOM | 减小 per_device_batch 等比增大 grad_accum → 开启梯度检查点 → 缩短 max_len |
| 数据盘不足 | 预检 free_gb < 5 | 扩容至最多 76GB；仍不足则先汇报（磁盘上限规则） |
| 系统盘 >80% | 预检失败 | 清理 pip 缓存、把 HF_HOME 移到数据盘 |
