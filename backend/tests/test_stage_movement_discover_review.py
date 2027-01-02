"""#9878, #16965: Discover's movement cards at past instants, as a private /grade/label batch.

``scripts/stage_movement_discover_review.py`` runs the real producers on a recording and writes
two private files. The words and numbers of a draft are the ones that a reader would get: this
reads the payload that the website's own test draws. Every market here is invented.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import socket
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Thread
from typing import Any

import pytest

from app.services import private_card_drafts as drafts
from scripts import stage_movement_discover_review as stager
from scripts.local_review_inbox import validate_batch
from scripts.movement_history import PRACTICE_END, _practice_percent, parse, practice
from tests.test_private_card_drafts_857 import (
    ROOT,
    client,
    setup,  # noqa: F401 -- pytest fixture
    upload,
)

SERVED = json.loads(
    (Path(__file__).parent / "fixtures" / "movement_cards_9878.json").read_text(encoding="utf-8")
)
AT = datetime(2025, 10, 14, 15, 5, tzinfo=timezone.utc)
WEEK = timedelta(days=7)
FOUR = [
    "biggest-movers-today",
    "biggest-movers-this-week",
    "biggest-movers-this-month",
    "roundup-long-shot-movers",
]


def recorded(**changes: Any) -> Any:
    return parse(json.dumps({**practice(), **changes}))


def real() -> Any:
    """The practice prices, in a recording that says it came from the venues."""
    return recorded(origin="venue_public_history")


def staged(history: Any, *instants: datetime, **more: Any) -> Any:
    return asyncio.run(stager.stage(history, instants or (PRACTICE_END,), **more))


@pytest.fixture(scope="module")
def one_instant() -> Any:
    return staged(real())


# --- a draft says what the card says -------------------------------------------------------------


def test_a_movers_draft_has_the_words_and_numbers_of_the_card():
    draft = stager.draft(
        SERVED["biggest_movers"]["feed_item"], at=AT, origin="venue_public_history"
    )
    assert draft["card"] == {
        "source": "discover",
        "category": "MOVERS · THIS WEEK",
        "date_line": "As it looked Oct 14, 2025 · 8:05 AM PT",
        "prompt_text": "Biggest movers this week",
        "sub_text": "Open markets with the biggest changes in the last 7 days.",
        "preview_rows": [
            {"label": "Harbor Seals: 2026 Pell Cup Winner · Up from 30% a week ago", "percent": 64},
            {"label": "Cedar Bay pool opens by spring · Down from 71% a week ago", "percent": 40},
            {"label": "Ashfern ferry sails all winter · Up from 30% a week ago", "percent": 39},
            {"label": "Old Mill bridge reopens · Down from 60% a week ago", "percent": 52},
            {"label": "Larkspur library gets a garden · Up from 41% a week ago", "percent": 48},
        ],
        "footer_note": "Change in probability over the last 7 days (5+ points).",
    }


def test_a_long_shots_draft_has_the_words_and_numbers_of_the_card():
    draft = stager.draft(SERVED["long_shots"]["feed_item"], at=AT, origin="venue_public_history")
    assert draft["card"] == {
        "source": "discover",
        "category": "MOVERS · LAST 24 HOURS",
        "date_line": "As it looked Oct 14, 2025 · 8:05 AM PT",
        "prompt_text": "Long shots waking up",
        "sub_text": (
            "Harbor Seals: 2026 Pell Cup Winner. The chance was 9% yesterday. Now it is 31%, up 22 points."
        ),
        # The website prints a long shot's move in its label.
        "preview_rows": [
            {"label": "Harbor Seals: 2026 Pell Cup Winner · +22 pts", "percent": 31},
            {"label": "Will Cedar Bay open its pool by spring? · +14 pts", "percent": 21},
            {"label": "Ashfern ferry sails all winter · +12 pts", "percent": 12},
            {"label": "Ashfern ferry sails to Gull Island · +8 pts", "percent": 13},
        ],
        "footer_note": "6 movers. At 12% or less a day ago, and up 6 points or more since.",
    }


@pytest.mark.parametrize(
    ("at", "said"),
    [
        (datetime(2025, 10, 1, 7, tzinfo=timezone.utc), "As it looked Oct 1, 2025 · 12:00 AM PT"),
        (
            datetime(2025, 11, 20, 20, tzinfo=timezone.utc),
            "As it looked Nov 20, 2025 · 12:00 PM PT",
        ),
        # The night the clocks go back: one hour is there twice.
        (
            datetime(2025, 11, 2, 8, 30, tzinfo=timezone.utc),
            "As it looked Nov 2, 2025 · 1:30 AM PT",
        ),
        (
            datetime(2025, 11, 2, 9, 30, tzinfo=timezone.utc),
            "As it looked Nov 2, 2025 · 1:30 AM PT",
        ),
    ],
)
def test_a_draft_says_when_the_card_looked_like_this(at: datetime, said: str):
    made = stager.draft(SERVED["biggest_movers"]["feed_item"], at=at, origin="venue_public_history")
    assert made["card"]["date_line"] == said


def test_a_practice_draft_can_not_pass_for_a_real_card():
    made = stager.draft(SERVED["biggest_movers"]["feed_item"], at=AT, origin="synthetic")
    assert made["card"]["category"] == "Practice · simulated markets"
    assert made["draft_id"].startswith("practice:movement:")
    actual = stager.draft(SERVED["biggest_movers"]["feed_item"], at=AT, origin="app_snapshots")
    assert actual["draft_id"].startswith("movement:biggest-movers-this-week:2025-10-14:")


# --- from a recording to a batch ------------------------------------------------------------------


def test_one_instant_gives_all_four_cards(one_instant):
    assert [b["slug"] for b in one_instant.behind.values()] == FOUR
    assert one_instant.missing == []
    assert list(one_instant.behind) == [d["draft_id"] for d in one_instant.drafts]


def test_the_inbox_takes_every_draft(one_instant):
    batch = stager.batch_of(one_instant.drafts)
    parsed = drafts.Batch.model_validate(batch)
    assert not parsed.research and parsed.sealed_manifest is None
    items = asyncio.run(validate_batch(batch))
    assert [item["item_key"] for item in items] == [d["draft_id"] for d in batch["drafts"]]


@pytest.mark.asyncio
async def test_the_batch_goes_through_the_real_import_and_comes_back_word_for_word(
    setup, one_instant  # noqa: F811
):
    batch = stager.batch_of(one_instant.drafts)
    first = await upload(batch)
    assert first.status_code == 200, first.text
    # The same file again is the same batch, not a second one.
    assert (await upload(batch)).status_code == 200
    async with client("o") as c:
        detail = (await c.get(f"{ROOT}/batch/{batch['batch_id']}")).json()
    assert detail["total_items"] == len(batch["drafts"]) == 4
    for sent, shown in zip(batch["drafts"], detail["items"]):
        assert shown["item_key"] == sent["draft_id"]
        said = json.dumps(shown["card"], ensure_ascii=False)
        card = sent["card"]
        for words in (
            card["prompt_text"],
            card["sub_text"],
            card["footer_note"],
            card["date_line"],
        ):
            assert words in said
        drawn = [(r["label"], r["percent"]) for r in shown["card"]["preview_rows"]]
        assert drawn == [(r["label"], r["percent"]) for r in card["preview_rows"]]


@pytest.mark.asyncio
async def test_a_later_batch_needs_instants_of_its_own(setup, one_instant):  # noqa: F811
    """The import takes each card once, and refuses a whole batch for one that it has already."""
    before = await stager.stage(real(), [PRACTICE_END - timedelta(hours=50)])
    assert before.drafts
    answers = [
        (await upload(stager.batch_of(cards))).status_code
        for cards in (one_instant.drafts, before.drafts + one_instant.drafts, before.drafts)
    ]
    assert answers == [200, 409, 200]


def test_what_stands_behind_a_card_is_kept_beside_the_batch(one_instant):
    week = list(one_instant.behind.values())[1]
    assert week["as_of"] == PRACTICE_END.isoformat()
    named = {m.id: m for m in real().markets}
    assert len(week["rows"]) >= 3
    for row, sent in zip(week["rows"], one_instant.drafts[1]["card"]["preview_rows"]):
        market = named[row["market_id"]]
        assert (row["source"], row["external_id"], row["market"]) == (
            market.source,
            market.external_id,
            market.name,
        )
        assert row["answer"] in {o.name for o in market.outcomes}
        assert sent["label"].startswith(row["label"]) and sent["percent"] == row["percent"]
        assert f"from {row['start_percent']}% a week ago" in sent["label"]
        assert abs(row["percent"] - row["start_percent"]) >= 5
    shots = list(one_instant.behind.values())[3]["rows"]
    assert all(r["start_percent"] <= 12 and r["percent"] - r["start_percent"] >= 6 for r in shots)


def test_nothing_after_the_instant_changes_a_card(one_instant):
    """Two days later every price is another answer's, and each market has a winner."""
    later = practice()
    end = PRACTICE_END + timedelta(days=2)
    for market in later["markets"]:
        last = [dict(o["readings"]) for o in market["outcomes"]]
        for place, outcome in enumerate(market["outcomes"]):
            other = last[(place + 1) % len(last)]
            for source, rows in outcome["readings"].items():
                turned = other[source][-1][1:]
                outcome["readings"][source] = rows + [
                    [int((PRACTICE_END + timedelta(hours=h)).timestamp()), *turned]
                    for h in range(1, 48)
                ]
            outcome.update(decided_at=end.isoformat(), won=place == 0)
        market["settled_at"] = end.isoformat()
    known = parse(
        json.dumps({**later, "origin": "venue_public_history", "exported_at": end.isoformat()})
    )
    assert staged(known, PRACTICE_END).drafts == one_instant.drafts
    # The same file an hour after the turn is another story.
    turned = staged(known, PRACTICE_END + timedelta(hours=4)).drafts
    assert [d["card"] for d in turned] != [d["card"] for d in one_instant.drafts]


def test_the_same_recording_gives_the_same_batch(one_instant):
    again = staged(real())
    assert stager.batch_of(again.drafts) == stager.batch_of(one_instant.drafts)
    later = staged(real(), PRACTICE_END - timedelta(hours=1))
    assert not {d["draft_id"] for d in later.drafts} & set(one_instant.behind)
    assert stager.batch_of(later.drafts)["batch_id"] != stager.batch_of(again.drafts)["batch_id"]


def test_a_grade_belongs_to_one_card_and_no_other(one_instant):
    """The same moment told in other words, as after a repair, is a new draft."""
    renamed = practice()
    for market in renamed["markets"]:
        market["name"] = (
            market["name"].replace("?", " at last?")
            if "?" in market["name"]
            else f"{market['name']} at last"
        )
    other = staged(parse(json.dumps({**renamed, "origin": "venue_public_history"})))
    assert [d["card"] for d in other.drafts] != [d["card"] for d in one_instant.drafts]
    for before, after in zip(one_instant.drafts, other.drafts, strict=True):
        assert (before["draft_id"] == after["draft_id"]) is (before["card"] == after["card"])


def test_a_time_that_is_named_twice_is_one_time(one_instant):
    twice = staged(real(), PRACTICE_END, PRACTICE_END)
    assert (twice.drafts, twice.missing) == (one_instant.drafts, [])
    assert twice.instants == one_instant.instants == 1


def test_a_card_with_the_same_answers_as_an_earlier_one_is_not_graded_twice():
    now, hour_ago = PRACTICE_END, PRACTICE_END - timedelta(hours=1)
    both = staged(real(), now, hour_ago)
    # The newest instant comes first, whatever the order of the arguments.
    assert [b["as_of"] for b in both.behind.values()] == [now.isoformat()] * 4
    assert both.missing == [
        {"slug": slug, "as_of": hour_ago.isoformat(), "reason": "same_answers_as_an_earlier_card"}
        for slug in FOUR
    ]


def test_a_card_that_the_producer_refuses_is_counted_with_its_reason():
    few = practice()
    few["markets"] = few["markets"][:2]
    made = staged(parse(json.dumps({**few, "origin": "venue_public_history"})))
    assert made.drafts == []
    assert [m["slug"] for m in made.missing] == FOUR
    said = {m["slug"]: m["reason"] for m in made.missing}
    assert said[FOUR[3]] == "insufficient_long_shot_movers:0:3"
    assert all("insufficient" in reason or "few" in reason for reason in said.values()), said


def test_a_card_that_the_inbox_refuses_does_not_take_the_others_with_it(monkeypatch):
    original = stager.draft

    def unreadable(item, **more):
        made = original(item, **more)
        if "this-week" in made["draft_id"]:
            made["card"]["preview_rows"][0]["label"] = "x" * 241
        return made

    monkeypatch.setattr(stager, "draft", unreadable)
    made = staged(real())
    assert [b["slug"] for b in made.behind.values()] == [FOUR[0], *FOUR[2:]]
    assert made.missing == [
        {"slug": FOUR[1], "as_of": PRACTICE_END.isoformat(), "reason": "refused_by_the_inbox"}
    ]


def test_a_batch_holds_no_more_cards_than_asked_for():
    made = staged(real(), limit=3)
    assert len(made.drafts) == 3
    assert made.missing == [
        {"slug": FOUR[3], "as_of": PRACTICE_END.isoformat(), "reason": "over_the_limit"}
    ]


def test_a_full_batch_looks_at_no_older_instant():
    now, hour_ago = PRACTICE_END, PRACTICE_END - timedelta(hours=1)
    made = staged(real(), hour_ago, now, limit=4)
    assert [b["as_of"] for b in made.behind.values()] == [now.isoformat()] * 4
    assert (made.instants, made.missing) == (1, [])


def test_the_review_names_every_market_behind_a_card(one_instant):
    """A long shot that two venues list has the mean of both, and its row names only one."""
    both = practice()
    for market in practice()["markets"]:
        for outcome in market["outcomes"]:
            outcome["id"] += 500_000
            outcome["readings"] = {"polymarket": outcome["readings"]["kalshi"]}
        both["markets"].append(
            {**market, "id": market["id"] + 500, "source": "polymarket", "group_id": None}
        )
    made = staged(parse(json.dumps({**both, "origin": "venue_public_history"})))
    for cards, venues in ((one_instant, {"kalshi"}), (made, {"kalshi", "polymarket"})):
        (card,) = [b for b in cards.behind.values() if b["slug"] == FOUR[3]]
        for row in card["rows"]:
            own = [m for m in card["markets"] if m["market"] == row["market"]]
            assert {m["source"] for m in own} == venues
            assert row["market_id"] in {m["market_id"] for m in own}
    for card in one_instant.behind.values():
        assert {row["market_id"] for row in card["rows"]} <= {
            m["market_id"] for m in card["markets"]
        }


def test_without_a_time_it_takes_the_end_and_each_week_before_it():
    """As far back as a month of prices lies before, so that no card is missing for that alone."""
    assert stager.weekly(real()) == [PRACTICE_END]
    longer = recorded(exported_at=(PRACTICE_END + 2 * WEEK).isoformat())
    assert stager.weekly(longer) == [PRACTICE_END, PRACTICE_END + WEEK, PRACTICE_END + 2 * WEEK]
    first = min(r[0][0] for m in longer.markets for o in m.outcomes for r in o.readings.values())
    assert PRACTICE_END - timedelta(days=30) >= datetime.fromtimestamp(first, timezone.utc)
    assert PRACTICE_END - WEEK - timedelta(days=30) < datetime.fromtimestamp(first, timezone.utc)
    assert stager.weekly(recorded(markets=[])) == []


# --- the command ----------------------------------------------------------------------------------


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    path = tmp_path / "review"
    path.mkdir()
    return path


def run(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, dict[str, Any]]:
    code = stager.main(list(args))
    out = capsys.readouterr().out
    return code, json.loads(out)


def saved(tmp_path: Path, data: dict[str, Any]) -> str:
    path = tmp_path / "history.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def test_it_writes_two_private_files_and_prints_counts_only(tmp_path, folder, capsys, monkeypatch):
    def no_network(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the stager is offline")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", no_network)
    data = {**practice(), "origin": "venue_public_history"}
    code, told = run(
        capsys, saved(tmp_path, data), "--out", str(folder), "--at", "2025-10-01T07:00:00Z"
    )
    assert code == 0
    batch_file, review_file = Path(told["batch"]), Path(told["review"])
    assert sorted(folder.iterdir()) == sorted([batch_file, review_file])
    for path in (batch_file, review_file):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    batch, review = (
        json.loads(path.read_text(encoding="utf-8")) for path in (batch_file, review_file)
    )
    assert batch_file.name == f"{batch['batch_id']}.json"
    assert set(batch) == {"batch_id", "drafts"}
    assert asyncio.run(validate_batch(batch))
    # The record can't be taken for a batch.
    with pytest.raises(ValueError):
        asyncio.run(validate_batch(review))
    assert review["batch_id"] == batch["batch_id"]
    assert review["origin"] == "venue_public_history"
    assert len(review["history_sha256"]) == 64
    assert set(review["cards"]) == {d["draft_id"] for d in batch["drafts"]}
    assert told == {
        "batch": str(batch_file),
        "review": str(review_file),
        "origin": "venue_public_history",
        "instants": 1,
        "cards": 4,
        "by_kind": {slug: 1 for slug in FOUR},
        "missing": {},
    }


def test_the_practice_batch_says_practice_on_every_card(folder, capsys):
    code, told = run(capsys, "--synthetic", "--out", str(folder))
    assert code == 0 and told["origin"] == "synthetic" and told["instants"] == 1
    batch = json.loads(Path(told["batch"]).read_text(encoding="utf-8"))
    assert {d["card"]["category"] for d in batch["drafts"]} == {"Practice · simulated markets"}
    assert all(d["draft_id"].startswith("practice:") for d in batch["drafts"])


def test_nothing_is_written_over_or_inside_the_repository(folder, capsys):
    assert run(capsys, "--synthetic", "--out", str(folder))[0] == 0
    before = {path: path.read_bytes() for path in folder.iterdir()}
    assert run(capsys, "--synthetic", "--out", str(folder)) == (2, {"error": "file_exists"})
    assert {path: path.read_bytes() for path in folder.iterdir()} == before
    inside = Path(__file__).resolve().parent
    listed = set(inside.iterdir())
    assert run(capsys, "--synthetic", "--out", str(inside)) == (2, {"error": "inside_a_repository"})
    assert set(inside.iterdir()) == listed


def test_a_batch_that_is_too_large_as_a_whole_is_not_written(folder, capsys, monkeypatch):
    """Each card fits alone, and the importer would still refuse the file."""
    monkeypatch.setattr(drafts, "MAX_BYTES", 2_500)
    assert run(capsys, "--synthetic", "--out", str(folder)) == (
        2,
        {"error": "refused_by_the_inbox"},
    )
    assert list(folder.iterdir()) == []


def test_no_card_is_not_a_success(tmp_path, folder, capsys):
    data = {**practice(), "markets": practice()["markets"][:1]}
    code, told = run(
        capsys, saved(tmp_path, data), "--out", str(folder), "--at", "2025-10-01T07:00:00Z"
    )
    assert code == 1
    assert told["cards"] == 0 and told["batch"] is None and sum(told["missing"].values()) == 4
    assert list(folder.iterdir()) == []


@pytest.mark.parametrize(
    ("args", "error"),
    [
        (["--at", "2025-10-01T07:00:00"], "a_time_needs_its_zone"),
        (["--at", "yesterday"], "not_a_time"),
        (["--at", "0001-01-01T00:00+00:00"], "not_a_time"),
        # Every price would be old by then, and the card would be empty for the wrong reason.
        (["--at", "2025-10-01T08:00:00Z"], "after_the_recording"),
        (["--limit", "0"], "invalid_limit"),
        (["--limit", "501"], "invalid_limit"),
    ],
)
def test_a_wrong_argument_writes_nothing(folder, capsys, args, error):
    assert run(capsys, "--synthetic", "--out", str(folder), *args) == (2, {"error": error})
    assert list(folder.iterdir()) == []


def test_a_file_that_is_not_a_recording_writes_nothing(tmp_path, folder, capsys):
    path = saved(tmp_path, {"schema": "movement-history/v2"})
    assert run(capsys, path, "--out", str(folder)) == (2, {"error": "invalid_history"})
    assert run(capsys, str(tmp_path / "absent.json"), "--out", str(folder))[0] == 2
    assert run(capsys, "--synthetic", "--out", str(folder / "absent")) == (
        2,
        {"error": "no_such_folder"},
    )
    assert run(capsys, "--synthetic", "--out", path) == (2, {"error": "cannot_be_written"})
    assert list(folder.iterdir()) == []


def test_a_market_is_read_as_its_page_was_at_the_instant():
    """Its page lists no month that is over, so read today it would lead with another answer."""
    months = {
        "October 2025": (40, 38, 30, 14),
        "November 2025": (30, 30, 32, 44),
        "December 2025": (20, 20, 22, 13),
        "Later than 2025": (10, 12, 16, 29),
    }
    made = practice()
    like = made["markets"][0]
    bridge = {
        **like,
        "id": 77,
        "external_id": "PRACTICE-77",
        "group_id": "kalshi:PRACTICE-77",
        "name": "When will the Port Ellery bridge open?",
        "outcomes": [
            {
                **like["outcomes"][0],
                "id": 7700 + place,
                "external_id": f"PRACTICE-77-{place}",
                "name": name,
                "readings": {
                    "kalshi": [
                        [
                            int((PRACTICE_END - timedelta(hours=hours)).timestamp()),
                            round(percent / 100, 4),
                            round(percent / 100 - 0.01, 4),
                            round(percent / 100 + 0.01, 4),
                            round(percent / 100, 2),
                        ]
                        for hours in range(36 * 24 + 1, 0, -2)
                        for percent in [_practice_percent(path, hours)]
                    ]
                },
            }
            for place, (name, path) in enumerate(months.items())
        ],
    }
    history = parse(json.dumps({**made, "markets": [*made["markets"], bridge]}))
    told = [
        (row["answer"], row["start_percent"], row["percent"])
        for card in staged(history).behind.values()
        for row in card["rows"]
        if row["market_id"] == 77
    ]
    assert told == [("November 2025", 32, 44)]


@pytest.mark.parametrize("limit, cards", [(3, 3), (15, 4)])
def test_quiet_weeks_at_the_end_do_not_leave_the_batch_empty(
    tmp_path, folder, capsys, limit, cards
):
    """No price was read in the last four weeks. The week before them has every card."""
    data = {
        **practice(),
        "origin": "venue_public_history",
        "exported_at": (PRACTICE_END + 4 * WEEK).isoformat(),
    }
    source = saved(tmp_path, data)
    assert len(stager.weekly(parse(json.dumps(data)))) == 5
    told = run(capsys, source, "--out", str(folder), "--limit", str(limit))[1]
    assert (told["instants"], told["cards"]) == (5, cards)


def test_a_disk_that_fills_up_leaves_no_file_behind(folder, capsys, monkeypatch):
    """The second of the two files is cut off. The same command works once there is room."""

    class Full(io.BufferedWriter):
        def write(self, data):
            super().write(data[:100])
            raise OSError(28, "No space left on device")

    opened, files = open, []

    def room_for_one(path, mode="r", **more):
        if mode != "wb":
            return opened(path, mode, **more)
        files.append(path)
        if len(files) == 1:
            return opened(path, mode)
        return Full(opened(path, mode, buffering=0))

    with monkeypatch.context() as disk:
        disk.setattr("builtins.open", room_for_one)
        said = run(capsys, "--synthetic", "--out", str(folder))
    assert (said, len(files)) == ((2, {"error": "cannot_be_written"}), 2)
    assert list(folder.iterdir()) == []
    assert run(capsys, "--synthetic", "--out", str(folder))[0] == 0


def test_the_digest_is_of_the_recording_that_was_staged(tmp_path, folder, capsys):
    """A pipe can be read only once, and a file may be replaced between two reads."""
    data = {**practice(), "origin": "venue_public_history"}
    text = json.dumps(data, indent=1).encode()  # not as this program would write it
    ours, theirs = os.pipe()

    def send() -> None:
        with open(theirs, "wb") as out:
            out.write(text)

    Thread(target=send, daemon=True).start()
    code, told = run(capsys, f"/dev/fd/{ours}", "--out", str(folder))
    os.close(ours)
    assert code == 0
    review = json.loads(Path(told["review"]).read_text(encoding="utf-8"))
    assert review["history_sha256"] == hashlib.sha256(text).hexdigest()


@pytest.mark.parametrize(
    "folder, error", [("nowhere", "no_such_folder"), ("checkout", "inside_a_repository")]
)
def test_a_folder_that_will_not_do_is_told_before_the_work(
    tmp_path, capsys, monkeypatch, folder, error
):
    (tmp_path / "checkout" / ".git").mkdir(parents=True)
    monkeypatch.setattr(stager, "stage", lambda *_a, **_k: pytest.fail("it began"))
    assert stager.main(["--synthetic", "--out", str(tmp_path / folder)]) == 2
    assert json.loads(capsys.readouterr().out) == {"error": error}
