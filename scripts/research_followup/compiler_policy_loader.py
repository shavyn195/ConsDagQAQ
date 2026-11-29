"""Load exact initial LoRA policy/reference despite PEFT second-adapter casting."""
from pathlib import Path
import torch
from safetensors.torch import load_file
from planner_grpo_core import load_policy_reference as inherited_load, set_policy


def load_policy_reference(base, adapter):
    model = inherited_load(base, adapter)
    source = load_file(str(Path(adapter)/'adapter_model.safetensors'))
    parameters = dict(model.named_parameters())
    matched = set()
    with torch.no_grad():
        for name, p in parameters.items():
            if '.policy.' not in name:
                continue
            key = name.replace('.policy.', '.')
            assert key in source, key
            expected = source[key].to(device=p.device, dtype=p.dtype)
            assert torch.equal(p, expected), 'Initial policy differs from saved SFT: '+key
            reference = parameters[name.replace('.policy.', '.reference.')]
            assert reference.dtype == p.dtype and reference.shape == p.shape
            # PEFT 0.17.1 creates the second adapter at bf16 before loading and
            # only then upcasts it. Copy the verified fp32 SFT tensors exactly.
            reference.copy_(p)
            assert torch.equal(reference, p)
            matched.add(key)
    assert matched == set(source), 'Unverified adapter tensors'
    set_policy(model, 'policy')
    return model
