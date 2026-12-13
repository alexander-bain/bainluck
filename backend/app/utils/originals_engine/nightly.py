"""Offline entrypoint for the nightly server job. No external reads or publication."""

from __future__ import annotations
from collections import Counter
from datetime import date
from pathlib import Path
from hashlib import sha256
from tempfile import TemporaryDirectory
import argparse
import json
import os
import re

from .originals import Engine, PT, digest, instant
from .originals_identity import Registry
from .originals_shelves import learn, shelves
from .source_checks import screen

_HISTORY_KEY = re.compile(r"(?:[me]|q:Q)[1-9][0-9]*|[a-f0-9]{22}|prompt:[a-f0-9]{64}")


def _blind_history(embargo: dict | None, reviewed: list[str], links: dict) -> dict:
    """A blind panel also excludes previous private draws and review assignments.

    Only prior draws are withheld from the other shelves. Keep all original
    keys and add newly known subjects of the historical records themselves.
    Never walk from a subject to every opponent and then to their opponents.
    """
    if embargo is None or not isinstance(reviewed, list):
        raise ValueError("blind rehearsal requires exposure and review histories")

    def expand(items: list[str]) -> set[str]:
        if any(type(k) is not str or not _HISTORY_KEY.fullmatch(k) for k in items):
            raise ValueError("bad blind history key")
        keys = set(items)
        for ref in items:
            if ref in links:
                doc = links[ref]
                if doc["subject"]:
                    keys.add("q:" + doc["subject"]["qid"])
                keys.update("q:" + x["qid"] for x in doc["options"].values())
        return keys

    private = expand(embargo["game"])
    blocked = private | expand(embargo["seen"]) | expand(reviewed)
    return {"game": sorted(private), "seen": sorted(blocked)}


def nightly(
    snapshot: dict,
    registry: Registry,
    votes: dict,
    start: date,
    reserved: set[int],
    previous: dict | None = None,
    embargo: dict | None = None,
    checks: dict | None = None,
    reviewed: list[str] | None = None,
) -> dict:
    at = instant(snapshot["as_of"])
    if not at:
        raise ValueError("missing snapshot time")
    prior = {}
    if previous:
        earlier = instant(previous["as_of"])
        if not earlier or earlier >= at:
            raise ValueError("night order")
        prior = {
            r["ref"]: dict(r, captured_at=previous["as_of"]) for r in previous["rows"]
        }
        if len(prior) != len(previous["rows"]):
            raise ValueError("duplicate prior reference")
    rows = snapshot["rows"]
    if not rows:
        raise ValueError("empty snapshot")
    for r in rows:
        if (
            type(r["id"]) is not int
            or r["id"] <= 0
            or r["type"] not in {"event", "market"}
            or r["ref"] != {"event": "e", "market": "m"}[r["type"]] + str(r["id"])
        ):
            raise ValueError("bad catalog identity")
    links = {row["ref"]: registry.identify(row) for row in rows}
    # Input labels and numbers never appear in the job summary.
    engine = Engine(at)
    pool, audit = screen(engine.generate(rows, links, prior), at, checks)
    if not pool:
        raise ValueError("no supported originals")
    if any(date.fromisoformat(day) >= at.astimezone(PT).date() for day in votes):
        raise ValueError("unfinished or future voting day")
    feedback = learn(votes)
    # Block aliases belonging to the reserved record itself. A comparison
    # does not turn an unrelated opponent or another game into its alias.
    protected = set()
    for ref, doc in links.items():
        if doc["id"] in reserved:
            protected.add(ref)
            if doc["subject"]:
                protected.add("q:" + doc["subject"]["qid"])
            protected.update("q:" + x["qid"] for x in doc["options"].values())
    if embargo is not None:
        if (
            not isinstance(embargo, dict)
            or set(embargo) != {"seen", "game"}
            or not all(
                isinstance(items, list) and all(type(k) is str and k for k in items)
                for items in embargo.values()
            )
        ):
            raise ValueError("invalid earlier exposure index")
    if reviewed is not None:
        embargo = _blind_history(embargo, reviewed, links)
    trays = shelves(pool, feedback, start, reserved, embargo, protected)
    neutral = (
        shelves(pool, {}, start, reserved, embargo, protected)
        if any(k["points"] for k in feedback.values())
        else trays
    )
    changed = {key: trays[key] != neutral[key] for key in trays}
    days = {
        k: {name: len(cards) for name, cards in day.items()}
        for k, day in trays["game"].items()
    }
    result = {
        "source": digest(snapshot),
        "as_of": snapshot["as_of"],
        "records": len(rows),
        "market_records": sum(r["type"] == "market" for r in rows),
        "reasons": dict(Counter(v["reason"] for v in links.values())),
        "options": sum(len(v["options"]) for v in links.values()),
        "withheld": dict(engine.held),
        "originals": len(pool),
        "source_review": audit,
        "with_sourced_properties": sum(bool(r["facts"]) for r in pool),
        "kinds": dict(Counter(r["kind"] for r in pool)),
        "collections": len(trays["collections"]),
        "search": len(trays["search"]),
        "days": days,
        "ratings": feedback,
        "changed_by_votes": changed,
        "independent_review": "pending",
        "publish": False,
    }
    if reviewed is not None:
        result["blind_history"] = digest(embargo)
    return {"receipt": result, "links": links, "pool": pool, **trays}


def write_batch(path: Path, bundle: dict) -> None:
    """Never replace a frozen run, even if this invocation fails partway."""
    if path.exists():
        raise FileExistsError(path)
    with TemporaryDirectory(dir=path.parent) as temp:
        tempdir = Path(temp)
        work = tempdir / "night"
        work.mkdir(mode=0o700)
        hashes = {}
        for k, values in bundle.items():
            if k not in {
                "receipt",
                "links",
                "pool",
                "game",
                "preview",
                "collections",
                "search",
            }:
                raise ValueError("unexpected section")
            payload = json.dumps(
                values,
                sort_keys=True,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            ).encode()
            dest = work / (k + ".json")
            dest.write_bytes(payload)
            hashes[dest.name] = sha256(payload).hexdigest()
        (work / "manifest.json").write_text(json.dumps(hashes, sort_keys=True))
        work.rename(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("catalog", "registry", "ratings", "reserved", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--embargo", type=Path)
    parser.add_argument(
        "--checks", type=Path, help="Private source checks for this batch"
    )
    parser.add_argument(
        "--reviewed",
        type=Path,
        help="Blind rehearsal only. Supply a JSON list of prior review exposure_keys, including both sides, sources and known aliases. Requires --embargo.",
    )
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    os.umask(0o077)

    def read(path: Path) -> dict:
        return json.loads(path.read_bytes())

    reviewed = None
    if args.reviewed is not None:
        reviewed = json.loads(args.reviewed.read_bytes())
        if not isinstance(reviewed, list):
            parser.error("review history must be an explicit list")
    seed = read(args.registry)
    book = Registry(seed["entities"], seed["links"])
    result = nightly(
        read(args.catalog),
        book,
        read(args.ratings),
        args.start,
        set(read(args.reserved)),
        read(args.previous) if args.previous else None,
        read(args.embargo) if args.embargo else None,
        read(args.checks) if args.checks else None,
        reviewed=reviewed,
    )
    write_batch(args.output, result)
    print(
        json.dumps(
            {
                k: result["receipt"][k]
                for k in ("records", "originals", "collections", "search", "publish")
            }
        )
    )


if __name__ == "__main__":
    main()
