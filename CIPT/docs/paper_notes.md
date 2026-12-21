# 三篇论文精读笔记（CIPT/docs/paper_notes.md）

> 事实来源：`CIPT/papers/` 下三篇论文全文（页码/公式号以 PDF 原文为准）。本文件是后续 `CODE_AUDIT.md`、`REPRO_NUMBERS.md`、`deviation_log.md` 的唯一依据。凡论文未说明的细节，均明确标注"论文未说明"并给出自行决策。

---

## A. CM-DPO（arXiv 2610.09219v1，"CM-DPO: Constraint-Margin DPO for LLM Planning"，PayPal AI Lab）

### A.1 方法与公式（逐符号）

| 项 | 论文出处 | 内容 |
|---|---|---|
| 约束画像 | §3 Def.1 (p.3) | `p = ⟨C_hard, C_soft, K_local⟩`；`V_hard,j: Y×C_hard×K_local→{0,1}`；`S_soft: Y×C_soft×K_local→[0,1]` |
| 排序规则 | §3 (p.3) | `y ≻ y'` iff `H(y)>H(y')`，或 `H` 相等且 `S̄(y)>S̄(y')`（字典序），`H(y)=Σ_j V_hard,j(y)` |
| 违反严重度 | Eq.3 (p.4) + App.12.2–12.3 (p.13) | 每条约束归一化：`δ_j = min(1, raw_j / τ_j)`；权重 `w_j = 1/|C_hard|`（均匀；App.22 表明按严重度频率加权无显著差异）；τ 常数：cost 84 USD、time 38 min、pace 1 city、retail budget 138 USD、feature 1、compat 1 |
| 连续 margin | §5.1 (p.6) | `m_c = tanh(λ·ΔV(y_l))`，`λ>0` 控制灵敏度 |
| 硬约束项 | Eq.5 (p.6) | `L_hard = −E[log σ(Δθ − γ·m_c)]` |
| DPO 隐式奖励差 | Alg.2 (p.5) | `Δθ = β_d·[log π_θ(y_w|x) − log π_ref(y_w|x) − log π_θ(y_l|x) + log π_ref(y_l|x)]` |
| 软约束项 | Eq.6 (p.7) | `L_soft = −log σ(Δθ)·(S̄(y_w) − S̄(y_l))_+`，`(·)_+ = max(0,·)` |
| 合并 | Eq.7 (p.7) | `L_CM = L_hard + α·1[V_hard(y_w)=1]·L_soft` |
| 训练流程 | §5.4 + Alg.2 (p.5, p.7) | Stage 1 SFT（含 reasoning trace 的 gold 轨迹）；Stage 2 从 **SFT checkpoint** 初始化，**去掉 reasoning trace**，frozen reference 即该 SFT checkpoint |
| 数据管线 | §4 + Alg.1 (p.4–5) | DCCG 程序化约束画像 → π_aux 逆向查询 → π_base=GPT-4o-mini 生成 y_l → π_ref=o3-mini 做 RT-MED 最小编辑得 y_w → 符号验证器筛选：`V_hard(y_w)=1 ∧ ∃j: V_hard,j(y_l)=0` |
| 输出 schema | App.12.1 (p.12) | `<plan>{...JSON...}</plan>`；`plan := {items:[item,...], total_stated_cost, destinations_visited}`；`item := {name, type∈{flight,hotel,restaurant,activity}, day, start_time?, end_time?, stated_price, db_lookup_key}`；**禁止 LLM 重解析**，schema 失败即记为解码失败 |
| 成本校验 | App.12.2 (p.13) | 用 `K.lookup(i.db_key).price` 真值而非 stated_price；时间 gap = `next.start_time − current.end_time`；pace = 至少 η 个不同地点 |
| Prompt 模板 | App.13 (p.14) | 系统提示分 `=== HARD CONSTRAINTS ===` / `=== SOFT PREFERENCES ===` / `=== GROUND TRUTH DATABASE ===` 三段；逆向查询禁止出现数字；RT-MED 要求只改造成违反的实体 |

### A.2 超参数（Table 1, p.7）

| 参数 | 符号 | 值 |
|---|---|---|
| DPO 温度 | β_d | 0.1 |
| 灵敏度 | λ | 0.01 |
| margin 强度 | γ | 1.5 |
| 软约束权重 | α | 0.3 |
| 学习率 SFT / DPO | — | 2e-5 / 5e-7 |
| batch / epochs | — | 32 / 3+1（SFT 3 epoch，DPO 1 epoch） |

论文未说明：optimizer、scheduler、warmup、梯度裁剪、最大序列长度、LoRA 配置（原文为全参训练，无 LoRA）。自行决策见 `docs/deviation_log.md`。

### A.3 数据（§6.1, Table 2, p.7）

- 15,000 对已验证偏好对：travel 8,400 + retail 6,600；原始生成 14,200 / 11,800，接受率 59.2% / 55.9%；平均 token 差 34 / 29；平均 ΔV(y_l) $87 / $142。
- 生成模型：π_base = GPT-4o-mini，teacher = o3-mini，API 成本约 $320（App.21）。
- 合成 KB（App.11）：航班价格对数正态 µ=$180,σ=0.5；酒店 µ=$130,σ=0.6；活动 µ=$40,σ=0.8；48 城市确定性距离矩阵。
- 污染审计（App.15.4）：合成数据与三个 benchmark 的最大 8-gram 重叠均为 0.0%。

### A.4 评测协议（§6.2–6.4, p.7）

- Benchmark：TravelPlanner 验证集 180 题（App.15.1 明确只用 validation split，test 标签不公开）、NaturalPlan 200 题（meeting scheduling）、PlanBench Blocksworld 150 题（OOD）。
- 指标：PR（通过全部硬约束）、DR（可解析率）、SR（schedule rate）、S̄（可行计划上的软约束分）。
- 解码：greedy，T=0。
- 硬件：4×A100 80GB + DeepSpeed ZeRO-3；SFT ≈4h，CM-DPO ≈2.5h。

### A.5 主结果数值（逐项抄录）

Table 3（p.8），greedy T=0：

| 方法 | TravelPlanner PR↑ | DR↑ | S̄↑ | NaturalPlan SR↑ | 延迟↓ |
|---|---|---|---|---|---|
| Zero-Shot (Llama-3-8B) | 1.3 | 35.4 | — | 18.5 | 2.1s |
| Zero-Shot (GPT-4o) | 39.8 | 88.3 | 0.61 | 68.4 | 5.4s |
| MAS (LRPlan w/ GPT-4o) | 89.4 | 98.1 | 0.72 | 95.1 | 28.5s |
| L3-SFT | 35.6 | 76.2 | 0.48 | 52.8 | 2.1s |
| Full Rewrite + DPO | 64.1 | 88.5 | 0.53 | 71.3 | 2.2s |
| RT-MED + DPO | 78.3 | 92.1 | 0.57 | 82.7 | 2.1s |
| Full Rewrite + CM-DPO | 72.6 | 90.8 | 0.55 | 76.9 | 2.2s |
| SynPlan-8B（RT-MED + CM-DPO） | 89.2 | 95.4 | 0.64 | 93.4 | 2.1s |

注：正文与 Table 11 报 SynPlan-8B TravelPlanner PR 为 89.4（161/180），Table 3 为 89.2，两处数值不一致，以 Table 3 为主并在此记录。

Table 5（p.9，PlanBench Blocksworld 零样本迁移 Acc）：Zero-Shot Llama-3-8B 12.8；GPT-4o 58.2；L3-SFT 28.4；Full Rewrite + DPO 31.5；SynPlan-8B 67.4。

Table 6（p.9，TravelPlanner PR 对 λ、γ 的敏感性，列为 γ=0.5 / 1.5 / 3.0）：

| λ | γ=0.5 | γ=1.5 | γ=3.0 |
|---|---|---|---|
| 0.005 | 81.4 | 84.7 | 83.1 |
| 0.01 | 84.9 | 89.2 | 87.8 |
| 0.02 | 83.6 | 87.1 | 82.3 |

Table 11（p.16，margin 来源消融，TravelPlanner-val，同数据同 SFT 初始化）：Random U[0,1] 65.6；Length-difference 67.8；Reward-model gap 73.3；Raw severity（未归一化）84.4；Verifier-derived normalized（ours）89.4。

Table 13（p.17，α 的影响，TravelPlanner-val）：α=0.0 PR 89.4 / S̄ 0.51；α=0.3 PR 89.4 / S̄ 0.64；α=0.6 PR 88.3 / S̄ 0.66；α=1.0 PR 86.7 / S̄ 0.68。

### A.6 开源产物

- 论文未给出官方代码仓库链接；App.15.1 称"release SynPlan-8B's decoded plans together with our evaluation scripts"，但截至 2026-12-21 的联网检索未发现公开的代码、数据或 checkpoint（检索记录见 `archive/legacy/cm_dpo_local/availability_search_20261219.json`、`docs/archive/base_reports/CC-OPD-source-audit.json`）。
- 结论：**训练数据未公开**，必须自行复现合成管线（见 `cmd-dpo` 的 `synthesis`）。

### A.7 原文硬件 vs 单卡 A800

| 项 | 原文 | 单卡 A800 适配决策 |
|---|---|---|
| GPU | 4×A100 80GB，ZeRO-3 | 1×A800 80GB；全参 → LoRA |
| 有效 batch | 32 | 梯度累积对齐到 32 |
| 训练方式 | 全参 SFT + 全参 CM-DPO | LoRA（rank/alpha 属论文未说明项） |
| 数据合成 | GPT-4o-mini + o3-mini，$320 | 规则/程序化合成优先，可选 API，见 deviation_log |
| 评测 | greedy T=0，180 题 | 相同 |

---

## B. CC-OPD（arXiv 2609.27421v1，"Counterfactual Constraint-Conditioned On-Policy Distillation"，Alibaba Group）

### B.1 方法与公式（逐符号）

| 项 | 论文出处 | 内容 |
|---|---|---|
| 任务 | §2.1 (p.2) | 查询 q + 约束集 C={c_1..c_N}，内联拼成单条自然语言指令 `inst(q,C)` |
| OPD 目标 | Eq.1 (p.2) | `L_OPD = E_y Σ_t KL(π_θ(·|h_t) ‖ P_T(·|h_t))`，`h_t=(q,C,y_<t)` |
| sampled-token KL | Eq.2 (p.3) | `KL_hat(t) = log π_θ(y_t|h_t) − log P_T(y_t|h_t)`，`r_opd_t = −KL_hat(t)`，作为 PPO 的 token 级 reward |
| 教师打分 | Eq.3 (p.4) | `ℓ(A;t) = log P_T(y_t | q, A, y_<t)`，A⊆C |
| 留一法信号 | Eq.4 (p.4) | `δ_i(t) = ℓ(C;t) − ℓ(C\{c_i};t)` |
| 聚合 | Eq.5 (p.4) | `δ(t) = Σ_{i=1}^{|C|} δ_i(t)` |
| 裁剪 | Eq.6 (p.4) | `δ̂(t) = clip(δ(t), −c, +c)` |
| 合成 reward | Eq.7 (p.4) | `r_t = −KL_hat(t) + λ·δ̂(t)` |
| 更新 | Alg.1 (p.12) | 标准 ratio-clipped PPO，ε=0.2，仅更新 student，teacher 冻结 |
| 关键设计 | §3.1 (p.4) | student 始终以完整 C 为条件；同一 rollout y 在全部 |C|+1 个 teacher 上下文间共享；只有 prompt 变化 |
| 归约性质 | §3.2 (p.4) | δ(t)=0 时严格退化为 vanilla OPD；shaping 贡献上界为 λc/token |

### B.2 超参数（Table 4, p.13，CC-OPD / vanilla OPD / 三个 OPD-aug 共用）

| 参数 | 值 |
|---|---|
| PPO clip ε | 0.2 |
| PPO epochs / mini-batch | 1 |
| Optimizer | AdamW，β=(0.9, 0.999)，weight decay 0.01，constant LR |
| Actor LR | 2e-6 |
| Prompts per verl-step × rollouts | 128 × 8 = 1024 trajectories |
| PPO mini-batch / micro-batch per GPU | 128 / 4（每 verl-step 8 次梯度更新） |
| Rollout（vLLM） | T=1.0，top-p=1.0，top-k=−1 |
| Max prompt / response length | 2048 / 1024 |
| Shaping strength λ | 2.0 |
| Clip threshold c | 5.0 |
| Constraint subsample ratio ρ | 1.00 |
| 训练步数 | CC-OPD 1,500 verl-steps（报告 step 1,500）；vanilla OPD 与 OPD-aug 训练 6,000，报告 step 3,000 |
| 优势估计 | OPD 分支：无 critic、无 GAE |
| 硬件 | 32×GPU（96GB），单 Ray 集群，verl 框架 |

论文未说明：token 级 reward 如何聚合成序列/advantage 的具体归一化方式（仅说明走 verl sampled-token OPD 分支、无 critic）。

### B.3 数据与 teacher

- 训练语料 HIR-16K：16,968 条，`(q, C, V)`；|C| 为 5–17（均值 7.25，中位数 7）；三类验证器：ifeval_like 6,998、constraint_table 3,608、llm_checker 6,362。与评测集 prompt 无精确匹配（NFKC/大小写/空白归一化后）。
- 模型对：
  - Qwen2.5：student = Qwen2.5-1.5B-Instruct，teacher = Qwen2.5-7B-Instruct 经 GRPO-IR 训练。
  - Qwen3：student = Qwen3-4B-Instruct-2507，teacher = Qwen3-4B-Instruct 经 GRPO-IR 训练（同尺寸）。
- GRPO-IR teacher 训练（Table 5, p.13）：reward = 1 当且仅当全部约束满足；group size 8；PPO epochs 1；clip 0.2/0.27；rollout batch 64，n=8，ppo batch 256；per-group mean/std 优势归一化；KL 系数 0；Actor LR 1e-6；warmup 20 步；T=0.99/top-p 0.99/top-k 100；prompt/response 2048/2048；最多 500 步；bf16。规则约束由 IFEval 式代码验证器检查，自由文本约束由 DeepSeek-V3.1 判分。
- SFT 基线：AdamW lr 1e-5，batch 128，3 epochs，FSDP-2，32 GPU。

### B.4 评测协议（App. A.6, p.14）

- 七个 benchmark：IFEval、IFBench、MulDimIF、ComplexBench、InfoBench、FollowBench、CFBench；指标为 instruction-level accuracy（全部约束满足的响应占比）。
- 解码：vLLM，T=0.6，top-p=1.0，max_tokens=4096，n=3，取三次均值；三次判分调用均解析失败的样本被剔除。
- 规则打分：IFEval、IFBench、MulDimIF 使用官方确定性验证器；报告 IFEval/IFBench 的 strict-prompt accuracy，MulDimIF 为四个难度级别的平均。
- LLM 判分：ComplexBench/InfoBench/FollowBench 用 gpt-5.4-mini-0317，CFBench 用 gpt-4o-0513。

### B.5 主结果数值（Table 1, p.6，七个 benchmark Acc %）

Qwen2.5 对（student Qwen2.5-1.5B-Instruct / teacher Qwen2.5-7B + GRPO-IR）：

| 方法 | IFEval | IFBench | MulDimIF | ComplexB | InfoB | FollowB | CFB | Avg |
|---|---|---|---|---|---|---|---|---|
| student（未训练） | 43.6 | 15.3 | 23.6 | 48.2 | 37.0 | 34.2 | 24.1 | 32.3 |
| Teacher | 80.5 | 32.1 | 70.1 | 66.7 | 52.1 | 51.9 | 51.2 | 57.8 |
| SFT | 66.7 | 21.6 | 65.4 | 50.8 | 41.9 | 38.2 | 29.6 | 44.9 |
| GRPO-IR | 54.3 | 18.6 | 36.0 | 51.1 | 39.9 | 35.0 | 27.8 | 37.5 |
| GRPO-CR | 56.6 | 19.2 | 49.0 | 52.3 | 44.1 | 39.6 | 31.4 | 41.7 |
| OPD | 70.7 | 22.8 | 69.5 | 54.4 | 43.0 | 38.7 | 34.4 | 47.6 |
| CC-OPD | 76.0 | 28.2 | 72.9 | 54.8 | 46.4 | 43.8 | 37.8 | 51.4 |

Qwen3 对（student Qwen3-4B-Instruct-2507 / teacher Qwen3-4B + GRPO-IR）：

| 方法 | IFEval | IFBench | MulDimIF | ComplexB | InfoB | FollowB | CFB | Avg |
|---|---|---|---|---|---|---|---|---|
| student（未训练） | 83.8 | 29.9 | 56.9 | 70.6 | 55.3 | 57.8 | 61.2 | 59.4 |
| Teacher（= GRPO-IR） | 83.4 | 32.5 | 74.3 | 71.2 | 57.7 | 58.1 | 62.7 | 62.8 |
| SFT | 82.1 | 29.7 | 71.7 | 69.7 | 56.3 | 57.5 | 61.9 | 61.3 |
| OPD | 84.8 | 29.8 | 74.0 | 69.3 | 55.8 | 57.4 | 62.0 | 61.9 |
| CC-OPD | 86.1 | 37.6 | 76.2 | 71.0 | 57.4 | 58.4 | 63.4 | 64.3 |

自蒸馏对照（teacher 换成 student 自身初始权重）：DR-CFG（Qwen3-4B）Avg 61.0，self-CC-OPD（Qwen3-4B）Avg 61.9；Qwen2.5-1.5B 上 37.5 对 37.7。

App. E（Table 9, p.27）：14 格 (λ,c) 网格全部高于 OPD 基线 70.7/22.8/69.5；论文主设置 (2.0, 5.0) 为 76.0/28.2/72.9。

### B.6 开源产物

- 官方代码：`github.com/zhengyanzhao1997/cc-opd`（本地快照 `third_party/cc_opd_upstream`，commit 见 `third_party/cc_opd/UPSTREAM_COMMIT.txt`）。
- 依赖 verl / Ray / vLLM 0.8.5 / FlashAttention2 / torch 2.6+cu124（见 `third_party/cc_opd/local_scripts/single_gpu_route_audit.md`）。
- **teacher checkpoint 未公开**，HIR-16K 数据公开（本地 `data/raw/cc_opd/data/hir`）。

### B.7 原文硬件 vs 单卡 A800

| 项 | 原文 | 单卡 A800 适配决策 |
|---|---|---|
| GPU | 32×96GB，Ray + verl | 1×A800 80GB；verl/vLLM 多卡编排 → 自写单卡 PPO 循环（兼容性决策见 deviation_log） |
| 训练规模 | 1024 轨迹/step × 1500 verl-steps | 先跑缩减探针（rollout 数、步数按倍数缩减），再定正式规模 |
| teacher | GRPO-IR 自训，32 GPU | 未公开；降级为 self-distillation（teacher = 冻结的 student 初始权重），该设置论文 Table 1 自蒸馏对照中有报告（self-CC-OPD） |
| 优化 | 全参 AdamW | student 侧 LoRA |

---

## C. CIPT 提案（CIPT_Research_Proposal.pdf）

### C.1 方法与公式

| 项 | 论文出处 | 内容 |
|---|---|---|
| 任务 | §2.1 (p.2) | 请求 x、功能目标 g、任务世界 w（初始状态、类型化工具目录、前置条件/效果、可信策略）；工作流为 DAG `G=(V,E)`；`F_w(G,g)∈{0,1}` 表示可执行且达成目标；类型化约束 `c=(t,p,s,e)` |
| 可行集 | Eq.1 (p.2) | `F_w(g,C) = {G : F_w(G,g)=1, ∀c∈C, v_w(G,c)=1}`，约束为硬约束 |
| compiler | Eq.2 (p.3) | `q_φ(C|x,w)`，`L_comp = −E log q_φ(y|x,w)`；训练 planner 时冻结；用 gold 谓词造标签，用预测谓词作 planner 输入，仅在干预及其参数被正确表示时保留样本 |
| 编辑脚本与排序 | Eq.3 (p.3) | `K_C(a) = (1[G_a∈F_w(g,C)], −d(a))`，可行优先于编辑代价；no-op 属于候选集；功能失败的候选不进入约束偏好对构造 |
| 严格可行性反转 | Eq.4 (p.3) | `G_a∈F(C_0), G_b∉F(C_0), G_b∈F(C_1), G_a∉F(C_1)`；二者均需满足公共谓词；"必要性反转"（去掉约束后原图重新更优）单独标注 |
| 相对分数与 margin | §2.3 (p.4) | `r_θ(z,a) = log π_θ(a|z) − log π_ref(a|z)`；`m_θ(z;a,b) = log π_θ(a|z) − log π_θ(b|z)` |
| paired DPO | Eq.5 (p.4) | `L_pair = −log σ(β[r_θ(z_0,a) − r_θ(z_0,b)]) − log σ(β[r_θ(z_1,b) − r_θ(z_1,a)])` |
| flip margin | Eq.6 (p.4) | `L_flip = [µ − m_θ(z_0;a,b)]_+ + [µ + m_θ(z_1;a,b)]_+` |
| invariance | §2.3 (p.4) | 显式/隐式请求对的二元分布 `P_θ(z)=σ(m_θ(z;a,b))` 之间的 Jensen–Shannon 散度，记 `L_inv`；若 planner 只用规范化谓词则自动满足，该项省略 |
| 总目标 | Eq.7 (p.4) | `L = E_flip(L_pair + λ_f·L_flip) + λ_i·E_{E/I}·L_inv + λ_s·L_SFT` |
| LoRA | §2.3 (p.4) | compiler 与 planner 均可用 LoRA，`W = W0 + BA` |
| 推理 | §2.4 (p.4) | compiler 产 b_C，proposal 模型给基线，edit policy 提议有界数量的图编辑；逐图独立校验，无通过者则返回失败 |

论文未说明：β、µ、λ_f、λ_i、λ_s 的取值，编辑代价上界 B，具体 backbone。自行决策见 `docs/deviation_log.md`。

### C.2 对 CIPT 实现的约束

- compiler 与 planner 均用 LoRA，且 compiler 冻结后才能调 planner。
- 必须区分 strict feasibility reversal 与 necessity reversal。
- 必须丢弃"功能成败变化、隐藏策略变化、未验证推断"导致的假反转，并统计丢弃率。
- 训练标签用 gold 约束；部署时用预测约束，且只发布验证通过的图。
