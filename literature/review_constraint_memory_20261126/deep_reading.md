# 约束记忆与后训练：原文证据及改进边界

核查日：2026-11-26。页码均为本地PDF从1开始的物理页码。PDF、抽取文本、分页文本、来源核验收据保存在本目录。全文读完8篇共149页；ComplexIF仅收集，尚不据其判断创新覆盖。TurnFlow以ACL正式25页版为准，保留26页预印本供溯源，不混用页码。以下作者结果不是我们复现结果。

## TASK Memory — 2026-11-25，22页全文

- 原文：[TASK Memory: Beyond Text-Only Memory with Activation Steering and Knowledge Editing against Memory Hallucination](https://arxiv.org/abs/2611.34762v1)。题名、ID、日期见task_memory_source_check.json；PDF为task_memory.pdf。
- p1–5的问题正是正确记忆已被放进prompt，但模型忽略、错用到其他实体，或者采用旧版本。不能把“从存储转向使用”当我们的首次主张。
- p6–7 §3：T为文本，E为可卸载低秩知识编辑，S为adopt/restrain激活向量；三者共享内部地址门。E利用MLP key与协方差，S在冻结底座上训练，干预最后prompt位置及生成位置。
- p7 §3.4：UPDATE时旧T/E/S一起退役，DIFFERENT则共存；用BM25 top2、地址检查与自身模型判断，非oracle事实ID。
- p7的组合边界很具体：多跳问题的桥接实体不出现在问题里，负向向量可能压掉必要证据，因此多跳只使用v+。这是作者已识别并修正的边界，不能说其完全忽略多跳。
- p8实验覆盖CounterFact、zsRE、MQuAKE、LoCoMo及多模型；按主体/会话划分，冻结test，一次测试，分组bootstrap。不是仅造几个例子比较prompt。
- p19–20：同主体多属性时address-only误退役47%记忆；完整方法仍约10% sibling confusion。不能拿address-only当其最强版本。
- p20表13：shared direction与每记忆S差0.99pp，CI跨0；作者已经给出简化线索，不是我们首次发现。
- p21：LongMemEval oracle 128题，全部抽取facts 99、完整oracle session 109、BM25 96、literal-key verification仅39；多事实同时paired S下降25pp。该结果推动其LoCoMo语义地址改动，不能用旧literal门冒充最新完整方法。
- p21 AppWorld附加实验：57个dev任务、8B ReAct、最多12步；完整成功约0；T与T+S平均test-pass .259→.281，+2.21pp CI[-.35,5.41]，不显著。因此不能说其没测工具agent，也不能说其已解决工具执行。
- p19成本：单记忆E约4秒、S约25秒；需计入频繁修改的写入成本。参数更新/激活干预并非“纯工程prompt”。
- 可继承：作用域/版本与使用控制；可检验增量：多个当前有效硬约束需联合满足时，单记忆相关性门如何保证动作所需证据不被压掉；修改约束后不应无条件退出同实体其他约束。
- 当前证据不足：我们的oracle规划失败不能直接解释为参数知识冲突；尚未复现TASK Memory或核其官方代码，不能宣称胜过它。

## TurnFlow — 2026年10月正式版，25页全文

- 原文：[TurnFlow](https://aclanthology.org/2026.findings-emnlp.825/)，本地turnflow_acl.pdf。
- p3–7：自建490场景、9领域、5挑战、12模型，平均约9.1轮；BRIDGE把LLM感知、规则决策、LLM生成分离，用户会根据agent反应行动；不是静态历史QA。
- p8 §4.4及p18–19：有单轮整合、状态追踪、摘要、自纠正控制；200例上这些策略的总体改善很小，最多约0.6pp，不能说所有模型所有子组都只有0.6pp。
- 原文明确状态保留与正确使用不同，摘要可能固化过期执行框架。p21含撤销后再次引用的例子；p22区分硬约束与软偏好。
- p9：固定重放比响应式用户容易，且回放依赖生成它的源模型。我们短显式模板探针只能诊断，不能直接当现实多轮对话基准。
- p10：标准是作者设计的对话policy；我们可增加外部工具执行真值，不能据此称其没有可判定规则。
- 评分：LLM抽证据＋确定性规则；仍需报告抽证据误差。p15图与正文的局部数字/分母存在差异，不用未经澄清的精确数字作核心论据。
- 可继承其场景、用户响应、单轮恢复控制；我们的增量须落在可执行约束状态与行为，而不是再做普通遗忘率。

## TSHMem — 2026年10月，20页全文

- 原文：[TSHMem](https://aclanthology.org/2026.emnlp-main.1034/)，本地tshmem.pdf。
- p3、p14原prompt明确要求相对于原对话时间把yesterday/today/tomorrow转换为绝对时间，故“给今天加时间戳”不新。
- p4–5：分层语义图、时间意图、event anchor、检索/PPR与时间衰减。p14–15给出具体元数据、查询与回答提示。
- 使用公开LongMemEval S*与LoCoMo，NetworkX图＋模型抽取/回答，无端到端训练；说明工程系统也可以通过建模、消融、成本实验形成研究。
- p17–20专门检查prompt和证据预算控制；baseline在控制后变化明显。我们必须同模型、同证据内容/预算，不把提示更长归功于算法。
- p9局限包括隐式偏好持久性、稀疏证据、抽取错误传播与图成本。
- 可检验边界：写入时间、谈及的事件时间、规则生效时间不相同。例如今天补录昨天的规则，不能覆盖今天已经生效的新规则；需要以原文规则的最佳合理实现作对照。
- 当前ConsDAG没有日历生效区间执行语义，不得把现有duration deadline当作上述时间语义已完成的实验。

## LEDGER — 2026-11-16，11页全文

- 原文：[LEDGER](https://arxiv.org/abs/2611.20927v1)，本地ledger.pdf。
- 版本、来源、删除/替换、有效时间与审计账本已有具体方案，不能把添加这些字段单独当方法贡献。
- 原文主要检查变化中的事实记忆和回答；它并非我们下游工具执行器的复现结果。
- 候选边界是由有效记录到动作的约束适用性和完整覆盖，而非“首次可审计记忆”。记录event time为valid time的评测不能自动代表已覆盖迟报政策和未来生效政策。
- 可继承其生命周期与审计要求；是否适合可信数据空间的规则更新需运行适配实验，不能因为原任务是QA就断言代码不能支持规则。

## MemGov — AACL 2026，18页全文

- 原文：[Beyond Retrieval: Deterministic Memory Governance with Pairwise Constraints and Certified Repair for Long-Term Language Agents](https://aclanthology.org/2026.aacl-long.246/)，本地memgov.pdf。
- 检索后的有界候选集上做确定性治理，支持must/cannot link、owner/purpose等，不只是“记忆相似度排序”。
- 其认证/修复针对已检测到的约束和有界候选集，不等于语义抽取完备，不能从局部证书推论整个自然语言任务安全。
- 可继承治理层；候选测试为工具需要多个证据而部分根本没有进入检索集时，治理后看似一致是否仍遗漏义务。
- “把约束用于记忆治理”已覆盖；动作所需约束闭包若作为新机制，需与其强版本、全状态输入及简单符号方法比。

## MemTX — 2026-07-28 v2，15页全文

- 原文：[MemTX](https://arxiv.org/abs/2607.23929v2)，本地memtx.pdf；不是11月稿。
- p4 §3.4–3.5：事务记忆、来源与作用域、commit及动作门控。强门要求至少存在一条action-safe memory；附录C也包含强门，不能只拿弱门作baseline。
- p6作者自己的scope blind spot：复制私有信息到共享摘要而未声明parent，来源检查失明；规则只对已记录provenance有效。
- p6时间blind spot：被判late的写入被新事务重试，可能不再被当成late。不能包装成我们的新发现。
- 自建90例（60trap＋30control）和56组合，11个确定性mock工具（6不可逆），另有24退款下游episode；主集1–4轮、中位2轮。
- 官方代码：https://github.com/lxy1134/MEMTX 。本轮尚未下载/核实现；只作论文级边界，不宣称代码绝不支持改进。
- 可检验增量：动作真实读取的输入/记忆是否全部有适用且有效的来源；避免“存在一个安全记录”替代“这次动作的所有必要记录安全”。动态taint、来源闭包本身有前史，必须清楚归属。

## MemCoE — ACL 2026，25页全文

- 原文：[Learning How and What to Memorize: Cognition-Inspired Two-Stage Optimization for Evolving Memory](https://aclanthology.org/2026.acl-long.2084/)，本地memcoe.pdf。
- p4–5：文本guideline诱导＋GRPO学习更新；R=(1−λ)R_guideline+λR_answer。前项由解析与LLM评分格式/结构，后项为最终答案正确。
- p13附录式7–8原文明确：同一个轨迹advantage赋给全部memory-update和answer tokens。不是已经按每个约束的真实后果分配信用。
- p18图8已有“记忆更新正确/错误×回答正确/错误”四格，不能再把分开评估状态与行为当首次方法贡献。
- p24 guideline已有证据绑定、最新支持记录active、废弃原因、去敏；也建议不保留one-off transient details。可信工作流里临时有效的禁令可能必须保留，这个适用边界可测，不能把原个性化任务准则直接判错。
- 300 PersonaMem训练例、PersonaMem/PrefEval/PersonaBench公开基准、4×A6000；p17含QA-only SFT/PPO/GRPO对照，p18含四格；训练和模型成本不能遗漏。
- p9限制：评分器可靠性、重复更新累积错误、固定目标。我们的候选是用执行器核约束更新和动作后果，需超过简单分别加奖励的基线。
- 改进对象可选该文，但“记忆＋GRPO”“两个阶段”“加过程奖励”“四格分析”本身都不能算新增机制。

## MemSearcher — ACL Findings 2026年7月，13页全文

- 原文：[MemSearcher](https://aclanthology.org/2026.findings-acl.736/)，本地memsearcher.pdf；有2025预印本，不说成11月新作。
- p4式6–7：multi-context GRPO，把轨迹advantage传播给各轮，A_ij=A_i；环境token不反传。
- p5奖励为格式＋最终答案F1；不是逐约束可执行验证奖励。
- Wikipedia/E5环境，NQ/Hotpot训练，7个公开QA评测；记忆1024，G5，verl实现。
- p12：8H100（14B为16H100）、全参数训练、lr1e-6、KL.001、1epoch；不能直接称符合当前本地低算力预算。
- 官方代码：https://github.com/icip-cas/MemSearcher 。本轮论文全文已读，未声称代码复现。
- 可继承多轮训练组织、mask与成本口径；适配我们的执行器后必须先与原轨迹级信用作同预算对照。

## 本轮形成的研究问题，不是已证实贡献

我们需要区分：用户变更是否被正确转成当前状态；当前状态是否被规划器正确使用；合规计划是否仍出现不必要编辑。基础分解已有工作，新增贡献只能落在它们在可信执行条件下的具体失效及有效修正。

优先验证“多条同时有效的约束被当作互斥记忆选择”和“正确状态仍不能指导资源/工具组合”两个不同解释。先用固定规划器比较真实预测状态与oracle，不要把oracle改进当作可部署记忆方法。当前16例试点只支持存在消费瓶颈，尚不支持长期记忆衰减或时间紊乱的结论。

后训练候选以MemCoE和本项目已精读的Fine-Grained Credit为起点：约束更新操作与规划动作分别核验，验证全轨迹同奖是否惩罚了正确更新；逐项奖励/Pareto排名是必须超越的已知基线。隐私和授权等硬约束不允许用预算收益抵扣。模型更新尚未测该机制，不能提前写提升。
