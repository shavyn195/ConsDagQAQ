# CM-DPO / CC-OPD / CIPT：当前复现边界与修复验收

日期：2026-12-22。原 `paper_alignment_v2` 保留为运行历史；新增 CM-DPO `paper_alignment_v3`，ordering 语义修正使用 `bounded_edits_v3` / `compiled_sft_v5`，CC-OPD 使用 `shuffled_epochs_v3`。采用 Qwen + LoRA，不要求 Meta 权重或论文绝对数值一致。

## 已修复的实际问题

| 问题 | 当前行为 | 对照依据 |
|---|---|---|
| CM-DPO 正负例冗余字段不一致 | 两侧序列化时重算 stated 总价与实际访问城市，包括 day trip；SFT 目标及解释同步 | §4/Alg.1：合法配对，避免标签捷径 |
| CM-DPO 数据目标数含糊 | `prepare_data --target-pairs N` 现在以验证通过的 pair 数为停止条件；达不到目标会 fail-fast。旧 `--n` 继续表示实例数 | Table 2/§6.1 报告的是 15,000 verified pairs |
| CM-DPO 协议根复用旧数据 | `run_stage` 新根为 `paper_alignment_v3`，正式准备请求 15,000 pairs，避免旧的 15,000-instance 数据被幂等跳过 | 新旧数据身份隔离 |
| CIPT strict/necessity 覆盖不均 | 正式步数按两个池中较大者计算；固定 1:1 采样下完整 DPO epoch 两池都至少遍历一遍，较小池会重复 | 修复训练覆盖，不改变等权目标 |
| 本机 4080 配置未随仓库提供 | 新增 `hardware/local4080/device.yaml`，`run_stage --device local4080` 可从 clean checkout 解析 | smoke 环境可复现 |
| 离线每步重洗导致漏样 | 每轮固定排列、顺序遍历；支持一个 batch 跨多轮的小数据情形；可由绝对 step/seed 恢复 | 标准 epoch 遍历；固定 batch 尾部可跨轮，最多补一个 batch，不声称每轮恰好停止 |
| predicted 偷用 gold / 显式原文绕过 compiler | 四路预测独立读取，缺失/非法即失败；planner 不接收原始请求，只接收目标、目录、G0、编译谓词 | CIPT §2.1–2.3 |
| compiler 丢弃坏条目后继续放行 | 任一字段缺失、非有限数、非法枚举、未知工具等使整条预测失败；执行器也校验谓词 | 当前 t/p schema 的功能正确性 |
| 只认证 explicit，necessity 被 strict 条件误删 | explicit/implicit 都检查干预、共享条件不变、Eq.3 最优性，并按 reversal 类型检查可行性 | CIPT §2.2/Eq.3–4；不是要求所有非干预预测等于 gold |
| necessity 省钱额公式错误 | 使用 `cost(b)-cost(a)`；C0 no-op、C1 单替换修复；隐式收紧预算引用世界中的具名 policy option | CIPT §2.2；选项仅被请求时启用，不能覆盖 mandatory policy |
| 编译失败从指标分母消失 | `both`/`both_all` 均用全部 held-out pair；另报 `conditional_both`、coverage 和失败数，explicit/implicit 分列 | 端到端统计有效性；旧 `strict` 参数仅兼容，不再开启回退 |
| predicted planner SFT 偷用 gold 约束 | 先用训练后的 compiler 预测全部 pair；通过四路预测与 reversal 认证的同一训练集合用于 predicted SFT 和 CIPT。SFT source、compiler fingerprint、retained IDs 独立绑定；旧 gold SFT 无法续接 | CIPT §2.3：planner context 应包含编译后的约束 |
| implicit ordering 未区分 analyze 变体 | 现在请求说明 analyze 工具是 cheaper/slower 还是 pricier/faster，compiler 可映射到工具目录中的唯一工具；新数据 ID 为 `bounded_edits_v3` | 可辨识输入才能导出一致的编译标签 |
| planner 能看到未来 restricted-budget option | `world_summary` 对 compiler 保留选项；`planner_context` 隐藏该字段，只显示当前编译约束 | C0 / xN 不应看到 C1 干预值 |
| 进程内 vLLM adapter 解析失败时回退 base | 传入 adapter 但找不到 adapter 配置时立即抛 `FileNotFoundError`，与子进程行为一致 | 防止把 base 结果记成 adapter 结果 |
| CC-OPD / GRPO 每步重洗后取前缀 | 按绝对 step 可重建的 shuffled epoch stream 遍历；先按 `max_prompt_len` 固定过滤 eligible prompts，并记录总数、合格数和过滤数；GRPO 过滤非空且可验证的 response | 可复现与完整覆盖的 sampling protocol choice，不代表原论文错误 |
| 基线训完没有评测 | 编排补普通 DPO、独立 teacher 下的 vanilla OPD、teacher；eval 阶段包含 CC-OPD | 复现对照完整性；self 模式仍跳过零梯度 vanilla OPD |
| smoke/设备/正式训练混用旧 checkpoint | 编排按协议、设备、模式、seed 隔离；三线训练入口绑定数据/配置/seed/训练选项和初始化 adapter，compiler 缓存绑定数据及 adapter 内容 | 工程防错；未实现整组 checkpoint 原子发布 |

## 本次补齐的 CIPT 方法

Planner 的真实训练目标现在是相对 G0 的 JSON 编辑：空列表表示 no-op；`replace` 引用稳定节点 ID、保持 stage 类型；`insert` 只支持插入可选 audit。每次最多一个编辑。训练目标由 canonical serializer 生成，并能精确重建原候选工作流。

推理独立执行“生成候选 → 解析/编辑预算/节点/类型检查 → 应用到 G0 → 功能与 mandatory policy/编译约束检查 → 最小编辑成本优先、似然打破平局 → 无合法候选则拒绝”。默认 greedy 一个候选，`--eval-candidates N` 可用确定性 beam 候选。候选偏好分数仍保留为机制指标，生成指标单独写入 `*_generated.json`。

生成评测中的 `success_all` 用 gold 约束验收，分母包括编译失败和拒绝；候选筛选只使用编译约束，不能查看 gold。`acceptance_all` 仅表示通过编译谓词检查，不能代替真实成功率。另报无请求约束的 xN 控制，仍执行 mandatory policy；这是 planner 的 xN 控制，尚不代表完整的 compiler xN 抽取实验。

采用提案 §2.3 明确允许的 **canonical-only** 接口。相同谓词的显式/隐式输入相同，因此不使用 invariance loss，也不再自动跑无效的 no-invariance 消融。两种 compiler 输入产生不同有效谓词时分别训练 pair/flip，原 pair 的总权重不变；相同上下文去重。strict/necessity 两池独立遍历，以固定 1:1 权重采样（只存在一个池时使用该池）。每轮步数仍由 pair 总数和有效 batch 算出，故严格池可能只覆盖其约三分之二，necessity 池可能重复；这是等权预算协议，并非两个池各完整一轮。保留 no-pair/no-flip。不得将该配置写成 evidence-conditioned/full CIPT。

G0 仍是固定的程序化 proposal，不是冻结语言模型 proposal；世界仍是五阶段顺序工具链和可选 audit。这个方法范围有意保留，不能描述为完整 DAG 提案复现。

## 论文口径选择

CM-DPO App.12.2 的 verifier 没有检查日期上限、完整任务或所有时间字段。因此默认恢复 `validation="paper"`；旧增强检查仅在显式选择 `validation="robustness"` 时执行，酒店时间仍可省略。这些增强不能混进论文主指标。训练的 severity 默认采用 Table 11 主配置 normalized；`--severity-mode raw` 保留为原始尺度消融。数据同时保存 raw 和 normalized 字段，禁止缺字段时悄悄替代。

CC-OPD 保留原奖励/PPO 公式。vanilla OPD 跳过不需要的 LOO 前向；评测在最后一个 `</think>` 后取回答，与官方 strip-thinking 一致。teacher 与 student 可用同 Qwen 基座上的不同 LoRA；self-CC-OPD 只作为 self 对照。原论文 §4.2/App.A.3 的 vanilla OPD 训练 6,000 verl-steps、报告 3,000；本项目默认 1,500 与 CC-OPD 等预算，是明确的适配选择，不是原论文训练时长复现。若以后复现该时长，需报告 3,000 checkpoint 并训练至 6,000 做饱和检查。

## 运行与旧结果处理

推荐从项目根目录使用编排入口：

```powershell
python scripts/run_stage.py --stage smoke --device rtx4060 --seed 0
python scripts/run_stage.py --stage cmdpo --device a800 --seed 0
python scripts/run_stage.py --stage ccopd --device a800 --seed 0 --with-teacher
python scripts/run_stage.py --stage cipt --device a800 --seed 0
```

以上是待执行命令，本次没有启动远程实验。CM-DPO 写入 `runs/cmdpo/paper_alignment_v3/<device>/<mode>/seed<N>`；CC-OPD 使用 `runs/ccopd/shuffled_epochs_v3/<device>/<mode>/seed<N>`，CIPT 使用 `runs/cipt/compiled_sft_v5/<device>/<mode>/seed<N>`，数据位于 `data/processed/cipt/bounded_edits_v3/<device>/<mode>`。数据固定 seed 0、按数据协议/设备/模式隔离。CIPT 主臂默认 predicted，gold 只作 oracle 分析，顺序为 prepare → compiler → predicted SFT → CIPT。单独调用 `--stage sft` 或 `--stage cipt` 前必须已有匹配数据和 compiler adapter；缓存指纹不符时会重新预测，不能用 gold 补位。`--stage cipt` 含 no-pair/no-flip；`--stage eval` 指正式 experiment 目录，评已有独立 teacher 时同样传 `--with-teacher`。

旧 adapter/数字保留为历史，不可直接接续 compiled-SFT 或与新 sampling 口径混报。旧 `bounded_edits_v2` ordering 文本有歧义，CIPT 必须用 `bounded_edits_v3` 重新生成数据，并从新协议根目录重训 compiler、planner SFT 和 CIPT。若 compiler 没有留下任何训练对，程序停止并提示检查 retention，不能改用 gold 假装端到端已跑通。

## 仍需实验或另行实现的范围

1. 两篇原论文当前属于条件适配复现：Qwen/LoRA、程序化旅行数据、内部留出集、规则评测；不是原表数值复现。CM-DPO retail、官方 TravelPlanner 等外部 benchmark，CC-OPD 多 benchmark/采样评测仍未补齐。
2. CIPT 与两个基线尚未移植到同一工作流任务，普通偏好/随机扰动/认证反转的等预算数据对照也未实现。三条异任务结果不能支持“CIPT 优于两个基线”。完成这些对照后才能形成主比较结论。
3. evidence spans、scope、审批状态、一般 DAG、deadline/data-policy 的主动收紧干预，以及学习得到的冻结 proposal 不在当前实现范围。necessity 目前只含预算收紧，不应声称完整约束覆盖。
4. dropout、解码协议、训练规模、独立 teacher 的预算按实验计划决定；不是新增论文硬性要求。LoRA dropout 本次保留设备配置值。

## 本地验收

当前全量回归共 69 项，全部通过。独立测试环境使用已有 PyTorch 2.12.0+cu126、Transformers 4.57.6、PEFT 0.19.1，加装锁文件要求的 spaCy 3.8.21/emoji 2.16.0/syllapy 0.8.0；不修改原 Python 环境。覆盖公式手算、解析失败、两种反转、gold 隔离、全量分母、编辑执行/拒绝、checkpoint 往返、pipeline 顺序/缓存/身份、epoch 覆盖、ordering 语义、planner policy 隔离及无效 adapter 拒绝。

本机 Qwen3-0.6B + LoRA 另完成 predicted planner SFT 20 步、CIPT 20 步；使用受控的已认证 compiler predictions，loss/梯度有限，仅作为真实训练路径烟测，不是 compiler 质量或科学结果。

本地预训练 Qwen3-0.6B + LoRA 已执行 compiler/SFT/CIPT 各一步及真实生成评测；planner 数值检查使用受控的已认证预测，不能当作训练后 compiler 质量或正式复现结果。一步模型生成未通过校验时如实拒绝，不记成功。另完成 batch=2、strict/necessity 两池、不同 compiler views 的一次真实梯度更新；CM-DPO 的 Qwen3-0.6B + LoRA SFT/normalized-DPO 也各完成一步。训练 loss/梯度均有限；这些只是功能验收。CLI 数据准备亦通过：CIPT 100 条含 23 条 necessity，CM-DPO 20 个实例产出 16 SFT/15 pairs/4 held-out。新增的 15,000 verified-pair 生成目标需在正式 prepare 执行时验收并保存统计。

另用仅训练一步的真实 compiler adapter 对一条 held-out pair 做四路预测（每路预算 128 token），四路均未编译成功；端到端评测将其计为失败、coverage=0，未回退 gold。这个低分是有意保留的验收结果：不能用控制预测的数值检查冒充已训好的 compiler。
