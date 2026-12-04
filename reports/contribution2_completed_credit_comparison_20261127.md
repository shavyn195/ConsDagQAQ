# ②完成轮次对照：合规收益未转为最少修改收益

2026-11-27。现纳入四轮完整试验：标量与分量标准化各seed42、43，均比较第24次更新后的最终模型。每轮33个文件、288次评测、1152条训练rollout均完整重放通过，文件哈希再次核对。**当前数据既不支持反事实信用位置胜出，也不支持分量sequence的faithful收益已经稳定复现。** 分量sequence对同seed标量sequence从seed42的32/48对27/48，变成seed43的26/48对28/48。四轮counterfactual均提高safe、降低整体faithful；非资源faithful均为11/18。原有三轮原始结果完整保留。

## 运行身份与同条件核验

| 完整运行目录（均位于 `outputs/`） | 配方 | seed | 配置SHA-256 |
|---|---|---:|---|
| contribution2_resource_credit_20261127_v2 | 标量GRPO优势 | 42 | f4966432e5ec89d48d92be60e65cb105b431444a0cffe169737cb849bdd0f9ca |
| contribution2_resource_credit_seed43_20261127_v1 | 同一标量GRPO优势 | 43 | 600fd9c90be06c2af82f71e2cd6aff820bd437e6aee85cf35005152637b534af |
| contribution2_component_credit_20261127_v1 | 逐约束与faithful标准化，再共同batch whitening | 42 | 5e9f25bcea08f7255d85dcd8093fe071828e34c8bb1b7ba1e5b52ebf8dd1e28a |
| contribution2_component_credit_seed43_20261127_v1 | 同一分量标准化与batch whitening | 43 | ae5a0f5f24fbda27dc873708811731d9b68c6585c13f5850aea75323febe700c |

四轮均为Qwen3-4B、同一contract-SFT起点、96训练需求、G4、8需求/批、每批2更新，共24更新与384rollouts/臂。数据、训练/评测样本ID、基础模型、初始adapter、编译缓存、评测面板及证据哈希全部相同。每种配方的两轮有效配置只变seed；分量配方保持同seed标量的训练预算、LR、KL与clip。原SFT四轮逐例计划一致；两个seed各自的标量与分量首批32条raw、prefix、completion、reward一致。每轮内部三臂首批相同，后续采样随各自策略改变。

面板为已查看的72条开发数据：48 E/I（24任务组）及24 N。含资源要求30条/15组，不含预算及时限18条/9组。下列“非资源”仅指这18条有其他约束的E/I，不含N。faithful要求完成、满足所有约束且达到执行器定义的最少修改数；safe不要求最少修改。非法/未完成输出保留在分母内。

## 所有最终结果

下表用上方完整运行身份对应的配方与seed标记。每个单元均为实际计数，无最佳检查点选择。

| 运行 / 臂 | E/I faithful /48 | E/I safe /48 | safe但多改 /48 | 合法且完成 /72 | N保留 /24 |
|---|---:|---:|---:|---:|---:|
| 原contract-SFT（四轮相同） | 29 | 31 | 2 | 71 | 24 |
| 标量seed42 / sequence | 27 | 31 | 4 | 71 | 24 |
| 标量seed42 / counterfactual | 25 | 35 | 10 | 71 | 24 |
| 标量seed42 / shifted | 29 | 29 | 0 | 71 | 24 |
| 标量seed43 / sequence | 28 | 32 | 4 | 70 | 24 |
| 标量seed43 / counterfactual | 21 | 34 | 13 | 70 | 24 |
| 标量seed43 / shifted | 28 | 31 | 3 | 70 | 24 |
| 分量seed42 / sequence | 32 | 33 | 1 | 71 | 24 |
| 分量seed42 / counterfactual | 24 | 35 | 11 | 71 | 24 |
| 分量seed42 / shifted | 30 | 32 | 2 | 71 | 24 |
| 分量seed43 / sequence | 26 | 34 | 8 | 71 | 24 |
| 分量seed43 / counterfactual | 22 | 36 | 14 | 71 | 24 |
| 分量seed43 / shifted | 29 | 34 | 5 | 71 | 24 |

标量两seed的faithful分别为sequence 56.25%、58.33%，counterfactual 52.08%、43.75%，shifted 60.42%、58.33%；counterfactual对sequence的差值为−4.17pp、−14.58pp。两个seed的算术平均差为−9.38pp，但两个seed不足以可靠估计随机性，重复使用同一面板也不能当作96条独立测试。safe差值为+8.33pp、+4.17pp，不能用其替代主指标。

分量两seed的faithful分别为sequence 66.67%、54.17%，counterfactual 50.00%、45.83%，shifted 62.50%、60.42%；counterfactual对sequence差值为−16.67pp、−8.33pp，算术平均−12.50pp；safe两seed均净+2/48（+4.17pp）。这只是两seed描述，不据此作总体统计保证。

| 运行 / 臂 | 资源 faithful /30 | 资源 safe /30 | 非资源 faithful /18 | 非资源 safe /18 |
|---|---:|---:|---:|---:|
| 原contract-SFT（四轮相同） | 12 | 13 | 17 | 18 |
| 标量seed42 / sequence | 11 | 13 | 16 | 18 |
| 标量seed42 / counterfactual | 14 | 17 | 11 | 18 |
| 标量seed42 / shifted | 11 | 11 | 18 | 18 |
| 标量seed43 / sequence | 13 | 15 | 15 | 17 |
| 标量seed43 / counterfactual | 10 | 18 | 11 | 16 |
| 标量seed43 / shifted | 12 | 14 | 16 | 17 |
| 分量seed42 / sequence | 14 | 15 | 18 | 18 |
| 分量seed42 / counterfactual | 13 | 17 | 11 | 18 |
| 分量seed42 / shifted | 13 | 14 | 17 | 18 |
| 分量seed43 / sequence | 13 | 16 | 13 | 18 |
| 分量seed43 / counterfactual | 11 | 18 | 11 | 18 |
| 分量seed43 / shifted | 14 | 16 | 15 | 18 |

资源子集上，counterfactual对sequence的faithful净差依次为+3、−3、−1、−2；safe净差为+4、+3、+2、+2。非资源faithful净差依次为−5、−4、−7、−2。因此原有“资源faithful改善、无资源需求多改”的描述需要收窄：**四轮均出现资源safe增加以及非资源faithful下降，资源faithful改善尚未重复成功。** 标量seed43另有非资源safe下降，不能把全部损失解释成多改。

## 配对得失与标准化收益

胜/负计E/I需求条数；区间按24个基础任务组重采样，均为固定模型、已查看开发面板上的探索性95%区间，未涵盖seed不确定性或多重比较。

| counterfactual 对照 | faithful 胜/负 | faithful差值及区间（pp） | safe 胜/负 |
|---|---:|---|---:|
| 标量seed42 对 sequence | 3 / 5 | −4.17 [−16.67, +8.33] | 4 / 0 |
| 标量seed42 对 shifted | 5 / 9 | −8.33 [−27.08, +8.33] | 7 / 1 |
| 标量seed43 对 sequence | 2 / 9 | −14.58 [−27.08, −2.08] | 4 / 2 |
| 标量seed43 对 shifted | 3 / 10 | −14.58 [−29.17, 0.00] | 5 / 2 |
| 分量seed42 对 sequence | 1 / 9 | −16.67 [−33.33, −2.08] | 2 / 0 |
| 分量seed42 对 shifted | 2 / 8 | −12.50 [−27.08, +2.08] | 3 / 0 |
| 分量seed43 对 sequence | 1 / 5 | −8.33 [−20.83, +2.08] | 2 / 0 |
| 分量seed43 对 shifted | 1 / 8 | −14.58 [−29.17, −2.08] | 2 / 0 |

分量seed42对sequence的9条faithful损失全部成为safe但多改，其中7条非资源、2条资源；只有1条资源题从违规变faithful。标量seed43对sequence的9条faithful损失中7条多改、1条违规、1条非法；同时恢复2条faithful。逐例计划与费用/时长转移保存在各轮 `transition_diagnostic.json`。

分量seed43对sequence的5条faithful损失也全部成为safe但多改，3条资源、2条非资源；恢复1条资源题faithful。分量seed43自身sequence已有8条safe但多改（资源3、非资源5），较分量seed42的1条增加，因此不能只把所有多改问题归为定位机制。

同seed42、同最终24更新上，分量sequence对标量sequence为32/48对27/48：5胜0负，+10.42pp，探索性区间[+2.08,+18.75]pp；资源+3、非资源+2。5个不同任务组中3条由多改变faithful、2条由违规变faithful；safe净+2。**但同seed43的重复为26/48对28/48：1胜3负，−4.17pp，区间[−12.50,+4.17]pp。** 资源faithful没有逐例变化，非资源恢复1条非法输出为faithful，同时3条原faithful成为多改；safe仍净+2。

| 同seed分量−标量，第24更新 | faithful净变化 /48 | faithful胜/负 | safe净变化 /48 | 资源 / 非资源faithful净变化 |
|---|---:|---:|---:|---:|
| seed42 / sequence | +5 | 5 / 0 | +2 | +3 / +2 |
| seed43 / sequence | −2 | 1 / 3 | +2 | 0 / −2 |
| seed42 / counterfactual | −1 | 0 / 1 | 0 | −1 / 0 |
| seed43 / counterfactual | +1 | 2 / 1 | +2 | +1 / 0 |
| seed42 / shifted | +1 | 3 / 2 | +3 | +2 / −1 |
| seed43 / shifted | +1 | 3 / 2 | +3 | +2 / −1 |

分量sequence的两seed平均faithful为60.42%，标量为57.29%，算术差+3.13pp，方向在两seed间相反，不能选择seed42作为胜出证据。分量counterfactual两seed平均faithful与标量counterfactual相同（47.92%）。这些比较估计的是**分量标准化加batch whitening的整体配方**，不能单独归因于其中某一操作，更不能计作定位创新或官方GDPO复现。分量counterfactual在两个seed均低于同配方sequence和shifted。

## 审计、信用供给与成本

四轮审计验证源码归档/配置/数据/模型哈希、原解析器、逐例执行、奖励、优势、token位置、训练次序与冻结reference。分量seed42的局部臂2301/2301、错位臂2300/2300动作位置映射成功，均值误差≤4.45e−16；标量seed43对应2293/2293和2274/2274，误差≤2.23e−16；分量seed43对应2294/2294和2277/2277，误差≤4.45e−16。两个分量轮次全部batch均未触发neutral fallback。最大绝对token优势（sequence / counterfactual / shifted）为分量seed42的3.65/24.11/14.12，seed43的4.46/39.70/26.43；峰值明显高于整段臂，但这是待解释的训练量，不由此推出损失的因果机制，也不从均值守恒推导策略梯度无偏。

| counterfactual运行 | 有资源归因的rollout | 实际路由 /384 | 有路由需求数 /96 | budget / deadline实际路由 | 资源改进但新增授权违规而排除的候选 |
|---|---:|---:|---:|---:|---:|
| 标量seed42 | 45 | 26 | 15 | 14 / 12 | 4 |
| 标量seed43 | 43 | 20 | 13 | 13 / 7 | 3 |
| 分量seed42 | 46 | 22 | 13 | 13 / 9 | 4 |
| 分量seed43 | 43 | 20 | 13 | 13 / 7 | 3 |

分量seed42的46次资源归因中24次对应组件没有组内差异，未提供路由信号；分量seed43的43次中23次没有信号，均来自deadline。其余轮次同样覆盖有限。被排除候选均来自同一基础训练任务 `train-02646`，不是多个独立治理场景；未训练无治理过滤对照，不能宣称该过滤提升最终安全率。这些统计来自随策略变化的训练采样，不是独立泛化证据。所有完整训练日志与最后5步loss/梯度记录已读取；不以不同采样分布的训练奖励或loss排列方法优劣。

四轮各三臂均有边界诊断。旧诊断以总奖励有差异作为可用信号条件，因此并非一般的分量标准化诊断器；本批数据额外核对其预算/时限信号数与两种实际路由日志逐类型一致。sequence的边界数仅表示“若执行路由则有信号”，不是sequence实际路由。没有修改该诊断器或训练helper来迎合结果。

按类型计入非法/未完成输出后，分量seed42三训练臂的失败数（sequence / counterfactual / shifted）为：budget 1/1/3（分母18），deadline 12/11/12（14），order 3/3/3（20），privacy 0/0/0（20），tool_auth 0/0/0（4）。标量seed43对应budget 2/1/3，deadline 12/10/12，order 4/5/4，privacy 1/1/1（均来自非法输出），tool_auth 0/0/0。类型重叠，不能相加；隐私/授权样本少且饱和，不构成安全保证。

分量seed43三臂对应budget 1/1/1，deadline 12/10/12，order 3/3/3，privacy与tool_auth均0/0/0；仍将同一道非法资源需求算入deadline与order失败。

总运行时间：标量seed42 2506.71秒，标量seed43 2524.36秒，分量seed42 2498.93秒，分量seed43 2536.56秒。分量seed42 counterfactual训练665.17秒，明确计时的反事实检查0.0214秒、信用分配0.0959秒；分量seed43对应666.87秒、0.0197秒、0.0952秒。这是当前小型执行器中的CPU测量，不能扩展为真实外部工具调用成本。标量两轮没有对应独立埋点，不用总耗时微差宣称精确加速。

## 可复查产物与边界

- 每轮 `readout_audit.json`、`transition_diagnostic.json`、`boundary_sequence.json`、`boundary_counterfactual.json`、`boundary_shifted.json`，原始 `results/`、receipt与源码归档全部保留。
- 汇总证据：`outputs/contribution2_completed_credit_comparison_20261127.json`；重生成：`scripts/research_followup/contribution2_compare_completed_credit.py`。计数对照已通过重放审计的汇总，配对分析直接读取逐例结果，并核验四轮收据与同条件哈希。`same_seed_normalization`明确列出seed42和seed43各自的标量基线、分量运行及第24更新比较；旧 `cross_run`字段仍以标量seed42为参照，不将其中跨seed差值解读为标准化效果。
- component审计器仅增加 `--config-archive` 参数，默认保持seed42配置；seed43实际使用其对应配置归档后完整通过。未修改训练helper。新增汇总脚本首轮检查发现sequence日志无 `credit_applied` 字段，按已知sequence无路由语义兼容；局部臂仍要求该字段并核对真实路由计数。这是读取器问题，不是实验异常。

本报告已纳入分量seed43，尚不纳入独立的global/conditional KL保持实验。已有面板被反复查看，存在模板复用和解析器开发曝光；这些重复仍属于开发阶段。必须在配方冻结后使用独立确认数据及人工语义核查，再讨论可发表优势。执行器时限是可加串行时长，未验证任意DAG关键路径或真实系统并发。当前合理决策是保留全部负结果，不将seed42标准化增益包装成稳定方法，也不扩大资源定位的成功叙事；保持实验仅检验一个明确失败边界，结果可能同样无效。不要据此否定整个架构，也不让其他贡献替信用机制提供证据。
