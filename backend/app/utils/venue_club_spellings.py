"""A venue's whole-name spelling of a club we store under another name. #8100.

THE SHIP. Friday's Perth Wildcats v S.E. Melbourne Phoenix (NBL, 2026-10-02
11:30Z) was served twice on ``/search?q=Perth Wildcats``: ``15319245``, the row
Polymarket's market minted, in ``basketball_other`` with the Polymarket price,
and ``15320512``, the Odds API row ``/api/leagues/basketball_nbl`` serves, with
sportsbooks only. The other nine NBL clubs do not do this. Their Polymarket rows
are placed in ``basketball_nbl`` and the anchored-claim kickoff fold joins each
one to its Odds API row (Tasmania v Melbourne ``15320510`` serves Kalshi,
Polymarket and sportsbooks on one card). The Phoenix is the odd one out because
Polymarket writes ``South East Melbourne Phoenix`` and ``teams`` 2919 is
``S.E. Melbourne Phoenix``, so it misses at three places:

  * placement (``leagues_by_side_for_matchup``) resolves the side to nothing and
    the row lands in the catch-all;
  * the twin fold keys on the squashed name, and ``semelbournephoenix`` is not
    ``southeastmelbournephoenix``;
  * ``_fuzzy_team_match`` refuses it (``s e`` is not a subset of
    ``south east``), so a Polymarket market cannot link to the Odds API row.

No structural rule may bridge ``S.E.`` to ``South East``. A rule that expands
initials also expands ``S.C.`` and ``F.C.``, and it would do so on every sport.
So this is a table of statements about named clubs, the same shape as
``_STATE_QUALIFIED_SCHOOL_NAMES`` and ``AUTHORITY_SYNONYMS``: exact, whole
name, and each entry earned by a row that was actually served twice.

NOT SPORT-KEYED, ON PURPOSE. The fold's squash has no sport in hand. The keys
are two COMPLETE club names, so for an entry to fuse two clubs, some other sport
would need a team literally named ``South East Melbourne Phoenix`` that meant
something else (the ``_CLUB_SYNONYM_PAIRS`` argument).

Imports nothing, so every consumer can read it without a cycle.
"""

#: Venue spelling -> the name ``teams`` stores. Whole names, compared after
#: each consumer's own normalisation (squash, matching-normalise, lower-case).
VENUE_CLUB_SPELLINGS: dict[str, str] = {
    # #8100: Polymarket's NBL listings (Gamma, 2026-09) vs teams 2919, the
    # Odds API's spelling. Swept all ten NBL clubs on 2026-09-30 against the
    # names Polymarket-born rows carry: the other nine are byte-equal.
    "South East Melbourne Phoenix": "S.E. Melbourne Phoenix",
    # #13238: Bundesliga exonym — ESPN/Polymarket/Kalshi "FC Cologne" vs Odds API
    # "1. FC Köln" (production pair 15351899 / 15342140 on 2026-11-20).
    "FC Cologne": "1. FC Köln",
    # #13238: EuroLeague multi-word venue spellings vs Odds API club names
    # (production pairs 15349594 / 15350188, 15348466 / 15350189, and
    # 15351534 on 2026-11-20).
    "Besiktas JK": "Beşiktaş J.K.",
    "KK Partizan Belgrade": "KK Partizan NIS",
    "BC Olympiakos Piraeus": "Olympiacos B.C.",
    "FC Bayern München": "Bayern Munich",
    # #13238: Remaining EuroLeague club spellings (production pairs 15351540 /
    # 15352078 and 15351920 / 15352631 on 2026-11-23).
    "Pallacanestro Olimpia Milano": "Olimpia Milano",
    "Baskonia Vitoria-Gasteiz": "Saski Baskonia",
    "Anadolu Efes SK": "Anadolu Efes",
    "Maccabi Tel-Aviv": "Maccabi Tel Aviv",
    "Hapoel Tel-Aviv": "Hapoel Tel Aviv",
    "ASVEL Lyon-Villeurbanne": "ASVEL Lyon Villeurbanne",
    # #13142: Women's college basketball spelling — Polymarket "Little Rock Trojans"
    # vs Odds API "Arkansas-Little Rock Trojans" (pair 15347844 / 15351848).
    "Little Rock Trojans": "Arkansas-Little Rock Trojans",
    # #13142: Additional women's college basketball whole-name spelling twins
    # across ESPN / Polymarket / Odds API ("State" used so _squash and _college_squash match).
    "Texas-Rio Grande Valley Vaqueros": "UT Rio Grande Valley Vaqueros",
    "Sam Houston State Bearkats": "Sam Houston Bearkats",
    "Mt. St. Mary's Mountaineers": "Mount St. Mary's Mountaineers",
    "CSU Bakersfield Roadrunners": "Bakersfield Roadrunners",
    "SE Missouri State Redhawks": "Southeast Missouri State Redhawks",
    "Army Black Knights": "Army Knights",
    "Delaware Fightin' Blue Hens": "Delaware Blue Hens",
    "Loyola (Chi) Ramblers": "Loyola Chicago Ramblers",
    "GW Revolutionaries": "George Washington Revolutionaries",
    "Penn State Lady Lions": "Penn State Nittany Lions",
    # #13142: Polymarket "Connecticut Huskies" (15357396) vs Odds API "UConn Huskies" (15358738).
    "Connecticut Huskies": "UConn Huskies",
    # #13142: two women's pairs served twice on 2026-12-05 (15357391 / 15358909
    # and 15357395 / 15359028).
    "Florida Int'l Golden Panthers": "Florida International Panthers",
    "Massachusetts-Lowell River Hawks": "UMass Lowell River Hawks",
    # #15983: Men's college basketball spelling — ESPN "UT Martin Skyhawks"
    # vs Odds API "Tenn-Martin Skyhawks" (event 15362825).
    "UT Martin Skyhawks": "Tenn-Martin Skyhawks",
    # #15983: the other college spellings the nightly schedule check already read as one
    # school (`schedule_sentinel._COLLEGE_NAME_FOLDS`), plus two seen since. ESPN prints
    # one side, the sportsbook feed the other.
    "UAlbany Great Danes": "Albany Great Danes",
    "Cal State Bakersfield Roadrunners": "Bakersfield Roadrunners",
    "CSU Fullerton Titans": "Cal State Fullerton Titans",
    "CSU Northridge Matadors": "Cal State Northridge Matadors",
    "Long Island University Sharks": "LIU Sharks",
    "IUPUI Jaguars": "IU Indianapolis Jaguars",
    "Grand Canyon Antelopes": "Grand Canyon Lopes",
    "Cal Baptist Lancers": "California Baptist Lancers",
    "N Colorado Bears": "Northern Colorado Bears",
    # #13594: UEFA Europa League / Conference League club spellings (>=2 words each side)
    # split across Odds API, Polymarket, Kalshi, and ESPN. Single-word club names live
    # in LEAGUE_CLUB_SPELLINGS below (#8100 TestTheTable).
    "PFK Levski Sofia": "PFC Levski Sofia",
    "Olympiakós SFP": "Olympiakos Piraeus",
    "RU Saint-Gilloise": "Union Saint-Gilloise",
    "KKS Lech Poznań": "Lech Poznań",
    "AC Sparta Praha": "Sparta Prague",
    "Qairat FK": "FC Kairat",
    "FC København": "FC Copenhagen",
    "Crvena Zvezda": "Red Star Belgrade",
    "Kuopion PS": "KuPS Kuopio",
    "K. Sint-Truidense VV": "Sint Truiden",
    "HNK Hajduk Split": "Hajduk Split",
    "Omonia Nicosia": "Omonoia FC",
}

#: The colleges above whose two names share too few words for the event registry's name
#: check, so ESPN's game was stored beside the row with the prices (#15983). The registry
#: asks for these, and nothing that repairs a row does: a repair needs ESPN's own
#: evidence, not our list (#10599). The other listed colleges already pass that check.
_REGISTRY_COLLEGES = ("GW Revolutionaries", "IUPUI Jaguars", "Long Island University Sharks")
_OTHER_COLLEGE_NAME: dict[str, str] = {
    name.lower(): other
    for listed in _REGISTRY_COLLEGES
    for name, other in (
        (listed, VENUE_CLUB_SPELLINGS[listed]),
        (VENUE_CLUB_SPELLINGS[listed], listed),
    )
}


def other_college_names(home: str, away: str) -> list[tuple[str, str]]:
    """The same two teams with a listed college written its other way (#15983).

    Whole names, nickname included. Empty for every other pair of teams.
    """
    ways = []
    for name in (home, away):
        other = _OTHER_COLLEGE_NAME.get(" ".join((name or "").lower().split()))
        ways.append((name, other) if other else (name,))
    return [(h, a) for h in ways[0] for a in ways[1]][1:]


#: Sport-scoped whole-name spellings where one side is a single city or club
#: word (e.g. EuroLeague "Barcelona" vs "FC Barcelona Bàsquet"). Scoped by
#: ``sport_key`` so folding EuroLeague rows never alters another sport's club
#: (such as La Liga "FC Barcelona"). #13238.
LEAGUE_CLUB_SPELLINGS: dict[str, dict[str, str]] = {
    "basketball_euroleague": {
        "FC Barcelona Bàsquet": "Barcelona",
        "Beşiktaş J.K.": "Besiktas",
        "Besiktas JK": "Besiktas",
        "KK Partizan NIS": "Partizan",
        "KK Partizan Belgrade": "Partizan",
        "Olympiacos B.C.": "Olympiacos",
        "BC Olympiakos Piraeus": "Olympiacos",
        "Fenerbahce SK": "Fenerbahce",
        "Fenerbahce Istanbul": "Fenerbahce",
        "FC Bayern München": "Bayern Munich",
        "Pallacanestro Olimpia Milano": "Olimpia Milano",
        "Saski Baskonia": "Baskonia",
        "Baskonia Vitoria-Gasteiz": "Baskonia",
        "Anadolu Efes SK": "Anadolu Efes",
        "Maccabi Tel-Aviv": "Maccabi Tel Aviv",
        "Hapoel Tel-Aviv": "Hapoel Tel Aviv",
        "ASVEL Lyon-Villeurbanne": "ASVEL Lyon Villeurbanne",
        "Virtus Segafredo Bologna": "Virtus Bologna",
        "KK Crvena zvezda Belgrade": "KK Crvena zvezda",
    },
    "soccer_uefa_champs_league": {
        "Internazionale": "Inter Milan",
        "Inter": "Inter Milan",
        "Olympique de Marseille": "Marseille",
        "Ferencvarosi": "Ferencváros TC",
        "AS Monaco": "Monaco",
        "AS Monaco FC": "Monaco",
    },
    "soccer_italy_serie_a": {
        "Internazionale": "Inter Milan",
        # #12275: Kalshi's "Cagliari vs Inter" (15298708) beside the schedule's
        # "Cagliari v Internazionale" (15291115), Aug 30 2026, 0-1.
        "Inter": "Inter Milan",
    },
    "soccer_uefa_europa_league": {
        "AZ": "AZ Alkmaar",
        "Olympiacos": "Olympiakos Piraeus",
        "Milan": "AC Milan",
        "Olympique de Marseille": "Marseille",
        "Ferencvarosi": "Ferencváros TC",
        "AS Monaco": "Monaco",
        "AS Monaco FC": "Monaco",
    },
    "soccer_uefa_europa_conference_league": {
        "Heart of Midlothian": "Hearts",
        "Heart of Midlothian FC": "Hearts",
        "AS Monaco": "Monaco",
        "AS Monaco FC": "Monaco",
        "Ferencvarosi": "Ferencváros TC",
    },
    "soccer_france_ligue_one": {
        "Olympique de Marseille": "Marseille",
        "AS Monaco": "Monaco",
        "AS Monaco FC": "Monaco",
    },
    "soccer_spl": {
        "Heart of Midlothian": "Hearts",
        "Heart of Midlothian FC": "Hearts",
    },
    "soccer_netherlands_eredivisie": {
        "AZ": "AZ Alkmaar",
    },
    "soccer_greece_super_league": {
        "Olympiacos": "Olympiakos Piraeus",
    },
    # #14142: MLS St. Louis CITY SC vs LAFC (ESPN 15355810) / Los Angeles FC
    # (Odds API 15355871); single-token "LAFC" stays scoped to soccer_usa_mls.
    "soccer_usa_mls": {
        "Los Angeles FC": "LAFC",
    },
}


#: One school, written with and without its nickname by two feeds that also spell
#: the school two ways. #13142: `Fort Wayne Mastodons` (the sportsbook feed) and
#: `Purdue Fort Wayne` (ESPN and Kalshi). SCHOOL names, the nickname already cut,
#: read by the college pass of ``event_twin_fold`` and by nothing else. A whole name
#: is listed where its nickname is not one ESPN uses (`UMKC Kangaroos`).
#:
#: Every entry is a spelling production has served (the 2026-09-03 name corpus, or a
#: pair named on #13142), and the right-hand side is the sportsbook feed's or the
#: shorter one. Schools whose names only LOOK alike are never here: Miami (OH),
#: Southern Indiana and North Carolina Central are their own schools.
COLLEGE_SCHOOL_SPELLINGS: dict[str, str] = {
    "Army West Point": "Army",
    "Boston Terriers": "Boston University",
    "Boston Univ.": "Boston University",
    "Cal Baptist": "California Baptist",
    "Cal State Bakersfield": "Bakersfield",
    "CSU Fullerton": "Cal State Fullerton",
    "CSU Northridge": "Cal State Northridge",
    "Central Connecticut State": "Central Connecticut",
    "FDU": "Fairleigh Dickinson",
    "FIU": "Florida International",
    "Fort Wayne": "Purdue Fort Wayne",
    "Grand Canyon Antelopes": "Grand Canyon",
    "IU Indy": "IU Indianapolis",
    "IUPUI": "IU Indianapolis",
    "Louisiana-Lafayette": "Louisiana",
    "Louisiana-Monroe": "UL Monroe",
    "Loyola (MD)": "Loyola Maryland",
    "Massachusetts": "UMass",
    "Merrimack College": "Merrimack",
    "Miami (FL)": "Miami",
    "Miss Valley State": "Mississippi Valley State",
    "Miss Valley State Delta": "Mississippi Valley State",
    "N Colorado": "Northern Colorado",
    "Nicholls State": "Nicholls",
    "Pennsylvania": "Penn",
    "Pitt": "Pittsburgh",
    "Prairie View A&M": "Prairie View",
    "Queens (NC)": "Queens University",
    "SE Louisiana": "Southeastern Louisiana",
    "Seattle U": "Seattle",
    "South Carolina Upstate": "USC Upstate",
    "Southeast Missouri": "Southeast Missouri State",
    "Southern University": "Southern",
    "St. Thomas (MN)": "St. Thomas",
    "Tennessee-Martin": "Tenn-Martin",
    "Texas A&M-CC": "Texas A&M-Corpus Christi",
    "UMKC": "Kansas City",
    "UMKC Kangaroos": "Kansas City",
    "UTRGV": "UT Rio Grande Valley",
    "University at Albany": "Albany",
}


def venue_spellings_of(
    stored_name: object, *, sport_key: str | None = None
) -> frozenset[str]:
    """The lower-cased venue spellings of a club stored as ``stored_name``.

    For the exact-name resolvers, which compare ``lower()`` strings. Empty when
    the table names no spelling for it. Two spellings of one club reach each other
    (#12275): a club stored as "Internazionale" answers to "Inter" as well as to
    "Inter Milan", the name both entries point at.
    """
    if not isinstance(stored_name, str) or not stored_name.strip():
        return frozenset()
    ours = stored_name.strip().lower()
    spellings = {
        venue.lower()
        for venue, stored in VENUE_CLUB_SPELLINGS.items()
        if stored.lower() == ours
    }
    if sport_key:
        league_map = {
            left.lower(): right.lower()
            for left, right in LEAGUE_CLUB_SPELLINGS.get(sport_key, {}).items()
        }
        club = league_map.get(ours, ours)
        spellings |= {left for left, right in league_map.items() if right == club}
        if ours in league_map:
            spellings.add(club)
    return frozenset(spellings - {ours})
