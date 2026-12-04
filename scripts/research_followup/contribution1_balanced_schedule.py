"""Train-only coverage scheduling; preserve each stratum's original shuffle order."""
from collections import Counter, deque
import random

CATEGORIES = ('none', 'resource', 'nonresource')


def category(row):
    if not row['gold']['constraints']:
        return 'none'
    return 'resource' if any(c['type'] in ('budget', 'deadline') for c in row['gold']['constraints']) else 'nonresource'


def schedule(sample_ids, rows, seed, balanced):
    ordered = list(sample_ids)
    assert len(set(ordered)) == len(ordered) and len(ordered) % 4 == 0
    assert all(rows[s]['subset'] == 'train' for s in ordered)
    random.Random(seed).shuffle(ordered)
    if not balanced:
        return ordered
    batches = len(ordered) // 4
    queues = {c: deque(s for s in ordered if category(rows[s]) == c) for c in CATEGORIES}
    extras = {c: len(q) - batches for c, q in queues.items()}
    assert all(n >= 0 for n in extras.values()) and sum(extras.values()) == batches
    assigned = Counter()
    result = []
    for step in range(batches):
        # Largest unmet cumulative quota; integer arithmetic and fixed tie order.
        extra = max((c for c in CATEGORIES if assigned[c] < extras[c]),
                    key=lambda c: (step + 1) * extras[c] - assigned[c] * batches)
        assigned[extra] += 1
        slots = list(CATEGORIES) + [extra]
        shift = step % 4
        slots = slots[shift:] + slots[:shift]
        result.extend(queues[c].popleft() for c in slots)
    assert not any(queues.values()) and Counter(result) == Counter(sample_ids)
    for c in CATEGORIES:
        assert [s for s in result if category(rows[s]) == c] == [s for s in ordered if category(rows[s]) == c]
    return result


def before_trainer_shuffle(examples, desired_ids, seed):
    """Invert the unchanged trainer's index permutation to realize an audited schedule."""
    keyed = {e['sample_id']: e for e in examples}
    assert len(keyed) == len(examples) == len(set(desired_ids)) and set(keyed) == set(desired_ids)
    indices = list(range(len(examples)))
    random.Random(seed).shuffle(indices)
    prepared = [None] * len(examples)
    for i, original_index in enumerate(indices):
        prepared[original_index] = keyed[desired_ids[i]]
    replay = list(prepared)
    random.Random(seed).shuffle(replay)
    assert [e['sample_id'] for e in replay] == desired_ids
    return prepared
