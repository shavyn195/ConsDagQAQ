# 保持实验审计器已就绪，实际结果重放待完成

2026-11-27。已新增独立审计器 `scripts/research_followup/contribution2_audit_preservation.py`。未修改训练helper、其他代理文件或原始实验数据；保留失败v1。当前v2尚无本地完成产物，**没有生成或宣称已通过的preservation结果审计**。

实际结果及receipt回收后执行：

```powershell
& 'D:/Programe_Env/anaconda3/python.exe' -X utf8 scripts/research_followup/contribution2_audit_preservation.py --tokenizer outputs/contribution2_resource_credit_20261127_v2/tokenizer
```

默认读取 `outputs/contribution2_preservation_20261127_v2/results`，历史基线为 `outputs/contribution2_component_credit_20261127_v1/results`；支持 `--results`、`--baseline-results`、`--config-archive`。完整通过后才写v2的 `readout_audit.json`。

已实现检查：

- 完成标志、结果文件全集与receipt、配置/部署源码归档、相关本地执行源码、模型与初始adapter/数据/缓存证据、checkpoint哈希、冻结reference日志与部署真实梯度smoke记录。
- 216次逐例评测；global_kl、conditional_kl各384rollouts与24更新。按原始解析器重算执行、奖励、组优势、分量优势、batch whitening、token信用位置与训练计数，不把新臂名误当成信用模式；两臂都使用counterfactual公式。
- 从规划器实际收到的冻结compiler raw独立读取约束类型，核对每条 `preservation`、完整 `public_scope` 及预注册beta规则：global=.20；conditional有budget/deadline=.04，否则=.20，N也=.20。gold只用于报告分类一致性及原有评分。
- 历史基线五项证据哈希、全部冻结输入字段与共享源码哈希分别核对，允许合法新增的独立源码文件。两新臂首批的sample/draw/raw/prefix/completion/reward须与历史counterfactual一致；新SFT的raw、messages、plan、outcome须与旧SFT逐例一致。
- 同时报conditional对global，以及两新臂对旧counterfactual、sequence、shifted和SFT；保留48条E/I、资源30条、非资源18条、N24条及全72条的faithful/safe计数，计入非法计划的五类型失败，逐例状态转移和任务组bootstrap。N单独给计数/转移，不冒用排除N的bootstrap。

已经完成的本地校准：

| 检查 | 已观测结果 |
|---|---|
| 语法与CLI | 通过，无需本地torch |
| 新审计器重放已知正常的component seed42 | 33文件、288评测、1152rollouts全部通过 |
| 汇总/资源拆分/配对分析校准 | 与原已通过的component审计逐项一致；分母72/48/30/18/24 |
| 冻结公开契约与gold资源类别、类型集合 | 训练96/96、开发面板72/72一致；不外推自然语言识别能力 |
| 预期conditional强KL覆盖 | 训练68/96无资源需求（包括N），其余28/96=.04；每条G4意味着预期272/384条=.20、112/384条=.04；仍待真实日志核对 |
| 未完成结果拒绝测试 | 明确报“actual replay is pending”，未写v2的readout审计文件 |

校准入口为同一命令加 `--calibrate-baseline`，状态明确为 `baseline_calibration_verified_preservation_replay_pending`，实际preservation重放计数为0。归档preservation配置SHA为 `ab582b8930a379e86dd95d51e958fa3f272f46213471d93a5fb376f5678b7022`。

审计边界：可重算的奖励、优势、信用和公开条件已在已知正常数据上校准；真实preservation的完整分支仍须等待结果回收。训练日志未保存所有旧策略/reference逐token log-prob，本机也无torch，因此不会声称独立重演优化器更新或直接验证每个KL数值；这些通过归档源码、真实梯度smoke、日志有限性/初始ratio/reference保护及checkpoint证据核验。输出会保留此限制。
