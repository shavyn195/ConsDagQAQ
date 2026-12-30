# 4060 造数和 CC 教师诊断

本轮工作与 rtx5090_v1 的主实验目录隔离。没有更换主实验的基座、教师、训练步数、验证器或种子。CC 的扩展训练和 RT-MED 重训均需单独登记，不能覆盖已有结果。

## 本地模型生成的 CM 偏好对

在 CIPT 根目录工作。模型是 unsloth/Qwen3-4B-Instruct-2507-GGUF 的 Q4_K_M，文件 SHA-256 为 3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597。使用 Qwen/Qwen3-4B-Instruct-2507 原始分词器和聊天模板，Ollama 0.9.0 只监听回环地址。两个角色共用同一份本地权重，分开请求草稿与编辑。它们并非独立的两个模型。知识库、评测请求和世界由原代码构造，训练查询、初稿、理由和修订来自本地模型。只可称为重建变体。

首次部署时将校验后的权重放在 models/unsloth，将官方 tokenizer.json、tokenizer_config.json、merges.txt、vocab.json 和 config.json 放在 models/Qwen3-4B-Instruct-2507-tokenizer。已安装的机器可跳过下载和导入。端口未占用且没有同一个服务时，用一个独立的 PowerShell 运行以下命令。

```powershell
$env:OLLAMA_HOST='127.0.0.1:18460'
$env:OLLAMA_NUM_PARALLEL='2'
$env:OLLAMA_FLASH_ATTENTION='1'
$env:OLLAMA_KV_CACHE_TYPE='q8_0'
$env:OLLAMA_MAX_LOADED_MODELS='1'
$env:OLLAMA_MODELS=(Resolve-Path models).Path+'\ollama4060'
ollama serve
```

在另一个终端检查已导入的模型。仅首次缺失时执行导入。

```powershell
$env:OLLAMA_HOST='127.0.0.1:18460'
ollama list
# 仅首次需要下面两行
Set-Content models/unsloth/Modelfile -Encoding ascii -Value @('FROM ./Qwen3-4B-Instruct-2507-Q4_K_M.gguf','PARAMETER stop <|im_end|>','PARAMETER stop <|im_start|>')
ollama create cipt-qwen3-4b-2507:local -f models/unsloth/Modelfile
```

生成或恢复前检查是否已经有进程、PAUSE 文件、零产率保护或最终 manifest。监控使用两域各自的 progress.json 和下列日志。安全暂停时在数据目录创建 PAUSE，两个工作线程会在当前候选结束后停止。用户暂停时不要擅自恢复。不要复用旧批次的缓存，也不要在工作进程运行期间修改它的依赖文件。

```powershell
$env:PYTHONUTF8='1'
$env:TOKENIZERS_PARALLELISM='false'
$env:PYTHONPATH='.;cmd-dpo;cc-opd;cipt'
New-Item -ItemType Directory -Force runs/local4060 | Out-Null
python -u cmd-dpo/scripts/local4060_rtmed.py >>runs/local4060/generator_v2.log 2>&1
```

在独立终端执行 `python cmd-dpo/scripts/quality4060.py`，可随时离线重放并生成 quality_snapshot.json。该检查不调用模型。

- 初次试跑 local4060_v1 单独保留，seed 从 31000000 开始。正式候选流 local4060_v2 从 32000000 开始，仅增加草稿字面 JSON 提示，解析和可行性规则不变。14B 旧数据、试跑、程序化对照均不拼接。
- 两个线程各按 seed 顺序采样一个领域，分别最多 20,000 和 16,000 个候选，目标为 896 和 704 对，按顺序取合格项。独立评测世界从 34000000 开始，旅行 179、零售 141。任一域 64 次零合格时该域停机检查。达到配额后整套数据经独立重算、查重和 4,096 token 长度检查，成功后才将 manifest.json 发布到数据目录根层。validated 子目录可能仍是未通过审计的临时文件。
- 温度达到 83°C 后，新请求等到 76°C 或以下才提交。等待三分钟仍未降温则报错。单次生成过程中可能超过阈值，持续过热时应暂停。没有更改风扇或系统功率设置。
- 原口径采信数据库价格。额外报告获选方案的逐项价格、总额、旅行鲁棒性、失败原因和编辑距离。加强条件不回写原数据，原口径合格数与加强检查通过数分别报告。最终 audit.json 通过后也需检查加强指标再决定训练。两域产率分别按合格对数除以尝试世界数估计，测量并行总耗时时不要把两个线程的运行时间相加。

## CC 教师对照

| 比较 | 样本及变化 | 观察目标 | 额外成本 |
| --- | --- | --- | --- |
| 基座与第 25、50、75、100 步 | 64 个相同的新 HIR 规则题，greedy，512 token | 稳定提升、平台期或回落 | 320 条 CPU 回答 |
| 第 100 步每题采样 4 和 8 次 | 同一批 64 题，每题 8 个回答，比较前 4 个、所有四元子集和全部 8 个 | 观察增加采样是否产生更多组内差异 | 512 条 CPU 回答 |
| 100 步续至 200 步 | 从原第 100 步复制优化器、随机状态和适配器，保持每题 4 次 | 多覆盖 800 个训练提示是否有用 | 新增 3,200 条 GPU 轨迹，按历史速度约 2.6 卡时 |
| 每题 8 次的独立训练 | 同种子、8 题每步、100 步、从基座开始 | 与 100 步对照时轨迹和更新数翻倍，与 200 步对照时题目覆盖不同 | 6,400 条 GPU 轨迹，按线性外推约 5.3 卡时 |

后两项仅准备，不自动运行。它们还会增加判分请求，费用依赖部署方式与缓存。GPU 估算未含外评或学生重训。CPU 开发诊断不调用外部判分，也不能替代正式测试。每次限一个 8 线程 CPU 进程，内存约 10 GB。权重副本额外约 400 MB。

在服务器 CIPT 根目录和原虚拟环境中，按顺序执行。运行中的冻结部署把三个诊断脚本放在 ../setup 下，命令中脚本前缀相应改为 ../setup。不要与已有进程重复启动。

```bash
export CUDA_VISIBLE_DEVICES="" OMP_NUM_THREADS=8 MKL_NUM_THREADS=8 TOKENIZERS_PARALLELISM=false HF_HUB_OFFLINE=1
nice -n 12 python -u cc-opd/scripts/teacher_dev.py
nice -n 12 python -u cc-opd/scripts/teacher_signal_probe.py
python cc-opd/scripts/teacher_sensitivity.py --arm extend200
python cc-opd/scripts/teacher_sensitivity.py --arm group8
```

从 HIR 池排除原留出集、当前训练和评测的 ID 及去约束后的重复提问。按问题 ID 加固定前缀散列选题，使用相同顺序和模板，CPU BF16 结果只在该组内比较。以 runs/teacher_signal_v1/seed0/paired_summary.json 中固定语言检测种子重评后的严格通过、逐题独赢独输、子约束通过及截断数为准。group_summary.json 中的 70 个四元组共享 8 条轨迹，不能当作 70 个独立样本。该项只诊断奖励差异，不证明训练增益。新训练另按题型记录全过、全错、混合、无 EOS 和奖励总和，旧日志不回填猜测值。

实际训练入口另需显式传 --execute，在空闲 GPU 的新终端运行，必须保持原有判分端点和模型，先检查显存和三种子主队列。每次只跑一个分支，不得把诊断开发集当最终结果，也不得为改善数值替换主实验。
