"""Make a play format from a common action, retaining each member's own terms.

This is a preference ballot. It never resolves a game or claims that these are
all options. It does not infer which event will occur first from marginal chances.
"""

from __future__ import annotations
import hashlib
import re
import unicodedata
from collections import defaultdict
from typing import Sequence, Protocol, TypeVar


class Item(Protocol):
    @property
    def key(self) -> str:
        """Stable market identifier used to exclude answered groups."""

    @property
    def topic(self) -> str:
        """Catalog topic, or an empty string if unknown."""

    def proposition(self) -> bool:
        """True if one proposition could have a single chance."""

    @property
    def title(self) -> str:
        """Full proposition with its own terms and dates."""


T = TypeVar("T", bound=Item)


_ACTION = re.compile(
    r"^will (.{2,85}?) ((?:win|break|release|become|reach|join|launch|pass|appear in|be nominated for)\s+.{4,90})"
)


# A family describes the shared event. Its members may have different terms.
def family(m: Item) -> str:
    t = m.title.casefold().strip()
    if re.search(
        r"^(?:who|which|what|when|how|where)\b|\b(?:versus|or)\b|\bvs\.?\s", t
    ):
        return ""
    if m.topic in {"entertainment", "film", "movies", "culture"} and re.search(
        r"\b(?:delayed|postponed|pushed back)\b", t
    ):
        return "delays"
    if m.topic in {"entertainment", "people", "culture"} and re.search(
        r".+\s(?:and|&)\s.+\bengaged\b", t
    ):
        return "engagements"
    if re.search(r"\b(?:conjecture|hypothesis|theorem)\b", t) and re.search(
        r"\b(?:solv\w*|prov\w*|proof|resolv\w*)\b", t
    ):
        if re.search(r"\b(?:ai|artificial intelligence)\b", t) and not re.search(
            r"\b(?:without|excluding|no)\s+(?:an? )?ai\b", t
        ):
            return "ai_math"
        return "math"
    # Discover other repeated action templates across distinct subjects.
    match = _ACTION.match(t)
    if not match or not m.topic:
        return ""
    action = re.split(r"\b(?:by|before|during|after)\b", match[2], maxsplit=1)[0]
    words = re.findall(r"[a-z]{3,}", action)
    return m.topic + ":" + " ".join(words) if len(words) >= 2 else ""


def _legacy_signature(title: str) -> str:
    # Previously started days depend on this exact treatment of deadlines.
    stem = re.split(
        r"\b(?:by|before|during|after|in\s+\d{4})\b", title.lower(), maxsplit=1
    )[0]
    return " ".join(re.findall(r"[^\W\d_]+", stem))


# Unicode DerivedCoreProperties.txt, Default_Ignorable_Code_Point, plus
# BRAILLE PATTERN BLANK. Remove before composing so marks still attach.
_IGNORABLE = re.compile(
    r"[\u00ad\u034f\u061c\u115f-\u1160\u17b4-\u17b5\u180b-\u180f"
    r"\u200b-\u200f\u202a-\u202e\u2060-\u206f\u2800\u3164"
    r"\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufff8\U0001bca0-\U0001bca3"
    r"\U0001d173-\U0001d17a\U000e0000-\U000e0fff]"
)


def _visible_text(value: str) -> str:
    visible = "".join(
        ch
        for ch in _IGNORABLE.sub("", value)
        if ch.isspace() or unicodedata.category(ch) not in {"Cf", "Cc"}
    )
    return " ".join(unicodedata.normalize("NFKC", visible).casefold().split())


_RELEASE = re.compile(
    r"\b(?:release|premiere|launch|debut|opening|rollout|screening)\b"
)
_BOUNDARY = re.compile(r" (?:in|on|at|by|before|after|during|from|for) ")
# Detect the start of a quantity, without interpreting the count or
# shortening a possible title. Include estimates and indefinite amounts.
_DISTRIBUTION_COUNT = re.compile(
    r"\b(?:in|on|at|by|before|after|during|from|for|across|throughout|over|to) "
    r"(?:an? )?(?:(?:estimated|about|roughly|approximately|over|nearly) )?"
    r"(?:\d+|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|"
    r"forty|fifty|sixty|seventy|eighty|ninety|(?:dozen|hundred|thousand|million|billion)s?|"
    r"several|many|multiple|numerous|few) "
)


def _film_subject(phrase: str) -> str:
    """Use the film inside a release phrase, never the distribution terms."""
    # In "A's B release", B may be a qualifier or the film itself.
    # Without evidence to distinguish those roles, skip the entire phrase.
    action = _RELEASE.search(phrase)
    if action:
        before = phrase[: action.start()].strip()
        after = phrase[action.end() :].strip()
        if _RELEASE.search(after) or "'s " in before:
            return ""
        owner = re.fullmatch(r"(.+)'s", before)
        subject = re.match(r"^(?:(?:date|window|schedule) )?(?:of|for) (.+)$", after)
        if owner and not subject:
            phrase = owner[1]
        elif subject and not owner:
            phrase = _BOUNDARY.split(subject[1], maxsplit=1)[0]
            # With no closing boundary, a longer object can include a
            # distribution area or region count. Never shorten a title to
            # invent a subject. Decline that form and keep plain titles.
            core = phrase.removeprefix("the ")
            if len(core.split()) > 2 or re.search(
                r"\b(?:across|throughout|covering|reaching|to|worldwide|nationwide|overseas|internationally|domestically)\b",
                core,
            ):
                return ""
        elif re.fullmatch(r"(?:the )?\w+", before) and before != "the" and not after:
            phrase = before
        else:
            # Without a boundary, "Spring Bay release" may refer to a film
            # called Spring Bay or to the spring release of Bay.
            return ""
    phrase = re.sub(r"^(?:the )?(?:film |movie )?", "", phrase.replace("'s", " s"))
    return re.sub(r" (?:film|movie)$", "", phrase)


def _subject(title: str, kind: str) -> str:
    """Extract a subject, never a residual title. Decline ambiguous frames."""
    text = _visible_text(title)
    if kind == "delays":
        # Keep possessive punctuation through parsing. The S in U.S. is
        # not a possessive boundary.
        words = " ".join(re.findall(r"[^\W_]+(?:'s\b)?|&", text.replace("’", "'")))
        match = re.match(
            r"^(?:will|can|has|is) (.+?) (?:be|been|get|become|being) "
            r"(?:delayed|postponed|pushed back)\b",
            words,
        )
        if not match:
            return ""
        return _film_subject(match[1])
    words = " ".join(re.findall(r"[^\W_]+|&", text))
    if kind == "engagements":
        match = re.match(
            r"^(?:will|can|have|do) (.+?) (?:get|become|be|gotten) engaged\b",
            words,
        )
        if not match:
            return ""
        return _couple_key(match[1])
    if kind in {"math", "ai_math"}:
        # In active phrasing the object is the problem. In passive phrasing
        # the problem comes first. Keep the problem type in either case.
        match = re.match(
            r"^(?:will|can|has|is) (?:(?:(?:an?|the) )?(?:ai|artificial intelligence) (?:prove|solve|resolve|proven|solved|resolved) )?"
            r"(?:the )?(.+? (?:conjecture|theorem|hypothesis))\b",
            words,
        )
        if not match or re.search(
            r"\b(?:prove|solve|resolve|proven|solved|resolved)\b", match[1]
        ):
            return ""
        return match[1]
    match = _ACTION.match(words)
    # Treat generic numeric ladders conservatively, as the original deal did.
    return " ".join(re.findall(r"[^\W\d_]+", match[1])) if match else ""


def _couple_key(words: str) -> str:
    names = re.split(r" (?:and|&) ", words)
    return "|".join(sorted(names)) if len(set(names)) == len(names) == 2 else ""


_NON_NAME_WORDS = frozenset(
    "and or the not never still already are be get become engaged both no "
    "if when were was would might could will neither either again yet".split()
)


def _engagement_headline(title: str) -> str:
    """Two named partners and a time window. Preserve the original on the card."""
    text = " ".join(unicodedata.normalize("NFKC", _IGNORABLE.sub("", title)).split())
    match = re.fullmatch(
        r"(.+?) engaged (?:this year|(?:before|in|by(?: (?:the )?end of)?) [0-9]{4})\?",
        text,
        re.I,
    )
    if not match:
        return ""
    partners = re.split(r" (?:and|&) ", match[1], flags=re.I)
    if len(partners) != 2:
        return ""
    first, second = (name.split() for name in partners)
    # Only the first name has an explicit boundary ("and" or "&"). A third
    # word before "engaged" could modify the action even in title case.
    # Skip that headline rather than guessing where the second name ends.
    if len(first) not in (2, 3) or len(second) != 2:
        return ""
    for parts in (first, second):
        for word in parts:
            if (
                not word[0].isupper()
                or not re.fullmatch(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", word)
                or word.casefold() in _NON_NAME_WORDS
            ):
                return ""
    # Use the same punctuation, partner order and case rules as full sentences.
    return _couple_key(" ".join(re.findall(r"[^\W_]+|&", _visible_text(match[1]))))


def _clear_partner_boundary(title: str) -> bool:
    # In a sentence, a name before a lowercase verb can be distinguished
    # from a trailing lowercase modifier. In title case the boundary is
    # uncertain. Never strip a token to manufacture a name.
    text = " ".join(unicodedata.normalize("NFKC", _IGNORABLE.sub("", title)).split())
    match = re.search(
        r" (?:and|&) (\S+(?: \S+)?) (?:get|become|be|gotten) engaged\b", text
    )
    return bool(match and all(word[0].isupper() for word in match[1].split()))


def _possible_subjects(
    m: Item, kind: str, sig: str
) -> tuple[set[tuple[str, ...]], bool]:
    """Conflict only when at least one candidate has an unclear name boundary."""
    if kind == "engagements":
        # A headline can put a modifier immediately after a one-word name.
        # Test both partner orders, including against a complete sentence.
        a, b = sig.split("|")
        uncertain = not m.proposition() or not _clear_partner_boundary(m.title)
        return {(a, b.split()[0]), (b, a.split()[0])}, uncertain
    if kind == "delays":
        # The object of a release can end with a distribution modifier.
        # A count after a preposition can likewise be part of the terms.
        # Plain titles can share a first word or include a preposition.
        prefix = re.split(
            r"\b(?:delayed|postponed|pushed back)\b", _visible_text(m.title), 1
        )[0]
        return {(sig.split()[0],)}, bool(
            _RELEASE.search(prefix) or _DISTRIBUTION_COUNT.search(sig)
        )
    return set(), False


def lineups(
    day: str, rows: Sequence[T], previous: set[tuple[str, ...]], legacy: bool = False
) -> list[tuple[T, ...]]:
    pools: dict[str, dict[str, T]] = defaultdict(dict)

    def rank(k: str) -> bytes:
        return hashlib.sha256((day + "|set|" + k).encode()).digest()

    names: dict[str, list[frozenset[str]]] = defaultdict(list)
    seen: set[tuple[str, ...]] = set()
    ambiguous: set[tuple[str, ...]] = set()
    for m in sorted(rows, key=lambda x: rank(x.key)):
        f = family(m)
        if legacy:
            sig = _legacy_signature(m.title)
        elif m.proposition() and len(m.title.split()) >= 3:
            sig = _subject(m.title, f)
        elif f == "engagements":
            sig = _engagement_headline(m.title)
        else:
            continue
        if not f or not sig:
            continue
        if not legacy:
            # A short form can be the same subject. A shared word alone
            # cannot merge two different longer names. Keep the first draw.
            words = frozenset(sig.replace("|", " ").split())
            if any(words <= old or old <= words for old in names[f]):
                continue
            keys, uncertain = _possible_subjects(m, f, sig)
            if keys & (seen if uncertain else ambiguous):
                continue
            seen.update(keys)
            if uncertain:
                ambiguous.update(keys)
            names[f].append(words)
        pools[f].setdefault(sig, m)
    out = []
    for f in sorted(pools, key=rank):
        ordered = list(pools[f].values())
        if len(ordered) < 3:
            continue
        for j in range(len(ordered)):
            members = tuple((ordered[j:] + ordered[:j])[:4])
            if tuple(sorted(m.key for m in members)) not in previous:
                out.append(members)
                break
    return out
