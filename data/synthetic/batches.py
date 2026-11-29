"""Evaluation batches (gap 11; docs/design/evaluation_batches.md): three generated mock datasets.

| Batch            | Leads | Seed | Stage mix (new/contacted/qualified/dormant) | Character                        |
| ---------------- | ----- | ---- | ------------------------------------------- | -------------------------------- |
| A_reference      | 100   | 101  | 25 / 30 / 20 / 25 (decided 20 Nov)          | Table 3.4 sources and products   |
| B_hot            | 50    | 202  | 40 / 30 / 20 / 10                           | high compliance, wide budgets,   |
|                  |       |      |                                             | many new listings                |
| C_quiet          | 50    | 303  | 10 / 20 / 20 / 50                           | low compliance, sparse data,     |
|                  |       |      |                                             | about a quarter edge cases       |

Expected answers come first: every value in ground_truth.json is derived from the generator's own
parameters (what it decided each lead wants and what it wrote into the notes), never from agent
output. The human notes are written FROM those parameters, so the expected Layer 2 profile exists
by construction. A field a note does not mention is expected as "unknown".

Human notes come in three styles: a plain note, a call summary and a WhatsApp excerpt (transcript-
style text pasted into Pixxi; real call/WhatsApp capture is C2, future work). Low-compliance leads
have no agent notes. Some contacted leads only have "no answer" contact logs.

Output per batch (data/synthetic/batches/<name>/), loadable by the mock (MOCK_FIXTURES_DIR):
- leads.json, listings.json, agents.json, activity_logs.json   what is already in Pixxi
- arrivals.json          new leads, delivered as ADD_LEADS during a replay
- listing_arrivals.json  new listings, delivered as ADD_LISTINGS during a replay
- note_arrivals.json     the newest human note of qualified/contacted leads, delivered as
                         ADD_LEAD_NOTE during a replay (so Agent 1 runs through the webhook)
- ground_truth.json      expected answers per lead (written before any agent runs)
- manifest.json          profile, seed, reference time, counts

All data is synthetic (names "Synthetic Lead", e-mails on .invalid, placeholder phones).
Nationality and gender exist only because the Pixxi schema has them; they never appear in notes.

Run:  uv run python -m data.synthetic.generate_seed --profile reference --seed 101 --out data/synthetic/batches/A_reference
      uv run python -m data.synthetic.generate_seed --all-batches
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Dubai")
TIME_FMT = "%Y-%m-%d %H:%M:%S"
# Fixed "now" of every batch: dormancy, recency and timelines are relative to it. The evaluation
# harness runs the agents with this clock.
REFERENCE_TIME = datetime(2026, 11, 30, 10, 0, tzinfo=TZ)
TOLERANCE = 0.10
DORMANCY_DAYS = 30
BATCH_DIR = Path(__file__).parent / "batches"

STAGE_TAG = {"new": 39, "contacted": 40, "qualified": 41, "dormant": 42}
AGENTS = [
    {"id": 2031, "name": "Synthetic Agent A", "email": "agent.a@example.invalid", "phone": "+971509000001"},
    {"id": 2032, "name": "Synthetic Agent B", "email": "agent.b@example.invalid", "phone": "+971509000002"},
    {"id": 2033, "name": "Synthetic Agent C", "email": "agent.c@example.invalid", "phone": "+971509000003"},
    {"id": 2034, "name": "Synthetic Agent D", "email": "agent.d@example.invalid", "phone": "+971509000004"},
]
NATIONALITIES = ["India", "Pakistan", "United Kingdom", "Russia", "China", "Egypt", "United Arab Emirates",
                 "Saudi Arabia", "Germany", "France", "Nigeria", "Lebanon"]
REGIONS = {
    "Business Bay": {"regionId": 48, "community": "The Metropolis Tower", "communityId": 388, "psf": 2100},
    "Arabian Ranches": {"regionId": 61, "community": "Arabian Ranches 3", "communityId": 512, "psf": 1350},
    "Dubai Marina": {"regionId": 70, "community": "Marina Promenade", "communityId": 601, "psf": 1900},
    "Jumeirah Village Circle": {"regionId": 83, "community": "District 12", "communityId": 701, "psf": 1250},
    "Dubai Hills Estate": {"regionId": 66, "community": "Park Heights", "communityId": 530, "psf": 2000},
    "Downtown Dubai": {"regionId": 52, "community": "Opera District", "communityId": 420, "psf": 2900},
}
APT_REGIONS = ["Business Bay", "Dubai Marina", "Jumeirah Village Circle", "Dubai Hills Estate", "Downtown Dubai"]
PORTALS = {"PROPERTY_FINDER": "Property Finder", "BAYUT": "Bayut", "DUBIZZLE": "Dubizzle"}
SOURCE_GROUPS = {"portal": ["PROPERTY_FINDER", "BAYUT", "DUBIZZLE"], "client_referral": ["CLIENT_REFERRAL"],
                 "social_media": ["SOCIAL_MEDIA"], "exhibition": ["EXHIBITION"], "cold_call": ["COLD_CALL"]}


@dataclass(frozen=True)
class Profile:
    name: str
    folder: str
    leads: int
    seed: int
    stages: dict[str, float]
    sources: dict[str, float] = field(default_factory=lambda: {"portal": .45, "client_referral": .22,
                                                              "social_media": .18, "exhibition": .10, "cold_call": .05})
    products: dict[str, float] = field(default_factory=lambda: {"offplan_apartment": .63, "ready_apartment": .15,
                                                               "villa": .12, "rent_apartment": .10})
    high_compliance: float = 0.60
    budget_spread: tuple[float, float, float, float] = (0.80, 0.95, 1.05, 1.25)  # low/high multipliers
    edge_case_share: float = 0.10  # budget below the listing, no listing, missing fields
    sparse_share: float = 0.15  # leads with thin portal data
    listing_arrivals: int = 4
    id_base: int = 920000
    listing_base: int = 362000


PROFILES = {
    "reference": Profile("reference", "A_reference", 100, 101,
                         {"new": .25, "contacted": .30, "qualified": .20, "dormant": .25}),
    "hot": Profile("hot", "B_hot", 50, 202, {"new": .40, "contacted": .30, "qualified": .20, "dormant": .10},
                   high_compliance=0.80, budget_spread=(0.70, 0.90, 1.10, 1.40), edge_case_share=0.06,
                   sparse_share=0.08, listing_arrivals=12, id_base=930000, listing_base=372000),
    "quiet": Profile("quiet", "C_quiet", 50, 303, {"new": .10, "contacted": .20, "qualified": .20, "dormant": .50},
                     high_compliance=0.35, edge_case_share=0.26, sparse_share=0.30, listing_arrivals=2,
                     id_base=940000, listing_base=382000),
}


def counts(shares: dict[str, float], total: int) -> dict[str, int]:
    """Exact counts for the shares (largest remainder), so the proportions are reproducible."""
    raw = {k: v * total for k, v in shares.items()}
    out = {k: int(v) for k, v in raw.items()}
    for k in sorted(raw, key=lambda k: raw[k] - out[k], reverse=True)[: total - sum(out.values())]:
        out[k] += 1
    return out


def _deck(rng: random.Random, shares: dict[str, float], total: int) -> list[str]:
    deck = [k for k, n in counts(shares, total).items() for _ in range(n)]
    rng.shuffle(deck)
    return deck


def _fmt(dt: datetime) -> str:
    return dt.strftime(TIME_FMT)


def _round(value: float, step: int = 10_000) -> int:
    return int(round(value / step) * step)


# -- listings -------------------------------------------------------------------------------------

def build_listings(rng: random.Random, p: Profile) -> list[dict]:
    specs = []
    for region in APT_REGIONS:
        for beds, size in ((0, 450), (1, 780), (2, 1150), (3, 1650)):
            specs.append((region, "offplan_apartment", beds, size))
        for beds, size in ((1, 820), (2, 1250)):
            specs.append((region, "ready_apartment", beds, size))
        for beds, size in ((1, 750), (2, 1100)):
            specs.append((region, "rent_apartment", beds, size))
    for beds, size in ((3, 2600), (4, 3200), (5, 4200)):
        specs.append(("Arabian Ranches", "villa", beds, size))
        specs.append(("Dubai Hills Estate", "villa", beds, size + 400))
    return [_listing(rng, p.listing_base + 1 + i, *spec) for i, spec in enumerate(specs)]


def _listing(rng: random.Random, listing_id: int, region: str, product: str, beds: int, size: int) -> dict:
    r = REGIONS[region]
    listing_type = {"offplan_apartment": "NEW", "ready_apartment": "SELL", "villa": "SELL", "rent_apartment": "RENT"}[product]
    price = _round(size * r["psf"] * rng.uniform(0.9, 1.1))
    if listing_type == "RENT":
        price = _round(price * 0.065, 1_000)
    is_villa = product == "villa"
    bed_label = "Studio" if beds == 0 else f"{beds}BR"
    status = {"NEW": "Off-plan", "SELL": "Ready", "RENT": "For rent"}[listing_type]
    listing = {
        "id": listing_id, "propertyId": f"10031{listing_id:08d}",
        "title": f"Synthetic {bed_label} {status} {'Villa' if is_villa else 'Apartment'}, {region}",
        "listingType": listing_type, "propertyType": ["VILLA" if is_villa else "APARTMENT"], "status": "ACTIVE",
        "price": price, "bedRooms": beds, "size": size, "region": region, "regionId": str(r["regionId"]),
        "cityId": 41, "cityName": "Dubai", "community": r["community"], "communityId": str(r["communityId"]),
        "developer": f"Synthetic Developer {1 + listing_id % 4}", "developerId": str(10 + listing_id % 4),
        "photos": [], "amenities": ["Private Garden"] if is_villa else ["Shared Pool", "Gym"],
        "createTime": _fmt(REFERENCE_TIME - timedelta(days=rng.randint(31, 240))),
        "updateTime": _fmt(REFERENCE_TIME - timedelta(days=rng.randint(1, 30))),
    }
    if listing_type == "NEW":
        listing["newParam"] = {"handoverTime": f"{rng.choice([2027, 2028, 2029])}-0{rng.randint(1, 9)}-01 00:00:00",
                               "completionStatus": "OFF_PLAN"}
    elif listing_type == "SELL":
        listing["sellParam"] = {"completionStatus": "COMPLETED", "buildYear": str(rng.randint(2010, 2024))}
    else:
        listing["rentParam"] = {"completionStatus": "COMPLETED", "rentalPeriod": "YEARLY"}
    return listing


def _product_of(listing: dict) -> str:
    if listing["listingType"] == "RENT":
        return "rent_apartment"
    if listing["listingType"] == "NEW":
        return "offplan_apartment"
    return "villa" if listing["propertyType"] == ["VILLA"] else "ready_apartment"


# -- human notes (written from the known profile) --------------------------------------------------

def _money(v: float, rent: bool) -> str:
    if rent:
        return f"AED {v / 1000:.0f}K per year"
    return f"AED {v / 1e6:.2f}M".replace(".00M", "M")


PURPOSE = {"end_user": ["wants it for own use, the family will live there", "buying a home to live in"],
           "investor": ["buying as an investment, focused on rental yield", "looking for an investment unit"],
           "tenant": ["looking to rent", "needs a place to rent"]}
FLEX = {"flexible": "budget is flexible for the right unit", "firm": "budget is firm, will not go higher"}
TIMELINE = {"immediate": "wants to move immediately", "within_3_months": "wants to complete within 3 months",
            "3_to_6_months": "planning to buy in 4 to 6 months", "over_6_months": "no rush, maybe next year"}
FINANCING = {"cash": "cash buyer", "mortgage_approved": "mortgage pre-approved",
             "mortgage_needed": "will need a mortgage, not applied yet"}
INTENT = {"high": "asked to book a viewing this week", "medium": "wants to see a few options first",
          "low": "just browsing for now"}
MOTIVATIONS = {"end_user": ["relocating for work", "upgrading for a growing family", "moving closer to school"],
               "investor": ["portfolio diversification", "wants rental income"],
               "tenant": ["relocating for work", "lease ending soon"]}


def _phrases(t: dict, rent: bool) -> list[tuple[str, str]]:
    """(field, phrase) for every stated field of the true Layer 2 profile."""
    out = []
    if t["purpose"] != "unknown":
        out.append(("purpose", t["purpose_phrase"]))
    if t["budget_max_aed"]:
        if t["budget_min_aed"]:
            out.append(("budget", f"budget between {_money(t['budget_min_aed'], rent)} and {_money(t['budget_max_aed'], rent)}"))
        else:
            out.append(("budget", f"budget up to {_money(t['budget_max_aed'], rent)}"))
    if t["budget_flexibility"] != "unknown":
        out.append(("budget_flexibility", FLEX[t["budget_flexibility"]]))
    if t["timeline"] != "unknown":
        out.append(("timeline", TIMELINE[t["timeline"]]))
    if t["financing"] not in ("unknown", "not_applicable"):
        out.append(("financing", FINANCING[t["financing"]]))
    if t["motivation"]:
        out.append(("motivation", t["motivation"]))
    out.append(("intent", INTENT[t["intent_level"]]))
    return out


def render_note(style: str, t: dict, rent: bool, minutes: int) -> str:
    phrases = [ph for _, ph in _phrases(t, rent)]
    if style == "call_summary":
        return (f"Call summary ({minutes} min): " + "; ".join(phrases) + ". Next step: send shortlist.")
    if style == "whatsapp":
        lines = ["WhatsApp chat (pasted):"]
        for i, ph in enumerate(phrases):
            who = "Client" if i % 2 == 0 else "Agent (summary)"
            lines.append(f"{10 + i}:0{i % 6} {who}: {ph[0].upper()}{ph[1:]}.")
        return "\n".join(lines)
    return "Called client. " + ". ".join(f"{ph[0].upper()}{ph[1:]}" for ph in phrases) + "."


# -- leads ------------------------------------------------------------------------------------------

def _times(rng: random.Random, stage: str) -> tuple[datetime, datetime]:
    """createTime and the time of the last human activity, by stage (dormant 31-180 days ago)."""
    if stage == "new":
        created = REFERENCE_TIME - timedelta(hours=rng.randint(0, 30), minutes=rng.randint(0, 59))
        return created, created
    if stage == "contacted":
        created = REFERENCE_TIME - timedelta(days=rng.randint(4, 28))
        return created, created + timedelta(days=rng.randint(1, 3))
    if stage == "qualified":
        created = REFERENCE_TIME - timedelta(days=rng.randint(10, 60))
        return created, REFERENCE_TIME - timedelta(days=rng.randint(1, 14))
    last = REFERENCE_TIME - timedelta(days=rng.randint(31, 180), hours=rng.randint(0, 20))
    return last - timedelta(days=rng.randint(5, 40)), last


def _true_profile(rng: random.Random, product: str, low: float, high: float, stage: str) -> dict:
    """What the lead really wants (the generator's decision), and which parts a note states."""
    rent = product == "rent_apartment"
    purpose = "tenant" if rent else ("investor" if product == "offplan_apartment" and rng.random() < 0.55 else "end_user")
    intent = rng.choices(["high", "medium", "low"], weights=[5, 4, 2] if stage == "qualified" else [2, 4, 3])[0]
    timeline = {"high": rng.choice(["immediate", "within_3_months"]),
                "medium": rng.choice(["within_3_months", "3_to_6_months"]),
                "low": rng.choice(["3_to_6_months", "over_6_months"])}[intent]
    financing = "not_applicable" if rent else rng.choice(["cash", "mortgage_approved", "mortgage_needed"])
    stated = {f for f in ("purpose", "budget", "flexibility", "timeline", "financing", "motivation")
              if rng.random() < (0.85 if stage == "qualified" else 0.6)}
    stated |= {"purpose", "budget"} if stage == "qualified" else set()
    one_number = rng.random() < 0.5
    motivation = rng.choice(MOTIVATIONS[purpose])
    t = {
        "purpose": purpose if "purpose" in stated else "unknown",
        "purpose_phrase": rng.choice(PURPOSE[purpose]),
        "budget_min_aed": None if one_number or "budget" not in stated else int(low),
        "budget_max_aed": int(high) if "budget" in stated else None,
        "budget_flexibility": rng.choice(["flexible", "firm"]) if "flexibility" in stated else "unknown",
        "timeline": timeline if "timeline" in stated else "unknown",
        "financing": financing if ("financing" in stated or rent) else "unknown",
        "motivation": motivation if "motivation" in stated else None,
        "intent_level": intent,
    }
    return t


def _score_band(t: dict | None, sparse: bool, edge: str | None) -> str:
    """Expected Agent 2 score band from the generator's parameters (README section 9)."""
    if t is None:  # Layer 1 only
        return "low" if sparse or edge in ("missing_fields", "budget_below_listing") else "medium"
    ready = t["financing"] in ("cash", "mortgage_approved", "not_applicable")
    if t["intent_level"] == "high" and t["timeline"] in ("immediate", "within_3_months", "unknown") and ready:
        return "high"
    if t["intent_level"] == "low":
        return "low"
    return "medium"


def _matches(lead: dict, listings: list[dict], low: float | None, high: float | None) -> list[int]:
    """Listings of the right type within the tolerance of the expected budget (Section 3.12)."""
    if not high:
        return []
    types = ["RENT"] if lead["clientType"] == "RENT" else ["NEW", "SELL"]
    lo, hi = (low or 0) * (1 - TOLERANCE), high * (1 + TOLERANCE)
    return sorted(l["id"] for l in listings if l["listingType"] in types and lo <= l["price"] <= hi)


def expected_band(lead: dict, layer2: dict | None) -> tuple[float | None, float | None]:
    """The budget an agent should match against: confirmed Layer 2 values first, else the portal."""
    portal = [float(x) for x in lead["budget"].split("|")] if lead.get("budget") else [None, None]
    l2 = layer2 or {}
    return l2.get("budget_min_aed") or portal[0], l2.get("budget_max_aed") or portal[1]


def build_batch(p: Profile) -> dict:
    rng = random.Random(p.seed)
    listings = build_listings(rng, p)
    stages = _deck(rng, p.stages, p.leads)
    sources = _deck(rng, p.sources, p.leads)
    products = _deck(rng, p.products, p.leads)
    compliance = _deck(rng, {"high": p.high_compliance, "low": 1 - p.high_compliance}, p.leads)
    n_edge = round(p.edge_case_share * p.leads)
    edges = _deck(rng, {"budget_below_listing": 1 / 3, "no_listing": 1 / 3, "missing_fields": 1 / 3}, n_edge) + \
        [None] * (p.leads - n_edge)
    rng.shuffle(edges)
    styles = ["note", "call_summary", "whatsapp"]

    leads, logs, truth = [], [], []
    note_id = p.id_base * 10
    for i in range(p.leads):
        lead_id = p.id_base + 1 + i
        stage, product, edge = stages[i], products[i], edges[i]
        group = sources[i]
        source = rng.choice(SOURCE_GROUPS[group])
        high_c = compliance[i] == "high"
        rent = product == "rent_apartment"
        pool = [l for l in listings if _product_of(l) == product]
        listing = rng.choice(pool)
        has_listing = edge == "budget_below_listing" or (
            edge != "no_listing" and (group in ("portal", "social_media") or rng.random() < 0.5))
        sparse = group in ("cold_call", "exhibition") or rng.random() < p.sparse_share or edge == "missing_fields"
        created, last_human = _times(rng, stage)
        price = listing["price"]
        a, b, c, d = p.budget_spread
        if edge == "budget_below_listing":
            low, high = price * 0.55, price * 0.75
        else:
            low, high = price * rng.uniform(a, b), price * rng.uniform(c, d)
        low, high = _round(low, 1000 if rent else 10_000), _round(high, 1000 if rent else 10_000)
        beds = listing["bedRooms"]
        rooms = f"{'Studio' if beds == 0 else beds}|{beds + 1}" if rng.random() < 0.5 else \
            f"{'Studio' if max(beds - 1, 0) == 0 else beds - 1}|{beds}"
        agent = AGENTS[i % len(AGENTS)]
        region = REGIONS[listing["region"]]
        lead = {
            "id": lead_id, "createBy": agent["id"], "updateBy": agent["id"],
            "createTime": _fmt(created), "updateTime": _fmt(last_human),
            "clientType": "RENT" if rent else "BUY", "tagId": STAGE_TAG[stage],
            "name": f"Synthetic Lead {p.folder[0]}{i + 1:03d}", "phone": f"+97150{p.id_base // 10000}{i + 1:04d}",
            "email": f"{p.folder[0].lower()}{i + 1:03d}@example.invalid",
            "nationality": NATIONALITIES[i % len(NATIONALITIES)], "gender": "UNKNOWN",
            "houseType": None if sparse else listing["propertyType"],
            "rooms": None if sparse else rooms,
            "budget": None if edge == "missing_fields" or group == "cold_call" else f"{low}|{high}",
            "size": None if sparse else f"{int(listing['size'] * 0.8)}|{int(listing['size'] * 1.3)}",
            "payMethod": None if sparse or rent else rng.choice(["CASH", "MORTGAGE", None]),
            "regionId": region["regionId"], "communityId": None if sparse else region["communityId"],
            "region": listing["region"], "community": None if sparse else region["community"],
            "clientSource": source, "status": "ACTIVE", "agentId": agent["id"], "agentInfo": dict(agent),
            "projectType": None if sparse else (["OFF_PLAN"] if product == "offplan_apartment" else ["COMPLETED"]),
            "buyerType": None if sparse or rent else ("INVESTOR" if product == "offplan_apartment" and rng.random() < .6 else "OWNED"),
            "notes": (f"Enquired via {PORTALS.get(source, source.replace('_', ' ').title())}"
                      + (f" about '{listing['title']}'." if has_listing else ".")),
            "property": {"id": listing["id"], "propertyId": listing["propertyId"], "title": listing["title"]}
            if has_listing else None,
            "reminderCount": 0 if stage in ("new", "dormant") else rng.randint(1, 3),
            "isDuplicated": False, "customFields": None,
        }

        # Human notes, written from the true profile (high-compliance leads only).
        t = None
        note_style = None
        lead_logs = []
        no_answer_only = False
        if high_c and stage != "new":
            no_answer_only = stage == "contacted" and rng.random() < 0.2
            if no_answer_only:
                lead_logs.append(("Contact", "No answer. Sent a WhatsApp follow-up.", last_human))
            else:
                t = _true_profile(rng, product, low, high, stage)
                note_style = styles[i % 3]
                if stage == "contacted" and rng.random() < 0.5:
                    lead_logs.append(("Contact", "No answer on first call.", last_human - timedelta(days=1)))
                lead_logs.append(("Note", render_note(note_style, t, rent, rng.randint(4, 18)), last_human))
                if stage == "qualified" and rng.random() < 0.4:
                    lead_logs.append(("Viewing", "Viewing done, client liked the layout.", last_human - timedelta(hours=3)))
        for kind, text, when in sorted(lead_logs, key=lambda x: x[2]):
            note_id += 1
            logs.append({"id": note_id, "leadId": lead_id, "createdBy": agent["id"], "message": text, "type": kind,
                         "properties": [], "extend": None, "viewingStartTime": None, "viewingEndTime": None,
                         "createTime": _fmt(when)})
        leads.append(lead)

        exp_low = (t or {}).get("budget_min_aed") or (low if lead["budget"] else None)
        exp_high = (t or {}).get("budget_max_aed") or (high if lead["budget"] else None)
        expected_layer2 = None if t is None else {k: t[k] for k in (
            "purpose", "budget_min_aed", "budget_max_aed", "budget_flexibility", "timeline", "financing",
            "motivation", "intent_level")}
        abstain = []
        if no_answer_only:
            abstain.append({"agent": "agent_1_qualification", "reason": "only a no-answer contact log, nothing to qualify"})
        if stage != "dormant":
            abstain.append({"agent": "agent_3_reengagement", "reason": "not dormant"})
        matches = _matches(lead, listings, exp_low, exp_high)
        if not matches:
            abstain.append({"agent": "agent_4_recommendation", "reason": "no listing within the budget tolerance"})
        truth.append({
            "lead_id": lead_id, "stage": stage, "arrives_as_new": stage == "new",
            "compliance": compliance[i], "source": source, "source_group": group, "product": product,
            "client_type": lead["clientType"], "has_listing": has_listing, "sparse_portal_data": sparse,
            "edge_case": edge,
            "days_since_human_activity": (REFERENCE_TIME - last_human).days,
            "note_style": note_style,
            "expected": {
                "m1_should_run": stage == "new",
                "agent1_should_run": t is not None,
                "layer2": expected_layer2,
                "score_band": _score_band(t, sparse, edge),
                "agent3_should_draft": stage == "dormant",
                "listing_matches": matches,
                "should_abstain": abstain,
            },
        })

    # New listings arriving during the replay (reverse match), copies of existing types.
    arrivals_l = []
    for k in range(p.listing_arrivals):
        base = rng.choice(listings)
        new = _listing(rng, p.listing_base + 900 + k, base["region"], _product_of(base), base["bedRooms"], base["size"])
        new["title"] = "New: " + new["title"]
        arrivals_l.append(new)

    stage_of = {t["lead_id"]: t["stage"] for t in truth}
    newest_note = {}
    for log in logs:
        if log["type"] == "Note" and stage_of[log["leadId"]] in ("contacted", "qualified"):
            newest_note[log["leadId"]] = log
    note_arrivals = list(newest_note.values())
    arriving_ids = {n["id"] for n in note_arrivals}
    for t_ in truth:  # expected reverse matches: which new listings each lead should be offered
        t_["expected"]["reverse_matches"] = []
    for lead, t_ in zip(leads, truth):
        if t_["stage"] == "new":
            continue
        low, high = expected_band(lead, t_["expected"]["layer2"])
        t_["expected"]["reverse_matches"] = _matches(lead, arrivals_l, low, high)
    return {
        "leads": [l for l in leads if stage_of[l["id"]] != "new"],
        "arrivals": [l for l in leads if stage_of[l["id"]] == "new"],
        "listings": listings,
        "listing_arrivals": arrivals_l,
        "agents": AGENTS,
        "activity_logs": [l for l in logs if l["id"] not in arriving_ids],
        "note_arrivals": note_arrivals,
        "ground_truth": {"profile": p.name, "seed": p.seed, "reference_time": _fmt(REFERENCE_TIME),
                         "tolerance": TOLERANCE, "dormancy_days": DORMANCY_DAYS, "stage_tag_map": STAGE_TAG,
                         "written_before_agents_ran": True,
                         # How an Agent 2 score maps to the expected band, and how the band was set.
                         "score_bands": {"high": [70, 100], "medium": [40, 69], "low": [0, 39]},
                         "score_band_rule": "high: confirmed high intent, near or unstated timeline, cash/approved "
                                              "mortgage/rent; low: confirmed low intent, or Layer 1 only with sparse data "
                                              "or an edge case; else medium",
                         "leads": truth},
        "manifest": {
            "profile": p.name, "folder": p.folder, "seed": p.seed, "reference_time": _fmt(REFERENCE_TIME),
            "counts": {
                "leads_total": p.leads, "leads_in_pixxi": sum(1 for s in stages if s != "new"),
                "arrivals": sum(1 for s in stages if s == "new"), "listings": len(listings),
                "listing_arrivals": len(arrivals_l), "activity_logs": len(logs) - len(note_arrivals),
                "note_arrivals": len(note_arrivals),
                "stages": counts(p.stages, p.leads), "sources": counts(p.sources, p.leads),
                "products": counts(p.products, p.leads),
                "compliance": counts({"high": p.high_compliance, "low": 1 - p.high_compliance}, p.leads),
                "edge_cases": n_edge,
                "note_styles": {s: sum(1 for t_ in truth if t_["note_style"] == s) for s in styles},
            },
            "regenerate": f"uv run python -m data.synthetic.generate_seed --profile {p.name} --seed {p.seed} "
                          f"--out data/synthetic/batches/{p.folder}",
        },
    }


def write_batch(p: Profile, out_dir: Path | None = None) -> dict:
    data = build_batch(p)
    out = out_dir or BATCH_DIR / p.folder
    out.mkdir(parents=True, exist_ok=True)
    for name, content in data.items():
        (out / f"{name}.json").write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return data
