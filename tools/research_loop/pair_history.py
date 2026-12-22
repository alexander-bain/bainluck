"""Resolve Fun pairings for research exclusions, never product approvals."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from functools import cached_property
from pathlib import Path

from .schema import sha256_text
from .split_guard import excluded_stories

SLATE = "label-fun-pairs-v1"
PREFIX = "label-fun-pairs"
MANIFEST = (
    Path(__file__).resolve().parents[2] / "backend/data/labeling/fun_markets_832.json"
)


class PairHistory:
    def __init__(self, conn):
        self.conn = conn

    @cached_property
    def roster(self):
        # Match fun_label_batch.fun_item_key without importing the app or loading labels.
        result = {}
        for _, x, y in json.loads(MANIFEST.read_text())["pairs"]:
            if (
                not all(
                    isinstance(side, list)
                    and len(side) == 2
                    and all(isinstance(v, str) and v.strip() for v in side)
                    and ":" not in side[0]
                    for side in (x, y)
                )
                or x == y
            ):
                raise ValueError("invalid Fun pair roster")
            sides = sorted((x, y))
            key = "fun-" + sha256_text(json.dumps(sides, separators=(",", ":")))
            result[key] = tuple(f"fun:{venue}:{external}" for venue, external in sides)
        return result

    def keys(self, slate, item):
        if slate != SLATE or not isinstance(item, str):
            raise ValueError("unknown Fun pair identity")
        direct = re.fullmatch(r"(?:fun|pair):([0-9]+):([0-9]+)", item)
        if direct:
            low, high = sorted(map(int, direct.groups()))
            if low > 0 and low != high:
                return (f"market:{low}", f"market:{high}")
        elif item in self.roster:
            return self.roster[item]
        raise ValueError("unknown Fun pair identity")

    @cached_property
    def index(self):
        refs = defaultdict(list)
        for venue, external, mid, atom, story in self.conn.execute(
            """SELECT source,external_id,market_id,atom_id,story_cluster_id
               FROM market_atoms WHERE atom_kind IN ('binary_market','field_market')"""
        ):
            venue_ref = f"fun:{venue}:{external}" if venue and external else None
            for ref in (venue_ref, f"market:{mid}"):
                if ref:
                    refs[ref].append((mid, atom, story, venue_ref))
        return refs

    @cached_property
    def held(self):
        return excluded_stories(self.conn)

    def members(self, refs, item):
        # Store structural exposure for both references even on a withheld answer.
        if sha256_text(item)[0] in "0123":
            return None
        lookup = [self.index.get(r, ()) for r in refs]
        if any(len(v) != 1 for v in lookup):
            return None
        result = [matches[0] for matches in lookup]
        if any(
            type(mid) is not int
            or mid <= 0
            or not atom
            or not story
            or story in self.held
            or not venue_ref
            or len(self.index[venue_ref]) != 1
            or len(self.index[f"market:{mid}"]) != 1
            for mid, atom, story, venue_ref in result
        ):
            return None
        if result[0][0] == result[1][0] or result[0][1] == result[1][1]:
            return None
        return sorted(member[:3] for member in result)
