# V11 本机验收与正式实验入口

本轮沿用 [V10 的论文对照与替换说明](REPRODUCTION_V10.md)。只用本机 RTX 4060 Laptop、Qwen3-0.6B、LoRA r8 和已保存的 API 响应。未发起新付费请求、连接 A800 或执行正式计划。正式模型为 Qwen3-4B-Instruct-2507、LoRA r16，环境与本机有差异。

**能否启动正式实验**　CM 的正式 RT-MED 训练集仍然缺失。CC 和 CIPT 已能单独生成实验计划。正式机器的显存、吞吐、vLLM、裁判费用和跨机器复现性未经验证。现有结果仅支持实现核验。

[本机训练和断点证据](evidence/demo_v11.json) · [程序化数据复核](evidence/cm_v11_full_audit.json) · [CIPT 复测](evidence/cipt_release_adapted_v11.json) · [三种子排程](evidence/matrix_v11.json)

## 本地复跑

从仓库 CIPT 目录运行。需要现有训练与评分依赖、pytest、已下载的数据和本机模型。第一行运行回归，第二行按本机缩小预算训练 CM、CC，第三行用两个已生成的适配器分别跑六套免 API 评测中的对应任务，每套一条。第四行可独立从冻结提案重建 CIPT 授权任务。各条命令都在项目目录内写文件。

```powershell
python scripts/run_tests.py
python scripts/verify_local.py --lines cmdpo ccopd
python scripts/demo_external.py
python scripts/verify_local.py --lines cipt_release
```

本轮 CM 与 CC 执行了上面的本机流程。CIPT 用 V10 已冻结的同一份 30 世界数据逐阶段训练，另复测 12 个独立世界。第四行是将这些训练阶段和提案生成串起来的新入口，输出目录单独隔离。它不包含额外的 12 世界压力测试。

## 固定验收项目

最终代码摘要为 `59a8dbecce2d`，回归 142 项通过，16 条警告。另用同一 CM SFT 起点、数据和种子，在 4060 直接训练两步，再用独立目录训练一步、退出进程并恢复到第二步。两次最终 224 个 LoRA 张量逐元素一致，最大绝对差为 0，优化器、调度器、步号和适配器摘要相同。首次检查发现的配置顺序差异和修复后重跑结果分别保留在证据中的 `cm_resume_before_sorting` 与 `cm_resume`。这里只验证短程跨进程恢复。

* [监督训练](../cmd-dpo/cmdpo/train.py) 对一次参数更新内所有有效目标 token 取一次平均，计入 EOS，排除提示和填充。CM SFT、CIPT 编译器和规划器共用。不同长度、尾批和微批 1、2、3 的损失与梯度已和未切分批次比较。CIPT 偏好损失保留草稿式 5–7 的序列概率。
* [训练状态](../common/training.py) 同时保存适配器摘要、优化器、调度器和随机状态。只剩适配器或权重和状态不匹配时拒绝继续。写入前对 PEFT 无序模块名排序，避免等价配置随进程改变文件摘要。旧版无摘要检查点只能按旧规则读取。
* [阶段执行器](../scripts/run_stage.py) 检查完成文件、输入、输出、解释器和命令。全量 HIR 的内部留出文件允许为空。OPD 的 3,000 步快照需在继续到 6,000 步之前完成。已有旧标记在升级后需要重新核查。
* [外评](../scripts/evaluate_benchmarks.py) 按样本 ID 派生随机种子。vLLM 每批最多 32 条，保存后再生成下一批。保留未写完的尾行供检查，拒绝中间损坏和重复记录。先核对覆盖率，再调用裁判。旧缓存与 V11 不混用。外评恢复逻辑做了本地测试，vLLM 后端未实机测试。
* [依赖检查](../scripts/validate_matrix.py) 在正式入口核对顺序、种子、适配器、输出冲突和生成评分配对。回归另外用各脚本自己的参数解析器检查扩展计划和默认计划。参数和路径检查通过不代表运行时资源足够。

## 4060 结果

| 项目 | 实测范围 | 结果 |
|---|---|---|
| CM 程序化对照 | 48 对，SFT 24 步，CM-DPO 1 步 | 留出 4 条，基础模型通过 0 条，SFT 和 CM-DPO 各通过 1 条。三者解析失败分别为 4、0、1 条 |
| CC 内部对照 | 规则教师 8 步，CC-OPD 和普通 OPD 各 1 步 | 蒸馏梯度范数 4.368 与 0.1091。四臂整题均为 0/4，教师、基础模型、CC 和普通 OPD 分别通过 2、1、1、0 个子约束，共 23 个 |
| 外评 | 免 API 的六套任务各 1 条，最多 96 token | 6 条齐全，6 条均未通过。只核对生成、读取和评分 |
| CM 数据 | 旅行 8,400、零售 6,600、留出 3,000 | 重新核对标签及留出输入与原世界的一致性，程序化对照无报错 |

CM 真实 API 小批仍为主实验 4 对、双编辑器交集 2 对。离线复核了主编辑和重写的原始提示、模型响应、重算文本、标签及长度。最长含解释的输入输出为 2,421 token，样本量不足以保证全量均在 4,096 内。旧批次旅行正例有一条增强口径不通过，见 V10。复核命令如下。

```powershell
$env:PYTHONPATH="scripts/windows_sdpa;.;cmd-dpo;cc-opd;cipt"
python cmd-dpo/scripts/replay_primary.py --source data/processed/cmdpo/rtmed_order_v10 --out data/processed/cmdpo/replay_v11 --verify-paired --tokenizer models/.hf_home/tokenizer-Qwen3-4B-Instruct-2507
```

### CIPT 的失败模式

同一训练集含 24 个训练世界、6 个留出世界。编译器训练 80 步，规划器 SFT 32 步，CIPT 8 步。留出集两种措辞各 12/12 编译正确。规划器在 12 个隐式请求上都首选插入审批，8 个结果可行，但 6 个原本无需修改。必须检查双侧最小代价翻转，不能仅用可行率判断。

另 12 个复测世界共 24 个请求。其中 12 个应保留原方案，12 个必须修改。下表为原始隐式措辞，改写后结论相同。相同世界不能当作新增独立样本。

| 候选策略 | SFT 双侧最小代价翻转 | CIPT 双侧最小代价翻转 |
|---|---:|---:|
| 模型首选 | 0/12 | 0/12 |
| 模型 4 候选 | 0/12 | 0/12 |
| 先验证 G0，再验证前 3 个候选 | 9/12 | 10/12 |

模型的 4 候选在两臂都取得 24/24 可行，但也都产生 12 次不必要修改。最后一行是看过失败后新增的离线诊断，使用同一次四束解码记录，验证上限相同。它不等于独立的三束解码实验。两臂都保留了全部 12 个原本可行的方案。规则对照双侧可行 12/12。单世界差异不足以支持 CIPT 优势，不能把验证器保留 G0 的贡献归于学习算法。

## 正式计划

以下只写计划，不购买算力或开始训练。扩展计划含 661 个任务，其中 CC 总计 3,840 万条训练轨迹。120 个额外世界和扩展对照为排程示例。正式独立测试需提前冻结假设、世界种子及分析方案。

```bash
python scripts/run_reproduction.py --training-python /root/autodl-tmp/envs/cipt/bin/python --lines cmdpo ccopd cipt --frozen-cipt --challenge-worlds 120 --coupled --rtmed-data data/processed/cmdpo/rtmed_paired_v11 --paired-editors --cc-controls --full-hir --plan docs/evidence/matrix_v11.json
```

双编辑器交集和主实验分开。最小编辑主实验应另指定完成的独立数据目录并去掉 `--paired-editors`。没有 `--rtmed-data` 时 CM 走程序化对照。单线选择 `--lines ccopd --full-hir` 或 `--lines cipt --frozen-cipt` 时去掉无关参数。真正执行前使用同一命令追加 `--preflight-only` 验证环境和清单，仅 `--execute` 会提交本地执行流程。缺少正式清单时禁止将该计划当作成功运行证据。
