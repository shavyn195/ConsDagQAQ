"""Inherited finite JSON constrained decoding, with every Boolean vector legal.

The grammar knows only output probe IDs, never traces, constraints, or labels.
This is a baseline interface control, not a ConsDAG methodological contribution.
"""
from itertools import product
import json


def answer_strings(probe_ids):
    if not probe_ids or len(probe_ids) > 12 or len(set(probe_ids)) != len(probe_ids):
        raise ValueError('one to twelve unique probe IDs required')
    return [json.dumps({'allowed': dict(zip(probe_ids, values))}, separators=(',', ':'))
            for values in product([False, True], repeat=len(probe_ids))]


class AnswerTrie:
    def __init__(self, tokenizer, probe_ids):
        texts = answer_strings(probe_ids)
        encoded = tokenizer(texts, add_special_tokens=False)['input_ids']
        assert len({tuple(row) for row in encoded}) == len(texts)
        assert tokenizer.batch_decode(encoded, skip_special_tokens=False) == texts
        self.root = {}
        self.paths = len(encoded)
        self.max_tokens = max(map(len, encoded)) + 1
        self.nodes = 1
        self.eos = tokenizer.eos_token_id
        assert isinstance(self.eos, int)
        for row in encoded:
            assert self.eos not in row
            node = self.root
            for token in row + [self.eos]:
                if token not in node:
                    node[token] = {}
                    self.nodes += 1
                node = node[token]

    def allowed_next(self, generated):
        node = self.root
        for token in generated:
            if token not in node:
                raise ValueError('generation left the frozen answer grammar')
            node = node[token]
        if not node:
            raise ValueError('prefix queried after EOS')
        return sorted(node)

    def callback(self, input_length):
        return lambda batch_id, input_ids: self.allowed_next(input_ids[input_length:].tolist())
