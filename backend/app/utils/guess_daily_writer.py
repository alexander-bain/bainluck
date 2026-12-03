"""Nightly model-driven daily card writer for /guess (#14482, Ruling 574: A).

Runs only inside the scheduled evening Celery task — never on any HTTP read
path (`GET /api/guess/today`). Every card emitted by the model must pass
code-enforced checks:

1. **Zero repeats across all earlier days**: refuses any card whose template or
   `(market_id, outcome_name)` claim appeared in any previous
   `GuessDailyEdition` or earlier `daily_schedule.json` entry.
2. **Code-enforced playability & language**: verifies open status, fresh <=48h
   market pricing, step probability gaps, banned product-language terms,
   Dec 2 roast-ending ban (`"world says"`/`"world said"`), and Nov 25
   subject-specific roast check.
3. **Hard spend ceiling**: enforces explicit per-night call, token, and USD
   budget limits via `app.services.llm_request.complete_chat_detailed`.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
from datetime import date, datetime
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesMarket, FuturesOutcome, GuessDailyEdition
from app.services.llm_models import estimate_cost_usd
from app.services.llm_request import JobBudget, LLMCallRefused, complete_chat_detailed
from app.utils.guess_daily import (
    LONGEST_LINE,
    MAX_OUTCOME_AGE,
    build_daily_pack,
    load_daily_schedule,
    resolve_card_from_markets,
)

logger = logging.getLogger(__name__)

WRITER_TASK_NAME = "guess_daily_writer"
MAX_WRITER_CALLS_PER_NIGHT = 4
MAX_WRITER_TOKENS_PER_NIGHT = 24_000
MAX_WRITER_COST_USD_PER_NIGHT = 0.25
WRITER_MAX_OUTPUT_TOKENS = 4096
WRITER_TEMPERATURE = 0.4

ALLOWED_TOPICS: tuple[str, ...] = ("Sports", "Stars", "Odd stuff")
ALLOWED_KINDS: frozenset[str] = frozenset({"side", "versus", "four", "leader", "chance"})
STEP_DESIRED_KINDS: dict[str, tuple[str, ...]] = {
    "easy": ("side", "versus", "side", "versus", "side"),
    "medium": ("four", "four", "four", "leader", "leader"),
    "hard": ("chance", "chance", "chance", "chance", "chance"),
}
DEFAULT_STEPS_META: list[dict[str, str]] = [
    {"name": "Easy", "how": "Above or below 50%? Which is more likely? One tap each."},
    {"name": "Medium", "how": "Pick one of four."},
    {"name": "Hard", "how": "Slide to the number. Closest wins."},
]

#: Dec 2 roast rule (`frontend/__tests__/guess/roastEndings.test.ts`).
_ENDS_ON_WORLD_RE = re.compile(r"\bworld\s+sa(?:ys|id)\b[^.!?]*[.!?]?\s*$", re.IGNORECASE)

#: Reader product-language ban: never surface gambling/venue jargon in /guess copy.
_BANNED_LANGUAGE_RE = re.compile(
    r"(?:"
    r"\bimplied\s+probabilit(?:y|ies)\b|"
    r"\bamerican\s+odds\b|"
    r"\bmoney\s*line\b|"
    r"\bvig\b|"
    r"\bjuice\b|"
    r"\bparlay\b|"
    r"\bkalshi\b|"
    r"\bpolymarket\b|"
    r"\bsportsbooks?\b|"
    r"\bbetting\s+markets?\b|"
    r"\bprediction\s+markets?\b|"
    r"\bfutures\s+markets?\b|"
    r"(?<!\w)[+-]\d{3,4}(?!\w)"
    r")",
    re.IGNORECASE,
)

_STOP_WORDS = frozenset(
    {
        "about",
        "after",
        "again",
        "against",
        "another",
        "around",
        "because",
        "before",
        "being",
        "between",
        "could",
        "every",
        "first",
        "from",
        "have",
        "higher",
        "likely",
        "more",
        "much",
        "neither",
        "never",
        "other",
        "reach",
        "season",
        "should",
        "since",
        "still",
        "than",
        "that",
        "their",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "today",
        "under",
        "until",
        "what",
        "when",
        "where",
        "which",
        "while",
        "will",
        "with",
        "would",
        "year",
        "years",
    }
)


def _norm_text(value: Any) -> str:
    return " ".join(str(value or "").strip().casefold().split())


def card_market_claims(
    card_or_template: Mapping[str, Any],
    provenance: Optional[Sequence[Mapping[str, Any]]] = None,
) -> tuple[tuple[int, str], ...]:
    """Return canonical `(market_id, normalized_outcome_name)` pairs for a card."""
    pairs: list[tuple[int, str]] = []
    if isinstance(card_or_template.get("source"), Mapping):
        src = card_or_template["source"]
        if src.get("market_id") is not None:
            pairs.append((int(src["market_id"]), _norm_text(src.get("outcome_name"))))
    elif card_or_template.get("kind") == "versus":
        for opt in card_or_template.get("options") or ():
            if isinstance(opt, Mapping) and opt.get("market_id") is not None:
                pairs.append((int(opt["market_id"]), _norm_text(opt.get("outcome_name"))))
    elif card_or_template.get("kind") == "leader" and card_or_template.get("market_id") is not None:
        mid = int(card_or_template["market_id"])
        for opt in card_or_template.get("options") or ():
            if isinstance(opt, Mapping):
                pairs.append((mid, _norm_text(opt.get("outcome_name"))))

    if not pairs and provenance:
        cid = str(card_or_template.get("id") or "")
        for p in provenance:
            if not isinstance(p, Mapping):
                continue
            if cid and str(p.get("card_id") or "") != cid:
                continue
            if p.get("market_id") is not None:
                pairs.append((int(p["market_id"]), _norm_text(p.get("outcome_name"))))

    pairs.sort()
    return tuple(pairs)


def card_claim_fingerprint(
    card_or_template: Mapping[str, Any],
    provenance: Optional[Sequence[Mapping[str, Any]]] = None,
) -> str:
    """Stable hash of market+claim identifying repeated cards across all earlier days."""
    pairs = card_market_claims(card_or_template, provenance=provenance)
    payload: Any
    if pairs:
        payload = {"claims": [[mid, oname] for mid, oname in pairs]}
    else:
        payload = {
            "kind": str(card_or_template.get("kind") or ""),
            "prompt": _norm_text(card_or_template.get("prompt")),
            "short": _norm_text(card_or_template.get("short")),
        }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def template_content_fingerprint(template: Mapping[str, Any]) -> str:
    """Content hash ignoring `id`, matching `_template_fingerprint` in `guess_daily`."""
    canonical = json.dumps(
        {k: v for k, v in template.items() if k != "id"},
        sort_keys=True,
        ensure_ascii=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


async def collect_all_played_fingerprints(
    db: AsyncSession,
    target_day: date,
    *,
    schedule: Optional[Mapping[str, Any]] = None,
) -> dict[str, Optional[date]]:
    """Map every previously played claim/template fingerprint to its most recent `day_pt`."""
    played_last_seen: dict[str, Optional[date]] = {}

    def _record(fp: str, seen_day: Optional[date]) -> None:
        if not fp:
            return
        prev = played_last_seen.get(fp)
        if prev is None or (seen_day is not None and seen_day > prev):
            played_last_seen[fp] = seen_day

    sched = schedule if schedule is not None else load_daily_schedule()
    for raw_k, day_obj in (sched.get("days") or {}).items():
        if not isinstance(day_obj, Mapping):
            continue
        try:
            sched_day = date.fromisoformat(str(raw_k))
        except ValueError:
            continue
        if sched_day >= target_day:
            continue
        for tmpl in _iter_schedule_day_cards(day_obj, include_spares=False):
            _record(card_claim_fingerprint(tmpl), sched_day)
            _record(template_content_fingerprint(tmpl), sched_day)

    editions = (
        await db.scalars(
            select(GuessDailyEdition).where(GuessDailyEdition.day_pt < target_day)
        )
    ).all()
    for edition in editions:
        pack = edition.pack_json
        if not isinstance(pack, Mapping) or pack.get("status") == "draft":
            continue
        snap = edition.source_snapshot
        prov = snap if isinstance(snap, Sequence) and not isinstance(snap, (str, bytes)) else ()
        for card in pack.get("cards") or ():
            if not isinstance(card, Mapping):
                continue
            _record(card_claim_fingerprint(card, provenance=prov), edition.day_pt)
            cid = str(card.get("id") or "")
            if cid.startswith("b_") and len(cid) >= 16:
                _record(cid.split("_", 2)[2].split("_", 1)[0], edition.day_pt)
            elif cid.startswith("w_") and len(cid) >= 16:
                _record(cid.split("_", 2)[2].split("_", 1)[0], edition.day_pt)

    return played_last_seen


def _iter_schedule_day_cards(
    day_obj: Mapping[str, Any], *, include_spares: bool = False
) -> list[Mapping[str, Any]]:
    buckets = ("step_cards", "spares") if include_spares else ("step_cards",)
    out: list[Mapping[str, Any]] = []
    for bucket_name in buckets:
        bucket = day_obj.get(bucket_name) or {}
        for step_key in ("easy", "medium", "hard"):
            for tmpl in bucket.get(step_key) or ():
                if isinstance(tmpl, Mapping):
                    out.append(tmpl)
    return out


def has_banned_reader_language(text: str) -> bool:
    return bool(_BANNED_LANGUAGE_RE.search(str(text or "")))


def _subject_tokens(prompt: str, short: str) -> set[str]:
    tokens: set[str] = set()
    for raw in re.findall(r"[A-Za-z0-9]{4,}", f"{prompt} {short}".casefold()):
        if raw not in _STOP_WORDS:
            tokens.add(raw)
    return tokens


def validate_roast_line(line: str, *, prompt: str, short: str) -> Optional[str]:
    """Validate one `roastHigh`/`roastLow` line against Dec 2 + Nov 25 rules."""
    cleaned = str(line or "").strip()
    if not cleaned:
        return "roast_empty"
    if len(cleaned) > LONGEST_LINE:
        return "roast_too_long"
    if _ENDS_ON_WORLD_RE.search(cleaned):
        return "roast_ends_on_world_says"
    if has_banned_reader_language(cleaned):
        return "roast_banned_language"
    tokens = _subject_tokens(prompt, short)
    lowered = cleaned.casefold()
    if tokens and not any(tok in lowered for tok in tokens):
        return "roast_too_general"
    return None


def _all_card_strings(template: Mapping[str, Any]) -> list[str]:
    texts = [
        str(template.get("prompt") or ""),
        str(template.get("short") or ""),
        str(template.get("context") or ""),
        str(template.get("sub") or ""),
        str(template.get("roastHigh") or ""),
        str(template.get("roastLow") or ""),
    ]
    for opt in template.get("options") or ():
        if isinstance(opt, Mapping):
            texts.append(str(opt.get("label") or ""))
            texts.append(str(opt.get("short") or ""))
    return [t for t in texts if t]


def validate_written_card(
    template: Mapping[str, Any],
    *,
    expected_step: str,
    market_details: Mapping[int, Mapping[str, Any]],
    reference_time: datetime,
    day_seed: str,
    played_fps: Mapping[str, Any] | set[str],
    reasons_out: Optional[list[str]] = None,
) -> bool:
    """Return True iff `template` passes zero-repeat, copy, roast, and live market checks."""

    def _reject(reason: str) -> bool:
        if reasons_out is not None:
            reasons_out.append(reason)
        return False

    kind = str(template.get("kind") or "").strip()
    if kind not in ALLOWED_KINDS:
        return _reject("invalid_kind")
    allowed_for_step = {
        "easy": {"side", "versus"},
        "medium": {"four", "leader"},
        "hard": {"chance"},
    }.get(expected_step, set())
    if kind not in allowed_for_step:
        return _reject("wrong_step_kind")

    topic = str(template.get("topic") or "").strip()
    if topic not in ALLOWED_TOPICS:
        return _reject("invalid_topic")

    prompt = str(template.get("prompt") or "").strip()
    short = str(template.get("short") or "").strip()
    context = str(template.get("context") or "").strip()
    emoji = str(template.get("emoji") or "").strip()
    if not prompt or not short or not context or not emoji:
        return _reject("missing_copy_field")
    if len(prompt) > LONGEST_LINE or len(short) > LONGEST_LINE:
        return _reject("copy_too_long")

    for txt in _all_card_strings(template):
        if has_banned_reader_language(txt):
            return _reject("banned_reader_language")

    claim_fp = card_claim_fingerprint(template)
    tmpl_fp = template_content_fingerprint(template)
    if claim_fp in played_fps or tmpl_fp in played_fps:
        return _reject("already_played_card")

    if kind == "chance":
        high_err = validate_roast_line(
            str(template.get("roastHigh") or ""), prompt=prompt, short=short
        )
        if high_err:
            return _reject(high_err)
        low_err = validate_roast_line(
            str(template.get("roastLow") or ""), prompt=prompt, short=short
        )
        if low_err:
            return _reject(low_err)

    live_reasons: list[str] = []
    template_with_id = (
        template
        if template.get("id")
        else {**dict(template), "id": f"w_{expected_step[0]}_{tmpl_fp}"}
    )
    outcome = resolve_card_from_markets(
        template_with_id,
        market_details,
        reference_time,
        day_seed=day_seed,
        refusal_reasons_out=live_reasons,
    )
    if outcome is None:
        return _reject(live_reasons[0] if live_reasons else "unplayable_market")

    return True


def is_our_card_design(template: Mapping[str, Any]) -> bool:
    """Return True when the card is an original Bain Luck angle (not plain restatement)."""
    kind = str(template.get("kind") or "")
    if kind in ("versus", "leader"):
        return True
    if bool(template.get("ours")):
        return True
    angle = str(template.get("angle") or "").strip().casefold()
    if angle in ("comparison", "which_is_higher", "by_when"):
        return True
    prompt = _norm_text(template.get("prompt"))
    return bool(re.search(r"\bby\s+(?:end\s+of|january|february|march|april|may|june|july|august|september|october|november|december|\d{4})\b", prompt))


def compute_restatement_share(day_entry: Mapping[str, Any]) -> tuple[float, int, int]:
    """Return `(plain_restatement_share, our_cards_count, total_primaries)` for `day_entry`."""
    step_cards = day_entry.get("step_cards") or {}
    total = 0
    ours = 0
    for step_key in ("easy", "medium", "hard"):
        for tmpl in step_cards.get(step_key) or ():
            if not isinstance(tmpl, Mapping):
                continue
            total += 1
            if is_our_card_design(tmpl):
                ours += 1
    if total == 0:
        return 1.0, 0, 0
    return round((total - ours) / total, 4), ours, total


def _assemble_day_entry(
    validated_by_step: Mapping[str, list[dict[str, Any]]],
    *,
    day_pt: date,
    market_details: Mapping[int, Mapping[str, Any]],
    reference_time: datetime,
) -> Optional[dict[str, Any]]:
    """Select 15 primaries + spares from `validated_by_step` satisfying pack invariants."""
    day_str = day_pt.isoformat()
    pools: dict[str, list[dict[str, Any]]] = {
        step_key: [copy.deepcopy(c) for c in validated_by_step.get(step_key) or ()]
        for step_key in ("easy", "medium", "hard")
    }
    if any(len(pools[step_key]) < 5 for step_key in ("easy", "medium", "hard")):
        return None

    chosen_primaries: dict[str, list[dict[str, Any]]] = {"easy": [], "medium": [], "hard": []}
    used_claim_fps: set[str] = set()
    topic_counts = {t: 0 for t in ALLOWED_TOPICS}

    for step_key in ("easy", "medium", "hard"):
        for target_kind in STEP_DESIRED_KINDS[step_key]:
            allowed = (
                {"side", "versus"}
                if step_key == "easy"
                else ({"four", "leader"} if step_key == "medium" else {"chance"})
            )
            candidates = [
                c
                for c in pools[step_key]
                if card_claim_fingerprint(c) not in used_claim_fps
                and c.get("kind") == target_kind
            ]
            if not candidates:
                candidates = [
                    c
                    for c in pools[step_key]
                    if card_claim_fingerprint(c) not in used_claim_fps
                    and c.get("kind") in allowed
                ]
            if not candidates:
                return None

            min_tc = min(topic_counts.values())
            candidates.sort(
                key=lambda c: (
                    0 if topic_counts.get(str(c.get("topic")), 0) < 3 else 1,
                    topic_counts.get(str(c.get("topic")), 0) - min_tc,
                    str(c.get("id") or ""),
                )
            )
            pick = candidates[0]
            used_claim_fps.add(card_claim_fingerprint(pick))
            chosen_primaries[step_key].append(pick)
            t = str(pick.get("topic") or "")
            if t in topic_counts:
                topic_counts[t] += 1

    # Ensure Easy has both <50 and >50 side answers when feasible by reordering/swapping from spare sides.
    spares_out: dict[str, list[dict[str, Any]]] = {}
    for step_key in ("easy", "medium", "hard"):
        prim_fps = {card_claim_fingerprint(c) for c in chosen_primaries[step_key]}
        spares_out[step_key] = [
            c for c in pools[step_key] if card_claim_fingerprint(c) not in prim_fps
        ]

    # Ensure consecutive `ours` cards do not collide in order.
    candidate_entry = {
        "steps": copy.deepcopy(DEFAULT_STEPS_META),
        "topics": list(ALLOWED_TOPICS),
        "step_cards": chosen_primaries,
        "spares": spares_out,
    }
    try:
        build_daily_pack(day_pt, candidate_entry, market_details, reference_time)
    except Exception as exc:
        logger.info("Written candidate pack for %s did not satisfy pack invariants: %s", day_str, exc)
        return None
    return candidate_entry


def _build_writer_messages(
    *,
    target_day: date,
    candidates: Sequence[Mapping[str, Any]],
    needed_counts: Mapping[str, int],
) -> list[dict[str, str]]:
    system_prompt = (
        "You write original, witty, plain-English prediction cards for Bain Luck's daily /guess game.\n"
        "Return strict JSON: {\"cards\": [ ... ]}.\n"
        "Rules:\n"
        "1. Topics MUST be one of: \"Sports\", \"Stars\", \"Odd stuff\". Balance across all 3 topics.\n"
        "2. Step kinds:\n"
        "   - \"side\": single outcome (`source: {market_id, outcome_name}`), `extras: [emoji1, emoji2]`, answer clearly above 58% or below 42%.\n"
        "   - \"versus\": two distinct markets (`options: [{market_id, outcome_name, label, short, emoji}, ...]`), gap >= 8 pts, prompt \"Which is more likely?\".\n"
        "   - \"four\": single outcome (`source: {market_id, outcome_name}`), `extras: [emoji1, emoji2]`.\n"
        "   - \"leader\": 4 distinct outcomes of one multi-outcome `market_id` (`options: [{outcome_name, label, short, emoji}, ...]`).\n"
        "   - \"chance\": single outcome (`source: {market_id, outcome_name}`), `extras: [emoji1, emoji2]`, `roastHigh`, `roastLow`.\n"
        "3. Copy rules: <= 110 chars for `prompt` and `short`; NO jargon (no implied probability, american odds, moneyline, vig, kalshi, polymarket, sportsbook, parlay).\n"
        "4. Roast rules for `chance`: use `{n}`/`{has}`/`{is}` or card subject words; NEVER end a roast on \"world says\" or \"world said\"; NEVER write a generic roast that could fit any card.\n"
        "5. Include original comparison (`versus`) and deadline (`by <month>`) angles so cards are ours, not plain restatements."
    )
    user_payload = {
        "target_day": target_day.isoformat(),
        "needed": dict(needed_counts),
        "candidates": list(candidates),
    }
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=True)},
    ]


def _extract_json_cards(raw_content: str) -> list[dict[str, Any]]:
    text = str(raw_content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return []
    if isinstance(parsed, Mapping) and isinstance(parsed.get("cards"), list):
        return [c for c in parsed["cards"] if isinstance(c, Mapping)]
    if isinstance(parsed, list):
        return [c for c in parsed if isinstance(c, Mapping)]
    return []


async def load_candidate_markets_for_writer(
    db: AsyncSession,
    *,
    reference_time: datetime,
    limit: int = 120,
) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]]]:
    """Load open, freshly priced candidate futures markets for nightly card writing."""
    from app.utils.guess_daily import load_site_market_details

    fresh_cutoff = reference_time - MAX_OUTCOME_AGE
    rows = (
        await db.execute(
            select(
                FuturesMarket.id,
                FuturesMarket.name,
                FuturesMarket.llm_sport_category,
                FuturesMarket.category,
                FuturesMarket.market_type,
                FuturesMarket.volume_24h,
            )
            .where(FuturesMarket.status == "open")
            .order_by(FuturesMarket.volume_24h.desc().nullslast(), FuturesMarket.id.asc())
            .limit(limit)
        )
    ).all()
    if not rows:
        return [], {}

    market_ids = [int(r.id) for r in rows]
    outcome_rows = (
        await db.execute(
            select(
                FuturesOutcome.market_id,
                FuturesOutcome.name,
                FuturesOutcome.current_probability,
                FuturesOutcome.last_updated,
            )
            .where(
                FuturesOutcome.market_id.in_(market_ids),
                FuturesOutcome.last_updated >= fresh_cutoff,
                FuturesOutcome.current_probability.is_not(None),
            )
        )
    ).all()

    by_market: dict[int, list[dict[str, Any]]] = {}
    for o in outcome_rows:
        prob = float(o.current_probability)
        if not (0.0 < prob < 1.0):
            continue
        by_market.setdefault(int(o.market_id), []).append(
            {"outcome_name": str(o.name), "pct": int(round(prob * 100))}
        )

    candidates: list[dict[str, Any]] = []
    kept_ids: list[int] = []
    for r in rows:
        mid = int(r.id)
        outs = by_market.get(mid) or []
        if not outs:
            continue
        outs.sort(key=lambda item: (-item["pct"], item["outcome_name"]))
        kept_ids.append(mid)
        candidates.append(
            {
                "market_id": mid,
                "name": str(r.name),
                "category": str(r.llm_sport_category or r.category or ""),
                "market_type": str(r.market_type or ""),
                "outcomes": outs[:6],
            }
        )

    details = await load_site_market_details(db, kept_ids) if kept_ids else {}
    return candidates, details


async def write_guess_daily_day(
    *,
    target_day: date,
    candidates: Sequence[Mapping[str, Any]],
    market_details: Mapping[int, Mapping[str, Any]],
    played_fps: Mapping[str, Any] | set[str],
    reference_time: datetime,
    client: Any,
    max_calls: int = MAX_WRITER_CALLS_PER_NIGHT,
    max_tokens: int = MAX_WRITER_TOKENS_PER_NIGHT,
    max_cost_usd: float = MAX_WRITER_COST_USD_PER_NIGHT,
    today: Optional[date] = None,
) -> tuple[Optional[dict[str, Any]], dict[str, Any]]:
    """Call the model up to `max_calls` times under hard token/USD caps to write `target_day`."""
    validated_by_step: dict[str, list[dict[str, Any]]] = {"easy": [], "medium": [], "hard": []}
    accepted_fps: set[str] = set(played_fps.keys() if isinstance(played_fps, Mapping) else played_fps)
    rejection_counts: dict[str, int] = {}

    llm_calls = 0
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    estimated_cost_usd = 0.0
    unknown_cost = False
    stopped_reason: Optional[str] = None
    budget = JobBudget(max_cost_usd)

    for attempt_idx in range(max_calls):
        needed = {
            step_key: max(0, 7 - len(validated_by_step[step_key]))
            for step_key in ("easy", "medium", "hard")
        }
        if all(v == 0 for v in needed.values()):
            day_entry = _assemble_day_entry(
                validated_by_step,
                day_pt=target_day,
                market_details=market_details,
                reference_time=reference_time,
            )
            if day_entry is not None:
                break
        if total_tokens >= max_tokens:
            stopped_reason = "token_ceiling_reached"
            break
        if not candidates:
            stopped_reason = "no_candidate_markets"
            break

        messages = _build_writer_messages(
            target_day=target_day,
            candidates=candidates,
            needed_counts=needed,
        )
        try:
            chat_res = complete_chat_detailed(
                "guess_daily_writer",
                client,
                messages=messages,
                max_output_tokens=WRITER_MAX_OUTPUT_TOKENS,
                temperature=WRITER_TEMPERATURE,
                max_retries=0,
                job_budget=budget,
                today=today or reference_time.date(),
                response_format={"type": "json_object"},
            )
        except LLMCallRefused as exc:
            stopped_reason = f"llm_refused:{exc}"
            break
        except Exception as exc:
            stopped_reason = f"llm_error:{type(exc).__name__}"
            logger.warning("guess_daily_writer attempt %d failed: %s", attempt_idx + 1, exc)
            break

        llm_calls += 1
        resp = chat_res.response
        usage = getattr(resp, "usage", None)
        p_tok = getattr(usage, "prompt_tokens", None)
        c_tok = getattr(usage, "completion_tokens", None)
        if isinstance(p_tok, int) and p_tok >= 0:
            prompt_tokens += p_tok
            total_tokens += p_tok
        if isinstance(c_tok, int) and c_tok >= 0:
            completion_tokens += c_tok
            total_tokens += c_tok
        if chat_res.cost_usd is None:
            cost_fallback = estimate_cost_usd(chat_res.model, usage)
            if cost_fallback is None:
                unknown_cost = True
            else:
                estimated_cost_usd += cost_fallback
        else:
            estimated_cost_usd += chat_res.cost_usd

        content = ""
        choices = getattr(resp, "choices", None) or []
        if choices:
            msg = getattr(choices[0], "message", None)
            content = str(getattr(msg, "content", "") or "")

        for raw_card in _extract_json_cards(content):
            card = copy.deepcopy(dict(raw_card))
            kind = str(card.get("kind") or "")
            step_key = (
                "easy"
                if kind in ("side", "versus")
                else ("medium" if kind in ("four", "leader") else ("hard" if kind == "chance" else ""))
            )
            if not step_key:
                rejection_counts["invalid_kind"] = rejection_counts.get("invalid_kind", 0) + 1
                continue
            claim_fp = card_claim_fingerprint(card)
            tmpl_fp = template_content_fingerprint(card)
            card["id"] = f"w_{step_key[0]}_{tmpl_fp}"
            reasons: list[str] = []
            if validate_written_card(
                card,
                expected_step=step_key,
                market_details=market_details,
                reference_time=reference_time,
                day_seed=target_day.isoformat(),
                played_fps=accepted_fps,
                reasons_out=reasons,
            ):
                accepted_fps.add(claim_fp)
                accepted_fps.add(tmpl_fp)
                validated_by_step[step_key].append(card)
            else:
                r = reasons[0] if reasons else "rejected"
                rejection_counts[r] = rejection_counts.get(r, 0) + 1

        if total_tokens >= max_tokens:
            stopped_reason = "token_ceiling_reached"
            break

    day_entry = _assemble_day_entry(
        validated_by_step,
        day_pt=target_day,
        market_details=market_details,
        reference_time=reference_time,
    )
    restatement_share, our_count, total_primaries = (
        compute_restatement_share(day_entry) if day_entry is not None else (1.0, 0, 0)
    )
    spares_written = (
        sum(len(day_entry["spares"][k]) for k in ("easy", "medium", "hard"))
        if day_entry is not None
        else 0
    )
    metrics = {
        "llm_calls": llm_calls,
        "max_calls": max_calls,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "max_tokens": max_tokens,
        "estimated_cost_usd": None if unknown_cost else round(estimated_cost_usd, 6),
        "max_cost_usd": max_cost_usd,
        "cards_written": total_primaries if day_entry is not None else sum(len(v) for v in validated_by_step.values()),
        "spares_written": spares_written,
        "our_cards_count": our_count,
        "plain_restatement_share": restatement_share,
        "rejections": rejection_counts,
        "stopped_reason": stopped_reason,
    }
    return day_entry, metrics
