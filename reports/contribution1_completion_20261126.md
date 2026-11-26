# 贡献①补全：公平辅助预算与独立规划开发集

截至2026-11-26晚（北京时间），新实验已实际启动，服务器进程264107；23:22监控已写出231/840条辅助记录，其中新增98/370调用，GPU利用率54%、显存8578MiB，尚无新终局结果。措辞诊断也已真正入队，waiter进程264882，等待①完整成功及②运行结束，未提前占GPU。本报告区分已有证据、正在补的缺口和仍未验证的主张。

## 已有证据及不能越过的边界

研究场景仍是可信数据空间中的本地工具工作流编排。①的可检验主张是：在本地模型和相同公开信息条件下，将需求先转换为约束接口，并让规划器学习消费该接口，能否改善端到端约束忠实性。它不是“规划与约束分离首次提出”，也不是“小模型必须击败所有远程强模型”。部署限制本身只构成场景条件，不能代替效果和成本实验。

旧开发面板48组144条，其中E/I有约束请求96条，N无约束请求48条。固定共享规划器时，direct15/96、SFT约束16/96，不能证明仅插入解析器有效。进一步匹配任务SFT后：

| 规划器训练输入 / 推理输入 | E/I faithful | N faithful |
|---|---:|---:|
| raw / raw | 18/96 | 48/48 |
| raw / contract | 21/96 | 48/48 |
| contract / raw | 27/96 | 48/48 |
| contract / contract | 45/96 | 48/48 |
| generic / generic（旧384辅助上限） | 34/96 | 见旧完整产物 |
| PE / PE（旧384辅助上限） | 24/96 | 见旧完整产物 |

45/96支持“训练与推理接口配合”的开发信号，但generic训练51/96、PE训练8/96辅助输出碰到384token上限；旧评测generic89/144、PE6/144也被截断。该不对称妨碍把45对34直接写成约束接口优于通用分解。本次首先修补这一混杂。

补做的冻结编译评分复核显示：旧144条SFT约束输出的strict/core F1、记录全对率、状态准确率及解析率全部为1.0。这是同分布开发面板上的饱和，不能外推到未见工具/结构。它意味着这144条中45/96之外的工作流faithful失败，不能归咎于编译字段错误，应查规划器消费与规划能力。旧PE strict F1=0.0921、core F1=0.2711、记录全对3/144，同时保留6条截断混杂；旧PE数值仅作诊断。完整复核保存在 `outputs/contribution1_fair_controls_20261126/compiler_prior_fields.json`。

CLIP式对比实验已经做过，不能写“尚未比较”：六臂BCE/rank/contrastive×seed42/43，冻结0.6B编码器和小投影头，oracle候选池。对比目标相对rank的主检索准确率增益两个seed都是0，预登记门槛未通过。它既不支持扩大当前CLIP路线，也不能和完整解析—规划链路45/96横向排名。详见 `alignment_pilot_readout_20261125.md`。

## 本次冻结设计

- 新运行目录：`/root/consdag_audits/contribution1-full-auxiliary-independent-dev-20261126-v1`。
- 本地收件目录：`outputs/contribution1_fair_controls_20261126`。
- 模型Qwen3-4B；同一个共享规划器初始LoRA；同seed42；generic和PE分别使用原96训练请求、相同目标、相同次序、同超参数、各24个更新。原raw和contract规划器权重冻结复用。
- 所有辅助方法输出上限384→2048；规划器输出仍384。训练长度保护2048→4096只是允许完整输入，不截断或删样本。实际输入长度和总算力并不相同，因此不声称“严格同总算力”。
- 只有prompt逐字一致、原先未触发上限的贪心输出可以复用；旧截断输出全部重新生成，失败也保留。840条辅助记录中470条复用、370条新增；其中154条替换旧截断记录，216条来自新面板。
- 独立规划开发面板24组72条完整E/I/N；预先按固定盐值加group_id字符串哈希选取，不用预测或得分。排除旧48组与记忆16组，和所有训练组不重叠。编译器过去已在完整dev做过预测，因此这是独立planner-dev，不是全链路从未触达的最终测试集。
- 新面板六臂：raw_sft/raw、raw_sft/contract、contract_sft/raw、contract_sft/contract、generic_sft/generic、pe_sft/pe，432次规划调用。旧面板只重跑修正后的generic和PE，288次调用。合计720次新规划调用。
- 总GPU活动上限7200秒，辅助阶段5400秒，外层终止7350秒；超时保留部分输出，不改变token上限或删对照。任何2048残余截断都必须报告，此时不能宣称截断混杂已彻底排除。

新面板SHA256：`11aeb9dd23b4de7d3fde763f2c22e98fc445186b3f84bd003a489614d73b686a`。清单SHA256：`5de155e6e664b7bf7d4c4de12c7baa1bc37d40d50364a6505e97a327a4947861`。配置SHA256：`6d2b0fc864da0ff679fc9a1cf148c2817de8ca5cd2101c8a21dd62c20cc3fd9f`。

## 验证与判读规则

服务器4项输入/复用测试通过，真实小Qwen3/LoRA两步smoke证明参数发生更新、底座冻结，CPU预检通过。启动前旧576条计划已用冻结原解析函数和评分器完整回放一致；所有依赖收件哈希和新面板一致。上述是代码与输入检查，不是新实验正结果。

结果收取后，`contribution1_audit_fair_controls.py`将验证全部720条输出、840条辅助记录、训练顺序/步数/目标token、原始prompt和缓存不变性；重新计算safe/faithful/合法率/N保留，按E/I/N与约束数量分层。独立72条及旧144条contract/PE编译输出另用冻结原`e1_score_v5`评分，报告strict/core F1、记录全对率、状态准确率和N误报，不用规划faithful替代编译记录正确性。报告以任务组为单位的配对bootstrap，同时报告调用数、辅助与规划token、训练成本、历史截断沉没成本。单seed的任务组区间不能替代训练seed不确定性。

预定重点比较为：新面板contract/contract对raw/raw（完整系统差异）、对contract/raw（相同已训规划器中约束输入的作用）、对raw/contract（消费约束的训练作用）、对完整预算generic和PE（内容与接口特异性）。旧面板只用于诊断截断修正是否改变旧结论。

如果完整预算generic追平或超过contract，不能沿用“解析器具有独立优势”；如果只有训练适配后有效，应准确写成“约束接口与规划训练配合”，不能说任意规划器前加解析器就更好。若独立面板无法重复方向，保留负结果并从错误类型找下一步，而不是挪动主指标。

## 尚未完成

新运行未完成前，①尚不能标“全部补齐”。本轮仍是单seed与24组独立planner-dev；后续需要训练随机性验证、更广泛工具/结构条件及实际本地部署端到端资源测量。最新近邻的贡献边界和可信约束定义由主任务另行核对，不能由本轮效果替代文献论证。

③提供的48条E/N新措辞将用原配对样本的固定权重做追加诊断，当前运行不变。三臂raw_sft/raw、完整辅助预算generic_sft/generic、contract_sft/contract，共96辅助与144规划调用，无新训练。独立waiter要求①完整成功、②waiter与worker真实进程全部终止、GPU空闲且取得共享锁，之后才启动；等待上限6小时、GPU活动上限45分钟。其部署已完成：远程6项测试通过、CPU预检通过，正确标识主任务未完成和generic adapter待生成；进程264882，远程目录 `/root/consdag_audits/contribution1-wording-diagnostic-20261126-v1`。启动前再次校验全部权重与数据。新措辞由助手改写、未独立人审，不代表真实用户泛化，也不预设会降低或提高模型得分。其E faithful分母24、N分母24，不与完整72条面板直接混比。

## 完成后的固定收件步骤

主任务监控与收件入口为 `contribution1_manage_fair_controls.py`。确认completion存在、进程退出并fetch后，运行 `contribution1_audit_fair_controls.py`。成功产物应为 `outputs/contribution1_fair_controls_20261126/readout_audit.json`；没有该完整审计不能填写正式新结果。

措辞任务监控与收件入口为 `contribution1_manage_wording.py`；完成fetch后运行 `contribution1_audit_wording.py`。成功产物应为 `outputs/contribution1_wording_diagnostic_20261126/readout_audit.json`。两者都应保留失败、超时和残余截断，不重命名为成功，也不静默重新抽取面板。
