# 双域数据、官方评测与 CIPT 扩展验收（2026-12-23）

本页覆盖 v2/v3 报告中已经过时的状态。保留 Qwen、LoRA、单卡适配；**代码/数据验收不等于正式实验完成，当前不能封笔**。

## 1. 已实际补齐

| 线 | 实现与数据 | 验收证据 |
|---|---|---|
| CM-DPO | 独立 retail schema、grounded cost/feature/compat verifier、品牌/零售商软偏好、同类产品最小替换负例、SFT/训练/分域评测；精确 8,400 travel + 6,600 retail verified pairs | `evidence/dual_domain_v4_data_audit.json` |
| CM-DPO | SFT 恰好 15,000，且只包含 verified pair winner；内部 held-out 3,000=1,680 travel+1,320 retail；世界不重叠；prompt 补 home/cities/真实日期，保留 travel_time | 全量重建源世界、重验 chosen/rejected/severity/条目总价/SFT target，0 错误 |
| CC-OPD | 3,608 条 constraint_table 接已发布 MulDimIF 检查器；teacher 先过滤 unsupported 再做 prompt 长度过滤；补 prompt-dependent checker 的 prompt 传递 | `evidence/ccopd_table_teacher_v4_coverage.json` |
| 官方评测 | IFEval 541、IFBench 294、MulDimIF 1,200 全量；NaturalPlan 分层 200；生成/独立采样均值/官方评分入口 | `evidence/official_benchmarks_contract_audit.json`；2,235 条 scorer/data contract 均通过，**不是模型成绩** |
| CIPT | budget/deadline/data_policy 三类 necessity；d≤2 canonical edits；compiler 增加 xN→[] 训练与合法空列表指标；与 strict 分池认证 | `evidence/cipt_bounded_edits_v4_audit.json` |
| 实验编排 | seeds 0/1/2；CM-DPO normalized/raw/no-soft/plain-DPO；CIPT no-flip/no-pair；独立 teacher/vanilla OPD；已连接外部评测 | `evidence/three_seed_execution_plan.json`；204 个可执行步骤，未启动正式训练 |

CM-DPO 正式数据：`data/processed/cmdpo/dual_domain_v4/shared/experiment/`。完整数据不入 Git；生成器、参数、SHA256 和审计证据入库。A800 标准编排会在该设备的隔离目录生成相同 seed=0 正式数据。

Qwen3-0.6B tokenizer 全量检查：travel SFT/pair 最大 3,098/3,014 tokens；retail 最大 2,286/2,254，均低于 A800 4,096。服务器 Qwen3-4B 实际 tokenizer 复核结果相同，四个 split 均为 0 条超长（`evidence/dual_domain_v4_server_audit.json`）。demo/smoke 的 retail 缩到每类 4 产品，正式仍每类 7 产品，共 28 产品。

## 2. CIPT 数据规模与训练口径

正式目标从 1,500 扩到 **15,000 对，六类干预各 2,500**，按 retained quota 轮转采样；不复制稀有样本，不改标签凑数，失败世界继续重采样。按现有 20% holdout 规则得到 train 12,000 / heldout 3,000，两边均覆盖六类。1,500 对的非均衡早期探针（data-policy 仅 35 对）已保留为带日期的 legacy，证据文件明确标为 pilot。

这是本项目为覆盖与统计稳定性做的设计选择，**不是 proposal 规定 15k 或均衡比例**。任务仍是五阶段有序工具世界加 audit，并非一般 DAG。小探针可用 `--n 1500`；smoke 使用设备的小规模配置，compiler 单独 120 步，不能保证每个 seed 收敛，更不能回退 gold。

正式 compiler 按训练集 5 views/对（4 个显隐式约束视图 + xN）计算：60,000 examples，batch 32、3 epochs 共 5,625 steps。planner SFT/DPO 必须等 compiler 推理及 retained certification 完成后按实际 retained 数计算，不能拿 15k 原始对数假称全部进入 planner。

## 3. CC-OPD 监督与 baseline

完整 HIR 16,968：ifeval_like 6,998，constraint_table 3,608，llm_checker 6,362。固化切分 train 16,936 / 内部 heldout 32，后者仅作诊断，正式结论另用官方评测。

teacher 在 **prompt 长度过滤前**支持 6,739 条 ifeval_like + 3,608 table = **10,347**；227 条规则配置不能被当前检查器解释，6,362 条需外部 LLM 裁判，均不计入已覆盖监督。GRPO-IR 仍用 all-constraints binary reward，表格按原检查器逐约束计算；没有执行数据内的 Python functions。DeepSeek-V3.1 judge 仍未接入。

独立 LoRA teacher、CC-OPD、vanilla OPD 共用固定 split。vanilla OPD 在 3,000 步保存独立只读 adapter 快照用于报告，再续到 6,000 做饱和对照；后者不会覆盖报告用的 3,000 步权重。CC-OPD 为 1,500 steps，单卡 HF rollout 的真实耗时仍需探针测量；不把该安排写成已经跑完。

外部规则评测默认 vLLM，T=0.6/top-p=1/n=3/max_tokens=4096；逐 sample pass rate 后求算术均值，**不是 best-of-three**。MulDimIF 按四难度等级等权平均。HF 是显式 fallback；内部 greedy 32 题继续作为诊断。缺输出保留全量分母并报 missing；checker 异常直接报错。

## 4. 仍存在的真实差异与未实现项

| 项目 | 当前状态；能否据此写主结论 |
|---|---|
| CM-DPO 原始教师生成 | 仍用程序化反向构造 y_l/修复、模板 query/trace；没有 GPT-4o-mini/o3-mini 的原始生成分布。不能把 pair 数/域比例一致写成原始数据完全一致 |
| near-miss | 正式负例没有强制 near/mid/large 配额；论文强调 near-miss，但未规定本地 10% 阈值必须成为硬筛选。不凭经验收紧为“论文必须” |
| retail 欠说明语义 | 论文只印 travel JSON schema；retail 独立商品 schema、每类价格参数、28 产品规模由本实现选择。兼容边按 App.11 的同类 .7/异类 .95；论文另述 .31 图密度与此不一致，未伪造同时满足 |
| 模型/训练适配 | CM-DPO 的 Llama 全参改为 Qwen3-4B+LoRA，用户已接受；CC-OPD 论文本有 Qwen3-4B 分支，LoRA/自写单卡训练仍是差异。LoRA LR 未完成扫描 |
| TravelPlanner | 有 validation 180 与 ref_info；官方完整 CSV database/格式适配器尚未接通，不能把内部 DCCG 或 ref-only 检查冒充 Table 3 官方结果 |
| NaturalPlan | 200 个 author IDs 未公开；本地按 1–10 人各 20 题固定 seed 选取，native-format adapter 使用官方 validator。新增格式说明属于适配；不是原论文同一抽样 |
| PlanBench | 尚无可验收官方 VAL 流程；公开目录/实例规模与论文所述 600 个、3–5 blocks split 不一致，不能冒称任意抽 150 就是相同 split |
| 其余 CC-OPD benchmark | ComplexBench/InfoBench/FollowBench/CFBench 的官方数据/judge 完整流程仍缺；需要论文指定 judge 或明确登记替代，不能用本地启发式冒充 |
| CIPT 同任务比较 | CM-DPO/CC-OPD 移植到相同工作流、普通偏好/随机扰动/认证反转三组等预算对照仍未实现；因此不能声称 CIPT 胜过两者 |
| CIPT 完整提案 | scope/evidence spans、审批状态、一般 DAG、自由 G0/edit policy、联合 SFT retention 尚未实现。canonical-only 保留 λi=0；独立 SFT 预热保留 λs=0 |
| 正式结果 | 本轮没有新正式主表、三 seed 方差、消融效果或论文绝对分数；编排存在不代表实验完成 |

## 5. 已运行的功能验证与环境限制

retail 使用真实本地 Qwen3-0.6B+LoRA 完成 SFT 1 step、CM-DPO 1 step 和 base/SFT/CM-DPO 三臂生成评分。SFT loss 0.5471、DPO loss 0.6936。生成只给 64 tokens，三个输出不满足闭合 schema，被计为失败；**只验证数据→模型→训练→评测链路，不能解释为效果测量**。

本机实查是 RTX 4060 Laptop，并非 4080。已有 flash-attn DLL 与 TensorBoard/TF 依赖告警需要独立环境处理；未为这些无关依赖继续升级全局环境。服务器已完成 v4 代码同步、旧 CM 目录归档、CM/CIPT CPU prepare 和 Qwen3-4B tokenizer 审计；4B 基座目录在，但 `nvidia-smi` 仍 Permission denied，故没有启动 GPU 训练。服务器审计证据为 `evidence/dual_domain_v4_server_audit.json` 和 `evidence/cipt_bounded_edits_v4_server_audit.json`。

## 6. 可复现命令

以下在 `CIPT` 根目录运行，正式设备用 a800。服务器缺 GPU 时只运行 prepare/audit，不启动训练。

```bash
python cmd-dpo/scripts/prepare_data.py --device-config hardware/a800/device.yaml --domains mixed --target-pairs 15000 --target-eval 3000 --world '{}' --seed 0 --out data/processed/cmdpo/dual_domain_v4/a800/experiment
python cmd-dpo/scripts/audit_data.py --data data/processed/cmdpo/dual_domain_v4/a800/experiment --tokenizer /root/autodl-tmp/models/Qwen3-4B-Instruct-2507 --output docs/evidence/dual_domain_v4_server_audit.json
python cc-opd/scripts/run_cc_opd.py --device-config hardware/a800/device.yaml --stage prepare --data data/processed/ccopd/table_teacher_v4/a800/experiment
python cipt/scripts/run_cipt.py --device-config hardware/a800/device.yaml --stage prepare --n 15000 --data data/processed/cipt/bounded_edits_v4/a800/experiment
python scripts/prepare_benchmarks.py --fetch
python scripts/prepare_scorer_resources.py
python scripts/audit_benchmarks.py
python scripts/run_reproduction.py --device a800 --training-python /root/autodl-tmp/envs/cipt/bin/python --inference-python /root/autodl-tmp/envs/vllm/bin/python --plan runs/three_seed_plan.json
# GPU/依赖预检通过后，增加 --execute 才正式执行上面的三 seed 计划。
```

评测模型绝不接收 benchmark source/gold 字段，只读取 `prompt`；NaturalPlan 已剔除上游保存的模型回答。所有已有正式旧结果继续保留在旧协议/带日期的 legacy 路径，不能续接为 v4 结果。
