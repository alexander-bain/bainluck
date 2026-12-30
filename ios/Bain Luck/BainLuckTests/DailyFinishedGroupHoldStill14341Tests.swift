import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// `#14341` ("Screens hold still"): Finished Daily result screen holds still when
/// delayed group & public boards resolve (winner, non-winner, 1-player solo,
/// 6-player board, 10-player board, `.accessibility5`, failed read, and delayed
/// saved-Daily score submission) while preserving `784: A` section ordering.
///
/// Covers:
/// - `finishedTotalsLine` -> `pureLuckBeatSentence` -> `nextCardsHoursLine` (`784: A` order)
///   and `totalsSummaryRow.hidden()` holding the top slot on transition to multi-player (`0pt`).
/// - Hero footer note (`keptOnPhoneNote` / `boardSentReadFailedNote`) holds height so failed
///   board reads and late score posts never move `challengeHero` (`0pt`).
/// - Reserved `postResultBoardContextLine` slot holds `Your group` at fixed Y (`0pt`).
/// - `DailyGameGroupBoardCard12619` bounds `stateContent` inside a fixed-height `ScrollView`
///   (`minStateContentHeight` / `axStateContentHeight`) so 1/3/6/10-row, failed-read, and AX5
///   loads keep `dayRankSlot` and everything beneath it at fixed Y (`0pt`).
/// - `DailyGameCrownOfferCard640A` remains in its `784: A` slot between `dayRankSlot` and
///   `yourCardsPanel`.
@MainActor
final class DailyFinishedGroupHoldStill14341Tests: XCTestCase {

    private final class HostedWindow {
        let window: UIWindow
        let host: UIViewController

        init(window: UIWindow, host: UIViewController) {
            self.window = window
            self.host = host
        }

        func layout(loops: Int = 5) async {
            for _ in 0..<loops {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                await Task.yield()
                try? await Task.sleep(for: .milliseconds(25))
            }
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
        }

        func tearDown() {
            window.isHidden = true
            window.rootViewController = nil
        }
    }

    private nonisolated final class Gate: @unchecked Sendable {
        private let lock = NSLock()
        private var continuations: [CheckedContinuation<Void, Never>] = []
        private var opened = false

        func wait() async {
            if lock.withLock({ opened }) { return }
            await withCheckedContinuation { cont in
                let now = lock.withLock { () -> Bool in
                    if opened { return true }
                    continuations.append(cont)
                    return false
                }
                if now { cont.resume() }
            }
        }

        func open() {
            let pending = lock.withLock { () -> [CheckedContinuation<Void, Never>] in
                opened = true
                let list = continuations
                continuations.removeAll()
                return list
            }
            for cont in pending { cont.resume() }
        }
    }

    override class func setUp() {
        super.setUp()
        setAutomation(true)
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }

    override class func tearDown() {
        setAutomation(false)
        super.tearDown()
    }

    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }

    override func setUp() async throws {
        try await super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }

    private func mount<V: View>(_ view: V, width: CGFloat = 390, height: CGFloat = 2400, size: DynamicTypeSize = .large) -> HostedWindow {
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        let host = hostForMeasurement(
            view
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact)
                .frame(width: width, height: height),
            at: size
        )
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        host.view.frame = bounds
        window.rootViewController = host
        window.makeKeyAndVisible()
        return HostedWindow(window: window, host: host)
    }

    private func walkAccessibilityTree(in root: UIView, visit: (NSObject) -> Bool) {
        var visited = Set<ObjectIdentifier>()
        func walk(_ obj: NSObject) {
            let oid = ObjectIdentifier(obj)
            guard visited.insert(oid).inserted else { return }
            if !visit(obj) { return }
            if let els = obj.accessibilityElements as? [NSObject] {
                for el in els { walk(el) }
            }
            let count = obj.accessibilityElementCount()
            if count != NSNotFound, count > 0 {
                for i in 0..<min(count, 250) {
                    if let el = obj.accessibilityElement(at: i) as? NSObject { walk(el) }
                }
            }
            if let v = obj as? UIView {
                for sub in v.subviews { walk(sub) }
            }
        }
        walk(root)
    }

    private func rectsById(in root: UIView) -> [String: CGRect] {
        var result: [String: CGRect] = [:]
        walkAccessibilityTree(in: root) { obj in
            let ident: String = (obj as? UIAccessibilityIdentification)?.accessibilityIdentifier
                ?? {
                    let sel = NSSelectorFromString("accessibilityIdentifier")
                    guard obj.responds(to: sel) else { return nil }
                    return obj.perform(sel)?.takeUnretainedValue() as? String
                }() ?? ""
            let cleanId = ident.trimmingCharacters(in: .whitespacesAndNewlines)
            if !cleanId.isEmpty {
                let frame = (obj as? UIView).map { $0.convert($0.bounds, to: nil) } ?? obj.accessibilityFrame
                if frame.width > 1, frame.height > 1, result[cleanId] == nil {
                    result[cleanId] = frame
                }
            }
            return true
        }
        return result
    }

    private func rectForLabel(_ targetLabel: String, in root: UIView) -> CGRect? {
        var found: CGRect?
        walkAccessibilityTree(in: root) { obj in
            guard found == nil else { return false }
            let lbl = (obj.accessibilityLabel ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if lbl == targetLabel {
                let frame = (obj as? UIView).map { $0.convert($0.bounds, to: nil) } ?? obj.accessibilityFrame
                if frame.width > 1, frame.height > 1 {
                    found = frame
                    return false
                }
            }
            return true
        }
        return found
    }

    private func makeDefaults() -> UserDefaults {
        let suite = "bainluck.dailyFinished14341.\(UUID().uuidString)"
        let d = UserDefaults(suiteName: suite)!
        d.removePersistentDomain(forName: suite)
        addTeardownBlock { d.removePersistentDomain(forName: suite) }
        return d
    }

    private func makeEdition() throws -> DailyGameEdition12619 {
        let day = DailyGameBadge625A.pacificDayString()
        let json = """
        {
          "day": "\(day)",
          "today_day": "\(day)",
          "is_today": true,
          "edition_code": "K9",
          "frozen_at": "\(day)T14:00:00Z",
          "pack": {
            "id": "\(day)",
            "code": "K9",
            "asOf": "Thu Dec 10, 6:00 AM PT",
            "perRound": 1,
            "steps": [
              {"name": "Easy", "how": "Pick higher or lower."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number."}
            ],
            "coinTaps": [0, 0, null],
            "topics": ["Sports"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"⚽","extras":["🥅"],"prompt":"Home side wins opening match","short":"Home opener","context":"Fixture line.","answer":24},
              {"id":"m1","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛳","extras":["🏆"],"prompt":"Player wins tournament","short":"Golf open","context":"Odds.","answer":15,"options":[7,15,28,42]},
              {"id":"h1","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏒","extras":["🥅"],"prompt":"Home club reaches playoffs","short":"Playoffs","context":"Standings.","answer":64}
            ]
          }
        }
        """
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(json.utf8))
    }

    private func makeEntries(count: Int, mayaPoints: Int = 190, rivalTopPoints: Int = 215) -> [DailyGameGroupBoardEntry12619] {
        var out: [DailyGameGroupBoardEntry12619] = [
            DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: mayaPoints, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30)
        ]
        let names = ["Devon", "Quinn", "Rowan", "Avery", "Blake", "Casey", "Ellis", "Frankie", "Harper"]
        for i in 0..<max(0, count - 1) {
            let pts = i == 0 ? rivalTopPoints : max(80, mayaPoints - 10 - i * 8)
            let p1 = pts / 4
            let p2 = pts / 3
            let p3 = pts - p1 - p2
            out.append(
                DailyGameGroupBoardEntry12619(
                    entryId: 102 + i,
                    nickname: names[i % names.count],
                    points: pts,
                    stepPoints: [p1, p2, p3],
                    stepLabels: ["\(p1)", "\(p2)", "\(p3)"],
                    totalTimeSeconds: 28 + i * 3
                )
            )
        }
        return out
    }

    private func verifyFinishedGroupHoldsStill(
        entries: [DailyGameGroupBoardEntry12619]?,
        shouldFailBoardRead: Bool = false,
        expectsCrownOfferBetweenRankAndCards: Bool = false,
        expectsSoloSuppressionAfterLoad: Bool = false,
        scenario: String,
        size: DynamicTypeSize = .large,
        capturePrefix: String? = nil
    ) async throws {
        let edition = try makeEdition()
        let defaults = makeDefaults()
        let store = DailyGameGroupStore12619(defaults: defaults)
        store.saveBoardName("Maya")
        store.saveKeptGroupCode("crew14341")
        store.recordSubmitted(groupCode: "crew14341", dayPT: edition.day, nickname: "Maya", entryId: 101)
        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })

        let gate = Gate()
        let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in
            await gate.wait()
            if shouldFailBoardRead {
                throw APIError.httpError(statusCode: 503, body: "unavailable")
            }
            return DailyGameGroupBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                groupCode: "crew14341",
                entries: entries ?? []
            )
        })
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
            await gate.wait()
            if shouldFailBoardRead {
                throw APIError.httpError(statusCode: 503, body: "unavailable")
            }
            return DailyGamePublicBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                steps: [
                    DailyGamePublicBoardStep12619(name: "Easy"),
                    DailyGamePublicBoardStep12619(name: "Medium"),
                    DailyGamePublicBoardStep12619(name: "Hard"),
                ],
                totalCount: max(entries?.count ?? 0, 1),
                page: 1,
                pageSize: 20,
                totalPages: 1,
                entries: [],
                me: DailyGamePublicBoardEntry12619(entryId: 101, rank: 1, nickname: "Maya", points: 190),
                pureLuck: DailyGamePublicBoardPureLuck12619(rank: 2, points: 120, stepPoints: [30, 30, 60], stepLabels: ["30", "30", "60"])
            )
        })

        let gameVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        gameVM.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)

        let crownSwitch = DailyGameWinnerCrownSwitch640A(
            defaults: defaults,
            supportsAlternateIcons: { expectsCrownOfferBetweenRankAndCards },
            isArtworkInstalled: { expectsCrownOfferBetweenRankAndCards },
            currentIconName: { nil },
            setIconName: { _ in }
        )

        let hosted = mount(
            NavigationStack {
                DailyGameView12619(
                    vm: gameVM,
                    isSignedIn: false,
                    playerName: "Maya",
                    groupCode: "crew14341",
                    groupBoardVM: groupVM,
                    groupStore: store,
                    crownSwitch: crownSwitch,
                    publicBoardVM: pubVM
                )
            },
            width: 390,
            height: size.isAccessibilitySize ? 4200 : 2600,
            size: size
        )
        defer { hosted.tearDown() }

        await hosted.layout()

        var trackedIds = [
            "dailyGame12619.pureLuckBeatSentence",
            "dailyGame12619.nextCardsHoursLine",
            "dailyGame12619.challengeHero",
            "dailyGame12619.groupBoard",
            "dailyGame12619.dayRankSlot",
            "dailyGame12619.yourCardsPanel",
            "dailyGame15642.statsSlot.signInAsk",
            "dailyGame15642.comeBackAskCard",
            "dailyGame15642.whatBainLuckIsCard",
            "dailyGame12619.moreDetails",
        ]
        let thumbBefore = expectsCrownOfferBetweenRankAndCards
            ? try XCTUnwrap(rectForLabel("Thumbs up Home opener", in: hosted.host.view), "[\(scenario)] Missing first card thumb-up button before load")
            : nil

        let beforeMap = rectsById(in: hosted.host.view)
        // Assert 784: A initial top hero order (`finishedTotalsLine` -> `pureLuckBeatSentence` -> `nextCardsHoursLine`).
        let totalsBefore = try XCTUnwrap(beforeMap["dailyGame12619.finishedTotalsLine"], "[\(scenario)] Missing finishedTotalsLine before load")
        let beatBefore = try XCTUnwrap(beforeMap["dailyGame12619.pureLuckBeatSentence"], "[\(scenario)] Missing pureLuckBeatSentence before load")
        let hoursBefore = try XCTUnwrap(beforeMap["dailyGame12619.nextCardsHoursLine"], "[\(scenario)] Missing nextCardsHoursLine before load")
        XCTAssertLessThan(totalsBefore.minY, beatBefore.minY, "[\(scenario)] 784: A totals line must come before Pure Luck beat sentence")
        XCTAssertLessThan(beatBefore.minY, hoursBefore.minY, "[\(scenario)] 784: A Pure Luck beat sentence must come before next-cards line")

        var beforeRects: [String: CGRect] = [:]
        for id in trackedIds {
            beforeRects[id] = try XCTUnwrap(
                beforeMap[id],
                "[\(scenario)] Missing \(id) before board load (keys: \(beforeMap.keys.sorted()))"
            )
        }

        gate.open()
        try? await Task.sleep(for: .milliseconds(250))
        await hosted.layout()

        let afterMap = rectsById(in: hosted.host.view)
        if expectsSoloSuppressionAfterLoad {
            XCTAssertNil(
                afterMap["dailyGame12619.groupBoard"],
                "[\(scenario)] Lonely 1-person group board must be suppressed once loaded"
            )
            XCTAssertNotNil(
                afterMap["dailyGame.publicBoardCard"],
                "[\(scenario)] Everyone today card must auto-expand in Section 3 for 1-person group"
            )
            return
        }
        for id in trackedIds {
            let afterRect = try XCTUnwrap(
                afterMap[id],
                "[\(scenario)] Missing \(id) after board load"
            )
            let before = try XCTUnwrap(beforeRects[id])
            // `dayRankSlot` centers an 18pt static Text vertically inside its fixed 44pt slot.
            if id == "dailyGame12619.dayRankSlot" {
                XCTAssertEqual(
                    afterRect.midY,
                    before.midY,
                    accuracy: 1.0,
                    "[\(scenario)] \(id) center shifted from \(before.midY) to \(afterRect.midY) when group board finished loading"
                )
            } else {
                XCTAssertEqual(
                    afterRect.minY,
                    before.minY,
                    accuracy: 1.0,
                    "[\(scenario)] \(id) shifted from \(before.minY) to \(afterRect.minY) when group board finished loading"
                )
            }
        }

        if let thumbBefore {
            let thumbAfter = try XCTUnwrap(
                rectForLabel("Thumbs up Home opener", in: hosted.host.view),
                "[\(scenario)] Missing first card thumb-up button after board load"
            )
            XCTAssertEqual(
                thumbAfter.minY,
                thumbBefore.minY,
                accuracy: 1.0,
                "[\(scenario)] first card rating thumb shifted from \(thumbBefore.minY) to \(thumbAfter.minY) when crown arrived"
            )
        }

        if expectsCrownOfferBetweenRankAndCards {
            let rankAfter = try XCTUnwrap(afterMap["dailyGame12619.dayRankSlot"])
            let crownAfter = try XCTUnwrap(afterMap["dailyGame.crownOfferCard"], "[\(scenario)] Expected DailyGameCrownOfferCard640A")
            XCTAssertLessThan(rankAfter.maxY, crownAfter.minY, "[\(scenario)] Crown card must sit below dayRankSlot")
        }

        if shouldFailBoardRead {
            XCTAssertNotNil(
                afterMap["dailyGame12619.boardSentReadFailedNote"],
                "[\(scenario)] Expected boardSentReadFailedNote on failed group board read"
            )
        }

        if let capturePrefix, ProcessInfo.processInfo.environment["CAPTURE_15959_RENDERS"] == "1" {
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            fmt.opaque = true
            let renderH: CGFloat = 1400
            let img = UIGraphicsImageRenderer(size: CGSize(width: 390, height: renderH), format: fmt).image { _ in
                _ = hosted.host.view.drawHierarchy(in: CGRect(x: 0, y: 0, width: 390, height: renderH), afterScreenUpdates: true)
            }
            let dir = URL(fileURLWithPath: "/tmp/renders-15959", isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try XCTUnwrap(img.pngData()).write(to: dir.appendingPathComponent("\(capturePrefix).png"))
        }
    }

    func testFinishedGroupBoardWinnerNonWinnerAndSoloHoldStillAcrossLoad() async throws {
        try await verifyFinishedGroupHoldsStill(
            entries: makeEntries(count: 3, mayaPoints: 190, rivalTopPoints: 165),
            expectsCrownOfferBetweenRankAndCards: true,
            scenario: "3-player winner"
        )

        try await verifyFinishedGroupHoldsStill(
            entries: makeEntries(count: 3, mayaPoints: 190, rivalTopPoints: 215),
            scenario: "3-player non-winner",
            capturePrefix: "pr15959-after-390"
        )

        try await verifyFinishedGroupHoldsStill(
            entries: makeEntries(count: 1, mayaPoints: 190),
            expectsSoloSuppressionAfterLoad: true,
            scenario: "1-player solo in group"
        )

        try await verifyFinishedGroupHoldsStill(
            entries: makeEntries(count: 6, mayaPoints: 190, rivalTopPoints: 215),
            scenario: "6-player board",
            capturePrefix: "pr15959-after-board6-390"
        )

        try await verifyFinishedGroupHoldsStill(
            entries: makeEntries(count: 10, mayaPoints: 190, rivalTopPoints: 215),
            scenario: "10-player board"
        )

        try await verifyFinishedGroupHoldsStill(
            entries: makeEntries(count: 3, mayaPoints: 190, rivalTopPoints: 215),
            scenario: "3-player AX5",
            size: .accessibility5
        )

        try await verifyFinishedGroupHoldsStill(
            entries: nil,
            shouldFailBoardRead: true,
            scenario: "failed board read"
        )
    }

    func testSavedSoloFinishWithDelayedScoreSubmissionHoldsStillAndHidesPrematureEmptyState() async throws {
        let edition = try makeEdition()
        let defaults = makeDefaults()
        let store = DailyGameGroupStore12619(defaults: defaults)
        store.saveBoardName("Maya")
        store.saveKeptGroupCode("solo14341")
        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })

        let submitGate = Gate()
        var submitted = false
        let autoSender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: { _, _ in
                await submitGate.wait()
                submitted = true
                return DailyGameGroupBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    groupCode: "solo14341",
                    entries: [
                        DailyGameGroupBoardEntry12619(entryId: 201, nickname: "Maya", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30)
                    ]
                )
            }
        )
        let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in
            DailyGameGroupBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                groupCode: "solo14341",
                entries: submitted
                    ? [DailyGameGroupBoardEntry12619(entryId: 201, nickname: "Maya", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30)]
                    : []
            )
        })
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
            DailyGamePublicBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                steps: [
                    DailyGamePublicBoardStep12619(name: "Easy"),
                    DailyGamePublicBoardStep12619(name: "Medium"),
                    DailyGamePublicBoardStep12619(name: "Hard"),
                ],
                totalCount: 1,
                page: 1,
                pageSize: 20,
                totalPages: 1,
                entries: [],
                me: DailyGamePublicBoardEntry12619(entryId: 201, rank: 1, nickname: "Maya", points: 190),
                pureLuck: DailyGamePublicBoardPureLuck12619(rank: 2, points: 120, stepPoints: [30, 30, 60], stepLabels: ["30", "30", "60"])
            )
        })

        let gameVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        gameVM.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)

        let hosted = mount(
            NavigationStack {
                DailyGameView12619(
                    vm: gameVM,
                    isSignedIn: false,
                    playerName: "Maya",
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM,
                    boardAutoSender: autoSender
                )
            },
            width: 390,
            height: 2600,
            size: .large
        )
        defer { hosted.tearDown() }

        await hosted.layout(loops: 8)

        let beforeStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hosted.host).joined(separator: " ")
        XCTAssertFalse(beforeStrings.contains(DailyGameCopy12619.boardAddMyScoreCTA), "Should not flash Add my score while initial submission is in flight")

        let trackedIds = [
            "dailyGame12619.finishedTotalsLine",
            "dailyGame12619.pureLuckBeatSentence",
            "dailyGame12619.nextCardsHoursLine",
            "dailyGame12619.challengeHero",
            "dailyGame12619.dayRankSlot",
            "dailyGame.publicBoardCard",
            "dailyGame12619.yourCardsPanel",
            "dailyGame15642.statsSlot.signInAsk",
            "dailyGame15642.comeBackAskCard",
            "dailyGame15642.whatBainLuckIsCard",
            "dailyGame12619.moreDetails",
        ]
        let beforeMap = rectsById(in: hosted.host.view)
        XCTAssertNil(beforeMap["dailyGame12619.groupBoard"], "[delayed-score] Solo 0-entry board must suppress lonely group card")
        var beforeRects: [String: CGRect] = [:]
        for id in trackedIds {
            beforeRects[id] = try XCTUnwrap(beforeMap[id], "[delayed-score] Missing \(id) before submit finishes")
        }

        submitGate.open()
        try? await Task.sleep(for: .milliseconds(300))
        await hosted.layout()

        let afterMap = rectsById(in: hosted.host.view)
        XCTAssertNil(afterMap["dailyGame12619.groupBoard"], "[delayed-score] Solo 1-entry board must suppress lonely group card")
        for id in trackedIds {
            let afterRect = try XCTUnwrap(afterMap[id], "[delayed-score] Missing \(id) after submit finishes")
            let before = try XCTUnwrap(beforeRects[id])
            if id == "dailyGame12619.dayRankSlot" {
                XCTAssertEqual(afterRect.midY, before.midY, accuracy: 1.0, "[delayed-score] \(id) shifted")
            } else {
                XCTAssertEqual(afterRect.minY, before.minY, accuracy: 1.0, "[delayed-score] \(id) shifted from \(before.minY) to \(afterRect.minY)")
            }
        }
    }

    /// Checker Walk 1 (#15959 follow-up): reopen a saved solo finish with NO stored
    /// board name and NO stored kept group code while score submission is delayed.
    func testSavedSoloFinishWithNoStoredNameOrGroupHoldsStill14341() async throws {
        let edition = try makeEdition()
        let defaults = makeDefaults()
        let store = DailyGameGroupStore12619(defaults: defaults)
        // Deliberately NO saveBoardName and NO saveKeptGroupCode (Checker Walk 1).
        XCTAssertNil(store.boardName)
        XCTAssertNil(store.keptGroupCode)
        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })

        let submitGate = Gate()
        var submitted = false
        let autoSender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: { code, submission in
                await submitGate.wait()
                submitted = true
                return DailyGameGroupBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    groupCode: code,
                    entries: [
                        DailyGameGroupBoardEntry12619(
                            entryId: 301,
                            nickname: submission.nickname ?? "Player 4821",
                            points: 190,
                            stepPoints: [40, 60, 90],
                            stepLabels: ["40", "60", "90"],
                            totalTimeSeconds: 30
                        )
                    ],
                    entryId: 301,
                    entryKey: "k-301"
                )
            },
            playerNumberGenerator: { 4821 }
        )
        let groupVM = DailyGameGroupBoardViewModel12619(loader: { groupCode, _ in
            DailyGameGroupBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                groupCode: groupCode,
                entries: submitted
                    ? [DailyGameGroupBoardEntry12619(entryId: 301, nickname: "Player 4821", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30)]
                    : []
            )
        })
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
            DailyGamePublicBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                steps: [
                    DailyGamePublicBoardStep12619(name: "Easy"),
                    DailyGamePublicBoardStep12619(name: "Medium"),
                    DailyGamePublicBoardStep12619(name: "Hard"),
                ],
                totalCount: 1,
                page: 1,
                pageSize: 20,
                totalPages: 1,
                entries: [],
                me: DailyGamePublicBoardEntry12619(entryId: 301, rank: 1, nickname: "Player 4821", points: 190),
                pureLuck: DailyGamePublicBoardPureLuck12619(rank: 2, points: 120, stepPoints: [30, 30, 60], stepLabels: ["30", "30", "60"])
            )
        })

        let gameVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        gameVM.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)

        let hosted = mount(
            NavigationStack {
                DailyGameView12619(
                    vm: gameVM,
                    isSignedIn: false,
                    playerName: nil,
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM,
                    boardAutoSender: autoSender
                )
            },
            width: 390,
            height: 2600,
            size: .large
        )
        defer { hosted.tearDown() }

        await hosted.layout(loops: 8)

        let beforeStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hosted.host).joined(separator: " ")
        XCTAssertFalse(beforeStrings.contains(DailyGameCopy12619.boardAddMyScoreCTA), "Must not flash Add my score while posting")

        let trackedIds = [
            "dailyGame12619.finishedTotalsLine",
            "dailyGame12619.pureLuckBeatSentence",
            "dailyGame12619.nextCardsHoursLine",
            "dailyGame12619.challengeHero",
            "dailyGame12619.dayRankSlot",
            "dailyGame.publicBoardCard",
            "dailyGame12619.yourCardsPanel",
            "dailyGame15642.statsSlot.signInAsk",
            "dailyGame15642.comeBackAskCard",
            "dailyGame15642.whatBainLuckIsCard",
            "dailyGame12619.moreDetails",
        ]
        let beforeMap = rectsById(in: hosted.host.view)
        XCTAssertNil(beforeMap["dailyGame12619.groupBoard"], "[no-name-no-group] Solo 0-entry board must suppress lonely group card")
        var beforeRects: [String: CGRect] = [:]
        for id in trackedIds {
            beforeRects[id] = try XCTUnwrap(beforeMap[id], "[no-name-no-group] Missing \(id) before submit completes")
        }
        let thumbBefore = try XCTUnwrap(rectForLabel("Thumbs up Home opener", in: hosted.host.view), "[no-name-no-group] Missing first thumb before submit")

        submitGate.open()
        try? await Task.sleep(for: .milliseconds(300))
        await hosted.layout()

        let afterMap = rectsById(in: hosted.host.view)
        XCTAssertNil(afterMap["dailyGame12619.groupBoard"], "[no-name-no-group] Solo 1-entry board must suppress lonely group card")
        for id in trackedIds {
            let afterRect = try XCTUnwrap(afterMap[id], "[no-name-no-group] Missing \(id) after submit completes")
            let before = try XCTUnwrap(beforeRects[id])
            if id == "dailyGame12619.dayRankSlot" {
                XCTAssertEqual(afterRect.midY, before.midY, accuracy: 1.0, "[no-name-no-group] \(id) center shifted from \(before.midY) to \(afterRect.midY)")
            } else {
                XCTAssertEqual(afterRect.minY, before.minY, accuracy: 1.0, "[no-name-no-group] \(id) shifted from \(before.minY) to \(afterRect.minY)")
            }
        }
        let thumbAfter = try XCTUnwrap(rectForLabel("Thumbs up Home opener", in: hosted.host.view), "[no-name-no-group] Missing first thumb after submit")
        XCTAssertEqual(thumbAfter.minY, thumbBefore.minY, accuracy: 1.0, "[no-name-no-group] thumb shifted from \(thumbBefore.minY) to \(thumbAfter.minY)")
    }

    func testDelayedNonWinnerAndSoloWithCrownHardwareHoldStillWithoutEmptyGap14341() async throws {
        func settledYourCardsMinY(
            entries: [DailyGameGroupBoardEntry12619],
            crownHardwareCapable: Bool,
            expectsSoloSuppressionAfterLoad: Bool = false,
            scenario: String
        ) async throws -> CGFloat {
            let edition = try makeEdition()
            let defaults = makeDefaults()
            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Maya")
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let gate = Gate()
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in
                await gate.wait()
                return DailyGameGroupBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    groupCode: "crew14341",
                    entries: entries
                )
            })
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                await gate.wait()
                return DailyGamePublicBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    steps: [
                        DailyGamePublicBoardStep12619(name: "Easy"),
                        DailyGamePublicBoardStep12619(name: "Medium"),
                        DailyGamePublicBoardStep12619(name: "Hard"),
                    ],
                    totalCount: max(entries.count, 1),
                    page: 1,
                    pageSize: 20,
                    totalPages: 1,
                    entries: [],
                    me: DailyGamePublicBoardEntry12619(entryId: 101, rank: 2, nickname: "Maya", points: 190),
                    pureLuck: DailyGamePublicBoardPureLuck12619(rank: 3, points: 120, stepPoints: [30, 30, 60], stepLabels: ["30", "30", "60"])
                )
            })
            let gameVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            gameVM.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)
            let crownSwitch = DailyGameWinnerCrownSwitch640A(
                defaults: defaults,
                supportsAlternateIcons: { crownHardwareCapable },
                isArtworkInstalled: { crownHardwareCapable },
                currentIconName: { nil },
                setIconName: { _ in }
            )
            let hosted = mount(
                NavigationStack {
                    DailyGameView12619(
                        vm: gameVM,
                        isSignedIn: false,
                        playerName: "Maya",
                        groupCode: "crew14341",
                        groupBoardVM: groupVM,
                        groupStore: store,
                        crownSwitch: crownSwitch,
                        publicBoardVM: pubVM
                    )
                },
                width: 390,
                height: 2600
            )
            defer { hosted.tearDown() }
            await hosted.layout()
            let beforeMap = rectsById(in: hosted.host.view)
            let cardsBefore = try XCTUnwrap(beforeMap["dailyGame12619.yourCardsPanel"], "[\(scenario)] Missing yourCardsPanel before load")
            let thumbBefore = try XCTUnwrap(rectForLabel("Thumbs up Home opener", in: hosted.host.view), "[\(scenario)] Missing thumb before load")

            gate.open()
            try? await Task.sleep(for: .milliseconds(250))
            await hosted.layout()
            let afterMap = rectsById(in: hosted.host.view)
            let cardsAfter = try XCTUnwrap(afterMap["dailyGame12619.yourCardsPanel"], "[\(scenario)] Missing yourCardsPanel after load")
            let thumbAfter = try XCTUnwrap(rectForLabel("Thumbs up Home opener", in: hosted.host.view), "[\(scenario)] Missing thumb after load")
            XCTAssertNil(afterMap["dailyGame.crownOfferCard"], "[\(scenario)] Non-winner/solo must not render crown offer")
            if expectsSoloSuppressionAfterLoad {
                XCTAssertNil(afterMap["dailyGame12619.groupBoard"], "[\(scenario)] Lonely 1-person group board must be suppressed after load")
                XCTAssertNotNil(afterMap["dailyGame.publicBoardCard"], "[\(scenario)] Everyone today must auto-expand for 1-person group")
            } else {
                XCTAssertEqual(cardsAfter.minY, cardsBefore.minY, accuracy: 1.0, "[\(scenario)] yourCardsPanel shifted from \(cardsBefore.minY) to \(cardsAfter.minY)")
                XCTAssertEqual(thumbAfter.minY, thumbBefore.minY, accuracy: 1.0, "[\(scenario)] thumb shifted from \(thumbBefore.minY) to \(thumbAfter.minY)")
            }
            return cardsAfter.minY
        }

        let twoPlayerBaseline = try await settledYourCardsMinY(
            entries: makeEntries(count: 2, mayaPoints: 190, rivalTopPoints: 215),
            crownHardwareCapable: false,
            scenario: "2-player non-winner baseline"
        )
        let twoPlayerWithCrownHardware = try await settledYourCardsMinY(
            entries: makeEntries(count: 2, mayaPoints: 190, rivalTopPoints: 215),
            crownHardwareCapable: true,
            scenario: "2-player non-winner with crown hardware"
        )
        XCTAssertEqual(
            twoPlayerWithCrownHardware,
            twoPlayerBaseline,
            accuracy: 1.0,
            "2-player non-winner must settle with no blank crown placeholder gap"
        )

        let soloBaseline = try await settledYourCardsMinY(
            entries: makeEntries(count: 1, mayaPoints: 190),
            crownHardwareCapable: false,
            expectsSoloSuppressionAfterLoad: true,
            scenario: "1-player solo baseline"
        )
        let soloWithCrownHardware = try await settledYourCardsMinY(
            entries: makeEntries(count: 1, mayaPoints: 190),
            crownHardwareCapable: true,
            expectsSoloSuppressionAfterLoad: true,
            scenario: "1-player solo with crown hardware"
        )
        XCTAssertEqual(
            soloWithCrownHardware,
            soloBaseline,
            accuracy: 1.0,
            "Solo player must settle with no blank crown placeholder gap"
        )
    }

    func testFailedAutoScoreSubmitHoldsRatingButtonsAndCardsStill14341() async throws {
        let cases: [(size: DynamicTypeSize, savedName: String?)] = [
            (.large, nil),
            (.accessibility3, nil),
            (.large, "Maya"),
            (.accessibility3, "Maya"),
        ]
        for testCase in cases {
            let size = testCase.size
            let nameLabel = testCase.savedName == nil ? "unnamed" : "saved-name"
            let scenario = "failed-auto-submit \(nameLabel) \(size == .accessibility3 ? "AX3" : "390")"
            let edition = try makeEdition()
            let defaults = makeDefaults()
            let store = DailyGameGroupStore12619(defaults: defaults)
            if let savedName = testCase.savedName {
                store.saveBoardName(savedName)
            }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })

            let submitGate = Gate()
            var attempt = 0
            let autoSender = DailyGameBoardAutoSenderCall211(
                store: store,
                tracker: tracker,
                submitter: { code, submission in
                    attempt += 1
                    if attempt == 1 {
                        await submitGate.wait()
                        throw APIError.httpError(
                            statusCode: 503,
                            body: "Could not save your score automatically right now because the board service timed out."
                        )
                    }
                    return DailyGameGroupBoardResponse12619(
                        day: edition.day,
                        editionCode: edition.editionCode,
                        groupCode: code,
                        entries: [
                            DailyGameGroupBoardEntry12619(
                                entryId: 401,
                                nickname: submission.nickname ?? "Player 4821",
                                points: 190,
                                stepPoints: [40, 60, 90],
                                stepLabels: ["40", "60", "90"],
                                totalTimeSeconds: 30
                            )
                        ]
                    )
                },
                playerNumberGenerator: { 4821 }
            )
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { groupCode, _ in
                DailyGameGroupBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    groupCode: groupCode,
                    entries: []
                )
            })
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                DailyGamePublicBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    steps: [
                        DailyGamePublicBoardStep12619(name: "Easy"),
                        DailyGamePublicBoardStep12619(name: "Medium"),
                        DailyGamePublicBoardStep12619(name: "Hard"),
                    ],
                    totalCount: 1,
                    page: 1,
                    pageSize: 20,
                    totalPages: 1,
                    entries: [],
                    me: DailyGamePublicBoardEntry12619(entryId: 401, rank: 1, nickname: "Player 4821", points: 190),
                    pureLuck: DailyGamePublicBoardPureLuck12619(rank: 2, points: 120, stepPoints: [30, 30, 60], stepLabels: ["30", "30", "60"])
                )
            })

            let gameVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            gameVM.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)

            let hosted = mount(
                NavigationStack {
                    DailyGameView12619(
                        vm: gameVM,
                        isSignedIn: false,
                        playerName: nil,
                        groupBoardVM: groupVM,
                        groupStore: store,
                        publicBoardVM: pubVM,
                        boardAutoSender: autoSender
                    )
                },
                width: 390,
                height: size.isAccessibilitySize ? 4200 : 2600,
                size: size
            )
            defer { hosted.tearDown() }

            await hosted.layout(loops: 8)

            let trackedIds = [
                "dailyGame12619.finishedTotalsLine",
                "dailyGame12619.pureLuckBeatSentence",
                "dailyGame12619.nextCardsHoursLine",
                "dailyGame12619.challengeHero",
                "dailyGame12619.dayRankSlot",
                "dailyGame.publicBoardCard",
                "dailyGame12619.yourCardsPanel",
                "dailyGame15642.statsSlot.signInAsk",
                "dailyGame15642.comeBackAskCard",
                "dailyGame15642.whatBainLuckIsCard",
                "dailyGame12619.moreDetails",
            ]
            let beforeMap = rectsById(in: hosted.host.view)
            XCTAssertNil(beforeMap["dailyGame12619.groupBoard"], "[\(scenario)] Solo 0-entry board must suppress lonely group card")
            var beforeRects: [String: CGRect] = [:]
            for id in trackedIds {
                beforeRects[id] = try XCTUnwrap(beforeMap[id], "[\(scenario)] Missing \(id) before failed submit")
            }
            let thumbBefore = try XCTUnwrap(
                rectForLabel("Thumbs up Home opener", in: hosted.host.view),
                "[\(scenario)] Missing first thumb before failed submit"
            )

            submitGate.open()
            try? await Task.sleep(for: .milliseconds(300))
            await hosted.layout()

            let afterMap = rectsById(in: hosted.host.view)
            XCTAssertNil(afterMap["dailyGame12619.groupBoard"], "[\(scenario)] Solo 0-entry board must suppress lonely group card")
            for id in trackedIds {
                let afterRect = try XCTUnwrap(afterMap[id], "[\(scenario)] Missing \(id) after failed submit")
                let before = try XCTUnwrap(beforeRects[id])
                if id == "dailyGame12619.dayRankSlot" {
                    XCTAssertEqual(afterRect.midY, before.midY, accuracy: 1.0, "[\(scenario)] \(id) center shifted from \(before.midY) to \(afterRect.midY) on failed submit")
                } else {
                    XCTAssertEqual(afterRect.minY, before.minY, accuracy: 1.0, "[\(scenario)] \(id) shifted from \(before.minY) to \(afterRect.minY) on failed submit")
                }
            }
            let thumbAfter = try XCTUnwrap(
                rectForLabel("Thumbs up Home opener", in: hosted.host.view),
                "[\(scenario)] Missing first thumb after failed submit"
            )
            XCTAssertEqual(
                thumbAfter.minY,
                thumbBefore.minY,
                accuracy: 1.0,
                "[\(scenario)] First rating button shifted from \(thumbBefore.minY) to \(thumbAfter.minY) on failed submit"
            )

            let renderedStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hosted.host).joined(separator: " ")
            XCTAssertTrue(renderedStrings.contains("Retry posting my score"), "[\(scenario)] Retry posting my score must remain available")
            let retryRect = try XCTUnwrap(
                rectForLabel("Retry posting my score", in: hosted.host.view),
                "[\(scenario)] Retry posting my score frame must be present and fit 390 pt width"
            )
            XCTAssertLessThanOrEqual(retryRect.maxX, 390.0, "[\(scenario)] Retry posting my score must fit within 390 pt width")
        }
    }
}
