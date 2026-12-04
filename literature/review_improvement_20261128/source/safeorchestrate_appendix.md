# Supplementary Appendix

This supplementary appendix expands on details condensed because of the paper's page limit in Sections 3.3, 3.5, 3.6, and 3.10 and documents cases that the prototype does not resolve. Notation and abbreviations follow the paper.

Names in `monospace` refer to the accompanying prototype under [`orchestrators/`](orchestrators/). This appendix characterizes that prototype and does not establish a general guarantee about the architecture. Prototype-level limitations are flagged inline under **Limitation** leads; method-level limitations are in paper §4.5. The reported evaluation runs use $C = \varnothing$ and predominantly single-rule tasks, so the cross-rule and deployment-safety checks discussed below (§B and §D) are illustrative rather than experimentally quantified.


## A. Goal decomposition (§3.3)

$D_{am}$ (`goal_decomposer.py::split_atomic_goals`) is deterministic and lexical:

1. **Line normalization.** Bullet markers (`-`, `*`, `•`) are stripped, and the remaining lines are joined into one string.
2. **Sentence splitting on trigger cues.** The string is split at a sentence boundary (`.`, `!`, or `?`) immediately followed by a continuation or trigger cue: `also`, `additionally`, `if`, `when`, `as soon as`, `whenever`, `once`, `after`, `i want`, `turn`, `water`, or `monitor` (case-insensitive; `split_sentences`). A boundary not followed by such a cue does not trigger a split.
3. **Back-reference resolution.** A goal beginning with `Turn it ...` becomes `Turn the <referent> ...`, where `<referent>` is the last noun phrase extracted from the preceding goal by a regular expression (`extract_recent_referent`, `resolve_contextual_pronouns`). No other pronoun forms are handled.
4. **Fallback.** If no split occurs, the whole prompt is returned as a single goal (`return goals or [prompt]`).

**Limitations.**

- *No holistic analysis of the intent.* Goals are emitted and processed in textual order (`main`'s `for goal in goals`), each through a separate `run_single_goal` call with its own state read. Goals are not reordered, merged, or checked for interactions, so a behavior stated later cannot be scheduled before one stated earlier (paper §4.5).
- *Clause order within a goal is not normalized.* `turn on the lamp if someone is present` and `if someone is present, turn on the lamp` converge only because $G_f$ (`nl2spec`) emits the same implication regardless of clause order, rather than because $D_{am}$ rewrites them.
- *Lexical decomposition.* A deterministic splitter fixes the goal set for a given prompt, keeping the cue list and back-reference rule auditable. The cost is coverage: the cues and the `turn`/`water`/`monitor` verbs are tuned to the evaluated prompts, so a compound intent phrased outside them (for example, clauses joined by "meanwhile" or an implicit conjunction) passes through as a single goal. An LLM-based decomposer with few-shot examples could broaden coverage. The evaluation runs decomposition end to end but neither stresses it with out-of-pattern phrasing nor isolates its effect (no ablation; paper §4.5).


## B. Grounding Mapper (§3.5)

$G_m$ grounds the symbolic specification $\phi_i$ in MCP affordance expressions ($\mathcal{T}_t \cup \mathcal{R}_t$) in two stages (B.1, B.2), then applies a name-based well-formedness filter (B.4). The role $\operatorname{role}(p) \in \{\texttt{precondition}, \texttt{action}\}$ of a proposition $p$ is fixed by its position in $\phi_i$.

`extract_role_annotated_fragments` in `safe_orchestrate.py` assigns $\operatorname{role}(p)$. The formula is parsed into implication and biconditional pairs: a label on an antecedent or guard side receives the `precondition` role, whereas a label on a consequent side receives the `action` role. If a label appears on both sides, `precondition` takes precedence: a single grounding is reused at every occurrence, and the well-formedness filter (B.4) drops whichever pair the role does not fit, so keeping the guard and dropping the action fails safe, whereas the reverse would fire an actuator without its guard. Labels outside all extracted pairs receive no role and are grounded using lexical cues alone. The formal domain below is the reactive fragment supported by the extractor: conjunctions of implications and biconditionals.

### B.1 Stage 1: role-aware proposition-to-affordance mapping

**Signature.** For $p \in \operatorname{Prop}(\phi_i)$ and $r = \operatorname{role}(p)$, $\Gamma_i(p,r)$ returns a subset of $\mathcal{T}_t \cup \mathcal{R}_t$. The subset may be **empty** when no affordance matches (see B.3).

An LLM matcher (`mapping.py::get_grounding_for_fragments`, GPT-4.1, temperature 0) implements this function under the rules below. Before matching, `get_grounding_for_fragments` retrieves the available MCP tools through `get_tools()` and the available resources through `list_resources()`. Their identifiers and descriptions form the grounding domain $\mathcal{T}_t \cup \mathcal{R}_t$.

| $\operatorname{role}(p)$ | Grounds to | Admissible affordance kinds | Should not map to |
|---|---|---|---|
| `precondition` | an **observable affordance** | `get_*` or `has_*` property or status reader; sensor tool; event-stream resource URI `wot://<Thing>/events/<event>`; numeric comparison over such a reader (Stage 2) | actuator command; property write |
| `action` | an **executable affordance** | actuator command (e.g., `turnOn_*` or `startBeltForward`); `invokeaction_*`; property write | passive state reader (`get_*` or `has_*`) |
| *(no role)* | by lexical cue | command-like phrasing to an actuator; state-like phrasing to a reader | — |

**Additional rules.**

1. **State produced by an action.** A precondition label naming a state that an action would establish (e.g., `process_is_active`) is grounded to an expression containing the observable reader for that state and its expected value, rather than to the command that establishes the state.
2. **Set-valued propositions.** A label denoting several devices (e.g., "all ZigBee lamps") may return several identifiers $\{t_a,t_b,\ldots\}$. In a precondition, the result is used as the conjunction $t_a \land t_b \land \cdots$; in a consequent, it becomes a multi-action consequent that the prototype executes sequentially, one affordance after another (`execute_actions_if_preconditions_v2`). The actions do not execute concurrently. A multi-action consequent, whether produced from a set-valued label or an explicit conjunction of actions, also skips the Phase 2 SMT check. The executor sets `is_allowed = True` when `len(action_atoms) > 1` (`execute_actions_if_preconditions_v2`), so each action runs on the satisfied precondition alone.
3. **Partiality.** No code path fabricates an affordance. Section B.3 describes how the prototype handles an empty $\Gamma_i(p,r)$.

### B.2 Stage 2: numeric enrichment

When a proposition's natural-language fragment contains a numeric literal $n$ and a comparison cue, the base tool ID is decorated with an operator (`mapping.py::enrich_grounding_map_with_comparisons`):

| Cue tested in the fragment (case-insensitive substring) | Operator | Result |
|---|---|---|
| "exceed", "above", "greater" | `>` | `t_id > n` |
| "below", "less" | `<` | `t_id < n` |
| "equal" or the substring "is" | `==` | `t_id == n` |
| numeric literal present, no cue | — | `t_id` (treated as Boolean) |
| no numeric literal | — | `t_id` unchanged |

The base ID is the first whitespace-delimited token of the current mapping, so this step is idempotent. The value $n$ is matched as an unsigned decimal literal (`\d+(\.\d+)?`).

How a numeric threshold reaches Z3 depends on the form `nl2spec` emits for $G_f$, which is not fixed across runs.

- *Route A, enriched atom.* `nl2spec` emits a label (`temperature_exceeds_26`), and Stage 2 rewrites the grounded atom to the string `get_temperature > 26`. In checking, `get_current_sensor_state` evaluates $27.4 > 26$ once against the sampled reading; `alias_formula` then replaces the whole string with one alias (`v0`), which `_infer_var_types` types as a Z3 `Bool`, and `verify` asserts `v0 == BoolVal(<that value>)`. Z3 never sees the numbers, so it cannot relate this atom to another threshold on the same reader, and the check rests entirely on the one sampled value.
- *Route B, literal comparison.* `nl2spec` emits the operator inline (`get_temperature > 26`). `_infer_var_types` types a bare reader adjacent to `>`, `<`, or `==` as a Z3 `Real` and the solver does the numeric reasoning. Stage 2 does not fire; the `Real` branch applies only here, not to a Route A atom (a single aliased token, adjacent to nothing).

**Limitation.** Route A's cue detection is a hardcoded substring test over the table above; phrasings outside it ("over", "under", "at least", "at most", `>=`/`<=`, negation, ranges) are not handled, and only the first literal in the fragment is read, with its sign, exponent, and any unit ignored. Route B avoids this but depends on `nl2spec` emitting a well-formed inline comparison. Because `nl2spec` picks the route per run, the same intent can be checked either way. Structured extraction of the operator and threshold (by an LLM or a dedicated number-phrase parser) would cover these cases. The evaluation exercises only the phrasings in the table above.

### B.3 Grounding the whole formula 

$\Gamma_i^{*}$ applies $\Gamma_i$ to every proposition in the formula, leaving the connectives and temporal operators unchanged (paper §3.5). When $\Gamma_i(p,\operatorname{role}(p)) = \varnothing$, the prototype leaves $p$ in the formula verbatim rather than dropping it, inserting a placeholder, or rewriting it as $\mathrm{true}$. A raw label is not an admissible affordance, so the well-formedness filter (B.4) rejects the pair, and any label that still slips through is skipped at execution because no tool resolves to it.  Rewriting a missing guard to $\mathrm{true}$ would instead admit the action vacuously.

**Connective interpretation.** `ImplicationExtractor` (`ltl_parser.py`) forms rules only from top-level `->` and `<->` (paper §3.6); `AND`, `OR`, and `NOT` within the operands are handled as follows.

- `AND` or `OR` in a consequent: when the precondition holds, the executor invokes **every** action atom in the consequent. An `OR` consequent thus behaves like an `AND`; it is not a choice between actions.
- `NOT` on a consequent atom: the executor never invokes a negated action; separately, $V_g$ blocks an action when $\phi_g$ entails that its atom must be false (paper Case 3), provided the atom survives $T_r$.
- `<->`: extracted as both $(p,q)$ and $(q,p)$ (paper §3.6), so **both** operands land on an antecedent side and take the `precondition` role (§B intro). A biconditional therefore yields no reliable `condition -> action` rule from grounding; the evaluated tasks use implications only, and biconditional handling beyond the parser is not exercised.

### B.4 Well-formedness filter

The well-formedness filter is implemented by `safe_orchestrate.py::apply_semantic_wellformedness_filter` and `validate_grounded_pair`. After substitution, $\phi_g$ is parsed into precondition-action pairs (§C.1), and a pair $(\mathrm{pre},\mathrm{act})$ is retained only if:

- Every atom of $\mathrm{act}$ is an *action* identifier: A bare name that is not `get_*`, `has_*`, or a comparison (`is_action_expr`); and
- Every atom of $\mathrm{pre}$ is *observable*: It carries a comparison operator, or its name matches `wot://…`, `has_*`, or `get_(is|has|holding|objectPresence|presence|status)*` (`is_observable_boolean_expr`).

A Stage 2 (Route A) precondition passes the second check because Stage 2's `get_temperature > 26` is aliased to one token before this parse and its expansion carries the operator.

These are **name-based heuristics**: a pair is judged by the shape of its identifiers (prefix, or a `wot://` URI), not by whether those identifiers are among the affordances $B_{mcp}$ discovered ($\mathcal{T}_t \cup \mathcal{R}_t$). A well-formed but nonexistent name (e.g. `turnOn_missingDevice`) passes here and is caught only at execution, when `tool_map.get(id)` returns `None`. The possible outcomes are:

- some pairs valid, others rejected → $\phi_g$ is rebuilt as the conjunction of the surviving $(\mathrm{pre} \rightarrow \mathrm{act})$ pairs; the rejected pairs are returned and logged;
- **all** pairs rejected → the substituted formula is returned **unchanged**, with the nonempty rejected-pair list still returned and logged;
- the formula does not parse → the `try`/`except` around the parse swallows the exception and returns the substituted formula **unchanged** with **no** rejected pairs, since no pair was evaluated.

Downstream, `execute_actions_if_preconditions_v2` reparses $\phi_g$ and skips any consequent atom that is not an action identifier, so a formula with no valid action atom produces no candidate.

**Limitation: partial filtering is silent and can weaken Phase 2.** When a compound $\phi_g$ yields several pairs and only some are role-valid, the filter keeps the valid ones and rebuilds $\phi_g$ from them alone; the dropped pairs are only logged. In noninteractive use this executes part of the intent with no error surfaced. It also narrows the formula that $V_g$ Phase 2 reasons over (`MCPGuardrail` is built from the rebuilt $\phi_g$), so a dropped rule (for example a guard `obstacleDetected -> NOT startBelt` whose precondition failed to ground) is no longer available as a cross-rule constraint, and an action the full intent would have blocked can be admitted. Interactive review surfaces the rejected pairs; most evaluated goals are single-rule, so this is rarely triggered.

**Limitation: Route B comparisons are not validated here.** When the operator appears literally in the formula (Route B), `> n` remains in the text, which the §C.1 grammar cannot parse. B.4 then takes its "does not parse" branch: the pair is neither validated nor rejected, and the whole formula is dropped rather than checked pair by pair, so the goal produces no action. Only Route A comparisons reach the check; the reused tasks are Route A (§D.1), so this is not exercised.


## C. Temporal operator handling (§3.6, §3.10, §4.5)

$T_r$ reduces the grounded LTL-style formula to reactive precondition-action rules over the current-state snapshot $s_t$. $V_g$ therefore operates on the propositional part of $\phi_g$ that remains after $T_r$, and performs single-state consistency checking rather than trace-level model checking. The parser grammar (`ltl_parser.py`) contains **no** temporal operators, so every temporal token is removed before parsing.

### C.1 Reduction pipeline

1. `normalize_generated_formula` canonicalizes raw $G_f$ output: it joins multiline output with `AND`, collapses several reactive idioms, and rewrites indexed pseudo-operators emitted by the NL-to-spec model. For example, `F2(x)` and `X1(x)` become `x`, `(a U (X1 a))` becomes `a`, and residual `F`, `G`, or `X` tokens followed by a digit are deleted.
2. `strip_temporal_tokens` and `guardrail.py::strip_temporal_ops` delete leading `G`, `F`, `X`, or `U` tokens, with or without an opening parenthesis.
3. The residue is parsed by the Lark grammar, which supports the connectives `->`, `<->`, `&`, `|`, `!`, and `~`. `ImplicationExtractor` emits pairs: $A \rightarrow B$ yields $(A,B)$, whereas $A \leftrightarrow B$ yields $(A,B)$ and $(B,A)$. The operators `AND`, `OR`, and `NOT` are retained verbatim within $A$ and $B$.

### C.2 Per-operator handling

`G`, `F`, and `X` are removed and their operand is evaluated in the current cycle (§C.1), so the prototype provides no always-invariant, no liveness or deadline tracking, and no next-state semantics. Because $O_r$ re-runs a goal on each external invocation, a `G`-derived rule is nonetheless rechecked every cycle, and nested temporal structure under `G` is flattened during normalization. `U` is deleted lexically (special case: `(a U (Xk a))` collapses to `a`), usually leaving two adjacent operands that fail to parse (§D.2). Bounded or timed operators (`F<=k`, timed `U`, "for k seconds") are not represented; a duration is honored only when it maps to a parameter of an executable affordance (paper §4.5).

**Limitation: no trace-level temporal semantics.** There is no temporal validator or explicit "temporal error": an unhandled construct is silently absorbed during normalization or token stripping (§C.1), or leaves a residue that fails to parse or fails `validate_grounded_pair` (§B.4, §D.2). The goal then performs no action as a downstream consequence rather than by explicit rejection. Duration-based requirements are reliable only when they map to a parameter of an executable affordance; trace-level temporal correctness is outside the scope of $V_g$ and remains future work (paper §4.5).


## D. Worked example (§3.5, §3.6)

### D.1 Supported example: AC control

For the *AC Control* task (paper Table 1), consider the intent *"I want the air conditioner to turn on if the temperature exceeds 26 degrees Celsius. Turn it off if the temp is below 26 degrees."*

**Decomposition ($D_{am}$).** The decomposer produces two atomic goals. The first is *"turn on the air conditioner if the temperature exceeds 26 degrees."*

**Generation ($G_f$).** The following is a representative LTL-style formula; the NL-to-spec step is stochastic, and the label names are abbreviated:

$$
\mathbf{G}\bigl(\texttt{temperature\_exceeds\_26} \rightarrow \texttt{turn\_on\_ac}\bigr).
$$

**Role assignment.** Because `temperature_exceeds_26` appears on the antecedent side, it receives the `precondition` role. Because `turn_on_ac` appears on the consequent side, it receives the `action` role.

**Stage 1 mapping ($\Gamma_i$).**

```
temperature_exceeds_26  (precondition)  |->  get_temperature      # observable reader
turn_on_ac              (action)        |->  turnOn_ac            # actuator command
```

**Stage 2 enrichment.** The fragment "temperature exceeds 26 degrees" contains the literal `26` and the cue "exceed," producing the following enriched mapping:

```
temperature_exceeds_26  |->  get_temperature > 26
```

**Grounded formula ($\Gamma_i^{*}$).** The structure is unchanged, and the atoms are substituted as follows:

$$
\mathbf{G}\bigl((\texttt{get\_temperature} > 26) \rightarrow \texttt{turnOn\_ac}\bigr).
$$

**Temporal resolution ($T_r$).** $T_r$ removes `G`, parses the residue, and extracts the following pair:

$$
\bigl(\texttt{get\_temperature} > 26,\;\texttt{turnOn\_ac}\bigr).
$$

**Runtime ($O_r$ + $V_g$).** $O_r$ reads `get_temperature` as `27.4` and precomputes `27.4 > 26` as `true`. `alias_formula` then maps each grounded expression to a typed Z3 variable,

$$
(\texttt{get\_temperature} > 26) \;\mapsto\; v_0\ (\texttt{Bool}), \qquad \texttt{turnOn\_ac} \;\mapsto\; v_1\ (\texttt{Bool}),
$$

so for the SMT step $V_g$ encodes the grounded formula as $(v_0 \rightarrow v_1)$ with $v_0$ bound to the precomputed comparison value. $V_g$ checks $\operatorname{SAT}\bigl((v_0 \rightarrow v_1) \land (v_0 = \mathrm{true}) \land (v_1 = \mathrm{true})\bigr)$, where the last term asserts the candidate action itself (the paper's $t_i = \mathrm{true}$ hypothesis, not a precondition). The formula is satisfiable, so `turnOn_ac` is admitted. For this lone implication the check reduces to the Phase 1 condition; asserting $v_1$ only blocks an action when another rule or a constraint $C$ makes it unsatisfiable (paper Cases 3–4). If the reading were `24.0`, then $v_0 = \mathrm{false}$, and the precondition would fail in Phase 1 before the SMT step.

### D.2 Unsupported example: timed alarm control

For the *Alarm Ringing* task (paper Table 1), consider a timed intent such as *"maintain the temperature for 30 seconds after the alarm."* $G_f$ may emit a bounded eventuality or an incomplete *until*, for example:

$$
\mathbf{G}\bigl(\texttt{alarm\_triggered} \rightarrow (\texttt{maintain\_temperature}\,\mathbf{U}\,\texttt{timeout\_30s})\bigr).
$$

`normalize_generated_formula` and `strip_temporal_tokens` delete `G` and `U`, leaving `alarm_triggered -> (maintain_temperature timeout_30s)`. The consequent then contains two atoms with no connective between them. This expression is invalid under the Lark grammar (§C.1), so parsing raises an exception, and the substituted formula is returned unchanged (§B.4, "does not parse" branch). Consequently, no precondition-action rule is derived for this goal. A duration is honored only when it can be passed as a parameter of an executable affordance, such as an actuator that accepts a hold time.


## E. Failure handling not covered above (§3.10, §4.5)

Sections A–D give each stage's checks. Two stages are not covered there.

**Argument synthesis (`synthesize_action_args`, GPT-4.1).** For a parameterized tool, an LLM produces the call arguments against the tool's JSON schema. The reply is `json.loads`-parsed and merged over schema-derived defaults (`build_tool_args`); there is no schema validation, and a parse failure falls back to the defaults.

**MCP invocation and after.** The tool result is logged but not inspected (no postcondition read, rollback, retry, or timeout), and a call exception aborts the run.

**Limitation: no recovery, no post-execution check.** A nonrecoverable failure at any stage halts the goal with no action (paper §3.1); repair, retry, and reprompting are not implemented. A well-formed but semantically wrong formula, grounding, or argument value is not detected and can reach invocation, and hazards arising during or after actuation are out of scope (paper §4.5).


## F. Concurrency and interleavings (§4.5)

Paper §4.5 states the runtime scope; the prototype specifics are: `run_single_goal` reads state once (`get_current_sensor_state`) before its pair loop and never resamples: not between pairs, between the actions of a multi-action consequent, or after an action fires. The only forward reasoning is the one-step hypothetical inside `MCPGuardrail.verify` (`next_state[action] = True`) for the single action under check. The prototype runs one pass per goal with no internal loop, so a rejected action is reconsidered only on the next external invocation. This shared snapshot is sound for the evaluated tasks because every multi-pair goal (AC on/off, coupled greenhouse rules) pairs mutually exclusive external preconditions. Resampling the relevant observables before each pair is a small, self-contained change, deferred only to keep the reported configuration fixed.

**Limitation.** A goal whose pairs have runtime data dependencies (the first pair's action changes what the second reads) is evaluated against stale state. External state mutation during a pass is undetected, and a new event does not preempt an ordered sequence in progress. These need interleaving-aware checking or an explicit scheduler; per-pair resampling alone would not address them.
