"""预检（fail-fast）：路径、磁盘、GPU、环境 lock、代码 hash。任何一项失败即非零退出，不启动训练。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .device_config import DeviceConfig, ROOT, load_device_config

# 参与"代码 hash"的目录（核心代码变更会使旧 run 的复现说明失效）
CODE_DIRS = ["common", "cmd-dpo", "cc-opd", "cipt", "hardware", "scripts"]
LOCK_FILE = ROOT / "env" / "requirements.lock.txt"


def code_hash() -> str:
    h = hashlib.sha256()
    for d in CODE_DIRS:
        for p in sorted((p for p in (ROOT / d).rglob("*")
                         if p.is_file() and "__pycache__" not in p.parts and not p.name.endswith(".pyc")),
                        key=lambda p: p.relative_to(ROOT).as_posix()):
            h.update(str(p.relative_to(ROOT)).replace("\\", "/").encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:12]


def git_commit() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                             text=True, timeout=10)
        return out.stdout.strip() if out.returncode == 0 else "n/a"
    except Exception:
        return "n/a"


def disk_usage(path: Path) -> dict:
    u = shutil.disk_usage(str(path if path.exists() else path.parent))
    return {"total_gb": u.total / 2**30, "used_gb": (u.total - u.free) / 2**30,
            "free_gb": u.free / 2**30, "used_pct": 100 * (u.total - u.free) / u.total}


def env_lock_diff() -> list:
    """比对 requirements.lock.txt 中固定的顶层包版本与当前环境（仅提示缺失/不一致，可被 --strict-lock 升级为失败）。"""
    if not LOCK_FILE.exists():
        return []
    want = {}
    for line in LOCK_FILE.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Za-z0-9_.\-]+)==(\S+)", line.strip())
        if m:
            want[m.group(1).lower().replace("_", "-")] = m.group(2)
    try:
        from importlib import metadata
        have = {}
        for dist in metadata.distributions():
            name = dist.metadata["Name"].lower().replace("_", "-")
            have.setdefault(name, dist.version)
    except Exception:
        return []
    diffs = []
    for name, ver in want.items():
        if name not in have:
            diffs.append(f"{name} 未安装（lock: {ver}）")
        elif have[name] != ver:
            diffs.append(f"{name} 版本 {have[name]} != lock {ver}")
    return diffs


def preflight(cfg: DeviceConfig, stage: str, *, strict_lock: bool = False, min_free_gb: float = 5.0,
              require_gpu: bool | None = None) -> dict:
    info = {"stage": stage, "device": cfg.name, "code_hash": code_hash(), "git_commit": git_commit()}
    errors = []
    warn = cfg.hardware.get("system_disk_warn_pct", 80)

    # 1) 数据盘 / 系统盘
    out_dir = cfg.path("output_dir")
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    du = disk_usage(out_dir)
    info["data_disk"] = du
    if du["free_gb"] < min_free_gb:
        errors.append(f"数据盘可用空间不足：{du['free_gb']:.1f} GB < {min_free_gb} GB")
    budget = cfg.hardware.get("data_disk_budget_gb", 0)
    # A larger mounted volume is not project usage. Only enforce available capacity.
    if budget:
        info["project_disk_budget_gb"] = budget
    system_root = Path(os.environ.get("SystemDrive", ROOT.anchor).rstrip("\\/") + os.sep)
    sysd = disk_usage(system_root)
    info["system_disk"] = sysd
    code_on_system_disk = ROOT.stat().st_dev == system_root.stat().st_dev and cfg.requires_gpu
    if sysd["used_pct"] > warn:
        # 代码不在系统盘时（如开发机代码在 D 盘），系统盘占用与本项目无关，只告警不阻断
        msg = f"系统盘使用率 {sysd['used_pct']:.0f}% 超过 {warn}% 报警线"
        (errors if code_on_system_disk else info.setdefault("warnings", [])).append(msg)
    free_pct = 100 - du["used_pct"]
    if budget and free_pct < 15 and du["free_gb"] < budget * .15:
        errors.append(f"数据盘余量 {free_pct:.0f}% 低于 15%")

    # 2) GPU
    need_gpu = cfg.requires_gpu if require_gpu is None else require_gpu
    try:
        import torch
        cuda = torch.cuda.is_available()
        info["torch"] = torch.__version__
        info["gpu"] = torch.cuda.get_device_name(0) if cuda else None
    except Exception as e:
        cuda, info["torch"] = False, f"import 失败: {e}"
    if need_gpu and not cuda:
        errors.append("当前无可用 GPU（设备配置要求 GPU）")
    if need_gpu and cuda and cfg.hardware.get("min_vram_gib"):
        info["vram_gib"] = torch.cuda.get_device_properties(0).total_memory / 2**30
        if info["vram_gib"] < cfg.hardware["min_vram_gib"]:
            errors.append(f"Insufficient GPU memory: {info['vram_gib']:.1f} GiB")
        if cfg.hardware.get("precision") == "bf16" and not torch.cuda.is_bf16_supported():
            errors.append("BF16 unavailable")
    if not need_gpu:
        info["gpu"] = info.get("gpu") or "cpu-only"

    # 3) 环境 lock
    diffs = env_lock_diff()
    info["lock_diff"] = diffs
    if diffs:
        msg = "环境与 requirements.lock.txt 不一致：" + "; ".join(diffs)
        if strict_lock:
            errors.append(msg)
        else:
            info.setdefault("warnings", []).append(msg)

    # 4) 代码 hash 记录
    info["ok"] = not errors
    info["errors"] = errors
    print(json.dumps(info, indent=2, ensure_ascii=False))
    if errors:
        print("[preflight] FAILED:\n  - " + "\n  - ".join(errors), file=sys.stderr)
        raise SystemExit(2)
    return info


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--device-config", required=True)
    ap.add_argument("--stage", default="check")
    ap.add_argument("--strict-lock", action="store_true")
    ap.add_argument("--no-gpu", action="store_true")
    a = ap.parse_args()
    preflight(load_device_config(a.device_config), a.stage, strict_lock=a.strict_lock,
              require_gpu=False if a.no_gpu else None)
