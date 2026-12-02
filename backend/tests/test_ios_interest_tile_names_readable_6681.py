"""#6681 + Decision 530: A (#14221) — a Settings → Your Interests card shows every name cleanly.

Under #6681, three of 22 tiles ("College Football", "College Basketball",
"Entertainment") truncated in the legacy 1-row layout `[emoji | name] Spacer() [capsules]`.
Under Decision 530: A (#14221), the four choices are spelled out ("Love it",
"Big moments", "If wild", "Nah"), so `PreferencesView.affinityCard` gives
`[emoji | name]` its own top row (`AffinityRowMetrics.nameRowBudget`) above a
`ViewThatFits` block holding the four spelled-out capsules (`AffinityRowMetrics.cardContentWidth`).

WHY A BACKEND GUARD EXISTS FOR AN iOS LAYOUT
--------------------------------------------
1. **CI compiles no Swift (#4302).** This guard runs in CI on every push.
2. **The Swift test measures `AffinityRowMetrics` constants, not the view.**
   Re-inlining literals or dropping `.lineLimit(nil)` / `.fixedSize(horizontal: false, vertical: true)`
   from `Text(item.name)` would leave `SettingsInterestTileNamesAreReadable6681Tests`
   passing while truncating names on screen.
"""

from __future__ import annotations

import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]
VIEW = REPO / "ios/Bain Luck/Bain Luck/Views/PreferencesView.swift"

# Even on the narrowest 320pt iPhone, top-row name budget must exceed the ~135pt
# needed by "College Basketball" unscaled at default subheadline size.
MIN_TOP_ROW_NAME_BUDGET_AT_320 = 200.0


def _source() -> str:
    """Return `PreferencesView.swift` with comments stripped."""
    text = VIEW.read_text(encoding="utf-8")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("//")
    )


def _name_render_block(src: str) -> str:
    """Return the `Text(item.name)` render plus its full multi-line modifier chain.

    Tracks parenthesis depth linearly so multi-line modifiers such as
    `.font(\\n ...\\n)` are included without backtracking regexes (CodeQL ReDoS safe).
    """
    lines = src.splitlines()
    for index, line in enumerate(lines):
        if "Text(item.name)" not in line:
            continue
        block = [line]
        paren_depth = line.count("(") - line.count(")")
        for following in lines[index + 1 :]:
            stripped = following.strip()
            if paren_depth <= 0 and not stripped.startswith("."):
                break
            block.append(following)
            paren_depth += following.count("(") - following.count(")")
        return "\n".join(block)
    return ""


def _affinity_card_block(src: str) -> str:
    """Return the body of `affinityCard(item:)` up to the next `private func`."""
    lines = src.splitlines()
    start = None
    for index, line in enumerate(lines):
        if "private func affinityCard(" in line:
            start = index
            break
    if start is None:
        return ""
    out = [lines[start]]
    for following in lines[start + 1 :]:
        if following.lstrip().startswith("private func "):
            break
        out.append(following)
    return "\n".join(out)


def _metric_value(src: str, name: str) -> float:
    match = re.search(
        rf"static let {re.escape(name)}:\s*CGFloat\s*=\s*([0-9]+(?:\.[0-9]+)?)",
        src,
    )
    assert match, f"AffinityRowMetrics.{name} is gone or renamed"
    return float(match.group(1))


def test_the_tile_name_render_carries_unwrapped_layout_and_vertical_expansion():
    """The tile name lives on its own unwrapped top row above the capsules (#14221)."""
    src = _source()
    block = _name_render_block(src)
    assert block, "The `Text(item.name)` render is gone or renamed"

    assert ".lineLimit(nil)" in block, (
        "The Settings → Your Interests tile name lost `.lineLimit(nil)` (#14221); "
        "long names must never truncate on the top row."
    )
    assert ".fixedSize(horizontal: false, vertical: true)" in block, (
        "The name render lost `.fixedSize(horizontal: false, vertical: true)`, "
        "which lets multi-line / AX tile names expand vertically without clipping."
    )

    card = _affinity_card_block(src)
    assert card, "The `affinityCard(item:)` view builder is gone or renamed"
    name_pos = card.find("Text(item.name)")
    fits_pos = card.find("ViewThatFits(in: .horizontal)")
    assert 0 <= name_pos < fits_pos, (
        "affinityCard must render `[emoji | name]` on its own row above "
        "`ViewThatFits(in: .horizontal)` so spelled-out capsules never squeeze the name."
    )


def test_the_shipped_metrics_keep_the_top_row_wide_enough_for_every_name():
    """`AffinityRowMetrics` must keep the full top-row budget available at 320pt+."""
    src = _source()
    assert "static func nameRowBudget(" in src, (
        "AffinityRowMetrics.nameRowBudget is gone or renamed"
    )
    assert "static func cardContentWidth(" in src, (
        "AffinityRowMetrics.cardContentWidth is gone or renamed"
    )

    grid_pad = _metric_value(src, "gridHorizontalPadding")
    card_pad = _metric_value(src, "cardHorizontalPadding")
    emoji_w = _metric_value(src, "emojiWidth")
    emoji_gap = _metric_value(src, "emojiNameSpacing")

    name_budget_320 = 320.0 - 2 * grid_pad - 2 * card_pad - emoji_w - emoji_gap
    assert name_budget_320 >= MIN_TOP_ROW_NAME_BUDGET_AT_320, (
        f"2-row name budget at 320pt shrank to {name_budget_320:.1f}pt "
        f"(< {MIN_TOP_ROW_NAME_BUDGET_AT_320:.1f}pt)."
    )


def test_the_row_geometry_is_read_from_the_shared_metrics_not_reinlined():
    """The Swift test models `affinityCard` using `AffinityRowMetrics`.

    Re-inlining any constant lets the Swift geometry test stay green against
    numbers the view no longer uses.
    """
    src = _source()

    required_sites = {
        "emoji/name spacing": "spacing: AffinityRowMetrics.emojiNameSpacing",
        "emoji width": "AffinityRowMetrics.emojiWidth",
        "capsule spacing": "HStack(spacing: AffinityRowMetrics.capsuleSpacing)",
        "capsule font size": "size: AffinityRowMetrics.capsuleFontSize",
        "capsule padding": ".padding(.horizontal, AffinityRowMetrics.capsuleHorizontalPadding)",
        "card padding": ".padding(.horizontal, AffinityRowMetrics.cardHorizontalPadding)",
    }

    missing = [name for name, snippet in required_sites.items() if snippet not in src]
    assert not missing, (
        "These affinity-card geometry sites no longer read AffinityRowMetrics: "
        f"{missing}. The Swift width model shares those constants with the view "
        "on purpose — re-inlining a literal makes the model describe a card that "
        "no longer exists, and it will keep passing."
    )
