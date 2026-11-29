# 本机与服务器共同运行环境核验

2026-11-29，环境对齐及双端CPU行为核验已完成。Python均为3.10.19；27项共享依赖版本完全一致；PyTorch编译CUDA均为12.4、cuDNN均为90100。Windows与Linux、驱动与GPU型号仍不同，不承诺随机采样或浮点结果跨硬件逐位相同。

| 核心依赖 | 本机 | 服务器新环境 |
|---|---|---|
| torch | 2.5.1 | 2.5.1 |
| transformers | 4.57.1 | 4.57.1 |
| peft | 0.17.1 | 0.17.1 |
| tokenizers | 0.22.1 | 0.22.1 |
| accelerate | 1.13.0 | 1.13.0 |
| numpy | 2.2.6 | 2.2.6 |
| safetensors | 0.7.0 | 0.7.0 |
| huggingface_hub | 0.36.2 | 0.36.2 |

本机入口：`.venv-consdag-4060-py310/Scripts/python.exe`。服务器新入口：`/root/autodl-tmp/consdag-envs/py310-torch251-cu124-v1/bin/python`。核心锁定配置为`configs/common_runtime_20261129.json`；完整27项共享版本为`outputs/environment_alignment_20261129_v1/requirements-shared.txt`。原服务器`/root/miniconda3/bin/python`及历史实验均保留，新旧环境结果不可直接当成同一环境对照。

原pypi安装下载约20分钟只得到71MB；核验公开镜像提供同名同SHA安装包后，13:23 CST停止且保留三个已精确核实的安装进程（没有触动训练进程），使用相同版本继续安装。预恢复状态、停止进程完整命令及安装报告均留在服务器任务目录。新环境`pip check`通过。

双端使用同一SHA的三个测试文件，3904参数tiny Qwen3、CPU bf16，一次反传与参数更新均通过：保存再加载的policy、reference初始参数和输出一致；更新后4个policy张量改变、base及reference参数和输出保持不变；有效temperature=1、top_p=1、top_k=0；实际生成scores与同次前向原始logits逐位相同。独立全前缀前向使用测试前声明的容差，报告保留实测差异。

旧调用的模型默认覆盖问题在本机4.57.1上已复现，未来运行必须使用已修复的显式采样覆盖与最终配置断言。仅对齐版本无法自动修复旧调用。旧服务器5.23.0检查未出现该覆盖，旧服务器结果仍按当时冻结环境审计；本机v2采样故障按`protocol_failure.json`保留，不进入修复后v3比较。

13:45初次环境交付时尚未占用GPU、未启动训练。16:07主任务进一步授权后，服务器已持项目GPU锁完成真实0.6B模型CUDA检查并释放，与本机检查共同记录于`reports/common_real_cuda_parity_20261129.md`；两端自身不变量通过，但跨机token logp存在浮点差异，不能承诺数值逐位相同。①解析模型、②功能/约束奖励分离GRPO、③数据集三条主线保持不变。

证据：`alignment_summary.json`、`parity_local_cpu_v1.json`、`parity_server_cpu_v1.json`、`server_runtime_validation.json`、`server_shared_packages.json`、`server_environment_after.json`与`server_pip_check_final.log`，均位于`outputs/environment_alignment_20261129_v1/`。
