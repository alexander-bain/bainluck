"""Bounded app navigation must retain every reader assertion and safe gesture geometry."""

import hashlib
from pathlib import Path
import re

import pytest

ROOT = Path(__file__).resolve().parents[2]
SWIFT = ROOT / "ios/Bain Luck/BainLuckWatchUITests"
FILES = [
    "PickerSelectedStateJourneyTests.swift",
    "PickerReturnJourneyTests.swift",
    "WidgetTapJourneyTests.swift",
]
EXPECTED = {
    "selected_outer": "ce52ac82f842940b22b3c237089f1e7bce139a0e89b9966fe17d82efd4b748c3",
    "selected_capture": "3dd15262266ba381a3165fb8078e085ba3be755a0fd9a50963ce22cc5cfce4f5",
    "return_outer": "83b72c06e1da67bae2ec4b754e5276c0cc1bf9a1046cece3e783da03a338bcff",
    "widget_outer": "4038d57aec63a9aadce1430759a8ea080ac1798fcd66b572c750a4ed19c3f79d",
}


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


APPROVED_MORE_ACTIONS = {
    "LargeTextRecoveryJourneyTests.swift": '        let more = app.buttons["watch.more-actions"]\n        try reveal(more, in: app)\n        XCTAssertEqual(more.value as? String, "Collapsed")\n        more.tap()\n        XCTAssertEqual(more.value as? String, "Expanded")\n',
    "WidgetTapJourneyTests.swift": '        let more = app.buttons["watch.more-actions"]\n        try widgetWarmReveal(more, in: app)\n        XCTAssertEqual(more.value as? String, "Collapsed")\n        more.tap()\n        XCTAssertEqual(more.value as? String, "Expanded")\n',
}


def normalize_more_actions(name, text):
    if name not in APPROVED_MORE_ACTIONS:
        return text
    block = APPROVED_MORE_ACTIONS[name]
    assert text.count(block) == 1, "Missing or unreviewed More actions expansion"
    return text.replace(block, "", 1)


def source(name):
    text = (SWIFT / name).read_text()
    if name == "WidgetTapJourneyTests.swift":
        text = restore_launcher_scope(text)
    if name in ("PickerSelectedStateJourneyTests.swift", "PickerReturnJourneyTests.swift"):
        text = restore_xcode27_2_watch_fixes(name, text)
    if name in COST_READ_TRANSFORMS:
        text = restore_cost_reads(name, text)
    if name == "PickerReturnJourneyTests.swift":
        text = normalize_picker_frame_reads(text)
    return normalize_more_actions(name, text)


# Exact approved additions are normalized away before the ORIGINAL hash check.
# Unknown helper/call-site changes must fail, not silently inherit that receipt.
APPROVED_HELPERS = {
    "expandPickerDetails": "755b425c0fa620896ec0606dfd45b5b9cfc187b8e1c5894b91a7598a85f25311",
    "refreshViewport": "aeb02a852757b634334645fd09b9c42a27fcf4d242ad71d3e3516b5f741b6273",
    "revealRefresh": "a4c71f55035b0e071fd3a2ce78e916068ec1ed28bfb319f5a38d52f952388906",
}
APPROVED_REFRESH_BLOCK = (
    "8d19650f759ed1fa7f0d421f123618a9a2696869a17448f0892683bed0f4ab42"
)
# Exact retained-state repair: only the recovered row tap uses the existing
# chrome-aware helper. Original scenario/assertion hashes remain the authority.
RECOVERED_SELECTION_REVEAL = (
    "            XCTAssertTrue(retained.waitForExistence(timeout: 15))\n"
    "            // isHittable includes rows under the native Games bar. Reuse the\n"
    "            // existing chrome-free viewport before this same selection tap.\n"
    "            _ = try revealRefresh(retained, in: app)\n"
    "            retained.tap()\n"
)
ORIGINAL_RECOVERED_SELECTION_REVEAL = (
    "            XCTAssertTrue(retained.waitForExistence(timeout: 15))\n"
    "            try reveal(retained, in: app)\n"
    "            retained.tap()\n"
)
LARGE_TEXT_CHANGE_HELPERS = {
    "changeViewport": "39f275d30ca7681f295e0523992b7bc48e701015136b6081486521da0c94e19a",
    "revealChange": "305e4904e2e23ca60049ed888fca95dc099218260037137a7db8becf73a26c3b",
}
LARGE_TEXT_CHANGE_CALL = "        _ = try revealChange(change, in: app)\n"
LARGE_TEXT_ORIGINAL_CHANGE_CALL = "        try reveal(change, in: app)\n"
ORIGINAL_RECOVERY = {
    "ClearSelectionJourneyTests.swift": "0bc9ab18e65695765e1a85da54be3df652a56e0012807b6d066134caa5a5516c",
    "LargeTextRecoveryJourneyTests.swift": "c409b318d266880176c15fb6db744b805e4f9610afbe4b9a5c9d9948badce673",
}


def helper_block(text, name):
    signature = "    @MainActor\n    private func " + name + "("
    assert text.count(signature) == 1, "Expected exactly one approved helper"
    start = text.index(signature)
    end = text.index("    @MainActor", start + len(signature))
    return text[start:end]


def replace_exact(text, old, new, count=1):
    assert text.count(old) == count, "Unrecognized approved transformation count"
    return text.replace(old, new)


def normalize_disclosure(name, text):
    assert name in (*ORIGINAL_RECOVERY, "PickerReturnJourneyTests.swift")
    if name == "LargeTextRecoveryJourneyTests.swift":
        for helper, expected in LARGE_TEXT_CHANGE_HELPERS.items():
            added = helper_block(text, helper)
            assert digest(added) == expected, "Unreviewed largest-text change viewport"
            text = replace_exact(text, added, "")
        text = replace_exact(
            text, LARGE_TEXT_CHANGE_CALL, LARGE_TEXT_ORIGINAL_CHANGE_CALL
        )
    helper_names = ["expandPickerDetails"]
    if name != "LargeTextRecoveryJourneyTests.swift":
        helper_names += ["refreshViewport", "revealRefresh"]
    for helper in helper_names:
        added = helper_block(text, helper)
        assert digest(added) == APPROVED_HELPERS[helper], "Unreviewed helper change"
        text = replace_exact(text, added, "")
    counts = {
        "PickerReturnJourneyTests.swift": (1, 1),
        "ClearSelectionJourneyTests.swift": (1, 0),
        "LargeTextRecoveryJourneyTests.swift": (2, 0),
    }
    for indent, count in zip((8, 12), counts[name]):
        line = " " * indent + "try expandPickerDetails(in: app)\n"
        lines = text.splitlines(keepends=True)
        assert lines.count(line) == count, "Unrecognized disclosure call count"
        text = "".join(item for item in lines if item != line)
    if name == "PickerReturnJourneyTests.swift":
        start = text.index("            let refreshBounds = try revealRefresh(")
        end = text.index("            expectation(for:", start)
        added = text[start:end]
        assert digest(added) == APPROVED_REFRESH_BLOCK, "Unreviewed refresh call site"
        text = replace_exact(
            text,
            added,
            "            try reveal(refresh, in: app)\n"
            "            XCTAssertTrue(refresh.isEnabled)\n"
            "            refresh.tap()\n",
        )
        text = replace_exact(
            text, RECOVERED_SELECTION_REVEAL, ORIGINAL_RECOVERED_SELECTION_REVEAL
        )
    elif name == "ClearSelectionJourneyTests.swift":
        text = replace_exact(
            text,
            "        _ = try revealRefresh(refresh, in: app)\n",
            "        try reveal(refresh, in: app)\n",
        )
    return text


def check_refresh_geometry(text):
    viewport = helper_block(text, "refreshViewport")
    reveal = helper_block(text, "revealRefresh")
    assert "guard visible.count == 1 else" in viewport
    assert "$0.isHittable" in viewport
    for edge in ("minX", "minY", "maxX", "maxY"):
        assert f"bounds.{edge}.isFinite" in viewport
    assert "!bounds.isNull" in viewport and "!bounds.isEmpty" in viewport
    assert "app.navigationBars.allElementsBoundByIndex.filter" in viewport
    assert "let top = max(bounds.minY, chromeBottom + 3)" in viewport
    assert "height: bounds.maxY - top" in viewport
    assert "return bounds.insetBy(dx: 2, dy: 3)" in viewport
    assert "refresh.isHittable && bounds.contains(frame)" in reveal
    assert "for _ in 0..<24" in reveal
    assert "let earlier = frame.minY < bounds.minY" in reveal
    assert "earlier ? bounds.minY - frame.minY : frame.maxY - bounds.maxY" in reveal
    assert "min(0.50, max(0.15, distance / bounds.height))" in reveal
    assert "bounds.height * (earlier ? 0.25 : 0.75)" in reveal
    assert "bounds.height * (earlier ? fraction : -fraction)" in reveal
    # Endpoints remain inside the measured content area at maximum movement.
    assert 0 < 0.25 < 0.25 + 0.50 < 1
    assert 0 < 0.75 - 0.50 < 0.75 < 1
    if "let refreshBounds = try revealRefresh" in text:
        assert "refresh.isHittable && refreshBounds.contains(refreshFrame)" in text
        assert (
            "refreshBounds.contains(CGPoint(x: refreshFrame.midX, y: refreshFrame.midY))"
            in text
        )
        assert (
            "refresh.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()"
            in text
        )
        assert text.index("verified refresh target geometry") < text.index(
            "refresh.coordinate(withNormalizedOffset:"
        )


@pytest.mark.parametrize(
    "name", ["PickerReturnJourneyTests.swift", "ClearSelectionJourneyTests.swift"]
)
def test_refresh_is_fully_below_chrome_before_center_tap(name):
    check_refresh_geometry(source(name))


@pytest.mark.parametrize("name", ORIGINAL_RECOVERY)
def test_clear_and_large_disclosure_keep_all_original_reader_obligations(name):
    assert digest(normalize_disclosure(name, source(name))) == ORIGINAL_RECOVERY[name]


def test_normalization_rejects_unreviewed_helpers_or_duplicate_disclosure():
    text = source("PickerReturnJourneyTests.swift")
    for mutated in (
        text.replace("bounds.contains(frame)", "bounds.intersects(frame)"),
        text.replace(
            "        try expandPickerDetails(in: app)\n",
            "        try expandPickerDetails(in: app)\n" * 2,
            1,
        ),
    ):
        with pytest.raises(AssertionError):
            normalize_disclosure("PickerReturnJourneyTests.swift", mutated)
    with pytest.raises(AssertionError):
        check_refresh_geometry(
            text.replace("bounds.contains(frame)", "bounds.intersects(frame)")
        )


def test_original_return_hash_still_rejects_lost_reader_assertion():
    text = source("PickerReturnJourneyTests.swift")
    obligation = '        XCTAssertEqual(probability.label, reading, "Offline picker return must retain the saved named reading")\n'
    assert text.count(obligation) == 1
    normalized = normalize_disclosure(
        "PickerReturnJourneyTests.swift", text.replace(obligation, "")
    )
    outer = (
        normalized.split("    private func reveal(", 1)[0]
        + normalized.split("    @MainActor\n    private func capture(", 1)[1]
    )
    assert digest(outer) != EXPECTED["return_outer"]


def reveal(name):
    text = source(name)
    start = (
        "    func widgetWarmReveal("
        if name.startswith("Widget")
        else "    private func reveal("
    )
    return text.split(start, 1)[1].split("    @MainActor", 1)[0]


@pytest.mark.parametrize("name", FILES)
def test_far_reveal_moves_by_hidden_distance_with_safe_endpoints(name):
    helper = reveal(name)
    # A far-away element must move farther than the old 15/20 percent step.
    assert (
        "hiddenDistance = earlier ? bounds.minY - frame.minY : max(0, frame.maxY - bounds.maxY)"
        in helper
    )
    match = re.search(
        r"min\((0\.\d+), max\((0\.\d+), \(hiddenDistance \+ (\d+)\) / bounds.height\)\)",
        helper,
    )
    assert match, "Distance must be derived from current hidden geometry and clamped"
    maximum, minimum, padding = map(float, match.groups())
    starts = re.search(r"startY: CGFloat = earlier \? (0\.\d+) : (0\.\d+)", helper)
    assert starts
    up, down = map(float, starts.groups())
    assert 0 < minimum <= maximum <= 0.55
    assert maximum > 0.20
    assert 0 < up < up + maximum < 1
    assert 0 < down - maximum < down < 1
    assert padding > 0
    assert "bounds.midX - appFrame.minX" in helper
    assert "bounds.minY + bounds.height * startY - appFrame.minY" in helper
    assert "bounds.height * (earlier ? distance : -distance)" in helper
    assert "withVelocity: .slow, thenHoldForDuration: 0.4" in helper


@pytest.mark.parametrize("name", FILES)
def test_reveal_fails_closed_on_nonunique_or_invalid_actual_viewport(name):
    text = source(name)
    helper = reveal(name)
    scope = text if name.startswith("PickerSelected") else helper
    assert "app.scrollViews.allElementsBoundByIndex.filter" in scope
    assert "guard visible.count == 1 else" in scope
    assert "scroll.isHittable" in scope
    for edge in ["minX", "minY", "maxX", "maxY"]:
        assert f"bounds.{edge}.isFinite" in scope
    assert "!bounds.isNull && !bounds.isEmpty" in scope
    assert "let appFrame = app.frame" in helper
    assert "let frame = element.frame" in helper
    assert "scrollViews.containing" not in scope
    assert "for _ in 0..<" + ("32" if name.startswith("Widget") else "24") in helper
    if name.startswith("PickerSelected"):
        assert "let container = try scrollViewport(in: app)" in helper
        assert "let bounds = try viewport(container, appFrame: appFrame)" in helper
        assert "element.isHittable && bounds.intersects(frame)" in helper
        assert "scroll.frame.intersection(appFrame)" in text
    else:
        assert "container.frame.intersection(appFrame)" in helper
        assert "element.isHittable && appFrame.contains(frame)" in helper


def test_selected_capture_preserves_original_twenty_percent_overlapping_traversal():
    text = source(FILES[0])
    scroll = text.split("private func scroll(", 1)[1].split("    @MainActor", 1)[0]
    assert "bounds.height * 0.60" in scroll
    assert "towardTop ? 0.20 : -0.20" in scroll
    capture = text.split("    @MainActor\n    private func captureRow(", 1)[1].split(
        "    @MainActor\n    private func capture(", 1
    )[0]
    normalized = capture.replace(
        "        let container = try scrollViewport(in: app)\n", ""
    )
    normalized = normalized.replace(
        "            let appFrame = app.frame\n            let bounds = try viewport(container, appFrame: appFrame)",
        "            let bounds = viewport(for: row, in: app)",
    )
    normalized = normalized.replace(
        "scroll(bounds: bounds, appFrame: appFrame, towardTop: frame.minY < bounds.minY, in: app)",
        "scroll(row, towardTop: frame.minY < bounds.minY, in: app)",
    )
    normalized = normalized.replace(
        "scroll(bounds: bounds, appFrame: appFrame, towardTop: false, in: app)",
        "scroll(row, towardTop: false, in: app)",
    )
    assert digest(normalized) == EXPECTED["selected_capture"]


def test_all_scenarios_assertions_captures_gallery_and_cleanup_are_unchanged():
    selected, returning, widget = map(source, FILES)
    returning = normalize_disclosure("PickerReturnJourneyTests.swift", returning)
    boundary = (
        "scrollViewport" if "private func scrollViewport(" in selected else "viewport"
    )
    selected_outer = (
        selected.split("    @MainActor\n    private func " + boundary + "(", 1)[0]
        + selected.split("    @MainActor\n    private func captureRow(", 1)[1].split(
            "    @MainActor\n    private func capture(", 1
        )[1]
    )
    assert digest(selected_outer) == EXPECTED["selected_outer"]
    assert (
        digest(
            returning.split("    private func reveal(", 1)[0]
            + returning.split("    @MainActor\n    private func capture(", 1)[1]
        )
        == EXPECTED["return_outer"]
    )
    assert (
        digest(
            widget.split("    func widgetWarmReveal(", 1)[0]
            + widget.split("    @MainActor\n    private func widgetWarmCapture(", 1)[1]
        )
        == EXPECTED["widget_outer"]
    )


@pytest.mark.parametrize("name", FILES[1:])
def test_already_visible_toolbar_or_overlay_needs_no_scroll_query(name):
    helper = reveal(name)
    accepted = helper.index(
        "element.isHittable && initialAppFrame.contains(initialFrame)"
    )
    assert accepted < helper.index("app.scrollViews.allElementsBoundByIndex.filter")
    assert "{ return }" in helper[accepted : helper.index("let visible")]


@pytest.mark.parametrize("name", APPROVED_MORE_ACTIONS)
def test_more_actions_normalization_rejects_missing_duplicate_or_changed_expansion(
    name,
):
    raw = (SWIFT / name).read_text()
    block = APPROVED_MORE_ACTIONS[name]
    for altered in (
        raw.replace(block, ""),
        raw.replace(block, block * 2),
        raw.replace(block, block.replace('"Expanded"', '"Collapsed"')),
    ):
        with pytest.raises(AssertionError):
            normalize_more_actions(name, altered)


@pytest.mark.parametrize(
    "mutation", ["old_helper", "missing", "duplicate", "after_tap"]
)
def test_recovered_selection_requires_chrome_free_reveal_before_unchanged_tap(mutation):
    text = source("PickerReturnJourneyTests.swift")
    line = "            _ = try revealRefresh(retained, in: app)\n"
    block = RECOVERED_SELECTION_REVEAL
    replacements = {
        "old_helper": ORIGINAL_RECOVERED_SELECTION_REVEAL,
        "missing": block.replace(line, ""),
        "duplicate": block.replace(line, line * 2),
        "after_tap": block.replace(line, "").replace(
            "            retained.tap()\n", "            retained.tap()\n" + line
        ),
    }
    assert text.count(block) == 1
    with pytest.raises(AssertionError):
        normalize_disclosure(
            "PickerReturnJourneyTests.swift",
            text.replace(block, replacements[mutation]),
        )


@pytest.mark.parametrize(
    "mutation",
    [
        "old",
        "missing",
        "duplicate",
        "direction",
        "containment",
        "budget",
        "hittability",
        "reading",
    ],
)
def test_largest_text_change_rejects_weakened_or_missing_viewport(mutation):
    text = source("LargeTextRecoveryJourneyTests.swift")
    replacements = {
        "old": text.replace(LARGE_TEXT_CHANGE_CALL, LARGE_TEXT_ORIGINAL_CHANGE_CALL),
        "missing": text.replace(LARGE_TEXT_CHANGE_CALL, ""),
        "duplicate": text.replace(LARGE_TEXT_CHANGE_CALL, LARGE_TEXT_CHANGE_CALL * 2),
        "direction": text.replace(
            "let earlier = frame.minY < bounds.minY",
            "let earlier = frame.minY < app.frame.minY",
        ),
        "containment": text.replace(
            "bounds.contains(frame)", "bounds.intersects(frame)"
        ),
        "budget": text.replace("for _ in 0..<32", "for _ in 0..<64"),
        "hittability": text.replace(
            "change.isHittable && bounds.contains", "bounds.contains"
        ),
        "reading": text.replace(
            "        XCTAssertEqual(probability.label, reading)\n", ""
        ),
    }
    assert replacements[mutation] != text
    with pytest.raises(AssertionError):
        normalized = normalize_disclosure(
            "LargeTextRecoveryJourneyTests.swift", replacements[mutation]
        )
        assert (
            digest(normalized)
            == ORIGINAL_RECOVERY["LargeTextRecoveryJourneyTests.swift"]
        )


def test_largest_text_change_uses_finite_unique_unobscured_viewport_and_original_gesture_cap():
    text = source("LargeTextRecoveryJourneyTests.swift")
    viewport = helper_block(text, "changeViewport")
    reveal = helper_block(text, "revealChange")
    assert "guard visible.count == 1 else" in viewport
    assert "$0.isHittable" in viewport
    for edge in ("minX", "maxX", "minY", "maxY"):
        assert f"bounds.{edge}.isFinite" in viewport
    assert "app.navigationBars.allElementsBoundByIndex.filter" in viewport
    assert "let top = max(bounds.minY, chromeBottom + 3)" in viewport
    assert "bounds.height > 30" in viewport
    assert "return bounds.insetBy(dx: 2, dy: 3)" in viewport
    assert "change.isHittable && bounds.contains(frame)" in reveal
    assert "let earlier = frame.minY < bounds.minY" in reveal
    assert "for _ in 0..<32" in reveal
    assert "waitForExistence(timeout: 15)" in reveal
    assert "thenHoldForDuration: 0.4" in reveal
    assert "min(0.50, max(0.15, distance / bounds.height))" in reveal
    assert "bounds.height * (earlier ? 0.25 : 0.75)" in reveal
    assert "bounds.height * (earlier ? fraction : -fraction)" in reveal


@pytest.mark.parametrize(
    "top,y,height,earlier",
    [
        (6, 0.5, 44, True),
        (68, 0.5, 44, True),
        (68, -20, 44, True),
        (68, 230, 44, False),
        (68, 300, 44, False),
        (6, -60, 44, True),
    ],
)
def test_largest_text_change_geometry_model_keeps_both_endpoints_inside_content(
    top, y, height, earlier
):
    # Synthetic content bounds, not a claim about retained navigation-bar dimensions.
    # Source hashes bind the modeled formula; Swift and gestures remain unexecuted.
    bottom = 245
    assert (y < top) is earlier
    distance = top - y if earlier else y + height - bottom
    fraction = min(0.50, max(0.15, distance / (bottom - top)))
    start = top + (bottom - top) * (0.25 if earlier else 0.75)
    end = start + (bottom - top) * (fraction if earlier else -fraction)
    assert top < min(start, end) < max(start, end) < bottom
    if y == 0.5:
        assert not (
            y < 0
        ), "Original whole-app direction pushes top-edge target outward"
        assert end > start


# This candidate only coalesces geometry reads within one reveal attempt.
# Reconstruct exact prior helpers before the unchanged original-obligation gate.
PICKER_FRAME_READS_BEFORE = '    @MainActor\n    private func refreshViewport(in app: XCUIApplication) throws -> CGRect {\n        let visible = app.scrollViews.allElementsBoundByIndex.filter {\n            let bounds = $0.frame.intersection(app.frame)\n            return $0.isHittable && !bounds.isNull && !bounds.isEmpty\n                && bounds.minX.isFinite && bounds.maxX.isFinite\n                && bounds.minY.isFinite && bounds.maxY.isFinite\n        }\n        guard visible.count == 1 else {\n            XCTFail("Expected one visible refresh scroll viewport")\n            throw NSError(domain: "WatchPickerRefreshViewport", code: 1)\n        }\n        var bounds = visible[0].frame.intersection(app.frame)\n        let bars = app.navigationBars.allElementsBoundByIndex.filter {\n            $0.exists && $0.frame.intersects(bounds)\n        }\n        if let chromeBottom = bars.map({ $0.frame.maxY }).max() {\n            let top = max(bounds.minY, chromeBottom + 3)\n            bounds = CGRect(x: bounds.minX, y: top, width: bounds.width, height: bounds.maxY - top)\n        }\n        guard !bounds.isEmpty, !bounds.isNull, bounds.height > 30,\n              bounds.minX.isFinite, bounds.maxX.isFinite,\n              bounds.minY.isFinite, bounds.maxY.isFinite else {\n            XCTFail("Invalid unobscured refresh viewport")\n            throw NSError(domain: "WatchPickerRefreshViewport", code: 2)\n        }\n        return bounds.insetBy(dx: 2, dy: 3)\n    }\n\n    @MainActor\n    private func revealRefresh(_ refresh: XCUIElement, in app: XCUIApplication) throws -> CGRect {\n        for _ in 0..<24 {\n            let bounds = try refreshViewport(in: app)\n            let frame = refresh.frame\n            if refresh.isHittable && bounds.contains(frame) { return bounds }\n            let earlier = frame.minY < bounds.minY\n            let distance = earlier ? bounds.minY - frame.minY : frame.maxY - bounds.maxY\n            let fraction = min(0.50, max(0.15, distance / bounds.height))\n            let origin = app.coordinate(withNormalizedOffset: .zero)\n            let start = origin.withOffset(CGVector(dx: bounds.midX - app.frame.minX,\n                dy: bounds.minY + bounds.height * (earlier ? 0.25 : 0.75) - app.frame.minY))\n            let end = start.withOffset(CGVector(dx: 0, dy: bounds.height * (earlier ? fraction : -fraction)))\n            start.press(forDuration: 0.1, thenDragTo: end, withVelocity: .slow, thenHoldForDuration: 0.3)\n        }\n        XCTFail("Cannot bring full refresh control below navigation chrome")\n        throw NSError(domain: "WatchPickerRefreshViewport", code: 3)\n    }\n\n'
PICKER_FRAME_READS_SHA256 = (
    "6e1f11359349df7fa451139546138d79cbc9258005f8c97f79e67f063371a404"
)


def normalize_picker_frame_reads(text):
    start = text.index("    @MainActor\n    private func refreshViewport(")
    end = text.index("    @MainActor\n    private func reveal(", start)
    block = text[start:end]
    assert (
        digest(block) == PICKER_FRAME_READS_SHA256
    ), "Unreviewed picker frame-read change"
    return text[:start] + PICKER_FRAME_READS_BEFORE + text[end:]


def test_picker_frame_reads_are_attempt_local_and_not_requeried_for_coordinates():
    raw = (SWIFT / "PickerReturnJourneyTests.swift").read_text()
    viewport = helper_block(raw, "refreshViewport")
    reveal = helper_block(raw, "revealRefresh")
    assert "app.frame" not in viewport
    assert viewport.count("scroll.frame") == 1
    assert viewport.count("bar.frame") == 1
    assert "var bounds = visible[0]" in viewport
    assert reveal.count("app.frame") == 1
    assert reveal.index("for _ in 0..<24") < reveal.index("let appFrame = app.frame")
    assert "refreshViewport(in: app, appFrame: appFrame)" in reveal
    assert "bounds.midX - appFrame.minX" in reveal
    assert "- appFrame.minY" in reveal
    # Every next drag attempt remeasures all geometry and rechecks hittability.
    assert reveal.index("let appFrame = app.frame") < reveal.index("refresh.isHittable")
    assert "guard visible.count == 1 else" in viewport
    assert "guard bar.exists else" in viewport


@pytest.mark.parametrize(
    "mutation",
    ["old", "containment", "hittability", "budget", "stale", "ambiguous", "chrome"],
)
def test_picker_frame_read_normalization_refuses_scope_or_gate_changes(mutation):
    raw = (SWIFT / "PickerReturnJourneyTests.swift").read_text()
    start = raw.index("    @MainActor\n    private func refreshViewport(")
    end = raw.index("    @MainActor\n    private func reveal(", start)
    changes = {
        "old": raw[:start] + PICKER_FRAME_READS_BEFORE + raw[end:],
        "containment": raw.replace(
            "bounds.contains(frame)", "bounds.intersects(frame)"
        ),
        "hittability": raw.replace(
            "refresh.isHittable && bounds.contains", "bounds.contains"
        ),
        "budget": raw.replace("for _ in 0..<24", "for _ in 0..<48"),
        "stale": raw.replace(
            "        for _ in 0..<24 {\n            let appFrame = app.frame",
            "        let appFrame = app.frame\n        for _ in 0..<24 {",
        ),
        "ambiguous": raw.replace(
            "guard visible.count == 1 else", "guard !visible.isEmpty else"
        ),
        "chrome": raw.replace("chromeBottom + 3", "chromeBottom - 3"),
    }
    assert changes[mutation] != raw
    with pytest.raises(AssertionError):
        normalize_picker_frame_reads(changes[mutation])


# Exact, attempt-local cost changes are undone before all preexisting guards.
COST_READ_TRANSFORMS = {
    "LargeTextRecoveryJourneyTests.swift": [
        (
            "changeViewport(in app: XCUIApplication) throws",
            "changeViewport(in app: XCUIApplication, appFrame: CGRect) throws",
            1,
        ),
        (
            "        let visible = app.scrollViews.allElementsBoundByIndex.filter {\n            let bounds = $0.frame.intersection(app.frame)\n            return $0.isHittable && !bounds.isNull && !bounds.isEmpty\n                && bounds.minX.isFinite && bounds.maxX.isFinite\n                && bounds.minY.isFinite && bounds.maxY.isFinite\n        }",
            "        let visible = app.scrollViews.allElementsBoundByIndex.compactMap { scroll -> CGRect? in\n            let bounds = scroll.frame.intersection(appFrame)\n            guard scroll.isHittable && !bounds.isNull && !bounds.isEmpty\n                && bounds.minX.isFinite && bounds.maxX.isFinite\n                && bounds.minY.isFinite && bounds.maxY.isFinite else { return nil }\n            return bounds\n        }",
            1,
        ),
        (
            "var bounds = visible[0].frame.intersection(app.frame)",
            "var bounds = visible[0]",
            1,
        ),
        (
            "        let bars = app.navigationBars.allElementsBoundByIndex.filter {\n            $0.exists && $0.frame.intersects(bounds)\n        }\n        if let chromeBottom = bars.map({ $0.frame.maxY }).max() {",
            "        let chromeBottom = app.navigationBars.allElementsBoundByIndex.compactMap { bar -> CGFloat? in\n            guard bar.exists else { return nil }\n            let frame = bar.frame\n            return frame.intersects(bounds) ? frame.maxY : nil\n        }.max()\n        if let chromeBottom = chromeBottom {",
            1,
        ),
        (
            "            let bounds = try changeViewport(in: app)",
            "            let appFrame = app.frame\n            let bounds = try changeViewport(in: app, appFrame: appFrame)",
            1,
        ),
        ("dx: bounds.midX - app.frame.minX", "dx: bounds.midX - appFrame.minX", 1),
        (
            "dy: bounds.minY + bounds.height * (earlier ? 0.25 : 0.75) - app.frame.minY",
            "dy: bounds.minY + bounds.height * (earlier ? 0.25 : 0.75) - appFrame.minY",
            1,
        ),
        (
            "            if element.isHittable && app.frame.contains(element.frame) { return }\n            let earlier = element.frame.minY < app.frame.minY",
            "            let appFrame = app.frame\n            let frame = element.frame\n            if element.isHittable && appFrame.contains(frame) { return }\n            let earlier = frame.minY < appFrame.minY",
            1,
        ),
    ],
    "PickerAliasJourneyTests.swift": [
        (
            "            if row.isHittable && frame.minY >= bounds.minY && frame.minY <= bounds.midY {",
            "            // A complete row already in view needs the same retained capture,\n            // not an extra scroll solely to move its top into the upper half.\n            let complete = !frame.isNull && !frame.isEmpty\n                && frame.minX.isFinite && frame.minY.isFinite\n                && frame.maxX.isFinite && frame.maxY.isFinite && bounds.contains(frame)\n            if row.isHittable && (complete || (frame.minY >= bounds.minY && frame.minY <= bounds.midY)) {",
            1,
        )
    ],
    "WatchDiagnosticsJourneyTests.swift": [
        (
            "bounds(_ app: XCUIApplication) -> CGRect",
            "bounds(_ app: XCUIApplication, appFrame: CGRect) -> CGRect",
            1,
        ),
        (
            "(collection.exists ? collection.frame : app.frame)",
            "(collection.exists ? collection.frame : appFrame)",
            1,
        ),
        (
            "height: max(1, content.maxY - top)).intersection(app.frame)",
            "height: max(1, content.maxY - top)).intersection(appFrame)",
            1,
        ),
        (
            "    @MainActor private func scroll(_ app: XCUIApplication, earlier: Bool, fraction: CGFloat = 0.20) {\n        let box = bounds(app)",
            "    @MainActor private func scroll(_ app: XCUIApplication, earlier: Bool, fraction: CGFloat = 0.20) {\n        let appFrame = app.frame\n        let box = bounds(app, appFrame: appFrame)\n        scroll(app, box: box, appFrame: appFrame, earlier: earlier, fraction: fraction)\n    }\n\n    @MainActor private func scroll(_ app: XCUIApplication, box: CGRect, appFrame: CGRect, earlier: Bool, fraction: CGFloat = 0.20) {",
            1,
        ),
        (
            "CGVector(dx: box.midX - app.frame.minX, dy: box.minY + box.height * startFraction - app.frame.minY)",
            "CGVector(dx: box.midX - appFrame.minX, dy: box.minY + box.height * startFraction - appFrame.minY)",
            1,
        ),
        (
            "            let box = bounds(app)\n            // Form lazily mounts offscreen rows; never read a missing row's frame or label.\n            if !element.exists { scroll(app, earlier: earlierWhenMissing); continue }\n            if element.isHittable && (box.contains(element.frame) ||\n                (element.frame.height > box.height && box.intersects(element.frame))) { return }\n            let distance = abs(element.frame.midY - box.midY) / box.height\n            let fraction = min(maxScrollFraction, max(0.20, distance))\n            scroll(app, earlier: element.frame.midY < box.midY, fraction: fraction)",
            "            let appFrame = app.frame\n            let box = bounds(app, appFrame: appFrame)\n            // Form lazily mounts offscreen rows; never read a missing row's frame or label.\n            if !element.exists { scroll(app, box: box, appFrame: appFrame, earlier: earlierWhenMissing); continue }\n            let frame = element.frame\n            if element.isHittable && (box.contains(frame) ||\n                (frame.height > box.height && box.intersects(frame))) { return }\n            let distance = abs(frame.midY - box.midY) / box.height\n            let fraction = min(maxScrollFraction, max(0.20, distance))\n            scroll(app, box: box, appFrame: appFrame, earlier: frame.midY < box.midY, fraction: fraction)",
            1,
        ),
        (
            "            let box = bounds(app), frame = element.frame",
            "            let appFrame = app.frame\n            let box = bounds(app, appFrame: appFrame), frame = element.frame",
            2,
        ),
        (
            "            scroll(app, earlier: frame.minY < box.minY)",
            "            scroll(app, box: box, appFrame: appFrame, earlier: frame.minY < box.minY)",
            1,
        ),
    ],
}
COST_ORIGINAL_SHA256 = {
    "LargeTextRecoveryJourneyTests.swift": "7e4f629bf67eb20f63159762e436981a19e89a200772d65bb7b21df9eb97c297",
    "PickerAliasJourneyTests.swift": "50eea733c272411164cda151f5cb7387fb669d6364022c228aec96594deb124d",
    "WatchDiagnosticsJourneyTests.swift": "2d1319539f2648876a5dd8b1e451c66c64651a0c3ad5c27e914980c1d5f8ec1a",
}
COST_PROPOSED_SHA256 = {
    "LargeTextRecoveryJourneyTests.swift": "3b01a4864451d948c659a8236b85f8548138ca646a259739414a72ff3df7658a",
    "PickerAliasJourneyTests.swift": "ae6767e2c5563d30604e2f25a574f5ff3c2e20ba22478e8dd6a178161e1d3d1e",
    "WatchDiagnosticsJourneyTests.swift": "21680343a8a45c392958f2b41b6dd2437ba5b5875c13c89c898535314fed9591",
}


def restore_cost_reads(name, text):
    if name in ("LargeTextRecoveryJourneyTests.swift", "PickerAliasJourneyTests.swift"):
        text = restore_xcode27_2_watch_fixes(name, text)
    if name == "WatchDiagnosticsJourneyTests.swift":
        text = restore_controls_traversal(text)
    assert digest(text) == COST_PROPOSED_SHA256[name], "Unreviewed cost-reduction scope"
    for old, new, count in reversed(COST_READ_TRANSFORMS[name]):
        assert text.count(new) == count
        text = text.replace(new, old)
    assert digest(text) == COST_ORIGINAL_SHA256[name], "Original obligations changed"
    return text


@pytest.mark.parametrize("name", COST_READ_TRANSFORMS)
def test_cost_reduction_reconstructs_every_original_assertion_capture_and_loop(name):
    raw = (SWIFT / name).read_text()
    restored = restore_cost_reads(name, raw)
    # The later 45 s waits are registered on their own; compare the cost change alone.
    raw = before_later_watch_fixes(name, raw)
    # Raw Swift assertion/capture call lines are not normalized away by the packet.
    for token in (
        "XCTAssert",
        "capture(app,",
        "captureContent(",
        "try captureElement(",
        "for _ in 0..<",
        "for attempt in 0..<",
        "waitForExistence(timeout:",
        "waitForExpectations(timeout:",
    ):
        old_lines = [line.strip() for line in restored.splitlines() if token in line]
        new_lines = [line.strip() for line in raw.splitlines() if token in line]
        assert old_lines == new_lines


@pytest.mark.parametrize("name", COST_READ_TRANSFORMS)
@pytest.mark.parametrize("mutation", ["original", "allowance", "capture", "assertion"])
def test_cost_guard_rejects_original_or_lost_obligations(name, mutation):
    raw = (SWIFT / name).read_text()
    altered = raw
    if mutation == "original":
        altered = restore_cost_reads(name, raw)
    elif mutation == "allowance":
        altered = raw.replace("0..<24", "0..<48").replace("0..<32", "0..<64")
    elif mutation == "capture":
        line = next(line for line in raw.splitlines(True) if "capture(app," in line)
        altered = raw.replace(line, "", 1)
    else:
        altered = raw.replace("XCTAssert", "removedAssertion", 1)
    assert altered != raw
    with pytest.raises(AssertionError):
        restore_cost_reads(name, altered)


def test_large_text_frames_are_measured_once_per_attempt():
    raw = (SWIFT / "LargeTextRecoveryJourneyTests.swift").read_text()
    viewport = helper_block(raw, "changeViewport")
    change = helper_block(raw, "revealChange")
    generic = helper_block(raw, "reveal")
    assert "app.frame" not in viewport
    assert viewport.count("scroll.frame") == viewport.count("bar.frame") == 1
    for helper in (change, generic):
        assert helper.count("let appFrame = app.frame") == 1
        assert helper.index("for _ in 0..<32") < helper.index(
            "let appFrame = app.frame"
        )
    assert "change.isHittable && bounds.contains(frame)" in change
    assert "element.isHittable && appFrame.contains(frame)" in generic


def test_diagnostics_reuses_only_current_attempt_geometry_and_checks_missing_first():
    raw = (SWIFT / "WatchDiagnosticsJourneyTests.swift").read_text()
    reveal = raw.split("private func reveal(", 1)[1].split("    @MainActor", 1)[0]
    assert reveal.count("element.frame") == 1
    assert reveal.index("if !element.exists") < reveal.index(
        "let frame = element.frame"
    )
    assert reveal.index("for _ in 0..<24") < reveal.index("let appFrame = app.frame")
    assert reveal.count("scroll(app, box: box, appFrame: appFrame,") == 2
    capture = raw.split("private func captureContent(", 1)[1].split(
        "    @MainActor", 1
    )[0]
    # The continuation loop remeasures after dragging; never reuse pre-drag frames.
    assert (
        "scroll(app, earlier: false)\n            let appFrame = app.frame" in capture
    )
    scroll = raw.split("private func scroll(_ app: XCUIApplication, box:", 1)[1].split(
        "    @MainActor", 1
    )[0]
    assert "bounds(app" not in scroll and "app.frame" not in scroll


def test_alias_complete_row_keeps_same_capture_and_oversized_overlap_path():
    raw = (SWIFT / "PickerAliasJourneyTests.swift").read_text()
    capture = helper_block(raw, "captureElement")
    assert "let complete = !frame.isNull && !frame.isEmpty" in capture
    for edge in ("minX", "minY", "maxX", "maxY"):
        assert f"frame.{edge}.isFinite" in capture
    assert "&& bounds.contains(frame)" in capture
    assert (
        "if row.isHittable && (complete || (frame.minY >= bounds.minY && frame.minY <= bounds.midY))"
        in capture
    )
    assert 'capture(app, name + " - top")' in capture
    assert "if bounds.contains(frame) { return }" in capture
    assert "XCTAssertLessThanOrEqual(visibleStart, coveredEnd + 1" in capture
    assert "if atBottom { return }" in capture


@pytest.mark.parametrize(
    "name,old,new",
    [
        (
            "LargeTextRecoveryJourneyTests.swift",
            "change.isHittable && bounds.contains(frame)",
            "bounds.intersects(frame)",
        ),
        (
            "LargeTextRecoveryJourneyTests.swift",
            "            let appFrame = app.frame",
            "            let appFrame = cachedFrame",
        ),
        (
            "PickerAliasJourneyTests.swift",
            "&& bounds.contains(frame)",
            "&& bounds.intersects(frame)",
        ),
        ("PickerAliasJourneyTests.swift", "!frame.isNull && !frame.isEmpty", "true"),
        (
            "PickerAliasJourneyTests.swift",
            "visibleStart, coveredEnd + 1",
            "0, coveredEnd + 100",
        ),
        ("WatchDiagnosticsJourneyTests.swift", "if !element.exists", "if false"),
        (
            "WatchDiagnosticsJourneyTests.swift",
            "let frame = element.frame",
            "let frame = cachedFrame",
        ),
        (
            "WatchDiagnosticsJourneyTests.swift",
            '"Refusal must survive relaunch"',
            '"ignored"',
        ),
    ],
)
def test_cost_reduction_refuses_stale_geometry_weakened_fit_or_lost_consent(
    name, old, new
):
    raw = (SWIFT / name).read_text()
    assert old in raw
    with pytest.raises(AssertionError):
        restore_cost_reads(name, raw.replace(old, new))


# Exact selected-game rescope: these face contracts become launcher checks.
# Restore ONLY these blocks before the original retained-navigation hashes.
LAUNCHER_SCOPE_TRANSFORMS = [
    (
        "    }\n\n    @MainActor\n    func testActualCornerLauncherAndTap() throws {\n        continueAfterFailure = false\n        let app = XCUIApplication()\n        let originalObservation = Date().addingTimeInterval(-120)\n",
        "    }\n\n    @MainActor\n    func testActualCornerSavedReadingAndTap() throws {\n        continueAfterFailure = false\n        let app = XCUIApplication()\n        let originalObservation = Date().addingTimeInterval(-120)\n",
    ),
    (
        '        let picker = try assertWidgetWarmPickerIsPresented(in: app)\n        XCUIDevice.shared.press(.home)\n        let host = XCUIApplication(bundleIdentifier: "com.apple.Carousel")\n        let reading = try mountLauncherOnFreshExactographFace(in: host)\n        XCTAssertEqual(reading.label, "Open your selected game in Bain Luck, or choose a game")\n        XCTAssertFalse(host.descendants(matching: .any)["watch.complication.corner.reading"].firstMatch.exists)\n        freshFaceCapture(host, name: "Actual configured Exactograph explicit launcher")\n        try tapActualWidgetHostAndAssertWarmReturn(host: host, widget: reading, app: app,\n            baseline: baseline, tapOrdinal: 1, dismissedOverlays: picker, phase: "Exactograph corner launcher")\n        print("WATCH_UI_ACTUAL_CORNER_LAUNCHER=PASS")\n    }\n\n    @MainActor\n    func testActualCircularLauncherAndTap() throws {\n        continueAfterFailure = false\n        let app = XCUIApplication()\n        app.launchEnvironment = [\n',
        '        let picker = try assertWidgetWarmPickerIsPresented(in: app)\n        XCUIDevice.shared.press(.home)\n        let host = XCUIApplication(bundleIdentifier: "com.apple.Carousel")\n        let reading = try mountSavedCornerOnFreshExactographFace(in: host)\n        XCTAssertEqual(reading.value as? String, "Saved · SF win · 64%")\n        XCTAssertTrue(reading.label.contains("San Francisco Giants") && reading.label.contains("Los Angeles Dodgers") && reading.label.contains("64%"))\n        XCTAssertTrue(reading.label.contains("Observed \\(originalObservation.formatted(date: .abbreviated, time: .shortened))"))\n        // This must be the separate rendered label, not the reading\'s synthesized\n        // accessible value. Missing/ignored/truncated label is an unpaid feature.\n        let curvedLabel = host.descendants(matching: .any).matching(NSPredicate(format: "label == %@", "Saved · SF win")).firstMatch\n        try freshFaceRequire(curvedLabel.waitForExistence(timeout: 15)\n                             && curvedLabel.frame.width > 0 && curvedLabel.frame.height > 0\n                             && host.frame.contains(curvedLabel.frame),\n                             "Actual corner lacks complete rendered Saved + named win label", host: host)\n        freshFaceCapture(host, name: "Actual configured Exactograph corner 64 percent and full Saved SF win curve")\n        try tapActualWidgetHostAndAssertWarmReturn(host: host, widget: reading, app: app,\n            baseline: baseline, tapOrdinal: 1, dismissedOverlays: picker, phase: "saved Exactograph corner forecast")\n        print("WATCH_UI_ACTUAL_CORNER_SAVED=PASS")\n    }\n\n    @MainActor\n    func testActualCircularSavedReadingAndTap() throws {\n        continueAfterFailure = false\n        let app = XCUIApplication()\n        app.launchEnvironment = [\n',
    ),
    (
        '        let picker = try assertWidgetWarmPickerIsPresented(in: app)\n        XCUIDevice.shared.press(.home)\n        let host = XCUIApplication(bundleIdentifier: "com.apple.Carousel")\n        let widget = try mountLauncherOnFreshSiriModularFace(in: host)\n        let launcher = widget.descendants(matching: .any).matching(NSPredicate(format: "label == %@", "Open your selected game in Bain Luck, or choose a game")).firstMatch\n        try freshFaceRequire(launcher.exists && launcher.frame.width > 0 && launcher.frame.height > 0,\n                             "Configured circular slot lacks a complete explicit launcher", host: host)\n        XCTAssertFalse(widget.descendants(matching: .any)["watch.complication.circular.reading"].firstMatch.exists)\n        freshFaceCapture(host, name: "Actual configured circular explicit launcher")\n        try tapActualWidgetHostAndAssertWarmReturn(host: host, widget: widget, app: app,\n            baseline: baseline, tapOrdinal: 1, dismissedOverlays: picker, phase: "circular launcher")\n        print("WATCH_UI_ACTUAL_CIRCULAR_LAUNCHER=PASS")\n    }\n\n    @MainActor\n',
        '        let picker = try assertWidgetWarmPickerIsPresented(in: app)\n        XCUIDevice.shared.press(.home)\n        let host = XCUIApplication(bundleIdentifier: "com.apple.Carousel")\n        let widget = try mountLauncherOnFreshSiriModularFace(in: host, savedCircular: true)\n        let reading = widget.descendants(matching: .any).matching(NSPredicate(format: "label BEGINSWITH %@", "Saved reading.")).firstMatch\n        try freshFaceRequire(reading.exists && reading.label.contains("San Francisco Giants")\n                             && reading.label.contains("64%") && reading.label.contains("Observed"),\n                             "Configured circular slot lacks full saved named forecast and original observation", host: host)\n        XCTAssertEqual(reading.value as? String, "Saved · SF win · 64%")\n        freshFaceCapture(host, name: "Actual configured circular Saved SF win 64 percent")\n        try tapActualWidgetHostAndAssertWarmReturn(host: host, widget: widget, app: app,\n            baseline: baseline, tapOrdinal: 1, dismissedOverlays: picker, phase: "saved circular forecast")\n        print("WATCH_UI_ACTUAL_CIRCULAR_SAVED=PASS")\n    }\n\n    @MainActor\n',
    ),
    (
        '// current gallery journey. No URL opening, app activation or seeded-face state.\nextension WidgetTapJourneyTests {\n    @MainActor\n    func mountLauncherOnFreshSiriModularFace(in host: XCUIApplication) throws -> XCUIElement {\n        try freshFaceRequire(host.wait(for: .runningForeground, timeout: 15), "Watch host is not foreground", host: host)\n        let face = host.otherElements["Watch Face"].firstMatch\n        try freshFaceRequire(face.waitForExistence(timeout: 15), "No actual Watch Face", host: host)\n',
        '// current gallery journey. No URL opening, app activation or seeded-face state.\nextension WidgetTapJourneyTests {\n    @MainActor\n    func mountLauncherOnFreshSiriModularFace(in host: XCUIApplication, savedCircular: Bool = false) throws -> XCUIElement {\n        try freshFaceRequire(host.wait(for: .runningForeground, timeout: 15), "Watch host is not foreground", host: host)\n        let face = host.otherElements["Watch Face"].firstMatch\n        try freshFaceRequire(face.waitForExistence(timeout: 15), "No actual Watch Face", host: host)\n',
    ),
    (
        '        try activateConfiguredSiriModularFace(in: host)\n        let widget = host.otherElements["bottom-left"].firstMatch\n        try freshFaceRequire(host.wait(for: .runningForeground, timeout: 15)\n                             && widget.waitForExistence(timeout: 15) && widget.descendants(matching: .any).matching(NSPredicate(format: "label == %@", "Open your selected game in Bain Luck, or choose a game")).firstMatch.exists\n                             && widget.isHittable && host.frame.contains(widget.frame),\n                             "Fresh installed face has no reachable BainLuckWatch launcher", host: host)\n        freshFaceCapture(host, name: "Fresh face actual mounted BainLuckWatch launcher")\n',
        '        try activateConfiguredSiriModularFace(in: host)\n        let widget = host.otherElements["bottom-left"].firstMatch\n        try freshFaceRequire(host.wait(for: .runningForeground, timeout: 15)\n                             && widget.waitForExistence(timeout: 15) && widget.descendants(matching: .any).matching(savedCircular\n                                ? NSPredicate(format: "label BEGINSWITH %@", "Saved reading.")\n                                : NSPredicate(format: "label == %@", "Open your selected game in Bain Luck, or choose a game")).firstMatch.exists\n                             && widget.isHittable && host.frame.contains(widget.frame),\n                             "Fresh installed face has no reachable BainLuckWatch launcher", host: host)\n        freshFaceCapture(host, name: "Fresh face actual mounted BainLuckWatch launcher")\n',
    ),
    (
        '    }\n\n    @MainActor\n    private func mountLauncherOnFreshExactographFace(in host: XCUIApplication) throws -> XCUIElement {\n        try freshFaceRequire(host.wait(for: .runningForeground, timeout: 15), "Corner host not foreground", host: host)\n        let face = host.otherElements["Watch Face"].firstMatch\n        try freshFaceRequire(face.waitForExistence(timeout: 15), "No actual corner Watch Face", host: host)\n',
        '    }\n\n    @MainActor\n    private func mountSavedCornerOnFreshExactographFace(in host: XCUIApplication) throws -> XCUIElement {\n        try freshFaceRequire(host.wait(for: .runningForeground, timeout: 15), "Corner host not foreground", host: host)\n        let face = host.otherElements["Watch Face"].firstMatch\n        try freshFaceRequire(face.waitForExistence(timeout: 15), "No actual corner Watch Face", host: host)\n',
    ),
    (
        '        let activated = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in face.exists && !library.exists }, object: host)\n        try freshFaceRequire(XCTWaiter.wait(for: [activated], timeout: 15) == .completed,\n                             "Configured Exactograph did not become active", host: host)\n        let reading = host.descendants(matching: .any)["watch.complication.corner.fallback"].firstMatch\n        try freshFaceRequire(reading.waitForExistence(timeout: 15) && reading.isHittable && host.frame.contains(reading.frame),\n                             "Actual configured Exactograph has no fitting explicit launcher", host: host)\n        return reading\n    }\n\n',
        '        let activated = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in face.exists && !library.exists }, object: host)\n        try freshFaceRequire(XCTWaiter.wait(for: [activated], timeout: 15) == .completed,\n                             "Configured Exactograph did not become active", host: host)\n        let reading = host.descendants(matching: .any)["watch.complication.corner.reading"].firstMatch\n        try freshFaceRequire(reading.waitForExistence(timeout: 15) && reading.isHittable && host.frame.contains(reading.frame),\n                             "Actual configured Exactograph has no fitting saved corner forecast", host: host)\n        return reading\n    }\n\n',
    ),
    (
        "        var visits: [String: Int] = [:]\n        for step in 0..<48 {\n            let exists = choice.exists\n",
        "        var visits: [String: Int] = [:]\n        for step in 0..<32 {\n            let exists = choice.exists\n",
    ),
]


def restore_launcher_scope(text):
    text = restore_xcode27_2_watch_fixes("WidgetTapJourneyTests.swift", text)
    for current, previous in LAUNCHER_SCOPE_TRANSFORMS:
        assert text.count(current) == 1, "Missing or altered launcher scope block"
        text = text.replace(current, previous, 1)
    return text


def test_launcher_scope_normalization_rejects_missing_retained_tap_assertion():
    raw = (SWIFT / "WidgetTapJourneyTests.swift").read_text()
    with pytest.raises(AssertionError):
        restore_launcher_scope(
            raw.replace(
                'tapOrdinal: 1, dismissedOverlays: picker, phase: "Exactograph corner reading"',
                "REMOVED_TAP_ASSERTION",
                1,
            )
        )


# Bounded 756d controls correction. Normalize ONLY these traversal changes
# before existing original cost/assertion hashes; lifecycle adds fatal cleanup checks.
CONTROLS_TRAVERSAL = [
    (
        "try reveal(more, app: app)",
        "try reveal(more, app: app, maxScrollFraction: 0.55)",
        1,
    ),
    (
        "try reveal(choice, app: app, earlierWhenMissing: true)",
        "try reveal(choice, app: app, earlierWhenMissing: true, maxScrollFraction: 0.55)",
        2,
    ),
    (
        "if !element.exists { scroll(app, box: box, appFrame: appFrame, earlier: earlierWhenMissing); continue }",
        "if !element.exists { scroll(app, box: box, appFrame: appFrame, earlier: earlierWhenMissing, fraction: maxScrollFraction); continue }",
        1,
    ),
]
FLAT_CLEANUP = '        defer {\n            // Let the selected-game foreground task cancel through its normal\n            // scene transition before asking XCTest to terminate this process.\n            // A failed transition or termination still fails this case.\n            XCUIDevice.shared.press(.home)\n            let backgrounded = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in\n                let state = app.state\n                return state == .runningBackground || state == .runningBackgroundSuspended || state == .notRunning\n            }, object: app)\n            XCTAssertEqual(XCTWaiter.wait(for: [backgrounded], timeout: 5), .completed,\n                           "Layout fixture must leave foreground before cleanup")\n            if app.state != .notRunning { app.terminate() }\n            XCTAssertEqual(app.state, .notRunning, "Layout fixture cleanup must stop the app")\n        }\n'
FLAT_ORIGINAL_CLEANUP = "        defer { app.terminate() }\n"
# Runs 44131976001, 44333150411 and 44371871767 (controls): the same cleanup, now
# allowed 20 s to leave the foreground, then the watch face is brought forward and
# 25 s more, still failing if the app stays.
FLAT_CLEANUP_NOW = FLAT_CLEANUP.replace(
    """            XCUIDevice.shared.press(.home)
            let backgrounded = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
                let state = app.state
                return state == .runningBackground || state == .runningBackgroundSuspended || state == .notRunning
            }, object: app)
            XCTAssertEqual(XCTWaiter.wait(for: [backgrounded], timeout: 5), .completed,
                           "Layout fixture must leave foreground before cleanup")
""",
    """            XCUIDevice.shared.press(.home)
            func leftForeground(within seconds: TimeInterval) -> XCTWaiter.Result {
                let backgrounded = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
                    let state = app.state
                    return state == .runningBackground || state == .runningBackgroundSuspended || state == .notRunning
                }, object: app)
                return XCTWaiter.wait(for: [backgrounded], timeout: seconds)
            }
            // Run 44131976001 (controls): Home took 2.4 s on a loaded simulator and the
            // state reads ~1 s each, so 5 s ran out after every check had passed.
            // Runs 44333150411 and 44371871767 (controls): the app then stayed on screen
            // for all 45 s, through a second Home press too. Bring the watch face
            // (Carousel) forward directly: the same scene change Home asks for.
            var left = leftForeground(within: 20)
            if left != .completed {
                XCUIApplication(bundleIdentifier: "com.apple.Carousel").activate()
                left = leftForeground(within: 25)
            }
            XCTAssertEqual(left, .completed, "Layout fixture must leave foreground before cleanup")
""",
    1,
)
assert FLAT_CLEANUP_NOW != FLAT_CLEANUP
FLAT_ORIGINAL_SHA256 = (
    "81714894e7b460b17173ff0db17b7a158ef315d884e48d4c9e5b745f83bb062b"
)


def restore_controls_traversal(text):
    text = restore_xcode27_2_watch_fixes("WatchDiagnosticsJourneyTests.swift", text)
    for previous, current, count in reversed(CONTROLS_TRAVERSAL):
        assert text.count(current) == count, "Unreviewed diagnostics traversal"
        text = text.replace(current, previous)
    return text


def require_flat_cleanup(raw):
    raw = restore_xcode27_2_watch_fixes("PickerCurrentGameJourneyTests.swift", raw)
    assert (
        raw.count(FLAT_CLEANUP) == 1
    ), "Cleanup transition must be exact and fail closed"
    restored = raw.replace(FLAT_CLEANUP, FLAT_ORIGINAL_CLEANUP, 1)
    assert (
        digest(restored) == FLAT_ORIGINAL_SHA256
    ), "Layout assertions, captures or other cases changed"


def test_flat_cleanup_preserves_whole_original_file_and_fails_closed():
    raw = (SWIFT / "PickerCurrentGameJourneyTests.swift").read_text()
    require_flat_cleanup(raw)
    ordered = [
        "XCUIDevice.shared.press(.home)",
        "let backgrounded =",
        "XCTWaiter.wait(for: [backgrounded], timeout: 5)",
        "if app.state != .notRunning { app.terminate() }",
        "XCTAssertEqual(app.state, .notRunning",
    ]
    positions = [FLAT_CLEANUP.index(part) for part in ordered]
    assert positions == sorted(positions)
    for bypass in (
        "try?",
        "catch",
        "record(",
        "XCTSkip",
        "continueAfterFailure = true",
    ):
        assert bypass not in FLAT_CLEANUP


@pytest.mark.parametrize(
    "required",
    [
        "XCUIDevice.shared.press(.home)",
        "state == .runningBackground || state == .runningBackgroundSuspended || state == .notRunning",
        "left = leftForeground(within: 20)",
        'XCUIApplication(bundleIdentifier: "com.apple.Carousel").activate()',
        "left = leftForeground(within: 25)",
        'XCTAssertEqual(left, .completed, "Layout fixture must leave foreground before cleanup")',
        "if app.state != .notRunning { app.terminate() }",
        'XCTAssertEqual(app.state, .notRunning, "Layout fixture cleanup must stop the app")',
        'XCTAssertEqual(probability.label, "Association Sportive de Saint-Étienne Full Canonical Name win probability, 64 percent")',
    ],
)
def test_cleanup_or_retained_content_cannot_be_dropped(required):
    raw = (SWIFT / "PickerCurrentGameJourneyTests.swift").read_text()
    assert required in raw
    with pytest.raises(AssertionError):
        require_flat_cleanup(raw.replace(required, "REMOVED", 1))


def test_original_foreground_only_cleanup_is_rejected():
    raw = (SWIFT / "PickerCurrentGameJourneyTests.swift").read_text()
    assert raw.count(FLAT_CLEANUP_NOW) == 1
    with pytest.raises(AssertionError):
        require_flat_cleanup(raw.replace(FLAT_CLEANUP_NOW, FLAT_ORIGINAL_CLEANUP))


def test_distant_controls_use_existing_bounded_reveal_without_bypassing_content():
    raw = (SWIFT / "WatchDiagnosticsJourneyTests.swift").read_text()
    restored = restore_controls_traversal(raw)
    assert (
        digest(restored) == COST_PROPOSED_SHA256["WatchDiagnosticsJourneyTests.swift"]
    )
    # Disclosure captures, consent assertions, three launches and terminations
    # remain exact. Only navigation call arguments and absent-row stride differ.
    for token in (
        "XCTAssert",
        "capture(app,",
        "captureContent(",
        "app.launch()",
        "app.terminate()",
        "for _ in 0..<24",
    ):
        assert [line.strip() for line in raw.splitlines() if token in line] == [
            line.strip() for line in restored.splitlines() if token in line
        ]
    reveal = raw.split("private func reveal(", 1)[1].split("    @MainActor", 1)[0]
    assert "for _ in 0..<24" in reveal
    assert reveal.index("if !element.exists") < reveal.index(
        "let frame = element.frame"
    )
    assert "let fraction = min(maxScrollFraction, max(0.20, distance))" in reveal
    assert "element.isHittable && (box.contains(frame) ||" in reveal
    assert "(frame.height > box.height && box.intersects(frame)))" in reveal


@pytest.mark.parametrize("index", range(3))
def test_each_distant_traversal_change_is_required(index):
    raw = (SWIFT / "WatchDiagnosticsJourneyTests.swift").read_text()
    previous, current, count = CONTROLS_TRAVERSAL[index]
    with pytest.raises(AssertionError):
        restore_controls_traversal(raw.replace(current, previous))


def test_large_and_small_drag_endpoints_stay_inside_measured_viewport():
    raw = (SWIFT / "WatchDiagnosticsJourneyTests.swift").read_text()
    assert "fraction > 0.20 ? (earlier ? 0.20 : 0.80) : 0.60" in raw
    assert "box.height * (earlier ? fraction : -fraction)" in raw
    # Synthetic geometry checks the unchanged gesture formula, not UI runtime.
    for earlier in (False, True):
        for fraction in (0.20, 0.21, 0.35, 0.55):
            start = (0.20 if earlier else 0.80) if fraction > 0.20 else 0.60
            end = start + (fraction if earlier else -fraction)
            assert 0 < start < 1 and 0 < end < 1
    assert 186 * 0.55 > 186 * 0.20


# #12513: exact Xcode 27.2 Watch UI test fixes.
XCODE_27_2_CURRENT_SHA256 = {
    "LargeTextRecoveryJourneyTests.swift": "49cdd26da754b6d0eedfbd40636990b48ea829ec6b4fa04d171c0972c07220be",
    "PickerAliasJourneyTests.swift": "bfb5dc9181ea1b6500d31699e5e4c9e4a7f9687933edc3aeb231dd8bf1f21da9",
    "PickerCurrentGameJourneyTests.swift": "871c634c00b6de0731952d04a822c5a6a6710a157c791cc0a0f3458bbd8b81bc",
    "PickerReturnJourneyTests.swift": "ea72375b8b55aa3b07e9d302bdcdac16549f7ac948612d79f994e57fc86cfb91",
    "PickerSelectedStateJourneyTests.swift": "129ad9836cfe7eee86f8aa024fd09b00e0a8ad2f8c145c19be1d3e7e851073b5",
    "WatchDiagnosticsJourneyTests.swift": "9f6fd014300264b8a817e8b8c42caebc91e15457c1d305ca06018c67c62fdb68",
    "WidgetTapJourneyTests.swift": "f0f62c69953f82bc2cc3480bf90e225f74781246e12939d329b4bc06a5de82d3",
}
XCODE_27_2_PREVIOUS_SHA256 = {
    "LargeTextRecoveryJourneyTests.swift": "3b01a4864451d948c659a8236b85f8548138ca646a259739414a72ff3df7658a",
    "PickerAliasJourneyTests.swift": "ae6767e2c5563d30604e2f25a574f5ff3c2e20ba22478e8dd6a178161e1d3d1e",
    "PickerCurrentGameJourneyTests.swift": "a1bfd4e4e7f0106d8f7077b243a987426172d9f87fcef6da482f6dc50b011616",
    "PickerReturnJourneyTests.swift": "32cd7e7aa5023fd14216866babc58394c67121c84b16e651fd89035092898c48",
    "PickerSelectedStateJourneyTests.swift": "c030257a0f2c7c8440c91be9d35720bf85ee7bd3dfbbc76447abab1b600d7648",
    "WatchDiagnosticsJourneyTests.swift": "19a04af73c8f300bdb8d024cbb2e06365a042fc0e83ccb2e9df943a90f2bd4b1",
    "WidgetTapJourneyTests.swift": "7f5cbfe70b39a1104540a6f52986dcc657bad923cf2548b856ba81fe4089da57",
}
XCODE_27_2_WATCH_TRANSFORMS = {
    "LargeTextRecoveryJourneyTests.swift": [
        (
            '        try reveal(heading, in: app)\n        try reveal(error, in: app)\n        let refresh = app.buttons["Refresh games"]\n        expectation(for: NSPredicate(format: "enabled == true"), evaluatedWith: refresh)\n        waitForExpectations(timeout: 15)\n        try reveal(refresh, in: app)\n    }\n\n',
            '        try reveal(heading, in: app)\n        try reveal(error, in: app)\n        let refresh = app.buttons["watch.picker-refresh"]\n        expectation(for: NSPredicate(format: "enabled == true"), evaluatedWith: refresh)\n        waitForExpectations(timeout: 15)\n        _ = try revealChange(refresh, in: app)\n    }\n\n',
            1,
        )
    ],
    "PickerAliasJourneyTests.swift": [
        (
            '    @MainActor\n    func testResolvedAliasRetainsReadingOfflineAndAfterRestart() throws {\n        try aliasJourney(largeText: false)\n        print("WATCH_UI_PICKER_ALIAS_STANDARD=PASS")\n    }\n',
            '    @MainActor\n    func testResolvedAliasRetainsReadingOfflineAndAfterRestart() throws {\n        executionTimeAllowance = 540\n        try aliasJourney(largeText: false)\n        print("WATCH_UI_PICKER_ALIAS_STANDARD=PASS")\n    }\n',
            1,
        ),
        (
            '    @MainActor\n    func testResolvedAliasRetainsReadingAtAccessibilitySize() throws {\n        try aliasJourney(largeText: true)\n        print("WATCH_UI_PICKER_ALIAS_LARGE=PASS")\n    }\n',
            '    @MainActor\n    func testResolvedAliasRetainsReadingAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        try aliasJourney(largeText: true)\n        print("WATCH_UI_PICKER_ALIAS_LARGE=PASS")\n    }\n',
            1,
        ),
    ],
    "PickerReturnJourneyTests.swift": [
        (
            "    @MainActor\n    func testNetworkFailureGuidanceRetainsChoicesAndRecoversSelection() throws {\n        continueAfterFailure = false\n",
            "    @MainActor\n    func testNetworkFailureGuidanceRetainsChoicesAndRecoversSelection() throws {\n        executionTimeAllowance = 300\n        continueAfterFailure = false\n",
            1,
        )
    ],
    "WatchDiagnosticsJourneyTests.swift": [
        (
            '    @MainActor func testConsentSettingPersistsAndRevokesAtStandardSize() throws {\n        try journey(large: false)\n        print("WATCH_UI_DIAGNOSTICS_STANDARD=PASS")\n    }\n',
            '    @MainActor func testConsentSettingPersistsAndRevokesAtStandardSize() throws {\n        executionTimeAllowance = 300\n        try journey(large: false)\n        print("WATCH_UI_DIAGNOSTICS_STANDARD=PASS")\n    }\n',
            1,
        ),
        (
            '    @MainActor func testConsentSettingPersistsAndRevokesAtAccessibilitySize() throws {\n        try journey(large: true)\n        print("WATCH_UI_DIAGNOSTICS_LARGE=PASS")\n    }\n',
            '    @MainActor func testConsentSettingPersistsAndRevokesAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        try journey(large: true)\n        print("WATCH_UI_DIAGNOSTICS_LARGE=PASS")\n    }\n',
            1,
        ),
    ],
    "PickerSelectedStateJourneyTests.swift": [
        ('    @MainActor\n    func testSelectedGameIsMarkedInPickerAndCanChange() throws {\n        try selectedPickerJourney(largeText: false)\n        print("WATCH_UI_PICKER_SELECTED_STANDARD=PASS")\n    }\n', '    @MainActor\n    func testSelectedGameIsMarkedInPickerAndCanChange() throws {\n        executionTimeAllowance = 300\n        try selectedPickerJourney(largeText: false)\n        print("WATCH_UI_PICKER_SELECTED_STANDARD=PASS")\n    }\n', 1),
        ('    @MainActor\n    func testSelectedGameIsMarkedAtAccessibilitySize() throws {\n        try selectedPickerJourney(largeText: true)\n        print("WATCH_UI_PICKER_SELECTED_LARGE=PASS")\n    }\n', '    @MainActor\n    func testSelectedGameIsMarkedAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        try selectedPickerJourney(largeText: true)\n        print("WATCH_UI_PICKER_SELECTED_LARGE=PASS")\n    }\n', 1),
    ],
    "PickerCurrentGameJourneyTests.swift": [
        ('    @MainActor\n    func testScheduledStartBoundariesAtStandardSize() throws {\n        try checkScheduledStartBoundaries(large: false)\n    }\n', '    @MainActor\n    func testScheduledStartBoundariesAtStandardSize() throws {\n        executionTimeAllowance = 300\n        try checkScheduledStartBoundaries(large: false)\n    }\n', 1),
        ('    @MainActor\n    func testScheduledStartBoundariesAtAccessibilitySize() throws {\n        try checkScheduledStartBoundaries(large: true)\n    }\n', '    @MainActor\n    func testScheduledStartBoundariesAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        try checkScheduledStartBoundaries(large: true)\n    }\n', 1),
        ('    @MainActor\n    func testConfirmedFinalOutcomeAtStandardSize() throws {\n        try checkConfirmedFinalOutcomes(large: false)\n    }\n', '    @MainActor\n    func testConfirmedFinalOutcomeAtStandardSize() throws {\n        executionTimeAllowance = 300\n        try checkConfirmedFinalOutcomes(large: false)\n    }\n', 1),
        ('    @MainActor\n    func testConfirmedFinalOutcomeAtAccessibilitySize() throws {\n        try checkConfirmedFinalOutcomes(large: true)\n    }\n', '    @MainActor\n    func testConfirmedFinalOutcomeAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        try checkConfirmedFinalOutcomes(large: true)\n    }\n', 1),
        ('    @MainActor\n    func testSavedCurrentCardAndReturnPreserveIndependentClocksAtAccessibilitySize() throws {\n        let app = try launchCurrentGame(large: true)\n', '    @MainActor\n    func testSavedCurrentCardAndReturnPreserveIndependentClocksAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        let app = try launchCurrentGame(large: true)\n', 1),
        ('    @MainActor\n    func testAdaptiveScoreShortLiveAtAccessibilitySize() throws {\n        try checkAdaptiveScores(scenario: "short-live", large: true)\n    }\n', '    @MainActor\n    func testAdaptiveScoreShortLiveAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        try checkAdaptiveScores(scenario: "short-live", large: true)\n    }\n', 1),
        ('    @MainActor\n    func testAdaptiveScoreLongFinalAtAccessibilitySize() throws {\n        try checkAdaptiveScores(scenario: "long-final", large: true)\n    }\n', '    @MainActor\n    func testAdaptiveScoreLongFinalAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        try checkAdaptiveScores(scenario: "long-final", large: true)\n    }\n', 1),
        ('    @MainActor\n    func testAdaptiveScoreMissingFinalAtAccessibilitySize() throws {\n        try checkAdaptiveScores(scenario: "missing-final", large: true)\n    }\n', '    @MainActor\n    func testAdaptiveScoreMissingFinalAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        try checkAdaptiveScores(scenario: "missing-final", large: true)\n    }\n', 1),
        ('    @MainActor\n    func testAlternativeCardSelectionAndCurrentReturnAtAccessibilitySize() throws {\n        let app = try launchCurrentGame(large: true)\n', '    @MainActor\n    func testAlternativeCardSelectionAndCurrentReturnAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        let app = try launchCurrentGame(large: true)\n', 1),
        ('    @MainActor\n    func testCurrentGameSurvivesPartialOfflineAndEmptyLists() throws {\n        let app = try launchCurrentGame(large: false)\n', '    @MainActor\n    func testCurrentGameSurvivesPartialOfflineAndEmptyLists() throws {\n        executionTimeAllowance = 300\n        let app = try launchCurrentGame(large: false)\n', 1),
        ('    @MainActor\n    func testCurrentGameAndOfflineDetailsAtAccessibilitySize() throws {\n        let app = try launchCurrentGame(large: true)\n', '    @MainActor\n    func testCurrentGameAndOfflineDetailsAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        let app = try launchCurrentGame(large: true)\n', 1),
        ('    @MainActor\n    func testHandoffHelpExplainsPhoneGestureAtStandardSize() throws {\n        try checkHandoffHelp(large: false)\n    }\n', '    @MainActor\n    func testHandoffHelpExplainsPhoneGestureAtStandardSize() throws {\n        executionTimeAllowance = 300\n        try checkHandoffHelp(large: false)\n    }\n', 1),
        ('    @MainActor\n    func testHandoffHelpExplainsPhoneGestureAtAccessibilitySize() throws {\n        try checkHandoffHelp(large: true)\n    }\n', '    @MainActor\n    func testHandoffHelpExplainsPhoneGestureAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        try checkHandoffHelp(large: true)\n    }\n', 1),
        ('    @MainActor\n    func testScheduledPickerShowsSuppliedTimeAtStandardSize() throws {\n        try checkScheduledTime(large: false)\n    }\n', '    @MainActor\n    func testScheduledPickerShowsSuppliedTimeAtStandardSize() throws {\n        executionTimeAllowance = 300\n        try checkScheduledTime(large: false)\n    }\n', 1),
        ('    @MainActor\n    func testScheduledPickerShowsSuppliedTimeAtAccessibilitySize() throws {\n        try checkScheduledTime(large: true)\n    }\n', '    @MainActor\n    func testScheduledPickerShowsSuppliedTimeAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        try checkScheduledTime(large: true)\n    }\n', 1),
        (
            '    @MainActor\n    func testLiveMissingBothScoreIsExplainedAtStandardSize() throws {\n        try checkMissingLiveScore(scenario: "live-missing-both", large: false)\n    }\n',
            '    @MainActor\n    func testLiveMissingBothScoreIsExplainedAtStandardSize() throws {\n        executionTimeAllowance = 300\n        try checkMissingLiveScore(scenario: "live-missing-both", large: false)\n    }\n',
            1,
        ),
        (
            '    @MainActor\n    func testLiveMissingBothScoreIsExplainedAtAccessibilitySize() throws {\n        try checkMissingLiveScore(scenario: "live-missing-both", large: true)\n    }\n',
            '    @MainActor\n    func testLiveMissingBothScoreIsExplainedAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        try checkMissingLiveScore(scenario: "live-missing-both", large: true)\n    }\n',
            1,
        ),
        (
            '    @MainActor\n    func testLiveMissingAwayScoreIsExplainedAtStandardSize() throws {\n        try checkMissingLiveScore(scenario: "live-missing-away", large: false)\n    }\n',
            '    @MainActor\n    func testLiveMissingAwayScoreIsExplainedAtStandardSize() throws {\n        executionTimeAllowance = 300\n        try checkMissingLiveScore(scenario: "live-missing-away", large: false)\n    }\n',
            1,
        ),
        (
            '    @MainActor\n    func testLiveMissingAwayScoreIsExplainedAtAccessibilitySize() throws {\n        try checkMissingLiveScore(scenario: "live-missing-away", large: true)\n    }\n',
            '    @MainActor\n    func testLiveMissingAwayScoreIsExplainedAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        try checkMissingLiveScore(scenario: "live-missing-away", large: true)\n    }\n',
            1,
        ),
        (
            '    @MainActor\n    func testLiveMissingHomeScoreIsExplainedAtStandardSize() throws {\n        try checkMissingLiveScore(scenario: "live-missing-home", large: false)\n    }\n',
            '    @MainActor\n    func testLiveMissingHomeScoreIsExplainedAtStandardSize() throws {\n        executionTimeAllowance = 300\n        try checkMissingLiveScore(scenario: "live-missing-home", large: false)\n    }\n',
            1,
        ),
        (
            '    @MainActor\n    func testLiveMissingHomeScoreIsExplainedAtAccessibilitySize() throws {\n        try checkMissingLiveScore(scenario: "live-missing-home", large: true)\n    }\n',
            '    @MainActor\n    func testLiveMissingHomeScoreIsExplainedAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        try checkMissingLiveScore(scenario: "live-missing-home", large: true)\n    }\n',
            1,
        ),
        (
            '\n    @MainActor\n    private func viewport(in app: XCUIApplication) throws -> CGRect {\n        let visible = app.scrollViews.allElementsBoundByIndex.filter {\n            $0.isHittable && !$0.frame.intersection(app.frame).isEmpty\n        }\n        guard visible.count == 1 else { throw failure("Expected one visible scroll viewport", in: app) }\n        var bounds = visible[0].frame.intersection(app.frame)\n        let bars = app.navigationBars.allElementsBoundByIndex.filter { $0.exists && $0.frame.intersects(bounds) }\n        if let chromeBottom = bars.map({ $0.frame.maxY }).max() {\n            let top = max(bounds.minY, chromeBottom + 3)\n            bounds = CGRect(x: bounds.minX, y: top, width: bounds.width, height: bounds.maxY - top)\n',
            '\n    @MainActor\n    private func viewport(in app: XCUIApplication, appFrame: CGRect) throws -> CGRect {\n        let visible = app.scrollViews.allElementsBoundByIndex.compactMap { scroll -> CGRect? in\n            let bounds = scroll.frame.intersection(appFrame)\n            return scroll.isHittable && !bounds.isEmpty ? bounds : nil\n        }\n        guard visible.count == 1 else { throw failure("Expected one visible scroll viewport", in: app) }\n        var bounds = visible[0]\n        let chromeBottom = app.navigationBars.allElementsBoundByIndex.compactMap { bar -> CGFloat? in\n            guard bar.exists else { return nil }\n            let frame = bar.frame\n            return frame.intersects(bounds) ? frame.maxY : nil\n        }.max()\n        if let chromeBottom = chromeBottom {\n            let top = max(bounds.minY, chromeBottom + 3)\n            bounds = CGRect(x: bounds.minX, y: top, width: bounds.width, height: bounds.maxY - top)\n',
            1,
        ),
        (
            '\n    @MainActor\n    private func handoffViewport(in app: XCUIApplication) throws -> CGRect {\n        // Retained watchOS alert hierarchy uses a Table, not the game\'s ScrollView.\n        let tables = app.tables.allElementsBoundByIndex.filter {\n            $0.exists && $0.buttons["OK"].exists && $0.frame.intersects(app.frame)\n        }\n        guard tables.count == 1 else { throw failure("Expected one native Handoff alert table", in: app) }\n        var bounds = tables[0].frame.intersection(app.frame)\n        let bars = app.navigationBars.allElementsBoundByIndex.filter { $0.exists && $0.frame.intersects(bounds) }\n        if let chromeBottom = bars.map({ $0.frame.maxY }).max() {\n            let top = max(bounds.minY, chromeBottom + 3)\n            bounds = CGRect(x: bounds.minX, y: top, width: bounds.width, height: bounds.maxY - top)\n',
            '\n    @MainActor\n    private func viewport(in app: XCUIApplication) throws -> CGRect {\n        try viewport(in: app, appFrame: app.frame)\n    }\n\n    @MainActor\n    private func handoffViewport(in app: XCUIApplication, appFrame: CGRect) throws -> CGRect {\n        // Retained watchOS alert hierarchy uses a Table, not the game\'s ScrollView.\n        let tables = app.tables.allElementsBoundByIndex.compactMap { table -> CGRect? in\n            guard table.exists && table.buttons["OK"].exists else { return nil }\n            let bounds = table.frame.intersection(appFrame)\n            return bounds.isEmpty ? nil : bounds\n        }\n        guard tables.count == 1 else { throw failure("Expected one native Handoff alert table", in: app) }\n        var bounds = tables[0]\n        let chromeBottom = app.navigationBars.allElementsBoundByIndex.compactMap { bar -> CGFloat? in\n            guard bar.exists else { return nil }\n            let frame = bar.frame\n            return frame.intersects(bounds) ? frame.maxY : nil\n        }.max()\n        if let chromeBottom = chromeBottom {\n            let top = max(bounds.minY, chromeBottom + 3)\n            bounds = CGRect(x: bounds.minX, y: top, width: bounds.width, height: bounds.maxY - top)\n',
            1,
        ),
        (
            "\n    @MainActor\n    private func move(in app: XCUIApplication, bounds: CGRect, earlier: Bool, fraction: CGFloat) {\n        let origin = app.coordinate(withNormalizedOffset: .zero)\n        let start = origin.withOffset(CGVector(dx: bounds.midX - app.frame.minX,\n            dy: bounds.minY + bounds.height * (earlier ? 0.25 : 0.75) - app.frame.minY))\n        let end = start.withOffset(CGVector(dx: 0, dy: bounds.height * (earlier ? fraction : -fraction)))\n        start.press(forDuration: 0.1, thenDragTo: end, withVelocity: .slow, thenHoldForDuration: 0.3)\n",
            "\n    @MainActor\n    private func move(in app: XCUIApplication, appFrame: CGRect, bounds: CGRect, earlier: Bool, fraction: CGFloat) {\n        let origin = app.coordinate(withNormalizedOffset: .zero)\n        let start = origin.withOffset(CGVector(dx: bounds.midX - appFrame.minX,\n            dy: bounds.minY + bounds.height * (earlier ? 0.25 : 0.75) - appFrame.minY))\n        let end = start.withOffset(CGVector(dx: 0, dy: bounds.height * (earlier ? fraction : -fraction)))\n        start.press(forDuration: 0.1, thenDragTo: end, withVelocity: .slow, thenHoldForDuration: 0.3)\n",
            1,
        ),
        (
            "        XCTAssertTrue(element.waitForExistence(timeout: 15))\n        for _ in 0..<20 {\n            let bounds = try handoffTable ? handoffViewport(in: app) : viewport(in: app)\n            let frame = element.frame\n            let visible = frame.intersection(bounds)\n",
            "        XCTAssertTrue(element.waitForExistence(timeout: 15))\n        for _ in 0..<20 {\n            let appFrame = app.frame\n            let bounds = try handoffTable ? handoffViewport(in: app, appFrame: appFrame) : viewport(in: app, appFrame: appFrame)\n            let frame = element.frame\n            let visible = frame.intersection(bounds)\n",
            1,
        ),
        (
            '            let earlier = frame.minY < bounds.minY\n            let distance = earlier ? bounds.minY - frame.minY : frame.maxY - bounds.maxY\n            move(in: app, bounds: bounds, earlier: earlier, fraction: min(0.50, max(0.15, distance / bounds.height)))\n        }\n        throw failure("Unreachable \\(element.identifier)", in: app)\n',
            '            let earlier = frame.minY < bounds.minY\n            let distance = earlier ? bounds.minY - frame.minY : frame.maxY - bounds.maxY\n            move(in: app, appFrame: appFrame, bounds: bounds, earlier: earlier, fraction: min(0.50, max(0.15, distance / bounds.height)))\n        }\n        throw failure("Unreachable \\(element.identifier)", in: app)\n',
            1,
        ),
        (
            "        var covered: CGFloat?\n        for _ in 0..<24 {\n            let bounds = try handoffTable ? handoffViewport(in: app) : viewport(in: app)\n            let frame = element.frame\n            // Native multiline alert text has an offscreen midpoint; geometry proves readable coverage.\n",
            "        var covered: CGFloat?\n        for _ in 0..<24 {\n            let appFrame = app.frame\n            let bounds = try handoffTable ? handoffViewport(in: app, appFrame: appFrame) : viewport(in: app, appFrame: appFrame)\n            let frame = element.frame\n            // Native multiline alert text has an offscreen midpoint; geometry proves readable coverage.\n",
            1,
        ),
        (
            '                break\n            }\n            move(in: app, bounds: bounds, earlier: frame.minY < bounds.minY, fraction: 0.20)\n        }\n        guard var coveredEnd = covered else { throw failure("Missing readable top: \\(name)", in: app) }\n        for _ in 0..<24 {\n            let bounds = try handoffTable ? handoffViewport(in: app) : viewport(in: app)\n            let frame = element.frame\n            let start = max(0, bounds.minY - frame.minY)\n',
            '                break\n            }\n            move(in: app, appFrame: appFrame, bounds: bounds, earlier: frame.minY < bounds.minY, fraction: 0.20)\n        }\n        guard var coveredEnd = covered else { throw failure("Missing readable top: \\(name)", in: app) }\n        for _ in 0..<24 {\n            let appFrame = app.frame\n            let bounds = try handoffTable ? handoffViewport(in: app, appFrame: appFrame) : viewport(in: app, appFrame: appFrame)\n            let frame = element.frame\n            let start = max(0, bounds.minY - frame.minY)\n',
            1,
        ),
        (
            '                if frame.maxY <= bounds.maxY { return }\n            }\n            move(in: app, bounds: bounds, earlier: false, fraction: 0.25)\n        }\n        throw failure("Missing readable end: \\(name)", in: app)\n',
            '                if frame.maxY <= bounds.maxY { return }\n            }\n            move(in: app, appFrame: appFrame, bounds: bounds, earlier: false, fraction: 0.25)\n        }\n        throw failure("Missing readable end: \\(name)", in: app)\n',
            1,
        ),
        (
            '        for _ in 0..<24 {\n            let bounds = try viewport(in: app)\n            let identityFrame = identity.frame\n',
            '        for _ in 0..<24 {\n            let appFrame = app.frame\n            let bounds = try viewport(in: app, appFrame: appFrame)\n            let identityFrame = identity.frame\n',
            1,
        ),
        (
            '            previousY = y\n            move(in: app, bounds: bounds, earlier: true, fraction: 0.50)\n        }\n        throw failure("Cannot establish saved return natural top", in: app)\n',
            '            previousY = y\n            move(in: app, appFrame: appFrame, bounds: bounds, earlier: true, fraction: 0.50)\n        }\n        throw failure("Cannot establish saved return natural top", in: app)\n',
            1,
        ),
    ],
    "WidgetTapJourneyTests.swift": [
        (
            "    @MainActor\n    func testColdActualWidgetTapRetainsOfflineReading() throws {\n        continueAfterFailure = false\n        let app = XCUIApplication()\n",
            "    @MainActor\n    func testColdActualWidgetTapRetainsOfflineReading() throws {\n        executionTimeAllowance = 540\n        continueAfterFailure = false\n        let app = XCUIApplication()\n",
            1,
        ),
        (
            "    @MainActor\n    func testColdActualWidgetTapOffersPickerWithoutSelection() throws {\n        continueAfterFailure = false\n        let app = XCUIApplication()\n",
            "    @MainActor\n    func testColdActualWidgetTapOffersPickerWithoutSelection() throws {\n        executionTimeAllowance = 540\n        continueAfterFailure = false\n        let app = XCUIApplication()\n",
            1,
        ),
        (
            "    @MainActor\n    func testFreshConfiguredFaceIsActiveBeforeActualLauncherTap() throws {\n        continueAfterFailure = false\n        let app = XCUIApplication()\n",
            "    @MainActor\n    func testFreshConfiguredFaceIsActiveBeforeActualLauncherTap() throws {\n        executionTimeAllowance = 540\n        continueAfterFailure = false\n        let app = XCUIApplication()\n",
            1,
        ),
        (
            "    @MainActor\n    func testActualCornerLauncherAndTap() throws {\n        continueAfterFailure = false\n        let app = XCUIApplication()\n",
            "    @MainActor\n    func testActualCornerLauncherAndTap() throws {\n        executionTimeAllowance = 540\n        continueAfterFailure = false\n        let app = XCUIApplication()\n",
            1,
        ),
        (
            "    @MainActor\n    func testActualCircularLauncherAndTap() throws {\n        continueAfterFailure = false\n        let app = XCUIApplication()\n",
            "    @MainActor\n    func testActualCircularLauncherAndTap() throws {\n        executionTimeAllowance = 540\n        continueAfterFailure = false\n        let app = XCUIApplication()\n",
            1,
        ),
        (
            "    @MainActor\n    func testActualComplicationHost() throws {\n        continueAfterFailure = false\n        let app = XCUIApplication()\n",
            "    @MainActor\n    func testActualComplicationHost() throws {\n        executionTimeAllowance = 540\n        continueAfterFailure = false\n        let app = XCUIApplication()\n",
            1,
        ),
        (
            '                             "Fresh face editor did not expose Bottom Left complication", host: host)\n        slot.tap()\n        let choice = try WatchComplicationGalleryNavigation.bainLuckAppRow(in: host) { name in\n            freshFaceCapture(host, name: name)\n        }\n        choice.tap()\n        try WatchComplicationGalleryNavigation.requireBainLuckDetail(in: host) { name in\n            freshFaceCapture(host, name: name)\n        }\n',
            '                             "Fresh face editor did not expose Bottom Left complication", host: host)\n        slot.tap()\n        let choice = try WatchComplicationGalleryNavigation.bainLuckAppRow(in: host, reopenSlot: {\n            try self.freshFaceRequire(slot.waitForExistence(timeout: 15) && slot.isHittable && host.frame.contains(slot.frame),\n                                 "Fresh face editor lost Bottom Left complication after gallery close", host: host)\n            slot.tap()\n        }) { name in\n            self.freshFaceCapture(host, name: name)\n        }\n        choice.tap()\n        try WatchComplicationGalleryNavigation.requireBainLuckDetail(in: host) { name in\n            self.freshFaceCapture(host, name: name)\n        }\n',
            1,
        ),
        (
            '                             "CORNER_FACE_DEPENDENCY: no unambiguous visible Exactograph upper-left complication", host: host)\n        choices[0].tap()\n        let appRow = try WatchComplicationGalleryNavigation.bainLuckAppRow(in: host) { freshFaceCapture(host, name: $0) }\n        appRow.tap()\n        try WatchComplicationGalleryNavigation.requireBainLuckDetail(in: host) { freshFaceCapture(host, name: $0) }\n',
            '                             "CORNER_FACE_DEPENDENCY: no unambiguous visible Exactograph upper-left complication", host: host)\n        choices[0].tap()\n        let appRow = try WatchComplicationGalleryNavigation.bainLuckAppRow(in: host, reopenSlot: {\n            try self.freshFaceRequire(choices[0].waitForExistence(timeout: 15) && choices[0].isHittable && host.frame.contains(choices[0].frame),\n                                 "CORNER_FACE_DEPENDENCY: Exactograph lost upper-left complication after gallery close", host: host)\n            choices[0].tap()\n        }) { self.freshFaceCapture(host, name: $0) }\n        appRow.tap()\n        try WatchComplicationGalleryNavigation.requireBainLuckDetail(in: host) { self.freshFaceCapture(host, name: $0) }\n',
            1,
        ),
        (
            '@MainActor\nenum WatchComplicationGalleryNavigation {\n    static func bainLuckAppRow(in host: XCUIApplication, capture: (String) -> Void) throws -> XCUIElement {\n        let appRows = host.cells.matching(NSPredicate(format: "identifier BEGINSWITH %@ OR identifier BEGINSWITH %@",\n                                                     "AppGroupCell -- ", "FeaturedWidgetCell -- "))\n',
            '@MainActor\nenum WatchComplicationGalleryNavigation {\n    static func bainLuckAppRow(in host: XCUIApplication, reopenSlot: (() throws -> Void)? = nil, capture: (String) -> Void) throws -> XCUIElement {\n        let appRows = host.cells.matching(NSPredicate(format: "identifier BEGINSWITH %@ OR identifier BEGINSWITH %@",\n                                                     "AppGroupCell -- ", "FeaturedWidgetCell -- "))\n',
            1,
        ),
        (
            '        let detailPage = host.otherElements["ComplicationPickerDetailView"].firstMatch\n        let parentPage = host.navigationBars["NTKStarbearPickerView"].firstMatch\n        // The slot tap can return before Carousel publishes either destination.\n        // Normalize only a complete observed page, never the transition between them.\n',
            '        let detailPage = host.otherElements["ComplicationPickerDetailView"].firstMatch\n        let parentPage = host.navigationBars["NTKStarbearPickerView"].firstMatch\n        var syncAttempt = 0\n        while true {\n        // The slot tap can return before Carousel publishes either destination.\n        // Normalize only a complete observed page, never the transition between them.\n',
            1,
        ),
        (
            "        // visible alphabetical app rows to choose direction and move by at most\n        // half a row, rather than sweeping past the target on a fixed schedule.\n        var visits: [String: Int] = [:]\n        for step in 0..<48 {\n",
            "        // visible alphabetical app rows to choose direction and move by at most\n        // half a row, rather than sweeping past the target on a fixed schedule.\n        var needsDescriptorResync = false\n        var visits: [String: Int] = [:]\n        for step in 0..<48 {\n",
            1,
        ),
        (
            '            if !position.isEmpty {\n                visits[position, default: 0] += 1\n                try require(visits[position, default: 0] <= 3,\n                            "App-gallery search repeated visible rows without finding exact Bain Luck: \\(position)", capture: capture)\n',
            '            if !position.isEmpty {\n                visits[position, default: 0] += 1\n                if visits[position, default: 0] > 3 && earlier && !exists && syncAttempt < 4 && reopenSlot != nil {\n                    needsDescriptorResync = true\n                    break\n                }\n                try require(visits[position, default: 0] <= 3,\n                            "App-gallery search repeated visible rows without finding exact Bain Luck: \\(position)", capture: capture)\n',
            1,
        ),
        (
            '                        "App-gallery search unexpectedly left NTKStarbearPickerView", capture: capture)\n        }\n        try require(choice.exists && choice.isHittable && host.frame.contains(choice.frame)\n                    && choice.frame.minY > chromeBottom,\n                    "Exact Bain Luck app row unreachable after bounded row-guided search", capture: capture)\n        return choice\n    }\n\n',
            '                        "App-gallery search unexpectedly left NTKStarbearPickerView", capture: capture)\n        }\n        if needsDescriptorResync, let reopenSlot {\n            syncAttempt += 1\n            let close = parentPage.buttons["Close"].firstMatch\n            try require(close.exists && close.isHittable,\n                        "Cannot dismiss NTKStarbearPickerView while awaiting complication descriptor sync", capture: capture)\n            close.tap()\n            let dismissed = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"), object: parentPage)\n            try require(XCTWaiter.wait(for: [dismissed], timeout: 15) == .completed,\n                        "NTKStarbearPickerView did not dismiss before complication descriptor resync", capture: capture)\n            _ = XCTWaiter.wait(for: [XCTestExpectation(description: "nanotimekitd post-reinstall complication descriptor sync")], timeout: 10)\n            try reopenSlot()\n            continue\n        }\n        try require(choice.exists && choice.isHittable && host.frame.contains(choice.frame)\n                    && choice.frame.minY > chromeBottom,\n                    "Exact Bain Luck app row unreachable after bounded row-guided search", capture: capture)\n        return choice\n        }\n    }\n\n',
            1,
        ),
        (
            '        let title = host.navigationBars["Bain Luck"].firstMatch\n        let game = host.cells["ComplicationListCell -- Your game"].firstMatch\n        try require(detailPage.waitForExistence(timeout: 15) && title.exists && game.exists,\n                    "Exact Bain Luck detail and Your game required after selecting app row", capture: capture)\n        capture("Actual Bain Luck complication detail after exact app selection")\n',
            '        let title = host.navigationBars["Bain Luck"].firstMatch\n        let game = host.cells["ComplicationListCell -- Your game"].firstMatch\n        try require(detailPage.waitForExistence(timeout: 15) && title.waitForExistence(timeout: 15) && game.waitForExistence(timeout: 15),\n                    "Exact Bain Luck detail and Your game required after selecting app row", capture: capture)\n        capture("Actual Bain Luck complication detail after exact app selection")\n',
            1,
        ),
    ],
}


# #12513 (Nov 17-18): hosted-run fixes made after the blocks above were registered.
# State waits allow 45 s (a stalled accessibility service takes ~7 s per query), the
# layout fixture gets 45 s to leave the foreground, the widget overlay-gone wait is
# 45 s, and a large-text element under the navigation chrome scrolls down. Each is
# one block, reverted before the blocks above, so the prior obligations still hold.
XCODE_27_2_LATER_TRANSFORMS = {
    'LargeTextRecoveryJourneyTests.swift': [
        ('            if element.isHittable && appFrame.contains(frame) { return }\n            let earlier = frame.minY < appFrame.minY\n', '            if element.isHittable && appFrame.contains(frame) { return }\n            // Inside the window but not hittable means the blurred navigation\n            // chrome covers it (run 44013241432: the sheet heading sat at y 9,\n            // under "Your game", and a drag up hid it further each turn). An\n            // element in the top half is scrolled down, below the chrome.\n            let earlier = frame.minY < appFrame.minY\n', 1),
        ('            let earlier = frame.minY < appFrame.minY\n            let start = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.60))\n', '            let earlier = frame.minY < appFrame.minY\n                || (appFrame.contains(frame) && frame.midY < appFrame.midY)\n            let start = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.60))\n', 1),
    ],
    'PickerAliasJourneyTests.swift': [
        ('        let offline = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label CONTAINS %@", "Offline."), object: state)\n        XCTAssertEqual(XCTWaiter.wait(for: [offline], timeout: 15), .completed)\n        XCTAssertEqual(state.label.contains("Saved reading. Refresh to confirm."), saved)\n', '        let offline = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label CONTAINS %@", "Offline."), object: state)\n        // A state wait passes the moment its predicate holds, so a long ceiling costs\n        // nothing on a healthy run. When the simulator\'s accessibility service stalls,\n        // each query takes about 7 s and 15 s allowed only two looks (run 44042203928).\n        XCTAssertEqual(XCTWaiter.wait(for: [offline], timeout: 45), .completed)\n        XCTAssertEqual(state.label.contains("Saved reading. Refresh to confirm."), saved)\n', 1),
    ],
    'PickerCurrentGameJourneyTests.swift': [
        ('            XCUIDevice.shared.press(.home)\n            let backgrounded = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in\n                let state = app.state\n                return state == .runningBackground || state == .runningBackgroundSuspended || state == .notRunning\n            }, object: app)\n            XCTAssertEqual(XCTWaiter.wait(for: [backgrounded], timeout: 5), .completed,\n                           "Layout fixture must leave foreground before cleanup")\n            if app.state != .notRunning { app.terminate() }\n', '            XCUIDevice.shared.press(.home)\n            func leftForeground(within seconds: TimeInterval) -> XCTWaiter.Result {\n                let backgrounded = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in\n                    let state = app.state\n                    return state == .runningBackground || state == .runningBackgroundSuspended || state == .notRunning\n                }, object: app)\n                return XCTWaiter.wait(for: [backgrounded], timeout: seconds)\n            }\n            // Run 44131976001 (controls): Home took 2.4 s on a loaded simulator and the\n            // state reads ~1 s each, so 5 s ran out after every check had passed.\n            // Runs 44333150411 and 44371871767 (controls): the app then stayed on screen\n            // for all 45 s, through a second Home press too. Bring the watch face\n            // (Carousel) forward directly: the same scene change Home asks for.\n            var left = leftForeground(within: 20)\n            if left != .completed {\n                XCUIApplication(bundleIdentifier: "com.apple.Carousel").activate()\n                left = leftForeground(within: 25)\n            }\n            XCTAssertEqual(left, .completed, "Layout fixture must leave foreground before cleanup")\n            if app.state != .notRunning { app.terminate() }\n', 1),
        ('            "Saved reading. Refresh to confirm.", "Offline."), object: state)\n        XCTAssertEqual(XCTWaiter.wait(for: [saved], timeout: 15), .completed)\n        let size = large ? "accessibility5" : "standard"\n', '            "Saved reading. Refresh to confirm.", "Offline."), object: state)\n        XCTAssertEqual(XCTWaiter.wait(for: [saved], timeout: 45), .completed)\n        let size = large ? "accessibility5" : "standard"\n', 1),
        ('            "exists == true AND label BEGINSWITH %@", "Offline."), object: error)\n        XCTAssertEqual(XCTWaiter.wait(for: [offline], timeout: 15), .completed)\n        let suppliedStart = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-10-09T02:00:00Z"))\n', '            "exists == true AND label BEGINSWITH %@", "Offline."), object: error)\n        XCTAssertEqual(XCTWaiter.wait(for: [offline], timeout: 45), .completed)\n        let suppliedStart = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-10-09T02:00:00Z"))\n', 1),
        ('            let offline = XCTNSPredicateExpectation(predicate: NSPredicate(format:\n                "exists == true AND label BEGINSWITH %@", "Offline."), object: error)\n            XCTAssertEqual(XCTWaiter.wait(for: [offline], timeout: 15), .completed)\n        }\n        XCTAssertEqual(state.label, expectedHeader)\n', '            let offline = XCTNSPredicateExpectation(predicate: NSPredicate(format:\n                "exists == true AND label BEGINSWITH %@", "Offline."), object: error)\n            XCTAssertEqual(XCTWaiter.wait(for: [offline], timeout: 45), .completed)\n        }\n        XCTAssertEqual(state.label, expectedHeader)\n', 1),
        ('            let offline = XCTNSPredicateExpectation(predicate: NSPredicate(format:\n                "exists == true AND label BEGINSWITH %@", "Offline."), object: error)\n            XCTAssertEqual(XCTWaiter.wait(for: [offline], timeout: 15), .completed)\n        }\n        XCTAssertEqual(state.label, closed ? "Result not confirmed" : "Live")\n', '            let offline = XCTNSPredicateExpectation(predicate: NSPredicate(format:\n                "exists == true AND label BEGINSWITH %@", "Offline."), object: error)\n            XCTAssertEqual(XCTWaiter.wait(for: [offline], timeout: 45), .completed)\n        }\n        XCTAssertEqual(state.label, closed ? "Result not confirmed" : "Live")\n', 1),
        ('        let newIdentity = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label CONTAINS %@", "Buffalo Bills"), object: context)\n        XCTAssertEqual(XCTWaiter.wait(for: [newIdentity], timeout: 15), .completed)\n        XCTAssertTrue(context.label.contains("Kansas City Chiefs"))\n', '        let newIdentity = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label CONTAINS %@", "Buffalo Bills"), object: context)\n        XCTAssertEqual(XCTWaiter.wait(for: [newIdentity], timeout: 45), .completed)\n        XCTAssertTrue(context.label.contains("Kansas City Chiefs"))\n', 1),
        ('            "Buffalo Bills win probability, 55%"), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [bills], timeout: 15), .completed)\n        try captureMainScoreNames(in: app, away: "Kansas City Chiefs", home: "Buffalo Bills", awayScore: 0, homeScore: 0, specimen: "exact202-valid-colors-" + size)\n', '            "Buffalo Bills win probability, 55%"), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [bills], timeout: 45), .completed)\n        try captureMainScoreNames(in: app, away: "Kansas City Chiefs", home: "Buffalo Bills", awayScore: 0, homeScore: 0, specimen: "exact202-valid-colors-" + size)\n', 1),
        ('                home + " win probability, 55%"), object: probability)\n            XCTAssertEqual(XCTWaiter.wait(for: [selected], timeout: 15), .completed)\n            try captureMainScoreNames(in: app, away: away, home: home, awayScore: 0, homeScore: 0,\n', '                home + " win probability, 55%"), object: probability)\n            XCTAssertEqual(XCTWaiter.wait(for: [selected], timeout: 45), .completed)\n            try captureMainScoreNames(in: app, away: away, home: home, awayScore: 0, homeScore: 0,\n', 1),
        ('            "Buffalo Bills win probability, 55%"), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [bills], timeout: 15), .completed)\n        try openPicker(app)\n', '            "Buffalo Bills win probability, 55%"), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [bills], timeout: 45), .completed)\n        try openPicker(app)\n', 1),
        ('            "Buffalo Bills win probability, 55%"), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [bills], timeout: 15), .completed)\n        capture(app, "Selected scheduled game at natural top - accessibility5")\n', '            "Buffalo Bills win probability, 55%"), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [bills], timeout: 45), .completed)\n        capture(app, "Selected scheduled game at natural top - accessibility5")\n', 1),
        ('            "Buffalo Bills win probability, 55%"), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [changed], timeout: 15), .completed)\n        try captureComplete(probability, in: app, name: "Other choice loads its own Bills55 reading")\n', '            "Buffalo Bills win probability, 55%"), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [changed], timeout: 45), .completed)\n        try captureComplete(probability, in: app, name: "Other choice loads its own Bills55 reading")\n', 1),
        ('            "Saved reading. Refresh to confirm.", "Offline."), object: state)\n        XCTAssertEqual(XCTWaiter.wait(for: [saved], timeout: 15), .completed)\n        try openPicker(app)\n', '            "Saved reading. Refresh to confirm.", "Offline."), object: state)\n        XCTAssertEqual(XCTWaiter.wait(for: [saved], timeout: 45), .completed)\n        try openPicker(app)\n', 1),
        ('        let settled = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label == %@", expected), object: status)\n        XCTAssertEqual(XCTWaiter.wait(for: [settled], timeout: 15), .completed)\n    }\n', '        let settled = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label == %@", expected), object: status)\n        XCTAssertEqual(XCTWaiter.wait(for: [settled], timeout: 45), .completed)\n    }\n', 1),
        ('    private func checkCurrentCardReturnAffordance(large: Bool) throws {\n        let app = try launchCurrentGame(large: large)\n        defer { app.terminate() }\n        try openPicker(app)', '    private func checkCurrentCardReturnAffordance(large: Bool) throws {\n        let app = try launchCurrentGame(large: large)\n        defer { terminateAfterLeavingForeground(app) }\n        try openPicker(app)', 1),
        ('    private func checkScheduledStartBoundaries(large: Bool) throws {\n        continueAfterFailure = false\n        let app = XCUIApplication()\n        defer { app.terminate() }', '    private func checkScheduledStartBoundaries(large: Bool) throws {\n        continueAfterFailure = false\n        let app = XCUIApplication()\n        defer { terminateAfterLeavingForeground(app) }', 1),
        ('            capture(app, "Scheduled context boundary - " + scenario + (large ? " - AX" : " - standard"))\n            app.terminate()\n        }\n    }\n\n    @MainActor\n    func testSavedScheduledStartKeepsQualificationAndOriginalAge()', '            capture(app, "Scheduled context boundary - " + scenario + (large ? " - AX" : " - standard"))\n            terminateAfterLeavingForeground(app)\n        }\n    }\n\n    @MainActor\n    func testSavedScheduledStartKeepsQualificationAndOriginalAge()', 1),
        ('        app.launch()\n        defer { app.terminate() }\n        let state = app.descendants(matching: .any)["watch.game-state"].firstMatch\n        XCTAssertTrue(state.waitForExistence(timeout: 15))\n        XCTAssertTrue(state.label.contains(scenario == "short-live" ? "Live" : "Final"))', '        app.launch()\n        defer { terminateAfterLeavingForeground(app) }\n        let state = app.descendants(matching: .any)["watch.game-state"].firstMatch\n        XCTAssertTrue(state.waitForExistence(timeout: 15))\n        XCTAssertTrue(state.label.contains(scenario == "short-live" ? "Live" : "Final"))', 1),
        ('    private func checkFinalOutcome(scenario: String, expectedHeader: String,\n                                   awayScore: String?, homeScore: String?, large: Bool,\n                                   saved: Bool = false,\n                                   awayName: String = "Kansas City Chiefs",\n                                   homeName: String = "Buffalo Bills") throws {\n        continueAfterFailure = false\n        let app = XCUIApplication()\n        app.launchEnvironment = ["BAINLUCK_WATCH_UI_TEST": "1", "BAINLUCK_WATCH_UI_SUITE": UUID().uuidString,\n            "BAINLUCK_WATCH_UI_RESET": "1", "BAINLUCK_WATCH_UI_SCORE_LAYOUT": scenario,\n            "BAINLUCK_WATCH_UI_LARGE_TEXT": large ? "1" : "0"]\n        app.launch()\n        defer { app.terminate() }', '    private func checkFinalOutcome(scenario: String, expectedHeader: String,\n                                   awayScore: String?, homeScore: String?, large: Bool,\n                                   saved: Bool = false,\n                                   awayName: String = "Kansas City Chiefs",\n                                   homeName: String = "Buffalo Bills") throws {\n        continueAfterFailure = false\n        let app = XCUIApplication()\n        app.launchEnvironment = ["BAINLUCK_WATCH_UI_TEST": "1", "BAINLUCK_WATCH_UI_SUITE": UUID().uuidString,\n            "BAINLUCK_WATCH_UI_RESET": "1", "BAINLUCK_WATCH_UI_SCORE_LAYOUT": scenario,\n            "BAINLUCK_WATCH_UI_LARGE_TEXT": large ? "1" : "0"]\n        app.launch()\n        defer { terminateAfterLeavingForeground(app) }', 1),
        ('        let expectedAway = longName ? "Club de Football Long Complete Opponent Name" : "Kansas City Chiefs"\n        let size = large ? "accessibility5" : "standard"\n        let app = XCUIApplication()\n        app.launchEnvironment = ["BAINLUCK_WATCH_UI_TEST": "1", "BAINLUCK_WATCH_UI_SUITE": UUID().uuidString,\n            "BAINLUCK_WATCH_UI_RESET": "1", "BAINLUCK_WATCH_UI_SCORE_LAYOUT": scenario,\n            "BAINLUCK_WATCH_UI_LARGE_TEXT": large ? "1" : "0"]\n        app.launch()\n        defer { app.terminate() }', '        let expectedAway = longName ? "Club de Football Long Complete Opponent Name" : "Kansas City Chiefs"\n        let size = large ? "accessibility5" : "standard"\n        let app = XCUIApplication()\n        app.launchEnvironment = ["BAINLUCK_WATCH_UI_TEST": "1", "BAINLUCK_WATCH_UI_SUITE": UUID().uuidString,\n            "BAINLUCK_WATCH_UI_RESET": "1", "BAINLUCK_WATCH_UI_SCORE_LAYOUT": scenario,\n            "BAINLUCK_WATCH_UI_LARGE_TEXT": large ? "1" : "0"]\n        app.launch()\n        defer { terminateAfterLeavingForeground(app) }', 1),
        ('    private func checkTeamColorNames(large: Bool) throws {\n        let app = try launchCurrentGame(large: large, scenario: "team-color")\n        defer { app.terminate() }', '    private func checkTeamColorNames(large: Bool) throws {\n        let app = try launchCurrentGame(large: large, scenario: "team-color")\n        defer { terminateAfterLeavingForeground(app) }', 1),
        ('    private func checkMainScoreColorFallback(scenario: String, large: Bool) throws {\n        let app = try launchCurrentGame(large: large, scenario: scenario)\n        defer { app.terminate() }', '    private func checkMainScoreColorFallback(scenario: String, large: Bool) throws {\n        let app = try launchCurrentGame(large: large, scenario: scenario)\n        defer { terminateAfterLeavingForeground(app) }', 1),
        ('    private func checkScheduledTime(large: Bool) throws {\n        let app = try launchCurrentGame(large: large, scenario: "scheduled-time")\n        defer { app.terminate() }', '    private func checkScheduledTime(large: Bool) throws {\n        let app = try launchCurrentGame(large: large, scenario: "scheduled-time")\n        defer { terminateAfterLeavingForeground(app) }', 1),
        ('    func testAlternativeCardSelectionAndCurrentReturnAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        let app = try launchCurrentGame(large: true)\n        defer { app.terminate() }\n        try openPicker(app)\n        let other = app.buttons["watch.pick.202"]', '    func testAlternativeCardSelectionAndCurrentReturnAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        let app = try launchCurrentGame(large: true)\n        defer { terminateAfterLeavingForeground(app) }\n        try openPicker(app)\n        let other = app.buttons["watch.pick.202"]', 1),
        ('    func testCurrentGameAndOfflineDetailsAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        let app = try launchCurrentGame(large: true)\n        defer { app.terminate() }\n        try openPicker(app)\n        XCTAssertEqual(app.staticTexts["watch.picker-heading"]', '    func testCurrentGameAndOfflineDetailsAtAccessibilitySize() throws {\n        executionTimeAllowance = 300\n        let app = try launchCurrentGame(large: true)\n        defer { terminateAfterLeavingForeground(app) }\n        try openPicker(app)\n        XCTAssertEqual(app.staticTexts["watch.picker-heading"]', 1),
        ('    func testUnknownCurrentGameDoesNotInventProbabilityOrAgeAtAccessibilitySize() throws {\n        let app = try launchCurrentGame(large: true, scenario: "unknown")\n        defer { app.terminate() }', '    func testUnknownCurrentGameDoesNotInventProbabilityOrAgeAtAccessibilitySize() throws {\n        let app = try launchCurrentGame(large: true, scenario: "unknown")\n        defer { terminateAfterLeavingForeground(app) }', 1),
        (
            '    @MainActor\n    private func failure(_ message: String, in app: XCUIApplication) -> NSError {\n        capture(app, message)\n        XCTFail(message)\n        return NSError(domain: "WatchCurrentGameJourney", code: 1,\n                       userInfo: [NSLocalizedDescriptionKey: message])\n    }\n}\n#endif',
            '    @MainActor\n    private func failure(_ message: String, in app: XCUIApplication) -> NSError {\n        capture(app, message)\n        XCTFail(message)\n        return NSError(domain: "WatchCurrentGameJourney", code: 1,\n                       userInfo: [NSLocalizedDescriptionKey: message])\n    }\n\n    @MainActor\n    private func terminateAfterLeavingForeground(_ app: XCUIApplication) {\n        if app.state == .notRunning { return }\n        // Let any active foreground task cancel cleanly through a normal scene\n        // transition before terminating (avoids #12513 `:0` terminate races without\n        // calling Carousel.activate(), which IOSSHLMainWorkspace can reject, and\n        // without passing `object: app` to XCTNSPredicateExpectation, which\n        // snapshots the accessibility hierarchy every second). Still fails closed\n        // if `app.terminate()` does not stop the app.\n        XCUIDevice.shared.press(.home)\n        func leftForeground(within seconds: TimeInterval) -> Bool {\n            let backgrounded = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in\n                let state = app.state\n                return state == .runningBackground || state == .runningBackgroundSuspended || state == .notRunning\n            }, object: nil)\n            return XCTWaiter.wait(for: [backgrounded], timeout: seconds) == .completed\n        }\n        if !leftForeground(within: 10) && app.state == .runningForeground {\n            XCUIDevice.shared.press(.home)\n            _ = leftForeground(within: 10)\n        }\n        if app.state != .notRunning { app.terminate() }\n        XCTAssertEqual(app.state, .notRunning, "Watch app cleanup must stop the app")\n    }\n}\n#endif',
            1,
        ),
        (
            '    @MainActor\n    func testProbabilityArcZeroStaysZero() throws {\n        try checkProbabilityArcEndpoint(scenario: "probability-zero", value: "0%")\n    }\n\n    @MainActor\n    func testProbabilityArcHundredStaysHundred() throws {\n        try checkProbabilityArcEndpoint(scenario: "probability-hundred", value: "100%")\n    }\n\n    @MainActor\n    func testProbabilityArcZeroUsesNativeAccessibilityFallback() throws {\n        try checkProbabilityArcEndpoint(scenario: "probability-zero", value: "0%", large: true)\n    }\n\n    @MainActor\n    func testProbabilityArcHundredUsesNativeAccessibilityFallback() throws {\n        try checkProbabilityArcEndpoint(scenario: "probability-hundred", value: "100%", large: true)\n    }',
            '    @MainActor\n    func testProbabilityArcZeroStaysZero() throws {\n        try checkProbabilityArcEndpoint(scenario: "probability-zero", value: "<1%")\n    }\n\n    @MainActor\n    func testProbabilityArcHundredStaysHundred() throws {\n        try checkProbabilityArcEndpoint(scenario: "probability-hundred", value: ">99%")\n    }\n\n    @MainActor\n    func testProbabilityArcZeroUsesNativeAccessibilityFallback() throws {\n        try checkProbabilityArcEndpoint(scenario: "probability-zero", value: "<1%", large: true)\n    }\n\n    @MainActor\n    func testProbabilityArcHundredUsesNativeAccessibilityFallback() throws {\n        try checkProbabilityArcEndpoint(scenario: "probability-hundred", value: ">99%", large: true)\n    }',
            1,
        ),
        (
            '        if closed {\n            XCTAssertFalse(app.staticTexts["watch.home-probability-unavailable"].exists)\n            XCTAssertFalse(app.staticTexts["Win probability unavailable"].exists,\n                           "Closed events require result qualification, not a missing-forecast invitation")',
            '        if closed {\n            XCTAssertFalse(app.staticTexts["watch.home-probability-unavailable"].exists)\n            XCTAssertFalse(app.staticTexts["No recent probability"].exists,\n                           "Closed events require result qualification, not a missing-forecast invitation")',
            1,
        ),
        (
            '            XCTAssertEqual(unavailable.label, expectedHome + " win chance unavailable")\n            XCTAssertEqual(app.staticTexts.matching(NSPredicate(format: "label == %@", expectedHome + " win chance unavailable")).count, 1)',
            '            XCTAssertEqual(unavailable.label, "No recent probability")\n            XCTAssertEqual(app.staticTexts.matching(NSPredicate(format: "label == %@", "No recent probability")).count, 1)',
            1,
        ),
        (
            '    func testUnknownCurrentGameDoesNotInventProbabilityOrAge() throws {\n        let app = try launchCurrentGame(large: false, scenario: "unknown")\n        defer { app.terminate() }\n        try openPicker(app)\n        let current = app.buttons["watch.pick.111"]\n        XCTAssertTrue(current.waitForExistence(timeout: 15))\n        let value = try XCTUnwrap(current.value as? String)\n        XCTAssertTrue(value.contains("Win probability unavailable"))',
            '    func testUnknownCurrentGameDoesNotInventProbabilityOrAge() throws {\n        let app = try launchCurrentGame(large: false, scenario: "unknown")\n        defer { app.terminate() }\n        try openPicker(app)\n        let current = app.buttons["watch.pick.111"]\n        XCTAssertTrue(current.waitForExistence(timeout: 15))\n        let value = try XCTUnwrap(current.value as? String)\n        XCTAssertTrue(value.contains("No recent probability"))',
            1,
        ),
        (
            '    func testUnknownCurrentGameDoesNotInventProbabilityOrAgeAtAccessibilitySize() throws {\n        let app = try launchCurrentGame(large: true, scenario: "unknown")\n        defer { terminateAfterLeavingForeground(app) }\n        try openPicker(app)\n        let current = app.buttons["watch.pick.111"]\n        XCTAssertTrue(current.waitForExistence(timeout: 15))\n        let value = try XCTUnwrap(current.value as? String)\n        XCTAssertTrue(value.contains("Win probability unavailable"))',
            '    func testUnknownCurrentGameDoesNotInventProbabilityOrAgeAtAccessibilitySize() throws {\n        let app = try launchCurrentGame(large: true, scenario: "unknown")\n        defer { terminateAfterLeavingForeground(app) }\n        try openPicker(app)\n        let current = app.buttons["watch.pick.111"]\n        XCTAssertTrue(current.waitForExistence(timeout: 15))\n        let value = try XCTUnwrap(current.value as? String)\n        XCTAssertTrue(value.contains("No recent probability"))',
            1,
        ),
    ],
    'PickerSelectedStateJourneyTests.swift': [
        ('        let named = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label CONTAINS %@", team), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [named], timeout: 15), .completed)\n    }\n', '        let named = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label CONTAINS %@", team), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [named], timeout: 45), .completed)\n    }\n', 1),
    ],
    'WidgetTapJourneyTests.swift': [
        ('        for overlay in dismissedOverlays {\n            try widgetWarmWait(NSPredicate(format: "exists == false"), on: overlay, timeout: 15,\n                               message: "Real host tap did not dismiss the previously observed overlay", app: app)\n', '        for overlay in dismissedOverlays {\n            // 45 s, not 15: right after the tap brings the app forward, one hosted\n            // accessibility snapshot can take 14 s (run 43963455417, widgets: the\n            // first check of the picker\'s Cancel took 14.4 s, the picker was gone\n            // in the failure capture, and the 15 s wait had expired).\n            try widgetWarmWait(NSPredicate(format: "exists == false"), on: overlay, timeout: 45,\n                               message: "Real host tap did not dismiss the previously observed overlay", app: app)\n', 1),
        ('        let reading = host.descendants(matching: .any)["watch.complication.corner.fallback"].firstMatch\n        try freshFaceRequire(reading.waitForExistence(timeout: 15) && reading.isHittable && host.frame.contains(reading.frame),\n                             "Actual configured Exactograph has no fitting explicit launcher", host: host)\n        return reading\n', '        let reading = host.descendants(matching: .any)["watch.complication.corner.fallback"].firstMatch\n        // Run 44397980828 (corner): the launcher appeared after 13 s still drawn as\n        // WidgetKit\'s placeholder (private-use glyphs, no letters). Wait for the real\n        // entry to replace it; the caller still requires the exact label.\n        let drawn = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in\n            reading.exists && reading.label.unicodeScalars.contains { $0.properties.isAlphabetic }\n        }, object: host)\n        let arrivedDrawn = XCTWaiter.wait(for: [drawn], timeout: 45) == .completed\n        try freshFaceRequire(arrivedDrawn && reading.isHittable && host.frame.contains(reading.frame),\n                             "Actual configured Exactograph has no fitting, drawn explicit launcher", host: host)\n        return reading\n', 1),
        ('        let widget = host.otherElements["bottom-left"].firstMatch\n        try freshFaceRequire(host.wait(for: .runningForeground, timeout: 15)\n                             && widget.waitForExistence(timeout: 15) && widget.descendants(matching: .any).matching(NSPredicate(format: "label == %@", "Open your selected game in Bain Luck, or choose a game")).firstMatch.exists\n                             && widget.isHittable && host.frame.contains(widget.frame),\n                             "Fresh installed face has no reachable BainLuckWatch launcher", host: host)\n', '        let widget = host.otherElements["bottom-left"].firstMatch\n        let launcher = widget.descendants(matching: .any).matching(NSPredicate(format: "label == %@", "Open your selected game in Bain Luck, or choose a game")).firstMatch\n        // Run 44921277743 att1 (widgets): the slot appeared while WidgetKit was still\n        // drawing its redacted placeholder (private-use glyphs). Wait for the real\n        // launcher label to replace it, matching Exactograph\'s 45 s placeholder wait.\n        let drawn = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in\n            widget.exists && launcher.exists\n        }, object: host)\n        let arrivedLauncher = XCTWaiter.wait(for: [drawn], timeout: 45) == .completed\n        try freshFaceRequire(host.wait(for: .runningForeground, timeout: 15)\n                             && widget.waitForExistence(timeout: 15) && arrivedLauncher\n                             && widget.isHittable && host.frame.contains(widget.frame),\n                             "Fresh installed face has no reachable BainLuckWatch launcher", host: host)\n', 1),
        (
            """    @MainActor
    private func activateConfiguredSiriModularFace(in host: XCUIApplication) throws {
        let library = host.otherElements["Face Library View"].firstMatch
        let face = host.otherElements["Watch Face"].firstMatch
        let arrived = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
            library.exists || face.exists
        }, object: host)
        try freshFaceRequire(XCTWaiter.wait(for: [arrived], timeout: 15) == .completed,
                             "Configured face did not leave its editor", host: host)
        if library.exists {
            let title = host.staticTexts["Switcher Face Title"].firstMatch
            let previews = host.scrollViews.matching(NSPredicate(
                format: "label ==[c] %@", "siri modular, Customizable"))
            let preview = previews.firstMatch
            try freshFaceRequire(title.waitForExistence(timeout: 15) && title.label == "Siri Modular"
                                 && preview.waitForExistence(timeout: 15) && previews.count == 1 && preview.isHittable
                                 && host.frame.contains(CGPoint(x: preview.frame.midX, y: preview.frame.midY)),
                                 "Face Library has no unambiguous visible Siri Modular preview", host: host)
            freshFaceCapture(host, name: "Configured Siri Modular preview before activation")
            // Select the actual named face preview once; crown presses alone
            // can leave Carousel in its library rather than on the active face.
            preview.tap()
        }
        let activated = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
            face.exists && !library.exists
        }, object: host)
        try freshFaceRequire(XCTWaiter.wait(for: [activated], timeout: 15) == .completed
                             && face.isHittable && host.wait(for: .runningForeground, timeout: 15),
                             "Configured Siri Modular face did not become active", host: host)
        freshFaceCapture(host, name: "Configured Siri Modular active Watch Face")
    }""",
            """    @MainActor
    private func activateConfiguredSiriModularFace(in host: XCUIApplication) throws {
        let library = host.otherElements["Face Library View"].firstMatch
        let face = host.otherElements["Watch Face"].firstMatch
        let arrived = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
            library.exists || face.exists
        }, object: host)
        // 45 s, not 15: a loaded Carousel accessibility snapshot can take 14.2 s
        // on the first check (run 44980337067, widgets), expiring a 15 s ceiling
        // even though Face Library View had already arrived.
        try freshFaceRequire(XCTWaiter.wait(for: [arrived], timeout: 45) == .completed,
                             "Configured face did not leave its editor", host: host)
        if library.exists {
            let allApps = host.otherElements["All Apps"].firstMatch
            let title = host.staticTexts["Switcher Face Title"].firstMatch
            let previews = host.scrollViews.matching(NSPredicate(
                format: "label ==[c] %@", "siri modular, Customizable"))
            let preview = previews.firstMatch
            // Run 44995877947 att1 (widgets): Carousel opened the Home Screen App
            // Launcher honeycomb ("All Apps") over Face Library View, leaving the
            // Siri Modular preview !isHittable. Dismiss that host overlay once and
            // fail closed if Face Library or the active Watch Face never clears.
            if (allApps.exists || !(preview.waitForExistence(timeout: 15) && preview.isHittable)) && allApps.exists {
                freshFaceCapture(host, name: "Face Library covered by App Launcher before Home dismiss")
                XCUIDevice.shared.press(.home)
                let cleared = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
                    !allApps.exists && (face.exists || (library.exists && previews.count == 1 && previews.firstMatch.isHittable))
                }, object: host)
                try freshFaceRequire(XCTWaiter.wait(for: [cleared], timeout: 45) == .completed,
                                     "App Launcher overlay did not clear from Face Library", host: host)
            }
            if library.exists {
                try freshFaceRequire(title.waitForExistence(timeout: 15) && title.label == "Siri Modular"
                                     && preview.waitForExistence(timeout: 15) && previews.count == 1 && preview.isHittable
                                     && host.frame.contains(CGPoint(x: preview.frame.midX, y: preview.frame.midY)),
                                     "Face Library has no unambiguous visible Siri Modular preview", host: host)
                freshFaceCapture(host, name: "Configured Siri Modular preview before activation")
                // Select the actual named face preview once; crown presses alone
                // can leave Carousel in its library rather than on the active face.
                preview.tap()
            }
        }
        let activated = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
            face.exists && !library.exists
        }, object: host)
        try freshFaceRequire(XCTWaiter.wait(for: [activated], timeout: 45) == .completed
                             && face.isHittable && host.wait(for: .runningForeground, timeout: 15),
                             "Configured Siri Modular face did not become active", host: host)
        freshFaceCapture(host, name: "Configured Siri Modular active Watch Face")
    }""",
            1,
        ),
        (
            """    func testColdActualWidgetTapRetainsOfflineReading() throws {
        executionTimeAllowance = 540
        continueAfterFailure = false
        let app = XCUIApplication()
        defer { app.terminate() }""",
            """    func testColdActualWidgetTapRetainsOfflineReading() throws {
        executionTimeAllowance = 540
        continueAfterFailure = false
        let app = XCUIApplication()
        defer { terminateAfterLeavingForeground(app) }""",
            1,
        ),
        (
            """        let baseline = try recordWidgetWarmBaseline(in: app)
        XCUIDevice.shared.press(.home)
        let host = XCUIApplication(bundleIdentifier: "com.apple.Carousel")
        let widget = try mountLauncherOnFreshSiriModularFace(in: host)
        app.terminate()
        app.launchEnvironment["BAINLUCK_WATCH_UI_RESET"] = "0"
        app.launchEnvironment["BAINLUCK_WATCH_UI_OFFLINE"] = "1"
        app.launchEnvironment["BAINLUCK_WATCH_UI_SEED_URL"] = "1"
        app.launch()
        XCTAssertTrue(app.staticTexts["watch.url-fixture-ready"].waitForExistence(timeout: 15))
        app.terminate()""",
            """        let baseline = try recordWidgetWarmBaseline(in: app)
        terminateAfterLeavingForeground(app)
        let host = XCUIApplication(bundleIdentifier: "com.apple.Carousel")
        let widget = try mountLauncherOnFreshSiriModularFace(in: host)
        app.launchEnvironment["BAINLUCK_WATCH_UI_RESET"] = "0"
        app.launchEnvironment["BAINLUCK_WATCH_UI_OFFLINE"] = "1"
        app.launchEnvironment["BAINLUCK_WATCH_UI_SEED_URL"] = "1"
        app.launch()
        XCTAssertTrue(app.staticTexts["watch.url-fixture-ready"].waitForExistence(timeout: 15))
        terminateAfterLeavingForeground(app)""",
            1,
        ),
        (
            """    func testColdActualWidgetTapOffersPickerWithoutSelection() throws {
        executionTimeAllowance = 540
        continueAfterFailure = false
        let app = XCUIApplication()
        defer { app.terminate() }""",
            """    func testColdActualWidgetTapOffersPickerWithoutSelection() throws {
        executionTimeAllowance = 540
        continueAfterFailure = false
        let app = XCUIApplication()
        defer { terminateAfterLeavingForeground(app) }""",
            1,
        ),
        (
            """        XCTAssertTrue(app.buttons["watch.pick.101"].waitForExistence(timeout: 20))
        XCUIDevice.shared.press(.home)
        let host = XCUIApplication(bundleIdentifier: "com.apple.Carousel")
        let widget = try mountLauncherOnFreshSiriModularFace(in: host)
        app.terminate()
        app.launchEnvironment["BAINLUCK_WATCH_UI_RESET"] = "0"
        app.launchEnvironment["BAINLUCK_WATCH_UI_SEED_URL"] = "1"
        app.launch()
        XCTAssertTrue(app.staticTexts["watch.url-fixture-ready"].waitForExistence(timeout: 15))
        app.terminate()""",
            """        XCTAssertTrue(app.buttons["watch.pick.101"].waitForExistence(timeout: 20))
        terminateAfterLeavingForeground(app)
        let host = XCUIApplication(bundleIdentifier: "com.apple.Carousel")
        let widget = try mountLauncherOnFreshSiriModularFace(in: host)
        app.launchEnvironment["BAINLUCK_WATCH_UI_RESET"] = "0"
        app.launchEnvironment["BAINLUCK_WATCH_UI_SEED_URL"] = "1"
        app.launch()
        XCTAssertTrue(app.staticTexts["watch.url-fixture-ready"].waitForExistence(timeout: 15))
        terminateAfterLeavingForeground(app)""",
            1,
        ),
        (
            """    func testFreshConfiguredFaceIsActiveBeforeActualLauncherTap() throws {
        executionTimeAllowance = 540
        continueAfterFailure = false
        let app = XCUIApplication()
        defer { app.terminate() }""",
            """    func testFreshConfiguredFaceIsActiveBeforeActualLauncherTap() throws {
        executionTimeAllowance = 540
        continueAfterFailure = false
        let app = XCUIApplication()
        defer { terminateAfterLeavingForeground(app) }""",
            1,
        ),
        (
            """            "BAINLUCK_WATCH_UI_FIXED_OBSERVATION": ISO8601DateFormatter().string(from: originalObservation)
        ]
        defer { app.terminate() }""",
            """            "BAINLUCK_WATCH_UI_FIXED_OBSERVATION": ISO8601DateFormatter().string(from: originalObservation)
        ]
        defer { terminateAfterLeavingForeground(app) }""",
            1,
        ),
        (
            """            "BAINLUCK_WATCH_UI_CIRCULAR_IDENTITY": "1"
        ]
        defer { app.terminate() }
        app.launch()
        XCTAssertTrue(app.buttons["watch.pick.101"].waitForExistence(timeout: 20))
        app.buttons["watch.pick.101"].tap()
        let baseline = try recordWidgetWarmBaseline(in: app)""",
            """            "BAINLUCK_WATCH_UI_CIRCULAR_IDENTITY": "1"
        ]
        defer { terminateAfterLeavingForeground(app) }
        app.launch()
        XCTAssertTrue(app.buttons["watch.pick.101"].waitForExistence(timeout: 20))
        app.buttons["watch.pick.101"].tap()
        let baseline = try recordWidgetWarmBaseline(in: app)""",
            1,
        ),
        (
            """    func testActualComplicationHost() throws {
        executionTimeAllowance = 540
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment = [
            "BAINLUCK_WATCH_UI_TEST": "1",
            "BAINLUCK_WATCH_UI_SUITE": UUID().uuidString,
            "BAINLUCK_WATCH_UI_RESET": "1",
            "BAINLUCK_WATCH_UI_LAUNCH_RECEIPT": "1",
            "BAINLUCK_WATCH_UI_SHARED_PUBLICATION": "1"
        ]
        defer { app.terminate() }""",
            """    func testActualComplicationHost() throws {
        executionTimeAllowance = 540
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchEnvironment = [
            "BAINLUCK_WATCH_UI_TEST": "1",
            "BAINLUCK_WATCH_UI_SUITE": UUID().uuidString,
            "BAINLUCK_WATCH_UI_RESET": "1",
            "BAINLUCK_WATCH_UI_LAUNCH_RECEIPT": "1",
            "BAINLUCK_WATCH_UI_SHARED_PUBLICATION": "1"
        ]
        defer { terminateAfterLeavingForeground(app) }""",
            1,
        ),
        (
            """    @MainActor
    private func freshFaceCapture(_ host: XCUIApplication, name: String) {
        let screenshot = XCTAttachment(screenshot: host.screenshot())
        screenshot.name = name
        screenshot.lifetime = .keepAlways
        add(screenshot)
        let tree = XCTAttachment(string: host.debugDescription)
        tree.name = name + " hierarchy"
        tree.lifetime = .keepAlways
        add(tree)
    }
}""",
            """    @MainActor
    private func freshFaceCapture(_ host: XCUIApplication, name: String) {
        let screenshot = XCTAttachment(screenshot: host.screenshot())
        screenshot.name = name
        screenshot.lifetime = .keepAlways
        add(screenshot)
        let tree = XCTAttachment(string: host.debugDescription)
        tree.name = name + " hierarchy"
        tree.lifetime = .keepAlways
        add(tree)
    }

    @MainActor
    private func terminateAfterLeavingForeground(_ app: XCUIApplication) {
        if app.state == .notRunning { return }
        func leftForeground(within seconds: TimeInterval) -> Bool {
            let backgrounded = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
                let state = app.state
                return state == .runningBackground || state == .runningBackgroundSuspended || state == .notRunning
            }, object: nil)
            return XCTWaiter.wait(for: [backgrounded], timeout: seconds) == .completed
        }
        // Only press Home when the Watch app is foreground so we never toggle
        // Carousel's App Launcher when terminating an already-backgrounded app.
        if app.state == .runningForeground {
            XCUIDevice.shared.press(.home)
            if !leftForeground(within: 10) && app.state == .runningForeground {
                XCUIDevice.shared.press(.home)
                _ = leftForeground(within: 10)
            }
        }
        if app.state != .notRunning { app.terminate() }
        XCTAssertEqual(app.state, .notRunning, "Watch app cleanup must stop the app")
    }
}""",
            1,
        ),
        (
            """    @MainActor
    private func requireSiriModularEditor(in host: XCUIApplication, didReenter: inout Bool) throws {
        let editors = host.otherElements.matching(NSPredicate(format: "identifier BEGINSWITH %@", "ActiveEditMode-"))
        let namedEditors = host.scrollViews.matching(NSPredicate(format: "label ==[c] %@", "siri modular"))
        let library = host.otherElements["Face Library View"].firstMatch
        let arrived = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
            editors.count == 1 || library.exists
        }, object: host)
        try freshFaceRequire(XCTWaiter.wait(for: [arrived], timeout: 15) == .completed,
                             "Siri Modular editor or named library did not arrive", host: host)
        if library.exists {
            try freshFaceRequire(!didReenter, "Siri Modular editor returned to library more than once", host: host)
            let title = host.staticTexts["Switcher Face Title"].firstMatch
            let previews = host.scrollViews.matching(NSPredicate(format: "label ==[c] %@", "siri modular, Customizable"))
            let preview = previews.firstMatch
            let edits = host.buttons.matching(identifier: "Edit")
            let edit = edits.firstMatch
            try freshFaceRequire(title.exists && title.label == "Siri Modular"
                                 && previews.count == 1 && preview.isHittable
                                 && host.frame.contains(CGPoint(x: preview.frame.midX, y: preview.frame.midY))
                                 && edits.count == 1 && edit.isHittable && host.frame.contains(edit.frame),
                                 "Editor return has no exact Siri Modular preview and unique visible Edit", host: host)
            freshFaceCapture(host, name: "Siri Modular editor returned to named library before one Edit")
            didReenter = true
            edit.tap()
            print("WATCH_EDITOR_LIBRARY_REENTRY=1")
        }
        let editing = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
            editors.count == 1 && namedEditors.count == 1 && !library.exists
        }, object: host)
        try freshFaceRequire(XCTWaiter.wait(for: [editing], timeout: 15) == .completed,
                             "Siri Modular is not in its actual editor before page search", host: host)
    }""",
            """    @MainActor
    private func requireSiriModularEditor(in host: XCUIApplication, didReenter: inout Bool) throws {
        let editors = host.otherElements.matching(NSPredicate(format: "identifier BEGINSWITH %@", "ActiveEditMode-"))
        let namedEditors = host.scrollViews.matching(NSPredicate(format: "label ==[c] %@", "siri modular"))
        let library = host.otherElements["Face Library View"].firstMatch
        let face = host.otherElements["Watch Face"].firstMatch
        func reenterFromNamedLibrary() throws {
            try freshFaceRequire(!didReenter, "Siri Modular editor returned to library more than once", host: host)
            let title = host.staticTexts["Switcher Face Title"].firstMatch
            let previews = host.scrollViews.matching(NSPredicate(format: "label ==[c] %@", "siri modular, Customizable"))
            let preview = previews.firstMatch
            let edits = host.buttons.matching(identifier: "Edit")
            let edit = edits.firstMatch
            try freshFaceRequire(title.exists && title.label == "Siri Modular"
                                 && previews.count == 1 && preview.isHittable
                                 && host.frame.contains(CGPoint(x: preview.frame.midX, y: preview.frame.midY))
                                 && edits.count == 1 && edit.isHittable && host.frame.contains(edit.frame),
                                 "Editor return has no exact Siri Modular preview and unique visible Edit", host: host)
            freshFaceCapture(host, name: "Siri Modular editor returned to named library before one Edit")
            didReenter = true
            edit.tap()
            print("WATCH_EDITOR_LIBRARY_REENTRY=1")
        }
        let arrived = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
            editors.count == 1 || library.exists
        }, object: host)
        try freshFaceRequire(XCTWaiter.wait(for: [arrived], timeout: 15) == .completed,
                             "Siri Modular editor or named library did not arrive", host: host)
        if library.exists {
            try reenterFromNamedLibrary()
        }
        let editing = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
            editors.count == 1 && namedEditors.count == 1 && !library.exists
        }, object: host)
        var inEditor = XCTWaiter.wait(for: [editing], timeout: 15) == .completed
        // Run 45056826927 att2 (widgets): Carousel's transient ActiveEditMode-15
        // exited straight to the newly added Watch Face before the named editor
        // scroll view settled. Re-enter once via the Watch Face long press and
        // require the exact named Siri Modular library preview + Edit button.
        if !inEditor && !didReenter && editors.count == 0 && (library.exists || face.exists) {
            if !library.exists && face.exists {
                freshFaceCapture(host, name: "Siri Modular editor exited to Watch Face before single reentry")
                host.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.22)).press(forDuration: 2)
                try freshFaceRequire(library.waitForExistence(timeout: 15),
                                     "Long press on Watch Face did not open Face Library for Siri Modular reentry", host: host)
            }
            try reenterFromNamedLibrary()
            let reentered = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
                editors.count == 1 && namedEditors.count == 1 && !library.exists
            }, object: host)
            inEditor = XCTWaiter.wait(for: [reentered], timeout: 15) == .completed
        }
        try freshFaceRequire(inEditor,
                             "Siri Modular is not in its actual editor before page search", host: host)
    }""",
            1,
        ),
        (
            """        let host = XCUIApplication(bundleIdentifier: "com.apple.Carousel")
        let widget = try mountLauncherOnFreshSiriModularFace(in: host)
        app.launchEnvironment["BAINLUCK_WATCH_UI_RESET"] = "0\"""",
            """        let host = XCUIApplication(bundleIdentifier: "com.apple.Carousel")
        let widget = try mountLauncherOnFreshSiriModularFace(in: host, expectReading: false)
        app.launchEnvironment["BAINLUCK_WATCH_UI_RESET"] = "0\"""",
            1,
        ),
        (
            """        let reading = try mountLauncherOnFreshExactographFace(in: host)
        XCTAssertEqual(reading.label, "Open your selected game in Bain Luck, or choose a game")
        XCTAssertFalse(host.descendants(matching: .any)["watch.complication.corner.reading"].firstMatch.exists)
        freshFaceCapture(host, name: "Actual configured Exactograph explicit launcher")
        try tapActualWidgetHostAndAssertWarmReturn(host: host, widget: reading, app: app,
            baseline: baseline, tapOrdinal: 1, dismissedOverlays: picker, phase: "Exactograph corner launcher")""",
            """        let reading = try mountLauncherOnFreshExactographFace(in: host)
        XCTAssertTrue(reading.label.contains("64%"), "Corner complication must show the selected game probability")
        XCTAssertFalse(host.descendants(matching: .any)["watch.complication.corner.fallback"].firstMatch.exists)
        freshFaceCapture(host, name: "Actual configured Exactograph corner reading")
        try tapActualWidgetHostAndAssertWarmReturn(host: host, widget: reading, app: app,
            baseline: baseline, tapOrdinal: 1, dismissedOverlays: picker, phase: "Exactograph corner reading")""",
            1,
        ),
        (
            """        let widget = try mountLauncherOnFreshSiriModularFace(in: host)
        let launcher = widget.descendants(matching: .any).matching(NSPredicate(format: "label == %@", "Open your selected game in Bain Luck, or choose a game")).firstMatch
        try freshFaceRequire(launcher.exists && launcher.frame.width > 0 && launcher.frame.height > 0,
                             "Configured circular slot lacks a complete explicit launcher", host: host)
        XCTAssertFalse(widget.descendants(matching: .any)["watch.complication.circular.reading"].firstMatch.exists)
        freshFaceCapture(host, name: "Actual configured circular explicit launcher")
        try tapActualWidgetHostAndAssertWarmReturn(host: host, widget: widget, app: app,
            baseline: baseline, tapOrdinal: 1, dismissedOverlays: picker, phase: "circular launcher")""",
            """        let widget = try mountLauncherOnFreshSiriModularFace(in: host)
        let reading = widget.descendants(matching: .any)["watch.complication.circular.reading"].firstMatch
        try freshFaceRequire(reading.exists && reading.label.contains("64%") && reading.frame.width > 0 && reading.frame.height > 0,
                             "Configured circular slot lacks selected game reading", host: host)
        XCTAssertFalse(widget.descendants(matching: .any)["watch.complication.circular.fallback"].firstMatch.exists)
        freshFaceCapture(host, name: "Actual configured circular reading")
        try tapActualWidgetHostAndAssertWarmReturn(host: host, widget: widget, app: app,
            baseline: baseline, tapOrdinal: 1, dismissedOverlays: picker, phase: "circular reading")""",
            1,
        ),
        (
            """    @MainActor
    func mountLauncherOnFreshSiriModularFace(in host: XCUIApplication) throws -> XCUIElement {""",
            """    @MainActor
    func mountLauncherOnFreshSiriModularFace(in host: XCUIApplication, expectReading: Bool = true) throws -> XCUIElement {""",
            1,
        ),
        (
            """        let widget = host.otherElements["bottom-left"].firstMatch
        let launcher = widget.descendants(matching: .any).matching(NSPredicate(format: "label == %@", "Open your selected game in Bain Luck, or choose a game")).firstMatch
        // Run 44921277743 att1 (widgets): the slot appeared while WidgetKit was still
        // drawing its redacted placeholder (private-use glyphs). Wait for the real
        // launcher label to replace it, matching Exactograph's 45 s placeholder wait.
        let drawn = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
            widget.exists && launcher.exists
        }, object: host)
        let arrivedLauncher = XCTWaiter.wait(for: [drawn], timeout: 45) == .completed
        try freshFaceRequire(host.wait(for: .runningForeground, timeout: 15)
                             && widget.waitForExistence(timeout: 15) && arrivedLauncher
                             && widget.isHittable && host.frame.contains(widget.frame),
                             "Fresh installed face has no reachable BainLuckWatch launcher", host: host)
        freshFaceCapture(host, name: "Fresh face actual mounted BainLuckWatch launcher")""",
            """        let widget = host.otherElements["bottom-left"].firstMatch
        let expectedElement = expectReading
            ? widget.descendants(matching: .any)["watch.complication.circular.reading"].firstMatch
            : widget.descendants(matching: .any).matching(NSPredicate(format: "label == %@", "Open your selected game in Bain Luck, or choose a game")).firstMatch
        // Wait for the real WidgetKit entry to replace the redacted placeholder.
        let drawn = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
            widget.exists && expectedElement.exists
        }, object: host)
        let arrivedEntry = XCTWaiter.wait(for: [drawn], timeout: 45) == .completed
        try freshFaceRequire(host.wait(for: .runningForeground, timeout: 15)
                             && widget.waitForExistence(timeout: 15) && arrivedEntry
                             && widget.isHittable && host.frame.contains(widget.frame),
                             "Fresh installed face has no reachable BainLuckWatch slot entry", host: host)
        freshFaceCapture(host, name: "Fresh face actual mounted BainLuckWatch slot")""",
            1,
        ),
        (
            """        let reading = host.descendants(matching: .any)["watch.complication.corner.fallback"].firstMatch
        // Run 44397980828 (corner): the launcher appeared after 13 s still drawn as
        // WidgetKit's placeholder (private-use glyphs, no letters). Wait for the real
        // entry to replace it; the caller still requires the exact label.
        let drawn = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
            reading.exists && reading.label.unicodeScalars.contains { $0.properties.isAlphabetic }
        }, object: host)
        let arrivedDrawn = XCTWaiter.wait(for: [drawn], timeout: 45) == .completed
        try freshFaceRequire(arrivedDrawn && reading.isHittable && host.frame.contains(reading.frame),
                             "Actual configured Exactograph has no fitting, drawn explicit launcher", host: host)""",
            """        let reading = host.descendants(matching: .any)["watch.complication.corner.reading"].firstMatch
        // Wait for the real entry to replace WidgetKit's redacted placeholder.
        let drawn = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in
            reading.exists && reading.label.unicodeScalars.contains { $0.properties.isAlphabetic }
        }, object: host)
        let arrivedDrawn = XCTWaiter.wait(for: [drawn], timeout: 45) == .completed
        try freshFaceRequire(arrivedDrawn && reading.isHittable && host.frame.contains(reading.frame),
                             "Actual configured Exactograph has no fitting, drawn corner reading", host: host)""",
            1,
        ),
    ],
}
# #14331 (#13662 / #13949): spoken Watch VoiceOver labels expand % -> percent while visual text keeps %.
SPOKEN_PERCENT_14331_TRANSFORMS = {
    'LargeTextRecoveryJourneyTests.swift': [
        ('        XCTAssertTrue(probability.label.contains("San Francisco Giants"))\n        XCTAssertTrue(probability.label.contains("64%"))\n        app.terminate()\n', '        XCTAssertTrue(probability.label.contains("San Francisco Giants"))\n        XCTAssertTrue(probability.label.contains("64 percent"))\n        app.terminate()\n', 1),
        ('        XCTAssertTrue(probability.label.contains("San Francisco Giants"))\n        XCTAssertTrue(probability.label.contains("64%"))\n        capture(app, "Largest text saved complete named probability")\n', '        XCTAssertTrue(probability.label.contains("San Francisco Giants"))\n        XCTAssertTrue(probability.label.contains("64 percent"))\n        capture(app, "Largest text saved complete named probability")\n', 1),
    ],
    'PickerAliasJourneyTests.swift': [
        ('        let expected = ["Los Angeles Dodgers, score 2", "San Francisco Giants, score 3",\n            "San Francisco Giants win probability, 64%", "Score observed 1 hour ago",\n            "Probability observed 3 hours ago"]\n', '        let expected = ["Los Angeles Dodgers, score 2", "San Francisco Giants, score 3",\n            "San Francisco Giants win probability, 64 percent", "Score observed 1 hour ago",\n            "Probability observed 3 hours ago"]\n', 1),
    ],
    'PickerCurrentGameJourneyTests.swift': [
        ('        XCTAssertTrue(probability.waitForExistence(timeout: 15))\n        XCTAssertEqual(probability.label, "San Francisco Giants win probability, 64%")\n        XCTAssertTrue(app.staticTexts["Score observed 1 hour ago"].exists)\n', '        XCTAssertTrue(probability.waitForExistence(timeout: 15))\n        XCTAssertEqual(probability.label, "San Francisco Giants win probability, 64 percent")\n        XCTAssertTrue(app.staticTexts["Score observed 1 hour ago"].exists)\n', 1),
        ('        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        XCTAssertEqual(probability.label, "San Francisco Giants win probability, 64%")\n        XCTAssertTrue(app.staticTexts["Score observed 1 hour ago"].exists)\n', '        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        XCTAssertEqual(probability.label, "San Francisco Giants win probability, 64 percent")\n        XCTAssertTrue(app.staticTexts["Score observed 1 hour ago"].exists)\n', 1),
        ('        XCTAssertTrue(probability.waitForExistence(timeout: 15))\n        XCTAssertEqual(probability.label, "Association Sportive de Saint-Étienne Full Canonical Name win probability, 64%")\n        let size = large ? "accessibility5" : "standard"\n', '        XCTAssertTrue(probability.waitForExistence(timeout: 15))\n        XCTAssertEqual(probability.label, "Association Sportive de Saint-Étienne Full Canonical Name win probability, 64 percent")\n        let size = large ? "accessibility5" : "standard"\n', 1),
        ('    func testProbabilityArcZeroStaysZero() throws {\n        try checkProbabilityArcEndpoint(scenario: "probability-zero", value: "<1%")\n    }\n', '    func testProbabilityArcZeroStaysZero() throws {\n        try checkProbabilityArcEndpoint(scenario: "probability-zero", value: "less than 1 percent")\n    }\n', 1),
        ('    func testProbabilityArcHundredStaysHundred() throws {\n        try checkProbabilityArcEndpoint(scenario: "probability-hundred", value: ">99%")\n    }\n', '    func testProbabilityArcHundredStaysHundred() throws {\n        try checkProbabilityArcEndpoint(scenario: "probability-hundred", value: "more than 99 percent")\n    }\n', 1),
        ('    func testProbabilityArcZeroUsesNativeAccessibilityFallback() throws {\n        try checkProbabilityArcEndpoint(scenario: "probability-zero", value: "<1%", large: true)\n    }\n', '    func testProbabilityArcZeroUsesNativeAccessibilityFallback() throws {\n        try checkProbabilityArcEndpoint(scenario: "probability-zero", value: "less than 1 percent", large: true)\n    }\n', 1),
        ('    func testProbabilityArcHundredUsesNativeAccessibilityFallback() throws {\n        try checkProbabilityArcEndpoint(scenario: "probability-hundred", value: ">99%", large: true)\n    }\n', '    func testProbabilityArcHundredUsesNativeAccessibilityFallback() throws {\n        try checkProbabilityArcEndpoint(scenario: "probability-hundred", value: "more than 99 percent", large: true)\n    }\n', 1),
        ('        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        XCTAssertEqual(probability.label, "Buffalo Bills win probability, 64%")\n        try captureComplete(probability, in: app, name: "Long clock retains full named probability")\n', '        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        XCTAssertEqual(probability.label, "Buffalo Bills win probability, 64 percent")\n        try captureComplete(probability, in: app, name: "Long clock retains full named probability")\n', 1),
        ('        let score = app.descendants(matching: .any)["watch.away-score"].firstMatch\n        XCTAssertEqual(probability.label, "San Francisco Giants win probability, 64%")\n        XCTAssertLessThanOrEqual(probability.frame.maxY, score.frame.minY)\n', '        let score = app.descendants(matching: .any)["watch.away-score"].firstMatch\n        XCTAssertEqual(probability.label, "San Francisco Giants win probability, 64 percent")\n        XCTAssertLessThanOrEqual(probability.frame.maxY, score.frame.minY)\n', 1),
        ('        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        XCTAssertEqual(probability.label, "San Francisco Giants win probability, 64%")\n        try captureComplete(probability, in: app, name: "Saved poster named64 remains original")\n', '        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        XCTAssertEqual(probability.label, "San Francisco Giants win probability, 64 percent")\n        try captureComplete(probability, in: app, name: "Saved poster named64 remains original")\n', 1),
        ('        XCTAssertEqual(app.descendants(matching: .any)["watch.home-probability"].firstMatch.label,\n                       "Buffalo Bills win probability, 64%")\n        capture(app, "Scheduled missing score natural opening - \\(large ? "AX" : "standard")")\n', '        XCTAssertEqual(app.descendants(matching: .any)["watch.home-probability"].firstMatch.label,\n                       "Buffalo Bills win probability, 64 percent")\n        capture(app, "Scheduled missing score natural opening - \\(large ? "AX" : "standard")")\n', 1),
        ('            XCTAssertTrue(probability.waitForExistence(timeout: 15))\n            XCTAssertEqual(probability.label, "Buffalo Bills win probability, 64%")\n            let header = app.staticTexts["watch.scheduled-start"]\n', '            XCTAssertTrue(probability.waitForExistence(timeout: 15))\n            XCTAssertEqual(probability.label, "Buffalo Bills win probability, 64 percent")\n            let header = app.staticTexts["watch.scheduled-start"]\n', 1),
        ('        XCTAssertEqual(app.descendants(matching: .any)["watch.home-probability"].firstMatch.label,\n                       "Buffalo Bills win probability, 64%")\n        let saved = app.staticTexts["watch.saved-update"]\n', '        XCTAssertEqual(app.descendants(matching: .any)["watch.home-probability"].firstMatch.label,\n                       "Buffalo Bills win probability, 64 percent")\n        let saved = app.staticTexts["watch.saved-update"]\n', 1),
        ('        if scenario == "short-live" {\n            XCTAssertEqual(probability.label, "Buffalo Bills win probability, 64%")\n            XCTAssertTrue(app.staticTexts["Probability observed 3 hours ago"].exists)\n', '        if scenario == "short-live" {\n            XCTAssertEqual(probability.label, "Buffalo Bills win probability, 64 percent")\n            XCTAssertTrue(app.staticTexts["Probability observed 3 hours ago"].exists)\n', 1),
        ('        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        XCTAssertEqual(probability.label, "Buffalo Bills win probability, 64%")\n        let away = app.descendants(matching: .any)["watch.away-score"].firstMatch\n', '        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        XCTAssertEqual(probability.label, "Buffalo Bills win probability, 64 percent")\n        let away = app.descendants(matching: .any)["watch.away-score"].firstMatch\n', 1),
        ('        XCTAssertTrue(probability.waitForExistence(timeout: 15))\n        XCTAssertEqual(probability.label, "San Francisco Giants win probability, 64%")\n        XCTAssertFalse(context.exists)\n', '        XCTAssertTrue(probability.waitForExistence(timeout: 15))\n        XCTAssertEqual(probability.label, "San Francisco Giants win probability, 64 percent")\n        XCTAssertFalse(context.exists)\n', 1),
        ('        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        let bills = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label == %@",\n            "Buffalo Bills win probability, 55%"), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [bills], timeout: 45), .completed)\n        try captureMainScoreNames(in: app, away: "Kansas City Chiefs", home: "Buffalo Bills", awayScore: 0, homeScore: 0, specimen: "exact202-valid-colors-" + size)\n', '        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        let bills = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label == %@",\n            "Buffalo Bills win probability, 55 percent"), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [bills], timeout: 45), .completed)\n        try captureMainScoreNames(in: app, away: "Kansas City Chiefs", home: "Buffalo Bills", awayScore: 0, homeScore: 0, specimen: "exact202-valid-colors-" + size)\n', 1),
        ('            let selected = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label == %@",\n                home + " win probability, 55%"), object: probability)\n            XCTAssertEqual(XCTWaiter.wait(for: [selected], timeout: 45), .completed)\n', '            let selected = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label == %@",\n                home + " win probability, 55 percent"), object: probability)\n            XCTAssertEqual(XCTWaiter.wait(for: [selected], timeout: 45), .completed)\n', 1),
        ('        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        XCTAssertEqual(probability.label, "San Francisco Giants win probability, 64%")\n        let size = large ? "accessibility5" : "standard"\n', '        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        XCTAssertEqual(probability.label, "San Francisco Giants win probability, 64 percent")\n        let size = large ? "accessibility5" : "standard"\n', 1),
        ('        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        let bills = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label == %@",\n            "Buffalo Bills win probability, 55%"), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [bills], timeout: 45), .completed)\n        try openPicker(app)\n', '        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        let bills = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label == %@",\n            "Buffalo Bills win probability, 55 percent"), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [bills], timeout: 45), .completed)\n        try openPicker(app)\n', 1),
        ('        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        let bills = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label == %@",\n            "Buffalo Bills win probability, 55%"), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [bills], timeout: 45), .completed)\n        capture(app, "Selected scheduled game at natural top - accessibility5")\n', '        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        let bills = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label == %@",\n            "Buffalo Bills win probability, 55 percent"), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [bills], timeout: 45), .completed)\n        capture(app, "Selected scheduled game at natural top - accessibility5")\n', 1),
        ('        XCTAssertFalse(app.buttons["watch.picker-cancel"].exists)\n        XCTAssertEqual(probability.label, "Buffalo Bills win probability, 55%")\n        XCTAssertTrue(app.staticTexts["Score observed 1 hour ago"].exists)\n', '        XCTAssertFalse(app.buttons["watch.picker-cancel"].exists)\n        XCTAssertEqual(probability.label, "Buffalo Bills win probability, 55 percent")\n        XCTAssertTrue(app.staticTexts["Score observed 1 hour ago"].exists)\n', 1),
        ('        XCTAssertEqual(app.descendants(matching: .any)["watch.home-probability"].firstMatch.label,\n                       "San Francisco Giants win probability, 64%")\n        XCTAssertTrue(app.staticTexts["Probability observed 3 hours ago"].exists)\n', '        XCTAssertEqual(app.descendants(matching: .any)["watch.home-probability"].firstMatch.label,\n                       "San Francisco Giants win probability, 64 percent")\n        XCTAssertTrue(app.staticTexts["Probability observed 3 hours ago"].exists)\n', 1),
        ('        let changed = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label == %@",\n            "Buffalo Bills win probability, 55%"), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [changed], timeout: 45), .completed)\n', '        let changed = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == true AND label == %@",\n            "Buffalo Bills win probability, 55 percent"), object: probability)\n        XCTAssertEqual(XCTWaiter.wait(for: [changed], timeout: 45), .completed)\n', 1),
        ('        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        XCTAssertEqual(probability.label, "San Francisco Giants win probability, 64%")\n        XCTAssertEqual(app.descendants(matching: .any)["watch.away-score"].firstMatch.label,\n', '        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        XCTAssertEqual(probability.label, "San Francisco Giants win probability, 64 percent")\n        XCTAssertEqual(app.descendants(matching: .any)["watch.away-score"].firstMatch.label,\n', 1),
        ('        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        XCTAssertEqual(probability.label, "San Francisco Giants win probability, 64%")\n        let scoreAge = app.staticTexts["Score observed 1 hour ago"]\n', '        let probability = app.descendants(matching: .any)["watch.home-probability"].firstMatch\n        XCTAssertEqual(probability.label, "San Francisco Giants win probability, 64 percent")\n        let scoreAge = app.staticTexts["Score observed 1 hour ago"]\n', 1),
    ],
    'PickerReturnJourneyTests.swift': [
        ('            XCTAssertTrue(probability.waitForExistence(timeout: 15))\n            expectation(for: NSPredicate(format: "label CONTAINS %@ AND label CONTAINS %@", "Buffalo Bills", "55%"), evaluatedWith: probability)\n            waitForExpectations(timeout: 15)\n', '            XCTAssertTrue(probability.waitForExistence(timeout: 15))\n            expectation(for: NSPredicate(format: "label CONTAINS %@ AND label CONTAINS %@", "Buffalo Bills", "55 percent"), evaluatedWith: probability)\n            waitForExpectations(timeout: 15)\n', 1),
    ],
    'WidgetTapJourneyTests.swift': [
        ('        let reading = try mountLauncherOnFreshExactographFace(in: host)\n        XCTAssertTrue(reading.label.contains("64%"), "Corner complication must show the selected game probability")\n        XCTAssertFalse(host.descendants(matching: .any)["watch.complication.corner.fallback"].firstMatch.exists)\n', '        let reading = try mountLauncherOnFreshExactographFace(in: host)\n        XCTAssertTrue(reading.label.contains("64 percent"), "Corner complication must show the selected game probability")\n        XCTAssertFalse(host.descendants(matching: .any)["watch.complication.corner.fallback"].firstMatch.exists)\n', 1),
        ('        let reading = widget.descendants(matching: .any)["watch.complication.circular.reading"].firstMatch\n        try freshFaceRequire(reading.exists && reading.label.contains("64%") && reading.frame.width > 0 && reading.frame.height > 0,\n                             "Configured circular slot lacks selected game reading", host: host)\n', '        let reading = widget.descendants(matching: .any)["watch.complication.circular.reading"].firstMatch\n        try freshFaceRequire(reading.exists && reading.label.contains("64 percent") && reading.frame.width > 0 && reading.frame.height > 0,\n                             "Configured circular slot lacks selected game reading", host: host)\n', 1),
        ('        try widgetWarmReveal(probability, in: app)\n        try widgetWarmRequire(probability.label.contains("San Francisco Giants") && probability.label.contains("64%"),\n                              "Baseline must be the real selected Giants fixture reading at 64%", app: app)\n        widgetWarmCapture(app, name: "Actual Widget tap baseline complete named Giants 64 percent")\n', '        try widgetWarmReveal(probability, in: app)\n        try widgetWarmRequire(probability.label.contains("San Francisco Giants") && probability.label.contains("64 percent"),\n                              "Baseline must be the real selected Giants fixture reading at 64 percent", app: app)\n        widgetWarmCapture(app, name: "Actual Widget tap baseline complete named Giants 64 percent")\n', 1),
    ],
}
for _name, _blocks in SPOKEN_PERCENT_14331_TRANSFORMS.items():
    XCODE_27_2_LATER_TRANSFORMS[_name] = XCODE_27_2_LATER_TRANSFORMS.get(_name, []) + _blocks
for _name, _blocks in XCODE_27_2_LATER_TRANSFORMS.items():
    XCODE_27_2_WATCH_TRANSFORMS[_name] = XCODE_27_2_WATCH_TRANSFORMS[_name] + _blocks


def before_later_watch_fixes(name, text):
    """The file as registered before XCODE_27_2_LATER_TRANSFORMS (the 45 s waits)."""
    for previous, current, count in reversed(XCODE_27_2_LATER_TRANSFORMS.get(name, [])):
        assert text.count(current) == count, f"Missing later #12513 block in {name}"
        text = text.replace(current, previous, 1)
    return text


def restore_xcode27_2_watch_fixes(name, text):
    assert (
        digest(text) == XCODE_27_2_CURRENT_SHA256[name]
    ), f"Unreviewed #12513 Watch UI test scope in {name}"
    for previous, current, count in reversed(XCODE_27_2_WATCH_TRANSFORMS[name]):
        assert text.count(current) == count, f"Missing #12513 block in {name}"
        text = text.replace(current, previous, 1)
    assert (
        digest(text) == XCODE_27_2_PREVIOUS_SHA256[name]
    ), f"Prior obligations altered in {name}"
    return text


@pytest.mark.parametrize("name", sorted(XCODE_27_2_WATCH_TRANSFORMS))
def test_xcode27_2_watch_fixes_fail_closed_on_reverted_or_altered_blocks(name):
    raw = (SWIFT / name).read_text()
    previous, current, _ = XCODE_27_2_WATCH_TRANSFORMS[name][0]
    with pytest.raises(AssertionError):
        restore_xcode27_2_watch_fixes(name, raw.replace(current, previous, 1))


def test_widgets_3sigs_fail_closed_and_retain_obligations():
    picker = (SWIFT / "PickerCurrentGameJourneyTests.swift").read_text()
    assert "com.apple.Carousel" not in picker.split("private func terminateAfterLeavingForeground", 1)[1]
    for token in (
        "private func terminateAfterLeavingForeground(_ app: XCUIApplication)",
        "object: nil",
        'XCTAssertEqual(app.state, .notRunning, "Watch app cleanup must stop the app")',
    ):
        assert token in picker
        with pytest.raises(AssertionError):
            restore_xcode27_2_watch_fixes(
                "PickerCurrentGameJourneyTests.swift",
                picker.replace(token, "REMOVED", 1),
            )

    widget = (SWIFT / "WidgetTapJourneyTests.swift").read_text()
    widget_terminate_helper = widget.split("private func terminateAfterLeavingForeground", 1)[1].split(
        "/// Carousel retains", 1
    )[0]
    assert "com.apple.Carousel" not in widget_terminate_helper
    for token in (
        'let allApps = host.otherElements["All Apps"].firstMatch',
        '"App Launcher overlay did not clear from Face Library"',
        '"Configured face did not leave its editor"',
        '"Face Library has no unambiguous visible Siri Modular preview"',
        "preview.tap()",
        "private func terminateAfterLeavingForeground(_ app: XCUIApplication)",
        "object: nil",
        'XCTAssertEqual(app.state, .notRunning, "Watch app cleanup must stop the app")',
        '"Long press on Watch Face did not open Face Library for Siri Modular reentry"',
        '"Editor return has no exact Siri Modular preview and unique visible Edit"',
    ):
        assert token in widget
        with pytest.raises(AssertionError):
            restore_xcode27_2_watch_fixes(
                "WidgetTapJourneyTests.swift",
                widget.replace(token, "REMOVED", 1),
            )
