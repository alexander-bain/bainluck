"""Two-day Oddly Fun spoiler guard & game-day reservation contract (#15245 Child C).

Pure, deterministic logic (zero DB, Redis, network, or LLM calls):
- Extracts blocked story IDs, matched IDs, related event IDs, canonical/group
  keys, proper-name subjects, nicknames/aliases, reversed-side claim stems, and
  indirect hints across today's frozen game pack + source_snapshot + schedule
  AND tomorrow's scheduled/staged/spare/stock cards.
- Checks Discover reminder candidates (recursively across all group/bundle
  members, including collapsed ones) and scans final composed email artifacts
  (subject, preview, plain-text body, HTML body, image alt text, URLs, link
  labels, and dated answers).
- Builds a small public `PublicStoryReservation` stored under tomorrow's game
  day lock so evening writers, repairs, spares, and stock fallbacks never pick a
  subject already sent in morning mail.
"""

from __future__ import annotations

import html as _html
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import parse_qsl, unquote_plus, urlsplit

GAME_DAY_RESERVATION_SCHEMA_VERSION = "oddly-fun-game-day-reservation/v1"
GAME_DAY_RESERVATION_IDENTITY_PREFIX = "oddly_fun_game_day_reservation:"
GAME_DAY_RESERVATION_MAX_AGE_S = 14 * 86400

BROAD_CATEGORY_WORDS = frozenset(
    {
        "sports",
        "music",
        "movies",
        "film",
        "politics",
        "weather",
        "tech",
        "stars",
        "odd stuff",
        "odd_stuff",
        "economy",
        "economics",
        "entertainment",
        "news",
        "culture",
        "games",
        "world",
    }
)

_YES_NO_OUTCOMES = frozenset({"yes", "no", "true", "false"})
_STEP_KEYS = ("easy", "medium", "hard")

_STOPWORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "of",
        "in",
        "on",
        "at",
        "by",
        "to",
        "for",
        "from",
        "with",
        "and",
        "or",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "will",
        "would",
        "does",
        "do",
        "did",
        "has",
        "have",
        "had",
        "this",
        "that",
        "which",
        "these",
        "those",
        "whether",
        "if",
    }
)
_POLAR_TOKENS = frozenset(
    {
        "yes",
        "no",
        "not",
        "never",
        "without",
        "fail",
        "fails",
        "failed",
        "lose",
        "loses",
        "lost",
        "miss",
        "misses",
        "missed",
        "win",
        "wins",
        "won",
        "wont",
        "won't",
        "doesnt",
        "doesn't",
        "didnt",
        "didn't",
        "isnt",
        "isn't",
        "arent",
        "aren't",
        "reach",
        "reaches",
        "reached",
        "more",
        "likely",
        "chance",
        "answer",
    }
)

_SLOT_HINT_RE = re.compile(
    r"\b(?:your|today['’]s|tomorrow['’]s)\s+(?:first|second|third|last|next|final)\s+(?:game\s+)?card\b"
    r"|\bcard\s+(?:1[0-5]|[1-9])\b"
    r"|\bin\s+your\s+(?:first|last)\s+card\b",
    re.IGNORECASE,
)
_ENTITY_TOKEN_RE_PART = r"(?:[A-Z][A-Za-z0-9'’.-]*|\d+[A-Za-z][A-Za-z0-9'’.-]*)"
_PROPER_SPAN_RE = re.compile(rf"\b{_ENTITY_TOKEN_RE_PART}(?:\s+{_ENTITY_TOKEN_RE_PART})*\b")
_ORDINAL_OR_UNIT_RE = re.compile(
    r"^\d+(?:st|nd|rd|th|k|m|b|t|cm|mm|km|ft|in|lb|oz|mb|gb|tb|hr|hrs|min|sec|am|pm|pct|fps|hz|ghz|mhz|px|pt)$",
    re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_HTML_ALT_RE = re.compile(r'\balt\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', re.IGNORECASE)
_HTML_HREF_RE = re.compile(r'\bhref\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_TEMPORAL_PROPER_TOKENS = frozenset(
    {
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "for",
        "the",
        "before",
        "after",
        "during",
        "this",
        "which",
        "what",
        "when",
        "where",
        "who",
        "why",
        "how",
    }
)
_GENERIC_PROPER_TOKENS = _TEMPORAL_PROPER_TOKENS | frozenset(
    {
        "first",
        "second",
        "third",
        "fourth",
        "fifth",
        "most",
        "least",
        "only",
        "each",
        "some",
        "many",
        "more",
        "less",
        "over",
        "under",
        "above",
        "below",
        "open",
        "next",
        "last",
        "best",
        "top",
        "high",
        "low",
        "new",
        "old",
        "big",
        "team",
        "teams",
        "game",
        "games",
        "year",
        "years",
        "season",
        "series",
        "league",
        "cup",
        "title",
        "prize",
        "award",
        "awards",
        "world",
        "final",
        "finals",
        "match",
        "round",
        "seed",
        "playoffs",
        "playoff",
        "champion",
        "championship",
        "winner",
        "winners",
        "major",
        "grand",
        "slam",
        "super",
        "bowl",
        "tour",
        "event",
        "market",
        "markets",
        "state",
        "states",
        "city",
        "county",
        "harbor",
        "port",
        "bay",
        "river",
        "lake",
        "valley",
        "ridge",
        "creek",
        "island",
        "ferry",
        "bridge",
        "traffic",
        "line",
        "north",
        "south",
        "east",
        "west",
        "united",
        "national",
        "american",
        "eastern",
        "western",
        "northern",
        "southern",
        "club",
        "division",
        "conference",
        "eastern",
        "western",
        "autumn",
        "winter",
        "spring",
        "summer",
        "school",
        "transit",
        "theater",
    }
)


def _norm_space(text: str) -> str:
    cleaned = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    cleaned = re.sub(r"[^\w\s'-]", " ", cleaned.casefold())
    return " ".join(cleaned.split()).strip(" .'-")


def _reversed_claim_stem(text: str) -> str | None:
    """Normalize a claim to its polarity-neutral distinctive stem (>=2 tokens)."""
    norm = _norm_space(text)
    if not norm or norm in BROAD_CATEGORY_WORDS:
        return None
    tokens = [
        tok
        for tok in norm.split()
        if tok not in _STOPWORDS and tok not in _POLAR_TOKENS and not tok.isdigit()
    ]
    normalized_tokens: list[str] = []
    for tok in tokens:
        if len(tok) >= 6 and tok.endswith("es") and tok[:-2].endswith(("sh", "ch", "x", "z")):
            tok = tok[:-2]
        elif len(tok) >= 5 and tok.endswith("s") and not tok.endswith(("ss", "us", "is")):
            tok = tok[:-1]
        if tok not in _POLAR_TOKENS and tok not in BROAD_CATEGORY_WORDS:
            normalized_tokens.append(tok)
    if len(normalized_tokens) < 2:
        return None
    stem = " ".join(normalized_tokens)
    if len(stem) < 8:
        return None
    return stem


def _is_distinctive_token(tok: str) -> bool:
    return (
        len(tok) >= 4
        and not tok.isdigit()
        and not _ORDINAL_OR_UNIT_RE.match(tok)
        and tok not in _STOPWORDS
        and tok not in _GENERIC_PROPER_TOKENS
        and tok not in BROAD_CATEGORY_WORDS
        and tok not in _YES_NO_OUTCOMES
    )


def _extract_subject_spans(text: str) -> set[str]:
    """Extract full proper/numeric entity phrases and their distinctive short tokens."""
    if not text or not isinstance(text, str):
        return set()
    out: set[str] = set()
    for raw in _PROPER_SPAN_RE.findall(text):
        norm = _norm_space(raw)
        if not norm or norm in BROAD_CATEGORY_WORDS or norm in _YES_NO_OUTCOMES:
            continue
        parts = [
            p
            for p in norm.split()
            if p not in _STOPWORDS and p not in _TEMPORAL_PROPER_TOKENS and not _ORDINAL_OR_UNIT_RE.match(p)
        ]
        while parts and parts[0] in _GENERIC_PROPER_TOKENS and len(parts) > 1:
            parts.pop(0)
        if not parts:
            continue
        joined = " ".join(parts)
        if joined in BROAD_CATEGORY_WORDS or joined in _YES_NO_OUTCOMES:
            continue
        if len(parts) >= 2 and len(joined) >= 5:
            if any(_is_distinctive_token(p) for p in parts):
                out.add(joined)
            tail = parts[-1]
            if _is_distinctive_token(tail):
                out.add(tail)
        elif len(parts) == 1 and _is_distinctive_token(parts[0]):
            out.add(parts[0])
    return out


def _normalize_hint_phrase(phrase: Any) -> str | None:
    if not isinstance(phrase, str):
        return None
    norm = _norm_space(phrase)
    if not norm or norm in BROAD_CATEGORY_WORDS or len(norm) < 4:
        return None
    return norm


def _text_contains_phrase(haystack_norm: str, needle_norm: str) -> bool:
    if not haystack_norm or not needle_norm:
        return False
    pattern = r"(?<!\w)" + re.escape(needle_norm) + r"(?!\w)"
    return re.search(pattern, haystack_norm) is not None


def _coerce_int_ids(values: Iterable[Any]) -> frozenset[int]:
    out: set[int] = set()
    for val in values:
        if isinstance(val, int) and not isinstance(val, bool) and val > 0:
            out.add(val)
    return frozenset(out)


def _expand_id_and_alias_maps(
    base_market_ids: Iterable[int],
    *,
    base_event_ids: Iterable[int] = (),
    base_subjects: Iterable[str] = (),
    matched_market_map: Mapping[int, Iterable[int]] | None = None,
    market_to_event_map: Mapping[int, Iterable[int] | int] | None = None,
    alias_map: Mapping[str, Iterable[str]] | None = None,
) -> tuple[frozenset[int], frozenset[int], frozenset[str]]:
    mkt_set = set(base_market_ids)
    matched_set: set[int] = set()
    if matched_market_map:
        frontier = list(mkt_set)
        seen = set(mkt_set)
        while frontier:
            cur = frontier.pop()
            for peer in matched_market_map.get(cur) or ():
                if isinstance(peer, int) and not isinstance(peer, bool) and peer > 0 and peer not in seen:
                    seen.add(peer)
                    matched_set.add(peer)
                    frontier.append(peer)

    all_mkts = mkt_set | matched_set
    ev_set = set(base_event_ids)
    if market_to_event_map:
        for mid in all_mkts:
            mapped = market_to_event_map.get(mid)
            if isinstance(mapped, int) and not isinstance(mapped, bool) and mapped > 0:
                ev_set.add(mapped)
            elif isinstance(mapped, Iterable) and not isinstance(mapped, (str, bytes)):
                ev_set.update(_coerce_int_ids(mapped))

    aliases: set[str] = set()
    if alias_map:
        norm_lookup = {_norm_space(k): v for k, v in alias_map.items() if isinstance(k, str)}
        for subj in base_subjects:
            s_norm = _norm_space(subj)
            for key_norm, vals in norm_lookup.items():
                if not key_norm:
                    continue
                if key_norm == s_norm or _text_contains_phrase(s_norm, key_norm):
                    for alt in vals:
                        alt_norm = _norm_space(str(alt))
                        if alt_norm and alt_norm not in BROAD_CATEGORY_WORDS and len(alt_norm) >= 3:
                            aliases.add(alt_norm)

    return frozenset(matched_set), frozenset(ev_set), frozenset(aliases)


@dataclass(frozen=True)
class GameDayClueSet:
    """Immutable union of spoiler clues across one or two game days."""

    market_ids: frozenset[int] = field(default_factory=frozenset)
    matched_market_ids: frozenset[int] = field(default_factory=frozenset)
    event_ids: frozenset[int] = field(default_factory=frozenset)
    story_keys: frozenset[str] = field(default_factory=frozenset)
    subject_phrases: frozenset[str] = field(default_factory=frozenset)
    aliases: frozenset[str] = field(default_factory=frozenset)
    hint_phrases: frozenset[str] = field(default_factory=frozenset)
    reversed_claim_stems: frozenset[str] = field(default_factory=frozenset)

    @property
    def all_blocked_market_ids(self) -> frozenset[int]:
        return self.market_ids | self.matched_market_ids


def merge_clue_sets(*sets: GameDayClueSet) -> GameDayClueSet:
    """Combine multiple `GameDayClueSet` instances cleanly."""
    if not sets:
        return GameDayClueSet()
    return GameDayClueSet(
        market_ids=frozenset().union(*(s.market_ids for s in sets)),
        matched_market_ids=frozenset().union(*(s.matched_market_ids for s in sets)),
        event_ids=frozenset().union(*(s.event_ids for s in sets)),
        story_keys=frozenset().union(*(s.story_keys for s in sets)),
        subject_phrases=frozenset().union(*(s.subject_phrases for s in sets)),
        aliases=frozenset().union(*(s.aliases for s in sets)),
        hint_phrases=frozenset().union(*(s.hint_phrases for s in sets)),
        reversed_claim_stems=frozenset().union(*(s.reversed_claim_stems for s in sets)),
    )


def _extract_from_template_or_card(
    item: Mapping[str, Any],
    *,
    market_details: Mapping[int, Mapping[str, Any]] | None = None,
) -> tuple[set[int], set[int], set[str], set[str], set[str], set[str], set[str]]:
    """Return `(market_ids, event_ids, story_keys, subjects, aliases, hints, stems)` for one card/template."""
    mids: set[int] = set()
    eids: set[int] = set()
    skeys: set[str] = set()
    subjects: set[str] = set()
    aliases: set[str] = set()
    hints: set[str] = set()
    stems: set[str] = set()

    for key in ("market_id",):
        v = item.get(key)
        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
            mids.add(v)
    for key in ("event_id",):
        v = item.get(key)
        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
            eids.add(v)
    for v in item.get("source_market_ids") or ():
        if isinstance(v, int) and not isinstance(v, bool) and v > 0:
            mids.add(v)
    src = item.get("source")
    if isinstance(src, Mapping):
        smid = src.get("market_id")
        if isinstance(smid, int) and not isinstance(smid, bool) and smid > 0:
            mids.add(smid)
        seid = src.get("event_id")
        if isinstance(seid, int) and not isinstance(seid, bool) and seid > 0:
            eids.add(seid)
        oname = str(src.get("outcome_name") or "").strip()
        if oname and oname.casefold() not in _YES_NO_OUTCOMES:
            subjects.add(_norm_space(oname))
            subjects.update(_extract_subject_spans(oname))

    texts: list[str] = []
    for o_key in ("outcome_name", "source_outcome", "answer_label", "market_name"):
        ov_top = item.get(o_key)
        if isinstance(ov_top, str):
            ov_clean = ov_top.strip()
            if ov_clean and ov_clean.casefold() not in _YES_NO_OUTCOMES:
                subjects.add(_norm_space(ov_clean))
                texts.append(ov_clean)

    for key in ("canonical_market_key", "group_id", "story_key"):
        v = item.get(key)
        if isinstance(v, str) and v.strip():
            skeys.add(v.strip().lower())

    for t_key in ("prompt", "short", "name", "title", "claim", "away_team", "home_team"):
        val = item.get(t_key)
        if isinstance(val, str) and val.strip():
            texts.append(val.strip())

    # Options (versus / leader cards) — inspects both halves / all outcomes.
    for opt in item.get("options") or ():
        if isinstance(opt, Mapping):
            omid = opt.get("market_id")
            if isinstance(omid, int) and not isinstance(omid, bool) and omid > 0:
                mids.add(omid)
            for k in ("outcome_name", "label", "short"):
                ov = str(opt.get(k) or "").strip()
                if ov and ov.casefold() not in _YES_NO_OUTCOMES:
                    texts.append(ov)
                    norm_ov = _norm_space(ov)
                    if norm_ov and norm_ov not in BROAD_CATEGORY_WORDS and len(norm_ov) >= 4:
                        subjects.add(norm_ov)

    # Aliases / hints attached directly to card or source snapshot
    for raw_alias in item.get("aliases") or item.get("nicknames") or ():
        na = _normalize_hint_phrase(raw_alias)
        if na:
            aliases.add(na)
    for raw_hint in item.get("hints") or item.get("hint_phrases") or ():
        nh = _normalize_hint_phrase(raw_hint)
        if nh:
            hints.add(nh)
    if isinstance(item.get("hint"), str):
        nh = _normalize_hint_phrase(item["hint"])
        if nh:
            hints.add(nh)

    # Related follow targets (present on frozen cards)
    for ft in item.get("follow_targets") or ():
        if isinstance(ft, Mapping):
            f_name = str(ft.get("label") or ft.get("name") or "").strip()
            if f_name:
                nf = _norm_space(f_name)
                if nf and nf not in BROAD_CATEGORY_WORDS and len(nf) >= 4:
                    subjects.add(nf)
            if isinstance(ft.get("event_id"), int) and ft["event_id"] > 0:
                eids.add(ft["event_id"])
            if isinstance(ft.get("market_id"), int) and ft["market_id"] > 0:
                mids.add(ft["market_id"])

    if market_details:
        for mid in list(mids):
            detail = market_details.get(mid)
            if isinstance(detail, Mapping):
                if isinstance(detail.get("event_id"), int) and detail["event_id"] > 0:
                    eids.add(detail["event_id"])
                for sk_k in ("canonical_market_key", "group_id", "story_key"):
                    if isinstance(detail.get(sk_k), str) and detail[sk_k].strip():
                        skeys.add(detail[sk_k].strip().lower())
                if isinstance(detail.get("name"), str) and detail["name"].strip():
                    texts.append(detail["name"].strip())
                for team_k in ("away_team", "home_team"):
                    if isinstance(detail.get(team_k), str) and detail[team_k].strip():
                        texts.append(detail[team_k].strip())

    for txt in texts:
        subjects.update(_extract_subject_spans(txt))
        stem = _reversed_claim_stem(txt)
        if stem:
            stems.add(stem)

    subjects = {s for s in subjects if s and s not in BROAD_CATEGORY_WORDS and s not in _YES_NO_OUTCOMES}
    return mids, eids, skeys, subjects, aliases, hints, stems


def extract_clues_from_pack(
    pack_json: Mapping[str, Any] | None,
    source_snapshot: Sequence[Mapping[str, Any]] | None = None,
    *,
    matched_market_map: Mapping[int, Iterable[int]] | None = None,
    market_to_event_map: Mapping[int, Iterable[int] | int] | None = None,
    alias_map: Mapping[str, Iterable[str]] | None = None,
    hint_phrases: Iterable[str] | None = None,
    market_details: Mapping[int, Mapping[str, Any]] | None = None,
) -> GameDayClueSet:
    """Extract all spoiler clues from a frozen `pack_json` and `source_snapshot` (plus draft if present)."""
    mids: set[int] = set()
    eids: set[int] = set()
    skeys: set[str] = set()
    subjects: set[str] = set()
    aliases: set[str] = set()
    hints: set[str] = set()
    stems: set[str] = set()

    entries: list[Mapping[str, Any]] = []
    if isinstance(pack_json, Mapping):
        for card in pack_json.get("cards") or ():
            if isinstance(card, Mapping):
                entries.append(card)
        draft = pack_json.get("draft_day_entry")
        if isinstance(draft, Mapping):
            return merge_clue_sets(
                extract_clues_from_schedule_entry(
                    draft,
                    include_spares=True,
                    matched_market_map=matched_market_map,
                    market_to_event_map=market_to_event_map,
                    alias_map=alias_map,
                    hint_phrases=hint_phrases,
                    market_details=market_details,
                )
            )
    if source_snapshot:
        for snap in source_snapshot:
            if isinstance(snap, Mapping) and not snap.get("_writer_meta"):
                entries.append(snap)

    for entry in entries:
        cm, ce, ck, cs, ca, ch, cst = _extract_from_template_or_card(entry, market_details=market_details)
        mids.update(cm)
        eids.update(ce)
        skeys.update(ck)
        subjects.update(cs)
        aliases.update(ca)
        hints.update(ch)
        stems.update(cst)

    if hint_phrases:
        for hp in hint_phrases:
            nh = _normalize_hint_phrase(hp)
            if nh:
                hints.add(nh)

    matched, extra_eids, map_aliases = _expand_id_and_alias_maps(
        mids,
        base_event_ids=eids,
        base_subjects=subjects,
        matched_market_map=matched_market_map,
        market_to_event_map=market_to_event_map,
        alias_map=alias_map,
    )
    return GameDayClueSet(
        market_ids=frozenset(mids),
        matched_market_ids=matched,
        event_ids=extra_eids,
        story_keys=frozenset(skeys),
        subject_phrases=frozenset(subjects),
        aliases=frozenset(aliases | map_aliases),
        hint_phrases=frozenset(hints),
        reversed_claim_stems=frozenset(stems),
    )


def extract_clues_from_schedule_entry(
    day_entry: Mapping[str, Any] | None,
    *,
    include_spares: bool = True,
    matched_market_map: Mapping[int, Iterable[int]] | None = None,
    market_to_event_map: Mapping[int, Iterable[int] | int] | None = None,
    alias_map: Mapping[str, Iterable[str]] | None = None,
    hint_phrases: Iterable[str] | None = None,
    market_details: Mapping[int, Mapping[str, Any]] | None = None,
) -> GameDayClueSet:
    """Extract spoiler clues from a schedule/draft/stock day entry (step_cards + spares)."""
    if not isinstance(day_entry, Mapping):
        return GameDayClueSet()

    mids: set[int] = set()
    eids: set[int] = set()
    skeys: set[str] = set()
    subjects: set[str] = set()
    aliases: set[str] = set()
    hints: set[str] = set()
    stems: set[str] = set()

    buckets = ["step_cards", "spares"] if include_spares else ["step_cards"]
    for bucket_name in buckets:
        bucket = day_entry.get(bucket_name)
        if not isinstance(bucket, Mapping):
            continue
        for step_key in _STEP_KEYS:
            for tmpl in bucket.get(step_key) or ():
                if not isinstance(tmpl, Mapping):
                    continue
                cm, ce, ck, cs, ca, ch, cst = _extract_from_template_or_card(
                    tmpl, market_details=market_details
                )
                mids.update(cm)
                eids.update(ce)
                skeys.update(ck)
                subjects.update(cs)
                aliases.update(ca)
                hints.update(ch)
                stems.update(cst)

    if hint_phrases:
        for hp in hint_phrases:
            nh = _normalize_hint_phrase(hp)
            if nh:
                hints.add(nh)

    matched, extra_eids, map_aliases = _expand_id_and_alias_maps(
        mids,
        base_event_ids=eids,
        base_subjects=subjects,
        matched_market_map=matched_market_map,
        market_to_event_map=market_to_event_map,
        alias_map=alias_map,
    )
    return GameDayClueSet(
        market_ids=frozenset(mids),
        matched_market_ids=matched,
        event_ids=extra_eids,
        story_keys=frozenset(skeys),
        subject_phrases=frozenset(subjects),
        aliases=frozenset(aliases | map_aliases),
        hint_phrases=frozenset(hints),
        reversed_claim_stems=frozenset(stems),
    )


def build_two_day_clue_set(
    *,
    today_pack: Mapping[str, Any] | None = None,
    today_source_snapshot: Sequence[Mapping[str, Any]] | None = None,
    today_schedule_entry: Mapping[str, Any] | None = None,
    tomorrow_pack: Mapping[str, Any] | None = None,
    tomorrow_source_snapshot: Sequence[Mapping[str, Any]] | None = None,
    tomorrow_schedule_entry: Mapping[str, Any] | None = None,
    tomorrow_draft_entry: Mapping[str, Any] | None = None,
    tomorrow_stock_entry: Mapping[str, Any] | None = None,
    matched_market_map: Mapping[int, Iterable[int]] | None = None,
    market_to_event_map: Mapping[int, Iterable[int] | int] | None = None,
    alias_map: Mapping[str, Iterable[str]] | None = None,
    hint_phrases: Iterable[str] | None = None,
    market_details: Mapping[int, Mapping[str, Any]] | None = None,
) -> GameDayClueSet:
    """Build the full D + D+1 spoiler clue set across frozen packs, snapshots, drafts, spares, and stock."""
    kwargs = {
        "matched_market_map": matched_market_map,
        "market_to_event_map": market_to_event_map,
        "alias_map": alias_map,
        "hint_phrases": hint_phrases,
        "market_details": market_details,
    }
    sets = [
        extract_clues_from_pack(today_pack, today_source_snapshot, **kwargs),
        extract_clues_from_schedule_entry(today_schedule_entry, include_spares=False, **kwargs),
        extract_clues_from_pack(tomorrow_pack, tomorrow_source_snapshot, **kwargs),
        extract_clues_from_schedule_entry(tomorrow_schedule_entry, include_spares=True, **kwargs),
        extract_clues_from_schedule_entry(tomorrow_draft_entry, include_spares=True, **kwargs),
        extract_clues_from_schedule_entry(tomorrow_stock_entry, include_spares=True, **kwargs),
    ]
    return merge_clue_sets(*sets)


def _match_text_against_clues(text: str, clues: GameDayClueSet) -> tuple[str, str] | None:
    if not text or not isinstance(text, str):
        return None
    if _SLOT_HINT_RE.search(text):
        return "spoiler_slot_hint", text.strip()

    norm = _norm_space(text)
    if not norm:
        return None

    for hint in clues.hint_phrases:
        if _text_contains_phrase(norm, hint):
            return "spoiler_hint", hint

    for alias in clues.aliases:
        if _text_contains_phrase(norm, alias):
            return "spoiler_alias", alias

    for subj in clues.subject_phrases:
        if _text_contains_phrase(norm, subj):
            return "spoiler_subject", subj

    stem = _reversed_claim_stem(text)
    if stem and stem in clues.reversed_claim_stems:
        return "spoiler_reversed_or_same_claim", stem

    return None


def _collect_candidate_texts(candidate: Mapping[str, Any]) -> list[str]:
    texts: list[str] = []
    for key in ("name", "title", "claim", "half_sentence", "prompt_line", "dated_answer", "visible_label", "route"):
        val = candidate.get(key)
        if isinstance(val, str) and val.strip():
            texts.append(val.strip())
    for opt_key in ("top_outcomes", "outcomes", "rows"):
        seq = candidate.get(opt_key)
        if isinstance(seq, Sequence) and not isinstance(seq, (str, bytes)):
            for row in seq:
                if isinstance(row, Mapping):
                    for rk in ("name", "label", "short"):
                        rv = row.get(rk)
                        if isinstance(rv, str) and rv.strip() and rv.strip().casefold() not in _YES_NO_OUTCOMES:
                            texts.append(rv.strip())
    for side_key in ("away", "home"):
        side = candidate.get(side_key)
        if isinstance(side, Mapping) and isinstance(side.get("name"), str):
            texts.append(side["name"])
    for team_key in ("away_team", "home_team", "away_short_name", "home_short_name"):
        tv = candidate.get(team_key)
        if isinstance(tv, str) and tv.strip():
            texts.append(tv.strip())
    return texts


def check_candidate_against_clues(
    candidate: Mapping[str, Any],
    clues: GameDayClueSet,
    *,
    matched_market_map: Mapping[int, Iterable[int]] | None = None,
    market_to_event_map: Mapping[int, Iterable[int] | int] | None = None,
) -> str | None:
    """Return a block reason if a card or any member/collapsed row hits D/D+1 clues."""
    d = candidate["data"] if isinstance(candidate.get("data"), Mapping) else candidate
    blocked_mkts = clues.all_blocked_market_ids

    # 1) Direct / matched market & related event IDs
    cid = d.get("id") or d.get("card_id")
    mid = d.get("market_id")
    eid = d.get("event_id")
    cand_mkts: set[int] = set()
    cand_eids: set[int] = set()

    if isinstance(mid, int) and not isinstance(mid, bool):
        cand_mkts.add(mid)
    if isinstance(cid, int) and not isinstance(cid, bool):
        if "away_team" in d or "home_team" in d or str(candidate.get("type") or "").lower() == "event":
            cand_eids.add(cid)
        else:
            cand_mkts.add(cid)
    if isinstance(eid, int) and not isinstance(eid, bool):
        cand_eids.add(eid)

    raw_cand_mkts = set(cand_mkts)
    if matched_market_map:
        for cm in list(cand_mkts):
            for peer in matched_market_map.get(cm) or ():
                if isinstance(peer, int) and not isinstance(peer, bool):
                    cand_mkts.add(peer)
    if market_to_event_map:
        for cm in list(cand_mkts):
            mapped = market_to_event_map.get(cm)
            if isinstance(mapped, int) and not isinstance(mapped, bool):
                cand_eids.add(mapped)
            elif isinstance(mapped, Iterable) and not isinstance(mapped, (str, bytes)):
                cand_eids.update(_coerce_int_ids(mapped))

    if raw_cand_mkts & clues.market_ids:
        return "spoiler_same_market"
    if cand_mkts & blocked_mkts:
        return "spoiler_matched_or_same_market"
    if cand_eids & clues.event_ids:
        return "spoiler_related_event"

    # 2) Story / group keys
    for sk_key in ("canonical_market_key", "group_id", "story_key"):
        val = d.get(sk_key)
        if isinstance(val, str) and val.strip().lower() in clues.story_keys:
            return "spoiler_story_key"

    # 3) Member IDs & rows
    for member_id in d.get("member_ids") or ():
        if isinstance(member_id, int) and (member_id in blocked_mkts or member_id in clues.event_ids):
            return "spoiler_bundle_member"

    for r in ((d.get("roundup") or {}).get("rows") or ()) if isinstance(d.get("roundup"), Mapping) else ():
        if isinstance(r, Mapping):
            rm = r.get("market_id")
            re_id = r.get("event_id")
            if (isinstance(rm, int) and rm in blocked_mkts) or (isinstance(re_id, int) and re_id in clues.event_ids):
                return "spoiler_bundle_member"
            if isinstance(r.get("label"), str):
                hit = _match_text_against_clues(r["label"], clues)
                if hit:
                    return "spoiler_bundle_member"

    for row in d.get("rows") or ():
        if isinstance(row, Mapping):
            rm = row.get("market_id")
            re_id = row.get("event_id")
            if (isinstance(rm, int) and rm in blocked_mkts) or (isinstance(re_id, int) and re_id in clues.event_ids):
                return "spoiler_bundle_member"
            if isinstance(row.get("label"), str) and _match_text_against_clues(row["label"], clues):
                return "spoiler_bundle_member"

    # 4) Recursive bundle members (visible + collapsed/hidden)
    for bucket in ("items", "collapsed_items", "hidden_members", "members"):
        children = d.get(bucket)
        if isinstance(children, Sequence) and not isinstance(children, (str, bytes)):
            for child in children:
                if isinstance(child, Mapping):
                    child_hit = check_candidate_against_clues(
                        child,
                        clues,
                        matched_market_map=matched_market_map,
                        market_to_event_map=market_to_event_map,
                    )
                    if child_hit:
                        return "spoiler_bundle_member"

    # 5) Textual subjects, aliases, hints, and reversed-side claims
    for txt in _collect_candidate_texts(d):
        hit = _match_text_against_clues(txt, clues)
        if hit:
            return hit[0]

    return None


def _extract_url_tokens_and_ids(url: str) -> tuple[set[int], str]:
    decoded = unquote_plus(url or "")
    parts = urlsplit(decoded)
    ids: set[int] = set()
    # Path segments like /futures/101 or /events/202
    for seg in parts.path.split("/"):
        if seg.isdigit():
            ids.add(int(seg))
    query_texts: list[str] = [parts.path]
    for k, v in parse_qsl(parts.query, keep_blank_values=True):
        if k == "day" and _ISO_DATE_RE.match(v):
            continue
        if v.isdigit():
            ids.add(int(v))
        query_texts.append(f"{k} {v}")
    if parts.fragment:
        query_texts.append(parts.fragment)
    return ids, " ".join(query_texts)


def scan_email_artifacts(
    clues: GameDayClueSet,
    *,
    subject: str = "",
    preview: str = "",
    text_body: str = "",
    html_body: str = "",
    alt_texts: Sequence[str] = (),
    urls: Sequence[str] = (),
    dated_answers: Sequence[str] = (),
    link_labels: Sequence[str] = (),
    extra_texts: Sequence[str] = (),
) -> list[dict[str, str]]:
    """Scan all final email surfaces against two-day game clues. Returns list of violations."""
    violations: list[dict[str, str]] = []
    blocked_ids = clues.all_blocked_market_ids | clues.event_ids

    surfaces: list[tuple[str, str]] = [
        ("subject", subject),
        ("preview", preview),
        ("text_body", text_body),
    ]

    extracted_alts = list(alt_texts)
    extracted_urls = list(urls)
    if html_body:
        for m in _HTML_ALT_RE.findall(html_body):
            alt_val = m[0] or m[1]
            if alt_val:
                extracted_alts.append(_html.unescape(alt_val))
        for m in _HTML_HREF_RE.findall(html_body):
            href_val = m[0] or m[1]
            if href_val:
                extracted_urls.append(_html.unescape(href_val))
        stripped_html = _html.unescape(_HTML_TAG_RE.sub(" ", html_body))
        surfaces.append(("html_body", stripped_html))

    for alt in extracted_alts:
        surfaces.append(("alt_text", str(alt)))
    for ans in dated_answers:
        surfaces.append(("dated_answer", str(ans)))
    for lbl in link_labels:
        surfaces.append(("link_label", str(lbl)))
    for ext in extra_texts:
        surfaces.append(("extra", str(ext)))

    for surface_name, txt in surfaces:
        hit = _match_text_against_clues(txt, clues)
        if hit:
            violations.append({"surface": surface_name, "reason": hit[0], "match": hit[1]})

    for url in extracted_urls:
        url_ids, url_text = _extract_url_tokens_and_ids(str(url))
        bad_ids = url_ids & blocked_ids
        if bad_ids:
            violations.append(
                {
                    "surface": "url",
                    "reason": "spoiler_url_id",
                    "match": ",".join(str(x) for x in sorted(bad_ids)),
                }
            )
            continue
        url_hit = _match_text_against_clues(url_text, clues)
        if url_hit:
            violations.append({"surface": "url", "reason": url_hit[0], "match": url_hit[1]})
            continue
        norm_url = _norm_space(url_text)
        for sk in clues.story_keys:
            sk_norm = _norm_space(sk.split(":")[-1])
            if len(sk_norm) >= 5 and _text_contains_phrase(norm_url, sk_norm):
                violations.append({"surface": "url", "reason": "spoiler_url_story_key", "match": sk})
                break

    return violations


@dataclass(frozen=True)
class PublicStoryReservation:
    """Small public story set reserved under tomorrow's game day lock."""

    day_pt: str
    mail_day_pt: str
    market_ids: tuple[int, ...] = ()
    matched_market_ids: tuple[int, ...] = ()
    event_ids: tuple[int, ...] = ()
    story_keys: tuple[str, ...] = ()
    subject_keys: tuple[str, ...] = ()
    aliases: tuple[str, ...] = field(default_factory=tuple)
    reversed_claim_stems: tuple[str, ...] = ()

    @property
    def all_market_ids(self) -> frozenset[int]:
        return frozenset(self.market_ids) | frozenset(self.matched_market_ids)

    def to_dict(self) -> dict[str, Any]:
        return {
            "day_pt": self.day_pt,
            "mail_day_pt": self.mail_day_pt,
            "market_ids": list(self.market_ids),
            "matched_market_ids": list(self.matched_market_ids),
            "event_ids": list(self.event_ids),
            "story_keys": list(self.story_keys),
            "subject_keys": list(self.subject_keys),
            "aliases": list(self.aliases),
            "reversed_claim_stems": list(self.reversed_claim_stems),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "PublicStoryReservation" | None:
        day_pt = raw.get("day_pt")
        mail_day_pt = raw.get("mail_day_pt")
        if not isinstance(day_pt, str) or not _ISO_DATE_RE.match(day_pt):
            return None
        if not isinstance(mail_day_pt, str) or not _ISO_DATE_RE.match(mail_day_pt):
            return None
        return cls(
            day_pt=day_pt,
            mail_day_pt=mail_day_pt,
            market_ids=tuple(sorted(_coerce_int_ids(raw.get("market_ids") or ()))),
            matched_market_ids=tuple(sorted(_coerce_int_ids(raw.get("matched_market_ids") or ()))),
            event_ids=tuple(sorted(_coerce_int_ids(raw.get("event_ids") or ()))),
            story_keys=tuple(sorted({str(x).strip().lower() for x in (raw.get("story_keys") or ()) if str(x).strip()})),
            subject_keys=tuple(sorted({s for s in (_normalize_hint_phrase(x) for x in (raw.get("subject_keys") or ())) if s})),
            aliases=tuple(sorted({s for s in (_normalize_hint_phrase(x) for x in (raw.get("aliases") or ())) if s})),
            reversed_claim_stems=tuple(sorted({str(x).strip().lower() for x in (raw.get("reversed_claim_stems") or ()) if str(x).strip()})),
        )

    def merge_with(self, other: "PublicStoryReservation") -> "PublicStoryReservation":
        if self.day_pt != other.day_pt:
            raise ValueError(f"Cannot merge reservations for {self.day_pt} and {other.day_pt}")
        return PublicStoryReservation(
            day_pt=self.day_pt,
            mail_day_pt=other.mail_day_pt or self.mail_day_pt,
            market_ids=tuple(sorted(set(self.market_ids) | set(other.market_ids))),
            matched_market_ids=tuple(sorted(set(self.matched_market_ids) | set(other.matched_market_ids))),
            event_ids=tuple(sorted(set(self.event_ids) | set(other.event_ids))),
            story_keys=tuple(sorted(set(self.story_keys) | set(other.story_keys))),
            subject_keys=tuple(sorted(set(self.subject_keys) | set(other.subject_keys))),
            aliases=tuple(sorted(set(self.aliases) | set(other.aliases))),
            reversed_claim_stems=tuple(sorted(set(self.reversed_claim_stems) | set(other.reversed_claim_stems))),
        )


def build_reservation_from_candidates(
    tomorrow_day_pt: str,
    mail_day_pt: str,
    candidates: Sequence[Mapping[str, Any]],
    *,
    matched_market_map: Mapping[int, Iterable[int]] | None = None,
    market_to_event_map: Mapping[int, Iterable[int] | int] | None = None,
    alias_map: Mapping[str, Iterable[str]] | None = None,
) -> PublicStoryReservation:
    """Extract only the small public story set from approved email slots/candidates."""
    mids: set[int] = set()
    eids: set[int] = set()
    skeys: set[str] = set()
    subjects: set[str] = set()
    stems: set[str] = set()

    for cand in candidates:
        d = cand["data"] if isinstance(cand.get("data"), Mapping) else cand
        cm, ce, ck, cs, ca, _ch, cst = _extract_from_template_or_card(d)
        mids.update(cm)
        eids.update(ce)
        skeys.update(ck)
        subjects.update(cs)
        subjects.update(ca)
        stems.update(cst)

        cid = d.get("card_id") or d.get("id")
        if isinstance(cid, int) and not isinstance(cid, bool) and cid > 0:
            if d.get("kind") == "game" or "away_team" in d:
                eids.add(cid)
            else:
                mids.add(cid)
        for row in d.get("rows") or ():
            if isinstance(row, Mapping):
                if isinstance(row.get("market_id"), int) and row["market_id"] > 0:
                    mids.add(row["market_id"])
                if isinstance(row.get("event_id"), int) and row["event_id"] > 0:
                    eids.add(row["event_id"])
                if isinstance(row.get("label"), str):
                    subjects.update(_extract_subject_spans(row["label"]))
        for txt in _collect_candidate_texts(d):
            subjects.update(_extract_subject_spans(txt))
            st = _reversed_claim_stem(txt)
            if st:
                stems.add(st)

    matched, expanded_eids, aliases = _expand_id_and_alias_maps(
        mids,
        base_event_ids=eids,
        base_subjects=subjects,
        matched_market_map=matched_market_map,
        market_to_event_map=market_to_event_map,
        alias_map=alias_map,
    )
    subjects = {s for s in subjects if s and s not in BROAD_CATEGORY_WORDS and len(s) >= 4}
    return PublicStoryReservation(
        day_pt=tomorrow_day_pt,
        mail_day_pt=mail_day_pt,
        market_ids=tuple(sorted(mids)),
        matched_market_ids=tuple(sorted(matched)),
        event_ids=tuple(sorted(expanded_eids)),
        story_keys=tuple(sorted(skeys)),
        subject_keys=tuple(sorted(subjects)),
        aliases=tuple(sorted(aliases)),
        reversed_claim_stems=tuple(sorted(stems)),
    )


def template_conflicts_with_reservation(
    template: Mapping[str, Any],
    reservation: PublicStoryReservation | None,
    *,
    market_details: Mapping[int, Mapping[str, Any]] | None = None,
    matched_market_map: Mapping[int, Iterable[int]] | None = None,
    market_to_event_map: Mapping[int, Iterable[int] | int] | None = None,
    alias_map: Mapping[str, Iterable[str]] | None = None,
) -> str | None:
    """Return a refusal reason if a game card template overlaps with a reserved mail story."""
    if reservation is None or not isinstance(template, Mapping):
        return None
    cm, ce, ck, cs, ca, _ch, cst = _extract_from_template_or_card(
        template, market_details=market_details
    )
    matched, expanded_eids, expanded_aliases = _expand_id_and_alias_maps(
        cm,
        base_event_ids=ce,
        base_subjects=cs | ca,
        matched_market_map=matched_market_map,
        market_to_event_map=market_to_event_map,
        alias_map=alias_map,
    )
    all_template_mkts = cm | matched
    if all_template_mkts & reservation.all_market_ids:
        return "reserved_by_reminder_mail"
    if expanded_eids & frozenset(reservation.event_ids):
        return "reserved_by_reminder_mail"
    if ck & frozenset(reservation.story_keys):
        return "reserved_by_reminder_mail"

    clue_view = GameDayClueSet(
        market_ids=frozenset(reservation.market_ids),
        matched_market_ids=frozenset(reservation.matched_market_ids),
        event_ids=frozenset(reservation.event_ids),
        story_keys=frozenset(reservation.story_keys),
        subject_phrases=frozenset(reservation.subject_keys),
        aliases=frozenset(reservation.aliases),
        reversed_claim_stems=frozenset(reservation.reversed_claim_stems),
    )
    for txt in _collect_candidate_texts(template) + list(expanded_aliases):
        if _match_text_against_clues(txt, clue_view):
            return "reserved_by_reminder_mail"
    if cst & clue_view.reversed_claim_stems:
        return "reserved_by_reminder_mail"
    return None
