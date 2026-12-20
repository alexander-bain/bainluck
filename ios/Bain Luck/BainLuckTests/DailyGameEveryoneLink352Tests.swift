import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// Regression guard for Report #352 (`#16138`, Call 529 — Daily finished screen, separate from
/// Showdown `#347`/`#16281` and `#350`/`#16279`):
/// When a player is solo in `Your group` while `Everyone today` has multiple named players,
/// the `dayRankSlot` link must explicitly say `"See everyone"` so it is clear that tapping opens
/// the full leaderboard with other players' names; `Everyone today` displays those names; and
/// `DailyGameResultGraphsModelCall213` plots group members' names while keeping `aloneOnBoardNote`
/// intact when solo.
@MainActor
final class DailyGameEveryoneLink352Tests: XCTestCase {

    func testSoloGroupDayRankLinkSaysSeeEveryoneAndBoardsAndGraphsHandleNames() async throws {
        let edition = try Self.makeFixtureEdition()
        let pack = edition.pack
        let answers = [1, 0, 1, 1, 0, 1, 2, 1, 0, 2, 55, 42, 68, 71, 60]
        let mine = Self.stepTotals(pack: pack, answers: answers)
        let pureLuck = Self.stepTotals(pack: pack, answers: DailyGameWinChanceA9.coinEntry(for: pack).guesses)

        let suiteName = "Report352.EveryoneLink.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
        let store = DailyGameGroupStore12619(defaults: defaults)
        store.saveBoardName("Sora")
        store.saveKeptGroupCode("solo352a")
        store.recordSubmitted(groupCode: "solo352a", dayPT: edition.day, nickname: "Sora", entryId: 101)

        // Solo in Your group (only Sora + Pure Luck).
        let soloGroupBoard = DailyGameGroupBoardResponse12619(
            day: edition.day,
            editionCode: edition.editionCode,
            groupCode: "solo352a",
            entries: [
                DailyGameGroupBoardEntry12619(
                    entryId: 101,
                    nickname: "Sora",
                    points: mine.total,
                    stepPoints: mine.points,
                    stepLabels: mine.labels,
                    totalTimeSeconds: 42
                ),
            ]
        )
        let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in soloGroupBoard })
        await groupVM.load(groupCode: "solo352a", day: edition.day)

        // Everyone today has 5 players with invented names.
        let pubBoard = DailyGamePublicBoardResponse12619(
            day: edition.day,
            editionCode: edition.editionCode,
            steps: [
                DailyGamePublicBoardStep12619(name: "Easy"),
                DailyGamePublicBoardStep12619(name: "Medium"),
                DailyGamePublicBoardStep12619(name: "Hard"),
            ],
            totalCount: 5,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [
                DailyGamePublicBoardEntry12619(entryId: 201, rank: 1, nickname: "Mina", points: 190, stepPoints: [40, 60, 90], stepLabels: ["4 of 5", "4 of 5", "90"]),
                DailyGamePublicBoardEntry12619(entryId: 101, rank: 2, nickname: "Sora", points: mine.total, stepPoints: mine.points, stepLabels: mine.labels),
                DailyGamePublicBoardEntry12619(entryId: 202, rank: 3, nickname: "Toby", points: 155, stepPoints: [30, 45, 80], stepLabels: ["3 of 5", "3 of 5", "80"]),
                DailyGamePublicBoardEntry12619(entryId: 203, rank: 4, nickname: "Devon", points: 140, stepPoints: [25, 40, 75], stepLabels: ["2 of 5", "3 of 5", "75"]),
                DailyGamePublicBoardEntry12619(entryId: 204, rank: 5, nickname: "Rory", points: 125, stepPoints: [20, 35, 70], stepLabels: ["2 of 5", "2 of 5", "70"]),
            ],
            me: DailyGamePublicBoardEntry12619(entryId: 101, rank: 2, nickname: "Sora", points: mine.total),
            pureLuck: DailyGamePublicBoardPureLuck12619(rank: 6, points: pureLuck.total, stepPoints: pureLuck.points, stepLabels: pureLuck.labels)
        )
        XCTAssertEqual(pubBoard.totalCount, pubBoard.entries.count, "Public board totalCount must equal human entry count (Pure Luck is separate)")
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard })
        await pubVM.load(day: edition.day, page: 1, entryId: 101)

        let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished)

        // (a) dayRankSlot link scrolled fully into view at real 390x844 default & AX5.
        let view = NavigationStack {
            DailyGameView12619(
                vm: vm,
                isSignedIn: true,
                playerName: "Sora",
                groupCode: "solo352a",
                groupBoardVM: groupVM,
                groupStore: store,
                publicBoardVM: pubVM
            )
        }
        // Optional PNG capture only when explicitly requested via env var.
        let captureDir = ProcessInfo.processInfo.environment["CAPTURE_352_DIR"].map { URL(fileURLWithPath: $0) }
        if let captureDir {
            try FileManager.default.createDirectory(at: captureDir, withIntermediateDirectories: true)
        }

        let defaultRender = try await Self.render(
            view,
            size: CGSize(width: 390, height: 844),
            dynamicType: .large,
            scrollToText: "See everyone"
        )
        let defaultOCR = try Self.recognizeText(in: defaultRender.image)
        let normalizedDefaultOCR = defaultOCR.replacingOccurrences(of: " | ", with: " ")
        print("[Report352 default 390x844 scrolled] OCR=\(defaultOCR)")
        XCTAssertTrue(
            normalizedDefaultOCR.contains("2nd of 5 today") && normalizedDefaultOCR.contains("See everyone"),
            "Expected complete '2nd of 5 today · See everyone' cue scrolled into view at 390x844 default; OCR=\(defaultOCR)"
        )
        let axStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: defaultRender.host).joined(separator: " | ")
        XCTAssertTrue(
            axStrings.contains("2nd of 5 today · See everyone"),
            "Expected exact link text '2nd of 5 today · See everyone' at default size; ax=\(axStrings)"
        )
        XCTAssertFalse(defaultOCR.contains("…"), "Default OCR must not truncate: \(defaultOCR)")
        if let captureDir {
            try XCTUnwrap(defaultRender.image.pngData()).write(to: captureDir.appendingPathComponent("report352-default-390x844.png"))
        }
        defaultRender.window.isHidden = true
        defaultRender.window.rootViewController = nil

        let axRender = try await Self.render(
            view,
            size: CGSize(width: 390, height: 844),
            dynamicType: .accessibility5,
            scrollToText: "See everyone"
        )
        let axOCR = try Self.recognizeText(in: axRender.image)
        let normalizedAxOCR = axOCR.replacingOccurrences(of: " | ", with: " ")
        let axAllStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: axRender.host).joined(separator: " | ")
        print("[Report352 AX5 390x844 scrolled] OCR=\(axOCR)")
        XCTAssertTrue(
            normalizedAxOCR.contains("See everyone") && normalizedAxOCR.contains("2nd of 5 today"),
            "AX5 must show complete '2nd of 5 today · See everyone' cue scrolled into view at 390x844; OCR=\(axOCR); ax=\(axAllStrings)"
        )
        XCTAssertFalse(axOCR.contains("…"), "AX5 OCR must not truncate: \(axOCR)")
        XCTAssertTrue(axAllStrings.contains("2nd of 5 today · See everyone"), "AX5 AX tree missing full link text")
        if let captureDir {
            try XCTUnwrap(axRender.image.pngData()).write(to: captureDir.appendingPathComponent("report352-ax5-390x844.png"))
        }
        axRender.window.isHidden = true
        axRender.window.rootViewController = nil

        // (a2) Complete membership overlap: when Your group contains all 5 human entries from Everyone today,
        // isFullDayOverlap suppresses the duplicate 'See everyone' link cleanly.
        let fullGroupBoard = DailyGameGroupBoardResponse12619(
            day: edition.day,
            editionCode: edition.editionCode,
            groupCode: "full352a",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 201, nickname: "Mina", points: 190, stepPoints: [40, 60, 90], stepLabels: ["4 of 5", "4 of 5", "90"], totalTimeSeconds: 40),
                DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Sora", points: mine.total, stepPoints: mine.points, stepLabels: mine.labels, totalTimeSeconds: 42),
                DailyGameGroupBoardEntry12619(entryId: 202, nickname: "Toby", points: 155, stepPoints: [30, 45, 80], stepLabels: ["3 of 5", "3 of 5", "80"], totalTimeSeconds: 44),
                DailyGameGroupBoardEntry12619(entryId: 203, nickname: "Devon", points: 140, stepPoints: [25, 40, 75], stepLabels: ["2 of 5", "3 of 5", "75"], totalTimeSeconds: 46),
                DailyGameGroupBoardEntry12619(entryId: 204, nickname: "Rory", points: 125, stepPoints: [20, 35, 70], stepLabels: ["2 of 5", "2 of 5", "70"], totalTimeSeconds: 48),
            ]
        )
        let fullGroupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in fullGroupBoard })
        await fullGroupVM.load(groupCode: "full352a", day: edition.day)
        let fullView = NavigationStack {
            DailyGameView12619(
                vm: vm,
                isSignedIn: true,
                playerName: "Sora",
                groupCode: "full352a",
                groupBoardVM: fullGroupVM,
                groupStore: store,
                publicBoardVM: pubVM
            )
        }
        let fullRender = try await Self.render(fullView, size: CGSize(width: 390, height: 844), dynamicType: .large)
        let fullAXStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: fullRender.host).joined(separator: " | ")
        let fullOCR = try Self.recognizeText(in: fullRender.image)
        XCTAssertFalse(
            fullAXStrings.contains("See everyone"),
            "Complete 5-of-5 group/day overlap must suppress 'See everyone' link; ax=\(fullAXStrings)"
        )
        XCTAssertFalse(
            fullOCR.contains("See everyone"),
            "Complete 5-of-5 group/day overlap must not render 'See everyone' in OCR; OCR=\(fullOCR)"
        )
        fullRender.window.isHidden = true
        fullRender.window.rootViewController = nil

        // (b) Public board card renders invented other players' names when shown.
        let pubCard = DailyGamePublicBoardCard12619(
            vm: pubVM,
            currentPlayerEntryId: 101,
            onPageChange: { _ in },
            onRetry: {},
            isToday: true,
            groupEntryIds: [101],
            playerScore: mine.total
        )
        let pubRender = try await Self.render(pubCard, size: CGSize(width: 390, height: 600), dynamicType: .large)
        let pubText = DailyGameAXTreeCall227.collectScrollAwareStrings(in: pubRender.host).joined(separator: " | ")
        XCTAssertTrue(pubText.contains("Mina"), "Public board must show invented player Mina: \(pubText)")
        XCTAssertTrue(pubText.contains("Devon"), "Public board must show invented player Devon: \(pubText)")
        pubRender.window.isHidden = true
        pubRender.window.rootViewController = nil

        // (c) Result graphs plot group players' names when present; solo keeps aloneOnBoardNote untouched.
        let soloModel = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: answers,
            playerName: "Sora",
            coinSliders: pack.coinSliders,
            groupEntries: soloGroupBoard.entries,
            selfGroupEntryId: 101,
            groupBoardStatus: .loaded
        )
        XCTAssertTrue(soloModel.showsAloneInGroupNote)
        XCTAssertEqual(DailyGameResultGraphsCopyCall213.aloneOnBoardNote, "Nobody else in your group has played yet.")

        let pairEntries = soloGroupBoard.entries + [
            DailyGameGroupBoardEntry12619(
                entryId: 201,
                nickname: "Mina",
                answers: answers.map { Optional($0) },
                points: 190,
                stepPoints: [40, 60, 90],
                stepLabels: ["4 of 5", "4 of 5", "90"],
                totalTimeSeconds: 38
            )
        ]
        let pairModel = DailyGameResultGraphsModelCall213.build(
            pack: pack,
            playerAnswers: answers,
            playerName: "Sora",
            coinSliders: pack.coinSliders,
            groupEntries: pairEntries,
            selfGroupEntryId: 101,
            groupBoardStatus: .loaded
        )
        XCTAssertFalse(pairModel.showsAloneInGroupNote)
        XCTAssertTrue(pairModel.series.contains { $0.name == "Mina" }, "Result graph must plot group member Mina: \(pairModel.series.map { $0.name })")
    }

    // MARK: - Helpers

    private struct RenderOutput {
        let host: UIViewController
        let window: UIWindow
        let image: UIImage
    }

    private static func findScrollView(in view: UIView) -> UIScrollView? {
        if let sv = view as? UIScrollView { return sv }
        for sub in view.subviews {
            if let found = findScrollView(in: sub) { return found }
        }
        return nil
    }

    private static func findElementFrame(matching needle: String, in root: NSObject, window: UIWindow) -> CGRect? {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        while !queue.isEmpty {
            let current = queue.removeFirst()
            let label = current.accessibilityLabel ?? ""
            let title = (current as? UILabel)?.text ?? (current as? UIButton)?.currentTitle ?? ""
            if label.localizedCaseInsensitiveContains(needle) || title.localizedCaseInsensitiveContains(needle) {
                let r = window.convert(current.accessibilityFrame, from: nil)
                if !r.isNull && !r.isEmpty { return r }
            }
            for child in DailyGameAXTreeCall227.children(of: current) {
                if visited.insert(ObjectIdentifier(child)).inserted {
                    queue.append(child)
                }
            }
        }
        return nil
    }

    private static func render<V: View>(
        _ view: V,
        size: CGSize,
        dynamicType: DynamicTypeSize,
        scrollToText: String? = nil
    ) async throws -> RenderOutput {
        let host = hostForMeasurement(
            view.environment(\.colorScheme, .light),
            at: dynamicType
        )
        let frame = CGRect(origin: .zero, size: size)
        host.view.frame = frame
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        try? await Task.sleep(nanoseconds: 250_000_000)
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()

        if let needle = scrollToText, let sv = findScrollView(in: host.view), sv.contentSize.height > sv.bounds.height + 1 {
            let maxOffset = max(0, sv.contentSize.height - sv.bounds.height + sv.adjustedContentInset.bottom)
            // Walk scroll offsets in small steps until target frame is fully inside viewport with breathing room.
            if let initial = findElementFrame(matching: needle, in: host, window: window) {
                let targetY = min(maxOffset, max(0, sv.contentOffset.y + (initial.midY - size.height * 0.5)))
                sv.setContentOffset(CGPoint(x: 0, y: targetY), animated: false)
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try? await Task.sleep(nanoseconds: 120_000_000)
            } else {
                var offset: CGFloat = 0
                while offset <= maxOffset {
                    sv.setContentOffset(CGPoint(x: 0, y: offset), animated: false)
                    host.view.setNeedsLayout()
                    host.view.layoutIfNeeded()
                    if let found = findElementFrame(matching: needle, in: host, window: window) {
                        let centered = min(maxOffset, max(0, sv.contentOffset.y + (found.midY - size.height * 0.5)))
                        sv.setContentOffset(CGPoint(x: 0, y: centered), animated: false)
                        host.view.setNeedsLayout()
                        host.view.layoutIfNeeded()
                        try? await Task.sleep(nanoseconds: 120_000_000)
                        break
                    }
                    offset += 250
                }
            }
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2
        fmt.opaque = true
        let img = UIGraphicsImageRenderer(size: size, format: fmt).image { ctx in
            UIColor.white.setFill()
            ctx.fill(frame)
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }
        return RenderOutput(host: host, window: window, image: img)
    }

    private static func recognizeText(in image: UIImage) throws -> String {
        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " | ")
    }

    private static func stepTotals(pack: DailyGamePack12619, answers: [Int?]) -> (total: Int, points: [Int], labels: [String]) {
        var pts: [Int] = []
        var lbls: [String] = []
        var sum = 0
        for idx in pack.steps.indices {
            let p = DailyGameScoring12619.stepScoreParts(pack: pack, stepIndex: idx, answers: answers)
            pts.append(p.points)
            lbls.append(p.isTapStep ? p.scoreText : "\(p.points)")
            sum += p.points
        }
        return (sum, pts, lbls)
    }

    private static func makeFixtureEdition() throws -> DailyGameEdition12619 {
        let json = """
        {
          "day": "2026-12-20",
          "today_day": "2026-12-20",
          "is_today": true,
          "edition_code": "R352",
          "frozen_at": "2026-12-20T08:09:00Z",
          "pack": {
            "id": "2026-12-20",
            "code": "R352",
            "asOf": "Sun Dec 20, 12:09 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Pick higher or lower."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number."}
            ],
            "coinTaps": [0, 1, 0, 1, 0, 2, 1, 0, 3, 1, null, null, null, null, null],
            "coinSliders": [null, null, null, null, null, null, null, null, null, null, 50, 50, 50, 50, 50],
            "topics": ["Sports", "Stars", "Odd stuff"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"⚽","extras":["🥅"],"prompt":"Home side wins opener","short":"Opener","context":"Invented.","answer":24},
              {"id":"e2","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏀","extras":["🏟️"],"prompt":"Road team wins series","short":"Series","context":"Invented.","answer":62},
              {"id":"e3","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🛰️","extras":["🚀"],"prompt":"Launch occurs Friday","short":"Launch","context":"Invented.","answer":12},
              {"id":"e4","kind":"side","flavor":"side","ours":false,"topic":"Stars","emoji":"🎬","extras":["🏆"],"prompt":"Film opens above mark","short":"Film","context":"Invented.","answer":70},
              {"id":"e5","kind":"side","flavor":"side","ours":false,"topic":"Stars","emoji":"🎵","extras":["🎤"],"prompt":"Tour starts in June","short":"Tour","context":"Invented.","answer":74},
              {"id":"m1","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛳","extras":["🏆"],"prompt":"Player wins open","short":"Open","context":"Invented.","answer":15,"options":[7,15,28,42]},
              {"id":"m2","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"🏈","extras":["🏟️"],"prompt":"Seed one takes division","short":"Seed one","context":"Invented.","answer":32,"options":[11,18,26,32]},
              {"id":"m3","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"❄️","extras":["🌡️"],"prompt":"First snow before Friday","short":"Snow","context":"Invented.","answer":68,"options":[35,51,68,84]},
              {"id":"m4","kind":"four","flavor":"four","ours":false,"topic":"Stars","emoji":"📺","extras":["⭐"],"prompt":"Series tops chart","short":"Chart","context":"Invented.","answer":41,"options":[10,19,24,41]},
              {"id":"m5","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"🚆","extras":["🗺️"],"prompt":"Ridership exceeds target","short":"Transit","context":"Invented.","answer":21,"options":[9,21,36,52]},
              {"id":"h1","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏒","extras":["🥅"],"prompt":"Club reaches playoffs","short":"Playoffs","context":"Invented.","answer":64,"roastHigh":"Bullish.","roastLow":"Conservative."},
              {"id":"h2","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"⚡","extras":["🔋"],"prompt":"Grid share tops 12%","short":"Grid share","context":"Invented.","answer":38,"roastHigh":"Optimistic.","roastLow":"Cautious."},
              {"id":"h3","kind":"chance","flavor":"straight","ours":false,"topic":"Stars","emoji":"🎮","extras":["📀"],"prompt":"Game ships 10M copies","short":"Copies","context":"Invented.","answer":73,"roastHigh":"Confident.","roastLow":"Reserved."},
              {"id":"h4","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"⚾","extras":["🏟️"],"prompt":"Club repeats title","short":"Title","context":"Invented.","answer":77,"roastHigh":"Steady.","roastLow":"Longshot."},
              {"id":"h5","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🌧️","extras":["☔"],"prompt":"Rain measured Friday","short":"Rain","context":"Invented.","answer":81,"roastHigh":"Wet.","roastLow":"Dry."}
            ]
          }
        }
        """
        let data = try XCTUnwrap(json.data(using: .utf8))
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: data)
    }
}
