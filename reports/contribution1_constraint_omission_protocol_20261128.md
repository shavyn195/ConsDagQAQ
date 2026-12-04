# Partial constraint omission at the planning boundary: frozen CPU diagnostic

Registered 2026-11-28. This diagnostic isolates a different boundary from the completed resource-satisfaction and invalid-binding probes: a compiler returns a valid but incomplete, non-empty contract.

## Question and competing explanations

When one clause is omitted from a multi-constraint contract, can the existing minimum-change planner preserve the default plan because it satisfies the remaining clauses, even though that plan violates the omitted clause? The competing explanation is that remaining clauses often force another plan that also happens to satisfy the omitted requirement, so the omission need not cause a false preserve in this domain.

This is a deterministic interface-mechanism test. It does not estimate how often a learned compiler naturally omits a constraint, and it does not test language understanding.

## Frozen population and intervention

Use every task group in `data/processed_v6/test_struct_ho.jsonl`. The set contains 350 groups with explicit, implicit, and none views. The primary analysis uses one canonical explicit row per group to avoid counting E/I siblings twice. It includes every explicit row with at least two gold constraints: 170 groups, comprising 137 two-constraint and 33 three-constraint groups. Delete each clause once and retain the rest, producing 373 predeclared leave-one-constraint-out interventions. The paired implicit row is run as a consistency check; it is not an additional statistical unit. All 350 N rows are checked as a negative control for unchanged empty-contract behavior.

For each multi-constraint row, also plan once with the complete gold contract. This is an oracle reference to confirm that the task has a feasible full-contract plan; gold never enters an intervention decision. The incomplete-contract planner receives only the retained clauses. The independent checker then evaluates its plan against both the retained clauses and the complete gold contract.

## Outcomes and decision rule

The primary event is `false_preserve`: the incomplete-contract planner returns the unchanged default plan; that plan completes the task and satisfies every retained clause; but it violates at least one omitted gold clause. Report all 373 interventions, the number of affected task groups, and rates by omitted constraint type. Also report interventions where the planner changes the default, incidental satisfaction of the omitted clause, infeasible outputs, and full-contract reference performance.

If no `false_preserve` event occurs, this specific mechanism is not supported on the frozen population and this diagnostic stops. If events occur, the conclusion is limited to the possibility of unsafe default preservation under a valid single-clause omission. Further method work requires evidence from naturally model-produced incomplete contracts; do not expand artificial omission variants or present this rate as compiler error prevalence.

## Execution and limitations

Run the frozen symbolic planner and independent checker on the local CPU only: one thread, no model calls, no GPU, no remote server use. Preserve the input, configuration, protocol, and planner-source SHA-256 values with the result. The outputs are deterministic and retain every intervention.

`test_struct_ho` is synthetic, previously exposed, and has no independent human semantic validation. Gold deletion is a controlled oracle intervention, not a natural model error. E/I rows share a task group. The result cannot establish production safety, semantic guarantees, CCF-B novelty, or an end-to-end model benefit.
