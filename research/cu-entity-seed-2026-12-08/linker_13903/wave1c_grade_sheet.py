"""#13903: the blind grading sheet for the 112 Wave 1 doubles, before any join.

Wave 1 made 112 catalog entities under a public (Wikidata) id beside an older registry row that the
author judged to be the same real thing. Joining a pair moves the copy's names and its market ties
onto the older row and deletes the copy. If a pair is not the same thing, the join puts one thing's
markets on another's page, so every pair is graded by a lane that is not the author first.

The sheet holds the 112 pairs and a few control rows, in one shuffled order with nothing to tell
them apart. A control is a pair the planner itself declined in Wave 1b for a reason the brief lists
(a women's side and a men's side, two sports of one club or school). It is there so that a sheet
answered "yes" all the way down does not pass.

  python3 wave1c_grade_sheet.py build            # writes wave1c/: the sheet, its key, the manifest
  python3 wave1c_grade_sheet.py check            # the files are the ones the manifest names
  python3 wave1c_grade_sheet.py score [answers]  # scores the answers, writes the pairs that may join
  python3 wave1c_grade_sheet.py selftest         # the scorer on made-up answers

It reads files in this folder only. It opens no database and no network.
"""
import collections
import hashlib
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "wave1c")
PAIRS = os.path.join(HERE, "wave1b", "wave_1_entities_beside_an_older_row.jsonl")
PRODUCT_PAIRS = os.path.join(HERE, "wave1b", "join_pairs_wave1c.jsonl")
LEFT_ALONE = os.path.join(HERE, "wave1b", "track_c_left_alone.jsonl")
HOLDERS = os.path.join(HERE, "wave1b", "holders.csv")
SHEET, KEY, ANSWERS = "grade_sheet_join_pairs.jsonl", "grade_sheet_join_pairs_key.jsonl", "grade_sheet_join_pairs_answers.jsonl"
SCORE, GRADED, MANIFEST = "grade_sheet_join_pairs_score.json", "join_pairs_graded.jsonl", "manifest.json"
SEED = 13903112
#: The planner's own reasons that are a plain "no" by the brief's list. Its other reasons (a
#: row filed under the wrong country's league, a fuller club name) can be the same real thing,
#: so they are no use as controls.
CONTROL_REASONS = ("one is the women's side and one the men's", "the row is another sport's")
CONTROLS_THAT_MAY_BE_CALLED_THE_SAME = 1
ANSWERS_ALLOWED = ("yes", "no", "cannot tell")


def lines(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def write_jsonl(path, data):
    with open(path, "w") as f:
        for row in data:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def candidates():
    """The 112 pairs and the control rows, each as (what the key says, what the sheet says)."""
    import wave1b_plan as plan

    item_of = plan.read_items()
    registry, _ = plan.product(os.environ.get("BACKEND") or plan_backend())
    _, _, detail = plan.read_holders(HOLDERS, registry)

    def shown(ref, name, kind, row_id, row_name, row_sport):
        item = item_of(ref) or {}
        return {
            "public_id": ref.split(":", 1)[1],
            "item": item.get("label") or name,
            "item_says": item.get("says") or "",
            "kind": kind,
            "registry_name": row_name,
            "registry_sport": row_sport or None,
            "registry_place": (detail.get(row_id) or {}).get("location") or None,
        }

    product = {(p["copy_id"], p["keep_id"]): p for p in lines(PRODUCT_PAIRS)}
    out = []
    for p in lines(PAIRS):
        pair = product[(p["made_by_wave_1"], p["older_row"])]
        out.append(({"is": "pair", "pair": pair},
                    shown(p["public_ref"], p["its_name"], p["kind"], p["older_row"], p["older_name"], p["older_sport"])))
    for c in lines(LEFT_ALONE):
        # Teams only: a person filed under a second sport is still that person, so no control.
        if c["why"] in CONTROL_REASONS and c["kind"] == "team" and len(c["rows_of_its_kind"]) == 1:
            row_id, row_name, row_sport = c["rows_of_its_kind"][0]
            out.append(({"is": "control", "why": c["why"], "ref": c["ref"], "registry_row": row_id},
                        shown(c["ref"], c["name"], c["kind"], row_id, row_name, row_sport)))
    return out


def plan_backend():
    """A backend checkout for the registry's own name rules (read as code, nothing is run against a database)."""
    for path in ("/home/claude/wt/s14073h/backend", os.path.join(HERE, "..", "..", "..", "backend")):
        if os.path.isdir(os.path.join(path, "app")):
            return os.path.abspath(path)
    sys.exit("REFUSED: set BACKEND to a backend checkout.")


def cmd_build():
    found = candidates()
    random.Random(SEED).shuffle(found)
    os.makedirs(OUT, exist_ok=True)
    write_jsonl(os.path.join(OUT, SHEET), [{"row": i, **sheet, "is_it_the_same_real_thing": "", "note": ""}
                                           for i, (_, sheet) in enumerate(found, 1)])
    write_jsonl(os.path.join(OUT, KEY), [{"row": i, **key} for i, (key, _) in enumerate(found, 1)])
    kinds = collections.Counter(key["is"] for key, _ in found)
    files = {os.path.join("wave1c", name): {"sha256": sha(os.path.join(OUT, name)), "rows": len(lines(os.path.join(OUT, name)))}
             for name in (SHEET, KEY)}
    files.update({os.path.relpath(path, HERE): {"sha256": sha(path)} for path in (PAIRS, PRODUCT_PAIRS, LEFT_ALONE)})
    json.dump({"seed": SEED, "rows": len(found), "pairs": kinds["pair"], "controls": kinds["control"], "files": files},
              open(os.path.join(OUT, MANIFEST), "w"), indent=1, sort_keys=True)
    print(f"wave1c/{SHEET}: {len(found)} rows ({kinds['pair']} pairs and {kinds['control']} controls, shuffled together).")


def cmd_check():
    manifest = json.load(open(os.path.join(OUT, MANIFEST)))
    changed = [p for p, f in manifest["files"].items()
               if not os.path.exists(os.path.join(HERE, p)) or sha(os.path.join(HERE, p)) != f["sha256"]]
    if changed:
        sys.exit("REFUSED: these differ from the manifest: " + ", ".join(sorted(changed)))
    sheet = lines(os.path.join(OUT, SHEET))
    if any(r["is_it_the_same_real_thing"] or r["note"] for r in sheet):
        sys.exit("REFUSED: the sheet is not blank. Answers go in their own file.")
    print(f"The package holds: {len(manifest['files'])} files match wave1c/manifest.json; {len(sheet)} blank rows.")


def score(sheet, key, answers):
    """The result of one grading. Pure: three lists in, one dict out."""
    got = {}
    for a in answers:
        got[a.get("row")] = (str(a.get("is_it_the_same_real_thing", "")).strip().lower(), str(a.get("note", "")).strip())
    rows = [r["row"] for r in sheet]
    unknown = sorted(row for row in got if row not in set(rows))
    said = {row: got.get(row, ("", ""))[0] for row in rows}
    not_answered = [row for row in rows if said[row] not in ANSWERS_ALLOWED]
    no_note = [row for row in rows if said[row] in ("no", "cannot tell") and not got[row][1]]
    pairs = [k for k in key if k["is"] == "pair"]
    controls = [k for k in key if k["is"] == "control"]
    count = collections.Counter(said[k["row"]] for k in pairs if said[k["row"]] in ANSWERS_ALLOWED)
    controls_called_same = [k["row"] for k in controls if said[k["row"]] == "yes"]
    stands = not not_answered and not no_note and not unknown and len(controls_called_same) <= CONTROLS_THAT_MAY_BE_CALLED_THE_SAME
    return {
        "rows": len(rows),
        "pairs": len(pairs),
        "controls": len(controls),
        "pairs_yes": count["yes"],
        "pairs_no": count["no"],
        "pairs_cannot_tell": count["cannot tell"],
        "not_answered": not_answered,
        "no_or_cannot_tell_without_a_note": no_note,
        "answers_for_rows_not_on_the_sheet": unknown,
        "controls_called_the_same": controls_called_same,
        "controls_that_may_be_called_the_same": CONTROLS_THAT_MAY_BE_CALLED_THE_SAME,
        "the_grade_stands": stands,
        "pairs_that_leave_the_join": [{"row": k["row"], "said": said[k["row"]], "note": got.get(k["row"], ("", ""))[1],
                                       "keep_id": k["pair"]["keep_id"], "copy_id": k["pair"]["copy_id"]}
                                      for k in pairs if said[k["row"]] != "yes"],
        "may_join": [k["pair"] for k in pairs if said[k["row"]] == "yes"] if stands else [],
    }


def cmd_score(answers_path):
    result = score(lines(os.path.join(OUT, SHEET)), lines(os.path.join(OUT, KEY)), lines(answers_path))
    may_join = result.pop("may_join")
    json.dump(result, open(os.path.join(OUT, SCORE), "w"), indent=1, ensure_ascii=False)
    graded = os.path.join(OUT, GRADED)
    if result["the_grade_stands"]:
        write_jsonl(graded, may_join)
    elif os.path.exists(graded):
        os.remove(graded)
    print(json.dumps(result, indent=1, ensure_ascii=False))
    print(f"wave1c/{GRADED}: {len(may_join)} pairs may join." if result["the_grade_stands"]
          else "The grade does not stand, so no pair file was written. See the lists above.")


def cmd_selftest():
    """The scorer on made-up answers: what must stand, and what must not."""
    sheet, key = lines(os.path.join(OUT, SHEET)), lines(os.path.join(OUT, KEY))
    controls = {k["row"] for k in key if k["is"] == "control"}
    a_pair = next(k["row"] for k in key if k["is"] == "pair")

    def answer(row, said, note=""):
        return {"row": row, "is_it_the_same_real_thing": said, "note": note}

    def careful(row):
        return answer(row, "no", "another side") if row in controls else answer(row, "yes")

    rows = [r["row"] for r in sheet]
    yes_to_all = score(sheet, key, [answer(r, "yes") for r in rows])
    assert not yes_to_all["the_grade_stands"] and yes_to_all["may_join"] == [], "yes all the way down must not pass"
    honest = score(sheet, key, [careful(r) for r in rows])
    assert honest["the_grade_stands"] and len(honest["may_join"]) == len(rows) - len(controls)
    doubted = score(sheet, key, [answer(r, "cannot tell", "two clubs") if r == a_pair else careful(r) for r in rows])
    assert doubted["the_grade_stands"] and len(doubted["may_join"]) == len(honest["may_join"]) - 1
    assert [p["row"] for p in doubted["pairs_that_leave_the_join"]] == [a_pair], "a doubted pair leaves, whatever the totals"
    assert not score(sheet, key, [careful(r) for r in rows if r != a_pair])["the_grade_stands"], "a row left out"
    assert not score(sheet, key, [answer(r, "no") if r in controls else careful(r) for r in rows])["the_grade_stands"], "a no with no note"
    assert not score(sheet, key, [careful(r) for r in rows] + [answer(len(rows) + 1, "yes")])["the_grade_stands"], "a row not on the sheet"
    assert not score(sheet, key, [answer(r, "maybe") if r == a_pair else careful(r) for r in rows])["the_grade_stands"], "a word the sheet does not offer"
    two = sorted(controls)[:2]
    assert not score(sheet, key, [answer(r, "yes") if r in two else careful(r) for r in rows])["the_grade_stands"], "two controls called the same"
    one = score(sheet, key, [answer(r, "yes") if r == two[0] else careful(r) for r in rows])
    assert one["the_grade_stands"] and one["controls_called_the_same"] == [two[0]]
    assert all(set(r) == {"row", "public_id", "item", "item_says", "kind", "registry_name", "registry_sport",
                          "registry_place", "is_it_the_same_real_thing", "note"} for r in sheet), "the sheet says nothing else"
    print(f"selftest: 10 checks hold on {len(rows)} rows ({len(rows) - len(controls)} pairs, {len(controls)} controls).")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "selftest":
        cmd_selftest()
    elif command == "build":
        cmd_build()
    elif command == "check":
        cmd_check()
    elif command == "score":
        cmd_score(sys.argv[2] if len(sys.argv) > 2 else os.path.join(OUT, ANSWERS))
    else:
        sys.exit(__doc__)
