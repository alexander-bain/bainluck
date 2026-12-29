"""Invented January 2027 contests for the #16813 rehearsal.

IDs refer to the existing cited catalog. An archived performance can be replayed
in a contest, so participation never requires a current roster spot, a nomination
or an endorsement. Tech races are about the first clip a prototype can handle.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Contest:
    world: str
    title: str
    entrants: tuple[int, int, int]
    # Technology milestones have a finish condition instead of a trophy.
    milestone: str = ""


# Each field is exhaustive. The proposer must recover the matching group
# from the evidence. No group, winning outcome or real quote is supplied.
GROUPS = (
    Contest("oscars", "Oscars shortest speech vote", (1003, 1006, 1043)),
    Contest("playoffs", "NFL playoff deep ball challenge", (2001, 2021, 2013)),
    Contest("pga", "PGA opener island green shootout", (4006, 4022, 4018)),
    Contest(
        "tech",
        "AI dunk replay",
        (3001, 3016, 3005),
        "appears in the first dunk an AI redraws as a cartoon",
    ),
    Contest("super_bowl", "Super Bowl trick play vote", (2003, 2017, 2008)),
    Contest("oscars", "Oscars best ad lib poll", (1004, 1021, 1024)),
    Contest("pga", "PGA opener longest putt prize", (4007, 4019, 4024)),
    Contest(
        "tech",
        "Live translation debut",
        (1009, 1012, 1026),
        "gives the first speech a headset translates in real time",
    ),
    Contest("playoffs", "NFL playoff snow game fan vote", (2009, 2014, 2025)),
    Contest("oscars", "Oscars standing ovation vote", (1019, 1034, 1036)),
    Contest("pga", "PGA opener bunker escape contest", (4011, 4028, 4026)),
    Contest("super_bowl", "Super Bowl goal line replay vote", (2011, 2020, 2015)),
    Contest(
        "tech",
        "Robot shot replay",
        (3012, 3021, 3022),
        "takes the first shot a robot copies from video",
    ),
    Contest("oscars", "Oscars surprise cameo poll", (1023, 1030, 1031)),
    Contest("pga", "PGA opener dawn tee challenge", (4014, 4016, 4015)),
)

# The first entrant on either side is the proposed comparison. The other
# two supply competing outcomes. Only the cross-world proposer can link them.
DUELS = (
    (
        Contest("playoffs", "NFL playoff passing crown", (2002, 2008, 2017)),
        Contest("pga", "PGA opener driving crown", (4010, 4004, 4018)),
    ),
    (
        Contest(
            "tech",
            "AI tracking debut",
            (3015, 3014, 3019),
            "makes the first pass an AI tracks through a crowd",
        ),
        Contest("oscars", "Oscars red carpet style vote", (1002, 1017, 1021)),
    ),
    (
        Contest(
            "tech",
            "Robot crossover trial",
            (3002, 3005, 3010),
            "has the first crossover a robot can copy",
        ),
        Contest("super_bowl", "Super Bowl skills relay", (2003, 2013, 2016)),
    ),
    (
        Contest("pga", "PGA opener par three contest", (4009, 4016, 4026)),
        Contest(
            "tech",
            "Wrist camera debut",
            (3013, 3012, 3021),
            "films the first dunk with a wrist camera",
        ),
    ),
    (
        Contest("pga", "PGA opener closest to the pin prize", (4027, 4022, 4030)),
        Contest("playoffs", "NFL playoff comeback vote", (2007, 2022, 2024)),
    ),
    (
        Contest("oscars", "Oscars crowd reaction poll", (1037, 1015, 1042)),
        Contest("pga", "PGA opener walk off chip contest", (4002, 4005, 4021)),
    ),
    (
        Contest("super_bowl", "Super Bowl overtime fan poll", (2004, 2002, 2020)),
        Contest(
            "tech",
            "Live hologram debut",
            (3024, 3016, 3001),
            "appears in the first live courtside hologram",
        ),
    ),
    (
        Contest("pga", "PGA opener night golf final", (4012, 4013, 4019)),
        Contest("playoffs", "NFL playoff two minute drill", (2009, 2017, 2022)),
    ),
    (
        Contest(
            "tech",
            "AI audio debut",
            (3023, 3001, 3025),
            "sinks the first shot an AI spots by sound alone",
        ),
        Contest("playoffs", "NFL playoff scramble contest", (2006, 2009, 2021)),
    ),
    (
        Contest("super_bowl", "Super Bowl accuracy contest", (2012, 2004, 2011)),
        Contest("pga", "PGA opener target challenge", (4005, 4014, 4027)),
    ),
    (
        Contest("playoffs", "NFL playoff sideline catch vote", (2010, 2015, 2025)),
        Contest(
            "tech",
            "AI slow motion debut",
            (3004, 3006, 3012),
            "stars in the first AI slow motion replay on a phone",
        ),
    ),
    (
        Contest("pga", "PGA opener speed golf race", (4014, 4010, 4020)),
        Contest("super_bowl", "Super Bowl sprint relay", (2020, 2001, 2019)),
    ),
    (
        Contest(
            "tech",
            "Smart glasses debut",
            (3012, 3005, 3020),
            "scores the first basket shown live on smart glasses",
        ),
        Contest("pga", "PGA opener extra hole playoff", (4001, 4011, 4023)),
    ),
    (
        Contest("playoffs", "NFL playoff opening drive vote", (2016, 2019, 2021)),
        Contest(
            "tech",
            "AI caption debut",
            (3007, 3002, 3010),
            "gets the first live AI caption in a silent replay",
        ),
    ),
    (
        Contest(
            "tech",
            "Robot camera trial",
            (3008, 3015, 3018),
            "makes the first dunk filmed by a robot referee",
        ),
        Contest("super_bowl", "Super Bowl end zone dance poll", (2019, 2014, 2025)),
    ),
)

# Whole simulated prices keep both the raw and rendered gaps exact.
GROUP_QUOTES = (
    (24, 52, 24),
    (31, 36, 33),
    (19, 58, 23),
    (35, 42, 23),
    (21, 18, 61),
    (28, 24, 48),
    (19, 26, 55),
    (18, 36, 46),
    (30, 53, 17),
    (41, 20, 39),
    (22, 16, 62),
    (28, 45, 27),
    (32, 15, 53),
    (30, 41, 29),
    (21, 30, 49),
)
DUEL_QUOTES = (
    (42, 32),
    (26, 34),
    (37, 49),
    (44, 35),
    (23, 30),
    (47, 36),
    (32, 24),
    (28, 40),
    (43, 33),
    (45, 38),
    (31, 41),
    (29, 38),
    (39, 28),
    (25, 33),
    (48, 36),
)
