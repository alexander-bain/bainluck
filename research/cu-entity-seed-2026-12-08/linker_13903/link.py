"""#13903, step 3: links by rule, on the PRACTICE set only. No network, no model, no database.

A name pulled from a market (title and EVERY option) is tied to a catalog item only when
  1. the name is exactly one of the item's names (after the registry's normalising);
  2. the market's own field gives positive evidence for that item (a hockey team in a
     hockey market, an actor in an entertainment market), read from the item's stored facts;
  3. the catalog itself rates the item sure (exact, alive, no rival namesake); and
  4. no other candidate for the name fits the field too.
Anything else is left for a model or a person, with the reason kept. It never guesses.

The catalog is the research seed of Dec 8-9 (draft #15287). This file refuses any input
that is not the practice set.

Usage: python3 -I link.py cu_dev_200_v1.json [--add-seed FILE] [--sample N] [--queue out.jsonl]
"""
import collections, gzip, hashlib, importlib.util, json, os, random, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
R = os.path.join(HERE, "..")
spec = importlib.util.spec_from_file_location("extract_r2", os.path.join(R, "scripts_r2", "extract.py"))
ex = importlib.util.module_from_spec(spec); spec.loader.exec_module(ex)

PRACTICE_SHA = "31495cc0e36de1705bc8bc093336f67db794fb29a5e35322d9abc426a56cec6b"

SPORTS = {
    "football": ("american football", "nfl ", "national football league", "college football"),
    "soccer": ("association football", "football club", "soccer", "football team", "footballer"),
    "hockey": ("ice hockey", "hockey"),
    "basketball": ("basketball",),
    "baseball": ("baseball",),
    "golf": ("golf",),
    "tennis": ("tennis",),
    "mma": ("mixed martial arts", "boxer", "boxing", "ufc", "wrestler"),
    "esports": ("esports", "professional gamer", "clan", "counter-strike", "league of legends", "dota"),
    "motorsport": ("racing driver", "formula one", "motorsport", "nascar"),
    "cricket": ("cricket",),
    "rugby": ("rugby",),
}
PERSON_WORDS = {
    "politics": ("politician", "president", "minister", "diplomat", "governor", "senator", "judge", "jurist",
                 "head of state", "head of government", "military", "activist", "civil servant", "lawyer", "monarch"),
    "entertainment": ("actor", "actress", "singer", "musician", "rapper", "director", "comedian", "presenter",
                      "songwriter", "composer", "model", "youtuber", "streamer", "dancer", "band", "producer",
                      "screenwriter", "television", "film", "podcaster", "influencer", "drag"),
    "business": ("businessperson", "entrepreneur", "executive", "economist", "investor", "banker", "engineer",
                 "computer scientist", "chief executive", "founder", "programmer", "politician", "researcher"),
}
ORG_WORDS = {
    "politics": ("political party", "party", "government", "agency", "international organization", "ministry",
                 "armed", "militia", "parliament", "court", "union", "alliance", "movement"),
    "entertainment": ("record label", "studio", "broadcaster", "television", "streaming", "company", "band", "network"),
    "business": ("business", "company", "enterprise", "corporation", "bank", "agency", "exchange", "startup",
                 "laboratory", "manufacturer", "organization", "central bank", "fund"),
}
EVENT_WORDS = {
    "politics": ("election", "referendum", "summit", "war", "conflict"),
    "entertainment": ("award", "festival", "contest", "ceremony", "tour", "show"),
}


def field_of(m):
    f = (m.get("llm_sport_category") or m.get("category") or "").lower()
    if f in SPORTS or f == "olympics":
        return ("sport", f)
    if f in ("politics", "geopolitics", "legal"):
        return ("politics", f)
    if f == "entertainment":
        return ("entertainment", f)
    if f in ("tech", "economics", "crypto", "business", "finance", "science"):
        return ("business", f)
    if f == "weather":
        return ("weather", f)
    return ("other", f)


def text_of(e):
    parts = [e.get("description") or ""]
    facts = e.get("facts") or {}
    for key in ("type", "occupation", "league"):
        v = facts.get(key)
        for x in (v if isinstance(v, list) else [v] if v else []):
            if isinstance(x, dict) and x.get("label"):
                parts.append(str(x["label"]))
    return " | ".join(parts).lower()


def has(text, words):
    return any(w in text for w in words)


def evidence(e, m, role, title_l):
    """'yes', 'no' (the field rules this item out) or 'none' (nothing either way)."""
    area, f = field_of(m)
    t = text_of(e)
    kind = e["kind"]
    if kind == "team":
        if area != "sport":
            return "no"
        if "women" in t and "women" not in title_l and "wnba" not in title_l:
            return "no"
        if f == "olympics":
            return "none"
        if has(t, SPORTS[f]) and not (f == "football" and "association football" in t and "american football" not in t):
            return "yes"
        others = [s for s in SPORTS if s != f and has(t, SPORTS[s])]
        return "no" if others else "none"
    if kind == "person":
        if area == "sport":
            if f == "olympics":
                return "yes" if has(t, ("athlete", "player", "swimmer", "runner", "skier", "gymnast")) else "none"
            if has(t, SPORTS[f]) and not (f == "football" and "association football" in t and "american football" not in t):
                return "yes"
            return "no" if any(has(t, SPORTS[s]) for s in SPORTS if s != f) else "none"
        if area in PERSON_WORDS:
            return "yes" if has(t, PERSON_WORDS[area]) else "none"
        return "none"
    if kind == "organisation":
        if area == "sport":
            return "yes" if has(t, ("sports league", "sports governing", "league")) and has(t, SPORTS.get(f, ())) else "none"
        if area in ORG_WORDS:
            return "yes" if has(t, ORG_WORDS[area]) else "none"
        return "none"
    if kind == "place":
        if area in ("politics", "weather"):
            return "yes"
        if area == "sport":
            return "no"  # a place named in a sports market stands for a team
        if area == "business":
            return "yes" if has(t, ("country", "sovereign state", "state", "city", "capital")) else "none"
        if area == "entertainment":
            return "yes" if role == "option" and has(t, ("country", "sovereign state")) else "none"
        return "none"
    if kind == "creative_work":
        return "yes" if area == "entertainment" else "none"
    if kind in ("event_concept", "competition"):
        if area == "sport":
            return "yes" if f != "olympics" and has(t, SPORTS[f]) else ("yes" if f == "olympics" and "olympic" in t else "none")
        if area in EVENT_WORDS:
            return "yes" if has(t, EVENT_WORDS[area]) else "none"
        return "none"
    return "none"


def rows(p):
    with gzip.open(p, "rt") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


ADDED = []   # extra catalog files, in the seed's own shape (--add-seed FILE, may repeat)


def load_catalog():
    alias = collections.defaultdict(set); info = {}; untied = set()
    seeds = [os.path.join(R, "entities_seed_r2.jsonl.gz")] + ADDED
    for e in (e for p in seeds for e in rows(p)):
        names = list(e.get("surfaces") or []) + [x for x in (e.get("label"), e.get("surface")) if x]
        if e["status"] == "linked":
            info[e["wikidata_id"]] = e
            for n in names:
                if ex.norm(n):
                    alias[ex.norm(n)].add(e["wikidata_id"])
        else:
            untied.update(ex.norm(n) for n in names if ex.norm(n))
    untied -= set(alias)   # a later look-up that found the name outranks an earlier one that did not
    # Team short forms, by sport: "Sharks" and "San Jose" for the San Jose Sharks.
    short = collections.defaultdict(lambda: collections.defaultdict(set))
    for q, e in info.items():
        if e["kind"] != "team":
            continue
        t = text_of(e)
        words = (e.get("label") or "").split()
        for sport, ws in SPORTS.items():
            if has(t, ws):
                for cut in range(1, len(words)):
                    short[sport][ex.norm(" ".join(words[cut:]))].add(q)   # nickname
                    short[sport][ex.norm(" ".join(words[:cut]))].add(q)   # place part
    research = collections.defaultdict(list)
    for l in rows(os.path.join(R, "market_entities_r2.jsonl.gz")):
        research[l["market_id"]].append(l)
    return alias, info, untied, short, research


def as_market(m):
    return {
        "market_id": m["market_id"], "name": m.get("title") or "",
        "category": m.get("llm_sport_category") or m.get("category"), "source": m.get("source"),
        "resolution_date": m.get("resolution_date"), "options": list(m.get("outcome_names") or []),
        "options_complete": True, "outcome_count": len(m.get("outcome_names") or []), "year_hint": None,
    }


_TICKER = re.compile(r"([A-Z][A-Za-z0-9&.' -]{2,40}?),?\s*(?:Inc\.?|Corp\.?|Corporation|Ltd\.?|plc|N\.V\.|Holdings)?,?\s*\(([A-Z]{1,5})\)")


class lambda_known:
    """The names the catalog has met: tied to an item, or met and tied to nothing."""

    def __init__(self, alias, untied):
        self.alias, self.untied = alias, untied

    def __contains__(self, n):
        return n in self.alias or n in self.untied


def is_fragment(name, title, known):
    """True when a one-word title name is only a piece of a longer name the catalog knows.

    "Angeles" in "Los Angeles mayoral election": joined with the word beside it, it is a
    name the catalog has met ("Los Angeles"), so the single word is not the subject.
    "NVIDIA" in "NVIDIA CEO" stands: "NVIDIA CEO" is no name.
    """
    for hit in re.finditer(r"(?<![\w])" + re.escape(name) + r"(?![\w])", title):
        prev = re.search(r"([A-Za-zÀ-ɏ][\w'’.-]*) $", title[:hit.start()])
        nxt = re.match(r" ([A-Za-zÀ-ɏ][\w'’.-]*)", title[hit.end():])
        if prev and prev.group(1)[0].isupper() and ex.norm(prev.group(1) + " " + name) in known:
            return True
        if nxt and nxt.group(1)[0].isupper() and ex.norm(name + " " + nxt.group(1)) in known:
            return True
    return False


def tickers_in(title, alias, info):
    """{ticker: item} for a ticker written in brackets right after its company's name.

    "Will Coinbase Global, Inc. (COIN) hit ..." -> COIN is Coinbase, when the catalog has
    exactly one sure organisation under the words before the bracket. The words are tried
    longest first, so the sentence's opening word ("Will") falls away.
    """
    found = {}
    for comp, tick in _TICKER.findall(title):
        words = comp.strip().split()
        for cut in range(len(words)):
            c = alias.get(ex.norm(" ".join(words[cut:])), set())
            if len(c) == 1:
                q = next(iter(c))
                if info[q]["kind"] == "organisation" and info[q].get("link_confidence") == "sure":
                    found[ex.norm(tick)] = q
                break
    return found


# --- Tightened Dec 25 from the eight misses of the graded plain-rule sheet -----------------
# (mint_dry_run/grade_sheet_plain_rule_answers.jsonl; no sealed row was read). Each check
# below turns a link into "left", never into another link: the name then waits for a model
# or a person, as every other name the rule will not take does.
_YEAR = re.compile(r"\b((?:19|20)\d{2})\b")
PLACE_CODES = {"us", "usa", "uk", "uae", "eu", "dc", "nyc"}   # the few codes everyone writes for a place
COLLEGE_TITLE = re.compile(
    r"\b(college|ncaa\w*|cfb|cbb|ap poll|division i{1,3}|march madness|final four|heisman|frozen four|"
    r"conference tournament|sec|acc|big ten|big 12|big east|pac-12|ivy league|mountain west|sun belt)\b", re.I)
PRO_TITLE = re.compile(r"\b(nba|nfl|mlb|nhl|wnba|mls|premier league|super bowl|stanley cup|world series)\b", re.I)
COLLEGE_ITEM = ("college", "university", "ncaa", "collegiate")
WOMEN_SIDE = re.compile(r"\bwomen'?s?\b|\(w\)|\bwnba\b|\bnwsl\b|\bladies\b|\bfemenin[oa]\b|\bféminin", re.I)
OTHER_SIDE = re.compile(r"\breserves?\b|\byouth (?:team|side|system|squad)\b|\bunder-?\s?\d\d\b|\bu-?\d\d\b|\bfutsal\b|"
                        r"\bjunior (?:team|side)\b|\bb team\b|\bsecond team\b", re.I)   # a club NAMED an academy is not one
STAFF_ITEM = ("coach", "manager", "owner", "executive", "referee", "umpire", "commentator", "broadcaster", "sportscaster",
              "journalist", "administrator", "official")
PLAYING_AGE_SPORTS = {"football", "basketball", "hockey", "baseball", "soccer", "tennis"}   # not golf, darts, chess
ROOKIE_TITLE = re.compile(r"\b(draft\w*|rookie\w*|overall pick|prospects?)\b", re.I)
TITLE_MEDIUM = [  # (what the title calls its subject, what the work's own description must then say)
    (re.compile(r"\b(movies?|films?|box office|gross|short film|animated feature)\b", re.I), ("film", "movie")),
    (re.compile(r"\b(series|seasons?|episodes?|tv show|netflix|hbo)\b", re.I), ("series", "show", "television", "miniseries", "anime")),
    (re.compile(r"\b(albums?|songs?|singles?|billboard|hot 100|spotify)\b", re.I), ("song", "single", "album", "ep ", "recording", "mixtape", "soundtrack", "composition", "work")),
    (re.compile(r"\b(video games?|steam|metacritic)\b", re.I), ("video game", "game")),
]
AWARD_LABEL = re.compile(r"\b(award|awards|prize|trophy)\b", re.I)
NOT_A_NAME_WORD = {"the", "a", "an", "you", "we", "my", "your", "our", "can", "all", "one", "new", "big", "i"}
STAFF_TITLE = re.compile(r"\b(coach\w*|manager|owner\w*|hall of fame|general manager|gm|commissioner|president|"
                         r"broadcast\w*|announcer|analyst|hire[ds]?|fired|inductees?|executive)\b", re.I)
AWARD_BODIES = {"academy": ("academy", "oscar"), "emmy": ("emmy",), "grammy": ("grammy",), "golden": ("golden globe",),
                "globe": ("golden globe",), "bafta": ("bafta",), "tony": ("tony",), "critics": ("critics",),
                "primetime": ("emmy",), "screen": ("sag", "screen actors", "actor awards"), "actors": ("sag", "screen actors", "actor awards"),
                "guild": ("guild", "sag", "dga", "pga", "wga")}
GENERIC_LABEL_WORDS = {"award", "awards", "for", "the", "of", "best", "in", "a", "an", "and", "prize", "outstanding"}
PERSON_SHAPED = re.compile(r"^(?:[A-Z](?:\.|[a-zà-ÿ'’-]+)\s*){1,3}[A-Z][a-zà-ÿ'’-]+$")
_COMMON = None


def common_words():
    """Words the roster's own titles write in lower case in the middle of a sentence, three
    titles or more: "rain", "snow", "gold". A one-word name that is such a word is a word."""
    global _COMMON
    if _COMMON is None:
        seen = collections.Counter()
        for src in (os.path.join(R, "markets_r2.jsonl.gz"),):
            for r in rows(src):
                words = re.findall(r"[A-Za-zÀ-ÿ'’-]+", r.get("name") or "")
                for w in set(words[1:]):
                    if w.islower() and len(w) > 2:
                        seen[w] += 1
        _COMMON = {w for w, n in seen.items() if n >= 3}
    return _COMMON


def window_of(m):
    y = _YEAR.search(m.get("title") or "")
    if y:
        return int(y.group(1))
    return int(m["resolution_date"][:4]) if (m.get("resolution_date") or "")[:4].isdigit() else None


def birth_year(e):
    dob = (e.get("facts") or {}).get("date_of_birth")
    value = dob.get("value") if isinstance(dob, dict) else None
    return int(value[:4]) if isinstance(value, str) and value[:4].isdigit() else None


def refuse(name, role, m, e):
    """-> why the plain rule will not make this link after all, or None."""
    title = m.get("title") or ""
    area, f = field_of(m)
    kind, label = e["kind"], e.get("label") or ""
    n, by_label = ex.norm(name), ex.norm(name) == ex.norm(e.get("label") or "")
    text = text_of(e)
    bare = name.strip()
    # a short code in capitals: "NG" is natural gas, "PRI" a party; only a handful mean a place
    if re.fullmatch(r"[A-Z]{2,3}", bare) and kind == "place" and n not in PLACE_CODES:
        return "a short code in capitals, tied to a place"
    if role == "title" and re.search(r"\(\s*" + re.escape(bare) + r"\s*\)", title) and not by_label:
        return "a code in brackets: it abbreviates the words before it"
    # a word, not a name: "Rain in Denver"
    if kind == "place" and len(bare.split()) == 1 and bare.lower() in common_words():
        return "an ordinary word the roster writes in lower case, tied to a place"
    if kind == "team" and area == "sport":
        college_title = bool(COLLEGE_TITLE.search(title))
        college_item = has(text, COLLEGE_ITEM)
        if college_title and not college_item:
            return "a professional side named in a college market"
        if college_item and not college_title and PRO_TITLE.search(title):
            return "a college side named in a professional market"
        side_text = label + " | " + text
        if bool(WOMEN_SIDE.search(title)) != bool(WOMEN_SIDE.search(side_text)):
            return "the women's side and the men's side are different teams"
        if OTHER_SIDE.search(side_text) and not OTHER_SIDE.search(title):
            return "a reserve or youth side"
    # a name in a list of players (a title may well speak of a retired star by name)
    if kind == "person" and area == "sport" and role == "option" and not STAFF_TITLE.search(title) and not has(text, STAFF_ITEM):
        window, born = window_of(m), birth_year(e)
        if window and born:
            age = window - born
            if age > 26 and COLLEGE_TITLE.search(title):
                return "too old for a college market: a namesake"
            if age > 27 and ROOKIE_TITLE.search(title):
                return "too old for a draft or a rookie market: a namesake"
            if age >= 45 and f in PLAYING_AGE_SPORTS:
                return "long past a playing career: a namesake"
        elif window:
            years = [int(y) for y in _YEAR.findall(e.get("description") or "")]
            if years and max(years) < window - 8:
                return "the item's own years end long before this market: a namesake"
    # "Best Production Design" is the Academy Award's name only in an Oscars market
    if kind in ("event_concept", "competition") and not by_label and AWARD_LABEL.search(label) and f" {n} " in f" {ex.norm(label)} ":
        # the name is a PART of an award's own name: the category without the body that gives it
        title_l = title.lower()
        for word in set(ex.norm(label).split()) - set(n.split()) - GENERIC_LABEL_WORDS:
            if not any(alt in title_l for alt in AWARD_BODIES.get(word, (word,))):
                return "the item's own name carries a word this title lacks"
    # a work that bears a person's name, where the title speaks of the person
    if kind == "creative_work" and role == "title":
        said = [words for rx, words in TITLE_MEDIUM if rx.search(title)]
        source = re.search(r"\bfrom\s+[\"“”'‘’]?" + re.escape(bare), title, re.I)     # 'a song "from" this film': the work itself
        if len(said) == 1 and not source and not has(text, said[0]):
            return "the title speaks of another medium than the work's"
    quoted = re.search(r"[\"“”'‘]" + re.escape(bare) + r"[\"“”'’]", title)
    if kind == "creative_work" and role == "title" and not quoted and PERSON_SHAPED.match(bare) and not any(
            w.lower() in NOT_A_NAME_WORD or w.lower() in common_words() for w in re.findall(r"[A-Za-zÀ-ÿ'’-]{2,}", bare)):
        return "a title name written like a person's, tied to a work of that name"
    return None


def decide(name, role, m, alias, info, untied, short, tickers):
    """-> (outcome, item id or None, reason)"""
    n = ex.norm(name)
    title_l = (m.get("title") or "").lower()
    cands = alias.get(n, set())
    if cands and role == "title" and len(name.split()) == 1 and is_fragment(name, m.get("title") or "", lambda_known(alias, untied)):
        return ("left: a piece of a longer name in the title", None, "")
    if not cands and n in tickers:
        return ("linked", tickers[n], "ticker written beside its company in the title")
    if not cands:
        area, f = field_of(m)
        if area == "sport" and f in short and short[f].get(n):
            teams = short[f][n]
            return ("left: a team's short name" if len(teams) == 1 else "left: a short name several teams share", None, "")
        return ("no candidate: met before, tied to nothing" if n in untied else "no candidate: never met", None, "")
    ev = {q: evidence(info[q], m, role, title_l) for q in cands}
    fit = [q for q, v in ev.items() if v == "yes"]
    if len(fit) == 1:
        q = fit[0]
        if info[q].get("link_confidence") != "sure":
            return ("left: the item itself is unsure", None, "")
        why_not = refuse(name, role, m, info[q])
        if why_not:
            # A wrong side or a namesake is still a team or a person: the third value tells a
            # caller that types the list by its members what kind this member is.
            same_kind = info[q]["kind"] in ("team", "person") and "code" not in why_not and "word" not in why_not
            return ("left: " + why_not, None, "kind:" + info[q]["kind"] if same_kind else "")
        return ("linked", q, "exact name, and the field fits")
    if len(fit) > 1:
        return ("left: several candidates fit the field", None, "")
    if all(v == "no" for v in ev.values()):
        area, f = field_of(m)
        if area == "sport" and f in short and short[f].get(n):
            return ("left: a team's short name" if len(short[f][n]) == 1 else "left: a short name several teams share", None, "")
        return ("left: the field rules the candidates out", None, "")
    return ("left: nothing in the field speaks for it", None, "")


def main():
    path = sys.argv[1]
    for i, a in enumerate(sys.argv):
        if a == "--add-seed":
            ADDED.append(sys.argv[i + 1])
    raw = open(path, "rb").read()
    if hashlib.sha256(raw).hexdigest() != PRACTICE_SHA:  # checked before a single row is read
        sys.exit("REFUSED: this tool reads the practice set only (cu_dev_200_v1.json, by name and by hash).")
    data = json.loads(raw)
    if data.get("dataset") != "development" or hashlib.sha256(raw).hexdigest() != PRACTICE_SHA:
        sys.exit("REFUSED: this tool reads the practice set only (cu_dev_200_v1.json, by name and by hash).")
    alias, info, untied, short, research = load_catalog()
    out = collections.Counter(); by_bucket = collections.defaultdict(collections.Counter)
    ref = collections.Counter(); new_links = []; queue = collections.Counter(); kinds = collections.Counter()
    for m in data["markets"]:
        mm = as_market(m)
        seen = {}
        for men in ex.mentions_for(mm):
            s = men.get("surface") or ""; n = ex.norm(s)
            if n and n not in seen:
                seen[n] = (s, men.get("role") or "title")
        tickers = tickers_in(m.get("title") or "", alias, info)
        mine = {}
        b = by_bucket[m.get("draw_bucket")]
        for n, (s, role) in seen.items():
            outcome, q, why = decide(s, role, m, alias, info, untied, short, tickers)
            out[outcome] += 1; b[outcome] += 1; out["names"] += 1; b["names"] += 1
            if q:
                mine[n] = q; kinds[info[q]["kind"]] += 1
            if outcome.startswith("no candidate"):
                queue[s] += 1
        out["markets"] += 1; b["markets"] += 1
        if mine:
            out["markets with at least one link"] += 1; b["markets with at least one link"] += 1
        if seen and len(mine) == len(seen):
            out["markets with every name linked"] += 1
        # The research run's own ties on this market are the reference (graded 97% right when sure).
        rl = research.get(m["market_id"]) or []
        by_surface = {}
        for l in rl:
            for s in l["surfaces"]:
                by_surface[ex.norm(s)] = l
        for n, l in by_surface.items():
            if l["status"] != "sure":
                continue
            ref["the run's sure ties on practice markets"] += 1
            if n not in seen:
                ref["...whose name the extractor did not give here"] += 1
            elif n in mine:
                ref["...linked to the same item" if mine[n] == l["wikidata_id"] else "...LINKED TO A DIFFERENT ITEM"] += 1
            else:
                ref["...left unlinked by these rules"] += 1
        for n, q in mine.items():
            if n in by_surface:
                l = by_surface[n]
                key = "links on a name the run also tied here"
                ref[key] += 1
                if l["wikidata_id"] == q:
                    ref["...same item" + ("" if l["status"] == "sure" else " (the run was unsure)")] += 1
                else:
                    ref["...a different item"] += 1
            else:
                new_links.append((m["market_id"], m.get("title"), field_of(m)[1], seen[n][0], seen[n][1], info[q]["label"], info[q]["kind"], info[q].get("description")))
    names = out["names"]
    for k in sorted(out):
        v = out[k]
        print(f"{v:6d}  {k}" + (f"  ({100*v/names:.1f}% of names)" if k not in ("names", "markets") and not k.startswith("markets") else ""))
    print("by draw bucket:")
    for bk, c in by_bucket.items():
        print("  ", bk, dict(sorted(c.items())))
    print("links by kind:", dict(kinds.most_common()))
    print("against the research run's ties on the same markets:")
    for k, v in ref.items():
        print(f"{v:6d}  {k}")
    print(f"{len(new_links):6d}  links on names the run never tied on that market (nothing to compare with)")
    if "--sample" in sys.argv:
        k = int(sys.argv[sys.argv.index("--sample") + 1])
        random.Random(int(os.environ.get('DRAW', '13903'))).shuffle(new_links)
        for i, row in enumerate(new_links[:k], 1):
            print(f"{i:2d}. [{row[2]}] {row[1][:52]!r} | {row[3]!r} ({row[4]}) -> {row[5]} ({row[6]}; {str(row[7])[:48]})")
    if "--queue" in sys.argv:
        p = sys.argv[sys.argv.index("--queue") + 1]
        with open(p, "w") as f:
            for s, c in sorted(queue.items(), key=lambda x: (-x[1], x[0])):
                f.write(json.dumps({"name": s, "practice_markets": c}, ensure_ascii=False) + "\n")
        print(f"{len(queue):6d}  distinct names written to the look-up queue {os.path.basename(p)}")

if __name__ == "__main__":
    main()
