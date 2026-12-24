"""#16380: foreign national elections and unknown volume in ``is_discover_junk_v9``.

One class per reader of the check, so a change that breaks one of them says which.
"""

from __future__ import annotations

import ast
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.utils.capture_census import NO_VOLUME_SOURCES
from app.utils.cu_fact_labeling import ISO_COUNTRY_NAMES
from app.utils.exceptional_discover_cards import (
    compute_non_fresh_salience_boost,
    discover_relational_pair_bundles,
    is_discover_junk_v9,
)
from app.utils.feed_market_quality import _DEMONYM_TO_COUNTRY
from app.utils.futures_highlights import _MAJOR_ELECTION_RE

VOLUME = 250_000

FOREIGN_NATIONAL = (
    # Presidential
    "French Presidential Election Winner",
    "Next French presidential election winner?",
    "2027 French presidential election: first round winner",
    "Brazil Presidential Election",
    "Brazil Presidential Election First Round: 1st Place in Acre",
    "South Korean Presidential Election Winner",
    "Will any candidate win outright in the first round of the Brazil election?",
    "Who will win the presidential election in Colombia?",
    "Next President of France?",
    "Next President of South Korea?",
    "Will Marine Le Pen win the French presidency?",
    "Will Jordan Bardella become President of France?",
    "Mexico's next president",
    # General and parliamentary
    "UK General Election Winner",
    "Next UK general election: most seats",
    "Spain General Election Winner",
    "Next German federal election winner?",
    "Canadian Federal Election Winner",
    "Australian parliamentary election winner",
    "Israel Election: which party wins the most seats?",
    "Will Macron call a French parliamentary election this year?",
    "Will Keir Starmer call a snap election?",
    "How many seats will the AfD win in the Bundestag?",
    "Which party will win the most seats in the next Knesset?",
    "Most seats in the House of Commons after the next election",
    "European Parliament election winner",
    "Scottish Parliament election winner",
    "Georgian parliamentary election winner",
    "Georgia parliamentary election winner",
    # Prime minister and other heads of government
    "Next Prime Minister of the United Kingdom?",
    "Who will be the next Prime Minister of Canada?",
    "New Zealand Prime Minister after the election?",
    "Prime Minister of Israel after the next election?",
    "UK Prime Minister after the UK general election?",
    "Next UK Prime Minister",
    "Will Pierre Poilievre become Prime Minister in 2027?",
    "Starmer out as Prime Minister in 2027?",
    "Friedrich Merz out as Chancellor of Germany by...?",
    "Next Chancellor of Germany",
    # Party leadership
    "Next leader of the Conservative Party",
    "Labour leadership election winner",
    "Who will be the next Labour Party leader?",
    "Canadian Liberal Party leadership winner",
    "Danish People's Party leadership winner",
    "Next Swedish Moderate Party leader?",
    "Will Kemi Badenoch be out as Conservative Party leader?",
    "UK Conservative leadership contest winner",
    "Conservative leadership election winner",
    "Who will lead the Conservative Party at the next election?",
    # Everyday rewordings, written after the rule to test it
    "Who wins the vote for president in Chile?",
    "Turkish presidential vote winner",
    "Who will succeed Keir Starmer as Prime Minister?",
    "Who will replace Keir Starmer as Prime Minister?",
    "Will Keir Starmer leave office as Prime Minister in 2027?",
    "Will Lula be re-elected president of Brazil?",
    "Will Lula be reelected as President of Brazil?",
    "Largest party in the Bundestag?",
    "How many seats will Reform UK win?",
    "Will the Liberals win the most seats in Canada?",
    "Who will form the next German government?",
)

US_NATIONAL = (
    "Presidential Election Winner 2028",
    "2028 U.S. Presidential Election Winner",
    "US Presidential Election: Popular Vote Winner",
    "Democratic Presidential Nominee 2028",
    "Republican Presidential Nominee 2028",
    "Which party will win the 2028 presidential election?",
    "Who will be the next President of the United States?",
    "Who will be inaugurated U.S. president in 2029?",
    "Which party will win the House in the midterms?",
    "Which party will control the Senate?",
    "How many seats will Republicans win in the Senate?",
    "Who will be the next Speaker of the House?",
    "Next leader of the Senate Republicans?",
    "Republican Party leadership: next Majority Leader?",
    # Places that share a name with a country
    "New Mexico presidential election winner 2028",
    "Georgia presidential election winner 2028",
    "2028 presidential election in Georgia: winner",
    "Will Jim Jordan run for president in 2028?",
)

GLOBAL_HEADLINES = (
    "Russia and Ukraine ceasefire in 2027?",
    "Putin out as President of Russia?",
    "Iran leadership change this year?",
    "Venezuela leader end of 2026?",
    "Will Trump meet the Prime Minister of India this year?",
    "Will the French president visit the White House?",
    "Will the US recognize the Venezuelan election results?",
    "Will Russia interfere in the German election?",
    "Will the UN send observers to the Kenyan presidential election?",
    "China GDP growth in 2027?",
    "Will the Bank of Canada cut rates?",
    "Will the Bank of Japan raise interest rates?",
    "Next Secretary-General of the United Nations?",
    "Who will be the next Pope?",
    "NATO members in 2028?",
    "Will the UK rejoin the European Union?",
    "Will Ukraine hold a presidential vote before a peace deal?",
    # A foreign election used as a date
    "Will the euro rise before the French presidential election?",
    "Will the Bank of Canada cut rates after the Canadian federal election?",
    "Will the pound fall following the UK general election?",
    "Will the ECB cut rates ahead of the next German election?",
)

COUNTRIES = (
    "France",
    "South Korea",
    "the Philippines",
    "Brazil",
    "Mexico",
    "Indonesia",
)

CULTURE_AND_SPORT = (
    ("Oscars Best Picture Winner", "entertainment"),
    ("Eurovision Winner 2027", "entertainment"),
    ("French Open Men's Winner", "tennis"),
    ("Miss France 2027 winner", "culture"),
    ("Australian Survivor winner", "entertainment"),
    ("NFL Super Bowl Winner", "football"),
    ("FIFA World Cup Winner", "soccer"),
    ("FIFA presidential election winner", "soccer"),
    ("Canadian Grand Prix Winner", "motorsports"),
    ("English Premier League: who will be champion?", "soccer"),
    ("Will a new club become English Premier League champion?", "soccer"),
    ("Who wins the race in Monaco?", "motorsports"),
    ("OpenAI launches GPT-6 in 2027?", "tech"),
)

SPORTS_CATEGORIES = (
    "football",
    "basketball",
    "baseball",
    "hockey",
    "golf",
    "tennis",
    "soccer",
    "mma",
    "motorsports",
    "boxing",
    "cricket",
    "rugby",
    "aussierules",
    "horse_racing",
    "olympics",
    "esports",
    "lacrosse",
    "chess",
    "poker",
    "darts",
    "sports",
)
TOPIC_CATEGORIES = (
    "politics",
    "geopolitics",
    "economics",
    "entertainment",
    "culture",
    "tech",
    "crypto",
    "weather",
    "health",
    "legal",
)


def _same_thing_said_every_way(phrase: str, country: str) -> list[str]:
    """``presidential election`` + ``France``: country last, or possessive first."""
    ending = "" if country.endswith("s") else "s"
    return [
        f"the {phrase} in {country}",
        f"the {phrase} of {country}",
        f"{country}'{ending} {phrase}",
        f"{country}\u2019{ending} {phrase}",
    ]


CONTESTS = [
    f"{kind} {contest}"
    for kind in ("presidential", "parliamentary", "general", "next federal")
    for contest in ("election", "race", "vote", "runoff")
]
NEXT_LEADERS = ["next president", "next prime minister"]
# One prediction, many wordings: the next leader goes to an event. None of them
# asks who the next leader will be.
WAYS_TO_BE_SOMEWHERE = [
    "attend",
    "be at",
    "be present at",
    "be in attendance at",
    "be there for",
    "be on hand for",
    "be on stage at",
    "be on 60 Minutes before",
    "be at the 2026 edition of",
    "be courtside at",
    "be ringside at",
    "be pitchside at",
    "be inside the stadium for",
    "be among the guests at",
    "be among the dignitaries at",
    "be amongst the spectators at",
    "be among Brazil's guests at",
    "be one of the guests at",
    "be a guest at",
    "be an honoured guest at",
    "be the guest of honour at",
    "be the US president's guest at",
    "be Brazil's guest at",
    "be a spectator at",
    "be a visitor to",
    "be a speaker at",
    "be seen at",
    "be spotted at",
    "be photographed at",
    "be pictured at",
    "be absent from",
]
# These say who the next leader will be, though the first word could open a place.
DESCRIPTIONS_THAT_START_LIKE_A_PLACE = [
    "at least 50",
    "at most 45 years old",
    "in their 40s",
    "in her fifties",
    "in favour of rejoining",
    "in favor of rejoining",
    "in office by June",
    "in power on New Year's Day",
    "in opposition today",
    "in a coalition with the Greens",
    "in the Liberal Party",
    "on the left",
    "on the far right",
    "on the centre-left",
    "on the ballot in 2032",
    "under 50",
    "from the opposition",
    "seen as a moderate",
    "among the current candidates",
    "a former Speaker",
]
# A date after "be" still asks who holds the job on that date. The day comes
# first or is spelled out here, because the wall-clock scan (#12252) reads a
# month followed by a number in a test file as a calendar date.
DATES_THAT_START_LIKE_A_PLACE = [
    "in 2027",
    "in 5 years",
    "in March",
    "in Q1",
    "in the next 12 months",
    "in the coming year",
    "in weeks",
    "on January the 1st, 2028",
    "on 31 Dec.",
    "on 1 January 2028",
    "on the 1st of January",
    "on election day",
    "on election night",
    "on inauguration day",
    "on New Year's Day 2028",
    "at the end of 2027",
    "at the start of next year",
    "at the beginning of 2028",
    "at the close of 2027",
    "at year-end",
    "at the time of the next census",
    "at midnight on New Year's Eve",
]


@pytest.mark.parametrize(
    "country",
    [
        *COUNTRIES,
        "Canada",
        "Germany",
        "India",
        "Japan",
        "the United Kingdom",
        "Australia",
    ],
)
class TestWordOrderNeverChangesTheAnswer:
    """The same prediction gets one answer, wherever the country sits."""

    @staticmethod
    def _answers(frame: str, phrases: list[str], country: str) -> dict[str, bool]:
        titles = [
            frame.format(way)
            for phrase in phrases
            for way in _same_thing_said_every_way(phrase, country)
        ]
        return {
            title: is_discover_junk_v9(title, "politics", volume_24h=VOLUME)
            for title in titles
        }

    @pytest.mark.parametrize(
        "frame", ["Who wins {}?", "Who will win {}?", "Winner of {}", "{}: winner"]
    )
    def test_who_wins_a_contest_is_refused(self, frame: str, country: str) -> None:
        answers = self._answers(frame, CONTESTS, country)
        assert [title for title, junk in answers.items() if not junk] == []

    @pytest.mark.parametrize(
        "frame", ["Who will be {}?", "Will Alex Example become {}?", "{}?"]
    )
    def test_who_gets_the_job_is_refused(self, frame: str, country: str) -> None:
        answers = self._answers(frame, NEXT_LEADERS, country)
        assert [title for title, junk in answers.items() if not junk] == []

    @pytest.mark.parametrize("contests", [CONTESTS], ids=["contests"])
    @pytest.mark.parametrize(
        "frame",
        [
            "Rate cut before {}?",
            "Will the central bank cut rates before {}?",
            "Will the central bank hold rates until {}?",
            "Will the euro rise after {}?",
            "Will the pound fall following {}?",
            "Will inflation fall ahead of {}?",
            "Will rates change by {}?",
            "Will rates change prior to {}?",
            "Will rates change during {}?",
            "Will rates change in the week of {}?",
        ],
    )
    def test_an_election_used_as_a_date_passes(
        self, frame: str, contests: list[str], country: str
    ) -> None:
        answers = self._answers(frame, contests, country)
        assert [title for title, junk in answers.items() if junk] == []

    @pytest.mark.parametrize(
        "frame",
        [
            "Will the US president call {}?",
            "Who calls {}?",
            "Will the US president phone {} this year?",
            "Will the US president meet {}?",
            "Will the US sign a trade deal with {}?",
            "Will {} visit the White House?",
            "Will {} attend the World Cup final?",
        ],
    )
    def test_dealing_with_the_next_leader_passes(
        self, frame: str, country: str
    ) -> None:
        answers = self._answers(frame, [*NEXT_LEADERS, "president"], country)
        assert [title for title, junk in answers.items() if junk] == []

    @pytest.mark.parametrize("action", ["call", "calls", "phone", "congratulate"])
    def test_contacting_the_winner_passes(self, action: str, country: str) -> None:
        answers = self._answers(
            f"Will the US president {action} the winner of {{}}?", CONTESTS, country
        )
        assert [title for title, junk in answers.items() if junk] == []

    @pytest.mark.parametrize(
        "who",
        ["a woman", "a former mayor", "someone under 50", "an opposition candidate"],
    )
    def test_who_gets_the_job_is_refused_with_either_half_first(
        self, who: str, country: str
    ) -> None:
        person_first = self._answers(f"Will {who} be {{}}?", NEXT_LEADERS, country)
        office_first = self._answers(f"Will {{}} be {who}?", NEXT_LEADERS, country)
        answers = {**person_first, **office_first}
        assert [title for title, junk in answers.items() if not junk] == []

    @pytest.mark.parametrize(
        "frame",
        [
            "{} to be WHO?",
            "{} will be WHO",
            "{} will not be WHO",
            "{} won't be WHO",
            "{} won\u2019t be WHO",
            "{} would be WHO?",
            "{} is WHO",
            "Chance {} will be WHO",
            "Chance {} will not be WHO",
            "Chance {} won't be WHO",
            "Chance {} won\u2019t be WHO",
            "Chance {} would be WHO",
            "Chance {} is WHO",
        ],
    )
    def test_a_helping_verb_before_be_changes_nothing(
        self, frame: str, country: str
    ) -> None:
        answers: dict[str, bool] = {}
        for who in ("a woman", "a former mayor", "someone under 50"):
            answers |= self._answers(frame.replace("WHO", who), NEXT_LEADERS, country)
        assert [title for title, junk in answers.items() if not junk] == []

    @pytest.mark.parametrize(
        "frame",
        [
            "Will {} come from the governing party?",
            "Will {} belong to the governing party?",
            "{} will come from the governing party",
            "{} to belong to the governing party?",
        ],
    )
    def test_where_the_next_leader_comes_from_is_refused(
        self, frame: str, country: str
    ) -> None:
        answers = self._answers(frame, NEXT_LEADERS, country)
        assert [title for title, junk in answers.items() if not junk] == []

    @pytest.mark.parametrize(
        "frame",
        [
            "Will {} {} the World Cup final?",
            "{} to {} the World Cup final?",
            "{} will {} the World Cup final",
            "Chance {} will {} the World Cup final",
        ],
    )
    def test_where_the_next_leader_will_be_passes(
        self, frame: str, country: str
    ) -> None:
        answers: dict[str, bool] = {}
        for being_there in WAYS_TO_BE_SOMEWHERE:
            answers |= self._answers(
                frame.format("{}", being_there), NEXT_LEADERS, country
            )
        assert len(answers) == len(WAYS_TO_BE_SOMEWHERE) * len(NEXT_LEADERS) * 4
        assert [title for title, junk in answers.items() if junk] == []

    @pytest.mark.parametrize(
        "frame",
        [
            "Will {} be in Washington next spring?",
            "Will {} be in Mar-a-Lago next spring?",
            "Will {} be at Mar-a-Lago next spring?",
            "Will {} be at the 2026 World Cup final?",
            "Will {} be in the stadium for the World Cup final?",
            "Chance {} is at the World Cup final",
            "Chance {} is present at the World Cup final",
            "Chance {} is in attendance at the World Cup final",
        ],
    )
    def test_being_in_a_place_passes_like_visiting_it(
        self, frame: str, country: str
    ) -> None:
        answers = self._answers(frame, NEXT_LEADERS, country)
        assert [title for title, junk in answers.items() if junk] == []

    @pytest.mark.parametrize(
        "frame",
        [
            "Will {} be WHO?",
            "Chance {} is WHO",
            "{} to be WHO?",
            "{} will be WHO",
            "{} is WHO",
        ],
    )
    def test_a_description_that_starts_like_a_place_is_refused(
        self, frame: str, country: str
    ) -> None:
        answers: dict[str, bool] = {}
        for who in DESCRIPTIONS_THAT_START_LIKE_A_PLACE:
            answers |= self._answers(frame.replace("WHO", who), NEXT_LEADERS, country)
        assert [title for title, junk in answers.items() if not junk] == []

    @pytest.mark.parametrize(
        "frame", ["Who will {} be WHEN?", "Who {} is WHEN", "Who {} will be WHEN"]
    )
    def test_a_date_after_be_still_asks_who(self, frame: str, country: str) -> None:
        answers: dict[str, bool] = {}
        for when in DATES_THAT_START_LIKE_A_PLACE:
            answers |= self._answers(frame.replace("WHEN", when), NEXT_LEADERS, country)
        assert [title for title, junk in answers.items() if not junk] == []

    @pytest.mark.parametrize(
        ("frame", "junk"),
        [
            ("{}?", True),
            ("{}", True),
            ("{} in 2027?", True),
            ("{} before 2028?", True),
            ("{} to be a woman?", True),
            ("{} to be from the governing party?", True),
            ("{} to come from the governing party?", True),
            ("{} will be a woman", True),
            ("{} is a woman", True),
            ("{} will come from the governing party", True),
            ("{} to attend the World Cup final?", False),
            ("{} to be at the World Cup final?", False),
            ("{} to open the World Cup final?", False),
            ("Will {} open the World Cup final?", False),
            ("{} will open the World Cup final", False),
            ("{} will be at the World Cup final", False),
            ("{} will not be at the World Cup final", False),
            ("{} won't be at the World Cup final", False),
            ("{} would be at the World Cup final", False),
            ("{} is at the World Cup final", False),
        ],
    )
    def test_a_headline_that_leads_with_the_office_follows_the_same_rule(
        self, frame: str, junk: bool, country: str
    ) -> None:
        answers = self._answers(frame, NEXT_LEADERS, country)
        assert [title for title, got in answers.items() if got is not junk] == []


def test_no_word_order_changes_any_answer() -> None:
    """Says nothing about which answer is right. The tests above and below do."""
    places = [
        ("France", "French"),
        ("South Korea", "South Korean"),
        ("the Philippines", "Philippine"),
        ("Czech Republic", "Czech"),
    ]
    phrases = [
        *CONTESTS,
        *NEXT_LEADERS,
        "president",
        "prime minister",
        "chancellor",
        "presidency",
        "next government",
        "race for president",
        "2027 presidential primary",
        "presidential election winner",
    ]
    frames = [
        "Who wins {}?",
        "{}",
        "{} winner",
        "2027: {}",
        "Turnout in {}",
        "Will Alex Example be {}?",
        "Will Alex Example become {}?",
        "Alex Example out as {}?",
        "Who will succeed Alex Example as {}?",
        "Party of {}?",
        "Rate cut before {}?",
        "Will the US president call {}?",
        "Will {} resign?",
        "Will {} be postponed?",
    ]
    disagree = []
    for country, nationality in places:
        for phrase in phrases:
            ways = [
                *_same_thing_said_every_way(phrase, country),
                f"the {nationality} {phrase}",
                f"{phrase} in {country}",
            ]
            for frame in frames:
                answers = {
                    is_discover_junk_v9(
                        frame.format(way), "politics", volume_24h=VOLUME
                    )
                    for way in ways
                }
                if len(answers) != 1:
                    disagree.append((frame, phrase, country))
    assert disagree == []


class TestForeignNationalElections:
    @pytest.mark.parametrize("title", FOREIGN_NATIONAL)
    @pytest.mark.parametrize("category", ["politics", "geopolitics", "culture", ""])
    def test_refused_in_any_category(self, title: str, category: str) -> None:
        assert is_discover_junk_v9(title, category, volume_24h=VOLUME) is True

    @pytest.mark.parametrize("title", FOREIGN_NATIONAL)
    def test_refused_in_any_letter_case(self, title: str) -> None:
        for variant in (title.lower(), title.upper(), f"  {title}  "):
            assert is_discover_junk_v9(variant, "politics", volume_24h=VOLUME), variant

    @pytest.mark.parametrize("title", US_NATIONAL)
    def test_us_national_elections_pass(self, title: str) -> None:
        assert is_discover_junk_v9(title, "politics", volume_24h=VOLUME) is False

    @pytest.mark.parametrize("title", GLOBAL_HEADLINES)
    def test_world_headlines_pass(self, title: str) -> None:
        assert is_discover_junk_v9(title, "geopolitics", volume_24h=VOLUME) is False

    @pytest.mark.parametrize(("title", "category"), CULTURE_AND_SPORT)
    def test_culture_sport_and_tech_pass(self, title: str, category: str) -> None:
        assert is_discover_junk_v9(title, category, volume_24h=VOLUME) is False

    # None of these uses "parliamentary" or "prime minister", which are foreign by
    # themselves and would hide a country the list does not know.
    @pytest.mark.parametrize(
        "shape",
        [
            "{} general election winner",
            "Next {} election",
            "Next President of {}?",
            "Next President of the {}?",
            "Next Chancellor of {}?",
            "Will Alex Example become President of {}?",
            "Will Alex Example win the {} presidency?",
            "Who will win the general election in {}?",
            "{}'s next president",
        ],
    )
    def test_every_country_the_app_knows_is_covered_in_every_word_order(
        self, shape: str
    ) -> None:
        names = [
            name
            for code, name in ISO_COUNTRY_NAMES.items()
            # Georgia is also a US state, and Puerto Rico votes in US primaries.
            if code not in {"US", "PR", "GE"}
        ]
        names += [
            "Northern Ireland",
            "Republic of Ireland",
            "Republic of Korea",
            "Republic of the Congo",
            "Democratic Republic of the Congo",
            "D.R. Congo",
        ]
        missed = [
            name
            for name in names
            if not is_discover_junk_v9(
                shape.format(name), "politics", volume_24h=VOLUME
            )
        ]
        assert missed == []

    @pytest.mark.parametrize(
        "place",
        [
            "South Carolina",
            "North Carolina",
            "North Dakota",
            "South Dakota",
            "West Virginia",
            "New Mexico",
            "New Hampshire",
            "New England",
            "Georgia",
            "Indiana",
            "Puerto Rico",
            "the United States",
        ],
    )
    def test_no_us_place_is_taken_for_a_country(self, place: str) -> None:
        for title in (
            f"Who will win the presidential election in {place}?",
            f"{place} presidential election winner 2028",
            f"{place} general election winner",
        ):
            assert not is_discover_junk_v9(title, "politics", volume_24h=VOLUME), title

    def test_every_nationality_the_app_knows_is_covered(self) -> None:
        missed = [
            word
            for word in _DEMONYM_TO_COUNTRY
            if not is_discover_junk_v9(
                f"Next {word} general election winner", "politics", volume_24h=VOLUME
            )
        ]
        assert missed == []

    def test_country_name_alone_is_never_enough(self) -> None:
        flagged = [
            name
            for name in ISO_COUNTRY_NAMES.values()
            if is_discover_junk_v9(
                f"Will {name} host the World Expo?", "culture", volume_24h=VOLUME
            )
        ]
        assert flagged == []

    @pytest.mark.parametrize("country", COUNTRIES)
    @pytest.mark.parametrize(
        "shape",
        [
            "Who will win the presidential {contest} in {country}?",
            "Who will win the {country} presidential {contest}?",
            "{country} presidential {contest} winner",
            "Winner of the presidential {contest} of {country}",
        ],
    )
    @pytest.mark.parametrize(
        "contest",
        [
            "election",
            "elections",
            "race",
            "runoff",
            "run-off",
            "primary",
            "contest",
            "vote",
        ],
    )
    def test_every_contest_word_in_every_position(
        self, contest: str, shape: str, country: str
    ) -> None:
        title = shape.format(contest=contest, country=country)
        assert is_discover_junk_v9(title, "politics", volume_24h=VOLUME) is True

    @pytest.mark.parametrize("country", COUNTRIES)
    @pytest.mark.parametrize(
        "shape",
        [
            "Will Alex Example be elected president in {country}?",
            "Will Alex Example be elected president of {country}?",
            "Will Alex Example win the presidency in {country}?",
            "Who will win the race for president in {country}?",
            "Who will win the general election race in {country}?",
            "Who will be the next president of {country}?",
            "2027: next president of {country}",
            "Party of the next Prime Minister of {country}?",
        ],
    )
    def test_who_wins_the_office_is_refused(self, shape: str, country: str) -> None:
        title = shape.format(country=country)
        assert is_discover_junk_v9(title, "politics", volume_24h=VOLUME) is True

    @pytest.mark.parametrize("country", COUNTRIES)
    @pytest.mark.parametrize(
        "who",
        [
            "the president of {}",
            "the next president of {}",
            "the next prime minister of {}",
            "the next {} prime minister",
            "{}'s next president",
            "the winner of the {} presidential election",
            "the winner of the presidential race in {}",
        ],
    )
    @pytest.mark.parametrize(
        "action",
        [
            "Will the US president meet {}?",
            "Will the US president meet with {} this year?",
            "Will the US president visit {}?",
            "Will the US president host {} at the White House?",
            "Will the US president invite {} to a summit?",
            "Will the US president hold talks with {}?",
            "Will the US president speak with {}?",
            "Will the US reach a trade deal with {}?",
            "Will the US sign a trade agreement with {}?",
            "Will the US sign a treaty with {}?",
            "Will the US impose sanctions on {}?",
            "Will the US president congratulate {}?",
        ],
    )
    def test_dealing_with_a_foreign_leader_is_not_an_election(
        self, action: str, who: str, country: str
    ) -> None:
        title = action.format(who.format(country))
        assert is_discover_junk_v9(title, "politics", volume_24h=VOLUME) is False

    @pytest.mark.parametrize("country", COUNTRIES)
    @pytest.mark.parametrize(
        "shape",
        [
            "Will the next president of {} visit the White House?",
            "Next president of {} to meet the US president?",
            "Will the next president of {} attend the World Cup final?",
            "Will the US president call the next president of {}?",
            "Will the US and {} sign a trade deal before the {} general election?",
        ],
    )
    def test_a_leader_or_vote_mentioned_in_passing_passes(
        self, shape: str, country: str
    ) -> None:
        title = shape.format(country, country)
        assert is_discover_junk_v9(title, "politics", volume_24h=VOLUME) is False

    @pytest.mark.parametrize(
        "title",
        [
            "Who will win the presidential race?",
            "Who will win the 2028 presidential race in Georgia?",
            "Who will win the presidential primary in New Hampshire?",
            "Who will win the presidential primary in Puerto Rico?",
            "Who will win the race for president in 2028?",
            "Will Alex Example be elected president in 2028?",
            "Will Alex Example win the presidency in 2028?",
            "Presidential runoff in Louisiana?",
            "Governor race in New Mexico",
        ],
    )
    def test_the_same_wording_about_the_us_passes(self, title: str) -> None:
        assert is_discover_junk_v9(title, "politics", volume_24h=VOLUME) is False

    def test_long_hostile_title_stays_fast(self) -> None:
        start = time.perf_counter()
        for title in (
            "French " + "next federal general national " * 400 + "prime",
            "presidential race in the " * 400 + "seats",
            "seats of the next " * 400 + "leader",
        ):
            is_discover_junk_v9(title, "politics", volume_24h=VOLUME)
        assert time.perf_counter() - start < 1.0

    def test_highlight_allowlist_is_unchanged(self) -> None:
        # futures_highlights still spares large foreign national races its own
        # -30. This check is a separate signal and must not rewrite that one.
        for title in (
            "French Presidential Election Winner",
            "UK General Election Winner",
        ):
            assert _MAJOR_ELECTION_RE.search(title)


class TestUnknownVolume:
    @pytest.mark.parametrize("category", TOPIC_CATEGORIES)
    def test_known_missing_volume_is_refused(self, category: str) -> None:
        assert is_discover_junk_v9("Some headline market", category, volume_24h=None)

    @pytest.mark.parametrize("category", TOPIC_CATEGORIES + SPORTS_CATEGORIES)
    def test_leaving_volume_out_is_not_a_claim_about_volume(
        self, category: str
    ) -> None:
        assert is_discover_junk_v9("Some headline market", category) is False

    @pytest.mark.parametrize("category", SPORTS_CATEGORIES)
    def test_sports_market_of_unknown_source_is_spared(self, category: str) -> None:
        assert is_discover_junk_v9("Champion 2027", category, volume_24h=None) is False

    @pytest.mark.parametrize("category", ["", "other", None])
    def test_uncategorised_market_of_unknown_source_is_spared(
        self, category: Any
    ) -> None:
        assert is_discover_junk_v9("Champion 2027", category, volume_24h=None) is False

    @pytest.mark.parametrize("source", ["kalshi", "polymarket", " Kalshi "])
    @pytest.mark.parametrize("category", ["football", "golf", "politics", "", "other"])
    def test_a_source_that_reports_volume_is_held_to_it(
        self, source: str, category: str
    ) -> None:
        assert is_discover_junk_v9(
            "Champion 2027", category, volume_24h=None, source=source
        )
        assert not is_discover_junk_v9(
            "Champion 2027", category, volume_24h=1, source=source
        )

    @pytest.mark.parametrize("source", [*sorted(NO_VOLUME_SOURCES), " Odds_API "])
    @pytest.mark.parametrize("category", ["football", "golf", "politics", ""])
    def test_a_source_without_volume_is_never_refused_for_it(
        self, source: str, category: str
    ) -> None:
        assert not is_discover_junk_v9(
            "Champion 2027", category, volume_24h=None, source=source
        )

    @pytest.mark.parametrize(
        "title",
        ["US Presidential Election Winner", "Presidential Election Winner 2028"],
    )
    def test_sportsbook_us_presidential_market_is_spared(self, title: str) -> None:
        assert is_discover_junk_v9(title, "politics", volume_24h=None) is False
        assert is_discover_junk_v9(title, "politics", volume_24h=None, source="kalshi")

    @pytest.mark.parametrize("bad", [0, 0.0, -5, float("nan"), float("inf"), "n/a"])
    def test_a_bad_or_zero_reading_is_refused_everywhere(self, bad: Any) -> None:
        for category in ("politics", "football", ""):
            assert is_discover_junk_v9("Champion 2027", category, volume_24h=bad)

    @pytest.mark.parametrize("flag", [True, False])
    def test_a_boolean_is_not_a_volume(self, flag: Any) -> None:
        assert is_discover_junk_v9("Some headline market", "culture", volume_24h=flag)

    def test_volume_never_excuses_a_foreign_election(self) -> None:
        for kwargs in ({}, {"volume_24h": None}, {"volume_24h": 10**9}):
            for source in ("", "kalshi", "odds_api"):
                assert is_discover_junk_v9(
                    "UK General Election Winner", "politics", source=source, **kwargs
                )


class TestSalienceBoostReader:
    TITLE = "Oscars Best Picture Winner"

    def test_missing_volume_earns_no_boost(self) -> None:
        def boost(**kwargs: Any) -> float:
            return compute_non_fresh_salience_boost(
                self.TITLE, "entertainment", top_prob=0.5, **kwargs
            )

        assert boost(volume_24h=VOLUME) > boost() > 0.0
        assert boost(volume_24h=None) == 0.0
        assert boost(volume_24h=None, source="kalshi") == 0.0
        assert boost(volume_24h=None, source="odds_api") == boost()

    def test_foreign_election_earns_no_boost(self) -> None:
        assert (
            compute_non_fresh_salience_boost(
                "French Presidential Election Winner",
                "politics",
                volume_24h=VOLUME,
                top_prob=0.5,
                is_fun_flagged=True,
            )
            == 0.0
        )

    @pytest.mark.parametrize(
        "office", ["{}'s next president", "the next president of {}"]
    )
    @pytest.mark.parametrize("country", ["France", "Brazil", "South Korea"])
    def test_every_way_to_be_at_an_event_earns_the_same_boost(
        self, office: str, country: str
    ) -> None:
        who = office.format(country)
        boosts = {
            way: compute_non_fresh_salience_boost(
                f"Will {who} {way} the World Cup final?",
                "politics",
                volume_24h=VOLUME,
                top_prob=0.5,
            )
            for way in WAYS_TO_BE_SOMEWHERE
        }
        assert boosts["attend"] > 0.0
        assert boosts == dict.fromkeys(WAYS_TO_BE_SOMEWHERE, boosts["attend"])

    def test_missing_sports_volume_still_boosts_without_volume_points(self) -> None:
        boosted = compute_non_fresh_salience_boost(
            "NFL Super Bowl Winner", "football", volume_24h=None, top_prob=0.5
        )
        assert boosted > 0.0


class TestPairBundleReader:
    @staticmethod
    def _pair(**changes: Any) -> list[dict[str, Any]]:
        base = {
            "category": "tech",
            "volume_24h": 5000,
            "status": "open",
        }
        first = {
            **base,
            "market_id": 1,
            "group_id": "a",
            "title": "Will Acme release a new flagship in 2027?",
            "probability": 0.40,
        }
        second = {
            **base,
            "market_id": 2,
            "group_id": "b",
            "title": "Will Acme lead industry benchmark in 2027?",
            "probability": 0.60,
            **changes,
        }
        return [first, second]

    @staticmethod
    def _count(candidates: list[dict[str, Any]]) -> int:
        return len(
            discover_relational_pair_bundles(
                candidates, verified_pairs={("1", "2"): True}
            )
        )

    def test_control_pairs(self) -> None:
        assert self._count(self._pair()) == 1

    @pytest.mark.parametrize(
        "bad", [None, 0, -1, float("nan"), float("inf"), True, "x"]
    )
    def test_unknown_or_dead_volume_is_dropped(self, bad: Any) -> None:
        assert self._count(self._pair(volume_24h=bad)) == 0

    def test_absent_volume_field_is_dropped(self) -> None:
        candidates = self._pair()
        del candidates[1]["volume_24h"]
        assert self._count(candidates) == 0

    def test_source_without_volume_still_pairs(self) -> None:
        assert self._count(self._pair(volume_24h=None, source="odds_api")) == 1
        assert self._count(self._pair(volume_24h=None, source="polymarket")) == 0

    def test_foreign_election_is_dropped(self) -> None:
        title = "Will Acme sponsor the French presidential election winner?"
        assert self._count(self._pair(title=title)) == 0

    @pytest.mark.parametrize(
        ("title", "kept"),
        [
            ("Will a woman be Canada's next prime minister?", 0),
            ("Will Canada's next prime minister be a woman?", 0),
            ("Will Canada's next prime minister be at least 50?", 0),
            ("Who will Canada's next prime minister be in 2027?", 0),
            ("Will Canada's next prime minister visit Washington?", 1),
            ("Will Canada's next prime minister be in Washington next spring?", 1),
        ],
    )
    def test_both_ways_to_ask_who_gets_the_job_are_dropped(
        self, title: str, kept: int
    ) -> None:
        candidates = self._pair(title=title, category="politics")
        candidates[0].update(
            title="Will Canada's inflation rate fall in 2027?", category="politics"
        )
        assert self._count(candidates) == kept

    # The pair reader links two markets by a shared name, and it reads "Canada's"
    # and "Canada" as different names. Each office form gets a partner it links to.
    @pytest.mark.parametrize(
        ("partner", "office"),
        [
            ("Will Canada's inflation rate fall in 2027?", "Canada's next president"),
            (
                "Will Canada's inflation rate fall in 2027?",
                "Canada's next prime minister",
            ),
            (
                "Will inflation in Canada fall in 2027?",
                "the next prime minister of Canada",
            ),
            ("Will inflation in Canada fall in 2027?", "the next president of Canada"),
        ],
    )
    @pytest.mark.parametrize("flipped", [False, True], ids=["as given", "flipped"])
    def test_every_way_to_be_at_an_event_pairs_like_attending(
        self, partner: str, office: str, flipped: bool
    ) -> None:
        counts = {}
        for way in WAYS_TO_BE_SOMEWHERE:
            candidates = self._pair(
                title=f"Will {office} {way} the World Cup final?", category="politics"
            )
            candidates[0].update(title=partner, category="politics")
            if flipped:
                candidates.reverse()
            counts[way] = self._count(candidates)
        assert counts == dict.fromkeys(WAYS_TO_BE_SOMEWHERE, 1)


class TestFeedReader:
    """Runs the real ``feed.py`` scoring loop, which this change does not edit."""

    NOW = datetime(2026, 7, 15, 18, 0, tzinfo=UTC)

    def _market(
        self, mid: int, title: str, category: str, volume_24h: int | None, source: str
    ) -> SimpleNamespace:
        seen = self.NOW - timedelta(minutes=10)
        outcomes = [
            SimpleNamespace(
                id=mid * 10 + i,
                name=name,
                display_name=name,
                current_probability=prob,
                opening_probability=prob,
                probability_change_24h=0.0,
                probability_change_7d=0.0,
                is_winner=None,
                resolution_source=None,
                rank=i + 1,
                team_id=None,
                updated_at=seen,
                last_updated=seen,
                outcome_metadata=None,
                external_outcome_id=None,
                current_yes_bid=None,
                current_yes_ask=None,
            )
            for i, (name, prob) in enumerate(
                [("Option One", 0.5), ("Option Two", 0.3), ("Option Three", 0.2)]
            )
        ]
        return SimpleNamespace(
            id=mid,
            name=title,
            source=source,
            sport=None,
            sport_id=None,
            sport_name=None,
            llm_sport_category=category,
            description="",
            llm_league=None,
            llm_gender=None,
            llm_level=None,
            category=category,
            market_tier=1,
            market_type="outright",
            status="open",
            resolution_date=self.NOW + timedelta(days=120),
            volume=500000,
            volume_24h=volume_24h,
            canonical_market_key=None,
            group_id=None,
            group_type=None,
            external_id=f"SYN-{mid}",
            event_id=None,
            image_url=None,
            image_width=None,
            image_height=None,
            hook_description=None,
            hook_generated_at=None,
            hook_leader_at_generation=None,
            market_metadata={},
            curation_score_adj=25,
            mutually_exclusive=False,
            updated_at=seen,
            created_at=self.NOW - timedelta(days=30),
            commence_time=self.NOW + timedelta(days=120),
            outcomes=outcomes,
        )

    async def _rank_scores(
        self,
        monkeypatch: pytest.MonkeyPatch,
        markets: list[SimpleNamespace],
        *,
        switch_on: bool,
    ) -> dict[int, float]:
        from app.routes import feed as feed_mod
        from app.utils import principal_independent_cache as pic

        pic.clear_shared_builds("market_load")
        if switch_on:
            monkeypatch.setenv("DISCOVER_BRIDGE2_SCORING", "1")
        else:
            monkeypatch.delenv("DISCOVER_BRIDGE2_SCORING", raising=False)

        def _execute(*_args: Any, **_kwargs: Any) -> MagicMock:
            result = MagicMock()
            scalars = MagicMock()
            scalars.all.return_value = [m.id for m in markets]
            scalars.unique.return_value.all.return_value = markets
            result.scalars.return_value = scalars
            result.all.return_value = []
            return result

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=_execute)
        with (
            patch(
                "app.routes.feed._external_curator_recall_market_ids",
                new=AsyncMock(return_value=[]),
            ),
            patch(
                "app.routes.feed._get_canonical_source_counts",
                new=AsyncMock(return_value={}),
            ),
            patch(
                "app.tasks.redis_state.get_async_redis_client",
                side_effect=Exception("no redis in test"),
            ),
        ):
            items = await feed_mod._score_futures(
                db, self.NOW, None, feed_mod.PersonalizationContext()
            )
        return {
            item["data"]["id"]: item["_rank_score"]
            for item in items
            if item.get("type") == "futures"
        }

    @pytest.mark.asyncio
    async def test_scores_with_the_switch_on_and_off(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        markets = [
            self._market(
                1, "French Presidential Election Winner", "politics", VOLUME, "kalshi"
            ),
            self._market(2, "OpenAI launches GPT-6 in 2027?", "tech", None, "kalshi"),
            self._market(
                3, "Apple releases smart glasses in 2027?", "tech", VOLUME, "kalshi"
            ),
            self._market(4, "NFL Super Bowl Winner", "football", None, "odds_api"),
            self._market(
                5, "Presidential Election Winner 2028", "politics", VOLUME, "kalshi"
            ),
            *(
                self._market(mid, title, category, VOLUME, "kalshi")
                for mid, title, category in (
                    (6, "Next President of South Korea?", "politics"),
                    (7, "Next President of France?", "politics"),
                    (8, "Next President of the Philippines?", "politics"),
                    (9, "Next President of the United States?", "politics"),
                    (10, "South Carolina general election winner", "politics"),
                    (
                        11,
                        "Will the US recognize the South Korean election results?",
                        "geopolitics",
                    ),
                    (12, "Who will win the presidential race in Brazil?", "politics"),
                    (
                        13,
                        "Will the US president meet the next president of Mexico?",
                        "politics",
                    ),
                    (
                        14,
                        "Will the US sign a trade deal with Indonesia's next president?",
                        "politics",
                    ),
                    (15, "Will a woman be Canada's next prime minister?", "politics"),
                    (16, "Will Canada's next prime minister be a woman?", "politics"),
                    (
                        17,
                        "Will Canada's next prime minister visit Washington?",
                        "politics",
                    ),
                    (
                        18,
                        "Will Canada's next prime minister attend the final?",
                        "politics",
                    ),
                    (
                        19,
                        "Will Canada's next prime minister be at the final?",
                        "politics",
                    ),
                    (
                        20,
                        "Will Canada's next prime minister be present at the final?",
                        "politics",
                    ),
                    (
                        21,
                        "Will the next prime minister of Canada attend the final?",
                        "politics",
                    ),
                    (
                        22,
                        "Will the next prime minister of Canada be at the final?",
                        "politics",
                    ),
                    (
                        23,
                        "Who will Canada's next prime minister be in 2027?",
                        "politics",
                    ),
                    (
                        24,
                        "Will Canada's next prime minister be at least 50?",
                        "politics",
                    ),
                )
            ),
        ]
        off = await self._rank_scores(monkeypatch, markets, switch_on=False)
        on = await self._rank_scores(monkeypatch, markets, switch_on=True)

        assert set(off) == set(on) == set(range(1, 25))
        # Refused: 20 points off, and no boost.
        for refused in (1, 2, 6, 7, 8, 12, 15, 16, 23, 24):
            assert on[refused] == pytest.approx(off[refused] - 20.0), refused
        # Traded, sportsbook, US and diplomacy markets are never marked down.
        assert on[3] > off[3]
        assert on[4] > off[4]
        for spared in (5, 9, 10, 11, 13, 14, 17, 18, 19, 20, 21, 22):
            assert on[spared] >= off[spared], spared
        # Going to an event scores the same however the title says it.
        assert off[18] == off[19] == off[20] == off[21] == off[22]
        assert on[18] == on[19] == on[20] == on[21] == on[22] > off[18]


class TestEveryReaderIsKnown:
    """A new reader has to decide what it does about volume, then be added here."""

    NAMES = frozenset(
        {
            "is_discover_junk_v9",
            "compute_non_fresh_salience_boost",
            "discover_relational_pair_bundles",
        }
    )

    def test_readers_and_what_they_pass(self) -> None:
        root = Path(__file__).resolve().parents[2]
        found: set[tuple[str, str, bool]] = set()
        for folder in ("backend/app", "backend/scripts", "tools"):
            for path in (root / folder).rglob("*.py"):
                text = path.read_text(encoding="utf-8")
                if not any(name in text for name in self.NAMES):
                    continue
                for node in ast.walk(ast.parse(text)):
                    if (
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Name)
                        and node.func.id in self.NAMES
                    ):
                        passes = any(k.arg == "volume_24h" for k in node.keywords)
                        found.add((str(path.relative_to(root)), node.func.id, passes))
        cards = "backend/app/utils/exceptional_discover_cards.py"
        feed = "backend/app/routes/feed.py"
        policy = "backend/app/utils/card_explore_policy.py"
        market_moves = "backend/app/routes/market_moves.py"
        # #16376 and #16421 leave volume out here on purpose, and check it separately.
        assert found - {
            (policy, "is_discover_junk_v9", False),
            (market_moves, "is_discover_junk_v9", False),
        } == {
            (feed, "is_discover_junk_v9", True),
            (feed, "compute_non_fresh_salience_boost", True),
            (cards, "is_discover_junk_v9", True),
        }

    def test_taste_arena_keeps_its_own_filter(self) -> None:
        from app.services.taste_arena_service import _is_disallowed_arena_market_title

        for title in (
            "French Presidential Election Winner",
            "UK General Election Winner",
            "Next German federal election winner?",
            "Canadian Federal Election Winner",
            "Australian parliamentary election winner",
        ):
            assert _is_disallowed_arena_market_title(title, "Politics")
