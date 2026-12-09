import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
#if canImport(Vision)
import Vision
#endif
import XCTest
@testable import Bain_Luck

/// #15300 Step 4 (Call 266) — Sports tab server totals, back-to-back paging,
/// type+id deduplication, and never drawing a short list as the whole list.
@MainActor
final class SportsTabAllGames15300Tests: XCTestCase {

    private nonisolated final class PagedSportsClient: SportsFeedProviding, @unchecked Sendable {
        private let lock = NSLock()
        private let mainResponse: FeedResponse
        private let pageHandler: @Sendable (Int, Int) throws -> FeedResponse
        private let groupedResponse: GroupedFeedResponse
        private var _backfillRequests: [(limit: Int, offset: Int)] = []

        init(
            mainResponse: FeedResponse,
            groupedResponse: GroupedFeedResponse,
            pageHandler: @escaping @Sendable (Int, Int) throws -> FeedResponse
        ) {
            self.mainResponse = mainResponse
            self.groupedResponse = groupedResponse
            self.pageHandler = pageHandler
        }

        var backfillRequests: [(limit: Int, offset: Int)] {
            lock.withLock { _backfillRequests }
        }

        nonisolated func fetchSportsFeed() async throws -> FeedResponse {
            mainResponse
        }

        nonisolated func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse {
            try await fetchSportsEventBackfill(limit: limit, offset: 0)
        }

        nonisolated func fetchSportsEventBackfill(limit: Int, offset: Int) async throws -> FeedResponse {
            lock.withLock { _backfillRequests.append((limit, offset)) }
            return try pageHandler(limit, offset)
        }

        nonisolated func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse {
            groupedResponse
        }
    }

    // MARK: - Fixtures (invented names & fixed clock)

    private static let fixedNow = Date(timeIntervalSince1970: 1_796_300_000) // Dec 2026 fixed reference

    private static func isoOffset(_ seconds: TimeInterval) -> String {
        let fmt = ISO8601DateFormatter()
        fmt.formatOptions = [.withInternetDateTime]
        return fmt.string(from: fixedNow.addingTimeInterval(seconds))
    }

    private static func makeEventJSON(
        id: Int,
        sport: String,
        sportName: String,
        status: String,
        away: String,
        home: String,
        commenceOffsetSeconds: TimeInterval,
        awayScore: Int? = nil,
        homeScore: Int? = nil
    ) -> String {
        let awayScoreJSON = awayScore.map(String.init) ?? "null"
        let homeScoreJSON = homeScore.map(String.init) ?? "null"
        let espnJSON = status == "live" ? #","espn": {"period": "Q2", "game_clock": "4:15"}"# : ""
        let commenceISO = isoOffset(commenceOffsetSeconds)
        return """
        {
          "type": "event",
          "score": \(800 - id),
          "data": {
            "id": \(id),
            "sport": "\(sport)",
            "sport_name": "\(sportName)",
            "status": "\(status)",
            "away_team": "\(away)",
            "home_team": "\(home)",
            "commence_time": "\(commenceISO)",
            "ended_at": null,
            "start_is_tbd": false,
            "away_score": \(awayScoreJSON),
            "home_score": \(homeScoreJSON),
            "away_team_data": { "abbreviation": "A\(id)", "primary_color": "#1E3A8A" },
            "home_team_data": { "abbreviation": "H\(id)", "primary_color": "#991B1B" },
            "current_odds": {
              "away_probability": 0.45,
              "home_probability": 0.55
            },
            "opening_odds": {
              "away_probability": 0.48,
              "home_probability": 0.52
            }\(espnJSON)
          }
        }
        """
    }

    private static func makeFuturesJSON(id: Int, name: String) -> String {
        """
        {
          "type": "futures",
          "score": 900,
          "data": {
            "id": \(id),
            "name": "\(name)",
            "llm_sport_category": "basketball",
            "outcome_count": 2,
            "top_outcomes": [
              { "id": 1, "name": "Northridge Hawks", "probability": 0.62, "rank": 1 },
              { "id": 2, "name": "Weston Owls", "probability": 0.38, "rank": 2 }
            ]
          }
        }
        """
    }

    nonisolated private static func decodeFeedResponse(itemsJSON: [String], total: Int, limit: Int, offset: Int, hasMore: Bool) throws -> FeedResponse {
        let raw = """
        {
          "items": [\(itemsJSON.joined(separator: ","))],
          "total": \(total),
          "limit": \(limit),
          "offset": \(offset),
          "has_more": \(hasMore ? "true" : "false")
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(FeedResponse.self, from: Data(raw.utf8))
    }

    private static func emptyGroupedResponse() throws -> GroupedFeedResponse {
        let raw = #"{"feed":[],"total":0,"limit":20,"offset":0}"#
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(GroupedFeedResponse.self, from: Data(raw.utf8))
    }

    private static func make120GamePayloads() -> [String] {
        // 10 live, 90 upcoming (+1h..+4h), 20 recent finished (-2h..-1h): all 120 visible at fixedNow.
        (1...120).map { index in
            let sportCycle = [
                ("basketball_nba", "Basketball"),
                ("icehockey_nhl", "Hockey"),
                ("americanfootball_nfl", "Football")
            ][(index - 1) % 3]
            let away = "North Club \(index)"
            let home = "South Club \(index)"
            if index <= 10 {
                return makeEventJSON(
                    id: index,
                    sport: sportCycle.0,
                    sportName: sportCycle.1,
                    status: "live",
                    away: away,
                    home: home,
                    commenceOffsetSeconds: -1800,
                    awayScore: 52,
                    homeScore: 49
                )
            } else if index <= 100 {
                return makeEventJSON(
                    id: index,
                    sport: sportCycle.0,
                    sportName: sportCycle.1,
                    status: "scheduled",
                    away: away,
                    home: home,
                    commenceOffsetSeconds: TimeInterval(3600 + index * 30)
                )
            } else {
                return makeEventJSON(
                    id: index,
                    sport: sportCycle.0,
                    sportName: sportCycle.1,
                    status: "final",
                    away: away,
                    home: home,
                    commenceOffsetSeconds: -5400,
                    awayScore: 3,
                    homeScore: 2
                )
            }
        }
    }

    private func makeIsolatedDefaults() -> UserDefaults {
        let suite = "bainluck.tests.15300.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        addTeardownBlock {
            defaults.removePersistentDomain(forName: suite)
        }
        return defaults
    }

    // MARK: - Tests

    func testBackfillPagesBackToBackUntilTotalAndDeduplicatesByTypeAndId() async throws {
        let all120 = Self.make120GamePayloads()
        // Main feed holds the first 10 live events + 1 future whose numeric id (1) matches event 1.
        let mainResponse = try Self.decodeFeedResponse(
            itemsJSON: Array(all120.prefix(10)) + [Self.makeFuturesJSON(id: 1, name: "Harbor Cup Winner")],
            total: 121,
            limit: 50,
            offset: 0,
            hasMore: true
        )
        let page0 = try Self.decodeFeedResponse(
            itemsJSON: Array(all120[0..<50]),
            total: 120,
            limit: 50,
            offset: 0,
            hasMore: true
        )
        // Page 1 simulates an edition shift repeating item 50 alongside 51..100.
        let page1 = try Self.decodeFeedResponse(
            itemsJSON: [all120[49]] + Array(all120[50..<100]),
            total: 120,
            limit: 50,
            offset: 50,
            hasMore: true
        )
        let page2 = try Self.decodeFeedResponse(
            itemsJSON: Array(all120[100..<120]),
            total: 120,
            limit: 50,
            offset: 100,
            hasMore: false
        )

        let client = PagedSportsClient(
            mainResponse: mainResponse,
            groupedResponse: try Self.emptyGroupedResponse()
        ) { _, offset in
            switch offset {
            case 0: return page0
            case 50: return page1
            case 101: return page2 // 51 items returned on page1 shifted offset by 51
            case 100: return page2
            default:
                return try Self.decodeFeedResponse(itemsJSON: [], total: 120, limit: 50, offset: offset, hasMore: false)
            }
        }

        let vm = FeedViewModel(
            client: client,
            telemetry: nil,
            clock: { Self.fixedNow },
            autoRefreshEnabled: false,
            backfillPageSize: 50
        )
        await vm.load()

        XCTAssertEqual(client.backfillRequests.map(\.offset), [0, 50, 101])
        XCTAssertEqual(vm.serverGamesTotal, 120)
        XCTAssertTrue(vm.isGamesListComplete)
        let eventItems = vm.items.filter { $0.type == "event" }
        XCTAssertEqual(eventItems.count, 120)
        XCTAssertEqual(Set(eventItems.map(\.id)).count, 120, "Duplicate across pages must collapse cleanly")
        XCTAssertEqual(vm.topMarkets.count, 1, "Futures card sharing numeric id 1 must survive alongside event 1")
        XCTAssertEqual(vm.liveNow.count + vm.upcoming.count + vm.justHappened.count, 120)
    }

    #if canImport(UIKit)
    override class func setUp() { super.setUp(); DailyGameAXTreeCall227.ensureAutomationEnabled() }

    private func exportDir() -> URL? {
        let env = ProcessInfo.processInfo.environment
        guard let raw = env["BUILDER_C_EXPORT_15300_DIR"] ?? env["TEST_RUNNER_BUILDER_C_EXPORT_15300_DIR"],
              !raw.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: raw, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    #if canImport(Vision)
    private func visibleOCRText(in image: UIImage) -> String {
        guard let cg = image.cgImage else { return "" }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .fast
        req.usesLanguageCorrection = false
        try? VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
    }
    #endif

    private func mountSportsFeedAndCaptureFooter(
        vm: FeedViewModel,
        defaults: UserDefaults,
        scrollToMatch terms: [String]
    ) async throws -> (strings: [String], ocr: String, topImage: UIImage, footerImage: UIImage) {
        let followManager = FollowManager295A(defaults: defaults)
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)

        let view = FeedView(
            viewModel: vm,
            leagueExpansionDefaults: defaults,
            sportAffinitiesOverride: ["nba": 1.0, "nhl": 1.0, "nfl": 1.0]
        )
        .environment(\.followManager295A, followManager)
        .environmentObject(pinManager)
        .environmentObject(NavigationCoordinator())
        .environment(\.colorScheme, .light)

        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let host = hostForMeasurement(view, at: .large)
        host.overrideUserInterfaceStyle = .light
        host.view.frame = bounds
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let deadline = Date().addingTimeInterval(8.0)
        while (vm.loading || vm.siblingsPending || !vm.mainAnswered), Date() < deadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
            try? await Task.sleep(for: .milliseconds(30))
        }
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat(for: UITraitCollection(traitsFrom: [
            UITraitCollection(displayScale: 2.0),
            UITraitCollection(userInterfaceStyle: .light)
        ]))
        fmt.opaque = true
        func snapshot() -> UIImage {
            UIGraphicsImageRenderer(bounds: window.bounds, format: fmt).image { ctx in
                UIColor.white.setFill()
                ctx.fill(window.bounds)
                if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                    window.layer.render(in: ctx.cgContext)
                }
            }
        }

        let topImage = snapshot()
        var footerImage = topImage
        var collected = DailyGameAXTreeCall227.strings(in: host)
        if let sv = DailyGameAXTreeCall227.firstScrollView(in: host.view),
           sv.contentSize.height > sv.bounds.height {
            var y: CGFloat = 0
            var steps = 0
            while steps < 80 {
                steps += 1
                let maxOffset = max(0, sv.contentSize.height + sv.adjustedContentInset.bottom - sv.bounds.height)
                let targetY = min(y, maxOffset)
                sv.setContentOffset(CGPoint(x: 0, y: targetY), animated: false)
                for _ in 0..<4 {
                    host.view.setNeedsLayout()
                    host.view.layoutIfNeeded()
                    RunLoop.current.run(until: Date().addingTimeInterval(0.02))
                }
                let frameImg = snapshot()
                let frameStrings = DailyGameAXTreeCall227.strings(in: host)
                for s in frameStrings where !collected.contains(s) {
                    collected.append(s)
                }
                footerImage = frameImg
                let joinedStrings = frameStrings.joined(separator: " ")
                #if canImport(Vision)
                let frameOCR = visibleOCRText(in: frameImg)
                let matched = terms.allSatisfy { frameOCR.localizedCaseInsensitiveContains($0) }
                #else
                let matched = terms.allSatisfy { joinedStrings.localizedCaseInsensitiveContains($0) }
                #endif
                if matched {
                    break
                }
                let refreshedMax = max(0, sv.contentSize.height + sv.adjustedContentInset.bottom - sv.bounds.height)
                if targetY >= refreshedMax - 1.0 && steps > 1 {
                    break
                }
                y = targetY + max(320, sv.bounds.height * 0.75)
            }
        }
        let footerOCR: String
        #if canImport(Vision)
        footerOCR = visibleOCRText(in: footerImage)
        #else
        footerOCR = ""
        #endif
        return (collected, footerOCR, topImage, footerImage)
    }

    func testFixedState120GamesOnServerDraws120OnListAt390ptOrdinarySize() async throws {
        let all120 = Self.make120GamePayloads()
        let mainResponse = try Self.decodeFeedResponse(
            itemsJSON: Array(all120.prefix(20)),
            total: 120,
            limit: 50,
            offset: 0,
            hasMore: true
        )
        let page0 = try Self.decodeFeedResponse(
            itemsJSON: Array(all120[0..<50]),
            total: 120,
            limit: 50,
            offset: 0,
            hasMore: true
        )
        let page1 = try Self.decodeFeedResponse(
            itemsJSON: Array(all120[50..<100]),
            total: 120,
            limit: 50,
            offset: 50,
            hasMore: true
        )
        let page2 = try Self.decodeFeedResponse(
            itemsJSON: Array(all120[100..<120]),
            total: 120,
            limit: 50,
            offset: 100,
            hasMore: false
        )

        let client = PagedSportsClient(
            mainResponse: mainResponse,
            groupedResponse: try Self.emptyGroupedResponse()
        ) { _, offset in
            switch offset {
            case 0: return page0
            case 50: return page1
            case 100: return page2
            default:
                return try Self.decodeFeedResponse(itemsJSON: [], total: 120, limit: 50, offset: offset, hasMore: false)
            }
        }

        let defaults = makeIsolatedDefaults()
        let vm = FeedViewModel(
            client: client,
            telemetry: nil,
            clock: { Self.fixedNow },
            autoRefreshEnabled: false,
            backfillPageSize: 50
        )

        let result = try await mountSportsFeedAndCaptureFooter(
            vm: vm,
            defaults: defaults,
            scrollToMatch: ["120 games"]
        )

        XCTAssertEqual(vm.serverGamesTotal, 120)
        XCTAssertTrue(vm.isGamesListComplete)
        XCTAssertEqual(vm.liveNow.count + vm.upcoming.count + vm.justHappened.count, 120)
        let joined = result.strings.joined(separator: " | ")
        XCTAssertTrue(
            joined.contains("That's all for Today · 120 games"),
            "Expected closing line showing all 120 games: \(joined)"
        )
        XCTAssertFalse(joined.contains("Showing "), "Complete 120-game list must not show short-list notice")
        #if canImport(Vision)
        XCTAssertTrue(
            result.ocr.contains("That's all for Today") && result.ocr.contains("120 games"),
            "Rendered footer picture missing 120-game total: \(result.ocr)"
        )
        #endif

        if let dir = exportDir() {
            if let data = result.topImage.pngData() {
                try data.write(to: dir.appendingPathComponent("15300-sports-120-top-390.png"))
            }
            if let data = result.footerImage.pngData() {
                try data.write(to: dir.appendingPathComponent("15300-sports-120-footer-390.png"))
            }
        }
    }

    func testShortListAfterPage2FailureNeverDrawsAsWholeListAt390pt() async throws {
        let all120 = Self.make120GamePayloads()
        let mainResponse = try Self.decodeFeedResponse(
            itemsJSON: Array(all120.prefix(20)),
            total: 120,
            limit: 50,
            offset: 0,
            hasMore: true
        )
        let page0 = try Self.decodeFeedResponse(
            itemsJSON: Array(all120[0..<50]),
            total: 120,
            limit: 50,
            offset: 0,
            hasMore: true
        )

        let client = PagedSportsClient(
            mainResponse: mainResponse,
            groupedResponse: try Self.emptyGroupedResponse()
        ) { _, offset in
            if offset == 0 {
                return page0
            }
            throw URLError(.cannotLoadFromNetwork)
        }

        let defaults = makeIsolatedDefaults()
        let vm = FeedViewModel(
            client: client,
            telemetry: nil,
            clock: { Self.fixedNow },
            autoRefreshEnabled: false,
            backfillPageSize: 50
        )

        let result = try await mountSportsFeedAndCaptureFooter(
            vm: vm,
            defaults: defaults,
            scrollToMatch: ["50 of 120 games"]
        )

        XCTAssertEqual(vm.serverGamesTotal, 120)
        XCTAssertFalse(vm.isGamesListComplete, "Mid-pagination failure must not mark list complete")
        XCTAssertEqual(vm.liveNow.count + vm.upcoming.count + vm.justHappened.count, 50)
        let joined = result.strings.joined(separator: " | ")
        XCTAssertFalse(joined.contains("That's all for Today"), "Short 50/120 list must never say That's all for Today: \(joined)")
        XCTAssertTrue(joined.contains("Showing 50 of 120 games"), "Short list must show partial count vs server total: \(joined)")
        #if canImport(Vision)
        XCTAssertTrue(
            result.ocr.contains("50 of 120 games"),
            "Rendered footer picture missing short-list notice: \(result.ocr)"
        )
        #endif

        if let dir = exportDir(), let data = result.footerImage.pngData() {
            try data.write(to: dir.appendingPathComponent("15300-sports-short-50-of-120-390.png"))
        }
    }

    func testShiftedDuplicateAcrossPagesReadsOnceMoreAndOnlyMarksCompleteAtAll120DistinctGames() async throws {
        let all120 = Self.make120GamePayloads()
        let mainResponse = try Self.decodeFeedResponse(
            itemsJSON: Array(all120.prefix(20)),
            total: 120,
            limit: 50,
            offset: 0,
            hasMore: true
        )
        let page0 = try Self.decodeFeedResponse(
            itemsJSON: Array(all120[0..<50]),
            total: 120,
            limit: 50,
            offset: 0,
            hasMore: true
        )
        // Page 1 repeats item 1 from page 0 and drops item 50 so 120 rows contain only 119 distinct games.
        let shiftedPage1 = try Self.decodeFeedResponse(
            itemsJSON: [all120[0]] + Array(all120[51..<100]),
            total: 120,
            limit: 50,
            offset: 50,
            hasMore: true
        )
        let page2 = try Self.decodeFeedResponse(
            itemsJSON: Array(all120[100..<120]),
            total: 120,
            limit: 50,
            offset: 100,
            hasMore: false
        )
        let cleanPage1 = try Self.decodeFeedResponse(
            itemsJSON: Array(all120[50..<100]),
            total: 120,
            limit: 50,
            offset: 50,
            hasMore: true
        )

        // 1) When the second pass still misses item 50, the list must remain incomplete (119 of 120) and render Try again.
        let stillShortClient = PagedSportsClient(
            mainResponse: mainResponse,
            groupedResponse: try Self.emptyGroupedResponse()
        ) { _, offset in
            switch offset {
            case 0: return page0
            case 50: return shiftedPage1
            case 100: return page2
            default:
                return try Self.decodeFeedResponse(itemsJSON: [], total: 120, limit: 50, offset: offset, hasMore: false)
            }
        }
        let shortVM = FeedViewModel(
            client: stillShortClient,
            telemetry: nil,
            clock: { Self.fixedNow },
            autoRefreshEnabled: false,
            backfillPageSize: 50
        )
        let shortRender = try await mountSportsFeedAndCaptureFooter(
            vm: shortVM,
            defaults: makeIsolatedDefaults(),
            scrollToMatch: ["119 of 120 games"]
        )
        XCTAssertEqual(stillShortClient.backfillRequests.map(\.offset), [0, 50, 100, 0, 50, 100])
        XCTAssertEqual(shortVM.serverGamesTotal, 120)
        XCTAssertFalse(shortVM.isGamesListComplete, "119 distinct games of 120 must never be marked complete even after 120 rows")
        let shortStrings = shortRender.strings.joined(separator: " | ")
        XCTAssertFalse(shortStrings.contains("That's all for Today"), "Short 119/120 list must never say That's all for Today: \(shortStrings)")
        XCTAssertTrue(shortStrings.contains("Showing 119 of 120 games"), "Short 119/120 list must show partial count: \(shortStrings)")

        // 2) When the second pass from offset 0 returns the missing game (#50), the merged list hits 120 distinct games and completes.
        let lock = NSLock()
        var offset50Calls = 0
        let recoveringClient = PagedSportsClient(
            mainResponse: mainResponse,
            groupedResponse: try Self.emptyGroupedResponse()
        ) { _, offset in
            switch offset {
            case 0:
                return page0
            case 50:
                lock.lock()
                offset50Calls += 1
                let callNumber = offset50Calls
                lock.unlock()
                return callNumber == 1 ? shiftedPage1 : cleanPage1
            case 100:
                return page2
            default:
                return try Self.decodeFeedResponse(itemsJSON: [], total: 120, limit: 50, offset: offset, hasMore: false)
            }
        }
        let recoveredVM = FeedViewModel(
            client: recoveringClient,
            telemetry: nil,
            clock: { Self.fixedNow },
            autoRefreshEnabled: false,
            backfillPageSize: 50
        )
        await recoveredVM.load()
        XCTAssertEqual(recoveringClient.backfillRequests.map(\.offset), [0, 50, 100, 0, 50])
        XCTAssertEqual(recoveredVM.serverGamesTotal, 120)
        XCTAssertTrue(recoveredVM.isGamesListComplete, "Recovered 120 distinct games must mark the list complete")
        XCTAssertEqual(recoveredVM.liveNow.count + recoveredVM.upcoming.count + recoveredVM.justHappened.count, 120)
    }
    #endif
}
