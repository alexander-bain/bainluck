"""#14080. Exercise a previously unseen stock URL without relying on any portrait."""

import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.tasks import enrich_markets
from app.utils import discover_image_policy as policy

STOCK = "https://images.pexels.com/photos/901234567/pexels-photo-901234567.jpeg?w=900"
DEADLINE = datetime(2026, 12, 31, tzinfo=UTC)
JENSEN = f"How many Jensen Huang affairs will be reported by {DEADLINE:%B %d}?"
TITLES = (
    JENSEN,
    "How many Jensen Huang interviews will air this week?",
    "When will Jensen Huang speak next?",
    "Will Jensen Huang's next keynote be in June?",
    "Will the board replace Jensen Huang?",
    "Will Sam Altman return to the board?",
    "Who will interview Satya Nadella next?",
    "Tim Cook’s successor announced this year?",
    "Mark Zuckerberg vs. Elon Musk",
    "What will Lisa Su unveil next?",
    "Will Sundar Pichai still be CEO in May?",
    "Will Dario Amodei appear on the podcast?",
    "What did Demis Hassabis say about AI?",
    "Will the CEO be Mira Murati?",
    "Will Linus Torvalds speak at the event?",
    "Taylor Swift and Travis Kelce dating?",
    "How many times will Selena Gomez be mentioned?",
    "Will the next host be Pedro Pascal?",
    "Rumors about Ariana Grande by Friday?",
    "Which show will feature Zendaya Coleman?",
    "Florence Pugh's next appearance",
    "What will Beyoncé Knowles release next?",
    "Will Saoirse Ronan be on the cover?",
    "Where will Ana de Armas appear?",
    "Did the magazine interview Lupita Nyong’o?",
    "When will Keanu Reeves appear in public?",
    "Will Jean-Pierre Martin start a new tour?",
    "Xi Jinping out before 2027?",
    "Who will replace Emmanuel Macron?",
    "Will Keir Starmer call an election?",
    "When will Ursula von der Leyen speak?",
    "Will Kamala Harris run again?",
    "Will Alexandria Ocasio-Cortez run for president?",
    "Zhang Youxia sentenced to prison before 2027?",
    "What will J.D. Vance say in the debate?",
    "How many votes will Gavin Newsom receive?",
    "Will the next candidate be Nikki Haley?",
    "Will Donald Trump buy land?",
    "Will Trump buy land?",
    "Who will be Trump's next Press Secretary?",
    "Will José María Cruz run again?",
    "Will Pat Doe Jr. file an appeal?",
)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    as_of = DEADLINE.replace(day=1).timestamp()
    monkeypatch.setattr(time, "time", lambda: as_of)


def card(title, mid=1, url=STOCK):
    return {
        "type": "futures",
        "data": {
            "id": mid,
            "name": title,
            "image_url": url,
            "image_credit": "Pexels",
            "image_width": 900,
            "image_height": 600,
        },
    }


@pytest.mark.parametrize("title", TITLES)
def test_person_title_even_if_register_unavailable(monkeypatch, title):
    # Check the normal registry path as well as the missing-art fallback.
    normal = policy.sanitize_discover_feed_item(card(title))["data"]
    assert not policy.is_stock_photo_url(normal["image_url"])
    assert policy.person_stock_veto(title)
    monkeypatch.setattr(policy, "_REGISTER_CACHE", [{}])
    assert not policy.is_blocked_pexels_photo(STOCK)
    assert policy.should_skip_pexels_enrichment(title)
    assert policy.person_stock_veto(title)
    cached = card(title)
    data = policy.sanitize_discover_feed_item(cached)["data"]
    assert data["image_url"] is data["image_width"] is data["image_height"] is None
    assert data["image_monogram"] and not data.get("image_credit")
    assert cached["data"]["image_url"] == STOCK
    row = {"q": title, "market_id": 1, "image_url": STOCK}
    assert policy.sanitize_entertainment_response_images(row)["image_url"] is None


def test_how_many_keeps_exact_portrait_or_initials(monkeypatch):
    resolved = policy.resolve_discover_market_image(name=JENSEN, image_url=STOCK)
    assert "Jensen_Huang" in resolved["image_url"]
    assert resolved["image_presentation"] == "portrait"
    monkeypatch.setattr(policy, "_REGISTER_CACHE", [{}])
    mono = policy.resolve_discover_market_image(name=JENSEN, image_url=STOCK)["image_monogram"]
    assert (mono["kind"], mono["label"], mono["initials"]) == ("person", "Jensen Huang", "JH")


@pytest.mark.parametrize(
    "host",
    [
        "IMAGES.PEXELS.COM.:443",
        "www.pexels.com",
        "images.unsplash.com",
        "cdn.pixabay.com",
        "media.istockphoto.com",
        "image.shutterstock.com",
    ],
)
def test_stock_hosts_are_not_real_art(host):
    title = "When will Mina Harlow arrive?"
    data = policy.sanitize_discover_feed_item(card(title, url=f"https://{host}/new.jpg"))["data"]
    assert data["image_url"] is None
    url = "https://images.pexels.com.example.org/photo.jpg"
    assert policy.resolve_discover_market_image(name=title, image_url=url)["image_url"] == url


@pytest.mark.parametrize(
    "title",
    [
        "Will the incumbent win the election?",
        "Federal Election Winner",
        "2027 Women's Australian Open Winner",
        "Will it snow in New York City?",
        "How much will inflation rise?",
        "Central Bank of Colombia decision in October",
        "Houthi x Saudi Arabia effective ceasefire begins by Friday?",
        "Price of Dozen Eggs in September?",
        "Peak Severe Drought in Minas Gerais during the Coffee Growing Season?",
        "Will a future storm make landfall?",
    ],
)
def test_general_topics_keep_their_photos(title):
    assert not policy.person_stock_veto(title)
    assert policy.sanitize_discover_feed_item(card(title))["data"]["image_url"] == STOCK


def test_how_many_question_about_a_registered_institution_keeps_its_art():
    title = "How many Federal Reserve meetings this year?"
    assert not policy.person_stock_veto(title)
    assert "Eccles_Building" in policy.sanitize_discover_feed_item(card(title))["data"]["image_url"]


def test_bundle_cannot_borrow_stock_and_rewritten_titles_keep_veto():
    child = card("How much will inflation rise?")
    group = {"type": "bundle", "data": {"title": JENSEN, "items": [child]}}
    assert not policy.is_stock_photo_url(policy.sanitize_discover_feed_item(group)["data"]["image_url"])
    child["_raw_market_name"] = JENSEN
    policy.apply_discover_image_policy_in_place(child)
    assert child["data"]["image_url"] is None
    group["data"]["roundup"] = {
        "machinery_card": {
            "suppress_card_photo": True,
            "image_url": STOCK,
            "image_credit": "Pexels",
        }
    }
    assert STOCK not in str(policy.sanitize_discover_feed_item(group))


class OfflineDB:
    """Run the actual SQLAlchemy projections against a minimal in-memory schema."""

    def __init__(self, session):
        self.session = session
        self.reads = 0

    async def execute(self, stmt):
        self.reads += 1
        return self.session.execute(stmt)

    async def commit(self):
        self.session.commit()


@pytest.fixture
def db():
    import json

    with Session(create_engine("sqlite://")) as session:
        session.execute(text("CREATE TABLE entities (id INTEGER, kind TEXT, external_ref TEXT)"))
        session.execute(
            text(
                "INSERT INTO entities VALUES (1,'person','wikidata:Q111'),"
                "(2,'organization','wikidata:Q222'), (3,'person',NULL)"
            )
        )
        session.execute(
            text(
                "CREATE TABLE futures_markets (id INTEGER, name TEXT, market_metadata TEXT, "
                "event_id INTEGER, image_url TEXT, status TEXT, llm_sport_category TEXT, "
                "volume_24h INTEGER, image_width INTEGER, image_height INTEGER, updated_at TEXT)"
            )
        )
        for mid, (title, options) in enumerate([([1], []), ([2], [3]), ([2], []), ([], [])], 1):
            links = {"batch": "test", "title": title, "options": options}
            session.execute(
                text(
                    "INSERT INTO futures_markets VALUES "
                    "(:id,:name,:meta,NULL,NULL,'open',NULL,:vol,NULL,NULL,NULL)"
                ),
                {
                    "id": mid,
                    "name": JENSEN if mid == 4 else "Will the deal close?",
                    "meta": json.dumps({"cu_entity_links": links}),
                    "vol": 100 - mid,
                },
            )
        session.commit()
        yield OfflineDB(session)


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix", ["Jr.", "Sr.", "II", "III", "IV"])
async def test_counted_person_keeps_suffix_and_rejects_stock_even_after_rewrite(db, monkeypatch, suffix):
    monkeypatch.setattr(policy, "_REGISTER_CACHE", [{}])
    label = f"Mira Vale {suffix}"
    title = f"How many {label} appearances will be reported?"
    assert policy.should_skip_pexels_enrichment(title)
    assert policy.person_stock_veto(title)
    data = policy.sanitize_discover_feed_item(card(title))["data"]
    assert data["image_url"] is None
    mono = data["image_monogram"]
    assert (mono["kind"], mono["label"], mono["initials"]) == ("person", label, "MV")
    row = {"market_id": 5, "q": title, "image_url": STOCK}
    assert policy.sanitize_entertainment_response_images(row)["image_url"] is None

    db.session.execute(text("INSERT INTO futures_markets (id, name) VALUES (5, :title)"), {"title": title})
    cached = card("Another appearance?", 5)
    assert (await policy.guard_feed_stock_images(db, [cached]))[0]["data"]["image_url"] is None
    rewritten = {**row, "q": "Another appearance?"}
    assert (await policy.guard_entertainment_stock_images(db, rewritten))["image_url"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix", ["Jr.", "Sr.", "II", "III", "IV"])
@pytest.mark.parametrize("use_comma", [False, True])
async def test_suffixed_name_identity_separates_bare_namesake_with_or_without_comma(
    monkeypatch, suffix, use_comma
):
    """Checker 8109793806 #1: comma and non-comma suffixes keep distinct identity."""
    bare_url = "https://upload.wikimedia.org/wikipedia/commons/a/aa/Mira_Vale_bare.jpg"
    suffix_url = f"https://upload.wikimedia.org/wikipedia/commons/b/bb/Mira_Vale_{suffix.rstrip('.')}.jpg"
    sep = ", " if use_comma else " "
    label = f"Mira Vale{sep}{suffix}"
    title = f"How many {label} appearances will be reported?"
    bare_entry = {
        "kind": "person",
        "label": "Mira Vale",
        "url": bare_url,
        "presentation": "portrait",
        "credit": "Wikimedia",
    }
    suffix_entry = {
        "kind": "person",
        "label": f"Mira Vale {suffix}",
        "url": suffix_url,
        "presentation": "portrait",
        "credit": "Wikimedia",
    }

    # Both namesakes registered: must pick suffixed portrait, never bare namesake's.
    monkeypatch.setattr(
        policy,
        "_REGISTER_CACHE",
        [
            {
                "mira vale": bare_entry,
                f"portrait:{bare_url}": bare_entry,
                policy._fold_ascii(f"Mira Vale {suffix}"): suffix_entry,
                f"portrait:{suffix_url}": suffix_entry,
            }
        ],
    )
    resolved = policy.resolve_discover_market_image(name=title, image_url=None)
    assert resolved["image_url"] == suffix_url
    assert resolved["image_presentation"] == "portrait"
    feed_item = policy.sanitize_discover_feed_item(card(title, url=None))["data"]
    assert feed_item["image_url"] == suffix_url
    ent_row = policy.sanitize_entertainment_response_images({"q": title, "market_id": 9, "image_url": None})
    assert ent_row["image_url"] == suffix_url

    # Only bare namesake registered: must fall back to initials, never bare portrait.
    monkeypatch.setattr(
        policy,
        "_REGISTER_CACHE",
        [{"mira vale": bare_entry, f"portrait:{bare_url}": bare_entry}],
    )
    mono_resolved = policy.resolve_discover_market_image(name=title, image_url=None)
    assert mono_resolved["image_url"] is None
    assert (
        mono_resolved["image_monogram"]["kind"],
        mono_resolved["image_monogram"]["label"],
        mono_resolved["image_monogram"]["initials"],
    ) == ("person", label, "MV")
    feed_mono = policy.sanitize_discover_feed_item(card(title, url=None))["data"]
    assert feed_mono["image_url"] is None
    assert feed_mono["image_monogram"]["initials"] == "MV"
    ent_mono = policy.sanitize_entertainment_response_images({"q": title, "market_id": 9, "image_url": None})
    assert ent_mono["image_url"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix", ["", "Jr.", "Sr.", "II", "III", "IV"])
async def test_topic_word_surname_price_keeps_stock_veto_on_neutral_cache_replay(
    db, monkeypatch, suffix
):
    """Checker 8109793806 #2: surname 'Price' with no links/register still vetoes stock."""
    monkeypatch.setattr(policy, "_REGISTER_CACHE", [{}])
    label = f"Maren Price, {suffix}" if suffix else "Maren Price"
    title = f"How many {label} appearances will be reported?"
    assert policy.should_skip_pexels_enrichment(title)
    assert policy.person_stock_veto(title)
    assert policy.sanitize_discover_feed_item(card(title))["data"]["image_url"] is None
    assert policy.resolve_discover_market_image(name=title, image_url=STOCK)["image_url"] is None
    ent_row = {"market_id": 7, "q": title, "image_url": STOCK}
    assert policy.sanitize_entertainment_response_images(ent_row)["image_url"] is None

    db.session.execute(
        text("INSERT INTO futures_markets (id, name) VALUES (7, :title)"),
        {"title": title},
    )
    cached = card("Another appearance?", 7)
    assert (await policy.guard_feed_stock_images(db, [cached]))[0]["data"]["image_url"] is None
    rewritten = {**ent_row, "q": "Another appearance?"}
    assert (await policy.guard_entertainment_stock_images(db, rewritten))["image_url"] is None


@pytest.mark.parametrize(
    "topic_title",
    [
        "Price of Dozen Eggs in September?",
        "Bitcoin Price above $100k?",
        "Gold Price on May 1?",
    ],
)
def test_price_topic_headlines_still_keep_stock(topic_title):
    assert not policy.person_stock_veto(topic_title)
    assert policy.sanitize_discover_feed_item(card(topic_title))["data"]["image_url"] == STOCK


def test_oil_price_ticker_is_not_classified_as_person():
    assert not policy.person_stock_veto("Oil Price (WTI) on Jun 10, 2026?")
    assert policy.classify_market_visual_subject("Oil Price (WTI) on Jun 10, 2026?").kind == "organization"


@pytest.mark.asyncio
async def test_named_bundle_withholds_stock_on_members_and_keeps_verified_banner(db):
    db.session.execute(text(
        "INSERT INTO futures_markets (id, name) VALUES (5, 'Second appearance?'), (6, 'Third appearance?')"
    ))
    items = [card("Second appearance?", 5), card("Third appearance?", 6, None)]
    title = "How many Mira Vale appearances will be reported?"
    bundle = {"type": "bundle", "data": {"title": title, "items": items, "image_url": None}}
    sanitized = policy.sanitize_discover_feed_item(bundle)
    checked = (await policy.guard_feed_stock_images(db, [sanitized]))[0]["data"]
    assert checked["image_url"] is None
    assert checked["image_monogram"]["initials"] == "MV"
    assert [child["data"]["image_url"] for child in checked["items"]] == [None, None]
    assert not checked["items"][0]["data"].get("image_credit")
    assert items[0]["data"]["image_url"] == STOCK

    portrait = policy.resolve_discover_market_image(name=JENSEN)["image_url"]
    bundle["data"].update(title=JENSEN, image_url=portrait)
    verified = policy.sanitize_discover_feed_item(bundle)["data"]
    assert verified["image_url"] == portrait
    assert verified["image_presentation"] == "portrait"
    assert STOCK not in str(verified)


@pytest.mark.asyncio
async def test_linked_people_and_source_title_checked_in_bulk_on_cache_hit(db):
    items = [card("Will the deal close?", mid) for mid in range(1, 5)]
    output = await policy.guard_feed_stock_images(db, items)
    assert [it["data"]["image_url"] for it in output] == [None, None, STOCK, None]
    assert db.reads == 2
    assert all(it["data"]["image_url"] == STOCK for it in items)
    assert "cu_entity_links" not in str(output)
    group = {"type": "bundle", "data": {"title": "Deals", "items": items}}
    checked = (await policy.guard_feed_stock_images(db, [group]))[0]["data"]
    assert checked["image_url"] is None
    assert checked["items"][2]["data"]["image_url"] == STOCK
    ent = {"themes": [{"q": "Will the deal close?", "market_id": 1, "image_url": STOCK}]}
    assert (await policy.guard_entertainment_stock_images(db, ent))["themes"][0]["image_url"] is None


@pytest.mark.asyncio
async def test_missing_evidence_withholds_stock_and_no_stock_skips_sql(db):
    row = card("Will the deal close?", mid=55)
    assert (await policy.guard_feed_stock_images(db, [row]))[0]["data"]["image_url"] is None
    before = db.reads
    plain = [card("When?", url=None)]
    assert await policy.guard_feed_stock_images(db, plain) is plain
    assert db.reads == before


@pytest.mark.asyncio
async def test_enrichment_skips_people_before_any_provider_request(monkeypatch, db):
    asked = []

    @asynccontextmanager
    async def local_session():
        yield db

    async def fake_fetch(query, *, market_id, exclude_people):
        assert not db.session.in_transaction()
        asked.append(market_id)
        return STOCK, 900, 600

    async def no_sleep(_):
        pass

    monkeypatch.setattr(enrich_markets, "get_task_session", local_session)
    monkeypatch.setattr(enrich_markets, "PEXELS_API_KEY", "unused-fixture")
    monkeypatch.setattr(enrich_markets, "_fetch_pexels_image", fake_fetch)
    monkeypatch.setattr(enrich_markets.asyncio, "sleep", no_sleep)
    # A whole first page of ineligible rows must not starve the next topic.
    db.session.execute(
        text(
            "INSERT INTO futures_markets (id, name, status, volume_24h) "
            "VALUES (:mid, :title, 'open', 500)"
        ),
        [{"mid": 100 + i, "title": JENSEN} for i in range(100)],
    )
    result = await enrich_markets.enrich_market_images(limit=4)
    assert asked == [3]
    assert result["requests"] == 1


@pytest.mark.asyncio
async def test_cached_generic_photo_and_failed_lookup_do_not_leak(db):
    fallback = policy.resolve_discover_market_image(
        name="Will the election happen?",
        category="politics",
        allow_domain_fallback=True,
    )
    assert fallback["image_presentation"] == "backdrop"
    item = card("Will the election happen?", url=fallback["image_url"])
    item["data"].pop("image_credit")
    item["data"]["image_presentation"] = "photo"
    assert (await policy.guard_feed_stock_images(db, [item]))[0]["data"]["image_url"] is None

    class Unavailable:
        async def execute(self, _):
            raise RuntimeError("offline")

    cached = card("Will the deal close?")
    output = await policy.guard_feed_stock_images(Unavailable(), [cached])
    assert output[0]["data"]["image_url"] is None
    assert cached["data"]["image_url"] == STOCK


def test_directional_prefix_allows_region_but_keeps_directional_surname_veto():
    assert policy.person_stock_veto("Will Jordan West announce a new project?", "tech") is True
    assert policy.person_stock_veto("Will North Example crude oil production rise YoY?", "economics") is False
