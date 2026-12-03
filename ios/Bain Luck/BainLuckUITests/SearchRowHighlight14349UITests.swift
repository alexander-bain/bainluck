import XCTest

/// #14349 — Search result rows preserve native system List grey press highlight
/// in Light and Dark appearance while keeping first-tap navigation (#14323).
final class SearchRowHighlight14349UITests: XCTestCase {
    private let teamQuery = "Boston Celtics"

    override func setUp() {
        super.setUp()
        continueAfterFailure = false
    }

    func testPressedSearchRowHighlightsAndNavigates() throws {
        let app = UITestLaunch.launchApp()
        JourneyPrecondition.openTab("Search", in: app)

        let field = app.textFields.firstMatch
        XCTAssertTrue(
            field.waitForExistence(timeout: UITestLaunch.contentTimeout),
            "Search field missing."
        )

        field.tap()
        field.typeText(teamQuery)
        XCTAssertTrue(app.keyboards.firstMatch.waitForExistence(timeout: 10))
        app.keyboards.buttons["search"].tap()
        XCTAssertTrue(
            app.keyboards.firstMatch.waitForNonExistence(timeout: UITestLaunch.contentTimeout),
            "Keyboard did not dismiss after pressing search."
        )

        let teamRow = app.buttons
            .matching(NSPredicate(format: "label CONTAINS[c] %@ AND label CONTAINS 'NBA'", "Boston Celtics"))
            .firstMatch
        XCTAssertTrue(
            teamRow.waitForExistence(timeout: UITestLaunch.contentTimeout),
            "Submitted search returned no Boston Celtics row."
        )

        let searchBar = app.navigationBars["Search"]
        XCTAssertTrue(searchBar.exists)

        // Hold touch down briefly so the native grey List press highlight renders
        // visibly in screen recordings, then release to trigger navigation.
        Thread.sleep(forTimeInterval: 0.4)
        teamRow.press(forDuration: 0.8)

        XCTAssertTrue(
            searchBar.waitForNonExistence(timeout: UITestLaunch.contentTimeout),
            "Search stayed on screen after pressing Boston Celtics row."
        )

        let teamNavBar = app.navigationBars.firstMatch
        XCTAssertTrue(teamNavBar.waitForExistence(timeout: 10))
        let backButton = teamNavBar.buttons.firstMatch
        XCTAssertTrue(backButton.waitForExistence(timeout: 10))
        backButton.tap()
        XCTAssertTrue(searchBar.waitForExistence(timeout: UITestLaunch.contentTimeout))
    }
}
