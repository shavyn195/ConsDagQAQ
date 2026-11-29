"""Fail before training if the registered common numerical stack has drifted."""
import importlib.metadata as md
import json
from pathlib import Path
import platform
import sys

ROOT=Path(__file__).resolve().parents[2]


def verify_runtime(path=None):
    import torch
    lock=json.loads(Path(path or ROOT/'configs/common_runtime_20261129.json').read_text())
    assert platform.python_version()==lock['python'],(platform.python_version(),lock['python'])
    versions={}
    for name,expected in lock['packages'].items():
        actual=md.version(name)
        normalized=actual.split('+')[0] if name=='torch' else actual
        assert normalized==expected,(name,actual,expected)
        versions[name]=actual
    assert torch.version.cuda==lock['torch_cuda'],torch.version.cuda
    assert torch.backends.cudnn.version()==lock['cudnn'],torch.backends.cudnn.version()
    return dict(status='PASS',python=platform.python_version(),packages=versions,
        cuda=torch.version.cuda,cudnn=torch.backends.cudnn.version(),platform=platform.platform(),executable=sys.executable)


if __name__=='__main__':print(json.dumps(verify_runtime(),indent=2))
