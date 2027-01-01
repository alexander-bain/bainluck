import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// `#15273` (Ruling 925) — Native iOS parity for the 3 Web Daily Rivals & Tomorrow surfaces:
/// 1. Beat the Crowd after Card 10 (`GET/POST /api/guess/crowd`)
/// 2. Beat the 3 AI Bots after Card 15 (`GET /api/guess/bots?day=YYYY-MM-DD`)
/// 3. Watch Your Live Calls Tomorrow (`GET /api/guess/daily/{day_pt}/live-pulse`)
@MainActor
final class DailyGameRivalsAndPulse15273Tests: XCTestCase {

    private final class MockRivalsService: DailyGameRivalsServiceProtocol15273, @unchecked Sendable {
        let lock = NSLock()
        var crowdReply: DailyGameCrowd15273?
        var botsReply: [DailyGameBotGame15273] = []
        var pulseReply: DailyGameLivePulseResponse15273?
        var postedCounts: [(day: String, right: Int)] = []

        func fetchCrowd(day: String) async -> DailyGameCrowd15273? {
            lock.withLock { crowdReply }
        }

        func postCrowdCount(day: String, right: Int) async {
            lock.withLock { postedCounts.append((day: day, right: right)) }
        }

        func fetchBots(pack: DailyGamePack12619) async -> [DailyGameBotGame15273] {
            lock.withLock { botsReply }
        }

        func fetchLivePulse(dayPt: String) async -> DailyGameLivePulseResponse15273? {
            lock.withLock { pulseReply }
        }
    }

    private final class HostedWindow {
        let window: UIWindow
        let host: UIViewController

        init(window: UIWindow, host: UIViewController) {
            self.window = window
            self.host = host
        }

        func layout(loops: Int = 6) async {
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

    private func makeDefaults(_ tag: String) -> (UserDefaults, String) {
        let suite = "Rivals15273.\(tag).\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return (defaults, suite)
    }

    private func makeEdition() throws -> DailyGameEdition12619 {
        let day = DailyGameBadge625A.pacificDayString(for: Date())
        let json = """
        {
          "day": "\(day)",
          "today_day": "\(day)",
          "is_today": true,
          "edition_code": "RV15",
          "frozen_at": "\(day)T14:00:00Z",
          "pack": {
            "id": "\(day)",
            "code": "RV15",
            "asOf": "Thu Dec 31, 6:00 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Tap your answer."},
              {"name": "Medium", "how": "Pick the winner."},
              {"name": "Hard", "how": "Slide to the number."}
            ],
            "coinTaps": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, null, null, null, null, null],
            "topics": ["Sports", "Macro", "Weather"],
            "cards": [
              {"id":"r01","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏀","prompt":"Home team opens with a win","short":"Opener","context":"Invented line.","answer":62},
              {"id":"r02","kind":"side","flavor":"side","ours":false,"topic":"Weather","emoji":"☀️","prompt":"Clear skies at noon","short":"Clear","context":"Invented forecast.","answer":88},
              {"id":"r03","kind":"versus","flavor":"versus","ours":false,"topic":"Sports","emoji":"⚽","prompt":"Which outcome is more likely?","short":"North, or South","context":"Invented match.","options":[{"label":"North FC","short":"North","percent":72},{"label":"South FC","short":"South","percent":28}]},
              {"id":"r04","kind":"four","flavor":"four","ours":false,"topic":"Macro","emoji":"📈","prompt":"Rate holds steady","short":"Rate","context":"Invented macro.","answer":42,"options":[18,42,67,85]},
              {"id":"r05","kind":"leader","flavor":"leader","ours":false,"topic":"Sports","emoji":"⛳","prompt":"Who leads after round one?","short":"Leader","context":"Invented field.","options":[{"label":"Maya","short":"Maya","percent":55},{"label":"Devon","short":"Devon","percent":25},{"label":"Nora","short":"Nora","percent":12},{"label":"Theo","short":"Theo","percent":8}]},
              {"id":"r06","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏒","prompt":"Club reaches the final","short":"Final","context":"Invented series.","answer":60},
              {"id":"r07","kind":"four","flavor":"four","ours":false,"topic":"Macro","emoji":"🏛️","prompt":"Policy bill passes","short":"Bill","context":"Invented vote.","answer":67,"options":[18,42,67,85]},
              {"id":"r08","kind":"side","flavor":"side","ours":false,"topic":"Weather","emoji":"🌧️","prompt":"Rain arrives before dusk","short":"Rain","context":"Invented front.","answer":78},
              {"id":"r09","kind":"versus","flavor":"versus","ours":false,"topic":"Sports","emoji":"🎾","prompt":"Who wins in straight sets?","short":"East, or West","context":"Invented draw.","options":[{"label":"East Club","short":"East","percent":65},{"label":"West Club","short":"West","percent":35}]},
              {"id":"r10","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"⚾","prompt":"Early run in the first","short":"Early run","context":"Invented slate.","answer":40},
              {"id":"r11","kind":"chance","flavor":"straight","ours":false,"topic":"Macro","emoji":"💵","prompt":"Index closes above the mark","short":"Index","context":"Invented close.","answer":50},
              {"id":"r12","kind":"chance","flavor":"straight","ours":false,"topic":"Weather","emoji":"💨","prompt":"Gusts top thirty miles per hour","short":"Gusts","context":"Invented wind.","answer":32},
              {"id":"r13","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏈","prompt":"Visitor wins by two scores","short":"Visitor","context":"Invented spread.","answer":26},
              {"id":"r14","kind":"chance","flavor":"straight","ours":false,"topic":"Macro","emoji":"📊","prompt":"Quarterly growth tops forecast","short":"Growth","context":"Invented print.","answer":73},
              {"id":"r15","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🥊","prompt":"Bout reaches the final round","short":"Final round","context":"Invented card.","answer":61}
            ]
          }
        }
        """
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(json.utf8))
    }

    private func makeBotsJSON(answersList: [[Int]], names: [(String, String)], reason: String = "Invented model reasoning.") throws -> Data {
        var bots: [[String: Any]] = []
        for (idx, (key, name)) in names.enumerated() {
            bots.append([
                "key": key,
                "name": name,
                "answers": answersList[idx],
                "reasons": Array(repeating: reason, count: answersList[idx].count),
            ])
        }
        return try JSONSerialization.data(withJSONObject: ["bots": bots])
    }

    private func makeSamplePulse(day: String) -> DailyGameLivePulseResponse15273 {
        DailyGameLivePulseResponse15273(
            day: day,
            frozenAt: "\(day)T14:00:00Z",
            checkedAt: "\(day)T20:00:00Z",
            items: [
                DailyGameLivePulseItem15273(
                    cardId: "r01", marketId: 5001, outcomeName: "North FC",
                    title: "North FC opens with a win", status: .moved,
                    frozenPercent: 62, frozenDisplay: "62%",
                    nowPercent: 71, nowDisplay: "71%", deltaPp: 9,
                    closesAt: nil, href: "/events/9001"
                ),
                DailyGameLivePulseItem15273(
                    cardId: "r08", marketId: 5002, outcomeName: "Yes",
                    title: "Rain arrives before dusk", status: .closingSoon,
                    frozenPercent: 99, frozenDisplay: ">99%",
                    nowPercent: 99, nowDisplay: ">99%", deltaPp: 0,
                    closesAt: nil, href: "/futures/5002"
                ),
                DailyGameLivePulseItem15273(
                    cardId: "r04", marketId: 5003, outcomeName: "Hold",
                    title: "Policy rate holds steady", status: .settled,
                    frozenPercent: 42, frozenDisplay: "42%",
                    nowPercent: 100, nowDisplay: "100%", deltaPp: 58,
                    closesAt: nil, href: "https://evil.example/phish"
                ),
                DailyGameLivePulseItem15273(
                    cardId: "r15", marketId: 5004, outcomeName: "Final",
                    title: "Fourth item must be capped out", status: .moved,
                    frozenPercent: 61, frozenDisplay: "61%",
                    nowPercent: 55, nowDisplay: "55%", deltaPp: -6,
                    closesAt: nil, href: "/futures/5004"
                ),
            ]
        )
    }

    private func mountAndOCR<V: View>(
        _ view: V,
        size: DynamicTypeSize,
        height: CGFloat,
        exportName: String? = nil
    ) async throws -> (HostedWindow, String) {
        let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        let host = hostForMeasurement(
            view
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact)
                .environment(\.scenePhase, .active)
                .frame(width: 390, height: height),
            at: size
        )
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        host.view.frame = bounds
        window.rootViewController = host
        window.makeKeyAndVisible()
        let hosted = HostedWindow(window: window, host: host)
        await hosted.layout(loops: 8)

        let format = UIGraphicsImageRendererFormat()
        format.scale = height > 2000 ? 1.0 : 2.0
        let img = UIGraphicsImageRenderer(size: bounds.size, format: format).image { _ in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }
        if let exportName,
           let dir = ProcessInfo.processInfo.environment["RIVALS_15273_RENDER_DIR"],
           !dir.isEmpty,
           let data = img.pngData() {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? data.write(to: URL(fileURLWithPath: dir).appendingPathComponent(exportName))
        }
        guard let cg = img.cgImage else { return (hosted, "") }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.recognitionLanguages = ["en-US"]
        let handler = VNImageRequestHandler(cgImage: cg, options: [:])
        try handler.perform([req])
        let joined = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " | ")
        return (hosted, joined)
    }

    // MARK: - Unit Parity Tests

    func testCrowdParityFloorIntegerMathAndTieWording() async throws {
        // Below 25-player floor or source == "none" decodes to nil.
        let underFloor = try JSONSerialization.data(withJSONObject: ["source": "today", "players": 24, "right": 150])
        XCTAssertNil(DailyGameCrowd15273.decode(from: underFloor))
        let noneSource = try JSONSerialization.data(withJSONObject: ["source": "none", "players": 0, "right": 0])
        XCTAssertNil(DailyGameCrowd15273.decode(from: noneSource))

        // Exact integer comparison before rounding: 6.96 rounds to 7.0, player got 7 -> "just under 7".
        let justUnderData = try JSONSerialization.data(withJSONObject: ["source": "today", "players": 100, "right": 696])
        let justUnder = try XCTUnwrap(DailyGameCrowd15273.decode(from: justUnderData))
        XCTAssertEqual(DailyGameCrowd15273.aheadOf(mine: 7, crowd: justUnder), 4)
        XCTAssertEqual(DailyGameCrowd15273.verdict(mine: 7, crowd: justUnder), "You beat the crowd!")
        XCTAssertEqual(DailyGameCrowd15273.averageLine(mine: 7, crowd: justUnder), "Today, people get just under 7 of 10 on average.")

        // 7.04 rounds to 7.0, player got 7 -> "just over 7" with week fallback wording.
        let justOverData = try JSONSerialization.data(withJSONObject: ["source": "week", "players": 100, "right": 704])
        let justOver = try XCTUnwrap(DailyGameCrowd15273.decode(from: justOverData))
        XCTAssertEqual(DailyGameCrowd15273.aheadOf(mine: 7, crowd: justOver), -4)
        XCTAssertEqual(DailyGameCrowd15273.verdict(mine: 7, crowd: justOver), "The crowd is ahead of you.")
        XCTAssertEqual(DailyGameCrowd15273.averageLine(mine: 7, crowd: justOver), "Over the past week, people got just over 7 of 10 on average.")

        // Exact tie: 700 / 100 == 7.
        let tie = DailyGameCrowd15273(source: .today, players: 100, right: 700)
        XCTAssertEqual(DailyGameCrowd15273.verdict(mine: 7, crowd: tie), "You tied the crowd.")
        XCTAssertEqual(DailyGameCrowd15273.averageLine(mine: 7, crowd: tie), "Today, people get 7 of 10 on average.")

        // Sender posts anonymously once per day.
        let (defaults, suite) = makeDefaults("CrowdSender")
        defer { defaults.removePersistentDomain(forName: suite) }
        let sender = DailyGameCrowdSender15273(defaults: defaults)
        let service = MockRivalsService()
        await sender.sendIfNeeded(day: "2026-12-31", right: 7, service: service)
        await sender.sendIfNeeded(day: "2026-12-31", right: 8, service: service)
        XCTAssertEqual(service.postedCounts.count, 1)
        XCTAssertEqual(service.postedCounts.first?.day, "2026-12-31")
        XCTAssertEqual(service.postedCounts.first?.right, 7)

        // rightOfFirstTen requires 10 answered tap cards.
        let edition = try makeEdition()
        XCTAssertNil(DailyGameCrowd15273.rightOfFirstTen(pack: edition.pack, answers: [1, 1, 0]))
        let tenCorrect = Array(edition.pack.cards.prefix(10)).map { Optional(DailyGameScoring12619.fullGuess($0)) }
        XCTAssertEqual(DailyGameCrowd15273.rightOfFirstTen(pack: edition.pack, answers: tenCorrect), 10)
    }

    func testBotsHeadlineRankingAndValidationParity() throws {
        let edition = try makeEdition()
        let perfect = edition.pack.cards.map { DailyGameScoring12619.fullGuess($0) }
        let missedOne = perfect.enumerated().map { idx, val in idx == 0 ? 0 : val }
        let missedThree = perfect.enumerated().map { idx, val in idx < 3 ? (val == 0 ? 1 : 0) : val }

        let data = try makeBotsJSON(
            answersList: [perfect, missedOne, missedThree],
            names: [("fable", "Fable"), ("astra", "Astra"), ("gemini", "Gemini")],
            reason: "Clear line before kickoff."
        )
        let bots = DailyGameBotGame15273.decodeList(from: data, pack: edition.pack)
        XCTAssertEqual(bots.count, 3)

        // Player beats Fable and Gemini? Build explicit scores to verify exact headline string.
        let fable = DailyGameBotGame15273(key: "fable", name: "Fable", points: 140, answers: missedOne, reasons: Array(repeating: "Solid edge.", count: 15))
        let astra = DailyGameBotGame15273(key: "astra", name: "Astra", points: 175, answers: perfect, reasons: Array(repeating: "High confidence.", count: 15))
        let gemini = DailyGameBotGame15273(key: "gemini", name: "Gemini", points: 132, answers: missedThree, reasons: Array(repeating: "Close toss-up.", count: 15))
        let trio = [fable, astra, gemini]

        XCTAssertEqual(DailyGameBotGame15273.headline(mine: 155, bots: trio), "You beat Fable and Gemini.")
        XCTAssertEqual(DailyGameBotGame15273.headline(mine: 200, bots: trio), "You beat all 3 AI bots!")
        XCTAssertEqual(DailyGameBotGame15273.headline(mine: 130, bots: trio), "The AI bots beat you today.")
        XCTAssertEqual(DailyGameBotGame15273.headline(mine: 140, bots: [fable]), "You tied Fable.")

        let ranked = DailyGameBotGame15273.rankedRows(mine: 140, bots: trio)
        XCTAssertEqual(ranked.map(\.key), ["astra", "you", "fable", "gemini"], "Ties place You ahead of tied bot")

        // Invalid bot with wrong answer length is dropped silently.
        let badData = try JSONSerialization.data(withJSONObject: [
            "bots": [["key": "bad", "name": "Bad", "answers": [0, 1], "reasons": ["", ""]]],
        ])
        XCTAssertTrue(DailyGameBotGame15273.decodeList(from: badData, pack: edition.pack).isEmpty)
    }

    func testLivePulseValidationBadgesSafeLinksAndCap() throws {
        let pulse = makeSamplePulse(day: "2026-12-31")
        let shown = pulse.displayItems
        XCTAssertEqual(shown.count, 3, "Must cap display items at 3")
        XCTAssertEqual(shown[0].badgeText, "+9 pts")
        XCTAssertEqual(shown[0].safeDestination, .event(id: 9001))
        XCTAssertEqual(shown[1].badgeText, "Closing soon")
        XCTAssertEqual(shown[1].nowDisplay, ">99%", "Must preserve >99% verbatim")
        XCTAssertEqual(shown[1].safeDestination, .market(id: 5002))
        XCTAssertEqual(shown[2].badgeText, "Settled Yes")
        XCTAssertEqual(shown[2].safeDestination, .market(id: 5003), "External href must fall back to /futures/<marketId>")

        // Empty or invalid payload fails closed to nil.
        let empty = try JSONSerialization.data(withJSONObject: ["day": "2026-12-31", "items": []])
        XCTAssertNil(DailyGameLivePulseResponse15273.decode(from: empty, fallbackDay: "2026-12-31"))
    }

    // MARK: - Simulator Layout & OCR Tests (390pt .large and .accessibility5)

    func testCrowdBotsAndLivePulseRenderCleanlyAtDefaultAndAX5() async throws {
        let edition = try makeEdition()
        let crowd = DailyGameCrowd15273(source: .today, players: 100, right: 696)
        let perfect = edition.pack.cards.map { DailyGameScoring12619.fullGuess($0) }
        let bots = [
            DailyGameBotGame15273(key: "fable", name: "Fable", points: 140, answers: perfect, reasons: Array(repeating: "Leaned on recent form.", count: 15)),
            DailyGameBotGame15273(key: "astra", name: "Astra", points: 175, answers: perfect, reasons: Array(repeating: "Strong margin in the data.", count: 15)),
            DailyGameBotGame15273(key: "gemini", name: "Gemini", points: 132, answers: perfect, reasons: Array(repeating: "Close call near even.", count: 15)),
        ]
        let pulse = makeSamplePulse(day: edition.day)

        for (size, suffix) in [(DynamicTypeSize.large, "default"), (.accessibility5, "ax5")] {
            let content = VStack(alignment: .leading, spacing: 14) {
                DailyGameCrowdCard15273(right: 7, totalCards: 15, crowd: crowd, bots: bots)
                DailyGameBotsCard15273(pack: edition.pack, mine: 155, bots: bots, initialOpenBotKey: suffix == "default" ? "fable" : nil)
                DailyGameLiveCallsPulseCard15273(pulse: pulse) { _ in }
            }
            .padding(14)
            .frame(width: 390)
            .background(Color.pageBackground)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, size)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.scenePhase, .active)

            let renderer = rendererForMeasurement(content, at: size)
            renderer.proposedSize = ProposedViewSize(width: 390, height: nil)
            renderer.scale = suffix == "ax5" ? 1.5 : 2.0
            let img = try XCTUnwrap(renderer.uiImage, "[\(suffix)] ImageRenderer produced nil image")
            if let dir = ProcessInfo.processInfo.environment["RIVALS_15273_RENDER_DIR"],
               !dir.isEmpty,
               let data = img.pngData() {
                try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
                try? data.write(to: URL(fileURLWithPath: dir).appendingPathComponent("rivals-15273-\(suffix)-390.png"))
            }
            let cg = try XCTUnwrap(img.cgImage, "[\(suffix)] Missing cgImage")
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate
            req.recognitionLanguages = ["en-US"]
            try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
            let ocr = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")

            XCTAssertTrue(ocr.contains("You got 7 of 10"), "[\(suffix)] Missing crowd score: \(ocr)")
            XCTAssertTrue(ocr.contains("You beat the crowd!"), "[\(suffix)] Missing crowd verdict: \(ocr)")
            XCTAssertTrue(ocr.contains("just under 7"), "[\(suffix)] Missing tie-safe crowd wording: \(ocr)")
            XCTAssertTrue(ocr.contains("You beat Fable and Gemini."), "[\(suffix)] Missing bots headline: \(ocr)")
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Watch your live calls tomorrow"), "[\(suffix)] Missing live pulse title: \(ocr)")
            XCTAssertTrue(ocr.contains(">99%"), "[\(suffix)] Missing >99% preservation: \(ocr)")
            XCTAssertTrue(ocr.contains("+9 pts"), "[\(suffix)] Missing +9 pts badge: \(ocr)")
            XCTAssertTrue(ocr.contains("Settled Yes"), "[\(suffix)] Missing Settled Yes badge: \(ocr)")
            XCTAssertFalse(ocr.contains("Fourth item must be capped out"), "[\(suffix)] Item 4 must be capped out")
            if suffix == "ax5" {
                XCTAssertFalse(ocr.contains("Fa-"), "AX5 bot button must stack instead of hyphenating mid-word: \(ocr)")
            }
        }
    }

    func testEmptyAndErrorResponsesHideAllThreeSurfacesSilently() async throws {
        let edition = try makeEdition()
        let service = MockRivalsService() // nil crowd, empty bots, nil pulse
        let (defaults, suite) = makeDefaults("EmptySilent")
        defer { defaults.removePersistentDomain(forName: suite) }
        let answers = edition.pack.cards.map { Optional(DailyGameScoring12619.fullGuess($0)) }
        let vm = DailyGameViewModel12619(
            tracker: DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false }),
            runClockLoop: false
        )
        vm.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished)

        let (hosted, ocr) = try await mountAndOCR(
            NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    groupStore: DailyGameGroupStore12619(defaults: defaults),
                    rivalsService15273: service,
                    crowdSender15273: DailyGameCrowdSender15273(defaults: defaults)
                )
            },
            size: .large,
            height: 1500
        )
        defer { hosted.tearDown() }

        XCTAssertFalse(ocr.localizedCaseInsensitiveContains("AI bots"), "Empty bots must hide silently: \(ocr)")
        XCTAssertFalse(ocr.localizedCaseInsensitiveContains("Watch your live calls tomorrow"), "Empty live pulse must hide silently: \(ocr)")
    }

    // MARK: - Checker #8256009808 Journey Tests

    private final class GatedRivalsService: DailyGameRivalsServiceProtocol15273, @unchecked Sendable {
        let lock = NSLock()
        var crowdByDay: [String: DailyGameCrowd15273?] = [:]
        var botsByDay: [String: [DailyGameBotGame15273]] = [:]
        var pulseByDay: [String: DailyGameLivePulseResponse15273?] = [:]
        var postedCounts: [(day: String, right: Int)] = []
        var fetchBotsCalls: [String] = []
        var fetchPulseCalls: [String] = []
        var fetchCrowdCalls: [String] = []
        var delayDay: String?
        private var continuations: [CheckedContinuation<Void, Never>] = []

        func waitIfDelayed(day: String) async {
            let shouldWait = lock.withLock { delayDay == day }
            guard shouldWait else { return }
            await withCheckedContinuation { cont in
                lock.withLock { continuations.append(cont) }
            }
        }

        func releaseAll() {
            let waiters = lock.withLock {
                let copy = continuations
                continuations.removeAll()
                delayDay = nil
                return copy
            }
            for w in waiters { w.resume() }
        }

        func fetchCrowd(day: String) async -> DailyGameCrowd15273? {
            lock.withLock { fetchCrowdCalls.append(day) }
            await waitIfDelayed(day: day)
            return lock.withLock { crowdByDay[day] ?? nil }
        }

        func postCrowdCount(day: String, right: Int) async {
            lock.withLock { postedCounts.append((day: day, right: right)) }
        }

        func fetchBots(pack: DailyGamePack12619) async -> [DailyGameBotGame15273] {
            let day = pack.id
            lock.withLock { fetchBotsCalls.append(day) }
            await waitIfDelayed(day: day)
            return lock.withLock { botsByDay[day] ?? [] }
        }

        func fetchLivePulse(dayPt: String) async -> DailyGameLivePulseResponse15273? {
            lock.withLock { fetchPulseCalls.append(dayPt) }
            await waitIfDelayed(day: dayPt)
            return lock.withLock { pulseByDay[dayPt] ?? nil }
        }
    }

    private func makeEditionForDay(_ day: String, code: String = "RV15") throws -> DailyGameEdition12619 {
        let json = """
        {
          "day": "\(day)",
          "today_day": "\(day)",
          "is_today": true,
          "edition_code": "\(code)",
          "frozen_at": "\(day)T14:00:00Z",
          "pack": {
            "id": "\(day)",
            "code": "\(code)",
            "asOf": "Thu Dec 31, 6:00 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Tap your answer."},
              {"name": "Medium", "how": "Pick the winner."},
              {"name": "Hard", "how": "Slide to the number."}
            ],
            "coinTaps": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, null, null, null, null, null],
            "topics": ["Sports", "Macro", "Weather"],
            "cards": [
              {"id":"r01","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏀","prompt":"Home team opens with a win","short":"Opener","context":"Invented line.","answer":62},
              {"id":"r02","kind":"side","flavor":"side","ours":false,"topic":"Weather","emoji":"☀️","prompt":"Clear skies at noon","short":"Clear","context":"Invented forecast.","answer":88},
              {"id":"r03","kind":"versus","flavor":"versus","ours":false,"topic":"Sports","emoji":"⚽","prompt":"Which outcome is more likely?","short":"North, or South","context":"Invented match.","options":[{"label":"North FC","short":"North","percent":72},{"label":"South FC","short":"South","percent":28}]},
              {"id":"r04","kind":"four","flavor":"four","ours":false,"topic":"Macro","emoji":"📈","prompt":"Rate holds steady","short":"Rate","context":"Invented macro.","answer":42,"options":[18,42,67,85]},
              {"id":"r05","kind":"leader","flavor":"leader","ours":false,"topic":"Sports","emoji":"⛳","prompt":"Who leads after round one?","short":"Leader","context":"Invented field.","options":[{"label":"Maya","short":"Maya","percent":55},{"label":"Devon","short":"Devon","percent":25},{"label":"Nora","short":"Nora","percent":12},{"label":"Theo","short":"Theo","percent":8}]},
              {"id":"r06","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏒","prompt":"Club reaches the final","short":"Final","context":"Invented series.","answer":60},
              {"id":"r07","kind":"four","flavor":"four","ours":false,"topic":"Macro","emoji":"🏛️","prompt":"Policy bill passes","short":"Bill","context":"Invented vote.","answer":67,"options":[18,42,67,85]},
              {"id":"r08","kind":"side","flavor":"side","ours":false,"topic":"Weather","emoji":"🌧️","prompt":"Rain arrives before dusk","short":"Rain","context":"Invented front.","answer":78},
              {"id":"r09","kind":"versus","flavor":"versus","ours":false,"topic":"Sports","emoji":"🎾","prompt":"Who wins in straight sets?","short":"East, or West","context":"Invented draw.","options":[{"label":"East Club","short":"East","percent":65},{"label":"West Club","short":"West","percent":35}]},
              {"id":"r10","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"⚾","prompt":"Early run in the first","short":"Early run","context":"Invented slate.","answer":40},
              {"id":"r11","kind":"chance","flavor":"straight","ours":false,"topic":"Macro","emoji":"💵","prompt":"Index closes above the mark","short":"Index","context":"Invented close.","answer":50},
              {"id":"r12","kind":"chance","flavor":"straight","ours":false,"topic":"Weather","emoji":"💨","prompt":"Gusts top thirty miles per hour","short":"Gusts","context":"Invented wind.","answer":32},
              {"id":"r13","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏈","prompt":"Visitor wins by two scores","short":"Visitor","context":"Invented spread.","answer":26},
              {"id":"r14","kind":"chance","flavor":"straight","ours":false,"topic":"Macro","emoji":"📊","prompt":"Quarterly growth tops forecast","short":"Growth","context":"Invented print.","answer":73},
              {"id":"r15","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🥊","prompt":"Bout reaches the final round","short":"Final round","context":"Invented card.","answer":61}
            ]
          }
        }
        """
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(json.utf8))
    }

    private func collectAXStrings(in vc: UIViewController) -> String {
        DailyGameAXTreeCall227.collectScrollAwareStrings(in: vc).joined(separator: " | ")
    }

    private func waitUntil(_ hosted: HostedWindow, timeout: TimeInterval = 2.0, _ predicate: () -> Bool) async -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            await hosted.layout(loops: 2)
            if predicate() { return true }
            try? await Task.sleep(for: .milliseconds(30))
        }
        await hosted.layout(loops: 2)
        return predicate()
    }

    func testPacificDaySwitchClearsOldCrowdBotsAndLivePulseBeforeDelayedEmptyReplies() async throws {
        let dayA = "2026-12-29"
        let dayB = "2026-12-30"
        let editionA = try makeEditionForDay(dayA, code: "DAYA")
        let editionB = try makeEditionForDay(dayB, code: "DAYB")
        let perfectA = editionA.pack.cards.map { DailyGameScoring12619.fullGuess($0) }
        let answersA = perfectA.map(Optional.init)
        let answersB = editionB.pack.cards.map { Optional(DailyGameScoring12619.fullGuess($0)) }

        let service = GatedRivalsService()
        service.crowdByDay[dayA] = DailyGameCrowd15273(source: .today, players: 120, right: 720)
        service.botsByDay[dayA] = [
            DailyGameBotGame15273(
                key: "fable",
                name: "Fable",
                points: 140,
                answers: perfectA,
                reasons: Array(repeating: "DAYA-UNIQUE-REASON", count: 15)
            ),
        ]
        service.pulseByDay[dayA] = DailyGameLivePulseResponse15273(
            day: dayA,
            frozenAt: "\(dayA)T14:00:00Z",
            checkedAt: "\(dayA)T20:00:00Z",
            items: [
                DailyGameLivePulseItem15273(
                    cardId: "r01",
                    marketId: 7701,
                    outcomeName: "North FC",
                    title: "DAYA-UNIQUE-PULSE-ITEM",
                    status: .moved,
                    frozenPercent: 50,
                    frozenDisplay: "50%",
                    nowPercent: 64,
                    nowDisplay: "64%",
                    deltaPp: 14,
                    closesAt: nil,
                    href: "/futures/7701"
                ),
            ]
        )

        let (defaults, suite) = makeDefaults("DaySwitchReset")
        defer { defaults.removePersistentDomain(forName: suite) }
        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
        let snapshotA = DailyGameReturnPing12619.CompletionSnapshot(
            dayPT: dayA,
            answers: answersA,
            timedOutIndices: [],
            stepTimes: [10, 10, 10],
            packVersion: editionA.packVersion,
            accountUserID: nil
        )
        let snapshotB = DailyGameReturnPing12619.CompletionSnapshot(
            dayPT: dayB,
            answers: answersB,
            timedOutIndices: [],
            stepTimes: [10, 10, 10],
            packVersion: editionB.packVersion,
            accountUserID: nil
        )
        tracker.saveLocalCompletion(snapshotA)

        let loaderLock = NSLock()
        var currentEdition = editionA
        let vm = DailyGameViewModel12619(
            loader: { loaderLock.withLock { currentEdition } },
            tracker: tracker,
            runClockLoop: false,
            todayDayPT: dayA
        )
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 1500)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        let host = hostForMeasurement(
            NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    groupStore: DailyGameGroupStore12619(defaults: defaults),
                    rivalsService15273: service,
                    crowdSender15273: DailyGameCrowdSender15273(defaults: defaults)
                )
            }
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)
            .frame(width: 390, height: 1500),
            at: .large
        )
        host.safeAreaRegions = []
        host.view.frame = bounds
        window.rootViewController = host
        window.makeKeyAndVisible()
        let hosted = HostedWindow(window: window, host: host)
        defer { hosted.tearDown(); service.releaseAll() }

        // 1. Load Day A finished results and confirm Day A bots + pulse appear.
        await vm.load(restoreSavedCompletion: true, expectedDayPT: dayA)
        let dayALoaded = await waitUntil(hosted, timeout: 4.0) {
            let text = collectAXStrings(in: hosted.host)
            return text.contains("DAYA-UNIQUE-PULSE-ITEM") && text.contains("Fable")
        }
        XCTAssertTrue(dayALoaded, "Day A bots and live pulse must render before switch (phase=\(vm.phase), bots=\(service.lock.withLock { service.fetchBotsCalls }), pulse=\(service.lock.withLock { service.fetchPulseCalls }))")

        // 2. Switch to Day B while delaying Day B's network replies -> Day A must vanish immediately.
        tracker.saveLocalCompletion(snapshotB)
        loaderLock.withLock { currentEdition = editionB }
        service.lock.withLock {
            service.delayDay = dayB
            service.crowdByDay[dayB] = nil
            service.botsByDay[dayB] = []
            service.pulseByDay[dayB] = nil
        }
        await vm.load(restoreSavedCompletion: true, expectedDayPT: dayB)
        await hosted.layout(loops: 4)

        let duringDelayText = collectAXStrings(in: hosted.host)
        XCTAssertFalse(duringDelayText.contains("DAYA-UNIQUE-PULSE-ITEM"), "Day A live pulse must clear immediately on Day B switch: \(duringDelayText)")
        XCTAssertFalse(duringDelayText.contains("DAYA-UNIQUE-REASON"), "Day A bot reason must clear immediately on Day B switch: \(duringDelayText)")
        XCTAssertFalse(duringDelayText.contains("You beat Fable"), "Day A bot headline must clear immediately on Day B switch: \(duringDelayText)")

        // Confirm Day B fetches actually ran (not skipped due to stale Day A bots).
        let calledDayB = await waitUntil(hosted) {
            service.lock.withLock {
                service.fetchBotsCalls.contains(dayB) && service.fetchPulseCalls.contains(dayB)
            }
        }
        XCTAssertTrue(calledDayB, "Day B switch must trigger fresh bots and live-pulse fetches")

        // 3. Release Day B's empty responses -> both surfaces stay hidden with zero Day A leakage.
        service.releaseAll()
        await hosted.layout(loops: 6)
        let afterEmptyText = collectAXStrings(in: hosted.host)
        XCTAssertFalse(afterEmptyText.contains("DAYA-UNIQUE-PULSE-ITEM"))
        XCTAssertFalse(afterEmptyText.contains("DAYA-UNIQUE-REASON"))
        XCTAssertFalse(afterEmptyText.contains("You beat Fable"))
        XCTAssertFalse(afterEmptyText.localizedCaseInsensitiveContains("Watch your live calls tomorrow"))

        // 4. Verify Day B's 10-card stop also clears Day A crowd and re-fetches Day B bots.
        vm.seedForTesting(editionB, startAtIndex: 9, answers: Array(answersB.prefix(10)), phase: .stepComplete(1), betCheckCompletedOnDevice: true)
        let crowdFetchedB = await waitUntil(hosted, timeout: 4.0) {
            service.lock.withLock { service.fetchCrowdCalls.contains(dayB) }
        }
        let stepText = collectAXStrings(in: hosted.host)
        XCTAssertFalse(stepText.contains("You beat the crowd!"), "Day A crowd must not appear on Day B step summary")
        XCTAssertTrue(crowdFetchedB, "Day B step summary must fetch Day B crowd")
    }

    func testTenthCardRevealSendsCrowdCountOnceWithoutExtraSendOnNextResumeOrReplay() async throws {
        let edition = try makeEdition()
        let day = edition.day
        let firstNine = Array(edition.pack.cards.prefix(9)).map { Optional(DailyGameScoring12619.fullGuess($0)) }
        let service = GatedRivalsService()
        service.crowdByDay[day] = DailyGameCrowd15273(source: .today, players: 80, right: 480)
        let (defaults, suite) = makeDefaults("RevealTenOnce")
        defer { defaults.removePersistentDomain(forName: suite) }
        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
        let sender = DailyGameCrowdSender15273(defaults: defaults)

        let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false, todayDayPT: day)
        vm.seedForTesting(edition, startAtIndex: 9, answers: firstNine, phase: .playingCard, betCheckCompletedOnDevice: true)

        let bounds = CGRect(x: 0, y: 0, width: 390, height: 1100)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let host = hostForMeasurement(
            NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    groupStore: DailyGameGroupStore12619(defaults: defaults),
                    rivalsService15273: service,
                    crowdSender15273: sender
                )
            }
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)
            .frame(width: 390, height: 1100),
            at: .large
        )
        host.safeAreaRegions = []
        host.view.frame = bounds
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.rootViewController = host
        window.makeKeyAndVisible()
        let hosted = HostedWindow(window: window, host: host)
        defer { hosted.tearDown() }

        // 1. Answer card 10 and stop at reveal (before tapping Next) -> 1 anonymous POST.
        let card10Right = DailyGameScoring12619.fullGuess(edition.pack.cards[9])
        vm.selectTapOption(card10Right)
        vm.lockInCurrentAnswer()
        let sentOnReveal = await waitUntil(hosted) {
            service.lock.withLock { service.postedCounts.count == 1 }
        }
        XCTAssertTrue(sentOnReveal, "Answering card 10 must send crowd count on reveal before tapping Next")
        let firstPost = service.lock.withLock { service.postedCounts }
        XCTAssertEqual(firstPost.count, 1)
        XCTAssertEqual(firstPost.first?.day, day)
        XCTAssertEqual(firstPost.first?.right, 10)

        // 2. Tap Next into stepComplete(1) -> 0 extra sends.
        vm.advanceAfterReveal()
        await hosted.layout(loops: 6)
        XCTAssertEqual(service.lock.withLock { service.postedCounts.count }, 1, "Next into step summary must not send a duplicate crowd count")

        // 3. Resume on a fresh mounted Daily view at stepComplete(1) -> 0 extra sends.
        let vmResume = DailyGameViewModel12619(tracker: tracker, runClockLoop: false, todayDayPT: day)
        vmResume.seedForTesting(edition, startAtIndex: 9, answers: vm.answers, phase: .stepComplete(1), betCheckCompletedOnDevice: true)
        let resumeHost = hostForMeasurement(
            NavigationStack {
                DailyGameView12619(
                    vm: vmResume,
                    isSignedIn: false,
                    groupStore: DailyGameGroupStore12619(defaults: defaults),
                    rivalsService15273: service,
                    crowdSender15273: DailyGameCrowdSender15273(defaults: defaults)
                )
            },
            at: .large
        )
        let resumeWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        resumeWindow.frame = bounds
        resumeHost.safeAreaRegions = []
        resumeHost.view.frame = bounds
        resumeWindow.rootViewController = resumeHost
        resumeWindow.makeKeyAndVisible()
        let resumeHosted = HostedWindow(window: resumeWindow, host: resumeHost)
        defer { resumeHosted.tearDown() }
        await resumeHosted.layout(loops: 6)
        XCTAssertEqual(service.lock.withLock { service.postedCounts.count }, 1, "Resume must not send a duplicate crowd count")

        // 4. Practice replay answering card 10 -> 0 sends (even with a clean defaults suite).
        let (replayDefaults, replaySuite) = makeDefaults("RevealTenReplay")
        defer { replayDefaults.removePersistentDomain(forName: replaySuite) }
        let replayService = GatedRivalsService()
        let vmReplay = DailyGameViewModel12619(
            tracker: DailyGameReturnPing12619(defaults: replayDefaults, deliveryAllowed: { false }),
            runClockLoop: false,
            todayDayPT: day
        )
        vmReplay.seedForTesting(
            edition,
            startAtIndex: 9,
            answers: firstNine,
            phase: .playingCard,
            betCheckCompletedOnDevice: true,
            isPracticeReplay: true
        )
        let replayHost = hostForMeasurement(
            NavigationStack {
                DailyGameView12619(
                    vm: vmReplay,
                    isSignedIn: false,
                    groupStore: DailyGameGroupStore12619(defaults: replayDefaults),
                    rivalsService15273: replayService,
                    crowdSender15273: DailyGameCrowdSender15273(defaults: replayDefaults)
                )
            },
            at: .large
        )
        let replayWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        replayWindow.frame = bounds
        replayHost.safeAreaRegions = []
        replayHost.view.frame = bounds
        replayWindow.rootViewController = replayHost
        replayWindow.makeKeyAndVisible()
        let replayHosted = HostedWindow(window: replayWindow, host: replayHost)
        defer { replayHosted.tearDown() }
        vmReplay.selectTapOption(card10Right)
        vmReplay.lockInCurrentAnswer()
        await replayHosted.layout(loops: 6)
        XCTAssertEqual(replayService.lock.withLock { replayService.postedCounts.count }, 0, "Practice replay must never send crowd count")
    }
}
