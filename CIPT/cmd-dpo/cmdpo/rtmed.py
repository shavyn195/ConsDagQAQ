"""CM-DPO §4 / App.13. API candidates, never populated from the procedural winner."""
import json
import re

from . import retail, schema, synthesis, verifier


def propose(domain, seed, client, mode="minimal", *, replay=None, editor_client=None, offline=False):
    if domain not in ("travel", "retail") or mode not in ("minimal", "rewrite", "feedback"):
        raise ValueError("Invalid domain or editor")
    build = retail.build_instance if domain == "retail" else synthesis.build_instance
    inst = build(seed)
    if not inst:
        return {"status": "world_failed", "domain": domain, "seed": seed}
    parse, verify, soft = ((retail.parse_plan, retail.verify_retail, retail.soft_score) if domain == "retail"
                           else (schema.parse_plan, verifier.verify_travel, verifier.soft_score))
    profile, kb, prefs = inst["profile"], inst["kb"], inst["prefs"]
    summary = json.dumps({"domain": domain, "constraints": profile, "preferences": prefs}, ensure_ascii=False)
    out = {"seed": seed, "domain": domain, "mode": mode, "model": client.model, "calls": []}

    editor_client = editor_client or client
    out["editor_model"] = editor_client.model
    out["editor_thinking"] = getattr(editor_client, "thinking", False)

    def ask(prompt, limit, system=None):
        from common.tongyi_judge import cached_complete, CompletionUnavailable
        index = len(out["calls"])
        if offline or (replay is not None and index < 2):
            if not replay or index >= len(replay):
                raise ValueError("Missing recorded response, offline replay cannot call an API")
            call = replay[index]
            if (call["prompt"], call["system"]) != (prompt, system):
                raise ValueError("Query/draft context changed between editors")
            text = call["response"]
        else:
            try:
                text = cached_complete(editor_client if index == 2 else client, prompt, max_tokens=limit, system=system)
            except CompletionUnavailable as error:
                out["calls"].append({"system":system,"prompt":prompt,"response":"","failure":str(error)})
                return ""
        out["calls"].append({"system": system, "prompt": prompt, "response": text})
        return text.strip()

    def reject(reason):
        return {**out, "status": reason}

    query = ask("You are generating a realistic user query. The user has constraints " + summary +
                ", but you MUST NOT state numbers explicitly. Generate a 1-3 sentence query that implies "
                "them naturally. No digits, spelled-out quantities, dates, ordinals, money amounts or durations. "
                "Use qualitative phrases such as a brief getaway or a modest budget. Output only the query in English.", 200)
    if not query or re.search(r"\d|\b(?:zero|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
                              r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|"
                              r"thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|thirteenth|fourteenth|fifteenth|sixteenth|seventeenth|eighteenth|nineteenth|twentieth|thirtieth)\b", query, re.I):
        return reject("explicit_or_empty_query")
    system = inst["system_prompt"]
    draft = ask(query, 3072, system)
    loser, err = parse(draft)
    if err:
        return reject("draft_schema")
    vl = verify(loser, profile, kb)
    if vl.feasible:
        return reject("draft_feasible")
    if vl.delta_v <= 0:
        return reject("unmeasured_violation")
    for item in loser.items:
        table = "products" if domain == "retail" else synthesis.TYPE_TABLE[item.type]
        if item.db_lookup_key not in kb[table]:
            return reject("ungrounded")
    edit = ("CRITICAL: change ONLY entities responsible for the violation. Keep all other text identical. "
            "Do NOT rewrite the plan from scratch." if mode != "rewrite" else
            "Write a complete new plan from scratch. You need not preserve any entity from the draft.")
    feedback = ""
    if mode == "feedback":
        feedback = "\nVerifier diagnostics: " + json.dumps(vl.to_json())
    editor = ("You are a constraint correction expert. Check the database independently of stated totals. Output:\n<rationale>Explain which constraint is "
              "violated and which SPECIFIC items in the draft cause the violation.</rationale>\n"
              "followed by a CORRECTED <plan>...</plan> JSON block. Keep the explanation under 80 words. "
              "Use compact JSON, without markdown, calculations or a second draft.\n" + edit)
    # The paper uses item.location. Our KB resolves locations to destination
    # cities, so "city/attraction" alone can mislead the editor into counting venues.
    if domain == "travel":
        editor += (" Check all hard constraints. Count distinct destination cities in the database, "
                   "excluding the home city. Multiple venues in the same city count once. "
                   "For a flight its location is its destination. Check adjacent entries in the order listed. "
                   "The interval BEFORE a flight (from the preceding event's end to departure) must cover "
                   "the travel matrix time to the destination. Flight duration does not count toward that gap. "
                   "Use database prices for every item.")
    corrected = ask(system.removesuffix("Output a single <plan>{...JSON...}</plan> block.") +
                    "\nUser request:\n" + query + "\nDraft:\n" + loser.render() + feedback,
                    8192 if out["editor_thinking"] else 4096, editor)
    winner, err = parse(corrected)
    if err:
        return reject("editor_schema")
    rationale = re.match(r"<rationale>(.+?)</rationale>\s*<plan>", corrected, re.S)
    if not rationale or not rationale[1].strip() or "<plan>" in rationale[1]:
        return reject("editor_rationale")
    vw = verify(winner, profile, kb)
    if not vw.feasible:
        return reject("editor_infeasible")
    # App.12: stated totals do not affect eligibility; report discrepancies
    # without silently changing either side or giving the editor a gold plan.
    out["stated_total_mismatch"] = {}
    for label, plan in (("winner", winner), ("loser", loser)):
        out["stated_total_mismatch"][label] = abs(sum(x.stated_price for x in plan.items) - plan.total_stated_cost) > 1e-5
        for x in plan.items:
            table = "products" if domain == "retail" else synthesis.TYPE_TABLE[x.type]
            item = kb[table].get(x.db_lookup_key)
            if not item:
                return reject("ungrounded")
    normalized = verify(loser, profile, kb, severity_mode="normalized")
    def side(plan, v):
        return {"text": plan.render(), "verdict": v.to_json(), "soft": soft(plan, prefs, kb)}
    shared = {"domain": domain, "seed": seed, "query": query, "profile": profile,
              "prefs": prefs, "system_prompt": system}
    pair = dict(shared, id=f"{domain}_pair_{seed}_{mode}", chosen=side(winner, vw), rejected=side(loser, vl),
                delta_v=vl.delta_v, delta_v_norm=normalized.delta_v, hard_ok=True, edit_kind=mode)
    sft = dict(shared, id=f"{domain}_sft_{seed}", target=winner.render(),
               target_with_trace="<think>" + rationale[1].strip() + "</think>\n" + winner.render())
    return {**out, "status": "accepted", "pair": pair, "sft": sft}


def propose_paired(domain, seed, client, editor_client=None):
    """Paired ablation. Do not pay for a rewrite if minimal already failed."""
    first = propose(domain, seed, client, editor_client=editor_client)
    out = dict(first, mode="paired", minimal_status=first["status"])
    if first["status"] != "accepted":
        return out
    second = propose(domain, seed, client, mode="rewrite", replay=first["calls"][:2], editor_client=editor_client)
    out["rewrite_status"] = second["status"]
    out["calls"] = first["calls"] + second["calls"][2:]
    if second["status"] != "accepted":
        out["status"] = "rewrite_" + second["status"]
        return out
    out["rewrite_total_mismatch"] = second["stated_total_mismatch"]
    out["rewrite_pair"] = second["pair"]
    out["rewrite_sft"] = second["sft"]
    return out
