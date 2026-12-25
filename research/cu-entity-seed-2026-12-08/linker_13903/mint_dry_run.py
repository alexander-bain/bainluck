"""#13903, plan C: mint our own entities ON PAPER. Nothing is stored, sent or changed.

Research only. No network, no model, no database. Practice set and export only: the practice
file is checked by hash, the export is checked to hold no sealed market, and nothing else is
read.

For every name with no catalog item, in the order the plan gives:
  1. not a name (the queue filter)                      -> dropped
  2. one looked-up candidate fits the list's own trade and time -> link by narrow fit
  3. several fit, or one says too little to rule out             -> the model picks one or none
  4. no candidate, or only namesakes of another trade or time    -> mint, if its list can be typed
The list is typed by, in order: an award's category header; its own known members (5 or more
tied, 80% one kind); a show-and-season pattern; else it is unknown and needs the one model
question (ruled Dec 24: code first, then one bounded model call per unknown list).

An entity's key is kind + scope + normalised name. A duo or band is one entity (ruled Dec 24).

Usage:
  python3 -I mint_dry_run.py practice cu_dev_200_v1.json --lookups practice_519_wd
  python3 -I mint_dry_run.py roster [--lookups DIR ...] [--add-seed FILE ...]
  add  --list-answers mint_dry_run/list_answers_by_title.jsonl  once type_lists.py has run
"""
import collections, gzip, hashlib, importlib.util, json, os, random, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "mint_dry_run")


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


fq = load("filter_queue"); lk = fq.lk; ex = lk.ex

AWARD = re.compile(r"\b(oscars?|academy awards?|grammys?|emmys?|golden globes?|bafta|sag awards?|actor awards?|"
                   r"critics.? choice|tonys?|billboard music|vmas?|brit awards?|cannes|sundance|game awards?|"
                   r"latin grammys?|cmas?|amas?|spirit awards?|pga awards?|dga awards?|annie awards?)\b", re.I)
HEAD_PERSON = re.compile(r"\b(actor|actress|director|performer|host|cinematographer|composer|songwriter|producer of the year|"
                         r"entertainer|rookie|player|coach)\b", re.I)
HEAD_WORK = re.compile(r"\b(picture|film|feature|screenplay|song|album|record|performance|series|show|score|documentary|"
                       r"short|video|recording|movie|game of the year|musical|play|soundtrack|special)\b", re.I)
SHOW = re.compile(r"\bseason\s+\d{1,3}\b", re.I)
SHOW_PLACING = re.compile(r"\b(winner|wins?|place|finalists?|eliminated|elimination|top\s+\d+|runner.?up|champion)\b", re.I)
ACT = re.compile(r"\s(?:&|and|x|\+)\s", re.I)
MINTABLE = {"person", "team", "organisation", "creative_work"}
YEAR = re.compile(r"\b((?:19|20)\d{2})\b")
STRONG_N, STRONG_SHARE = 5, 0.8


_FOLD = str.maketrans({"ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "ß": "ss", "đ": "d", "Đ": "D", "ł": "l", "Ł": "L",
                       "ı": "i", "þ": "th", "ð": "d", "œ": "oe"})


def fold(s):
    """ex.norm, plus the letters Unicode will not take apart (Højgaard -> hojgaard)."""
    return ex.norm((s or "").translate(_FOLD))


MEDIA = [  # (words in an award's category header, words a candidate's description must carry)
    (re.compile(r"\b(picture|film|feature|screenplay|documentary|short|movie|animated|international)\b", re.I), ("film", "movie")),
    (re.compile(r"\b(song|album|record|performance|recording|soundtrack|score)\b", re.I),
     ("song", "single", "album", " ep", "recording", "mixtape", "soundtrack")),
    (re.compile(r"\b(series|show|special|limited)\b", re.I), ("series", "show", "television", "miniseries")),
    (re.compile(r"\bgame\b", re.I), ("video game",)),
]
SAID = re.compile(r"\b(say|says|said|mention|mentions|mentioned)\b", re.I)
NICK = {"christopher": "chris", "matthew": "matt", "nicholas": "nick", "nicolas": "nico", "michael": "mike",
        "william": "will", "thomas": "tom", "joseph": "joe", "benjamin": "ben", "samuel": "sam", "daniel": "dan",
        "alexander": "alex", "robert": "rob", "andrew": "andy", "anthony": "tony", "cameron": "cam", "zachary": "zach"}


def media_for(m):
    title = m.get("title") or ""
    if not AWARD.search(title):
        return None
    head = re.split(r"\s*[:·]\s*|\s+-\s+", title, maxsplit=1)
    cat = head[1] if len(head) > 1 else title
    for rx, words in MEDIA:
        if rx.search(cat):
            return words
    return None


def variants(name):
    """Other ways the same person is written, for a second look-up (never used to link)."""
    toks = name.replace(".", ". ").split()
    out = set()
    if any(len(t.strip(".")) == 1 for t in toks):
        letters = [t.strip(".") for t in toks]
        i = 0
        while i < len(letters) and len(letters[i]) == 1:
            i += 1
        if i >= 2:
            out.add("".join(letters[:i]).upper() + " " + " ".join(letters[i:]))
            out.add(" ".join(l.upper() + "." for l in letters[:i]) + " " + " ".join(letters[i:]))
    plain_toks = name.split()
    if len(plain_toks) == 3 and all(len(t.strip(".")) > 1 for t in plain_toks) and plain_toks[2] not in ("Jr", "Jr.", "II", "III", "Sr"):
        out.add(plain_toks[0] + " " + plain_toks[2])
    if len(plain_toks) >= 3 and plain_toks[-1].rstrip(".") in ("Jr", "Sr", "II", "III", "IV"):
        out.add(" ".join(plain_toks[:-1]))
    if plain_toks and plain_toks[0].lower() in NICK:
        out.add(" ".join([NICK[plain_toks[0].lower()].capitalize()] + plain_toks[1:]))
    out.discard(name)
    return sorted(out)


WOMEN = re.compile(r"\bwomen'?s?\b|\(w\)|\bwnba\b|\bnwsl\b|\bladies\b|\bfemenin[oa]\b|\bféminin", re.I)
SIDE_TEAM = re.compile(r"\breserves?\b|\byouth\b|\bacademy\b|\bunder-?\s?\d\d\b|\bu-?\d\d\b|\bfutsal\b|\bjuniors?\b|"
                       r"\bsecond team\b|\b(?:b|ii)\s*$|\bb team\b|\bbeach\b", re.I)
_ASKING = {"who", "will", "which", "what", "win", "wins", "winner", "of", "on", "in", "be", "the"}


def show_scope(title):
    """ "Who will win The Voice Season 30?" and "The Voice Season 30 · 2nd Place" -> "the voice season 30" """
    m = re.search(r"\bSeason\s+(\d{1,3})\b", title or "", re.I)
    if not m:
        return None
    words, name = (title[: m.start()]).split(), []
    for w in reversed(words):
        bare = w.strip(":·-—,?\"'“”")
        if not bare or not (bare[0].isupper() or bare.lower() in ("of", "and", "&", "the", "in")):
            break
        name.append(bare)
    name = list(reversed(name))
    while name and name[0].lower() in _ASKING and not (name[0] == "The" and len(name) > 1 and name[1][0].isupper()):
        name = name[1:]
    return fold(" ".join(name) + " season " + m.group(1)) if name else None


def family_of(title):
    """The list's family: the title up to its first ':' / '·' / ' - ', normalised. Narrow on purpose."""
    head = re.split(r"\s*[:·]\s*|\s+-\s+", title or "", maxsplit=1)[0]
    return ex.norm(head) or ex.norm(title)


def award_edition(title, resolution):
    m = AWARD.search(title or "")
    if not m:
        return None
    fam = ex.norm(m.group(1)).rstrip("s")
    y = YEAR.search(title or "")
    year = y.group(1) if y else (resolution or "")[:4]
    return f"{fam} {year}".strip()


def type_list(m, linked_kinds):
    """-> (kind or None, how the list was typed)"""
    title = m.get("title") or ""
    if SAID.search(title):
        return "word", "a list of words someone might say"
    if AWARD.search(title):
        head = re.split(r"\s*[:·]\s*|\s+-\s+", title, maxsplit=1)
        cat = head[1] if len(head) > 1 else title
        if HEAD_PERSON.search(cat):
            return "person", "the award's category header"
        if HEAD_WORK.search(cat):
            return "creative_work", "the award's category header"
    counts = collections.Counter(linked_kinds)
    n = len(linked_kinds)
    if n:
        top, top_n = counts.most_common(1)[0]
        if n >= STRONG_N and top_n / n >= STRONG_SHARE:
            return top, "its own known members"
    if SHOW.search(title) and SHOW_PLACING.search(title):
        return "person", "a show-and-season pattern"
    return None, ("a few known members, too few to trust" if n >= 2 else "no known member")


def load_lookups(dirs):
    """norm -> list of candidates the look-up saw (the union over its decisions)."""
    seen, looked = collections.defaultdict(dict), set()
    for d in dirs:
        p = os.path.join(d, "decisions.jsonl")
        for line in open(p):
            x = json.loads(line)
            looked.add(x["norm"])
            for c in x.get("considered") or []:
                seen[x["norm"]][c["qid"]] = c
        sp = os.path.join(d, "searched.json.gz")
        if os.path.exists(sp):
            looked.update(json.load(gzip.open(sp, "rt")).keys())
    return {k: list(v.values()) for k, v in seen.items()}, looked


def judge(cands, norm, kind, m, hint):
    """Weigh the looked-up candidates by the list's own trade and time, not merely its kind.

    -> ("link", candidate, how) | ("model", None, why) | ("mint", None, why)
    """
    area, f = lk.field_of(m)
    window = None
    y = YEAR.search(m.get("title") or "")
    if y:
        window = int(y.group(1))
    elif (m.get("resolution_date") or "")[:4].isdigit():
        window = int(m["resolution_date"][:4])
    media = media_for(m) if kind == "creative_work" else None
    sporty = kind in ("person", "team") and area == "sport" and f in lk.SPORTS
    if not (sporty or (kind == "creative_work" and media and window)):
        return ("model", None, "no narrow rule for this kind of list") if cands else ("mint", None, "the look-up found no candidate")
    name_toks = set(norm.split())
    fit_exact, fit_longer, unknown = [], [], 0
    for c in cands:
        if c.get("defunct"):
            continue
        d = (c.get("description") or "").lower()
        if not d.strip():
            unknown += 1
            continue
        if sporty:
            ok = c.get("kind") == kind and lk.has(d, lk.SPORTS[f]) and not (
                f == "football" and "association football" in d and "american football" not in d)
            if ok and kind == "team":
                text = (c.get("label") or "") + " | " + d
                # the women's side, the reserves or the youth side is a different team
                if bool(WOMEN.search(text)) != bool(WOMEN.search(m.get("title") or "")) or SIDE_TEAM.search(text):
                    unknown += 1
                    continue
        else:
            years = [int(x) for x in YEAR.findall(d)]
            if c.get("kind") == "creative_work" and not years:
                unknown += 1
                continue
            ok = c.get("kind") == kind and max(years, default=0) >= window - 2 and any(w in " " + d for w in media)
            if ok and hint and hint.startswith("by "):
                ok = fold(hint[3:].split(",")[0]) in fold(d)
        if not ok:
            continue
        label = fold(c.get("label"))
        if label == norm:
            fit_exact.append(c)
        elif name_toks <= set(label.split()):
            fit_longer.append(c)
    if len(fit_exact) == 1:
        return ("link", fit_exact[0], "the one exact candidate of the list's trade and time")
    if not fit_exact and len(fit_longer) == 1:
        return ("link", fit_longer[0], "the one candidate of the list's trade whose fuller name holds this one")
    if fit_exact or fit_longer:
        return ("model", None, "several candidates fit the list")
    if unknown:
        return ("model", None, "a candidate says too little about itself to rule out")
    if cands:
        return ("mint", None, "the look-up saw only namesakes of another trade or time")
    return ("mint", None, "the look-up found no candidate")


MEDIUM_NAME = {("film", "movie"): "film", ("series", "show", "television", "miniseries"): "series", ("video game",): "game"}


def medium_of(m, hint):
    words = media_for(m)
    if words:
        return MEDIUM_NAME.get(words, "recording")
    return "recording" if hint and hint.startswith("by ") else "work"


def scope_of(kind, m, hint):
    area, f = lk.field_of(m)
    if kind == "creative_work":
        # One work across every category and every ceremony of its season. The year and the
        # maker are kept as facts on the entity; run() flags a name whose years lie far apart
        # or whose makers differ, since that is two works under one title.
        return medium_of(m, hint)
    if kind in ("person", "team") and area == "sport":
        return f + (" women" if kind == "team" and WOMEN.search(m.get("title") or "") else "")
    show = show_scope(m.get("title"))
    if show and kind in ("person", "organisation"):
        return show
    if kind in ("team", "organisation") and area != "entertainment":
        return area if area != "sport" else f
    return family_of(m.get("title"))


def run(markets, alias, info, untied, short, cands, looked, label, answers=None):
    answers = answers or {}
    entities, groups, lists_for_model = {}, {}, {}
    tally = collections.Counter(); decisions = []
    for m in markets:
        title = m.get("title") or ""
        tick = lk.tickers_in(title, alias, info)
        linked_kinds, open_rows, seen = [], [], set()
        for men in ex.mentions_for(lk.as_market(m)):
            if men["norm"] in seen:
                continue
            seen.add(men["norm"])
            outcome, q, _ = lk.decide(men["surface"], men.get("role") or "title", m, alias, info, untied, short, tick)
            if outcome == "linked" and men.get("rule") == "option":
                linked_kinds.append(info[q]["kind"])
            elif outcome.startswith("no candidate"):
                open_rows.append(men)
        kind, typed_by = type_list(m, linked_kinds)
        asked = None
        if kind is None:
            asked = answers.get((ex.norm(title), lk.field_of(m)[1]))
            if asked and asked["sure"] and asked["kind"] in MINTABLE:
                kind, typed_by = asked["kind"], "the model's one answer for the list"
            elif asked and asked["sure"] and asked["kind"] == "not_names":
                kind, typed_by = "word", "the model's one answer for the list"
        for men in open_rows:
            if men.get("rule") == "option_split":
                continue    # a piece of an option: the whole option is judged instead
            is_option = men.get("rule") == "option"
            v = fq.verdict(men["surface"], men, m, None)
            names = []
            act = is_option and kind == "person" and ACT.search(men["surface"]) and v[0] == "keep"
            if v[0] == "keep":
                names = [(men["surface"], None, None)]
            elif v[0] == "apart" and is_option:
                work_shape = v[2].startswith("a work and who made it")
                for i, (part, hint) in enumerate(v[1]):
                    if lk.decide(part, "option", m, alias, info, untied, short, tick)[0].startswith("no candidate") \
                            and fq.verdict(part, {"rule": "part"}, m, None)[0] == "keep":
                        names.append((part, hint, ("creative_work" if i == 0 else "maker") if work_shape else None))
            else:
                tally["not a name (the queue filter)"] += 1
                continue
            for name, hint, forced in names:
                n = fold(name)
                row = {"set": label, "market_id": m["market_id"], "name": name}
                if not is_option:
                    row["decision"] = "title name: never minted by code"
                elif forced == "maker":
                    row["decision"] = "the maker named beside a work: person or band unknown, the model's question"
                else:
                    k = forced or ("organisation" if act else kind)
                    how = "written as a work and its maker" if forced else ("an act of several people, kept as one" if act else typed_by)
                    if k is None and asked:
                        row["decision"] = "its list is unknown and the model would not say: waits for a person"
                    elif k is None:
                        row["decision"] = "its list is unknown: one model question for the list"
                        # one list per market title: a title head such as "MLS" covers lists of
                        # players and lists of clubs, and one answer cannot serve both
                        fam = (ex.norm(title), lk.field_of(m)[1])
                        L = lists_for_model.setdefault(fam, {"title": title, "title_key": fam[0], "field": fam[1],
                                                             "why": typed_by, "markets": set(), "names": set()})
                        L["markets"].add(m["market_id"]); L["names"].add(name)
                    elif k == "word":
                        row["decision"] = ("the model says its list holds no names" if asked
                                           else "a word someone might say, not a name")
                    elif k not in MINTABLE:
                        row["decision"] = f"its list says {k}: a place or an event is never minted by code"
                    elif k == "person" and lk.field_of(m)[0] == "sport" and len(n.split()) == 1:
                        row["decision"] = "a lone surname in a sport list: waits for the event's own participants"
                    else:
                        verdict, cand, why = judge(cands.get(n) or cands.get(ex.norm(name)) or [], n, k, m, hint)
                        if verdict == "link":
                            row.update(decision="link by narrow fit", qid=cand["qid"], item=cand.get("label"),
                                       item_description=cand.get("description"), kind=k, why=why)
                        elif verdict == "model":
                            row.update(decision="candidates remain: the model picks one or none", kind=k, why=why)
                        else:
                            sc = scope_of(k, m, hint)
                            key = f"bl:{k}:{sc}:{n}"
                            row.update(decision="mint" if (n in looked or ex.norm(name) in looked) else "mint, if its look-up finds nothing that fits",
                                       key=key, kind=k, scope=sc, typed_by=how, why=why)
                            e = entities.setdefault(key, {"key": key, "kind": k, "scope": sc, "name": name, "names": set(),
                                                          "typed_by": set(), "markets": set(), "groups": set(),
                                                          "why": set(), "by": set(), "looked_up": n in looked or ex.norm(name) in looked})
                            e["names"].add(name); e["typed_by"].add(how); e["markets"].add(m["market_id"]); e["why"].add(why)
                            if hint and hint.startswith("by "):
                                e["by"].add(hint[3:])
                            if k == "creative_work":
                                yy = YEAR.search(title) or YEAR.search(m.get("resolution_date") or "")
                                if yy:
                                    e.setdefault("years", set()).add(int(yy.group(1)))
                            if k == "person":
                                vs = variants(name)
                                if vs:
                                    e["look_up_again_as"] = set(vs)
                            gkey = f"{family_of(title)} | {lk.field_of(m)[1]}"
                            e["groups"].add(gkey)
                            g = groups.setdefault(gkey, {"group": gkey, "titles": set(), "markets": set(), "members": set()})
                            g["titles"].add(title); g["markets"].add(m["market_id"]); g["members"].add(key)
                tally[row["decision"].split(":")[0] if row["decision"].startswith("its list says") else row["decision"]] += 1
                decisions.append(row)
    for e in entities.values():
        years = e.get("years") or set()
        if (years and max(years) - min(years) > 1) or len({fold(b.split(",")[0]) for b in e.get("by", ())}) > 1:
            e["may_be_two_works"] = True
    return entities, groups, lists_for_model, decisions, tally


def plain(row, cap=6):
    out = {}
    for k, v in row.items():
        if isinstance(v, set):
            v = sorted(v, key=str)
            if len(v) > cap:
                out[k + "_count"] = len(v)
                v = v[:cap]
        out[k] = v
    return out


def write(name, rows, gz=False):
    os.makedirs(OUT, exist_ok=True)
    p = os.path.join(OUT, name + (".jsonl.gz" if gz else ".jsonl"))
    with (gzip.open(p, "wt") if gz else open(p, "w")) as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def main():
    mode = sys.argv[1]
    dirs = [sys.argv[i + 1] for i, a in enumerate(sys.argv) if a == "--lookups"]
    for i, a in enumerate(sys.argv):
        if a == "--add-seed":
            lk.ADDED.append(sys.argv[i + 1])
    for d in dirs:     # what a look-up found is part of the catalog
        p = os.path.join(d, "entities_seed.jsonl.gz")
        if os.path.exists(p):
            lk.ADDED.append(p)
    if mode == "practice":
        raw = open(sys.argv[2], "rb").read()
        if hashlib.sha256(raw).hexdigest() != lk.PRACTICE_SHA:
            sys.exit("REFUSED: this tool reads the practice set only (cu_dev_200_v1.json, by name and by hash).")
        markets = json.loads(raw)["markets"]
    elif mode == "roster":
        reader = load("read_all_options")
        rows = [json.loads(l) for l in gzip.open(os.path.join(HERE, "markets_all_options.jsonl.gz"), "rt") if l.strip()]
        sealed = reader.ids_to_leave_out()
        if any(int(r["market_id"]) in sealed for r in rows):
            sys.exit("REFUSED: the export holds a market from the sealed set.")
        del sealed
        markets = [{"market_id": r["market_id"], "title": r.get("name") or "", "category": r.get("category"),
                    "llm_sport_category": None, "resolution_date": r.get("resolution_date"),
                    "outcome_names": r.get("options") or []} for r in rows]
    else:
        sys.exit(__doc__)
    alias, info, untied, short, _ = lk.load_catalog()
    cands, looked = load_lookups(dirs)
    answers = {}
    if "--list-answers" in sys.argv:
        for line in open(sys.argv[sys.argv.index("--list-answers") + 1]):
            x = json.loads(line)
            if x.get("ok", True):
                answers[(x["title_key"], x["field"])] = x
    entities, groups, lists, decisions, tally = run(markets, alias, info, untied, short, cands, looked, mode, answers)
    gz = mode == "roster"
    write(f"{mode}_entities", [plain(e) for e in sorted(entities.values(), key=lambda e: (-len(e["markets"]), e["key"]))], gz)
    write(f"{mode}_groups", [plain(g) for g in sorted(groups.values(), key=lambda g: -len(g["members"]))], gz)
    write(f"{mode}_lists_for_model", [plain(l, cap=12) for l in sorted(lists.values(), key=lambda l: -len(l["names"]))], gz)
    write(f"{mode}_decisions", decisions, gz)
    print(f"== {mode}: {len(markets)} markets; names with no item that reached a decision: {len(decisions)} (+{tally['not a name (the queue filter)']} dropped as not a name)")
    for k, v in tally.most_common():
        if k != "not a name (the queue filter)":
            print(f"{v:7d}  {k}")
    print(f"{len(entities):7d}  distinct entities on paper", dict(collections.Counter(e['kind'] for e in entities.values())))
    print("         typed by:", dict(collections.Counter(t for e in entities.values() for t in e["typed_by"])))
    print(f"         works flagged as possibly two under one title: {sum(1 for e in entities.values() if e.get('may_be_two_works'))}")
    print(f"         on 2+ markets: {sum(1 for e in entities.values() if len(e['markets']) > 1)}; already looked up: {sum(1 for e in entities.values() if e['looked_up'])}")
    print(f"{len(groups):7d}  groups; with 5+ members: {sum(1 for g in groups.values() if len(g['members']) >= 5)}")
    print(f"{len(lists):7d}  unknown lists for the model's one question ({sum(len(l['markets']) for l in lists.values())} markets, {sum(len(l['names']) for l in lists.values())} names)")


if __name__ == "__main__":
    main()
