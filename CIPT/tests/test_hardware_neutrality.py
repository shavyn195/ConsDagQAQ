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


def test_code_hash_uses_platform_independent_order():
    """Windows 与 Linux 的大小写排序不同，代码 hash 必须按 POSIX 相对路径排序。"""
    import hashlib
    import tempfile
    from common import preflight
    files = {
        "hardware/a800/device.yaml": b"name: a800\n",
        "hardware/README.md": b"readme\n",
    }
    old_root, old_dirs = preflight.ROOT, preflight.CODE_DIRS
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for rel, content in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        preflight.ROOT, preflight.CODE_DIRS = root, ["hardware"]
        try:
            expected = hashlib.sha256()
            for rel in sorted(files):
                expected.update(rel.encode())
                expected.update(files[rel])
            assert preflight.code_hash() == expected.hexdigest()[:12]
        finally:
            preflight.ROOT, preflight.CODE_DIRS = old_root, old_dirs


def test_env_lock_diff_prefers_first_distribution():
    """system-site-packages 会出现重复元数据，预检应采用 sys.path 顺序中的第一个版本。"""
    import importlib.metadata as metadata
    import tempfile
    from common import preflight

    class Dist:
        def __init__(self, name, version):
            self.metadata = {"Name": name}
            self.version = version

    old_lock, old_distributions = preflight.LOCK_FILE, metadata.distributions
    with tempfile.TemporaryDirectory() as tmp:
        lock = Path(tmp) / "requirements.lock.txt"
        lock.write_text("numpy==1.26.4\n", encoding="utf-8")
        preflight.LOCK_FILE = lock
        metadata.distributions = lambda: [Dist("numpy", "1.26.4"), Dist("numpy", "2.4.6")]
        try:
            assert preflight.env_lock_diff() == []
        finally:
            preflight.LOCK_FILE, metadata.distributions = old_lock, old_distributions
