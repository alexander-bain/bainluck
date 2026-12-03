"""Both Modular mount paths must activate the named face before accepting content."""

from pathlib import Path
import re

import pytest

ROOT = Path(__file__).resolve().parents[2]
SOURCE = (
    ROOT / "ios/Bain Luck/BainLuckWatchUITests/RectangularWidgetHostJourneyTests.swift"
)


def function(source, name):
    """Scope checks to one top-level XCTest method/helper, not the whole file."""
    declarations = list(re.finditer(r"^    (?:private )?func (\w+)\(", source, re.M))
    matches = [i for i, match in enumerate(declarations) if match[1] == name]
    assert len(matches) == 1, name
    index = matches[0]
    end = (
        declarations[index + 1].start()
        if index + 1 < len(declarations)
        else len(source)
    )
    return source[declarations[index].start() : end]


def ordered(body, *steps):
    position = 0
    for step in steps:
        location = body.find(step, position)
        assert location >= 0, f"Missing or out-of-order activation/content step: {step}"
        position = location + len(step)


def require_activation_paths(source):
    for name, center in [
        (
            "testActualRectangularLauncherAndTap",
            'let center = host.otherElements["center"].firstMatch',
        ),
        (
            "mountScoreFixtureOnModular",
            'let centers = host.otherElements.matching(identifier: "center")',
        ),
    ]:
        body = function(source, name)
        ordered(
            body,
            "installed.tap()",
            "XCUIDevice.shared.press(.home)",
            "try activateConfiguredModularFace(in: host)",
            "XCTAssertTrue(host.wait(for: .runningForeground, timeout: 15))",
            'XCTAssertTrue(host.otherElements["Watch Face"].firstMatch.waitForExistence(timeout: 15))',
            center,
        )
        assert body.count("try activateConfiguredModularFace(in: host)") == 1

    activation = function(source, "activateConfiguredModularFace")
    ordered(
        activation,
        "library.exists || face.exists",
        "XCTAssertEqual(XCTWaiter.wait(for: [arrived], timeout: 45), .completed",
        "if library.exists",
        'let title = host.staticTexts["Switcher Face Title"].firstMatch',
        '"modular, Customizable"',
        'title.label == "Modular"',
        "previews.count == 1",
        "preview.isHittable",
        "preview.tap()",
        "face.exists && !library.exists",
        "XCTAssertEqual(XCTWaiter.wait(for: [activated], timeout: 45), .completed",
        "XCTAssertTrue(face.isHittable)",
    )

    # #4933 / direction 217 (#12854): the mounted rectangular slot shows the published
    # reading in the Matchup look, named for the leader, with its score and Live or As-of
    # clock (never the launcher, the older look, "Saved" or "stale") inside the slot,
    # before the same real tap.
    launcher = function(source, "testActualRectangularLauncherAndTap")
    ordered(
        launcher,
        "try activateConfiguredModularFace(in: host)",
        "let center =",
        'let matchups = center.descendants(matching: .any).matching(identifier: "watch.complication.matchup.during")',
        "XCTAssertTrue(reading.waitForExistence(timeout: 20)",
        'let named = "Los Angeles Dodgers at San Francisco Giants. Los Angeles Dodgers 2, San Francisco Giants 3. San Francisco Giants 64 percent to win now. "',
        "XCTAssertTrue(spoken.hasPrefix(named), spoken)",
        'spoken.hasSuffix(" Open your game in Bain Luck.")',
        'XCTAssertFalse(spoken.localizedCaseInsensitiveContains("stale"), spoken)',
        'XCTAssertFalse(spoken.localizedCaseInsensitiveContains("saved"), spoken)',
        'XCTAssertTrue(when.hasSuffix(".") && when.count > 1, spoken)',
        "try requireMatchupInsideSlot(reading, center: center, host: host)",
        'XCTAssertFalse(host.descendants(matching: .any)["watch.complication.rectangular.reading"].firstMatch.exists)',
        'XCTAssertFalse(host.descendants(matching: .any)["watch.complication.fallback"].firstMatch.exists)',
        'XCTAssertFalse(host.descendants(matching: .any)["watch.complication.rectangular.legacy"].firstMatch.exists)',
        "center.tap()",
        "XCTAssertTrue(app.wait(for: .runningForeground, timeout: 45))",
        'probability.label.contains("San Francisco Giants") && probability.label.contains("64 percent")',
        'NSPredicate(format: "label == %@", "Launcher opens: 1")',
        "XCTAssertEqual(XCTWaiter.wait(for: [delivered], timeout: 45), .completed)",
        'print("WATCH_UI_ACTUAL_RECTANGULAR_LAUNCHER=PASS")',
    )
    assert "CGRect(origin: .zero" not in launcher
    assert "center.isHittable" in launcher

    # The Matchup slot check measures the mounted remote root instead of assuming a space.
    slot = function(source, "requireMatchupInsideSlot")
    ordered(
        slot,
        "XCTAssertTrue(host.frame.contains(centerFrame))",
        "let remoteRoot = try XCTUnwrap(center.descendants(matching: .any)",
        "$0.frame.origin == .zero && $0.frame.size == centerFrame.size",
        "allSatisfy { $0.isFinite }",
        "XCTAssertTrue(card.width > 0 && card.height > 0)",
        "XCTAssertTrue(root.contains(card)",
        "remoteRoot.descendants(matching: .any).matching(identifier: reading.identifier)",
        ".filter { $0.frame == root }",
        "XCTAssertEqual(spanning.count, 1",
        "XCTAssertEqual(spanning.first?.label, reading.label)",
        'XCTAssertFalse(remoteRoot.descendants(matching: .any)["watch.complication.detail"].firstMatch.exists)',
    )
    assert "CGRect(origin: .zero" not in slot

    mount = function(source, "mountScoreFixtureOnModular")
    ordered(
        mount,
        "try activateConfiguredModularFace(in: host)",
        "let center =",
        "XCTAssertEqual(centers.count, 1",
        "XCTAssertTrue(center.isHittable",
        "return center",
    )
    score = function(source, "checkActualScoreColumnsColdTap")
    ordered(
        score,
        "let center = try mountScoreFixtureOnModular(in: host)",
        "let reading =",
        "XCTAssertTrue(reading.waitForExistence(timeout: 20)",
        "XCTAssertEqual(reading.label, expected)",
        "try requireReadingWithinWidgetContent(reading, center: center, host: host)",
        'XCTAssertTrue(host.otherElements["Watch Face"].firstMatch.exists)',
        'XCTAssertFalse(host.otherElements["Face Library View"].firstMatch.exists)',
        "XCTAssertEqual(reading.label, expected)",
        "center.tap()",
        'print("WATCH_SCORE_MODULAR_HOST_ROUTE_CHECKS=PASS scenario=',
    )
    bounds = function(source, "requireReadingWithinWidgetContent")
    ordered(
        bounds,
        "XCTAssertTrue(host.frame.contains(centerFrame))",
        "let remoteRoot = try XCTUnwrap(center.descendants(matching: .any)",
        "$0.frame.origin == .zero && $0.frame.size == centerFrame.size",
        "remoteRoot.descendants(matching: .any).matching(identifier: reading.identifier)",
        "XCTAssertEqual(localReadings.count, 1",
        "XCTAssertEqual(localReadings.firstMatch.frame, readingFrame)",
        "XCTAssertGreaterThan(readingFrame.width, 0)",
        "XCTAssertGreaterThan(readingFrame.height, 0)",
        "let contentFrame = remoteFrame.insetBy(dx: 7.5, dy: 7.5)",
        "XCTAssertTrue(remoteFrame.contains(readingFrame)",
        "XCTAssertTrue(contentFrame.contains(readingFrame)",
    )
    assert "host.frame.contains(reading.frame)" not in source
    assert "center.frame.contains(reading.frame)" not in source
    assert "CGRect(origin: .zero" not in bounds
    reveal = function(source, "reveal")
    ordered(
        reveal,
        "for _ in 0..<32",
        "element.isHittable && app.frame.contains(element.frame) && belowChrome",
        "if belowNavigationChrome && earlier, let priorTop = previousEarlierTop",
        "element.frame.minY == priorTop",
        "if usedRecoveryDrag",
        'XCTFail("Modular Add reveal made zero displacement after recovery:',
        'throw NSError(domain: "WatchRectangularHost", code: 2)',
        "usedRecoveryDrag = true",
        "dy: 0.40",
        "dy: 0.90",
        "continue",
    )


def test_rectangular_host_activates_named_face_before_accepting_widget_content():
    require_activation_paths(SOURCE.read_text())


@pytest.mark.parametrize(
    "method,required",
    [
        (
            "testActualRectangularLauncherAndTap",
            "try activateConfiguredModularFace(in: host)",
        ),
        ("mountScoreFixtureOnModular", "try activateConfiguredModularFace(in: host)"),
        (
            "checkActualScoreColumnsColdTap",
            "let center = try mountScoreFixtureOnModular(in: host)",
        ),
        ("activateConfiguredModularFace", "preview.tap()"),
        ("activateConfiguredModularFace", "face.exists && !library.exists"),
        ("requireReadingWithinWidgetContent", "let remoteRoot = try XCTUnwrap"),
        (
            "requireReadingWithinWidgetContent",
            "XCTAssertTrue(contentFrame.contains(readingFrame)",
        ),
        (
            "testActualRectangularLauncherAndTap",
            "try requireMatchupInsideSlot(reading, center: center, host: host)",
        ),
        ("testActualRectangularLauncherAndTap", "XCTAssertTrue(spoken.hasPrefix(named), spoken)"),
        ("requireMatchupInsideSlot", "let remoteRoot = try XCTUnwrap"),
        ("requireMatchupInsideSlot", "XCTAssertTrue(root.contains(card)"),
        ("requireMatchupInsideSlot", "XCTAssertEqual(spanning.count, 1"),
        ("reveal", "if usedRecoveryDrag"),
        ("reveal", "dy: 0.90"),
    ],
)
def test_each_activation_path_is_required_independently(method, required):
    source = SOURCE.read_text()
    body = function(source, method)
    assert body.count(required) == 1
    broken = source.replace(
        body, body.replace(required, "REMOVED_ACTIVATION_STEP", 1), 1
    )
    with pytest.raises(AssertionError):
        require_activation_paths(broken)


@pytest.mark.parametrize(
    "method",
    [
        "testActualRectangularLauncherAndTap",
        "mountScoreFixtureOnModular",
    ],
)
def test_content_cannot_be_accepted_before_named_face_activation(method):
    source = SOURCE.read_text()
    body = function(source, method)
    call = "try activateConfiguredModularFace(in: host)"
    # Keeping all tokens is insufficient: moving the call after the content
    # declaration must be rejected separately for both mounting paths.
    broken_body = body.replace(call, "", 1) + "\n" + call
    with pytest.raises(AssertionError):
        require_activation_paths(source.replace(body, broken_body, 1))


def require_saved_final_contract(source):
    """After the real cold tap a saved FINAL header is the result alone; only
    the live branch may require Saved/Offline inside the game-state label."""
    ordered(
        function(source, "checkActualScoreColumnsColdTap"),
        "center.tap()",
        'let finalHeader = homeScore == awayScore ? "Final · scores tied"',
        '"Final · " + (homeScore > awayScore ? home : away) + " won"',
        'NSPredicate(format: "label == %@", finalHeader)',
        '"label CONTAINS %@ AND label CONTAINS %@", "Saved reading", "Offline"',
        "XCTAssertEqual(XCTWaiter.wait(for: [restored], timeout: 45), .completed)",
        "if final {",
        '"exists == true AND label BEGINSWITH %@", "Offline."), object: explanation)',
        "XCTAssertEqual(XCTWaiter.wait(for: [offline], timeout: 45), .completed)",
        'XCTAssertEqual(savedNote.label, "Last saved update")',
        "[gameState, awayRow, homeRow] + (final ? [savedNote, explanation] : [])",
    )


def test_saved_final_cold_tap_reads_result_header_and_quiet_qualifiers():
    require_saved_final_contract(SOURCE.read_text())


@pytest.mark.parametrize(
    "required",
    [
        'NSPredicate(format: "label == %@", finalHeader)',
        '"Offline."), object: explanation)',
        'XCTAssertEqual(savedNote.label, "Last saved update")',
        "+ (final ? [savedNote, explanation] : [])",
    ],
)
def test_each_saved_final_requirement_is_load_bearing(required):
    source = SOURCE.read_text()
    assert source.count(required) == 1
    with pytest.raises(AssertionError):
        require_saved_final_contract(source.replace(required, "REMOVED_FINAL_STEP", 1))
