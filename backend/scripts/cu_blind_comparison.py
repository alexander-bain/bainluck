"""Render a local comparison without printing raw cards or the assignment key."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys


def digest(packet: list) -> str:
    data = json.dumps(
        packet,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return sha256(data.encode()).hexdigest()


def report(packet: list, key: dict, ballot: dict, issues: dict) -> str:
    if not packet or not digest(packet) == key["sha256"] == ballot["sha256"]:
        raise ValueError("Packet mismatch")
    ids = {p["pair"] for p in packet}
    if len(ids) != len(packet) or not ids == set(key["map"]) == set(
        ballot["choices"]
    ) == set(issues):
        raise ValueError("Missing or duplicate pair")
    lines = [
        "# Private blind review",
        "",
        "Product means an archived proxy for today’s product. No live version was read. Feedback compares baseline CU with CU using simulated reactions. Both are prototypes. The prototype column identifies the version being tested in each comparison.",
        "",
        "| Pair | Product | Comparison | Prototype | Chosen | Serious problems and attribution |",
        "|---|---|---|---|---|---|",
    ]
    totals = {}
    concerns = []
    for p in packet:
        pid = p["pair"]
        k = key["map"][pid]
        choice = ballot["choices"][pid]
        if p["surface"] != k["surface"] or choice not in {"A", "B", "tie", "neither"}:
            raise ValueError("Invalid answer or surface")
        sides = {k["A"], k["B"]}
        if sides == {"control", "plain"}:
            name, treatment, other = "Product", "plain", "Product proxy"
        elif sides == {"plain", "adapted"}:
            name, treatment, other = "Feedback", "adapted", "Baseline CU"
        else:
            raise ValueError("Invalid comparison arms")
        arm = "A" if k["A"] == treatment else "B"
        surface = p["surface"].title()
        winner = (
            "prototype"
            if choice == arm
            else "baseline"
            if choice in ("A", "B")
            else choice
        )
        totals.setdefault((surface, name), Counter())[winner] += 1
        notes = []
        for where, reason in issues[pid]:
            if where not in ("A", "B", "both") or not reason.strip():
                raise ValueError("Invalid issue")
            source = (
                "Both" if where == "both" else "Prototype" if where == arm else other
            )
            notes.append(f"**{source}** {reason}")
            if where in (arm, "both"):
                concerns.append(f"- {pid} · {reason}")
        detail = " ".join(notes).replace("|", r"\|").replace("\n", " ") or "None"
        lines.append(f"| {pid} | {surface} | {name} | {arm} | {choice} | {detail} |")
    lines.extend(["", "## Tally", ""])
    for (surface, name), c in sorted(totals.items()):
        lines.append(
            f"- {surface} · {name} · {c['prototype']}/{sum(c.values())} prototype, {c['baseline']} baseline, {c['tie']} tied, {c['neither']} neither."
        )
    return "\n".join(
        lines
        + [
            "",
            "One reviewer. Each group has fewer than 20 pairs, too few for a release decision.",
            "",
            "## Prototype concerns including shared ones",
            "",
            *concerns,
            "",
        ]
    )


if __name__ == "__main__":
    if len(sys.argv) != 5:
        raise SystemExit("Supply packet, private mapping, ballot and issue annotations")
    print(report(*(json.loads(Path(p).read_text()) for p in sys.argv[1:])), end="")
