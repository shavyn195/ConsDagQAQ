"""Exact vector-PPO gradients, real LoRA update, and frozen reference smoke."""
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts/research_followup'))
from planner_grpo_core import clipped_loss, load_policy_reference, set_policy, token_logps


def main():
    import torch
    from peft import LoraConfig, get_peft_model
    from peft.tuners.lora import model as peft_lora_model
    from transformers import Qwen3Config, Qwen3ForCausalLM
    if hasattr(peft_lora_model, 'dispatch_torchao'):
        peft_lora_model.dispatch_torchao = lambda *_a, **_k: None
    torch.set_num_threads(1); torch.manual_seed(42)
    # Analytic at ratio1: L=-mean(A); dL/dlogp=-A/4, KL derivative0.
    current = torch.zeros(4, requires_grad=True)
    advantage = torch.tensor([1., -3., 1., 1.])
    loss, _ = clipped_loss(current, torch.zeros(4), torch.zeros(4), advantage,
                           beta=.04, clip_epsilon=.2)
    loss.backward()
    assert float(loss) == 0.0
    assert torch.equal(current.grad, torch.tensor([-.25, .75, -.25, -.25]))
    config = Qwen3Config(vocab_size=32, hidden_size=32, intermediate_size=64,
        num_hidden_layers=1, num_attention_heads=4, num_key_value_heads=2,
        head_dim=8, max_position_embeddings=64)
    initial = get_peft_model(Qwen3ForCausalLM(config), LoraConfig(r=2,
        lora_alpha=4, lora_dropout=0., target_modules=['q_proj', 'v_proj'],
        task_type='CAUSAL_LM'))
    with torch.no_grad():
        for name, p in initial.named_parameters():
            if 'lora_B' in name: p.fill_(.02)
    with tempfile.TemporaryDirectory() as directory:
        initial.save_pretrained(directory)
        model = load_policy_reference(initial.unload(), directory)
        model.eval()
        before = {n: p.detach().clone() for n, p in model.named_parameters()}
        prefix, completion = [3, 4], [6, 7, 8, 1]
        with torch.no_grad():
            old = token_logps(model, prefix, completion).detach()
            set_policy(model, 'reference')
            ref = token_logps(model, prefix, completion).detach()
        assert torch.equal(old, ref)
        set_policy(model, 'policy')
        opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],
                               lr=.01, weight_decay=0.)
        opt.zero_grad(set_to_none=True)
        loss, metrics = clipped_loss(token_logps(model, prefix, completion), old,
            ref, advantage, beta=.04, clip_epsilon=.2)
        loss.backward(); opt.step()
        assert any(not torch.equal(p.detach(), before[n])
                   for n, p in model.named_parameters() if '.policy.' in n)
        for n, p in model.named_parameters():
            if '.policy.' not in n:
                assert torch.equal(p.detach(), before[n]), n
            if '.reference.' in n:
                assert not p.requires_grad and p.grad is None, n
    print(json.dumps(dict(status='PASS', vector_gradient_analytic=True,
        zero_mean_nonzero_gradient=True, policy_changed=True,
        base_and_reference_unchanged=True)))


if __name__ == '__main__':
    main()
