"""#4962 — the enrichment PASS spends the candidate queries, and its quota.

`_image_query_candidates` decides WHAT to ask Pexels; this file is about what
`enrich_market_images` actually does with the list. Three things have to hold,
and none of them is visible from the pure function:

1. the category-qualified query goes first, and the bare one is only reached
   when the qualified one found nothing — a row can gain a picture, never lose
   one;
2. a row costs at most two requests, never a retry loop;
3. a PASS costs at most `limit` requests. The beat asks for `limit=200` six
   times a day against Pexels' 200 req/hr, so a fallback that spent a second
   request per row unchecked would double a pass into the quota wall. A row the
   budget runs out on keeps `image_url IS NULL` and is the next pass's first
   row — the select is ordered by `volume_24h desc`.

Rows are the SELECT's `(id, name, llm_sport_category, event_id)`.
The fake session is deliberately dumb: the task's first `execute` is its SELECT
and every later one is an UPDATE it wrote. Nothing here touches a database.
"""

import contextlib

import pytest

from app.tasks import enrich_markets


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _FakeSession:
    def __init__(self, rows):
        self._rows = rows
        self._selected = False
        self.updates = 0
        self.committed = False

    async def execute(self, statement):
        if not self._selected:
            self._selected = True
            return _FakeResult(self._rows)
        self.updates += 1
        return None

    async def commit(self):
        self.committed = True


@pytest.fixture
def rig(monkeypatch):
    """Arm the task with a fake session, a real key and no inter-row sleep."""
    monkeypatch.setattr(enrich_markets, "PEXELS_API_KEY", "test-key")

    async def _no_sleep(_seconds):
        return None

    monkeypatch.setattr(enrich_markets.asyncio, "sleep", _no_sleep)

    def _arm(rows, answer):
        session = _FakeSession(rows)

        @contextlib.asynccontextmanager
        async def _session(*_args, **_kwargs):
            yield session

        monkeypatch.setattr(enrich_markets, "get_task_session", _session)

        asked: list[str] = []

        async def _fetch(query, *, market_id=None, exclude_people=False):
            _ = (market_id, exclude_people)
            asked.append(query)
            return answer(query)

        monkeypatch.setattr(enrich_markets, "_fetch_pexels_image", _fetch)
        return session, asked

    return _arm


PHOTO = ("https://images.pexels.com/photos/1/a.jpeg?auto=compress&w=1200", 1200, 800)

#: A non-sports 2-candidate #4962 specimen ("Federal Election Winner", `llm_sport_category='politics'`).
ELECTION_SPECIMEN = (109001, "Federal Election Winner", "politics", None)


@pytest.mark.asyncio
async def test_the_qualified_query_goes_first_and_the_bare_one_is_never_asked(rig):
    session, asked = rig([ELECTION_SPECIMEN], lambda _q: PHOTO)

    stats = await enrich_markets.enrich_market_images(limit=10)

    assert asked == [
        "Federal Election politics"
    ], "the category-qualified query must be the one that fetched the picture"
    assert stats["found"] == 1 and stats["requests"] == 1
    assert session.updates == 1


@pytest.mark.asyncio
async def test_the_bare_query_is_the_fallback_when_the_qualified_one_finds_nothing(rig):
    _session, asked = rig(
        [ELECTION_SPECIMEN],
        lambda q: None if q == "Federal Election politics" else PHOTO,
    )

    stats = await enrich_markets.enrich_market_images(limit=10)

    assert asked == ["Federal Election politics", "Federal Election"]
    assert stats["found"] == 1, "the row lost a picture it would have had before #4962"
    assert stats["requests"] == 2


@pytest.mark.asyncio
async def test_a_row_costs_at_most_two_requests_even_when_nothing_is_found(rig):
    _session, asked = rig([ELECTION_SPECIMEN], lambda _q: None)

    stats = await enrich_markets.enrich_market_images(limit=10)

    assert len(asked) == 2
    assert stats["found"] == 0 and stats["errors"] == 1
    assert stats["fetched"] == 1, "`fetched` counts MARKETS; `requests` counts calls"


@pytest.mark.asyncio
async def test_a_row_with_no_category_signal_asks_exactly_once(rig):
    _session, asked = rig(
        [(1, "Manchester United title", "other", None)], lambda _q: PHOTO
    )

    await enrich_markets.enrich_market_images(limit=10)

    assert asked == ["Manchester United title"]


@pytest.mark.asyncio
async def test_the_pass_never_spends_more_requests_than_its_limit(rig):
    # Four rows, every qualified query missing, so each row wants two requests.
    rows = [(i, f"Federal Election {i} Winner", "politics", None) for i in range(4)]
    _session, asked = rig(rows, lambda _q: None)

    stats = await enrich_markets.enrich_market_images(limit=3)

    assert len(asked) == 3, f"a pass with limit=3 issued {len(asked)} Pexels requests"
    assert stats["requests"] == 3


@pytest.mark.asyncio
async def test_the_budget_is_requests_not_rows_so_a_clean_pass_is_unchanged(rig):
    # Every qualified query hits: five rows, five requests — exactly what this
    # task spent for five rows before the fallback existed.
    rows = [(i, f"Team {i} championship", "soccer", None) for i in range(5)]
    session, asked = rig(rows, lambda _q: PHOTO)

    stats = await enrich_markets.enrich_market_images(limit=5)

    assert len(asked) == 5
    assert stats["requests"] == 5 and stats["found"] == 5
    assert session.updates == 5


@pytest.mark.asyncio
async def test_a_blank_query_row_is_skipped_without_spending_a_request(rig):
    _session, asked = rig(
        [(1, "Will the A?", None, None), ELECTION_SPECIMEN], lambda _q: PHOTO
    )

    await enrich_markets.enrich_market_images(limit=10)

    assert asked == ["Federal Election politics"]


# ---------------------------------------------------------------------------
# The D51 re-pick path's interlock (scripts/repair_4962_market_image_repick.py).
# ---------------------------------------------------------------------------


class TestTheRepickInterlock:
    """Clearing a picture is only a repair if the NEXT pick asks something else.

    The script refuses any row whose query the deployed code rebuilds
    identically — otherwise it deletes a photograph and re-fetches the same one.
    """

    @staticmethod
    def _script():
        import importlib.util
        import pathlib

        path = (
            pathlib.Path(__file__).resolve().parents[1]
            / "scripts"
            / "repair_4962_market_image_repick.py"
        )
        spec = importlib.util.spec_from_file_location("repair_4962", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_both_filed_rows_get_a_different_query(self):
        script = self._script()
        for name, category in [
            ("Will Taylor Swift meet with Pope Leo XIV before 2027?", "entertainment"),
        ]:
            old, new, changed = script.query_changed(name, category)
            assert changed, f"{name!r} would re-fetch the same photograph: {old!r}"
            assert old != new

    def test_the_legacy_extractor_reproduces_the_filed_defect(self):
        # The comparison is only worth anything if the "old" side is really the
        # query that fetched the Thunderbirds and the swimmer.
        script = self._script()
        assert (
            script._legacy_image_keywords("Presidents Cup Winner", "golf")
            == "Presidents Cup"
        )
        assert (
            script._legacy_image_keywords(
                "Will Taylor Swift meet with Pope Leo XIV before 2027?", "entertainment"
            )
            == "Will Taylor Swift meet"
        )

    def test_a_row_the_fix_does_not_move_is_reported_unchanged(self):
        # A name that reduces to its own category gains nothing and must not be
        # cleared.
        script = self._script()
        _old, _new, changed = script.query_changed("politics", "politics")
        assert changed is False

    def test_the_10326_row_is_refused_on_the_build_that_fetched_the_lioness(
        self, monkeypatch
    ):
        # 61040985's lioness came from #4962's OWN qualified query, which already
        # differs from legacy — so "changed vs legacy" alone passes on the very
        # build that fetched it. The recorded fetching query must refuse there.
        script = self._script()
        fetched = script.FETCHED_BY_QUERY[61040985]
        name, category, _photo = script.PINNED_SPECIMENS[61040985]
        old, new, changed = script.query_changed(name, category, fetched)
        assert (old, new, changed) == (
            "Packers Lions football",
            "american football stadium field",
            True,
        )

        def pre_10326(_name, _category):
            return ["Packers Lions football", "Packers Lions"]

        monkeypatch.setattr(script, "_image_query_candidates", pre_10326)
        assert script.query_changed(name, category)[2] is True  # the hole
        assert script.query_changed(name, category, fetched)[2] is False

    def test_the_default_scope_is_exactly_the_filed_rows(self):
        script = self._script()
        assert script._parse_ids(None) == (16757297, 109295, 61040985)
        assert script._parse_ids("61040985") == (61040985,)
        import pytest

        assert script._parse_ids("109295") == (109295,)
        with pytest.raises(ValueError, match="only narrow"):
            script._parse_ids("1, 2 3")

    def test_the_producer_app_is_the_main_app_not_heavy(self):
        # `app.tasks.enrich_market_images` is not in HEAVY_TASKS, so the deploy
        # that will re-pick these rows is `bainluck`. If that ever changes, this
        # fails rather than the script silently gating on the wrong app.
        from app.tasks import HEAVY_TASKS

        script = self._script()
        assert "app.tasks.enrich_market_images" not in HEAVY_TASKS
        assert script.PRODUCER_APP == "bainluck"


class TestPinnedImageRepair:
    """SQLite executes the portable UPDATE predicates; not a PG scheduling test."""

    @staticmethod
    def specimen(script, market_id=109295, **changes):
        from types import SimpleNamespace

        name, category, photo = script.PINNED_SPECIMENS[market_id]
        values = dict(
            id=market_id,
            name=name,
            llm_sport_category=category,
            status="open",
            image_url=f"https://images.pexels.com/photos/{photo}/pexels-photo-{photo}.jpeg?auto=compress",
            image_width=940,
            image_height=650,
        )
        values.update(changes)
        return SimpleNamespace(**values)

    def test_replaced_image_or_changed_identity_is_out_of_scope(self):
        script = TestTheRepickInterlock._script()
        row = self.specimen(script)
        assert script.is_filed_bad_image(row)
        lioness = self.specimen(script, market_id=61040985)
        assert script.is_filed_bad_image(lioness)
        assert not script.is_filed_bad_image(
            self.specimen(script, market_id=61040985, name="Bears vs. Lions")
        )
        for changes in [
            dict(name="Different question"),
            dict(llm_sport_category="golf"),
            dict(image_url=None),
            dict(image_url="https://example.com/good.jpeg"),
            dict(image_url=row.image_url.replace("images.pexels.com", "example.com")),
        ]:
            assert not script.is_filed_bad_image(self.specimen(script, **changes))

    @staticmethod
    def session(script, rows):
        import sqlite3

        db = sqlite3.connect(":memory:")
        db.execute(
            "CREATE TABLE futures_markets (id INTEGER PRIMARY KEY, name TEXT, llm_sport_category TEXT, status TEXT, image_url TEXT, image_width INTEGER, image_height INTEGER)"
        )
        db.execute(
            f"CREATE TABLE {script.BACKUP_TABLE} (id INTEGER PRIMARY KEY, image_url TEXT, image_width INTEGER, image_height INTEGER)"
        )
        for row in rows:
            db.execute(
                "INSERT INTO futures_markets VALUES (?, ?, ?, ?, ?, ?, ?)",
                tuple(getattr(row, c) for c in script.CAPTURED_COLUMNS),
            )
            db.execute(
                f"INSERT INTO {script.BACKUP_TABLE} VALUES (?, ?, ?, ?)",
                (row.id, row.image_url, row.image_width, row.image_height),
            )
        db.commit()

        class Session:
            async def execute(self, statement, params):
                # SQLite covers predicates; the real-PG gate covers row locking.
                return db.execute(str(statement).removesuffix(" FOR UPDATE"), params)

            async def rollback(self):
                db.rollback()

        return db, Session()

    def test_exact_backup_allows_clear_including_null_dimensions(self):
        import asyncio

        script = TestTheRepickInterlock._script()
        row = self.specimen(script, image_width=None, image_height=None)
        db, session = self.session(script, [row])
        assert asyncio.run(script.clear_captured_rows(session, [row]))
        assert db.execute("SELECT image_url FROM futures_markets").fetchone() == (None,)
        assert db.execute(
            f"SELECT image_url FROM {script.BACKUP_TABLE}"
        ).fetchone() == (row.image_url,)

    def test_changes_after_snapshot_refuse_and_rollback_earlier_clear(self):
        import asyncio

        script = TestTheRepickInterlock._script()
        rows = [self.specimen(script, 16757297), self.specimen(script)]
        mutations = [
            ("futures_markets", "name", "Different question"),
            ("futures_markets", "llm_sport_category", "politics"),
            ("futures_markets", "status", "resolved"),
            ("futures_markets", "image_url", "https://example.com/good.jpeg"),
            ("futures_markets", "image_width", 123),
            ("futures_markets", "image_height", 456),
            (script.BACKUP_TABLE, "image_url", "https://example.com/stale.jpeg"),
            (script.BACKUP_TABLE, "image_width", 123),
            (script.BACKUP_TABLE, "image_height", 456),
        ]
        for table, column, value in mutations:
            db, session = self.session(script, rows)
            # Simulate commit between operator snapshot/precheck and UPDATE.
            db.execute(
                f"UPDATE {table} SET {column} = ? WHERE id = ?", (value, rows[1].id)
            )
            db.commit()
            assert not asyncio.run(script.clear_captured_rows(session, rows)), (
                table,
                column,
            )
            assert db.execute(
                "SELECT image_url FROM futures_markets WHERE id = ?", (rows[0].id,)
            ).fetchone() == (rows[0].image_url,)
            assert db.execute(
                f"SELECT {column} FROM {table} WHERE id = ?", (rows[1].id,)
            ).fetchone() == (value,)
            db.close()
