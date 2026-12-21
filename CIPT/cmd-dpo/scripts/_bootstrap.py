"""各入口脚本的公共引导：把 CIPT 根目录与本方法目录加入 sys.path。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, ROOT / "cmd-dpo"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
