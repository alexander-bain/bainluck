import XCTest

/// `#15800` — Today's Labeling (`DailyLabelingView14562`) note-field keyboard dismissal.
/// Proves the software keyboard opens, covers/blocks the tab bar while open, and goes away
/// via all four required paths: Done button, tap outside, downward drag on the page, and answering a card.
final class DailyLabelingKeyboardDismiss15800Tests: XCTestCase {

    override func setUpWithError() throws {
        continueAfterFailure = false
    }

    @MainActor
    func testNoteKeyboardDismissesFourWaysAndExposesTabBar() throws {
        let app = UITestLaunch.launchApp(extra: ["-launch_daily_labeling_keyboard_fixture_15800", "YES"])

        // The guide appears only on the first visit to a set.
        let start = app.buttons["daily-labeling-intro-start-371"]
        if start.waitForExistence(timeout: 5) {
            start.tap()
        }

        let noteField = app.textViews["daily-labeling-note-field-14562"]
        let fallbackTextField = app.textFields["daily-labeling-note-field-14562"]
        let field: XCUIElement
        if noteField.waitForExistence(timeout: 12) {
            field = noteField
        } else {
            XCTAssertTrue(
                fallbackTextField.waitForExistence(timeout: 8),
                "Expected Today's Labeling note field to mount. Tree:\n\(app.debugDescription)"
            )
            field = fallbackTextField
        }

        let tabBar = app.tabBars.firstMatch
        XCTAssertTrue(tabBar.waitForExistence(timeout: 10), "Expected tab bar to mount.")

        let keyboard = app.keyboards.firstMatch

        func focusAndType(_ text: String, context: String) {
            field.tap()
            XCTAssertTrue(keyboard.waitForExistence(timeout: 10), "Software keyboard did not appear (\(context)).")
            field.typeText(text)
            // Keyboard covers the tab bar at the bottom while up.
            XCTAssertTrue(
                keyboard.frame.minY <= tabBar.frame.minY + 4 || !tabBar.isHittable,
                "Expected keyboard (\(keyboard.frame)) to cover tab bar (\(tabBar.frame)) while focused (\(context))."
            )
        }

        // 1. Done button above keyboard
        focusAndType("a", context: "Done button check")
        let doneButton = app.buttons["daily-labeling-keyboard-done-15800"].firstMatch
        XCTAssertTrue(doneButton.waitForExistence(timeout: 5), "Expected Done button above keyboard.")
        doneButton.tap()
        XCTAssertTrue(keyboard.waitForNonExistence(timeout: 8), "Done button failed to dismiss keyboard.")
        XCTAssertTrue(tabBar.isHittable, "Tab bar should be reachable after Done dismisses keyboard.")

        // 2. Tap outside the field (on the remaining count label at the top of the card)
        focusAndType("b", context: "Tap outside check")
        let remainingLabel = app.staticTexts["daily-labeling-remaining-14562"].firstMatch
        XCTAssertTrue(remainingLabel.waitForExistence(timeout: 5), "Missing remaining count label.")
        remainingLabel.tap()
        XCTAssertTrue(keyboard.waitForNonExistence(timeout: 8), "Tapping outside the note field failed to dismiss keyboard.")
        XCTAssertTrue(tabBar.isHittable, "Tab bar should be reachable after tapping outside.")

        // 3. Downward drag on the page
        focusAndType("c", context: "Downward drag check")
        let scrollView = app.scrollViews["daily-labeling-scroll-14562"].firstMatch
        XCTAssertTrue(scrollView.waitForExistence(timeout: 5), "Expected page ScrollView in Today's Labeling.")
        let doneFrameTop = doneButton.exists ? doneButton.frame.minY : keyboard.frame.minY
        let safeTop = max(scrollView.frame.minY + 120, 190)
        let safeBottom = min(doneFrameTop - 24, safeTop + 220)
        XCTAssertGreaterThan(safeBottom, safeTop + 80, "Expected room above keyboard for a downward drag.")
        let origin = app.coordinate(withNormalizedOffset: .zero)
        let dragX = scrollView.frame.midX
        origin.withOffset(CGVector(dx: dragX, dy: safeTop))
            .press(
                forDuration: 0.01,
                thenDragTo: origin.withOffset(CGVector(dx: dragX, dy: safeBottom)),
                withVelocity: .default,
                thenHoldForDuration: 0
            )
        XCTAssertTrue(keyboard.waitForNonExistence(timeout: 8), "Downward drag on page failed to dismiss keyboard.")
        XCTAssertTrue(tabBar.isHittable, "Tab bar should be reachable after downward drag.")

        // 4. Answering the card
        focusAndType("d", context: "Answer card check")
        XCTAssertEqual(remainingLabel.label, "2 left")
        let keepButton = app.buttons["daily-labeling-choice-keep-14562"].firstMatch
        XCTAssertTrue(keepButton.waitForExistence(timeout: 5), "Missing Keep answer button.")
        keepButton.tap()
        XCTAssertTrue(keyboard.waitForNonExistence(timeout: 8), "Answering card failed to dismiss keyboard.")
        XCTAssertTrue(tabBar.isHittable, "Tab bar should be reachable after answering card.")
        let oneLeft = NSPredicate(format: "label == %@", "1 left")
        let advanced = XCTNSPredicateExpectation(predicate: oneLeft, object: remainingLabel)
        XCTAssertEqual(XCTWaiter().wait(for: [advanced], timeout: 5), .completed, "Answering card did not advance to 1 left.")
    }
}
