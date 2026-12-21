#!/usr/bin/env python
"""服务器远程执行 / 上传 / 下载小工具（无卡模式下做盘点与代码同步用）。

凭据只从 env/server.json 或环境变量读取，禁止把密码写进任何代码或提交到仓库。
  env/server.json: {"host": "...", "port": 12345, "user": "root", "password": "..."}（模板见 env/server.example.json）
  环境变量:        SEETA_HOST / SEETA_PORT / SEETA_USER / SEETA_PASSWORD

用法：
  python scripts/remote.py run "df -h"                 # 远程执行并打印输出
  python scripts/remote.py put <本地文件> <远程路径>    # 上传单文件
  python scripts/remote.py get <远程路径> <本地文件>    # 下载单文件
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")  # paramiko 旧版本的 cryptography 弃用告警
import paramiko  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def load_server() -> dict:
    cfg_path = ROOT / "env" / "server.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else {}
    return {
        "host": os.environ.get("SEETA_HOST") or cfg.get("host"),
        "port": int(os.environ.get("SEETA_PORT") or cfg.get("port") or 22),
        "user": os.environ.get("SEETA_USER") or cfg.get("user") or "root",
        "password": os.environ.get("SEETA_PASSWORD") or cfg.get("password"),
    }


def connect(timeout: int = 30) -> paramiko.SSHClient:
    s = load_server()
    if not s["host"] or not s["password"]:
        sys.exit("缺少服务器凭据：请设置 SEETA_HOST/SEETA_PASSWORD 或 env/server.json")
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(s["host"], port=s["port"], username=s["user"], password=s["password"],
              look_for_keys=False, allow_agent=False, timeout=timeout)
    return c


def run(cmd: str, timeout: int = 600) -> int:
    c = connect()
    try:
        _, out, err = c.exec_command(cmd, timeout=timeout)
        o = out.read().decode("utf-8", "replace")
        e = err.read().decode("utf-8", "replace")
        rc = out.channel.recv_exit_status()
    finally:
        c.close()
    if o:
        print(o, end="" if o.endswith("\n") else "\n")
    if e:
        print("[stderr]", e, end="" if e.endswith("\n") else "\n", file=sys.stderr)
    return rc


def put(local: str, remote: str) -> int:
    c = connect()
    try:
        sftp = c.open_sftp()
        sftp.put(local, remote)
        st = sftp.stat(remote)
        print(f"PUT {local} -> {remote} ({st.st_size} bytes)")
    finally:
        c.close()
    return 0


def get(remote: str, local: str) -> int:
    c = connect()
    try:
        sftp = c.open_sftp()
        sftp.get(remote, local)
        print(f"GET {remote} -> {local} ({Path(local).stat().st_size} bytes)")
    finally:
        c.close()
    return 0


def run_script(local_script: str, timeout: int = 600) -> int:
    """把本地 bash 脚本上传到 /tmp 后用 bash 执行（避免引号/转义问题）。"""
    c = connect()
    try:
        sftp = c.open_sftp()
        remote = "/tmp/_cipt_" + Path(local_script).name
        sftp.put(local_script, remote)
        sftp.close()
        _, out, err = c.exec_command(f"bash {remote}", timeout=timeout)
        o = out.read().decode("utf-8", "replace")
        e = err.read().decode("utf-8", "replace")
        rc = out.channel.recv_exit_status()
    finally:
        c.close()
    if o:
        print(o, end="" if o.endswith("\n") else "\n")
    if e:
        print("[stderr]", e, end="" if e.endswith("\n") else "\n", file=sys.stderr)
    return rc


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="op", required=True)
    r = sub.add_parser("run")
    r.add_argument("cmd")
    r.add_argument("--timeout", type=int, default=600)
    b = sub.add_parser("bash")
    b.add_argument("script")
    b.add_argument("--timeout", type=int, default=600)
    p = sub.add_parser("put")
    p.add_argument("local")
    p.add_argument("remote")
    g = sub.add_parser("get")
    g.add_argument("remote")
    g.add_argument("local")
    a = ap.parse_args()
    if a.op == "run":
        return run(a.cmd, a.timeout)
    if a.op == "bash":
        return run_script(a.script, a.timeout)
    if a.op == "put":
        return put(a.local, a.remote)
    return get(a.remote, a.local)


if __name__ == "__main__":
    sys.exit(main())
