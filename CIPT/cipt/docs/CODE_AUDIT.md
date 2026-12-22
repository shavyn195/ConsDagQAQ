# CIPT 代码 ↔ 论文对照审计（cipt/docs/CODE_AUDIT.md）

> 论文：CIPT_Research_Proposal（`papers/CIPT_Research_Proposal.pdf`）。行号以当前代码为准；"偏差"均已登记到 `docs/deviation_log.md`。
> 更新：2026-12-22（外部复查后修复 reference 配对索引，见 `train.py::batch_specs`；评测回退统计见下）。

| 论文出处（页码/公式号/伪代码行） | 代码位置（文件:行号/函数名） | 一致性结论 |
|---|---|---|
| §2.1：任务世界 w=(s_0, T, Pre, Eff, π_trust)，工作流为工具调用的 DAG，F_w(G,g)∈{0,1} | `cipt/ciptlib/world.py:10-28`（`Tool`、`STAGES`、`CHAIN`）；`:58-73` `execute` | 一致（工具链为线性 + 可选 audit，见 C6） |
| §2.1：类型化约束 c=(t,p,s,e)，v_w(G,c)∈{0,1} | `cipt/ciptlib/world.py:76-104` `constraint_ok`（budget/deadline/forbid/must_use/ordering/data_policy/role） | 一致 |
| Eq.1：F_w(g,C) = {G: F_w(G,g)=1, ∀c∈C, v_w(G,c)=1} | `cipt/ciptlib/world.py:107` `feasible` | 一致 |
| Eq.2：compiler q_φ(C\|x,w)，L_comp = −E log q_φ(y\|x,w) | `cipt/ciptlib/compiler.py:36` `run_compiler`（LoRA SFT，目标为 gold 约束 JSON） | 一致 |
| §2.2：用 gold 谓词造标签，用预测谓词作 planner 输入，仅在干预及其参数被正确表示时保留样本 | `cipt/ciptlib/compiler.py:137` `retained_pairs`（门槛只看干预约束 before/after 是否在预测列表中，非干预的干扰约束不作门槛）；`cipt/scripts/run_cipt.py --constraints predicted` | 一致（2026-12-22 审计后放宽：此前要求全列表相等，过严；过滤依据显式请求的预测，论文未说明，deviation C5） |
| Eq.3：K_C(a) = (1[G_a∈F_w(g,C)], −d(a))，可行优先于编辑代价 | `cipt/ciptlib/pairs.py:65-71` `_rank`（可行优先、−d 次之）；`build_pair` 在 C_0/C_1 下各取候选池最优 → (a, b) | 一致（2026-12-22 审计后重写：此前 a/b 直接构造，未走候选排序；`test_candidate_pool_and_eq3_rank`） |
| §2.2：no-op 属于候选集；功能失败的候选不进入配对 | `cipt/ciptlib/pairs.py:30-47` `_candidate_pool`（no-op d=0 + 单编辑变体 d=1；`execute` 失败的候选不进池并计数 `functional_drops`） | 一致（no-op 已实现：forbid/must_use 干预下 C_1 最优即 no-op，回归测试断言 b==baseline） |
| Eq.4：严格可行性反转 G_a∈F(C_0), G_b∉F(C_0), G_b∈F(C_1), G_a∉F(C_1) | `cipt/ciptlib/pairs.py:126-128` `conds`（四条件由执行器逐项复验） | 一致 |
| §2.2：必要性反转单独标注 | `cipt/ciptlib/pairs.py:129` `necessity` | 偏差：单约束干预下该标签数学上恒为 True（a∈F(C_0) ⊹ a 满足共同约束），无区分度；非必要反转未构造，§2.3 分池加权未生效（deviation C3） |
| §2.2：丢弃功能成败变化、隐藏策略变化、未验证推断造成的假反转，并统计丢弃率 | `cipt/ciptlib/pairs.py:141-155` `synthesize`（`discarded`、`discard_rate` 写入 stats.json） | 一致 |
| §2.2：C_1 由 C_0 做单约束干预得到 | `cipt/ciptlib/pairs.py:14` `INTERVENTIONS`；`build_pair`（forbid/must_use/ordering 单条替换；ordering_swap 的 common 含 must_use audit，防 ordering 缺项通过导致 no-op 恒可行） | 一致 |
| §2.3：r_θ(z,a) = log π_θ(a\|z) − log π_ref(a\|z) | `cipt/ciptlib/objective.py:29-30`（`pa0 − ref_a0`） | 一致 |
| §2.3：m_θ(z;a,b) = log π_θ(a\|z) − log π_θ(b\|z) | `cipt/ciptlib/objective.py:19` `margin` | 一致 |
| Eq.5：L_pair = −log σ(β[r(z_0,a)−r(z_0,b)]) − log σ(β[r(z_1,b)−r(z_1,a)]) | `cipt/ciptlib/objective.py:31` | 一致 |
| Eq.6：L_flip = [µ−m_θ(z_0;a,b)]_+ + [µ+m_θ(z_1;a,b)]_+ | `cipt/ciptlib/objective.py:32-33` | 一致 |
| §2.3：invariance 为显式/隐式请求对的二元分布 P_θ(z)=σ(m_θ(z;a,b)) 之间的 Jensen–Shannon 散度 | `cipt/ciptlib/objective.py:35-44` | 一致（以 2 为底归一化） |
| Eq.7：L = E_flip(L_pair + λ_f·L_flip) + λ_i·E_{E/I}·L_inv + λ_s·L_SFT | `cipt/ciptlib/objective.py:47-48` | 一致（λ_s=0，SFT 为独立阶段，deviation C7） |
| §2.3 未给出 β、µ、λ_f、λ_i、λ_s | `cipt/ciptlib/objective.py:16` `DEFAULTS`（β=1、µ=1、λ_f=1、λ_i=1、λ_s=0）；`run_cipt.py --beta/--mu/--lam-flip/--lam-inv` 透传至 `cipt_loss` | 论文未说明，自行决策（deviation C1）；λ 敏感性实验可直接用 CLI 配置 |
| §2.3：compiler 与 planner 均用 LoRA | `hardware/<设备>/device.yaml` `train.cipt.lora`；`cipt/ciptlib/compiler.py:37`、`cipt/ciptlib/train.py:63`（`lora_train_key="cipt"`） | 一致 |
| §2.2：compiler 冻结后才能调 planner | `cipt/scripts/run_cipt.py`（先 `run_compiler`，再 `load_peft(..., trainable=False)` 做 predict，然后训练 planner） | 一致 |
| §2.3：planner 的 reference 为冻结模型 | `cipt/ciptlib/train.py:118-119`（policy 与 reference 均从 planner SFT checkpoint 初始化，reference 冻结）；`batch_specs`（`train.py:110-117`）保证 reference 只取每样本前 4 项（显式 z_0/z_1 的 a、b）且按样本对齐 | 一致（论文未说明 reference 的具体取法，采用 SFT checkpoint；回归测试 `test_batch_specs_reference_alignment` 防止 batch>1 时错配） |
| 消融：paired DPO / flip margin / invariance 三项可独立关闭 | `cipt/ciptlib/objective.py:23-27`（`use_pair/use_flip/use_inv`）；`cipt/scripts/run_cipt.py --no-pair/--no-flip/--no-inv` | 一致（用户要求） |
| §2.4：推理时 compiler 产 b_C，proposal 给基线，edit policy 提议编辑，逐图独立校验 | `cipt/ciptlib/train.py:174-197` `evaluate_planner`（按序列 log-prob 在两个候选脚本间选择，执行器验证） | 部分一致：候选由构造给出，未实现 proposal/edit policy 的自由生成 |
| §2.4：只发布验证通过的图 | `cipt/ciptlib/pairs.py:123` `planner_context` + `evaluate_planner`（评测口径为偏好翻转正确率） | 论文未说明评测指标，自行决策为翻转准确率 |
| §2.4：planner 输入使用 compiler 预测约束 | `evaluate_planner(..., strict)`（`train.py:174`）：predicted 模式下 compiler 未预测出时，非 strict 回退 gold 并计入 `n_fallback`；`--strict` 跳过该样本 | 论文未说明：gold 约束评测只证明"候选计划偏好翻转链路"，compiler→planner 全链路须看 `--constraints predicted --strict` 且 `n_fallback` 低（deviation C9） |
