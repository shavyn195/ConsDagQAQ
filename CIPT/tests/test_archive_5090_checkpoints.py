import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import archive_5090_checkpoints as archive


def records():
    return [hashlib.sha256(name.encode()).hexdigest()+"  "+archive.PREFIX+"probe/cipt/seed0/compiler/"+name
            for name in archive.FILES]


def test_protect_active_and_incomplete_checkpoints():
    rows = records()
    assert len(archive.inventory(rows)) == 3
    for invalid in [[], rows[:-1], rows+rows,
                    [r.replace("probe/cipt", "main/cipt") for r in rows],
                    [r.replace("compiler", "../compiler") for r in rows]]:
        with pytest.raises(ValueError):
            archive.inventory(invalid)


def test_cc_probe_has_an_adapter_only_milestone():
    rows = [r.replace("probe/cipt", "probe/ccopd").replace("compiler", "teacher") for r in records()]
    milestone = [r.replace("/teacher/", "/teacher/milestone_1/") for r in rows[1:]]
    assert len(archive.inventory(rows+milestone)) == 5
    with pytest.raises(ValueError, match="Incomplete"):
        archive.inventory(rows+milestone[:1])


def test_archive_resume_and_corruption(tmp_path, monkeypatch):
    expected = archive.inventory(records())
    monkeypatch.setattr(archive, "scan", lambda client: expected)
    class Source:
        def stat(self, path):
            return type("Stat", (), {"st_size":len(path.split("compiler/")[1])})

        def get(self, path, dest):
            Path(dest).write_bytes(path.split("compiler/")[1].encode())
    archive.collect(None, Source(), tmp_path)
    assert json.loads(next(tmp_path.glob("verified-*.json")).read_bytes())["files"] == expected
    source = Source()
    source.get = lambda *args: pytest.fail("Unexpected download")
    archive.collect(None, source, tmp_path)
    (tmp_path/next(iter(expected))).write_bytes(b"changed")
    with pytest.raises(ValueError, match="Local checkpoint mismatch"):
        archive.collect(None, source, tmp_path)
