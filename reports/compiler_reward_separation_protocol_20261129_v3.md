# ②解析器GRPO：统一环境与有效采样修复后的v3

用户要求先对齐本机/服务器环境，确认数据，再继续三项研究。v5/v6数据再次全量验证与独立回放通过；人工语义按用户本轮确认通过记录。①③旧成果继续复用。

本轮仍研究功能/约束奖励分离能否改善解析；继承v2的Qwen3-0.6B v5 seed42 SFT、固定32组三元训练96行、dev/模板/工具各24组72行，共216评测。无新选样；先按原随机种子重建面板并核SHA必须与v2相同。模型/权重/数据/超参数均不更改。

v2因transformers4.57.1把GenerationConfig中的默认temperature1/top_p1覆盖成模型值0.6/.95而停止。未使用该采样温度的teacher-forced logp与实际采样分布不一致，不能作为同分布GRPO有效结果。保留其全部产物与protocol_failure.json。v2低采样多样性不能证明预定temperature1下训练集没有信号。

v3唯一算法执行修正是generate最终显式传temperature=1、top_p=1、top_k=0、use_model_defaults=False，并在训练前检查最终生效配置：无温度缩放、top-p/top-k截断、重复惩罚、强制token或其他已列出的处理。每臂保存effective_generation.json。精确SFT参考载入沿用v2已核修复，真实GPU检查policy初始=reference，更新后仅policy改变。统一核心环境版本以environment_alignment_20261129_v1审计为准；操作系统和GPU不同单列，不承诺跨硬件bit-identical采样。

F=输出结构合法、所有预测约束可解释，固定符号规划器按预测约束完成任务；不读gold。C=预测/gold type+params多重集F1，合法空对空=1，非法=0；C不按F门控，N也评空约束。四臂：z((F+C)/2)与(z(F)+z(C))/2，各有/无batch whitening。继承GRPO/GDPO，公式不宣称原创。

所有臂同SFT初始化/seed42、数据顺序、提示、LoRA、24更新/384rollout；G4、每批8请求/2更新、lr1e-5、beta.04、clip.2、weight_decay.01、dropout0、384新token、最大2048且不截输入。基线+四臂各216贪心评测，共1080次。每臂训练3600秒、评测1800秒，总活动18000秒；本机独占本项目GPU锁。预计2–3小时，受实际生成长度影响。

主结果仍为核心F1与功能完成，严格字段F1/query_state/整记录/安全完成/faithful/N误报与保持并列。原扩seed门槛不变：两个whitening下合并核心F1差均非负，至少一个≥.02，功能损失≤2/216、N误报增加≤1/72且每切分下降≤.02；组bootstrap10000、seed20261129。固定最终24更新，不选checkpoint。全部切分已曝光，只作探索面板。只有完整逐输出/奖励/优势重算通过后发布结果；v2结果不混入此表。
