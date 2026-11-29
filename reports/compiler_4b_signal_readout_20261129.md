# ②4B解析器功能/约束奖励分离：零更新训练信号普查

`compiler-4b-v5-unit-temperature-train-signal-probe-20261129-v1` 于2026-11-29 16:33:09 CST完整结束，退出码0，模型阶段372.47秒。96个请求各采样4条，384条输出全部F=1、C=1；组内F/C方差、merged/separate优势及非共线计数全部为0。`suggest_full_factorial_grpo=false`。本轮只能说明当前三轮SFT的4B初始化在这份train面板及固定采样设置下没有区分两种优势计算的信号，不能作为分离方法无效、测试集泛化已通过或训练收益的证据。

## 固定设置与完整结果

使用既有Qwen3-4B/v5 seed42三轮SFT适配器，与0.6B v3完全相同的96条train面板，即32个任务的E/I/N三联体。面板SHA为`7f4a9ddd66f0251873f3ca6316b09983a90412e02b8299a048e082facc8a3f59`，未依评测分数挑困难样本。训练数据、旧训练metadata、模型、adapter、tokenizer、代码及共同环境均登记哈希。

采样固定seed42打乱顺序，对第i个请求使用seed42+i；G=4、temperature=1、top_p=1、top_k=0、384新token上限、bf16/SDPA。显式覆盖模型默认参数；保存的最终生效配置通过核验，独立两步canary的采样scores与原始logits最大差均为0。canary不计入384条正式样本。全部参数冻结，没有优化器更新，没有保存新适配器；完成时服务器检查policy参数未变。

F为预测约束生成可执行且完成任务计划的功能指标，不使用gold；C为预测/gold约束type+params多重集核心F1，合法空对空为1。它们沿用已冻结解析器奖励定义，不包含新的防钻空子目标。C=1不能自动替代严格字段F1、证据片段、作用域或测试泛化结论。

| 变体 | 请求数 | 样本数 | F均值 | C均值 | F变化组 | C变化组 | 非共线组 |
|---|---:|---:|---:|---:|---:|---:|---:|
| E / explicit | 32 | 128 | 1.0 | 1.0 | 0 | 0 | 0 |
| I / implicit | 32 | 128 | 1.0 | 1.0 | 0 | 0 | 0 |
| N / none | 32 | 128 | 1.0 | 1.0 | 0 | 0 | 0 |
| 合计 | 96 | 384 | 1.0 | 1.0 | 0 | 0 | 0 |

96个请求内部的四条原文均完全相同，解析结构也完全相同；这不表示96个不同请求之间输出相同。非法解析0条，真正未出现EOS的长度截断0条。所有F/C组内方差为0，合并和分离标准化优势均为四维零向量，最优标量拟合残差0。训练更新数为0，因此没有训练前后比较。

## 冻结门槛与研究含义

训练前约定立即进入完整四臂GRPO的工程门槛为：F有变化的请求至少8个、C有变化至少8个、merged/separate优势非共线至少4个。非共线以最优标量拟合残差超过`1e-6 + 1e-4 × max|A_separate|`判定。本轮三项实测均0，门槛未通过；这不是统计显著性或功效结论，不修改门槛以解释结果。

不在该full-SFT初始化和相同面板上立即追加原样完整四臂或扩seed。按照原协议，可下一步登记有真实来源的较早SFT checkpoint，或在同数据上重新进行固定一轮SFT，再重新检查训练信号；不得任意扰动权重伪装历史checkpoint，也不得依测试结果选择训练样本。此处是后续实验建议，不代表新训练已启动。固定三个创新点保持不变，①③既有证据不受这项信号诊断替代。

结果仅适用于当前模型、三轮SFT权重、96条train输入、每题4次和当前seed/采样配置。它不能证明整个训练分布永无变化，更不能推出方法在较早初始化、更困难但独立定义的训练条件或测试集上无效。本轮从未测量训练收益或测试泛化；高训练奖励本身不作为③数据语义审核或真实业务泛化的替代证据。

## 完整性、回放与成本

主任务已完整取回12个文件；本次本地重新逐文件核SHA，共3,228,142字节，与`download_manifest.json`一致。归档137份冻结源文件逐项核SHA，当前本地源与归档亦完全一致。以这些相同源执行CPU回放，重新解析384条原文、重算F/C、种子和draw顺序、EOS截断标记、96组优势及汇总，结果与保存的`summary.json`所有字段完全一致；面板仍为冻结v5 train精确子集，最终采样配置也通过校验。

服务器`completion.json`状态为`complete_replay_verified`，updates=0、policy_unchanged=true；rollouts/groups/summary三份文件哈希再次核同。policy未变是服务器运行时参数检查的证据，本次CPU回放没有重新加载GPU模型。回放过程中明确禁用CUDA，没有远端调用、GPU操作或冻结产物修改。

记录模型阶段372.473558秒，峰值CUDA分配8,870,902,784字节。正式384条样本记录输入token合计280,060、输出token合计27,704；该输入总数按每条rollout计数，不能等同物理前向次数，亦不含独立canary。外层锁于16:33:09.799586 CST释放，重新获取检查通过，结束时GPU为1MiB且无计算进程；这是完成时快照，不表示当前服务器仍空闲。

产物位于`outputs/compiler_4b_signal_probe_20261129_v1/`：`download_manifest.json`以及`downloaded/results/`下的registration、registered_sources.zip、panel、effective_generation、sampling_scores_canary、rollouts、groups、summary、completion；`downloaded/lock_record.json`保存完成时间和锁释放证据。summary SHA为`f3fa5da13814dd14fb3edd086d8fa55162defbda36c02ff5527598187632a69d`，completion SHA为`196580856a617d72a97b081ac7300dd751b5a006d1e7ae33d56369d218ad076c`。
