"""Public-contract conditioning of the existing frozen-reference KL penalty.

This is a diagnostic regularization control, not a novelty claim or a guarantee
that unchanged tasks retain their behavior. Gold constraints are never inputs.
"""
import json
import math


def preservation_record(raw_contract, mode, base_beta, strong_beta):
    if mode not in ('global_kl', 'conditional_kl'):
        raise ValueError('Unknown preservation mode: '+mode)
    if not all(math.isfinite(x) and x >= 0 for x in (base_beta, strong_beta)):
        raise ValueError('KL coefficients must be finite and nonnegative')
    if strong_beta < base_beta:
        raise ValueError('Preservation coefficient must not be below baseline')
    contract = json.loads(raw_contract)
    if not isinstance(contract, dict) or not isinstance(contract.get('constraints'), list):
        raise ValueError('Expected frozen public compiler JSON with constraints')
    state = contract.get('query_state')
    if state not in ('none', 'explicit', 'implicit'):
        raise ValueError('Invalid public query_state')
    if (state == 'none') != (len(contract['constraints']) == 0):
        raise ValueError('Inconsistent public query_state and constraints')
    types = []
    for constraint in contract['constraints']:
        if not isinstance(constraint, dict) or constraint.get('type') not in (
                'privacy', 'tool_auth', 'order', 'budget', 'deadline'):
            raise ValueError('Unknown public constraint type')
        if constraint.get('state') not in ('explicit', 'implicit'):
            raise ValueError('Invalid public constraint state')
        types.append(constraint['type'])
    resource = bool(set(types) & {'budget', 'deadline'})
    beta = strong_beta if mode == 'global_kl' or not resource else base_beta
    return dict(mode=mode, beta=beta, public_resource_present=resource,
                public_constraint_types=sorted(set(types)),
                source='frozen_public_compiler_output')
