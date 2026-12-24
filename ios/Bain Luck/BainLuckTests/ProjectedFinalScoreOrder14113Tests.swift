import SwiftUI
import Vision
import XCTest
@testable import Bain_Luck

/// #14113 — On every game page in the iPhone app, the projected final score
/// chart sits immediately below the win probability chart with nothing between
/// them, and the redundant quarter-by-quarter score strip (`GameSegmentsView`)
/// is omitted when `ProjectedFinalPointsChartView` is shown.
@MainActor
final class ProjectedFinalScoreOrder14113Tests: XCTestCase {
    private static let exportEnvKey = "BUILDER_C_RENDER_14113_DIR"

    private final class MockClient: EventDetailProviding, @unchecked Sendable {
        struct Missing: Error {}
        let event: EventDetail
        let history: EventHistoryResponse
        let markets: GameMarketsResponse

        init(event: EventDetail, history: EventHistoryResponse, markets: GameMarketsResponse) {
            self.event = event
            self.history = history
            self.markets = markets
        }

        func fetchEvent(id: Int) async throws -> EventDetail { event }
        func fetchEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse { history }
        func fetchRelatedFutures(eventId: Int) async throws -> RelatedFuturesResponse { throw Missing() }
        func fetchTeamProgression(eventId: Int) async throws -> TeamProgressionResponse { throw Missing() }
        func fetchGameMarkets(eventId: Int) async throws -> GameMarketsResponse { markets }
        func fetchLineMovement(eventId: Int) async throws -> LineMovementResponse { throw Missing() }
    }

    private final class StubHandle: LiveStreamHandle, @unchecked Sendable {
        var callbacks: [String: [@MainActor (String) -> Void]] = [:]
        var isClosed = false
        var isConnecting = false
        func on(_ event: String, _ handler: @escaping @MainActor (String) -> Void) {
            callbacks[event, default: []].append(handler)
        }
        func close() {}
        func open() { for handler in callbacks["open"] ?? [] { handler("") } }
    }

    // MARK: - Source contract

    func testProjectedFinalSitsDirectlyUnderWinProbabilityAndOmitsRedundantSegmentStrip() throws {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Views/EventDetailView.swift")
        let source = try String(contentsOf: url, encoding: .utf8)
        let stripped = source
            .split(separator: "\n", omittingEmptySubsequences: false)
            .map { line -> String in
                guard let slashes = line.range(of: "//") else { return String(line) }
                return String(line[line.startIndex..<slashes.lowerBound])
            }
            .joined(separator: "\n")
            .filter { !$0.isWhitespace }

        let marker = "privatevarcontentView:AnyView{"
        let start = try XCTUnwrap(stripped.range(of: marker))
        let tail = stripped[start.upperBound...]
        let end = tail.range(of: "staticfuncgameMarketsHaveContent(")?.lowerBound ?? tail.endIndex
        let content = String(tail[..<end])

        let postStart = try XCTUnwrap(content.range(of: "letpostChartBlock=stackBoundary12278{"))
        let propsStart = try XCTUnwrap(content.range(of: "letpropsAndMapsBlock=stackBoundary12278{"))
        let postBlock = String(content[postStart.upperBound..<propsStart.lowerBound])

        let diff = try XCTUnwrap(postBlock.range(of: "ScoreDifferentialChartView("))
        let projected = try XCTUnwrap(postBlock.range(of: "ProjectedFinalPointsChartView("))
        let activity = try XCTUnwrap(postBlock.range(of: "GameActivityControl("))
        let deck = try XCTUnwrap(postBlock.range(of: "NFLEventCardDeckView9483("))
        let winnerQuote = try XCTUnwrap(postBlock.range(of: "FinalGameWinnerQuoteView("))
        let segments = try XCTUnwrap(postBlock.range(of: "GameSegmentsView("))

        XCTAssertLessThan(diff.upperBound, projected.lowerBound)
        XCTAssertLessThan(projected.upperBound, activity.lowerBound,
                          "Start Live Activity must follow ProjectedFinalPointsChartView")
        XCTAssertLessThan(projected.upperBound, deck.lowerBound,
                          "Game stories must follow ProjectedFinalPointsChartView")
        XCTAssertLessThan(projected.upperBound, winnerQuote.lowerBound,
                          "Winner market quote must follow ProjectedFinalPointsChartView")
        XCTAssertLessThan(projected.upperBound, segments.lowerBound,
                          "GameSegmentsView must follow ProjectedFinalPointsChartView")

        let segmentsGate = try XCTUnwrap(
            ProjectTree.conditions(wrapping: "GameSegmentsView(", in: source),
            "GameSegmentsView has no plain gate of its own, or is mounted more than once"
        )
        XCTAssertTrue(
            segmentsGate.contains("!projectionReplacesDifferential"),
            "GameSegmentsView must be omitted whenever ProjectedFinalPointsChartView replaces score differential: \(segmentsGate)"
        )
        for clause in ["(isLive||isFinished)", "event.scoreSourceUnavailable!=true"] {
            XCTAssertTrue(segmentsGate.contains(clause), "GameSegmentsView lost the condition \(clause): \(segmentsGate)")
        }
        XCTAssertTrue(
            segmentsGate.contains { $0.contains("vm.history!=nil") && $0.contains("event.boxScoreData") },
            "GameSegmentsView needs a history or a stored line score to draw: \(segmentsGate)"
        )
        XCTAssertEqual(content.components(separatedBy: "ProjectedFinalPointsChartView(").count - 1, 1)
    }

    // MARK: - Rendered NBA Live & Finished Game Pages

    func testLiveNBAGamePagePlacesProjectedFinalDirectlyBelowWinProbabilityWithoutGameSegments() async throws {
        let now = "2026-11-30T20:32:00Z".asDate!
        let (event, history, markets) = try makeNBAFixture(
            id: 1411301,
            status: "live",
            completedAt: nil,
            homeScore: 68,
            awayScore: 64,
            period: 3,
            clock: "4:12"
        )
        try await verifyGamePageOrder(
            tag: "live",
            event: event,
            history: history,
            markets: markets,
            displayAsOf: now,
            expectedTrailingMarker: "Game stories"
        )
    }

    func testFinishedNBAGamePagePlacesProjectedFinalDirectlyBelowWinProbabilityWithoutGameSegments() async throws {
        let now = "2026-11-30T22:00:00Z".asDate!
        let (event, history, markets) = try makeNBAFixture(
            id: 1411302,
            status: "completed",
            completedAt: "2026-11-30T21:30:00Z",
            homeScore: 112,
            awayScore: 105,
            period: 4,
            clock: nil
        )
        try await verifyGamePageOrder(
            tag: "finished",
            event: event,
            history: history,
            markets: markets,
            displayAsOf: now,
            expectedTrailingMarker: "Game stories"
        )
    }

    func testNonProjectionGameStillShowsGameSegments() async throws {
        let now = "2026-11-30T22:00:00Z".asDate!
        let (event, history, markets) = try makeNHLFallbackFixture(id: 1411303)
        let client = MockClient(event: event, history: history, markets: markets)
        let handle = StubHandle()
        let vm = EventDetailViewModel(eventId: event.id, client: client, makeStreamHandle: { _ in handle })
        await vm.load()
        handle.open()

        let page = NavigationStack {
            EventDetailView(eventId: event.id, viewModel: vm, displayAsOf: now)
        }
        .environmentObject(PinManager())
        .environment(\.scenePhase, .active)
        .environment(\.colorScheme, .light)

        let host = hostForMeasurement(page, at: .large)
        host.view.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        let window = UIWindow(frame: host.view.frame)
        window.rootViewController = host
        window.isHidden = false
        defer {
            vm.stopRefresh()
            window.isHidden = true
        }
        settle(host, 0.7)

        let lines = try scanLines(in: host).map(\.text)
        XCTAssertTrue(lines.contains { $0.localizedCaseInsensitiveContains("Game Segments") },
                      "NHL game without Projected final must still show Game Segments: \(lines)")
        XCTAssertFalse(lines.contains { $0.localizedCaseInsensitiveContains("Projected final") })
    }

    // MARK: - Verification Helper

    private func verifyGamePageOrder(
        tag: String,
        event: EventDetail,
        history: EventHistoryResponse,
        markets: GameMarketsResponse,
        displayAsOf: Date,
        expectedTrailingMarker: String?
    ) async throws {
        for (sizeName, size) in [("default", DynamicTypeSize.large), ("ax5", .accessibility5)] {
            let client = MockClient(event: event, history: history, markets: markets)
            let handle = StubHandle()
            let vm = EventDetailViewModel(eventId: event.id, client: client, makeStreamHandle: { _ in handle })
            await vm.load()
            handle.open()

            let page = NavigationStack {
                EventDetailView(eventId: event.id, viewModel: vm, displayAsOf: displayAsOf)
            }
            .environmentObject(PinManager())
            .environment(\.scenePhase, .active)
            .environment(\.colorScheme, .light)

            let host = hostForMeasurement(page, at: size)
            host.view.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
            let window = UIWindow(frame: host.view.frame)
            window.rootViewController = host
            window.isHidden = false
            defer {
                vm.stopRefresh()
                window.isHidden = true
            }
            settle(host, 0.7)

            let scanned = try scanLines(in: host)
            let allTexts = scanned.map(\.text)

            let winProb = try XCTUnwrap(
                findHeading("Win Probability", in: scanned),
                "\(tag)-\(sizeName): Win Probability heading missing in \(allTexts)"
            )
            let projected = try XCTUnwrap(
                findHeading("Projected final", in: scanned),
                "\(tag)-\(sizeName): Projected final heading missing in \(allTexts)"
            )

            XCTAssertLessThan(winProb.docMinY, projected.docMinY,
                              "\(tag)-\(sizeName): Win Probability must sit above Projected final")
            XCTAssertFalse(
                allTexts.contains { $0.localizedCaseInsensitiveContains("Game Segments") },
                "\(tag)-\(sizeName): Game Segments must be omitted when Projected final is shown: \(allTexts)"
            )
            if let stories = findHeading("Game stories", in: scanned) {
                XCTAssertLessThan(projected.docMinY, stories.docMinY,
                                  "\(tag)-\(sizeName): Game stories must sit below Projected final, never between Win Probability and Projected final")
            }
            if let expectedTrailingMarker {
                let trailing = try XCTUnwrap(
                    findHeading(expectedTrailingMarker, in: scanned),
                    "\(tag)-\(sizeName): expected trailing section '\(expectedTrailingMarker)' missing in \(allTexts)"
                )
                XCTAssertLessThan(projected.docMinY, trailing.docMinY,
                                  "\(tag)-\(sizeName): '\(expectedTrailingMarker)' must sit below Projected final, never between Win Probability and Projected final")
            }

            if let dir = renderExportDirectory() {
                if let scroll = pageScroll(in: host.view) {
                    if size == .large {
                        scroll.setContentOffset(CGPoint(x: 0, y: -scroll.adjustedContentInset.top), animated: false)
                        settle(host, 0.25)
                        try saveSnapshot(host, to: dir.appendingPathComponent("\(tag)-top-default.png"))
                    }
                    let maxOffset = max(0, scroll.contentSize.height - scroll.bounds.height)
                    let junctionY = min(maxOffset, max(0, projected.docMinY - (size == .large ? 250 : 290)))
                    scroll.setContentOffset(CGPoint(x: 0, y: junctionY), animated: false)
                    settle(host, 0.25)
                    try saveSnapshot(host, to: dir.appendingPathComponent("\(tag)-mid-\(sizeName).png"))
                }
            }
        }
    }

    // MARK: - Scroll & OCR Helpers

    private struct ScannedLine {
        let text: String
        let docMinY: CGFloat
    }

    private func findHeading(_ phrase: String, in scanned: [ScannedLine]) -> ScannedLine? {
        let words = phrase
            .components(separatedBy: .whitespacesAndNewlines)
            .filter { !$0.isEmpty }
        guard !words.isEmpty else { return nil }
        let normalizedTarget = words.joined(separator: " ")
        if let direct = scanned.first(where: {
            $0.text.components(separatedBy: .whitespacesAndNewlines)
                .filter { !$0.isEmpty }
                .joined(separator: " ")
                .localizedCaseInsensitiveContains(normalizedTarget)
        }) {
            return direct
        }
        let sorted = scanned.sorted { $0.docMinY < $1.docMinY }
        // Multi-word AX5 headings wrap across consecutive lines, and scrolled
        // slices insert sticky nav titles ("BOS 64 - NYK 68") at arbitrary docMinY,
        // so match the ordered words across nearby lines within 150 pt vertically.
        for idx in sorted.indices {
            var wordIdx = 0
            let first = sorted[idx]
            let firstTokens = first.text.components(separatedBy: .whitespacesAndNewlines).filter { !$0.isEmpty }
            if firstTokens.first?.localizedCaseInsensitiveCompare(words[0]) != .orderedSame &&
               !first.text.localizedCaseInsensitiveContains(words[0]) {
                continue
            }
            var cursor = idx
            while wordIdx < words.count && cursor < sorted.count {
                let candidate = sorted[cursor]
                if candidate.docMinY - first.docMinY > 150 { break }
                if candidate.text.localizedCaseInsensitiveContains(words[wordIdx]) {
                    // Advance as many contiguous words as this line covers.
                    var probe = words[wordIdx]
                    wordIdx += 1
                    while wordIdx < words.count {
                        let extended = probe + " " + words[wordIdx]
                        if candidate.text.localizedCaseInsensitiveContains(extended) {
                            probe = extended
                            wordIdx += 1
                        } else {
                            break
                        }
                    }
                }
                cursor += 1
            }
            if wordIdx == words.count {
                return first
            }
        }
        return nil
    }

    private func renderExportDirectory() -> URL? {
        let env = ProcessInfo.processInfo.environment
        let path = env["TEST_RUNNER_\(Self.exportEnvKey)"] ?? env[Self.exportEnvKey]
        guard let path, !path.isEmpty else { return nil }
        return URL(fileURLWithPath: path, isDirectory: true)
    }

    private func saveSnapshot(_ host: UIViewController, to url: URL) throws {
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        let image = UIGraphicsImageRenderer(bounds: host.view.bounds).image { _ in
            host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
        try XCTUnwrap(image.pngData()).write(to: url)
    }

    private func pageScroll(in view: UIView) -> UIScrollView? {
        var best: UIScrollView?
        func walk(_ v: UIView) {
            if let s = v as? UIScrollView, s.contentSize.height > s.bounds.height,
               s.contentSize.height > (best?.contentSize.height ?? 0) { best = s }
            v.subviews.forEach(walk)
        }
        walk(view)
        return best
    }

    private func settle(_ host: UIViewController, _ seconds: TimeInterval) {
        let until = Date().addingTimeInterval(seconds)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: min(until, Date().addingTimeInterval(0.01)))
        } while Date() < until
    }

    private func scanLines(in host: UIViewController) throws -> [ScannedLine] {
        guard let scroll = pageScroll(in: host.view) else {
            let image = UIGraphicsImageRenderer(bounds: host.view.bounds).image { _ in
                host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
            return try recognize(image).map { ScannedLine(text: $0.text, docMinY: $0.minY) }
        }
        var lines: [ScannedLine] = []
        var y: CGFloat = -scroll.adjustedContentInset.top
        var step = 0
        repeat {
            scroll.setContentOffset(CGPoint(x: 0, y: y), animated: false)
            settle(host, 0.2)
            let image = UIGraphicsImageRenderer(bounds: host.view.bounds).image { _ in
                host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
            for item in try recognize(image) {
                lines.append(ScannedLine(text: item.text, docMinY: y + item.minY))
            }
            y += scroll.bounds.height * 0.72
            step += 1
        } while y < scroll.contentSize.height && step < 25
        return lines
    }

    private func recognize(_ image: UIImage) throws -> [(text: String, minY: CGFloat)] {
        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = true
        try VNImageRequestHandler(cgImage: cg).perform([req])
        let h = image.size.height
        return (req.results ?? []).compactMap { obs in
            guard let top = obs.topCandidates(1).first else { return nil }
            let docY = (1 - obs.boundingBox.maxY) * h
            return (top.string, docY)
        }
    }

    // MARK: - Fixtures

    private func makeNBAFixture(
        id: Int,
        status: String,
        completedAt: String?,
        homeScore: Int,
        awayScore: Int,
        period: Int,
        clock: String?
    ) throws -> (EventDetail, EventHistoryResponse, GameMarketsResponse) {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase

        let completedJSON = completedAt.map { "\"\($0)\"" } ?? "null"
        let clockJSON = clock.map { "\"\($0)\"" } ?? "null"
        let qScoresHome = status == "completed" ? "[28, 29, 27, 28]" : "[24, 22, 22]"
        let qScoresAway = status == "completed" ? "[25, 24, 26, 30]" : "[22, 23, 19]"

        let eventJSON = """
        {
          "id": \(id),
          "home_team": "New York Knicks",
          "away_team": "Boston Celtics",
          "home_team_data": {"id": 1, "name": "New York Knicks", "abbreviation": "NYK", "primary_color": "#006BB6"},
          "away_team_data": {"id": 2, "name": "Boston Celtics", "abbreviation": "BOS", "primary_color": "#007A33"},
          "sport": "basketball_nba",
          "league": "NBA",
          "status": "\(status)",
          "commence_time": "2026-11-30T19:00:00Z",
          "completed_at": \(completedJSON),
          "home_score": \(homeScore),
          "away_score": \(awayScore),
          "period": \(period),
          "game_clock": \(clockJSON),
          "current_odds": {
            "home_probability": 0.62,
            "away_probability": 0.38,
            "home_rendered_percent": 62,
            "away_rendered_percent": 38
          },
          "hero_probability": 0.62,
          "hero_probability_source": "blend",
          "win_probability_sources": {
            "kalshi": {"value": 0.62, "updated_at": "2026-11-30T20:31:50Z"}
          },
          "box_score_data": {
            "home_period_scores": \(qScoresHome),
            "away_period_scores": \(qScoresAway)
          }
        }
        """

        let historyJSON = """
        {
          "event_id": \(id),
          "home_team": "New York Knicks",
          "away_team": "Boston Celtics",
          "status": "\(status)",
          "completed_at": \(completedJSON),
          "history": [
            {"timestamp": "2026-11-30T19:05:00Z", "home_probability": 0.52, "away_probability": 0.48, "projected_home_score": 112.5, "projected_away_score": 110.5},
            {"timestamp": "2026-11-30T19:45:00Z", "home_probability": 0.56, "away_probability": 0.44, "projected_home_score": 114.5, "projected_away_score": 109.5},
            {"timestamp": "2026-11-30T20:15:00Z", "home_probability": 0.62, "away_probability": 0.38, "projected_home_score": 115.5, "projected_away_score": 108.5}
          ],
          "aggregate_line": [
            {"timestamp": "2026-11-30T19:05:00Z", "home_probability": 0.52, "away_probability": 0.48},
            {"timestamp": "2026-11-30T19:45:00Z", "home_probability": 0.56, "away_probability": 0.44},
            {"timestamp": "2026-11-30T20:15:00Z", "home_probability": 0.62, "away_probability": 0.38}
          ],
          "bookmaker_history": {
            "draftkings": [
              {"timestamp": "2026-11-30T19:05:00+00:00", "home_probability": 0.52, "projected_home_score": 112.5, "projected_away_score": 110.5, "kind": "recorded", "observed_at": "2026-11-30T19:05:30.123456+00:00"},
              {"timestamp": "2026-11-30T19:45:00+00:00", "home_probability": 0.56, "projected_home_score": 114.5, "projected_away_score": 109.5, "kind": "recorded", "observed_at": "2026-11-30T19:45:30.123456+00:00"},
              {"timestamp": "2026-11-30T20:15:00+00:00", "home_probability": 0.62, "projected_home_score": 115.5, "projected_away_score": 108.5, "kind": "recorded", "observed_at": "2026-11-30T20:15:30.123456+00:00"}
            ]
          },
          "score_history": [
            {"timestamp": "2026-11-30T19:15:00+00:00", "home_score": 24, "away_score": 22},
            {"timestamp": "2026-11-30T19:50:00+00:00", "home_score": 46, "away_score": 45},
            {"timestamp": "2026-11-30T20:25:00+00:00", "home_score": \(homeScore), "away_score": \(awayScore)}
          ],
          "period_markers": [
            {"timestamp": "2026-11-30T19:10:00+00:00", "period": "1st Quarter", "source": "espn_state", "precision": "first_seen", "not_before": "2026-11-30T19:10:00+00:00"},
            {"timestamp": "2026-11-30T19:40:00+00:00", "period": "Halftime", "source": "espn_state", "precision": "boundary_observed", "not_before": "2026-11-30T19:40:00+00:00"},
            {"timestamp": "2026-11-30T20:10:00+00:00", "period": "3rd Quarter", "source": "espn_state", "precision": "boundary_observed", "not_before": "2026-11-30T20:10:00+00:00"}
          ]
        }
        """

        let marketsJSON = """
        {
          "event_id": \(id),
          "open_winner_quote": {
            "event_id": \(id),
            "market_id": 9101,
            "market_name": "Boston Celtics vs New York Knicks",
            "source": "polymarket",
            "status": "open",
            "observed_at": "2026-11-30T20:30:00Z",
            "outcomes": [
              {"outcome_id": 1, "side": "home", "name": "New York Knicks", "probability": 0.99, "observed_at": "2026-11-30T20:30:00Z"},
              {"outcome_id": 2, "side": "away", "name": "Boston Celtics", "probability": 0.01, "observed_at": "2026-11-30T20:30:00Z"}
            ]
          },
          "closed_winner_market_ids": [],
          "player_props": []
        }
        """

        return (
            try decoder.decode(EventDetail.self, from: Data(eventJSON.utf8)),
            try decoder.decode(EventHistoryResponse.self, from: Data(historyJSON.utf8)),
            try decoder.decode(GameMarketsResponse.self, from: Data(marketsJSON.utf8))
        )
    }

    private func makeNHLFallbackFixture(id: Int) throws -> (EventDetail, EventHistoryResponse, GameMarketsResponse) {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase

        let eventJSON = """
        {
          "id": \(id),
          "home_team": "New York Rangers",
          "away_team": "Boston Bruins",
          "sport": "icehockey_nhl",
          "league": "NHL",
          "status": "completed",
          "commence_time": "2026-11-30T19:00:00Z",
          "completed_at": "2026-11-30T21:30:00Z",
          "home_score": 4,
          "away_score": 2,
          "current_odds": {"home_probability": 0.72, "away_probability": 0.28, "home_rendered_percent": 72, "away_rendered_percent": 28},
          "hero_probability": 0.72,
          "hero_probability_source": "blend",
          "win_probability_sources": {"kalshi": {"value": 0.72, "updated_at": "2026-11-30T21:29:00Z"}},
          "box_score_data": {
            "home_period_scores": [1, 2, 1],
            "away_period_scores": [1, 0, 1]
          }
        }
        """
        let historyJSON = """
        {
          "event_id": \(id),
          "home_team": "New York Rangers",
          "away_team": "Boston Bruins",
          "status": "completed",
          "completed_at": "2026-11-30T21:30:00Z",
          "history": [],
          "score_history": [
            {"timestamp": "2026-11-30T19:30:00+00:00", "home_score": 1, "away_score": 1},
            {"timestamp": "2026-11-30T21:25:00+00:00", "home_score": 4, "away_score": 2}
          ]
        }
        """
        let marketsJSON = """
        {
          "event_id": \(id),
          "closed_winner_market_ids": [],
          "player_props": []
        }
        """
        return (
            try decoder.decode(EventDetail.self, from: Data(eventJSON.utf8)),
            try decoder.decode(EventHistoryResponse.self, from: Data(historyJSON.utf8)),
            try decoder.decode(GameMarketsResponse.self, from: Data(marketsJSON.utf8))
        )
    }
}
