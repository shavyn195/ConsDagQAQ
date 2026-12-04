# ③ 近邻基准全文贡献覆盖审计（2026-11-26）

## 结论与阅读边界

**③仍有可检验增量，但“合成可执行世界、配对反例、确定性验证、分组留出、字段与行为分开评分”都已有明确近邻，应引用继承。** 当前最有辨识度的组合是：在相同工具任务中，区分“约束明说/需推导/虽被提及却不生效”，把有效性、参数/角色绑定与证据片段接到执行结果和不必要修改。这与下述论文的问题并非相同；其价值需要由这一组合能揭示额外失败来证明，不能由组合名称或“首次”证明。

本轮核四篇，其中两个主要近邻为2026年10月。另保留直接规划基础ComplexTool-Plan与机制更接近的2026年7月NormWorlds-CF。日期新不能代替技术接近度；较早基础仅用于明确继承边界。

本轮重新查询arXiv官方API，核对题名、版本和时间；元数据原文在 `outputs/contribution3_dataset_validation_20261126/benchmark_metadata.xml`，简表在同目录 `benchmark_metadata.json`。下述“已有机制”来自本地PDF原文抽取，**不是旧笔记或摘要的转述**。页码均为该PDF页码。

| 文献 | 已核版本/时间 | 本轮实际阅读 | 明确未核 |
|---|---|---|---|
| **Small agents should know what their tools do / EffectWorld** | [2610.35981v1](https://arxiv.org/abs/2610.35981v1)，2026-10-26；PDF封面署10-28 | pp.1–17正文全部，pp.20–25附录A–E；数据、目标、实验、失败分析和限制均读 | 项目RESULTS.md、完整生成器/训练日志未下载复现；未证正式录用 |
| **AgentProofBench: Benchmarking Reusable Verifiers for Web Agents** | [2610.34634v1](https://arxiv.org/abs/2610.34634v1)，2026-10-25 | pp.1–8正文全部，pp.9–12附录A–D；构造排除、语义审核、统计协议与轨迹案例均读 | companion Evidence Index及状态档案未执行复现；未证正式录用 |
| **NormWorlds-CF: Solver-Verified Counterfactual Normative Reasoning with Metamorphic-Relation GRPO** | [2607.03957v2](https://arxiv.org/abs/2607.03957v2)，首发2026-07-04、修订07-28 | pp.1–7正文技术章节，表1–8；本地PDF共9页，后两页参考文献 | 正文反复引用的独立supplementary material未在该9页PDF内，本轮未取得；权重细目/完整生成器不可视为已复现 |
| **Beyond ReAct / ComplexTool-Plan** | [2511.10037v2](https://arxiv.org/abs/2511.10037v2)，首发2025-11-13、修订11-25；官方API comment为Accepted by AAAI 2026 | pp.1–7正文技术章节，数据管线、训练、数据量和指标；本地PDF共9页，无独立附录 | GitHub实际数据/划分脚本本轮未执行核查；正文未讲清的划分细节不代作者补全 |

本地PDF依次为 `literature/library/03_paired_benchmark/{2610.35981_EffectWorld,2610.34634_AgentProofBench,2607.03957_NormWorldsCF}.pdf` 与 `literature/library/00_base/2511.10037_BeyondReAct.pdf`，已解析全文在对应 `literature/extracted/library/.../*_fulltext.txt`。

## 1. EffectWorld：直接继承可执行工具世界与同前缀反例

**它解决的问题**：小模型虽能生成格式正确的工具调用，却不遵守调用对状态造成的作用，可能未经确认删除、重复写入、无谓读取；研究调用效率与effect safety能否迁移到未见工具。不是笼统“工作流安全”。

| 维度 | 原文机制与证据位置 | 与当前③的关系 |
|---|---|---|
| 构造 | §3.1–3.3 pp.4–6：工具声明PURE/READ/WRITE/DESTRUCTIVE、幂等性、读写footprint；种子生成状态；每个任务有目标谓词、最优/朴素计划及gold trace | “可执行世界产生gold”已有。我们的工具谓词更窄，不可声称执行世界更通用 |
| 配对 | §3.5 pp.7–8：同一对话prefix下chosen/rejected下一步；优化器删冗余调用，规则修改工具/参数、制造未确认/重复写等错误 | 不能把“同世界只改一步的难负例”当首次。我们的主配对单位是用户需求E/I/N，另对每条约束给只违该条的完整计划反例 |
| 参数与证据 | §3.1工具JSON schema；§3.5和附C Fig.5 p.23有wrong_arg_value单值变化；§4.1 p.8标注被抑制的输出token span | 输出动作span不等于输入文本证据span。其已读schema未定义我们的每条`type/state/scope/params/evidence_span`编译记录；不是“对方不评参数” |
| 执行验证 | §3.3 p.6：fresh state回放；目标、最终回答事实、无无关实体变化及effect safety联合成功；独立记录违规/额外调用/延迟 | 无LLM judge、附带行为与损害指标均已有。我们只能在可信数据使用谓词及约束激活错误上提出更专门诊断 |
| 切分 | §3.4 pp.6–7：498同分布、775 hard（新task kinds及干扰工具）、547未见commerce；全不共享训练seed | 已有未见任务/工具域。我们的tpl/tool/struct/composition是另一种控制设计，不天然更强；struct仍为复合分布变化 |
| 合成/真实 | §3.6 p.8训练混合生成世界轨迹与公开tool-use语料；§4.4 p.10另测BFCL与NESTful；§7 p.16明确template utterances、脚本用户不改变主意 | 我们同样不能借领域名字宣称真实业务验证。EffectWorld已有独立外部基准，我们目前没有等强证据 |

**重要细节**：附A Table9 p.20明确19个概念类别中 `serialized_calls` 没有实际产生训练对，实际world pairs只有17类，不能只读摘要说“19类都实验过”。正文§4.2 p.9的public near-miss借TF-IDF筛相近工具后再由base模型拒绝筛选，不能把所有near-miss都称为完全符号认证；world replay与public数据筛选是两种来源。

**对③最有价值的可测差异**：EffectWorld的irrelevant/near-domain样本多数是“任务无需工具”或“所需工具不可用”，以call/ask/decline为动作边界。ConsDAG的N仍要求完成原本有工具的任务，只是不应因撤销、豁免、允许或他方规则增加约束。评测单位是“是否激活一条约束”，不是“是否进行整个工具任务”。这不排除EffectWorld可扩展到类似问题，但当前已读协议没有给每个同任务E/I/N三元组及其编译绑定标签。

**继承后该做的裁决**：固定同一task/default，比较把N简单视为no-tool/decline与正确空约束但继续任务，分别报任务完成、N误触发和误改；同时检查E/I受损，防止学成“一概不加约束”。现有三元组与执行器已能完成该诊断，无需另造“可信”故事。

## 2. AgentProofBench：已覆盖错误上游判定造成下游误改

**它解决的问题**：用户指令保持不变，但初始业务状态中的实体绑定/待保留值变化，冻结的验收程序可能仍记住旧答案；进一步测错误验收如何影响继续执行和最终交付。

| 维度 | 原文机制与证据位置 | 与当前③的关系 |
|---|---|---|
| 构造与真实边界 | §3.1–3.2 pp.2–3及附A p.9：Agent-Diff企业服务副本、普通authenticated APIs、版本化reference predicates；97任务/79families，另说明20个family-disjoint development任务 | 真实风格企业API副本，不等于原生产用户轨迹；比我们的小型抽象工具世界更贴近业务状态 |
| 配对控制 | §3.3 pp.3–4：固定public instruction和verifier；Source/Background/Related三条件；每条件有成功、合法替代和失败，保留对应fault recipes | “相关改变/无关改变”的控制和同题局部干预已有。我们固定世界主要改语言有效性；它固定语言改当前状态义务 |
| 必要性见证 | §3.3 p.3：`source-decision witness`要求源状态合法的决策在Related状态失效，排除无意义状态变化 | “counterfactual必须实际改变判定”已有。本数据每条约束的反例必须只违反该条，是约束级必要性实例，不是首创见证思想 |
| 参数/证据 | §3.2 pp.3、附A pp.9–10：实体身份、值、集合、关系和preservation；before/after API与reference连通，完整指令→谓词案例 | 它已精细测绑定，不可说别人只看最终成功。它的证据是业务状态/API；当前编译器额外输出自然语言span、约束类型及状态 |
| 执行影响 | §3.4 p.4、§4.2 pp.5–6、附C pp.10–11：22families，44轨迹、88saved openings、352 policy outcomes；actor stop/neutral continue/program gate/online gate；区分修好、改坏、拒交 | “错误约束或验证使正确工作变坏”不是空白。我们的上游源是NL约束编译，仍须用同起点反事实证明这一源头的额外失败 |
| 验证与独立审查 | §3.2 p.3、附A p.9：native与API reference一致；另有195 states的盲GPT-6审核，191/192 resolved一致，3 indeterminate | 作者明确是LLM-as-judge审核，不能说人工。我们有独立回放但人类盲审仍待完成，不能拿自验证压过其外部审核 |
| 划分与限制 | 附A pp.9–10公布100原任务中3个检视后排除、19标签变化以及所有原产物；附B按family bootstrap并保留Unknown/Error分母 | 提醒本数据未来修语义需另版本、保留旧数据；同group E/I/N不能当独立样本算显著性 |

正文§4.2 pp.5–6记录3次reference-defined regression，均在panel-error组；Linear45案例中，验收旧team ID导致拒绝正确结果，后续把两条issue改回旧team而错误通过。**不应再说“我们首次发现上游噪声会放大为编辑损害”**。可提出的是更窄的“NL编译中本不生效的规则被激活，如何与计划错误区分并测其因果损害”。

本论文也不是证明gate永远无用：它比较的是具体generic反馈与停止策略，neutral continuation在该协议下最高；其他有结构化反例的反馈不在这一因果对照内。不能弱化对方，更不能拿其负结果否决所有记忆/修复方法。

## 3. NormWorlds-CF：最直接的配对符号基准与GRPO归属

**它解决的问题**：最终normative verdict正确可能由捷径获得，证明/反证/规则支持结构却错误；用同一符号世界的可控变换区分表面不变和实质改变，再研究奖励结构。

| 维度 | 原文机制与证据位置 | 与当前③的关系 |
|---|---|---|
| 构造 | §2.1–2.2 pp.2–3明确分离symbolic world、text rendering、solver labels；有限事实、typed rules、priority graph，确定性solver产生answer和certificate | 合成文本与可执行gold分离已有，不是本数据首创 |
| 配对 | §2.3 pp.3–4：canonical世界+四variant；surface_invariant、distractor_invariant、support_delta、priority_delta；变换前后solver traces给差异 | 已有不变/改变配对且避免只判最终答案。我们的E/I是同约束不同表述/推导，N是规则提及却不生效；差异在语言有效性边界，不是“也有对比对” |
| 结构标注 | §2.2–2.3、Table1/2：decisive/defeated rules、minimal support、argument status，以及relation/answer/support/status/attack五字段change record | 结构正确性vs答案正确性已被直接研究。当前的数值/工具角色/原文证据span是编译接口目标，不能把所有结构记录泛称首次 |
| 证书与反例 | §2.2 p.3给proof/falsification错误类型，规则优先级由graph reachability处理，minimal support用子集搜索 | 求解器认证反例和typed failure taxonomy已有。我们的“仅违反第i条且满足其余”是工作流约束落地的具体认证要求 |
| 隔离 | §2.3 pp.3–4，Table3：270root families、1080pairs；120/30/60/60根族，所有variant同split；OOD留出结构family types | group隔离、template/surface变换与结构OOD都有来源；应引用，不以我们的group_id换名包装 |
| 范围与结果 | §2.1 p.2称受控实验室，不代替真实法律；§4.4 p.6明确OOD、full-record exact和invariant subtype仍弱 | 其承认边界，不能把“人工场景/合成”本身作为缺点再宣称我们解决；我们同样要补真实语言有效性 |

本文还做了surface-varied micro数据（1000 roots、4000 instances；§2.3 p.3），变词汇/实体/rule-id/顺序，并将同root全部rendering留在一个split。不能误称它只对结构化JSON做推理而无语言表面变化。其证书可支撑语义结构，却不自动证明模板文本在自然语言中没有歧义；我们也一样。

**对②的明确归属**：§3.2 Eq.6–7、pp.4–5已将不变/改变类条件、wrong-family惩罚和精确/部分字段credit用于MR-GRPO；§4.3 Table8 p.6报告4B三seed训练中zero-std组比例44.2%→10.8%。所以“按约束维度给稠密奖励”“区别该改/不该改”不能笼统当新算法。它的任务是成对规范世界change record；若在当前管线做GRPO，应比较同初始化/预算下该奖励原则的适配，再证明约束解析误差与规划目标分离引入的额外问题。

注意：完整reward weights、seed细目等被正文放到独立supplementary；本轮未取得，不能宣称已足以精确复现MR-GRPO。

## 4. ComplexTool-Plan：可以直接继承规划训练基础，但并非确定性约束gold

**它解决的问题**：复杂多工具请求的全局工具选择和数据依赖，训练一次输出可并行DAG的planner，之后由强executor执行。它分离的是规划/执行；不能引用它单独证明“约束解析/规划分离已被验证”。

| 维度 | 原文机制与证据位置 | 与当前③的关系 |
|---|---|---|
| 生成流程 | Methodology/ComplexTool-Plan pp.3–4：DeepSeek-V3生成DAG→逆向写query→同teacher从query重新规划作质量筛选 | workflow-first合成不是新。其作者称replanning可保证faithful/optimal，但此处是模型质量过滤，并非确定性逻辑证明 |
| 标注 | Problem Formulation p.3、Evaluation Metrics p.5：工具nodes、依赖edges、DAG exact match；参数/证据编译记录不是已读主评测对象 | 不能说对方没有结构标注；当前新增对象是约束是否生效、参数/作用域/证据以及执行影响 |
| 规模与划分 | Dataset p.5：4,535 ModelScope APIs，3,000 SFT；RL筛787后8:2；规划评测另称500 Easy+500 Hard | 不能把787×20%和1000规划评测混为同一个test。本文没有足够信息证明root/template隔离，当前不作“它有泄漏”的判断 |
| 负例/留出 | Training p.4是SFT模型筛除总对/总错，留下高方差RL问题；StableToolBench有Inst/Tool/Cat与I1/I2/I3 | 不是本数据E/I/N同任务控制；但未见工具/类别评测已有，不是我们的首创 |
| 验证 | p.4 reward先罚JSON/cycle/disconnection，后给edge F1及exact-match；p.5另在StableToolBench用GPT-4o执行，缓存/API模拟稳定环境 | “会输出合法图”与“遵守声明约束”不是同一指标；可继承图规划器，再接当前约束目标与行为评分 |
| 实验边界 | Tables1–2 p.6：SFT+RL的DAG EM改善不代表每个字段都改善，例如4B Hard edge F1 0.627→0.621，EM0.241→0.259；0.6B因不稳定未报RL | 不应宣称GRPO天然提升全部维度；当前多维指标和N损害要同时保留 |

## 5. 汇总：能保留什么，必须承认什么

| 主张 | 已有直接覆盖 | 当前可保留的限定增量 | 本项目当前证据 |
|---|---|---|---|
| 构建可执行工具约束基准 | EffectWorld；AgentProof | 面向使用控制/运营约束的受限世界，联合语义编译和规划行为 | 全量文件/执行检查已通过；非真实部署 |
| 配对与难负例 | EffectWorld同prefix；NormWorlds同root；AgentProof同初态干预 | 同工具任务下E/I/N语言有效性干预，并为每条形式约束给必要性反例 | 5,700组三元组；gold/witness通过；隐式原文唯一性待盲审 |
| 细粒度标注比最终答案有用 | NormWorlds；AgentProof绑定与谓词 | `state/type/scope/params/evidence_span`编译层对接任务完成/约束满足/N误改 | strict与行为差距可测；需用差距找机制，不只列字段 |
| 结构/模板/工具泛化 | 四篇各有相应留出 | 同一任务体系内分别披露四个变化轴及偏差 | tpl无尾段精确重复；dev尾段有27%复用；struct是复合变化 |
| 错误检查造成错误修改 | AgentProof pp.5–6直接案例 | 研究NL无效约束被误激活的来源，以及如何避免其进入规划 | 已有N损害现象；当前不是新的通用因果原理 |
| 更贴近可信真实场景 | 不能只凭领域名称成立 | 政策来源→可执行谓词的可审计映射，以及本地部署预算约束 | 原谓词只模拟PII布尔流/审批先后；真实语料和专家审查尚缺 |

**可直接写入论文的受限数据贡献表述**：

> 我们构建面向可信数据空间服务编排的受控合成评测集，在同一工具任务中配对显式、隐式与不生效的约束表述，并提供类型化编译标签、逐约束必要性反例和可执行参考。该设计同时测量约束提取与绑定、下游可行性，以及无有效约束时的不必要修改，避免仅用任务完成率掩盖编译错误。

这里“隐式”是当前生成规范标签；在完成独立可恢复性审核前，应在限制中明说。不要加入“首个”“完整”“真实”“保证合规”“所有DAG”，也不把三个常见部件相加直接宣称算法创新。

## 6. 基于这四篇的具体补强，不再空泛另找方向

1. **接EffectWorld的决策边界，检验N的独立价值。** 对现有固定任务E/I/N同时报任务完成、N约束假阳性、N误改与E/I正确满足。新增“不输出任何约束”及“任何提及都激活”两端基线；两者在E/I/N上应暴露相反错误。该对照可在现有数据CPU回放完成，不是新模型。
2. **接NormWorlds的表面不变性，检验自由表达边界。** 本轮已冻结48条E/N新措辞及对应原48条；①准备评同一冻结模型。保持task、gold数值和见证不变，按group配对报告strict、faithful与N误触发。已有CPU词法探针原/新状态100%/66.67%，说明测试能暴露模板依赖；不能把这当SFT结论。随后独立写作者/审阅者补I，否则不能声称已经证实隐式推导泛化。
3. **接AgentProof的同起点后果测量，归因本数据能揭示的新失败。** 固定同一计划和工具世界，分别消费gold、预测、空约束；先记录原计划合法性，再记录constraint记录错误→计划修改→最终行为。N误改只能归因到明确被激活的约束，不应把所有不合规笼统称编译错。保留原正确改坏、原错修好、拒绝/未产出，按group重采样。
4. **接ComplexTool-Plan的planner训练，证明标签不是装饰。** 在相同planner/数据量/训练预算下比较raw、generic分析、PE contract和SFT contract；再用oracle contract量化parser瓶颈。①已启动补齐臂，结果出来后判定接口价值；没有该结果就不能把数据标注+分离结构直接写成有效架构。

上述四项有具体输入、对照和判决指标。它们能把③与①、②连起来；若已有机制在当前场景同样有效，直接继承并报告，增量只保留被实验验证的额外边界。

## 未核的更新候选

本地另有 **ToolTurns, arXiv:2611.14925v1（2026-11-11）**。本轮仅读第一页摘要/引言作定位，得知其多轮工具对话与checker–fixer，并未完成方法/附录精读，**不纳入本报告覆盖裁决**。它对②多轮任务潜在接近，但不能仅凭“paired turn-level evaluation”认定覆盖E/I/N或记忆状态更新。其他未读文献同理；本报告不是穷尽全球工作的优先权证明。
