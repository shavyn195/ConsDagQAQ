# CCF-B 缺口与近邻论文审阅包

核查日期：2026-11-26。用途：由作者本人审核具体重叠与可改进边界，不是“方向禁止清单”。

## 当前判断

有可复用的实验基础，但尚未达到“主要结论成立、只差写作”的状态。最主要的缺口是：**一个经过公平基线、独立评测和消融确认的主方法贡献**。不能根据已有数据量估录用概率，也不能因为基础机制有人做过就否定整个项目。

| 部分 | 已有证据 | 仍需补齐 |
|---|---|---|
| ① 本地约束解析与规划接口 | matched SFT四格E/I faithful为18、21、27、45 /96；同一contract-trained规划器原请求27/96，加解析契约45/96。说明接口有正向开发信号 | 旧generic/PE辅助输出截断，充分预算公平控制正在运行；新表述泛化、训练随机性与端到端总成本未全部确认。分离结构本身不能宣称首创 |
| ② 记忆或规划后训练 | 已定位“有正确约束仍不会正确规划”的消费瓶颈；旧GRPO与记忆探针提供真实负结果 | 当前state列表、fraction奖励、critical-first奖励仍是继承/适配基线，新训练未完成；尚无证据表明一个具体新增机制胜过合理适配的近邻。不必要求记忆、GRPO同时成为贡献 |
| ③ 受控配对数据与诊断 | 17,100条、5,700组三元组全量验证；346,517约束判定独立回放无差异；显式/隐式/不生效表述可联测编译和行为 | 250条双人盲审尚未执行；独立自由表达与业务外部有效性不足。dev尾段27%复用需披露，不能称“首个真实完整可信数据空间工作流基准” |

旧144条面板中SFT契约严格编译指标均为1，下游E/I仍45/96。因此这个面板不能继续概括为“编译噪声是主瓶颈”。未精确复用训练尾段的75条中，同一规划器14/75→30/75，是事后描述性分层；它反驳“所有增益都来自逐字重复”，但不能证明没有模板捷径。

优先通过三道判决：①充分预算控制仍有收益；②选定的一条改进在同起点、同可用信息和预算下有效且可消融；③新措辞及独立人审支持标签和泛化。随后统一报告多seed、完整成功/严重违规/N误改及成本。现在不能说①③已无条件够、只等②补一个模块。

## 如何使用本包

先看 **03 AnchorCredit、04 POLPO、07 TASK Memory、11 MemCoE**，分别审核规划GRPO与记忆GRPO的直接近邻；再看 **01 ATLAS、14 EffectWorld、15 AgentProofBench、16 NormWorlds-CF** 核查①③。

每篇同时提供原始PDF、带PDF物理页码的文本、官方网页和SHA256清单。PDF只是复制已有原件，没有重新排版。页码均从PDF第一页起算。2026-11预印本不冒称已被会议录用。未复现官方训练；作者性能不是我们的实测。NormWorlds-CF外部补充材料未取得。ATLAS在本包中只用明确读到的章节支持限定覆盖，不声称新完成全部60页的逐页审计。

## ①：分离架构的归属

### 01 ATLAS: Constraints-Aware Multi-Agent Collaboration for Real-World Travel Planning

[官方原文](https://arxiv.org/abs/2509.25586v1) · [PDF](pdf/01_ATLAS.pdf)

- **原文位置**：pp.3–4问题定义和Table 1；pp.5–6 §3.1；p.7 §3.4；pp.8–9 §4.1–4.2、Figure 3。这是2025来源，保留作直接基础归属，不冒充2026新论文。
- **确切重叠**：约束管理器与规划器分开；从请求/观察构造显式和隐式约束；有manager消融，也有多轮约束更新与缓存复用。
- **不能再写**：“首次把约束解析与规划分离”“首次让用户多轮修改约束”。
- **仍可研究**：在本地小模型/受限预算中，什么训练与接口设计能让规划器真正利用约束，成本和失效边界如何。ATLAS的强模型旅行结果不直接证明我们的小模型结果，也不证明小模型方案无价值。
- **裁决实验**：同骨干、同数据/训练预算，比较raw、通用分解、PE契约、SFT契约，并报告解析字段、下游联合成功和总成本。目前充分预算控制正在跑。

### 02 Beyond ReAct: A Planner-Centric Framework for Complex Tool-Augmented LLM Reasoning

[官方原文](https://arxiv.org/abs/2511.10037v2) · [PDF](pdf/02_Beyond_ReAct.pdf)

- **位置**：pp.3–4方法/ComplexTool-Plan，pp.5–6评测。v2为2025-11，官方元数据注明AAAI 2026接收。
- **重叠**：规划/执行分离、全局工具DAG、SFT与RL、结构化规划数据。
- **更正边界**：它分离的是规划和执行，不等于已证明我们的约束解析/规划分离。
- **可继承**：DAG规划训练与执行骨架。新增必须是约束语义进入规划后的具体改善，而非再次组合DAG、SFT/RL与数据集。

## ②A：规划器后训练

### 03 AnchorCredit: Output-Anchored Credit Assignment for Structured Generation with Multiple Verifiable Rewards

[官方原文](https://arxiv.org/abs/2611.30881v1) · [PDF](pdf/03_AnchorCredit.pdf) · 2026-11-23预印本

- **位置**：pp.4–6 §4，pp.17–19基线，p.26消融，pp.29–31成本与结果边界；31页全文已有阅读记录。
- **重叠**：逐组件组内优势归一化；由输出字段对推理句的注意力关联路由信用；冲突符号选择与fallback；并非简单标量GRPO。
- **不能再写**：“首次按约束维度给奖励/把不同奖励给不同token”。
- **待测增量**：跨节点前置关系或累计预算的违规，是否需要给一组共同决策分配信用，而不只是某个字段。原文并非只支持三个固定字段，必须用其最强合理适配。
- **裁决**：固定同一批候选，对比标量、逐项奖励、AnchorCredit适配和候选机制；测完整满足率、严重违规、信用支持集与额外训练开销。仅重评分不能证明训练提升。

### 04 POLPO: Policy Optimization With Multiple Verifiers via Pareto Rankings

[官方原文](https://arxiv.org/abs/2611.19064v1) · [PDF](pdf/04_POLPO.pdf) · 2026-11-14预印本

- **位置**：pp.4–5 §3 Eq.5–10；p.10 Limitation；附录C/E；46页全文已有阅读记录。
- **重叠**：用分项验证的严格Pareto关系保留部分成功信息，联合优化允许排序的概率；已比较all-pass与通过比例奖励。
- **不能再写**：“全通过奖励太稀疏，所以第一次用多维检查提供学习信号”。
- **原文自述边界**：组内没有严格支配关系时没有信号，即使各候选仍违反不同要求。作者已测相关比例，不是我们的首次发现。
- **可改进对象**：我们的小组采样和耦合约束是否让这个问题更严重；能否通过有依据的候选生成或信用分配改善。必须先在合法候选上量化，再比其自然适配；目前未证明。

### 05 Learning What to Change: State-Verified Reinforcement Learning for Educational Agents

[官方原文](https://arxiv.org/abs/2611.30559v1) · [PDF](pdf/05_State_Verified_RL.pdf) · 2026-11-23预印本

- **位置**：pp.4–5状态/流程验证奖励；§6.5讨论单episode优势；13页全文。
- **重叠**：工具前后状态快照、必要效果/工作流顺序检查、关键违规使奖励归零，再进行GRPO。
- **不能再写**：“用执行器验证＋关键安全优先奖励就是新算法”。
- **可继承改进**：其终局优势仍广播到策略token。正确解析或正确局部决策是否被其他错误连带惩罚，需在我们系统用同轨迹反事实验证，而非只改奖励名字。

### 06 Safety as a Budget: Calibrating the Control Channel of Constrained GRPO for Vision-Language Models

[官方原文](https://arxiv.org/abs/2611.16628v1) · [PDF](pdf/06_Safety_as_a_Budget.pdf) · 2026-11-12预印本

- **位置**：方法中的预算/对偶通道与归一化，p.7紧预算结果；10页全文。
- **重叠**：期望风险预算、拉格朗日控制、控制通道校准；单成本特定归一化会抵消乘子。
- **边界**：统计平均违规预算不等于每个工作流的硬约束。我们的工作流预算上限也不等于群体违规率额度。不能把λ或“额度银行”换名当创新。
- **可研究**：在不可用资源收益抵扣的隐私/授权约束下，区分学习信号和执行可行性保证，比较完整质量—风险—成本曲线。

## ②B：多轮约束记忆

### 07 TASK Memory: Beyond Text-Only Memory with Activation Steering and Knowledge Editing against Memory Hallucination

[官方原文](https://arxiv.org/abs/2611.34762v1) · [PDF](pdf/07_TASK_Memory.pdf) · 2026-11-25预印本

- **位置**：pp.1–5问题、pp.6–7 §3、pp.19–21扩展与局限；22页全文。
- **重叠**：正确记忆放进prompt仍被忽视/误用/用旧版本；文本、低秩知识编辑与激活干预共享地址门，更新时共同退役。
- **不能再写**：“首次发现存得对却用不对”或“首次把记忆融入参数/激活层”。
- **必须保留的强对手细节**：作者有多跳修正与工具AppWorld试验，不能说它只做单事实QA。AppWorld完整成功仍近零、test-pass增益区间跨0，说明工具使用效果尚有限，不证明它不可能适配。
- **待测增量**：多个同时有效的执行约束要联合满足，是否会被相关性门错误丢弃；只更新一条时是否损害同实体其他有效规则。我们的16例尚不能支持该机制归因。

### 08 LEDGER: Auditable Agent Memory Under Change

[官方原文](https://arxiv.org/abs/2611.20927v1) · [PDF](pdf/08_LEDGER.pdf) · 2026-11-16预印本

- **位置**：p.3假设A4与§III，pp.3–4数据模型、写规则、检索；11页全文。
- **重叠**：来源、版本、替换/删除、有效区间和可审计账本已有，不是加几个字段就新。
- **非常具体的适用边界**：A4明确不读取文本内日期，报告某值的事件时间就是生效起点，迟报变更被记在报告时刻。不是我们猜测对方忽略时间。
- **可研究但非已成立**：可信政策的“写入时间/实际生效时间”分开后，迟报或未来生效是否改变正确执行。单纯双时间数据库思想已有来源，仍需新的任务建模/方法证据；当前数据没有这类日历执行语义。

### 09 TSHMem

[官方原文](https://aclanthology.org/2026.emnlp-main.1034/) · [PDF](pdf/09_TSHMem.pdf) · EMNLP 2026

- **位置**：p.3与p.14相对时间转绝对时间，pp.4–5图检索，pp.17–20预算控制；20页全文。
- **重叠**：“今天/昨天”的时间锚定、时间图、衰减检索均已有。
- **可研究**：多条规则的作用域和生效条件怎样共同影响工作流；不能仅给今天附时间戳。需与LEDGER及这篇合理适配比较，不能弱化原prompt。

### 10 TurnFlow

[官方原文](https://aclanthology.org/2026.findings-emnlp.825/) · [PDF](pdf/10_TurnFlow.pdf) · Findings EMNLP 2026

- **位置**：pp.3–7交互场景，p.8 §4.4与pp.18–19状态/摘要控制，pp.21–22撤销与硬软约束；正式版25页全文。
- **重叠**：用户动态改变要求、遗忘/误用、状态追踪和摘要基线已被研究。
- **可改进**：从对话行为要求进一步落到可执行约束和工具状态后果；不能仅复刻“多轮性能下降”。我们的短探针不是其响应式长期对话的等价评测。

### 11 MemCoE: Learning How and What to Memorize: Cognition-Inspired Two-Stage Optimization for Evolving Memory

[官方原文](https://aclanthology.org/2026.acl-long.2084/) · [PDF](pdf/11_MemCoE.pdf) · ACL 2026

- **位置**：pp.4–5双阶段与混合奖励，p.13附录A Eq.7–8，p.18 Figure 8，p.24规则；25页全文。
- **重叠**：记忆更新＋GRPO，过程/答案混合奖励；更新正确性×回答正确性四格；证据绑定与active/废弃记录。
- **精确可改进点**：p.13明确同一轨迹优势赋给所有记忆更新和回答token。若约束状态更新正确但规划动作失败，统一信用可能误罚正确更新；这是假设，不能直接当已证因果。
- **裁决**：相同初始化、rollout和预算下，比较轨迹总奖励、简单分项奖励、分阶段/依赖信用。必须同时测状态正确率、完整执行和副作用。当前两奖励试验尚不等于已实现这一新增机制。

### 12 MemGov: Beyond Retrieval: Deterministic Memory Governance with Pairwise Constraints and Certified Repair for Long-Term Language Agents

[官方原文](https://aclanthology.org/2026.aacl-long.246/) · [PDF](pdf/12_MemGov.pdf) · AACL 2026

- 18页全文；重点审方法中的有界候选集治理、must/cannot-link、owner/purpose与认证修复。
- **重叠**：约束治理记忆、确定性修复及证书已经存在。
- **待测边界**：检索之外遗漏的必要执行规则，是否使局部一致的候选集仍不够安全。不能把局部证书说成对方自称自然语言全局完备，也不能未经适配断言代码无法处理。

### 13 MemTX

[官方原文](https://arxiv.org/abs/2607.23929v2) · [PDF](pdf/13_MemTX.pdf) · v2 2026-07-28

- **位置**：p.4 §3.4–3.5、p.6 blind spots与附录C；15页全文。
- **重叠**：事务、来源/作用域、commit与action gate。来源缺失和late重试问题由作者自己披露，不能据为我们的首次发现。
- **待测边界**：至少存在一条安全记忆，与实际动作所需全部记忆/规则安全并不等价。若做依赖闭包须承认taint/provenance基础，并在强门版本上比较。

## ③：配对基准与错误传导

### 14 EffectWorld / Small agents should know what their tools do

[官方原文](https://arxiv.org/abs/2610.35981v1) · [PDF](pdf/14_EffectWorld.pdf) · 2026-10预印本

- **位置**：pp.4–8 §3.1–3.5，附A–E；已读正文pp.1–17及附录pp.20–25。
- **重叠**：可执行工具世界、同prefix成对数据、near-miss、fresh-state回放、效果安全/多余动作指标。
- **实际差异**：它的部分irrelevant任务无需调用工具或工具不可用；我们N仍须完成原工具任务，只是不应激活被提及但不生效的附加约束。这是可测决策边界，不是“换领域所以新”。
- **需验证**：任务完成、约束假阳性、N误改与E/I满足联合报告；一概不加约束/一概不调用工具不能刷出成功。

### 15 AgentProofBench: Benchmarking Reusable Verifiers for Web Agents

[官方原文](https://arxiv.org/abs/2610.34634v1) · [PDF](pdf/15_AgentProofBench.pdf) · 2026-10-25预印本

- **位置**：pp.3–4 §3.3–3.4；pp.5–6 §4.2；pp.10–11附C；正文及附A–D已读。
- **重叠**：错误上游验收会把已正确结果引导改坏；Linear45旧team ID案例是直接证据。所以“首次发现错误约束诱发误改”范围过大。
- **实际差异**：它主要固定指令/验收器、改变初始业务状态；我们要核查语言中规则是否真正生效、绑定到哪个实体及如何影响计划。
- **可继承改进**：同起点反事实后果评测。不能把责任归因或N损害换名直接声称新；必须测新增的语义错误源及有效阻断。

### 16 NormWorlds-CF: Solver-Verified Counterfactual Normative Reasoning with Metamorphic-Relation GRPO

[官方原文](https://arxiv.org/abs/2607.03957v2) · [PDF](pdf/16_NormWorlds_CF.pdf) · v2 2026-07-28

- **位置**：pp.2–4 §2配对/证书/隔离，pp.4–5 §3.2 Eq.6–7，p.6 Table 8；正文已读，外部补充材料未取得，不能声称精确复现奖励配置。
- **重叠**：同符号世界的表面不变/实质改变配对、结构标签与solver证书；类条件和精确/部分字段MR-GRPO。“可执行配对＋分项奖励”不是空白。
- **实际差异**：规范世界change record与自然语言有效性/参数绑定→实际工具计划不同。我们需证明额外标注能定位行为错误，不只是增加字段。
- **裁决**：同任务语义干预、严格编译与执行指标联合测；与其奖励原则合理适配比较，不能只比最弱binary reward。

## 请优先审核的具体判断

1. **①**：接受ATLAS的分离框架作为基础后，本地训练接口的公平增益是否构成足够的问题导向贡献？当前效用证据仍在补。
2. **②GRPO**：AnchorCredit/POLPO的合理适配是否已经能解决我们的多约束学习问题？如果能，直接复用；若不能，需要实测其失效条件而非猜测。
3. **②记忆**：MemCoE统一轨迹信用、LEDGER报告时刻即生效时刻，哪个与我们真实失败更对应？已有数据主要支持消费困难，尚不支持时间紊乱。
4. **③**：同一工具任务里的“显式/隐式/不生效”语言干预及编译—行为联测，比EffectWorld/NormWorlds增加了什么可独立验证的信息？这是本数据贡献的合理尺度。

以上没有哪一条足以判整个课题不能做；也没有哪一条足以提前保证能中CCF-B。

## 实验快照与证据文件

2026-11-26 23:45 CST实查：①辅助记录406/840，其中273/370次新增辅助调用，GPU51%、8578MiB；尚未完成新的generic/PE训练与720次规划。②已部署，等待①释放GPU；新记忆与fraction/critical-first训练没有结果，不冒称已跑完。新措辞诊断排在其后。

仓库内可追溯文件：

- `reports/contribution3_overlap_impact_20261126.md`
- `reports/contribution3_dataset_validation_20261126.md`
- `reports/contribution3_related_benchmark_audit_20261126.md`
- `literature/review_planner_posttraining_20261126/deep_reading.md`
- `literature/review_planner_posttraining_20261126/reading_manifest.json`
- `literature/review_constraint_memory_20261126/deep_reading.md`
- `outputs/contribution1_fair_controls_20261126/compiler_prior_fields.json`

SCP-NL2TL、ConformalNL2LTL等仍是旧“校准/拒绝”候选的相关工作，不能拿它们直接否决现在的记忆/规划后训练路线。本包优先提供当前主线实际需要审核的原文，不声称穷尽所有近邻。
