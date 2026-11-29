"""Unchanged reward replay plus effective-sampling audit for server v4."""
import json
import audit_compiler_reward as audit
from audit_compiler_sampling_v3 import audit_sampling
from common import sha


def main():
    audit.OUT = audit.ROOT/'outputs/compiler_reward_separation_20261129_early128_v1'
    registration = json.loads((audit.OUT/'registration.json').read_text())
    assert sha(audit.OUT/'registered_sources.zip') == registration['archive_sha256']
    assert registration['panel_sha256'] == registration['config']['reference_panel_sha256']
    sampling = audit_sampling(audit.OUT)
    audit.main()
    with (audit.OUT/'sampling_audit.json').open('x', encoding='utf8') as handle:
        json.dump(sampling, handle, indent=2)


if __name__ == '__main__':
    main()
