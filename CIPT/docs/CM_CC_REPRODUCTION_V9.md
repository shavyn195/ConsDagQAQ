# CM-DPO 与 CC-OPD 复现检查

## 当前结论

RTX 4060 Laptop 上的检查覆盖了模型加载、真实生成、梯度、LoRA 保存、重新加载和小样本评测。尚无 A800 实测吞吐、峰值显存、正式外部评测或可以支持论文结论的效果数据。正式配置使用 Qwen3-4B-Instruct-2507 和 LoRA，CM-DPO 原文使用 Llama-3-8B-Instruct，CC-OPD 这里只覆盖 Qwen3 分支。本地 torch、peft、accelerate 和 tensorboard 版本与服务器锁文件有差异。

[本机十组训练结果和适配器摘要](evidence/cm_cc_demo_v9.json) · [程序化 CM 数据复核](evidence/cm_v9_full_audit.json) · [完整 HIR 复核](evidence/hir_full_v9_tokenizer_audit.json) · [三种子扩展计划](evidence/cm_cc_paired_full_v9.json)

## CM-DPO

对照 [论文](https://arxiv.org/abs/2610.09219) 第 5 节、表 1、表 2、第 6.3 节和附录 12、13。

* 生成阶段用千问构造逆向请求与草稿，系统消息单独传送，按模型、端点、消息角色和内容隔离缓存。可选 DeepSeek 编辑器。编辑器看不到程序化正确答案。可行、未落库、格式不合格或没有可计量违反的草稿在编辑前淘汰。反馈模式单独记录，避免验证器的诊断进入标准实验。
* 配对模式重放同一请求与草稿。最小编辑成功后才请求完整重写，两个编辑器都通过验证才入组。两个训练集保持逐行同序，共用同一份最小编辑 SFT 起点和评测集。这样比较的是通过两个编辑器筛选的交集，不能拿交集通过率替代原文的单编辑器通过率。最小编辑由提示约束，没有证明全局最小性。
* 正式 SFT 使用带解释的轨迹，偏好阶段仅使用最终计划。默认归一化严重度，另保留原始单位敏感性分析和去软项对照。批量 32，SFT 三轮，偏好一轮。每轮最后一批为 24 条，训练分别为 1,407 和 469 次更新。响应区间的对数概率已与完整 logits 对齐，并比较了梯度。
* 生成入口为 [prepare_rtmed.py](../cmd-dpo/scripts/prepare_rtmed.py)。独立使用 `--mode minimal` 或 `--mode paired --editor deepseek`，不同配置分目录。必须明确给出两域世界尝试上限。可用 `--draft-model` 单独设置千问草稿模型。启用 `--paper-drafts` 时按真实草稿数限制为 14,200 和 11,800，未达到配额或真实配对不足不会导出正式清单。缺失的数据不能用程序化负例补齐。
* 此轮仅试了 4 份不同的千问草稿，两个零售和一个旅行草稿已可行。另一旅行草稿的预算为 543.05，按数据库查价合计 660.80，且少访问一个目的地。千问和 DeepSeek 初版编辑均遗漏目的地约束。明确同城多个场所只计一次、返程回家不计数后，DeepSeek 的两次修订分别为 532.69 和 450.73，都满足验证器。该提示经过同样本调试，后续必须用新种子估计接受率。原草稿自报总价有误，保留原文并按数据库判定。
* 用这一对旅行样本做 4060 流程检查。0.6B 模型使用单步、无解释的 SFT，四组均训练一步。四组在相同的 2 个旅行和 2 个零售留出请求上均为 DR=0、PR=0。模型未能按格式输出，不能据此排名。软偏好下降，因此该样本软项为零。用下方命令可从已保存的 API 结果离线复跑，不产生 API 调用。

```powershell
$env:PYTHONPATH="scripts/windows_sdpa;.;cmd-dpo;cc-opd;cipt"
python cmd-dpo/scripts/paired_probe.py --source data/processed/cmdpo/chat_v2/defined_v9 --run-root runs/cmdpo/chat_v2/rtx4060/replay_v9/seed0
```

程序化对照的 8,400 条旅行、6,600 条零售和 3,000 条留出记录通过复核。重新计算了软分、门控、约束严重度、提示与来源、SFT 目标和精确的 token Levenshtein 距离。旅行和零售平均编辑距离分别为 218.66 和 12.38，论文为 34 和 29。分词器不同，且程序化旅行负例含整城删除，平均绝对长度差达到 179.53 token。该组只能单列为程序化对照。

## CC-OPD

对照 [论文](https://arxiv.org/abs/2609.27421) 第 4.1 节、算法 1、附录 A 和表 4、5。教师全上下文和留一上下文共用同一条生成结果。仅缓存同一条指令在相同约束位置的分词。CC-OPD 继续使用独立训练并冻结的 GRPO-IR 教师，外部 API 无法代替对学生生成 token 的逐位置教师打分。

| 方法 | 训练信号 | 4060 实测 |
|---|---|---|
| CC-OPD 与 vanilla OPD | 采样 token 的 PPO，前者加入约束奖励 | 各 1 步，梯度范数 8.536 和 0.1368 |
| self-CC-OPD | 冻结初始模型，保留约束奖励，独立目录 | 1 步，梯度范数 8.141 |
| GRPO-CR | 通过约束数除以约束总数，IR 用全通过指示值 | 4 步中 3 步有非零梯度 |
| Teacher-TopK RKL 与 SRKL | 教师 top-32 上分别重归一化，直接优化分布损失 | 各 1 步，梯度范数 0.07451 和 0.06024 |

SRKL 采用 [DistiLLM 第 3 节](https://arxiv.org/pdf/2402.03898) 的混合方向，KL(q || 0.9p + 0.1q)，p 为冻结教师，q 为学生，混合项保留学生梯度。两个直接损失均不经过 PPO。扩展计划将两种 TopK 和自蒸馏设为与 CC 相同的 1,500 步，便于等预算对照。常规 OPD 保存 3,000 步并续训至 6,000 步。未覆盖全部论文基线，例如 ExOPD、EOPD、RTT-GRPO 和三种 OPD 数据增强。

4060 用 8 步规则型 IR 教师和每条提示 2 条生成。六组各评测同一组 4 个内部留出请求，每次最多 96 token。六组均为整题 0/4，单约束 1/23。正式教师需要 DeepSeek 处理自由文本约束。离线可用性核验不等于付费判定准确率。

`--full-hir` 单独输出到 full_hir_v9，所有 16,968 条均进入长度筛选，6 条超出 2,048 token，16,962 条保留。此模式只做外部评测，内部的 32 条不再当作测试集。对全部 122,992 次留一构造进行了检查。按 NFKC、大小写和空白规范化后，七个基准与基础请求及完整指令均没有完全重复，不排除语义近似。

## 上机顺序与预算

先在 CPU 端确认配对清单、域占比、哈希和逐行配对，再上机测最短路径。下方命令只生成计划，缺少正式 CM 数据时也可查看命令及成本。指定 `--preflight-only` 才核验服务器、数据和依赖，正式执行另需显式 `--execute`。在仓库 CIPT 目录运行。

```bash
python scripts/run_reproduction.py --lines cmdpo ccopd --rtmed-data data/processed/cmdpo/rtmed_paired_v2 --paired-editors --full-hir --cc-controls --seeds 0 1 2 --plan runs/cm_cc_plan.json
```

扩展三种子共 589 个任务，仅 CC 训练即 38,400,000 条轨迹，尚未计算留一教师前向、外部评测与 API 请求。去掉 `--cc-controls` 后为 23,808,000 条。单独核验 CC 时可用 `--lines ccopd --full-hir --seeds 0 --preflight-only`，不依赖 CM 的配对清单。先测 A800 的峰值、平均生成长度、每步耗时、API 成本和断点恢复，再决定是否扩展。此轮未使用服务器或触发正式训练。
