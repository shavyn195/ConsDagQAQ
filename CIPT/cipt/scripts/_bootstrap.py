"""cipt 入口脚本的公共引导。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, ROOT / "cmd-dpo", ROOT / "cipt", ROOT / "cc-opd"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
