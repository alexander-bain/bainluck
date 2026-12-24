import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit

/// Call 406 item 3: Hold-still sweep on iPhone with the new Pure Luck faces across:
/// - Daily: intro, play, reveal, result, group board
/// - Showdown: guess row, standings, result
/// - Phone widths: 320 (smallest) and 440 (largest)
/// - Text sizes: .large, .accessibility3, .accessibility4, .accessibility5
@MainActor
final class PureLuckFacesHoldStillSweepCall406Tests: XCTestCase {

    private struct SweepCase {
        let width: CGFloat
        let size: DynamicTypeSize
        let widthLabel: String
        let sizeLabel: String
    }

    private struct SweepRow {
        let screen: String
        let caseLabel: String
        let maxShiftPt: CGFloat
        let detail: String
        var passed: Bool { maxShiftPt <= 1.0 }
    }

    private struct SweepHost {
        let window: UIWindow
        let host: UIViewController

        func layout(loops: Int = 6) async {
            for _ in 0..<loops {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try? await Task.sleep(for: .milliseconds(25))
            }
        }

        func tearDown() {
            host.willMove(toParent: nil)
            window.rootViewController = nil
            window.isHidden = true
        }
    }

    private actor Gate {
        private var opened = false
        private var waiting: [CheckedContinuation<Void, Never>] = []

        func wait() async {
            if opened { return }
            await withCheckedContinuation { cont in
                waiting.append(cont)
            }
        }

        func open() {
            opened = true
            let list = waiting
            waiting.removeAll()
            for cont in list { cont.resume() }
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

    private func makeDefaults() -> UserDefaults {
        let suite = "bainluck.call406.facesSweep.\(UUID().uuidString)"
        let d = UserDefaults(suiteName: suite)!
        d.removePersistentDomain(forName: suite)
        addTeardownBlock { d.removePersistentDomain(forName: suite) }
        return d
    }

    private func mount<V: View>(
        _ view: V,
        width: CGFloat,
        height: CGFloat,
        size: DynamicTypeSize
    ) -> SweepHost {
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
        return SweepHost(window: window, host: host)
    }

    private func captureRects(in root: UIView) -> (byId: [String: CGRect], byLabel: [(label: String, frame: CGRect)]) {
        var byId: [String: CGRect] = [:]
        var byLabel: [(String, CGRect)] = []
        var visited = Set<ObjectIdentifier>()

        func walk(_ obj: NSObject) {
            let oid = ObjectIdentifier(obj)
            guard visited.insert(oid).inserted else { return }

            let ident = ((obj as? UIAccessibilityIdentification)?.accessibilityIdentifier
                ?? {
                    let sel = NSSelectorFromString("accessibilityIdentifier")
                    guard obj.responds(to: sel) else { return nil }
                    return obj.perform(sel)?.takeUnretainedValue() as? String
                }() ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let label = (obj.accessibilityLabel ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let frame = (obj as? UIView).map { $0.convert($0.bounds, to: nil) } ?? obj.accessibilityFrame
            if frame.width > 0.5 && frame.height > 0.5 {
                if !ident.isEmpty, byId[ident] == nil {
                    byId[ident] = frame
                }
                if !label.isEmpty {
                    byLabel.append((label, frame))
                }
            }
            if let els = obj.accessibilityElements as? [NSObject] {
                for el in els { walk(el) }
            }
            let count = obj.accessibilityElementCount()
            if count != NSNotFound, count > 0 {
                for idx in 0..<count {
                    if let child = obj.accessibilityElement(at: idx) as? NSObject {
                        walk(child)
                    }
                }
            }
            if let view = obj as? UIView {
                for sub in view.subviews { walk(sub) }
            }
        }

        walk(root)
        return (byId, byLabel)
    }

    private func findRect(
        key: String,
        in snap: (byId: [String: CGRect], byLabel: [(label: String, frame: CGRect)])
    ) -> CGRect? {
        if let direct = snap.byId[key] { return direct }
        if key.hasPrefix("label:") {
            let needle = String(key.dropFirst("label:".count))
            return snap.byLabel.first { $0.label.localizedCaseInsensitiveContains(needle) }?.frame
        }
        return nil
    }

    private func maxAnchorShift(
        before: (byId: [String: CGRect], byLabel: [(label: String, frame: CGRect)]),
        after: (byId: [String: CGRect], byLabel: [(label: String, frame: CGRect)]),
        keys: [String]
    ) -> (shift: CGFloat, note: String) {
        var worst: CGFloat = 0
        var worstNote = "ok"
        for key in keys {
            guard let b = findRect(key: key, in: before), let a = findRect(key: key, in: after) else {
                return (
                    999,
                    "missing \(key) b=\(findRect(key: key, in: before) != nil) a=\(findRect(key: key, in: after) != nil)"
                )
            }
            let dy = abs(a.minY - b.minY)
            let midY = abs(a.midY - b.midY)
            let shift = key == "dailyGame12619.dayRankSlot" ? midY : dy
            if shift > worst {
                worst = shift
                worstNote = "\(key) \(String(format: "%.2f", b.minY))->\(String(format: "%.2f", a.minY)) (d=\(String(format: "%.2f", shift)))"
            }
        }
        return (worst, worstNote)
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
              {"id":"m1","kind":"versus","flavor":"versus","ours":false,"topic":"Sports","emoji":"⛳","extras":["🏆"],"prompt":"Which club wins the match?","short":"Club match","context":"Odds.","options":[{"label":"Harbor Club","short":"Harbor","emoji":"⛳","percent":52},{"label":"Crest Club","short":"Crest","emoji":"🏆","percent":48}]},
              {"id":"h1","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏒","extras":["🥅"],"prompt":"Home club reaches playoffs","short":"Playoffs","context":"Standings.","answer":64}
            ]
          }
        }
        """
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(json.utf8))
    }

    private func makeShowdownBank() -> [RodeoCard14919] {
        (0..<ShowdownRules14919.cardsPerRound).map { idx in
            RodeoCard14919(
                id: "sd406-\(idx)",
                cardId: idx + 1,
                topic: .sports,
                prompt: "Harbor wins game \(idx + 1)?",
                sub: "League matchup.",
                answer: 50
            )
        }
    }

    func testCall406HoldStillSweepWithNewFacesAcrossPhonesAndLargestTextSizes() async throws {
        let edition = try makeEdition()
        let sdBank = makeShowdownBank()
        let cases: [SweepCase] = [
            SweepCase(width: 320, size: .large, widthLabel: "320", sizeLabel: "large"),
            SweepCase(width: 320, size: .accessibility3, widthLabel: "320", sizeLabel: "AX3"),
            SweepCase(width: 320, size: .accessibility4, widthLabel: "320", sizeLabel: "AX4"),
            SweepCase(width: 320, size: .accessibility5, widthLabel: "320", sizeLabel: "AX5"),
            SweepCase(width: 440, size: .large, widthLabel: "440", sizeLabel: "large"),
            SweepCase(width: 440, size: .accessibility3, widthLabel: "440", sizeLabel: "AX3"),
            SweepCase(width: 440, size: .accessibility4, widthLabel: "440", sizeLabel: "AX4"),
            SweepCase(width: 440, size: .accessibility5, widthLabel: "440", sizeLabel: "AX5"),
        ]

        var rows: [SweepRow] = []

        // First confirm PureLuckFaceView716A itself keeps exact square box dimensions when swapping all 6 poses at all 4 slot sizes.
        for slotSize in [CGFloat(22), CGFloat(24), CGFloat(40), CGFloat(48)] {
            for c in [cases[0], cases[3], cases[4], cases[7]] {
                var boxRects: [CGRect] = []
                for pose in PureLuckPose716A.allCases {
                    let hBox = mount(
                        HStack(alignment: .center, spacing: 10) {
                            PureLuckFaceView716A(pose: pose, size: slotSize)
                            Text("Pure Luck 100")
                                .font(.subheadline.weight(.semibold))
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading),
                        width: c.width,
                        height: 240,
                        size: c.size
                    )
                    await hBox.layout(loops: 3)
                    let snap = captureRects(in: hBox.host.view)
                    hBox.tearDown()
                    if let r = snap.byLabel.first(where: { $0.label.contains("Pure Luck 100") })?.frame {
                        boxRects.append(r)
                    }
                }
                if let first = boxRects.first, boxRects.count == PureLuckPose716A.allCases.count {
                    let maxDelta = boxRects.map { max(abs($0.minY - first.minY), abs($0.height - first.height)) }.max() ?? 0
                    XCTAssertLessThanOrEqual(maxDelta, 1.0, "Slot \(slotSize) at \(c.widthLabel) \(c.sizeLabel) shifted across poses: \(maxDelta)")
                }
            }
        }

        for c in cases {
            let h = c.size.isAccessibilitySize ? CGFloat(4200) : CGFloat(2400)
            let caseLabel = "\(c.widthLabel) \(c.sizeLabel)"

            // 1. Daily intro (Card 1 with 40x40 idle head)
            do {
                let d = makeDefaults()
                let tracker = DailyGameReturnPing12619(defaults: d, deliveryAllowed: { false })
                let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
                vm.seedForTesting(edition, startAtIndex: 0, answers: [nil, nil, nil], phase: .playingCard)
                let host = mount(
                    NavigationStack { DailyGameView12619(vm: vm, isSignedIn: false) },
                    width: c.width,
                    height: h,
                    size: c.size
                )
                defer { host.tearDown() }
                await host.layout()
                let b = captureRects(in: host.host.view)
                try? await Task.sleep(for: .milliseconds(120))
                await host.layout()
                let a = captureRects(in: host.host.view)
                let diff = maxAnchorShift(
                    before: b,
                    after: a,
                    keys: ["dailyGame12619.pureLuckIntro", "dailyGame12619.cardPrompt", "dailyGame.lockIn"]
                )
                rows.append(SweepRow(screen: "Daily · intro", caseLabel: caseLabel, maxShiftPt: diff.shift, detail: diff.note))
            }

            // 2. Daily play (Card 2 with 22x22 picking head in scoreboard)
            do {
                let d = makeDefaults()
                let tracker = DailyGameReturnPing12619(defaults: d, deliveryAllowed: { false })
                let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
                vm.seedForTesting(edition, startAtIndex: 1, answers: [0, nil, nil], phase: .playingCard)
                let host = mount(
                    NavigationStack { DailyGameView12619(vm: vm, isSignedIn: false) },
                    width: c.width,
                    height: h,
                    size: c.size
                )
                defer { host.tearDown() }
                await host.layout()
                let b = captureRects(in: host.host.view)
                try? await Task.sleep(for: .milliseconds(120))
                await host.layout()
                let a = captureRects(in: host.host.view)
                let diff = maxAnchorShift(
                    before: b,
                    after: a,
                    keys: ["label:Pure Luck", "dailyGame12619.cardPrompt", "dailyGame.lockIn"]
                )
                rows.append(SweepRow(screen: "Daily · play", caseLabel: caseLabel, maxShiftPt: diff.shift, detail: diff.note))
            }

            // 3. Daily reveal (card 2 option pills with 24x24 Pure Luck chip + 22x22 scoreboard)
            do {
                let d = makeDefaults()
                let tracker = DailyGameReturnPing12619(defaults: d, deliveryAllowed: { false })
                let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
                vm.seedForTesting(
                    edition,
                    startAtIndex: 1,
                    answers: [0, 1, nil],
                    phase: .revealedCard(
                        DailyGameViewModel12619.CardReveal(
                            cardIndex: 1,
                            guess: 1,
                            points: 10,
                            timedOut: false,
                            coinTapIndex: 0
                        )
                    )
                )
                let host = mount(
                    NavigationStack { DailyGameView12619(vm: vm, isSignedIn: false) },
                    width: c.width,
                    height: h,
                    size: c.size
                )
                defer { host.tearDown() }
                await host.layout()
                let b = captureRects(in: host.host.view)
                try? await Task.sleep(for: .milliseconds(120))
                await host.layout()
                let a = captureRects(in: host.host.view)
                let diff = maxAnchorShift(
                    before: b,
                    after: a,
                    keys: ["label:Pure Luck", "dailyGame12619.revealOptionPureLuckChip", "dailyGame.nextAfterReveal"]
                )
                rows.append(SweepRow(screen: "Daily · reveal", caseLabel: caseLabel, maxShiftPt: diff.shift, detail: diff.note))
            }

            // 4. Daily result (solo 48x48 hero across settle for grumpy/ooh/idle)
            do {
                let runSoloSettle = { (answers: [Int?]) async -> (shift: CGFloat, note: String) in
                    let d = self.makeDefaults()
                    let tracker = DailyGameReturnPing12619(defaults: d, deliveryAllowed: { false })
                    let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
                    vm.seedForTesting(edition, startAtIndex: 2, answers: answers, phase: .finished)
                    let host = self.mount(
                        NavigationStack { DailyGameView12619(vm: vm, isSignedIn: false) },
                        width: c.width,
                        height: h,
                        size: c.size
                    )
                    defer { host.tearDown() }
                    await host.layout()
                    let b = self.captureRects(in: host.host.view)
                    try? await Task.sleep(for: .milliseconds(120))
                    await host.layout()
                    let a = self.captureRects(in: host.host.view)
                    return self.maxAnchorShift(
                        before: b,
                        after: a,
                        keys: [
                            "dailyGame12619.finishedHeadline",
                            "dailyGame12619.finishedTotalsLine",
                            "dailyGame12619.pureLuckBeatSentence",
                            "dailyGame12619.nextCardsHoursLine",
                            "dailyGame12619.challengeHero",
                        ]
                    )
                }
                let w = await runSoloSettle([0, 1, 64]) // grumpy
                let l = await runSoloSettle([1, 3, 1])  // ooh
                let maxS = max(w.shift, l.shift)
                rows.append(SweepRow(screen: "Daily · result", caseLabel: caseLabel, maxShiftPt: maxS, detail: w.shift >= l.shift ? w.note : l.note))
            }

            // 5. Daily group board (delayed 3-player group load + Pure Luck 22/24 row; valid 8+ char group code)
            do {
                let d = makeDefaults()
                let store = DailyGameGroupStore12619(defaults: d)
                store.saveBoardName("Maya")
                store.saveKeptGroupCode("crew406aa")
                store.recordSubmitted(groupCode: "crew406aa", dayPT: edition.day, nickname: "Maya", entryId: 101)
                let tracker = DailyGameReturnPing12619(defaults: d, deliveryAllowed: { false })
                let gate = Gate()
                let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in
                    await gate.wait()
                    return DailyGameGroupBoardResponse12619(
                        day: edition.day,
                        editionCode: edition.editionCode,
                        groupCode: "crew406aa",
                        entries: [
                            DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30),
                            DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Devon", points: 165, stepPoints: [30, 55, 80], stepLabels: ["30", "55", "80"], totalTimeSeconds: 28),
                            DailyGameGroupBoardEntry12619(entryId: 103, nickname: "Quinn", points: 150, stepPoints: [30, 50, 70], stepLabels: ["30", "50", "70"], totalTimeSeconds: 35),
                        ]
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
                        totalCount: 3,
                        page: 1,
                        pageSize: 20,
                        totalPages: 1,
                        entries: [],
                        me: DailyGamePublicBoardEntry12619(entryId: 101, rank: 1, nickname: "Maya", points: 190),
                        pureLuck: DailyGamePublicBoardPureLuck12619(rank: 4, points: 120, stepPoints: [30, 30, 60], stepLabels: ["30", "30", "60"])
                    )
                })
                let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
                vm.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)
                let crownSwitch = DailyGameWinnerCrownSwitch640A(
                    defaults: d,
                    supportsAlternateIcons: { false },
                    isArtworkInstalled: { false },
                    currentIconName: { nil },
                    setIconName: { _ in }
                )
                let host = mount(
                    NavigationStack {
                        DailyGameView12619(
                            vm: vm,
                            isSignedIn: false,
                            playerName: "Maya",
                            groupCode: "crew406aa",
                            groupBoardVM: groupVM,
                            groupStore: store,
                            crownSwitch: crownSwitch,
                            publicBoardVM: pubVM
                        )
                    },
                    width: c.width,
                    height: h,
                    size: c.size
                )
                defer { host.tearDown() }
                await host.layout()
                let b = captureRects(in: host.host.view)
                await gate.open()
                try? await Task.sleep(for: .milliseconds(250))
                await host.layout()
                let a = captureRects(in: host.host.view)
                if let bh = b.byId["dailyGame12619.finishedHeadline"], let ah = a.byId["dailyGame12619.finishedHeadline"],
                   let bp = b.byId["dailyGame12619.pureLuckBeatSentence"], let ap = a.byId["dailyGame12619.pureLuckBeatSentence"],
                   abs(ap.minY - bp.minY) > 1.0 {
                    print("DEBUG_GROUP_SHIFT [\(caseLabel)] headline b=\(bh) a=\(ah) beat b=\(bp) a=\(ap)")
                }
                let diff = maxAnchorShift(
                    before: b,
                    after: a,
                    keys: [
                        "dailyGame12619.pureLuckBeatSentence",
                        "dailyGame12619.nextCardsHoursLine",
                        "dailyGame12619.challengeHero",
                        "dailyGame12619.groupBoard",
                        "dailyGame12619.dayRankSlot",
                        "dailyGame12619.yourCardsPanel",
                        "dailyGame12619.moreDetails",
                    ]
                )
                rows.append(SweepRow(screen: "Daily · group board", caseLabel: caseLabel, maxShiftPt: diff.shift, detail: diff.note))
            }

            // 6. Showdown guess row + 7. Showdown standings
            do {
                let d1 = makeDefaults()
                let vmPlay = ShowdownViewModel14973(
                    randomSource: { 0.87 },
                    winChanceRounds: 50,
                    seenStore: ShowdownSeenStore14973(defaults: d1),
                    initialBank: sdBank
                )
                vmPlay.updateTypedName(at: 0, value: "Sam")
                vmPlay.startRound()

                let hPlay = mount(
                    NavigationStack { ShowdownView14973(viewModel: vmPlay, sharePlayEnabled: false) },
                    width: c.width,
                    height: h,
                    size: c.size
                )
                defer { hPlay.tearDown() }
                await hPlay.layout()
                let bPlay = captureRects(in: hPlay.host.view)
                try? await Task.sleep(for: .milliseconds(120))
                await hPlay.layout()
                let aPlay = captureRects(in: hPlay.host.view)

                let guessDiff = maxAnchorShift(
                    before: bPlay,
                    after: aPlay,
                    keys: ["label:Card 1 of 10", "label:\(PureLuckPose716A.picking.accessibilityLabel)", "showdown14973.board"]
                )
                rows.append(SweepRow(screen: "Showdown · guess row", caseLabel: caseLabel, maxShiftPt: guessDiff.shift, detail: guessDiff.note))

                let standDiff = maxAnchorShift(
                    before: bPlay,
                    after: aPlay,
                    keys: ["showdown14973.board", "showdown14973.missRule", "label:Pure Luck"]
                )
                rows.append(SweepRow(screen: "Showdown · standings", caseLabel: caseLabel, maxShiftPt: standDiff.shift, detail: standDiff.note))
            }

            // 8. Showdown result (local .final 48x48 .grumpy and .ooh settle checks)
            do {
                let measureShowdownResult = { (guess: Int, expectedLabel: String) async -> (shift: CGFloat, note: String) in
                    let d = self.makeDefaults()
                    let vm = ShowdownViewModel14973(
                        randomSource: { 0.87 },
                        winChanceRounds: 50,
                        seenStore: ShowdownSeenStore14973(defaults: d),
                        initialBank: sdBank
                    )
                    vm.updateTypedName(at: 0, value: "Sam")
                    vm.startRound()
                    for _ in 0..<ShowdownRules14919.cardsPerRound {
                        vm.setGuess(guess, forSeat: 0)
                        vm.setGuess(guess, forSeat: 1)
                        vm.revealCurrentCard()
                        vm.advanceAfterReveal()
                    }
                    let host = self.mount(
                        NavigationStack { ShowdownView14973(viewModel: vm, sharePlayEnabled: false) },
                        width: c.width,
                        height: h,
                        size: c.size
                    )
                    defer { host.tearDown() }
                    await host.layout()
                    let b = self.captureRects(in: host.host.view)
                    try? await Task.sleep(for: .milliseconds(120))
                    await host.layout()
                    let a = self.captureRects(in: host.host.view)
                    return self.maxAnchorShift(
                        before: b,
                        after: a,
                        keys: ["label:\(expectedLabel)", "showdown14973.board", "label:Same players, ten more cards"]
                    )
                }
                let win = await measureShowdownResult(50, PureLuckPose716A.grumpy.accessibilityLabel)
                let lose = await measureShowdownResult(1, PureLuckPose716A.ooh.accessibilityLabel)
                let maxS = max(win.shift, lose.shift)
                rows.append(SweepRow(screen: "Showdown · result", caseLabel: caseLabel, maxShiftPt: maxS, detail: win.shift >= lose.shift ? win.note : lose.note))
            }
        }

        print("=== CALL 406 FACES HOLD-STILL SWEEP (64 CELLS) ===")
        for r in rows {
            print("\(r.passed ? "PASS" : "FAIL") | \(r.screen) | \(r.caseLabel) | shift=\(String(format: "%.2f", r.maxShiftPt))pt | \(r.detail)")
        }

        let failures = rows.filter { !$0.passed }
        XCTAssertTrue(
            failures.isEmpty,
            "Hold-still sweep found \(failures.count) shifts > 1.0 pt:\n"
                + failures.map { "\($0.screen) [\($0.caseLabel)]: \(String(format: "%.2f", $0.maxShiftPt))pt (\($0.detail))" }.joined(separator: "\n")
        )
    }

    func testDelayedGroupHeadlineLongWinnerAndThreeWayTieHoldStill16104() async throws {
        let edition = try makeEdition()
        struct Scenario {
            let label: String
            let width: CGFloat
            let size: DynamicTypeSize
            let staggerPublicFirst: Bool
            let expectedHeadline: String
            let entries: [DailyGameGroupBoardEntry12619]
        }
        let scenarios: [Scenario] = [
            Scenario(
                label: "320 AX4 solo-to-group",
                width: 320,
                size: .accessibility4,
                staggerPublicFirst: false,
                expectedHeadline: "Maya won your group.",
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30),
                    DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Devon", points: 165, stepPoints: [30, 55, 80], stepLabels: ["30", "55", "80"], totalTimeSeconds: 28),
                ]
            ),
            Scenario(
                label: "320 AX4 long winner name",
                width: 320,
                size: .accessibility4,
                staggerPublicFirst: false,
                expectedHeadline: "Alexandria Montgomery won your group.",
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30),
                    DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Alexandria Montgomery", points: 215, stepPoints: [55, 70, 90], stepLabels: ["55", "70", "90"], totalTimeSeconds: 25),
                ]
            ),
            Scenario(
                label: "320 AX4 three-way tie",
                width: 320,
                size: .accessibility4,
                staggerPublicFirst: false,
                expectedHeadline: "Devon, Maya and Quinn tied for first in your group.",
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30),
                    DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Devon", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 28),
                    DailyGameGroupBoardEntry12619(entryId: 103, nickname: "Quinn", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 35),
                ]
            ),
            Scenario(
                label: "390 AX4 tie with long name",
                width: 390,
                size: .accessibility4,
                staggerPublicFirst: false,
                expectedHeadline: "Alexandria Montgomery and Maya tied for first in your group.",
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30),
                    DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Alexandria Montgomery", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 25),
                    DailyGameGroupBoardEntry12619(entryId: 103, nickname: "Devon", points: 150, stepPoints: [30, 50, 70], stepLabels: ["30", "50", "70"], totalTimeSeconds: 35),
                ]
            ),
            Scenario(
                label: "320 AX5 long winner",
                width: 320,
                size: .accessibility5,
                staggerPublicFirst: false,
                expectedHeadline: "Alexandria Montgomery won your group.",
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30),
                    DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Alexandria Montgomery", points: 215, stepPoints: [55, 70, 90], stepLabels: ["55", "70", "90"], totalTimeSeconds: 25),
                ]
            ),
            Scenario(
                label: "320 AX5 three-way tie",
                width: 320,
                size: .accessibility5,
                staggerPublicFirst: false,
                expectedHeadline: "Devon, Maya and Quinn tied for first in your group.",
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30),
                    DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Devon", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 28),
                    DailyGameGroupBoardEntry12619(entryId: 103, nickname: "Quinn", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 35),
                ]
            ),
            Scenario(
                label: "390 AX5 tie with long name",
                width: 390,
                size: .accessibility5,
                staggerPublicFirst: false,
                expectedHeadline: "Alexandria Montgomery and Maya tied for first in your group.",
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30),
                    DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Alexandria Montgomery", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 25),
                    DailyGameGroupBoardEntry12619(entryId: 103, nickname: "Devon", points: 150, stepPoints: [30, 50, 70], stepLabels: ["30", "50", "70"], totalTimeSeconds: 35),
                ]
            ),
            Scenario(
                label: "390 AX5 public reply first then tie",
                width: 390,
                size: .accessibility5,
                staggerPublicFirst: true,
                expectedHeadline: "Devon, Maya and Quinn tied for first in your group.",
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30),
                    DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Devon", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 28),
                    DailyGameGroupBoardEntry12619(entryId: 103, nickname: "Quinn", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 35),
                ]
            ),
            Scenario(
                label: "390 AX5 4-way tie long names",
                width: 390,
                size: .accessibility5,
                staggerPublicFirst: false,
                expectedHeadline: "Alexandria Montgomery, Bartholomew, Maya and Quinn tied for first in your group.",
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30),
                    DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Alexandria Montgomery", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 25),
                    DailyGameGroupBoardEntry12619(entryId: 103, nickname: "Bartholomew", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 28),
                    DailyGameGroupBoardEntry12619(entryId: 104, nickname: "Quinn", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 35),
                ]
            ),
            Scenario(
                label: "390 large three-way tie",
                width: 390,
                size: .large,
                staggerPublicFirst: false,
                expectedHeadline: "Devon, Maya and Quinn tied for first in your group.",
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30),
                    DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Devon", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 28),
                    DailyGameGroupBoardEntry12619(entryId: 103, nickname: "Quinn", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 35),
                ]
            ),
        ]

        var failures: [String] = []
        for s in scenarios {
            let d = makeDefaults()
            let store = DailyGameGroupStore12619(defaults: d)
            store.saveBoardName("Maya")
            store.saveKeptGroupCode("crew16104")
            store.recordSubmitted(groupCode: "crew16104", dayPT: edition.day, nickname: "Maya", entryId: 101)
            let tracker = DailyGameReturnPing12619(defaults: d, deliveryAllowed: { false })
            let groupGate = Gate()
            let publicGate = Gate()
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in
                await groupGate.wait()
                return DailyGameGroupBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    groupCode: "crew16104",
                    entries: s.entries
                )
            })
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                await publicGate.wait()
                return DailyGamePublicBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    steps: [
                        DailyGamePublicBoardStep12619(name: "Easy"),
                        DailyGamePublicBoardStep12619(name: "Medium"),
                        DailyGamePublicBoardStep12619(name: "Hard"),
                    ],
                    totalCount: s.entries.count,
                    page: 1,
                    pageSize: 20,
                    totalPages: 1,
                    entries: [],
                    me: DailyGamePublicBoardEntry12619(entryId: 101, rank: 1, nickname: "Maya", points: 190),
                    pureLuck: DailyGamePublicBoardPureLuck12619(rank: s.entries.count + 1, points: 120, stepPoints: [30, 30, 60], stepLabels: ["30", "30", "60"])
                )
            })
            let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)
            let crownSwitch = DailyGameWinnerCrownSwitch640A(
                defaults: d,
                supportsAlternateIcons: { false },
                isArtworkInstalled: { false },
                currentIconName: { nil },
                setIconName: { _ in }
            )
            let host = mount(
                NavigationStack {
                    DailyGameView12619(
                        vm: vm,
                        isSignedIn: false,
                        playerName: "Maya",
                        groupCode: "crew16104",
                        groupBoardVM: groupVM,
                        groupStore: store,
                        crownSwitch: crownSwitch,
                        publicBoardVM: pubVM
                    )
                },
                width: s.width,
                height: s.size.isAccessibilitySize ? 4200 : 2400,
                size: s.size
            )
            defer { host.tearDown() }
            await host.layout()
            let b = captureRects(in: host.host.view)
            let keys = [
                "dailyGame12619.pureLuckBeatSentence",
                "dailyGame12619.nextCardsHoursLine",
                "dailyGame12619.challengeHero",
                "dailyGame12619.groupBoard",
                "dailyGame12619.dayRankSlot",
                "dailyGame12619.yourCardsPanel",
                "dailyGame12619.moreDetails",
            ]
            if s.staggerPublicFirst {
                await publicGate.open()
                try? await Task.sleep(for: .milliseconds(250))
                await host.layout()
                let mid = captureRects(in: host.host.view)
                let midDiff = maxAnchorShift(before: b, after: mid, keys: keys)
                print("HEADLINE_16104 [\(s.label) · after public] shift=\(String(format: "%.2f", midDiff.shift))pt detail=\(midDiff.note)")
                if midDiff.shift > 1.0 {
                    failures.append("\(s.label) (after public): \(String(format: "%.2f", midDiff.shift))pt (\(midDiff.note))")
                }
            } else {
                await publicGate.open()
            }
            await groupGate.open()
            try? await Task.sleep(for: .milliseconds(250))
            await host.layout()
            let a = captureRects(in: host.host.view)
            XCTAssertTrue(
                a.byLabel.contains { $0.label.contains(s.expectedHeadline) },
                "[\(s.label)] Expected headline '\(s.expectedHeadline)' after group load; got \(a.byLabel.map(\.label).prefix(8))"
            )
            let diff = maxAnchorShift(
                before: b,
                after: a,
                keys: keys
            )
            print("HEADLINE_16104 [\(s.label)] shift=\(String(format: "%.2f", diff.shift))pt detail=\(diff.note)")
            if diff.shift > 1.0 {
                failures.append("\(s.label): \(String(format: "%.2f", diff.shift))pt (\(diff.note))")
            }
        }
        XCTAssertTrue(failures.isEmpty, "Delayed group headline shifts > 1.0 pt:\n" + failures.joined(separator: "\n"))
    }
}
#endif
