# 4B 编译器功能与约束奖励分离：训练信号普查

2026-11-29。固定贡献②为功能奖励 F 与约束解析奖励 C 的分离及 GRPO 改进；本试验只判定当前初始化是否提供可以区分两种优势计算的训练信号。

使用 v5 seed42 的既有 4B 三轮 SFT 权重。adapter、旧训练 metadata、完整 train 数据及 96 条 panel 的 SHA 固定在同名 JSON 配置中。panel 与本机 0.6B v3 的 train panel 完全相同，为 32 个任务的 E/I/N 三联体。只使用 train；不依评估结果抽取困难案例。基座权重、tokenizer、代码和实际运行环境另在运行前登记哈希。模型大小是与 0.6B 对照的主要改变，不能将跨 GPU 的采样轨迹当作位级相同。

不进行训练或保存新 adapter。固定 seed42 打乱 panel，对第 i 个 prompt 使用 seed42+i，G=4，max_new_tokens=384，bf16/SDPA，T=1/top_p=1/top_k=0，并显式关闭模型默认采样参数。与 v3 的首轮采样合同一致。加载相同 policy/reference 校验器，随后冻结全部参数；运行结束检查 policy tensor 未变。先运行长度 2 的独立采样 canary，检查每步采样分数与原始 logits 相同；之后为每个 prompt 重置种子，不将 canary 计入 384 条样本。

F 为现有约束编译结果产生可执行且完成任务的 plan，不使用 gold；C 为已有 core constraint multiset F1。保留 v3 定义，不增加防钻空子目标。每条输出完整保存原文、token、解析、F/C 与 merged/separate 的组内优势。报告整体及 E/I/N 的 F/C 均值和组内变动率，解析失败、真正未出现 EOS 的长度截断、原文及解析结构多样性。额外计算 separate 与 merged 优势向量的最优标量拟合残差；若仅存在步幅差，不视为已经识别出分离机制效果。

预先约定诊断门槛：96 个 prompt 中 F 变化至少 8、C 变化至少 8、两个优势向量非共线至少 4，才建议立即开展完整四臂 GRPO。非共线定义为最优标量拟合的最大残差超过 1e-6 + 1e-4×max|A_separate|。这些是避免浪费全量训练的工程门槛，不是统计功效或显著性声明。低于门槛只说明当前模型/面板信号不足，不否定奖励分离方向；下一步应登记可追溯的较早 SFT checkpoint，或从相同数据重新训练固定一轮 SFT 后重做本诊断，不得任意扰动权重冒充旧 checkpoint。

预算 384 个正式 rollout，最多 147456 个输出 token，硬上限 5400 秒；首 12 个 prompt 用时可估剩余时间。预估 0.2–1.5 GPU 小时、无 API 成本、日志通常小于 10 MB（基座已有，不复制模型）。无中途选优/换参数；中断保留 partial 日志，不能声称 complete。GPU 由服务器现有 run_v6_relay.GpuLock 外层互斥管理并记录真实 UUID/进程状态；脚本不创建第二套锁。共同 Python/CUDA/package 合同不通过则不生成。

CPU 自检覆盖有效采样配置拒绝、面板完整性、奖励重算、全零信号、纯步幅差与非共线向量判别。正式结果逐条 replay 验证；只有 96 个 prompt 各 4 条且 SHA/参数冻结检查通过才给出完整决策。它不能代替后续训练前后对照、三个随机种子或独立测试集。
