# 复核器任务适配边界：审计读数

2026-11-28。完整回放审计状态为 `complete_replay_verified`；预注册协议见 `contribution2_reviewer_adaptation_protocol_20261127.md`，逐项证据见 `outputs/contribution2_reviewer_adaptation_20261127_v1/readout_audit.json`。

## 判决

**适配解释门槛通过，复核方案继续门槛失败。停止这一复核扩展。** 适配只是复用既有SFT权重，不是新机制；不能据此宣称复核优于直接编译。

## 结果

三种reviewer seed各覆盖450个上下文，其中29个触发上下文；共1137次物理调用、6750次策略决策和2次校准，零截断。触发子集上的whole与blind结果如下：

| reviewer seed | whole faithful/safe | blind faithful/safe | whole − blind faithful |
|---|---:|---:|---:|
| 42 | 17/29 | 25/29 | −8 |
| 43 | 3/29 | 3/29 | 0 |
| 44 | 18/29 | 21/29 | −3 |

whole-triggered未在任一seed达到“比blind至少多3例”的门槛；seed42和44的safe也低于blind。三种seed的全450上下文faithful分别为421、407、422，均高于未复核基线404，但这不能补偿触发子集继续门槛失败。预注册的适配解释检查全部通过，只说明任务适配能解释一部分先前复核损害。全部策略、seed和N条件已保留；不得只报全体均值。

该面板源自历史曝光的合成案例，并对公开无效样本过采样；不能估计自然错误率，也不是独立确认。物理调用耗时约7226秒，细分成本见审计JSON。

## 后续

按协议停止此分支，不继续扫review提示、字段规则、模型尺寸或种子。若要重启，需先提出不同、可证伪的问题及未曝光验证材料；不能仅因适配解释通过而续跑。
