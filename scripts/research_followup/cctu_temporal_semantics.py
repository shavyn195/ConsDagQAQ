"""Independent finite reachability for a precisely scoped CCTU checker fragment.

Only prior-turn order, symmetric disjunctive parallel multisets, per-tool maxima.
No tool execution, downloaded Python import, parameter/data-flow or round bounds.
"""
from __future__ import annotations
from collections import Counter,deque
from itertools import product


def prior_requirements(order: list[list[str]]) -> dict[str,set[str]]:
    prerequisites={}
    for chain in order:
        for i,name in enumerate(chain):prerequisites.setdefault(name,set()).update(chain[:i])
    return prerequisites


def validate_trace(trace,order,parallel,caps,required):
    """Direct checker-semantic replay, with counts distinct from tool kinds."""
    prior=prior_requirements(order);groups=[Counter(g) for g in parallel]
    seen=set();total=Counter();errors=[]
    for turn,action in enumerate(trace):
        counts=Counter(action)
        for n,count in counts.items():
            if not prior.get(n,set())<=seen:errors.append((turn,n,'prior_turn'))
            options=[g for g in groups if n in g]
            if options and not any(g<=counts for g in options):errors.append((turn,n,'parallel'))
            total[n]+=count
            if total[n]>caps.get(n,float('inf')):errors.append((turn,n,'max_calls'))
        seen.update(counts)
    if not set(required)<=seen:errors.append((-1,'','required_not_called'))
    return errors


def parallel_actions(names,parallel):
    """All componentwise-minimal closures for each seed tool.

    Any parallel-legal batch containing a seed contains one such closure: choose
    a satisfied group for each outstanding member and union by Counter maxima.
    Splitting unrelated components into earlier rounds cannot hurt this fragment.
    """
    groups=[Counter(g) for g in parallel]
    options={n:[g for g in groups if n in g] for n in names};result=set()
    for seed in names:
        todo=[Counter({seed:1})];visited=set();finished=[]
        while todo:
            counts=todo.pop();key=tuple(sorted(counts.items()))
            if key in visited:continue
            visited.add(key)
            missing=next((n for n in sorted(counts) if options[n] and not any(g<=counts for g in options[n])),None)
            if missing is None:finished.append(counts)
            else:todo.extend(counts|g for g in options[missing])
        for c in finished:
            if not any(other!=c and other<=c for other in finished):result.add(tuple(sorted(c.items())))
    return [Counter(dict(t)) for t in sorted(result)]


def solve(order,parallel,caps,required,*,max_states=100000):
    """Complete finite reachability for this fragment, or explicit state-limit."""
    names=sorted(set(required)|{x for g in order+parallel for x in g}|set(caps))
    if any(not isinstance(v,int) or v<0 for v in caps.values()):raise ValueError('finite integer maxima required')
    prior=prior_requirements(order);actions=parallel_actions(names,parallel)
    limited=sorted(caps);indices={n:i for i,n in enumerate(limited)}
    start=(frozenset(),tuple(0 for _ in limited));queue=deque([start]);parent={start:None}
    transitions=0
    while queue:
        current=queue.popleft();seen,counts=current
        if set(required)<=seen:
            path=[];state=current
            while parent[state] is not None:
                old,action=parent[state];path.append(list(action.elements()));state=old
            path.reverse();assert not validate_trace(path,order,parallel,caps,required)
            return dict(status='sat_fragment',trace=path,visited_states=len(parent),transitions=transitions)
        for action in actions:
            if not all(prior.get(n,set())<=seen for n in action):continue
            new_counts=list(counts)
            for n,c in action.items():
                if n in indices:new_counts[indices[n]]+=c
            if any(new_counts[i]>caps[n] for n,i in indices.items()):continue
            nxt=(seen|frozenset(action),tuple(new_counts));transitions+=1
            # Repeating a previously seen unlimited tool alone makes no progress.
            if nxt in parent:continue
            if len(parent)>=max_states:return dict(status='state_limit',visited_states=len(parent),transitions=transitions)
            parent[nxt]=(current,action);queue.append(nxt)
    return dict(status='unsat_fragment',trace=None,visited_states=len(parent),transitions=transitions)


def brute_small(order,parallel,caps,required,max_rounds):
    """Independent enumerator for analytical small-example tests only."""
    names=sorted(set(required)|{x for g in order+parallel for x in g}|set(caps))
    maxima={n:max([1]+[g.count(n) for g in parallel]) for n in names}
    actions=[list(Counter(dict(zip(names,v))).elements()) for v in product(*(range(maxima[n]+1) for n in names)) if any(v)]
    todo=[[]]
    for _ in range(max_rounds+1):
        next_traces=[]
        for trace in todo:
            errors=validate_trace(trace,order,parallel,caps,required)
            if not errors:return True
            if any(e[2]!='required_not_called' for e in errors):continue
            next_traces.extend(trace+[a] for a in actions)
        todo=next_traces
    return False
