"""Check exact language coverage without relying on a GPU or pretrained model."""
import json
from itertools import product
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts/research_followup'))
from cctu_trace_json_grammar import AnswerTrie, answer_strings


class CharacterTokenizer:
    eos_token_id = 0
    def __call__(self, texts, add_special_tokens=False):
        return {'input_ids': [[ord(c) for c in text] for text in texts]}
    def batch_decode(self, encoded, skip_special_tokens=False):
        return [''.join(map(chr, row)) for row in encoded]


def test_every_boolean_assignment_and_only_those_are_accepted():
    # n independent Boolean decisions have exactly 2**n assignments. Traverse
    # the constructed language independently, and compare all decoded leaves.
    for n in range(1, 6):
        ids = [f'p{i + 1:02d}' for i in range(n)]
        trie = AnswerTrie(CharacterTokenizer(), ids)
        stack = [(trie.root, '')]
        found = []
        while stack:
            node, prefix = stack.pop()
            for token, child in node.items():
                if token == 0:
                    assert not child
                    found.append(json.loads(prefix)['allowed'])
                else:
                    stack.append((child, prefix + chr(token)))
        expected = [dict(zip(ids, values)) for values in product([False, True], repeat=n)]
        assert len(found) == trie.paths == 2 ** n
        assert {tuple(v.items()) for v in found} == {tuple(v.items()) for v in expected}


def test_no_early_eos_or_template_only_answer():
    t = AnswerTrie(CharacterTokenizer(), ['p01', 'p02', 'p03'])
    complete = answer_strings(['p01', 'p02', 'p03'])[0]
    for i in range(len(complete)):
        assert 0 not in t.allowed_next(list(map(ord, complete[:i])))
    assert t.allowed_next(list(map(ord, complete))) == [0]
