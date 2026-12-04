"""Run the frozen compiler GRPO runner with a new isolated config/output."""
from pathlib import Path
import json
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(HERE))

import compiler_reward_runner_early128_v1 as runner

runner.CONFIG = ROOT / "configs/compiler_reward_hierarchical_20261130_early128_v1.json"
runner.OUT = ROOT / "outputs/compiler_reward_hierarchical_early128_20261130_v1"


def main(operation: str) -> None:
    cfg = json.loads(runner.CONFIG.read_text(encoding="utf8"))
    from require_common_runtime import verify_runtime
    runtime = verify_runtime()
    print(json.dumps({"runtime": runtime["status"], "python": runtime["python"], "cuda": runtime["cuda"]}), flush=True)
    if operation == "prepare":
        runner.prepare(cfg)
    elif operation == "smoke":
        runner.verify()
        import torch
        torch.set_num_threads(1)
        runner.smoke(cfg)
    elif operation == "run":
        runner.verify()
        import torch
        torch.set_num_threads(1)
        assert torch.cuda.is_available() and torch.cuda.is_bf16_supported()
        assert not __import__("os").environ.get("KMP_DUPLICATE_LIB_OK")
        runner.run(cfg)
        import audit_compiler_reward_hierarchical_early128_v1 as audit
        audit.main()
    else:
        raise ValueError(operation)


if __name__ == "__main__":
    main(sys.argv[1])
