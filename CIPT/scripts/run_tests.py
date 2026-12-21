#!/usr/bin/env python
"""零依赖测试运行器：发现并运行各线 tests/test_*.py 中的 test_* 函数（与 pytest 兼容）。

用法：python scripts/run_tests.py [cmd-dpo|cc-opd|cipt|common|all]
"""
import importlib.util
import inspect
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "cmd-dpo", ROOT / "cc-opd", ROOT / "cipt"):
    sys.path.insert(0, str(p))
LINES = {"cmd-dpo": ROOT / "cmd-dpo" / "tests", "cc-opd": ROOT / "cc-opd" / "tests", "cipt": ROOT / "cipt" / "tests",
         "common": ROOT / "tests"}


def load(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run(line: str) -> int:
    failed = 0
    for f in sorted(LINES[line].glob("test_*.py")):
        mod = load(f)
        for name, fn in sorted(inspect.getmembers(mod, inspect.isfunction)):
            if not name.startswith("test_"):
                continue
            try:
                fn()
                print(f"PASS {line}/{f.name}::{name}")
            except Exception:
                failed += 1
                print(f"FAIL {line}/{f.name}::{name}")
                traceback.print_exc()
    return failed


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "all"
    lines = list(LINES) if target == "all" else [target]
    total = sum(run(l) for l in lines if LINES[l].exists())
    print(f"\n{'ALL PASSED' if total == 0 else str(total) + ' FAILED'}")
    sys.exit(1 if total else 0)
