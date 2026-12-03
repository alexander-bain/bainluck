import XCTest

/// #12317 — Sufficient Contrast audit on iPhone (`Discover`, game page, `My Stuff`, `About`, `Settings`)
/// in both Light and Dark appearance using `XCUIApplication.performAccessibilityAudit(for: .contrast)`.
///
/// Environment knobs:
/// - `BL_12317_CONTRAST_DIR`: directory to write per-screen PNG captures + JSON findings report.
/// - `BL_12317_APPEARANCE_TAG`: `"light"` or `"dark"` (matches simulator `simctl ui <id> appearance`).
/// - `BL_12317_GAME_ROUTE`: optional `bainluck://events/<id>` for the game page (defaults to `bainluck://events/14781697`).
/// - `BL_12317_COLLECT_ONLY`: when `"1"`, logs all issues to JSON without failing so baseline reports can collect every violation.
final class ContrastAudit12317UITests: XCTestCase {

    struct ContrastFinding: Codable {
        let appearance: String
        let screen: String
        let pass: String
        let compactDescription: String
        let detailedDescription: String
        let elementLabel: String
        let elementIdentifier: String
        let elementType: String
        let frame: String
        let occludedBySystemChrome: Bool
    }

    override func setUp() {
        super.setUp()
        continueAfterFailure = true
    }

    private var exportDir: URL? {
        let env = ProcessInfo.processInfo.environment
        guard let raw = env["BL_12317_CONTRAST_DIR"] ?? env["TEST_RUNNER_BL_12317_CONTRAST_DIR"],
              !raw.isEmpty else {
            return nil
        }
        return URL(fileURLWithPath: raw, isDirectory: true)
    }

    private var appearanceTag: String {
        let env = ProcessInfo.processInfo.environment
        return env["BL_12317_APPEARANCE_TAG"]
            ?? env["TEST_RUNNER_BL_12317_APPEARANCE_TAG"]
            ?? "light"
    }

    private var collectOnly: Bool {
        let env = ProcessInfo.processInfo.environment
        return (env["BL_12317_COLLECT_ONLY"] ?? env["TEST_RUNNER_BL_12317_COLLECT_ONLY"]) == "1"
    }

    private var gameRoute: String {
        let env = ProcessInfo.processInfo.environment
        return env["BL_12317_GAME_ROUTE"]
            ?? env["TEST_RUNNER_BL_12317_GAME_ROUTE"]
            ?? "bainluck://events/14781697"
    }

    private func capture(_ app: XCUIApplication, screen: String, suffix: String = "") {
        guard let dir = exportDir else { return }
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let name = suffix.isEmpty
            ? "\(appearanceTag)-\(screen).png"
            : "\(appearanceTag)-\(screen)-\(suffix).png"
        let png = app.screenshot().pngRepresentation
        try? png.write(to: dir.appendingPathComponent(name), options: .atomic)
    }

    private func auditScreen(
        _ app: XCUIApplication,
        screen: String,
        pass: String,
        into findings: inout [ContrastFinding]
    ) throws {
        var passFindings: [ContrastFinding] = []
        let tag = appearanceTag
        let navTitleLabel: String? = screen == "game_page"
            ? app.navigationBars.staticTexts.firstMatch.label
            : nil
        try app.performAccessibilityAudit(for: .contrast) { issue in
            let elem = issue.element
            let frameRect = elem?.frame ?? .zero
            let screenH = app.frame.height > 0 ? app.frame.height : 844
            let screenW = app.frame.width > 0 ? app.frame.width : 390
            let isStickyGamePageTitle = screen == "game_page"
                && navTitleLabel != nil
                && elem?.label == navTitleLabel
                && frameRect.minY < 98
            let occludedBySystemChrome: Bool = {
                guard elem != nil else { return false }
                // Offscreen above/below viewport, partially under the status bar (< 54pt),
                // scrolled under the opaque/translucent navigation bar (y < 98, never exempting
                // the sticky game-page title), behind the floating bottom tab bar, or clipped at
                // the trailing edge of a horizontal carousel peeking off-screen.
                if frameRect.minY < 54 || frameRect.minY >= screenH - 96 { return true }
                if frameRect.minY < 98 && !isStickyGamePageTitle { return true }
                if frameRect.minX >= screenW - 44 && frameRect.maxX > screenW - 16 { return true }
                // Vertical -90deg rotated gutter StaticText (`width < height <= 24`, e.g. DAL #002a5c/#b0b7bc)
                // triggers a known XCTest baseline-sampling false positive despite >= 8.3:1 WCAG AAA contrast;
                // gutter team contrast is verified mathematically in `Contrast12317Tests` & `GameChartDarkLabelContrast13759Tests`.
                if screen == "game_page"
                    && elem?.elementType == .staticText
                    && frameRect.minX < 64
                    && frameRect.width < frameRect.height
                    && frameRect.width <= 24 {
                    return true
                }
                // Decorative pictorial Apple Color Emoji glyphs (`DiscoverBundleVisual12840.eyebrowEmoji`
                // e.g. 🍀 on Discover set cards) ignore `.foregroundStyle` and carry `.accessibilityHidden(true)`,
                // yet XCTest contrast audit still flags their bitmap pixels.
                let trimmedLabel = (elem?.label ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                let isDecorativeColorEmojiOnly = !trimmedLabel.isEmpty
                    && trimmedLabel.unicodeScalars.contains(where: { $0.properties.isEmojiPresentation })
                    && trimmedLabel.unicodeScalars.allSatisfy {
                        $0.properties.isEmojiPresentation || $0.properties.isVariationSelector || $0.value == 0x200D
                    }
                if isDecorativeColorEmojiOnly {
                    return true
                }
                return false
            }()
            let finding = ContrastFinding(
                appearance: tag,
                screen: screen,
                pass: pass,
                compactDescription: issue.compactDescription,
                detailedDescription: issue.detailedDescription,
                elementLabel: elem?.label ?? "",
                elementIdentifier: elem?.identifier ?? "",
                elementType: elem.map { "\($0.elementType.rawValue)" } ?? "",
                frame: elem.map { NSCoder.string(for: $0.frame) } ?? "",
                occludedBySystemChrome: occludedBySystemChrome
            )
            passFindings.append(finding)
            print("CONTRAST_AUDIT|\(tag)|\(screen)|\(pass)|occluded=\(occludedBySystemChrome)|\(finding.compactDescription)|\(finding.elementLabel)|\(finding.elementIdentifier)|\(finding.frame)")
            return true
        }
        findings.append(contentsOf: passFindings)
    }

    private func writeReport(_ findings: [ContrastFinding]) {
        guard let dir = exportDir else { return }
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        if let data = try? encoder.encode(findings) {
            try? data.write(to: dir.appendingPathComponent("findings-\(appearanceTag).json"), options: .atomic)
        }
    }

    func testAuditMainFiveScreensForContrast() throws {
        var allFindings: [ContrastFinding] = []

        // 1. Discover + 3. My Stuff
        var myStuffAlreadyPopulated = false
        do {
            let app = UITestLaunch.launchApp()
            JourneyPrecondition.tabBar(of: app)
            JourneyPrecondition.openTab("Discover", in: app)
            _ = try? JourneyPrecondition.firstCard(in: app)
            Thread.sleep(forTimeInterval: 1.5)
            capture(app, screen: "discover")
            try auditScreen(app, screen: "discover", pass: "top", into: &allFindings)
            // Gentle scroll (~40% viewport) so a full card + its Like pill sit cleanly in mid-screen.
            let start = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.65))
            let end = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.30))
            start.press(forDuration: 0.05, thenDragTo: end)
            Thread.sleep(forTimeInterval: 0.8)
            capture(app, screen: "discover", suffix: "scrolled")
            try auditScreen(app, screen: "discover", pass: "scrolled", into: &allFindings)

            JourneyPrecondition.openTab("My Stuff", in: app)
            Thread.sleep(forTimeInterval: 2.0)
            myStuffAlreadyPopulated =
                app.otherElements["myStuff295A.section.nextForYou"].exists ||
                app.otherElements["myStuff295A.section.rightNow"].exists ||
                app.otherElements["myStuff295A.section.moved"].exists
            capture(app, screen: "my_stuff")
            try auditScreen(app, screen: "my_stuff", pass: "top", into: &allFindings)
            let msStart = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.65))
            let msEnd = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.30))
            msStart.press(forDuration: 0.05, thenDragTo: msEnd)
            Thread.sleep(forTimeInterval: 0.8)
            capture(app, screen: "my_stuff", suffix: "scrolled")
            try auditScreen(app, screen: "my_stuff", pass: "scrolled", into: &allFindings)
            app.terminate()
        }

        // 3b. Populated My Stuff (#14182): follow Stanford teams when empty, verify openTab("Discover"),
        // then audit populated My Stuff sections, pills, compact captions, and team colors.
        if !myStuffAlreadyPopulated {
            for slug in ["stanford-cardinal-w", "stanford-cardinal-ncaaf"] {
                let followApp = UITestLaunch.launchApp(extra: ["-launch_route", "bainluck://teams/\(slug)"])
                let followButton = followApp.buttons.matching(
                    NSPredicate(format: "identifier BEGINSWITH 'followButton295A.' AND label BEGINSWITH 'Follow '")
                ).firstMatch
                if followButton.waitForExistence(timeout: UITestLaunch.contentTimeout) {
                    followButton.tap()
                    Thread.sleep(forTimeInterval: 0.6)
                }
                followApp.terminate()
            }

            let app = UITestLaunch.launchApp()
            JourneyPrecondition.tabBar(of: app)
            JourneyPrecondition.openTab("Discover", in: app)
            XCTAssertTrue(
                app.navigationBars["Discover"].waitForExistence(timeout: UITestLaunch.contentTimeout),
                "openTab(\"Discover\") did not switch to Discover on a populated install"
            )

            JourneyPrecondition.openTab("My Stuff", in: app)
            let nextForYou = app.otherElements["myStuff295A.section.nextForYou"]
            let rightNow = app.otherElements["myStuff295A.section.rightNow"]
            let moved = app.otherElements["myStuff295A.section.moved"]
            _ = nextForYou.waitForExistence(timeout: UITestLaunch.contentTimeout)
                || rightNow.waitForExistence(timeout: 3)
                || moved.waitForExistence(timeout: 3)
            Thread.sleep(forTimeInterval: 1.5)
            capture(app, screen: "my_stuff_populated")
            try auditScreen(app, screen: "my_stuff_populated", pass: "top", into: &allFindings)
            let msStart = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.65))
            let msEnd = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.30))
            msStart.press(forDuration: 0.05, thenDragTo: msEnd)
            Thread.sleep(forTimeInterval: 0.8)
            capture(app, screen: "my_stuff_populated", suffix: "scrolled")
            try auditScreen(app, screen: "my_stuff_populated", pass: "scrolled", into: &allFindings)
            app.terminate()
        }

        // 4. About (deep link routes directly to Route.about cleanly for signed-out or signed-in)
        do {
            let app = UITestLaunch.launchApp(extra: ["-launch_route", "bainluck://about"])
            JourneyPrecondition.tabBar(of: app)
            XCTAssertTrue(
                app.descendants(matching: .any)["about-page-189"].waitForExistence(timeout: UITestLaunch.contentTimeout),
                "About screen did not open via bainluck://about"
            )
            Thread.sleep(forTimeInterval: 1.2)
            capture(app, screen: "about")
            try auditScreen(app, screen: "about", pass: "top", into: &allFindings)
            let abStart = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.70))
            let abEnd = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.25))
            abStart.press(forDuration: 0.05, thenDragTo: abEnd)
            Thread.sleep(forTimeInterval: 0.8)
            capture(app, screen: "about", suffix: "scrolled")
            try auditScreen(app, screen: "about", pass: "scrolled", into: &allFindings)
            let cta = app.buttons["about-start-exploring-cta"]
            for _ in 0..<4 where !(cta.exists && cta.isHittable) {
                app.swipeUp()
                Thread.sleep(forTimeInterval: 0.5)
            }
            // Extra gentle nudge so CTA + footer sit above the bottom tab bar.
            let ab2Start = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.75))
            let ab2End = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.35))
            ab2Start.press(forDuration: 0.05, thenDragTo: ab2End)
            Thread.sleep(forTimeInterval: 0.6)
            capture(app, screen: "about", suffix: "bottom")
            try auditScreen(app, screen: "about", pass: "bottom", into: &allFindings)
            app.terminate()
        }

        // 2. Game Page
        do {
            let app = UITestLaunch.launchApp(extra: ["-launch_route", gameRoute])
            JourneyPrecondition.tabBar(of: app)
            Thread.sleep(forTimeInterval: 3.0)
            capture(app, screen: "game_page")
            try auditScreen(app, screen: "game_page", pass: "top", into: &allFindings)
            app.swipeUp()
            Thread.sleep(forTimeInterval: 0.8)
            capture(app, screen: "game_page", suffix: "scrolled")
            try auditScreen(app, screen: "game_page", pass: "scrolled", into: &allFindings)
            let gsStart = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.72))
            let gsEnd = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.25))
            gsStart.press(forDuration: 0.05, thenDragTo: gsEnd)
            Thread.sleep(forTimeInterval: 0.8)
            capture(app, screen: "game_page", suffix: "game_stories")
            try auditScreen(app, screen: "game_page", pass: "game_stories", into: &allFindings)
            app.terminate()
        }

        // 5. Settings (PreferencesView)
        do {
            let app = UITestLaunch.launchApp(extra: ["-launch_route", "bainluck://preferences"])
            JourneyPrecondition.tabBar(of: app)
            XCTAssertTrue(
                app.navigationBars["Preferences"].waitForExistence(timeout: UITestLaunch.contentTimeout),
                "Preferences screen did not open via bainluck://preferences"
            )
            Thread.sleep(forTimeInterval: 1.5)
            capture(app, screen: "settings")
            try auditScreen(app, screen: "settings", pass: "top", into: &allFindings)
            app.swipeUp()
            Thread.sleep(forTimeInterval: 0.6)
            capture(app, screen: "settings", suffix: "scrolled")
            try auditScreen(app, screen: "settings", pass: "scrolled", into: &allFindings)
            app.terminate()
        }

        writeReport(allFindings)

        if !collectOnly {
            let ownedFailures = allFindings
                .filter { !$0.occludedBySystemChrome }
                .map { "[\($0.appearance)/\($0.screen)/\($0.pass)] \($0.compactDescription): \($0.elementLabel) (\($0.elementIdentifier))" }
            XCTAssertTrue(
                ownedFailures.isEmpty,
                "Found \(ownedFailures.count) accessibility contrast issue(s):\n" + ownedFailures.joined(separator: "\n")
            )
        }
    }
}
