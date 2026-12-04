# 2026-11-29：①③复用，②推进

三条主线保持不变：①用户约束小模型解析；②功能/约束奖励分离并改进训练；③带约束标注的数据生成与评价。①③现有权重、数据、留出测试和独立回放直接复用，证据边界见 contributions_1_3_reuse_20261129.md。②不是“抗奖励钻空子”。

## 已完成

- ①cap-binding追加训练全量取回并回放通过。构造收益没有迁移到自然面板，未达到扩seed门槛；停止该配方，保留①既有主表。详见cap_binding_training_readout_20261129.md。
- Beyond ReAct、CARL、GDPO、SOTERIA、SEVerA合计145页提取全文已读，正文/附录覆盖与PDF/text SHA见literature/three_contributions_20261129/reading_manifest.json。Beyond ReAct官方奖励组件7项检查通过；不称完整官方复现。
- 本机4060隔离环境可用：torch2.5.1/cu124、transformers4.57.1、peft0.17.1。真实CUDA矩阵反传与pip依赖检查通过；不设置KMP_DUPLICATE_LIB_OK。torch目录连接到干净缓存，不能在此环境pip重装/卸载torch。

## 正在运行

服务器：outputs/reward_separation_20261129_v1，对应远端/root/consdag_audits/pure-function-constraint-reward-GRPO-20261129-v1。四臂固定24更新、每臂384rollout，基线+四臂360评测；只更新规划器。2026-11-29 12:10 CST前三臂训练完成，第三臂评测中。完成后使用fetch_reward_separation_metrics.py取回小文件及核SHA，再用本机py310运行audit_reward_separation.py。不要重复deploy。

本机：outputs/compiler_reward_separation_20261129_v2，12:12:46 CST启动，启动器PID80424，实际runner PID56912。使用既有0.6B SFT、96训练行、216评测行，基线+四臂共1080评测；四臂各24更新/384rollout。py310环境与GPU锁启动；run.stdout.log/run.stderr.log及results/state.json为状态入口。

本机v1在正式训练之前发现PEFT0.17.1第二adapter载入时bf16转换使reference偏离初始SFT，预检阻止启动。全部注册和诊断保留于v1；独立v2仅修复参考权重精确载入，未更改数据、预算、奖励或门槛。v2真实GPU预检通过：224可训练张量改变，reference不变，峰值分配1.74GB。源码提交0308da4与0fffb09。服务器PEFT0.22.0的CPU同路径检查完全相同，四臂首步KL均0；未发现同一问题。

尚不能宣布奖励分离提高了规划或解析；必须等待四臂完整逐输出回放，分别报告功能、约束、N保持及同预算差异，再按冻结门槛决定扩seed。旧已曝光切分只是探索面板，不称新盲测。

每小时consdag-2实际状态PAUSED，保留当前会话，不擅自恢复；旧日志ACTIVE描述是历史状态。

## 12:42 CST 最新状态（优先于上文启动记录）

①三seed旧结果已全量重算：15,300条、15个seed/split，全部解析与执行指标一致、0差异。报告contribution1_reuse_replay_20261129.md，输出contribution1_reuse_replay_20261129_v1。

②服务器首轮四臂已完成：360评测、1536rollout，完整回放通过。safe四臂均34/48（SFT31/48）、功能71/72、N保持24/24；faithful分别28/27/27/28（SFT29）。分离未胜合并，next_seed_gate=false。完整报告reward_separation_readout_20261129.md。原冻结审计器须用服务器Python3.12运行，原因是本机Python3.10求和导致1.33e−15精度差；没有改评分或容差。audit_reward_on_training_runtime.py已执行成功；不要再deploy原实验。

后继服务器实验已部署，12:41:16取得锁运行：/root/consdag_audits/active-channel-reward-GRPO-20261129-v1；waiter362581/worker362592；本地outputs/active_reward_20261129_v1。只对有变化的通道求平均，active_plain/active_whiten两臂；同96训练行、72评测、各384rollout/24更新，复用前序已冻基线。提交28d86e3，协议active_reward_protocol_20261129.md。manage_active_reward.py仅status，不要再次deploy。完成后fetch_active_reward_metrics.py只取小结果，再audit_active_on_training_runtime.py原审计器CPU回放；审计需前序audit哈希与首批样本一致。两新臂没有结果前不称有效。

本机v2已完成SFT216/216，12:41:53第一臂10/24更新、160rollout，进程56912仍运行，GPU54%/6638MiB。前40组没有组内奖励变化（其中一组所有样本均0.75），提示原训练集已高度拟合，但只属阶段诊断，尚未看完整四臂。reward日志中约−1e−10的KL来自浮点抵消，不作为负KL收益。维持冻结运行和完整结果。

## 2026-11-29 16:05 CST 状态更正（优先于上文运行快照）

三项研究主线继续固定。共同环境版本与双端CPU行为核验已通过：Python 3.10.19、27项共享依赖版本完全一致，torch 2.5.1/cu124、transformers 4.57.1、peft 0.17.1，cuDNN 90100；`pip check`通过。双端同SHA测试验证初始policy/reference参数及输出一致，更新后仅policy改变，reference/base保持不变；有效采样temperature=1、top_p=1、top_k=0，生成scores与同次原始logits一致。报告`common_environment_alignment_20261129.md`和`outputs/environment_alignment_20261129_v1/alignment_summary.json`为依据。服务器新入口为`/root/autodl-tmp/consdag-envs/py310-torch251-cu124-v1/bin/python`，本机为`.venv-consdag-4060-py310/Scripts/python.exe`。操作系统、驱动和GPU仍不同，不宣称跨硬件逐位一致；环境对齐及CPU通过不代替真实模型CUDA检查。

③数据再次确认通过：v5 16,050条、v6 17,100条原验证器均PASS，全部数据SHA与冻结清单和既有训练记录一致；247,927计划、346,517约束判断重跑0差异，48项测试通过。人工语义审核按2026-11-29当前会话用户确认记为`passed_user_confirmed`，不再以旧`pending`/`exported_not_reviewed`历史快照阻塞实验；没有据此虚构审阅人数、样本数或一致率。依据为`dataset_reconfirmation_20261129.md`及`outputs/dataset_reconfirmation_20261129_v1/human_semantic_confirmation.json`，①③原成果继续复用。

②服务器active两臂已于13:07:40 CST完成，新增768 rollout、48更新、144评测；12个小结果文件共12,523,254字节SHA一致。旧训练Python3.12.3上CPU运行未修改的冻结审计器，状态`complete_replay_verified`，首批与原merged_plain一致。active_plain和active_whiten均F71/72、safe34/48、N保持24/24、faithful26/48；相对对应merged/separate的safe、F、N增益均0，faithful损失1–2条；`next_seed_gate=false`，不扩本配方种子。每臂96组中67无变化、22单通道变化、7双通道变化，不把该负结果扩大为否定奖励分离方向。报告`active_reward_readout_20261129.md`；该批为旧环境延续，不能与新共同环境结果硬拼同预算对照。13:08:58服务器GPU释放是当时快照，不表示当前仍空闲。

②本机v2已在12:57:20 CST按采样协议错误停止，`outputs/compiler_reward_separation_20261129_v2/protocol_failure.json`状态为`stopped_protocol_mismatch`。transformers4.57.1把构造配置中的temperature1/top_p1替换成模型默认0.6/0.95；实际采样与未作温度及截断调整的概率计算不一致。全部历史产物保留，不能作为temperature=1、top_p=1（T1）的有效GRPO对照或解析收益证据；其低多样性也不能推断T1下无训练信号。上文“仍运行/维持完整四臂”的指令失效，不恢复v2。详见`compiler_sampling_audit_20261129.md`。

v3修复协议与代码已准备，最终调用显式覆盖采样参数并核验生效配置，保留原模型/数据/预算/奖励及停止门槛。**截至本条写入，v3未启动，待真实模型CUDA检查及主任务运行证据**；CPU环境通过、协议文件存在均不等于训练已开始。收到真实预检/启动记录后再追加PID、时间、进度和结果，不预报成功；v2故障输出不混入v3结果表。本次仅补记文档，没有操作GPU或更改训练文件。

## 2026-11-29 16:12 CST：真实CUDA通过，v3已启动基线评测

双端真实Qwen3-0.6B/v5 seed42模型CUDA采样和一次更新检查已通过，补齐上一条的待检项。模型、adapter、tokenizer、公开样本SHA及提示/指定completion token一致；有效temperature1/top_p1/top_k0，生成scores与同次原始logits最大差0；各224个policy张量更新，reference不变。跨机相同teacher-forcing序列的logp最大绝对差0.4998893738（平均0.1062389374），仅作实测描述，不称数值相同、不事后补设通过阈值。详见`common_real_cuda_parity_20261129.md`及`outputs/environment_alignment_20261129_v1/real_cuda_comparison.json`。这是运行正确性检查，不是奖励分离收益实验。

本机`outputs/compiler_reward_separation_20261129_v3`于16:09:50 CST实际进入运行，`results/state.json`为running、PID82324；job管理PID82504，`job_state.json`登记registration SHA为`ccdf6852c9b9dc252751fd7a47e9c8f64f98473fdcbbbe8192881bdba8f66579`，已与文件实算一致。`panel_identity_receipt.json`确认v2/v3四份训练/评测面板SHA完全一致；`smoke.json`为PASS、224张量更新且reference不变。当前主任务确认仍在SFT基线评测，不能将job字段`training`解释为正式四臂参数更新已完成，也不能提前报解析提升。完成后按安排自动执行逐输出/奖励/优势回放审计，取得完成和审计证据后再发布比较；不要重复启动v3。

服务器4B零更新训练信号普查仍待部署，当前没有该任务的实际进度，不将计划写成已运行。三个创新点和所有冻结门槛保持不变；v2故障输出继续排除在T1及v3有效比较之外。

## 2026-11-29 16:47 CST：v3基线预算终止，服务器接续准备

本机v3已于16:40:15 CST自行触发冻结的1800秒单臂评测预算断言，`results/state.json`为failed，job于16:40:16记录退出码1。已保存77/216条SFT基线评测，生成累计1801.16秒，正式训练更新为0；未进入四臂训练。`outputs/compiler_reward_separation_20261129_v3/local_budget_stop.json`保留原失败状态与`already_ended_local_budget_unattainable`诊断。主任务检查时进程已经结束，没有kill该已结束进程，也没有改大冻结预算或覆盖原输出。

已观察到本机当前吞吐不足以在原预算完成基线，较v2运行慢；这里只确认运行速度和预算不匹配，不推定具体硬件原因。77条部分基线不能组成完整对照，此次没有训练后的算法结论，不作为奖励分离无效、解析退步或T1无信号的证据。16:12条目中的“正在基线评测”由本条替代；真实CUDA正确性检查通过仍保留，不与运行预算失败混为一类。

服务器v4正在按相同科学协议准备完整接续，截至本条尚无正式启动证据，不写已运行；应在服务器内重做完整同预算基线和四臂，不将本机77条与服务器补齐结果拼接。保留原数据/权重/奖励/更新预算和门槛，后续以独立v4登记及实际启动记录为准。

服务器4B零更新信号普查已实际部署运行：`outputs/compiler_4b_signal_probe_20261129_v1/status.json`保存16:26:42取得锁、PID368969，以及16:28:42的26/96组、104条rollout快照，GPU48%/9356MiB，采样scores检查PASS。该快照没有completion/summary；这是已有运行证据，不是16:47的实时进度，不提前宣称全量完成或训练收益。等待主任务取回完整结果与审计后再更新；本次仍只补记两份文档。

## 2026-11-29 17:00 CST：4B零更新信号普查完整取回并复核

4B普查实际已于16:33:09 CST结束，372.47秒，退出码0；最新完整产物替代26/96旧快照。`outputs/compiler_4b_signal_probe_20261129_v1/downloaded`的12个文件共3,228,142字节与`download_manifest.json`逐项SHA一致；137份冻结源归档及本地源哈希一致。本次只用本地CPU重新解析384条输出、计算F/C、96组优势及所有摘要字段，全部与保存结果一致；完成状态`complete_replay_verified`，policy未变、updates=0，采样T1/top_p1/top_k0和scores检查通过。

96个请求（E/I/N各32）各4条，全部F=C=1；组内方差、merged/separate优势、非共线数均0，原文和解析结构在每个请求组内均无变化，非法/截断均0。冻结工程门槛F变化≥8、C变化≥8、非共线≥4均未达，`suggest_full_factorial_grpo=false`。仅能判断当前4B三轮full-SFT初始化在这份train面板没有区别信号，不当作分离方法无效、完整训练收益或测试泛化结论；不立即扩该初始化/面板的原样四臂或种子。可按原协议登记可追溯早期SFT或固定一轮SFT后再检查信号，尚未据此启动新任务。

独立报告`compiler_4b_signal_readout_20261129.md`保留完整结果、门槛、CPU回放与成本。服务器v4接续仍以主任务另行提供的真实启动记录为准，本次没有新增其运行证据，也未进行远端调用或GPU操作。

## 2026-11-29 17:18 CST：服务器完整v4已经真实运行

服务器共同环境中的v4已完成prepare和真实CUDA smoke，147份部署文件/面板SHA与本地一致，初始adapter与metadata同源；训练96条、评测3×72条，最长提示827 token。smoke确认224个policy张量更新、reference保持不变。外层PID370371持有既有GPU锁，正式run PID370493。17:18:31 CST实测已生成10条SFT基线，GPU利用率24%、显存1788MiB。证据为`outputs/compiler_reward_separation_20261129_v4_server/status.json`；这属于真实运行状态，尚无完整收益结论。

全部基线和四臂在服务器从头执行，科学参数、原面板与预算不变，不拼接本机77条部分基线。成功结束后自动执行1080条评测、四臂各384 rollout的奖励/优势回放以及有效采样审计；总活动上限5小时。自动审批服务中途出现超时和一次请求错误，相关调用未执行；按工具允许重试后部署、启动与状态读取均成功，无剩余授权阻塞。未恢复或新建定时自动化，本次后台作业自身包含完成审计，不等于离开当前回合后还有人工式连续监控。

## 2026-11-29 18:35 CST：普通分离初步正向，固定128步初始化已排队

18:30服务器快照已有864/1080条评测：SFT和merged_plain/separate_plain/merged_whiten各216条完整；三个训练臂各24步384rollout。核心F1依次87.3051%、88.1432%、88.5906%、88.3929%；安全完成依次122/144、122/144、124/144、123/144；功能均213/216。普通分离比普通合并核心F1高0.447个百分点、安全完成多2条，但最后的separate_whiten当时仅6/24步，尚无完整四臂审计/区间，不据此宣称稳定分离收益。已完成臂每96组仍F变化0、C变化2，步幅混淆待检验。

用户本轮授权继续并要求GPU接续，已新增固定128步SFT+96×4训练信号普查，保持同一0.6B基座/v5数据/原LoRA配方，预固定seed42及512条次序SHA，不使用评估集挑样。CPU数据顺序、原probe数学函数AST一致、optimizer hook不改变更新、tiny模型确实在2步停止等检查通过。新实验于18:29启动队列进程PID372450，18:34:47实查waiting_for_gpu；当前v4仍占GPU，27%利用率/3504MiB。新任务使用同一GpuLock自动等释放后执行SFT与probe，141份部署文件SHA及基座/数据匹配通过。SFT上限1200秒、probe上限5400秒、队列等待上限5小时；不修改当前v4、不声称新训练已经完成。

配置/协议见compiler_early_sft_protocol_20261129_v1.md，远端/root/autodl-tmp/consdag-compiler-early-sft128-20261129-v1；本地outputs/compiler_early_sft_20261129_v1_local。新checkpoint明确是共同环境重新训练的固定步数初始化，不是原三epoch训练的历史中间权重。已整理three_contribution_evidence_20261129_evening.md，分别说明①效果主表、②机制与收益证据缺口、③数据资源质量及继承改进的贡献边界。

## 2026-11-29晚间：完整四臂、原文创新对照与早期初始化接续

full-SFT v4于18:48:30完成1080评测、四臂各24更新384rollout；奖励/优势回放和采样审计通过。核心F1：SFT87.3051%、合并88.1432%、分离88.5906%、合并whiten88.3929%、分离whiten89.0380%；安全完成122/122/124/123/125（各144），功能均213/216。分离相对对应合并为+0.4474/+0.6452个百分点，任务组95%区间[0,1.4563]/[0,1.7550]，均含零。每臂F变化0/96、C变化2/96，扩种子门槛false；不扩大同初始化的饱和配方。

早期SFT18:51:32完成128步，但probe在归档阶段因相对路径异常于18:51:37退出，GPU空闲。19:15检查发现后新增恢复启动器，只传绝对路径，保留原冻结源/参数/失败目录及完成权重，不重训。19:18:26启动PID374392，19:23:36完成回放：96请求384输出，F变化24、C变化46、双方变化22、非共线11；非法24、截断0，原信号门槛8/8/4通过。此为学习信号诊断，不是测试收益。

随后登记compiler_reward_separation_protocol_20261129_early128_v1.md，仅换固定128步SFT初始化，沿用v4所有训练/奖励/采样/面板/预算/门槛。三个驱动文件只改名称与路径并通过反向文本一致检查；147份部署文件SHA和初始权重匹配通过。远端/root/autodl-tmp/consdag-compiler-reward-separation-early128-20261129-v1，外层启动PID374942，沿用既有GpuLock及完成审计；本地outputs/compiler_reward_separation_20261129_early128_v1_server。

用户追问CCF-B创新性，已整理three_contribution_novelty_comparison_20261129.md：5篇145页全文阅读记录、此次关键公式原文复核、③近邻原文对照及①接口反例。结论是三方向保留、可形成投稿组合，但当前不能声称三个原创方法均成立。GDPO分项归一化、CARL任务/约束、SEVerA双目标GRPO须明确继承；①③效果/资源有基础，②新增机制仍待证明。没有把全文对比冒充同预算完整论文复现，也没有撤回用户确认的人审通过状态。
