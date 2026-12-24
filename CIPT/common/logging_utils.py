"""日志：每个 run 落 logs/<stage>/<timestamp>/，含 config.json、metrics.jsonl 与 TensorBoard 事件。"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path


class RunLogger:
    def __init__(self, stage: str, log_dir: Path, config: dict, tensorboard: bool = True):
        self.dir = Path(log_dir) / stage / time.strftime("%Y%m%d-%H%M%S")
        self.dir.mkdir(parents=True, exist_ok=True)
        self._jsonl = open(self.dir / "metrics.jsonl", "a", encoding="utf-8")
        self._tb = None
        if tensorboard and sys.platform != "win32":
            try:
                from torch.utils.tensorboard import SummaryWriter
                self._tb = SummaryWriter(log_dir=str(self.dir))
            except Exception as e:  # 无 TensorBoard 不影响训练
                print(f"[RunLogger] TensorBoard 不可用：{e}")
        (self.dir / "config.json").write_text(json.dumps(config, indent=2, ensure_ascii=False, default=str),
                                              encoding="utf-8")

    def log(self, step: int, **metrics) -> None:
        rec = {"step": step, "time": time.time(), **metrics}
        self._jsonl.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self._jsonl.flush()
        if self._tb:
            for k, v in metrics.items():
                if isinstance(v, (int, float)):
                    self._tb.add_scalar(k, v, step)
        printable = {k: (f"{v:.4g}" if isinstance(v, float) else v) for k, v in metrics.items()}
        print(f"[{self.dir.name}] step {step} {printable}", flush=True)

    def artifact(self, name: str) -> Path:
        return self.dir / name

    def close(self) -> None:
        self._jsonl.close()
        if self._tb:
            self._tb.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
