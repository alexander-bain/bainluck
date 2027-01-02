"""#14080: a card wears the picture of what it is about, a picture of its topic, or none.

The recorded cards are the December reading (the date is in the fixture), which found 13 of
56 pictures showing something else. Each class below is tested beside its opposite: the refusal that a wrong
picture needs, and the right picture that the refusal must not cost.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from app.utils import discover_cu_art_binding as binding
from app.utils import discover_image_policy as policy
from app.utils.discover_image_policy import (
    _ESPN_TEAM_LOGOS,
    BLOCKED_PEXELS_PHOTO_IDS,
    _load_verified_register,
    person_stock_veto,
    sanitize_discover_feed_item,
    should_skip_pexels_enrichment,
)

RECORDED = json.loads((Path(__file__).parent / "fixtures" / "card_pictures_2026_12_23.json").read_text())["cards"]
ESPN = "https://a.espncdn.com/i/teamlogos/"
CREST = ESPN + "{}.png"
FLAG = "https://flagcdn.com/w320/{}.png"
STOCK = "https://images.pexels.com/photos/{0}/pexels-photo-{0}.jpeg"


def url_of(key: str) -> str:
    return _load_verified_register()[f"key:{key}"]["url"]


def card(title: str, section: str | None, *options: str, image: str | None = None, **more) -> dict:
    data = {
        "id": 1,
        "name": title,
        "llm_sport_category": section,
        "top_outcomes": [{"name": o} for o in options or ("Yes",)],
        "image_url": image,
        **more,
    }
    return sanitize_discover_feed_item({"type": "futures", "data": data})["data"]


ROGAN = 'Will "{}" be said during the next episode of the Joe Rogan Experience?'


def shown(title: str, section: str | None, *options: str, image: str | None = None) -> str | None:
    return picture(card(title, section, *options, image=image))


def picture(data: dict) -> str | None:
    """A short name for the picture: a crest's path, a flag's code, or a register key."""
    url = data["image_url"]
    if url is None:
        return None
    if url.startswith(ESPN):
        return url[len(ESPN) : -4]
    if "flagcdn.com" in url:
        return "flag:" + url.rsplit("/", 1)[1][:-4]
    return next(
        (k[4:] for k, e in _load_verified_register().items() if k.startswith("key:") and e["url"] == url),
        url,
    )


REVIEWED = json.loads((Path(__file__).parent / "fixtures" / "card_pictures_reviewed_14080.json").read_text())


@pytest.mark.parametrize("group", REVIEWED, ids=lambda g: g["about"])
def test_every_card_a_review_got_wrong_shows_its_own_picture(group):
    """Each of these wore a wrong picture, or lost its own, in some version of these rules."""
    wrong = [(title, section, leader, want, got) for title, section, leader, want in group["cards"]
             if (got := shown(title, section, leader)) != want]  # fmt: skip
    assert not wrong


# --- The recorded December reading ---------------------------------------------------


@pytest.mark.parametrize("seen", RECORDED, ids=lambda c: f"{c['group']}-{c['id']}")
def test_every_recorded_card_gets_the_picture_it_is_about(seen):
    expect = seen["expect"]
    want = expect and (CREST.format(expect[5:]) if expect.startswith("espn:") else url_of(expect))
    for stored in (seen["stored_image"], None):
        got = card(seen["title"], seen["section"], *seen["options"], image=stored)
        assert got["image_url"] == want
        again = sanitize_discover_feed_item({"type": "futures", "data": got})["data"]
        assert again["image_url"] == want, "a second pass has to keep the first pass's picture"


def test_the_record_holds_all_thirteen_and_all_nineteen():
    groups = [c["group"] for c in RECORDED]
    assert groups.count("something_else") == 13
    assert groups.count("general") == 19


# --- One name, many owners ----------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "section", "leader", "want"),
    [
        # Georgia: a school, a country and a state.
        ("College Football National Championship Winner", "football", "Georgia", "ncaa/500/61"),
        ("Georgia vs Portugal", "soccer", "Georgia", "flag:ge"),
        ("Georgian parliament election winner", "politics", "Georgian Dream", "flag:ge"),
        ("Georgia governor election winner?", "politics", "Republican", "flag:us"),
        # A place that several clubs share is settled by the league in the title.
        ("Pro Basketball Champion?", "basketball", "Indiana", "nba/500/ind"),
        ("WNBA Champion?", "basketball", "Indiana", "wnba/500/ind"),
        ("College Basketball Champion?", "basketball", "Indiana", "ncaa/500/84"),
        ("Pro Football Champion?", "football", "Buffalo", "nfl/500/buf"),
        ("World Series winner?", "baseball", "Texas", "mlb/500/tex"),
        ("College Football Playoff champion?", "football", "Texas", "ncaa/500/251"),
        # A mascot that several clubs share.
        ("Will the Panthers win the Stanley Cup?", "hockey", "Yes", "nhl/500/fla"),
        ("Will the Panthers make the playoffs?", "football", "Yes", "nfl/500/car"),
        ("College Football Playoff champion?", "football", "Oklahoma State Cowboys", "ncaa/500/197"),
        ("Big 12 champion?", "football", "UCLA Bruins", "ncaa/500/26"),
        # A club and a word for something else.
        ("WNBA champion?", "basketball", "Phoenix Mercury", "wnba/500/phx"),
        ("Will a spacecraft land on Mercury?", "science", "Yes", "batch2-space-race"),
        ("Mercury Prize winner?", "entertainment", "Jane Roe", None),
        ("Will the Seattle Storm win the WNBA title?", "basketball", "Yes", "wnba/500/sea"),
        ("LA Galaxy to win MLS Cup?", "soccer", "Yes", "soccer/500/187"),
        ("Galaxy above $1?", "crypto", "Yes", None),
        ("Cosmos above $10?", "crypto", "Yes", None),
        ("Avalanche above $40?", "crypto", "Yes", None),
        ("Will Kraken win the Stanley Cup?", "hockey", "Yes", "nhl/500/sea"),
        ("Kraken IPO?", "economics", "Yes", "nyse-ipo-exchange"),
        ("Utah Jazz Festival headliner", "entertainment", "Jane Roe", "batch8-music-and-grammys-2026"),
        ("Miami Heat Wave in July?", "weather", "Yes", "batch7-extreme-earth-2026"),
    ],
)
def test_a_shared_name_is_read_inside_its_contest(title, section, leader, want):
    if want == "domain-fallback-weather":
        assert card(title, section, leader)["image_url"] == _load_verified_register()["domain fallback weather"]["url"]
    else:
        assert shown(title, section, leader) == want


def test_the_womens_side_never_wears_another_clubs_crest():
    # Atlanta's women are the Dream, and Minnesota's hockey women are not the Wild.
    assert shown("Women's pro basketball champion", "basketball", "Atlanta") == "wnba/500/atl"
    assert shown("PWHL champion", "hockey", "Minnesota") == RINK
    # A European club and a school each wear one crest for both sides.
    assert shown("Chelsea FC Women vs Arsenal Women", "soccer", "Chelsea") == "soccer/500/363"
    assert shown("UConn women vs South Carolina women", "basketball", "South Carolina") == "ncaa/500/2579"


# --- The subject, not whoever else is in the title ------------------------------------


@pytest.mark.parametrize(
    ("title", "section", "leader"),
    [
        ("Will Jane Roe speak at Anthropic in San Francisco?", "tech", "Yes"),
        ("Will Jane Roe join the Dallas Cowboys?", "football", "Yes"),
        ("Will Tessa J. Brooks throw 3 touchdowns vs. the Buffalo Bills?", "football", "Yes"),
        ("Will Jane Roe open for Bruno Mars in Las Vegas?", "entertainment", "Yes"),
        ("Will Jane Roe visit China?", "politics", "Yes"),
    ],
)
def test_a_person_we_cannot_picture_brings_nobody_elses_picture(title, section, leader):
    assert card(title, section, leader)["image_url"] is None


@pytest.mark.parametrize(
    ("title", "section", "leader", "want"),
    [
        ("Will the Astros beat the Texas Rangers?", "baseball", "Yes", "mlb/500/hou"),
        ("Will the Lakers beat the Celtics?", "basketball", "Yes", "nba/500/lal"),
        ("Will Patrick Mahomes throw 3 touchdowns vs. the Buffalo Bills?", "football", "Yes", "patrick-mahomes-nfl"),
        ("Will Apple acquire Anthropic?", "tech", "Yes", "batch4-ai-and-big-tech-race"),
        ("Will Israel strike Iran?", "geopolitics", "Yes", "flag:il"),
        ("Will China invade Taiwan?", "geopolitics", "Yes", "flag:cn"),
    ],
)
def test_the_first_name_is_the_subject(title, section, leader, want):
    got = shown(title, section, leader)
    assert got == want or (want.startswith("patrick-mahomes") and "mahomes" in (got or ""))


@pytest.mark.parametrize(
    ("title", "section", "leader"),
    [
        ("Georgia vs Texas", "football", "Yes"),
        ("Texas Rangers vs Houston Astros", "baseball", "Yes"),
        ("Lakers or Celtics?", "basketball", "Yes"),
        ("Houston Rockets at New York Knicks", "basketball", "Yes"),
        ("Japan-North Korea clash?", "geopolitics", "Yes"),
        ("CFP National Championship Outcome", "football", "Georgia vs Notre Dame"),
        ("Will Ukraine and Russia sign a peace deal?", "geopolitics", "Yes"),
        ("Israel x Iran ceasefire?", "geopolitics", "Yes"),
        ("UFC 320: A. Roe vs B. Doe", "mma", "Yes"),
    ],
)
def test_two_equal_names_get_the_contests_picture(title, section, leader):
    url = card(title, section, leader)["image_url"]
    kinds = {e["url"]: e["kind"] for e in _load_verified_register().values()}
    assert url is None or kinds.get(url) == "topic"


def test_a_leader_we_do_not_know_does_not_hand_its_number_to_the_club_in_the_title():
    got = shown("Which team ends the Lakers' streak?", "basketball", "Slippery Creek Otters")
    assert got == "jpj-basketball-arena"
    assert shown("Will the Lakers' streak reach 12?", "basketball", "Yes") == "nba/500/lal"


def test_a_club_named_in_full_under_weather_or_crypto_is_not_the_club():
    index = binding.ClubIndex(_ESPN_TEAM_LOGOS)
    assert binding.club_logo_path(index, "Colorado Avalanche deaths this winter?", "weather", "Yes") is None
    assert binding.club_logo_path(index, "Colorado Avalanche win this week?", "hockey", "Yes") == "nhl/500/col"


@pytest.mark.parametrize(
    ("title", "section", "leader"),
    [("Big West champion?", "basketball", "UT Arlington Mavericks"), ("American Conference winner?", "football", "Charlotte 49ers")],
)  # fmt: skip
def test_a_league_is_not_read_as_a_person(title, section, leader):
    """ "Big West" looked like somebody's name, so the card lost even the sport's picture."""
    got = card(title, section, leader)
    assert got["image_presentation"] == "backdrop"
    assert got["image_monogram"] is None


def test_the_capitol_stands_for_washington_only():
    capitol = url_of("us-capitol-building")
    assert card("Will the shutdown end this week?", "politics", "Yes")["image_url"] == capitol
    for title in (
        "Hungary and Poland election pact?",
        "EU parliament censure vote?",
        "Will HART delay the Skyline rail line?",
    ):
        assert card(title, "politics", "Yes")["image_url"] != capitol


def test_the_leader_of_a_matchup_breaks_the_tie():
    title = "Texas Rangers vs Houston Astros"
    assert shown(title, "baseball", "Houston Astros") == "mlb/500/hou"
    assert shown(title, "baseball", "Texas Rangers") == "mlb/500/tex"


@pytest.mark.parametrize(
    ("title", "section", "leader", "wrong"),
    [
        ("New Mexico governor election?", "politics", "Deb Roe", "flag:mx"),
        ("Will the president pardon a turkey before Thanksgiving?", "politics", "Yes", "flag:tr"),
        ("Will Arkansas re-elect French Hill?", "politics", "Yes", "flag:fr"),
        ("South China Sea clash before July?", "geopolitics", "Yes", "flag:cn"),
        ("Will Chinese Taipei compete under a new name?", "politics", "Yes", "flag:cn"),
        ("British Columbia election winner?", "politics", "NDP", "flag:gb"),
        ("Northern Ireland border poll before 2030?", "politics", "Yes", "flag:ie"),
    ],
)
def test_a_countrys_name_inside_another_name_brings_no_flag(title, section, leader, wrong):
    assert shown(title, section, leader) != wrong


def test_a_country_that_is_the_subject_keeps_its_flag():
    assert shown("Next Prime Minister of Spain?", "politics", "Jane Roe") == "flag:es"
    assert shown("UK general election before 2027?", "politics", "Yes") == "flag:gb"
    assert shown("Turkey presidential election before 2028?", "politics", "Yes") == "flag:tr"
    assert shown("Next country to send humans to the Moon?", "science", "China") == "flag:cn"


@pytest.mark.parametrize(
    ("title", "section", "leader"),
    [
        ("Will it rain in Seattle on Wednesday?", "weather", "Yes"),
        ("Which day will the shutdown end?", "politics", "Wednesday"),
        ("Will artificial general intelligence arrive by 2030?", "tech", "Yes"),
        ("Will staff win severance in court?", "business", "Yes"),
        ("Who will be the last survivor of the debate?", "politics", "Yes"),
        ("Wildwood boardwalk repaired before summer?", "politics", "Yes"),
    ],
)
def test_a_plain_word_is_not_a_film(title, section, leader):
    kinds = {e["url"]: e["kind"] for e in _load_verified_register().values()}
    assert kinds.get(card(title, section, leader)["image_url"]) != "film"


def test_a_film_that_is_meant_keeps_its_poster():
    assert shown("Will Wednesday be renewed for season 3?", "entertainment", "Yes") == "wednesday-tv"
    assert shown('"Severance" wins Best Drama?', "entertainment", "Yes") in {"severance-tv", "the-emmy-awards"}


def test_companies_wear_their_own_mark_only_as_the_subject():
    assert (
        shown("How high will Meta (META) close at the end of December?", "economics", "$500")
        == "quarterly-revenue-meta"
    )
    assert shown("Will Meta Platforms, Inc. (META) hit (LOW) $720?", "economics", "No") == "quarterly-revenue-meta"
    assert shown("Will Nvidia be the largest company?", "tech", "Yes") == "nvidia-headquarters"
    assert shown("Which AI company defaults first?", "business", "Nscale") != "coreweave-inc"
    assert shown("Which AI company defaults first?", "business", "CoreWeave") == "coreweave-inc"
    assert shown("Which tech company buys CoreWeave?", "tech", "Lambda") != "coreweave-inc"
    assert shown("Amazon rainforest deforestation up?", "economics", "Yes") != "quarterly-revenue-amzn"
    # Airbnb has no picture here, so the exchange stands for it.
    assert shown("Will Airbnb, Inc. (ABNB) hit (LOW) $176?", "economics", "No") == "nyse-ipo-exchange"


# --- Pictures an earlier pass left on the card ------------------------------------------


@pytest.mark.parametrize(
    ("title", "section", "leader", "stored", "want"),
    [
        ("Georgia beats Notre Dame", "football", "Yes", CREST.format("ncaa/500/87"), "ncaa/500/61"),
        ("NBA champion?", "basketball", "New York Knicks", CREST.format("nba/500/bos"), "nba/500/ny"),
        ("New Mexico governor election?", "politics", "Deb Roe", FLAG.format("mx"), "flag:us"),
        ("WNBA champion?", "basketball", "Indiana", CREST.format("ncaa/500/84"), "wnba/500/ind"),
        ("WNBA champion?", "basketball", "Indiana", "wednesday-tv", "wnba/500/ind"),
        ("Best Picture winner?", "entertainment", "An Unseen Film", "obsession-2026", "batch3-cast-delayed-cancelled"),
    ],
)
def test_stored_art_of_yesterdays_subject_goes(title, section, leader, stored, want):
    stored = stored if stored.startswith("https") else url_of(stored)
    assert shown(title, section, leader, image=stored) == want


def test_a_stored_logo_of_a_club_we_do_not_list_stays():
    """We cannot name it, but it is the right sport, so it is better than a general picture."""
    stored = CREST.format("soccer/500/131")
    assert card("Bundesliga winner", "soccer", "Bayer Leverkusen", image=stored)["image_url"] == stored
    assert card("Pro Football Champion?", "football", "Jane Roe FC", image=stored)["image_url"] != stored


def test_stock_photos_seen_on_the_wrong_card_are_refused():
    for photo in ("5456824", "15368254", "31594978", "12861275", "4477285", "12955791"):
        assert photo in BLOCKED_PEXELS_PHOTO_IDS
        assert photo not in str(
            card("Will it happen this year?", "other", "Yes", image=STOCK.format(photo))["image_url"]
        )


@pytest.mark.parametrize(
    ("title", "section"),
    [("Riemann hypothesis solved by 2030?", "tech"), ("H200 rental price above $2?", "tech"),
     ("Will Artemis III launch in 2027?", "tech"), ("Mattel acquired before 2027?", "tech"),
     ("European Central Bank rate decision", "economics")],
)  # fmt: skip
def test_no_stock_photo_is_fetched_or_kept_for_what_stock_cannot_show(title, section):
    assert should_skip_pexels_enrichment(title)
    assert person_stock_veto(title, section)  # what the task that fetches them asks
    got = card(title, section, "Yes", image=STOCK.format("123456"))
    assert "pexels" not in (got["image_url"] or "")
    assert got["image_url"]


# --- Groups, bouts and tournaments ------------------------------------------------------


def bundle(title: str, *members: dict, kind: str = "theme", **fields: str) -> dict:
    items = [{"type": "futures", "data": {"id": n, **m}} for n, m in enumerate(members, 1)]
    data = {"title": title, "items": items, **fields}
    return sanitize_discover_feed_item({"type": "bundle", "bundle_type": kind, "data": data})["data"]


def futures(name: str, section: str, leader: str = "Yes") -> dict:
    return {"name": name, "llm_sport_category": section, "top_outcomes": [{"name": leader}]}


def test_one_member_does_not_speak_for_a_group():
    url = bundle(
        "Middle East",
        futures("Will Israel strike Iran?", "geopolitics"),
        futures("Will Iran close the Strait of Hormuz?", "geopolitics"),
    )["image_url"]
    assert "flagcdn" not in (url or "")


def test_members_that_share_a_picture_lend_it():
    got = bundle(
        "Lakers this season",
        futures("Will the Los Angeles Lakers win the title?", "basketball"),
        futures("Will the Los Angeles Lakers make the playoffs?", "basketball"),
    )
    assert got["image_url"] == CREST.format("nba/500/lal")
    games = bundle(
        "Boston Celtics: next 3 games",
        futures("Celtics vs Knicks", "basketball", "New York Knicks"),
        futures("Celtics vs Heat", "basketball", "Boston Celtics"),
        kind="subject_sequence",
    )
    assert games["image_url"] == CREST.format("nba/500/bos")


def test_a_golfer_we_cannot_picture_gets_a_course_and_no_letters():
    got = sanitize_discover_feed_item(
        {
            "type": "tournament",
            "data": {"name": "Unseen Classic", "golfers": [{"name": "Unseen Golfer", "probability": 0.1}]},
        }
    )["data"]
    assert got["image_url"]
    assert got["image_monogram"] is None
    assert got["image_presentation"] == "backdrop"


# --- The module itself --------------------------------------------------------------------


def test_the_binding_module_is_a_leaf():
    tree = ast.parse(Path(binding.__file__).read_text())
    ours = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or "").startswith("app")}
    assert ours == {"app.utils.nation_flags"}


def test_every_pictured_club_answers_to_its_own_full_name():
    """Recall: a refusal rule must not cost a club the card that names it in full."""
    index = binding.ClubIndex(_ESPN_TEAM_LOGOS)
    sport = {"nfl": "football", "nba": "basketball", "mlb": "baseball", "nhl": "hockey"}
    for name, path in _ESPN_TEAM_LOGOS.items():
        league = path.split("/")[0]
        if league not in sport or " " not in name or name in binding._TWO_WORD_NICKNAMES:
            continue
        spoken = name.title()
        assert binding.club_logo_path(index, f"Will the {spoken} win?", sport[league], "Yes") == path, name
        assert binding.club_logo_path(index, f"{league.upper()} champion?", sport[league], spoken) == path, name


# --- Cards from the live feed that the first version of this change got wrong --------------


@pytest.mark.parametrize(
    ("title", "section", "leader", "want"),
    [
        # The clause after a colon has a subject of its own.
        ("Next Pirates of the Caribbean film: Will Johnny Depp be cast?", "entertainment", "Yes", "johnny-depp"),
        ("Super Bowl LXI: Will the Buffalo Bills win?", "football", "Yes", "nfl/500/buf"),
        ("Will Super Bowl LXI go to the Buffalo Bills?", "football", "Yes", "nfl/500/buf"),
        # A party, a parliament and an office belong to their country.
        ("Next General Secretary of the Chinese Communist Party?", "geopolitics", "Xi Jinping", "flag:cn"),
        ("Zelenskyy out as Ukraine president?", "politics", "Yes", "flag:ua"),
        ("Cuban regime falls?", "geopolitics", "Yes", "flag:cu"),
        # The big number is the leader's, and the leader is a country.
        ("World Happiness Report: 1st place", "politics", "Finland", "flag:fi"),
        # The president is the subject of his own approval rating.
        ("Trump approval rating this week?", "politics", "37.5–37.9", "donald-trump"),
        ("Trump impeached and removed?", "politics", "Yes", "donald-trump"),
        ("Will Trump’s name return to the Kennedy Center facade?", "politics", "Yes", "donald-trump"),
        # Somewhere in the world, but not Washington.
        ("Colima Governor Election Winner", "politics", "Jane Roe", "flag:mx"),
        ("Next Governing Mayor of Berlin?", "politics", "Jane Roe", "flag:de"),
        ("US announces evacuation of Havana Embassy?", "politics", "No", "us-capitol-building"),
        ("Chicago mayoral election winner?", "politics", "Jane Roe", "flag:us"),
        ("Will France and Germany hold a Senate vote together?", "politics", "Yes", "batch7-extreme-earth-2026"),
        # Two capitals in a row are not always a person.
        ("Billboard Hot 100 #1 Song This Week", "entertainment", "An Unseen Song", "batch8-music-and-grammys-2026"),
        ("An Unseen Painter's “Yosemite Valley” Sale Price", "entertainment", "<$5m", None),
    ],
)
def test_cards_seen_on_the_live_feed(title, section, leader, want):
    assert shown(title, section, leader) == want


def test_somebody_near_the_president_is_not_the_president():
    for title in ("Trump and Putin meet this year?", "Trump's son runs for office?", "Will Trump's wife write a book?"):
        assert shown(title, "politics", "Yes") != "donald-trump"


def test_a_general_picture_of_an_earlier_pass_is_chosen_again():
    rack, capitol = url_of("nersc-data-center"), url_of("us-capitol-building")
    assert shown("Twin Prime Conjecture solved?", "tech", "Yes", image=rack) == "batch4-unsolved-big-problems"
    assert shown("Will Mattel be acquired?", "tech", "No", image=rack) == "batch4-ai-and-big-tech-race"
    assert shown("Will HART push back Skyline's opening date?", "politics", "Yes", image=capitol) is None


def test_a_group_is_read_by_its_own_title():
    east = bundle(
        "Middle East",
        futures("Will Israel strike Iran?", "geopolitics"),
        futures("Will Iran strike Iraq?", "geopolitics"),
    )
    assert east["image_url"] == url_of("batch7-extreme-earth-2026")
    fights = bundle(
        "UFC",
        futures("Who will be UFC Heavyweight champion?", "mma", "A. Roe"),
        futures("Who will be UFC Lightweight champion?", "mma", "B. Roe"),
        shared_question="Who ends up with a UFC title?",
    )
    assert fights["image_url"] == url_of("batch9-ufc-boxing")
    fights = bundle("UFC", futures("A. Roe vs B. Doe", "mma", "A. Roe"), futures("C. Roe vs D. Doe", "mma", "C. Roe"))
    assert fights["image_url"] == url_of("batch9-ufc-boxing")
    teams = bundle(
        "Which teams will make the NHL Playoffs?",
        futures("Will the Carolina Hurricanes make the playoffs?", "hockey"),
        futures("Will the Boston Bruins make the playoffs?", "hockey"),
    )
    assert teams["image_url"] == url_of("armstrong-hockey-rink")


def test_members_of_different_clubs_lend_no_crest_to_a_group_without_art():
    """No picture belongs to the group, and neither club may stand for it."""
    week = bundle(
        "Odds and ends",
        futures("Will the Buffalo Bills win?", "football"),
        futures("Will the Boston Bruins win?", "hockey"),
    )
    assert [bool(m["data"]["image_url"]) for m in week["items"]] == [True, True]
    assert week["image_url"] is None


# --- Cards that a reviewer set out to break, by what they broke -------------------------

GAMES = "sofi-stadium-super-bowl"


@pytest.mark.parametrize(
    ("title", "section", "leader", "want"),
    [
        # "Who will A name?" is answered by the leader, and the number is the leader's.
        ("Who will Trump nominate as Fed Chair?", "economics", "Kevin Warsh", "kevin-warsh"),
        ("Who will Trump meet first?", "politics", "Vladimir Putin", "vladimir-putin"),
        # A name that the title rules out is not its subject.
        ("Will any team other than the Thunder win the West?", "basketball", "Yes", "jpj-basketball-arena"),
        ("Will a team other than the Kansas City Chiefs or Buffalo Bills win the AFC?", "football", "Yes", GAMES),
        ("Will the Buffalo Bills win without Josh Allen?", "football", "Yes", "nfl/500/buf"),
        # A city that hosts a game is not its club.
        ("Who will host the Pro Football Championship?", "football", "New Orleans", GAMES),
        ("Which city will host the NFL Draft?", "football", "Denver", GAMES),
        ("MLB All-Star Game host city", "baseball", "Toronto", "hanbat-baseball-stadium"),
        # Only "city?" and "Where will it be?" as a whole ask for a place. A club's own name does not.
        ("Next expansion city?", "football", "Chicago", GAMES),
        ("Where will the final be played?", "football", "Chicago", GAMES),
        ("Who wins it all, Denver or Kansas City?", "football", "Kansas City", "nfl/500/kc"),
        ("Best record of any big city team?", "football", "Chicago", "nfl/500/chi"),
        ("Where will the top seed be in the AFC?", "football", "Buffalo", "nfl/500/buf"),
        # "Who overtakes Nvidia?" is about somebody else. A leak from Nvidia is about Nvidia.
        ("Who overtakes Nvidia first?", "tech", "Jane Roe", None),
        ("Will Nvidia fire the engineer who leaked its plans?", "tech", "Jane Roe", "nvidia-headquarters"),
        ("Which NBA team will win the East?", "basketball", "Miami", "nba/500/mia"),
        # Two cities settle the league between them, or nobody does.
        ("Atlanta vs Las Vegas", "basketball", "Atlanta", "wnba/500/atl"),
        ("Boston vs Miami", "basketball", "Boston", "nba/500/bos"),
        ("New York vs Chicago", "basketball", "Chicago", "jpj-basketball-arena"),
        ("Georgia vs Tennessee", "football", "Tennessee", "ncaa/500/2633"),
        # Each ceremony has its own trophy.
        ("Will Paradise be nominated at the Golden Globes?", "entertainment", "No", "golden-globe-awards"),
        ("Will Paradise win at the Emmys?", "entertainment", "No", "the-emmy-awards"),
        # A club in front of a player says where the player works.
        ("Will Bills quarterback Josh Allen win MVP?", "football", "Yes", "josh-allen"),
        ("Will the Lakers' Luka Doncic win MVP?", "basketball", "Yes", "luka-doncic-nba"),
        ("Will the Chiefs' Jamie Example retire?", "football", "Yes", None),
        ("Will ex-Jets quarterback Jamie Example retire?", "football", "Yes", None),
        ("Will former Patriots coach Jamie Example return to the NFL?", "football", "Yes", None),
        ("Will Tesla CEO Elon Musk step down?", "tech", "Yes", "elon-musk"),
        # The weather over a game is not about a club.
        ("City with the most rain during an NFL game", "football", "Seattle", GAMES),
        ("Will it snow at the Bills game?", "football", "Yes", GAMES),
        # A school shares its name with a singer.
        ("Missouri Valley Conference tournament winner", "basketball", "Drake", "jpj-basketball-arena"),
        ("Super Bowl halftime performer?", "football", "Drake", "drake"),
        # Somebody's replacement, wife or son is somebody else.
        ("Jerome Powell's replacement as Fed chair", "economics", "Kevin Warsh", "kevin-warsh"),
        ("JD Vance's wife pregnant?", "politics", "Yes", None),
        ("Tiger Woods' son Jamie Woods turns pro?", "golf", "Yes", None),
        # Two words and a verb can be a club as well as a person.
        ("Will Ohio State win the national championship?", "football", "Yes", "ncaa/500/194"),
        ("Will Real Madrid win the Champions League?", "soccer", "Yes", "soccer/500/86"),
        ("Will Kansas City Chiefs win the AFC?", "football", "Yes", "nfl/500/kc"),
        # What clubs do, and what is done to them.
        ("Next Real Madrid manager", "soccer", "Jamie Example", "soccer/500/86"),
        ("Who will be Arsenal's next manager?", "soccer", "Jamie Example", "soccer/500/359"),
        ("Will Penn State fire its coach?", "football", "Yes", "ncaa/500/213"),
        ("Ohio State football win total", "football", "Over 9.5", "ncaa/500/194"),
        # "in 6" and "by 7+" say how, not who.
        ("NBA Finals: Exact result", "basketball", "Lakers in 6", "nba/500/lal"),
        ("Super Bowl winning margin", "football", "Chiefs by 7+", "nfl/500/kc"),
        # An American act is America's.
        ("American strike on Cuba?", "geopolitics", "Yes", "flag:us"),
    ],
)
def test_cards_a_reviewer_broke(title, section, leader, want):
    assert shown(title, section, leader) == want


@pytest.mark.parametrize(
    ("title", "section"),
    [
        ("Will a company other than OpenAI have the best AI model?", "tech"),
        ("Will any company except Nvidia reach $6T?", "economics"),
        ("Will someone other than JD Vance be the Republican nominee?", "politics"),
        ("Will any country except Hungary veto EU sanctions?", "geopolitics"),
    ],
)
def test_nobody_wears_the_picture_of_the_one_who_is_ruled_out(title, section):
    assert shown(title, section, "Yes") not in {"openai-inc", "nvidia-headquarters", "jd-vance", "flag:hu"}


def test_a_film_needs_no_section_when_its_name_is_no_plain_word():
    poster = _load_verified_register()["avengers secret wars"]["url"]
    assert card("Will Avengers: Secret Wars be delayed?", None)["image_url"] == poster
    simpsons = _load_verified_register()["the simpsons"]["url"]
    assert card("Will there be an announcement that The Simpsons is ending?", None)["image_url"] == simpsons
    wednesday = _load_verified_register()["wednesday"]["url"]
    assert card("Will the ceasefire start on Wednesday?", None)["image_url"] != wednesday


def test_a_card_linked_to_one_person_gets_no_general_picture():
    """The title is about somebody we cannot name, and the link says so."""
    for title, section in (("Will Ohtani win MVP?", "baseball"), ("Starmer out as Labour leader?", "politics")):
        item = {"type": "futures", "data": {"id": 7, "name": title, "llm_sport_category": section}}
        assert sanitize_discover_feed_item(item, protected={7})["data"]["image_url"] is None
    field = {
        "id": 7,
        "name": "Who will win MVP?",
        "llm_sport_category": "baseball",
        "top_outcomes": [{"name": "A. Roe"}],
    }
    linked = sanitize_discover_feed_item({"type": "futures", "data": field}, protected={7})["data"]
    assert linked["image_url"] == url_of("hanbat-baseball-stadium")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("title", "section"),
    [("Khamenei out by June 30, 2024?", "geopolitics"), ("Canelo fights again this year?", "boxing"),
     ("Adele headlines Glastonbury?", "music"), ("Starmer out as Labour leader?", "politics")],
)  # fmt: skip
async def test_the_feeds_own_check_takes_a_general_picture_off_a_linked_person(monkeypatch, title, section):
    """The live route asks the database who is linked. It has to ask about these pictures too."""
    asked = []

    async def linked(_db, stock, general, grouped):
        asked.append((stock, general, grouped))
        return {7} & general, set()

    monkeypatch.setattr(policy, "_protected_stock_ids", linked)
    items = [
        sanitize_discover_feed_item({"type": "futures", "data": {"id": n, **futures(title, section)}}) for n in (7, 8)
    ]
    assert items[0]["data"]["image_url"], "without the link it is a card of its section"
    guarded = await policy.guard_feed_stock_images(None, items)
    assert asked == [(set(), {7, 8}, set())]
    assert guarded[0]["data"]["image_url"] is None
    assert guarded[1]["data"]["image_url"] == items[1]["data"]["image_url"]


def test_a_groups_general_picture_names_the_author_its_license_asks_for():
    entry = _load_verified_register()["key:us-uap-observatory"]
    data = bundle("Aliens & UFOs", futures("Aliens confirmed this year?", "science"), futures("UFO files?", "science"))
    assert data["image_url"] == entry["url"]
    assert (data["image_author"], data["image_license"]) == (entry["author"], "CC BY-SA 3.0")
    assert data["image_source_page"] == entry["source_page"]


ARENA, RINK, DIAMOND, PITCH = (
    "jpj-basketball-arena",
    "armstrong-hockey-rink",
    "hanbat-baseball-stadium",
    "championship-soccer-stadium",
)
EARTH, CAPITOL = "batch7-extreme-earth-2026", "us-capitol-building"


@pytest.mark.parametrize(
    ("title", "section", "leader", "want"),
    [
        # A conference or a college event is a college contest, whoever shares the city.
        ("SEC Baseball Tournament Champion", "baseball", "Texas", "ncaa/500/251"),
        ("Horizon League Champion", "basketball", "Milwaukee", ARENA),
        ("Frozen Four Winner", "hockey", "Minnesota", "ncaa/500/135"),
        ("Will the Cavaliers win the ACC Tournament?", "basketball", "Yes", ARENA),
        ("SEC Women's Soccer Champion", "soccer", "Georgia", "ncaa/500/61"),
        ("SEC Championship Winner", "football", "Tennessee", "ncaa/500/2633"),
        ("School with most first-round picks in the NFL Draft", "football", "Alabama", "ncaa/500/333"),
        ("First overall pick's school, NBA Draft", "basketball", "Utah", "ncaa/500/254"),
        # A league we hold no clubs of is not the league next door.
        ("PWHL Walter Cup Champion?", "hockey", "Minnesota", RINK),
        ("UFL Championship Winner", "football", "Dallas", GAMES),
        ("KBO: Will the Tigers win the Korean Series?", "baseball", "Yes", DIAMOND),
        ("AFL: Will the Lions win the premiership?", "football", "Yes", None),
        ("NBA G League: Will Memphis win the Winter Showcase?", "basketball", "Yes", ARENA),
        ("Will Atlanta win the Commissioner's Cup?", "basketball", "Yes", "wnba/500/atl"),
        ("Brasileirao Serie A Winner", "soccer", "Inter", PITCH),
        ("Copa Libertadores Winner", "soccer", "Barcelona", PITCH),
        ("A-League Men Champion", "soccer", "Newcastle", PITCH),
        ("Lega Basket Serie A Champion", "basketball", "Napoli", ARENA),
        # A word two sports share follows the section.
        ("Arsenal vs AFC Bournemouth: Winner?", "soccer", "Arsenal", "soccer/500/359"),
        ("English Football League Championship winner", "soccer", "Example Town", PITCH),
        ("UEFA football coefficient leader", "soccer", "Real Madrid", "soccer/500/86"),
        ("National League Winner", "soccer", "Example Town", PITCH),
        ("Basketball Champions League winner", "basketball", "Example", ARENA),
        # A colour, a bowl, a band and a fire are not clubs.
        (
            "College Football National Championship Gatorade color",
            "football",
            "Orange",
            "batch8-nfl-conference-division-races",
        ),
        ("CFP Orange Bowl: total points", "football", "Over 50.5", "batch8-nfl-conference-division-races"),
        ("Who will headline the Super Bowl halftime show?", "football", "Chicago", GAMES),
        ("Seattle Storm knocks out power to 100,000?", None, "Yes", "noaa-lightning-storm"),
        ("Portland Fire contained by Sunday?", None, "Yes", None),
        ("Will the Miami Heat win the title?", None, "Yes", "nba/500/mia"),
        # A mascot that schools outside our list share is nobody's.
        ("Will the Trojans win the Sun Belt?", "football", "Yes", "batch8-nfl-conference-division-races"),
        ("Will the Buckeyes win the Big Ten?", "football", "Yes", "ncaa/500/194"),
        # A venue's brackets, and a women's side that wears the club's own crest.
        ("College Football Playoff National Champion", "football", "Miami (FL)", "ncaa/500/2390"),
        ("UEFA Women's Champions League Winner", "soccer", "Barcelona", "soccer/500/83"),
        # A country plays for itself in any contest.
        ("World Junior Championship Winner", "hockey", "Canada", "flag:ca"),
        ("4 Nations Face-Off winner", "hockey", "Canada", "flag:ca"),
        ("WBC Winner", "baseball", "Japan", "flag:jp"),
        ("Canada vs USA", "hockey", "Canada", "flag:ca"),
        ("Bank of England decision", "economics", "Hold", "flag:gb"),
        # A surname, a people and a river are not a country or a company.
        ("Will Cuban run for president?", "politics", "Yes", "batch7-extreme-earth-2026"),
        ("Cuban president out?", "politics", "Yes", "flag:cu"),
        ("Will the Amazon reach its tipping point?", "science", "Yes", EARTH),
        ("Will Amazon fires exceed 100,000?", "science", "Yes", EARTH),
        ("Will Amazon buy a studio?", "tech", "Yes", "quarterly-revenue-amzn"),
        # An award, a total and a slate are not a person's name.
        ("NFL Offensive Rookie of the Year", "football", "Jamie Example", GAMES),
        ("NBA Most Improved Player", "basketball", "Jamie Example", ARENA),
        ("Chiefs vs. Bills: Total Points", "football", "Over 47.5", GAMES),
        ("LG Twins vs Doosan Bears", "baseball", "LG Twins", DIAMOND),
        # Washington's own stories, and an American city's.
        ("Midterms: who wins?", "politics", "Yes", CAPITOL),
        ("Will Hegseth leave?", "politics", "Yes", CAPITOL),
        ("Epstein files released?", "politics", "Yes", CAPITOL),
        ("NYC Mayoral Election winner", "politics", "Jamie Example", "flag:us"),
        ("NJ Governor Election", "politics", "Jamie Example", "flag:us"),
        ("Georgia Republican primary winner", "politics", "Jamie Example", "flag:us"),
    ],
)
def test_cards_two_more_reviewers_broke(title, section, leader, want):
    assert shown(title, section, leader) == want


@pytest.mark.parametrize(
    ("title", "work"),
    [
        ("Euphoria by A. Roe hits 1B streams?", "euphoria"),
        ("Artificial intelligence actress cast in a major film?", "artificial"),
        ("Survivor Series: Will A. Roe win?", "survivor"),
        ("Severance package for a studio CEO above $100M?", "severance"),
        ("Obsession with a toy over by summer?", "obsession"),
    ],
)
def test_a_plain_word_in_a_phrase_of_its_own_is_not_the_film(title, work):
    poster = _load_verified_register()[work]["url"]
    assert card(title, "entertainment")["image_url"] != poster
    assert card(f"Will {work.title()} be renewed?", "entertainment")["image_url"] == poster


def test_a_fight_card_shows_neither_side_and_nobody_from_another_bout():
    bout = {"competitors": [{"name": "A. Roe", "probability": 0.5}, {"name": "B. Doe", "probability": 0.5}]}
    data = {"name": "UFC 324: Roe vs Doe", "domain": "ufc", "leader": {"name": "Ciryl Gane"}, "headline_bout": bout}
    fight = sanitize_discover_feed_item({"type": "concept", "data": data})["data"]
    assert fight["image_url"] == url_of("batch9-ufc-boxing")


def test_a_group_shows_the_closer_of_two_general_pictures_and_credits_it_truly():
    oil = bundle(
        "Oil",
        futures("Will crude oil close above $90?", "economics"),
        futures("Will a big company go bankrupt?", "economics"),
    )
    assert oil["image_url"] == url_of("wti-crude-oil-pumpjack")
    spain = bundle(
        "Spain: next 2 games",
        futures("Spain vs France", "soccer", "Spain"),
        futures("Spain vs Italy", "soccer", "Italy"),
    )
    assert spain["image_url"] == FLAG.format("es")
    assert "ESPN" not in str(spain.get("image_credit"))


def test_a_general_picture_keeps_its_label_when_the_card_is_read_again():
    once = card("NL MVP", "baseball", "Jamie Example")
    twice = sanitize_discover_feed_item({"type": "futures", "data": once})["data"]
    assert once["image_presentation"] == twice["image_presentation"] == "backdrop"
    assert once == twice


COLLEGE, CAST, SHIPS = (
    "batch8-nfl-conference-division-races",
    "batch3-cast-delayed-cancelled",
    "ocean-container-shipping",
)


@pytest.mark.parametrize(
    ("title", "section", "leader", "want"),
    [
        # Rugby's Broncos and hockey's women are not the clubs we hold crests of.
        ("NRL: Will the Panthers beat the Broncos?", "sports", "Yes", None),
        ("Will Minnesota win the Walter Cup?", "hockey", "Yes", RINK),
        # A school's opponent says it is college; a pro conference says it is not.
        ("Will the Cavaliers beat the Hokies?", "basketball", "Yes", ARENA),
        ("Super Regional winner: Austin", "baseball", "Texas", "ncaa/500/251"),
        ("National Championship: Denver vs Minnesota", "hockey", "Minnesota", "ncaa/500/135"),
        ("Maui Invitational winner", "basketball", "Arizona", "ncaa/500/12"),
        ("Central Division Winner", "basketball", "Indiana", "nba/500/ind"),
        ("Will the Lady Vols win the SEC?", "basketball", "Yes", "ncaa/500/2633"),
        ("Will the Golden Eagles win the Sun Belt?", "football", "Yes", COLLEGE),
        # With no section, a club must be playing before it lends a crest.
        ("Texas Rangers to arrest Democrats who left the state?", None, "Yes", None),
        ("Phoenix Mercury record high on Sunday?", None, "Yes", None),
        ("Boston Celtics to win the title?", None, "Yes", "nba/500/bos"),
        ("Raiders vs. Broncos", None, "O/U 24.5", GAMES),
        ("Heisman Trophy Winner", None, "Jamie Example", COLLEGE),
        # Two clubs of one city, women's teams, other games, and a name after the colon.
        ("Pro Football Champion", "football", "Los Angeles", GAMES),
        ("Will Boston win the women's hockey title?", "hockey", "Yes", RINK),
        ("World Series of Darts winner", "sports", "Jamie Example", None),
        ("Lakers next head coach: Jamie Example?", "basketball", "Yes", None),
        ("College game winner", "football", "Ducks", "ncaa/500/2483"),
        ("Who wins on Saturday?", "football", "Ducks", "ncaa/500/2483"),
        # The forest again.
        ("Will Amazon burn area exceed last year's?", "science", "Yes", EARTH),
        ("Will the Amazon have more fires than last year?", "other", "Yes", None),
        # A country's own state, its bank, and a title that asks for a country.
        ("South Australia election", "politics", "Labor", "flag:au"),
        ("Victoria, Australia election winner", "politics", "Labor", "flag:au"),
        ("Bank of Canada Decision in December?", "economics", "Hold", "flag:ca"),
        ("Champions League: Home country of champion", "soccer", "England", "flag:gb-eng"),
        ("Spengler Cup Winner", "hockey", "Canada", "flag:ca"),
        ("Jordan vs Argentina", "soccer", "Jordan", "flag:jo"),
        # A prize, a strait and a club are not people, though each has a name like one.
        ("Hank Aaron Award winner", "baseball", "Jamie Example", DIAMOND),
        ("NHL Winter Classic winner", "hockey", "Jamie Example", RINK),
        ("Scottish Premiership winner", "soccer", "Example Town", PITCH),
        ("Will Real Betis reach the Champions League quarterfinal?", "soccer", "No", PITCH),
        ("Will Newell's Old Boys be relegated?", "soccer", "Yes", PITCH),
        ("Ship traffic through the Malacca Strait on Friday?", "geopolitics", "180+", SHIPS),
        ("Counter-Strike: Example Vincere vs PARIVISION", "esports", "Example Vincere", "batch4-game-awards-2026"),
        # A person who reaches a final is still a person.
        ("Will Jamie Example reach the final?", "tennis", "Yes", None),
        ("Will Jamie Example make the Pro Bowl?", "football", "Yes", None),
        # A show's own words, in capitals.
        ("Who will star in Severance Season 3?", "entertainment", "Jamie Example", "severance-tv"),
        ("Survivor 51 winner", "entertainment", "Jamie Example", "survivor-tv"),
        ("The Simpsons Movie 2 box office", "entertainment", "$100M", "the-simpsons"),
    ],
)
def test_cards_a_sweep_of_real_titles_broke(title, section, leader, want):
    assert shown(title, section, leader) == want


@pytest.mark.parametrize("suppressed", [True, False])
def test_a_picture_somebody_chose_for_a_group_stays_with_its_credit(suppressed):
    """The cast picture fits "Next James Bond" by its words, but a person picked another."""
    chosen = url_of(EARTH)
    machinery = {"image_url": chosen, "image_credit": "A. Photographer", "image_license": "CC0 1.0"}
    if suppressed:
        machinery["suppress_card_photo"] = True
    data = {"title": "Next James Bond", "image_url": chosen, "roundup": {"machinery_card": machinery}}
    out = sanitize_discover_feed_item({"type": "bundle", "data": data})["data"]
    assert (out["image_url"], out["image_credit"], out["image_license"]) == (chosen, "A. Photographer", "CC0 1.0")
    assert out["image_presentation"] == "photo"


# --- The feed's own last checks agree with the policy ---------------------------------------


class _Rows:
    """Stands in for the feed's one query: every market's own title, and nobody linked."""

    def __init__(self, titles: dict[int, str]):
        self._rows = [(mid, title, None) for mid, title in titles.items()]

    async def execute(self, _query):
        return self

    def all(self):
        return self._rows


@pytest.mark.asyncio
async def test_the_feeds_own_check_takes_no_picture_the_policy_gave():
    """It used the test for stock photos on general pictures, so it took the policy's own away."""
    cards = dict(enumerate((c for group in REVIEWED for c in group["cards"]), 1))
    items = [
        sanitize_discover_feed_item({"type": "futures", "data": {"id": n, **futures(title, section, leader)}})
        for n, (title, section, leader, _) in cards.items()
    ]
    guarded = await policy.guard_feed_stock_images(_Rows({n: c[0] for n, c in cards.items()}), items)
    lost = [a["data"]["name"] for a, b in zip(items, guarded) if a["data"]["image_url"] != b["data"]["image_url"]]
    assert lost == []


@pytest.mark.asyncio
async def test_the_feeds_own_check_still_takes_a_strangers_stock_photo():
    """Anything like a name may be a stranger on a stock photo, and the card's short name can lose it."""
    stock = STOCK.format("123456")
    item = {"type": "futures", "data": {"id": 1, **futures("Gone by June?", "business"), "image_url": stock}}
    group = {"type": "bundle", "data": {"title": "This week", "image_url": stock, "items": [item]}}
    for title, want in (("Will Georgia State beat Troy?", None), ("Gone by June?", stock)):
        for given in (item, group):
            (checked,) = await policy.guard_feed_stock_images(_Rows({1: title}), [given])
            assert (checked["data"]["image_url"] == stock) is (want == stock)


@pytest.mark.parametrize(
    ("raw", "card_name", "section", "want"),
    [
        ("SpaceX Starship Flight 14 launch by...?", "SpaceX Starship Flight 14 launch?", "tech", "batch2-space-race"),
        ("NASA Artemis II launch by...?", "NASA Artemis II launch?", "science", "batch2-space-race"),
        ("Half-Life 3 released by...?", "Half-Life 3 released?", "tech", "batch4-game-awards-2026"),
        ("Will Jamie Example leave by...?", "Leave by June?", "politics", None),
    ],
)
def test_one_pass_over_the_markets_own_title_keeps_the_topics_picture(raw, card_name, section, want):
    """The price refresh reads each card once, with the market's own title beside the card's."""
    item = {"type": "futures", "_raw_market_name": raw, "data": {"id": 1, **futures(card_name, section)}}
    got = sanitize_discover_feed_item(item)["data"]["image_url"]
    assert got == (url_of(want) if want else None)


def test_a_stock_photo_goes_when_only_the_markets_own_title_holds_the_name():
    data = {"id": 1, **futures("Launch by June?", "tech"), "image_url": STOCK.format("123456")}
    item = {"type": "futures", "_raw_market_name": "SpaceX Starship launch by...?", "data": data}
    assert "pexels" not in str(sanitize_discover_feed_item(item)["data"]["image_url"])
    kept = {**item, "_raw_market_name": "Launch by June?"}
    assert sanitize_discover_feed_item(kept)["data"]["image_url"] == data["image_url"]


# --- A general picture stands only for what it shows -----------------------------------------
# Two judges saw 500 markets these rules were never tuned on. Most of the pictures both called
# wrong were general ones: the exchange on corn, the Earth on an earthquake, neon on an auction.


@pytest.mark.parametrize(
    ("title", "section"),
    [
        ("Nebraska corn yield in 2024", "economics"),
        ("Example+ app downloads in November 2024", "economics"),
        ("Example Airlines seats flown in 2024", "economics"),
        ("Highest earthquake magnitude in 2024?", "weather"),
        ("Who will visit Mar-a-Lago in 2024?", "politics"),
        ("Will Smith College change its rules in 2024?", "politics"),
        ("Will a broadcaster show another Real Madrid match?", "geopolitics"),
        ("Most expensive auction work sold in 2024", "entertainment"),
        ("Measles cases in U.S. in 2024?", "health"),
        ("Base iPhone 18 released by April 30, 2024?", "tech"),
    ],
)
def test_a_title_the_sections_picture_does_not_show_has_none(title, section):
    got = card(title, section, "Yes")
    assert got["image_url"] is None
    assert sanitize_discover_feed_item({"type": "futures", "data": got})["data"]["image_url"] is None


@pytest.mark.parametrize("section", ["economics", "finance", "business"])
@pytest.mark.parametrize(
    "title",
    ["CPI YoY in December", "Recession this year?", "How high will the S&P get this year?", "When will Example Labs IPO?",
     "Example Labs' valuation on December 31, 2024?", "10Y US Treasury yield at year-end?", "US bank failure in 2024?",
     "What will Example, Inc. (EXMP) hit in November?"],
)  # fmt: skip
def test_the_exchange_stands_for_shares_and_the_american_economy(title, section):
    assert shown(title, section, "Yes") == "nyse-ipo-exchange"


@pytest.mark.parametrize("section", ["politics", "geopolitics", "world", "economics"])
def test_another_countrys_economy_has_its_flag_in_every_section(section):
    assert shown("China Annual GDP Growth 2024", section, "5%+") == "flag:cn"


@pytest.mark.parametrize(
    ("title", "section", "options", "want"),
    [
        # Two share indexes, and neither country is the subject.
        ("Nikkei or KOSPI: which gains more in 2024?", "economics", [], None),
        # A company goes public in New York wherever it is from.
        ("Will an Ohio company IPO in 2024?", "economics", ["Yes"], "nyse-ipo-exchange"),
        ("Will ChatGPT go down on 5 days in November?", "tech", ["Yes"], "openai-inc"),
        # A town's own works are not Washington's, though the title names nobody.
        ("Will the new subway line open by June?", "politics", ["Yes"], None),
        ("Dancing with the Stars S35: Winner?", "entertainment", [], "batch8-tv-and-gaming-2026"),
        ("Dancing with the Stars show: Winner?", "entertainment", [], "batch8-tv-and-gaming-2026"),
    ],
)
def test_who_or_what_a_general_picture_stands_for(title, section, options, want):
    assert shown(title, section, *options) == want


@pytest.mark.parametrize(
    ("title", "section", "want"),
    [
        ("2024 London mayoral election winner?", "politics", "flag:gb"),
        ("Next Lord Mayor of London?", "politics", "flag:gb"),
        ("Next Mayor of Seoul?", "politics", "flag:kr"),
        ("Mexico City Mayor Election", "politics", "flag:mx"),
        # A person, and two American places, with a city's name.
        ("London Breed out as mayor?", "politics", None),
        ("Will Paris Hilton run for mayor?", "politics", None),
        ("Paris, Texas mayor election", "politics", EARTH),
        ("Balance of Power: 2028 Election", "politics", "us-capitol-building"),
        ("Will the SEC eliminate the quarterly reporting requirement?", "politics", "us-capitol-building"),
        ("SEC removes quarterly reporting requirement?", "economics", "nyse-ipo-exchange"),
        # Source code stands for AI firms, and not for a power company.
        ("NuScale announces bankruptcy by...?", "tech", "nyse-ipo-exchange"),
        ("Which AI companies default before 2028?", "tech", "batch9-tech-shocks-ai-bankruptcies"),
    ],
)
def test_four_pictures_the_second_sample_called_wrong(title, section, want):
    assert shown(title, section) == want


@pytest.mark.parametrize(
    ("title", "section", "leader", "want"),
    [
        # A school with its mascot is the same school.
        ("Will Bowling Green Falcons advance to the 2024 MAC Championship Game?", "football", "Yes", "ncaa/500/189"),
        ("MAC Championship Winner", "football", "Ball State Cardinals", "ncaa/500/2050"),
        ("Penn State wins the 2024 NCAA women's volleyball championship", None, "Yes", "ncaa/500/213"),
        ("Penn State wins the 2024 NCAA women's volleyball championship", "sports", "Yes", "ncaa/500/213"),
        ("Falcons win the handball championship", "sports", "Yes", None),
        # A word to be said is an answer. The card is about who says it.
        (ROGAN.format("Canada"), "entertainment", "Yes", "joe-rogan"),
        (ROGAN.format("Microsoft"), None, "Yes", "joe-rogan"),
        (ROGAN.format("Tesla"), "entertainment", "Yes", "joe-rogan"),
        # A race for a seat in Congress is for the Capitol. A state's own senate is not.
        ("Ohio Senate winner?", "politics", "Jane Roe", "us-capitol-building"),
        ("Which party will win the U.S. Senate?", None, "Democratic Party", "us-capitol-building"),
        ("Which party will win the U.S. Senate?", "world", "Democratic Party", "us-capitol-building"),
        ("Ohio State Senate control?", "politics", "Republicans", "flag:us"),
        ("New Jersey Senate District 13 winner?", "politics", "Republican party", "flag:us"),
        ("Ohio Governor winner?", "politics", "Jane Roe", "flag:us"),
        ("Nigerian Senate passes electoral act?", "politics", "Yes", "flag:ng"),
        # The country, and the bird.
        ("Turkey rejoins F-35 program by...?", "politics", "June 30, 2024", "flag:tr"),
        ("Will Turkey buy F-16s?", "geopolitics", "Yes", "flag:tr"),
        ("Turkey prices this Thanksgiving?", "economics", "Over $2", None),
        ("Who will win the Turkey Trot?", "politics", "Jane Roe", None),
        ("Lead Bank in Example's IPO?", "economics", "Example Bank", "nyse-ipo-exchange"),
        ("Lead Bank in Anthropic's IPO?", "economics", "Example Bank", "anthropic-pbc"),
        # The card is about the nominee, and we hold no portrait.
        ("When will Jane Roe be confirmed as Ambassador to Jamaica?", "politics", "Before 2027", None),
        ("Jane Roe out as envoy to Ukraine?", "politics", "Yes", None),
        ("Jane Roe out as president of Ukraine?", "politics", "Yes", "flag:ua"),
    ],
)
def test_right_pictures_the_last_review_found_lost(title, section, leader, want):
    assert shown(title, section, leader) == want


GRIDIRON = "sofi-stadium-super-bowl"


@pytest.mark.parametrize(
    ("title", "want"),
    [
        # A nickname, a surname or a film's title is no weather, and no visitor from space.
        ("Brisbane Broncos vs Melbourne Storm", None),
        ("Tulsa Golden Hurricane vs Incarnate Word Cardinals", None),
        ("Jane Roe vs. Storm Doe: Total Sets O/U 2.5", None),
        ("Rain Man", None),
        ("Clashing Through the Snow", None),
        ("Alien: Romulus", None),
        ("Alien: Earth", None),
        ("Monsters vs Aliens", None),
        ("Moon Knight", None),
        ("Starship Troopers", None),
        ("Grand Theft Auto VI", "batch4-game-awards-2026"),
        ("Will it snow in Boston, MA by November 30, 2024?", "batch8-climate-water-energy"),
        ("Hurricane makes landfall in Florida before October?", "noaa-lightning-storm"),
        ("Which country sends humans to the Moon next?", "batch2-space-race"),
        ("Will aliens be confirmed before 2025?", "us-uap-observatory"),
        # An English club's AFC is no conference.
        ("Hull City AFC vs. Everton FC", PITCH),
        ("Spread: Hull City AFC (-2.5)", PITCH),
        ("West Ham United FC vs. Wrexham AFC - Exact Score", PITCH),
        ("AFC Telford", PITCH),
        ("Asia: Afc Challenge League - Qualification", PITCH),
        ("Dijon Football Côte d'Or vs. Stade Lavallois Mayenne FC - Exact Score", PITCH),
        ("AFC East: Exact Order", GRIDIRON),
        ("AFC Championship Winner", GRIDIRON),
        ("Pro Football Playoffs: AFC #6 Seed", GRIDIRON),
        ("Who gets through the AFC & NFC brackets?", GRIDIRON),
        ("Will an AFC team win the Super Bowl?", GRIDIRON),
        # Another country's National League plays soccer.
        ("England: National League North", PITCH),
        ("MLB: National League Winner", DIAMOND),
        ("Rookie of the Year: National League", DIAMOND),
        ("Myanmar: National League", PITCH),
        ("National League Champion", DIAMOND),
        ("MLB: NL Comeback Player of the Year", DIAMOND),
        # Australian football and Delhi's cricket have no picture.
        ("AFL Women's", None),
        ("Delhi Premier League: Purani Dilli 6 vs Outer Delhi Warriors", None),
        # Two schools play each other at everything.
        ("Louisville Cardinals vs Indiana Hoosiers", None),
        ("Wisconsin Badgers vs Marquette Golden Eagles", None),
        ("LSU vs Ole Miss: Passing Touchdowns", GRIDIRON),
    ],
)
def test_a_card_with_no_section_is_read_by_what_it_says(title, want):
    assert shown(title, None) == want


@pytest.mark.parametrize(
    "title", ["Rain Man", "Brisbane Broncos vs Melbourne Storm", "Alien: Romulus", "Starship Troopers"]
)
@pytest.mark.parametrize("section", ["other", "unknown", "general"])
def test_a_section_that_says_nothing_is_no_section(title, section):
    assert shown(title, section) is None


@pytest.mark.parametrize(
    ("title", "section", "leader", "want"),
    [
        # The regulator's own building, wherever a venue files it.
        ("Will the FDA approve MDMA for PTSD?", "tech", None, "fda-white-oak-campus"),
        ("FDA approves Retatrutide this year?", "politics", None, "fda-white-oak-campus"),
        ("How many measles cases in 2024?", "tech", None, None),
        # What is counted after a club's name is not part of it.
        ("Make playoffs % beside win Stanley Cup %", None, "Carolina Hurricanes (94% playoffs)", "nhl/500/car"),
        (
            "Make the Playoffs % beside Win the Super Bowl %",
            "football",
            "San Francisco 49ers (98% playoffs)",
            "nfl/500/sf",
        ),
        # Words of a contest in capitals are nobody.
        ("MLB: Team to Have Longest Win Streak", "baseball", None, DIAMOND),
        # A club's name can end in its year.
        ("ADO '20 vs Excelsior M.: Regulation Time Moneyline", "soccer", None, PITCH),
        ("AFC '34 vs VV Scherpenzeel: Regulation Time Moneyline", "soccer", None, PITCH),
        ("Annual Return: WTI vs. Brent?", "economics", None, "wti-crude-oil-pumpjack"),
        ("Will France pass a national budget by December 31, 2024?", "economics", "Yes", "flag:fr"),
        # Somebody in a show is asked about with the show.
        ("Will Jules Vaughn die in Euphoria: Season 3?", "entertainment", "Yes", "euphoria"),
        ("Will Jane Roe return in Euphoria?", "entertainment", "Yes", None),
    ],
)
def test_right_pictures_found_by_reading_every_card_that_lost_one(title, section, leader, want):
    assert shown(title, section, *([leader] if leader else [])) == want


@pytest.mark.parametrize(
    "title, section, leader, want",
    [
        # A city's day is weather. The planet's year is the planet.
        ("Highest temperature in Dallas on November 19, 2024?", "weather", None, "noaa-lightning-storm"),
        ("Will the lowest temperature in Chicago be 30° or below?", None, "Yes", "noaa-lightning-storm"),
        ("Hottest year on record?", "weather", "2024", EARTH),
        ("Will global temperatures rise this year?", "weather", "Yes", EARTH),
        # An American state is America's in whichever section a venue files it.
        ("Illinois nuclear electricity generation in 2024", "geopolitics", None, "flag:us"),
        ("Texas National Guard sent to Mexico?", "geopolitics", "Yes", EARTH),
        ("Will Jane Roe and Vladimir Putin meet in Alaska?", "geopolitics", "Yes", None),
        ("Will the Senate ratify the treaty?", "geopolitics", "Yes", CAPITOL),
        ("Will the Philippine Senate convict Jane Roe?", "geopolitics", "Yes", "flag:ph"),
        ("Closest Governor race in 2024?", "politics", "Georgia", "flag:us"),
        ("Which state will have the closest governor race?", "politics", "Georgia", "flag:us"),
        ("Closest Senate race in 2024?", "politics", "Georgia", CAPITOL),
        ("Minas Gerais Governor Election Winner", "politics", "Jane Roe", "flag:br"),
        ("Example-Lake Quebec National Assembly Election Winner", "politics", "Jane Roe", "flag:ca"),
        ("Will Jane Quebec resign?", "politics", "Yes", None),
        # A word to be said, however that is put.
        ('Will "Canada" be mentioned during the debate?', "politics", "Yes", CAPITOL),
        ('Will the host say "Canada" during the debate?', "politics", "Yes", CAPITOL),
        ('Will the host mention "Canada" during the debate?', "politics", "Yes", CAPITOL),
    ],
)
def test_what_the_third_blind_reading_called_wrong(title, section, leader, want):
    assert shown(title, section, leader) == want


def test_every_college_crest_answers_to_its_school_and_mascot():
    """Venues write "Kent State Golden Flashes". A crest known only by "Kent State" is lost there."""
    names: dict[str, int] = {}
    for clubs in policy._CLUBS_BY_CONTEST._names.values():
        for club, strength in clubs.items():
            names[club.path] = max(strength, names.get(club.path, 0))
    colleges = {path: strength for path, strength in names.items() if path.startswith("ncaa/")}
    assert len(colleges) > 80
    assert [path for path, strength in colleges.items() if strength < binding._FULL] == []


def test_a_group_with_one_game_in_it_is_not_that_games_sport():
    """A page-wide group holds one basketball game, an IPO and an award."""
    game = {
        "type": "event",
        "data": {"id": 1, "home_team": "Boston Celtics", "away_team": "Miami Heat", "sport": "basketball_nba"},
    }
    ipo = {"type": "futures", "data": {"id": 2, "name": "Anthropic IPO in 2024?", "llm_sport_category": "economics"}}
    rocket = {
        "type": "futures",
        "data": {"id": 4, "name": "Starship launch in January?", "llm_sport_category": "science"},
    }
    show = {"type": "futures", "data": {"id": 3, "name": "Record of the Year", "llm_sport_category": "entertainment"}}

    def group(*items):
        data = {"id": 9, "title": "Around a 46% chance right now", "items": list(items)}
        return picture(sanitize_discover_feed_item({"type": "bundle", "data": data})["data"])

    assert group(game, ipo, show) is None
    assert group(game, game) == "jpj-basketball-arena"
    assert group(game, rocket, rocket) == "batch2-space-race"


@pytest.mark.parametrize(
    "title, members, want",
    [
        (
            "Aliens & UFOs",
            (("Will aliens be confirmed?", "tech"), ("New UFO files?", "politics")),
            "us-uap-observatory",
        ),
        (
            "SpaceX Launches",
            (("How many SpaceX launches?", "tech"), ("Florida launch?", "science")),
            "batch2-space-race",
        ),
        (
            "Oil",
            (("How low will WTI oil get?", "economics"), ("Pipeline strike?", "geopolitics")),
            "wti-crude-oil-pumpjack",
        ),
        ("Washington Power", (("Will the bill become law?", "politics"), ("Next FDA head?", "health")), CAPITOL),
        ("AI", (("Best AI model?", "tech"), ("Will the lab's head leave?", "economics")), "nersc-data-center"),
        # One section, whatever its capitals.
        (
            "Tonight",
            (("Celtics win?", "basketball"), ("Lakers win?", "Basketball")),
            "jpj-basketball-arena",
        ),
        # Nothing in these titles says what the one member's picture shows.
        ("Around a 46% chance right now", (("Will the bill become law?", "politics"), ("A song?", "music")), None),
        ("Right now", (("Best AI model?", "tech"), ("Will the bill become law?", "politics")), None),
        ("World Cup", (("Most goals?", "soccer"), ("Will it be moved?", "world")), None),
        ("US Local Elections", (("First call?", "politics"), ("Who rules?", "geopolitics")), "flag:us"),
        ("US Local Elections", (("Who rules?", "geopolitics"), ("First call?", "politics")), "flag:us"),
        # A train is no picture of Washington, and an oil pump none of the border.
        ("Washington Power", (("NJ Transit on time?", "politics"), ("Will Iran strike Iraq?", "geopolitics")), CAPITOL),
        ("Immigration", (("Will crude oil exports be banned?", "politics"), ("Next mayor?", "politics")), None),
        ("Science watch", (("SpaceX Starship launch?", "science"), ("Malaria vaccine approved?", "science")), None),
    ],
)
def test_a_mixed_group_wears_what_its_own_title_names(title, members, want):
    """The app's fixed group titles, with members a venue filed in two sections."""
    assert picture(bundle(title, *(futures(name, section) for name, section in members))) == want


@pytest.mark.parametrize(
    "title, section, leader, want",
    [
        # A state's own senate sits in the state.
        ("Will Democrats win the Virginia Senate?", "politics", "Yes", "flag:us"),
        ("Which party will control the Minnesota Senate?", "politics", "Democrats", "flag:us"),
        ("Will Democrats flip the Georgia Senate?", "politics", "Yes", "flag:us"),
        ("Who will win the Texas Senate race?", "politics", "Jane Roe", CAPITOL),
        ("Will Republicans keep the Georgia Senate seat?", "politics", "Yes", CAPITOL),
        # What Congress does about a country is done in Washington.
        ("Will the U.S. Congress declare war on Iran?", "geopolitics", "Yes", CAPITOL),
        ("US Senate passes Iran war powers resolution by...?", "geopolitics", "June", CAPITOL),
        ("US Congress blocks arms sale to Israel?", "world", "Yes", CAPITOL),
        ("Congress approves Iran deal in 2024?", "geopolitics", "Yes", CAPITOL),
        ("Will the Congress party win in India?", "politics", "Yes", "flag:in"),
        # Prices of everything are not the price of a bird.
        ("Turkey consumer price inflation in July?", "economics", None, "flag:tr"),
        ("Turkey annual inflation: consumer prices above 30%?", "economics", "Yes", "flag:tr"),
        ("Turkey prices before Thanksgiving?", "economics", "Yes", None),
        # The adviser of the Senate is no parliament, and a second is no regulator.
        ("Will the parliamentarian block the tax provision?", "politics", "Yes", CAPITOL),
        ("Will Duarte speak for under 90 sec?", "politics", "Yes", None),
        ("Will war protests reach Texas?", "geopolitics", "Yes", "flag:us"),
        ("Will Hamas accept the Boston proposal?", "geopolitics", "Yes", EARTH),
        ("Will the World Cup final be moved?", "geopolitics", "Yes", None),
        # A show or a fight is not the regulator's campus, nor a storm.
        ("The FDA story: renewed for season 2?", "entertainment", "Yes", "batch8-tv-and-gaming-2026"),
        ("Will the FDA ruling delay the fight?", "sports", "Yes", None),
        ("Will rain delay the final?", "tennis", "Yes", None),
        ("Hurricane: box office opening?", "entertainment", "Yes", "batch3-cast-delayed-cancelled"),
    ],
)
def test_what_the_review_of_the_newest_rules_found(title, section, leader, want):
    assert shown(title, section, leader) == want


def test_an_armed_group_that_acts_on_a_country_is_not_that_country():
    assert shown("Will Hezbollah target Israel?", "geopolitics", "Yes") == EARTH
    assert shown("Will Israel target Hezbollah?", "geopolitics", "Yes") == "flag:il"


def test_a_state_that_shares_its_name_needs_an_office_and_no_american_place():
    assert shown("Hidalgo Congress Election Winner", "politics", "Morena") == "flag:mx"
    assert shown("Hidalgo County, Texas mayor election winner?", "politics", "Yes") == "flag:us"
    assert shown("Will Durango win?", "politics", "Yes") != "flag:mx"


# --- Groups of games -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("side", "sport", "want"),
    [
        ("Liverpool", "soccer_epl", "soccer/500/364"),
        ("Athletics", "baseball_mlb", "mlb/500/oak"),
        ("Phoenix", "basketball_wnba", "wnba/500/phx"),
        ("Texas", "americanfootball_ncaaf", "ncaa/500/251"),
    ],
)
def test_a_group_of_games_reads_its_sport_from_the_games(side, sport, want):
    """A game carries its feed's key where a market carries a section."""
    games = [
        {"type": "event", "data": {"id": n, "sport": sport, "home_team": side, "away_team": a}}
        for n, a in ((1, "A"), (2, "B"))
    ]
    data = {"title": f"{side}: next 2 games", "items": games}
    got = sanitize_discover_feed_item({"type": "bundle", "bundle_type": "subject_sequence", "data": data})["data"]
    assert (got["image_url"], got["image_credit"]) == (CREST.format(want), "ESPN CDN official crest")


def test_a_group_takes_the_closest_picture_it_has():
    # The title's own picture, before a member's.
    awards = bundle(
        "Video games",
        futures("Will GTA VI be delayed?", "gaming"),
        futures("Will crude oil close above $90?", "economics"),
    )
    assert awards["image_url"] != url_of("wti-crude-oil-pumpjack")
    volcano = bundle(
        "Volcano watch",
        futures("Will a magnitude 9 earthquake strike?", "science"),
        futures("Will an asteroid hit Earth?", "science"),
    )
    assert volcano["image_url"] == url_of("batch9-big-one-cosmic-risks")
    # The section's stand-by, before a stock photo of one member.
    stock = {**futures("Will tariffs be refunded?", "economics"), "image_url": STOCK.format("123456")}
    money = bundle("Money this week", stock, futures("Will jobs grow?", "economics"))
    assert money["image_url"] == url_of("nyse-ipo-exchange")
    # World politics and politics are one shelf.
    world = bundle(
        "The week abroad",
        futures("Will Iran strike Iraq?", "geopolitics"),
        futures("Will France hold a snap vote?", "politics"),
    )
    assert world["image_url"] == url_of(EARTH)


def test_what_a_group_may_borrow_from_its_members():
    israel, iran = futures("Will Israel hold a vote?", "geopolitics"), futures("Will Iran hold a vote?", "geopolitics")
    assert picture(bundle("Middle East", israel, israel, iran)) == EARTH  # most of them are not all of them
    # In one sport a member's photo is of that sport. The sport's own picture is still closer.
    photo = STOCK.format("123456")
    tennis = {**futures("Will a set go to a tiebreak?", "tennis"), "image_url": photo}
    assert bundle("On court", tennis, futures("Longest match?", "tennis"))["image_url"] == photo
    golf = {**futures("Will a putt win it?", "golf"), "image_url": photo}
    assert picture(bundle("On the green", golf, futures("Most birdies?", "golf"))) == "royal-canberra-golf-green"
    jobs, tariffs = futures("Will jobs grow?", "economics"), futures("Will tariffs be refunded?", "economics")
    jobs["image_url"] = photo
    assert picture(bundle("Money this week", jobs, jobs, tariffs)) == "nyse-ipo-exchange"
    # Politics is no one thing: a photo of one market is not of the next.
    vote = {**futures("Will turnout pass 60%?", "politics"), "image_url": photo}
    assert bundle("State Races", vote, futures("Which party gains?", "politics"))["image_url"] != photo


def test_a_group_about_one_person_we_cannot_picture_shows_no_topic():
    """The words that all members share name somebody, and the group's title does not."""
    calls = futures("Out by June?", "politics"), futures("Impeached by June?", "politics")
    assert bundle("This summer", *calls)["image_url"] is not None
    assert bundle("This summer", *calls, shared_question="Will Jamie Example leave office?")["image_url"] is None


# --- Art that came with the card ------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "section", "stored"),
    [
        ("Women's basketball final: who wins?", "basketball", "nba/500/phx"),
        ("NFL: who wins on Sunday?", "football", "ncaa/500/9"),
    ],
)
def test_a_stored_logo_of_another_league_goes(title, section, stored):
    assert not binding.logo_fits(stored, title, section)
    assert shown(title, section, "Jamie Example", image=CREST.format(stored)) != stored


def test_the_same_picture_keeps_its_measured_size():
    lakers = CREST.format("nba/500/lal")
    got = card("Will the Lakers win?", "basketball", image=lakers, image_width=300, image_height=300)
    assert (got["image_url"], got["image_width"], got["image_height"]) == (lakers, 300, 300)
    got = card("Will the Celtics win?", "basketball", image=lakers, image_width=300, image_height=300)
    assert got["image_url"] == CREST.format("nba/500/bos")
    assert got["image_width"] != 300


def test_the_heismans_new_leader_replaces_the_picture_of_the_race():
    race = card("Heisman Trophy winner", "football", "Jamie Example")["image_url"]
    assert race == url_of(COLLEGE)
    now = card("Heisman Trophy winner", "football", "CJ Carr", image=race, image_presentation="backdrop")
    assert now["image_url"] == url_of("ncaa-cj-carr")


# --- Groups: each member is judged by its own picture, and a side by its own league -----------


def run_of_games(side: str, *keys: str) -> str | None:
    """A group card "Dallas: next 3 games", whose games carry the key of their league."""
    games = [{"type": "event", "data": {"id": n, "sport": key, "home_team": side}} for n, key in enumerate(keys * 2)]
    group = {"type": "bundle", "data": {"title": f"{side}: next 3 games", "items": games}}
    return picture(sanitize_discover_feed_item(group)["data"])


@pytest.mark.parametrize(
    ("side", "key", "want"),
    [
        ("Texas", "baseball_ncaa", "ncaa/500/251"),
        ("Minnesota", "icehockey_ncaa", "ncaa/500/135"),
        ("Duke", "basketball_wncaab", "ncaa/500/150"),
        ("Dallas", "americanfootball_nfl", "nfl/500/dal"),
        ("Boston", "basketball_nba", "nba/500/bos"),
        ("Chicago Cubs", "baseball_mlb_preseason", "mlb/500/chc"),
        ("Arsenal", "soccer_epl", "soccer/500/359"),
        # Leagues whose clubs we hold no crest of.
        ("Dallas", "americanfootball_ufl", None),
        ("Chicago", "icehockey_ahl", None),
        ("Boston", "baseball_milb", None),
        ("Denver", "basketball_wncaab", None),
        ("Inter", "soccer_brazil_campeonato", None),
        ("Newcastle", "soccer_australia_aleague", None),
        ("Barcelona", "soccer_conmebol_copa_libertadores", None),
    ],
)
def test_a_run_of_games_wears_the_crest_of_its_own_league(side, key, want):
    got = run_of_games(side, key)
    assert got == want if want else "/500/" not in (got or "")


@pytest.mark.parametrize(
    ("side", "keys", "want"),
    [
        ("Dallas", ("basketball_nba_preseason", "basketball_nba"), "nba/500/dal"),
        ("New York", ("basketball_wnba_preseason", "basketball_wnba"), "wnba/500/ny"),
        ("Liverpool", ("soccer_epl", "soccer_uefa_champs_league"), "soccer/500/364"),
        # A college side and a professional one.
        ("Dallas", ("basketball_nba", "basketball_ncaab"), None),
        ("New York", ("basketball_nba", "basketball_wnba"), None),
    ],
)
def test_games_of_two_competitions_wear_a_crest_only_when_the_side_is_sure(side, keys, want):
    got = run_of_games(side, *keys)
    assert got == want if want else "/500/" not in (got or "")


@pytest.mark.parametrize("left", [CAPITOL, "championship-soccer-stadium", "batch7-extreme-earth-2026"])
def test_a_general_picture_left_by_an_earlier_pass_gives_way_to_the_things_own(left):
    film = ('"Avengers: Doomsday" Opening Weekend Box Office', "entertainment", "400m+")
    assert shown("Poland election called?", "politics", "Yes", image=url_of(left)) == "flag:pl"
    assert shown(*film, image=url_of(left)) == shown(*film) not in (None, left)


@pytest.mark.asyncio
async def test_one_members_stock_photo_takes_nothing_from_the_others():
    """The group's photo went, and with it every general picture beside it (#14080)."""
    stock = STOCK.format("123456")
    titles = {1: "Malaria vaccine approved for Example Town?", 2: "SpaceX Starship launch in January?"}
    titles[3] = "Will Starship reach orbit?"
    items = [{"type": "futures", "data": {"id": n, **futures(title, "science")}} for n, title in titles.items()]
    items[0]["data"]["image_url"] = stock
    group = {"type": "bundle", "data": {"title": "Science watch", "image_url": stock, "items": items}}
    (checked,) = await policy.guard_feed_stock_images(_Rows(titles), [sanitize_discover_feed_item(group)])
    assert picture(checked["data"]["items"][1]["data"]) == "batch2-space-race"
    assert picture(checked["data"]) == "batch2-space-race"


@pytest.mark.parametrize(
    "title",
    ["Khamenei out?", "Bondi out by June?", "Petro indicted?", "Will Schumer step down as leader?",
     "Will Fury fight Joshua this year?", "Starmer resigns by June?", "Will Ohtani retire?"],
)  # fmt: skip
def test_a_surname_and_what_befalls_a_person_gets_no_stock_photo(title):
    assert policy.person_stock_veto(title) and policy.should_skip_pexels_enrichment(title)


@pytest.mark.asyncio
async def test_the_markets_own_title_takes_a_general_picture_off_a_named_person():
    """The card says "Out of Congress by June?", and only the stored title says who."""
    short = "Out of Congress by June?"
    card_of = {"type": "futures", "data": {"id": 1, **futures(short, "politics")}}
    item = sanitize_discover_feed_item(card_of)
    assert item["data"]["image_url"]
    for own_title, stays in ((short, True), ("Will Jamie Example be out of Congress by June?", False)):
        (checked,) = await policy.guard_feed_stock_images(_Rows({1: own_title}), [item])
        assert bool(checked["data"]["image_url"]) is stays


@pytest.mark.asyncio
async def test_a_groups_general_picture_goes_when_a_member_without_one_is_a_person():
    """The rocket was the first member's, and beside the second it reads as a picture of somebody."""
    rocket = "SpaceX Starship launch in January?"
    members = [futures(rocket, "science"), futures("Gone by June?", "science"), futures(rocket, "science")]
    items = [{"type": "futures", "data": {"id": n, **m}} for n, m in enumerate(members, 1)]
    group = sanitize_discover_feed_item({"type": "bundle", "data": {"title": "This week", "items": items}})
    assert picture(group["data"]) == "batch2-space-race"
    for own_title, want in (("Gone by June?", "batch2-space-race"), ("Will Jamie Example be gone by June?", None)):
        (checked,) = await policy.guard_feed_stock_images(_Rows({1: rocket, 2: own_title, 3: rocket}), [group])
        assert picture(checked["data"]) == want
        assert picture(checked["data"]["items"][0]["data"]) == "batch2-space-race"


@pytest.mark.asyncio
async def test_a_stock_photo_chosen_for_a_group_goes_when_a_member_names_somebody():
    stock = STOCK.format("123456")
    member = {"type": "futures", "data": {"id": 1, **futures("Launch in January?", "science")}}
    roundup = {"machinery_card": {"image_url": stock}}
    group = {
        "type": "bundle",
        "data": {"title": "This week", "image_url": stock, "roundup": roundup, "items": [member]},
    }
    for own_title, stays in (("Launch in January?", True), ("Will Khamenei resign?", False)):
        (checked,) = await policy.guard_feed_stock_images(_Rows({1: own_title}), [group])
        assert (checked["data"]["image_url"] == stock) is stays


@pytest.mark.parametrize(
    "title", ["Power out in Texas?", "Power out by Friday?", "Government shutdown by June?", "Prices fall in June?"]
)
def test_a_plain_word_still_gets_one(title):
    assert not policy.person_stock_veto(title)
