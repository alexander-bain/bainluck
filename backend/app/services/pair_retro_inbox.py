"""Call 465 / 459 retrospective blind practice batch (singles first, then pairs).

Isolated under ``label-pair-retro-<version>`` so grades never enter training
(``fun_night``, ``fun_choices``) or owner product flags (``fun_flag``, ``fun_pairs``).
Empty stays hidden: without a valid manifest meeting every all-or-nothing gate,
nothing is served or listed.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Collection, Mapping, Sequence

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesMarket, RankingGrade
from app.services import guess_ideas
from app.utils.daily_label_set import (
    is_placeholder_card_text,
    normalize_label_category,
)
from app.utils.fun_choices import _CHANCE
from app.utils.fun_label_batch import fun_item_key
from app.utils.outside_test_set import KEEP_FIX_DROP_CHOICES, KEEP_FIX_DROP_INSTRUCTIONS
from app.utils.unified_labeling import (
    SURFACE_LABEL_TRIAGE,
    _compare_card,
    _reader_card_side,
    _triage_card,
)

RETRO_PREFIX = "label-pair-retro-"
DEFAULT_MANIFEST_PATH = (
    Path(__file__).resolve().parents[2] / "data/labeling/pair_retro_459.json"
)
MAX_PAIRS = 11
MAX_SINGLES = 22

_VERSION_RE = re.compile(r"^v[1-9][0-9]*$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_ITEM_KEY_RE = re.compile(
    r"^retro:(v[1-9][0-9]*):([0-9a-f]{16}):(single|pair):([0-9a-f]{24})$"
)
_ALLOWED_DB_STATUSES = frozenset({"open", "closed", "settled"})

MarketKey = tuple[str, str]


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _pair_wording_sha256(left_title: str, right_title: str) -> str:
    """Bind both card titles in displayed order so any rewrite or swap drifts."""
    return _sha256_text(
        json.dumps([left_title.strip(), right_title.strip()], separators=(",", ":"))
    )


def _triple_wording_sha256(left: Mapping[str, Any], right: Mapping[str, Any]) -> str:
    """Bind both component identities (incl. market_id) and titles in displayed order."""
    payload = [
        [left["source"], left["external_id"], int(left["market_id"]), left["title"].strip()],
        [right["source"], right["external_id"], int(right["market_id"]), right["title"].strip()],
    ]
    return _sha256_text(json.dumps(payload, separators=(",", ":")))


def _single_id_token(source: str, external_id: str) -> str:
    return _sha256_text(json.dumps([source, external_id], separators=(",", ":")))[:24]


def _pair_id_token(left: MarketKey, right: MarketKey) -> str:
    return _sha256_text(json.dumps(sorted([left, right]), separators=(",", ":")))[:24]


def _assigned_membership_sha256(assigned_cases: Collection[Mapping[str, Any]]) -> str:
    """List-order-independent digest preserving displayed side order within each pair."""
    entries = []
    for case in assigned_cases:
        left = case["left"]
        right = case["right"]
        entries.append(
            [
                [
                    left["source"],
                    left["external_id"],
                    int(left["market_id"]),
                    left["title_sha256"],
                ],
                [
                    right["source"],
                    right["external_id"],
                    int(right["market_id"]),
                    right["title_sha256"],
                ],
            ]
        )
    entries.sort()
    return _sha256_text(json.dumps(entries, separators=(",", ":")))


def _item_wording_tag(role: str, id_token: str, triple_digest: str) -> str:
    """Derive an unlinkable per-item wording tag bound to the full triple digest."""
    return _sha256_text(f"retro-tag:{role}:{id_token}:{triple_digest}")[:16]


def _saved_wording_digest(served_card_json: Any) -> str | None:
    """Extract the issued wording digest from a stored ``RankingGrade.served_card_json``."""
    if not isinstance(served_card_json, Mapping):
        return None
    card = served_card_json.get("card")
    if not isinstance(card, Mapping):
        return None
    kind = served_card_json.get("kind")
    if kind == "keep_fix_drop":
        title = card.get("title")
        if not isinstance(title, str) or not title.strip():
            return None
        return _sha256_text(title.strip())
    if kind == "compare_pair":
        card_a = card.get("card_a")
        card_b = card.get("card_b")
        if not isinstance(card_a, Mapping) or not isinstance(card_b, Mapping):
            return None
        a_title = card_a.get("title")
        b_title = card_b.get("title")
        if (
            not isinstance(a_title, str)
            or not a_title.strip()
            or not isinstance(b_title, str)
            or not b_title.strip()
        ):
            return None
        return _pair_wording_sha256(a_title, b_title)
    return None


async def _load_issued_wording_digests(
    db: AsyncSession, batch_id: str
) -> tuple[dict[tuple[str, str], set[tuple[str, str | None]]], set[str], bool]:
    """Load saved triple+card digests and assignment pins (no grader/answer leak)."""
    expected_version = batch_id.removeprefix(RETRO_PREFIX)
    res = await db.execute(
        select(RankingGrade.item_key, RankingGrade.served_card_json).where(
            RankingGrade.surface == SURFACE_LABEL_TRIAGE,
            RankingGrade.slate_id == batch_id,
        )
    )
    issued: dict[tuple[str, str], set[tuple[str, str | None]]] = {}
    issued_memberships: set[str] = set()
    has_malformed = False
    for item_key, served_card_json in res.all():
        key = str(item_key or "")
        match = _ITEM_KEY_RE.fullmatch(key)
        if match is None or match.group(1) != expected_version:
            has_malformed = True
            continue
        _version, digest16, kind, id_token = match.groups()
        slot = (kind, id_token)
        issued.setdefault(slot, set()).add(
            (digest16, _saved_wording_digest(served_card_json))
        )
        if not isinstance(served_card_json, Mapping):
            has_malformed = True
        else:
            pin = served_card_json.get("retro_assignment_sha256")
            if not isinstance(pin, str) or _SHA256_RE.fullmatch(pin) is None:
                has_malformed = True
            else:
                issued_memberships.add(pin)
    return issued, issued_memberships, has_malformed


def is_reserved_market(source: str, external_id: str) -> bool:
    """Match Call 362 split (``fun_label_batch.fun_reserved``) for a component."""
    key = fun_item_key((source, external_id))
    return _sha256_text(key)[0] in "0123"


def is_reserved_pair(left: MarketKey, right: MarketKey) -> bool:
    """Match Call 362 split (``fun_label_batch.fun_reserved``) for a pair."""
    key = fun_item_key(left, right)
    return _sha256_text(key)[0] in "0123"


def single_item_key(
    version: str, source: str, external_id: str, triple_digest: str
) -> str:
    tok = _single_id_token(source, external_id)
    tag = _item_wording_tag("single", tok, triple_digest)
    return f"retro:{version}:{tag}:single:{tok}"


def pair_item_key(
    version: str, left: MarketKey, right: MarketKey, triple_digest: str
) -> str:
    tok = _pair_id_token(left, right)
    tag = _item_wording_tag("pair", tok, triple_digest)
    return f"retro:{version}:{tag}:pair:{tok}"


def load_manifest(path: Path | None = None) -> dict[str, Any] | None:
    """Return validated manifest shell or ``None`` when absent/invalid (fail closed)."""
    target = path if path is not None else DEFAULT_MANIFEST_PATH
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    version = raw.get("version")
    cases = raw.get("cases")
    if (
        not isinstance(version, str)
        or _VERSION_RE.fullmatch(version) is None
        or not isinstance(cases, list)
        or not cases
    ):
        return None
    return {"version": version, "cases": cases}


def _parse_component_identity(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    source = raw.get("source")
    external_id = raw.get("external_id")
    market_id = raw.get("market_id")
    if (
        not isinstance(source, str)
        or not source.strip()
        or not isinstance(external_id, str)
        or not external_id.strip()
        or type(market_id) is not int
        or market_id <= 0
    ):
        return None
    title = raw.get("title")
    title_hash = raw.get("title_sha256")
    clean_title = title.strip() if isinstance(title, str) and title.strip() else ""
    valid_title = (
        bool(clean_title)
        and isinstance(title_hash, str)
        and _SHA256_RE.fullmatch(title_hash) is not None
        and _sha256_text(clean_title) == title_hash
    )
    eligible_ok = (
        valid_title
        and raw.get("eligible") is True
        and raw.get("retired") is False
        and raw.get("active_game") is False
    )
    return {
        "source": source.strip(),
        "external_id": external_id.strip(),
        "market_id": market_id,
        "title": clean_title if valid_title else "",
        "title_sha256": title_hash if valid_title else "",
        "eligible_ok": eligible_ok,
    }


def _parse_case_identity(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    left = _parse_component_identity(raw.get("left"))
    right = _parse_component_identity(raw.get("right"))
    if left is None or right is None:
        return None
    left_ext = (left["source"], left["external_id"])
    right_ext = (right["source"], right["external_id"])
    if left_ext == right_ext or left["market_id"] == right["market_id"]:
        return None
    if (
        is_reserved_market(*left_ext)
        or is_reserved_market(*right_ext)
        or is_reserved_pair(left_ext, right_ext)
    ):
        return None
    eligible_ok = (
        raw.get("pair_eligible") is True
        and raw.get("pair_retired") is False
        and raw.get("pair_active_game") is False
        and left["eligible_ok"] is True
        and right["eligible_ok"] is True
    )
    return {"left": left, "right": right, "eligible_ok": eligible_ok}


def _matches_db_row(
    comp: dict[str, Any],
    row: tuple[int, str, str, str, str, str] | None,
    allowed_categories: list[str] | None,
) -> bool:
    if row is None:
        return False
    mid, source, external_id, name, status, raw_topic = row
    if (
        mid != comp["market_id"]
        or str(source or "").strip() != comp["source"]
        or str(external_id or "").strip() != comp["external_id"]
    ):
        return False
    if str(status or "").strip().lower() not in _ALLOWED_DB_STATUSES:
        return False
    if not isinstance(name, str):
        return False
    clean_name = name.strip()
    if (
        not clean_name
        or is_placeholder_card_text(clean_name)
        or _CHANCE.search(clean_name)
        or clean_name != comp["title"]
        or _sha256_text(clean_name) != comp["title_sha256"]
    ):
        return False
    category = normalize_label_category(raw_topic)
    if not category or (allowed_categories and category not in allowed_categories):
        return False
    return True


async def specs(
    db: AsyncSession,
    allowed_categories: list[str] | None,
    *,
    only: str | None = None,
    manifest_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Build at most one blind retrospective batch (singles first, then pairs)."""
    manifest = load_manifest(manifest_path)
    if manifest is None:
        return []
    version = manifest["version"]
    batch_id = f"{RETRO_PREFIX}{version}"
    if only is not None and only != batch_id:
        return []

    parsed_cases: list[dict[str, Any]] = []
    for raw_case in manifest["cases"]:
        parsed = _parse_case_identity(raw_case)
        if parsed is None:
            continue
        parsed_cases.append(parsed)

    if not parsed_cases:
        return []

    assigned_cases: list[dict[str, Any]] = []
    assigned_pairs: set[str] = set()
    assigned_components: set[MarketKey] = set()
    assigned_mids: set[int] = set()
    for case in parsed_cases:
        if len(assigned_cases) >= MAX_PAIRS:
            break
        left = case["left"]
        right = case["right"]
        left_ext = (left["source"], left["external_id"])
        right_ext = (right["source"], right["external_id"])
        pair_tok = _pair_id_token(left_ext, right_ext)
        if (
            pair_tok in assigned_pairs
            or left_ext in assigned_components
            or right_ext in assigned_components
            or left["market_id"] in assigned_mids
            or right["market_id"] in assigned_mids
        ):
            continue
        assigned_pairs.add(pair_tok)
        assigned_components.add(left_ext)
        assigned_components.add(right_ext)
        assigned_mids.add(left["market_id"])
        assigned_mids.add(right["market_id"])
        assigned_cases.append(case)
    assigned_triples = len(assigned_cases)

    market_ids: set[int] = set()
    for case in assigned_cases:
        if not case["eligible_ok"]:
            continue
        market_ids.add(case["left"]["market_id"])
        market_ids.add(case["right"]["market_id"])
    if not market_ids:
        return []

    res = await db.execute(
        select(
            FuturesMarket.id,
            FuturesMarket.source,
            FuturesMarket.external_id,
            FuturesMarket.name,
            FuturesMarket.status,
            FuturesMarket.llm_sport_category,
        ).where(FuturesMarket.id.in_(sorted(market_ids)))
    )
    by_mid: dict[int, tuple[int, str, str, str, str, str]] = {
        int(row[0]): (
            int(row[0]),
            row[1],
            row[2],
            row[3],
            row[4],
            row[5],
        )
        for row in res.all()
    }

    current_membership_sha256 = _assigned_membership_sha256(assigned_cases)

    issued_by_slot, issued_memberships, has_malformed = await _load_issued_wording_digests(
        db, batch_id
    )
    if has_malformed:
        return []
    if issued_memberships and issued_memberships != {current_membership_sha256}:
        return []

    assigned_slots: set[tuple[str, str]] = set()
    for case in assigned_cases:
        left = case["left"]
        right = case["right"]
        left_ext = (left["source"], left["external_id"])
        right_ext = (right["source"], right["external_id"])
        assigned_slots.add(("single", _single_id_token(*left_ext)))
        assigned_slots.add(("single", _single_id_token(*right_ext)))
        assigned_slots.add(("pair", _pair_id_token(left_ext, right_ext)))
    if any(slot not in assigned_slots for slot in issued_by_slot):
        return []

    admitted: list[dict[str, Any]] = []
    for case in assigned_cases:
        if not case["eligible_ok"]:
            continue
        left = case["left"]
        right = case["right"]
        left_ext = (left["source"], left["external_id"])
        right_ext = (right["source"], right["external_id"])
        left_tok = _single_id_token(*left_ext)
        right_tok = _single_id_token(*right_ext)
        pair_tok = _pair_id_token(left_ext, right_ext)
        if not _matches_db_row(left, by_mid.get(left["market_id"]), allowed_categories):
            continue
        if not _matches_db_row(right, by_mid.get(right["market_id"]), allowed_categories):
            continue
        t_digest = _triple_wording_sha256(left, right)
        left_tag = _item_wording_tag("single", left_tok, t_digest)
        right_tag = _item_wording_tag("single", right_tok, t_digest)
        pair_tag = _item_wording_tag("pair", pair_tok, t_digest)
        left_key = single_item_key(version, *left_ext, t_digest)
        right_key = single_item_key(version, *right_ext, t_digest)
        p_key = pair_item_key(version, left_ext, right_ext, t_digest)
        expected_slots = (
            (("single", left_tok), (left_tag, left["title_sha256"])),
            (("single", right_tok), (right_tag, right["title_sha256"])),
            (
                ("pair", pair_tok),
                (pair_tag, _pair_wording_sha256(left["title"], right["title"])),
            ),
        )
        if any(
            slot in issued_by_slot and issued_by_slot[slot] != {expected}
            for slot, expected in expected_slots
        ):
            continue
        admitted.append(
            {
                "left": left,
                "right": right,
                "left_key": left_key,
                "right_key": right_key,
                "pair_key": p_key,
            }
        )

    if not admitted:
        return []

    single_cards: list[dict[str, Any]] = []
    pair_cards: list[dict[str, Any]] = []
    for case in admitted:
        left = case["left"]
        right = case["right"]
        for comp, s_key in (
            (left, case["left_key"]),
            (right, case["right_key"]),
        ):
            item = _triage_card(
                item_key=s_key,
                title=comp["title"],
                headline=None,
                category="",
                date_line="",
                layout="bare",
                preview_rows=[],
                what_to_check=[],
                footer_note=None,
            )
            item["prompt"] = "Would this be fun to play?"
            single_cards.append(item)

        def _side(label: str, comp: dict[str, Any]) -> dict[str, Any]:
            return _reader_card_side(
                label=label,
                category="",
                eyebrow_date="",
                title=comp["title"],
                layout="bare",
                preview_rows=[],
            )

        p_item = _compare_card(
            item_key=case["pair_key"],
            prompt="Would these be fun together?",
            context_line="",
            card_a=_side("A", left),
            card_b=_side("B", right),
            what_to_check=[],
        )
        p_item["card"]["layout"] = "fun_pair"
        pair_cards.append(p_item)

    single_cards.sort(
        key=lambda it: hashlib.sha256(
            f"retro-single:{version}:{it['item_key']}".encode("utf-8")
        ).digest()
    )
    pair_cards.sort(
        key=lambda it: hashlib.sha256(
            f"retro-pair:{version}:{it['item_key']}".encode("utf-8")
        ).digest()
    )

    return [
        {
            "batch_id": batch_id,
            "surface": SURFACE_LABEL_TRIAGE,
            "question_kind": "keep_fix_drop",
            "title": "Pair check · singles then pairs",
            "short_label": "Pair check",
            "used_for": "Tests whether a pair feels more fun to play than either market alone.",
            "intro": (
                "Rate each market on its own first, then rate the pairs. "
                "Great and Keep stay separate."
            ),
            "instructions": list(KEEP_FIX_DROP_INSTRUCTIONS),
            "choices": [dict(c) for c in KEEP_FIX_DROP_CHOICES],
            "custom_mixer": "sequential",
            "allow_market_repeats": True,
            "skip_category_filter": True,
            "retro_triples": [
                [case["left_key"], case["right_key"], case["pair_key"]]
                for case in admitted
            ],
            "assigned_triples": assigned_triples,
            "assigned_membership_sha256": current_membership_sha256,
            "withdrawn_triples": max(0, assigned_triples - len(admitted)),
            "examples": [],
            "real_items": [*single_cards[:MAX_SINGLES], *pair_cards[:MAX_PAIRS]],
            "planted_items": [],
            "known_clean_items": [],
        }
    ]


_RAW_GRADE_TO_RETRO_BUCKET: dict[str, str] = {
    "great": "great",
    "keep": "plain_keep",
    "fix": "fix",
    "dull": "dull",
    "drop": "drop",
}


def _empty_retro_counts() -> dict[str, int]:
    return {
        "great": 0,
        "plain_keep": 0,
        "fix": 0,
        "dull": 0,
        "drop": 0,
    }


def summarize_retro_grades(
    batch_id: str,
    spec: Mapping[str, Any],
    decoded_rows: Sequence[Mapping[str, Any]],
    *,
    grader: str | None,
) -> dict[str, Any]:
    """Summarize one grader's retrospective answers with roles and Great vs plain Keep apart."""
    role_by_key: dict[str, str] = {
        str(it["item_key"]): (
            "pair" if it.get("kind") == "compare_pair" else "single"
        )
        for it in (spec.get("real_items") or ())
        if it.get("item_key")
    }
    clean_grader = str(grader or "").strip()
    answers_by_key: dict[str, str] = {}
    if clean_grader:
        ordered = sorted(
            decoded_rows,
            key=lambda row: (str(row.get("graded_at") or ""), int(row.get("id") or 0)),
        )
        for row in ordered:
            if str(row.get("grader") or "").strip() != clean_grader:
                continue
            item_key = str(row.get("item_key") or "")
            if item_key not in role_by_key or item_key in answers_by_key:
                continue
            raw_grade = str(row.get("grade") or "").strip().lower()
            if raw_grade in _RAW_GRADE_TO_RETRO_BUCKET:
                answers_by_key[item_key] = raw_grade

    total_counts = _empty_retro_counts()
    single_counts = _empty_retro_counts()
    pair_counts = _empty_retro_counts()
    for item_key, raw_grade in answers_by_key.items():
        bucket = _RAW_GRADE_TO_RETRO_BUCKET[raw_grade]
        total_counts[bucket] += 1
        if role_by_key[item_key] == "pair":
            pair_counts[bucket] += 1
        else:
            single_counts[bucket] += 1

    triples = list(spec.get("retro_triples") or ())
    active_triples = len(triples)
    total_triples = int(spec.get("assigned_triples", active_triples))
    withdrawn_triples = int(
        spec.get("withdrawn_triples", max(0, total_triples - active_triples))
    )
    complete_triples = sum(
        1
        for triple in triples
        if len(triple) == 3 and all(str(k) in answers_by_key for k in triple)
    )
    incomplete_triples = max(0, total_triples - complete_triples)
    return {
        "batch_id": batch_id,
        "grader": clean_grader or None,
        "counts": total_counts,
        "by_role": {"single": single_counts, "pair": pair_counts},
        "complete_triples": complete_triples,
        "incomplete_triples": incomplete_triples,
        "active_triples": active_triples,
        "withdrawn_triples": withdrawn_triples,
        "total_triples": total_triples,
    }


def singles_complete(
    spec: Mapping[str, Any], completed_keys: Collection[str]
) -> bool:
    """Return True iff every single card in ``spec`` is in ``completed_keys``."""
    single_keys = [
        str(it["item_key"])
        for it in (spec.get("real_items") or ())
        if it.get("item_key") and it.get("kind") != "compare_pair"
    ]
    if not single_keys:
        return False
    done = {str(k) for k in completed_keys}
    return all(k in done for k in single_keys)


def gate_payload_pairs(
    payload: dict[str, Any],
    spec: Mapping[str, Any],
    completed_keys: Collection[str],
) -> dict[str, Any]:
    """Withhold pair cards from client payloads until all singles are answered."""
    if singles_complete(spec, completed_keys):
        return payload
    return {
        **payload,
        "items": [
            it
            for it in (payload.get("items") or ())
            if it.get("kind") != "compare_pair"
        ],
    }


async def resolve(
    db: AsyncSession,
    request: Request | None,
    batch_id: str,
    allowed_categories: list[str] | None,
    *,
    manifest_path: Path | None = None,
) -> dict[str, Any]:
    """Resolve one versioned retrospective batch using existing assignment checks."""
    if request is not None and await guess_ideas.assigned(db, request):
        match = await specs(
            db,
            allowed_categories,
            only=batch_id,
            manifest_path=manifest_path,
        )
        if match:
            return match[0]
    raise HTTPException(status_code=404, detail="No current assignment.")
