import XCTest

/// #14341 ("Screens hold still"): automated cold-open layout-stability walk.
///
/// Opens each of the five stranger screens (Discover, Sports, My Stuff, Search, one game page)
/// cold under two states (signed out, and signed out with 3 follows + 2 pins), captures one atomic
/// `XCUIElementSnapshot` per time point at:
///   - first draw (`t = 0s`)
///   - `t = 1s`
///   - `t = 3s`
///   - `t = 10s`
/// with ZERO touches during the observation window, plus one separate sample after returning
/// from background (`bg`).
///
/// A screen grades **PASS** iff nothing moved (`maxDeltaPt <= 1.0`) and no heading count changed
/// across `0–10s` with no touch ("Holds still"). The after-background check is reported in its
/// own column ("Rebuilt on return") and does not count against the screen.
/// By default (`BL_14341_ASSERT_ALL_PASS != "1"`) this walk reports the honest `X / 10` score
/// table without failing the baseline PR. Setting `BL_14341_ASSERT_ALL_PASS=1` enforces `score == 10/10`.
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
    }

    private enum ReaderState: String, CaseIterable {
        case signedOut = "Signed out (0+0)"
        case seeded = "3 follows + 2 pins"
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

    func testWalkFirstFiveScreensHoldStill14341() async throws {
        let ids = await fetchLiveOrUpcomingEventIDs()
        let eventID = ids.first ?? 15357221
        let secondPinID = ids.count > 1 ? ids[1] : (eventID == 15357221 ? 15357171 : 15357221)
        let seededArgs = try buildSeededArgs(pinIDs: [eventID, secondPinID])
        let clearedArgs: [String] = [
            "-bainluck_pins.guest.Events", "<5b5d>",
            "-bainluck_pins.guest.Futures", "<5b5d>",
            "-bainluck_followed_subjects", "<5b5d>",
        ]

        var rows: [WalkRow] = []

        for state in ReaderState.allCases {
            let stateArgs = (state == .signedOut) ? clearedArgs : seededArgs
            for screen in ScreenKind.allCases {
                let row = walkOneScreen(
                    screen: screen,
                    state: state,
                    stateArgs: stateArgs,
                    eventID: eventID
                )
                rows.append(row)
            }
        }

        XCTAssertEqual(
            rows.count,
            ScreenKind.allCases.count * ReaderState.allCases.count,
            "Walk must measure all screens across both states"
        )

        let passing = rows.filter(\.pass).count
        let table = formatMarkdownTable(rows: rows, passing: passing)
        print("\nWALK14341_TABLE_BEGIN\n\(table)\nWALK14341_TABLE_END\n")

        let outDir = URL(fileURLWithPath: "/tmp/walk_14341", isDirectory: true)
        try? FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
        try? table.write(to: outDir.appendingPathComponent("first-table.md"), atomically: true, encoding: .utf8)

        let attachment = XCTAttachment(string: table)
        attachment.name = "screens-hold-still-14341-table.md"
        attachment.lifetime = .keepAlways
        add(attachment)

        if ProcessInfo.processInfo.environment["BL_14341_ASSERT_ALL_PASS"] == "1" {
            let failures = rows.filter { !$0.pass }.map { "\($0.screen.rawValue) [\($0.state.rawValue)]: \($0.details)" }
            XCTAssertEqual(passing, rows.count, "Screens did not hold still:\n" + failures.joined(separator: "\n"))
        }
    }

    // MARK: - Single screen cold walk

    private func walkOneScreen(
        screen: ScreenKind,
        state: ReaderState,
        stateArgs: [String],
        eventID: Int
    ) -> WalkRow {
        var extra = stateArgs
        if screen == .gamePage {
            extra += ["-launch_route", "bainluck://events/\(eventID)"]
        } else if screen == .preferences {
            extra += ["-launch_route", "bainluck://preferences"]
        }

        let app = UITestLaunch.launchApp(extra: extra)
        defer { app.terminate() }

        let tabBar = app.tabBars.firstMatch
        guard tabBar.waitForExistence(timeout: UITestLaunch.launchTimeout) else {
            return WalkRow(
                screen: screen,
                state: state,
                pass: false,
                maxShiftPt: 0,
                countChanges: 0,
                firstMoveAt: "launch",
                rebuiltOnReturn: "—",
                details: "Tab bar did not mount within \(Int(UITestLaunch.launchTimeout))s"
            )
        }

        // Open target screen cold:
        // Discover is initial tab when signed out; My Stuff is initial tab with 3 follows + 2 pins.
        switch (screen, state) {
        case (.discover, .signedOut), (.myStuff, .seeded):
            break
        case (.discover, .seeded):
            _ = tapTab("Discover", tabBar: tabBar)
        case (.myStuff, .signedOut):
            _ = tapTab("My Stuff", tabBar: tabBar)
        case (.sports, _):
            _ = tapTab("Sports", tabBar: tabBar)
        case (.browse, _):
            _ = tapTab("Browse", tabBar: tabBar)
        case (.explore, _):
            if tapTab("Browse", tabBar: tabBar) {
                let card = app.buttons.matching(NSPredicate(format: "label CONTAINS[c] 'Futures Markets'")).firstMatch
                for _ in 0..<4 where !card.exists {
                    app.swipeUp()
                }
                if card.waitForExistence(timeout: 5) {
                    card.tap()
                }
            }
        case (.search, _):
            _ = tapTab("Search", tabBar: tabBar)
        case (.preferences, _):
            _ = app.navigationBars["Preferences"].waitForExistence(timeout: UITestLaunch.contentTimeout)
        case (.gamePage, _):
            let navBtn = app.navigationBars.buttons.matching(NSPredicate(format: "label == 'Pin' OR label == 'Unpin' OR label == 'Back'")).firstMatch
            _ = navBtn.waitForExistence(timeout: UITestLaunch.contentTimeout)
        }

        // Wait for the first painted element of the target screen (t = 0s).
        let deadline = Date().addingTimeInterval(UITestLaunch.contentTimeout)
        var t0 = captureVisibleSnapshot(label: "t=0s", in: app)
        while t0.items.count < 2 && Date() < deadline {
            RunLoop.current.run(until: Date().addingTimeInterval(0.2))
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
                details: "No visible cards or headings painted within timeout"
            )
        }

        // No touches at t = 1s, 3s, 10s.
        Thread.sleep(forTimeInterval: 1.0)
        let t1 = captureVisibleSnapshot(label: "t=1s", in: app)

        Thread.sleep(forTimeInterval: 2.0) // total 3.0s
        let t3 = captureVisibleSnapshot(label: "t=3s", in: app)

        Thread.sleep(forTimeInterval: 7.0) // total 10.0s
        let t10 = captureVisibleSnapshot(label: "t=10s", in: app)

        // Background -> foreground refresh, reported separately under "Rebuilt on return".
        XCUIDevice.shared.press(.home)
        Thread.sleep(forTimeInterval: 2.0)
        app.activate()
        _ = app.wait(for: .runningForeground, timeout: 10)
        Thread.sleep(forTimeInterval: 1.5)
        let tBg = captureVisibleSnapshot(label: "bg", in: app)

        return evaluate(baseline: t0, samples: [t1, t3, t10], backgroundSample: tBg, screen: screen, state: state)
    }

    @discardableResult
    private func tapTab(_ title: String, tabBar: XCUIElement) -> Bool {
        let btn = tabBar.buttons[title].firstMatch
        guard btn.waitForExistence(timeout: 10) else { return false }
        if !btn.isSelected {
            btn.tap()
        }
        return true
    }

    // MARK: - Atomic Snapshot & Diffing

    private func captureVisibleSnapshot(label: String, in app: XCUIApplication) -> ScreenSnapshot {
        guard let root = try? app.snapshot() else {
            return ScreenSnapshot(label: label, items: [], headingCounts: [])
        }
        let winFrame = root.children.first(where: { $0.elementType == .window })?.frame ?? root.frame
        let safeWin = winFrame.isEmpty ? CGRect(x: 0, y: 0, width: 390, height: 844) : winFrame
        // Exclude top status bar / bottom tab bar chrome so status clock doesn't count.
        let viewport = CGRect(
            x: 0,
            y: safeWin.minY + 54,
            width: safeWin.width,
            height: max(100, safeWin.height - 54 - 84)
        )

        var flat: [XCUIElementSnapshot] = []
        collectSnapshots(from: root, into: &flat, limit: 450)

        var items: [SampleItem] = []
        var counts: [(label: String, count: Int)] = []
        var seenKeys: [String: Int] = [:]

        for el in flat {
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

            let isHeading = el.elementType == .staticText && looksLikeHeading(rawText, identifier: ident)
            items.append(SampleItem(key: key, text: rawText, rect: rect, isHeadingCandidate: isHeading))

            if let countInfo = extractHeadingCount(rawText, identifier: ident) {
                counts.append(countInfo)
            }
        }

        return ScreenSnapshot(label: label, items: items, headingCounts: counts)
    }

    private func collectSnapshots(from node: XCUIElementSnapshot, into out: inout [XCUIElementSnapshot], limit: Int) {
        if out.count >= limit { return }
        out.append(node)
        for child in node.children {
            if out.count >= limit { return }
            collectSnapshots(from: child, into: &out, limit: limit)
        }
    }

    private func evaluate(
        baseline: ScreenSnapshot,
        samples: [ScreenSnapshot],
        backgroundSample: ScreenSnapshot,
        screen: ScreenKind,
        state: ReaderState
    ) -> WalkRow {
        let steadyResult = compareSnapshots(baseline: baseline, samples: samples)
        let bgResult = compareSnapshots(baseline: baseline, samples: [backgroundSample])

        let pass = !steadyResult.hasDrift
        let detailText = steadyResult.notes.isEmpty
            ? "Held still 0–10s (\(baseline.items.count) items)"
            : steadyResult.notes.joined(separator: "; ")

        let rebuiltText: String
        if bgResult.hasDrift {
            let firstNote = bgResult.notes.first?.replacingOccurrences(of: "bg: ", with: "") ?? "layout changed"
            rebuiltText = "Yes (\(firstNote))"
        } else {
            rebuiltText = "No"
        }

        return WalkRow(
            screen: screen,
            state: state,
            pass: pass,
            maxShiftPt: steadyResult.maxShiftPt,
            countChanges: steadyResult.countChanges,
            firstMoveAt: steadyResult.firstMoveAt,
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
                    let dx = abs(item.rect.minX - prev.rect.minX)
                    let dy = abs(item.rect.minY - prev.rect.minY)
                    let dh = abs(item.rect.height - prev.rect.height)
                    let shift = max(dx, max(dy, dh))
                    if shift > maxShift {
                        maxShift = shift
                    }
                    if shift > tolerance, notes.count < 2 {
                        if firstMoveAt == "—" { firstMoveAt = sample.label }
                        let short = String(item.text.prefix(28))
                        notes.append("\(sample.label): \"\(short)\" Δy=\(String(format: "%.1f", item.rect.minY - prev.rect.minY))pt hΔ=\(String(format: "%.1f", item.rect.height - prev.rect.height))pt")
                    }
                }
            }

            var sampleMap: [String: Int] = [:]
            for c in sample.headingCounts {
                sampleMap[c.label] = c.count
            }
            for (hLabel, prevCount) in baseCounts {
                if let nowCount = sampleMap[hLabel], nowCount != prevCount {
                    countChanges += 1
                    if firstMoveAt == "—" { firstMoveAt = sample.label }
                    if notes.count < 3 {
                        notes.append("\(sample.label): \(hLabel) \(prevCount)→\(nowCount)")
                    }
                }
            }

            if let earliestBaseY = baseline.items.map(\.rect.minY).min() {
                let insertedAbove = sample.items.first { item in
                    baseByKey[item.key] == nil
                        && item.isHeadingCandidate
                        && item.rect.minY <= earliestBaseY + 2
                }
                if let inserted = insertedAbove, notes.count < 3 {
                    if firstMoveAt == "—" { firstMoveAt = sample.label }
                    notes.append("\(sample.label): section \"\(inserted.text.prefix(28))\" inserted above")
                }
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
        return trimmed.range(of: #"^\d+\s*[-–]\s*\d+$"#, options: .regularExpression) != nil
    }

    private func looksLikeHeading(_ text: String, identifier: String) -> Bool {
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
            "Score: **\(passing) / \(rows.count)** screens holding still 0–10s with no touch (`maxMove <= 1.0pt`, `countChanges == 0`). Return from background is reported separately in `Rebuilt on return` and does not fail the screen.",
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

    private func fetchLiveOrUpcomingEventIDs() async -> [Int] {
        guard let url = URL(string: "https://api.bainluck.com/api/feed?limit=6&include_futures=false"),
              let (data, _) = try? await URLSession.shared.data(from: url),
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let items = json["items"] as? [[String: Any]] else {
            return [15357221, 15357171]
        }
        let ids = items.compactMap { ($0["data"] as? [String: Any])?["id"] as? Int }
        return ids.isEmpty ? [15357221, 15357171] : ids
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
