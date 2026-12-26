"""Owner web comparisons (#14083, 852 B). No model calls or product votes.

The website opts into the daily batch by adding fun_compare=1 to the usual
cu_inbox=1 list request. The normal batch detail and answer URLs work as is.
Each item uses compare_pair with layout fun_choice, card_a and card_b labelled
Left and Right. The opaque item key binds both prompts, their order and the day.
The comparison kind is market or presentation. Only the former is a preference
between markets. Keep presentation judgments and repeat checks separate.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import math
import re
from typing import Any, Iterable, Sequence

from app.utils.fun_presentations import lineups
from app.utils.daily_label_set import is_placeholder_card_text
from app.utils.fun_label_batch import FUN_SINGLES, fun_reserved
from app.utils.unified_labeling import _compare_card, _reader_card_side

BATCH = "label-fun-choice-v1"
SURFACE = "label_fun_choice"
QUESTION = "Which would you be more excited to guess?"
# One lossless mapping in a dedicated surface. No preference is a Great grade.
ENCODE = {
    "left": "shareable",
    "right": "interesting",
    "both": "neither",
    "neither": "dull",
}
DECODE = {value: key for key, value in ENCODE.items()}
SWAP = {"left": "right", "right": "left", "both": "both", "neither": "neither"}
CHOICES = [
    {"value": key, "label": label, "hint": ""}
    for key, label in zip(
        ENCODE, ("Left", "Right", "Both are good", "Neither"), strict=True
    )
]
# Historical display labels retained solely so item_key digests stay stable
# across the wording update (preserving in-progress same-day deals and offline
# presentation replay receipts without changing saved grades).
_KEY_CHOICES = [
    {"value": key, "label": label, "hint": ""}
    for key, label in zip(
        ENCODE, ("Left", "Right", "Both are great", "Neither"), strict=True
    )
]
COUNT = 50
REPEATS = 5
PRESENTATIONS = 10
SIMILAR = 20
_STOP = set(
    "will what when who where which how why more than less next during before after this that with from over under have there the and for can about year month win reach".split()
)
_CHANCE = re.compile(r"%|\b(?:percent|odds|probabilit(?:y|ies))\b", re.IGNORECASE)


def practice_key(key: str) -> bool:
    return (
        isinstance(key, str)
        and len(key) <= 120
        and bool(re.fullmatch(r"fun:[a-z0-9_-]{1,50}:[a-zA-Z0-9_.:-]{1,200}", key))
        and not fun_reserved(FUN_SINGLES, key)
    )


def _hash(*values: Any) -> str:
    return hashlib.sha256(
        json.dumps(values, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@dataclass(frozen=True)
class Market:
    key: str
    title: str
    topic: str
    grade: str

    def proposition(self) -> bool:
        # A field or an open-ended question has no single chance to compare.
        return bool(
            re.match(
                r"^(?:will|can|does|do|is|are|has|have|did|would)\s",
                self.title.strip(),
                re.I,
            )
        ) and not re.search(r"\b(?:or|versus|vs)\b|[?].+\S", self.title.strip(), re.I)

    def usable(self) -> bool:
        return (
            practice_key(self.key)
            and not is_placeholder_card_text(self.title)
            and not _CHANCE.search(self.title)
        )


@dataclass(frozen=True)
class Side:
    prompt: str
    markets: tuple[Market, ...]

    def card(self, label: str) -> dict[str, Any]:
        title = "\n".join([self.prompt, *(m.title for m in self.markets)]).strip()
        side = _reader_card_side(
            label=label,
            category="",
            eyebrow_date="",
            title=title,
            layout="bare",
            preview_rows=[],
        )
        side["prompt"] = self.prompt
        side["titles"] = [m.title for m in self.markets]
        return side

    def keys(self) -> list[str]:
        return [m.key for m in self.markets]


@dataclass(frozen=True)
class Choice:
    kind: str
    left: Side
    right: Side
    repeat_of: str | None = None

    def item(self, day: str, position: int) -> dict[str, Any]:
        row = _compare_card(
            item_key="",
            prompt=QUESTION,
            card_a=self.left.card("Left"),
            card_b=self.right.card("Right"),
            what_to_check=[],
            position=position,
        )
        row["card"].update(layout="fun_choice", comparison_kind=self.kind)
        row["item_key"] = "choice-" + _hash(day, self.evidence(), row, _KEY_CHOICES)
        return row

    def evidence(self) -> dict[str, Any]:
        # Never expose item identities, previous votes or repeat markers in the deck.
        return {
            "kind": self.kind,
            "left_keys": self.left.keys(),
            "right_keys": self.right.keys(),
            "repeat_of": self.repeat_of,
        }

    def swap(self, original_key: str) -> Choice:
        return Choice(self.kind, self.right, self.left, original_key)


def spec(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "batch_id": BATCH,
        "surface": SURFACE,
        "question_kind": "compare_pair",
        "title": "Which would you guess?",
        "short_label": "Which would you guess?",
        "used_for": "Your picks help choose what you see in this inbox.",
        "intro": QUESTION,
        "instructions": [
            "Pick the one you would rather play. You can also choose both or neither."
        ],
        "choices": CHOICES,
        "examples": [],
        "custom_mixer": "sequential",
        "allow_market_repeats": True,
        "skip_category_filter": True,
        "real_items": items,
        "planted_items": [],
        "known_clean_items": [],
    }


def _choice(day: str, a: Market, b: Market, *, presentation: bool) -> Choice:
    kind = "presentation" if presentation else "market"
    left = Side("How likely is this?" if presentation else "", (a,))
    right = Side("Which is more likely?", (a, b)) if presentation else Side("", (b,))
    if int(_hash(day, kind, a.key, b.key)[0], 16) % 2:
        left, right = right, left
    return Choice(kind, left, right)


def _near_matches(markets: Sequence[Market]) -> Iterable[tuple[str, str]]:
    """Rank Great vs Keep by rare shared words. Do not match on a year alone."""
    words = {
        m.key: set(re.findall(r"[^\W\d_]{3,}", m.title.casefold())) - _STOP
        for m in markets
    }
    counts = Counter(w for ws in words.values() for w in ws)
    weight = {w: math.log((len(words) + 1) / (n + 1)) for w, n in counts.items()}
    by_word: dict[str, list[str]] = {}
    for m in markets:
        if m.grade == "keep":
            for word in words[m.key]:
                if weight[word] > 0:
                    by_word.setdefault(word, []).append(m.key)
    matches = []
    for market in markets:
        if market.grade != "great":
            continue
        a = market.key
        for b in {k for w in words[a] for k in by_word.get(w, [])}:
            shared = math.fsum(weight[w] for w in words[a] & words[b])
            total = math.fsum(weight[w] for w in words[a] | words[b])
            if total and shared:
                matches.append((-shared / total, a, b))
    for _, a, b in sorted(matches):
        yield a, b


def deck(
    day: str,
    candidates: Sequence[Market],
    used: set[tuple[str, str, str]],
    uncertain: Sequence[tuple[str, str]],
    previous_sets: set[tuple[str, ...]] | None = None,
    *,
    include_groups: bool = True,
    legacy: bool = False,
) -> list[Choice]:
    """Deal 45 new choices and five distant swaps. Keep a stable deal all day.

    A topic switch needs two known topics. If one side lacks a topic, fill
    that slot with an ordinary market comparison instead of inventing one.
    """
    by_key = {m.key: m for m in candidates if m.usable()}
    rows = sorted(by_key.values(), key=lambda m: _hash(day, m.key))
    seen = set(used)
    selected: list[Choice] = []
    groups: list[Choice] = []
    sets = lineups(day, rows, previous_sets or set(), legacy) if include_groups else []
    for members in sets[:4]:
        anchor = members[int(_hash(day, members[0].key)[:6], 16) % len(members)]
        a = Side("How likely is this?", (anchor,))
        b = Side("Which of these is most likely, each on its own terms?", members)
        if int(_hash(day, "format", anchor.key)[0], 16) % 2:
            a, b = b, a
        groups.append(Choice("presentation", a, b))
    appearances: Counter[str] = Counter()
    primary = COUNT - REPEATS
    for group in groups:
        appearances.update(set(group.left.keys() + group.right.keys()))

    def take(
        pairs: Iterable[tuple[str, str]],
        count: int,
        *,
        presentation: bool = False,
        max_uses: int = 1,
    ) -> None:
        if count <= 0:
            return
        kind = "presentation" if presentation else "market"
        for a, b in pairs:
            if a not in by_key or b not in by_key or a == b:
                continue
            market, other = by_key[a], by_key[b]
            if market.title.casefold() == other.title.casefold():
                continue
            if max(appearances[a], appearances[b]) >= max_uses:
                continue
            key = (kind, min(a, b), max(a, b))
            if key in seen:
                continue
            if presentation and (
                not market.topic
                or not other.topic
                or market.topic == other.topic
                or not market.proposition()
                or not other.proposition()
            ):
                continue
            selected.append(_choice(day, market, other, presentation=presentation))
            appearances.update((a, b))
            seen.add(key)
            count -= 1
            if not count:
                return

    def all_pairs() -> Iterable[tuple[str, str]]:
        # Adjacent pairs in a day-shuffled ring, then successively wider gaps.
        for offset in range(1, len(rows) // 2 + 1):
            for i, row in enumerate(rows):
                yield row.key, rows[(i + offset) % len(rows)].key

    take(_near_matches(rows), SIMILAR)
    take(uncertain, primary - PRESENTATIONS - len(selected))
    before = len(selected)
    if len({row.topic for row in rows if row.topic}) >= 2:
        take(all_pairs(), PRESENTATIONS - len(groups), presentation=True)
    presentations = groups + selected[before:]
    del selected[before:]
    slots = primary - len(presentations)
    for limit in (1, 2, primary):
        take(uncertain, slots - len(selected), max_uses=limit)
        take(all_pairs(), slots - len(selected), max_uses=limit)
        if len(selected) == slots:
            break
    # Space presentations among ordinary comparisons without exposing the mix.
    for i, pair in enumerate(presentations):
        selected.insert(min(len(selected), 3 + i * 4), pair)
    # Each repeat has the exact wording of the original and reversed sides.
    # Vary both the source and repeat positions without pairing adjacent items.
    if len(selected) >= 20:
        positions = sorted(range(13), key=lambda i: _hash(day, i))[:REPEATS]
        for i, source in enumerate(positions):
            original = selected[source]
            key = original.item(day, source + 1)["item_key"]
            selected.insert(
                25 + i * 5 + int(_hash(day, key)[0], 16) % 5, original.swap(key)
            )
    if legacy or len(selected) != COUNT:
        return selected
    return _spaced(day, rows, selected, used)


def _members(pair: Choice) -> frozenset[str]:
    return frozenset(pair.left.keys() + pair.right.keys())


def _spaced(
    day: str,
    rows: list[Market],
    proposed: list[Choice],
    used: set[tuple[str, str, str]],
) -> list[Choice]:
    """Keep a good order intact. For a small pool, hold out the markets of
    upcoming swaps and use the widest workable gap, up to twelve steps.
    """
    last: dict[str, int] = {}
    seen = set()
    for i, pair in enumerate(proposed):
        keys = _members(pair)
        if (not pair.repeat_of and keys in seen) or any(
            i - last.get(k, -12) < 12 for k in keys
        ):
            break
        seen.add(keys)
        last.update(dict.fromkeys(keys, i))
    else:
        return proposed

    # When there are fewer than 24 distinct markets, twelve-step spacing is
    # impossible even for two-market cards. Never drop an answer or tag a swap.
    for gap in range(min(12, len(rows) // 2), 1, -1):
        # A four-member group can crowd out two ordinary cards. Prefer
        # fewer groups to a repeat on the very next screen.
        for count in range(
            sum(not p.repeat_of and len(_members(p)) > 2 for p in proposed), -1, -1
        ):
            order = _schedule(day, rows, proposed, used, gap, count)
            if order:
                return order
    return proposed


def _schedule(
    day: str,
    rows: list[Market],
    proposed: list[Choice],
    used: set[tuple[str, str, str]],
    gap: int,
    group_limit: int,
) -> list[Choice]:
    # Space groups out first. Preserve the near matches and uncertain pairs
    # wherever possible, filling holes from the same day-shuffled markets.
    pending = [p for p in proposed if not p.repeat_of and len(_members(p)) == 2]
    groups = [p for p in proposed if not p.repeat_of and len(_members(p)) > 2]
    formats = sum(p.kind == "presentation" for p in pending)
    reserved = {j * 12: p for j, p in enumerate(groups[:group_limit])}
    picked: set[frozenset[str]] = set()
    result: list[Choice] = []
    recent: list[frozenset[str]] = []
    swaps = 0

    def fill(blocked: set[str], presentation: bool) -> Choice | None:
        for pair in pending:
            if (pair.kind == "presentation") != presentation:
                continue
            keys = _members(pair)
            if not blocked & keys and keys not in picked:
                pending.remove(pair)
                return pair
        available = [
            r
            for r in rows
            if r.key not in blocked
            and (not presentation or (r.topic and r.proposition()))
        ]
        kind = "presentation" if presentation else "market"
        for j, a in enumerate(available):
            for b in available[j + 1 :]:
                if (
                    (not presentation or a.topic != b.topic)
                    and a.title.casefold() != b.title.casefold()
                    and frozenset((a.key, b.key)) not in picked
                    and (kind, *sorted((a.key, b.key))) not in used
                ):
                    return _choice(day, a, b, presentation=presentation)
        return None

    for i in range(COUNT):
        blocked = set().union(*recent[-(gap - 1) :])
        if i in reserved:
            pair = reserved[i]
            if blocked & _members(pair):
                return []
        else:
            for pos, upcoming in reserved.items():
                if 0 < pos - i < gap:
                    blocked.update(_members(upcoming))
            pair = None
            if formats and (i % 4 == 3 or i >= COUNT - 2 * formats):
                pair = fill(blocked, True)
                if pair:
                    formats -= 1
            if pair is None:
                pair = fill(blocked, False)
            if pair is None:
                return []
            picked.add(_members(pair))
            if swaps < REPEATS and pair.kind == "market" and i < 13:
                start = 25 + swaps * 5
                slots = [p for p in range(start, start + 5) if p not in reserved]
                pos = slots[int(_hash(day, "swap", i)[0], 16) % len(slots)]
                reserved[pos] = pair.swap(pair.item(day, i + 1)["item_key"])
                swaps += 1
        result.append(pair)
        recent.append(_members(pair))
    return result if swaps == REPEATS else []
