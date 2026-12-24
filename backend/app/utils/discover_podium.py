"""Discover rank siblings. One #1 fallback per unambiguous incomplete family."""

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime

from app.utils.discover_comparison_inputs import (
    Record,
    identifier,
    instant,
    key,
    live,
    markets,
    probability,
    text,
)

_RANK = re.compile(r"(?<!\w)(?:#\s*([123])|(1st|2nd|3rd)|(first|second|third))\b")
_LIST = re.compile(
    r"\b(?:spotify|billboard|netflix|chart|leaderboard|standings|seed|division|"
    r"conference|box office|opening weekend|ai (?:lab|company|model)|top 10)\b"
)
# Exact superlative families. Keep the entire suffix, including any qualifiers.
_BEST = re.compile(
    r"^(?:(second|third)-)?best ((?:chinese )?ai (?:company|lab|model) .+)$"
)
# On the agent leaderboard the venue phrases the first-place contract
# as a question and the other two as lab rankings.
_AGENT = re.compile(
    r"(?:which company has the best ai agent|(second|third)-best ai agent lab) "
    r"end of ((?:january|february|march|april|may|june|july|august|september|october|november|december)(?: 20[0-9]{2})?)\?"
)
_BIG = re.compile(
    r"^(which movie has )?(?:(2nd|3rd) )?(biggest opening weekend in .+|largest company end of .+)$"
)
_OTHER = {
    "",
    "other",
    "others",
    "the field",
    "field",
    "any other",
    "yes",
    "no",
    "none of the above",
    "someone else",
    "anyone else",
    "none",
}


def _slot(name: object) -> tuple[str, int] | None:
    """Mask only the finish position. 'Top 3' and 'at least' are not positions."""
    name = key(name)
    if "{rank}" in name or re.search(
        r"\b(?:first|second|third|[123](?:st|nd|rd)) (?:week|month|day|quarter|round|season|album)\b",
        name,
    ):
        return None
    if re.search(
        r"\b(?:or|at least|at most|above|below|higher|lower|better|worse|top [123]\b|reach|ever|by)\b",
        name,
    ):
        return None
    if agent := _AGENT.fullmatch(name):
        return (
            "ai agent end of " + agent[2],
            {None: 1, "second": 2, "third": 3}[agent[1]],
        )
    best = _BEST.fullmatch(name)
    if best:
        return "best " + best[2], {None: 1, "second": 2, "third": 3}[best[1]]
    big = _BIG.fullmatch(name)
    if big:
        return (big[1] or "") + big[3], int((big[2] or "1")[0])
    hits = list(_RANK.finditer(name))
    if len(hits) != 1 or not _LIST.search(name):
        return None
    hit = hits[0]
    # The differing token must occupy a ranking slot. A shared end date
    # alone does not turn week numbers or dates into finishing positions.
    left = name[: hit.start()].rstrip(" ·:-")
    suffix = name[hit.end() :].lstrip()
    if re.match(r"[+−/]|[-–—]\s*#?\s*\d|(?:to|through|and)\b", suffix):
        return None
    right = suffix.lstrip(" ·:-")
    # 'Ranked' after a number cannot overrule a calendar noun before it.
    finish = re.search(r"\b(?:finish(?:es)?|place|position|rank(?:ed)?)$", left)
    if (
        left
        and not finish
        and not re.search(
            r"\b(?:chart|leaderboard|standings|top 10|hot 100|box office|"
            r"song|single|album|show|movie|film|team|model|lab|division|conference|afc|nfc|"
            r"spotify|netflix|billboard)(?: (?:us|uk|global))?$",
            left,
        )
    ):
        return None
    placed = re.match(r"(?:place|position|seed|ranked|finish)\b", right)
    if not (finish or placed):
        if not hit[1]:
            return None
        if right and not re.match(
            r"(?:spotify|netflix|billboard|song|single|album|show|movie|film|team|"
            r"model|lab|ai|in|on|for|this|next|at|of|end|[?])(?:\b|$)",
            right,
        ):
            return None
    rank = {"first": 1, "second": 2, "third": 3}.get(hit[3]) or int(
        (hit[1] or hit[2])[0]
    )
    return name[: hit.start()] + "{rank}" + name[hit.end() :], rank


def _contenders(field: Record, now: datetime) -> dict[str, Record]:
    result = {}
    identities = set()
    for leg in field["outcomes"]:
        label = key(leg.get("name"))
        if not live(leg, now, parent=field) or probability(leg) is None:
            continue
        identity = leg.get("entity_id")
        if label in result or (identity is not None and str(identity) in identities):
            return {}  # Ambiguous contender identity.
        if identity is not None:
            identities.add(str(identity))
        result[label] = leg
    return result


def build_podium_cards(
    rows: Iterable[Record],
    *,
    as_of: datetime,
    verified_art: Mapping[tuple[str, str, str], str] | None = None,
) -> dict:
    """Return matrices and standard ranked-card fallback IDs. Only #1 can lead.

    Keys for trusted registry references are (source, #1 market ID, outcome ID).
    No image or claimed verification from the catalog is forwarded. Each cell
    keeps the original quote. Expected rank is conditional on placing 1–3.
    Never jump over an unshowable higher #1 quote to fill the table.
    """
    families = defaultdict(lambda: defaultdict(list))
    for row, now, scope in markets(rows, as_of):
        if (
            row.get("market_type") != "field"
            or row.get("mutually_exclusive") is not True
        ):
            continue
        slot = _slot(row.get("name"))
        if slot:
            template, rank = slot
            end = instant(row["resolution_date"]).isoformat()
            families[scope, end, template][rank].append((row, _contenders(row, now)))

    cards, fallbacks = [], []
    for (scope, end, template), slots in sorted(families.items()):
        if len(slots[1]) != 1 or not (slots[1][0][1].keys() - _OTHER):
            continue
        first = identifier(slots[1][0][0])
        fallback = {"source": scope.source, "market_id": first}
        if any(len(slots[i]) != 1 for i in (2, 3)):
            fallbacks.append(fallback)
            continue
        fields, pools = zip(*(slots[i][0] for i in (1, 2, 3)), strict=True)
        # Start with the full priced, open first-place field, before joining.
        # A missing sibling, identity conflict or impossible row must not
        # silently promote a lower quote. Never rescale a subset of a field.
        unmatched = dict(pools[0])
        contenders = []
        shared = pools[0].keys() & pools[1].keys() & pools[2].keys()
        if template.startswith("ai agent end of ") and (
            scope.source != "polymarket"
            or scope.category != "tech"
            or any(len(field["outcomes"]) != len(shared) for field in fields)
        ):
            fallbacks.append(fallback)
            continue
        for label in shared - _OTHER:
            legs = [pool[label] for pool in pools]
            # A visible name alone cannot override conflicting artist or entity evidence.
            if any(
                any(k in leg for leg in legs)
                and (
                    not legs[0].get(k)
                    or any(leg.get(k) != legs[0][k] for leg in legs[1:])
                )
                for k in ("entity_id", "artist")
            ):
                continue
            quotes = [probability(leg) for leg in legs]
            mass = sum(quotes)
            if mass <= 0 or mass > 1 + 1e-12:
                continue
            del unmatched[label]
            ids = [identifier(leg) for leg in legs]
            expected = sum(i * p for i, p in enumerate(quotes, 1)) / mass
            contenders.append(
                {
                    "name": text(legs[0]["name"]),
                    "probabilities": quotes,
                    "expected_rank_given_podium": expected,
                    "outcome_ids": ids,
                    "art_key": (verified_art or {}).get((scope.source, first, ids[0])),
                }
            )
        if unmatched and contenders:
            cutoff = max(probability(leg) for leg in unmatched.values())
            # A tie at the last seat may be filled by a complete row. A
            # missing co-favorite, however, cannot be broken on expected rank.
            contenders = [r for r in contenders if r["probabilities"][0] >= cutoff]
            if not any(r["probabilities"][0] > cutoff for r in contenders):
                contenders = []
        if len(contenders) < 4:
            fallbacks.append(fallback)
            continue
        contenders.sort(
            key=lambda r: (
                -r["probabilities"][0],
                r["expected_rank_given_podium"],
                key(r["name"]),
            )
        )
        cards.append(
            {
                "kind": "podium",
                **scope._asdict(),
                "list": template,
                "resolution_date": end,
                "market_ids": [identifier(f) for f in fields],
                "columns": [1, 2, 3],
                # The six rows are chosen by #1 chance. A higher #2 or #3
                # quote can belong to another contender, even one with no
                # first-place contract. Include "Other" in the comparison.
                "field_highs": [
                    max(probability(leg) for leg in pool.values()) for pool in pools
                ],
                "rows": contenders[:6],
            }
        )
    return {"cards": cards, "ranked_fallbacks": fallbacks}
