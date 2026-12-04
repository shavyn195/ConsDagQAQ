# ConsDAG 会话恢复、结果回收与服务器接续

2026-11-27，更新至21:26 CST（UTC+8）；唯一投稿目标CCF-B。上下文恢复、项目盘点和每小时任务迁移已完成。类别覆盖和冻结模板迁移均已全审计且未稳定改善；公开无效契约绑定复核已全审计FAIL并停止局部投影。当前服务器连续运行三个已有SFT复核器的适配边界对照。

## 已完成的恢复与核验

原会话ID `01a1ee84-8695-7f71-bddc-74a42c717180`，工具标题“毕设”，预览首句“确认创新点抗打”。已沿游标遍历23页、228轮，读到末页；恢复报告保留用户纠错、授权覆盖关系、早期负结果和最新三项贡献状态。工具未返回全部历史工具日志或压缩前隐藏文本，不声称全部字节恢复。报告：`thread_context_recovery_20261127.md`。

本地盘点覆盖当前compiler实验项目和all下相关PPO/IR历史项目的README、报告和实验产物，识别旧README/台账状态过期。已完成的措辞诊断、真实摘要/状态控制及fraction/critical-first训练均不再排队。用户明示虚构的中期报告C1–C5数字排除。完整盘点：`project_progress_inventory_20261127.md`。

09:30远端检查发现component seed42于03:35:36完成、scalar seed43于04:17:57完成且尚未回收；当时GPU0%、无训练worker。两轮随后完整回收审计。component seed43于10:20:09完成，也已回收，`outputs/contribution2_component_credit_seed43_20261127_v1/readout_audit.json`为`complete_replay_verified`：33文件、288评测、三臂各24更新/384rollouts均核验。现有四轮转移及边界诊断齐全，数据、模型起点、缓存、评测面板和同seed首批采样一致；详细计数与配对见`contribution2_completed_credit_comparison_20261127.md`。

## 当前证据判决

| 已完成实验 | sequence faithful/48 | 局部反事实faithful/48 | 错位faithful/48 | 局部反事实safe/48 |
|---|---:|---:|---:|---:|
| 标量seed42 | 27 | 25 | 29 | 35 |
| 标量seed43 | 28 | 21 | 28 | 34 |
| 分量标准化seed42 | 32 | 24 | 30 | 35 |
| 分量标准化seed43 | 26 | 22 | 29 | 36 |

共同强SFT为faithful29/48、safe31/48。四轮N均24/24；新增分量seed43三臂safe依次34/36/34，safe但多改依次8/14/5。局部反事实相对sequence在四轮均提高safe、降低整体faithful，非资源faithful均11/18；资源faithful的首种子收益未复现，不能把局部信用写成胜出方法。

分量sequence相对同seed标量sequence的faithful净变化，seed42为+5/48（5胜0负），seed43为−2/48（1胜3负）。第二种子已完成，方向翻转，**不能再称分量sequence收益稳定或仍待第二种子复查**。比较改变的是分量标准化加batch whitening整体配方，不能分离单一操作的因果贡献。两seed及反复查看的24任务组均属于开发证据，不替代独立确认。

①在充分预算开发对照中contract/contract29/48，raw/raw和generic/generic均20/48，支持匹配训练后利用约束接口。新措辞编译record44/48，不能说语言解析全解决。③自动完整性和执行回放已完成，独立人审/自由表达和真实业务外部有效性未完成。现阶段不保证“创新点已抗打”或CCF-B可录用，但有明确值得继续检验的主线和真实失败边界。

## 保持与连续反馈的停止判决

preservation v2于10:49:23结束，24文件SHA、216评测与768rollout完整重放PASS。global_kl/conditional_kl faithful25/24（各48），safe均35；资源14/11（30），非资源11/13（18），N24/24。条件相对原局部信用非资源+2、资源−2，整体不变；全局仅恢复1条资源多改。两臂首批与旧component42 CF逐项相同，SFT72输出相同，beta公开条件及所有输入证据通过。报告`contribution2_preservation_readout_20261127.md`保留逐例、配对区间和限制。按预设停止该单点KL干预，不扫系数。

连续反馈于11:15:12—11:57:29完整运行，33文件SHA、288评测/1152rollouts、三臂各24更新完整审计PASS。独立公式、原解析器/评分、奖励、优势、首批样本、输入和checkpoint全部核验。sequence/CF/shifted faithful28/28/29、safe31/34/29，资源faithful11/14/11、非资源17/14/18、N均24/24。CF对同反馈sequence3胜3负，对shifted4胜5负；新增连续sequence对旧二值sequence0胜4负。报告`contribution2_dense_feedback_readout_20261127.md`。

连续反馈确实增加实际资源组件的可用分数差异，但未建立真实信用位置的主指标优势。CF相对二值CF恢复4条，不能代替对同信息sequence/shifted取胜。按预先判据停止当前位置/shaping配方，不扫函数、系数或位置；不外推否定其他方法。既有负结果和完整产物保留。

## 接口复验已完成：整体优势对seed敏感

12:04:10—12:30:05双seed复验完整完成，56文件SHA、六臂各24更新/96样本、全部累计tokens/标签/顺序/checkpoint、720新评测和360旧seed42原解析器回放PASS。三个seed42/43/44的faithful/48：raw/raw20/15/20，raw/contract18/14/18，contract/raw19/6/25，contract/contract29/13/29，generic/generic20/12/19。matched safe31/14/32，资源faithful12/2/13、非资源17/11/16、N均24/24。详细全臂、配对区间和解释见`contribution1_seed_replication_readout_20261127.md`。

按预定降低稳定提升主张：seed43 matched对raw退2条，对generic仅高1条；seed44恢复为正向。不挑seed42/44，不将29/48当稳定最终值。三个交互点估计仍为正，但seed43同contract输入下matched训练13低于raw训练14；交互正向不能替代整体胜出。seed43资源任务普遍下降，原因未确定，不能凭现象断言某批次或某模块导致。

## 模板留出已完成与校准失败

模板留出12:31:35—14:14:05完成，7文件SHA、288辅助/2160规划完整重放PASS，无残余cap。seed42/43/44的matched faithful51/25/47（96），raw22/33/36，generic37/33/34；matched safe57/26/54，N48/48/47（48）。seed43再次低于raw和generic，不支持稳定整体提升。编译strict139/144；其中92条E/I编译完全正确，matched faithful仍仅48/25/45。报告contribution1_template_holdout_readout_20261127.md。

14:48:11启动order×RNG交叉诊断，先做seed43重训校准；14:49:19因原raw43权重无法逐位复现而按协议停止。13文件SHA完整回收、本地独立读288张量复核差异：max_abs0.004865623、首步平均loss相等但grad_norm差−0.000195712，后续最大loss差.00739271。24步样本与tokens全相同，0条新推理，四交叉cell未运行。报告contribution1_order_rng_failure_20261127.md。

这是与数值非确定性一致的现象，不是具体算子已定位。旧固定权重评测仍有效；此前“续训seed敏感性”尚混有数值执行差异，不能只归于seed或样本顺序。失败未丢弃、未降低逐位校准门槛。

## 确定性训练重复已完成并审计

15:13:32—15:31:44，42文件SHA、本地numpy读取raw/contract两组A/B各288权重张量全部逐位相等，96训练步骤loss/梯度范数/token/顺序和运行RNG摘要相同。288新及288旧43对应输出完整原parser/scorer回放PASS。报告contribution1_deterministic_repeat_readout_20261127.md；readout_audit.json为complete_replay_verified。

faithful/48依次raw/raw16、raw/contract12、contract/raw8、matched15；safe17/15/8/16，资源4/0/0/4，非资源12/12/8/11，N均24/24，合法68/72/71/72，所有cap0。matched对raw5胜6负、−2.08pp区间[−16.67,+10.42]；接口交互+22.92pp但系统未胜。旧43数字15/14/6/13仍保留，改变数值执行组合后的结果不能单因果归于某后端。可重复性通过不等于整体性能问题解决。

四次训练96更新、无新辅助、总耗时1090.51秒。CUBLAS/Python hash/Torch确定性/cudnn/math SDPA组合有明确记录，原trainer不变；不把设置组合当算法创新。全量审计已完成，不再排队重复。

## 确定性顺序×RNG已完成并全审计

15:31:51—16:30:53，3541.32秒。79文件SHA、8臂192步、两组新进程各288实际权重张量/loss/grad/RNG精确匹配、864新+288复用输出原parser/scorer完整PASS。报告contribution1_deterministic_cross_readout_20261127.md。

按(顺序,RNG)42/42、42/43、43/42、43/43，raw/raw faithful20/20/16/16，raw/contract18/19/14/12，contract/raw17/12/8/8，matched27/30/15/15（48）。matched safe27/33/16/16、资源faithful11/13/2/4（30）、非资源16/17/13/11（18），N全24/24。所有cap0。

固定RNG时更换顺序使matched−12/−15条（0胜12负、0胜15负），−25/−31.25pp区间[−37.5,−12.5]/[−45.83,−18.75]；固定顺序换RNG仅+3/0，区间含0。支持这两个预设水平上的顺序效应较大，不外推所有seed或具体尾批。matched对raw在顺序42为+7/+10，顺序43均−1；仍不支持稳定整体胜出。

16:45:57检查GPU0%，本轮16:30:53结束后约15分钟未及时检测；下一项16:57:05恢复运行，总交接约26分钟。不得把这段写成无缝。已为当前实验提前部署后续依赖队列。

## 类别覆盖完整结论

类别覆盖实验已完成且完整审计，停止该粗类别配方：
remote /root/consdag_audits/train-category-coverage-order-stability-20261127-v1；local outputs/contribution1_balanced_schedule_20261127_v1。16:57:05—17:30:36，2009.97秒。61文件SHA、6×24训练步/输入token/顺序、两校准各288实际张量、576新+576旧原输出全量PASS；readout_audit.json complete_replay_verified。报告reports/contribution1_balanced_schedule_readout_20261127.md。
固定Torch43，原matched顺序42/43为30/15，覆盖后23/16（48），safe25/16，N均24/24。原好顺序2胜9负−14.58pp区间[−29.17,0]；差顺序4胜3负+2.08pp区间[−8.33,12.5]。均值22.5→19.5、最差15→16、差距15→7，差距缩小主要伴随较好顺序退化。资源13/4→11/1，非资源17/11→12/15；不能称资源恢复。预设5项仅非资源和N通过，门槛FAIL；不扫规则/LR/更多seed。
全部faithful按raw/raw、raw/contract、contract/raw、matched：覆盖42为26/24/21/23，覆盖43为12/13/13/16；safe42为29/26/21/25、43为13/15/13/16。raw42的N23，其他上述42contract与43均24；所有cap0。原576对照完整保留。继承分层批次，不是新原理。
配置SHA099024696616ac0f49cddedc2c271ce5cad6d12f0f8891bd52eb9150d61d8ffb。完整审计已运行，不再称待审计，勿重复fetch权重或重跑。

## 当前运行与后继队列

冻结模板迁移验证已完成并完整审计，勿重跑：
remote /root/consdag_audits/frozen-order-coverage-template-transfer-20261127-v1；local outputs/contribution1_balanced_holdout_20261127_v1。17:30:54—18:24:49，3233.41秒；6文件SHA、8adapter来源、4次精确重载校准和1152原输出/评分重放全PASS；readout_audit.json complete_replay_verified。报告reports/contribution1_balanced_holdout_readout_20261127.md。
按original42/raw、original42/matched、original43/raw、original43/matched、balanced42/raw、balanced42/matched、balanced43/raw、balanced43/matched，faithful/96为22/40/38/30/42/47/33/25，safe为25/46/38/32/45/50/33/25，N原raw45/48、覆盖raw44/48、所有matched48/48；合法144/139/143/144/144/140/141/143。所有cap0。
覆盖matched对原顺序42+7（16胜9负，区间[−3.13,17.71]pp），顺序43−5（4胜9负，区间[−13.54,2.08]pp）；平均35→36，但最差30→25、差距10→22。matched对同顺序raw原+18/−8、覆盖+5/−8，稳定优势仍未成立。matched资源原11/3→12/0（50）、非资源29/27→35/25（46），不能只报47/96或N保持；开发FAIL后停止粗类别配方，不扫参。
固定RNG43、全部两顺序/原覆盖/rawmatched，无新训练/辅助，历史已曝光模板面板非独立确认；部署仍计旧144编译成本。配置SHA5474eaf3cd486fffaa51241fbc6120aa751afe74aa0679a5414ffa2325783148。1152规划输入1310636/输出33142token/3151.71秒，4校准另4858/146/16.79秒。完整审计已完成，不再称等待。

公开无效契约绑定复核已完成且完整审计，停止局部投影配方：
remote /root/consdag_audits/public-invalid-contract-binding-review-20261127-v1；local outputs/contribution2_binding_review_20261127_v1。18:24:50—19:17:16 CST，3144.05秒。8文件SHA、437调用、3150决策原prompt/字段保留/回退/符号求解/原评分全量PASS；readout_audit.json complete_replay_verified。报告reports/contribution2_binding_review_readout_20261127.md；error_diagnostics.json完整逐例及mixed/envelope/损害/精确约束遗漏。
触发29（seed42/43/44为3/26/0）；不复核/field/binding/whole/blind faithful为0/3/6/9/12，safe0/3/9/11/14。全450 faithful按unreviewed/field/binding/whole-triggered/whole-always/blind-triggered/blind-always为404/407/410/413/274/416/171，safe404/407/413/415/388/418/261。N faithful148/148/148/148/48/149/24（150）。field回退18、binding4；物理cap8，逻辑cap分别0/1/0/1/1/1/18。不要隐去cap。
预设门槛FAIL：binding-field+3通过，低于whole faithful/safe；停止局部投影，不扫prompt/字段。421未触发whole-always改坏141修好2，blind-always改坏251修好6；原421中仍17失败，公开可用不是语义正确。17mixed中field/binding/whole/blind faithful3/4/5/6；8全部条款未决0/1/1/3；4顶层无效0/1/3/3。whole和blind的错改/遗漏不能靠只看safe掩盖。50组150请求×3旧compiler，不当450独立请求；所有输出复用相关性保留，组bootstrap。
437调用输入792378、输出68745token、3103.42s；逻辑触发29/always450，编译成本另计，非端到端加速。配置SHAa93f244a75fd8a92ba4935c4534108c63694836d133911bb12da1e1f2679a38c。全部已审计，不再重跑/称待审计。20:58:12实查GPU空闲，前序结束至新任务约2小时4分钟空档，不称无缝。

当前运行：任务适配复核器对照，服务器三个已有模型连续执行
remote /root/consdag_audits/task-adapted-contract-reviewer-20261127-v1；local outputs/contribution2_reviewer_adaptation_20261127_v1；manager scripts/research_followup/contribution2_manage_reviewer_adaptation.py，stdin deploy/status/fetch/quit。已部署，不重复deploy。21:21:46 CST（UTC+8）waiter301807/worker301821启动；21:26:49实查54/1137，GPU27%/8964MiB，无failure，两项base原文/token/cap校准已通过。
固定50组150E/I/N×3旧compiler=450上下文，继承原379prompt（229whole+150blind）逐字不改；只换已有SFT42/43/44三adapter，各379调用，共1137新调用+2base校准，输出全部冻结后评分6750策略决策。不运行已失败field/binding局部投影。bf16、greedy、thinking关、seed43、512输出，最大输入2757，无新训练/外部API/本机GPU。完整3×3旧compiler×reviewer保留，不挑最好权重。
科学问题：base复核损害是否受缺少任务适配影响；以及适配后whole是否仍不如直接blind。不是原创SFT，不称复核vsblind为同信息消融（草稿/计划/诊断不同）。历史compiler是batch16/384输出，不能当新blind同设置对照；新blind全部统一单条/512。既有compiler训练已完成，3adapter与历史completion SHA核验通过。
协议reports/contribution2_reviewer_adaptation_protocol_20261127.md；配置configs/contribution2_reviewer_adaptation_20261127.json SHAe4cb1a990b4d002a62a31e940dce90b037d2bddb42d480f94686b80df0f10ddf。16部署源码及ZIP/远端SHA、4项本机CPU和4项服务器行为测试、1137真实输入长度/防gold预检全PASS；独立contribution2_audit_reviewer_adaptation.py --inputs-only已实跑inputs_verified。
预设解释A：三reviewer的whole-always全faithful均>base274/450且N均>48/150；只说明部分适配解释。继续门槛：每个reviewer的whole-triggered在29触发faithful至少比同reviewer blind多3，safe不低于blind，且全450faithful不低于原404；任一不满足停止扩展，不扫prompt/模型尺寸/seed。
预计23:00—次日00:00 CST（纽约当日10:00—11:00 EST）完成，活动硬上限次日00:21:46 CST（纽约11:21:46 EST），10800秒。三个模型在同worker自动串联；健康任务不抢占。当前后面尚无额外独立实验，下一小时需在当前结束前依据实际进度准备有价值后继，不为占GPU无目标开任务。
完成后fetch全SHA，执行scripts/research_followup/contribution2_audit_reviewer_adaptation.py完整分支。完整分支已实现但尚未实跑，禁止误称全审计；核验1137调用/6750决策/2校准、每reviewer与原seed/split/E/I/N/trigger/全部分母、编译字段、组bootstrap、mixed和改坏/遗漏、所有cap与成本、预设门槛。审计器可修，活跃worker/config不可改。此前binding完整审计勿重复。

用户授权有判决价值实验并要求服务器GPU持续推进；真实运行与完整性优先，不为占GPU重复配方或抢占健康任务。250独立双人盲审、真实业务外部有效性仍未完成，不承诺CCF-B录用。

训练均在服务器，未中断健康任务、未修改历史或活跃训练helper；新实现隔离。负结果、预检失败与源码归档保留。每小时任务继续在本会话回收审计并更新接续状态。

原会话在10:10触发仍报invalid_request_error。用户本轮随后明确批准“改接当前会话，保持每小时”。既有consdag-2已通过automation_update迁至当前会话`01a21a9a-b7e8-7162-86ef-ba4bad6c3636`，读回TOML验证ACTIVE/每小时/新targetThreadId，未创建重复任务。该迁移与上下文恢复均已完成；后续直接检查当前作业与新产物，不重复执行恢复或迁移动作。服务器独立运行不受客户端错误影响。


历史检查记录：13:21:44模板留出尚在规划169/2160；该状态已被上文14:14完成和全量审计取代，不是当前作业。
