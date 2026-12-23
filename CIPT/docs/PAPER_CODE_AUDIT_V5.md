# CM-DPO、CC-OPD、CIPT 逐项复现审计（v5）

审计基线：`07d0023`（v4）；本轮代码复核日期：2026-12-23。主线保留 Qwen3-4B + LoRA + 单卡 A800。本文把“数据条数/字段相同”与“生成分布相同”分开判断；任何未运行的训练和评分均不写成已完成。

## 复现判定规则

- **已对齐**：论文明确规定，且代码、固定数据或 scorer contract 已实测符合。
- **可补齐**：目标资产或定义可获得，且不依赖原论文私有模型/权重。本轮应继续实现并重新审计。
- **替代复现**：论文用 DeepSeek 的位置（CC-OPD `llm_checker`）固定用 DeepSeek 官方 API `deepseek-v4-pro`（论文 DeepSeek-V3.1 现行 API 不可用）；论文用 GPT 的位置（CM-DPO 生成/编辑、ComplexBench/FollowBench/CFBench）统一由 Tongyi `qwen-max` 替代（2026-12-23 决定，不再改动）。记录提供方、模型、提示词版本、样本哈希和解析失败；结果不得标作原模型分数。
- **硬件/权重适配**：维持 Qwen/LoRA/A800，不再把它列为待消除偏差，也不声称与 Llama 全参绝对分数相同。

## CM-DPO

| 论文项 | 代码/数据位置 | 现状 | 判定与动作 |
|---|---|---|---|
| §3 定义：硬约束、软偏好、知识库；Eq.3 严重度；Eq.5–7 CM loss | `cmd-dpo/cmdpo/verifier.py`、`objective.py`、`train.py` | hard/soft、raw 和 normalized ΔV、margin、正向 soft 项、SFT frozen reference 均有实现；normalized 是主配置并保留 raw 对照 | 公式已对齐。按配置再核验 λ=.01、γ=1.5、α=.3、β=.1；不改成自创公式 |
| §4 / Alg.1：14,200 travel、11,800 retail raw candidates；最终 8,400/6,600；接受率 59.2%/55.9% | `cmd-dpo/cmdpo/synthesis.py`、`retail.py`、`prepare_data.py`；v4 audit JSON | 最终 pair 配额精确；程序计数为 travel 11,919 / retail 9,713 attempts、70.48% / 67.95%。这些 attempts 是程序化 proposal 尝试，不等价于论文的原始模型 candidate generations；构造方式也替代 GPT-4o-mini/o3-mini | **数据流程和分布未复刻**。不能通过改计数器来凑论文接受率。若改用 qwen-max 生成 candidates，须保存原始失败与成功样本、按原 verifier 过滤并另建数据 identity；本机 API key 未配置，当前未做该生成 |
| Table 2：mean token edit distance 34/29、rejected raw ΔV $87/$142 | 同上；`cmd-dpo/scripts/audit_data.py` 和 `evidence/dual_domain_v4_distribution_reaudit.json` | verifier ΔV 重算均值 travel $17.21 / retail $13.62。token diff 已计算：absolute length gap 177.00/0.79，SequenceMatcher alignment 279.25/14.00；论文未说明 tokenizer/edit-distance algorithm，两个本地数都不能直接与 34/29 比较 | **ΔV 分布明确不同；token edit distance 的对照尚未统一口径**。统计证据包含算法和不可比标记，不能宣称数值已对齐 |
| §4 逆向 query 与 §5.4 reasoning trace | `dccg.inverse_query`、`synthesis.rationale`、`sft_record` | 模板化而非教师模型生成；含义可控，但表述分布不同 | 可用 Tongyi 做抽样质量对照；全量 API 生成会改变数据且成本/重试需要先审计。正式先保留程序化版本并如实标替代/差异；不可仅靠改 prompt 声称复刻 |
| App.11 旅行 KB：48 城及给定价格分布；retail domain | `cmd-dpo/cmdpo/dccg.py`、`retail.py` | travel 城市/数据库构造和 retail schema 已有；retail 论文语义有说明，但不完整规定价格参数；compatibility 两种论文描述互相冲突 | travel 逐项按 App.11 核对 seed 后可锁定；retail 不捏造论文未给的价格参数。记录兼容图按明确的同/异类边概率实现，另做 .31 density sensitivity，不能让同一主配置假装同时命中冲突描述 |
| §5.4：SFT 带 trace，DPO 移除 trace；Table 1 超参；有效 batch 32 | `cmd-dpo/cmdpo/train.py`、`hardware/a800/device.yaml`、`scripts/run_stage.py` | 结构和配置对应论文；均为 LoRA；A800 有效 batch 32 | 训练口径可对齐；需正式执行后才有结果。报告 SFT/DPO adapter identity 和训练步数 |
| App.12：严格 JSON schema、ground-truth DB verifier；PR/DR/SR/S̄，greedy | `verifier.py`、`evaluate.py`、`schema.py` | paper verifier 和 greedy 路径存在；鲁棒性校验另开 | 以 paper mode 作主结果。截断/无效解析进入 DR/PR 全量分母；不能把 held-out DCCG 冒充 TravelPlanner |
| §6.2/Table 3/5：TravelPlanner 180、NaturalPlan 200、PlanBench Blocksworld 150 | `scripts/prepare_benchmarks.py`、`common/official_benchmarks.py` | 现有 scorer contract 为 IFEval/IFBench/MulDimIF/NaturalPlan；TravelPlanner 数据和官方 evaluator 在本机；PlanBench 代码可 sparse-checkout 获取但本项目 150 ID 未公开；NaturalPlan 论文 200 ID 未公开 | **需接入** TravelPlanner CSV→原顺序 `{idx,query,plan}` + 官方 PR/DR/SR；PlanBench 依据 3/4/5 blocks 分层并锁定抽样 seed，明确是本地复现抽样；NaturalPlan 200 保持分层 seed 版本，另提供全量 1,000 敏感性评测 |
| Table 5 OOD accuracy / SR | CM-DPO 评测适配器 | 未见完整官方 PlanBench 150 生成—VAL 闭环；NaturalPlan 官方 validator 已有 | 修复适配器后可跑，不需要训练额外模型；所有 benchmark 使用相同三 seed adapter |

**CM-DPO 数据规模结论：**15,000 对、8,400 travel、6,600 retail、15,000 winner SFT 和 3,000 内部 held-out 已有验收；这只证明最终条数和配额。程序 attempts 与论文 raw model candidates 语义不同；ΔV 均值有明显差距，编辑距离口径待核对。使用同一强替代模型和 verifier 重新生成原始 candidates 才能推进分布复刻。零售任务仍须按 App.11 可确定项逐字段复核，并登记原文未定项。

## CC-OPD

| 论文项 | 代码/数据位置 | 现状 | 判定与动作 |
|---|---|---|---|
| §2 Eq.1–7：sampled-token KL、同 rollout 的 full/leave-one-out prompt、δ 聚合和 clip | `cc-opd/ccopd/ppo.py`、`grpo.py`、`hir.py` | `compute_opd_advantage`、逐 token KL/LOO shaping、重复约束定位已修正并有测试 | 数学主链已对齐；对官方 upstream reference cases 做数值单测回归 |
| Table 4 student：128 prompts × 8、2048/1024、T=1、top-p=1、top-k=-1、1,500 steps；vanilla OPD 6000 | `cc-opd/ccopd/ppo.py`、`scripts/run_cc_opd.py`、device config | 单卡实现保留目标超参；HF top-k=0 表示不截断；vLLM 和 HF fallback 有清楚区分 | 训练参数可对齐，verl/Ray 分布式执行是硬件适配。执行后核对有效 rollout/prompt 数、step count、LoRA dropout、LR 与 optimizer schedule |
| Table 5 独立 GRPO-IR teacher | `cc-opd/ccopd/grpo.py`、run stage orchestration | 独立 Qwen LoRA teacher 路径已实现但未正式运行；公开论文 teacher checkpoint 不可得 | 运行独立 teacher 作为可复现替代。规则监督能覆盖 6,739 ifeval_like + 3,608 table；其余 6,362 `llm_checker` 依赖 judge，227 条 checker 当前无法解释 |
| 数据：HIR 16,968 与 split | `cc-opd/ccopd/hir.py`、evidence v4 | 16,968 source、固定 32 held-out；teacher 可规则训练子集已 audit；DeepSeek key 已配置且 live smoke 通过 | 数量/切分对齐；必须把 DeepSeek `deepseek-v4-pro` judge 用于 `llm_checker` 6,362 条在 rollout 生成的 response 并缓存判分，才可恢复全监督覆盖。保留 227 个不支持 checker 的单独计数并适配或排除，不伪标 |
| App.A.6：eval T=.6/top-p=1/n=3/max_tokens=4096 | `scripts/evaluate_benchmarks.py`、`common/official_benchmarks.py` | 七套数据已准备；IFEval/IFBench/MulDimIF 为发布规则 scorer；ComplexBench/FollowBench/CFBench 统一使用 qwen-max judge 替代入口，InfoBench 资产仍缺；本机与服务器 key 已配置并完成 live smoke | 运行协议可统一。只有前三套规则 scorer contract 和 mock judge contract 已验证；复杂 benchmark 未完成作者所有 rule/extraction 分支，FollowBench 未实现官方 HSR/SSR，API 真实评分未执行。Tongyi 替代分数不可标作原 judge 分数 |
| CC-OPD 七个 benchmark 列表 | eval data / scorers | 当前被误列入 CC 的 NaturalPlan 属 CM-DPO；七套真实清单是 IFEval、IFBench、MulDimIF、ComplexBench、InfoBench、FollowBench、CFBench | 修正文档/主表结构；NaturalPlan 放 CM-DPO 表，避免把 benchmark 数凑成七 |

**CC-OPD 数据规模结论：**HIR 源数据条数已对齐，但监督不是全量。接入 Tongyi judge 后需先以人工审阅小批量验证解析与一致性，再做 6,362 条 judge；缓存原始回复及模型身份，重启不重复付费。论文裁判替代将作为条件适配结果。

## CIPT Proposal

| 提案项 | 代码/数据位置 | 现状 | 判定与动作 |
|---|---|---|---|
| §2.1 constraint `(type, params, scope, evidence)`、explicit/implicit/unconstrained views | `cipt/ciptlib/world.py`、`pairs.py`、`compiler.py` | explicit/implicit/xN、无 gold fallback、四路 compiler predictions 已有；scope/evidence spans/approval 未有 | 核心显隐式协议有界实现已对齐；scope/evidence/approval 是 proposal 功能缺失，若不扩展就限制主张并登记 |
| Eq.2 compiler | `cipt/ciptlib/compiler.py`、`run_cipt.py` | JSON canonical constraints、合法 `[]`、xN target/训练和 held-out metrics 已补；不可预测时 fail-closed | 训练前验收 held-out compiler coverage/exact match 和 retention。smoke 120 步只能验证链路，不能当收敛证据 |
| §2.2 strict/necessity reversals | `pairs.py`、`world.py`、`edits.py` | strict 与 necessity 分开；budget/deadline/data_policy 收紧已做 | 按真实分池和四条件认证检查；全量分母报 `both_all` 与 coverage。各干预的 retained n 不能用复制补齐 |
| Eq.3/4 bounded edit, G0→script→execute→verify→accept/reject | `edits.py`、`objective.py`、`inference.py` | d≤2 有界编辑和生成—执行—验证闭环已有；固定程序化 G0；不是一般图编辑 | 作为有限工作流复现明确范围。随机乱序/非法编辑不得进入成功分子；报拒绝率和执行器失败原因 |
| Eq.5–7 pair/flip/invariance/SFT retention | `objective.py`、`train.py` | pair + flip 损失有；canonical-only 令 λ_i=0；预热 SFT 令 λ_s=0；λ/β 数值不是 proposal 指定 | 核对公式实现并完成 no-pair/no-flip、raw/normalized 对照。对未定义超参做敏感性，不称 exact paper hyperparameter |
| §2.4 same-task CM-DPO / CC-OPD 与机制对照 | `scripts/run_stage.py`、`docs/evidence/three_seed_execution_plan.json` | 还没有同工作流 baseline 和普通偏好/随机扰动/认证反转等预算平衡的数据实验 | 这是 CIPT 主比较的阻断项。移植任务后用相同数据、模型、训练预算和评测分母；结果前不写 CIPT 胜过基线 |
| Formal data | bounded_edits_v4 | 15,000 对、六类 retained quota 计划，和 proposal 未规定样本量 | 这是项目规模选择。重算每类生成、保留、拒绝数量/原因以及 train/heldout hash；不称论文规定 15k |

## 已发现的资产和本地数量

| 用途 | 当前核实资产 | 处理 |
|---|---|---|
| CM-DPO TravelPlanner | 180-row `validation.csv`、`validation_ref_info.jsonl`、third-party official evaluator | 添加原始顺序适配和官方评分入口；固定 180 全量分母 |
| CM-DPO NaturalPlan | 上游 `meeting_planning.json` 1,000 条；论文正文报告 200，200 IDs 未发布 | 固定 seed 分层 200 复现；同时支持全量 1,000，不把本地抽样说成作者原 IDs |
| CM-DPO PlanBench | 上游仓库在 Git commit `fc638a1`；官方公开 Blocksworld basic generated split 实际 500 instance files（配置 `start=1,end=500`），不是 v4 说的 600 条可直接套用集；可按 blocks 分层运行官方 executor | 150 题抽样须说明 block count strata 和 seed；论文作者 150 IDs 未公开。用 VAL/上游 validator 验证，不以文件存在冒称 scorer 已接 |
| CC-OPD ComplexBench | English translation JSON 1,150 records，with scoring questions; local qwen-max criterion scorer and strict JSON contract are implemented | Mock contract passes all 1,150. The released mixed rule/extraction pipeline and real judge scoring are not yet reproduced; do not treat contract audit as scores |
| CC-OPD FollowBench | English data has 944 raw records; official inference excludes level 0, leaving 820 prepared rows with evolution path | qwen-max incremental-constraint replacement scorer and level-weighted metric are implemented. Official rule-source split and HSR/SSR/CSL aggregation are not reproduced |
| CC-OPD CFBench | `cfbench_data.json` has 1,000 records, gold, criteria, easy/hard split; Tongyi per-criterion prompt and CSR/ISR/PSR contract pass mock audit | Actual API judging has not run; the replacement judge is qwen-max and its numbers are not equivalent to official GPT-4o |
| CC-OPD InfoBench | 本机未找到；本轮网络无法访问 GitHub | 需要获取论文引用的官方 data/scorer 源码或 HF dataset revision；不能用替代集填名 |

## 本轮需要完成的改动与验证

1. 数据报告增加候选数、acceptance、token gap、raw/normalized ΔV、near/mid/large 和分域分布；按论文目标校准生成器，保持 pair 真实通过 verifier。
2. 修正 TravelPlanner、PlanBench、NaturalPlan adapter 和准确的 benchmark table membership。
3. Judge keys are read only from the environment. Mock contracts pass for CC-OPD checker, ComplexBench, FollowBench, and CFBench. Fixed mapping: GPT slots use `qwen-max` (`DASHSCOPE_API_KEY`, local/server `env/judge.env`); CC-OPD `llm_checker` uses DeepSeek `deepseek-v4-pro` (`DEEPSEEK_API_KEY`, local/server `env/deepseek.env`). Local and server live smoke passed for both. No bulk teacher judge scoring or benchmark judge score has been produced yet; before a formal run, verify prompt/parse quality on a small labeled sample, then run and cache all replacement judgments. FollowBench official HSR/SSR and ComplexBench official mixed rule pipeline remain open.
4. 逐项跑数据/scorer contract、公开 verifier example、公式单测、split 防泄漏测试。三 seed 正式训练和 API 大批量评分独立登记；不把计划或 smoke 说成正式成绩。

### 目前结论

Qwen+LoRA+单卡条件下，训练公式和内部数据配额有复现基础；本轮还修复了 IFEval/MulDimIF 的本地 scorer 路径。七套 benchmark 数据和 mock contract 已准备，但 TravelPlanner/PlanBench adapter、InfoBench、部分作者 scorer、真实 qwen-max 批量评分及 CC-OPD judge teacher 重训仍未完成。CM-DPO 生成分布和 CIPT 同任务主比较也未清零。因此当前不能封版或重启正式三 seed 主实验；现有 v4 实验身份应继续保留。
