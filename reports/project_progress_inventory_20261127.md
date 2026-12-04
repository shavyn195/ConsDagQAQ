# ConsDAG 研究进度盘点（2026-11-27）

## 当前优先级

**先完成正在运行的 component seed43，并与已完成的 scalar seed42/43、component seed42 一起裁决；不要重复启动后三轮。** 当前已回收的局部反事实信用没有主指标优势：它可能提高 safe，但更容易产生超过最少必要量的修改。scalar seed42 的资源子集收益未在 scalar seed43 重现。下一步应解释“合规但过度修改”及标准化×信用位置的交互，再冻结一个可证伪改动；不宜继续放大同一局部信用配方。

**①已有正向开发证据；③自动验证扎实但外部语义证据未完成；②仍是候选方法。** ①充分辅助预算控制、48条新措辞诊断、②真实摘要/状态对照、fraction/critical-first GRPO均已完成并有审计文件。若只读旧计划或台账末尾，会把这些已完成项目错误地再次排队。

本盘点仅阅读本地材料，没有连接服务器、启动训练或修改实验代码/冻结数据。component seed43运行状态来自父任务交接；本文件不以本地部署文件替代远端完成证据。旧中期报告的C1–C5数值按用户说明全部排除，不作任何贡献证据。下文当前数值来自可定位的真实实验产物或明确注明的已存审计报告，不混合不同版本、模型起点与指标。

## 1. 项目历史与证据边界

| 项目/阶段 | 已存在的资产和主要发现 | 当前用途 |
|---|---|---|
| `../algorithmset_trusteddataspace/`，早期PPO/拉格朗日路线 | 有逐类乘子、任务内剩余跨部门额度/时限、敏感度传播及硬候选过滤；历史代码不等于旧模型原始源码。见 `reports/legacy_constraint_training_reference_20261126.md`、`outputs/legacy_constraint_reference_20261126/inventory.json` | 只作机制来源、问题假设与未来基线；不搬用旧中期表格。没有核实独立“跨任务额度银行”机制 |
| `../agentl1_trusteddataspace/`，2026-10至11月服务级Workflow/Requirement IR | 保存PyTRIO、SFT、输出协议、IR三路对照和原始JSONL。11月13日报告结论为当前typed IR不具备性能提升证据，fallback verifier不等于canonical运行时 | 与本项目隔离；不把旧C1–C4统计或LoRA收益拼接入当前ConsDAG主表。源报告 `../agentl1_trusteddataspace/reports/2026-11-13_requirement_representation_results.md` |
| 当前项目pilot/v2/v4 | 独立约束编译、E/I/N、证据与绑定、执行器、强PE、部署成本、旧动作信用/预防信用/修复试验已有完整存档 | 可追溯历史；`reports/consdag_experiments_overview.md`和`consdag_results_index.md`均为11月22日快照，非当前完整状态 |
| v5 | 多尺寸/多seed编译，公开scope/role绑定，完整公开输入单体对照，字段消融，编辑干预与失败可达性分析 | 保留冻结历史主表；不以v6较高分替换，不跨数据版本相减解释为方法增益 |
| v6与11月25–27日后续 | 增加结构/组合切分，三seed编译、强PE、谓词等价审计；匹配训练规划器、记忆、奖励、局部信用控制 | 当前研发资产；实际方法选择仍在开发数据上进行，需要新的冻结确认材料 |

`README.md`仍写“current v2”及早期pending清单，已经明显过时。`experiment_log.md`末尾仍停在11月26日晚排队状态；最新完成状态优先使用对应`completion.json`、审计JSON及11月27日读数。旧报告的“尚未完成”只能按当时时间理解。

## 2. 贡献①：约束编译与规划器消费

### 已支持的结论

当前可检验贡献是：在固定本地模型与公开信息条件下，类型化约束接口配合规划器消费训练，改善受控工具世界中的约束忠实性。不是首次提出“解析/规划分离”，不是任意规划器前插解析器即可获益，也不要求本地小模型在一切条件胜过托管强模型。

**最新充分预算匹配对照已完成。** `outputs/contribution1_fair_controls_20261126/readout_audit.json`状态为`complete_replay_verified`；840条辅助记录、720次新规划调用、23份回收文件。新24组72条planner-dev中，E/I分母48、N分母24：

| 训练输入/推理输入 | E/I faithful | E/I safe | N保持 |
|---|---:|---:|---:|
| raw/raw | 20/48 | 21/48 | 23/24 |
| raw/contract | 18/48 | 20/48 | 24/24 |
| contract/raw | 19/48 | 20/48 | 24/24 |
| contract/contract | 29/48 | 31/48 | 24/24 |
| generic/generic，完整辅助预算 | 20/48 | 21/48 | 23/24 |
| PE/PE，完整辅助预算 | 18/48 | 19/48 | 22/24 |

contract/contract对generic净增9/48；两者无新面板辅助截断。旧144条重测generic为33/96，PE为25/96，旧contract为45/96；旧PE仍1条2048-token残余截断需保留。单seed任务组bootstrap不包含训练随机性；72条是对规划器的新组，不是从未触达最终测试，仍有15条训练需求尾段复用。详见 `reports/contribution1_fair_controls_readout_20261127.md`。

新旧原措辞面板SFT compiler strict/core F1及record exact均1，而新面板规划仍29/48 faithful，说明**这一面板的主要剩余错误在消费/规划**。不能由此宣布所有新语言解析都已解决。raw-trained规划器加入contract由20降18，也直接否定无条件插件收益。

**新措辞诊断已经完成，不应再排队。** 原始与新措辞均为相同24组E/N（各24条），权重冻结；`outputs/contribution1_wording_diagnostic_20261126/readout_audit.json`为`complete_replay_verified`：

| 方法 | 原E faithful | 新E faithful | 新N保持 |
|---|---:|---:|---:|
| raw/raw | 12/24 | 10/24 | 24/24 |
| generic/generic | 12/24 | 9/24 | 24/24 |
| contract/contract | 16/24 | 16/24 | 24/24 |

但compiler strict/core F1从1降至0.93670886，record exact为44/48，N误报3/24。规划总分稳定会掩盖字段退化，且E中有1次正确变错、1次错误变对。该面板由助手改写、未独立语义审核、没有I；不能当作真实用户或隐式语言泛化确认。

### 已完成但不可重复误解的历史证据

- v6 1.7B三seed已经完整审计；模板/结构对DeepSeek的登记非劣效未通过，不能写整体H2成立。4B三seed已回收，五切分平均faithful为100/96.29/99.38/98.14/100%，但其11月26日恢复报告只读取已存执行评分，记录字段后来单独复算一致。来源：`reports/v6_1p7b_three_seed_readout_20261125.md`、`reports/v6_4b_three_seed_readout_20261126.md`、`reports/v6_record_gap_audit_20261126.md`。
- DeepSeek v6十示例5100条已完成。其494条“行为成功/记录不一致”中488条为冻结消费者谓词等价；strict不匹配不能一概说成语义错误。`reports/v6_predicate_equivalence_audit_20261125.md`。
- v5完整公开输入单体对照及四项字段消融都已完成。符号规划器和监督目标不同，不能把端到端差异等同纯架构净效应；去scope部分切分反而改善，不能声称每个字段必不可少。`reports/e2_public_contract_readout_20261125.md`、`reports/e3_ablation_readout_20261125.md`。
- 本地编译部署/延迟/显存、禁外部socket推理已经测过；不等于完整解析+规划端到端部署测量。API在那次面板中更快，不能用参数小替代成本结论。`reports/compiler_efficiency_v1.md`。
- 六臂BCE/rank/contrastive×seed42/43小头对比已经做过。contrastive相对rank主检索增益两个seed均0，未过扩张门槛；oracle候选与完整自由生成不可混比。图/集合监督收益也随seed翻转，共同前缀控制未建立稳定增益。`reports/alignment_pilot_readout_20261125.md`、`reports/architecture_research_decision_20261125.md`。

### ①仍缺什么

关键匹配规划训练的多seed复验、固定方法之后真正新的确认集、包含I的独立自然表达、竞争性本地既有机制适配，以及完整解析/规划/回退的延迟、显存、训练摊销成本。已有小措辞诊断和旧编译三seed不能替代这些。新的实验应针对这些缺口，而非重跑已经修正过的generic截断控制。

## 3. 贡献②：GRPO信用与记忆

### 已完成的记忆系列

较弱shared规划器的初始16例记忆探针history/last-turn/summary/oracle faithful为2/2/3/2；oracle也失败，不能将全部错误归于遗忘。较强contract-SFT与相同提示下，history/gold-NL-draft/gold-NL-clean/gold-contract-clean为7/9/7/8，删旧草稿并非稳定收益。两个探针合计224调用，见 `reports/constraint_memory_and_grpo_readout_20261126.md`。

**较强模型实际预测摘要/状态控制也已完成。** `outputs/contribution2_memory_grpo_20261126/results/audit.json`为PASS：26份receipt文件，80条记忆消息/评分、576条规划评分、每训练臂384 rollouts/24更新/96个优势组及冻结reference均核验。

| 相同强contract-SFT规划器输入 | faithful/16 | safe/16 |
|---|---:|---:|
| 完整历史 | 7 | 8 |
| 保存的真实模型摘要 | 10 | 11 |
| 真实预测当前要求列表 | 8 | 11 |
| oracle当前NL＋旧草稿 | 9 | 11 |

状态列表JSON有效16/16仅说明格式，不是语义准确。完整历史的cross-workflow为1/4、摘要4/4，资源更新各臂faithful均1/4；每类仅4例，不能挑子类宣称确认。当前没有日历有效期、迟报、长程撤销优先级的已完成研究，也没有学习型记忆模块已超过强摘要的证据。

### 已完成的奖励/信用矩阵

旧v4 action/trace、预防信用及加权SFT都有多seed负/不稳定结果，已在 `reports/contributions_submission_decision.md` 和旧`outputs/e2_v4/`归档；不能说过去从未训练GRPO。

11月26日raw/contract GRPO与matched-SFT从共同shared起点分别训练。contract scalar在旧96条E/I为18，matched-SFT为45；这不是在45分模型继续RL后下降。fraction/critical-first后续同样从shared起点出发：

| 配方 | 旧E/I faithful /96 | 新planner-dev /48 |
|---|---:|---:|
| scalar GRPO | 18 | 6 |
| fraction GRPO | 22 | 8 |
| critical-first GRPO | 19 | 6 |
| matched contract-SFT参照 | 45 | 29 |

fraction/critical-first旧N各误改1/48、新N均保持24/24。它们已完成，不能再写“等待训练结果”；结果在 `outputs/contribution2_memory_grpo_20261126/results/results.json`。稀疏度离线改善并没有充分转化为下游收益。

11月27日资源信用改为**相同强contract-SFT起点**，三臂sequence/counterfactual/shifted，每臂24更新/384rollouts，72条统一评估；原SFT冻结29/48 faithful。scalar seed42/43和component seed42已完成并重放，component seed43父任务正在运行。

| 标准化/seed | sequence faithful /48 | counterfactual faithful /48 | shifted faithful /48 | counterfactual safe /48 |
|---|---:|---:|---:|---:|
| scalar seed42 | 27 | 25 | 29 | 35 |
| scalar seed43 | 28 | 21 | 28 | 34 |
| component seed42 | 32 | 24 | 30 | 35 |

最新完整逐例审计已由并行审计代理完成，主来源为 `reports/contribution2_completed_credit_comparison_20261127.md`；seed42旧来源为 `reports/contribution2_resource_credit_readout_20261127.md`。上表仅作状态盘点，不代替该代理的转移/分层/条件一致性结论。

实际机制：`contribution2_coupled_credit.py`按合格单工具替换的资源超额改善确定责任位置，禁止替换引入新的原违规集合外违规；只有失败budget/deadline负向分量局部路由，其余广播。`contribution2_component_advantage.py`分别G4标准化各约束与faithful，继承GDPO思想。均值守恒不证明策略梯度无偏；它不是Shapley、全局因果归因、完整AnchorCredit或Constrained GRPO官方复现。

三轮同条件哈希与起点核验已通过；component seed42 sequence比scalar seed42 sequence增加5/48 faithful，但它同时改变分量标准化与batch whitening，不能拆成单一操作因果。当前正确信用位置未胜过sequence和shifted；scalar资源子集收益由seed42的14/30对11/30翻转为seed43的10/30对13/30。component seed42为13/30对14/30。说明不能继续以首seed子组收益支持扩张；可保留“safe/faithful分歧、过编辑及信号覆盖”作为可重复失败边界。

文献机制已核对AnchorCredit、GDPO、DM-PRM、MCGPO、GraphGPO、Constrained GRPO、VERA等；“反事实＋可行性检查”以及分量标准化本身均非新颖性依据。详见 `reports/contribution2_resource_credit_literature_20261127.md` 和 `literature/review_joint_credit_20261127/deep_reading.md`。

## 4. 贡献③：配对可执行基准

当前可保留定位：面向可信数据空间服务编排的**受控合成、配对、可执行约束理解与规划评测集**。同任务E/I/N、逐约束必要性反例、类型/参数/证据/绑定及行为双轴是其联合价值；不能称首次配对、首次执行验证、完整真实数据空间安全基准。

`reports/contribution3_dataset_validation_20261126.md`及`outputs/contribution3_dataset_validation_20261126/`记录：v6共5700组/17100条；六切分冻结哈希、E/I/N、witness、必要性反例、45项query/goal/group交集检查通过；独立回放247927个计划、346517次约束判定0差异；44项相关测试通过。此盘点读取这些已有审计，没有再跑一遍全量验证。

重要范围：计划是受限阶段序列及可选步骤，deadline为串行总时长，privacy为PII布尔传播，tool_auth为前置审批角色出现；不是任意并发DAG、真实脱敏、身份认证、TEE或法律合规证明。五类是操作化选择，其中预算/时限属运营/QoS，不应全部称安全。所有正例可满足且必须改变默认计划，缺少不可满足、真实冲突、歧义需求分布。

dev需求尾段243/900在train逐字出现；tpl留出0/1050且模板ID不共享。词法探针dev状态100%、类型集合99.89%表明粗类别容易，但它不预测绑定/参数，不能替代完整解析对比。保留全部历史结果；没有证据要求全部重训。`reports/contribution3_overlap_impact_20261126.md`已有固定输出分层，未复用尾段的旧75条E/I上contract输入仍净增16条，但这不是无模板捷径证明。

近邻全文已有EffectWorld、AgentProofBench、NormWorlds-CF、ComplexTool-Plan的逐项比较，见 `reports/contribution3_related_benchmark_audit_20261126.md`。各自已覆盖执行、配对、必要性或结构评测；可研究的具体区别是同工具任务内约束生效性变化与编译绑定/计划误改的联合度量，不靠把通用工具任务改称“可信”创造空白。

**尚未完成且GPU不能代替的门槛：** `data/review_v6_seed20261125_n5/reviewer_a.jsonl`、`reviewer_b.jsonl`和`selection_manifest.json`已存在，仍是待独立盲审材料；不要重抽样。人工可恢复性、独立写作者E/I/N自然表达、真实业务来源/代表性与专家映射仍缺。现有48条措辞诊断已完成但无I且非独立人类语料。记忆/生效期/撤销必须另建扩展版本，不能由静态v6自动支持。

## 5. 不重复投入的下一步实验顺序

1. **正在运行的component seed43收尾并核验。** 将两种标准化×两个seed×三种位置列完整。先查counterfactual safe增益是否伴随faithful损失、非资源题多余资源替换，以及训练支持覆盖是否一致；不得选最佳seed/checkpoint。若component sequence稳定领先，先采用已有分量标准化基线，局部信用降级。
2. **利用已经完成的强起点边界诊断，只补component seed43。** 最新审计已给出前三轮counterfactual实际路由26/20/22条（各384 rollout），资源safe增益+4/+3/+2而非资源faithful损失−5/−4/−7。component seed42有24/46次可归因资源违规因组件组内同分而未路由；被治理过滤排除的候选均来自同一训练任务，不能声称普遍安全收益。不要重复做前三轮全量诊断；等待第四轮后分析过编辑及有限信号覆盖是否稳定，再只启动一个新假设。
3. **若非资源需求被改坏可重现，冻结最小保持对照。** 与component sequence和同训练预算的简单更强KL比较，再决定是否需要仅对无相关约束的保持目标；同时保留N与有约束但不含资源两类。必须明确这是新目标/正则试验，不能混称“仅信用重分配”。若主要瓶颈是恒定组信号，则另立同信息dense shaping的sequence/正确位置/错位比较；两条不要同时改。
4. **①关键匹配训练多seed与冻结确认评测。** 已有充分预算与新措辞无需原样重跑。先锁定raw/generic/contract配方、数据和训练起点，复验训练随机性；之后用新的独立句式/业务组统一评估最终方法及强基线，报告I与N。别继续用同24组择方法后称其最终测试。
5. **③完成已有独立语义审核与独立表述。** 保留原冻结标签，允许歧义/无法唯一恢复；失败则限缩声明或另建版本，不能就地修标签后与历史混算。此处需要真实审阅者，模型自审不替代。
6. **记忆暂作独立支线。** 实际摘要基线已达10/16，结构列表8/16、oracle9/16，优先检查正确状态的行为消费及当前faithful相对默认而非上一轮计划的定义。若要研究多轮信用，先明确状态/动作双评分、有效期与撤销语义，再设新数据；不能把当前16例扩大成“长程记忆已解决”的故事。
7. **发布前完整系统成本与可复现包。** 将编译/规划/验证/修复及训练摊销记全，保留失败运行、源码/数据/权重哈希和每seed。小世界求解器很强，必须保留为实用基线，说明神经规划何时有必要。

## 6. 明确不要重复的完成项

- 不重新启动scalar seed42/43、component seed42；component seed43已经由父任务推进。
- 不重跑完整辅助预算generic/PE控制、48条措辞诊断、80调用记忆消费控制、fraction/critical-first已完成训练。
- 不把CLIP或图头写成“尚未试”，也不因名字新就放大失败配置。
- 不重复制作人审包，不为消除dev尾段复用而全面重训。
- 不以旧midterm C1–C5表格作成绩；旧PPO/IR仅保留可核机制与原始资产出处。
- 不把合成自动执行正确性、记录编码一致性、自然语言理解、真实治理安全或CCF-B录用判断相互替代。

本次只新增/更新本盘点文件。主要完成状态已从对应机器可读审计中核对；历史汇总保留其原报告边界。后续新完成的component seed43数值应追加到专门信用比较报告，不预填本文件。

