"""Offline pre-card checks: header shapes, tiny CPU updates, no results or paid calls."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ("", "cmd-dpo", "cc-opd", "cipt")]

import torch
from accelerate import init_empty_weights
from safetensors import safe_open
from transformers import AutoConfig, AutoModelForCausalLM, Qwen3Config

from common.device_config import load_device_config
from common.modeling import add_lora, enable_gradient_checkpointing, trainable_parameters
from common.training import finish_step
from cmdpo.objective import cm_dpo_loss, sequence_logps
from cmdpo.train import _supervised_head
from ccopd.ppo import _token_logps
from ccopd.reward import cc_opd_reward, loo_delta, ppo_policy_loss
from ciptlib.objective import cipt_loss


def check_headers(directory):
    config = AutoConfig.from_pretrained(directory, local_files_only=True)
    with init_empty_weights():
        model = AutoModelForCausalLM.from_config(config)
    expected = {k: tuple(v.shape) for k, v in model.state_dict().items()}
    mapping = json.loads((directory/"model.safetensors.index.json").read_text())["weight_map"]
    shapes = {}
    for file in sorted(set(mapping.values())):
        with safe_open(directory/file, framework="pt", device="cpu") as shard:
            for key in shard.keys():
                if key in shapes or mapping.get(key) != file:
                    raise ValueError(f"Unexpected tensor: {file} {key}")
                shapes[key] = tuple(shard.get_slice(key).get_shape())
    if config.tie_word_embeddings and "lm_head.weight" not in shapes:
        expected.pop("lm_head.weight", None)
    if shapes != expected or set(shapes) != set(mapping):
        raise ValueError(f"Model/index mismatch: {set(expected)^set(shapes)}")
    print(f"Verified {len(shapes)} tensor shapes in {len(set(mapping.values()))} shards")


def update(line, cfg):
    torch.manual_seed(5090)
    config = Qwen3Config(vocab_size=128, hidden_size=64, num_hidden_layers=1, num_attention_heads=4,
                         head_dim=16, num_key_value_heads=2, intermediate_size=128, use_cache=False)
    model = add_lora(AutoModelForCausalLM.from_config(config), cfg.lora(line))
    enable_gradient_checkpointing(model)
    model.train()
    params = trainable_parameters(model)
    opt = torch.optim.AdamW(params, lr=1e-4)
    before = [p.detach().clone() for p in params]
    ids = torch.randint(4, 128, (4, 16))
    ids[1, :12] = ids[0, :12]
    ids[3, :12] = ids[2, :12]
    if line == "cc_opd":
        new = _token_logps(model, ids, [16]*4, [4]*4)[0]
        old = new.detach()
        mask = torch.ones_like(old)
        with torch.no_grad():
            alt = _token_logps(model, ids[0:1, 2:], [14], [4])[0]
        reward = cc_opd_reward(old, old, loo_delta(old, [alt]), mask)
        loss = ppo_policy_loss(new, old, reward["advantages"], mask)["loss"]
    else:
        mask = torch.zeros_like(ids)
        mask[:, 12:] = 1
        batch = dict(input_ids=ids, labels=ids.masked_fill(mask == 0, -100),
                     attention_mask=torch.ones_like(ids), response_mask=mask)
        lp = sequence_logps(*_supervised_head(model, batch))
        ref = lp.detach()
        if line == "cmd_dpo":
            one = torch.ones_like(lp[::2])
            loss = cm_dpo_loss(lp[::2], lp[1::2], ref[::2], ref[1::2], one, one, one*0)["loss"]
        else:
            loss = cipt_loss(*lp.split(1), *ref.split(1), use_inv=False, lam_sft=0.1)["loss"]
    loss.backward()
    norm = finish_step(opt, None)
    if not norm > 0 or not any(not torch.equal(a, b) for a, b in zip(before, params)):
        raise RuntimeError(f"No adapter update in {line}")
    print(line, "tiny CPU LoRA update OK", norm)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--tiny-only", action="store_true")
    args = parser.parse_args()
    torch.set_num_threads(1)
    cfg = load_device_config("rtx5090")
    if not args.tiny_only:
        check_headers(Path(cfg.model_path("cmd_dpo.backbone")))
    for line in ("cmd_dpo", "cc_opd", "cipt"):
        update(line, cfg)
