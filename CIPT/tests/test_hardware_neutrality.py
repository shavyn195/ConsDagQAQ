"""硬件中性检查：各方法线的核心代码不得出现硬编码的设备名、精度名或显存/batch 常量。
所有硬件相关参数必须经 DeviceConfig 注入（device / precision 只允许出现在 common/runtime.py 与 common/device_config.py）。
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = [ROOT / "cmd-dpo" / "cmdpo", ROOT / "cc-opd" / "ccopd", ROOT / "cipt" / "ciptlib"]
FORBIDDEN = [r"torch\.cuda", r"cuda:\d", r"torch\.device\(", r"bfloat16", r"float16", r"\.to\(\"cuda\"\)", r"bf16",
             r"per_device_batch\s*=\s*\d", r"grad_accum\s*=\s*\d", r"max_len\s*=\s*\d", r"gpu_memory_utilization\s*=\s*[\d.]+"]


def test_core_code_has_no_hardware_assumptions():
    offenders = []
    for d in CORE:
        for f in d.rglob("*.py"):
            text = f.read_text(encoding="utf-8")
            for pat in FORBIDDEN:
                for m in re.finditer(pat, text):
                    line = text[:m.start()].count("\n") + 1
                    offenders.append(f"{f.relative_to(ROOT)}:{line}: {m.group(0)}")
    assert not offenders, "核心代码出现硬件假设：\n" + "\n".join(offenders)


def test_every_device_config_has_required_keys_and_valid_batch():
    import yaml
    required = ["hardware.precision", "hardware.attn_implementation", "hardware.gradient_checkpointing", "hardware.system_disk_warn_pct",
                "paths.output_dir", "paths.log_dir", "models.cmd_dpo", "models.cc_opd", "models.cipt",
                "train.cmd_dpo_sft", "train.cmd_dpo", "train.cc_opd", "train.cipt", "inference.decode"]
    for cfg_file in sorted((ROOT / "hardware").glob("*/device.yaml")):
        raw = yaml.safe_load(cfg_file.read_text(encoding="utf-8"))
        for key in required:
            cur = raw
            for k in key.split("."):
                assert k in cur and cur[k] not in (None, ""), f"{cfg_file.parent.name}: 缺少 {key}"
                cur = cur[k]
        assert raw["name"] == cfg_file.parent.name
        # a800 的有效 batch 必须等于论文值 32
        if raw["name"] == "a800":
            for t in ("cmd_dpo_sft", "cmd_dpo"):
                assert raw["train"][t]["per_device_batch"] * raw["train"][t]["grad_accum"] == 32, t
            assert raw["train"]["cc_opd"]["rollout_batch"] * raw["train"]["cc_opd"]["rollouts_per_prompt"] == 1024


def test_device_switch_needs_only_new_directory():
    """换卡只需新增配置目录：用任意设备名加载即得到 DeviceConfig，无需改核心代码。"""
    import shutil
    import yaml
    from common.device_config import load_device_config
    src = ROOT / "hardware" / "rtx4060" / "device.yaml"
    demo = ROOT / "hardware" / "_tmp_newgpu"
    demo.mkdir(exist_ok=True)
    try:
        raw = yaml.safe_load(src.read_text(encoding="utf-8"))
        raw["name"] = "_tmp_newgpu"
        raw["hardware"]["gpu"] = "RTX PRO 6000"
        (demo / "device.yaml").write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
        cfg = load_device_config("_tmp_newgpu")
        assert cfg.name == "_tmp_newgpu" and cfg.hardware["gpu"] == "RTX PRO 6000"
        assert cfg.get("train.cmd_dpo.per_device_batch") == raw["train"]["cmd_dpo"]["per_device_batch"]
    finally:
        shutil.rmtree(demo)
