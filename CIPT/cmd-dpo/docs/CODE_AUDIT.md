# CM-DPO 代码 ↔ 论文对照审计（cmd-dpo/docs/CODE_AUDIT.md）

> 论文：arXiv 2610.09219v1（`papers/CM-DPO.pdf`）。行号以当前代码为准；"偏差"均已登记到 `docs/deviation_log.md`。
> 原审计写于 2026-12-21。2027-01-02 复核 A7 的训练默认值。S7 的实际数据与评测协议见 [双卡实验记录](../../docs/DUAL_RT_MED.md)。

| 论文出处（页码/公式号/伪代码行） | 代码位置（文件:行号/函数名） | 一致性结论 |
|---|---|---|
| §3 Def.1：约束画像 p=⟨C_hard, C_soft, K_local⟩ | `cmd-dpo/cmdpo/dccg.py:85` `system_prompt`（硬约束/软偏好/ground-truth DB 三段） | 一致 |
| App.11：KB 价格对数正态（航班 µ180/σ0.5，酒店 µ130/σ0.6，活动 µ40/σ0.8），48 候选城市 | `cmd-dpo/cmdpo/dccg.py:16` `PRICE_DIST`；`:12` `N_CANDIDATE_CITIES=48` | 一致 |
| App.11 未给出餐厅价格分布 | `cmd-dpo/cmdpo/dccg.py:17` `RESTAURANT_DIST=(30,0.6)` | 论文未说明，自行决策（deviation A12） |
| App.13.1：System Prompt Projection（HARD CONSTRAINTS / SOFT PREFERENCES / GROUND TRUTH DATABASE） | `cmd-dpo/cmdpo/dccg.py:85-113` `system_prompt` | 一致（schema 说明为额外附加，见下行） |
| App.13.1 未说明 schema 是否进入 prompt | `cmd-dpo/cmdpo/dccg.py:105-107`（prompt 末尾附 schema 说明） | 论文未说明，自行决策：统一给所有 arm，保证 base 模型可解码 |
| App.13.2：逆向查询不得出现数字，由 π_aux 生成 | `cmd-dpo/cmdpo/dccg.py:120` `inverse_query`（模板，无数字） | 偏差：π_aux 由 LLM 改为模板（deviation A5） |
| §4 Alg.1 行 2：π_base 生成草稿 y_l | `cmd-dpo/cmdpo/synthesis.py:176,193,226` `corrupt_over_budget / corrupt_time_shift / corrupt_pace` | 偏差：改为对可行计划做最小编辑破坏（deviation A3） |
| §4 / App.13.3：教师 RT-MED 只编辑造成违反的实体得到 y_w | `cmd-dpo/cmdpo/synthesis.py:245` `make_pair`（y_w 为原始可行计划，y_l 与之仅在责任实体上不同） | 偏差：A3 的对偶形式，配对性质更强（deviation A4） |
| §4 Fig.2 / Hypothesis 1：近失违反（near-miss）占多数 | `cmd-dpo/cmdpo/synthesis.py:163-173` `_swaps_over_budget`（按超出预算比例分 near/mid/large） | 一致（设计上支持；实际比例见 stats.json） |
| §4 Alg.1 行 7：仅当 V_hard(y_w)=1 且 ∃j V_hard,j(y_l)=0 时保留 | `cmd-dpo/cmdpo/synthesis.py:262` `if not vw.feasible or vl.feasible: return None` | 一致 |
| App.12.1：schema-required 输出 `<plan>{…}</plan>`，禁止 LLM 重解析 | `cmd-dpo/cmdpo/schema.py:15` `_PLAN_RE`；`:53` `validate_plan_json`（严格键/类型/枚举/HH:MM） | 一致 |
| App.12.2：成本用 KB 真值 `K.lookup(db_key).price`，不用 stated_price | `cmd-dpo/cmdpo/verifier.py:66-79`（`true_cost` 由 `kb[table][key]["price"]` 累加） | 一致 |
| App.12.2：`price × nights_or_one()` | `cmd-dpo/cmdpo/synthesis.py:78`（每晚一个 hotel 条目） | 论文未说明，自行决策：nights 恒为 1（deviation A11） |
| App.12.2：gap = n.start_time − c.end_time；time_severity += max(0, travel − gap) | `cmd-dpo/cmdpo/verifier.py:89-99` | 一致（跨天加上日期差，论文未说明，deviation A10） |
| App.12.2：pace_deficit = max(0, η − \|{i.location}\|) | `cmd-dpo/cmdpo/verifier.py:100-106` | 一致（出发地不计入，论文未说明，deviation A9） |
| App.12.3：δ_j = min(1, raw_j/τ_j)，τ：cost 84 USD、time 38 min、pace 1 city | `cmd-dpo/cmdpo/verifier.py:17` `TAU`；`:112` `delta` | 一致 |
| App.12.3：权重 w_j = 1/\|V_hard\|（均匀） | `cmd-dpo/cmdpo/verifier.py:113-117` `weights` | 一致 |
| §5.1：m_c = tanh(λ·ΔV(y_l))，λ=0.01 | `cmd-dpo/cmdpo/objective.py` 中的 `cm_dpo_loss` 和 `PAPER["lam"]` | 一致，尺度见下一行 |
| App.12.3 与 Table 11 区分归一化严重度和未归一化消融 | 验证器默认返回原始严重度。训练入口 `cmd-dpo/scripts/run_cm_dpo.py` 和 `cmd-dpo/cmdpo/train.py` 默认选择 `delta_v_norm`。仅 `cm_dpo_raw` 使用 `--severity-mode raw` | S7 的 CM-DPO 主配置采用归一化尺度，原始尺度单列，不能按观察到的分数转换主配置（A7） |
| Fig.2 示例为单约束 ΔV；App.12.3 为加权和 | `cmd-dpo/cmdpo/synthesis.py:269-270`（`delta_v`、`delta_v_norm` 同时记录） | 论文未说明，采用均匀加权和（deviation A8） |
| Eq.5：L_hard = −log σ(Δθ − γ·m_c)，γ=1.5 | `cmd-dpo/cmdpo/objective.py:54`；`PAPER["gamma"]` | 一致 |
| Alg.2：Δθ = β_d[(π_c−ref_c) − (π_r−ref_r)]，β_d=0.1 | `cmd-dpo/cmdpo/objective.py:42-45` `dpo_delta`；`PAPER["beta"]` | 一致 |
| Eq.6：L_soft = −log σ(Δθ)·(S̄(y_w)−S̄(y_l))_+ | `cmd-dpo/cmdpo/objective.py:55-57` | 一致 |
| Eq.7：L_CM = L_hard + α·1[V_hard(y_w)=1]·L_soft，α=0.3 | `cmd-dpo/cmdpo/objective.py:58`；`PAPER["alpha"]` | 一致 |
| p.4：S_attr(y,Λ)=\|\{v∈I_y: Attrs(v)∩Λ≠∅\}\|/\|I_y\| | `cmd-dpo/cmdpo/verifier.py:122` `soft_score` | 一致 |
| Table 1：LR SFT 2e-5 / DPO 5e-7，batch 32，epochs 3+1 | `cmd-dpo/cmdpo/objective.py:15-16` `PAPER`；`cmd-dpo/cmdpo/train.py:39,97` | 一致（默认值）；LoRA 下可乘 `lr_scale`（deviation A15） |
| Table 1：batch 32 | `hardware/a800/device.yaml` `train.cmd_dpo_sft/cmd_dpo`（per_device × grad_accum = 32） | 一致 |
| §5.4 / Alg.2：Stage 1 SFT 使用带 reasoning trace 的 gold 轨迹 | `cmd-dpo/cmdpo/train.py:27,56` `run_sft`（`target_with_trace`） | 一致（trace 为程序化模板，deviation A6） |
| §5.4 / Alg.2：Stage 2 从 SFT checkpoint 初始化，去掉 reasoning trace，frozen reference 即 SFT checkpoint | `cmd-dpo/cmdpo/train.py:88-89`（policy 与 reference 均加载 SFT adapter）；`cmd-dpo/cmdpo/data.py` `encode_example` 只编码 `<plan>` 文本 | 一致 |
| §6.1：全参训练、4×A100 ZeRO-3 | `hardware/a800/device.yaml`（LoRA r=16，单卡）；`docs/deviation_log.md` A1/A2 | 偏差：LoRA、单卡（用户要求） |
| §6.2：greedy 解码 T=0 | `cmd-dpo/cmdpo/evaluate.py:53`（`do_sample=False`） | 一致 |
| §6.2：指标 PR / DR / S̄ | `cmd-dpo/cmdpo/evaluate.py:12` `score_outputs`（解析失败计入 PR 分母） | 一致 |
| §6.2：TravelPlanner 180 题验证集评测 | `cmd-dpo/scripts/run_cm_dpo.py`（评测 held-out DCCG 画像）；官方 180 题适配器未实现 | 偏差 / 缺口（deviation A13） |
| 未说明 optimizer / scheduler / warmup / 梯度裁剪 | `common/training.py` `make_optimizer`（AdamW）、`warmup_constant`（3% warmup，恒定）、`finish_step`（裁剪 1.0） | 论文未说明，采用社区默认（deviation A14） |
| Table 1 之外无 LoRA 配置 | `hardware/<设备>/device.yaml` `train.*.lora`（r/alpha/dropout/target_modules） | 论文未说明，LoRA 为用户要求的偏差（A1） |
| §5.4：每个阶段默认接入 TensorBoard | `common/logging_utils.py` `RunLogger`（`logs/<stage>/<timestamp>/`，SummaryWriter） | 一致 |
| App.13.1 chat template 参数未说明 | `cmd-dpo/cmdpo/data.py:22` `CHAT_KWARGS` / `set_chat_kwargs`（训练与评测共用）；`hardware/<设备>/device.yaml` `inference.chat_template_kwargs` | 论文未说明：Qwen3 demo 关闭 thinking（deviation A19） |
| §6.2 评测生成长度未说明 | `hardware/<设备>/device.yaml` `inference.decode.max_new_tokens`（4060: 1536，A800: 4096）；`cmd-dpo/cmdpo/evaluate.py:38` `generate` | 论文未说明（CC-OPD App.A.6 评测 4096）：需覆盖 reasoning 轨迹 + `<plan>`（deviation A18） |
| §5.4 Stage 1 轨迹开关 | `hardware/<设备>/device.yaml` `train.cmd_dpo_sft.trace`（A800 true = 论文；4060 demo false） | demo 偏差（A19） |
