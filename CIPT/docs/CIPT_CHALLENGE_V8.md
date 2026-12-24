# CIPT 扩展实验与复现入口

本页补充 [两篇论文与提案逐项复核](PAPER_ALIGNMENT_V7.md)。仓库保留两套独立计划。原来的 CM-DPO、CC-OPD、CIPT 三线计划有 432 个任务。新增的 [单独 CIPT 计划](evidence/cipt_frozen_plan.json) 有 72 个任务，使用冻结模型生成训练与测试基线，并增加改写、共享约束及配对审计。两份清单均为 dry run。本轮没有租用服务器或启动付费批量生成。

## 对论文结论最重要的发现

当前实验没有证据表明 CIPT 优于同初始化 SFT。对于这类固定拓扑，按规则挑选工具并提交一个方案，就能解决绝大部分请求。审稿时最需要回答的是，在相同验证预算和编译输入下，学习策略能否在更大搜索空间、更复杂依赖或规则无法直接处理的组合上增加成功率。现阶段建议把结论限制在方法实现、反事实数据认证与失败分析。

### 真实 RTX 4060 评测

每批独立产生 12 个新世界，每类干预各 2 个。每个世界有两个条件，因此每种表述有 24 条受约束请求。所有模型使用同一个已训练并冻结的编译器。训练仍用 v7 本地小样本，新增测试使用冻结语言模型提出的 G0。各组是同一 seed 的诊断，不合并为显著性结果。

| 隐式请求与候选上限 | 单候选规则 | 按编辑成本枚举 | SFT | CIPT |
|---|---:|---:|---:|---:|
| 第一批原表述，1 个 | 24/24 | 10/24 | 12/24 | 12/24 |
| 第一批原表述，4 个 | 24/24 | 14/24 | 19/24 | 19/24 |
| 第一批新表述，1 个 | 22/24 | 9/24 | 12/24 | 13/24 |
| 第一批新表述，4 个 | 22/24 | 11/24 | 17/24 | 16/24 |

[第一批证据](evidence/cipt_challenge_v1.json) 中，冻结模型生成 19 个世界，7 个没有形成合格翻转，保留 12 个。单候选规则始终只提一次。模型的 1 和 4 分别为单独的贪心生成及 beam 搜索。候选上限不等于计算量相同，枚举还要先构造功能可行的候选池。重复或不可解析的模型生成也占用名额。验证成功后再以原约束离线复判。第一批改写后的 CIPT 误接受数在单候选下为 1 条，四候选下为 2 条。

[第二批证据](evidence/cipt_challenge_v2.json) 来自另外 15 个世界，其中 3 个未通过干预认证。SFT、CIPT、普通 DPO、同任务 CM-DPO、同任务 self-CC-OPD 均做了单候选生成。四种偏好或蒸馏训练各从同一 SFT 权重开始更新 8 步。所有模型在原有隐式表述下成功 12/24，10 条成功来自空编辑，双侧同时成功 0/12。改写后均为 11/24，误接受 3 条。题量小且预算短，当前不能据此推断不同方法等价。

两批编译器在原表述下各为 24/24 精确，改写后的隐式输入各为 18/24。显式改写各为 24/24。原计分器把数值相等的 190 和 190.0 的 JSON 字符串差异当成预测错误，已改用通过类型验证的谓词键并重算。原始预测和错误保留在运行目录，报告通过 [离线复判脚本](../cipt/scripts/audit_challenge.py) 核验每个候选的脚本、验证结论、最低编辑成本、金标准可行性和请求分母。

### 多约束同时生效

初始数据的共享时限和预算按候选池上界再加余量设置，使多数情况下只需处理单条干预。为此新增 [共享限制测试](../cipt/scripts/coupled.py)，沿用同一工具目录、G0、目标和目标干预，在两侧同时改变共享限制及其可信策略信息，按原编辑上限重新排序、认证。新上限由基线费用与时间、工具范围和固定种子确定，不使用模型表现筛选世界。对于交换约束，预算余量为 4，时间余量为 8 分钟。次序干预给出插入审计步骤所需的余量。数值及数据策略收紧用 1 或 2 倍的 15 费用单位和 29 分钟余量，只改共享项。这是看到初步结果后设计的探索性测试。

* [全量金标准诊断](evidence/cipt_coupled_gold.json) 在 3,000 个留出世界中保留 2,518 个，其余 482 个在限定候选池中无法同时满足条件。994 个世界的优选方案变化。按这 2,518 个世界配对，直接规则从 5,036/5,036 降至 4,929/5,036。固定顺序先验搜索 4 个从 3,524 降至 3,290。完整枚举仍为 5,036/5,036。这里没有模型生成。
* [本机模型诊断](evidence/cipt_challenge_coupled.json) 对第二批中的 10 个可重新认证的世界做测试。[同世界配对](evidence/cipt_caps_matched.json) 显示原表述下五个模型收紧前后都为 10/20。改写后的 CIPT 为 9/20，另有 3 个误接受。规则基线原表述从 20/20 降至 19/20，改写从 18/20 降至 17/20。不能将这 20 条与未经筛选的 24 条直接比较。

## 代码和边界

* [冻结提案器](../cipt/scripts/frozen_proposals.py) 使用冻结的基础 Qwen，由目录和目标为每个阶段的两个合法工具计算 A/B 条件概率，随机交换选项顺序，用固定种子采样。它在干预构造前运行，记录各次采样及拒绝原因。训练和挑战数据按 seed、ID、目录内容做互斥检查。这是受类型约束的五步提案，未覆盖自由 DAG、审批状态和完整隐私传播。工作区策略在生成 G0 后随任务实例化。
* [测试入口](../cipt/scripts/challenge.py) 覆盖未见句式、单候选规则、按编辑数排序的有限搜索和完整搜索。改写保留语义和证据分句约定，xN 保留原文，未实现开放域自然语言测试。规则基线用强制项、禁止项、数据等级、节省费用或时间排序直接构造一个编辑脚本，不查金标准，执行一次独立验证。
* 输出分别统计全分母成功、误接受、空编辑成功、编译失败和双侧成功。单独保留每个世界的候选偏好指标。训练信号与推理均不得回退到金标准。模型延迟、候选构造及验证器实际调用量应在正式硬件上另测。
* 这批 demo 用于调试并影响了后续设计。正式挑战世界须隔离。A800 计划将训练起点设为 1,000,000。正式测试从 7,000,000 开始，与本机调试世界分离。提交前应固定数据哈希、主指标、主要对照、验证预算和剔除规则。

## 复现命令

在项目根目录执行。Windows 本机沿用 [v7 的环境设置](PAPER_ALIGNMENT_V7.md)。以下附加命令依赖已完成的 v7 demo 权重和数据。

```powershell
python scripts/demo_controls.py --matched --only cipt_dpo cipt_cm_dpo cipt_self_cc_opd
python cipt/scripts/frozen_proposals.py --device-config hardware/rtx4060/device.yaml --out data/processed/cipt/frozen_eval_v2/rtx4060 --start 6000000 --n 12 --max-worlds 96
python cipt/scripts/challenge.py --device-config hardware/rtx4060/device.yaml --run-root runs/cipt/compiled_sft_v7/rtx4060/demo_v2/seed0 --training-data data/processed/cipt/bounded_edits_v5/rtx4060/demo_v2 --eval-data data/processed/cipt/frozen_eval_v2/rtx4060 --out runs/challenge_v2/rtx4060/seed0 --budgets 1 --arms planner_sft cipt matched_cipt_dpo matched_cipt_cm_dpo matched_cipt_self_cc_opd
python cipt/scripts/coupled.py --data data/processed/cipt/frozen_eval_v2/rtx4060 --out data/processed/cipt/coupled_v2/rtx4060
```

对收紧后的数据再运行同一评测命令，将评测数据目录替换为 coupled_v2，输出目录改成 challenge_coupled。第一批起始种子为 5,000,000，候选上限为 1 和 4，仅使用 planner_sft 与 cipt。早期代码的身份文件保留在原目录。复建第一批时需使用新目录，避免混用缓存。

```powershell
python cipt/scripts/audit_challenge.py --folder runs/challenge_coupled/rtx4060/seed0 --data data/processed/cipt/coupled_v2/rtx4060 --out docs/evidence/cipt_challenge_coupled.json
python cipt/scripts/audit_caps.py --original runs/challenge_v2/rtx4060/seed0 --stress runs/challenge_coupled/rtx4060/seed0 --data data/processed/cipt/coupled_v2/rtx4060 --out docs/evidence/cipt_caps_matched.json
python cipt/scripts/audit_caps.py --gold-pairs data/processed/cipt/bounded_edits_v5/cpu_audit/pairs.jsonl --out docs/evidence/cipt_coupled_gold.json
```

A800 规划和环境检查分别用下列命令。默认不训练。15,000 个通过认证的冻结模型世界、三种子、挑战样本 120 个与两档候选预算均为研究配置选择，尚未完成正式 GPU 运行。该配置只覆盖 CIPT 和同任务基线，无需启动 HIR 全量蒸馏。

```bash
python scripts/run_reproduction.py --lines cipt --frozen-cipt --challenge-worlds 120 --coupled --plan runs/cipt_frozen_plan.json
python scripts/run_reproduction.py --lines cipt --frozen-cipt --challenge-worlds 120 --coupled --preflight-only
```
