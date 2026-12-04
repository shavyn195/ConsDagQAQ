"""Hold the established GPU lock across the isolated hierarchical experiment."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from run_v6_relay import GpuLock, gpu_state, idle, require_device


def utc():
    return datetime.now(timezone.utc).isoformat()


if __name__ == "__main__":
    reg = json.loads((ROOT / "deployment_registration.json").read_text())
    for name, digest in reg["source_sha256"].items():
        import hashlib
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest, name
    cfg = json.loads((ROOT / "configs/compiler_reward_hierarchical_20261130_early128_v1.json").read_text())
    record = dict(started_utc=utc(), pid=os.getpid(), status="checking", stages=[])
    try:
        gpu = gpu_state("0")
        require_device(gpu)
        assert idle(gpu), gpu
        assert gpu["uuid"] == cfg["gpu_uuid"]
        record["before_gpu"] = gpu
        with GpuLock(gpu["uuid"]) as lock:
            assert idle(gpu_state("0"))
            record.update(status="running", lock_path=str(lock.path), lock_acquired_utc=utc())
            env = dict(os.environ, CONSDAG_PARITY_LOCK_HELD="1", CONSDAG_V6_LOCK_FD=str(lock.fd),
                       CONSDAG_V6_GPU_UUID=gpu["uuid"], CUDA_VISIBLE_DEVICES=gpu["uuid"],
                       OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
            for stage, seconds in [("prepare", 300), ("smoke", 300), ("run", cfg["active_seconds_cap"])]:
                record["current_stage"] = stage
                (ROOT / "lock_record.json").write_text(json.dumps(record, indent=2))
                args = [sys.executable, str(ROOT / "scripts/research_followup/compiler_reward_hierarchical_orchestrator.py"), stage]
                with (ROOT / (stage + ".log")).open("x") as log:
                    child = subprocess.run(args, env=env, stdout=log, stderr=subprocess.STDOUT,
                                           stdin=subprocess.DEVNULL, pass_fds=(lock.fd,), timeout=seconds)
                record["stages"].append(dict(stage=stage, finished=utc(), returncode=child.returncode))
                assert child.returncode == 0, (stage, (ROOT / (stage + ".log")).read_text()[-3000:])
        record["lock_released_utc"] = utc()
        with GpuLock(gpu["uuid"]):
            record["release_reacquire_passed"] = True
        record.update(status="PASS", after_gpu=gpu_state("0"))
    except Exception as exc:
        record.update(status="FAIL", error=repr(exc))
        raise
    finally:
        record["finished_utc"] = utc()
        (ROOT / "lock_record.json").write_text(json.dumps(record, indent=2))
        print(json.dumps(record), flush=True)
