# V12 跨机器验收和实验启动条件

本轮使用现有 Windows 环境，未连接 4080 或 A800。代码摘要 `e41f025e9050`。沿用 [V11 的训练方案和断点实测](REPRODUCTION_V11.md) 及 [V10 的模型替换说明](REPRODUCTION_V10.md)。程序化对照、真实 API 样本和学习结果分开报告。

| 实验 | 现在可以做 | 正式运行仍需满足 |
|---|---|---|
| CM-DPO | 程序化对照、RT-MED 小批采集与离线复核 | 真实数据未达旅行 8,400 和零售 6,600 对，需先解决旅行编辑质量 |
| CC-OPD | 独立 GRPO-IR 教师的小规模训练、蒸馏、裁判和评分联调 | 完整在线判分成本、教师有效更新比例和七套外评效果仍未知 |
| CIPT | 在独立开发世界做学习及等预算对照，观察恒定首选和过度修改 | 尚无优于 SFT 与规则搜索的证据，不能把验证器贡献计为学习收益 |

## 迁移验证

[离线包](../runs/portable_v12/CIPT-v12.zip) 含源码、测试、依赖清单、HIR、InfoBench 原始 evaluation.py、基准资产和 NLTK 资源，不含模型权重、API 密钥、现成训练结果或正式 RT-MED。压缩包留在本机 runs 下，不随 Git 提交。可用 `python scripts/portable.py --build runs/portable_v12/CIPT-v12.zip` 重建。新目录解压后，在已装好训练依赖的隔离环境中执行以下命令。现有 4080 环境需要按自己的 PyTorch 和 CUDA 版本保留基础训练栈。

```bash
python -m pip install -r env/requirements.scorers.txt
python scripts/portable.py
python scripts/prepare_benchmarks.py
python scripts/run_tests.py
```

本机从新目录验证了 1,342 个文件的 SHA-256，重建十套基准，147 项测试通过，16 条警告。使用已安装的依赖，未实测 Linux Python 3.10 或重新安装全部依赖。已替换 Python 3.11 才有的 file_digest，保留最低可用空间检查。本机磁盘使用率超线单独告警，空间不足仍中止。4080 报告的约 3.3 GB 余量低于 5 GB，需要在有空间的挂载卷中解压并运行，切勿绕过剩余空间保护。

## 数据与方法

* [CM 全量对照](evidence/cm_v12_full_audit.json) 逐条重核 15,000 对训练和 3,000 条留出。旅行预算分档无匹配时不再回退到全部档。空、重复或未知约束显式报错。DR 为解析成功率，PR 为可行率。解析失败单独计数，约束违反仅统计可以验证的输出。新增全局 robust_pr，按论文口径和增强校验并列报告。
* [真实响应重放](evidence/cm_replay_v12.json) 保留原论文筛选口径，记录数据库键与完整条目序列的编辑距离。旅行 7 份草稿中 1 对合格，修改 3 个条目，增强口径 0 对。零售 8 份草稿中 3 对合格，均只改 1 项且通过增强检查。重写交集各域 1 对。单项修改仅为敏感性分析，不能证明全局最小。未经预先登记不得改主样本资格或混入程序化负例。
* [CC 全量 HIR 离线检查](evidence/hir_v12.json) 包含 122,992 个留一构造。另用 DeepSeek 对一条真实 HIR 的固定拒答做[在线格式检查](evidence/hir_judge_v12.json)，8 条约束返回 8 个判定。不能据此估算判分准确率。[十套基准](evidence/benchmarks_v12.json) 共 6,035 条，完整输入和评分接口检查通过。[单条外评](evidence/readiness_v12.json) 沿用 V11 适配器和可复用的响应缓存。四套千问裁判均无解析失败，六套不需模型裁判。GRPO 学习率应用设备缩放。独立 IR 教师仍是默认，额外 CR 教师先用 `--stage teacher --teacher-reward cr`，再用 `--stage distill --distill-teacher cr`，独立输出带 _from_cr 后缀。
* [CIPT 重新生成的程序化世界](evidence/cipt_audit_v12.json) 共 15,000 个，严格与必要性翻转各 7,500。收紧预算和期限后分别有 1,658 和 1,705 个世界存在多解。先取全部可行的最小代价解，以工具序列字典序选代表，复核允许同代价解。保留原有双侧可行性与交叉翻转要求。收紧联合约束导致无解时按失败原因记录。训练、冻结提案和挑战目录已按 V12 隔离。本轮未重训三条主线。

## 计划与费用

[扩展计划](evidence/matrix_v12.json) 共 661 个任务，通过依赖核验，两个 RT-MED 正式清单仍缺。仅 CC 扩展分支合计 3,840 万条训练轨迹。以下命令只生成单线计划，不会开始训练。执行成本未得到实测确认。

```bash
python scripts/run_reproduction.py --lines ccopd --full-hir --seeds 0 --plan runs/cc_seed0.json
python scripts/run_reproduction.py --lines cipt --frozen-cipt --challenge-worlds 120 --coupled --seeds 0 --plan runs/cipt_seed0.json
python scripts/run_reproduction.py --lines cmdpo --rtmed-data data/processed/cmdpo/rtmed_primary_v12 --seeds 0 --plan runs/cm_seed0.json
```

必须明确区分生成计划与正式启动。复现入口的 `--preflight-only` 会检查目标机器和数据，`--execute` 才执行。RT-MED 主实验与交集消融分别指定路径，交集需加 `--paired-editors`。不提供 `--rtmed-data` 时 CM 使用程序化对照。
