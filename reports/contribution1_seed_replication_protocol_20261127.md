# 约束接口训练效应的续训种子重复

2026-11-27，启动前冻结。目标是检验已观察的正向接口效应是否依赖一次规划器续训随机性，不把复验本身包装为算法创新。

## 依据、比较与判据

已审计的seed42开发面板上，contract/contract faithful29/48，raw/raw与generic/generic各20/48；raw/contract18、contract/raw19。这支持训练与推理接口配合，但尚无训练种子重复。二值局部信用的两seed、KL保持和连续反馈探针尚未建立稳定的主指标增量，不继续延长同类位置/系数搜索。

固定两个新续训种子43、44，不根据第一个结果决定是否运行第二个。每个种子从相同shared planner seed42 checkpoint重新训练raw、contract、generic三个规划器，均使用原96条train需求、相同已验证目标、24次SFT更新及原超参数。编译器和共同初始化冻结在seed42，因此准确称“续训随机性重复”，不能写成整条系统从头训练三个独立种子。

| 新续训种子 | 训练输入 | 评测输入 | 更新 | 新评测调用 |
|---|---|---|---:|---:|
| 43与44，各自完整运行 | raw | raw、contract | 每个24 | 每个144 |
| 43与44，各自完整运行 | contract | raw、contract | 每个24 | 每个144 |
| 43与44，各自完整运行 | generic | generic | 每个24 | 每个72 |

共六次续训、144次更新、720条新规划评测。五种输入/训练组合覆盖完整2×2效应与通用分解控制。历史PE已完成并披露，本次不是重做全部PE矩阵；不能宣称多seed覆盖所有对照。复用seed42同72行面板及完整辅助输出，新辅助调用为0；辅助成本仍列入每个系统成本，不把缓存当部署零成本。

主要报告每个种子contract/contract对raw/raw与generic/generic的E/I faithful差、safe差与N保持。2×2分别报告固定contract模型的输入效应、固定contract输入的训练效应及交互。两个新种子都保留；若优势翻转或消失，降低接口优势主张并检查逐例边界；若方向一致，再安排独立确认与自然表达评测。少量种子的均值范围不作可靠总体显著性推断，任务组bootstrap与训练种子不混算。

## 固定输入与实现核验

原generic辅助使用充分预算后归档的完整文本；contract训练缓存来自matched-SFT，评测来自充分预算实验。336条复用辅助记录逐条核验原始公开prompt、cohort和无截断；模型不接收gold。gold只用于原SFT目标及严格评分。原数据、缓存、起始权重、共同trainer/prompt/评分helper哈希核验；训练文本、token、标签、目标及源SHA另归档，样本不截断、不丢弃。

训练依旧Qwen3-4B bf16、LR2e-4、LoRA16/alpha32/dropout.05、梯度累积4、同一epoch。raw/contract采用4096长度保护，与充分预算generic一致；实际输入均须通过长度检查，保护上限不造成截断或改变已接纳样本。目标token数应三臂相同；输入token/FLOPs不同，不能声称等总计算成本。

两个新种子的模型权重不能从任何GRPO或上个种子继承。仅调用冻结的`shared_planner_sft.train`加载共同checkpoint，各臂重新设置seed；该训练函数不修改。GPU启动前在服务器CPU跑真实微型Qwen/LoRA更新和已有adapter加载保持检查，并核全部真实输入路径和数据。

## 资源、审计与限制

使用既有服务器GPU及共享锁，预计25–40分钟、约0.7 GPU小时、六个LoRA小于1GB；主动上限2小时，健康任务不抢占。日志保存全部144训练步、720输出、完整源码ZIP、部署与回收SHA。编译器训练成本及历史缓存生成成本另计，不与本轮新增GPU时间混算。

完成后核六臂目标/样本次序/计数/checkpoint，使用冻结原解析器重算720计划与评分；读取seed42已审计对应432条开发输出中的同五臂，对照三个续训种子，不能挑最佳checkpoint。新输入预检或训练失败须保留，未完成种子不排名。

开发面板已反复查看且编译器曾接触dev，任务尾段复用、250条独立双人盲审未完成等限制不变。结果只补训练稳定性，不变成独立最终测试、真实隐私保障或CCF-B录用承诺。

配置：`configs/contribution1_seed_replication_20261127.json`。管理器：`scripts/research_followup/contribution1_manage_seed_replication.py`。远端：`/root/consdag_audits/contract-interface-planner-seeds43-44-20261127-v1`。本地：`outputs/contribution1_seed_replication_20261127_v1`。

## 部署与输入审计记录（12:12 CST）

12:04:10实际带锁启动，waiter286103/worker286119；四项输入/缓存检查、真实小Qwen/LoRA优化器更新及既有adapter重新加载检查通过。19个部署文件与源码ZIP逐项SHA一致，配置SHA为3833293e898d9fddfe25c4123d4cce5a5ce50581580d0850fef1f506ba48ffae。12:11:38状态为seed43 raw/contract各24更新完成、204/720评测，未报错，GPU39%/8534MiB。

本地审计器`contribution1_audit_seed_replication.py`对4个完整输入快照文件核远端SHA，并独立重建288条训练表示的公开messages、原Jinja模板、tokenizer IDs、目标及答案标签；336辅助记录与冻结源逐条相等、无截断。三臂答案均2786tokens，最大总tokens raw1221、contract1410、generic2714。`input_audit.json`状态inputs_verified，**不是新模型完整结果PASS**。未修改运行中的源文件。完整审计等待两seed和全部720条评测完成。
