"""Small identity guard: never silently resume an incompatible experiment directory."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


def file_sha256(stream):
    """Stream from the current offset, also on Python 3.10."""
    h = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        h.update(chunk)
    return h


def fingerprint_files(paths) -> list[dict]:
    out = []
    for path in paths:
        path = Path(path)
        if not path.is_file():
            continue
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        out.append({"name": path.name, "sha256": h.hexdigest()})
    return out


def bind_run(run_dir, identity: dict) -> None:
    root = Path(run_dir)
    manifest = root / "experiment.identity.json"
    if manifest.exists():
        if json.loads(manifest.read_text(encoding="utf-8")) != identity:
            raise ValueError(f"Experiment identity changed; choose a new --run-root or --label: {root}")
        return
    if any(root.rglob("trainer_state.pt")) or any(root.rglob("adapter_config.json")):
        raise ValueError(f"Unversioned checkpoints found; choose a fresh --run-root: {root}")
    root.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(identity, ensure_ascii=False, indent=2), encoding="utf-8")
