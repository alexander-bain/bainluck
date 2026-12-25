#!/usr/bin/env python3
"""#13903, plan C: ask the model ONE question per unknown list: what kind of thing are its options?

Ruled Dec 24: code types a list first; a list code cannot type gets one bounded model call;
the pass runs on Sonnet 5.5 under a hard spend cap, by a lane that holds the model key.

What it reads:  mint_dry_run/roster_lists_for_model.jsonl.gz and
                mint_dry_run/practice_lists_for_model.jsonl  (made by mint_dry_run.py from the
                practice set and the non-sealed export; no sealed market is in either).
What it sends:  for each list, its market title, its field, and up to 12 of its option
                names. Nothing else. No account data, no reader data.
What it writes: mint_dry_run/list_answers_by_title.jsonl, one line per list, added as each
                answer arrives, so a stopped run resumes. A list is one market title. The first
                pass (Dec 24) keyed lists by the title's head and allowed 60 tokens: 59 heads
                covered several different markets and 193 replies never reached their answer.
                Those are asked again here, per title; the 791 good answers are carried over.
What it never does: store anything in the product, read the sealed set, print the key.

The cap is enforced before every call: if what has been spent plus the most this call could
cost would pass the cap, the run stops there. Spend is counted from the usage each reply
reports, at the rates the repository records for this model (app/services/llm_models.py).

  python3 -I type_lists.py plan                 no network: lists, and the most it could cost
  python3 -I type_lists.py show 3               no network: print the first 3 questions as sent
  python3 -I type_lists.py run [--cap 2.00] [--limit N]

The key is read from the environment variable ANTHROPIC_API_KEY and is never printed or saved.
"""
from __future__ import annotations

import gzip, json, os, sys, time, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "mint_dry_run")
ANSWERS = os.path.join(OUT, "list_answers_by_title.jsonl")   # one line per market title
SPEND = os.path.join(OUT, "list_answers_spend.json")

MODEL = "claude-sonnet-5-5"
USD_PER_M_IN, USD_PER_M_OUT = 2.00, 10.00     # the repository's recorded list rates for MODEL
DEFAULT_CAP_USD = 2.00                        # the owner's cap, ruled Dec 24
MAX_OUT = 150      # the first pass allowed 60: 159 replies explained themselves and ran out before the answer
MAX_TRIES = 2      # a list whose reply never reaches an answer is asked at most twice in all
MAX_NAMES = 12
URL = "https://api.anthropic.com/v1/messages"
KINDS = ["person", "team", "organisation", "creative_work", "place", "event", "not_names", "mixed", "not_sure"]

SYSTEM = (
    "You sort the option lists of prediction markets. You are shown one market's title, its "
    "field, and some of its options. Say what kind of thing the options are. Your whole reply "
    "is one JSON object: {\"kind\": K, \"sure\": true or false}. The first character of your reply "
    "is {. Do not explain, before or after. K is exactly one of: "
    "person (single people), team (sports teams or clubs, including college teams), "
    "organisation (companies, parties, bands, duos, agencies), creative_work (films, shows, "
    "songs, albums, books, games), place, event (tournaments, elections, ceremonies), "
    "not_names (numbers, ranges, dates, yes/no, words or phrases, outcomes, pairs or "
    "combinations of several things), mixed (real names of more than one kind), not_sure. "
    "Judge the list as a whole. If most options are one kind and a few are fillers such as "
    "\"Other\" or \"Field\", answer that kind. Set sure to false unless you would be surprised "
    "to be wrong."
)


def rows(p):
    if not os.path.exists(p):
        return []
    with (gzip.open(p, "rt") if p.endswith(".gz") else open(p)) as f:
        return [json.loads(l) for l in f if l.strip()]


def lists():
    seen, out = set(), []
    for p in ("practice_lists_for_model.jsonl", "roster_lists_for_model.jsonl.gz"):
        for r in rows(os.path.join(OUT, p)):
            k = (r["title_key"], r["field"])
            if k not in seen:
                seen.add(k)
                out.append(r)
    out.sort(key=lambda r: -r.get("names_count", len(r["names"])))   # most names first: the cap buys the most
    return out


def question(r):
    names = r["names"][:MAX_NAMES]
    return ("Market title: " + r["title"] + "\n"
            "Field: " + (r["field"] or "unknown") + "\n"
            f"Options ({r.get('names_count', len(r['names']))} in all; some shown): " + "; ".join(names))


def most_it_could_cost(q):
    # a generous bound on input: one token per 2.5 characters, plus the instructions
    tokens_in = int((len(SYSTEM) + len(q)) / 2.5) + 50
    return tokens_in * USD_PER_M_IN / 1e6 + MAX_OUT * USD_PER_M_OUT / 1e6


def parse(text):
    """The model's reply -> (kind, sure, did it answer). The last {...} in the reply is read."""
    try:
        end = text.rindex("}") + 1
        start = text.rindex("{", 0, end)
        obj = json.loads(text[start:end])
        kind = obj.get("kind")
        if kind in KINDS:
            return kind, bool(obj.get("sure")) and kind not in ("not_sure", "mixed"), True
    except (ValueError, AttributeError):
        pass
    return "not_sure", False, False      # the reply never reached an answer


def ask(q, credential):
    body = json.dumps({"model": MODEL, "max_tokens": MAX_OUT, "system": SYSTEM,
                       "messages": [{"role": "user", "content": q}]}).encode()
    req = urllib.request.Request(URL, data=body, headers={
        "content-type": "application/json", "anthropic-version": "2023-06-01", "x-api-key": credential})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read())
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    usage = data.get("usage") or {}
    return text, int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))


def load_spend():
    if os.path.exists(SPEND):
        return json.load(open(SPEND))
    return {"model": MODEL, "calls": 0, "input_tokens": 0, "output_tokens": 0, "usd": 0.0}


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "plan"
    todo = lists()
    tries, done = {}, set()
    for a in rows(ANSWERS):
        k = (a["title_key"], a["field"])
        tries[k] = tries.get(k, 0) + 1
        if a.get("ok", True) or tries[k] >= MAX_TRIES:
            done.add(k)
    left = [r for r in todo if (r["title_key"], r["field"]) not in done]
    spend = load_spend()
    if mode == "plan":
        bound = sum(most_it_could_cost(question(r)) for r in left)
        print(f"{len(todo):6d}  unknown lists ({sum(r.get('names_count', len(r['names'])) for r in todo)} names)")
        print(f"{len(done & {(r['title_key'], r['field']) for r in todo}):6d}  of them already answered; {len(done)} answers on file; spent so far ${spend['usd']:.4f} in {spend['calls']} calls")
        print(f"{len(left):6d}  to ask; the most they could cost at {MODEL}'s recorded rates: ${bound:.2f}")
        print(f"        the cap is ${DEFAULT_CAP_USD:.2f}: the run stops before the call that would pass it")
        return 0
    if mode == "show":
        for r in left[: int(sys.argv[2]) if len(sys.argv) > 2 else 3]:
            print("-----\n" + question(r))
        print("-----\nSYSTEM: " + SYSTEM)
        return 0
    if mode != "run":
        print(__doc__); return 1
    cap = float(sys.argv[sys.argv.index("--cap") + 1]) if "--cap" in sys.argv else DEFAULT_CAP_USD
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else None
    if cap > DEFAULT_CAP_USD:
        print(f"REFUSED: the ruled cap is ${DEFAULT_CAP_USD:.2f}; a higher one needs the owner's own word.", file=sys.stderr)
        return 3
    credential = os.environ.get("ANTHROPIC_API_KEY", "")
    if not credential:
        print("REFUSED: ANTHROPIC_API_KEY is not set in this shell. Nothing was sent.", file=sys.stderr)
        return 3
    asked = 0
    for r in left:
        if limit is not None and asked >= limit:
            break
        q = question(r)
        if spend["usd"] + most_it_could_cost(q) > cap:
            print(f"STOPPED AT THE CAP: ${spend['usd']:.4f} spent of ${cap:.2f}; {len(left) - asked} lists not asked.", flush=True)
            break
        try:
            text, tin, tout = ask(q, credential)
        except urllib.error.HTTPError as e:
            if e.code in (429, 529) and asked:      # busy: wait once, then try the same list once more
                time.sleep(20)
                try:
                    text, tin, tout = ask(q, credential)
                except Exception as e2:              # noqa: BLE001 - any second failure stops the run
                    print(f"STOPPED: the model service answered {type(e2).__name__} twice. Nothing lost; run again to resume.", file=sys.stderr)
                    return 2
            else:
                print(f"STOPPED: the model service answered HTTP {e.code}. Nothing lost; run again to resume.", file=sys.stderr)
                return 2
        except Exception as e:                       # noqa: BLE001 - network trouble stops the run
            print(f"STOPPED: {type(e).__name__}. Nothing lost; run again to resume.", file=sys.stderr)
            return 2
        kind, sure, ok = parse(text)
        spend["calls"] += 1; spend["input_tokens"] += tin; spend["output_tokens"] += tout
        spend["usd"] = round(spend["input_tokens"] * USD_PER_M_IN / 1e6 + spend["output_tokens"] * USD_PER_M_OUT / 1e6, 6)
        with open(ANSWERS, "a") as f:
            f.write(json.dumps({"title": r["title"], "title_key": r["title_key"], "field": r["field"],
                                "kind": kind, "sure": sure, "names": r.get("names_count", len(r["names"])),
                                "model": MODEL, "pass": 2, "ok": ok, "raw": text.strip()[:300]}, ensure_ascii=False) + "\n")
        with open(SPEND + ".part", "w") as f:
            json.dump(spend, f, indent=1)
        os.replace(SPEND + ".part", SPEND)
        asked += 1
        if asked % 50 == 0:
            print(f"[{asked}/{len(left)}] spent ${spend['usd']:.4f}", flush=True)
    print(f"DONE: asked {asked} lists this run; {spend['calls']} calls in all; ${spend['usd']:.4f} spent of ${cap:.2f}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
