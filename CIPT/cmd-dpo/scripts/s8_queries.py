"""S8 held-out prompts from visible profile fields alone. No oracle or output access."""

import hashlib
from datetime import date

FEATURES = {
    "wireless": "wireless connectivity",
    "noise-cancelling": "noise cancellation",
    "microphone": "a microphone",
    "offline-play": "offline play",
    "colour": "colour printing",
    "duplex": "duplex printing",
    "streaming": "streaming",
    "portable": "portable gaming",
    "recyclable": "recyclable supplies",
    "high-yield": "high-yield supplies",
}
FOCUS = {
    "scenic": "scenic views",
    "local": "local experiences",
    "food": "food",
    "boutique": "boutique experiences",
    "luxury": "a little luxury",
    "cheap": "budget-friendly options",
    "cultural": "cultural experiences",
    "outdoor": "outdoor activities",
    "fine-dining": "fine dining",
    "family-friendly": "family-friendly activities",
}
TRAVEL = (
    "Could you plan a {span} trip for me? I'd love {focus}.",
    "What would you recommend for a {span} break? I'd prefer {focus}.",
    "I'm looking for a {span} itinerary. Try to fit in {focus} if you can.",
    "Help me organise a {span} holiday. My interests include {focus}.",
    "I'd enjoy {focus}. Could you put together a {span} trip?",
    "A {span} getaway sounds good. I'd especially appreciate {focus}.",
    "How would you plan a {span} escape for someone who likes {focus}?",
    "Suggest a {span} itinerary with an emphasis on {focus} where possible.",
)
BUDGET = (
    "Please stay within my budget.",
    "Keep the total affordable.",
    "Watch the overall cost, please.",
    "I'd like the whole trip to fit my spending limit.",
    "Please work within the budget I've set.",
)
RETAIL = (
    "I need a compatible bundle covering {needs}.",
    "Could you find a set of products that together give me {needs}?",
    "My shopping list calls for {needs} across the whole setup.",
    "Help me choose products that work together and cover {needs}.",
    "Can you put together an affordable package covering {needs}?",
    "What combination of items can give me {needs} within budget?",
    "I need {needs} across the bundle. What would you suggest?",
    "Please build a compatible set. Between them the items should cover {needs}.",
)
PREF = (
    "I'd prefer {brand} or {store} if possible.",
    "I usually buy {brand} and like shopping at {store}.",
    "Give preference to {brand} products or offers from {store}.",
    "If it fits the budget, look for {brand} or something sold at {store}.",
    "I like {brand} and {store}, but I'm flexible.",
)


def query(domain, seed, profile, prefs):
    h = hashlib.sha256(f"cm-s8-v1/{domain}/{seed}".encode()).digest()

    def join(words):
        return (
            " and ".join(words)
            if len(words) < 3
            else ", ".join(words[:-1]) + ", and " + words[-1]
        )

    if domain == "travel":
        days = profile["days"]
        if (
            date.fromisoformat(profile["end_date"])
            - date.fromisoformat(profile["start_date"])
        ).days + 1 != days:
            raise ValueError("invalid date range")
        return (
            TRAVEL[h[0] % len(TRAVEL)].format(
                span={3: "three-day", 4: "four-day", 5: "five-day"}[days],
                focus=join([FOCUS[k] for k in prefs]),
            )
            + " "
            + BUDGET[h[1] % len(BUDGET)]
        )
    if domain != "retail":
        raise ValueError("domain")
    needs = join([FEATURES[k] for k in profile["required_features"]])
    return (
        RETAIL[h[0] % len(RETAIL)].format(needs=needs)
        + " "
        + PREF[h[1] % len(PREF)].format(brand=prefs[0], store=prefs[1])
    )
