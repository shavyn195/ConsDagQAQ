"""Package, deploy, launch, and retrieve the isolated hierarchical GRPO run."""
from contextlib import redirect_stdout
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import shlex
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from remote_gpu import connect, upload_file, download_tree, digest, remote_digest

REMOTE = "/root/autodl-tmp/consdag-compiler-reward-hierarchical-20261130-v4"
BASE = "/root/autodl-tmp/consdag-compiler-reward-separation-early128-20261129-v1/outputs/compiler_reward_separation_20261129_early128_v1"
LOCAL = ROOT / "outputs/compiler_reward_hierarchical_20261130_v4_server"
OUT_NAME = "outputs/compiler_reward_hierarchical_early128_20261130_v1"
PYTHON = "/root/autodl-tmp/consdag-envs/py310-torch251-cu124-v1/bin/python"
CONFIG = "configs/compiler_reward_hierarchical_20261130_early128_v1.json"


def command(client, args):
    _, out, err = client.exec_command(shlex.join(args))
    stdout = out.read().decode("utf-8", "replace")
    stderr = err.read().decode("utf-8", "replace")
    if out.channel.recv_exit_status():
        raise RuntimeError(stderr[-4000:] or stdout[-4000:])
    return stdout


def source_paths():
    followup = ROOT / "scripts/research_followup"
    paths = list((ROOT / "src").glob("*.py"))
    names = [
        "audit_compiler_reward_hierarchical_early128_v1.py",
        "compiler_reward_hierarchical_orchestrator.py",
        "compiler_reward_runner_early128_v1.py",
        "server_compiler_hierarchical_early128_v1_wrapper.py",
        "compiler_reward_train_v3.py",
        "compiler_reward_components.py",
        "compiler_reward_objective.py",
        "audit_compiler_reward.py",
        "audit_compiler_sampling_v3.py",
        "compiler_policy_loader.py",
        "compiler_sampling_contract.py",
        "require_common_runtime.py",
        "planner_grpo_core.py",
        "reward_separation_objective.py",
        "common.py",
        "manage_compiler_reward_hierarchical_early128_v1.py",
    ]
    paths += [followup / name for name in names]
    paths += [ROOT / CONFIG, ROOT / "configs/common_runtime_20261129.json",
              ROOT / "reports/compiler_reward_hierarchical_20261130_early128_v1.md",
              ROOT / "reports/compiler_reward_hierarchical_protocol_20261130_early128_v1.md",
              ROOT / "tests/test_compiler_reward_separation.py",
              ROOT / "tests/test_compiler_reward_hierarchical_audit.py"]
    panels = sorted((ROOT / "outputs/compiler_reward_separation_20261129_v3/panel").glob("*.jsonl"))
    assert len(panels) == 4
    return paths, panels


def package():
    assert not LOCAL.exists(), f"Preserve existing run folder: {LOCAL}"
    LOCAL.mkdir()
    paths, panels = source_paths()
    hashes = {p.relative_to(ROOT).as_posix(): digest(p) for p in paths}
    for panel in panels:
        hashes["reference_panel/" + panel.name] = digest(panel)
    archive = LOCAL / "deployment.zip"
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED) as bundle:
        for path in paths:
            bundle.write(path, path.relative_to(ROOT).as_posix())
        for panel in panels:
            bundle.write(panel, "reference_panel/" + panel.name)
    prior = ROOT / "outputs/compiler_reward_separation_20261129_early128_v1_server/initialization_metadata.json"
    assert prior.is_file()
    (LOCAL / "initialization_metadata.json").write_bytes(prior.read_bytes())
    initialization = json.loads((LOCAL / "initialization_metadata.json").read_text(encoding="utf8"))
    assert initialization["initialization_kind"] == "fresh_fixed128_sft"
    assert initialization["training_metadata"]["optimizer_steps"] == 128
    config = json.loads((ROOT / CONFIG).read_text(encoding="utf8"))
    assert config["initialization_kind"] == "fresh_fixed128_sft"
    assert config["train_groups"] == 32 and config["samples_per_prompt"] == 4
    for name, expected in config["reference_panel_sha256"].items():
        assert digest(ROOT / "outputs/compiler_reward_separation_20261129_v3/panel" / name) == expected
    for split in ["train"] + config["eval_splits"]:
        actual = digest(ROOT / config["data"] / (split + ".jsonl"))
        assert actual == initialization["data_sha256"][split], split
    registration = dict(created_utc=datetime.now(timezone.utc).isoformat(),
                        source_sha256=hashes, archive_sha256=digest(archive),
                        initialization_metadata_sha256=digest(LOCAL / "initialization_metadata.json"))
    (LOCAL / "deployment_registration.json").write_text(json.dumps(registration, indent=2), encoding="utf8")
    record = dict(status="PASS", archive_sha256=digest(archive), source_files=len(hashes),
                  initialization_metadata_sha256=digest(LOCAL / "initialization_metadata.json"),
                  dataset_hashes_verified=True, fixed_sft_steps=128, panel_hashes_verified=True, config=config)
    (LOCAL / "preflight.json").write_text(json.dumps(record, indent=2), encoding="utf8")
    print(json.dumps({k: record[k] for k in ["status", "archive_sha256", "source_files", "fixed_sft_steps", "panel_hashes_verified"]}))


def inspect(client):
    code = "\n".join([
        "import json,subprocess",
        "r={}",
        "r['gpu']=subprocess.run(['nvidia-smi','--query-gpu=index,name,uuid,utilization.gpu,memory.used,memory.total','--format=csv,noheader'],capture_output=True,text=True).stdout",
        "r['compute']=subprocess.run(['nvidia-smi','--query-compute-apps=pid,process_name,used_memory','--format=csv,noheader'],capture_output=True,text=True).stdout",
        "r['processes']=subprocess.run(['bash','-lc',\"ps -eo pid,ppid,stat,etimes,cmd | grep -E 'python|torchrun|accelerate|train|runner|supervisor' | grep -v grep || true\"],capture_output=True,text=True).stdout",
        "r['locks']=subprocess.run(['bash','-lc',\"find /tmp -maxdepth 1 -type f -name '*consdag*gpu*lock' -printf '%TY-%Tm-%Td %TH:%TM:%TS %s %p\\\\n' 2>/dev/null || true\"],capture_output=True,text=True).stdout",
        "print(json.dumps(r))",
    ])
    return json.loads(command(client, [PYTHON, "-c", code]))


def deploy(client):
    assert json.loads((LOCAL / "preflight.json").read_text())["status"] == "PASS"
    paths, panels = source_paths()
    registration = json.loads((LOCAL / "deployment_registration.json").read_text())
    for name, expected in registration["source_sha256"].items():
        local = (ROOT / name) if not name.startswith("reference_panel/") else next(p for p in panels if p.name == Path(name).name)
        assert digest(local) == expected, name
    client.exec_command(f"mkdir {shlex.quote(REMOTE)}")[1].channel.recv_exit_status()
    with client.open_sftp() as sftp:
        upload_file(sftp, LOCAL / "deployment.zip", REMOTE + "/deployment.zip")
        upload_file(sftp, LOCAL / "deployment_registration.json", REMOTE + "/deployment_registration.json")
        upload_file(sftp, LOCAL / "initialization_metadata.json", REMOTE + "/initialization_metadata.json")
    code = "\n".join([
        "import hashlib,json,shutil,zipfile",
        "from pathlib import Path",
        f"p=Path({REMOTE!r})",
        "reg=json.loads((p/'deployment_registration.json').read_text())",
        "assert hashlib.sha256((p/'deployment.zip').read_bytes()).hexdigest()==reg['archive_sha256']",
        "assert hashlib.sha256((p/'initialization_metadata.json').read_bytes()).hexdigest()==reg['initialization_metadata_sha256']",
        "with zipfile.ZipFile(p/'deployment.zip') as z:",
        " assert set(z.namelist())==set(reg['source_sha256'])",
        " assert all((p/n).resolve().is_relative_to(p.resolve()) for n in z.namelist())",
        " z.extractall(p)",
        "for n,h in reg['source_sha256'].items(): assert hashlib.sha256((p/n).read_bytes()).hexdigest()==h,n",
        "(p/'models').mkdir(); (p/'data').mkdir(); (p/'outputs').mkdir()",
        "model=Path('/root/ConsDagV6Frozen/models/Qwen3-0.6B'); assert model.is_dir()",
        "(p/'models/Qwen3-0.6B').symlink_to(model,target_is_directory=True)",
        "data=Path('/root/ConsDagV5/data/processed_v5'); assert data.is_dir()",
        "(p/'data/processed_v5').symlink_to(data,target_is_directory=True)",
        f"base=Path({BASE!r}); assert (base/'initial_adapter').is_dir() and (base/'initial_metrics.json').is_file()",
        "prior=p/'outputs/compiler_reward_separation_20261129_early128_v1'; prior.symlink_to(base,target_is_directory=True)",
        f"out=p/{OUT_NAME!r}; out.mkdir()",
        "shutil.copytree(base/'initial_adapter',out/'initial_adapter')",
        "shutil.copyfile(base/'initial_metrics.json',out/'initial_metrics.json')",
        "cfg=json.loads((p/'configs/compiler_reward_hierarchical_20261130_early128_v1.json').read_text())",
        "meta=json.loads((p/'initialization_metadata.json').read_text())",
        "assert meta['initialization_kind']=='fresh_fixed128_sft' and meta['training_metadata']['optimizer_steps']==128",
        "for split in ['train']+cfg['eval_splits']:",
        " assert hashlib.sha256((p/cfg['data']/(split+'.jsonl')).read_bytes()).hexdigest()==meta['data_sha256'][split],split",
        "for n,h in cfg['initial_source_sha256'].items(): assert hashlib.sha256((out/n).read_bytes()).hexdigest()==h,n",
        "assert (p/'reference_panel/train.jsonl').is_file()",
        "print(json.dumps({'status':'PASS','source_files':len(reg['source_sha256']),'initial_adapter_verified':True,'data_model_linked':True}))",
    ])
    result = command(client, [PYTHON, "-c", code])
    (LOCAL / "deployment_check.json").write_text(result, encoding="utf8")
    print(result)


def remote_preflight(client):
    env = ["env", "CUDA_VISIBLE_DEVICES=", "OMP_NUM_THREADS=1", "MKL_NUM_THREADS=1",
           "PYTHONPATH=" + REMOTE + "/src:" + REMOTE + "/scripts/research_followup", PYTHON]
    try:
        result = command(client, env + ["-m", "pytest", REMOTE + "/tests/test_compiler_reward_separation.py",
                                        REMOTE + "/tests/test_compiler_reward_hierarchical_audit.py", "-q"])
    except RuntimeError as error:
        if "No module named pytest" not in str(error):
            raise
        suites = [
            (REMOTE + "/tests/test_compiler_reward_separation.py", [
                "test_perfect_empty_duplicate_and_invalid", "test_function_channel_does_not_read_gold",
                "test_normalization_analytical_and_c_not_gated",
                "test_hierarchical_functional_priority_and_constraint_tie_break",
                "test_auditor_on_perfect_and_malformed_outputs"]),
            (REMOTE + "/tests/test_compiler_reward_hierarchical_audit.py", [
                "test_paired_bootstrap_is_zero_for_identical_group_outcomes",
                "test_paired_bootstrap_is_deterministic"]),
        ]
        code = "import runpy; suites=" + repr(suites) + "; " + \
            "[(lambda ns,names:[ns[n]() for n in names])(runpy.run_path(p),names) for p,names in suites]; " + \
            "print('PASS 7 remote CPU tests (pytest unavailable)')"
        result = command(client, env + ["-c", code])
    (LOCAL / "remote_cpu_tests.txt").write_text(result, encoding="utf8")
    print(result)


def start(client):
    live = inspect(client)
    print(json.dumps({"server_before_launch": live}, indent=2))
    gpu_line = live["gpu"].strip().splitlines()[0]
    fields = [field.strip() for field in gpu_line.split(",")]
    assert fields[2] == "GPU-9dde696c-de61-b1f2-eaf9-63b669eba739", gpu_line
    assert not live["compute"].strip(), "GPU is occupied; do not start a competing job"
    reg = json.loads((LOCAL / "deployment_registration.json").read_text())
    for name, expected in reg["source_sha256"].items():
        path = ROOT / name if not name.startswith("reference_panel/") else ROOT / "outputs/compiler_reward_separation_20261129_v3/panel" / Path(name).name
        assert digest(path) == expected, name
    code = "\n".join([
        "import json,subprocess",
        "from pathlib import Path",
        f"p=Path({REMOTE!r})",
        "assert not (p/'launch.json').exists()",
        "log=(p/'wrapper.log').open('x')",
        f"cmd=[{PYTHON!r},str(p/'scripts/research_followup/server_compiler_hierarchical_early128_v1_wrapper.py')]",
        "child=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)",
        "(p/'launch.json').write_text(json.dumps({'pid':child.pid,'cmd':cmd}))",
        "print(json.dumps({'pid':child.pid,'started':True}))",
    ])
    result = command(client, [PYTHON, "-c", code])
    (LOCAL / "launch.json").write_text(result, encoding="utf8")
    print(result)


def status(client):
    code = "\n".join([
        "import json,subprocess",
        "from pathlib import Path",
        f"p=Path({REMOTE!r}); out=p/{OUT_NAME!r}; r={{}}",
        "r['lock_record']=json.loads((p/'lock_record.json').read_text()) if (p/'lock_record.json').exists() else None",
        "for n in ['registration.json','smoke.json','results/state.json','results/completion.json','audit.json']:",
        " r[n]=json.loads((out/n).read_text()) if (out/n).exists() else None",
        "r['calls']=sum(1 for _ in (out/'results/calls.jsonl').open()) if (out/'results/calls.jsonl').exists() else 0",
        "r['gpu']=subprocess.run(['nvidia-smi','--query-gpu=timestamp,utilization.gpu,memory.used,memory.total','--format=csv,noheader'],capture_output=True,text=True).stdout",
        "r['log']=(p/'wrapper.log').read_text(errors='replace')[-2500:] if (p/'wrapper.log').exists() else None",
        "print(json.dumps(r))",
    ])
    value = json.loads(command(client, [PYTHON, "-c", code]))
    (LOCAL / "status.json").write_text(json.dumps(value, indent=2), encoding="utf8")
    print(json.dumps(value, indent=2))


def fetch(client):
    remote_out = REMOTE + "/" + OUT_NAME
    with client.open_sftp() as sftp, redirect_stdout(io.StringIO()):
        download_tree(sftp, remote_out, LOCAL / "remote_results")
    verified = {}
    with client.open_sftp() as sftp:
        for path in (LOCAL / "remote_results").rglob("*"):
            if path.is_file():
                name = path.relative_to(LOCAL / "remote_results").as_posix()
                expected = remote_digest(sftp, remote_out + "/" + name)
                actual = digest(path)
                assert actual == expected, name
                verified[name] = actual
    (LOCAL / "download_receipt.json").write_text(json.dumps(verified, indent=2), encoding="utf8")
    print(json.dumps({"downloaded_files_verified": len(verified)}))


def main(operation):
    if operation == "package":
        package()
        return
    with connect() as client:
        if operation == "inspect":
            print(json.dumps(inspect(client), indent=2))
        elif operation == "deploy":
            deploy(client)
            remote_preflight(client)
        elif operation == "start":
            start(client)
        elif operation == "status":
            status(client)
        elif operation == "fetch":
            fetch(client)
        else:
            raise ValueError(operation)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["package", "inspect", "deploy", "start", "status", "fetch"])
    main(parser.parse_args().operation)
