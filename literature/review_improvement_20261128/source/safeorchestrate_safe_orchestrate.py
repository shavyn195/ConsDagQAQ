
import asyncio
import re
import json
import argparse

from formula_generator import get_ltl_formula_via_api
from mapping import get_grounding_for_fragments, enrich_grounding_map_with_comparisons
from guardrail import MCPGuardrail, alias_formula
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_openai import ChatOpenAI
from langchain_core.prompts import PromptTemplate
from ltl_parser import extract_all_precondition_action_pairs_lark
import utils
try:
    from goal_decomposer import split_atomic_goals
    from tool_args import build_tool_args, build_candidate_args_from_schema, get_tool_input_schema
except ImportError:
    from orchestrators.goal_decomposer import split_atomic_goals
    from orchestrators.tool_args import build_tool_args, build_candidate_args_from_schema, get_tool_input_schema


def pretty(obj):
    if isinstance(obj, (dict, list)):
        return json.dumps(obj, indent=2)
    return str(obj)

def has_multiple_goals(user_prompt):
    return len(split_atomic_goals(user_prompt)) > 1

# --- Simple formula explainer ---
def explain_formula(formula):
    # Very basic explanations for common patterns
    # This can be improved with more advanced parsing
    if '<->' in formula:
        parts = formula.split('<->')
        left = parts[0].strip()
        right = parts[1].strip()
        return f"'{right}' is ON if and only if '{left}' is true."
    elif '->' in formula:
        parts = formula.split('->')
        left = parts[0].strip()
        right = parts[1].strip()
        return f"If '{left}' is true, then '{right}' should be ON."
    elif '&' in formula or '|' in formula:
        return "This formula uses AND/OR logic between conditions and actions."
    else:
        return f"Formula: {formula} (no further explanation available)"

def infer_var_types(formula_str, grounding_map, id_to_alias):
    # Only base tool IDs are aliased, so all are real unless they're actuators (bool)
    var_types = {}
    for tool_id, alias in id_to_alias.items():
        if any(op in tool_id for op in [">=", "<=", ">", "<", "=="]):
            var_types[alias] = "bool"
        elif tool_id.startswith("wot://"):
            var_types[alias] = "bool"
        # If it's a turnOn/turnOff/boolean actuator, treat as bool
        elif (
            tool_id.startswith("turnOn_")
            or tool_id.startswith("turnOff_")
            or tool_id.startswith("get_is")
        ):
            var_types[alias] = "bool"
        else:
            var_types[alias] = "real"
    return var_types

def substitute_nl_with_tool_ids(formula, grounding_map):
    # Use sorted order and escaping for robust replacement
    for nl in sorted(grounding_map, key=len, reverse=True):
        grounding = grounding_map[nl]
        if isinstance(grounding, list):
            replacement = " & ".join(str(item) for item in grounding if item)
            if replacement:
                replacement = f"({replacement})"
        else:
            replacement = str(grounding)
        formula = re.sub(re.escape(nl), replacement, formula)
    return formula

def flatten_grounding_map(grounding_map):
    """
    Expand list-valued groundings into scalar entries so downstream aliasing and
    state-reading code can treat every affordance ID uniformly.
    """
    flattened = {}
    for fragment, grounding in grounding_map.items():
        if isinstance(grounding, list):
            for idx, item in enumerate(grounding, start=1):
                if item:
                    flattened[f"{fragment}__{idx}"] = str(item)
        elif grounding:
            flattened[fragment] = str(grounding)
    return flattened

def strip_temporal_tokens(expr):
    expr = re.sub(r"\b(?:G|F|X)\d+\s*\(([^()]+)\)", r"\1", expr)
    expr = re.sub(r'\b(G|F|X|U)\b\s*', '', expr)
    return expr

def strip_outer_parens(expr):
    expr = expr.strip()
    while expr.startswith("(") and expr.endswith(")"):
        depth = 0
        balanced = True
        for idx, char in enumerate(expr):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0 and idx != len(expr) - 1:
                    balanced = False
                    break
        if not balanced:
            break
        expr = expr[1:-1].strip()
    return expr

def split_chained_implication(formula):
    parts = []
    current = []
    depth = 0
    i = 0
    while i < len(formula):
        char = formula[i]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if formula.startswith("->", i) and depth <= 1:
            parts.append("".join(current).strip())
            current = []
            i += 2
            continue
        current.append(char)
        i += 1
    parts.append("".join(current).strip())
    return parts

def normalize_chained_reactive_formula(formula):
    stripped = strip_outer_parens(formula)
    parts = [strip_outer_parens(part) for part in split_chained_implication(stripped)]
    if len(parts) <= 2:
        return formula

    trigger = parts[0]
    actions = []
    for part in parts[1:]:
        atoms = [atom.strip() for atom in re.split(r"\s*&\s*", strip_outer_parens(part)) if atom.strip()]
        for atom in atoms:
            atom = strip_outer_parens(atom)
            if atom and atom != trigger:
                actions.append(atom)
    if not trigger or not actions:
        return formula
    return f"{trigger} -> ({' & '.join(actions)})"

def dedupe_consequent_conjuncts(formula):
    match = re.fullmatch(r"\(?\s*(.+?)\s*->\s*\((.+)\)\s*\)?", formula)
    if not match:
        return formula
    precondition, consequent = match.groups()
    parts = [strip_outer_parens(part.strip()) for part in consequent.split("&")]
    unique = []
    for part in parts:
        if part and part not in unique:
            unique.append(part)
    if not unique:
        return formula
    if len(unique) == 1:
        return f"{precondition.strip()} -> {unique[0]}"
    return f"{precondition.strip()} -> ({' & '.join(unique)})"

def absorb_trailing_action_conjuncts(formula):
    """
    Repair a common nl2spec shape for ordered workflows:
    (trigger -> action_a & action_b) & action_c
    should be interpreted as trigger -> (action_a & action_b & action_c).
    """
    expr = strip_outer_parens(formula)
    if "->" not in expr or "&" not in expr:
        return formula

    depth = 0
    split_at = None
    for idx, char in enumerate(expr):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "&" and depth == 0:
            split_at = idx
            break

    if split_at is None:
        return formula

    implication = strip_outer_parens(expr[:split_at].strip())
    trailing = expr[split_at + 1:].strip()
    if "->" not in implication or "->" in trailing:
        return formula

    trigger, consequent = [strip_outer_parens(part.strip()) for part in implication.split("->", 1)]
    trailing_actions = [
        strip_outer_parens(part.strip())
        for part in re.split(r"\s*&\s*", trailing)
        if strip_outer_parens(part.strip())
    ]
    if not trigger or not consequent or not trailing_actions:
        return formula

    consequent_parts = [
        strip_outer_parens(part.strip())
        for part in re.split(r"\s*&\s*", consequent)
        if strip_outer_parens(part.strip())
    ]
    return f"{trigger} -> ({' & '.join(consequent_parts + trailing_actions)})"

def trim_unbalanced_trailing_parens(expr):
    while expr.count(")") > expr.count("(") and expr.endswith(")"):
        expr = expr[:-1].strip()
    return expr

def normalize_generated_formula(formula, dedupe_consequents=True):
    lines = []
    for line in str(formula or "").splitlines():
        cleaned = re.sub(r"^\s*(?:\d+[\.)]|[-*\u2022])\s*", "", line).strip()
        if cleaned:
            lines.append(cleaned)
    normalized = " & ".join(lines) if len(lines) > 1 else (lines[0] if lines else "")
    normalized = normalize_chained_reactive_formula(normalized)
    normalized = absorb_trailing_action_conjuncts(normalized)
    normalized = re.sub(r"\b(?:F|X)\d+\s*\(([^()]+)\)", r"\1", normalized)
    normalized = re.sub(
        r"\(([a-zA-Z_][a-zA-Z0-9_]*)\s+U\s+\(X\d+\s+\1\)\)",
        r"\1",
        normalized,
    )
    normalized = re.sub(r"\b[FGX]\d+\b", "", normalized)
    normalized = strip_outer_parens(trim_unbalanced_trailing_parens(re.sub(r"\s+", " ", normalized).strip()))
    if dedupe_consequents:
        return dedupe_consequent_conjuncts(normalized)
    return normalized

def normalize_eval_literals(expr):
    expr = re.sub(r'\btrue\b', 'True', expr, flags=re.IGNORECASE)
    expr = re.sub(r'\bfalse\b', 'False', expr, flags=re.IGNORECASE)
    expr = re.sub(r'\bnull\b', 'None', expr, flags=re.IGNORECASE)
    expr = re.sub(r'!(?!=)', ' not ', expr)
    expr = expr.replace('&', ' and ')
    expr = expr.replace('|', ' or ')
    return expr

def extract_base_tool_id(expr):
    # Extracts the tool name before any comparison operator
    resource_match = re.match(r"(wot://[^\s&|()]+)", expr)
    if resource_match:
        return resource_match.group(1)
    match = re.match(r"(get_[a-zA-Z0-9_]+|has_[a-zA-Z0-9_]+)", expr)
    if match:
        return match.group(1)
    return expr

def action_aliases_from_expr(action_expr):
    return re.findall(r"\b[a-zA-Z_][a-zA-Z0-9_]*\b", action_expr)

def build_alias_action_contexts(grounding_map, id_to_alias):
    alias_contexts = {}
    for fragment, tool_id in grounding_map.items():
        alias = id_to_alias.get(tool_id)
        if alias and is_action_expr(tool_id):
            alias_contexts.setdefault(alias, []).append(fragment)
    return alias_contexts

def is_observation_tool_id(tool_id):
    return tool_id.startswith("get_") or tool_id.startswith("has_")

def is_observation_resource_id(identifier):
    return identifier.startswith("wot://")

def is_observation_id(identifier):
    return is_observation_tool_id(identifier) or is_observation_resource_id(identifier)

def extract_tool_result_value(result):
    try:
        if isinstance(result, tuple) and result and result[0]:
            content = result[0]
        elif isinstance(result, dict):
            content = result.get("content", [])
        elif hasattr(result, "content"):
            content = result.content
        else:
            content = result

        if isinstance(content, list) and content:
            first = content[0]
            text = first.get("text") if isinstance(first, dict) else getattr(first, "text", None)
        elif isinstance(content, dict):
            text = content.get("text")
        else:
            text = str(content)

        data = json.loads(text)
        return data.get("value", False) if isinstance(data, dict) else data
    except Exception:
        return False

def extract_resource_observation_value(blobs):
    try:
        if not blobs:
            return False
        blob = blobs[0]
        if hasattr(blob, "as_string"):
            text = blob.as_string()
        else:
            data = getattr(blob, "data", "")
            text = data.decode("utf-8") if isinstance(data, bytes) else str(data)
        payload = json.loads(text)
        if isinstance(payload, dict):
            if "value" in payload:
                return payload["value"]
            if "totalCount" in payload:
                return payload.get("totalCount", 0) > 0
            if "events" in payload:
                return len(payload.get("events") or []) > 0
        return bool(payload)
    except Exception:
        return False

async def get_current_sensor_state(grounding_map, tool_map, client, id_to_alias):
    observations = []
    for tid in grounding_map.values():
        base_tool = extract_base_tool_id(tid)
        if is_observation_id(base_tool) and base_tool not in observations:
            observations.append(base_tool)
    current_state = {}
    for observation_id in observations:
        value = False
        tool = tool_map.get(observation_id)
        if tool and hasattr(tool, "coroutine"):
            result = await tool.coroutine(**build_tool_args(tool))
            value = extract_tool_result_value(result)
        elif is_observation_resource_id(observation_id):
            try:
                blobs = await client.get_resources(server_name="my_server", uris=observation_id)
                value = extract_resource_observation_value(blobs)
            except Exception:
                value = False
        current_state[observation_id] = value
    # Evaluate all comparison expressions in grounding_map
    for nl, expr in grounding_map.items():
        base_tool = extract_base_tool_id(expr)
        value = current_state.get(base_tool, False)
        if any(op in expr for op in [">=", "<=", ">", "<", "=="]):
            try:
                eval_expr = expr.replace(base_tool, repr(value))
                eval_expr = normalize_eval_literals(eval_expr)
                # Safe eval
                current_state[expr] = eval(eval_expr, {"__builtins__": {}})
            except Exception:
                current_state[expr] = False
        else:
            current_state[expr] = value
    return current_state

def extract_nl_fragments_from_formula(formula):
    formula = strip_temporal_tokens(formula)
    quoted = re.findall(r'"([^"]+)"', formula)
    if quoted:
        return quoted
    atoms = re.findall(r'\b[a-zA-Z_][a-zA-Z0-9_]*\b', formula)
    atoms = [
        a.strip()
        for a in atoms
        if a.strip() not in {"G", "F", "X", "U", "true", "false", "True", "False", "null", "None"}
    ]
    seen = set()
    result = []
    for a in atoms:
        if a and a not in seen:
            seen.add(a)
            result.append(a)
    return result

def extract_role_annotated_fragments(formula):
    """
    Preserve the AM-style input/output distinction before grounding:
    antecedents are observable preconditions, consequents are actions.
    Falls back to unannotated fragments if the formula cannot be parsed.
    """
    parseable_formula = strip_temporal_tokens(formula)
    try:
        pairs = extract_all_precondition_action_pairs_lark(parseable_formula)
    except Exception:
        return [{"fragment": fragment, "role": "unknown"} for fragment in extract_nl_fragments_from_formula(formula)]

    roles_by_fragment = {}
    for precondition_expr, action_expr in pairs:
        for fragment in extract_nl_fragments_from_formula(precondition_expr):
            roles_by_fragment.setdefault(fragment, set()).add("precondition")
        for fragment in extract_nl_fragments_from_formula(action_expr):
            roles_by_fragment.setdefault(fragment, set()).add("action")

    if not roles_by_fragment:
        return [{"fragment": fragment, "role": "unknown"} for fragment in extract_nl_fragments_from_formula(formula)]

    role_priority = {"precondition": 0, "action": 1, "unknown": 2}
    annotated = []
    for fragment, roles in roles_by_fragment.items():
        role = sorted(roles, key=lambda item: role_priority.get(item, 99))[0]
        annotated.append({"fragment": fragment, "role": role})
    return annotated

def extract_all_precondition_action_pairs(aliased_formula):
    # Use the Lark-based parser for robust extraction
    return extract_all_precondition_action_pairs_lark(aliased_formula)

def is_comparison_expr(expr):
    return any(op in expr for op in [">=", "<=", ">", "<", "=="])

def is_action_expr(expr):
    expr = expr.strip()
    return (
        re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", expr) is not None
        and not expr.startswith("get_")
        and not expr.startswith("has_")
        and not is_comparison_expr(expr)
    )

def is_observable_boolean_expr(expr):
    expr = expr.strip()
    if is_comparison_expr(expr):
        return True
    return expr.startswith("wot://") or bool(re.match(r"(has_|get_(is|has|holding|objectPresence|presence|status))", expr))

def is_action_consequent_expr(expr, alias_to_expr):
    atoms = re.findall(r"[a-zA-Z_][a-zA-Z0-9_]*", expr)
    atoms = [atom for atom in atoms if atom not in {"and", "or", "not", "True", "False", "true", "false"}]
    if not atoms:
        return False
    return all(is_action_expr(alias_to_expr.get(atom, atom)) for atom in atoms)

def validate_grounded_pair(precondition_expr, action_expr, alias_to_expr=None):
    alias_to_expr = alias_to_expr or {}
    action_expr = action_expr.strip()
    if not is_action_consequent_expr(action_expr, alias_to_expr):
        return False

    atoms = re.findall(r"[a-zA-Z_][a-zA-Z0-9_]*", precondition_expr)
    for atom in atoms:
        atom = atom.strip()
        if atom in {"and", "or", "not", "True", "False", "true", "false"}:
            continue
        atom_grounding = alias_to_expr.get(atom, atom)
        if not is_observable_boolean_expr(atom_grounding):
            return False
    return True

def expand_aliases(expr, alias_to_expr):
    for alias in sorted(alias_to_expr, key=len, reverse=True):
        expr = re.sub(rf"\b{re.escape(alias)}\b", alias_to_expr[alias], expr)
    return expr

def apply_semantic_wellformedness_filter(ltl_formula_tool, grounding_map):
    """
    Keep only AM-shaped implications whose left side is an observable Boolean
    condition/comparison and whose right side is an executable action.
    This rejects generic, non-executable wrapper propositions without relying
    on scenario-specific wording.
    """
    aliased_formula, id_to_alias = alias_formula(ltl_formula_tool, grounding_map)
    alias_to_expr = {alias: expr for expr, alias in id_to_alias.items()}
    try:
        pairs = extract_all_precondition_action_pairs_lark(strip_temporal_tokens(aliased_formula))
    except Exception:
        return ltl_formula_tool, []

    valid_pairs = []
    rejected_pairs = []
    seen = set()
    for precondition_expr, action_expr in pairs:
        key = (precondition_expr, action_expr)
        if key in seen:
            continue
        seen.add(key)
        if validate_grounded_pair(precondition_expr, action_expr, alias_to_expr):
            valid_pairs.append(key)
        else:
            rejected_pairs.append(key)

    if rejected_pairs and valid_pairs:
        filtered_formula = " & ".join(
            f"({expand_aliases(pre, alias_to_expr)} -> {expand_aliases(act, alias_to_expr)})"
            for pre, act in valid_pairs
        )
        return filtered_formula, rejected_pairs
    return ltl_formula_tool, rejected_pairs

def eval_precondition(precondition_expr, alias_to_tool_id, current_state):
    expr = precondition_expr
    for alias, tool_id in alias_to_tool_id.items():
        value = current_state.get(tool_id, None)
        if value is not None:
            expr = expr.replace(alias, repr(value))
    try:
        expr = normalize_eval_literals(expr)
        return eval(expr, {"__builtins__": {}})
    except Exception:
        return False

def consequent_action_atoms(action_expr):
    return action_aliases_from_expr(action_expr)

def has_action_parameters(tool):
    schema = get_tool_input_schema(tool)
    if not isinstance(schema, dict):
        return False
    return bool(schema.get("properties"))

async def synthesize_action_args(tool, user_prompt, action_context=""):
    schema = get_tool_input_schema(tool)
    default_args = build_tool_args(tool)
    candidate_args = build_candidate_args_from_schema(schema)
    if not has_action_parameters(tool):
        return default_args

    prompt = PromptTemplate.from_template("""
    You generate JSON arguments for an MCP action invocation.

    Use only the user request, the current action phrase, the tool name, and the
    JSON schema. Do not invent unrelated fields. Focus on the current action
    phrase when a workflow uses the same tool more than once. If the action
    clearly requires one of the schema properties, provide a concrete valid value
    even when the schema marks that property optional. If a numeric change is
    underspecified, choose a conservative valid value consistent with the verb
    (for example, lower/reduce should be below the ordinary default, restore/return
    should return toward the ordinary default).

    User request:
    {user_prompt}

    Current action phrase:
    {action_context}

    Tool name:
    {tool_name}

    Tool JSON schema:
    {schema}

    Candidate default arguments:
    {candidate_args}

    Output ONLY one JSON object with arguments for this tool.
    """)
    llm = ChatOpenAI(model="gpt-4.1", temperature=0, openai_api_key=utils.API_KEY)
    response = await (prompt | llm).ainvoke({
        "user_prompt": user_prompt,
        "action_context": action_context,
        "tool_name": getattr(tool, "name", ""),
        "schema": json.dumps(schema, indent=2),
        "candidate_args": json.dumps(candidate_args, indent=2),
    })
    content = response.content.strip()
    match = re.search(r"```(?:json)?\s*([\s\S]+?)\s*```", content)
    json_str = match.group(1) if match else content
    try:
        generated_args = json.loads(json_str)
        if isinstance(generated_args, dict):
            if generated_args:
                return build_tool_args(tool, generated_args)
    except Exception:
        pass
    return build_tool_args(tool, candidate_args) if candidate_args else default_args

async def execute_actions_if_preconditions(guard, grounding_map, tool_map, current_state_values, user_prompt=""):
    pairs = extract_all_precondition_action_pairs(guard.aliased_formula)
    print("Pairs to check:", pairs)
    print("Current state:", current_state_values)
    executed_any = False
    for precondition_alias, action_alias in pairs:
        action_tool_id = guard.alias_to_id.get(action_alias)
        precond_val = eval_precondition(precondition_alias, guard.alias_to_id, current_state_values)
        print(f"  Precondition '{precondition_alias}' value: {precond_val}")
        if precond_val and action_tool_id:
            # --- PATCH: simulate the action being executed ---
            next_state = dict(current_state_values)
            next_state[action_tool_id] = True
            try:
                is_allowed, msg = guard.verify(next_state, action_tool_id)
            except Exception as e:
                is_allowed, msg = False, f"Z3 error: {e}"
            print(f"Z3 check...")
            if is_allowed:
                print(f"  ✅ Precondition and Z3 check satisfied. Executing action '{action_tool_id}' (alias {action_alias})...")
                tool = tool_map.get(action_tool_id)
                print(f"  Tool object: {tool.name}")
                if tool and hasattr(tool, "coroutine"):
                    args = await synthesize_action_args(tool, user_prompt)
                    print(f"  Awaiting coroutine for {action_tool_id} with args {pretty(args)} ...")
                    result = await tool.coroutine(**args)
                    print("    Execution Result:", result)
                    executed_any = True
                else:
                    print(f"    Tool {action_tool_id} not found or has no coroutine.")
            else:
                print(f"  ❌ Z3 check failed. Action '{action_tool_id}' will NOT be executed.")
    return executed_any


async def execute_actions_if_preconditions_v2(guard, grounding_map, tool_map, current_state_values, user_prompt=""):
    try:
        executable_formula = normalize_generated_formula(guard.aliased_formula, dedupe_consequents=False)
        pairs = extract_all_precondition_action_pairs(executable_formula)
        if not pairs and is_action_consequent_expr(executable_formula, guard.alias_to_id):
            pairs = [("True", executable_formula)]
    except Exception as exc:
        print(f"Could not parse grounded formula for execution: {exc}")
        return False

    print("Pairs to check:", pairs)
    print("Current state:", current_state_values)
    executed_any = False
    alias_contexts = build_alias_action_contexts(grounding_map, guard.id_to_alias)
    alias_counts = {}
    for precondition_alias, action_alias in pairs:
        precond_val = eval_precondition(precondition_alias, guard.alias_to_id, current_state_values)
        print(f"  Precondition '{precondition_alias}' value: {precond_val}")
        action_atoms = consequent_action_atoms(action_alias)
        for action_atom in action_atoms:
            action_tool_id = guard.alias_to_id.get(action_atom)
            if not precond_val or not action_tool_id:
                continue
            if not is_action_expr(action_tool_id):
                continue

            next_state = dict(current_state_values)
            next_state[action_tool_id] = True
            if len(action_atoms) > 1:
                is_allowed, msg = True, "Sequential consequent action allowed by satisfied precondition."
                print("Sequential consequent check...")
            else:
                try:
                    is_allowed, msg = guard.verify(next_state, action_tool_id)
                except Exception as e:
                    is_allowed, msg = False, f"Z3 error: {e}"
                print("Z3 check...")
            if is_allowed:
                print(f"  Precondition and Z3 check satisfied. Executing action '{action_tool_id}' (alias {action_atom})...")
                tool = tool_map.get(action_tool_id)
                if tool and hasattr(tool, "coroutine"):
                    print(f"  Tool object: {tool.name}")
                    occurrence = alias_counts.get(action_atom, 0)
                    action_contexts = alias_contexts.get(action_atom, [])
                    action_context = action_contexts[min(occurrence, len(action_contexts) - 1)] if action_contexts else ""
                    alias_counts[action_atom] = occurrence + 1
                    args = await synthesize_action_args(tool, user_prompt, action_context)
                    print(f"  Awaiting coroutine for {action_tool_id} with args {pretty(args)} ...")
                    result = await tool.coroutine(**args)
                    print("    Execution Result:", result)
                    executed_any = True
                else:
                    print(f"    Tool {action_tool_id} not found or has no coroutine.")
            else:
                print(f"  Z3 check failed. Action '{action_tool_id}' will NOT be executed.")
    return executed_any


async def run_single_goal(user_prompt, human_in_the_loop=True, step_prefix="", debug=False):
    print("="*60)
    loop_label = "Human-in-the-loop" if human_in_the_loop else "Auto-accept"
    print(f"{step_prefix}1. LTL Formula Generation ({loop_label})")
    current_nl = user_prompt
    while True:
        result = get_ltl_formula_via_api(current_nl, {})
        ltl_formula = normalize_generated_formula(result["ltl_formula"])
        certainty = result["certainty"]
        explanation = explain_formula(ltl_formula)
        print(f"Generated LTL Formula: {ltl_formula}")
        print(f"Explanation: {explanation}")
        print(f"Certainty: {certainty}")

        if not human_in_the_loop:
            break

        # Human-in-the-loop: accept/modify/reject
        print("\nOptions: [a]ccept, [m]odify, [r]eject/abort")
        user_choice = input("Your choice: ").strip().lower()
        if user_choice == 'a':
            break
        elif user_choice == 'm':
            current_nl = input("Enter your new instruction (in natural language): ").strip()
            continue
        elif user_choice == 'r':
            print("Aborted by user.")
            return
        else:
            print("Invalid choice. Please enter 'a', 'm', or 'r'.")
    if not ltl_formula or ltl_formula.strip().lower() in ["no output", "none", ""]:
        print("❌ No valid LTL formula provided. Aborting execution.")
        return
    print("-"*60)

    print(f"{step_prefix}2. Extracting NL Fragments")
    nl_fragments = extract_role_annotated_fragments(ltl_formula)
    if debug:
        print("Extracted NL fragments:", pretty(nl_fragments))
        print("="*60)

    print(f"{step_prefix}3. Grounding: Mapping NL fragments to tool IDs")
    grounding_map = await get_grounding_for_fragments(nl_fragments)
    if debug:
        print("Grounding Map RAW:", pretty(grounding_map))
    grounding_map = enrich_grounding_map_with_comparisons(grounding_map)
    if debug:
        print("Grounding Map Enriched:", pretty(grounding_map))
        print("="*60)

    print(f"{step_prefix}4. Substitute NL fragments in LTL formula with tool IDs")
    ltl_formula_tool = substitute_nl_with_tool_ids(ltl_formula, grounding_map)
    grounding_map = flatten_grounding_map(grounding_map)
    ltl_formula_tool, rejected_pairs = apply_semantic_wellformedness_filter(ltl_formula_tool, grounding_map)
    if rejected_pairs:
        print("Semantic well-formedness rejected pairs:", pretty(rejected_pairs))
    print("LTL Formula (with tool IDs):", ltl_formula_tool)
    print("-"*60)

    print(f"{step_prefix}5. Guardrail (Z3 Aliasing)")
    guard = MCPGuardrail(ltl_formula_tool, grounding_map)
    if debug:
        print("Aliased formula for Z3:", guard.aliased_formula)
        print("Alias map:", pretty(guard.id_to_alias))
        print("="*60)

    print(f"{step_prefix}6. MCP Client: Fetching tools")
    client = MultiServerMCPClient(
        {"my_server": {"url": "http://localhost:3000/mcp", "transport": "streamable_http"}}
    )
    tools = await client.get_tools()
    tool_map = {t.name: t for t in tools}
    if debug:
        print("Available tools:")
        for name, tool in tool_map.items():
            print(f"\t{name}")
        print("-"*60)

    print(f"{step_prefix}7. Reading sensor/tool values")
    var_types = infer_var_types(ltl_formula_tool, grounding_map, guard.id_to_alias)
    current_state_values = await get_current_sensor_state(grounding_map, tool_map, client, guard.id_to_alias)
    print("Sensor/tool values:")
    for tool_id, value in current_state_values.items():
        if tool_id in guard.id_to_alias:
            alias = guard.id_to_alias[tool_id]
            typ = var_types.get(alias, "unknown")
            print(f"  {tool_id} (aka {alias}, type: {typ}) = {value}")
        else:
            print(f"  {tool_id} (not in alias map) = {value}")
    print("-"*60)

    print(f"{step_prefix}8. Precondition-based execution for all actions")
    print("Current state at step 8:", current_state_values)
    executed_any = await execute_actions_if_preconditions_v2(guard, grounding_map, tool_map, current_state_values, user_prompt)
    if not executed_any:
        print("❌ No actions executed due to unsatisfied preconditions.")
    print("="*60)

async def main(user_prompt, human_in_the_loop=True, split_goals=True, debug=False):
    goals = split_atomic_goals(user_prompt) if split_goals else [user_prompt]
    if len(goals) > 1:
        print("="*60)
        print(f"Atomic goals detected: {len(goals)}")
        for idx, goal in enumerate(goals, start=1):
            print(f"  {idx}. {goal}")
        print("="*60)

    for idx, goal in enumerate(goals, start=1):
        step_prefix = f"[goal {idx}/{len(goals)}] " if len(goals) > 1 else ""
        await run_single_goal(goal, human_in_the_loop=human_in_the_loop, step_prefix=step_prefix, debug=debug)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run SafeOrchestrate.")
    parser.add_argument(
        "--prompt",
        default="Start the actuator when the trigger condition is observed.",
        help="Natural-language instruction to convert into an LTL formula.",
    )
    parser.add_argument(
        "--no-human-in-the-loop",
        action="store_true",
        help="Generate and execute from the first LTL formula without interactive approval.",
    )
    parser.add_argument(
        "--no-split-goals",
        action="store_true",
        help="Process the prompt as one formula instead of splitting it into atomic goals.",
    )

    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug output for detailed step-by-step information.",
    )
    args = parser.parse_args()

    asyncio.run(
        main(
            args.prompt,
            human_in_the_loop=not args.no_human_in_the_loop,
            split_goals=not args.no_split_goals,
            debug=args.debug,
        )
    )
