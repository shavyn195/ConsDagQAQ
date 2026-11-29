# ①已有三seed结果完整重算

2026-11-29使用保存的v6 Qwen3-4B输出，重新执行原解析评分器及v6执行评分器。三个seed42/43/44，各五个切分，共15份预测文件、15,300条输出，全部指标逐字段与原metrics完全相同，0差异。CPU耗时92.343秒，没有重新生成文本或训练模型。

| 切分 | 三seed合计记录数 | strict/core/state/record/evidence及分桶评分 | 执行/faithful/原bootstrap区间 |
|---|---:|---|---|
| dev | 2,700 | 全部一致 | 全部一致 |
| 模板留出 | 3,150 | 全部一致 | 全部一致 |
| 工具留出 | 3,150 | 全部一致 | 全部一致 |
| 结构留出 | 3,150 | 全部一致 | 全部一致 |
| 组合留出 | 3,150 | 全部一致 | 全部一致 |

重算前核对27份回收文件SHA、所有评测数据SHA、逐题ID唯一覆盖，以及run_e1.py、eval_exec.py、eval_exec_v6.py、trust_env.py与原provenance中的SHA。复用原逐组bootstrap及舍入方式，比较全部评分字段，排除无法由文本回放重现的GPU推理耗时eval_seconds。

此结果补上2026-11-26恢复报告“当轮未重新执行完整评分器”的范围缺口。它证明保存的文本、冻结数据和原评分实现能复算出旧成绩，不是独立重新实现全部评分语义，也不是重新采样模型。③已有独立执行实现核验提供另一层语义证据；自然表达和人工语义核查缺口仍然保留。

产物：outputs/contribution1_reuse_replay_20261129_v1/audit.json及15份seed/split明细；状态complete_replay_verified。原恢复包、原metrics和v6数据均未改动。①旧主表继续复用，新cap-binding局部失败不替换这组成绩。
