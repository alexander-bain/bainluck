"""Cards that have finished, kept only as examples for the makers that built them.

The site no longer serves any of these. Their makers still run for other cards, and these
definitions are the worked examples that the makers' tests read.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.utils import awards_category_roundup as _awards
from app.utils import same_deadline_board as _deadline
from app.utils import series_hub as _series
from app.utils import sibling_family as _sibling
from app.utils import yardstick_pair as _yardstick
from app.utils.container_machinery import discover_machinery_candidate_paths
from app.utils.roundup_containers import evaluate_roundup_producer

FINISHED_CARDS_DIR = Path(__file__).resolve().parent / "fixtures" / "finished_cards"


def _path(slug: str) -> Path:
    return FINISHED_CARDS_DIR / f"{slug}.json"


def machinery_paths_with_finished() -> tuple[Path, ...]:
    """Every card file the site builds, and the finished ones beside them."""
    finished = FINISHED_CARDS_DIR.glob("machinery-*.json")
    return tuple(
        sorted((*discover_machinery_candidate_paths(), *finished), key=lambda p: p.stem)
    )


BY_NOVEMBER_30_SLUG = "by-november-30"
BY_NOVEMBER_30_DEFINITION_PATH = _path(BY_NOVEMBER_30_SLUG)
BY_NOVEMBER_30_DEFINITION = _deadline.load_same_deadline_board_definition(
    BY_NOVEMBER_30_DEFINITION_PATH
)
BY_NOVEMBER_30_PRODUCER = _deadline.build_same_deadline_board_producer(
    BY_NOVEMBER_30_DEFINITION
)

BY_DECEMBER_31_SLUG = "by-december-31"
BY_DECEMBER_31_DEFINITION_PATH = _path(BY_DECEMBER_31_SLUG)
BY_DECEMBER_31_DEFINITION = _deadline.load_same_deadline_board_definition(
    BY_DECEMBER_31_DEFINITION_PATH
)
BY_DECEMBER_31_PRODUCER = _deadline.build_same_deadline_board_producer(
    BY_DECEMBER_31_DEFINITION
)

FOR_SCALE_SNOW_IN_DC_SLUG = "for-scale-snow-in-dc"
FOR_SCALE_SNOW_IN_DC_DEFINITION = _yardstick.load_yardstick_pair_definition(
    _path(FOR_SCALE_SNOW_IN_DC_SLUG)
)
FOR_SCALE_SNOW_IN_DC_PRODUCER = _yardstick.build_yardstick_pair_producer(
    FOR_SCALE_SNOW_IN_DC_DEFINITION
)

FOR_SCALE_SNOW_IN_BUFFALO_SLUG = "for-scale-snow-in-buffalo"
FOR_SCALE_SNOW_IN_BUFFALO_DEFINITION = _yardstick.load_yardstick_pair_definition(
    _path(FOR_SCALE_SNOW_IN_BUFFALO_SLUG)
)
FOR_SCALE_SNOW_IN_BUFFALO_PRODUCER = _yardstick.build_yardstick_pair_producer(
    FOR_SCALE_SNOW_IN_BUFFALO_DEFINITION
)

FOR_SCALE_US_RECESSION_2026_SLUG = "for-scale-us-recession-2026"
FOR_SCALE_US_RECESSION_2026_DEFINITION = _yardstick.load_yardstick_pair_definition(
    _path(FOR_SCALE_US_RECESSION_2026_SLUG)
)
FOR_SCALE_US_RECESSION_2026_PRODUCER = _yardstick.build_yardstick_pair_producer(
    FOR_SCALE_US_RECESSION_2026_DEFINITION
)

SNOW_FIRST_FLAKES_2026_SLUG = "snow-first-flakes-2026"
SNOW_FIRST_FLAKES_2026_DEFINITION = _sibling.load_sibling_family_definition(
    _path(SNOW_FIRST_FLAKES_2026_SLUG)
)
SNOW_FIRST_FLAKES_2026_PRODUCER = _sibling.build_sibling_family_producer(
    SNOW_FIRST_FLAKES_2026_DEFINITION
)

WHO_ANNOUNCES_BEFORE_2027_DEFINITION = _sibling.load_sibling_family_definition(
    _path("who-announces-before-2027")
)

GOLDEN_GLOBES_BEST_PICTURE_DEFINITION = _awards.load_awards_category_definition(
    _path("roundup-golden-globes-best-picture")
)

LIGA_RELEGATION_2026_SLUG = "liga-profesional-relegation-2026"
LIGA_RELEGATION_2026_PRODUCER = _sibling.build_sibling_family_producer(
    _sibling.load_sibling_family_definition(_path(LIGA_RELEGATION_2026_SLUG))
)

MLB_2026_ALWC_BOS_NYY_SLUG = "mlb-2026-alwc-bos-nyy"
MLB_2026_ALWC_BOS_NYY_DEFINITION_PATH = _path(MLB_2026_ALWC_BOS_NYY_SLUG)
MLB_2026_ALWC_BOS_NYY_DEFINITION = _series.load_series_hub_definition(
    MLB_2026_ALWC_BOS_NYY_DEFINITION_PATH
)
MLB_2026_ALWC_BOS_NYY_PRODUCER = _series.build_series_hub_producer(
    MLB_2026_ALWC_BOS_NYY_DEFINITION
)


async def snow_first_flakes_2026(db: Any, *, now: Any = None) -> Any:
    return await _sibling.produce_sibling_family(
        db, SNOW_FIRST_FLAKES_2026_DEFINITION, now=now
    )


async def who_announces_before_2027(db: Any, *, now: Any = None) -> Any:
    return await _sibling.produce_sibling_family(
        db, WHO_ANNOUNCES_BEFORE_2027_DEFINITION, now=now
    )


async def golden_globes_best_picture(db: Any, *, now: Any = None) -> Any:
    return await _awards.produce_awards_category_roundup(
        db, GOLDEN_GLOBES_BEST_PICTURE_DEFINITION, now=now
    )


async def mlb_2026_alwc_bos_nyy(db: Any, *, now: Any = None) -> Any:
    return await _series.produce_series_hub(
        MLB_2026_ALWC_BOS_NYY_DEFINITION, db, now=now
    )


async def for_scale_snow_in_buffalo(db: Any) -> Any:
    return await evaluate_roundup_producer(FOR_SCALE_SNOW_IN_BUFFALO_PRODUCER, db)


async def for_scale_us_recession_2026(db: Any) -> Any:
    return await evaluate_roundup_producer(FOR_SCALE_US_RECESSION_2026_PRODUCER, db)
