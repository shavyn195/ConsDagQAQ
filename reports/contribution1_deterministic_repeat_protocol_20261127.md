# 先建立可重复训练执行基线

2026-11-27，启动前冻结。上一轮order×RNG诊断在首个校准训练中触发逐位权重不相等而停止：相同seed43、相同96目标/24步骤，第一步loss相等但grad_norm差−0.00019571185，24步后最大权重差0.004865623、最大step loss差0.007392710。该失败保留在outputs/contribution1_order_rng_20261127_v1；未产生任何交叉cell或新推理结果。

这符合数值非确定性的现象，但不能定位具体算子、不能解释此前所有seed差异，亦不能把原始模型评测结果宣布作废。原运行默认允许多种SDPA后端且deterministic_algorithms=False；adapter_config仅target_modules集合的序列化顺序不同，不是已证实的训练差异来源。

本实验使用相同训练目标、公开输入、96样本/24步骤、seed43及共同初始checkpoint，raw和contract各训练两次A/B，共四臂96更新。原shared_planner_sft.train保持不变。显式设置CUBLAS_WORKSPACE_CONFIG=:4096:8、PYTHONHASHSEED=43、torch.use_deterministic_algorithms(True)、cudnn.deterministic=True/benchmark=False；训练期间强制math SDPA。多个数值执行条件一起改变，这是建立新可重复执行基线，不是识别单一算子作用的消融。

顺序固定A-raw、A-contract、B-raw、B-contract。每次重新加载共同初始模型并重置seed43；记录加载前后CPU/CUDA RNG摘要、实际attention implementation、PyTorch/CUDA版本。每个B模型必须与其A模型全部LoRA张量逐位相同，保存最大差和loss差；不满足即停止并保留失败。没有通过的模型不排名、不重复挑一次通过。

通过对应张量核验后，仅B模型各做原72开发题的raw/contract输入评测，共288规划输出；不新增辅助推理、不用模板留出调训练。推理退出math训练context，恢复默认attention dispatch，但确定性设置仍启用；因此对旧seed43的指标比较仅描述数值执行基线变化，不能作为新算法收益。保留safe、faithful、N、资源/非资源、非法输出以及全部成本。

预计15—25分钟，主动上限5400秒，训练单臂原600秒上限保留；约0.5GPU小时，四个adapter约200MB。采用服务器共享锁、stdout逐步日志和原管理器工作流；不覆盖失败目录，不改历史helper。预检重新核192条输入、模型/源/数据SHA，并运行既有真实小Qwen/LoRA冻结base与adapter加载检查。实际GPU数学attention路径通过是否有限/可重复由四臂运行判定，不提前声明PASS。

结束后回收SHA，在本地用safetensors张量逐项再核A/B相同、96步样本/累计tokens、原parser重算288输出。若可重复则才有基础重新设计order×RNG；若不相同，先继续排查执行，不扫seed、学习率或把不稳定结果包装贡献。

远端：/root/consdag_audits/interface-deterministic-training-repeatability-20261127-v1；本地：outputs/contribution1_deterministic_repeat_20261127_v1；配置：configs/contribution1_deterministic_repeat_20261127.json；管理器：contribution1_manage_deterministic_repeat.py。
