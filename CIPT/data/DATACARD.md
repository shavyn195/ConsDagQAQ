# 数据卡（CIPT/data/DATACARD.md）

> 所有数据集的来源、校验和、格式核对、划分与许可。校验脚本：`bash data/verify_data.sh`。
> 整理日期：2026-12-21；下列数字均为当日实测（行数用 `wc -l`/`Measure-Object`，哈希用 sha256，HIR 统计用 `ccopd.hir.hir_stats`）。

## 1. HIR-16K（CC-OPD 训练语料）

| 项 | 内容 |
|---|---|
| 文件 | `data/raw/cc_opd/hir/HIR_trainv1.jsonl`（50.7 MB） |
| 来源 | CC-OPD 官方仓库 `github.com/zhengyanzhao1997/cc-opd`，commit `f23636a5c4a0827fd6bfefb487864030208b11a1`（本地快照 `third_party/cc_opd_upstream`） |
| sha256 | `465a01c19dc29e2c8d1cf183ccf3135872f7ec94ef10b20b7eb35603164c183b` |
| 格式 | 每行 `{id, prompt, criteria, ground_truth, source}`；训练时渲染为 `prompt + "\n\nConstraints:\n- c1\n- c2…"`（与官方 `training/scripts/prepare_hir16k.py::render_instruction` 一致） |
| 实测规模 | 16,968 行；约束数 5–17，均值 7.25 |
| 与论文对照 | 论文 §5.1：16,968 条、|C| 5–17、均值 7.25、中位数 7 → 行数/范围/均值一致；三类验证器 ifeval_like 6,998、constraint_table 3,608、llm_checker 6,362，与论文逐项一致 |
| 划分 / 泄漏 | 全部用于训练，不切分。论文称 HIR 与七个评测集的 prompt 无精确匹配；本实现未再单独核验 |
| 许可 | 随官方仓库发布，许可见 `third_party/cc_opd/LICENSE` |

## 2. TravelPlanner（CM-DPO 的 benchmark）

| 项 | 内容 |
|---|---|
| 文件 | `data/raw/travelplanner_local/`：`train.csv`、`validation.csv`、`train_ref_info.jsonl`、`validation_ref_info.jsonl`；官方完整数据库快照 `third_party/TravelPlannerLeaderboard_snapshot/`（293.5 MB） |
| 来源 | HF Space `osunlp/TravelPlannerLeaderboard`，revision `330485fd2bcaf0385ba961428f8a8f9272ef4418`（记录于快照内 `repository_info.json`） |
| sha256 | `train.csv` `2c02c4a31bf08599ea84013565a05d9a1a0a1b0c7613ded0ca932fb964780da1`；`validation.csv` `0e54b26b13c0b6d50e8683765e930bffca949488c44634e530da899914d40e80`；`train_ref_info.jsonl` `f9eff8c9e3056c726c4bc46b8183a51efdf63760755b0183fa36f1c9f14b6e83`；`validation_ref_info.jsonl` `0555348b457226a7cff866a7ec1962b60105fd90bb9e5c030b9e9ec3f2aff1d0` |
| 数据库快照 sha256 | `clean_Flights_2022.csv` `8dafdb0e3f8b79ce599a1e612a772865295bc226b46e5fb278368f7255b11cee`；`clean_restaurant_2022.csv` `a38ef00a3398b1ef78306a9b1851c491723d27899c6a1d4a3d6fe042929c0f26`；`clean_accommodations_2022.csv` `7e70cc8cb573e824267be47153a3cf7934c839f01c955fb523d18be405921d86`；`attractions.csv` `8007fa851ba5b3adb205fbd298169c95116b297cef7ccd21dbea26ecce2605d8`；`distance.csv` `44726ca74a335fd2d4824fc748f8832813550bfead37376fd51d6521a93a8b3b`；`citySet_with_states.txt` `a3d18b5c692857cd561cbb4ad8d221ac3eb6c47af7c787a3489e3ffa184ca4d6`（与 `repository_info.json` 的 anchor_sha256 一致） |
| 实测规模 | 训练集 45 题、验证集 180 题（ref_info 行数与之一致） |
| 与论文对照 | CM-DPO 论文 App.15.1：只用 validation split 的 180 题评测 → 验证集规模一致。论文未说明其 `<plan>` schema 输出如何映射到官方评测格式，本阶段未实现官方评测适配器（deviation_log A13） |
| 划分 / 泄漏 | 沿用官方 train / validation / test 划分；数据库按 split 独立存放，不再共用同一路径（此前曾因按 split 重建库互相覆盖导致误判，见 `docs/archive/DATA_EVAL_AUDIT_20261221.md`） |
| 许可 | 学术基准，许可以原仓库为准 |

## 3. IFEval 官方代码（CC-OPD 的规则验证器）

| 项 | 内容 |
|---|---|
| 文件 | `third_party/IFEval/instruction_following_eval/`（来源记录见 `third_party/IFEval/source_manifest.json`） |
| 来源 | Google Research `instruction_following_eval`（Apache-2.0），经 CC-OPD 官方仓库转存 |
| 用途 | HIR 中 ifeval_like 行的规则验证（GRPO-IR teacher 训练）与 IFEval 评测；依赖 `langdetect`、`nltk`、`immutabledict`（已写入 `env/requirements.lock.txt`） |

## 4. 程序化生成的数据（无需下载）

| 数据 | 生成方式 | 可复现性 | 统计 |
|---|---|---|---|
| DCCG 合成数据（CM-DPO） | `python cmd-dpo/scripts/prepare_data.py --device-config hardware/<设备>/device.yaml --seed 0` | 固定种子；KB 价格分布按论文 App.11 | `data/processed/cmdpo/stats.json`：实例数、接受率、按破坏类型计数 |
| CIPT 工作流配对 | `python cipt/scripts/run_cipt.py --device-config … --stage prepare --seed 0` | 固定种子 | `data/processed/cipt/stats.json`：保留数、丢弃原因、丢弃率、必要性反转数 |

两者的 held-out 评测集按 1:4 从同一随机序列中留出（每 5 个实例留 1 个），训练只使用其余实例。

## 5. 抽查记录

本节只记录实际做过的检查，没有做过的检查不写结论。

| 数据集 | 实际检查方式 | 结果 |
|---|---|---|
| HIR-16K | 单元测试 `cc-opd/tests/test_ccopd.py::test_hir_rows_roundtrip`：读取前 200 行，对前 50 行的每条约束做留一删除，检查被删约束不再出现、其余约束保留 | 通过 |
| HIR-16K | `hir_stats` 全量统计（16,968 行） | 与论文逐项一致（见第 1 节） |
| HIR-16K | 人工逐条阅读样本 | **未做**。GPU 阶段回填前需人工抽查 ≥10 条 |
| TravelPlanner | 行数与 sha256 实测 | train 45 / validation 180 |
| TravelPlanner | 人工抽查样本格式、与论文格式逐条比对 | **未做**（本阶段未使用该数据训练） |
| DCCG 合成 | 单元测试 `test_verifier_positive_cases`（≥20 个可行计划）、`test_verifier_negative_cases`（≥20 个违反计划）、`test_pairs_follow_algorithm1` | 通过 |
| CIPT 配对 | 单元测试 `test_pairs_satisfy_strict_reversal`：30 条样本逐条验证 Eq.4 四条件与单约束干预 | 通过 |

- token 长度分布：未做全量统计。已知 demo 小世界下一条样本约 1.7k–2.5k tokens，因此 `hardware/rtx4060/device.yaml` 把 `max_len` 设为 2048；GPU 阶段由各入口脚本输出完整分布。
- 约束类型分布：HIR 三类占比见第 1 节；DCCG 的按破坏类型计数、CIPT 的按干预类型计数在生成后写入各自的 `stats.json`。

## 6. 重新下载

`bash data/verify_data.sh` 校验上述文件的存在性与 sha256；缺失时按输出提示重新下载（国内网络先 `export HF_ENDPOINT=https://hf-mirror.com`）。

## 7. 许可确认

HIR-16K 随 CC-OPD 官方仓库发布、TravelPlanner 为公开学术基准、IFEval 为 Apache-2.0，均可用于研究复现；再分发时遵循各自原始许可。
