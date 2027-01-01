"""Resume the existing generator. Back off only on transient loopback transport failures."""
import os
from pathlib import Path
import subprocess
import sys
import time

from filelock import FileLock

ROOT = Path("data/processed/cmdpo/local4060_v2")
LOG = Path("runs/local4060/generator_v2.log")


def main():
    os.environ.update(PYTHONUTF8="1", TOKENIZERS_PARALLELISM="false", OMP_NUM_THREADS="1")
    with FileLock(str(LOG.parent/"supervisor.lock"), timeout=0):
        for attempt in range(4):
            if (ROOT/"PAUSE").exists() or (ROOT/"manifest.json").exists():
                return 0
            with FileLock(str(ROOT/"generator.lock"), timeout=0):
                start = LOG.stat().st_size
            with LOG.open("ab") as stream:
                stream.write(f"\n{time.strftime('%F %T')} resume attempt {attempt+1}\n".encode())
                stream.flush()
                result = subprocess.run([sys.executable, "-u", "cmd-dpo/scripts/local4060_rtmed.py"],
                                        stdout=stream, stderr=subprocess.STDOUT)
            if not result.returncode:
                return 0
            with LOG.open("rb") as f:
                f.seek(max(start, LOG.stat().st_size - 3000))
                tail = f.read()
            if not any(error in tail for error in (b"HTTP Error 500:", b"HTTP Error 503:",
                       b"ConnectionResetError", b"RemoteDisconnected", b"TimeoutError: timed out")):
                return result.returncode
            if attempt < 3:
                time.sleep(30*(attempt+1))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
