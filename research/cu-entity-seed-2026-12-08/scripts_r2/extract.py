#!/usr/bin/env python3
"""Step 2 — candidate entity names from the open markets, by CODE.

Input : raw/api/browse_*.json (+ raw/api/detail_*.json for full option lists)
Output: out/markets.jsonl   one row per open market (deduped by id)
        out/mentions.jsonl  one row per (market, surface, rule)

Rules (each mention records the rule that produced it):
  option            an option name that looks like a name (not yes/no, a number,
                    a date, a threshold, a bucket or a placeholder)
  option_split      one side of an option joined by " or " / " and " / " & " / "/"
                    (only used when the whole option does not resolve)
  title_colon       the text before ":" in "Steph Curry: Retirement"
  title_state       a U.S. state named in the title, or a district code "NJ-07"
  title_span        a run of capitalised words in the title (after dropping
                    question words, months, weekdays and generic market words)
Nothing here calls a model.
"""
from __future__ import annotations

import glob
import json
import os
import re
import sys
import unicodedata
from collections import Counter

WORK = os.path.expanduser("~/.bainluck/cu-entity-seed-2026-12-08")
RAW = os.path.join(WORK, "raw", "api")
OUT = os.path.join(WORK, "out")

_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def norm(s: str | None) -> str:
    """Same shape as entity_registry.normalize_alias (diacritics, lower, non-alnum -> space)."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    return re.sub(r"\s+", " ", _NON_ALNUM.sub(" ", s)).strip()


US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
    "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
}
STATE_NAMES = sorted(US_STATES.values(), key=len, reverse=True)
_STATE_RE = re.compile(r"\b(" + "|".join(re.escape(s) for s in STATE_NAMES) + r")\b")
_DISTRICT_CODE_RE = re.compile(r"\b(" + "|".join(US_STATES) + r")-(\d{1,2}|AL)\b")

MONTHS = {"january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december", "jan", "feb", "mar", "apr",
          "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec"}
WEEKDAYS = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}

# Capitalised words that start sentences or name market mechanics, never a name.
STOP_CAPS = {
    "will", "who", "what", "when", "which", "where", "why", "how", "whose", "is", "are",
    "was", "were", "does", "do", "did", "can", "could", "would", "should", "has", "have",
    "yes", "no", "up", "down", "above", "below", "over", "under", "before", "after", "by",
    "in", "on", "at", "for", "to", "from", "with", "without", "between", "more", "less",
    "than", "higher", "lower", "highest", "lowest", "most", "least", "top", "next", "first",
    "last", "a", "an", "the", "this", "that", "these", "any", "all", "each", "every",
    "winner", "winners", "win", "wins", "won", "odds", "price", "prices", "market", "markets",
    "close", "range", "total", "exactly", "or", "and", "vs", "vs.", "v", "if", "not", "new?",
    "today", "tomorrow", "tonight", "week", "weekend", "month", "year", "season", "end",
    "q1", "q2", "q3", "q4", "h1", "h2", "et", "pt", "est", "edt", "utc", "kst", "am", "pm",
    "announce", "announces", "announced", "official", "officially", "say", "says", "said",
    "mention", "mentions", "during", "until", "since", "per", "via", "times", "time",
    "number", "count", "rate", "level", "change", "increase", "decrease", "hit", "reach",
    "game", "games", "match", "matches", "round", "series", "final", "finals", "race",
    "election", "elections", "primary", "nominee", "nomination", "president", "presidential",
    "party", "district", "house", "senate", "assembly", "governor", "mayor", "seat", "seats",
    "lead", "leader", "leaders", "ranked", "rank", "ranking", "make", "makes", "get", "gets",
    "be", "become", "becomes", "out", "off", "back", "again", "still", "ever", "yet",
    "his", "her", "their", "its", "our", "your", "my", "he", "she", "they", "we", "you", "it",
    "i", "me", "us?", "decision", "decisions",
    # generic market acronyms that are never the thing a market is about
    "ai", "agi", "asi", "ipo", "gdp", "cpi", "ppi", "pce", "etf", "ceo", "cfo", "cto", "mvp", "tv",
    "qb", "rb", "wr", "te", "ot", "ko", "tko", "ev", "evs", "yoy", "mom", "bps", "atl", "ath",
}
# One-word title phrases that are market words, never a name on their own (they may
# still sit inside a longer name such as "UEFA Champions League").
GENERIC_SINGLE = {
    "qualifying", "qualifiers", "qualifier", "playoffs", "playoff", "champion", "champions",
    "championship", "regular", "postseason", "preseason", "division", "conference", "league",
    "cup", "tournament", "group", "stage", "phase", "standings", "draft", "trophy", "award",
    "awards", "nominations", "nomination", "nominees", "finals", "semifinal", "semifinals",
    "quarterfinal", "quarterfinals", "title", "record", "points", "goals", "assists", "leader",
    "leaders", "team", "teams", "player", "players", "coach", "rookie", "runner-up", "runner",
    "relegation", "promotion", "elimination", "advance", "top", "bottom", "place", "finish",
    "national", "international", "global", "world", "federal", "state", "city", "county",
}
# Words that may sit INSIDE a name between capitalised words.
CONNECTORS = {"of", "the", "de", "del", "della", "di", "da", "do", "dos", "das", "du", "des",
              "la", "le", "les", "los", "las", "van", "von", "der", "den", "y", "e", "&",
              "al", "bin", "ibn", "el", "for", "upon", "on"}
_TOKEN_RE = re.compile(r"[A-Za-z0-9À-ɏ][A-Za-z0-9À-ɏ'’.\-&]*|&")

NON_ENTITY_OPTIONS = {
    "yes", "no", "up", "down", "over", "under", "other", "others", "field", "the field",
    "none", "no one", "nobody", "tie", "draw", "any other", "someone else", "another",
    "not listed", "neither", "both", "unknown", "n a", "na", "none of the above",
    "no winner", "no change", "unchanged", "hold", "cut", "hike", "increase", "decrease",
    "even", "odd", "higher", "lower", "same", "flat", "rise", "fall", "yes ", "other candidate",
    "another candidate", "any other candidate", "someone else wins", "no nominee", "tbd",
    "independent", "democratic", "republican", "democrat", "gop",
}
_OPTION_REJECT_START = re.compile(
    r"^(above|below|over|under|before|after|between|more than|less than|at least|at most|"
    r"exactly|fewer|up to|no more|not |no |yes|by |in |on |within|from |less|more|"
    r"top |bottom |round |r\d|week |day |month |quarter |q[1-4]\b|h[12]\b|game |set |"
    r"leg |map |\+|-|<|>|=|~|≥|≤)", re.I)
_DIGITY = re.compile(r"\d")
_NAME_WITH_DIGITS = re.compile(r"^(?:[A-Z][\w'’.\-]*\s)*(?:\d{2}ers|[A-Z][\w'’.\-]*\s\d{2}|Formula 1|F1)\b")
_PARTY_TAG = re.compile(r"\s*\((?:D|R|I|L|G|Dem|Rep|Ind|Lab|Con|LD|SNP|Green)\)\s*$")


def clean_option(name: str) -> str | None:
    s = (name or "").strip()
    if not s:
        return None
    s = _PARTY_TAG.sub("", s).strip()
    n = norm(s)
    if not n or n in NON_ENTITY_OPTIONS or len(n) < 2:
        return None
    if any(c in s for c in "%$°£€¥#"):
        return None
    if _OPTION_REJECT_START.match(s):
        return None
    toks = n.split()
    if any(t in MONTHS for t in toks) and _DIGITY.search(s):
        return None
    if all(t in MONTHS or t in WEEKDAYS for t in toks):
        return None
    if _DIGITY.search(s) and not _NAME_WITH_DIGITS.match(s):
        return None
    if not any(ch.isupper() for ch in s):  # all-lowercase options are buckets/phrases
        return None
    if len(toks) > 7:  # a sentence, not a name
        return None
    return s


def split_option(s: str) -> list[str]:
    parts = re.split(r"\s+(?:or|and|&)\s+|\s*/\s*", s)
    parts = [p.strip() for p in parts if p and p.strip()]
    return parts if len(parts) > 1 else []


def title_spans(title: str) -> list[str]:
    t = re.sub(r"\(\s*\d{4}(?:[-–]\d{2,4})?\s*\)", " ", title)   # "(2028)"
    t = re.sub(r"[?!:;,\"“”()\[\]{}|]", " | ", t)
    toks = _TOKEN_RE.findall(t.replace("|", " | ")) if "|" not in t else []
    # rebuild token list keeping the "|" breaks
    toks = []
    for chunk in t.split("|"):
        toks.extend(_TOKEN_RE.findall(chunk))
        toks.append("|")
    spans, cur = [], []

    def flush():
        while cur and (norm(cur[-1]) in CONNECTORS or norm(cur[-1]) in STOP_CAPS):
            cur.pop()
        while cur and (norm(cur[0]) in CONNECTORS or norm(cur[0]) in STOP_CAPS):
            cur.pop(0)
        if cur:
            spans.append(" ".join(cur))
        cur.clear()

    for tok in toks:
        if tok == "|":
            flush()
            continue
        raw = tok.rstrip(".'’") if not re.match(r"^(?:[A-Z]\.){2,}$|^(?:St|Jr|Sr|Mt|Ft)\.$", tok) else tok
        if raw.endswith("'s") or raw.endswith("’s"):
            raw_base = raw[:-2]
            possessive = True
        else:
            raw_base, possessive = raw, False
        n = norm(raw_base)
        is_cap = bool(raw_base) and (raw_base[0].isupper() or re.match(r"^\d{2}ers$", raw_base) is not None
                                     or re.match(r"^[a-z][A-Z]", raw_base) is not None)   # xAI, eBay
        if n in MONTHS or n in WEEKDAYS or re.fullmatch(r"\d+(st|nd|rd|th)?", n or "x"):
            flush()
            continue
        if is_cap and n not in STOP_CAPS:
            cur.append(raw_base)
            if possessive:
                flush()
        elif cur and n in CONNECTORS and tok[0].islower():
            cur.append(tok)
        elif is_cap and n in STOP_CAPS:
            flush()
        else:
            flush()
    flush()
    out = []
    for s in spans:
        if len(norm(s)) >= 2 and not re.fullmatch(r"[\d\s.\-]+", s):
            out.append(s)
    return out


def load_markets() -> dict[int, dict]:
    """Round 1 pages (Dec 8) first, then round 2 pages (Dec 9): a market read in both keeps
    its round 2 snapshot, so names and options are the newer ones."""
    markets: dict[int, dict] = {}
    r1 = sorted(glob.glob(os.path.join(RAW, "browse_*.json")))
    r2 = sorted(glob.glob(os.path.join(os.path.dirname(RAW), "api_r2", "browse_*.json")))
    seen_r2 = set()
    for p in r2:
        with open(p) as f:
            for it in json.load(f).get("items", []):
                seen_r2.add(it["id"])
    files = [x for x in r1] + [x for x in r2]
    for p in files:
        is_r2 = "api_r2" in p
        with open(p) as f:
            d = json.load(f)
        for it in d.get("items", []):
            if not is_r2 and it["id"] in seen_r2:
                continue   # the round 2 read of this market wins
            m = markets.setdefault(it["id"], {
                "market_id": it["id"], "name": it["name"],
                "category": it.get("llm_sport_category"), "source": it.get("source"),
                "resolution_date": it.get("resolution_date"),
                "outcome_count": it.get("outcome_count"), "options": [],
                "options_complete": False, "fetched_from": ("api_r2/" if is_r2 else "api/") + os.path.basename(p),
                "round": 2 if is_r2 else 1,
            })
            for o in it.get("top_outcomes", []):
                if o.get("name") and o["name"] not in m["options"]:
                    m["options"].append(o["name"])
    for p in glob.glob(os.path.join(RAW, "detail_*.json")):
        with open(p) as f:
            d = json.load(f)
        mid = d.get("id")
        if mid in markets:
            names = [o.get("name") for o in d.get("outcomes", []) if o.get("name")]
            if names:
                m = markets[mid]
                for n in names:
                    if n not in m["options"]:
                        m["options"].append(n)
                m["options_complete"] = True
    for m in markets.values():
        if (m.get("outcome_count") or 0) <= len(m["options"]):
            m["options_complete"] = True
    return markets


YEAR_RE = re.compile(r"\b(20[2-4]\d)\b")


SPORT_CATS = {"football", "basketball", "baseball", "hockey", "soccer", "golf", "tennis",
              "motorsports", "mma", "boxing", "esports", "cricket", "rugby"}
_TRAILING_ST = re.compile(r"\s+St\.?$")


# Code rule `title_acronym`: common acronyms in titles, expanded to the name Wikidata
# labels the thing with; the expansion is then searched like any other name.
ACRONYMS = {
    "US": "United States", "U.S.": "United States", "USA": "United States", "U.S.A.": "United States",
    "UK": "United Kingdom", "U.K.": "United Kingdom", "EU": "European Union", "E.U.": "European Union",
    "UN": "United Nations", "U.N.": "United Nations", "Fed": "Federal Reserve", "FOMC": "Federal Open Market Committee",
    "GOP": "Republican Party", "SCOTUS": "Supreme Court of the United States", "NYC": "New York City",
    "UAE": "United Arab Emirates", "DRC": "Democratic Republic of the Congo", "ECB": "European Central Bank",
    "BoE": "Bank of England", "BOJ": "Bank of Japan", "BoJ": "Bank of Japan", "IMF": "International Monetary Fund",
    "UCL": "UEFA Champions League", "EPL": "Premier League", "CFP": "College Football Playoff",
    "PGA": "PGA Tour", "UFC": "Ultimate Fighting Championship", "WWE": "WWE", "F1": "Formula One",
    "SEC": "U.S. Securities and Exchange Commission", "FDA": "Food and Drug Administration",
    "DOJ": "United States Department of Justice", "NASA": "NASA", "CDC": "Centers for Disease Control and Prevention",
}
_ACRO_RE = re.compile(r"(?<![\w.])(" + "|".join(re.escape(k) for k in sorted(ACRONYMS, key=len, reverse=True)) + r")(?![\w])")


# A state name counts as the state only when it is not part of a longer name:
# not preceded by a capitalised word ("Baja California"), and followed either by
# nothing capitalised or by an office/legislature word ("Texas Senate", "Ohio
# Governor"). "New York City", "Kansas City", "Washington D.C.", "Texas
# Instruments", "Indiana Jones", "Alaska Air" are therefore NOT state mentions.
STATE_FOLLOW_OK = {
    "house", "senate", "assembly", "republican", "republicans", "democratic", "democrats", "state",
    "winner", "governor", "gubernatorial", "attorney", "treasurer", "secretary", "lieutenant",
    "insurance", "agriculture", "supreme", "auditor", "proposition", "superintendent", "education",
    "gop", "sd", "hd", "ballot", "presidential", "general", "circuit", "commissioner", "labor",
    "legislature", "legislative", "congressional", "primary", "special", "senator", "representative",
    "delegates", "court", "board", "public", "comptroller", "controller", "election", "elections",
    "mayor", "measure", "question", "amendment", "constitutional", "redistricting", "voters",
}


def state_mention_ok(title: str, mt) -> bool:
    before = title[:mt.start()].rstrip()
    prev = re.findall(r"[\w.'’]+$", before)
    if prev and prev[0][:1].isupper() and norm(prev[0]) not in STOP_CAPS and not before.endswith((":", ",", "(", "-", "–", "—")):
        return False
    after = title[mt.end():]
    nxt = re.match(r"\s+([A-Z][\w.'’]*)", after)
    if nxt and norm(nxt.group(1)) not in STATE_FOLLOW_OK:
        return False
    return True


def mentions_for(m: dict) -> list[dict]:
    out, seen = [], set()
    sporty = (m.get("category") or "") in SPORT_CATS

    def add(surface, rule, role, parent=None):
        s = surface.strip()
        if s == "China":   # Wikidata's "China" item is the civilisation; the country is the PRC
            s = "People's Republic of China"
        if sporty:  # college shorthand: "North Dakota St." -> "North Dakota State"
            s = _TRAILING_ST.sub(" State", s)
        s = s.strip(".-'’ ")
        n = norm(s)
        if not n or len(n) < 2 or (n, rule) in seen:
            return
        seen.add((n, rule))
        row = {"market_id": m["market_id"], "surface": s, "norm": n, "rule": rule, "role": role}
        if parent:
            row["parent_norm"] = norm(parent)
        out.append(row)

    for o in m["options"]:
        c = clean_option(o)
        if c:
            add(c, "option", "option")
            for part in split_option(c):
                pc = clean_option(part)
                if pc:
                    add(pc, "option_split", "option", parent=c)
    title = m["name"] or ""
    if ":" in title:
        head = title.split(":", 1)[0].strip()
        if 1 <= len(head.split()) <= 5 and any(ch.isupper() for ch in head):
            add(head, "title_colon", "title")
    if not sporty:  # in sports a state name in a title is usually a team ("Texas", "Ohio St.")
        for mt in _STATE_RE.finditer(title):
            if state_mention_ok(title, mt):
                add(mt.group(1), "title_state", "title")
        for code, _num in _DISTRICT_CODE_RE.findall(title):
            add(US_STATES[code], "title_state", "title")
    quoted = []
    for q in re.findall(r"[\"“]([^\"”]{2,80})[\"”]", title):   # a quoted title is a work's name as written
        if any(ch.isupper() for ch in q) and len(q.split()) <= 10:
            add(q, "title_quoted", "title")
            quoted.append(q)
    district_title = re.search(r"\bDistricts?\b", title) is not None
    state_norms = {x["norm"] for x in out if x["rule"] == "title_state"}
    for sp in title_spans(title):
        if sp in ACRONYMS:
            continue
        if norm(sp) in state_norms:
            continue   # already named by the state rule; as a bare phrase it could become New York City
        if not sporty and re.search(re.escape(sp) + r"\s+(Senate|House|Assembly|Legislature|Representatives?)\b", title) \
                and sp.endswith(" State"):
            continue   # "Florida State Senate" is the state's senate, not Florida State University
        if district_title and len(sp.split()) == 1:
            continue   # "3rd Essex District", "Norfolk and Plymouth District": names a district, not a town
        if len(sp.split()) == 1 and norm(sp) in GENERIC_SINGLE:
            continue   # "Qualifying", "Playoffs": a market word, not a name
        if any(sp in q for q in quoted):
            continue   # inside a quoted title: the quoted rule names it whole ("The Odyssey", not "Odyssey")
        add(sp, "title_span", "title")
    for mt in _ACRO_RE.finditer(title):
        if re.match(r"\s+Open\b", title[mt.end():]):
            continue   # "US Open" is a tournament, not the country
        add(ACRONYMS[mt.group(1)], "title_acronym", "title")
    return out


def main() -> int:
    markets = load_markets()
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "markets.jsonl.part"), "w") as f:
        for m in markets.values():
            y = YEAR_RE.findall(m["name"] or "")
            m["year_hint"] = int(y[0]) if y else None
            f.write(json.dumps(m) + "\n")
    n_mentions, by_rule, surfaces = 0, Counter(), Counter()
    with open(os.path.join(OUT, "mentions.jsonl.part"), "w") as f:
        for m in markets.values():
            for mn in mentions_for(m):
                mn["category"] = m["category"]
                f.write(json.dumps(mn) + "\n")
                n_mentions += 1
                by_rule[mn["rule"]] += 1
                surfaces[mn["norm"]] += 1
    os.replace(os.path.join(OUT, "markets.jsonl.part"), os.path.join(OUT, "markets.jsonl"))
    os.replace(os.path.join(OUT, "mentions.jsonl.part"), os.path.join(OUT, "mentions.jsonl"))
    print(f"markets={len(markets)} mentions={n_mentions} distinct_surfaces={len(surfaces)}")
    print("by rule:", dict(by_rule))
    print("top surfaces:", surfaces.most_common(40))
    return 0


if __name__ == "__main__":
    sys.exit(main())
