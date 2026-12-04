# 确定性执行条件下的顺序×训练随机数诊断

2026-11-27，前序确定性重复仍运行时冻结，按完成与重复性条件接力，不按模型性能筛选是否运行。

前序raw/contract重复B43只有在两组A/B全部LoRA张量相等、任务完整完成后才可成为本实验的(order43,RNG43)对角。服务器waiter每20秒查前序完成并等共享GPU锁；失败则不启动。启动后再次核前序completion/calls/results哈希和两次exact_weight_match，不允许拿部分结果作依赖。

本次先在新进程分别重训raw43/contract43，各24步骤；必须与前序对应B43逐位张量相等，验证跨进程校准。若任一不相等，保留失败且停止，绝不混用旧非确定性seed42/43作为因果对角。当前前序A/B只验证同一进程内重复，本次补跨进程门槛。

通过后，对raw和contract分别新训(order42,RNG42)、(order42,RNG43)、(order43,RNG42)，补足2×2。每个模型96相同输入/目标、24更新、相同初始checkpoint、LR/LoRA/原trainer，均采用前序相同CUBLAS/PYTHONHASHSEED/torch确定性/math SDPA训练条件。原来的(42,42)需要重新训练，因为数值运行设置已变；(43,43)只复用前序确定性B43。

两次校准加六次新训练共192更新，六新模型各72开发题×raw/contract两个输入，共864规划调用，无新辅助推理。前序B43的288评测复用，总因果矩阵1152条。模板留出不用于本轮调参或选checkpoint。已失败的原交叉诊断及旧全seed评测均保留作历史，后者不是本2×2同运行条件对照。

判据继承contribution1_order_rng_protocol_20261127.md：在各固定RNG下比较换顺序、各固定顺序下比较换RNG，并报交互；对两个模式分别报告，不强行指定单一原因。所有预设cell完整保留，方向依另一因素则报告交互；不扫学习率、堆seed、挑最佳。safe、faithful、N、E/I、资源/非资源和非法/类型失败均保留。两个水平只提供局部诊断，训练RNG包含模型加载和随机算子，不专指Dropout。

预计30—45分钟、约0.75 GPU小时，主动上限5400秒，八个adapter约400MB，无外部API。前序运行时仅CPU预检，不抢GPU；执行前四项既有输入检查、真实小Qwen/LoRA smoke及192条实际输入校验。跟踪逐步训练、RNG摘要和逐条规划输出。完成后回收全SHA、张量校准与训练/原parser评分审计，再做2×2分析。此协议是诊断研究，不将数值可重复性当算法创新或CCF-B录用证明。

远端：/root/consdag_audits/deterministic-interface-order-rng-cross-20261127-v1；本地：outputs/contribution1_deterministic_cross_20261127_v1；配置：configs/contribution1_deterministic_cross_20261127.json；管理器：contribution1_manage_deterministic_cross.py。
