"""Fetch selected files from the completed hierarchical server run, with SHA checks."""
import ast
import hashlib
from pathlib import Path

import paramiko


ROOT = Path(__file__).resolve().parents[2]
REMOTE = "/root/autodl-tmp/consdag-compiler-reward-hierarchical-20261130-v4/outputs/compiler_reward_hierarchical_early128_20261130_v1"
LOCAL = ROOT / "outputs/compiler_reward_hierarchical_20261130_v4_server" / "remote_results"


def server_credentials():
    source = (ROOT.parent / "_remote_status_current.py").read_text(encoding="utf8")
    tree = ast.parse(source)
    values = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id in {"HOST", "PORT", "USER", "PASSWORD"}:
                values[node.targets[0].id] = ast.literal_eval(node.value)
    assert set(values) == {"HOST", "PORT", "USER", "PASSWORD"}
    return values


def remote_sha(client, remote):
    _, stdout, stderr = client.exec_command("sha256sum " + repr(remote))
    output = stdout.read().decode("utf8", "replace").strip()
    error = stderr.read().decode("utf8", "replace").strip()
    if stdout.channel.recv_exit_status() != 0:
        raise RuntimeError(error or output)
    return output.split()[0]


def main():
    auth = server_credentials()
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(auth["HOST"], port=auth["PORT"], username=auth["USER"],
                   password=auth["PASSWORD"], timeout=20)
    paths = [("audit.json", "server_audit.json"), ("registration.json", "registration.json"),
             ("smoke.json", "smoke.json"), ("results/calls.jsonl", "results/calls.jsonl"),
             ("results/completion.json", "results/completion.json"),
             ("results/state.json", "results/state.json"),
             ("results/sampling_audit.json", "results/sampling_audit.json")]
    paths.extend((f"panel/{name}.jsonl", f"panel/{name}.jsonl")
                 for name in ["train", "dev", "test_tpl_ho", "test_tool_ho"])
    for arm in ["separate_plain", "hierarchical_plain", "separate_whiten", "hierarchical_whiten"]:
        paths.extend((f"results/{arm}/{name}", f"results/{arm}/{name}")
                     for name in ["training.json", "rollouts.jsonl", "train_steps.jsonl"])
    manifest = {}
    try:
        with client.open_sftp() as sftp:
            for relative, local_relative in paths:
                remote = f"{REMOTE}/{relative}"
                local = LOCAL / local_relative
                local.parent.mkdir(parents=True, exist_ok=True)
                try:
                    sftp.stat(remote)
                except OSError:
                    continue
                sftp.get(remote, str(local))
                actual = hashlib.sha256(local.read_bytes()).hexdigest()
                expected = remote_sha(client, remote)
                if actual != expected:
                    raise ValueError(f"SHA-256 mismatch for {relative}: {actual} != {expected}")
                manifest[relative] = {"sha256": actual, "bytes": local.stat().st_size}
                print(f"verified {relative} ({local.stat().st_size} bytes)", flush=True)
    finally:
        client.close()
    (LOCAL / "fetch_manifest.json").write_text(__import__("json").dumps(manifest, indent=2), encoding="utf8")
    print(f"verified_files={len(manifest)} total_bytes={sum(v['bytes'] for v in manifest.values())}")


if __name__ == "__main__":
    main()
