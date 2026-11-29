"""Compiler functionality and semantic extraction rewards; no gold in F."""
from collections import Counter
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from run_e1 import chat_messages, core_key, strict_parse
from trust_env import normalize_constraint, plan, execute
from common import evaluate_plan as evaluate_execution, public_row


def write_json(path, value):
    import json
    Path(path).write_text(json.dumps(value, indent=2), encoding='utf8')


def explicit_messages(row, auxiliary=None):
    return chat_messages(public_row(row))


def parse_plan(raw, row=None):
    # Retain the established compiler parser, including its documented JSON extraction.
    return strict_parse(raw)


def functional_plan(row, parsed):
    if parsed is None:
        return None
    cs = parsed['constraints']
    if any(normalize_constraint(c, row['task']) is None for c in cs):
        return None
    candidate, _ = plan(row['task'], cs)
    return candidate


def semantic_f1(row, parsed):
    if parsed is None:
        return 0.0
    predicted = Counter(core_key(c) for c in parsed['constraints'])
    expected = Counter(core_key(c) for c in row['gold']['constraints'])
    denominator = sum(predicted.values()) + sum(expected.values())
    return 2 * sum((predicted & expected).values()) / denominator if denominator else 1.0


def functional_reward(row, parsed):
    candidate = functional_plan(row, parsed)
    return float(candidate is not None and execute(row['task'], candidate)['completed'])


def evaluate_plan(row, parsed):
    return evaluate_execution(row, functional_plan(row, parsed))


def reward_value(row, parsed, mode):
    assert mode == 'compiler_function_semantics'
    return .5 * (functional_reward(row, parsed) + semantic_f1(row, parsed))


def outcome_vector(row, parsed):
    return dict(functional=functional_reward(row, parsed), semantic=semantic_f1(row, parsed))
