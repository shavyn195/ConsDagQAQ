# 偏差记录（deviation_log）

> 记录所有与论文不一致之处。每条偏差都在对应方法的 `docs/CODE_AUDIT.md` 中标为"偏差"。论文未说明而自行决策的项单独标注。
> 日期：2026-12-21。

## A. CM-DPO（cmd-dpo）

| # | 项 | 论文（出处） | 本实现 | 类型 | 影响与处理 |
|---|---|---|---|---|---|
| A1 | 优化方式 | 全参 SFT + 全参 CM-DPO（§6.1） | LoRA：A800 r=16/α=32/dropout 0.05/7 个投影层；4060 demo r=8 | 偏差（用户要求 LoRA） | 参数量下降；LoRA 学习率可能需要放大，提供 `lora.lr_scale`，A800 探针阶段扫 {1, 10, 100} |
| A2 | 硬件 | 4×A100 80GB + ZeRO-3 | 1×A800 80GB | 偏差 | 有效 batch 32 用梯度累积对齐（per_device × grad_accum = 32） |
| A3 | y_l 生成模型 π_base | GPT-4o-mini（§4） | 程序化最小编辑破坏（`synthesis.corrupt_*`） | 偏差（降级方案） | 无 API 成本；保持 Hypothesis 1 的 near-miss 性质；接受率约 60–70%（论文 59.2%） |
| A4 | 教师 RT-MED 最小编辑 | o3-mini（§4, App.13.3） | 由可行计划反向构造 y_l，公共条目完全一致 | 偏差（A3 的对偶形式） | 配对"只在责任实体上不同"的性质更强 |
| A5 | 逆向查询 π_aux | LLM 生成无数字查询（App.13.2） | 模板生成（`dccg.inverse_query`） | 偏差 | 查询不含数字，满足论文约束；语言多样性较低 |
| A6 | SFT reasoning trace | 教师生成（§5.4） | 程序化模板（`synthesis.rationale`） | 偏差 | Stage 2 同样去除 trace |
| A7 | 严重度尺度 | 正文 λ=0.01 作用于美元量级 ΔV（§5.1 Fig.2）；附录 12.3 归一化 δ∈[0,1] | 默认 `severity_mode=raw`（正文尺度）；`normalized` 保留 | 论文内部不一致 | 若按归一化 λ·ΔV≈0.01，margin≈0.015 退化；默认取正文尺度，并在 Table 11 复现时对比两种 |
| A8 | ΔV 聚合 | 权重 w_j=1/\|C_hard\|（App.12.3）；Fig.2 示例为单约束 ΔV=$50 | ΔV = Σ_j w_j·raw_j（均匀权重） | 论文未说明 | 单约束违反时 ΔV=raw/3，margin 比正文示例小 |
| A9 | pace 计数 | `len({i.location})`（App.12.2） | 出发地 home 不计入访问地点 | 论文未说明 | 返程航班不应算作"访问" |
| A10 | 跨天 transit gap | `n.start_time − c.end_time`（App.12.2） | 加上日期差：(day 差)×1440 + 时刻差 | 论文未说明 | 避免把隔夜当成负间隙 |
| A11 | 酒店晚数 | `price × nights_or_one()`（App.12.2） | 每晚一个 hotel 条目（nights=1） | 论文未说明 | schema 中无 nights 字段 |
| A12 | 餐厅价格分布 | 未给出 | 对数正态 µ=$30, σ=0.6 | 论文未说明 | 仅影响合成 KB 的成本分布 |
| A13 | TravelPlanner 评测 | 180 题验证集，PR/DR/S̄（§6.2） | 本阶段用 held-out DCCG 画像评测同口径指标；官方 TravelPlanner 180 题评测需格式适配器（本阶段未实现） | 偏差 / 缺口 | 论文未说明 schema 训练的模型如何映射到 TravelPlanner 官方格式；数值对齐表留待 GPU 阶段回填 |
| A14 | optimizer / scheduler / warmup / 梯度裁剪 | 未说明 | AdamW(0.9,0.999)，恒定 LR + 3% 线性 warmup，梯度裁剪 1.0 | 论文未说明 | 社区默认 |
| A15 | LoRA 学习率 | SFT 2e-5 / DPO 5e-7（全参） | 默认等于论文值 × `lr_scale`（默认 1.0） | 论文未说明 | LoRA 下 5e-7 可能过小，A800 探针需验证 |
| A16 | demo 有效 batch / 步数 | 32 / 3+1 epoch | 4060 demo：batch 4，30 步 | 偏差（仅 demo） | A800 配置保持论文值 |
| A17 | 软偏好属性集 | 未列出具体属性 | 酒店/活动/餐厅各 3–5 个属性 | 论文未说明 | 仅影响 S̄ 的取值 |
| A18 | 评测生成长度 | 未说明 | Stage 1 SFT 模型先输出 `<think>` 轨迹再输出 `<plan>`，解码预算需覆盖轨迹 + 计划：4060 demo 1024 token、A800 2048 token（128/512 时全部被截断，PR=0） | 论文未说明 | DPO 阶段目标是去轨迹的 `<plan>`，训练后轨迹应缩短；截断样本计入 PR 分母 |

| A19 | demo 的 thinking 与轨迹 | Stage 1 带 trace（App.13） | 4060 demo：Qwen3-0.6B 关闭 thinking（`chat_template_kwargs`）且 SFT 不带 trace，使 0.6B 在 30 步内学会直接输出 `<plan>`；A800 配置保持论文设置 | 偏差（仅 demo） | 训练与评测共用同一 chat template 参数 |
| A20 | CM-DPO backbone | Llama-3-8B-Instruct（§6.1） | Qwen3-4B-Instruct-2507（与 CC-OPD student、CIPT planner/compiler 统一） | 偏差（2026-12-22 用户决策） | 论文 repo 为 gated 无法直接下载；CIPT 与两个基线需同 backbone 公平比较，统一后三线共用一份 8GB 权重（省 16GB 磁盘）。复现目的是验证 baseline 实现正确与 head-to-head 相对结论，backbone 不影响该论证；绝对数值不与论文直接对标（REPRO_NUMBERS 只做方向性比较） |

## B. CC-OPD（cc-opd）

| # | 项 | 论文（出处） | 本实现 | 类型 | 影响与处理 |
|---|---|---|---|---|---|
| B1 | 训练框架 | verl + Ray，32×96GB（Table 4） | 自写单卡 sampled-token PPO 循环（`ccopd/ppo.py`） | 偏差（兼容性） | verl/vLLM 0.8.5 栈与 torch 2.12/CUDA 13 镜像不兼容；算法逐步与官方 `core_algos.compute_opd_advantage` 对齐 |
| B2 | teacher | Qwen3-4B + GRPO-IR（未公开） | 默认 self-distillation（teacher = 冻结 student 初始权重，对应论文 self-CC-OPD 对照）；可选自训 GRPO-IR teacher | 偏差（降级方案） | 论文报告 self-CC-OPD 仍优于 OPD；自训 teacher 的 GRPO-IR 只用规则可验证的 ifeval_like 行 |
| B3 | GRPO-IR 裁判 | 规则约束用代码验证器，自由文本约束用 DeepSeek-V3.1 判分（Table 5 说明） | 仅 IFEval 式代码验证器；llm_checker / constraint_table 行不参与 teacher 训练 | 偏差 | teacher 训练数据量约 7k（原 16.9k） |
| B4 | 优化 | 全参 AdamW | student 侧 LoRA | 偏差（用户要求） | teacher 始终冻结 |
| B5 | 训练规模 | 1024 轨迹/step × 1500 verl-steps | A800 配置保持 1024 轨迹/step，步数由探针决定；smoke 每步 8 步 | 偏差 | 探针结果待回填 |
| B6 | 优势归一化 | 未说明 | 不做白化（与官方代码一致：advantages = token_level_rewards） | 一致（官方代码） | — |
| B7 | 评测 | 7 个 benchmark，含 LLM 裁判（gpt-5.4-mini / gpt-4o） | 规则验证器评测（IFEval 式）；LLM 裁判 benchmark 需要 API key | 偏差 | REPRO_NUMBERS 只先回填规则评测列 |
| B8 | rollout 引擎 | vLLM 0.8.5 | 4060 demo 用 HF generate；A800 配置 `inference.engine=vllm`，服务器以隔离 venv `/root/autodl-tmp/envs/vllm`（vLLM 0.32.0 + torch 2.13.0+cu130 + transformers 5.19.0）子进程调用，LoRA adapter 通过 `LoRARequest` 加载；vLLM 不可用时退回 HF generate（2026-12-22 实现） | 偏差 | 解码参数 T=1.0 / top-p=1.0 不变；隔离 venv 不污染项目训练环境（torch 2.12.1/transformers 4.57.6） |
| B9 | demo 规模 | — | 4060：每步 4 条指令 × 2 条响应、响应 ≤96 token | 偏差（仅 demo） | 只验证逻辑 |
| B10 | 评测解码与集合 | App. A.6：T=0.6、n=3 取均值，7 个 benchmark | held-out 32 条 ifeval_like 行，greedy（T=0），官方 IFEval 检查器 strict 通过率；训练时排除这 32 行 | 偏差 | 检查器来自 Rubrics-To-Tokens 的 Benchmark/IFBench（`third_party/IFBench`，Apache-2.0）；与论文数值不可直接比较；有 API 后再补 LLM 裁判 benchmark |
| B11 | train/eval 隔离（2026-12-22 修复） | 论文未说明（隐含 train/test 不相交） | 修复前：训练侧 `rows[:-32]` 按位置截断，评测侧按 kind 过滤取末 32 条 ifeval_like，两套口径不一致——hir.jsonl 末 32 行全是 llm_checker，评测集 32/32 全在训练前缀内；GRPO-IR teacher 更是未排除任何 held-out。修复后：prepare 阶段物化 `train.jsonl`/`eval.jsonl`/`eval_ids.json`（按 id 排除），ppo/grpo/evaluate 一律读固化切分；回归测试 `test_heldout_isolation` | 缺陷（已修复） | **修复前产出的所有 CC-OPD 评测数字不可用**，包括 2026-12-22 上午的 `eval_base.json`（strict instr 18/186≈9.7%）与 `eval_cc_opd.json`（20/186≈10.8%）以及更早的 demo 数字；`--with-teacher` 路径的 teacher/评测数字同罪。修复后 demo 已重测 |
| B12 | vanilla OPD 对照的 teacher（2026-12-22 修复） | 独立 frozen teacher | 此前 run_stage 对 `ccopd_opd_vanilla` 硬编码 `--skip-teacher`（teacher=student 初始权重）→ step 1 KL=0 → advantage=0 → 30 步全长零梯度，对照臂无效。修复：vanilla OPD 与 CC-OPD 共用同一独立 teacher；`with_teacher=False`（self-distillation）时 run_stage 跳过该对照并告警，CLI 对 `--no-shaping --skip-teacher` 直接报错 | 缺陷（已修复） | A800 上如需 OPD 对照须加 `--with-teacher` 先训练 GRPO-IR teacher |

## C. CIPT（cipt）

| # | 项 | 论文（出处） | 本实现 | 类型 | 影响与处理 |
|---|---|---|---|---|---|
| C1 | β、µ、λ_f、λ_i、λ_s | 未给出（proposal §2.3） | β=1、µ=1、λ_f=1、λ_i=1、λ_s=0（planner 先做 SFT 预热） | 论文未说明 | λ 敏感性曲线在 EXPERIMENT_PLAN 中安排 |
| C2 | 编辑脚本 | 有界数量的图编辑，编辑代价 d(a)（Eq.3） | 单编辑候选（阶段工具替换 d=1、audit 位置移动 d=1）+ no-op（d=0） | 偏差（收窄） | 2026-12-22 起 d ∈ {0,1} 进入 Eq.3 排序；仍无多编辑组合（d≥2） |
| C3 | 反转类型 | 严格可行性反转与必要性反转分别标注（§2.2） | 单约束干预 + a∈F(C_0) 的构造下 necessity = feasible(a, C_common) **数学上恒为 True**（a 满足共同约束是 a∈F(C_0) 的必要条件），标签无区分度；非必要反转需要多约束联合干预或偏好型样本，当前不构造 | 偏差 | §2.3 Eq.7 中 E_flip 的必要性/非必要性分池加权因此未生效；2026-12-22 起 a/b 由候选池按 Eq.3 排序产生（含 no-op），但必要性维度仍单一 |
| C4 | 隐式请求 | 自然语言隐式表达 | 模板转述（不含数字与工具名） | 偏差 | compiler 在隐式请求上的精确率更低，是预期的误差来源 |
| C5 | compiler 过滤 | 仅在干预及其参数被正确表示时保留样本（§2.2） | 用 compiler 在显式请求上的预测做过滤；隐式预测只做统计 | 论文未说明 | 丢弃率写入 `retention.json` |
| C6 | 任务世界 | 通用 DAG 工作流 | 5 阶段 + 可选 audit 的线性工具链 | 偏差 | 作为 CIPT 的 workflow planning 基准；baseline 移植到同一任务 |
| C7 | L_SFT | λ_s·L_SFT（Eq.7） | SFT 作为独立预热阶段（λ_s=0） | 论文未说明 | 预热后的模型作为 frozen reference |
| C8 | compiler 推理预算 | 未说明 | HF greedy 解码，`inference.compiler_max_new_tokens`（默认 256）；1500 条配对 × 4 请求在 A800 上建议用 vLLM | 论文未说明 | 4060 demo 用 HF generate 即可 |
| C9 | planner 评测的约束来源 | 未说明 | gold 约束下的翻转准确率只证明"候选计划偏好翻转链路"；predicted 模式 compiler 未预测出时默认回退 gold 并计入 `n_fallback`，`--strict` 则跳过该样本。compiler→planner 全链路结论必须看 `--constraints predicted --strict` 且 `n_fallback` 足够低 | 论文未说明 | 4060 demo 的 1.00 属于 gold 约束口径，不构成对完整链路的证据 |
| C10 | 约束 schema 的 s/e 字段 | c = (t, p, s, e) 四元组（§2.1） | `world.py` 只实现 t/p（type + 参数），scope 与 evidence spans 未实现 | 偏差 | 影响约束的表达粒度，不影响可行性判定；A800 阶段若做约束定位类实验需补齐 |
| C11 | §2.4 推理链路 | compiler→proposal→edit policy→逐图独立校验，只发布验证通过的图 | 评测为两候选 log-prob 比较 + 执行器离线验证（acc 口径）；胜出图不经在线执行器复验发布，自由 edit policy（对失败图提议编辑）未实现 | 偏差 | 评测口径为翻转准确率；"只发布验证通过的图"在当前程序化候选下无操作空间 |
