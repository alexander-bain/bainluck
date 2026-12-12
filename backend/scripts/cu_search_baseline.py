"""Offline comparison. Only a captured route result may fill the production column."""

from app.utils.search_match_class import Evidence, rank_key


def archive_control(query, facts):
    """Rank all eligible title and option records without the route's SQL."""
    ranked = []
    for f in facts:
        key = rank_key(
            query, Evidence(name=f.title, outcomes=tuple(n for n, _ in f.outcomes))
        )
        if key is not None and key[0] <= 4:
            ranked.append((*key, -f.volume, f.mid))
    return [k[-1] for k in sorted(ranked)[:10]]


def summarize(cases):
    """Checks are a subset of probes. Missing runs must never count as abstentions."""
    if len({r["query"] for r in cases}) != len(cases):
        raise ValueError("duplicate probe")
    result = {}
    for label, rows in [
        ("check", [r for r in cases if r["group"] == "check"]),
        ("all", cases),
    ]:
        result[label] = {"size": len(rows)}
        for method in ("production", "control", "cu"):
            if any(r.get(method) is None for r in rows):
                result[label][method] = None
                continue
            first = clean = false_hits = misses = 0
            for row in rows:
                want, got = set(row["expected"]), row[method]
                first += got[0] in want if got else not want
                clean += set(got) == want
                false_hits += bool(got) and not want
                misses += not got and bool(want)
            result[label][method] = dict(
                first=first, exact_set=clean, false_hits=false_hits, misses=misses
            )
    return result
