"""Server CPU analytic checks of the beta intervention, away from zero KL."""
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts/research_followup'))
from contribution2_preservation import preservation_record
from planner_grpo_core import clipped_loss


def main():
    import torch
    torch.set_num_threads(1)
    records = [
        ('{"query_state":"none","constraints":[]}', 'conditional_kl', .2),
        ('{"query_state":"explicit","constraints":[{"type":"budget","state":"explicit"}]}', 'conditional_kl', .04),
        ('{"query_state":"explicit","constraints":[{"type":"budget","state":"explicit"}]}', 'global_kl', .2),
    ]
    for raw, mode, expected_beta in records:
        selected = preservation_record(raw, mode, .04, .2)
        current = torch.tensor([math.log(2.)], dtype=torch.float64, requires_grad=True)
        zero = torch.zeros_like(current)
        loss, _ = clipped_loss(current, current.detach(), zero, 0.,
                               beta=selected['beta'], clip_epsilon=.2)
        loss.backward()
        # Analytic k3: ref/current=1/2 -> .5+log(2)-1; derivative=1-.5.
        assert math.isclose(loss.item(), expected_beta*(math.log(2.)-.5), abs_tol=1e-12)
        assert math.isclose(current.grad.item(), expected_beta*.5, abs_tol=1e-12)
    print(json.dumps(dict(status='PASS', nonzero_kl_value_and_gradient=True, cases=len(records))))


if __name__ == '__main__':
    main()
