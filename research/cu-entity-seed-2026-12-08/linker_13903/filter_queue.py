"""#13903: take the names with no catalog item and keep only those worth a look-up.

Practice set only (checked by hash before a row is read). No network, no model, no database.

The extractor one folder up already throws away Yes/No, Other, Field and number or date
thresholds before a name is ever counted. This is the second pass, over what was left with no
catalog item. Each such name ends in exactly one place:

  look up     a name a person, team, organisation, place, work or event could carry
  dropped     obviously not a name; the reason is kept
  taken apart "A vs. B", "Song - Artist", "Team Exact Score": not one thing; its parts are
              looked at again one by one, and a part goes to the look-up only if the catalog
              does not already have it

It errs toward keeping: a name is dropped only by a rule written below, never by a guess.

Usage: python3 -I filter_queue.py cu_dev_200_v1.json --out DIR
Writes lookup_queue_practice.jsonl, lookup_queue_practice_dropped.jsonl and
lookup_mentions_practice.jsonl (rows in the shape scripts_r2/resolve.py reads).
"""
import collections, hashlib, importlib.util, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("link13903", os.path.join(HERE, "link.py"))
lk = importlib.util.module_from_spec(spec); spec.loader.exec_module(lk)
ex = lk.ex

# Words a market uses about itself. Exact match on the whole name, after normalising.
MARKET_WORDS = {
    "both teams", "any other score", "match winner", "co winners", "tie co winners", "retires",
    "no team", "public vote", "box office", "style control", "date", "score", "spread", "half",
    "corners", "closing", "opening", "high", "low", "qualify", "exam", "person", "company",
    "actor", "actress", "artist", "album", "ad", "lab", "dividend", "inflation", "tariff", "oil",
    "governing", "restructuring", "hairstyling", "divisional", "primetime", "comedy", "match",
    "largest company", "improved player", "conference tournament champion", "conference tournament",
    "peak severe drought", "pro division playoffs", "ai", "pc", "td", "family",
}
# Added after reading the roster queue (the practice set has few prop and bracket markets).
MARKET_WORDS |= {
    "receiving yards", "receiving touchdowns", "rushing yards", "rushing touchdowns", "passing yards",
    "passing touchdowns", "receptions", "clean sheets", "overall pick", "seed", "finishers", "general",
    "women", "men", "relegation survivor", "college basketball", "college football", "fantasy football",
    "fantasy", "buy back", "buyback", "conference championship", "divisional round", "regular season",
    "rated", "stage of elimination", "wildcard round", "place finish", "debut date",
    "maintain current rate", "cast", "championships", "finalists", "retirement", "acquisition", "core",
    "drama", "gas", "gold", "silver", "wins presidency", "oscar nominees", "overall arena",
    "pro football playoffs", "pro football draft",
}
EXTRACTOR_WORDS = ex.NON_ENTITY_OPTIONS | ex.GENERIC_SINGLE   # the Dec 8 extractor's own lists

RULES = [  # (reason, pattern) on the name as written
    ("a number, range or date threshold", re.compile(
        r"^(?:rank\s+)?[<>≤≥~$€£]?\s*\d[\d,.]*\s*(?:%|k|m|bn|b|pts?|°[cf]?)?"
        r"(?:\s*(?:to|-|–|and)\s*[<>$€£]?\d[\d,.]*\s*(?:%|k|m|bn|b|pts?|°[cf]?)?)?\+?$", re.I)),
    ("a number, range or date threshold", re.compile(
        r"^(?:above|below|over|under|at least|at most|more than|less than|fewer than|exactly|before|after|by)\b.*\d", re.I)),
    ("a number, range or date threshold", re.compile(
        r"^(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:,?\s+\d{4})?$|^(?:19|20)\d{2}$|^q[1-4]\s+(?:19|20)\d{2}$", re.I)),
    ("an award category header", re.compile(r"^Best\s+[A-Z]")),
    ("a search-trend list header", re.compile(r"^Searched\s")),
    ("a ranking phrase from the title", re.compile(r"^(?:(?:First|Second|Third|Fourth|Fifth|\d+(?:st|nd|rd|th))[- ](?:best|largest|biggest|highest|place)\b|(?:Largest|Biggest|Next|Most)\s)", re.I)),
    ("a stand-in option (\"Fighter B\")", re.compile(r"^(?:Fighter|Player|Team|Candidate|Option|Driver|Party|Person)\s+[A-Z]{1,2}$")),
    ("a best-of series length", re.compile(r"^BO\d$", re.I)),
    ("party letters added up (a coalition code)", re.compile(r"^[A-Z]{1,3}(?:\s*\+\s*[A-Z]{1,3})+$")),
]
# "New York Y", "Chicago WS": how a venue shortens a team in the North American leagues.
# Never applied to soccer, where "Pisa SC" and "Brentford FC" are the clubs' real names.
CITY_INITIAL = re.compile(r"^[A-Z][a-z.]+(?:\s[A-Z][a-z.]+)*\s([A-Z]{1,2})$")
CITY_INITIAL_FIELDS = {"baseball", "football", "basketball", "hockey"}
CLUB_TAGS = {"FC", "SC", "AC", "CF", "AS", "SS", "UC", "SK", "FK", "BK", "IF", "CD", "SD", "US", "SV", "VV", "JR", "II"}
SUFFIX = re.compile(r"\s+(?:Exact Score|Score|O\s?/?\s?U|Winner|D/ST|Republican|Democratic|\d+(?:\.\d+)?\+)$")
DRAW = re.compile(r"^Draw\s*\((.+)\)$")
VS = re.compile(r"\s+(?:vs?\.?|beats|defeats|def\.)\s+")
AS_ROLE = re.compile(r"^(.+?)\s+as\s+([A-Z].*)$")
MONEY_PAIR = re.compile(r"^[A-Z]{3}\s?/?\s?[A-Z]{3}(?:\s+at\s+\d+)?$")
MONEY = {"USD", "EUR", "GBP", "JPY", "MXN", "CAD", "AUD", "CHF", "CNY", "INR", "BRL", "KRW", "TRY", "ZAR"}


def verdict(name, mention, market, parent_surface):
    """-> ("drop", reason) | ("apart", [(part, hint)], reason) | ("keep", None)"""
    n = ex.norm(name)
    title = market.get("title") or ""
    if mention.get("rule") == "option_split" and parent_surface:
        if " - " in parent_surface or DRAW.match(parent_surface) or VS.search(parent_surface):
            return ("drop", "a piece of an option that is taken apart whole")
    if n in MARKET_WORDS:
        return ("drop", "a word the market uses about itself")
    if n in EXTRACTOR_WORDS:
        return ("drop", "on the extractor's own list of words that are never a name")
    for reason, rx in RULES:
        if rx.search(name):
            return ("drop", reason)
    if re.search(r"\bsweeps?\b", name, re.I) or ";" in name:
        return ("drop", "an outcome written as a phrase, not a name")
    mp = MONEY_PAIR.match(name)
    if mp and name[:3] in MONEY and name.replace("/", " ").split()[0][-3:] in MONEY | {name[:3]} and re.sub(r"[^A-Z]", "", name)[3:6] in MONEY:
        return ("drop", "a currency pair")
    if re.fullmatch(r"[A-Z]{1,5}", name) and f"({name})" in title:
        return ("drop", "a ticker in brackets: the ticker rule ties it when the catalog has the company")
    ci = CITY_INITIAL.match(name)
    if ci and lk.field_of(market)[1] in CITY_INITIAL_FIELDS and ci.group(1) not in CLUB_TAGS:
        return ("drop", "a city with a team's initial: for the team short-name rule, not a look-up")
    m = DRAW.match(name)
    inner = m.group(1) if m else name
    if VS.search(inner):
        return ("apart", [(p.strip(), None) for p in VS.split(inner) if p.strip()], "a match-up, not one name")
    if m:
        return ("drop", "a word the market uses about itself")
    if " - " in name:
        work, artists = name.split(" - ", 1)
        parts = [(work.strip(), "by " + artists.strip())]
        parts += [(a.strip(), None) for a in artists.split(", ") if a.strip()]
        return ("apart", parts, "a work and who made it, written as one option")
    ar = AS_ROLE.match(name)
    if ar and lk.field_of(market)[0] == "entertainment":
        return ("apart", [(ar.group(1).strip(), None), (ar.group(2).strip(), "a role played by " + ar.group(1).strip())],
                "an actor and the role, written as one option")
    sx = SUFFIX.search(name)
    if sx:
        stem = SUFFIX.sub("", name).strip()
        party = sx.group(0).strip() in ("Republican", "Democratic")
        # "Nevada Republican", "IL-08 Democratic" name a primary; "New Democratic" is a party's own name
        if not party or stem in ex.US_STATES.values() or re.fullmatch(r"[A-Z]{2}-(?:\d{1,2}|AL)", stem):
            return ("apart", [(stem, None)], "a name with a market word after it")
    if " / " in name:
        return ("apart", [(p.strip(), None) for p in name.split(" / ") if p.strip()], "two options written as one")
    if name.endswith(" & family"):
        return ("apart", [(name[: -len(" & family")].strip(), None)], "a name with \"& family\" after it")
    return ("keep", None)


def sort_names(markets, alias, info, untied, short):
    """Sort every name with no catalog item in `markets` (frozen-set shape) into keep / dropped."""
    keep = {}      # norm -> row
    dropped = {}   # norm -> row
    known = collections.Counter()
    mentions_out = []
    tally = collections.Counter()

    def to_keep(surface, market, mention, hint=None, came_from=None):
        n = ex.norm(surface)
        row = keep.setdefault(n, {"name": surface, "markets": set(), "fields": set(), "roles": set()})
        row["markets"].add(market["market_id"])
        row["fields"].add(lk.field_of(market)[1])
        row["roles"].add(mention.get("role") or "title")
        if hint:
            row.setdefault("hints", set()).add(hint)
        if came_from:
            row.setdefault("part_of", set()).add(came_from)
        mentions_out.append({"market_id": market["market_id"], "surface": surface, "norm": n,
                             "rule": mention.get("rule") if not came_from else "option_split",
                             "role": mention.get("role") or "title"})

    def to_drop(surface, reason, market):
        n = ex.norm(surface)
        row = dropped.setdefault(n, {"name": surface, "reason": reason, "markets": set()})
        row["markets"].add(market["market_id"])

    for m in markets:
        mm = lk.as_market(m)
        rows = ex.mentions_for(mm)
        surface_of = {r["norm"]: r["surface"] for r in rows}
        tickers = lk.tickers_in(m.get("title") or "", alias, info)
        seen = set()
        tally["markets"] += 1
        for r in rows:
            if r["norm"] in seen:
                continue
            seen.add(r["norm"])
            tally["names (counted once a market)"] += 1
            outcome, _, _ = lk.decide(r["surface"], r.get("role") or "title", m, alias, info, untied, short, tickers)
            if not outcome.startswith("no candidate"):
                tally["linked by rule" if outcome == "linked" else "left for a model or a person (a candidate exists)"] += 1
                continue
            tally["names with no catalog item (counted once a market)"] += 1
            parent = surface_of.get(r.get("parent_norm") or "")
            if r.get("rule") == "option_split" and parent and not lk.decide(
                    parent, "option", m, alias, info, untied, short, tickers)[0].startswith("no candidate"):
                to_drop(r["surface"], "a piece of an option the catalog already has whole", m)
                continue
            v = verdict(r["surface"], r, m, parent)
            if v[0] == "keep":
                to_keep(r["surface"], m, r)
            elif v[0] == "drop":
                to_drop(r["surface"], v[1], m)
            else:
                to_drop(r["surface"], "taken apart: " + v[2], m)
                for part, hint in v[1]:
                    pn = ex.norm(part)
                    if not pn or len(pn) < 2:
                        continue
                    part_outcome, _, _ = lk.decide(part, r.get("role") or "title", m, alias, info, untied, short, tickers)
                    if not part_outcome.startswith("no candidate"):
                        known[pn] += 1          # the catalog or the short-name rule has it: nothing to look up
                        continue
                    pv = verdict(part, {"rule": "part", "role": r.get("role")}, m, None)
                    if pv[0] == "keep":
                        to_keep(part, m, r, hint=hint, came_from=r["surface"])
                    else:
                        to_drop(part, pv[1] if pv[0] == "drop" else "taken apart: " + pv[2], m)

    for n in list(dropped):          # a name kept from one market is not dropped because of another
        if n in keep:
            del dropped[n]
    return keep, dropped, known, mentions_out, tally


def plain(row, cap=None):
    out = {}
    for k, v in row.items():
        if isinstance(v, set):
            v = sorted(v)
            if k == "markets" and cap is not None:
                out["market_count"] = len(v)
                v = v[:cap]
        out[k] = v
    return out


def report(keep, dropped, known, tally):
    for k in ("markets", "names (counted once a market)", "linked by rule",
              "left for a model or a person (a candidate exists)",
              "names with no catalog item (counted once a market)"):
        if k in tally:
            print(f"{tally[k]:7d}  {k}")
    print(f"{len(keep):7d}  distinct names to look up")
    print(f"{len(dropped):7d}  distinct names dropped")
    print(f"{len(known):7d}  distinct parts the catalog or the short-name rule already has (no look-up)")
    by = collections.Counter(r["reason"] for r in dropped.values())
    for reason, c in by.most_common():
        print(f"        {c:6d}  {reason}")


def main():
    path = sys.argv[1]
    out_dir = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else HERE
    for i, a in enumerate(sys.argv):
        if a == "--add-seed":
            lk.ADDED.append(sys.argv[i + 1])
    raw = open(path, "rb").read()
    if hashlib.sha256(raw).hexdigest() != lk.PRACTICE_SHA:  # checked before a single row is read
        sys.exit("REFUSED: this tool reads the practice set only (cu_dev_200_v1.json, by name and by hash).")
    data = json.loads(raw)
    alias, info, untied, short, _ = lk.load_catalog()
    keep, dropped, known, mentions_out, tally = sort_names(data["markets"], alias, info, untied, short)

    def named(row):   # the practice files keep their first column names
        r = plain(row)
        r["practice_markets"] = r.pop("markets")
        return r

    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "lookup_queue_practice.jsonl"), "w") as f:
        for n, row in sorted(keep.items(), key=lambda x: (-len(x[1]["markets"]), x[1]["name"].lower())):
            f.write(json.dumps(named(row), ensure_ascii=False) + "\n")
    with open(os.path.join(out_dir, "lookup_queue_practice_dropped.jsonl"), "w") as f:
        for n, row in sorted(dropped.items(), key=lambda x: (x[1]["reason"], x[1]["name"].lower())):
            f.write(json.dumps(named(row), ensure_ascii=False) + "\n")
    with open(os.path.join(out_dir, "lookup_mentions_practice.jsonl"), "w") as f:
        for r in mentions_out:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    report(keep, dropped, known, tally)


if __name__ == "__main__":
    main()
