# 组件标准化的第二种子复查

2026-11-27，启动前冻结。唯一投稿目标 CCF-B；此轮为开发期机制判决，不是最终独立测试。

## 问题与已知结果

服务器上组件标准化 seed42 和原标量信用 seed43 已分别于北京时间 03:35:36、04:17:57 完成。09:30 实查 GPU 空闲且没有训练 worker。原始结果正在完整回收和逐项重放。

组件 seed42 原始输出的 E/I faithful：SFT 29/48、sequence 32/48、counterfactual 24/48、shifted 30/48。资源30题为12/14/13/13；非资源18题为17/18/11/17。当前支持的是复查标准化配方，而不是宣称局部信用有效。此前原标量 seed42 的局部信用也有无关任务多改现象。本轮需将组件标准化与同种子的标量三臂比较，判断标准化收益是否稳定，并复查位置效应。

## 冻结矩阵

| 臂 | 配方 | 用途 |
|---|---|---|
| contract_sft | 同一冻结初始适配器，确定性评测 | 核对起点与评测一致 |
| sequence | 各约束与faithful分别标准化，整段广播 | 继承的标准化配方 |
| counterfactual | 相同标准化，预算/时限反事实位置 | 判断准确位置的增量 |
| shifted | 相同标准化，位置错位 | 信用位置负对照 |

相对组件 seed42，唯一计算配置变化为 seed 42→43；experiment/hypothesis/scope 仅更新说明。96训练题、G4、8题每批、每批2次更新；三臂各24更新及384rollouts，四臂共288次评测。Qwen3-4B bf16、LR1e-5、beta .04、clip .2、最大输出384 token，数据、起始适配器、辅助输入与检查器不变。沿用同一72条已查看开发面板，不能称盲测。原标准化规则、neutral whitening fallback和部署helpers保持原样。

## 判决与预算

主指标为48 E/I faithful，同时报safe、合法完成率、资源30/非资源18、24 N保留和五类约束失败。标准化效果比较同seed的component sequence与scalar sequence；位置增量必须同时优于同配方sequence和shifted。两个种子分别列出，不以总平均掩盖分歧，不把48题当48个独立基础任务。成对任务结果和探索性区间均保留；不做最佳checkpoint选择。

预计45–55分钟、约0.9 GPU小时；沿用主动运行上限2小时和逐样本日志。约33个产物、3个LoRA checkpoint，预计小于1GB。通过既有GPU锁启动，不抢占健康作业。部署前核对配置差异、路径/数据/初始适配器SHA、11个CPU检查与真实Qwen/LoRA梯度/冻结reference预检。启动后确认worker、日志递增和GPU占用。完成后回收校验文件SHA，逐项重放288评测和1152rollout，核同首批采样、优势标准化、位置与reference不变。

配置：`configs/contribution2_component_credit_seed43_20261127.json`。管理器：`scripts/research_followup/contribution2_manage_component_seed43.py`。远端：`/root/consdag_audits/contract-sft-component-credit-GRPO-seed43-20261127-v1`；本地：`outputs/contribution2_component_credit_seed43_20261127_v1`。

本轮继承GDPO思想，不是官方GDPO或AnchorCredit复现，不据此冒称首次提出标准化或局部信用。若重复仍不支持位置增量，保留负结果，并用约束条件下行为保持与简单全局KL对照验证已观察到的多改问题。
