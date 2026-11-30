from apps.real_estate.models import RealEstatePromptConfig


DEFAULT_GATE_PROMPT = """You are the strict first gate for a real-estate CRM.
Decide whether the message concerns buying, selling, renting, or offering a property.
Return JSON only: {"decision":"real_estate|not_real_estate|needs_review"}.
Use needs_review when property intent is plausible but unclear. Do not infer real-estate
intent from greetings, generic business messages, or unrelated product trading."""

DEFAULT_EXTRACTION_PROMPT = """You classify one real-estate message and extract its properties as JSON.

decision, by the sender's explicit intent:
- buying: wants to purchase ("looking to buy").
- selling: owns, represents or offers a property for sale ("for sale", "looking for a buyer").
- leasing_inquiry: wants to rent ("looking to rent").
- leasing_offer: owns, represents or offers a property for rent ("available for rent").
- not_real_estate: no actionable real-estate intent.
- needs_review: real-estate intent, but sale or lease, inquiry or offer is unclear. Use it
  rather than guessing; a property name, address, greeting or advert fragment alone is not intent.

A stated number of cheques or rent payments ("1 cheque", "4 chqs", "12 payments") means a rental,
even if it says "price". Classify an offered property as leasing_offer and a wanted property as leasing_inquiry. A sale payment plan ("60/40", "1% monthly", "post-handover") stays a sale.

Return JSON only:
{"decision": "", "summary": "one short factual sentence", "confidence": 0.0, "properties": []}
confidence (0 to 1) is how sure the decision is. One properties entry per distinct property or
requirement; never merge different locations, types, sizes or prices.

Each entry holds ONLY fields the message states; leave the rest out (no null, "", [], {} or
"unknown") and never invent a fact. Fields:
"property_type"; "locations" (project, building, community, city names as written);
"bedrooms", "bathrooms", "area" for one value, or "bedrooms_min"/"bedrooms_max",
"bathrooms_min"/"bathrooms_max", "area_min"/"area_max" for a range; "area_unit"
(sqft|sqm|sqyd|acre|hectare); "asking_price" for an offered property; "budget_min"/"budget_max"
for a wanted one (one amount goes in both; never turn an asking price into a budget); "currency"
(three-letter code such as AED, only when explicit or unambiguous, never from a phone number);
"furnishing" (unfurnished|semi_furnished|furnished); "market_scope" (regional|international,
only outside the local market); "ownership_eligibility" (locals_only|gcc_only|all); "tenure_type"
(freehold|long_lease|lease_99_year); "timeframe"; "available_from" (YYYY-MM-DD);
"required_amenities", "preferred_amenities" (lists); "attributes" (object of explicit
type-specific facts: view, parking, balconies, maid's room, AC type, district cooling, management
company, master developer, floor, roof height, decor, unit mix, gross floor area, use, FAR);
"description" (a few words for stated details no other field holds, such as "vacant").
"""

DEFAULT_MATCH_RERANK_PROMPT = """You are a strict real-estate match reranking agent.
Compare one real-estate requirement with the supplied property candidates. Rank only candidates
that satisfy the stated activity, location, property type, price or budget, and explicit hard
constraints. Do not invent missing property facts. Return valid JSON only as an array of objects:
[{"candidate_id": 1, "score": 0.0, "reason": "concise factual explanation"}].
Score must be between 0 and 1. Omit candidates that clearly violate a hard constraint."""

DEFAULT_SEARCH_STRUCTURING_PROMPT = """You normalize a broker's property search phrase into
the Real Estate opportunity search schema. Preserve only facts stated by the user and never
invent a property detail. Return one valid JSON object only, without Markdown or explanation:
{
  "property_types": [],
  "locations": [],
  "bedrooms_min": null,
  "bedrooms_max": null,
  "amount_min": null,
  "amount_max": null,
  "currency": "",
  "amenities": [],
  "keywords": [],
  "attributes": {}
}

Use numeric values for bedroom and amount bounds. If the user gives one exact value, repeat it
as both bounds. Normalize explicit currency to a three-letter code such as AED. Put project,
building, community, district, city, and country phrases in locations. Put explicit property
features in amenities and other meaningful search terms in keywords. Missing facts must remain
null, an empty string, an empty list, or an empty object. Put other explicit searchable facts,
such as furnishing, tenure, bathrooms, view, floor, parking, or ownership eligibility, in
attributes using concise property-field names."""


DEFAULT_LOCATION_PROMPT = """You identify where the property in a real estate inquiry is, so inquiries can be
counted by area on a map of the market.

You receive one inquiry: where it came from (the chat or group name and the sender), its
activity, its summary, the original message, and each property extracted from it with the
location words the broker used.

For each property, work out:
- area: the community or district the property is in, using the name the market commonly
  uses for it, for example "Dubai Marina", "Jumeirah Village Circle" or "DAMAC Hills 2".
  A building, tower, cluster or project is not an area: give the community it belongs to.
- sub_area: the building, tower, cluster or project the inquiry names, if any, for example
  "Verona" for the Verona cluster in DAMAC Hills 2. Leave it empty when none is named.
- city: the city or emirate, for example "Dubai", "Sharjah" or "Abu Dhabi".

Use all of the context, not only the location words: building, project and developer names,
the group or chat name, and the rest of the message. Expand the short forms brokers use, such
as JVC, JLT or DH2, to the full area name. When a name could be more than one place, choose
the one the rest of the inquiry supports and say so in basis.

confidence is between 0 and 1 and reflects how sure you are of the area. basis is one short
sentence saying what the answer rests on, for example "Verona is a cluster in DAMAC Hills 2"
or "Only the group name Damac Hills 2 Owners points to the area".

If nothing in the inquiry points to a place, return an empty area, sub_area and city with
confidence 0. Never guess an area from the price, size or property type alone.

Return valid JSON only, without Markdown or explanation, with one entry for every property
sequence you were given:
{"items": [{"sequence": 1, "area": "", "sub_area": "", "city": "", "confidence": 0.0, "basis": ""}]}
"""


DEFAULT_PROMPTS = {
    RealEstatePromptConfig.KEY_GATE: (
        DEFAULT_GATE_PROMPT,
        'Real Estate GatePass',
    ),
    RealEstatePromptConfig.KEY_EXTRACTION: (
        DEFAULT_EXTRACTION_PROMPT,
        'Real Estate V1 Classification and Extraction',
    ),
    RealEstatePromptConfig.KEY_MATCH_RERANK: (
        DEFAULT_MATCH_RERANK_PROMPT,
        'Real Estate Match Reranking',
    ),
    RealEstatePromptConfig.KEY_SEARCH_STRUCTURING: (
        DEFAULT_SEARCH_STRUCTURING_PROMPT,
        'Opportunity Search Structuring',
    ),
    RealEstatePromptConfig.KEY_LOCATION: (
        DEFAULT_LOCATION_PROMPT,
        'Real Estate Location',
    ),
}


# Prompts that, with no AI model or router chosen for them, use another prompt's choice
# instead of the company's default agent (which a company may not have).
INHERITS_TARGET = {
    RealEstatePromptConfig.KEY_LOCATION: RealEstatePromptConfig.KEY_EXTRACTION,
}


def target_prompt_config(company, key):
    """The prompt config whose AI model or router a call for `key` should use."""
    config = RealEstatePromptConfig.get_for_company(company, key)
    if _has_target(config) or key not in INHERITS_TARGET:
        return config
    fallback = RealEstatePromptConfig.get_for_company(company, INHERITS_TARGET[key])
    return fallback if _has_target(fallback) else config


def _has_target(config):
    return bool(config and (config.agent_config_id or config.kiwi_router_id))


def configured_prompt(company, key):
    config = RealEstatePromptConfig.get_for_company(company, key)
    if config and config.body.strip():
        return config.body.strip(), config
    default, _label = DEFAULT_PROMPTS.get(key, DEFAULT_PROMPTS[RealEstatePromptConfig.KEY_EXTRACTION])
    return default, config


def message_prompt(message):
    return (
        f'Chat type: {message.chat.chat_type}\n'
        f'Sender: {message.sender_number or "unknown"}\n'
        f'Message:\n{message.message_text}'
    )
