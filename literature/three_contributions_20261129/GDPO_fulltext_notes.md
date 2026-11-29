# GDPO全文核查（2026-11-29）

原文arXiv:2601.05242v1，24页，复用literature/review_joint_credit_20261127/gdpo.pdf及分页文本。本轮读取全部1–24页，含参考文献及A–G附录；曲线只依据正文和图注解读，没有从像素估数。官方训练未复现。

- p3式1–3：先求和再组内标准化可能让不同奖励组合得到相同优势；举例G2二元reward。
- p4–5式4–6：分别按reward组内标准化，求和，再做batch advantage normalization；附录A（p18）说明去掉batch normalization时有训练不收敛现象。
- 该核心机制与本轮separate_whiten的思想相同。我们使用总体标准差、.5平均和epsilon1e-4，N行处理因任务而不同；GDPO举例±.7071对应样本标准差，不能声称逐数完全同官方实现。
- 当前四臂把合并/分离与有/无batch whitening分别隔离；它是继承思想的适配对照，不是新的归一化算法。
- p6式7讨论reward归一化后加权；式8讨论用较难reward门控容易reward。这些也不能称未有人提出。
- p7–8：ToolRL数据ToolACE2k、Hammer1k、xLAM1k；format0/1，correctness[-3,3]，后者按工具名/参数名/值匹配。Qwen2.5-1.5B/3B，G4、batch512、100steps、每臂5runs；BFCL-v3。
- p8表1作者均值：1.5B average accuracy GRPO30.18→GDPO32.81，格式76.33→80.66；3B39.20→40.87、81.64→82.23。
- p8表2去std并非稳增，1.5B格式为0；不能把“更多不同优势”自动等同更好优化。
- p8–10：数学使用DeepScaleR40k、500steps、G16、batch512、响应上限8k；使用DAPO的动态采样、较高clip、token mean；评测temperature .6/top_p.95、32k、每题16样本平均pass@1。
- p10表3并非逐格全面优于GRPO：Qwen3-4B AMC85.2→84.3、Minerva52.4→51.9；准确率和长度需要分开报告。
- p11–12：单纯降长度reward权重不总单调；条件长度reward只在答案正确时给分。它是优先级分析，不是我们的当前主线“抗奖励钻空子”。
- p12–13：coding Eurus-2-RL24k、400steps；passrate、条件长度、bugfree三reward；三目标也存在passrate小退步，不可只摘更佳bug/length。
- p20附录C：correctness通过最佳匹配得到总分，然后6*Rmax/Smax-3；不是只比格式。
- p21表6：lr1e-6、KL.001、batch512、mini128、G4、prompt2048；表列epochs15而正文称100steps，完整复现须核官方recipe停止规则。
- p22表7数学/coding：lr1e-6，G16，clip .2/.28，dynamic filtering，KLloss .0005/MSE；与我们LoRA、24步pilot不等预算，不冒称官方复现。
- p23–24含额外模型训练图和完整权重表。结果仅能支持其具体设置，不能推断我们分离后必然提升。

对②：将GDPO作为明确继承的基线思想。可检验问题集中于用户约束的可执行奖励、解析语义与功能奖励的相互影响，以及数据中可用的组内信号；后续增量必须由公平对照支持。无需因为该思想已发表而改变三条主线，但不能把这一公式本身写成原创。
