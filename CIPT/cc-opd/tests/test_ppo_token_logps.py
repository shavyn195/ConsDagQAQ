"""_token_logps 的数值测试：响应 token 的 log-prob 必须与手算一致（右 padding 不影响结果，长度恒等于响应长度）。"""
import sys
from pathlib import Path

import torch
from torch import nn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1].parent))
from ccopd.ppo import _pad_batch, _token_logps  # noqa: E402


class _Tiny(nn.Module):
    """确定性的"语言模型"：logits 只依赖当前 token 的 embedding（与位置无关），便于手算。"""
    def __init__(self, vocab=11, d=8):
        super().__init__()
        torch.manual_seed(0)
        self.emb = nn.Embedding(vocab, d)
        self.head = nn.Linear(d, vocab, bias=False)

    def forward(self, input_ids):
        class _Out:
            logits = self.head(self.emb(input_ids))
        return _Out()


def _manual(model, ids, L):
    logits = model.head(model.emb(ids[:-1]))
    logp = torch.log_softmax(logits, dim=-1)
    S = len(ids)
    return logp[torch.arange(S - L - 1, S - 1), ids[S - L:S]]


def test_token_logps_matches_manual_and_ignores_right_padding():
    model = _Tiny()
    a = [1, 2, 3, 4, 5, 6, 7]            # prompt 4 + response 3
    b = [2, 3, 4, 5, 9, 8, 7, 6, 5, 4]   # prompt 4 + response 6（更长，无 padding）
    c = [1, 2, 3, 4, 9, 8]               # prompt 4 + response 2（最短）
    seqs = [a, b, c]
    ids = _pad_batch(seqs, pad_id=0, device="cpu")
    lps = _token_logps(model, ids, [len(s) for s in seqs], [3, 6, 2])
    assert [len(x) for x in lps] == [3, 6, 2]
    for x, s, L in zip(lps, seqs, [3, 6, 2]):
        assert torch.allclose(x, _manual(model, torch.tensor(s), L), atol=1e-5)
    # 同一条响应放在不同 padding 环境下结果不变（批内最长样本与否）
    alone = _pad_batch([a], 0, "cpu")
    assert torch.allclose(_token_logps(model, alone, [len(a)], [3])[0], lps[0], atol=1e-6)
