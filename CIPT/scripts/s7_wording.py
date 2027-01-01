"""Fixed human-written perturbations of S7 user turns. No model-based selection."""
from collections import Counter
import hashlib
import re

from rtmed_s7_quality import ROOT, MANIFEST, digest, read, records, require, weekday_conflict

# Preserve the source request's secondary cues. The database, system prompt,
# profile, preferences and checker never change. Assign within each family by hash.
VARIANTS = {
    "Looking": [
        "For a {span} break I'd like {focus}. I'm fine flying cheap if the hotels are fun.",
        "I'd trade a fancy flight for a fun hotel. Can you plan a {span} escape around {focus}?",
        "What could a {span} getaway built around {focus} look like? Budget flights work if the hotels are fun.",
        "Fun hotels matter more than expensive flights to me. Fit {focus} into a {span} trip, please.",
        "Could you arrange a {span} trip with an emphasis on {focus}? Cheap flights are OK for fun hotels.",
        "I can take a low-cost flight if the hotel is fun. I'd love a {span} break focused on {focus}.",
        "Make {focus} the theme of my {span} getaway. Feel free to save on airfare if the hotels are fun.",
    ],
    "I": [
        "Could you put together a laid-back {span} trip centred on {focus} that won't cost a fortune?",
        "I'd like to keep both the pace and the spending down on a {span} break. Think {focus}.",
        "How about a relaxed {span} getaway focused on {focus}? Please keep it affordable.",
        "Nothing too hectic or pricey, please. Plan a {span} trip with an emphasis on {focus}.",
        "Can you make {focus} the highlight of an easygoing {span} trip without breaking the bank?",
        "I have a {span} break in mind. Keep it low-key, affordable and focused on {focus}.",
        "Help me enjoy {focus} on a {span} escape at a gentle pace and a reasonable price.",
        "I'd love a {span} itinerary built around {focus}. Leave room to relax and watch the cost.",
    ],
    "Plan": [
        "I'd rather skip the numbers. Can you work out a {span} trip centred on {focus}?",
        "Could you handle the figures for me and plan a {span} break around {focus}?",
        "For my {span} getaway, make {focus} the priority. I'll leave the numbers to you.",
        "I'd like {focus} to shape my {span} escape. Please work out the details without asking me for figures.",
        "What would you suggest for a {span} trip focused on {focus}? I'd rather not give exact figures.",
        "Can you make a {span} holiday built around {focus} work without me quoting any numbers?",
        "You take care of the numbers. I'd love a {span} break with an emphasis on {focus}.",
        "Help me arrange a {span} getaway highlighting {focus}. I'd prefer to leave the figures unstated.",
        "I don't have numbers to share. Can you put together a {span} trip that revolves around {focus}?",
    ],
    "Show": [
        "I'd love a memorable {span} trip built around {focus} at a sensible price.",
        "How could we make a {span} getaway focused on {focus} feel special without overspending?",
        "Keep the price reasonable, but give my {span} break a special touch. Focus on {focus}.",
        "Can you plan something special for a {span} escape centred on {focus} and keep costs in check?",
        "What would a standout yet affordable {span} itinerary highlighting {focus} look like?",
        "Make {focus} the highlight of my {span} trip. I'd like something memorable within reason.",
        "I'm hoping for a special {span} getaway featuring {focus}. Can you keep it reasonably priced?",
        "Please design a {span} trip around {focus} that feels like a treat without costing too much.",
    ],
    "Help": [
        "Can you put together a full set that works together and fits my budget?",
        "I need the whole setup. Make sure the pieces are compatible and the bill stays manageable.",
        "Which items should I buy for a complete setup that works together without going over budget?",
        "Please fill my cart with everything I need, keeping compatibility and total cost in mind.",
        "I'm trying to avoid mismatched purchases. Can you find a complete set within my price range?",
        "What can I get for my money that covers the whole list and works together?",
        "Help me stay on budget while choosing a full set of mutually compatible items.",
        "I'd like to buy everything together. Could you check the items fit each other and my budget?",
        "Pick out a full bundle for me, please. No clashes between products and no overspending.",
        "Can you sort out a complete, affordable setup where all the parts work with one another?",
        "I don't want to leave anything out. Which compatible items can I afford as a set?",
        "Build me a shopping list that covers it all, works as a set and stays within budget.",
    ],
    "Recommend": [
        "Which products work together and fit my budget? Please take my favourite brands into account.",
        "I have a few brands I like. Could you suggest compatible items I can afford?",
        "Keep my brand preferences in mind when choosing items that go together within my price range.",
        "Can you suggest a set that works together without overspending? Favour the brands I like if possible.",
        "I'd appreciate recommendations that suit my wallet and work together, ideally from brands I prefer.",
        "What would you buy within my budget if compatibility mattered and you shared my taste in brands?",
        "Find products that work well together at a price I can manage. My usual brands would be a plus.",
        "Could you factor in the brands I like and recommend compatible purchases within budget?",
        "I'm hoping to stick to my preferred brands where practical. Which items work together and fit my budget?",
        "Suggest a compatible selection I can afford, giving some weight to my brand preferences.",
        "Please watch the total and check the products work together. I'd welcome my favourite brands.",
    ],
    "Find": [
        "Is there an affordable set that covers all my needs and works as a whole?",
        "Put together everything I need for a fair price. Make sure the items go together.",
        "I'd like a reasonably priced shopping list with no missing essentials or compatibility problems.",
        "Can you cover all my requirements with products that work together at a sensible cost?",
        "What combination would give me everything I need without mismatches or a hefty bill?",
        "I'm after a full set at a reasonable price. Can you make sure all the pieces work together?",
        "Could you find a compatible bundle that ticks every box and doesn't cost too much?",
        "Please suggest an affordable setup that meets all my needs with items that fit together.",
        "I need the whole package at a fair price, with everything working together. What should I get?",
    ],
}

FOCUS = dict(scenic="scenic views", local="local experiences", food="food",
             boutique="boutique experiences", luxury="luxury", cheap="budget-friendly options",
             cultural="cultural experiences", outdoor="outdoor activities",
             **{"fine-dining":"fine dining", "family-friendly":"family-friendly activities"})


def select(held):
    pairs, counts = [], Counter()
    for domain in ("travel","retail"):
        pool = [r for r in held if r["domain"] == domain and not weekday_conflict(r)]
        for row in sorted(pool, key=lambda r: hashlib.sha256(("S7-wording-v1/"+r["id"]).encode()).digest())[:32]:
            q = row["query"]
            key = q.split()[0]
            template = VARIANTS[key][counts[key]]
            counts[key] += 1
            if domain == "travel":
                span = re.search(r"\b(long weekend|four-day|five-day)\b",q)[1]
                pref = row["prefs"][0]
                require("with a focus on "+pref in q, "Unexpected focus")
                template = template.format(span=span, focus=FOCUS[pref])
            require(not re.search(r"[0-9{}]",template) and template != q,"Invalid wording")
            pairs.append((row, dict(row,query=template)))
    require(counts == Counter({k:len(v) for k,v in VARIANTS.items()}), "Changed sample")
    require(len({p[0]["id"] for p in pairs}) == len({p[1]["query"] for p in pairs}) == 64,"Duplicates")
    return pairs


def frozen():
    require(digest(ROOT/"manifest.json")==MANIFEST, "Wrong S7")
    meta = read(ROOT/"manifest.json")
    for name in ("eval.jsonl","pairs.jsonl"):
        require(digest(ROOT/name)==meta["sha256"][name], "Data changed")
    pairs = select(list(records(ROOT/"eval.jsonl")))
    train = {row["query"].casefold() for row in records(ROOT/"pairs.jsonl")}
    require(not any(b["query"].casefold() in train for _,b in pairs), "Training query overlap")
    return pairs
