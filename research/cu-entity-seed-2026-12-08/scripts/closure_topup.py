#!/usr/bin/env python3
"""Add root classes introduced after a type's closure was cached (run with no resolver running)."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wd  # noqa: E402
from resolve import CLOSURE, ROOTS, jload, jsave, qid  # noqa: E402

NEW = [r for r in ("Q15284", "Q515", "Q3957", "Q783794", "Q6881511", "Q4830453") if r in ROOTS]
clos = jload(CLOSURE, {})
done_marker = clos.pop("__topup__", [])
todo = [t for t in sorted(clos) if t.startswith("Q") and t not in done_marker]
for i in range(0, len(todo), 100):
    b = todo[i:i + 100]
    rows = wd.sparql("SELECT ?t ?root WHERE { VALUES ?t { " + " ".join("wd:" + x for x in b) +
                     " } VALUES ?root { " + " ".join("wd:" + r for r in NEW) + " } ?t wdt:P279* ?root . }")
    for r in rows:
        t, root = qid(r["t"]["value"]), qid(r["root"]["value"])
        if root not in clos[t]:
            clos[t].append(root)
    done_marker.extend(b)
clos["__topup__"] = done_marker
jsave(CLOSURE, clos)
print("topped up", len(todo), "types with", NEW)
