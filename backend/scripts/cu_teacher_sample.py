"""Make a reproducible, disjoint blind packet from pre-screened local CU rows."""

from collections import defaultdict
from hashlib import sha256


def pick(rows, counts, excluded, *, seed):
    """Sample within declared groups. Keep the counts honest on a short draw."""
    groups = defaultdict(list)
    seen = set(excluded)
    for row in rows:
        mid = row["market_id"]
        if type(mid) is not int or mid <= 0 or mid in seen:
            raise ValueError("invalid, repeated or ineligible market")
        seen.add(mid)
        groups[row["stratum"]].append(row)

    def rank(row):
        return sha256(f"{seed}/{row['market_id']}".encode()).digest()

    selected = []
    for label, n in counts.items():
        if type(n) is not int or not 0 <= n <= len(groups[label]):
            raise ValueError(f"short stratum {label} ({len(groups[label])} available)")
        selected.extend(sorted(groups[label], key=rank)[:n])
    return sorted(selected, key=rank)


def blind_cases(rows):
    """Allowlist the input. Neither labels nor writer-produced fields may leak."""
    return [
        dict(
            market_id=r["market_id"],
            title=r["title"],
            options=list(r["options"]),
            complete=r["complete"],
            as_of=r["as_of"],
            linked_start=r.get("linked_start"),
        )
        for r in rows
    ]
