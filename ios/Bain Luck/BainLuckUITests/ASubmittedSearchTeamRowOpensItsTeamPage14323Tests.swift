import XCTest

/// #14323 — Call 87: after submitting a search, tapping a team's row under Teams
/// must open that team's page on the first tap (3 runs out of 3) and come back cleanly.
final class ASubmittedSearchTeamRowOpensItsTeamPage14323Tests: XCTestCase {
    private let teamQuery = "Boston Celtics"

    override func setUp() {
        super.setUp()
        continueAfterFailure = false
    }

    func testSubmittedTeamRowOpensTeamPageOnFirstTapAndReturns() throws {
        let app = UITestLaunch.launchApp()
        JourneyPrecondition.openTab("Search", in: app)

        let field = app.textFields.firstMatch
        XCTAssertTrue(
            field.waitForExistence(timeout: UITestLaunch.contentTimeout),
            "Search field missing."
        )

        field.tap()
        field.typeText(teamQuery)
        XCTAssertEqual(field.value as? String, teamQuery, "Search field did not keep typed query.")

        XCTAssertTrue(app.keyboards.firstMatch.waitForExistence(timeout: 10), "Keyboard did not appear.")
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
            "Submitted search returned no Boston Celtics Teams row."
        )

        let searchBar = app.navigationBars["Search"]
        XCTAssertTrue(searchBar.exists, "Not on Search navigation bar before tapping team row.")

        if let outDir = ProcessInfo.processInfo.environment["SEARCH_14323_RENDER_DIR"], !outDir.isEmpty {
            let dir = URL(fileURLWithPath: outDir, isDirectory: true)
            try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try? XCUIScreen.main.screenshot().pngRepresentation.write(
                to: dir.appendingPathComponent("01-search-teams-row.png"),
                options: .atomic
            )
        }

        // Single first tap on the Teams row.
        teamRow.tap()

        XCTAssertTrue(
            searchBar.waitForNonExistence(timeout: UITestLaunch.contentTimeout),
            "Tapped the Boston Celtics Teams row once and Search stayed on screen — team row tap opened nothing (#14323)."
        )

        let teamNavBar = app.navigationBars.firstMatch
        XCTAssertTrue(teamNavBar.waitForExistence(timeout: 10), "Destination team page navigation bar did not appear.")

        if let outDir = ProcessInfo.processInfo.environment["SEARCH_14323_RENDER_DIR"], !outDir.isEmpty {
            Thread.sleep(forTimeInterval: 2.0)
            let dir = URL(fileURLWithPath: outDir, isDirectory: true)
            try? XCUIScreen.main.screenshot().pngRepresentation.write(
                to: dir.appendingPathComponent("02-opened-celtics-page.png"),
                options: .atomic
            )
        }

        let backButton = teamNavBar.buttons.firstMatch
        XCTAssertTrue(backButton.waitForExistence(timeout: 10), "No back button on team page.")
        backButton.tap()

        XCTAssertTrue(
            searchBar.waitForExistence(timeout: UITestLaunch.contentTimeout),
            "Back did not return to Search after opening team page."
        )
    }
}
