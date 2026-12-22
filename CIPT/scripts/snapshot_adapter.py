#!/usr/bin/env python
"""Keep the reporting checkpoint before continuing the saturation baseline."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import torch


def snapshot(source, out, step):
    if out.exists():
        identity = json.loads((out / "snapshot.json").read_text(encoding="utf-8"))
        current = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in sorted((out / "adapter").glob("*")) if p.is_file()}
        if identity["step"] != step or current != identity["adapter"]:
            raise ValueError("Snapshot identity/content mismatch")
        return
    state = torch.load(source / "trainer_state.pt", map_location="cpu", weights_only=False)
    if int(state["step"]) != step:
        raise ValueError(f"Expected step {step}, found {state['step']}")
    adapter = source / "adapter"
    if not (adapter / "adapter_config.json").is_file():
        raise FileNotFoundError(adapter)
    fingerprint = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(adapter.glob("*")) if p.is_file()}
    identity = {"step": step, "adapter": fingerprint}
    tmp = out.with_name(out.name + ".pending")
    if tmp.exists():
        raise FileExistsError(f"Incomplete snapshot: {tmp}")
    tmp.mkdir(parents=True)
    shutil.copytree(adapter, tmp / "adapter")
    (tmp / "snapshot.json").write_text(json.dumps(identity, indent=2), encoding="utf-8")
    tmp.rename(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--step", type=int, required=True)
    args = ap.parse_args()
    snapshot(args.source, args.out, args.step)
