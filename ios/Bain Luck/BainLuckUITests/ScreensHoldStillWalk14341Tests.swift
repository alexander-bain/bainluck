import XCTest

/// #14341 ("Screens hold still"): automated cold-open layout-stability walk (Round Two).
///
/// Opens each target screen cold under two reader states (signed out 0+0, and 3 follows + 2 pins),
/// plus Round Two screens (Play door, Rodeo, Showdown, Futures many-outcome & Yes/No, Live game,
/// Collection, Team, League, Sign-in sheet, First run) and largest text size (`AX5`).
/// Captures atomic `XCUIElementSnapshot`s at `t = 0s, 1s, 3s, 10s` with ZERO touches, plus `bg`.
///
/// Round Two `5a` rule: a screen NEVER grades `PASS` when it fails to load content (`maxItems < min`
/// or still shows a loading/retry placeholder, or jumps late from an unloaded skeleton to loaded cards).
///
/// By default (`BL_14341_ASSERT_ALL_PASS != "1"`) this walk reports the honest table without failing
/// baseline runs. Setting `BL_14341_ASSERT_ALL_PASS=1` enforces 100% pass.
@MainActor
final class ScreensHoldStillWalk14341Tests: XCTestCase {

    private enum ScreenKind: String, CaseIterable {
        case discover = "Discover"
        case sports = "Sports"
        case browse = "Browse"
        case explore = "Explore"
        case myStuff = "My Stuff"
        case preferences = "Preferences"
        case search = "Search"
        case gamePage = "Game page"
        case playBefore = "Play (before playing)"
        case playRodeo = "Play · Rodeo"
        case playShowdown = "Play · Showdown"
        case futuresMany = "Futures (many outcomes)"
        case futuresYesNo = "Futures (Yes or No)"
        case gameLive = "Game (live)"
        case collection = "Collection"
        case team = "Team page"
        case league = "League page"
        case signInSheet = "Sign-in sheet"
        case firstRun = "First run"
        case firstRunOnboarding = "First run · My Stuff"

        static var roundOneCore: [ScreenKind] {
            [.discover, .sports, .browse, .explore, .myStuff, .preferences, .search, .gamePage]
        }

        static var roundTwoExtended: [ScreenKind] {
            [
                .playBefore,
                .playRodeo,
                .playShowdown,
                .futuresMany,
                .futuresYesNo,
                .gameLive,
                .collection,
                .team,
                .league,
                .signInSheet,
                .firstRun,
                .firstRunOnboarding,
            ]
        }

        static var roundTwoAX5: [ScreenKind] {
            [.discover, .sports, .browse, .playBefore, .search, .gamePage, .futuresMany, .team, .signInSheet, .firstRun, .firstRunOnboarding]
        }

        static var roundTwoIPad: [ScreenKind] {
            [.discover, .sports, .browse, .playBefore, .search, .gamePage, .futuresMany, .collection, .team, .league, .firstRun, .firstRunOnboarding]
        }

        func minLoadedItems(for state: ReaderState) -> Int {
            // At AX5 or iPad split/dense grids, slightly fewer discrete items fit in the 450-node viewport snapshot,
            // while still far above a 2–5 item empty/loading skeleton.
            let factor: Int = (state == .ax5Cold) ? 1 : 0
            switch self {
            case .discover: return factor == 1 ? 5 : 10
            case .sports: return 15
            case .browse: return factor == 1 ? 5 : 10
            case .explore: return 8
            case .myStuff: return 6
            case .preferences: return 10
            case .search: return 10
            case .gamePage, .gameLive: return 10
            case .playBefore: return 4
            case .playRodeo: return 4
            case .playShowdown: return 4
            case .futuresMany: return 6
            case .futuresYesNo: return 5
            case .collection: return 6
            case .team: return 6
            case .league: return 6
            case .signInSheet: return 3
            case .firstRun, .firstRunOnboarding: return 5
            }
        }
    }

    private enum ReaderState: String, CaseIterable {
        case signedOut = "Signed out (0+0)"
        case seeded = "3 follows + 2 pins"
        case ax5Cold = "AX5 cold start"
        case iPadRegular = "iPad regular"
    }

    private struct WalkFixtures {
        let upcomingEventID: Int
        let secondPinID: Int
        let liveEventID: Int?
        let manyFuturesID: Int
        let yesNoFuturesID: Int
        let collectionSlug: String
        let teamSlug: String
        let leagueSlug: String
    }

    private struct SampleItem: Equatable {
        let key: String
        let text: String
        let rect: CGRect
        let isHeadingCandidate: Bool
    }

    private struct ScreenSnapshot {
        let label: String
        let items: [SampleItem]
        let headingCounts: [(label: String, count: Int)]
    }

    private struct WalkRow {
        let screen: ScreenKind
        let state: ReaderState
        let pass: Bool
        let maxShiftPt: CGFloat
        let countChanges: Int
        let firstMoveAt: String
        let rebuiltOnReturn: String
        let details: String
    }

    private struct ComparisonResult {
        let maxShiftPt: CGFloat
        let countChanges: Int
        let firstMoveAt: String
        let notes: [String]
        var hasDrift: Bool { maxShiftPt > 1.0 || countChanges > 0 || !notes.isEmpty }
    }

    override func setUpWithError() throws {
        continueAfterFailure = true
    }

    // MARK: - Core 16-cell walk (with 5a "not loaded" check)

    func testWalkFirstFiveScreensHoldStill14341() async throws {
        let fx = await fetchWalkFixtures()
        let seededArgs = try buildSeededArgs(pinIDs: [fx.upcomingEventID, fx.secondPinID])
        let clearedArgs = Self.clearedDefaultsArgs

        var rows: [WalkRow] = []
        for state in [ReaderState.signedOut, .seeded] {
            let stateArgs = (state == .signedOut) ? clearedArgs : seededArgs
            for screen in ScreenKind.roundOneCore {
                rows.append(walkOneScreen(screen: screen, state: state, stateArgs: stateArgs, fixtures: fx))
            }
        }

        emitReport(rows: rows, filename: "first-table.md", tag: "WALK14341_CORE")
    }

    // MARK: - Round Two extended screens (390pt Default)

    func testWalkExtendedScreensRound2_14341() async throws {
        let fx = await fetchWalkFixtures()
        var rows: [WalkRow] = []
        for screen in ScreenKind.roundTwoExtended {
            rows.append(walkOneScreen(screen: screen, state: .signedOut, stateArgs: Self.clearedDefaultsArgs, fixtures: fx))
        }
        emitReport(rows: rows, filename: "round2-extended-table.md", tag: "WALK14341_EXTENDED")
    }

    // MARK: - Round Two Largest Text Size (AX5)

    func testWalkLargestTextRound2_14341() async throws {
        let fx = await fetchWalkFixtures()
        let ax5Args = Self.clearedDefaultsArgs + [
            "-UIPreferredContentSizeCategoryName",
            "UICTContentSizeCategoryAccessibilityXXXL",
        ]
        var rows: [WalkRow] = []
        for screen in ScreenKind.roundTwoAX5 {
            rows.append(walkOneScreen(screen: screen, state: .ax5Cold, stateArgs: ax5Args, fixtures: fx))
        }
        emitReport(rows: rows, filename: "round2-ax5-table.md", tag: "WALK14341_AX5")
    }

    // MARK: - Round Two iPad Width (5d)

    func testWalkIPadRound2_14341() async throws {
        let fx = await fetchWalkFixtures()
        var rows: [WalkRow] = []
        for screen in ScreenKind.roundTwoIPad {
            rows.append(walkOneScreen(screen: screen, state: .iPadRegular, stateArgs: Self.clearedDefaultsArgs, fixtures: fx))
        }
        emitReport(rows: rows, filename: "round2-ipad-table.md", tag: "WALK14341_IPAD")
    }

    private func emitReport(rows: [WalkRow], filename: String, tag: String) {
        let passing = rows.filter(\.pass).count
        let table = formatMarkdownTable(rows: rows, passing: passing)
        print("\n\(tag)_BEGIN\n\(table)\n\(tag)_END\n")

        let outDir = URL(fileURLWithPath: "/tmp/walk_14341", isDirectory: true)
        try? FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
        try? table.write(to: outDir.appendingPathComponent(filename), atomically: true, encoding: .utf8)

        let attachment = XCTAttachment(string: table)
        attachment.name = filename
        attachment.lifetime = .keepAlways
        add(attachment)

        if ProcessInfo.processInfo.environment["BL_14341_ASSERT_ALL_PASS"] == "1" {
            let failures = rows.filter { !$0.pass }.map { "\($0.screen.rawValue) [\($0.state.rawValue)]: \($0.details)" }
            XCTAssertEqual(passing, rows.count, "Screens did not hold still:\n" + failures.joined(separator: "\n"))
        }
    }

    private static let clearedDefaultsArgs: [String] = [
        "-bainluck_pins.guest.Events", "<5b5d>",
        "-bainluck_pins.guest.Futures", "<5b5d>",
        "-bainluck_followed_subjects", "<5b5d>",
    ]

    private static var todayPacificString: String {
        let df = DateFormatter()
        df.dateFormat = "yyyy-MM-dd"
        df.timeZone = TimeZone(identifier: "America/Los_Angeles")!
        return df.string(from: Date())
    }

    // MARK: - Single screen cold walk

    private func walkOneScreen(
        screen: ScreenKind,
        state: ReaderState,
        stateArgs: [String],
        fixtures fx: WalkFixtures
    ) -> WalkRow {
        if screen == .gameLive && fx.liveEventID == nil {
            return WalkRow(
                screen: screen,
                state: state,
                pass: false,
                maxShiftPt: 0,
                countChanges: 0,
                firstMoveAt: "n/a",
                rebuiltOnReturn: "—",
                details: "not loaded (no live event on server feed during walk)"
            )
        }

        var extra = stateArgs
        let usesRouteNavigation = (state == .iPadRegular || state == .ax5Cold)
        switch screen {
        case .sports where usesRouteNavigation:
            extra += ["-launch_route", "bainluck://events"]
        case .browse where usesRouteNavigation:
            extra += ["-launch_route", "bainluck://playoffs"]
        case .search where usesRouteNavigation:
            extra += ["-launch_route", "bainluck://search"]
        case .playBefore where usesRouteNavigation:
            extra += ["-launch_route", "bainluck://guess"]
        case .gamePage:
            extra += ["-launch_route", "bainluck://events/\(fx.upcomingEventID)"]
        case .gameLive:
            extra += ["-launch_route", "bainluck://events/\(fx.liveEventID ?? fx.upcomingEventID)"]
        case .preferences:
            extra += ["-launch_route", "bainluck://preferences"]
        case .playRodeo:
            extra += ["-bl_12619_played_today_day_pt", Self.todayPacificString]
        case .playShowdown:
            extra += ["-launch_route", "bainluck://guess/showdown"]
        case .futuresMany:
            extra += ["-launch_route", "bainluck://futures/\(fx.manyFuturesID)"]
        case .futuresYesNo:
            extra += ["-launch_route", "bainluck://futures/\(fx.yesNoFuturesID)"]
        case .collection:
            extra += ["-launch_route", "bainluck://collections/\(fx.collectionSlug)"]
        case .team:
            extra += ["-launch_route", "bainluck://team/\(fx.teamSlug)"]
        case .league:
            extra += ["-launch_route", "bainluck://playoffs/\(fx.leagueSlug)"]
        case .firstRun:
            // Re-arm Discover's first-run welcome sheet without tripping notification alert.
            extra = extra.enumerated().map { idx, arg in
                if idx > 0 && extra[idx - 1] == "-discover_onboarded" { return "NO" }
                return arg
            } + ["-discover_onboarded", "NO"]
        default:
            break
        }

        let app = UITestLaunch.launchApp(extra: extra)
        defer { app.terminate() }

        if screen == .firstRun {
            // Wait directly for FirstRunChecklistRootView364A's Skip or checklist content without requiring tabBar to be unhittable.
            let skipBtn = app.buttons["Skip"].firstMatch
            _ = skipBtn.waitForExistence(timeout: UITestLaunch.launchTimeout)
        } else if state == .iPadRegular {
            let navOrContent = app.navigationBars.firstMatch.waitForExistence(timeout: UITestLaunch.launchTimeout)
                || app.scrollViews.firstMatch.waitForExistence(timeout: 3)
            guard navOrContent else {
                return WalkRow(
                    screen: screen,
                    state: state,
                    pass: false,
                    maxShiftPt: 0,
                    countChanges: 0,
                    firstMoveAt: "launch",
                    rebuiltOnReturn: "—",
                    details: "iPad screen did not mount within \(Int(UITestLaunch.launchTimeout))s"
                )
            }
            Thread.sleep(forTimeInterval: 3.0)
        } else {
            let tabBar = app.tabBars.firstMatch
            let discoverSidebarOrBtn = app.buttons["Discover"].firstMatch
            let mounted = tabBar.waitForExistence(timeout: UITestLaunch.launchTimeout)
                || discoverSidebarOrBtn.waitForExistence(timeout: 2)
            guard mounted else {
                return WalkRow(
                    screen: screen,
                    state: state,
                    pass: false,
                    maxShiftPt: 0,
                    countChanges: 0,
                    firstMoveAt: "launch",
                    rebuiltOnReturn: "—",
                    details: "Navigation chrome did not mount within \(Int(UITestLaunch.launchTimeout))s"
                )
            }

            if !usesRouteNavigation {
                switch (screen, state) {
                case (.discover, .signedOut), (.discover, .ax5Cold), (.discover, .iPadRegular), (.myStuff, .seeded):
                    break
                case (.discover, .seeded):
                    _ = tapTab("Discover", tabBar: tabBar, app: app)
                case (.myStuff, .signedOut):
                    _ = tapTab("My Stuff", tabBar: tabBar, app: app)
                case (.sports, _):
                    _ = tapTab("Sports", tabBar: tabBar, app: app)
                case (.browse, _):
                    _ = tapTab("Browse", tabBar: tabBar, app: app)
                case (.explore, _):
                    if tapTab("Browse", tabBar: tabBar, app: app) {
                        let card = app.buttons.matching(NSPredicate(format: "label CONTAINS[c] 'Futures Markets'")).firstMatch
                        for _ in 0..<4 where !card.exists { app.swipeUp() }
                        if card.waitForExistence(timeout: 5) { card.tap() }
                    }
                case (.search, _):
                    _ = tapTab("Search", tabBar: tabBar, app: app)
                case (.playBefore, _):
                    _ = tapTab("Play", tabBar: tabBar, app: app)
                case (.playRodeo, _):
                    if tapTab("Play", tabBar: tabBar, app: app) {
                        let rodeoBtn = app.buttons["playDoor14973.rodeo"].firstMatch
                        for _ in 0..<3 where !rodeoBtn.exists { app.swipeUp() }
                        if rodeoBtn.waitForExistence(timeout: 6) { rodeoBtn.tap() }
                    }
                case (.firstRunOnboarding, _):
                    if tapTab("My Stuff", tabBar: tabBar, app: app) {
                        let startBtn = app.buttons["Get Started"].firstMatch
                        if startBtn.waitForExistence(timeout: 6) {
                            startBtn.tap()
                            let skipBtn = app.buttons["Skip"].firstMatch
                            _ = skipBtn.waitForExistence(timeout: UITestLaunch.contentTimeout)
                        }
                    }
                case (.signInSheet, _):
                    if tapTab("My Stuff", tabBar: tabBar, app: app) {
                        let signIn = app.buttons.matching(NSPredicate(format: "label CONTAINS[c] 'Continue with Google' OR label CONTAINS[c] 'Continue with Apple' OR label CONTAINS[c] 'Sign in'")).firstMatch
                        _ = signIn.waitForExistence(timeout: 6)
                    }
                case (.preferences, _):
                    _ = app.navigationBars["Preferences"].waitForExistence(timeout: UITestLaunch.contentTimeout)
                case (.playShowdown, _):
                    _ = app.navigationBars.firstMatch.waitForExistence(timeout: UITestLaunch.contentTimeout)
                    Thread.sleep(forTimeInterval: 0.6)
                case (.gamePage, _), (.gameLive, _), (.futuresMany, _), (.futuresYesNo, _), (.collection, _), (.team, _), (.league, _):
                    let backBtn = app.navigationBars.buttons.matching(NSPredicate(format: "label == 'Pin' OR label == 'Unpin' OR label == 'Back'")).firstMatch
                    _ = backBtn.waitForExistence(timeout: UITestLaunch.contentTimeout)
                    // Let NavigationStack push spring settle before t=0s snapshot so toolbar capsules aren't measured mid-transition (42.9->44pt).
                    Thread.sleep(forTimeInterval: 0.6)
                default:
                    break
                }
            } else {
                // Route-driven launch (AX5 or iPad): allow LaunchRig routeDelay + initial push to settle.
                Thread.sleep(forTimeInterval: 3.0)
                switch screen {
                case .gamePage, .gameLive, .futuresMany, .futuresYesNo, .collection, .team, .league:
                    let backBtn = app.navigationBars.buttons.matching(NSPredicate(format: "label == 'Pin' OR label == 'Unpin' OR label == 'Back'")).firstMatch
                    _ = backBtn.waitForExistence(timeout: UITestLaunch.contentTimeout)
                    Thread.sleep(forTimeInterval: 0.6)
                default:
                    break
                }
            }
        }

        // Wait for first loaded paint (or until timeout) so we never mistake an early 3-item skeleton for a loaded screen unless content fails to land.
        let minItems = screen.minLoadedItems(for: state)
        let deadline = Date().addingTimeInterval(UITestLaunch.contentTimeout)
        var t0 = captureVisibleSnapshot(label: "t=0s", in: app)
        while (t0.items.count < minItems || isLoadingPlaceholder(t0)) && Date() < deadline {
            if t0.items.count >= minItems && !isLoadingPlaceholder(t0) {
                break
            }
            RunLoop.current.run(until: Date().addingTimeInterval(0.25))
            t0 = captureVisibleSnapshot(label: "t=0s", in: app)
        }
        guard !t0.items.isEmpty else {
            return WalkRow(
                screen: screen,
                state: state,
                pass: false,
                maxShiftPt: 0,
                countChanges: 0,
                firstMoveAt: "t=0s",
                rebuiltOnReturn: "—",
                details: "not loaded (no visible items painted within timeout)"
            )
        }

        Thread.sleep(forTimeInterval: 1.0)
        let t1 = captureVisibleSnapshot(label: "t=1s", in: app)

        Thread.sleep(forTimeInterval: 2.0)
        let t3 = captureVisibleSnapshot(label: "t=3s", in: app)

        Thread.sleep(forTimeInterval: 7.0)
        let t10 = captureVisibleSnapshot(label: "t=10s", in: app)

        XCUIDevice.shared.press(.home)
        Thread.sleep(forTimeInterval: 2.0)
        app.activate()
        _ = app.wait(for: .runningForeground, timeout: 10)
        Thread.sleep(forTimeInterval: 1.5)
        let tBg = captureVisibleSnapshot(label: "bg", in: app)
        Thread.sleep(forTimeInterval: 2.5)
        let tBgSettled = captureVisibleSnapshot(label: "bgSettled", in: app)

        return evaluate(baseline: t0, samples: [t1, t3, t10], backgroundSample: tBg, postBackgroundSample: tBgSettled, screen: screen, state: state)
    }

    @discardableResult
    private func tapTab(_ title: String, tabBar: XCUIElement, app: XCUIApplication) -> Bool {
        let btn = tabBar.exists ? tabBar.buttons[title].firstMatch : app.buttons[title].firstMatch
        guard btn.waitForExistence(timeout: 10) else { return false }
        if !btn.isSelected { btn.tap() }
        return true
    }

    // MARK: - Atomic Snapshot & Diffing

    private func captureVisibleSnapshot(label: String, in app: XCUIApplication) -> ScreenSnapshot {
        guard let root = try? app.snapshot() else {
            return ScreenSnapshot(label: label, items: [], headingCounts: [])
        }
        let winFrame = root.children.first(where: { $0.elementType == .window })?.frame ?? root.frame
        let safeWin = winFrame.isEmpty ? CGRect(x: 0, y: 0, width: 390, height: 844) : winFrame
        let viewport = CGRect(
            x: 0,
            y: safeWin.minY + 54,
            width: safeWin.width,
            height: max(100, safeWin.height - 54 - 84)
        )

        var flat: [(snapshot: XCUIElementSnapshot, inNavigationBar: Bool)] = []
        collectSnapshots(from: root, inNavigationBar: false, into: &flat, limit: 450)

        var items: [SampleItem] = []
        var counts: [(label: String, count: Int)] = []
        var seenKeys: [String: Int] = [:]

        for entry in flat {
            let el = entry.snapshot
            guard el.elementType == .staticText || el.elementType == .button else { continue }
            let rect = el.frame
            guard rect.width > 8, rect.height > 8, rect.intersects(viewport) else { continue }
            let rawText = (el.label.isEmpty ? (el.value as? String ?? "") : el.label)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            guard !rawText.isEmpty else { continue }

            let ident = el.identifier.trimmingCharacters(in: .whitespacesAndNewlines)
            let baseKey = ident.isEmpty ? normalizeTextKey(rawText) : ident
            let occ = (seenKeys[baseKey] ?? 0) + 1
            seenKeys[baseKey] = occ
            let key = "\(baseKey)#\(occ)"

            let isHeading = !entry.inNavigationBar
                && el.elementType == .staticText
                && looksLikeHeading(rawText, identifier: ident)
            items.append(SampleItem(key: key, text: rawText, rect: rect, isHeadingCandidate: isHeading))

            if !entry.inNavigationBar, let countInfo = extractHeadingCount(rawText, identifier: ident) {
                counts.append(countInfo)
            }
        }

        return ScreenSnapshot(label: label, items: items, headingCounts: counts)
    }

    private func collectSnapshots(
        from node: XCUIElementSnapshot,
        inNavigationBar: Bool,
        into out: inout [(snapshot: XCUIElementSnapshot, inNavigationBar: Bool)],
        limit: Int
    ) {
        if out.count >= limit { return }
        let inNav = inNavigationBar || node.elementType == .navigationBar
        out.append((node, inNav))
        for child in node.children {
            if out.count >= limit { return }
            collectSnapshots(from: child, inNavigationBar: inNav, into: &out, limit: limit)
        }
    }

    private func isLoadingPlaceholder(_ snap: ScreenSnapshot) -> Bool {
        snap.items.contains { item in
            let low = item.text.lowercased()
            return low.contains("loading games")
                || low == "loading…"
                || low == "loading..."
                || low.contains("couldn't load")
                || low.contains("no connection")
        }
    }

    private func evaluate(
        baseline: ScreenSnapshot,
        samples: [ScreenSnapshot],
        backgroundSample: ScreenSnapshot,
        postBackgroundSample: ScreenSnapshot,
        screen: ScreenKind,
        state: ReaderState
    ) -> WalkRow {
        let minItems = screen.minLoadedItems(for: state)
        let allSamples = [baseline] + samples
        let maxItemsObserved = allSamples.map(\.items.count).max() ?? 0
        let steadyResult = compareSnapshots(baseline: baseline, samples: samples)
        let bgResult = compareSnapshots(baseline: baseline, samples: [backgroundSample])
        let postBgResult = compareSnapshots(baseline: backgroundSample, samples: [postBackgroundSample])

        // 5a: Never grade PASS if screen remained unloaded or replaced a small skeleton late.
        var unloadedReason: String? = nil
        var unloadedFirstAt = steadyResult.firstMoveAt
        if maxItemsObserved < minItems {
            unloadedReason = "not loaded (\(baseline.items.count) items at t=0s, max \(maxItemsObserved) < min \(minItems))"
            if unloadedFirstAt == "—" { unloadedFirstAt = "t=0s" }
        } else if isLoadingPlaceholder(baseline), let loadedLate = samples.first(where: { !isLoadingPlaceholder($0) && $0.items.count >= minItems }) {
            unloadedReason = "not loaded at t=0s (\(baseline.items.count) items placeholder; loaded \(loadedLate.items.count) at \(loadedLate.label))"
            unloadedFirstAt = loadedLate.label
        } else if baseline.items.count < minItems, let loadedLate = samples.first(where: { $0.items.count >= minItems }) {
            unloadedReason = "not loaded at t=0s (\(baseline.items.count) -> \(loadedLate.items.count) items at \(loadedLate.label))"
            unloadedFirstAt = loadedLate.label
        } else if let errSample = allSamples.first(where: { isLoadingPlaceholder($0) && $0.items.count < minItems }) {
            unloadedReason = "not loaded (\(errSample.label) showed loading/error with \(errSample.items.count) items)"
            if unloadedFirstAt == "—" { unloadedFirstAt = errSample.label }
        }

        // Call 324: a return passes with at most one rebuild and no movement after that one step.
        let postReturnMoved = postBgResult.hasDrift
        let pass = (unloadedReason == nil) && !steadyResult.hasDrift && !postReturnMoved
        var noteParts: [String] = []
        if let unloadedReason { noteParts.append(unloadedReason) }
        noteParts.append(contentsOf: steadyResult.notes)
        if postReturnMoved {
            noteParts.append("moved after return (\(postBgResult.notes.joined(separator: ", ")))")
        }
        let detailText = noteParts.isEmpty
            ? "Held still 0–10s (\(baseline.items.count) items)"
            : noteParts.joined(separator: "; ")

        let rebuiltText: String
        if bgResult.hasDrift {
            let firstNote = bgResult.notes.first?.replacingOccurrences(of: "bg: ", with: "") ?? "layout changed"
            rebuiltText = postReturnMoved ? "Yes, moved after (\(firstNote))" : "Yes, held after (\(firstNote))"
        } else {
            rebuiltText = "No"
        }

        return WalkRow(
            screen: screen,
            state: state,
            pass: pass,
            maxShiftPt: steadyResult.maxShiftPt,
            countChanges: steadyResult.countChanges,
            firstMoveAt: unloadedFirstAt,
            rebuiltOnReturn: rebuiltText,
            details: detailText
        )
    }

    private func compareSnapshots(
        baseline: ScreenSnapshot,
        samples: [ScreenSnapshot]
    ) -> ComparisonResult {
        let tolerance: CGFloat = 1.0
        var maxShift: CGFloat = 0
        var firstMoveAt = "—"
        var notes: [String] = []
        var countChanges = 0

        let baseByKey = Dictionary(baseline.items.map { ($0.key, $0) }, uniquingKeysWith: { first, _ in first })
        let baseCounts = Dictionary(baseline.headingCounts.map { ($0.label, $0.count) }, uniquingKeysWith: { first, _ in first })

        for sample in samples {
            for item in sample.items {
                if isLiveValueOnly(item.text) { continue }
                if let prev = baseByKey[item.key] {
                    let signedDx = item.rect.minX - prev.rect.minX
                    let signedDy = item.rect.minY - prev.rect.minY
                    let signedDh = item.rect.height - prev.rect.height
                    let shift = max(abs(signedDx), max(abs(signedDy), abs(signedDh)))
                    if shift > maxShift { maxShift = shift }
                    if shift > tolerance, notes.count < 2 {
                        if firstMoveAt == "—" { firstMoveAt = sample.label }
                        let short = String(item.text.prefix(28))
                        notes.append("\(sample.label): \"\(short)\" Δx=\(String(format: "%.1f", signedDx))pt Δy=\(String(format: "%.1f", signedDy))pt hΔ=\(String(format: "%.1f", signedDh))pt")
                    }
                }
            }

            let sampleMap = Dictionary(sample.headingCounts.map { ($0.label, $0.count) }, uniquingKeysWith: { first, _ in first })
            for (hLabel, prevCount) in baseCounts {
                if let nowCount = sampleMap[hLabel], nowCount != prevCount {
                    countChanges += 1
                    if firstMoveAt == "—" { firstMoveAt = sample.label }
                    if notes.count < 3 {
                        notes.append("\(sample.label): \(hLabel) \(prevCount)→\(nowCount)")
                    }
                }
            }

            let insertedAboveMid = sample.items.first { item in
                baseByKey[item.key] == nil
                    && !isLiveValueOnly(item.text)
                    && item.isHeadingCandidate
                    && item.rect.minY <= 500
            }
            if let inserted = insertedAboveMid, notes.count < 3 {
                if firstMoveAt == "—" { firstMoveAt = sample.label }
                notes.append("\(sample.label): section \"\(inserted.text.prefix(28))\" inserted")
            }
        }

        return ComparisonResult(
            maxShiftPt: maxShift,
            countChanges: countChanges,
            firstMoveAt: firstMoveAt,
            notes: notes
        )
    }

    // MARK: - Helpers

    private func isLiveValueOnly(_ text: String) -> Bool {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.hasSuffix("%") && trimmed.count <= 6 { return true }
        if trimmed.range(of: #"^(?:now\s+)?\d+(?:\.\d+)?\s*(?:%|percent)$"#, options: [.regularExpression, .caseInsensitive]) != nil {
            return true
        }
        if trimmed.range(of: #"^score\s+\d+$"#, options: [.regularExpression, .caseInsensitive]) != nil {
            return true
        }
        return trimmed.range(of: #"^\d+\s*[-–]\s*\d+$"#, options: .regularExpression) != nil
    }

    private func looksLikeHeading(_ text: String, identifier: String) -> Bool {
        if isLiveValueOnly(text) { return false }
        if identifier.contains("heading") || identifier.contains("header") { return true }
        let words = text.split(separator: " ")
        return words.count <= 6 && !text.contains("%")
    }

    private func extractHeadingCount(_ text: String, identifier: String) -> (label: String, count: Int)? {
        let patterns: [(regex: String, labelGroup: Int, countGroup: Int)] = [
            (#"^([A-Za-z][A-Za-z\s]{1,22}?)\s*\((\d+)\)$"#, 1, 2),
            (#"^([A-Za-z][A-Za-z\s]{1,22}?)\s*[·•]\s*(\d+)$"#, 1, 2),
            (#"^([A-Za-z][A-Za-z\s]{1,22}?)\s+(\d+)$"#, 1, 2),
        ]
        for p in patterns {
            if let re = try? NSRegularExpression(pattern: p.regex),
               let m = re.firstMatch(in: text, range: NSRange(text.startIndex..., in: text)),
               let lRange = Range(m.range(at: p.labelGroup), in: text),
               let cRange = Range(m.range(at: p.countGroup), in: text),
               let n = Int(text[cRange]) {
                let lbl = String(text[lRange]).trimmingCharacters(in: .whitespacesAndNewlines)
                if lbl.lowercased() == "score" { return nil }
                return (lbl, n)
            }
        }
        return nil
    }

    private func normalizeTextKey(_ text: String) -> String {
        if let n = extractHeadingCount(text, identifier: "") {
            return "heading:\(n.label.lowercased())"
        }
        return String(text.prefix(40))
    }

    private func formatMarkdownTable(rows: [WalkRow], passing: Int) -> String {
        var lines: [String] = [
            "Score: **\(passing) / \(rows.count)** screens holding still 0–10s with no touch (`maxMove <= 1.0pt`, `countChanges == 0`, and actually loaded). Return from background is reported separately in `Rebuilt on return`.",
            "",
            "| Screen | Reader state | Holds still | Max shift 0–10s (pt) | Count changes | First change | Rebuilt on return | Notes |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for r in rows {
            let grade = r.pass ? "PASS" : "FAIL"
            let shiftStr = String(format: "%.1f", r.maxShiftPt)
            let safeRebuilt = r.rebuiltOnReturn.replacingOccurrences(of: "|", with: "/")
            let safeNotes = r.details.replacingOccurrences(of: "|", with: "/")
            lines.append("| \(r.screen.rawValue) | \(r.state.rawValue) | \(grade) | \(shiftStr) | \(r.countChanges) | \(r.firstMoveAt) | \(safeRebuilt) | \(safeNotes) |")
        }
        return lines.joined(separator: "\n")
    }

    // MARK: - Production fixture seeding (no app edits)

    private func fetchWalkFixtures() async -> WalkFixtures {
        var upcomingID = 15359389
        var secondID = 15359390
        var liveID: Int? = nil
        var manyFuturesID = 75942499
        var yesNoFuturesID = 73092213
        var collectionSlug = "nfl-2026-week-15"

        if let url = URL(string: "https://api.bainluck.com/api/events/faceted?per_page=50"),
           let (data, _) = try? await URLSession.shared.data(from: url),
           let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           let events = json["events"] as? [[String: Any]] {
            let ids = events.compactMap { $0["id"] as? Int }
            if let first = ids.first { upcomingID = first }
            if ids.count > 1 { secondID = ids[1] }
            liveID = events.first(where: { ($0["status"] as? String) == "live" })?["id"] as? Int
        }

        if let url = URL(string: "https://api.bainluck.com/api/futures/faceted?per_page=30"),
           let (data, _) = try? await URLSession.shared.data(from: url),
           let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           let markets = json["markets"] as? [[String: Any]] {
            if let many = markets.first(where: { ($0["outcome_count"] as? Int ?? 0) >= 4 })?["id"] as? Int {
                manyFuturesID = many
            }
            if let yesNo = markets.first(where: { ($0["outcome_count"] as? Int ?? 0) == 2 })?["id"] as? Int {
                yesNoFuturesID = yesNo
            }
        }

        if let url = URL(string: "https://api.bainluck.com/api/containers/discover"),
           let (data, _) = try? await URLSession.shared.data(from: url),
           let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           let colls = json["collections"] as? [[String: Any]],
           let slug = colls.first?["slug"] as? String {
            collectionSlug = slug
        }

        return WalkFixtures(
            upcomingEventID: upcomingID,
            secondPinID: secondID,
            liveEventID: liveID,
            manyFuturesID: manyFuturesID,
            yesNoFuturesID: yesNoFuturesID,
            collectionSlug: collectionSlug,
            teamSlug: "boston-celtics",
            leagueSlug: "nba"
        )
    }

    private func buildSeededArgs(pinIDs: [Int]) throws -> [String] {
        let pinData = try JSONSerialization.data(withJSONObject: pinIDs)
        let follows: [[String: Any]] = [
            ["kind": "team", "slug": "boston-celtics", "teamId": 100, "sportKey": "basketball_nba", "name": "Boston Celtics"],
            ["kind": "team", "slug": "los-angeles-lakers", "teamId": 49, "sportKey": "basketball_nba", "name": "Los Angeles Lakers"],
            ["kind": "team", "slug": "kansas-city-chiefs", "teamId": 560, "sportKey": "americanfootball_nfl", "name": "Kansas City Chiefs"],
        ]
        let followData = try JSONSerialization.data(withJSONObject: follows)
        return [
            "-bainluck_pins.guest.Events", plistDataHex(pinData),
            "-bainluck_pins.guest.Futures", "<5b5d>",
            "-bainluck_followed_subjects", plistDataHex(followData),
        ]
    }

    private func plistDataHex(_ data: Data) -> String {
        "<" + data.map { String(format: "%02x", $0) }.joined() + ">"
    }
}
