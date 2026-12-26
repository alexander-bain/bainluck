"""Is this the same player? — the one comparator, shared by everything that asks.

Lifted verbatim out of ``tournament_slate`` (lane1/057 STEP 0), which is where
these grew and where they were still private.  Nothing about them is about
building a slate: they answer "are these two display names the same person" and
"does our pairing name the same two people the authority does", and the tennis
ESPN **anchor** needs exactly those two answers before it may stamp an
``espn_id`` on an event.

Two callers, one rule.  The alternative — a second name comparator inside the
anchor — is how the slate would come to withhold a fixture the anchor had just
linked, disagreeing about a person while both cited "the authority".

``tournament_slate`` keeps its private aliases and its behaviour is unchanged;
the sweep that justified ``SUBSTANTIAL_TOKEN_CHARS`` (378 registered players,
one false pair) is recorded on that constant below and still holds.
"""

from __future__ import annotations

import unicodedata
from typing import Any


def name_tokens(name: Any) -> frozenset[str]:
    """A display name as its set of alphanumeric tokens, accent-folded."""
    if not isinstance(name, str):
        return frozenset()
    folded = unicodedata.normalize("NFD", name).lower()
    cleaned = "".join(ch if ch.isalnum() else " " for ch in folded)
    return frozenset(token for token in cleaned.split() if token)


#: Shortest token that may serve as the shared anchor between two names. Three
#: characters excludes the initials that make the prefix rule a wildcard; the
#: two-letter surnames it also excludes are readmitted by `LONE_SURNAME_CHARS`.
SUBSTANTIAL_TOKEN_CHARS = 3

#: Shortest token that may anchor two names when it is the WHOLE of one of them
#: and appears verbatim in the other — a two-letter surname given alone (#2774).
LONE_SURNAME_CHARS = 2


def token_covered(token: str, others: frozenset[str] | set[str]) -> bool:
    """Is ``token`` the same name-part as something in ``others``?

    Prefix either way, so an initial matches the name it abbreviates:
    ``j`` covers ``jj``, and ``J.J. Wolf`` is ``JJ Wolf``.
    """
    return any(
        token == other or token.startswith(other) or other.startswith(token)
        for other in others
    )


def names_agree(a: Any, b: Any) -> bool:
    """Are these two display names the same person?

    Token SETS, where one side's tokens must all be covered by the other's.
    Deliberately looser than ``espn_tennis.normalize_name``, which concatenates
    and would therefore call ``Bu Yunchaokete`` and ``Yunchaokete Bu`` two
    different people — ESPN and the register genuinely disagree on the leading
    token for several names, and **a false disagreement here DELETES A REAL
    MATCH from the card**, which is a worse defect than the one this exists to
    catch.  One-way coverage handles the other two benign cases: a middle name
    one side drops (``Juan Manuel Cerundolo`` / ``Juan Cerundolo``) and an
    initialism (``J.J. Wolf`` / ``JJ Wolf``).

    It stays strict where it has to be.  Two players who share a surname do not
    agree — ``Francisco Cerundolo`` and ``Juan Manuel Cerundolo`` are both in
    this draw and neither given name covers the other.

    An empty name agrees with anything: it is an absent read, not a claim.
    """
    tokens_a, tokens_b = name_tokens(a), name_tokens(b)
    if not tokens_a or not tokens_b:
        return True

    covered = all(token_covered(t, tokens_b) for t in tokens_a) or all(
        token_covered(t, tokens_a) for t in tokens_b
    )
    if not covered:
        return False

    # AND ONE SUBSTANTIAL TOKEN IN COMMON — the surname anchor.
    #
    # Coverage alone is not enough, because a ONE-LETTER TOKEN IS A WILDCARD
    # under the prefix rule: it covers every token beginning with that letter.
    # Swept over all 378 registered players, that made exactly one pair of
    # genuinely different people agree — `Christopher O'Connell` and
    # `Oleksandra Oliynykova`, where the `o` of `O'Connell` covers both
    # `Oleksandra` and `Oliynykova`.  (The sweep's only other two hits are one
    # person listed twice under both word orders, `Shang Juncheng` and `Wang
    # Xiyu` — the case the tolerance exists for.)
    #
    # A false AGREEMENT only fails us silent, so it was the safe direction to be
    # wrong in, but it is still a hole.  Requiring one shared token of real
    # length closes it and costs none of the benign cases: every one of them
    # shares a full surname.
    #
    # EXCEPT A TWO-LETTER SURNAME STANDING ALONE (#2774). Kalshi names a player
    # by surname only, and `Wu`, `Ma`, `Li`, `Bu`, `Ye` are whole surnames that
    # can never reach three characters — so `Wu` never agreed with ESPN's `Ru
    # Xi Wu`, every such row refused `no-candidate`, and the Asia swing kept a
    # suspended second card for Okamura v Wu, Dart v Ma, Cerundolo v Bu. The
    # exception is EXACT equality, and only when that token is the whole of one
    # name: the prefix rule would let `ma` cover `martin`, and a shared `de`
    # inside two longer names is not a surname at all.
    for lone, other in ((tokens_a, tokens_b), (tokens_b, tokens_a)):
        if len(lone) == 1:
            (token,) = lone
            if len(token) >= LONE_SURNAME_CHARS and token.isalpha() and token in other:
                return True
    return any(
        len(token) >= SUBSTANTIAL_TOKEN_CHARS
        and any(
            len(other) >= SUBSTANTIAL_TOKEN_CHARS and token_covered(token, {other})
            for other in tokens_b
        )
        for token in tokens_a
    )


def names_identify(a: Any, b: Any) -> bool:
    """Do these two names identify ONE person? Stricter than :func:`names_agree`.

    ``names_agree`` answers "does the authority contradict this fixture", and a false
    disagreement there deletes a real match, so it lets any name-part stand for a
    longer one that starts the same way. That is the wrong tolerance for saying who
    someone is: ``Marsh`` is not ``Marshall``, and after a withdrawal the two can be
    on the same line of the same draw (#11556 review).

    Here a name-part must be the same WHOLE word on both sides. The one abbreviation
    allowed is a single letter, an initial: ``J.J. Wolf`` is ``JJ Wolf`` and ``T. Vale``
    is ``Tobin Vale``. Each part answers to a part of its own, so an initial is the
    initial of some OTHER part than the surname beside it: ``M. Marsh`` is not
    ``Alex Marsh``. As in ``names_agree``, one side may leave parts out (a middle
    name, or everything but the surname), the order of the parts is free, and the two
    must share one whole part of real length, or a two-letter surname given alone.

    A given name shortened on one side (``Alex`` for ``Alexander``) does not identify.
    Neither does an absent name: silence agrees with anything and identifies nobody.
    """
    tokens_a, tokens_b = name_tokens(a), name_tokens(b)
    if not tokens_a or not tokens_b:
        return False

    def same_part(token: str, other: str) -> bool:
        if token == other:
            return True
        short, long = sorted((token, other), key=len)
        return len(short) == 1 and long.startswith(short)

    def all_found(parts: frozenset[str], among: frozenset[str]) -> bool:
        """Every part has a part of its own on the other side: none is used twice.

        Or ``M. Marsh`` would be ``Alex Marsh``, the ``M`` and the ``Marsh`` both
        finding the one surname.
        """
        ordered = sorted(parts, key=lambda part: (-len(part), part))

        def place(at: int, free: frozenset[str]) -> bool:
            if at == len(ordered):
                return True
            return any(
                same_part(ordered[at], other) and place(at + 1, free - {other})
                for other in free
            )

        return place(0, among)

    if not (all_found(tokens_a, tokens_b) or all_found(tokens_b, tokens_a)):
        return False
    shared = tokens_a & tokens_b
    if any(len(token) >= SUBSTANTIAL_TOKEN_CHARS for token in shared):
        return True
    return any(
        len(lone) == 1
        and len(next(iter(lone))) >= LONE_SURNAME_CHARS
        and next(iter(lone)).isalpha()
        and lone <= other
        for lone, other in ((tokens_a, tokens_b), (tokens_b, tokens_a))
    )


def shares_substantial_token(a: Any, b: Any) -> bool:
    """Do these two names share one whole name-part of real length?

    EXACT token equality, not the prefix rule :func:`token_covered` uses — this
    is the weaker half of a two-name pairing test (see
    ``espn_tennis_anchor.pairing_anchors``) and the prefix tolerance that is
    safe when BOTH names must agree becomes a wildcard when only one does.

    ``Caty McNally`` and ``Catherine McNally`` share ``mcnally``; ``Marin
    Cilic`` and ``Andrey Rublev`` share nothing.
    """
    tokens_a, tokens_b = name_tokens(a), name_tokens(b)
    return any(
        len(token) >= SUBSTANTIAL_TOKEN_CHARS and token in tokens_b
        for token in tokens_a
    )


def pairing_agrees(ours: Any, theirs: Any) -> bool:
    """Does our pairing name the same two people the authority does?

    ``theirs`` is ESPN's competitor list for the competition this fixture is
    anchored to.  Anything that is not a pair of names on EITHER side returns
    ``True`` — silence and half-reads are facts about the read, never about the
    match, which is the same posture ``order_of_play_complete`` is held to
    (CERT-532/548, gotcha #53).  Only a full, unambiguous contradiction counts.

    Matched without regard to side order, because ESPN's competitor order is
    ingest order and the register's is the matchup key's.

    **Not a matcher.**  Its permissive reading of silence is right for "does the
    authority contradict this fixture" and wrong for "which competition is
    this" — a matcher built on it would anchor an event to the first
    competition with a missing name.  The anchor uses
    :func:`espn_tennis_anchor.pairing_matches`, which demands two real names on
    both sides.
    """
    if not isinstance(ours, list) or not isinstance(theirs, list):
        return True
    if len(ours) != 2 or len(theirs) != 2:
        return True
    straight = names_agree(ours[0], theirs[0]) and names_agree(ours[1], theirs[1])
    crossed = names_agree(ours[0], theirs[1]) and names_agree(ours[1], theirs[0])
    return straight or crossed


def orient_sides(
    ours: list[str], sides: list[dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Which ESPN side is OUR home, and which is our away? — or ``None``.

    Returns ``(home_side, away_side)``.  ESPN publishes its own ``homeAway`` on
    every competitor and it is deliberately NOT read: ours comes from the Odds
    API and the two orderings are independent, so trusting ESPN's would silently
    reverse a score on every fixture the two happen to disagree about.

    THE TEST IS WHICH ORIENTATION FITS BETTER, NOT WHETHER BOTH NAMES MATCH.
    Both matching is the ordinary case (112 of the 123 already-scored US Open
    rows), but a real class resolves on ONE name and must not be thrown away:
    ``Aleksandr``/``Alexander`` Shevchenko and ``Caty``/``Catherine`` McNally
    defeat :func:`player_names.names_agree` outright, while their opponents
    agree cleanly.  With two sides and one of them taken, the other is forced —
    the same elimination that makes ``pairing_anchors`` (pass 3) sound, and it
    is sound here for the same reason: the ANCHOR has already established that
    this competition is this match.

    ``None`` when the two orientations fit equally well — including the case
    where nothing matches at all.  A tie is not a coin to flip: a reversed score
    is worse than no score, because a blank is visibly missing and a reversed
    one is confidently wrong.
    """
    if len(ours) != 2 or len(sides) != 2 or not all(ours):
        return None
    straight = sum(
        1 for i in (0, 1) if names_agree(ours[i], sides[i].get("name") or "")
    )
    crossed = sum(
        1 for i in (0, 1) if names_agree(ours[i], sides[1 - i].get("name") or "")
    )
    if straight > crossed:
        return sides[0], sides[1]
    if crossed > straight:
        return sides[1], sides[0]
    return None
