#!/usr/bin/env python
"""Windows / 无 rsync 环境的增量同步：按大小 + 修改时间上传变化文件到 /root/autodl-tmp/CIPT，并写入代码 hash。

用法：python scripts/sync_to_server.py [--dry-run] [--include-data]
      --include-data 同时上传 data/raw 与 TravelPlanner 快照（首次部署/数据校验用）。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from remote import connect  # noqa: E402
from common.preflight import code_hash  # noqa: E402

REMOTE = "/root/autodl-tmp/CIPT"
SYNC_DIRS = ["common", "cmd-dpo", "cc-opd", "cipt", "hardware", "scripts", "docs", "env", "tests", "data", "third_party", "papers"]
FILES = ["run_all.sh", "README.md", "EXPERIMENT_PLAN.md", "STATUS.md", ".gitignore", ".cipt_code_hash"]
SKIP_DIRS = {"__pycache__", ".pytest_cache", "models", "runs", "logs", "archive", ".git", ".cache", "raw", "processed", "nltk_data",
             "TravelPlanner", "TravelPlannerLeaderboard_snapshot"}
SKIP_FILES = {"server.json", "judge.env", "deepseek.env"}
SKIP_EXT = (".pyc", ".incomplete", ".tar.gz")


def local_files(include_data: bool = False):
    skip_dirs = set(SKIP_DIRS)
    if include_data:
        skip_dirs -= {"nltk_data", "raw", "TravelPlanner", "TravelPlannerLeaderboard_snapshot"}
    for d in SYNC_DIRS:
        base = ROOT / d
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if p.is_file() and not (set(p.relative_to(ROOT).parts) & skip_dirs) and p.name not in SKIP_FILES and not p.name.endswith(SKIP_EXT) and not p.name.endswith(".env") and not p.name.startswith(".env"):
                yield p
    for name in FILES:
        p = ROOT / name
        if p.exists() and name not in SKIP_FILES:
            yield p


def mkdirs(sftp, path: str) -> None:
    parts, cur = path.strip("/").split("/"), ""
    for part in parts:
        cur += "/" + part
        try:
            sftp.stat(cur)
        except IOError:
            sftp.mkdir(cur)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--include-data", action="store_true", help="同时上传 data/raw 与 TravelPlanner 快照")
    a = ap.parse_args()
    (ROOT / ".cipt_code_hash").write_text(code_hash())
    c = connect()
    n, sent = 0, 0
    try:
        sftp = c.open_sftp()
        for p in local_files(include_data=a.include_data):
            rel = p.relative_to(ROOT).as_posix()
            n += 1
            try:
                st = sftp.stat(f"{REMOTE}/{rel}")
                if st.st_size == p.stat().st_size and abs(st.st_mtime - p.stat().st_mtime) < 2:
                    continue
            except IOError:
                pass
            if a.dry_run:
                print("would upload", rel)
                continue
            mkdirs(sftp, f"{REMOTE}/{Path(rel).parent.as_posix()}")
            try:
                sftp.put(str(p), f"{REMOTE}/{rel}")
            except OSError as exc:
                raise OSError(f"上传失败：{rel} -> {REMOTE}/{rel}: {exc}") from exc
            sent += 1
        sftp.close()
    finally:
        c.close()
    print(f"{'dry-run: ' if a.dry_run else ''}本地 {n} 个文件，{'需上传' if a.dry_run else '已上传'} {sent} 个 → {REMOTE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
