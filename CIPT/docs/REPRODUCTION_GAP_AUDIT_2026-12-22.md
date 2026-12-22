# 三篇论文逐项复现差距与当前数据核查

核查基线：本地 HEAD `4c741dc` 及本次工作区修改。论文来源为 `papers/CM-DPO.pdf`、`papers/CC-OPD.pdf` 和 `papers/CIPT_Research_Proposal.pdf`；对应提取文本用于定位，关键数字已回看论文表格/附录段落。Qwen + LoRA 是本项目已确定的适配，不以换回 Meta/Llama 权重为前提。

## 数据与协议的核心结论

| 论文 | 论文数据/评测口径 | 当前代码或本地资产 | 判定与动作 |
|---|---|---|---|
| CM-DPO Table 2 / §6.1 | 15,000 verified preference pairs：travel 8,400、retail 6,600；接受率分别 59.2%、55.9% | 旧 `paper_alignment_v2` 的 `--n 15000` 实为实例数；已核对其为 12,000 SFT、11,903 pairs、3,000 held-out，且仅 travel。 | 新 `paper_alignment_v3` 的生成逻辑已按 verified pairs 停止，并在完整内存运行中命中 15,000 pairs / 3,000 held-out（接受率 70.64%）。仍只有 travel，不能声称已复现双域统计。smoke/demo 仍用小实例数。 |
| CM-DPO §6.2 / App.15 | TravelPlanner validation 180、NaturalPlan 200、PlanBench Blocksworld 150；测试集口径另有说明。 | 当前主链仅 DCCG held-out；未发现可直接调用的完整 NaturalPlan/PlanBench 适配入口或随仓库的对应数据。 | 代码/数据适配是实质缺口；不能把内部 3,000 题替代为论文 benchmark。TravelPlanner 官方格式和评测器尚未接入。 |
| CC-OPD App.A.2 | HIR-16K 共 16,968；类别 6,998 ifeval_like、3,608 constraint_table、6,362 llm_checker。 | 仓库有 HIR 处理代码及 16,968 条来源；当前可物化训练集 16,936 + 内部 held-out 32。只有部分 ifeval_like 规则行进入当前 teacher 可训练集；CC-OPD 本身训练数据需核对 run manifest。 | 总源数据量对齐，不能据此称训练监督完整等同论文。公开 benchmark 当前资产不齐。 |
| CC-OPD §4.1 / App.A.6 | IFEval、IFBench、MulDimIF、ComplexBench、InfoBench、FollowBench、CFBench 七项；前三项官方规则评测，后四项 LLM judge；T=0.6、top-p=1、每题 3 次、4096 tokens。 | 本项目只运行内部 32 条 ifeval_like 的 greedy 规则评测。可见上游代码和 MulDimIF 数据，未找到完整七项数据/当前论文 judge 配置。 | 32 条不是外部 benchmark。现有官方资产能否无损适配需单独验收；缺失数据不可合成替代，LLM judge 也不能离线伪装。 |
| CIPT proposal §2.1–2.3 | 未规定固定训练样本数；要求显式/隐式/无约束组、证据绑定编译、冻结 proposal G0、有界编辑脚本执行/验证、strict 与 necessity 反转、同任务方法对照。 | `bounded_edits_v3` 目前 demo/本地数据为 64 pairs（历史报告里另有 100/1,500；A800 旧数据属于旧协议）；严格池与 budget necessity 池分开。 | 1,500 是项目预算选择，不是论文样本数。正式 CIPT 要重建 `bounded_edits_v3`。两池覆盖修复已加入代码。scope/evidence spans、审批、一般 DAG、deadline/data-policy 收紧、学习到的 G0 及 C17 同任务基线/普通偏好/随机扰动/认证干预对照仍是方法或实验缺口。 |

## 已实现且需要重跑的修复

1. CM-DPO 数据生成新增 `--target-pairs N`；旧 `--n` 继续表示实例数。正式 `run_stage --stage cmdpo` 改为新协议根并请求 15,000 个 verified pairs 和独立 3,000 held-out；smoke/demo 仍使用 64 个实例。该生成仍只涵盖 travel，需在报告中保留域偏差。
2. CIPT 的正式 DPO 步数按 strict/necessity 中较大的池计算。固定 1:1 权重下两池都至少完整遍历，较小池重复。旧 `bounded_edits_v3` 数据可复用作同协议输入；更改后的训练步数要求重训 CIPT adapter。
3. 新增并入仓 `hardware/local4080/device.yaml`，修复 `run_stage` 可选 `local4080` 却没有配置文件的问题。
4. 历史正式输出不会被自动改写。新 CM-DPO 数据/adapter 在 `paper_alignment_v3` 根；已有 CM-DPO 正在运行的 v2 路径不受覆盖。CIPT 新 adapter 必须在新的编排执行后产生。

## 不应宣称已复现的内容

- CM-DPO：还不是 8,400 travel + 6,600 retail；不是 NaturalPlan/PlanBench/TravelPlanner 官方结果；程序合成生成方式、backbone 和 LoRA 均不同。
- CC-OPD：不是七 benchmark 结果；HF generate、单卡 PPO 和 LoRA 是已登记适配；32 条内部测试不能作为正式主表。
- CIPT：目前是简化的五阶段线性工作流加 audit，不是一般 DAG；当前只能称 bounded-workflow feasibility/necessity 方法烟测或适配实验。三线尚未迁移到同一任务，因此不能作方法优越性主结论。

## 下一轮正式运行前的必要验收

- CM-DPO prepare：检查 `stats.json` 的 `target_pairs=15000`、`target_reached=true`、pair 数精确为 15,000、hard verifier 正负标签、pair ID 唯一，并明确按 travel-only 解释。
- CIPT prepare：保存 strict/necessity、干预类型、丢弃原因、train/held-out 分割计数；compiler retention 不得用 gold 回退。检查新的单轮训练样本覆盖。
- CC-OPD：固定 `train.jsonl` / `eval.jsonl` / ID manifest 与各类数量；任何外部 benchmark 只在确认原始公开数据、license、官方 scorer 和解码协议后加入。
- 三线正式结果都绑定代码、配置、数据与模型指纹，smoke 不能覆盖正式结果。

本次审阅没有启动远端 GPU 训练，也没有覆盖运行中 CM-DPO 目录。15,000-pair 合成器已在内存中完整验收（18,899 instances、623 generation failures、21,235 pair candidates、15,000 accepted、3,000 held-out、15,119 SFT、70.64% candidate acceptance、pair IDs unique）。本机落盘被 A800 配置预检阻止：磁盘 98.75% 已用、23.81 GB 可用，低于 76 GB 预算及 15% 余量要求；没有绕过预检。
