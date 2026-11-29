# 共同训练环境的轻量行为检查

新增scripts/research_followup/test_common_runtime_parity.py，默认仅CPU，不下载或读取大模型。固定torch seed314159，构造3904参数的tiny Qwen3和4对非零LoRA A/B张量，覆盖曾出现精度转换问题的保存/载入路径。支持--device cuda，由主线程在外层持有GPU锁后运行；本报告记录的实际执行仅CPU。

本机Python3.10.19、torch2.5.1/cu124、transformers4.57.1、peft0.17.1、tokenizers0.22.1、accelerate1.13.0、numpy2.2.6、safetensors0.7.0，CPU bfloat16全部通过，无需float32回退：

- 复用compiler_policy_loader的精确加载修复，源adapter/policy/reference参数逐值相同；原saved-adapter模型与重载policy logits相同，policy/reference初始logits相同。
- 模型默认故意设置temperature0.6/top_p0.95/top_k20，生成调用最终显式kwargs为1/1/0，有效配置核验为1/1/0。实际三步生成的scores与同一步原始logits逐值相同，最大误差均0，均有限，排除温度变化和top-p/top-k截断。
- 另以完整前缀独立前向验证每步scores，实测最大误差也均0。
- 一次裁剪GRPO目标反向及AdamW更新后，4个policy张量改变，base/reference全部张量不变，reference输出不变。初始ratio=1、KL=0；梯度范数0.04363245；policy日志概率最大改变0.00094676。

容差在执行前声明：同一前向的无处理scores/logits、初始权重和冻结参数要求完全相等；独立前缀前向因kernel差异，bf16允许atol0.005/rtol0.001，fp32允许1e−5/1e−5。Linux/Windows跨平台hash只用于追溯，不要求随机浮点逐位一致；比较包版本、行为不变量和数值摘要。没有根据观测结果调大阈值。

需要特别区分：transformers4.57.1在最终kwargs覆盖之前就输出defaults被改写的warning，故显式kwargs正确时仍可能看见这条警告。本测试通过最终配置及实际scores确认行为，不能仅凭warning文本断言修复失败。

输出outputs/environment_alignment_20261129_v1/parity_local_cpu_v1.json包括完整版本、脚本/加载器/core SHA、参数及输出摘要和测试结果；同名_assets目录保留极小adapter fixture。服务器在共同环境安装完成后可运行同一脚本，所需项目依赖只有compiler_policy_loader.py、planner_grpo_core.py。服务器执行与GPU实际测试尚待主线程或环境代理完成，本报告不提前声称两端均通过。
