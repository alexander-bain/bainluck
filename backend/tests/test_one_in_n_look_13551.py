"""#13551: the long-chance sets carry the "1 in N" look, and only looks on the list load."""

from __future__ import annotations

import pytest

from app.utils.container_machinery import (
    build_container_machinery_producer,
    discover_machinery_candidate_paths,
    load_machinery_definition,
)
from app.utils.roundup_containers import (
    CLOSED_GROUPING_LOOKS,
    validate_roundup_definition,
)

LONG_CHANCE_SETS = (
    "machinery-long-shots",
    "machinery-elon-musk-side-quests",
    "machinery-the-big-one-and-cosmic-risks",
    "machinery-tech-shocks-and-ai-bankruptcies",
)


@pytest.mark.parametrize("slug", LONG_CHANCE_SETS)
def test_a_long_chance_set_asks_for_one_in_n(slug: str) -> None:
    paths = {path.stem: path for path in discover_machinery_candidate_paths()}
    definition = load_machinery_definition(paths[slug])
    assert definition["look"] == "one_in_n"
    assert build_container_machinery_producer(definition).look == "one_in_n"


def test_a_look_that_is_not_on_the_list_is_still_refused() -> None:
    paths = {path.stem: path for path in discover_machinery_candidate_paths()}
    definition = load_machinery_definition(paths[LONG_CHANCE_SETS[0]])
    assert CLOSED_GROUPING_LOOKS == {"bars", "map", "faces", "one_in_n"}
    with pytest.raises(ValueError, match="invalid 'look'"):
        validate_roundup_definition({**definition, "look": "one_in_a_million"})
