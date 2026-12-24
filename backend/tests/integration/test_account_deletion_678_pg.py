"""#678 — account deletion, measured on real PostgreSQL.

App Review rejected version 1.0(7) on 2026-05-25 under Guideline 5.1.1(v). The
iOS half of that (the route to deletion was hidden from any account that had
not finished onboarding) is gated in `BainLuckTests`. This file gates the half
that no unit test could see: whether ``DELETE /api/auth/me`` actually deletes.

## Why this cannot be a unit test

`tests/integration/test_route_auth.py::test_delete_me_authenticated` has passed
throughout. It asserts ``mock_db.delete.assert_called_once_with(user)`` — a
mock session records the call and returns. Every way the endpoint was broken is
a way a mock cannot see:

* ``User.favorites`` / ``.preferences`` / ``.pins`` declare no delete cascade,
  so the ORM's cascade emits ``UPDATE ... SET user_id = NULL`` against a NOT
  NULL column;
* ``device_tokens``, ``oscars_pool_members`` and ``prediction_challenges`` hold
  a NO ACTION foreign key to ``users.id`` (read from `pg_constraint` on
  production, 2026-09-14) that the ORM never loads, so PostgreSQL refuses the
  DELETE;
* ``user_predictions``, ``user_seen_markets``, ``discover_interactions``,
  ``search_query_logs`` and ``bug_reports`` carry a bare ``user_id`` integer
  with no constraint at all, so their rows simply stayed behind.

Measured against the pre-fix endpoint on this fixture: an account with
preferences, a pin or a device token could not be deleted at all (500), and an
account with predictions was deleted while its predictions remained. Every
signed-in iOS account has preferences and a device token.

## What is asserted

The three things the guideline actually asks for, plus the one thing a
too-eager fix would break:

1. the delete SUCCEEDS for an account carrying every kind of associated row;
2. the user's own rows are GONE;
3. rows kept for other people or for operations carry nothing that names the
   deleted person;
4. a second account's identical rows are UNTOUCHED.
"""

from __future__ import annotations

from datetime import date
import os

import pytest
from sqlalchemy import select, text

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set SEARCH_TEST_DATABASE_URL to run the #678 account-deletion gate "
            "(CI job: search-recall)"
        ),
    ),
]

#: Only the tables this gate touches. `Base.metadata.create_all` over the whole
#: schema needs PostgreSQL 15 for a `NULLS NOT DISTINCT` index elsewhere in the
#: model, which is not this test's subject.
_TABLES = [
    "sports",
    "venues",
    "teams",
    "events",
    "futures_markets",
    "futures_outcomes",
    "guess_group_entries",
    "guess_user_games",
    "guess_user_answers",
    "users",
    "user_preferences",
    "user_pins",
    "user_favorites",
    "device_tokens",
    "user_predictions",
    "user_seen_markets",
    "discover_interactions",
    "oscars_pools",
    "oscars_pool_members",
    "search_query_logs",
    "bug_reports",
    "prediction_challenges",
]

#: The tables whose rows are the user's own and must not survive deletion.
_OWNED_TABLES = [
    "user_preferences",
    "user_pins",
    "user_favorites",
    "device_tokens",
    "user_predictions",
    "user_seen_markets",
    "discover_interactions",
    "oscars_pool_members",
    "guess_user_answers",
    "guess_user_games",
]


@pytest.fixture(autouse=True)
def offline_firebase(monkeypatch):
    monkeypatch.setattr(
        "app.services.apple_account_grant.delete_firebase_user", lambda uid: None
    )


@pytest.fixture
async def db():
    """A real Postgres carrying the tables this gate needs.

    Deliberately NOT `drop_all` + `create_all`, which is what the sibling gates
    in this CI job do. They reset the WHOLE schema; this file needs a subset,
    and dropping a subset fails once the siblings have run — `events`,
    `futures_markets` and `teams` are referenced by a dozen tables outside it,
    so PostgreSQL refuses the drop. (Green locally against a fresh database,
    red in CI, which is the whole reason the job runs these in one database.)

    So: create what is missing, destroy nothing, and make every fixture row
    unique per call — every assertion here is scoped by `user_id`, so rows left
    by another gate are invisible to it.
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401 — registers every table on Base
    from app.services.database import Base

    engine = create_async_engine(DB_URL)
    from app.models.models import DurableStateSnapshot, RankingGrade
    from app.routes.auth import _ACCOUNT_DEIDENTIFIED_ROWS, _ACCOUNT_OWNED_ROWS

    tables = {Base.metadata.tables[name] for name in _TABLES}
    tables.update([DurableStateSnapshot.__table__, RankingGrade.__table__])
    tables.update(model.__table__ for model, _ in _ACCOUNT_OWNED_ROWS)
    tables.update(model.__table__ for model, _, _ in _ACCOUNT_DEIDENTIFIED_ROWS)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables, checkfirst=True)

        # Sharing the database has a second edge, and it is not hypothetical:
        # a sibling gate that inserts rows with EXPLICIT ids does not advance
        # the identity sequence, so the next INSERT that lets Postgres pick an
        # id collides on the primary key. In CI this produced
        # `UniqueViolationError: duplicate key value violates unique constraint
        # "sports_pkey" ... Key (id)=(1) already exists` on the FIRST test only
        # — the failed statement consumes the sequence value, so everything
        # after it passed, which is exactly the shape that reads as a flake.
        #
        # Reproduced locally by seeding `sports` with an explicit id and
        # leaving the sequence alone (1 failed / 14 passed, same error), then
        # fixed by this loop. Idempotent, scoped to the tables this gate
        # inserts into, and it never lowers a sequence.
        for name in _TABLES:
            sequence = (
                await conn.execute(
                    text("SELECT pg_get_serial_sequence(:t, 'id')"), {"t": name}
                )
            ).scalar()
            if sequence is None:
                continue
            await conn.execute(
                text(
                    f"SELECT setval('{sequence}', "
                    f"GREATEST((SELECT COALESCE(MAX(id), 0) FROM {name}), "
                    f"(SELECT last_value FROM {sequence})))"
                )
            )

    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session

    await engine.dispose()


async def _account_with_everything(session, label: str) -> tuple[int, str]:
    """A user carrying one row of every kind that points at a user.

    Deliberately maximal: the pre-fix endpoint failed on the FIRST of these it
    met, so a fixture carrying only one kind would under-report the damage.

    Returns ``(user_id, tag)``. The tag carries a unique suffix because the
    database is shared with the other gates in this job and several of these
    columns are UNIQUE — `device_tokens.device_token`, `users.firebase_uid`,
    `oscars_pools.code`, `oscars_pool_members.member_token`.
    """
    import uuid

    import app.models.models as m

    tag = f"{label}-{uuid.uuid4().hex[:8]}"

    sport = (
        await session.execute(select(m.Sport).where(m.Sport.key == "basketball_nba"))
    ).scalar_one_or_none()
    if sport is None:
        sport = m.Sport(key="basketball_nba", name="NBA")
        session.add(sport)
        await session.flush()

    user = m.User(firebase_uid=f"fb-{tag}", email=f"{tag}@example.com")
    session.add(user)
    await session.flush()

    team = m.Team(sport_id=sport.id, name=f"Team {tag}")
    market = m.FuturesMarket(
        source=f"kalshi-{tag}", external_id=f"X-{tag}", name=f"Market {tag}"
    )
    pool = m.OscarsPool(
        name=f"Pool {tag}", code=uuid.uuid4().hex[:8], created_by_name=label
    )
    session.add_all([team, market, pool])
    await session.flush()

    outcome = m.FuturesOutcome(
        market_id=market.id, external_id=f"Y-{tag}", name="Yes", current_probability=0.5,
    )
    session.add(outcome)
    await session.flush()

    session.add_all([
        m.UserPreference(user_id=user.id, onboarding_completed=True),
        m.UserPin(user_id=user.id, pin_type="event", target_id=1),
        m.UserFavorite(user_id=user.id, team_id=team.id),
        m.DeviceToken(device_token=f"token-{tag}", platform="ios", user_id=user.id),
        m.UserPrediction(
            user_id=user.id, market_id=market.id, guess="over",
            threshold=50, actual_probability=0.5, correct=True,
        ),
        m.UserSeenMarket(user_id=user.id, item_type="event", item_id=1),
        m.DiscoverInteraction(
            user_id=user.id, action="swipe", item_type="event", item_id="1",
        ),
        m.OscarsPoolMember(
            pool_id=pool.id, user_id=user.id, display_name=tag,
            member_token=f"member-{tag}",
        ),
        # The session fields are populated deliberately and are NOT incidental
        # fixture noise: they are the device's persistent anonymous identity,
        # and a retained row that keeps one stays linkable to this
        # installation after deletion (CERT-2870). A fixture leaving them NULL
        # would let the repair pass without doing anything.
        m.SearchQueryLog(
            user_id=user.id, query=f"query-{tag}", session_id=f"session-{tag}",
        ),
        m.BugReport(
            user_id=user.id, user_email=f"{tag}@example.com",
            description=f"bug-{tag}", session_id=f"session-{tag}",
        ),
        m.PredictionChallenge(
            creator_user_id=user.id, challenge_code=uuid.uuid4().hex[:20],
            market_id=market.id, creator_guess="over", creator_threshold=50,
            creator_session_id=f"session-{tag}",
            friend_session_id=f"friend-session-{tag}",
        ),
    ])
    await session.flush()

    rodeo_game = m.GuessUserGame(
        user_id=user.id,
        game_kind="rodeo",
        day_pt=date(2025, 11, 15),
        client_game_id=f"cli-{tag}",
        score=3,
        correct_count=2,
        cards_count=3,
    )
    session.add(rodeo_game)
    await session.flush()
    session.add(
        m.GuessUserAnswer(
            game_id=rodeo_game.id,
            user_id=user.id,
            game_kind="rodeo",
            day_pt=rodeo_game.day_pt,
            card_index=0,
            card_id="srv-1",
            card_kind="chance",
            market_id=market.id,
            outcome_id=outcome.id,
            topic="Sports",
            categories_snapshot=["basketball", "NBA"],
            guess_value=52,
            answer_value=50,
            abs_error=2.0,
            signed_bias=2.0,
            is_correct=True,
            points=98,
        )
    )
    await session.commit()
    return user.id, tag


async def _delete_account(session, user_id: int, load_in=None) -> None:
    """Run the REAL endpoint handler, not a copy of its body.

    Calling `delete_account` itself is deliberate: a gate that restates the
    implementation only ever proves the restatement right. The commit is the
    one thing added here, because in the app it belongs to `get_db_rw` rather
    than to the handler.

    ``load_in`` optionally loads the user through a DIFFERENT session, which is
    how the handler is reached if FastAPI ever stops handing the dependency and
    the handler one cached session.
    """
    import app.models.models as m
    from app.routes.auth import DeletionRequest, delete_account

    loader = load_in or session
    user = (
        await loader.execute(select(m.User).where(m.User.id == user_id))
    ).scalar_one()

    result = await delete_account(
        user=user, db=session, body=DeletionRequest(manual_if_missing=True)
    )
    assert result == {"status": "deleted"}
    await session.commit()


async def _count(session, table: str, user_id: int) -> int:
    column = "creator_user_id" if table == "prediction_challenges" else "user_id"
    return (
        await session.execute(
            text(f"SELECT count(*) FROM {table} WHERE {column} = :u"), {"u": user_id}
        )
    ).scalar()


async def test_deleting_a_fully_populated_account_succeeds(db):
    """The headline. Before #678 this raised NotNullViolationError on the first
    owned table and the reviewer saw a spinner reset with no message.
    """
    import app.models.models as m

    user_id, _tag = await _account_with_everything(db, "headline")

    await _delete_account(db, user_id)

    remaining = (
        await db.execute(select(m.User).where(m.User.id == user_id))
    ).scalar_one_or_none()
    assert remaining is None, "the account row survived a deletion request"


@pytest.mark.parametrize("table", _OWNED_TABLES)
async def test_the_users_own_rows_are_gone(db, table):
    user_id, _tag = await _account_with_everything(db, "owned")

    # The strawman guard. "0 rows after" is the assertion, and 0 rows BEFORE
    # satisfies it without the endpoint doing anything — which is exactly what
    # happened while the fixture forgot to create an oscars_pool_members row
    # and this case passed green against an empty table.
    assert await _count(db, table, user_id) == 1, (
        f"the fixture created no {table} row, so the assertion below proves nothing"
    )

    await _delete_account(db, user_id)

    assert await _count(db, table, user_id) == 0, (
        f"{table} still holds rows for a deleted account — 'and all associated "
        "data' is the part of Guideline 5.1.1(v) that fails silently"
    )


async def test_kept_rows_keep_nothing_that_names_the_person(db):
    """Bug reports, challenges and the search corpus outlive the account, so
    the row stays and every identifying field goes — including the profile
    email copied onto a bug report, which nulling ``user_id`` alone would miss.
    """
    user_id, tag = await _account_with_everything(db, "kept")

    await _delete_account(db, user_id)

    for table in ["bug_reports", "search_query_logs", "prediction_challenges"]:
        assert await _count(db, table, user_id) == 0, (
            f"{table} still links to the deleted account"
        )

    surviving_bug = (
        await db.execute(
            text("SELECT user_id, user_email FROM bug_reports WHERE description = :d"),
            {"d": f"bug-{tag}"},
        )
    ).one()
    assert surviving_bug == (None, None), (
        f"the bug report survived carrying {surviving_bug} — the email is a "
        "direct identifier"
    )

    kept_query = (
        await db.execute(
            text("SELECT count(*) FROM search_query_logs WHERE query = :q"),
            {"q": f"query-{tag}"},
        )
    ).scalar()
    assert kept_query == 1, "the de-identified row should survive, not be deleted"


async def test_deidentified_rows_drop_persistent_session_identity_678(db):
    """CERT-2870's required test. Run through the REAL handler.

    The three rows that survive deletion each carry a `session_id` (the
    challenge calls it `creator_session_id`). That id is the device's, it lives
    in `UserDefaults`, and the app reuses it forever — so clearing `user_id`
    while leaving it behind keeps the row tied to the installation AND to
    everything the installation does next, moments after the app has told the
    reader that all associated data was permanently deleted.

    The fixture populates every one of those fields with a non-NULL value, so
    this cannot pass on an empty column.
    """
    user_id, tag = await _account_with_everything(db, "session")
    session_value = f"session-{tag}"

    # Strawman guard: the columns must actually be populated before deletion,
    # or "IS NULL afterwards" proves nothing at all.
    before = (
        await db.execute(
            text(
                "SELECT (SELECT count(*) FROM search_query_logs WHERE session_id = :s)"
                "     + (SELECT count(*) FROM bug_reports WHERE session_id = :s)"
                "     + (SELECT count(*) FROM prediction_challenges WHERE creator_session_id = :s)"
            ),
            {"s": session_value},
        )
    ).scalar()
    assert before == 3, f"fixture seeded {before} session-carrying rows, expected 3"

    await _delete_account(db, user_id)

    after = (
        await db.execute(
            text(
                "SELECT (SELECT count(*) FROM search_query_logs WHERE session_id = :s)"
                "     + (SELECT count(*) FROM bug_reports WHERE session_id = :s)"
                "     + (SELECT count(*) FROM prediction_challenges WHERE creator_session_id = :s)"
            ),
            {"s": session_value},
        )
    ).scalar()
    assert after == 0, (
        f"{after} retained row(s) still carry the deleted account's session id — "
        "they remain linkable to this installation and to its later activity"
    )

    # ...and the rows themselves are still there. De-identification keeps the
    # operational record; it does not quietly become a delete.
    kept = (
        await db.execute(
            text("SELECT count(*) FROM bug_reports WHERE description = :d"),
            {"d": f"bug-{tag}"},
        )
    ).scalar()
    assert kept == 1


async def test_the_other_participants_session_survives_deletion(db):
    """The refusal half, on real rows.

    A challenge has two sides. `friend_session_id` identifies the OTHER person,
    and a de-identification that reached it would be deleting a third party's
    data while satisfying this account's request.
    """
    user_id, tag = await _account_with_everything(db, "friend")

    await _delete_account(db, user_id)

    friend = (
        await db.execute(
            text(
                "SELECT count(*) FROM prediction_challenges "
                "WHERE friend_session_id = :f"
            ),
            {"f": f"friend-session-{tag}"},
        )
    ).scalar()
    assert friend == 1, "the other participant's session id was erased"


async def test_a_second_account_is_untouched(db):
    """The refusal half. A deletion scoped by anything other than this user's
    id — or a cascade reaching further than intended — takes someone else's
    data with it, and nothing in the response would say so.
    """
    victim_id, _victim_tag = await _account_with_everything(db, "victim")
    bystander_id, _bystander_tag = await _account_with_everything(db, "bystander")

    await _delete_account(db, victim_id)

    import app.models.models as m

    bystander = (
        await db.execute(select(m.User).where(m.User.id == bystander_id))
    ).scalar_one_or_none()
    assert bystander is not None, "deleting one account removed another"

    for table in _OWNED_TABLES:
        assert await _count(db, table, bystander_id) == 1, (
            f"{table} lost the other account's row"
        )
    for table in ["bug_reports", "search_query_logs", "prediction_challenges"]:
        assert await _count(db, table, bystander_id) == 1, (
            f"{table} de-identified the other account's row"
        )


async def test_it_does_not_matter_which_session_loaded_the_user(db):
    """The handler must not depend on the caller's session arrangement.

    FastAPI caches `get_db_rw` per request, so today `get_current_user` and the
    handler share a session and the stale-instance `expunge` is safe. Reached
    with a user loaded elsewhere, an unguarded `expunge` raises
    InvalidRequestError and "delete my account" 500s. Found by driving a real
    HTTP request at the route rather than its statements.
    """
    from sqlalchemy.ext.asyncio import async_sessionmaker

    import app.models.models as m

    user_id, _tag = await _account_with_everything(db, "foreign")

    other_session = async_sessionmaker(db.bind, expire_on_commit=False)()
    try:
        await _delete_account(db, user_id, load_in=other_session)
    finally:
        await other_session.close()

    assert (
        await db.execute(select(m.User).where(m.User.id == user_id))
    ).scalar_one_or_none() is None


async def test_deleting_an_account_that_has_nothing_still_works(db):
    """The boundary the old code DID handle, kept so a fix aimed at populated
    accounts cannot regress the empty one.
    """
    import app.models.models as m

    user = m.User(firebase_uid="fb-empty", email="empty@example.com")
    db.add(user)
    await db.commit()

    await _delete_account(db, user.id)

    assert (
        await db.execute(select(m.User).where(m.User.id == user.id))
    ).scalar_one_or_none() is None


async def test_a_players_picks_stay_and_lead_back_to_nobody_16556(db):
    """An Arena or friends-and-family pick names its player in two ways: the grader,
    and the account number inside the saved card. A round also names the link it came
    by, whose label can be somebody's name. The vote stays. All three go, and so do
    the person's rounds and Arena profile. Somebody else's picks are not touched.
    """
    from datetime import UTC, datetime

    import app.models.models as m
    from app.services import friends_round_service, taste_arena_service

    surface = taste_arena_service.TASTE_ARENA_SURFACE
    people = {}
    for label in ("player", "friend"):
        user_id, tag = await _account_with_everything(db, label)
        people[label] = (user_id, tag)
        for n in (1, 2):
            card = {
                "user_id": user_id,
                "grader_id": user_id,
                "invite_id": f"invite-{tag}",
                "verdict": "a_better",
            }
            db.add(
                m.RankingGrade(
                    slate_id=f"{tag}-{n}", surface=surface, grader=f"user:{user_id}",
                    expert=False, position=1, item_key="1:2", grade="interesting",
                    served_card_json=card,
                )
            )
        for identity in (
            friends_round_service.identity(user_id),
            taste_arena_service.profile_identity(user_id),
        ):
            db.add(
                m.DurableStateSnapshot(
                    identity=identity, schema_version="v1", generation=1,
                    generated_at=datetime.now(UTC), payload={}, checksum="x",
                    complete=True, source="test",
                )
            )
    await db.commit()

    async def left_of(label):
        user_id, tag = people[label]
        picks = (
            await db.execute(
                select(m.RankingGrade.grader, m.RankingGrade.served_card_json)
                .where(m.RankingGrade.slate_id.in_([f"{tag}-1", f"{tag}-2"]))
            )
        ).all()
        documents = (
            await db.execute(
                text(
                    "SELECT count(*) FROM durable_state_snapshots "
                    "WHERE identity LIKE '%-round:' || CAST(:u AS text) "
                    "OR identity LIKE 'taste-arena-profile:' || CAST(:u AS text)"
                ),
                {"u": str(user_id)},
            )
        ).scalar()
        return picks, documents

    before, documents = await left_of("friend")
    assert (len(before), documents) == (2, 2), "the fixture saved nothing to protect"

    user_id, tag = people["player"]
    await _delete_account(db, user_id)

    picks, documents = await left_of("player")
    assert documents == 0, "the person's rounds or Arena profile survived"
    assert [card["verdict"] for _g, card in picks] == ["a_better"] * 2
    assert all(grader.startswith("deleted:") for grader, _c in picks)
    # The two picks still belong to one person, whom no number leads back to.
    (stand_in,) = {card["user_id"] for _g, card in picks}
    assert {card["grader_id"] for _g, card in picks} == {stand_in}
    assert isinstance(stand_in, int) and stand_in != user_id
    assert str(user_id) not in {grader.split(":")[-1] for grader, _c in picks}
    assert not any("invite_id" in card for _g, card in picks)

    assert await left_of("friend") == (before, 2), "somebody else's picks changed"


async def test_a_persons_probability_radar_goes_with_the_account_16662(db):
    """The radar keeps one document per person: their editions, worked out from
    their own picks. It is theirs alone, so it is removed outright, and nobody
    else's is touched."""
    from datetime import UTC, datetime

    import app.models.models as m
    from app.services import probability_radar_service

    people = {}
    for label in ("player", "friend"):
        user_id, _tag = await _account_with_everything(db, label)
        people[label] = user_id
        db.add(
            m.DurableStateSnapshot(
                identity=probability_radar_service.identity(user_id),
                schema_version=probability_radar_service.SCHEMA_VERSION,
                generation=1, generated_at=datetime.now(UTC),
                payload={"count": 1, "editions": []}, checksum="x",
                complete=True, source="test",
            )
        )
    await db.commit()

    async def kept(label):
        return (
            await db.execute(
                text("SELECT count(*) FROM durable_state_snapshots WHERE identity = :i"),
                {"i": probability_radar_service.identity(people[label])},
            )
        ).scalar()

    assert (await kept("player"), await kept("friend")) == (1, 1), "nothing to protect"
    await _delete_account(db, people["player"])
    assert await kept("player") == 0, "the person's radar survived their account"
    assert await kept("friend") == 1, "somebody else's radar was removed"


async def test_what_people_picked_still_loads_after_an_account_is_erased_16556(db):
    """An erased account's picks keep a number that no account can have. It is too large
    for the ``users.id`` column, and the results look up who made the older picks. So
    those picks have to stay out of the lookup and still be counted.
    """
    import app.models.models as m
    from app.services import pick_results, taste_arena_service

    async def pairs() -> dict[str, int]:
        views = (await pick_results.load_results(db))["views"]
        return {view["id"]: view["pairs"] for view in views}

    # Other gates share this database, so only what these three add is counted.
    before = await pairs()
    people = {}
    for label, level in (("leaver", "admin"), ("reader", "reader"), ("boss", "owner")):
        user_id, tag = await _account_with_everything(db, label)
        people[label] = user_id
        await db.execute(
            m.User.__table__.update()
            .where(m.User.id == user_id)
            .values(access_level=level)
        )
        db.add(
            m.RankingGrade(
                slate_id=tag, surface=taste_arena_service.TASTE_ARENA_SURFACE,
                grader=f"{label} example", expert=level != "reader", position=1,
                item_key="101:102", grade="interesting",
                # As a pick was saved before picks said whose they were.
                served_card_json={
                    "user_id": user_id, "card_a_id": 101, "card_b_id": 102,
                    "card_a_title": "Invented card", "card_b_title": "Another one",
                    "verdict": "a_better",
                },
            )
        )
    await db.commit()

    async def added() -> dict[str, int]:
        now = await pairs()
        return {view: now[view] - before[view] for view in now}

    assert await added() == {"owner": 1, "friends": 0, "everyone": 3}
    await _delete_account(db, people["leaver"])
    assert await added() == {"owner": 1, "friends": 0, "everyone": 3}
    # Erased alone, with nobody else's older pick beside it.
    await _delete_account(db, people["reader"])
    await _delete_account(db, people["boss"])
    assert await added() == {"owner": 0, "friends": 0, "everyone": 3}
