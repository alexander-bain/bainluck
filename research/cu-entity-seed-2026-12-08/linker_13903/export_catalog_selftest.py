"""#13903: checks of export_catalog.py on made-up ties only.

Usage: python3 -I export_catalog_selftest.py [PATH_TO_backend]   (exit code 0 when every check holds)
With the product's backend folder given, every exported row is also put to the loader's own
row check and planner.
"""
import importlib.util, json, os, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("export_catalog", os.path.join(HERE, "export_catalog.py"))
xc = importlib.util.module_from_spec(spec); spec.loader.exec_module(xc)
MT = xc.MODEL_TYPED
checks = []


def check(what, ok):
    checks.append((what, bool(ok)))
    print(("ok   " if ok else "FAIL ") + what)


info = {"Q1": {"kind": "person", "label": "Tomas Varga"}, "Q2": {"kind": "organisation", "label": "Madeup Corp"},
        "Q3": {"kind": "weather", "label": "Rain"}}
entities = [
    {"key": "bl:person:golf:ana maric", "kind": "person", "scope": "golf", "name": "Ana Maric"},
    {"key": "bl:team:basketball:madeup state", "kind": "team", "scope": "basketball", "name": "Madeup State"},
    {"key": "bl:organisation:business:only model", "kind": "organisation", "scope": "business", "name": "Only Model"},
    {"key": "bl:person:politics:still pending", "kind": "person", "scope": "politics", "name": "Still Pending"},
]
L = lambda mid, ent, how, name, typed=None, kind="person", role="option": dict(
    market_id=mid, entity=ent, how=how, name=name, kind=kind, role=role, **({"typed_by": typed} if typed else {}))
links = [
    L(11, "wikidata:Q1", "linked by rule", "Tomas Varga"),
    L(12, "wikidata:Q1", "linked by narrow fit", "T. Varga"),
    L(13, "wikidata:Q2", xc.BRACKETS, "Madeup Corp (MDUP)", kind="organisation"),
    L(14, "wikidata:Q3", "linked by rule", "Rain", role="title"),
    L(15, "bl:person:golf:ana maric", xc.OWN_LOOKED_UP, "Ana Maric", "its own known members"),
    L(16, "bl:team:basketball:madeup state", xc.OWN_LOOKED_UP, "Madeup State", "its own known members", kind="team"),
    L(17, "bl:team:basketball:madeup state", xc.OWN_LOOKED_UP, "Madeup St", MT, kind="team"),
    L(18, "bl:organisation:business:only model", xc.OWN_LOOKED_UP, "Only Model", MT, kind="organisation"),
    L(19, "bl:person:politics:still pending", xc.OWN_PENDING, "Still Pending", "its own known members"),
]
waves, counts = xc.build(links, entities, info)
(cat1, links1), (cat2, links2) = waves[1], waves[2]
refs1, refs2 = {r["ref"] for r in cat1}, {r["ref"] for r in cat2}
check("graded public ties are wave 1, one row an entity, with the names its markets use",
      "wikidata:Q1" in refs1 and next(r for r in cat1 if r["ref"] == "wikidata:Q1")["names"] == ["Tomas Varga", "T. Varga"])
check("a tie made by dropping brackets is left out by default", "wikidata:Q2" not in refs1 | refs2 and counts[f"not exported: {xc.BRACKETS}"] == 1)
check("a kind the registry has no place for is left out and counted", "wikidata:Q3" not in refs1 and counts["not exported: kind weather or a ref too long"] == 1)
check("our own entity in a code-typed list is wave 1 and marked provisional",
      next(r for r in cat1 if r["ref"] == "bl:person:golf:ana maric")["provisional"] is True)
check("an entity typed both ways is in wave 1 with its code-typed tie only, and its model-typed tie is wave 2",
      [l["market_id"] for l in links1 if l["ref"].endswith("madeup state")] == [16]
      and [l["market_id"] for l in links2 if l["ref"].endswith("madeup state")] == [17])
check("an entity only the model typed is wave 2 only", "bl:organisation:business:only model" in refs2 - refs1)
check("a name whose look-up is pending is in neither wave", not any("still pending" in r for r in refs1 | refs2))
check("every exported tie points at an exported entity", {l["ref"] for l in links1} <= refs1 and {l["ref"] for l in links2} <= refs2)
check("no model-typed tie is in wave 1 by default", not any(l["market_id"] in (17, 18) for l in links1))
w_all, _ = xc.build(links, entities, info, include_model_typed=True, include_bracket_ties=True)
check("--include-model-typed moves those ties into wave 1 and empties wave 2",
      {17, 18} <= {l["market_id"] for l in w_all[1][1]} and w_all[2] == ([], []))
check("--include-bracket-ties adds the bracket tie", any(r["ref"] == "wikidata:Q2" for r in w_all[1][0]))
check("the inputs are not changed by a build", links[0] == L(11, "wikidata:Q1", "linked by rule", "Tomas Varga"))

tmp = tempfile.mkdtemp(prefix="export-selftest-")
a = xc.write_gz(os.path.join(tmp, "a.gz"), cat1); b = xc.write_gz(os.path.join(tmp, "b.gz"), cat1)
check("the same export twice is the same bytes", a == b)
check("what is written reads back as written", xc.rows(os.path.join(tmp, "a.gz")) == json.loads(json.dumps(cat1)))

if len(sys.argv) > 1:
    sys.path.insert(0, os.path.abspath(sys.argv[1]))
    from app.services import entity_registry as er
    check("every exported row passes the loader's own row check", all(er._row_problem(r) is None for r in cat1 + cat2 + w_all[1][0]))
    plan = er.plan_catalog_load(cat1, holders={}, loaded_refs=set())
    check("the loader's planner takes the made-up wave 1 whole", len(plan.create) == len(cat1) and not plan.skipped)
    report = xc.plan_with(sys.argv[1], cat1, links1)
    check("the planner report counts the ties whose entity would be made", report["links_whose_entity_would_be_made"] == len(links1))

bad = [w for w, ok in checks if not ok]
print(f"\n{len(checks) - len(bad)} of {len(checks)} checks hold" + ("" if not bad else ": FAILED: " + "; ".join(bad)))
sys.exit(1 if bad else 0)
