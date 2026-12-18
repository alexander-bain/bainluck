#!/usr/bin/env python3
"""Step 3-5 — resolve candidate names against Wikidata, choose between namesakes
with the market's own field / league / year, mark every link SURE or UNSURE by a
written rule, and keep a fixed list of public facts per resolved item.

Phases (each resumable; every Wikidata response is cached on disk by wd.py):
  search    wbsearchentities for each distinct surface, most-covering first
  features  query service: P31/P279/P641/P106/P118/P570/P576/P17/P27/P577 + sitelinks
  types     query service: which of our kinds each P31 class falls under (P279*)
  choose    per mention: candidate choice + SURE/UNSURE/UNRESOLVED (rule in RULES.md)
  facts     query service: the fixed fact list, with the property id on every value
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wd  # noqa: E402
from extract import norm  # noqa: E402

WORK = wd.WORK
OUT = os.path.join(WORK, "out")
LOGS = os.path.join(WORK, "logs")
FEATURES = os.path.join(OUT, "features.json")
CLOSURE = os.path.join(OUT, "type_closure.json")
FACTS = os.path.join(OUT, "facts.json")
SEARCHED = os.path.join(OUT, "searched.json")
CAND_PER_SURFACE = 10

# ---------------------------------------------------------------- kinds (types)
# Our kinds reuse the registry's names where they exist (team, person,
# competition, event_concept) and add the three the brief asks for that the
# registry does not have yet (organisation, place, creative_work).
ROOTS = {
    "Q5": "person", "Q15632617": "fictional", "Q95074": "fictional", "Q4271324": "fictional",
    "Q12973014": "team", "Q847017": "team", "Q20639856": "team", "Q1194951": "team",
    "Q623109": "competition",
    "Q13406554": "event_concept", "Q18608583": "event_concept", "Q4504495": "event_concept",
    "Q40231": "event_concept", "Q1656682": "event_concept", "Q27020041": "event_concept",
    "Q132241": "event_concept", "Q15275719": "event_concept",   # R2 fix A: festival, recurring event
    "Q2431196": "creative_work", "Q482994": "creative_work", "Q7366": "creative_work",
    "Q105543609": "creative_work", "Q7725634": "creative_work", "Q7889": "creative_work",
    "Q196600": "creative_work", "Q838948": "creative_work", "Q11424": "creative_work",
    "Q5398426": "creative_work", "Q571": "creative_work",
    "Q486972": "place_core", "Q56061": "place_core", "Q6256": "place_core",
    "Q3624078": "place_core", "Q82794": "place_core", "Q192611": "place_core",
    "Q1048835": "place_core", "Q10864048": "place_core",
    "Q15284": "place_core", "Q515": "place_core", "Q3957": "place_core",
    "Q43229": "organisation", "Q215380": "organisation", "Q2088357": "organisation",
    "Q783794": "organisation", "Q6881511": "organisation", "Q4830453": "organisation",
    "Q17334923": "place_broad", "Q2221906": "place_broad", "Q618123": "place_broad",
    "Q41176": "place_broad", "Q1076486": "place_broad",
}
# Precedence when an item's classes reach several roots.
PRECEDENCE = ["fictional", "person", "team", "competition", "event_concept",
              "creative_work", "place_core", "organisation", "place_broad"]
KIND_OUT = {"place_core": "place", "place_broad": "place"}
STATE_LEVEL = {"Q35657", "Q10864048"}           # US state, first-level division
SETTLEMENT = "Q486972"

# ---------------------------------------------------------------- field context
SPORT = {  # category -> (sport ids for P641, occupation ids for P106)
    "football": ({"Q41323"}, {"Q19204627"}),
    "basketball": ({"Q5372"}, {"Q3665646"}),
    "baseball": ({"Q5369"}, {"Q10871364"}),
    "hockey": ({"Q41466"}, {"Q11774891"}),
    "soccer": ({"Q2736"}, {"Q937857"}),
    "golf": ({"Q5377"}, {"Q11303721"}),
    "tennis": ({"Q847"}, {"Q10833314"}),
    "motorsports": ({"Q1968", "Q5386"}, {"Q10841764", "Q378622"}),
    "mma": ({"Q114466"}, {"Q11607585"}),
    "boxing": ({"Q32112"}, {"Q11338576"}),
    "esports": ({"Q300920"}, {"Q4379701"}),
    "cricket": ({"Q5375"}, {"Q12299841"}),
    "rugby": ({"Q5849"}, set()),
}
ENTERTAINMENT_OCC = {"Q33999", "Q177220", "Q639669", "Q2526255", "Q28389", "Q36180",
                     "Q10800557", "Q10798782", "Q2405480", "Q753110", "Q488205", "Q2252262",
                     "Q183945", "Q130857", "Q855091", "Q3282637", "Q947873", "Q245068"}
POLITICS_OCC = {"Q82955", "Q30461", "Q193391", "Q16533", "Q1930187", "Q40348", "Q372436",
                "Q212238", "Q48352", "Q15686806", "Q4164871", "Q2285706", "Q189290"}
POLITICS = {"politics", "geopolitics", "legal"}
BUSINESS = {"economics", "tech", "crypto", "health", "culture", "science", "finance"}

ALLOWED_KINDS = {"person", "team", "organisation", "place", "creative_work",
                 "competition", "event_concept"}


def jload(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def jsave(path, obj):
    tmp = path + ".part"
    with open(tmp, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def qid(uri: str) -> str:
    return uri.rsplit("/", 1)[-1]


def log(msg: str):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(os.path.join(LOGS, "resolve.log"), "a") as f:
        f.write(line + "\n")


# ---------------------------------------------------------------- data in
US_HINT_WORDS = ("u.s.", " us ", "united states", "american", "congress", "senate", "house",
                 "governor", "supreme court", "white house", "democrat", "republican", "gop",
                 "trump", "biden", "vance", "newsom", "fed ", "federal reserve")


def load_mentions():
    markets = {}
    with open(os.path.join(OUT, "markets.jsonl")) as f:
        for ln in f:
            m = json.loads(ln)
            _MARKET_TITLES[m["market_id"]] = m.get("name") or ""
            t = " " + (m.get("name") or "").lower() + " "
            m["country_hint"] = "Q30" if any(w in t for w in US_HINT_WORDS) else None
            opts = {norm(o) for o in m.get("options", [])}
            if {"democratic party", "republican party"} <= opts or {"democrat", "republican"} <= opts:
                m["country_hint"] = "Q30"   # the U.S. two-party pair as options marks a U.S. race
            markets[m["market_id"]] = m
    mentions = []
    with open(os.path.join(OUT, "mentions.jsonl")) as f:
        for ln in f:
            mentions.append(json.loads(ln))
    return markets, mentions


RULE_TIER = {"option": 1, "option_split": 2, "title_colon": 2, "title_quoted": 2, "title_state": 2, "title_acronym": 2, "title_span": 3}


def tied_markets():
    try:
        tied = set()
        with open(os.path.join(OUT, "links.jsonl")) as f:
            for ln in f:
                x = json.loads(ln)
                if x.get("status") in ("sure", "unsure"):
                    tied.add(x["market_id"])
        return tied
    except FileNotFoundError:
        return set()


def surface_order(mentions):
    """Distinct normalised surfaces: names in >= 3 markets first (most-covering
    first); then names in markets that have no tied entity yet (most such markets
    first, options before title phrases); then the rest by tier."""
    cover = defaultdict(set)
    rep = {}
    tier = {}
    tied = tied_markets()
    for mn in mentions:
        cover[mn["norm"]].add(mn["market_id"])
        rep.setdefault(mn["norm"], Counter())[mn["surface"]] += 1
        tier[mn["norm"]] = min(tier.get(mn["norm"], 9), RULE_TIER.get(mn["rule"], 3))
    awards = set()
    for mn in mentions:
        if mn["rule"] in ("option", "title_quoted", "title_colon", "title_span") and AWARDS_RE.search(_MARKET_TITLES.get(mn["market_id"], "")):
            awards.add(mn["norm"])

    def key(n):
        c = len(cover[n])
        untied = len(cover[n] - tied)
        if c >= 3:
            return (0, 0, -c, 0, len(n), n)
        if n in awards:   # award nominees: needed whole for the nominee example
            return (0, 1, -c, 0, len(n), n)
        name_like = 0 if 2 <= len(n.split()) <= 4 else 1   # "Procter & Gamble" before "Divorces"
        if untied:
            return (1, tier[n], -untied, name_like, len(n), n)
        return (2, tier[n], -c, name_like, len(n), n)
    order = sorted(cover, key=key)
    return [(n, rep[n].most_common(1)[0][0], len(cover[n])) for n in order]


# ---------------------------------------------------------------- phases
def phase_backfill_b(mentions, searched, deadline):
    meta = surface_meta(mentions)
    done = 0
    for n, s in list(searched.items()):
        if "door_b" in s or time.time() > deadline:
            continue
        flt = door_b_filter(n, s["results"], meta)
        if not flt:
            s["door_b_checked"] = True
            continue
        if s.get("door_b_checked") == flt:
            continue
        fb = wd.fulltext(f"{s['surface']} {flt}", limit=5)
        s["door_b"] = {"filter": flt, "ids": [x["title"] for x in fb]}
        done += 1
    jsave(SEARCHED, searched)
    if done:
        log(f"door-B backfill: {done} names")


def phase_search(mentions, max_new: int, deadline: float):
    searched = jload(SEARCHED, {})
    meta = surface_meta(mentions)
    new = 0
    for n, surface, cov in surface_order(mentions):
        if n in searched:
            continue
        if new >= max_new or time.time() > deadline:
            break
        try:
            res = wd.search(surface, limit=10)
        except Exception as e:
            log(f"STOP search at surface={surface!r}: {e}")
            jsave(SEARCHED, searched)
            raise
        searched[n] = {"surface": surface, "coverage": cov, "results": [
            {"id": r["id"], "label": r.get("label"), "description": r.get("description"),
             "match_type": (r.get("match") or {}).get("type"),
             "match_text": (r.get("match") or {}).get("text")} for r in res]}
        flt = door_b_filter(n, searched[n]["results"], meta)
        if flt:
            try:
                fb = wd.fulltext(f"{surface} {flt}", limit=5)
            except Exception as e:
                log(f"STOP fulltext at surface={surface!r}: {e}")
                jsave(SEARCHED, searched)
                raise
            searched[n]["door_b"] = {"filter": flt, "ids": [x["title"] for x in fb]}
        new += 1
        if new % 100 == 0:
            jsave(SEARCHED, searched)
            log(f"searched +{new} (total {len(searched)}) net={wd.stats['network']} cached={wd.stats['cached']}")
    jsave(SEARCHED, searched)
    return searched, new


DOORB = {
    "football": "haswbstatement:P641=Q41323", "basketball": "haswbstatement:P641=Q5372",
    "baseball": "haswbstatement:P641=Q5369", "hockey": "haswbstatement:P641=Q41466",
    "soccer": "haswbstatement:P641=Q2736", "cricket": "haswbstatement:P641=Q5375",
    "rugby": "haswbstatement:P641=Q5849", "esports": "haswbstatement:P641=Q300920",
    "golf": "haswbstatement:P106=Q11303721", "tennis": "haswbstatement:P106=Q10833314",
    "mma": "haswbstatement:P106=Q11607585", "boxing": "haswbstatement:P106=Q11338576",
    "motorsports": "haswbstatement:P106=Q10841764|P106=Q378622",
    "politics": "haswbstatement:P106=Q82955", "geopolitics": "haswbstatement:P106=Q82955",
    "entertainment": "haswbstatement:P106=Q33999|P106=Q177220|P106=Q639669",
}
WORK_FILTER = "haswbstatement:P31=Q11424|P31=Q5398426|P31=Q482994|P31=Q7366|P31=Q7889"
_YEAR = __import__("re").compile(r"\b(19|20)\d{2}\b")
SPORT_WORDS = ("golfer", "basketball", "football", "baseball", "hockey", "soccer", "tennis",
               "racing", "driver", "team", "club", "player", "fighter", "boxer", "cricket",
               "rugby", "esports", "athlete", "coach", "quarterback", "pitcher", "racer")


AWARDS_RE = __import__("re").compile(
    r"oscar|academy award|golden globe|grammy|emmy|bafta|sag award|screen actors|actor award|critics.? choice|"
    r"game awards|tony award|cannes|palme|nominat", __import__("re").I)
_MARKET_TITLES = {}


def surface_meta(mentions):
    meta = defaultdict(Counter)
    for mn in mentions:
        meta[mn["norm"]][(mn.get("category") or "", mn["rule"])] += 1
        if AWARDS_RE.search(_MARKET_TITLES.get(mn["market_id"], "")) and mn["rule"] in ("option", "option_split", "title_quoted", "title_colon"):
            meta[mn["norm"]][("awards", "slot")] += 1
    return meta


def door_b_filter(n, results, meta):
    """Return a haswbstatement filter when a field-filtered full-text search is
    worth one more request for this name, else None (rule written in RULES.md)."""
    m = meta.get(n, Counter())
    sports = Counter()
    one_word_field = Counter()
    for (cat, rule), c in m.items():
        if cat in SPORT and rule in ("option", "option_split", "title_colon", "title_span"):
            sports[cat] += c
        if len(n.split()) == 1 and cat in ("politics", "geopolitics", "entertainment") and rule in ("title_span", "title_colon", "option"):
            one_word_field[cat] += c
    exact_hits = [r for r in results if norm(r.get("label")) == n or (r.get("match_type") in ("label", "alias") and norm(r.get("match_text")) == n)]
    if sports:
        cat = sports.most_common(1)[0][0]
        if any(any(w in (r.get("description") or "").lower() for w in SPORT_WORDS) for r in exact_hits):
            return None
        return DOORB.get(cat)
    ent_opt = sum(c for (cat, rule), c in m.items() if cat in ("entertainment", "culture") and rule in ("option", "option_split", "title_colon", "title_quoted"))
    if ent_opt and len(n.split()) >= 1:
        # a work named as an option: is there an exact hit dated 2023 or later in its description?
        recent_hit = any(any(int(y.group(0)) >= 2023 for y in _YEAR.finditer(r.get("description") or "")) for r in exact_hits)
        person_hit = any(any(w in (r.get("description") or "").lower() for w in ("actor", "actress", "singer", "rapper", "musician", "director", "comedian", "songwriter", "producer", "writer", "host")) for r in exact_hits)
        if not person_hit and (not recent_hit or m.get(("awards", "slot"))):
            return WORK_FILTER   # an awards slot always gets the work search (the film may rank below the poem)
    if one_word_field and not exact_hits:
        return DOORB.get(one_word_field.most_common(1)[0][0])
    return None


FEATURE_PROPS = ["P31", "P279", "P641", "P106", "P118", "P570", "P576", "P17", "P27", "P577", "P54"]


LABELS_B = os.path.join(OUT, "labels_b.json")


def phase_labels_b(searched):
    lb = jload(LABELS_B, {})
    want = sorted({i for s in searched.values()
                   for i in [r["id"] for r in s["results"][:CAND_PER_SURFACE]] + (s.get("door_b") or {}).get("ids", [])
                   if i not in lb})
    for i in range(0, len(want), 150):
        batch = want[i:i + 150]
        vals = " ".join("wd:" + q for q in batch)
        q = ("SELECT ?item ?lab ?alt ?desc WHERE { VALUES ?item { " + vals + " } "
             'OPTIONAL { ?item rdfs:label ?lab FILTER(lang(?lab)="en") } '
             'OPTIONAL { ?item schema:description ?desc FILTER(lang(?desc)="en") } '
             'OPTIONAL { ?item skos:altLabel ?alt FILTER(lang(?alt)="en") } }')
        rows = wd.sparql(q)
        for qq in batch:
            lb.setdefault(qq, {"label": None, "aliases": [], "description": None})
        for r in rows:
            d = lb[qid(r["item"]["value"])]
            if r.get("lab"):
                d["label"] = r["lab"]["value"]
            if r.get("desc"):
                d["description"] = r["desc"]["value"]
            if r.get("alt") and r["alt"]["value"] not in d["aliases"]:
                d["aliases"].append(r["alt"]["value"])
        jsave(LABELS_B, lb)
    return lb


def phase_features(searched):
    feats = jload(FEATURES, {})
    want = []
    for s in searched.values():
        ids = [r["id"] for r in s["results"][:CAND_PER_SURFACE]] + (s.get("door_b") or {}).get("ids", [])
        for i in ids:
            if i not in feats and i not in want:
                want.append(i)
    for i in range(0, len(want), 120):
        batch = want[i:i + 120]
        vals = " ".join("wd:" + q for q in batch)
        props = " ".join("wdt:" + p for p in FEATURE_PROPS)
        q = ("SELECT ?item ?p ?v ?sl WHERE { VALUES ?item { " + vals + " } "
             "OPTIONAL { ?item wikibase:sitelinks ?sl } "
             "OPTIONAL { VALUES ?p { " + props + " } ?item ?p ?v . } }")
        rows = wd.sparql(q)
        for qq in batch:
            feats.setdefault(qq, {"sitelinks": 0, **{p: [] for p in FEATURE_PROPS}})
        for r in rows:
            it = qid(r["item"]["value"])
            f = feats[it]
            if "sl" in r:
                f["sitelinks"] = int(r["sl"]["value"])
            if "p" in r and "v" in r:
                p = r["p"]["value"].rsplit("/", 1)[-1]
                v = r["v"]["value"]
                v = qid(v) if v.startswith("http://www.wikidata.org/entity/") else v
                if v not in f[p]:
                    f[p].append(v)
        jsave(FEATURES, feats)
        log(f"features +{len(batch)} (total {len(feats)})")
    return feats


def phase_types(feats):
    clos = jload(CLOSURE, {})
    want = set()
    for f in feats.values():
        for t in f["P31"] + f["P279"]:
            if t.startswith("Q") and t not in clos:
                want.add(t)
    want = sorted(want)
    roots = " ".join("wd:" + r for r in ROOTS)
    for i in range(0, len(want), 60):
        batch = want[i:i + 60]
        vals = " ".join("wd:" + q for q in batch)
        q = ("SELECT ?t ?root WHERE { VALUES ?t { " + vals + " } VALUES ?root { " + roots +
             " } ?t wdt:P279* ?root . }")
        rows = wd.sparql(q)
        for t in batch:
            clos.setdefault(t, [])
        for r in rows:
            t, root = qid(r["t"]["value"]), qid(r["root"]["value"])
            if root not in clos[t]:
                clos[t].append(root)
        jsave(CLOSURE, clos)
        log(f"types +{len(batch)} (total {len(clos)})")
    return clos


def kind_of(f, clos):
    """Our kind for an item from its P31 classes (P279-only items are classes: None)."""
    if not f["P31"]:
        return None, set()
    reached = set()
    for t in f["P31"]:
        reached.add(t)
        reached.update(clos.get(t, []))
    kinds = {ROOTS[r] for r in reached if r in ROOTS}
    for k in PRECEDENCE:
        if k in kinds:
            return KIND_OUT.get(k, k), reached
    return None, reached


_YR4 = __import__("re").compile(r"\b(19\d{2}|20\d{2})\b")
_re2 = __import__("re")
COLLEGE_WORDS = ("ncaa", "college", "cfb", "cfp", "cbb", "march madness", "division i", "final four", "heisman", "bowl",
                 "big ten", "big 12", "sec ", "acc ", "pac-12", "playoff national championship", "fbs", "fcs")
PRO_WORDS = ("nba", "wnba", "nhl", "nfl", "mlb", "mls", "western conference", "eastern conference", "afc ", "nfc ",
             "pro football", "pro basketball", "stanley cup", "world series", "super bowl")


def college_market_of(title):
    """R2 fix B: "conference" counts as a college word only when the title names no pro league or pro conference."""
    t = " " + title + " "
    if any(w in t for w in COLLEGE_WORDS):
        return True
    return "conference" in t and not any(w in t for w in PRO_WORDS)


def hosting_of(title):
    """R2 fix A: a host *slot*, seed or berth is a team's place, not a location."""
    return (any(w in title for w in ("host", "where", "which country", "which city", "location", "venue"))
            and not any(w in title for w in ("team", "slot", "seed", "berth", "qualif")))


def league_question_of(title):
    """R2 fix C: the market asks which league ("Champions League: League of Champion")."""
    return _re2.search(r"which league|league of (the )?champion|from which league|league will", title) is not None


def event_signal_of(title_raw, surface):
    """R2 fix A: the name is an event when the title writes it with a year after it
    ("Coachella 2027") or after "during" ("rain during Coachella")."""
    if not surface:
        return False
    esc = _re2.escape(surface)
    return (_re2.search(esc + r"\s+(19|20)\d{2}\b", title_raw) is not None
            or _re2.search(r"\bduring\s+(the\s+)?" + esc, title_raw, _re2.I) is not None)


def context_fit(kind, f, reached, mention, market):
    """'match' (positive evidence for this field), 'neutral', or 'mismatch'."""
    fit = _context_fit(kind, f, reached, mention, market)
    cat = (market.get("category") or "").lower()
    if fit == "neutral" and cat not in SPORT and kind != "place" and desc_evidence(cat, mention):
        return "match"
    return fit


def _context_fit(kind, f, reached, mention, market):
    cat = (market.get("category") or "").lower()
    title = (market.get("name") or "").lower()
    rule = mention["rule"]
    is_option = mention["role"] == "option"
    if mention["role"] == "title" and event_signal_of(market.get("name") or "", mention.get("surface")):
        if kind == "event_concept":
            return "match"
        if kind == "place":
            return "mismatch"   # R2 fix A: "rain during Coachella 2027" is the festival, not the city
    if kind == "event_concept":   # year: "UEFA Euro 2008 qualifying" is not a 2027 market's event
        yrs = [int(y) for y in _YR4.findall(mention.get("_label") or "")]
        my = market.get("year_hint") or (int(market["resolution_date"][:4]) if market.get("resolution_date") else 2026)
        if yrs and min(abs(y - my) for y in yrs) > 1:
            return "mismatch"
    if rule == "title_state":
        return "match" if "Q35657" in f["P31"] else "mismatch"
    if market.get("country_hint") == "Q30" and cat in POLITICS and kind == "organisation" and "Q7278" in reached:
        ctry = set(f["P17"])   # a party in a U.S. race is a U.S. party ("Democratic party")
        if ctry:
            return "match" if "Q30" in ctry else "mismatch"
    if cat in SPORT:
        sports, occs = SPORT[cat]
        if kind == "team":
            womens_market = any(w in title for w in ("women", "wnba", "nwsl", "(w)", " wsl", "liga f", "frauen", "ladies", "femin"))
            womens_team = any(w in ((mention.get("_label") or "") + " " + (mention.get("_desc") or "")).lower()
                              for w in ("women", "ladies", "femin", "female", "frauen"))
            if womens_team and not womens_market:
                return "mismatch"
            mens_team = (" men's " in " " + ((mention.get("_label") or "") + " " + (mention.get("_desc") or "")).lower() + " ") and not womens_team
            if womens_market and mens_team:
                return "mismatch"   # "College Basketball (W)" is not the men's team
            college_team = any(w in ((mention.get("_desc") or "") + " " + (mention.get("_label") or "")).lower()
                               for w in ("college", "university", "intercollegiate", "ncaa"))
            college_market = college_market_of(title)
            if college_team and not college_market and (is_option or rule == "title_colon"):
                return "mismatch"   # "Anthony Davis Next Team: Portland" is the Trail Blazers, not the Pilots
            if set(f["P641"]) & sports:
                return "match"
            return "mismatch" if f["P641"] else "neutral"
        competitor_slot = is_option or rule == "title_colon"   # "Philadelphia: Stage of Elimination"
        if kind == "person" and is_option and " team" in " " + title:
            return "mismatch"   # "Top 5 Ranked Teams: Duke" is the team, not Dave Bing ("Duke")
        if kind == "person":
            if set(f["P106"]) & occs or set(f["P641"]) & sports:
                return "match"
            if not competitor_slot:   # a coach, owner or performer named in a sports title
                return "neutral"
            return "mismatch" if f["P106"] else "neutral"
        if competitor_slot:
            hosting = hosting_of(title)
            if kind == "place":
                return "match" if hosting else "mismatch"
            if is_option and kind == "competition" and league_question_of(title):
                return "match" if set(f["P641"]) & sports else "neutral"   # R2 fix C
            if kind in ("organisation", "creative_work") or (is_option and kind in ("event_concept", "competition")):
                return "mismatch"
        if kind in ("competition", "event_concept"):
            return "match" if set(f["P641"]) & sports else "neutral"
        if kind == "creative_work":
            return "mismatch"
        return "neutral"
    if cat == "weather":   # a city, region or country, not a crater or a building
        return "match" if kind == "place" and {"Q486972", "Q56061", "Q6256", "Q82794", "Q15284", "Q515"} & reached else "mismatch"
    if cat in POLITICS:
        if kind == "team":
            return "mismatch"
        if kind == "person":
            return "match" if set(f["P106"]) & POLITICS_OCC else ("neutral" if not f["P106"] else "neutral")
        if kind == "organisation":
            return "match" if {"Q7278", "Q7210356", "Q327333", "Q7188", "Q484652", "Q1335818", "Q43702"} & reached else "neutral"
        if kind == "place":
            if f["sitelinks"] < 20:
                return "neutral"   # R2 fix D: a small place is no evidence in politics
            return "match" if {"Q6256", "Q3624078", "Q56061", "Q192611", "Q1048835", "Q10864048", "Q486972"} & reached else "neutral"
        if kind == "creative_work":
            return "mismatch" if is_option else "neutral"
        return "neutral"
    if AWARDS_RE.search(title) and (is_option or rule in ("title_quoted", "title_colon")) \
            and kind not in ("person", "creative_work"):
        return "mismatch"   # an awards slot names a nominee: a person or a work, not "Wildwood, New Jersey"
    if kind == "creative_work" and AWARDS_RE.search(title):
        # the award decides the kind of work, and nominees are recent
        if __import__("re").search(r"game awards", title):
            need = {"Q7889"}
        elif __import__("re").search(r"grammy", title):
            need = {"Q482994", "Q7366", "Q105543609"}
        else:
            need = {"Q2431196", "Q11424", "Q5398426"}
        if not (need & reached):
            return "mismatch"
        yrs = [int(v[:4]) for v in f["P577"] if v[:4].isdigit()]
        my = market.get("year_hint") or (int(market["resolution_date"][:4]) if market.get("resolution_date") else 2026)
        if yrs and min(yrs) < my - 8 and not __import__("re").search(r"game awards", title):
            return "mismatch"
        if not yrs:
            return "neutral"   # no publication date: the year rule cannot vouch for it, so no evidence
    if cat == "entertainment":
        if kind == "person":
            return "match" if set(f["P106"]) & ENTERTAINMENT_OCC else "neutral"
        if kind == "creative_work":
            return "match"
        if kind == "team":
            return "mismatch"
        return "neutral"
    if cat in BUSINESS:
        if kind == "team":
            return "mismatch"
        if kind == "organisation":
            return "match" if {"Q4830453", "Q891723", "Q327333", "Q7188", "Q484652", "Q783794", "Q6881511"} & reached else "neutral"
        if kind == "place":
            return "match" if {"Q6256", "Q3624078", "Q486972", "Q10864048"} & reached else "neutral"
        return "neutral"
    return "neutral"


_BORN = __import__("re").compile(r"\(born (1[0-8]\d\d|190\d|191[0-5])\)|\((1[0-8]\d\d|190\d|191[0-5])\s*[–-]\s*\d{4}\)")
DESC_EVIDENCE = {
    "politics": ("politician", "senator", "governor", "mayor", "minister", "president", "member of", "representative",
                 "judge", "diplomat", "party", "official", "secretary", "lawyer", "activist", "candidate"),
    "geopolitics": ("politician", "president", "minister", "leader", "military", "diplomat", "official", "party"),
    "legal": ("judge", "lawyer", "attorney", "politician", "official", "court"),
    "entertainment": ("actor", "actress", "singer", "rapper", "musician", "comedian", "director", "band", "musical group",
                      "songwriter", "television", "film", "model", "presenter", "host", "artist", "dancer", "youtuber",
                      "streamer", "influencer", "producer", "writer", "author", "girl group", "boy group", "duo"),
    "economics": ("company", "business", "executive", "entrepreneur", "bank", "investor", "economist", "corporation",
                  "chain", "manufacturer", "retailer", "airline", "brand"),
    "tech": ("company", "business", "executive", "entrepreneur", "engineer", "computer scientist", "corporation",
             "startup", "software", "technology", "investor", "laboratory", "agency"),
}


def desc_evidence(cat, mention):
    d = (mention.get("_desc") or "").lower()
    if not d:
        return False
    if cat and cat not in SPORT and cat in d:   # "Canadian professional pickleball player", "chess player"
        return True
    return any(w in d for w in DESC_EVIDENCE.get(cat, ()))


def defunct(kind, f, desc=None):
    if kind == "person":
        return bool(f["P570"]) or bool(_BORN.search(desc or ""))   # "(born 1741)" with no date of death
    if kind in ("team", "organisation", "competition", "place"):
        return bool(f["P576"])
    return False


def compact(x):
    return norm((x or "").replace(".", "").replace("’", "'"))


import re as _re
_LEGAL = _re.compile(r",?\s+(inc\.?|incorporated|corporation|corp\.?|co\.?|company|ltd\.?|limited|llc|l\.l\.c\.|plc|s\.a\.|sa|ag|se|n\.v\.|nv|gmbh|s\.p\.a\.|holdings|group)$", _re.I)
_PAREN = _re.compile(r"\s*\([^)]*\)\s*$")


def variants(t):
    """The term itself, without a trailing legal form ("Apple Inc."), and without a
    trailing parenthesised disambiguator ("Apple (company)")."""
    out = [t]
    p = _PAREN.sub("", t)
    if p != t:
        out.append(p)
    for x in list(out):
        l2 = _LEGAL.sub("", x)
        if l2 != x and l2.strip():
            out.append(l2)
    return out


_LB = {}


def _accent_key(x):
    """Lower case, punctuation and spaces dropped, accents KEPT ("Vancé" != "Vance")."""
    return "".join(ch for ch in (x or "").casefold() if ch.isalnum())


def exact_accents(surface_raw, r):
    terms = [r.get("label")]
    if r.get("match_type") in ("label", "alias"):
        terms.append(r.get("match_text"))
    d = _LB.get(r["id"])
    if d:
        terms.append(d.get("label"))
        terms.extend(d.get("aliases") or [])
    k = _accent_key(surface_raw)
    return any(_accent_key(v) == k for t in terms if t for v in variants(t))


def exact(surface_norm, r):
    """Exact = the item's English label or ANY English alias equals the name (after the
    registry's normalize_alias; dots dropped too, so "U.S." = "US")."""
    sc = surface_norm.replace(" ", "") if len(surface_norm) <= 6 else None
    terms = [r.get("label")]
    if r.get("match_type") in ("label", "alias"):
        terms.append(r.get("match_text"))
    d = _LB.get(r["id"])
    if d:
        terms.append(d.get("label"))
        terms.extend(d.get("aliases") or [])
    for t0 in terms:
        if not t0:
            continue
        for t in variants(t0):
            if norm(t) == surface_norm or compact(t) == surface_norm:
                return True
            if sc and compact(t).replace(" ", "") == sc and len(sc) >= 2:
                return True
    return False


def choose(mention, market, searched, feats, clos, lb=None):
    s = searched.get(mention["norm"])
    if not s:
        return None  # not searched yet
    cands = []
    pool = list(s["results"][:CAND_PER_SURFACE])
    seen_ids = {r["id"] for r in pool}
    for j, i in enumerate((s.get("door_b") or {}).get("ids", [])):
        if i in seen_ids or not lb or i not in lb:
            continue
        d = lb[i]
        al = [a for a in d["aliases"] if norm(a) == mention["norm"]]
        pool.append({"id": i, "label": d["label"], "description": d["description"],
                     "match_type": "alias" if al else "label", "match_text": al[0] if al else d["label"],
                     "door": "B", "b_rank": j})
    considered = []
    other_max, other_q = 0, None   # the most-linked exact sense that is NOT one of our kinds
    for rank, r in enumerate(pool):
        f = feats.get(r["id"])
        if not f:
            continue
        kind, reached = kind_of(f, clos)
        d_ = (_LB.get(r["id"]) or {})
        mention = {**mention, "_label": r.get("label") or d_.get("label"), "_desc": r.get("description") or d_.get("description")}
        if kind not in ALLOWED_KINDS:
            short_top = rank == 0 and r.get("door", "A") == "A" and len(mention["norm"].replace(" ", "")) <= 3
            if (exact(mention["norm"], r) or short_top) and f["sitelinks"] > other_max:
                other_max, other_q = f["sitelinks"], r["id"]
            continue
        fit = context_fit(kind, f, reached, mention, market)
        considered.append({"qid": r["id"], "label": r.get("label"), "description": (r.get("description") or "")[:90],
                           "kind": kind, "fit": fit, "exact": exact(mention["norm"], r),
                           "defunct": defunct(kind, f, mention.get("_desc")), "sitelinks": f["sitelinks"], "door": r.get("door", "A")})
        if fit == "mismatch":
            continue
        recent = False
        if kind == "creative_work":   # year: a work from the market's own years beats an old namesake
            yrs = [int(v[:4]) for v in f["P577"] if v[:4].isdigit()]
            my = market.get("year_hint") or (int(market["resolution_date"][:4]) if market.get("resolution_date") else 2026)
            recent = bool(yrs) and min(yrs) >= my - 3
        ex_ = exact(mention["norm"], r)
        if ex_ and len(mention["norm"].split()) == 1 and not exact_accents(mention.get("surface"), r):
            ex_ = False   # R2 fix D: a one-word name must match its accents too
        cands.append({"qid": r["id"], "label": r.get("label"), "description": r.get("description"),
                      "kind": kind, "fit": fit, "exact": ex_, "n_sports": len(f["P641"]),
                      "defunct": defunct(kind, f, mention.get("_desc")), "sitelinks": f["sitelinks"], "rank": rank,
                      "door": r.get("door", "A"), "b_rank": r.get("b_rank"), "recent": recent})
    one_word = len(mention["norm"].split()) == 1
    # floor (U0'): a candidate that is not an exact label/alias match is kept only when it came
    # from the field-filtered search (a prefix hit from the first search is never linked)
    cands = [c for c in cands if c["exact"] or c["door"] == "B"]
    if one_word:  # floor: a one-word name links only on an exact label/alias match ...
        exact_c = [c for c in cands if c["exact"]]
        if not exact_c:  # ... or (S6) as a surname, via the field-filtered search's top hit
            sb = [c for c in cands if c["door"] == "B" and c["b_rank"] == 0 and c["kind"] == "person"
                  and norm(c["label"]).split()[-1:] == [mention["norm"]] and not c["defunct"]]
            if sb:
                c = sb[0]
                return {"status": "unsure", "qid": c["qid"], "label": c["label"], "description": c["description"],
                        "kind": c["kind"], "fit": c["fit"], "exact": False, "sitelinks": c["sitelinks"],
                        "reasons": ["S6 surname only, top hit of the field-filtered search"],
                        "runner_up": None, "runner_up_label": None, "n_candidates": len(cands), "door": "B",
                        "considered": considered}
            tb = [c for c in cands if c["door"] == "B" and c["b_rank"] == 0 and c["kind"] == "team" and c["fit"] == "match"
                  and norm(c["label"]).startswith(mention["norm"] + " ") and not c["defunct"]]
            if tb:
                c = tb[0]
                return {"status": "unsure", "qid": c["qid"], "label": c["label"], "description": c["description"],
                        "kind": c["kind"], "fit": c["fit"], "exact": False, "sitelinks": c["sitelinks"],
                        "reasons": ["S8 team short name, top hit of the field-filtered search"],
                        "runner_up": None, "runner_up_label": None, "n_candidates": len(cands), "door": "B",
                        "considered": considered}
        cands = exact_c
    if not cands:
        return {"status": "unresolved", "reason": "no candidate of an allowed kind fits the market",
                "considered": considered}
    for c in cands:
        c["score"] = math.log(c["sitelinks"] + 1) + (2.0 if c["fit"] == "match" else 0.0) + (3.0 if c.get("recent") else 0.0)
    cands.sort(key=lambda c: (not c["exact"], c["defunct"], -c["score"], c["rank"]))
    best = cands[0]
    if one_word and mention["rule"] == "title_span" and best["fit"] != "match":
        return {"status": "unresolved", "considered": considered,     # U2
                "reason": "U2 one-word title phrase with no field evidence for any candidate"}
    if len(mention["norm"].replace(" ", "")) <= 3 and other_max * 2 >= max(best["sitelinks"], 1):
        return {"status": "unresolved", "considered": considered,     # U1b: short code, other sense close
                "reason": f"U1b short name; non-kept sense {other_q} has {other_max} sitelinks vs {best['sitelinks']}"}
    if other_max >= 10 * max(best["sitelinks"], 1) and not (best["fit"] == "match" and best["kind"] in ("organisation", "person", "team")):   # U1: the name's main sense is not ours
        return {"status": "unresolved", "considered": considered,
                "reason": f"U1 main sense {other_q} ({other_max} sitelinks) is not a person/team/organisation/place/work"}
    rivals = [c for c in cands[1:] if c["exact"] and not c["defunct"]
              and c["sitelinks"] * 4 >= max(best["sitelinks"], 1)
              and not (best.get("recent") and c["kind"] == "creative_work" and not c.get("recent"))]
    reasons = []
    if not best["exact"]:
        reasons.append("S1 no exact label/alias match")
    if best["fit"] != "match" and not (best["fit"] == "neutral" and market.get("category") not in SPORT and not one_word and best["kind"] == "place"):
        reasons.append("S2 no positive field evidence")
    if best["defunct"]:
        reasons.append("S3 deceased or dissolved")
    if rivals:
        reasons.append(f"S4 rival {rivals[0]['qid']} within 4x sitelinks")
    elif other_max * 4 >= max(best["sitelinks"], 1):
        reasons.append(f"S4 non-kept sense {other_q} within 4x sitelinks")
    if one_word and best["fit"] != "match":
        reasons.append("S5 one-word name without field evidence")
    if not (best.get("description") or (_LB.get(best["qid"]) or {}).get("description")) and best["sitelinks"] < 3:
        reasons.append("S7 too little on the page: no description and under 3 sitelinks")
    if best["kind"] == "team" and best.get("n_sports", 0) > 1 and market.get("category") in SPORT:
        reasons.append("S9 a multi-sport club or program in a one-sport market")   # R2 fix E
    return {"status": "sure" if not reasons else "unsure", "qid": best["qid"], "label": best["label"],
            "description": best["description"], "kind": best["kind"], "fit": best["fit"],
            "exact": best["exact"], "sitelinks": best["sitelinks"], "reasons": reasons,
            "runner_up": (cands[1]["qid"] if len(cands) > 1 else None),
            "runner_up_label": (cands[1]["label"] if len(cands) > 1 else None),
            "n_candidates": len(cands), "door": best["door"], "considered": considered}


def decision_key(mn, market):
    """Everything about the market that the rules read, so one cached decision is never
    reused for a market whose context differs (rule, title flags, year)."""
    title = (market.get("name") or "").lower()
    hosting = hosting_of(title)
    awards = bool(AWARDS_RE.search(title))
    flags = (
        awards,
        "game awards" in title, "grammy" in title,
        " team" in " " + title,
        college_market_of(title),
        league_question_of(title),
        mn["role"] == "title" and event_signal_of(market.get("name") or "", mn.get("surface")),
        any(w in title for w in ("women", "wnba", "nwsl", "(w)", " wsl", "liga f", "frauen", "ladies", "femin")),
        market.get("year_hint") or (int(market["resolution_date"][:4]) if market.get("resolution_date") else 2026),
    )
    return (mn["norm"], market.get("category") or "", mn["role"], mn["rule"] == "title_state",
            market.get("country_hint"), hosting, mn["rule"]) + flags


def phase_choose(markets, mentions, searched, feats, clos):
    lb = jload(LABELS_B, {})
    _LB.clear()
    _LB.update(lb)
    links = []
    cache = {}

    def choose_cached(mn):
        m = markets[mn["market_id"]]
        k = decision_key(mn, m)
        if k not in cache:
            cache[k] = choose(mn, m, searched, feats, clos, lb)
        c = cache[k]
        if c is None:
            return None
        return {kk: vv for kk, vv in c.items() if kk != "considered"}
    resolved_option_norms = defaultdict(set)
    for mn in mentions:
        if mn["rule"] == "option_split":
            continue
        c = choose_cached(mn)
        if c is None:
            continue
        links.append({**mn, **c})
        if c["status"] != "unresolved" and mn["rule"] == "option":
            resolved_option_norms[mn["market_id"]].add(mn["norm"])
    for mn in mentions:   # split an option only when the whole option did not resolve
        if mn["rule"] != "option_split":
            continue
        if mn.get("parent_norm") in resolved_option_norms.get(mn["market_id"], set()):
            continue
        c = choose_cached(mn)
        if c is None:
            continue
        links.append({**mn, **c})
    with open(os.path.join(OUT, "links.jsonl.part"), "w") as f:
        for ln in links:
            f.write(json.dumps(ln) + "\n")
    os.replace(os.path.join(OUT, "links.jsonl.part"), os.path.join(OUT, "links.jsonl"))
    with open(os.path.join(OUT, "decisions.jsonl.part"), "w") as f:
        for k, c in cache.items():
            if c is None:
                continue
            f.write(json.dumps({"norm": k[0], "category": k[1], "role": k[2], "title_state": k[3],
                                "country_hint": k[4], "hosting": k[5], "rule": k[6], "key": list(k[7:]), **c}) + "\n")
    os.replace(os.path.join(OUT, "decisions.jsonl.part"), os.path.join(OUT, "decisions.jsonl"))
    tied = {ln["market_id"] for ln in links if ln["status"] in ("sure", "unsure")}
    tied_sure = {ln["market_id"] for ln in links if ln["status"] == "sure"}
    st = Counter(ln["status"] for ln in links)
    log(f"choose: links={len(links)} {dict(st)} markets_tied={len(tied)}/{len(markets)} "
        f"({100*len(tied)/max(len(markets),1):.1f}%) sure-only={100*len(tied_sure)/max(len(markets),1):.1f}%")
    return links, len(tied) / max(len(markets), 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=1000)
    ap.add_argument("--per-round", type=int, default=300)
    ap.add_argument("--deadline", type=str, default="", help="epoch seconds to stop searching")
    ap.add_argument("--stop-coverage", type=float, default=0.90)
    ap.add_argument("--choose-only", action="store_true")
    a = ap.parse_args()
    deadline = float(a.deadline) if a.deadline else time.time() + 3 * 3600
    markets, mentions = load_mentions()
    log(f"loaded markets={len(markets)} mentions={len(mentions)}")
    for mn in mentions:
        if mn["rule"] == "title_state":
            markets[mn["market_id"]]["country_hint"] = "Q30"
    if a.choose_only:
        searched = jload(SEARCHED, {})
        feats, clos = jload(FEATURES, {}), jload(CLOSURE, {})
        phase_choose(markets, mentions, searched, feats, clos)
        return 0
    for rnd in range(a.rounds):
        markets, mentions = load_mentions()
        for mn in mentions:   # title_state mentions mark the market as U.S.
            if mn["rule"] == "title_state":
                markets[mn["market_id"]]["country_hint"] = "Q30"
        searched, new = phase_search(mentions, a.per_round, deadline)
        phase_backfill_b(mentions, searched, deadline)
        phase_labels_b(searched)
        feats = phase_features(searched)
        clos = phase_types(feats)
        _, cov = phase_choose(markets, mentions, searched, feats, clos)
        if cov >= a.stop_coverage:
            log(f"BOUND reached: {cov:.3f} of markets have >=1 tied entity")
            break
        if new == 0:
            log("no surfaces left to search (or deadline)")
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
