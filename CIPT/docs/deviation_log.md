# V11 修订

[本机验收记录](REPRODUCTION_V11.md) 补充了有效批次内的监督 token 归一化、外评样本种子和检查点身份。CM 对照数据继续使用 paper_order_v10，训练目录升级至 V11。CIPT 将固定验证预算内优先检查原方案作为事后诊断，主结果仍用纯模型候选。其余替换项沿用下节。

## V10 口径

详见 [复现审计](REPRODUCTION_V10.md)。历史条目与本节冲突时按本节执行。

* 正式配置为 Qwen3-4B-Instruct-2507、单卡和 LoRA r16。本机缩小模型、步数与秩只核验实现。
* CM 使用 paper_order_v10，原始严重度另报，默认归一化。千问逆向请求与草稿、DeepSeek 编辑替代原模型。单编辑器与双编辑器交集分开统计。程序化数据单列。
* CC 使用训练后冻结的本地 GRPO-IR 教师。自由文本奖励采用 DeepSeek，四个外评裁判采用千问。全量 HIR 分支不再报告内部测试。裁判解析失败按附录 A.6 处理，另报全分母。
* CIPT 使用规范谓词、受限工作流和有限编辑语法。冻结初始提案、额外发布规则和多约束压力测试分别报告。尚无证据支持优于 SFT 或规则搜索。

## 历史 v5 审计

详见 [v5 论文—代码逐项审计](PAPER_CODE_AUDIT_V5.md) 与 `evidence/dual_domain_v4_distribution_reaudit.json`。

- **CM-DPO 分布审计补全**：v4 的 15k/8.4k/6.6k 计数通过，但目前 raw generation 是 11,919 travel / 9,713 retail，接受率 70.48% / 67.95%，与 Table 2 的 14,200 / 11,800、59.2% / 55.9% 不同。对 Qwen3-0.6B tokenizer 重算的 token alignment distance 和 ΔV 分布留在 distribution reaudit；说明数据分布仍未复刻，不能封版。
- **CC-OPD DeepSeek judge 路径**：论文使用 DeepSeek-V3.1 的 `llm_checker` 自由文本 judge 固定在 DeepSeek 官方 API（当前 key 可用模型只有 `deepseek-flash`/`deepseek-v4-pro`，固定选用 `deepseek-v4-pro`，`DEEPSEEK_API_KEY` 从环境变量读取，不写入日志/identity）；无 key 时 `llm_checker` 仍按 unsupported 处理，有 key 时使用缓存和逐条二值约束。本机与服务器 key 已配置并完成 live smoke（可解析 JSON）；全量 API 判分及一致性尚未执行，不能把 6,362 行写成已经进入 teacher 训练。
- **benchmark 核实修正**：NaturalPlan 是 CM-DPO benchmark，不是 CC-OPD 七套之一；本地 PlanBench Blocksworld basic source 是 500 instances（上游 config 1–500），作者报告的 150 个 IDs 未公开。TravelPlanner/ComplexBench/FollowBench/CFBench 已定位资产，完整 adapters/scorer 和 InfoBench 仍需完成。
- **benchmark adapter 复核**：IFEval/MulDimIF 本地 scorer 现在按已存在的 tracked `third_party` 源码优先、vendored raw fallback 装载。ComplexBench/CFBench 下载地址修正到真实上游仓库并核对 pinned commit。七套本地评测集重新物化为 541/294/1,200/200/1,150/820/1,000 条，数据与 mock scorer contract audit 全通过；这不是模型评分。ComplexBench/FollowBench/CFBench 统一使用 qwen-max 替代 judge 入口，FollowBench 输出明确不是官方 HSR/SSR；本机/服务器 `DASHSCOPE_API_KEY` 已配置并完成 live smoke，真实批量 API 评分和 6,362 条 teacher 扩展尚未运行。
- **当前仍不可封版**：CM-DPO 候选/接受率与 edit distance/ΔV 分布偏差、TravelPlanner/PlanBench 评分适配器、InfoBench、CC-OPD 真实 judge 监督/正式七项模型评测、CIPT 同任务方法对照均未清零。v4 已跑正式 adapter 的数据不得无标记覆盖；后续修改用 `dual_domain_v5` 等新数据身份并从新模型 adapter 开始。
- **judge 模型固定映射（2026-12-23，按论文来源，不再改动）**：原论文用 DeepSeek 的位置（CC-OPD `llm_checker` 自由文本 judge）使用 **DeepSeek 官方 API `deepseek-v4-pro`**（论文 DeepSeek-V3.1 在现行 API 不可用，固定以 `deepseek-v4-pro` 替代并登记）；原论文用 GPT 的位置（CM-DPO 生成/编辑、ComplexBench/FollowBench/CFBench judge）统一使用 **Tongyi `qwen-max`**（DashScope）。密钥只从 `DEEPSEEK_API_KEY`（本地/服务器 `env/deepseek.env`）和 `DASHSCOPE_API_KEY`（`env/judge.env`）读取，均已 git-ignore；本机与服务器 live smoke 均已验证。`llm_checker` 需在 teacher rollout 生成 response 后逐条判分，尚未全量 API 判分或 teacher 重训，结果不得标为论文原 judge（DeepSeek-V3.1/GPT-4o）分数。

- **A21 已补**：不是单 travel，正式 verified pairs=8,400 travel+6,600 retail；SFT=15,000 winners，内部 eval=3,000。retail 已有独立 schema/verifier/生成/训练/分域评测；原始 LLM 生成分布仍未复刻。
- **A22 已补**：prompt 提供 home/cities/travel_time/真实旅行日期。
- **B3 部分补齐**：3,608 table 行进入规则 teacher 支持集，prompt 长度过滤前可用 10,347 条；仍有 6,362 LLM-judge 行和 227 不兼容规则行未覆盖。
- **B7/B10 部分补齐**：新增 IFEval 541、IFBench 294、MulDimIF 1,200 官方评分及论文采样协议入口；32 题只保留内部诊断。四个 LLM judge benchmark 仍缺。
- **C2/C3/C11 补齐当前有界空间**：d≤2；budget/deadline/data_policy 三类 necessity。正式数据目标 15,000、六类等 retained 配额；这是实验设计，不是 proposal 硬性样本量。
- **compiler xN 已补**：五视图训练及合法空约束指标，解析失败不能当正确空预测。
- **三 seed/消融已有执行计划，尚无正式结果**。CC vanilla OPD 保留 3,000 reporting snapshot 再到 6,000 saturation。scope/evidence/审批/一般 DAG、CIPT 同工作流基线与三组机制对照仍缺。
- 新根：CM `dual_domain_v4`；CC `table_teacher_v4`；CIPT 数据 `bounded_edits_v4`、训练 `compiled_sft_v6`。旧 checkpoint 不复用。
- 不变的已接受适配：Qwen+LoRA+单卡；CM verifier 默认 paper，不额外照 robustness 强化。near-miss 强制分档/教师 API 生成仍登记差异，不能写成完全一致复现。

以下是历史记录；与本节冲突的状态以本节及 v4 验收页为准。

---

# 偏差记录（deviation_log）

> 记录所有与论文不一致之处。每条偏差都在对应方法的 `docs/CODE_AUDIT.md` 中标为"偏差"。论文未说明而自行决策的项单独标注。
> 日期：2026-12-22（第三轮外部审计更新）。

## 当前生效修订（各线协议隔离；覆盖下方历史行的冲突描述）

详见 [完整修复与范围说明](PAPER_ALIGNMENT_V2.md)。下表明确区分实际修复、提案方法补齐和预算/范围选择；并不表示原论文要求全部增强功能。

| 历史项 | 当前生效状态 | 类别 |
|---|---|---|
| A7/A8 | DPO 主配置 normalized（Table 11），raw 可选；两字段缺失时报错而非替代 | 论文配置对齐 |
| A21 | 新 `paper_alignment_v3` 将 CM-DPO 目标明确为 15,000 verified pairs；合成器对不足目标 fail-fast。当前仍只含 travel 域，不能等同论文 travel+retail 15,000 | 数量语义修复；retail/外部基准仍是资产与实现缺口 |
| A23 | 默认 `validation="paper"`，不额外要求返程/日期上限/所有时间字段；增强检查仅 `robustness` 启用 | 复现范围选择；撤销误称为论文必修 bug |
| A24 | 负例与正例/SFT 的总价及目的地均按条目重算；新协议重建数据，旧服务器快照保留历史说明 | 真 bug 修复 |
| C3/C4 | 预算 necessity 修正省钱额、增加可从世界恢复的 restricted budget；实际存在 necessity 池，不再被 strict 过滤 | 真 bug 修复 + 提案方法 |
| C5/C9/C12/C13 | 四路预测无 gold/显式回退；两种形式认证，验证单干预共享条件及 Eq.3；全量分母分别报告两种形式 | 真 bug 修复 |
| C2/C11/C16 | 输入 G0/稳定节点，输出 canonical 单替换或 audit 插入；真实生成后执行/验证/选择或拒绝；xN 为无请求约束的 planner 控制 | 提案方法补齐（有界顺序世界） |
| C1/C7 | canonical-only 接口依 §2.3 省略 invariance（λi=0）；λs=0、保留 SFT 预热；两个不同 compiler view 的 pair/flip 均训练；strict/necessity 独立流以 1:1 权重采样。新 `compiled_sft_v5` 步数按较大池计算，完整 DPO epoch 覆盖两池各自所有样本，较小池重复 | 方法范围选择，非完整 evidence-conditioned 配置；训练覆盖修复，旧 CIPT checkpoint 不续接 |
| C15 | 离线遍历可跨任意多个小数据 epoch；尾部保持固定 batch 衔接；不再每步重洗 | 真 bug 修复 |
| C17 | 尚无同工作流 CM-DPO/CC-OPD 移植与普通偏好/随机扰动/认证干预等预算数据对照 | 待实现实验，不可声称主比较完成 |
| C18 | implicit ordering 请求区分 cheaper/slower 与 pricier/faster analyze variant；`bounded_edits_v3` 重建数据 | 真 bug 修复；旧 ordering 标签不可复用 |
| C19 | planner prompt 隐藏只供 compiler 解释请求的 `policy_options`；显式/隐式预测约束仍照常提供 | 防止 C0/xN 暴露 C1 干预值 |
| A25 | 进程内 vLLM 对无效 adapter 抛错，不再静默回退 base | 工程正确性修复 |
| B14 | GRPO 无一条可验证 response 时保留 fail-fast，避免将空更新计成完成 step | 训练完整性选择；出现时应查 prompt/verifier/预算 |
| B10/B13 | CC-OPD rollout prompt 预算强制执行；评测取最后一个 closing think tag 后回答；greedy 协议保留 | 功能修复 / 协议选择 |
| B2/B12 | 编排补独立 teacher、vanilla OPD 评测；self 模式仍跳过零梯度 vanilla；本轮未开训 teacher | 预算选择，非本次必跑 |
| 工程 | 新运行/数据按协议/设备/模式隔离；三线 CLI 数据/配置/seed/选项/初始化权重绑定，CIPT 缓存绑定 compiler 内容；未实现整组原子 checkpoint/RNG 快照 | 工程改进，非科学方法要求 |

G0 仍用固定程序化 proposal。scope/evidence/审批/一般 DAG、更多主动约束干预、compiler xN、独立外部 benchmark 尚未实现。不得用单测或一步训练声称原论文数值/完整 CIPT 提案已经复现。

以下为历史登记，冲突项以上述修订为准。

## A. CM-DPO（cmd-dpo）

| # | 项 | 论文（出处） | 本实现 | 类型 | 影响与处理 |
|---|---|---|---|---|---|
| A1 | 优化方式 | 全参 SFT + 全参 CM-DPO（§6.1） | LoRA：A800 r=16/α=32/dropout 0.05/7 个投影层；4060 demo r=8 | 偏差（用户要求 LoRA） | 参数量下降；LoRA 学习率可能需要放大，提供 `lora.lr_scale`，A800 探针阶段扫 {1, 10, 100} |
| A2 | 硬件 | 4×A100 80GB + ZeRO-3 | 1×A800 80GB | 偏差 | 有效 batch 32 用梯度累积对齐（per_device × grad_accum = 32） |
| A3 | y_l 生成模型 π_base | GPT-4o-mini（§4） | 程序化最小编辑破坏（`synthesis.corrupt_*`；`corrupt_over_budget` 默认 `tier="any"`，near/mid/large 分档未启用） | 偏差（降级方案） | 无 API 成本；Hypothesis 1 的 near-miss 性质**未被强制**（tier 过滤等价全收，仅靠 gold 预算 slack 8–25% 留余量）；当前数据接受率 70.5%（论文 Table 2：59.2%/55.9%）。A800 运行中实验使用该数据，不重生成；后续重生成应传 `tier="near"` 并同步本表 |
| A4 | 教师 RT-MED 最小编辑 | o3-mini（§4, App.13.3） | 由可行计划反向构造 y_l，公共条目完全一致 | 偏差（A3 的对偶形式） | 配对"只在责任实体上不同"的性质更强 |
| A5 | 逆向查询 π_aux | LLM 生成无数字查询（App.13.2） | 模板生成（`dccg.inverse_query`） | 偏差 | 查询不含数字，满足论文约束；语言多样性较低 |
| A6 | SFT reasoning trace | 教师生成（§5.4） | 程序化模板（`synthesis.rationale`） | 偏差 | Stage 2 同样去除 trace |
| A7 | 严重度尺度 | 正文 λ=0.01 作用于美元量级 ΔV（§5.1 Fig.2）；附录 12.3 归一化 δ∈[0,1] | 默认 `severity_mode=raw`（正文尺度）；`--severity-mode normalized` 已接通 `run_dpo → collate_pairs(delta_field="delta_v_norm")`（2026-12-22 修复，此前 delta_field 未实际使用、normalized 不可达） | 论文内部不一致 | 若按归一化 λ·ΔV≈0.01，margin≈0.015 退化；默认取正文尺度；Table 11 对比可跑 `--severity-mode normalized` |
| A8 | ΔV 聚合 | 权重 w_j=1/\|C_hard\|（App.12.3）；Fig.2 示例为单约束 ΔV=$50 | ΔV = Σ_j w_j·raw_j，权重按 `profile["active"]` 的 \|C_hard\| 计算（2026-12-22 去掉硬编码 `/3.0`；`make_pair`/`score_outputs` 均把 active 传入 `verify_travel`） | 论文未说明 | 当前 3 条硬约束全激活时与旧值一致；单约束违反时 ΔV=raw/3，margin 比正文示例小 |
| A9 | pace 计数 | `len({i.location})`（App.12.2） | 出发地 home 不计入访问地点 | 论文未说明 | 返程航班不应算作"访问" |
| A10 | 跨天 transit gap | `n.start_time − c.end_time`（App.12.2） | 加上日期差：(day 差)×1440 + 时刻差 | 论文未说明 | 避免把隔夜当成负间隙 |
| A11 | 酒店晚数 | `price × nights_or_one()`（App.12.2） | 每晚一个 hotel 条目（nights=1） | 论文未说明 | schema 中无 nights 字段 |
| A12 | 餐厅价格分布 | 未给出 | 对数正态 µ=$30, σ=0.6 | 论文未说明 | 仅影响合成 KB 的成本分布 |
| A13 | TravelPlanner 评测 | 180 题验证集，PR/DR/S̄（§6.2） | 本阶段用 held-out DCCG 画像评测同口径指标；官方 TravelPlanner 180 题评测需格式适配器（本阶段未实现） | 偏差 / 缺口 | 论文未说明 schema 训练的模型如何映射到 TravelPlanner 官方格式；数值对齐表留待 GPU 阶段回填 |
| A14 | optimizer / scheduler / warmup / 梯度裁剪 | 未说明 | AdamW(0.9,0.999)，恒定 LR + 3% 线性 warmup，梯度裁剪 1.0 | 论文未说明 | 社区默认 |
| A15 | LoRA 学习率 | SFT 2e-5 / DPO 5e-7（全参） | 默认等于论文值 × `lr_scale`（默认 1.0） | 论文未说明 | LoRA 下 5e-7 可能过小，A800 探针需验证 |
| A16 | demo 有效 batch / 步数 | 32 / 3+1 epoch | 4060 demo：batch 4，30 步 | 偏差（仅 demo） | A800 配置保持论文值 |
| A17 | 软偏好属性集 | 未列出具体属性 | 酒店/活动/餐厅各 3–5 个属性 | 论文未说明 | 仅影响 S̄ 的取值 |
| A18 | 评测生成长度 | CM-DPO 未说明；CC-OPD App.A.6 评测 `max_tokens=4096` | A800 `inference.decode.max_new_tokens=4096`（2026-12-22 由 3072 调至 4096 对齐论文；旧文档误记 2048）；4060 demo 1536（A19 关闭 thinking、SFT 无 trace）；vLLM 子进程按 `max_model_len=6144` 逐样本截断生成预算 | 论文未说明 / 对齐 | Stage 1 SFT 模型先输出 `<think>` 轨迹再输出 `<plan>`，解码预算需覆盖轨迹 + 计划；DPO 后目标为去轨迹的 `<plan>`；截断样本计入 PR 分母 |

| A19 | demo 的 thinking 与轨迹 | Stage 1 带 trace（App.13） | 4060 demo：Qwen3-0.6B 关闭 thinking（`chat_template_kwargs`）且 SFT 不带 trace，使 0.6B 在 30 步内学会直接输出 `<plan>`；A800 配置保持论文设置 | 偏差（仅 demo） | 训练与评测共用同一 chat template 参数 |
| A20 | CM-DPO backbone | Llama-3-8B-Instruct（§6.1） | Qwen3-4B-Instruct-2507（与 CC-OPD student、CIPT planner/compiler 统一） | 偏差（2026-12-22 用户决策） | 论文 repo 为 gated 无法直接下载；CIPT 与两个基线需同 backbone 公平比较，统一后三线共用一份 8GB 权重（省 16GB 磁盘）。复现目的是验证 baseline 实现正确与 head-to-head 相对结论，backbone 不影响该论证；绝对数值不与论文直接对标（REPRO_NUMBERS 只做方向性比较） |
| A21 | 数据规模/域/benchmark 缺口 | Table 2：15,000 verified pairs（travel 8,400 + retail 6,600，接受率 59.2%/55.9%）；评测含 NaturalPlan/PlanBench/SR 与官方 TravelPlanner 180 题（§6.2） | `prepare_data --n` 为实例数，1:4 留出 → 15,000 实例产出 sft 12,000 / pairs 11,903 / eval 3,000（接受率 70.5%）；仅 travel 域；retail 域未实现；NaturalPlan/PlanBench/SR 未实现，官方 TravelPlanner 180 题适配器未实现（A13），当前只用 held-out DCCG 3000 题同口径 PR/DR/S̄ | 偏差/缺口（2026-12-22 补充登记） | 数据量/域与论文 Table 2 不一致，绝对数字不可直接对标；A800 运行中实验使用现有数据，不重生成；retail 与官方 benchmark 列留待后续补齐 |
| A22 | 系统提示信息投影 | App.13.1 把 profile p=⟨β,τ,η,Λ⟩ 投影为 system prompt（τ 含旅行日期） | `dccg.system_prompt` 从 KB 中隐藏 `home/cities/travel_time`，只写 `Travel dates: Day 1 to Day N`；profile 无实际起止日期字段；`verify_travel` 按 day 序号检查、home 仅用于 pace 统计 | 偏差（2026-12-22 补充登记） | 模型不知道 home 与真实日期，返程航班/跨城转场信息不完整，与论文的信息投影不一致；verifier 不校验绝对日期故硬约束判定自洽；暂不重生成数据（会打断运行中 CM-DPO），后续重建时应把 home 与日期区间加入 prompt |
| A23 | verifier 任务完整性（2026-12-22 修复） | 论文约束检查隐含完整合法行程 | 旧 `verify_travel` 不检查日期上限（day 999 可通过）、缺时间条目跳过时间约束（删掉时间即逃逸）、不检查返程（无交通的单活动判可行）；现补 `day ∈ [1, days]`、非 hotel 条目缺 start/end 判时间失败、必须存在到达 home 的返程航班，全部并入 hard["time"] | 缺陷（已修复） | eval 口径自此变严（PR 分母不变、分子可能下降），当前 A800 CM-DPO 的 eval 子进程将使用新口径；单测反例：day 999 / 缺时间 / 无返程均判不可行 |
| A24 | 负例 stated 总价捷径（2026-12-22 代码修复，pairs 已重生成） | y_l 为合法完整行程（§4） | 旧 `corrupt_over_budget/corrupt_pace` 编辑后保留原 `total_stated_cost`，负例总价与条目之和不一致而正例一致（GPT6 抽样 397 对中 131 预算负例、197 pace 负例全部不一致）——模型可只凭该差异识别负例；现编辑后重算 `sum(stated_price)`。**19:33 已在服务器重生成 pairs.jsonl（sft/eval sha256 与旧完全一致；旧 pairs 备份为 `pairs.jsonl.bak_pre_a24`），DPO 将读无捷径数据；SFT 仍用旧数据（SFT 只用 gold 轨迹，不受影响）** | 缺陷（已修复） | A800 当前 SFT 进程不读 pairs；DPO 子进程开始前已验证新 pairs 就位 |

## B. CC-OPD（cc-opd）

| # | 项 | 论文（出处） | 本实现 | 类型 | 影响与处理 |
|---|---|---|---|---|---|
| B1 | 训练框架 | verl + Ray，32×96GB（Table 4） | 自写单卡 sampled-token PPO 循环（`ccopd/ppo.py`） | 偏差（兼容性） | verl/vLLM 0.8.5 栈与 torch 2.12/CUDA 13 镜像不兼容；算法逐步与官方 `core_algos.compute_opd_advantage` 对齐 |
| B2 | teacher | Qwen3-4B + GRPO-IR（未公开） | 默认 self-distillation（teacher = 冻结 student 初始权重，对应论文 self-CC-OPD 对照）；可选自训 GRPO-IR teacher | 偏差（降级方案） | 论文报告 self-CC-OPD 仍优于 OPD；自训 teacher 的 GRPO-IR 只用规则可验证的 ifeval_like 行 |
| B3 | GRPO-IR 裁判 | 规则约束用代码验证器，自由文本约束用 DeepSeek-V3.1 判分（Table 5 说明） | 仅 IFEval 式代码验证器；llm_checker / constraint_table 行不参与 teacher 训练；部分 ifeval_like 行因 `build_description` 异常（如 `language='zh'` 等 kwargs）整行返回 None（约 227/6988 行受影响，可用 ≈6739/6966） | 偏差 | teacher 训练数据量约 7k（原 16.9k）；行级丢弃计入可用样本量说明 |
| B4 | 优化 | 全参 AdamW student + frozen teacher | student 侧 LoRA；**GRPO-IR teacher 训练阶段也用 LoRA**（`grpo.py`，基座 Qwen3-4B-Instruct-2507）；蒸馏阶段 teacher frozen | 偏差（用户要求） | 论文 teacher checkpoint 未公开（B2）；teacher 训练偏差与超参见 B13 |
| B5 | 训练规模 | 1024 轨迹/step（128 prompts × 8）× 1500 verl-steps（Table 4，32×96GB） | A800 配置保持 1024×默认 1500；**实际 A800 探针 `--rollout-batch 32`（32×8=256 轨迹/step）× 150 步、`--skip-teacher` self-distillation**；smoke 每步 8 步 | 偏差（探针） | 完整 1024×1500 ≈ 450 GPU h 不做；探针结果按缩减规模解读 |
| B6 | 优势归一化 | 未说明 | 不做白化（与官方代码一致：advantages = token_level_rewards） | 一致（官方代码） | — |
| B7 | 评测 | 7 个 benchmark，含 LLM 裁判（gpt-5.4-mini / gpt-4o） | 规则验证器评测（IFEval 式）；LLM 裁判 benchmark 需要 API key | 偏差 | REPRO_NUMBERS 只先回填规则评测列 |
| B8 | rollout 引擎 | vLLM 0.8.5（Table 4 `Rollout (vLLM)`） | **仅 CM-DPO 评测**：`cmd-dpo/cmdpo/evaluate.py` 在 `inference.engine=vllm` 时通过隔离 venv `/root/autodl-tmp/envs/vllm`（vLLM 0.32.0 + torch 2.13.0+cu130 + transformers 5.19.0）子进程 `cmd-dpo/scripts/vllm_generate.py` 调用，LoRA 用 `LoRARequest`，按 `max_model_len=6144` 逐样本截断预算；不可用回退 HF。**CC-OPD rollout/eval 仍是 HF generate**（`ccopd/ppo.py::rollout`、`ccopd/evaluate.py`），CIPT 推理也 HF generate；A800 `inference.engine` 对 cc-opd 不生效 | 偏差（2026-12-22 按代码事实更正） | 此前 B8 误写“CC-OPD A800 用 vLLM 子进程 + LoRARequest”，已更正；隔离 venv 不污染训练环境（torch 2.12.1/transformers 4.57.6） |
| B9 | demo 规模 | — | 4060：每步 4 条指令 × 2 条响应、响应 ≤96 token | 偏差（仅 demo） | 只验证逻辑 |
| B10 | 评测解码与集合 | App. A.6：T=0.6、top-p=1.0、n=3、max_tokens=4096，7 个 benchmark | held-out 32 条 ifeval_like 行，greedy（T=0），`max_new_tokens=4096`（2026-12-22 由 3072 对齐），官方 IFEval 检查器 strict；`truncated` 按实际生成 token 是否出现 EOS 判定（修复了用重新分词长度误判）；训练时排除这 32 行 | 偏差 | 检查器来自 Rubrics-To-Tokens 的 Benchmark/IFBench（`third_party/IFBench`，Apache-2.0）；未实现 n=3/T=0.6 采样均值，与论文数值不可直接比较；有 API 后再补 LLM 裁判 benchmark |
| B11 | train/eval 隔离（2026-12-22 修复） | 论文未说明（隐含 train/test 不相交） | 修复前：训练侧 `rows[:-32]` 按位置截断，评测侧按 kind 过滤取末 32 条 ifeval_like，两套口径不一致——hir.jsonl 末 32 行全是 llm_checker，评测集 32/32 全在训练前缀内；GRPO-IR teacher 更是未排除任何 held-out。修复后：prepare 阶段物化 `train.jsonl`/`eval.jsonl`/`eval_ids.json`（按 id 排除），ppo/grpo/evaluate 一律读固化切分；回归测试 `test_heldout_isolation` | 缺陷（已修复） | **修复前产出的所有 CC-OPD 评测数字不可用**，包括 2026-12-22 上午的 `eval_base.json`（strict instr 18/186≈9.7%）与 `eval_cc_opd.json`（20/186≈10.8%）以及更早的 demo 数字；`--with-teacher` 路径的 teacher/评测数字同罪。修复后 demo 已重测 |
| B12 | vanilla OPD 对照的 teacher（2026-12-22 修复） | 独立 frozen teacher | 此前 run_stage 对 `ccopd_opd_vanilla` 硬编码 `--skip-teacher`（teacher=student 初始权重）→ step 1 KL=0 → advantage=0 → 30 步全长零梯度，对照臂无效。修复：vanilla OPD 与 CC-OPD 共用同一独立 teacher；`with_teacher=False`（self-distillation）时 run_stage 跳过该对照并告警，CLI 对 `--no-shaping --skip-teacher` 直接报错；CLI 未传 `--skip-teacher` 但 teacher adapter 不存在时也报错（修复此前静默加载 base teacher 导致零梯度） | 缺陷（已修复） | A800 上如需 OPD 对照须加 `--with-teacher` 先训练 GRPO-IR teacher |
| B13 | GRPO-IR teacher 细节 / `rho<1`（2026-12-22 对齐） | Table 5：lr 1e-6、group 8、rollout 64、PPO batch 256、wd 0、非对称 clip 0.2/0.27、T=0.99/top-p=0.99/top-k=100、prompt/response 2048/2048；App.F：rho<1 保留 ceil(ρ·n) 条并乘 n/ceil(ρ·n) 缩放（n 为约束数） | 已对齐 Table 5 超参；teacher rollout 改用 `max_response_len=2048`（此前误用 student 的 1024）；`rho<1` 改为 ceil + n/ceil(ρ·n) 缩放（此前 round + 1/ρ）；GRPO 过滤后保留原 group_ids（修复跨组错配）；clipfrac 按非对称区间 `(lo, hi)` 统计（修复对称口径）；teacher 训练用 LoRA、基座 Qwen3-4B-Instruct-2507（B2/B4）；`max_prompt_len=2048` 仅配置未强制截断/校验；GRPO std 用 `unbiased=False`（论文未说明） | 偏差（主配置 rho=1 不受影响） | A800 当前探针 `--skip-teacher` 不训 teacher；paper teacher checkpoint 未公开 |
| B14 | HIR 重复约束 LOO（2026-12-22 修复） | 官方 inline_remove 语义 | 旧 `hir.build_cf_instruction` 对重复文本 criteria 用 `find` 首次匹配，会删错位置（此前统计 267/16936 行、374/122806 条约束潜在受影响）；现改为在 `Constraints` 块内按 criteria 列表顺序定位第 `excluded_index` 次出现，失败时才退回首次匹配 | 缺陷（已修复） | 单测通过；A800 探针 teacher 不训练/评测 LOO 之外的指标，不受影响 |

## C. CIPT（cipt）

| # | 项 | 论文（出处） | 本实现 | 类型 | 影响与处理 |
|---|---|---|---|---|---|
| C1 | β、µ、λ_f、λ_i、λ_s | 未给出（proposal §2.3） | β=1、µ=1、λ_f=1、λ_i=1、λ_s=0（planner 先做 SFT 预热） | 论文未说明 | λ 敏感性曲线在 EXPERIMENT_PLAN 中安排 |
| C2 | 编辑脚本 | 有界数量的图编辑，编辑代价 d(a)（Eq.3） | 单编辑候选（阶段工具替换 d=1、audit 位置移动 d=1）+ no-op（d=0） | 偏差（收窄） | 2026-12-22 起 d ∈ {0,1} 进入 Eq.3 排序；仍无多编辑组合（d≥2） |
| C3 | 反转类型 | 严格可行性反转与必要性反转分别标注（§2.2） | 2026-12-22 晚起两类分别构造并标注 `reversal` 字段：strict feasibility（forbid/must_use/ordering，Eq.4 四条件，b∉F(C_0)）与 necessity（新增 `budget_tighten` 干预：C_0 宽松预算下 no-op 最优，C_1 收紧到仅省钱单编辑可行，b∈F(C_0)）；`necessity` 标签 = feasible(b, C_0)，两池可区分，§2.3 分池加权的前提恢复；deadline/data_policy 的参数收紧型干预未实现 | 偏差（部分修复） | necessity 池目前只有 budget 收紧一种干预；evidence spans/scope/审批状态/DAG 依赖语义仍缺（C10） |
| C4 | 隐式请求 | 自然语言隐式表达；隐式约束须可从可用事实/可信规则恢复（§2.1） | 模板化转述（2026-12-22 重写）：不出现数字与工具实例 id（如 `ingest_b`）；forbid/must_use 用目录属性（更便宜更慢 / 更贵更快 + 阶段）指称，ordering 用阶段与“可选额外校验步骤”指称；budget/deadline/data_policy 引用写入任务世界 catalog 的 workspace policy（`world.policy`，随 `world_summary` 展示）；任务世界仍为 5 阶段线性链 + 可选 audit | 偏差 | 隐式约束可从 (x,w) 恢复，不再含矛盾/猜测数值；CIPT 数据需用新模板重生成（A800 尚未开始 CIPT） |
| C5 | compiler 过滤 | 仅在干预及其参数被正确表示时保留样本（§2.2） | 用 compiler 在显式请求上的预测做过滤；隐式预测只做统计 | 论文未说明 | 丢弃率写入 `retention.json` |
| C6 | 任务世界 | 通用 DAG 工作流 | 5 阶段 + 可选 audit 的线性工具链 | 偏差 | 作为 CIPT 的 workflow planning 基准；baseline 移植到同一任务 |
| C7 | L_SFT | λ_s·L_SFT（Eq.7） | SFT 作为独立预热阶段（λ_s=0） | 论文未说明 | 预热后的模型作为 frozen reference |
| C8 | compiler 推理预算 | 未说明 | HF greedy 解码，`inference.compiler_max_new_tokens`（默认 256）；1500 条配对 × 4 请求在 A800 上建议用 vLLM | 论文未说明 | 4060 demo 用 HF generate 即可 |
| C9 | planner 评测的约束来源 | 未说明 | gold 约束下的翻转准确率只证明"候选计划偏好翻转链路"；predicted 模式 compiler 未预测出时默认回退 gold 并计入 `n_fallback`，`--strict` 则跳过该样本。2026-12-22 起评测同时报告 `both`（条件成功率）、`compile_coverage`、`both_all`（全量分母，编译失败/回退计失败）——strict 跳过样本不再使端到端指标虚高为 1.0 | 论文未说明 | 端到端主指标应引用 `both_all`；条件口径仅用于机制分析 |
| C10 | 约束 schema 的 s/e 字段 | c = (t, p, s, e) 四元组（§2.1） | `world.py` 只实现 t/p（type + 参数），scope 与 evidence spans 未实现 | 偏差 | 影响约束的表达粒度，不影响可行性判定；A800 阶段若做约束定位类实验需补齐 |
| C11 | §2.4 推理链路 | compiler→proposal→edit policy→逐图独立校验，只发布验证通过的图 | 评测为两候选 log-prob 比较 + 执行器离线验证（acc 口径）；胜出图不经在线执行器复验发布，自由 edit policy（对失败图提议编辑）未实现 | 偏差 | 评测口径为翻转准确率；"只发布验证通过的图"在当前程序化候选下无操作空间 |
| C12 | 显式请求与标签泄漏 | §2.1 xE 显式请求 + compiler 训练目标 y；§2.2 用预测谓词形成真实 planner 输入 | `_request(explicit=True)` 改为自然语言逐条陈述 gold 约束（2026-12-22 前直接 `render_constraints(gold)`）；xE 按构造必然精确给出全部谓词，compiler 在显式请求上的指标是**语义解析上界**，不是开放世界抽取；`compiler_metrics` 改为仅在 held-out 上计算并按 explicit/implicit 分列（2026-12-22 修复，此前包含训练集） | 论文未说明 | compiler 显式精确率高是定义使然；端到端结论必须看 implicit 与 predicted 口径（C9） |
| C13 | 评测与编排缺口 | §2.1 task group 含 xE/xI/xN；§2.4 只发布验证通过的图 | 当前数据只生成 explicit/implicit，未生成 unconstrained xN；planner 评测只评 explicit 请求 + a/b 序列 log-prob 比较，不分别报 implicit；`run_stage.py` 的 cipt 阶段默认 `constraints=gold`，未自动跑 predicted 主臂（CLI 支持 `--constraints predicted --strict` 手动跑）；`retained_pairs` 已加强为校验干预参数在预测列表中且预测约束下 Eq.4 四个反转条件经执行器复验仍成立（2026-12-22） | 偏差/缺口 | 主方法实验需补 predicted 主臂与 implicit/xN 评测；当前不自动加臂以免未确认地膨胀训练预算 |
| C14 | planner SFT 初始化（2026-12-22 修复） | §2.3 在验证过的编辑脚本上 SFT 初始化 πθ | 旧实现只训 `(z0 explicit → a)`，无 z1/b 样本，天然产生单一 a 偏置（4080 demo `acc_0≈1.00 / acc_1≈0.17`），且 `planner_context` 把 a/b 写成 Option 1/Option 2 泄漏候选答案；现改为不暴露候选、每样本均衡覆盖 `(z0,a)/(z1,b) × explicit/implicit`，pair_specs 扩到 8 项（含 z1 implicit，invariance JS 取 z0/z1 平均），CIPT 步数公式修正漏乘 `per_device_batch` | 缺陷（已修复） | CIPT 需重跑后才能报告新指标；旧 demo 数字作废 |
| C15 | 离线采样改为真 epoch 遍历（2026-12-22 修复） | 标准 epoch 语义 | 旧实现"每步重洗牌+滑窗"一轮只覆盖约 63% 样本（11903 条模拟仅 7552 条被访问）；现 `common.training.epoch_window` 每 epoch 洗一次顺序遍历、跨 epoch 衔接，排列可由 (epoch, seed) 确定性重建；CM-DPO SFT/DPO、CIPT SFT/CIPT/compiler 全部切换 | 缺陷（已修复） | A800 正在跑的 CM-DPO SFT 进程仍为旧采样（3 epoch 期望覆盖 ~95%，可接受）；其 DPO 子进程将用新采样器，二者采样器版本差异如实登记；单测 `test_epoch_window_full_coverage` |
| C16 | 生成/执行/验证闭环 | §2.4 compiler→proposal→edit policy→逐图独立校验，只发布验证通过的图 | 当前评测只比较给定 a/b 的序列 log-prob（翻转准确率），不生成新工作流；planner 输入无 G0 与节点 ID，输出是完整工具序列而非相对 baseline 的编辑脚本；"生成编辑→应用→功能检查→约束检查→选择或拒绝"链路未实现 | 缺口（登记） | 翻转准确率保留为机制指标；生成通过率/编辑成本/拒绝率需实现编辑格式与执行闭环后另报（GPT6 审计第 5 条） |
| C17 | 同任务比较与机制对照 | CIPT 主比较：CM-DPO/CC-OPD 移植到同一工作流任务（EXPERIMENT_PLAN §3） | 三条线当前分别训练旅行/指令遵循/工作流任务，移植未实现；`--no-flip --no-inv` 消融仍用配对干预数据，"同上下文普通偏好 / 随机扰动 / 认证反转"三组等预算机制对照数据组未实现 | 缺口（登记） | 主比较结论必须等移植与对照数据组完成后才能声称；损失消融与数据机制对照分开报告（GPT6 审计第 10 条） |
