"""A patched licence function must never outlive the test that patched it (#15423).

What happened on master ``b9a4cdfeab``: a fixture patched
``grouping_licence_registry.load_grouping_licences`` for one test. In that worker
``app.utils.grouping_licences`` had not been imported yet; it was imported during
the test, and its ``from app.utils.grouping_licence_registry import ...`` bound the
patched function into ``grouping_licences`` for good. ``monkeypatch`` restored the
registry and nothing else. Seven unrelated tests then failed in the same shard with
a ``TypeError`` that named none of this.

Two guards for the class:

* a test file that patches one of the re-exported functions on the registry must
  import ``app.utils.grouping_licences`` at module level, so the names are bound
  before any patch can exist;
* the re-exported names must be the registry's own functions whenever this file
  runs, so a leak fails here, by name, instead of somewhere else by accident.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.utils import grouping_licence_registry, grouping_licences

TESTS_DIR = Path(__file__).resolve().parent

# The names ``grouping_licences`` takes from the registry with ``from ... import``.
REEXPORTED = (
    "default_grouping_licences_registry",
    "get_kind_licence_status",
    "is_kind_licensed_for_promotion",
    "load_grouping_licences",
    "save_grouping_licences",
    "suspend_grouping_kind",
)

# A patch of the registry, with the name it replaces: either
# ``setattr(grouping_licence_registry, "name", ...)`` or
# ``setattr("app.utils.grouping_licence_registry.name", ...)``.
_PATCHES_REGISTRY = re.compile(
    r"setattr\(\s*(?:grouping_licence_registry\s*,\s*[\"\'](\w+)[\"\']"
    r"|[\"\']app\.utils\.grouping_licence_registry\.(\w+)[\"\'])"
)
_BINDS_NAMES_FIRST = re.compile(
    r"^(?:import app\.utils\.grouping_licences\b"
    r"|from app\.utils import [^\n]*\bgrouping_licences\b"
    r"|from app\.utils\.grouping_licences import\b)",
    re.MULTILINE,
)


def test_reexported_licence_functions_are_the_registrys_own() -> None:
    leaked = [
        name
        for name in REEXPORTED
        if getattr(grouping_licences, name)
        is not getattr(grouping_licence_registry, name)
    ]
    assert not leaked, (
        "app.utils.grouping_licences holds a different function than the registry for "
        f"{leaked}: an earlier test patched the registry while grouping_licences was "
        "being imported for the first time, and the patch was bound in for good."
    )


def test_the_reexport_list_is_complete() -> None:
    source = (TESTS_DIR.parent / "app" / "utils" / "grouping_licences.py").read_text(
        encoding="utf-8"
    )
    block = re.search(
        r"from app\.utils\.grouping_licence_registry import \((.*?)\)",
        source,
        re.DOTALL,
    )
    assert (
        block is not None
    ), "grouping_licences no longer imports from the registry in one block"
    names = sorted(
        set(re.findall(r"^\s*([a-z_]+) as \1,?\s*$", block.group(1), re.MULTILINE))
    )
    assert names == sorted(REEXPORTED)


def test_files_that_patch_the_registry_bind_the_reexports_first() -> None:
    offenders = []
    for path in sorted(TESTS_DIR.rglob("test_*.py")):
        if path == Path(__file__).resolve():
            continue
        text = path.read_text(encoding="utf-8")
        patched = {a or b for a, b in _PATCHES_REGISTRY.findall(text)}
        # Only a name that grouping_licences re-exports can be bound in for good.
        if patched & set(REEXPORTED) and not _BINDS_NAMES_FIRST.search(text):
            offenders.append(str(path.relative_to(TESTS_DIR)))
    assert not offenders, (
        "These test files patch a function that app.utils.grouping_licences re-exports "
        "from the registry, without importing app.utils.grouping_licences at module "
        "level first, so their patch can be bound into grouping_licences for the rest "
        f"of the worker: {offenders}"
    )
