import XCTest

/// #14193 — **a vertical drag starting on a set card opens nothing; a tap still opens it.**
///
/// Both recorded stranger sessions opened a set/collection page while scrolling
/// Discover because `DiscoverRoundupCardView` (and `MachineryDiscoverCardView`)
/// wrapped the whole card in a SwiftUI `Button`, which fires on touch-up when a
/// finger drags inside `ScrollView` + `SwipeToDismiss.simultaneousGesture`.
final class AVerticalDragOnASetCardDoesNotOpenIt14193Tests: XCTestCase {

    override func setUp() {
        super.setUp()
        continueAfterFailure = false
    }

    private static let swipeBudget = 25

    func testAVerticalDragStartingOnASetCardOpensNothingAndATapOpensIt() throws {
        let app = UITestLaunch.launchApp()
        JourneyPrecondition.tabBar(of: app)
        _ = try JourneyPrecondition.firstCard(in: app)

        let scrollView = app.scrollViews.firstMatch
        XCTAssertTrue(scrollView.exists, "Discover has no scroll view to walk.")

        let roundupOrMachinery = app.descendants(matching: .any).matching(
            NSPredicate(
                format: "identifier BEGINSWITH 'discover.roundup.card.' OR identifier BEGINSWITH 'discover.machineryCard.'"
            )
        )
        let groupContainerFallback = app.descendants(matching: .any).matching(
            NSPredicate(format: "identifier BEGINSWITH 'discover.group.card.'")
        )

        var matchedQuery = roundupOrMachinery
        var swipes = 0
        while swipes < Self.swipeBudget {
            if let rect = usableRect(of: matchedQuery.firstMatch, in: app), rect.height >= 100 {
                break
            }
            scrollView.swipeUp()
            swipes += 1
        }

        if usableRect(of: matchedQuery.firstMatch, in: app) == nil {
            if usableRect(of: groupContainerFallback.firstMatch, in: app) != nil {
                matchedQuery = groupContainerFallback
            }
        }

        try XCTSkipUnless(
            usableRect(of: matchedQuery.firstMatch, in: app) != nil,
            "NOT WALKED: \(swipes) swipes found no visible set card (roundup/machinery/group-container) inside the reachable band."
        )

        let firstMatch = matchedQuery.firstMatch
        let cardIdentifier = firstMatch.identifier
        let specificCard = app.descendants(matching: .any)[cardIdentifier]
        print("14193_SET_CARD identifier='\(cardIdentifier)' initialFrame=\(specificCard.frame)")

        positionCardForUpwardDrag(specificCard, in: app)

        guard let safeShort = usableRect(of: specificCard, in: app), safeShort.height >= 90 else {
            throw XCTSkip("NOT WALKED: set card '\(cardIdentifier)' did not settle with a 90pt+ touchable band.")
        }

        XCTAssertTrue(
            app.navigationBars["Discover"].exists,
            "Expected to start on Discover before dragging set card."
        )

        let origin = app.coordinate(withNormalizedOffset: .zero)

        // 1. Hesitant short vertical drag (55pt up) starting squarely inside the set card.
        let shortStartY = min(safeShort.maxY - 20, safeShort.midY + 20)
        let shortStart = origin.withOffset(CGVector(dx: safeShort.midX, dy: shortStartY))
        let shortEnd = origin.withOffset(CGVector(dx: safeShort.midX, dy: max(app.frame.minY + 90, shortStartY - 55)))
        shortStart.press(forDuration: 0.05, thenDragTo: shortEnd)

        assertStaysOnDiscover(
            app: app,
            duration: 1.5,
            failureMessage: "A short vertical drag (55pt) starting on set card '\(cardIdentifier)' navigated off Discover."
        )

        positionCardForUpwardDrag(specificCard, in: app)

        guard let safeLong = usableRect(of: specificCard, in: app), safeLong.height >= 90 else {
            throw XCTSkip("NOT WALKED: set card '\(cardIdentifier)' did not settle before full vertical scroll check.")
        }

        // 2. Full vertical scroll drag (160pt up) starting squarely inside the set card.
        let yBeforeFullDrag = specificCard.frame.origin.y
        let longStartY = min(safeLong.maxY - 20, safeLong.midY + 40)
        let longEndY = max(app.frame.minY + 90, longStartY - 160)
        let longStart = origin.withOffset(CGVector(dx: safeLong.midX, dy: longStartY))
        let longEnd = origin.withOffset(CGVector(dx: safeLong.midX, dy: longEndY))
        longStart.press(forDuration: 0.12, thenDragTo: longEnd)

        assertStaysOnDiscover(
            app: app,
            duration: 2.5,
            failureMessage: "A vertical scroll drag (160pt) starting on set card '\(cardIdentifier)' opened the set page."
        )

        if specificCard.exists {
            let yAfterFullDrag = specificCard.frame.origin.y
            XCTAssertGreaterThan(
                abs(yAfterFullDrag - yBeforeFullDrag),
                10,
                "Vertical drag starting on set card '\(cardIdentifier)' did not scroll Discover (y stayed \(yBeforeFullDrag) -> \(yAfterFullDrag))."
            )
        }

        // 3. After scroll cooldown, a clean tap STILL opens the set page and Back returns.
        positionCardForUpwardDrag(specificCard, in: app)

        guard let tapRect = usableRect(of: specificCard, in: app), tapRect.height >= 44 else {
            throw XCTSkip("NOT WALKED: could not re-center set card '\(cardIdentifier)' for post-scroll tap check.")
        }

        Thread.sleep(forTimeInterval: 0.6)
        origin.withOffset(CGVector(dx: tapRect.midX, dy: tapRect.midY)).tap()

        let discoverBar = app.navigationBars["Discover"]
        XCTAssertTrue(
            discoverBar.waitForNonExistence(timeout: UITestLaunch.contentTimeout),
            "Tapping set card '\(cardIdentifier)' after scrolling did not open the set destination."
        )

        let backButton = app.navigationBars.buttons.firstMatch
        XCTAssertTrue(
            backButton.waitForExistence(timeout: 5),
            "Opened set destination has no Back button."
        )
        backButton.tap()

        XCTAssertTrue(
            discoverBar.waitForExistence(timeout: UITestLaunch.contentTimeout),
            "Back did not return to Discover after opening set card '\(cardIdentifier)'."
        )
    }

    private func positionCardForUpwardDrag(_ element: XCUIElement, in app: XCUIApplication) {
        let band = reachableSafeBand(in: app)
        let origin = app.coordinate(withNormalizedOffset: .zero)
        for _ in 0..<5 {
            if element.exists {
                let f = element.frame
                if let rect = usableRect(of: element, in: app), rect.height >= 120, f.minY >= band.minY + 10 {
                    return
                }
                if f.minY < band.minY + 20 {
                    let start = origin.withOffset(CGVector(dx: band.midX, dy: band.minY + 40))
                    let finish = origin.withOffset(CGVector(dx: band.midX, dy: min(band.maxY - 20, band.minY + 220)))
                    start.press(forDuration: 0.2, thenDragTo: finish)
                    Thread.sleep(forTimeInterval: 0.35)
                    continue
                }
                if f.maxY > band.maxY {
                    JourneyPrecondition.liftContent(app, by: min(160, f.maxY - band.maxY + 40))
                    Thread.sleep(forTimeInterval: 0.35)
                    continue
                }
            }
            let start = origin.withOffset(CGVector(dx: band.midX, dy: band.minY + 40))
            let finish = origin.withOffset(CGVector(dx: band.midX, dy: min(band.maxY - 20, band.minY + 220)))
            start.press(forDuration: 0.2, thenDragTo: finish)
            Thread.sleep(forTimeInterval: 0.35)
        }
    }

    private func reachableSafeBand(in app: XCUIApplication) -> CGRect {
        let band = JourneyPrecondition.reachableBand(app)
        let navBar = app.navigationBars["Discover"]
        let top = navBar.exists ? max(band.minY, navBar.frame.maxY + 8) : band.minY + 64
        let bottom = max(top, band.maxY - 8)
        return CGRect(x: band.minX, y: top, width: band.width, height: bottom - top)
    }

    private func usableRect(of element: XCUIElement, in app: XCUIApplication) -> CGRect? {
        guard element.exists else { return nil }
        let frame = element.frame
        guard !frame.isNull, !frame.isEmpty else { return nil }
        let band = reachableSafeBand(in: app)
        let clipped = frame.intersection(band)
        guard !clipped.isNull, clipped.width >= 100, clipped.height >= 60 else { return nil }
        return clipped
    }

    private func assertStaysOnDiscover(app: XCUIApplication, duration: TimeInterval, failureMessage: String) {
        let deadline = Date().addingTimeInterval(duration)
        while Date() < deadline {
            if !app.navigationBars["Discover"].exists {
                XCTFail(failureMessage)
                return
            }
            Thread.sleep(forTimeInterval: 0.25)
        }
        XCTAssertTrue(app.navigationBars["Discover"].exists, failureMessage)
    }
}
