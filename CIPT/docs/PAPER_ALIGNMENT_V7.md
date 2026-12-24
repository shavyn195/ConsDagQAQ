# CM-DPO、CC-OPD 与 CIPT 复现审计

复核日期为 2026-12-23。核对对象为仓库内 [CM-DPO](../papers/CM-DPO.pdf)、[CC-OPD](../papers/CC-OPD.pdf) 和 [CIPT 研究提案](../papers/CIPT_Research_Proposal.pdf)。本页取代旧版运行说明，保留旧稿供追溯。论文公开页面见 [CM-DPO](https://arxiv.org/abs/2610.09219) 和 [CC-OPD](https://arxiv.org/abs/2609.27421)。

新增 [CIPT 扩展实验与配对结果](CIPT_CHALLENGE_V8.md)。下述程序化 G0 限制适用于原始 v7 计划。扩展方案提供独立冻结模型提案与评测。

## 当前结论

三条线在本机 RTX 4060 上均做了真实训练、生成、验证和权重检查。正式配置采用单卡 A800 80GB、Qwen3-4B-Instruct-2507、BF16、LoRA r=16、α=32。正式训练、显存峰值、隔离 vLLM 环境及三种子实验还没有在该硬件上实测。下列数字只能作为功能验证和数据审计。

**最影响论文结论的三件事**

1. 现在的 CIPT 世界每个只有 28 个候选。给定正确约束时，按编辑数升序搜索即可解出 6,000/6,000 条显式请求。完全不改也能解出 2,500 条。主结果必须同时报告搜索、原方案、SFT 和学习方法。若希望证明学习有价值，应固定同等验证次数，报告计算量，并在更大、未见的工具目录和拓扑上测试。[全量留出集检查](evidence/cipt_v7_symbolic.json)
2. CM-DPO 已有可训练的程序化数据和独立的千问生成流程，两套数据不能合并报告。原始编辑流程的千问小样本没有合格对，不能据此启动数万次付费调用。[千问试验](evidence/rtmed_pilots.json)
3. CC-OPD 的三种子完整配置仅训练就计划采样 23,808,000 条轨迹。还要做教师留一打分、部分 DeepSeek 判定、外部评测和 CIPT 同任务实验。单卡能容纳缩小的微批并不说明运行时间可接受。先用实际 A800 吞吐和账单核算成本。

## 本机结果与证据

本机统一使用预训练 Qwen3-0.6B、LoRA r=8、seed 0。三条线按阶段运行。第二轮复用了同一份数据和已训练的 CIPT 编译器，另建规划器与 CM-DPO 目录。只对小模型提高格式学习预算，SFT 学习率改为 1.5e-4，正式 CM-DPO 保持 2e-5。早期 8 步探针的 CM-DPO 解析率和 CIPT 受约束生成成功率均为零。两次试验调整了训练预算，CM-DPO 还修正了旅行矩阵，不能把两轮当作单变量实验。

| 检查 | 实测 | 解释 |
|---|---|---|
| CM-DPO | 48 对，SFT 24 步，偏好训练 8 步。4 个留出请求中 base、SFT、CM-DPO 分别解析 0、3、2 条，硬约束全部通过各 0 条 | 保留原文、解析错误和按域统计。不能据此声称改进 |
| CC-OPD | GRPO 教师、CC-OPD 和普通 OPD 各训练 8 步。教师有 2 步出现非零梯度，两条学生线均为 8 步非零 | 本机教师仅用规则。4 条内部留出请求、96 token，4 个模型严格整题通过均为零。DeepSeek 接口单独小样本检查 |
| CIPT 编译器 | 160 步，24/24 训练对保留。留出 6 对，显式与隐式各 12/12 精确，xN 为 6/6 正确空集 | 小规模同模板结果，证据索引由模板定义 |
| CIPT 规划器 | SFT 48 步，CIPT 8 步。预测约束下显式和隐式各通过 7/12，其中 5 条无需修改。双向候选偏好正确 1/6，两个请求都生成成功 1/6。SFT 在这些指标上相同 | 显式与隐式编译结果相同时共享规范输入。不能把两种表述合并当成独立样本 |
| 其他训练分支 | 同任务 DPO、随机负例 DPO、CM-DPO、self-CC-OPD、去 pair、去 flip、去监督保留，以及 CM-DPO 原始尺度、去 soft、普通 DPO 共 10 个分支各实跑 1 次参数更新 | 分别验证了非零梯度、独立目录和权重文件。没有据此排序 |
| 外部评测 | 10 套各取第一条，真实适配器 HF 贪心生成 96 token，10/10 写出评分，无缺失。四个需要裁判的评测均得到可解析结果 | 全量 6,035 条只做评分契约与上下文长度检查。契约测试用固定模拟裁判，不能当模型测分 |

[训练及生成证据](evidence/demo_v7.json) · [评分契约](evidence/benchmarks_v6.json) · [外部输入长度](evidence/benchmark_token_lengths.json) · [正式运行清单](evidence/three_seed_execution_plan.json)

## CM-DPO 对照

| 论文位置 | 落地实现 | 仍有差异 |
|---|---|---|
| §3、附录 11–12 | [DCCG](../cmd-dpo/cmdpo/dccg.py)、[旅行验证器](../cmd-dpo/cmdpo/verifier.py)、[零售](../cmd-dpo/cmdpo/retail.py)。旅行世界使用固定的 48 城矩阵。严格检查 JSON、类型、非负有限数、时间格式，用数据库重算成本 | 零售价格、兼容图部分参数没有唯一公开口径。当前实现保留明确的边概率假设，未完成密度敏感性实验 |
| §4、算法 1、附录 13 | [千问生成与编辑](../cmd-dpo/cmdpo/rtmed.py) 用同一画像逆向生成请求，再独立生成草稿，编辑器给出理由与修订。只接受可落库、草稿违规、修订可行且 ΔV 为正的记录。逐条保留拒绝原因和原始调用，失败不补成程序化正例 | 用 qwen-max 替代原生成模型和编辑模型。minimal、rewrite、反馈增强 feedback 分目录。前两次 minimal 各保留 0 对，feedback 的两个旅行草稿仅 1 对合格，存在复用草稿，不能合并估计接受率。未做人手复核 |
| 表 2 | [程序化复核](evidence/cm_v5_full_audit.json) 有 8,400 旅行、6,600 零售对，15,000 条胜者 SFT，3,000 条独立评测。训练与留出世界无交集。4B tokenizer 下 SFT 最长 3,119，偏好最长 3,036，均未超 4,096 | 程序化尝试 11,933 / 9,713，与原文 14,200 / 11,800 条模型草稿口径不同。原始 ΔV 均值 17.33 / 13.62，与表中 87 / 142 差异显著。SequenceMatcher 估算 token 编辑距离约 281 / 14，原文 34 / 29 的算法未确认。旅行删城造成显著长度差，存在捷径 |
| §5 式 5–7、算法 2 | [损失](../cmd-dpo/cmdpo/objective.py)、[训练](../cmd-dpo/cmdpo/train.py)。冻结 SFT 参考，响应序列求和。β=.1、λ=.01、γ=1.5、α=.3，只有正向软偏好增益参与。主配置采用表 11 归一化严重度，保留原始尺度、无软项和 DPO 对照 | 正式 SFT 含推理轨迹，3 轮，偏好阶段去轨迹，1 轮，学习率 5e-7，有效 batch 32。LoRA 与骨干替换。小模型关闭轨迹 |
| §6 | [生成与评测](../cmd-dpo/cmdpo/evaluate.py)。解析失败保留在分母，软偏好只统计通过的计划。内部评测为生成保留完整预算。外部 TravelPlanner 验证集 180、NaturalPlan 200、Blocksworld 150 | 训练域内留出集与公开任务分别报告。NaturalPlan 每层 20，Blocksworld 按 3、4、5 块各 50，本地固定 seed 0，未获得作者逐条 ID。未覆盖所有扩展基线、全量敏感性和额外任务 |

程序化数据用于流程对照。若切换千问数据，先用 [prepare_rtmed.py](../cmd-dpo/scripts/prepare_rtmed.py) 明确指定两个域各自最多尝试的世界数。可选 `--paper-drafts` 在实际草稿数达到原文规模时停止。预算耗尽、草稿数不足或合格对不足时只输出统计，不生成正式完成清单。完成后给主入口传 `--rtmed-data <目录>`，预检校验协议、条数、文件哈希、重新判定和长度。这个选项不会自动购买 API 额度。

## CC-OPD 对照

| 论文位置 | 实现及核验 |
|---|---|
| HIR 与留一上下文 | [HIR](../cc-opd/ccopd/hir.py) 固定 16,968 行，排除 32 条内部留出，训练 16,936 条。正式 tokenizer 过滤 6 条超长输入，余 16,930 条，其中规则 6,966、表格 3,603、文字检查 6,361。122,806 次留一删除全部通过。修复末尾换行以及重复约束定位。与 7 套外部题目的规范化文本完全重复数为零，未排除近重复或预训练污染。[核验记录](evidence/hir_v5_tokenizer_audit.json) |
| 表 5 | [GRPO-IR](../cc-opd/ccopd/grpo.py) 的教师需要训练，之后为同一生成序列提供 full 和逐条移除条件的逐 token 对数概率。保留独立教师 LoRA。DeepSeek 只替代文字判定，聊天 API 未承担梯度或逐 token 教师角色。正式 64×8，500 步，生成上限 2,048，PPO 每批 256。稀疏奖励、无有效更新和缺失判定可见 |
| 式 2–7、表 4 | [奖励](../cc-opd/ccopd/reward.py)、[PPO](../cc-opd/ccopd/ppo.py) 按响应掩码计算采样 KL 与留一差值，先聚合后裁剪，λ=2、c=5、ρ=1。128×8，响应上限 1,024，每个 PPO 批 128，CC-OPD 1,500 步。普通 OPD 共用独立教师，第 3,000 步复制权重后继续至 6,000 步 |
| 附录 A.6 | [外部评测](../scripts/evaluate_benchmarks.py) 正式每题 3 次，温度 .6，top-p 1，生成上限 4,096。指令级准确率按采样轮求均值。裁判格式最多尝试 3 次，记录排除数、有效分母和全分母分数。缺失生成不能作为已完成评测 |
| 复现边界 | 正式使用 Qwen3-4B 与 LoRA，未获得作者训练教师权重。单卡训练采用 HF 采样，不复刻分布式后端。当前矩阵包括 base、teacher、CC-OPD、普通 OPD 两个检查点，未覆盖论文全部蒸馏变体、模型规模与超参扫描 |

[公开评分入口](../common/official_benchmarks.py) 与 [裁判适配](../common/released_judges.py) 覆盖 IFEval 541、IFBench 294、MulDimIF 1,200、ComplexBench 1,150、[InFoBench](https://huggingface.co/datasets/kqsong/InFoBench) 500、FollowBench 820、CFBench 1,000。ComplexBench 接入规则、抽取与依赖。InFoBench 另报 2,250 个问题的 DRFR。FollowBench 另报逐级 HSR/SSR、CSL。CFBench 另报 CSR/ISR/PSR。裁判模型和部分提示、解析、聚合口径有调整，不能与原闭源裁判绝对值直接比较。

[规划评测](../common/planning_benchmarks.py) 调用 TravelPlanner 的 commonsense/hard 规则和本地数据库，NaturalPlan 用发布的验证器。[PlanBench](https://github.com/karthikv792/LLMs-Planning) 使用原 PDDL 实例和本地 STRIPS 检查，另支持 `PLANBENCH_VAL`，本机未运行外部 VAL。未做 TravelPlanner 全量人工或排行榜对账。

## CIPT 提案对照

| 提案位置 | 已实现 | 尚不能主张 |
|---|---|---|
| §2.1 式 1–2 | [世界与验证器](../cipt/ciptlib/world.py) 检查工具类型、前置条件、目标、费用、时间、数据等级和强制策略。[编译器](../cipt/ciptlib/compiler.py) 分别训练显式、隐式与无附加约束 xN。预测含类型、参数、workflow 作用域、原请求分句索引，校验后映射为字符区间。编译器训练完冻结 | 当前为五阶段串行工作流加可选 audit。角色等级不等于审批时序，工具数据等级没有覆盖接收方和完整数据流。证据校验依赖模板和分句顺序，不能保证语义。编译器在自身训练集上的保留率不是域外泛化 |
| §2.2 式 3–4 | [干预构造](../cipt/ciptlib/pairs.py) 固定同一世界、目标、基线及共享约束，枚举至多两次编辑。先判可行，再比编辑数。严格翻转要正反四个条件全部满足，必要性样本允许修复在宽松条件下也可行。训练前按预测约束重验两种表述的干预参数和偏好 | G0 由程序生成，尚未用冻结语言模型独立提出多个基线。训练标签来自可穷举的小空间。不能推广到任意 DAG 或大规模工具检索 |
| §2.3 式 5–7 | [训练](../cipt/ciptlib/train.py) 仅向规划器提供规范谓词、可用工具、目标和 G0。冻结 SFT 参考用于成对项，翻转项直接用策略边距。监督保留对两侧胜者序列取平均负对数概率。显隐式输入相同时去重。严格与必要性两池等权 | β=μ=λf=1、λs=.1 为本实现选择，按提案的规范输入条件省略不变性项，λi=0。尚未做参数敏感性或新模板独立测试 |
| §2.4 | [推理](../cipt/ciptlib/inference.py) 区分两个给定编辑之间的偏好和真实生成。脚本校验、执行、按预测约束验证，候选中先比编辑数再比模型似然。无法验证则拒绝，编译失败保留在分母。另用金标准离线计算误接受、空编辑、拒绝和双向成功 | 主配置贪心 1 个候选，另支持 beam。搜索失败不能解释为不可行。原方案和有界搜索用与模型相同的编译结果，金标准视图单独报告 |
| 受控实验 | [同任务基线](../cipt/ciptlib/controls.py) 使用相同的保留集合、SFT 初始化及更新步数。额外评测 no-pair、no-flip、λs=0、DPO、随机负例 DPO、CM-DPO 和 self-CC-OPD | CM-DPO 只有二元硬约束严重度，无软项。self-CC-OPD 用冻结的工作流 SFT 作教师，留一时保留系统策略。它与独立 GRPO 教师的原任务不同，采样令牌和计算量也不相等，必须标注适配 |

[数据复核](evidence/cipt_v7_full_audit.json) 共有 15,000 对，训练 12,000 对，按世界留出 3,000 对。禁用、必用、次序、预算、时限、数据等级六类各 2,500 对。严格与必要性各 7,500。4B tokenizer 下规划输入与目标最长 631，编译最长 601。这里的标签认证使用合成金标准，正式编译保留率必须在每个种子训练后实测。

统计以世界为单位保留配对，不能把同一世界两种文字表述和两个条件算成四个独立样本。[paired_cipt.py](../scripts/paired_cipt.py) 检查世界 ID、训练种子与数据哈希，逐种子报告差值。区间按干预类型分层，以世界为单位配对重采样。区间仅描述给定种子的世界间波动，无多重比较校正。建议预先指定隐式两侧均生成成功为主要指标，其他结果作机制诊断。当前小样本用过调试和训练预算选择，不能当独立确认性测试。

## 验收和执行

以下命令都在 CIPT 根目录运行。Windows 仅在此项目进程关闭不兼容的可选 flash-attn，使用 SDPA。完整回归测试得到 105 passed，16 条依赖等警告。最终单入口复跑 17 个阶段全部返回成功，恢复已有训练状态后重新生成评测。训练记录和权重单独核对。

```powershell
$env:PYTHONUTF8="1"
$env:PYTHONPATH="scripts/windows_sdpa;.;cmd-dpo;cc-opd;cipt"
$env:NLTK_DATA="$PWD/third_party/nltk_data"
python -m pytest -q tests cc-opd/tests cmd-dpo/tests cipt/tests
python scripts/run_stage.py --stage demo --device rtx4060 --with-teacher --seed 0
python scripts/demo_controls.py
python scripts/demo_external.py
```

`demo_external.py` 默认仅做六套无需 API 的评测。本次另用 `--with-judges` 实测了四套裁判任务。`report_demo.py` 的 `--logs` 接受多个真正产生梯度记录的日志目录，最新的在前。仅恢复权重的日志没有新梯度。本次证据再生成命令如下。

```powershell
python scripts/report_demo.py --logs logs/audit_v7_demo2 logs/audit_v7 --controls logs/audit_v7_controls --out docs/evidence/demo_v7.json
python scripts/audit_hir.py --tokenizer models/.hf_home/tokenizer-Qwen3-4B-Instruct-2507 --out docs/evidence/hir_v5_tokenizer_audit.json
python scripts/audit_benchmarks.py --out docs/evidence/benchmarks_v6.json
```

### A800 先做预检

需要 80GB 卡、训练环境、隔离的 vLLM 环境、模型分片、本地 HIR、原始评测集、TravelPlanner 数据库和评分依赖。`scripts/sync_to_server.py --include-data` 同步本地原始资产和 NLTK，不包含模型、已处理数据或凭据。本轮没有执行同步。`scripts/prepare_benchmarks.py --fetch` 不能独立重建所有第三方快照。服务器需要配置 `DASHSCOPE_API_KEY` 与 `DEEPSEEK_API_KEY`，也可在本地受忽略的环境文件配置。密钥不得写进计划、报告或版本库。

```bash
python scripts/run_reproduction.py --device a800
python scripts/run_reproduction.py --device a800 --preflight-only
```

第一条只写计划。第二条检查设备、环境、模型、数据规模、评分依赖和 HIR 留一覆盖，不启动训练，不验证实时账户余额。默认生成的 CM-DPO 计划用程序化对照。`--lines cipt` 可单独选择研究主线。提交完整训练需要显式 `--execute`，本次没有执行。

通过预检后可用 `python scripts/run_stage.py --stage smoke --device a800 --with-teacher --seed 0` 做短测，会调用付费教师判定。短测的教师和学生各用 4 条提示、每条 8 条轨迹、最多 128 个响应 token。该短测不能测出正式长序列峰值。上正式规模前要另测 2,048 token 教师、1,024 token 学生、4,096 token CM 序列和实际 API 耗时。若吞吐不可接受，先限定探索预算，勿把缩减实验标成论文完整步数。

正式输出的复核命令如下，须先完成对应的训练与评测。

```bash
python scripts/paired_cipt.py --reference planner_sft --out runs/readout/cipt_vs_sft.json
python scripts/paired_cipt.py --reference cipt_dpo --out runs/readout/cipt_vs_dpo.json
```

训练状态保留 Python、NumPy、Torch 及 CUDA 随机数。CC-OPD 教师和学生最多每 5 个采样步骤落盘一次，其他训练最多每 50 步落盘一次。先暂存权重和优化器，提交中断可在下一次加载时继续。编译器预测每 128 个世界写一次缓存。外部评测按 ID 和采样号恢复，已判定请求按模型、端点、提示哈希与预算缓存。非有限梯度、数据身份冲突、正式教师零权重更新、文件丢失或评测缺项会触发检查。`--force` 只忽略完成标记，已有训练目录仍尝试恢复。新协议应使用新目录。
