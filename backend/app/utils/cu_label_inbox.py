"""Private Search and Discover exercises in the signed-in labeling inbox.

The producer supplies market evidence or verified past plays. No active game,
unpublished pack, answer sheet or reference label is part of the client model.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.utils.daily_label_set import LABEL_CATEGORY_LABELS
from app.utils.durable_state import checksum_payload as fingerprint
from app.utils.label_wording import has_label_text

PT = ZoneInfo("America/Los_Angeles")
ROOT = "label-inbox:"
SCHEMA = "cu-inbox/v1"
PLAN_KEY = "label-inbox:shared-terms"
PLAN_VERSION = "label-plan/v1"
SURFACE_TO_LEDGER_KIND = {
    "label_triage": "triage",
    "label_compare": "compare",
    "label_claim": "claim",
    "label_outside_100": "discover",
    "discover": "discover",
    "discover_groupings": "group",
}
PREFIX = "label-cu-"
SURFACE = "label_cu"
PASS = "label_cu_abstain"
PLAYED_UP = "label_cu_played_up"
PLAYED_DOWN = "label_cu_played_down"
REASONS = ("unknown_subject", "too_hard", "too_obvious", "confusing", "not_interesting")
KINDS = {
    "played": "Played cards",
    "lookup": "Search result",
    "search": "Search",
    "words": "Search wording",
    "group": "Collections",
    "visual": "Charts",
    "identity": "Subject matches",
    "fact": "Facts",
}
USES = {
    "played": "Your ratings help writers choose which game cards to make more of.",
    "lookup": "Your answers test whether Search finds the right first result.",
    "search": "Your choices help us compare ways to rank Search results.",
    "words": "This set tests how people ask for a market.",
    "group": "Your choices help editors pick and improve Discover collections.",
    "visual": "Your choices help us find the clearest way to show chances.",
    "identity": "Your answers help us catch markets linked to the wrong subject.",
    "fact": "Your answers check whether claims match the market record.",
}
MAIN = {
    "played": ("great", "good", "meh", "bad"),
    "lookup": ("fits", "nothing", "miss"),
    "search": ("a", "tie", "b"),
    "visual": ("a", "tie", "b"),
    "words": ("typed",),
    "group": ("keep", "fix", "dull", "drop"),
    "identity": ("true", "cant_tell", "false"),
    "fact": ("true", "cant_tell", "false"),
}
OTHER = ("skip", "neither")
CODES = ("shareable", "interesting", "neither")
COLLECTION_FIX = "Keep the idea, but change the wording."
OPTIONS = {
    "great": ("Great", "I want more like this."),
    "good": ("Good", "I enjoyed this one."),
    "meh": ("Meh", "It could be better."),
    "bad": ("Bad", "I would leave it out."),
    "preview": ("See first result", "Type your own search before seeing the result."),
    "a": ("A", "First option"),
    "tie": ("Tie", "Both work"),
    "b": ("B", "Second option"),
    "neither": ("Neither", "Both miss"),
    "typed": ("Save search", "Use your own words."),
    "skip": ("Skip", "Move on without judging."),
    "keep": ("Keep", "Good as it is."),
    "fix": ("Fix", COLLECTION_FIX),
    "dull": ("Dull", "Nothing wrong with it, but not interesting."),
    "drop": ("Drop", "Wrong or broken. Not worth fixing."),
    "true": ("True", "Supported"),
    "false": ("False", "Contradicted"),
    "cant_tell": ("Unsure", "Too little evidence"),
}
GUIDE = {
    "played": "Would you want to see more like this? Judge the card, not your score.",
    "lookup": "Type your own search first. Leave out personal details.",
    "words": "Use words you would actually type. Leave out personal details.",
    "visual": "Which makes the chances easiest to compare?",
    "search": "Which result would you want first? Choose Neither if both miss.",
    "group": f"Do these belong together? When you choose Fix, {COLLECTION_FIX.lower()}",
    "identity": "Judge the match only from the evidence shown.",
    "fact": "Judge the match only from the evidence shown.",
}
ACTIONS = {
    "played": {k: "Include in the next card writer review" for k in MAIN["played"]},
    "lookup": {
        "fits": "Check a first result that worked",
        "nothing": "Check when Search should show nothing",
        "miss": "Check a missed result",
    },
    "search": {
        "a": "Test the first result",
        "b": "Test the second result",
        "neither": "Check both search results",
    },
    "words": {"typed": "Test a new search phrasing"},
    "visual": {
        "a": "Test the first layout",
        "b": "Test the second layout",
        "neither": "Rework both layouts",
    },
    "group": {
        "keep": "Consider a collection for weekly review",
        "fix": "Revise a collection",
        "dull": "Review interest in a collection",
        "drop": "Set a collection aside",
    },
    "identity": {
        "true": "Verify a proposed match",
        "false": "Check a possible namesake",
        "cant_tell": "Look for stronger evidence",
    },
}


class Strict(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, strict=True, allow_inf_nan=False
    )


class Row(Strict):
    label: str = Field(min_length=1, max_length=200)
    percent: int = Field(ge=1, le=99)


class Panel(Strict):
    title: str = Field(min_length=1, max_length=360)
    rows: list[Row] = Field(default_factory=list, max_length=6)
    foot: str = Field(default="", max_length=250)

    @model_validator(mode="after")
    def distinct(self):
        if len({x.label.casefold() for x in self.rows}) != len(self.rows):
            raise ValueError("Repeated row")
        return self


class Exercise(Strict):
    purpose: Literal[
        "played", "words", "search", "lookup", "group", "visual", "identity", "fact"
    ]
    category: str
    source_day: str
    source: Literal["public_market", "completed_play"]
    refs: list[int] = Field(min_length=1, max_length=10)
    prompt: str = Field(min_length=1, max_length=320)
    panels: list[Panel] = Field(min_length=1, max_length=2)
    claim: str = Field(default="", max_length=300)
    # Server-only, in canonical order. Methods never appear on client cards.
    slate: str = Field(default="", max_length=64)
    rank: int = Field(default=0, ge=0, le=100)
    slate_size: int = Field(default=0, ge=0, le=100)
    family: str = Field(default="general", pattern=r"^[a-z][a-z0-9_-]{0,49}$")
    aliases: list[str] = Field(default_factory=list, max_length=100)
    methods: list[str] = Field(default_factory=list, max_length=2)
    expected: Literal["true", "false"] | None = None

    @model_validator(mode="after")
    def valid(self):
        k = self.purpose
        words = [self.prompt, self.claim]
        for panel in self.panels:
            words.extend([panel.title, panel.foot, *(r.label for r in panel.rows)])
        if any(word and not has_label_text(word) for word in words):
            raise ValueError("Missing card wording")
        if (
            self.category not in LABEL_CATEGORY_LABELS
            or min(self.refs) <= 0
            or len(set(self.refs)) != len(self.refs)
            or date.fromisoformat(self.source_day).isoformat() != self.source_day
        ):
            raise ValueError("Invalid sources")
        if (k == "played") != (self.source == "completed_play"):
            raise ValueError("Wrong source")
        if k == "played" and (
            self.family not in ("daily", "rodeo")
            or len(self.refs) != 1
            or len(self.aliases) != 1
            or not self.aliases[0].startswith("played:")
            or self.panels[0].rows
        ):
            raise ValueError("Missing played card evidence")
        if len(self.panels) != (2 if k == "search" else 1):
            raise ValueError("Wrong number of alternatives")
        if k in ("search", "group", "visual") and any(not p.rows for p in self.panels):
            raise ValueError("Missing recorded probability")
        if k == "group" and len(self.panels[0].rows) < 3:
            raise ValueError("Need a comparison set")
        if k == "visual" and len(self.panels[0].rows) < 2:
            raise ValueError("Need a comparison")
        if k == "search" and (
            self.panels[0] == self.panels[1]
            or len(set(self.methods)) != 2
            or any(not x or len(x) > 50 or x in OPTIONS for x in self.methods)
        ):
            raise ValueError("Need two distinct Search alternatives")
        if (self.slate or self.rank or self.slate_size) and not (
            k == "group" and self.slate and 1 <= self.rank <= self.slate_size
        ):
            raise ValueError("Missing original collection rank")
        if k != "search" and self.methods:
            raise ValueError("Unexpected methods")
        if (k == "fact") != (self.expected is not None) or (
            k in ("fact", "identity")
        ) != bool(self.claim):
            raise ValueError("Check key or claim misplaced")
        if k == "lookup" and self.panels[0].foot:
            raise ValueError("Only a scenario can precede a search")
        if k in ("fact", "identity", "words", "lookup") and self.panels[0].rows:
            raise ValueError("Do not hide supplied evidence")
        if k in ("words", "fact", "identity", "lookup") and len(self.refs) != 1:
            raise ValueError("Missing single source")
        if any(not x.strip() or len(x) > 300 for x in self.aliases):
            raise ValueError("Bad source alias")
        return self

    def canonical_id(self) -> str:
        if self.purpose == "played":
            return fingerprint([self.purpose, self.aliases[0]])
        # Changing the order in which sides are served must not create a new vote.
        fields = self.model_dump(
            exclude={
                "methods",
                "expected",
                "source_day",
                "family",
                "aliases",
                "slate",
                "rank",
                "slate_size",
            }
        )
        fields["refs"] = sorted(self.refs)
        fields["panels"] = sorted(fields["panels"], key=fingerprint)
        return fingerprint(fields)

    def evidence(self) -> list[str]:
        return sorted(set(self.aliases) | {f"m{ref}" for ref in self.refs})

    def binding(self) -> str:
        # Include presentation order, source day and producer methods in the repeat check.
        return fingerprint(self.model_dump())

    def choices(self) -> list[dict[str, str]]:
        main = ("preview",) if self.purpose == "lookup" else MAIN[self.purpose]
        if self.purpose == "group":
            # Never offer an answer that the shared triage codec cannot save.
            from app.utils.unified_labeling import (
                SURFACE_LABEL_TRIAGE,
                encode_label_grade,
            )

            main = tuple(v for v in main if encode_label_grade(SURFACE_LABEL_TRIAGE, v))
        extra = (
            ("neither", "skip") if self.purpose in ("visual", "search") else ("skip",)
        )
        return [
            dict(value=v, label=OPTIONS[v][0], hint=OPTIONS[v][1])
            for v in (*main, *extra)
        ]

    def item(self, key: str, position: int, flip: bool) -> dict:
        k = self.purpose

        def side(panel: Panel, layout: str = "rows") -> dict:
            return dict(
                title=panel.title,
                category=LABEL_CATEGORY_LABELS[self.category],
                eyebrow_date=self.source_day,
                layout=layout,
                footer_note=panel.foot,
                preview_rows=[r.model_dump() for r in panel.rows],
            )

        base = self.panels[0]
        if k in ("search", "visual"):
            kind = "compare_pair"
            a = side(base)
            b = side(self.panels[1]) if k == "search" else side(base, "bars")
            if flip:
                a, b = b, a
            card = dict(card_a=dict(a, label="A"), card_b=dict(b, label="B"))
        elif k in ("fact", "identity"):
            kind = "claim_truth"
            card = dict(
                title=base.title,
                category=LABEL_CATEGORY_LABELS[self.category],
                date_line=self.source_day,
                market_id=self.refs[0],
                rules_note=base.foot,
                outcomes=[],
                claim_text=self.claim,
            )
        else:
            kind = "keep_fix_drop" if k == "group" else "assigned_card"
            card = side(base)
            if k == "played":
                card["category"] = self.family.title()
            card["date_line"] = card.pop("eyebrow_date")
            card.update(headline=None, outcomes=[r.label for r in base.rows])
        return dict(
            item_key=key,
            position=position,
            kind=kind,
            prompt=self.prompt,
            choices=self.choices(),
            card=dict(card, what_to_check=[GUIDE[k]]),
        )


def normalize_vote(task: Exercise, answer: str, flip: bool) -> str:
    if task.purpose == "lookup":
        if answer not in (*MAIN["lookup"], "skip"):
            raise ValueError("A preview is not a vote")
        return answer
    if answer not in {x["value"] for x in task.choices()}:
        raise ValueError("Choice unavailable")
    if answer in ("a", "b"):
        methods = task.methods if task.purpose == "search" else ["rows", "bars"]
        return methods[int(answer == "b") ^ int(flip)]
    return answer


def grade_code(purpose: str, answer: str) -> tuple[str, str]:
    if answer in OTHER:
        return PASS, CODES[OTHER.index(answer)]
    if purpose == "group":
        from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE, encode_label_grade

        code = encode_label_grade(SURFACE_LABEL_TRIAGE, answer)
        if not code:
            raise ValueError("Collection choice unavailable")
        return SURFACE, code
    if purpose == "played":
        # Preserve four distinct outcomes without changing the three-code table.
        index = MAIN[purpose].index(answer)
        return (PLAYED_UP if index < 2 else PLAYED_DOWN), CODES[index % 2]
    return SURFACE, CODES[MAIN[purpose].index(answer)]


def new_book() -> dict:
    return dict(
        active=None,
        signals={},
        trials={},
        checks={},
        repeats={},
        credits=[],
        effects=[],
        payments=[],
        terms_draft=None,
        period=[],
        history=[],
        seen=[],
        exposed=[],
    )


def repeat_ready(book: dict, task: Exercise) -> bool:
    cid = task.canonical_id()
    original = book["signals"].get(cid)
    return bool(
        original
        and not original["rushed"]
        and original["status"] != "held"
        and original["binding"] == task.binding()
        and task.purpose in ("search", "group", "visual")
        and cid not in book["repeats"]
        and len(set(book["seen"][original["sequence"] :]) - {cid}) >= 10
    )


def _prior_evidence(book: dict) -> set[str]:
    # A hidden fact needs independent evidence, even if the earlier item was
    # skipped or the same source now has another ID. Older checks may only
    # have a market key. Deliberate preference repeats are handled separately.
    return set(book["exposed"]) | {f"m{ref}" for ref in book["checks"]}


RECENT_CARD_WINDOW = 5


def _recent_sources(book: dict) -> set[str]:
    """Include every member and alias from the last set and the recent card trail."""
    recent: set[str] = set()
    for trail_entry in (book.get("recent_trail") or ())[-RECENT_CARD_WINDOW:]:
        recent.update(str(s) for s in trail_entry if s)
    for row in (book.get("active") or {}).get("items", []):
        task = row["task"]
        recent.update(f"m{ref}" for ref in task["refs"])
        recent.update(task.get("aliases", []))
    return recent


def _fresh_first(tasks: list[Exercise], recent: set[str]) -> list[Exercise]:
    # Stable partition before positions and receipt keys are bound. A producer
    # with only returning sources must wait for a different opener.
    fresh, returning = [], []
    for task in tasks:
        (fresh if recent.isdisjoint(task.evidence()) else returning).append(task)
    return fresh + returning if fresh else []


def followup(
    book: dict,
    pool: list[Exercise],
    now: datetime,
    *,
    reserved: set[int],
    allowed: list[str] | None = None,
) -> list[Exercise]:
    """Pick from screened producer records only. Never manufacture a fact or its key."""
    seen = set(book["seen"])
    prior_evidence = _prior_evidence(book)
    blocked = {f"m{i}" for i in reserved}
    today = now.astimezone(PT).date()
    checks = sum(r["role"] == "check" for r in book["period"])
    repeats = sum(r["role"] == "repeat" and not r["rushed"] for r in book["period"])
    # Full checks take priority when independent examples are available.
    # Consistency replays screen training data only. They never affect pay.
    need = {
        "check": max(0, 10 - checks),
        "repeat": max(0, (3 if checks >= 10 else 5) - repeats),
        "new": 10,
    }
    selected = []
    recent = _recent_sources(book)
    pool = _fresh_first(pool, recent)
    for target in ("check", "repeat", "new"):
        for task in pool:
            if not need[target] or len(selected) == 10:
                break
            if allowed and task.category not in allowed:
                continue
            if (
                (
                    task.purpose == "played"
                    and date.fromisoformat(task.source_day) >= today
                )
                or date.fromisoformat(task.source_day) > today
                or blocked.intersection(task.evidence())
            ):
                continue
            cid = task.canonical_id()
            if cid in seen:
                if not repeat_ready(book, task):
                    continue
                role = "repeat"
            elif task.purpose == "fact":
                if prior_evidence.intersection(task.evidence()):
                    continue
                role = "check"
            else:
                role = "new"
            if role == target:
                selected.append(task)
                blocked.update(task.evidence())
                need[target] -= 1
    ordered = sorted(
        selected, key=lambda x: fingerprint([len(book["history"]), x.canonical_id()])
    )
    return _fresh_first(ordered, recent)


def assign(
    book: dict, uid: int, tasks: list[Exercise], now: datetime, *, reserved: set[int]
) -> str:
    """Trusted producer only. Make an immutable, account-specific round, never a public route."""
    if not 1 <= len(tasks) <= 10 or uid <= 0 or now.utcoffset() is None:
        raise ValueError("Invalid round")
    active = book["active"]
    if (
        active
        and len(active["done"]) < len(active["items"])
        and now < datetime.fromisoformat(active["expires"])
    ):
        raise ValueError("Unfinished round")
    prior_evidence = _prior_evidence(book)
    if any(t.purpose == "fact" and prior_evidence.intersection(t.evidence()) for t in tasks):
        raise ValueError("Repeated fact source")
    recent = _recent_sources(book)
    tasks = _fresh_first(tasks, recent)
    if not tasks:
        raise ValueError("Need a new source to start the next assignment")
    ids = [t.canonical_id() for t in tasks]
    if len(set(ids)) != len(tasks):
        raise ValueError("Repeated task in round")
    prior = set(book["seen"])
    used = set()
    day = now.astimezone(PT).date()
    rows = []
    for i, (task, cid) in enumerate(zip(tasks, ids, strict=True), 1):
        evidence = set(task.evidence())
        if (
            evidence & (used | {f"m{ref}" for ref in reserved})
            or date.fromisoformat(task.source_day) > day
            or (task.purpose == "played" and date.fromisoformat(task.source_day) == day)
        ):
            raise ValueError("Unavailable source")
        used.update(evidence)
        previous = book["signals"].get(cid)
        if cid in prior and not repeat_ready(book, task):
            raise ValueError("Already answered or changed on repeat")
        raw = task.model_dump()
        key = fingerprint([uid, len(book["history"]), i, cid])
        flip = not previous["flip"] if previous else int(key[0], 16) % 2 == 1
        rows.append(dict(key=key, task=raw, flip=flip, repeat=bool(previous)))
    batch = PREFIX + fingerprint([uid, [r["key"] for r in rows]])[:32]
    book["active"] = dict(
        batch=batch,
        expires=(now + timedelta(hours=48)).isoformat(),
        items=rows,
        done={},
        last_at=now.isoformat(),
    )
    if recent.intersection(used):
        book["active"]["returning_sources"] = True
    book["history"].append(batch)
    book["exposed"] = sorted(set(book["exposed"]) | used)
    trail = list(book.get("recent_trail") or [])
    for row in rows:
        t = row["task"]
        trail.append([f"m{ref}" for ref in t["refs"]] + list(t.get("aliases", [])))
    book["recent_trail"] = trail[-RECENT_CARD_WINDOW:]
    return batch


def visible(book: dict, allowed: list[str] | None, now: datetime) -> bool:
    active = book["active"]
    if not active or now >= datetime.fromisoformat(active["expires"]):
        return False
    try:
        for row in active["items"]:
            Exercise.model_validate(row["task"])
    except ValueError:
        # A stored round with rejected wording must not be renumbered or served.
        return False
    if any(
        r["task"]["purpose"] == "played"
        and date.fromisoformat(r["task"]["source_day"]) >= now.astimezone(PT).date()
        for r in active["items"]
    ):
        return False
    # Recheck on list, detail, answer and summary. A changed restriction must
    # never renumber a position or turn a hidden item into a visible one.
    return not allowed or all(r["task"]["category"] in allowed for r in active["items"])


def spec(book: dict, *, text_enabled: bool = False) -> dict:
    a = book["active"]
    items = [
        Exercise.model_validate(r["task"]).item(r["key"], i, r["flip"])
        for i, r in enumerate(a["items"], 1)
    ]
    # An old round may contain a retired text task. Preserve its position for
    # skip and resume without advertising an action the server will refuse.
    guidance = dict(GUIDE)
    if not text_enabled:
        guidance["words"] = "Text collection is off. Skip this card to continue."
        for item, row in zip(items, a["items"], strict=True):
            if row["task"]["purpose"] == "words":
                item["choices"] = [c for c in item["choices"] if c["value"] == "skip"]
                item["prompt"] = guidance["words"]
                item["card"]["what_to_check"] = [guidance["words"]]
    # The guide on a resumed set must explain the next card, even when the
    # previous one required a different kind of answer.
    current = next((i for i in items if i["item_key"] not in a["done"]), items[0])
    purposes = list(dict.fromkeys(row["task"]["purpose"] for row in a["items"]))
    primary = [k for k in purposes if k != "fact"] or purposes
    title = KINDS[primary[0]] if len(primary) == 1 else "Assigned reviews"
    used_for = (
        USES[primary[0]]
        if len(primary) == 1
        else "Your answers help us review " + ", ".join(KINDS[k] for k in primary) + "."
    )
    if primary == ["words"] and len(a["done"]) == len(items) and not round_summary(book)["answered_count"]:
        used_for += " No wording was submitted."
    intro = "Use the evidence on each card. Skip anything you cannot judge."
    if a.get("returning_sources"):
        intro += " Some markets from your previous set appear again."
    if any(row["repeat"] for row in a["items"]):
        intro += " You may see a card from an earlier set again to check consistency."
    return dict(
        batch_id=a["batch"],
        title=title,
        short_label=title,
        used_for=used_for,
        intro=intro,
        instructions=[intro, *dict.fromkeys(guidance[k] for k in purposes)],
        surface=SURFACE,
        question_kind=current["kind"],
        choices=current["choices"],
        examples=[],
        custom_mixer="sequential",
        real_items=items,
    )


def round_summary(book: dict) -> dict:
    """Scope feedback to this set. Abstentions finish a card but make no claim."""
    active = book["active"]
    done = active["done"]
    skipped = sum(value == fingerprint(["skip", None]) for value in done.values())
    result = dict(
        done_count=len(done), answered_count=len(done) - skipped, skipped_count=skipped
    )
    if len(done) != len(active["items"]):
        return result
    facts = []
    for row in active["items"]:
        task = row["task"]
        if task["purpose"] == "fact":
            hit = book["checks"].get(str(task["refs"][0]))
            if hit is not None:
                facts.append(hit)
    result["check_score"] = dict(
        checks_correct=sum(facts),
        checks_total=len(facts),
        accuracy_pct=round(100 * sum(facts) / len(facts)) if facts else None,
    )
    return result


def count(values) -> dict:
    values = list(values)
    return {"correct": sum(values), "total": len(values)}


def _review_period(book: dict) -> None:
    """Check whether feedback may inform a ranking trial. No ledger access."""

    window = book["period"]
    facts = count(row["correct"] for row in window if row["role"] == "check")
    repeats = count(
        row["correct"]
        for row in window
        if row["role"] == "repeat" and not row["rushed"]
    )
    required = 5 if facts["total"] < 10 else 3
    if facts["total"] < 5 or repeats["total"] < required:
        return
    # Do not send uncertain examples to the learner. This is independent of
    # any compensation and it never assigns a financial weight.
    clean = (
        facts["correct"] == facts["total"]
        and repeats["correct"] == repeats["total"]
        and not any(r["role"] == "check" and r["rushed"] for r in window)
    )
    for row in window:
        if row["role"] == "real":
            signal = book["signals"][row["id"]]
            signal["status"] = "reviewed" if clean and not row["rushed"] else "held"
    book["period"] = []


def answer(
    book: dict,
    *,
    position: int,
    key: str,
    value: str,
    note: str | None,
    elapsed_ms: int | None,
    now: datetime,
    preview_receipt: str | None = None,
    preview: dict | None = None,
    played_reason: str | None = None,
) -> tuple[str, str] | None:
    """Return a grade for the same transaction, or no write on an identical retry."""
    active = book["active"]
    if not 1 <= position <= len(active["items"]):
        raise ValueError("Invalid position")
    row = active["items"][position - 1]
    if key != row["key"]:
        raise ValueError("Stale assignment")
    task = Exercise.model_validate(row["task"])
    cid = task.canonical_id()
    purpose = task.purpose
    vote = normalize_vote(task, value, row["flip"])
    code = grade_code(purpose, value)
    if (value == "typed" and (not note or not note.strip() or len(note) > 150)) or (
        value == "skip" and note
    ):
        raise ValueError("Invalid search or skip")
    lookup = purpose == "lookup" and value != "skip"
    if purpose == "lookup" and note is not None:
        raise ValueError("Search feedback never carries text")
    if lookup != bool(preview_receipt) or (preview is not None and not lookup):
        raise ValueError("Unexpected or missing preview")
    if played_reason is not None and (
        purpose != "played"
        or value not in ("meh", "bad")
        or played_reason not in REASONS
    ):
        raise ValueError("Reason unavailable")
    if purpose == "played" and (
        note is not None
        or date.fromisoformat(task.source_day) >= now.astimezone(PT).date()
    ):
        raise ValueError("Invalid played card")
    receipt = fingerprint(
        [
            value,
            (
                played_reason
                if purpose == "played"
                else preview_receipt if lookup else note
            ),
        ]
    )
    if key in active["done"]:
        if active["done"][key] != receipt:
            raise ValueError("Already answered")
        return None
    if position != len(active["done"]) + 1:
        raise ValueError("Resume at the next unfinished item")
    if lookup and (not preview or (vote == "fits" and preview["first_id"] is None)):
        raise ValueError("Missing result")
    real_time = now - datetime.fromisoformat(active["last_at"])
    rushed = not elapsed_ms or elapsed_ms < 1000 or real_time < timedelta(seconds=1)
    day = now.astimezone(PT).date().isoformat()
    active["last_at"] = now.isoformat()
    active["done"][key] = receipt
    book["seen"].append(cid)
    period = book["period"]
    if (purpose == "fact" or row["repeat"]) and vote == "skip":
        # Abstaining is neither evidence for nor against a suggested change.
        if purpose == "fact":
            book["checks"][str(task.refs[0])] = None
        else:
            book["repeats"][cid] = None
        # The learner still needs independent evidence.
    elif purpose == "fact":
        correct = vote == task.expected
        book["checks"][str(task.refs[0])] = correct
        # The checks map has no reliable chronology. Start with the first new
        # scored answer and keep only two completed counts and a partial count.
        blocks = book.setdefault("fact_blocks", dict(size=0, right=0, complete=[]))
        blocks["size"] += 1
        blocks["right"] += int(correct)
        if blocks["size"] == 10:
            blocks["complete"] = [*blocks["complete"][-1:], blocks["right"]]
            blocks["size"] = blocks["right"] = 0
        period.append(dict(role="check", correct=correct, rushed=rushed))
    elif row["repeat"]:
        correct = vote == book["signals"][cid]["vote"]
        book["repeats"][cid] = correct
        period.append(dict(role="repeat", correct=correct, rushed=rushed))
    elif vote != "skip":
        s = dict(
            day=day,
            sequence=len(book["seen"]),
            purpose=purpose,
            binding=task.binding(),
            methods=task.methods,
            family=task.family,
            slate=task.slate,
            rank=task.rank,
            slate_size=task.slate_size,
            evidence=task.evidence(),
            rushed=rushed,
            flip=row["flip"],
            refs=task.refs,
            vote=vote,
            choice=value,
            key=key,
            batch=active["batch"],
            status="held" if rushed else "pending",
            category=task.category,
            position=position,
        )
        if purpose == "played":
            s.update(played_reason=played_reason, source_day=task.source_day)
        if lookup:
            s["lookup"] = preview
        book["signals"][cid] = s
        period.append(dict(role="real", id=cid, rushed=rushed))
        action = ACTIONS[purpose].get(value)
        if action and not rushed:
            book["effects"].append(dict(id=cid, stage="proposed", text=action))
    if len(active["done"]) == len(active["items"]):
        _review_period(book)
    return code


def _trial_feedback(book: dict) -> tuple[dict[str, int], set[str]]:
    """Count frozen tests and retire comparisons that no trial still needs."""
    counts = dict(kept=0, discarded=0, waiting=0, excluded=0)
    discarded: set[str] = set()
    waiting: set[str] = set()
    for key, trial in book.get("trials", {}).items():
        spec = trial["spec"]
        if fingerprint(spec) != key:
            # A changed specification cannot substantiate a progress claim.
            return {}, set()
        result = trial.get("result")
        if result is None:
            counts["waiting"] += 1
            waiting.update(spec["votes"])
        elif result.get("decision") == "keep":
            counts["kept"] += 1
        elif result.get("decision") == "discard":
            if result.get("reason") == "reused source or alias":
                counts["excluded"] += 1
            else:
                counts["discarded"] += 1
            # Collection work and requests to review both alternatives can
            # still be pending independently of a ranking experiment.
            if spec["kind"] in ("search", "visual"):
                discarded.update(
                    cid for cid, vote in spec["votes"].items() if vote != "neither"
                )
        else:
            return {}, set()
    return counts, discarded - waiting


def progress(
    book: dict, uid: int, label: str, today: date, *, can_record: bool = False
) -> dict:
    from app.utils.label_credit import earnings

    estimate = token = None
    # Old experimental points and draft settings are not confirmed balances.
    credits = book["credits"]
    if credits and all("cents" in row for row in credits):
        last = book["payments"][-1] if book["payments"] else {}
        if last and "through_cents" not in last:
            raise ValueError("Unrecognized payment history")
        if len({r["id"] for r in credits}) != len(credits):
            raise ValueError("Duplicate ledger entry")
        useful = {x["id"] for x in book["effects"] if x["stage"] == "verified"}
        rows = [
            dict(
                cents=r["cents"], day=r["day"], kind=r["kind"], useful=r["id"] in useful
            )
            for r in credits
        ]
        estimate = earnings(
            rows,
            paid_cents=last.get("through_cents", 0),
            last_paid_at=last.get("at"),
            today=today,
        )
        if can_record and estimate["unpaid"]["cents"] > 0:
            token = fingerprint(
                [uid, label, estimate["all_time"], estimate["unpaid"], last]
            )
    verified = [x for x in book["effects"] if x["stage"] == "verified"]
    counts, discarded = _trial_feedback(book)
    done = {x["id"] for x in verified} | discarded
    planned = [
        x
        for x in book["effects"]
        if x["stage"] == "proposed"
        and x["id"] not in done
        and book["signals"][x["id"]]["status"] != "held"
    ]

    def distinct_text(items, limit):
        return [
            dict(stage=stage, text=text)
            for stage, text in list(
                dict.fromkeys((x["stage"], x["text"]) for x in reversed(items))
            )[:limit]
        ]

    actions = distinct_text(verified, 4) + distinct_text(planned, 3)
    statuses = Counter(x["status"] for x in book["signals"].values())
    result = dict(
        label=label,
        facts=count(x for x in book["checks"].values() if x is not None),
        consistency=count(x for x in book["repeats"].values() if x is not None),
        pending=statuses["pending"],
        held=statuses["held"],
        effects=actions,
        earnings=estimate,
        settlement_id=token,
    )
    blocks = book.get("fact_blocks", {}).get("complete", [])
    if not can_record and len(blocks) == 2:
        result["fact_windows"] = dict(previous=blocks[0], recent=blocks[1])
    if not can_record and book.get("trials") and counts:
        result["trial_counts"] = counts
    return result


def settle(
    book: dict, uid: int, label: str, token: str, owner: int, now: datetime
) -> bool:
    """Record a previously made full payment, never initiate one."""
    if owner <= 0 or owner == uid or not token:
        raise ValueError("Invalid owner")
    if any(x["receipt"] == token for x in book["payments"]):
        return False
    current = progress(book, uid, label, now.astimezone(PT).date(), can_record=True)
    if not token or current["settlement_id"] != token:
        raise ValueError("Stale balance")
    amount = current["earnings"]["unpaid"]
    book["payments"].append(
        dict(
            at=now.isoformat(),
            through_cents=current["earnings"]["all_time"]["cents"],
            amount=amount,
            receipt=token,
            recorded_by="owner",
        )
    )
    return True
