"""Run the same pytest collection on Windows and Linux, with real fixture support."""
import argparse
import subprocess
import sys

from run_stage import ROOT, ENV

LINES = {"common":"tests", **{s:f"{s}/tests" for s in ("cc-opd","cmd-dpo","cipt")}}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("target", nargs="?", choices=[*LINES, "all"], default="all")
    args = ap.parse_args()
    paths = list(LINES.values()) if args.target == "all" else [LINES[args.target]]
    # Tests cover both missing credentials and mock providers. Never inherit a live judge.
    env = {k: v for k, v in ENV.items() if not k.startswith(("CC_QWEN_", "DEEPSEEK_", "DASHSCOPE_"))
           and k not in {"CC_BENCH_LOCAL", "CC_STRUCTURED_BITS", "TONGYI_JUDGE_CACHE"}}
    raise SystemExit(subprocess.call([sys.executable, "-m", "pytest", "-q", *paths], cwd=ROOT, env=env))
