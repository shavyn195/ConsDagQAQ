# 本机解析器v2采样配置与信号审计

2026-11-29只读检查compiler_reward_separation_20261129_v2，未操作训练进程、远端服务或冻结源码。结论：当前transformers4.57.1把训练GenerationConfig内显式设置的temperature=1、top_p=1替换成模型默认0.6、0.95，top_k保持0。实际采样不符合协议。本轮输出可作为故障诊断保留，不能作为承诺的未截断GRPO四臂有效证据。

## 证据与最小修复

compiler_reward_train.py显式构造GenerationConfig(do_sample=True,temperature=1.,top_p=1.,top_k=0)，但调用model.generate时只传generation_config。Qwen3-0.6B的generation_config.json标记transformers_version4.51.0、temperature0.6、top_p0.95、top_k20。

安装库transformers/generation/utils.py第1704行起的_prepare_generation_config注明优先级为kwargs > 非全局默认的generation_config字段 > 模型默认。第1761行在模型配置版本不低于4.50且use_model_defaults未设置时，将恰等于全局默认的字段替换成模型默认。temperature1及top_p1满足此条件；top_k0不同于全局默认50，因此不替换。

已在CPU直接调用安装库同一解析路径，不加载模型权重、不访问GPU，复现effective temperature0.6/top_p0.95/top_k0，并复现stderr中的同一句警告。两种最小修复都通过有效参数核验：generate显式kwargs传temperature=1.,top_p=1.,top_k=0，或use_model_defaults=False。推荐未来新版本显式传最终kwargs，并在正式采样前保存和断言解析后的有效参数；不要只核构造时对象。跨transformers版本也需独立执行此检查。

由于token_logps计算未温度缩放且无top-p归一化，实际采样分布与旧策略概率计算不同。旧策略“首次ratio=1”检查只证明两次teacher-forcing相同，并不能排除该采样分布错误。贪心评测的do_sample=False通过最终kwargs覆盖，温度/top-p被忽略的另一条warning本身不改变贪心；它不能用来解释掉训练配置被替换。

CPU复现：outputs/compiler_sampling_audit_20261129_v1/generation_resolution.json，记录Python3.10.19、transformers4.57.1及安装源码/模型配置SHA。可迁移复查脚本scripts/research_followup/diagnose_generation_defaults_cpu.py仅做配置解析，不加载模型。

## 已保存训练信号

12:56:47 CST快照：第一臂merged_plain完成24更新/384rollout；96组各4样本。F在所有组都为1且无组内变化；仅1个隐式组的C变化，其余95组四条raw逐字相同。E32组和N32组全部reward1；I中29/32组全部reward1。0截断、0非法输出。

唯一变化组train-00651-I：F=[1,1,1,1]，C=[1,0,0,0]，平均奖励=[1,.5,.5,.5]。记录与哈希见signal_snapshot.json。此处稀疏信号是在实际temperature0.6、top_p0.95条件下观察到；不能推断预定temperature1、top_p1下同样稀疏，也不能据此否定奖励分离方向或证明数据本身错误。

同快照SFT216条评测，第一训练臂31条评测。后续日志可能增加，该文件是带时间与字节SHA的快照，不冒称整项完成。首臂reference不变与24步完成检查通过，但不能抵消采样协议偏差。

## 建议处置

由主线程按当前进程证据停止并保留v2，不修改其注册和历史数据；新环境统一后，以新目录、新注册运行修复的采样路径，固定原数据/权重/奖励/预算及停止门槛。先验证有效采样配置，再做真实模型训练预检。服务器安装版本也应执行同样CPU配置检查，才能判断其既有实验是否受同一问题影响。
