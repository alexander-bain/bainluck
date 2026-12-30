"""Practice duels on invented exhibits, races and archival replay contests.

Each field draws on the cited catalog. The first entrant is the proposed side
and the other two make up its field. No participation or endorsement is implied.
"""

from __future__ import annotations

from scripts.january_cu_fixtures import Contest
from scripts.stage_january_derived_cu import _duel

# Every pair of worlds occurs at least once. Each world appears on six sides.
# The two simulated quotes belong to separate, exhaustive fields.
_MATCHUPS = (
    (
        Contest("sports", "blindfolded passing challenge", (3020, 3018, 3024)),
        Contest("culture", "funniest victory dance vote", (6011, 6008, 6003)),
        (43, 32),
    ),
    (
        Contest(
            "sports",
            "bunker challenge",
            (4009, 4003, 4012),
            "hits the flagstick first from a bunker",
        ),
        Contest(
            "tech",
            "robot tennis debut",
            (6003, 6002, 6007),
            "has the first drop shot a robot can copy on clay",
        ),
        (29, 37),
    ),
    (
        Contest("sports", "reverse dunk contest", (3014, 3002, 3009)),
        Contest(
            "economics",
            "scorecard auction",
            (4005, 4014, 4026),
            "draws the highest bid for a signed scorecard",
        ),
        (23, 39),
    ),
    (
        Contest("sports", "half court shootout", (3016, 3022, 3011)),
        Contest(
            "geography",
            "coastal golf challenge",
            (4010, 4025, 4028),
            "lands closest to the pin in a seaside crosswind",
        ),
        (38, 29),
    ),
    (
        Contest("culture", "festival singalong vote", (1002, 1003, 1004)),
        Contest(
            "tech",
            "shot sensor trial",
            (3022, 3005, 3012),
            "is the first shooter a sensor identifies by wrist angle",
        ),
        (40, 27),
    ),
    (
        Contest("culture", "prize for best improvised line", (1037, 1038, 1028)),
        Contest(
            "economics",
            "golf museum race",
            (4027, 4022, 4002),
            "has the first museum exhibit to cover its costs",
        ),
        (36, 41),
    ),
    (
        Contest("culture", "best tunnel outfit poll", (3021, 3007, 3013)),
        Contest(
            "geography",
            "ice golf challenge",
            (4001, 4020, 4015),
            "sinks the longest putt on a frozen lake",
        ),
        (24, 35),
    ),
    (
        Contest(
            "tech",
            "laser tracking trial",
            (4007, 4017, 4011),
            "has the first tee shot a laser tracks through fog",
        ),
        Contest(
            "economics",
            "tennis collectors fair",
            (6010, 6004, 6006),
            "has the most valuable rookie card at the fair",
        ),
        (47, 30),
    ),
    (
        Contest(
            "tech",
            "serve recognition trial",
            (6005, 6007, 6011),
            "is the first player a camera identifies by ball toss alone",
        ),
        Contest(
            "geography",
            "provincial fan poll",
            (3012, 3021, 3017),
            "wins the fan vote in the most Canadian provinces",
        ),
        (41, 33),
    ),
    (
        Contest(
            "economics",
            "tennis screening series",
            (6009, 6001, 6012),
            "has the match replay with the largest box office haul",
        ),
        Contest(
            "geography",
            "outdoor table tennis test",
            (7004, 7001, 7007),
            "keeps a rally going longest in a sea breeze",
        ),
        (31, 40),
    ),
    (
        Contest("sports", "fastest backhand challenge", (6007, 6008, 6002)),
        Contest("culture", "slow motion replay award", (7005, 7008, 7006)),
        (37, 25),
    ),
    (
        Contest(
            "culture",
            "walkout music prize",
            (6008, 6003, 6005),
            "gets the loudest cheer for a walkout song",
        ),
        Contest(
            "tech",
            "robot return test",
            (7003, 7002, 7004),
            "serves the first ball a robot returns over the net",
        ),
        (32, 46),
    ),
    (
        Contest(
            "tech",
            "live caption debut",
            (6004, 6010, 6009),
            "has the first courtside interview captioned live on smart glasses",
        ),
        Contest(
            "economics",
            "table tennis archive sale",
            (7008, 7005, 7001),
            "draws the most paid streams for a past final",
        ),
        (34, 28),
    ),
    (
        Contest(
            "economics",
            "serve clinic bookings",
            (6002, 6008, 6005),
            "fills a charity tennis clinic first",
        ),
        Contest(
            "geography",
            "table tennis road trip",
            (7007, 7004, 7002),
            "wins matches in the most time zones",
        ),
        (22, 42),
    ),
    (
        Contest(
            "geography",
            "grass court weather lottery",
            (6006, 6004, 6001),
            "has the fewest rain delays on a grass court tour",
        ),
        Contest("sports", "table tennis trick serve trophy", (7002, 7003, 7006)),
        (44, 34),
    ),
)


def duels(catalog: dict) -> list[dict]:
    """Use the January proposer's evidence and gap checks in a separate ID range."""
    entities = {e["seed_id"]: e for e in catalog.values()}
    return [
        dict(
            _duel(5000 + i, (left, right), quotes, entities, catalog),
            competitions=(left.title, right.title),
        )
        for i, (left, right, quotes) in enumerate(_MATCHUPS)
    ]
