"""#13551: two sentences say why a collection's top sits above its bottom.

They rest on facts we hold, they are written offline, and they are gone the moment the
order changes. Every name and number is invented. Nothing reads a clock or a network.
"""

import ast
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from app.utils import roundup_containers as rc
from app.utils.comparison_caption import Hidden, live_rows, why_hidden
from app.utils.comparison_caption_writer import (
    Facts,
    NoCaption,
    Problem,
    Reason,
    Record,
    Sheet,
    build_sheet,
    check_draft,
    say,
    write_caption,
)
from app.utils.grouping_captions import compose_container_caption
from scripts import write_comparison_captions as job

BACKEND = Path(__file__).resolve().parents[1]
SAVED = BACKEND / "tests" / "fixtures" / "comparison_captions_13551.json"
TWELVE = json.loads(SAVED.read_text(encoding="utf-8"))["collections"]
NOW = datetime(2020, 6, 1, 12, tzinfo=UTC)


def _rows(*members):
    return [
        {"outcome_id": number, "label": name, "rendered_percent": chance}
        for number, (name, chance) in enumerate(members, start=1)
    ]


FILMS = _rows(("Cedar Tide", 58), ("Harbor Song", 25), ("The Long Field", 8))
TEAMS = _rows(("Comets", 96), ("Harbors", 88), ("Owls", 21), ("Larks", 7))
GAMES = [(24, 32), (22, 32), (12, 31), (8, 32)]


def _records(games=GAMES, *, league="sample", age=timedelta(hours=6)):
    return {
        str(number): Record(won, played, NOW - age, league)
        for number, (won, played) in enumerate(games, start=1)
    }


def _sheet(rows, facts, title="Sample"):
    sheet = build_sheet(title, rows, facts, now=NOW)
    assert isinstance(sheet, Sheet), sheet
    return sheet


# ── What it can say, and what it will not ───────────────────────────────────


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    out = tmp_path_factory.mktemp("captions") / "report.json"
    job.main(["--source-file", str(SAVED), "--out", str(out)])
    return json.loads(out.read_text(encoding="utf-8"))


@pytest.mark.parametrize("item", TWELVE, ids=lambda item: item["slug"])
def test_twelve_collections(report, item):
    answer = report["collections"][item["slug"]]
    said = answer["caption"] and answer["caption"]["commentary"]
    assert said == item.get("says")
    assert answer["why_not"] == item.get("why_not")
    assert answer.get("draft_problems") == item.get("draft_problems")
    assert answer["facts"]
    if said:
        # What the job writes is what a page would show for the same rows.
        shown = compose_container_caption(answer, members=item["rows"], now=NOW)
        assert shown["commentary"] == said
        assert shown["figures"] == []
        assert shown["order"]["leaders"] == answer["caption"]["leaders"]


def test_the_report_says_what_it_did(report):
    assert report["with_caption"] == 7
    assert (report["model_cost_usd"], report["failed"]) == (0, [])


@pytest.mark.parametrize(
    ("rows", "facts", "why_not"),
    [
        (TEAMS, Facts(records=_records(GAMES[:3])), NoCaption.NO_RECORD),
        (
            TEAMS,
            Facts(records=_records([(3, 4), (3, 4), (1, 4), (0, 4)])),
            NoCaption.FEW_GAMES,
        ),
        (TEAMS, Facts(records=_records(age=timedelta(days=3))), NoCaption.OLD_RECORDS),
        (
            TEAMS,
            Facts(records={**_records(), "4": Record(8, 32, NOW, "another")}),
            NoCaption.TWO_LEAGUES,
        ),
        (
            _rows(("Comets", 52), ("Harbors", 49), ("Owls", 45), ("Larks", 41)),
            Facts(records=_records()),
            NoCaption.NO_GAP,
        ),
        # One member that we would not even name breaks the pattern. Then the records
        # do not explain the order, and a caption that left it out would mislead.
        (
            _rows(("Comets", 96), ("Harbors", 88), ("Finches", 70), ("Owls", 9)),
            Facts(records=_records([(24, 32), (22, 32), (9, 32), (12, 32)])),
            NoCaption.RECORDS_DISAGREE,
        ),
        # The rows add up to 91, but the whole market does not leave the rest under half.
        (FILMS, Facts(one_winner_total=112), NoCaption.NOBODY_LEADS),
        (
            _rows(("Team One", 53), ("Team Two", 41), ("Tie", 6)),
            Facts(one_winner_total=100),
            NoCaption.NOBODY_LEADS,
        ),
        (
            _rows(("Other", 70), ("Cedar Tide", 20), ("Harbor Song", 5)),
            Facts(one_winner_total=99),
            NoCaption.NO_NAME,
        ),
        (
            _rows(("Parlay", 70), ("Cedar Tide", 20), ("Harbor Song", 5)),
            Facts(one_winner_total=99),
            NoCaption.HOUSE_RULES,
        ),
        (
            _rows(
                ("By March 31, 2020", 40),
                ("By June 30, 2020", 35),
                ("By July 31, 2020", 60),
            ),
            Facts(),
            NoCaption.OUT_OF_ORDER,
        ),
        (FILMS[:1], Facts(one_winner_total=99), NoCaption.TOO_FEW),
        (FILMS, Facts(), NoCaption.NO_REASON),
    ],
)
def test_no_caption_without_a_reason_we_hold(rows, facts, why_not):
    answer = write_caption("Sample", rows, facts, now=NOW)
    assert (answer["caption"], answer["why_not"]) == (None, why_not.value)


# ── The check on a draft ────────────────────────────────────────────────────

FILM = _sheet(FILMS, Facts(one_winner_total=99))
TEAM = _sheet(TEAMS, Facts(records=_records()))
SHEETS = [
    FILM,
    TEAM,
    *(
        _sheet(item["rows"], Facts(), item["title"])
        for item in TWELVE
        if item["slug"] in ("bridge-opens", "goals-this-season", "show-length")
    ),
]


def test_the_plain_words_pass_their_own_check():
    assert {sheet.reason for sheet in SHEETS} == set(Reason)
    for sheet in SHEETS:
        assert check_draft(say(sheet), sheet) == ()
        for other in SHEETS:
            if other is not sheet:
                assert check_draft(say(sheet), other), (sheet.reason, other.reason)


@pytest.mark.parametrize(
    ("sheet", "draft"),
    [
        (
            FILM,
            (
                "Only one of them can win, and more than half of the chance is with Cedar "
                "Tide. So that leaves less than half for the others."
            ),
        ),
        (
            TEAM,
            (
                "Owls and Larks won a smaller share of their games than Comets and Harbors. "
                "Their places here match their records."
            ),
        ),
    ],
)
def test_a_draft_may_use_other_words_for_the_same_facts(sheet, draft):
    assert check_draft(draft, sheet) == ()


HALF = "That leaves less than half for the others."
MATCH = "Their places here match their records."


@pytest.mark.parametrize(
    ("sheet", "draft", "problem"),
    [
        (FILM, "", Problem.NOT_TWO_SENTENCES),
        (FILM, HALF, Problem.NOT_TWO_SENTENCES),
        (FILM, f"Only one can win. {HALF} {HALF}", Problem.NOT_TWO_SENTENCES),
        (FILM, f"Can only one win? {HALF}", Problem.NOT_TWO_SENTENCES),
        (FILM, f"Only one can win, at 58%. {HALF}", Problem.NUMBER),
        (FILM, f"Only one can win, and seven tried. {HALF}", Problem.NUMBER),
        (FILM, f"Only one can win, and it is the favorite. {HALF}", Problem.BETTING),
        (FILM, f"Only one can win, at -140. {HALF}", Problem.BETTING),
        (FILM, f"Only one can win this question. {HALF}", Problem.BANNED_WORD),
        (FILM, f"Only one can win on this venue. {HALF}", Problem.BANNED_WORD),
        (FILM, f"Only one can win, not Marlow Bay. {HALF}", Problem.NAME),
        # A made-up cause, in a place where "because" by itself would be allowed.
        (
            FILM,
            (
                "More than half of the chance sits with Cedar Tide because critics loved "
                f"it. {HALF}"
            ),
            Problem.CAUSE,
        ),
        # A true fact on the wrong name.
        (FILM, f"More than half of the chance sits with Harbor Song. {HALF}", None),
        (
            TEAM,
            (
                "Owls and Larks won a bigger share of their games than Comets and Harbors. "
                f"{MATCH}"
            ),
            None,
        ),
        (
            TEAM,
            (
                "Comets and Owls won a bigger share of their games than Harbors and Larks. "
                f"{MATCH}"
            ),
            None,
        ),
        # A record goes with the order. It does not prove it.
        (
            TEAM,
            (
                "Comets and Harbors won a bigger share of their games than Owls and Larks. "
                "That is why their places here match their records."
            ),
            Problem.CAUSE,
        ),
        (
            TEAM,
            (
                "Comets and Harbors won a bigger share of their games than Owls and Larks "
                f"after a coaching change. {MATCH}"
            ),
            Problem.CAUSE,
        ),
        (TEAM, f"Comets lead. {MATCH}", Problem.NOTHING_PROVED),
        # Nothing may be slipped in as a sign, or as the check's own mark for a name.
        (FILM, f"Only one can win \U0001f3c6. {HALF}", Problem.FACT),
        (FILM, f"Only one can win (sorry). {HALF}", Problem.FACT),
        (FILM, f"More than half of the chance sits with [[0]]. {HALF}", Problem.FACT),
        (
            FILM,
            f"Only one can win. No more than half goes to Harbor Song. {HALF}",
            None,
        ),
        (FILM, f"Only {'very ' * 60}one can win. {HALF}", Problem.TOO_LONG),
    ],
)
def test_a_draft_that_says_more_than_we_hold_is_refused(sheet, draft, problem):
    problems = check_draft(draft, sheet)
    assert problems
    assert problem is None or problem in problems


def test_a_refused_draft_leaves_the_plain_words_and_says_what_was_wrong():
    facts = Facts(one_winner_total=99)
    bad = write_caption(
        "Sample", FILMS, facts, now=NOW, draft="Cedar Tide has the best cast. It wins."
    )
    assert bad["caption"]["commentary"] == say(FILM)
    assert bad["draft_problems"]
    words = f"Only one can win, and more than half of the chance sits with Cedar Tide. {HALF}"
    good = write_caption("Sample", FILMS, facts, now=NOW, draft=words)
    assert (good["caption"]["commentary"], good["draft_problems"]) == (words, [])


# ── Hidden as soon as it is not true ────────────────────────────────────────


def _changed(rows, **chances):
    """The same rows with new chances, by the first word of the name."""
    return [
        {
            **row,
            "rendered_percent": chances.get(
                row["label"].split()[0], row["rendered_percent"]
            ),
        }
        for row in rows
    ]


def _with(rows, number, **more):
    return [{**row, **more} if row["outcome_id"] == number else row for row in rows]


def _joined(rows, name, chance):
    return [*rows, {"outcome_id": 99, "label": name, "rendered_percent": chance}]


TEAM_CAPTION = write_caption("Sample", TEAMS, Facts(records=_records()), now=NOW)[
    "caption"
]
FILM_CAPTION = write_caption("Sample", FILMS, Facts(one_winner_total=99), now=NOW)[
    "caption"
]
SONGS = _rows(("Night Ferry", 94), ("Paper Moon Road", 4), ("Slow Harbor", 1))
SONG_CAPTION = write_caption("Sample", SONGS, Facts(one_winner_total=99), now=NOW)[
    "caption"
]
DATE_ROWS = _rows(
    ("By March 31, 2020", 12), ("By June 30, 2020", 41), ("By December 31, 2020", 77)
)
DATE_CAPTION = write_caption("When?", DATE_ROWS, Facts(), now=NOW)["caption"]


@pytest.mark.parametrize(
    ("caption", "rows", "hidden"),
    [
        (TEAM_CAPTION, TEAMS, None),
        (TEAM_CAPTION, TEAMS[::-1], None),  # the order of the list is not the order
        (TEAM_CAPTION, _changed(TEAMS, Comets=91, Larks=3), None),
        # The leaders change places.
        (TEAM_CAPTION, _changed(TEAMS, Comets=85), Hidden.NEW_LEADER),
        (TEAM_CAPTION, _changed(TEAMS, Comets=88), Hidden.TIE),
        (TEAM_CAPTION, _changed(TEAMS, Harbors=21), Hidden.TIE),
        # A named member settles, either way, or is withdrawn.
        (TEAM_CAPTION, _with(TEAMS, 1, is_winner=True), Hidden.MEMBER_GONE),
        (
            TEAM_CAPTION,
            _with(TEAMS, 4, source_mark={"state": "settled"}),
            Hidden.MEMBER_GONE,
        ),
        (
            TEAM_CAPTION,
            _with(TEAMS, 4, resolution_source="api_settlement"),
            Hidden.MEMBER_GONE,
        ),
        (TEAM_CAPTION, _with(TEAMS, 1, card={"status": "closed"}), Hidden.MEMBER_GONE),
        (TEAM_CAPTION, _with(TEAMS, 1, rendered_percent=None), Hidden.MEMBER_GONE),
        (TEAM_CAPTION, TEAMS[1:], Hidden.MEMBER_GONE),
        (TEAM_CAPTION, [], Hidden.MEMBER_GONE),
        # Somebody new comes in above, between the two groups, or below.
        (TEAM_CAPTION, _joined(TEAMS, "Finches", 97), Hidden.NEW_LEADER),
        (TEAM_CAPTION, _joined(TEAMS, "Finches", 50), None),
        (TEAM_CAPTION, _joined(TEAMS, "Finches", 2), Hidden.NEW_LAST),
        (TEAM_CAPTION, _joined(TEAMS, "Finches", 21), Hidden.TIE),
        # "More than half" and "nearly all" stop being so, on either side.
        (FILM_CAPTION, _changed(FILMS, Cedar=51), None),
        (FILM_CAPTION, _changed(FILMS, Cedar=50), Hidden.SHARE_CHANGED),
        (FILM_CAPTION, _changed(FILMS, Harbor=42), Hidden.SHARE_CHANGED),
        (SONG_CAPTION, _changed(SONGS, Night=91), None),
        (SONG_CAPTION, _changed(SONGS, Night=90), Hidden.SHARE_CHANGED),
        # The words name nobody at the bottom, so a film that is out changes nothing.
        (FILM_CAPTION, _with(FILMS, 3, resolution_source="all_losers"), None),
        # These words speak about the whole list.
        (DATE_CAPTION, DATE_ROWS, None),
        (DATE_CAPTION, _joined(DATE_ROWS, "A parade", 50), Hidden.NEW_MEMBER),
        # Two rows with one id cannot be put in order.
        (FILM_CAPTION, [*FILMS, FILMS[0]], Hidden.UNREADABLE),
    ],
)
def test_the_caption_is_shown_only_while_it_is_true(caption, rows, hidden):
    assert why_hidden(caption, rows, now=NOW) is hidden
    shown = compose_container_caption({"caption": caption}, members=rows, now=NOW)
    assert (shown is None) == (hidden is not None)


def test_the_caption_returns_when_the_order_does():
    flipped = _changed(TEAMS, Comets=80)
    seen = [
        compose_container_caption({"caption": TEAM_CAPTION}, members=rows, now=NOW)
        for rows in (TEAMS, flipped, TEAMS)
    ]
    assert [bool(caption) for caption in seen] == [True, False, True]


def test_a_caption_that_rests_on_records_is_gone_after_a_week():
    for age, shown in ((6, True), (8, False), (-2, False)):
        late = NOW + timedelta(days=age)
        assert (why_hidden(TEAM_CAPTION, TEAMS, now=late) is None) == shown
    # Rules do not go out of date.
    late = NOW + timedelta(days=400)
    assert why_hidden(FILM_CAPTION, FILMS, now=late) is None


@pytest.mark.parametrize(
    "broken",
    [
        {"leaders": []},
        {"leaders": "1"},
        {"last": None},
        {"only": "all"},
        {"facts_as_of": "last week"},
        {"holds_over": "half"},
        {"kind": "something_else"},
    ],
)
def test_a_caption_that_cannot_be_read_is_not_shown(broken):
    assert why_hidden({**TEAM_CAPTION, **broken}, TEAMS, now=NOW) is Hidden.UNREADABLE


def test_only_members_with_a_chance_are_compared():
    rows = [
        *TEAMS,
        {"outcome_id": 5, "label": "Won", "rendered_percent": 100, "is_winner": True},
        {"outcome_id": 6, "label": "No number"},
        {"label": "No id", "rendered_percent": 50},
        {"market_id": 7, "label": "From the chance", "probability": 0.125},
    ]
    assert [(row.id, row.shown) for row in live_rows(rows)] == [
        ("1", 96),
        ("2", 88),
        ("3", 21),
        ("7", 13),
        ("4", 7),
    ]


def test_the_older_captions_work_as_before():
    stored = {"commentary": "Three films, one prize.", "member_ids": [1, 2]}
    members = [{"market_id": 1, "label": "A"}, {"market_id": 2, "label": "B"}]
    shown = compose_container_caption({"caption": stored}, members=members)
    assert shown["commentary"] == "Three films, one prize."
    assert compose_container_caption({"caption": stored}, members=members[::-1]) is None


# ── Where it is stored ──────────────────────────────────────────────────────


def test_every_kind_of_collection_can_store_one_in_the_field_it_has():
    kinds = set()
    for folder in ("containers", "groupings/candidates", "discover/candidates"):
        for path in sorted((BACKEND / "data" / folder).glob("*.json")):
            stored = json.loads(path.read_text(encoding="utf-8"))
            rule = stored.get("rule") if isinstance(stored, dict) else None
            if not isinstance(rule, dict) or rule["producer"] in kinds:
                continue
            if stored.get("caption"):
                continue  # the two next-three-games strips have words of their own
            with_caption = {**stored, "rule": {**rule, "caption": FILM_CAPTION}}
            try:
                producer = rc.build_roundup_producer_from_definition(with_caption)
            except ValueError:
                continue  # a candidate that is not served yet
            assert producer.caption == FILM_CAPTION, path.name
            kinds.add(rule["producer"])
    assert len(kinds) >= 10


def test_the_page_shows_it_and_drops_it_when_the_order_flips():
    async def produce(_db):
        raise AssertionError("not used here")

    producer = rc.RoundupProducer(
        slug="sample-prize",
        name="Sample prize",
        category="entertainment",
        produce=produce,
        rule={"producer": "sibling_family", "caption": FILM_CAPTION},
        relations=("same_event",),
        level="member",
    )
    for rows, shown in ((FILMS, True), (_changed(FILMS, Harbor=70), False)):
        members = rc.RoundupMembers(
            members=[
                {
                    "type": "market",
                    "id": row["outcome_id"],
                    "card": {"name": row["label"]},
                }
                for row in rows
            ],
            rows=rows,
        )
        page = rc.compose_roundup_container(producer, members)
        assert (page["caption"] is not None) == shown
        if shown:
            assert page["caption"]["commentary"] == FILM_CAPTION["commentary"]
            # The website shows a caption only with this mark and with no digit in it.
            assert page["caption"]["no_number_verified"] is True
            assert not re.search(r"\d", page["caption"]["commentary"])


def test_none_is_stored_before_an_open_page_can_check_it():
    """The website goes on streaming chances into a page that is open.

    The server checks a caption when it builds the page. Until the page compares its
    own new numbers with ``order``, an open page could keep words that are no longer
    true, so no collection may hold a comparison caption before that.
    """
    stored = [
        path.name
        for folder in ("collections", "containers", "groupings", "discover")
        for path in (BACKEND / "data" / folder).rglob("*.json")
        if re.search(r'"kind":\s*"comparison"', path.read_text(encoding="utf-8"))
    ]
    page = BACKEND.parent / "frontend" / "lib" / "collections.ts"
    checks = page.is_file() and "holds_over" in page.read_text(encoding="utf-8")
    assert not stored or checks, stored


# ── Never inside a request ──────────────────────────────────────────────────

WRITER = "comparison_caption_writer"
JOB = "write_comparison_captions"


def _imports(path):
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {name.name for name in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module)
    return found


def test_nothing_that_serves_a_reader_can_reach_the_writer():
    # By name in any form: an import on top, one inside a function, or a string. The
    # feed route is one of these files, and so is everything that it can import.
    named = [
        path.name
        for path in (BACKEND / "app").rglob("*.py")
        if path.stem != WRITER
        and re.search(rf"\b(?:{WRITER}|{JOB})\b", path.read_text(encoding="utf-8"))
    ]
    # The reader's half says in its first lines who writes the words. It imports nothing.
    assert named == ["comparison_caption.py"]
    reader = _imports(BACKEND / "app" / "utils" / "comparison_caption.py")
    assert {name for name in reader if name.startswith("app")} == {
        "app.utils.graded_card"
    }


def test_the_writer_and_the_job_call_no_model():
    for path in (
        BACKEND / "app" / "utils" / f"{WRITER}.py",
        BACKEND / "scripts" / f"{JOB}.py",
    ):
        for name in _imports(path):
            assert not re.search(r"llm|openai|anthropic", name), (path.name, name)


# ── The job ─────────────────────────────────────────────────────────────────


class _Database:
    """Answers the job's two reads, in order, and keeps the statements."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = []
        self.rolled_back = 0

    async def execute(self, statement):
        from sqlalchemy.dialects import postgresql

        self.asked.append(str(statement.compile(dialect=postgresql.dialect())))
        answer = self.answers.pop(0)
        return SimpleNamespace(all=lambda: answer, scalar=lambda: answer)

    async def rollback(self):
        self.rolled_back += 1


ONE_WINNER = {
    "shape": {
        "exhaustive": True,
        "expected_winners": 1,
        "outcome_relation": "competitors",
    }
}


def _held(number, *, market=9, record=None, shape=ONE_WINNER, updated=NOW):
    return SimpleNamespace(
        outcome_id=number,
        market_id=market,
        market_type="field",
        market_metadata=shape,
        sport_id=3 if record else None,
        current_record=record,
        standings_data=None,
        standings_updated_at=updated,
    )


@pytest.mark.asyncio
async def test_the_job_reads_who_can_win_and_the_records():
    database = _Database([_held(1), _held(2), _held(3)], 0.99)
    facts = await job.load_facts(database, FILMS, now=NOW)
    assert (facts.one_winner_total, facts.records) == (99.0, {})
    assert "futures_outcomes.id IN" in database.asked[0]
    assert "sum(futures_outcomes.current_probability)" in database.asked[1]

    held = [
        _held(n, market=n, record=f"{won}-{played - won}")
        for n, (won, played) in enumerate(GAMES, 1)
    ]
    facts = await job.load_facts(_Database(held), TEAMS, now=NOW)
    assert facts.one_winner_total is None
    assert facts.records["1"] == Record(24, 32, NOW, "3")
    assert say(_sheet(TEAMS, facts)).startswith("Comets and Harbors won a bigger share")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "found",
    [
        [_held(1), _held(2)],  # one row is not in the database
        [_held(1), _held(2), _held(3, market=8)],  # two markets
        [_held(n, shape=None) for n in (1, 2, 3)],  # nobody proved one winner
        [_held(n, record="24-8", updated=None, market=n) for n in (1, 2, 3)],  # no date
    ],
)
async def test_the_job_holds_nothing_that_is_not_proved(found):
    facts = await job.load_facts(_Database(found), FILMS, now=NOW)
    assert (facts.one_winner_total, facts.records) == (None, {})


@pytest.mark.asyncio
async def test_a_row_without_an_outcome_is_never_looked_up_by_name():
    database = _Database()
    rows = [{"market_id": 1, "label": "Comets", "rendered_percent": 60}]
    assert await job.load_facts(database, rows, now=NOW) == Facts()
    assert database.asked == []


@pytest.mark.asyncio
async def test_one_collection_that_fails_costs_no_other(monkeypatch):
    def producer(slug, made):
        async def produce(_db):
            if isinstance(made, Exception):
                raise made
            return made

        return SimpleNamespace(slug=slug, name="Sample", enabled=None, produce=produce)

    monkeypatch.setattr(rc, "ensure_optional_roundup_candidates", lambda: None)
    monkeypatch.setattr(
        rc,
        "ROUNDUP_PRODUCERS",
        {
            "broken": producer("broken", RuntimeError("no table")),
            "empty": producer("empty", rc.RoundupRefusal(("nothing open",))),
            "healthy": producer("healthy", rc.RoundupMembers(members=[], rows=FILMS)),
        },
    )
    database = _Database([_held(1), _held(2), _held(3)], 0.99)
    written = await job.write_live(database, (), {}, now=NOW)
    assert written["broken"] == {"caption": None, "error": "RuntimeError"}
    assert written["empty"]["caption"] is None
    assert written["healthy"]["caption"]["commentary"] == say(FILM)
    assert database.rolled_back == 1
