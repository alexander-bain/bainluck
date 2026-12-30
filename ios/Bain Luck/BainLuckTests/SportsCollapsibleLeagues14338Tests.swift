import Combine
import Foundation
import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

#if os(iOS)
@MainActor
final class SportsCollapsibleLeagues14338Tests: XCTestCase {

    // MARK: - Helpers

    private nonisolated final class FakeSportsProvider14338: SportsFeedProviding, @unchecked Sendable {
        private let lock = NSLock()
        private var responses: [FeedResponse]
        private var backfillResponses: [FeedResponse]
        private var groupedResponses: [GroupedFeedResponse]
        private let backfillGate: (@Sendable (Int) async -> Void)?
        private var backfillCallCount = 0
        private var _mainCallCount = 0

        var mainCallCount: Int {
            lock.withLock { _mainCallCount }
        }

        init(
            feeds: [FeedResponse],
            backfills: [FeedResponse] = [],
            grouped: [GroupedFeedResponse] = [],
            backfillGate: (@Sendable (Int) async -> Void)? = nil
        ) {
            self.responses = feeds
            self.backfillResponses = backfills
            self.groupedResponses = grouped
            self.backfillGate = backfillGate
        }

        nonisolated func fetchSportsFeed() async throws -> FeedResponse {
            lock.lock()
            defer { lock.unlock() }
            _mainCallCount += 1
            if responses.count > 1 {
                return responses.removeFirst()
            }
            return responses[0]
        }

        nonisolated func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse {
            let callIndex: Int = lock.withLock {
                backfillCallCount += 1
                return backfillCallCount
            }
            if let backfillGate {
                await backfillGate(callIndex)
            }
            return lock.withLock {
                if backfillResponses.count > 1 {
                    return backfillResponses.removeFirst()
                }
                if let first = backfillResponses.first {
                    return first
                }
                return try! JSONDecoder().decode(
                    FeedResponse.self,
                    from: Data(#"{"items":[],"total":0,"limit":200,"offset":0,"has_more":false}"#.utf8)
                )
            }
        }

        nonisolated func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse {
            lock.lock()
            defer { lock.unlock() }
            if groupedResponses.count > 1 {
                return groupedResponses.removeFirst()
            }
            if let first = groupedResponses.first {
                return first
            }
            return try! JSONDecoder().decode(
                GroupedFeedResponse.self,
                from: Data(#"{"feed":[],"total":0,"limit":20,"offset":0}"#.utf8)
            )
        }
    }

    @MainActor
    private final class ScenePhaseController14338: ObservableObject {
        @Published var phase: ScenePhase = .active
    }

    private struct ScenePhaseHost14338<Content: View>: View {
        @ObservedObject var controller: ScenePhaseController14338
        let content: () -> Content

        var body: some View {
            content()
                .environment(\.scenePhase, controller.phase)
        }
    }

    private func pumpUntil(
        timeout: TimeInterval = 8.0,
        harness: HostedHarness14338,
        condition: () -> Bool
    ) async -> UIImage {
        let deadline = Date().addingTimeInterval(timeout)
        var img = harness.pumpAndSnapshot(loops: 4)
        while !condition(), Date() < deadline {
            try? await Task.sleep(for: .milliseconds(40))
            img = harness.pumpAndSnapshot(loops: 4)
        }
        return harness.pumpAndSnapshot(loops: 8)
    }

    private nonisolated final class AsyncGate14338: @unchecked Sendable {
        private let lock = NSLock()
        private var continuation: CheckedContinuation<Void, Never>?
        private var released = false

        func wait() async {
            let alreadyReleased = lock.withLock { released }
            if alreadyReleased { return }
            await withCheckedContinuation { cont in
                let shouldResumeNow = lock.withLock { () -> Bool in
                    if released { return true }
                    continuation = cont
                    return false
                }
                if shouldResumeNow {
                    cont.resume()
                }
            }
        }

        func release() {
            let cont: CheckedContinuation<Void, Never>? = lock.withLock {
                released = true
                let c = continuation
                continuation = nil
                return c
            }
            cont?.resume()
        }
    }

    private func makeIsolatedDefaults() -> UserDefaults {
        let suite = "bainluck.tests.14338.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        addTeardownBlock {
            defaults.removePersistentDomain(forName: suite)
        }
        return defaults
    }

    private func decodeItem(_ json: String) throws -> FeedItem {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(FeedItem.self, from: Data(json.utf8))
    }

    private func makeFeedResponse(itemsJSON: [String]) throws -> FeedResponse {
        let raw = #"{"items":[\#(itemsJSON.joined(separator: ","))],"total":\#(itemsJSON.count),"limit":50,"offset":0,"has_more":false}"#
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(FeedResponse.self, from: Data(raw.utf8))
    }

    private func makeEventJSON(
        id: Int,
        sport: String,
        sportName: String?,
        status: String,
        away: String,
        home: String,
        commenceISO: String,
        awayTeamId: Int? = nil,
        homeTeamId: Int? = nil,
        awayScore: Int? = nil,
        homeScore: Int? = nil,
        awayAbbrev: String,
        homeAbbrev: String,
        awayHex: String,
        homeHex: String,
        homeProbability: Double = 0.56
    ) -> String {
        let awayProbability = max(0.01, min(0.99, 1.0 - homeProbability))
        let sportNameJSON = sportName.map { "\"\($0)\"" } ?? "null"
        let awayIdJSON = awayTeamId.map { "\"team_id\": \($0)," } ?? ""
        let homeIdJSON = homeTeamId.map { "\"team_id\": \($0)," } ?? ""
        let awayScoreJSON = awayScore.map(String.init) ?? "null"
        let homeScoreJSON = homeScore.map(String.init) ?? "null"
        let espnBlock = status == "live"
            ? #","espn": {"period": "Q2", "game_clock": "5:12"}"#
            : ""
        return """
        {
          "type": "event",
          "score": 80,
          "data": {
            "id": \(id),
            "sport": "\(sport)",
            "sport_name": \(sportNameJSON),
            "status": "\(status)",
            "away_team": "\(away)",
            "home_team": "\(home)",
            "commence_time": "\(commenceISO)",
            "ended_at": null,
            "start_is_tbd": false,
            "away_score": \(awayScoreJSON),
            "home_score": \(homeScoreJSON),
            "away_team_data": { \(awayIdJSON) "abbreviation": "\(awayAbbrev)", "primary_color": "\(awayHex)" },
            "home_team_data": { \(homeIdJSON) "abbreviation": "\(homeAbbrev)", "primary_color": "\(homeHex)" },
            "current_odds": {
              "away_probability": \(awayProbability),
              "home_probability": \(homeProbability)
            },
            "opening_odds": {
              "away_probability": 0.48,
              "home_probability": 0.52
            }\(espnBlock)
          }
        }
        """
    }

    private func makeFuturesJSON(id: Int, name: String, category: String = "basketball", leader: String = "Boston Celtics") -> String {
        """
        {
          "type": "futures",
          "score": 90,
          "data": {
            "id": \(id),
            "name": "\(name)",
            "llm_sport_category": "\(category)",
            "outcome_count": 16,
            "top_outcomes": [
              { "id": \(id * 10 + 1), "name": "\(leader)", "probability": 0.31, "rank": 1 },
              { "id": \(id * 10 + 2), "name": "Oklahoma City Thunder", "probability": 0.24, "rank": 2 },
              { "id": \(id * 10 + 3), "name": "Denver Nuggets", "probability": 0.15, "rank": 3 }
            ]
          }
        }
        """
    }

    private struct HostedHarness14338 {
        let window: UIWindow
        let host: UIViewController
        let bounds: CGRect

        func pumpAndSnapshot(loops: Int = 8) -> UIImage {
            for _ in 0..<loops {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.main.run(until: Date().addingTimeInterval(0.03))
            }
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            fmt.opaque = true
            return UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
        }

        func tearDown() {
            host.willMove(toParent: nil)
            window.rootViewController = nil
            window.isHidden = true
        }
    }

    private func mountHarness<V: View>(
        _ view: V,
        scheme: ColorScheme,
        typeSize: DynamicTypeSize,
        width: CGFloat = 390,
        height: CGFloat = 1520
    ) -> HostedHarness14338 {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let window: UIWindow = {
            if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first {
                let win = UIWindow(windowScene: scene)
                win.frame = bounds
                return win
            }
            return UIWindow(frame: bounds)
        }()
        let uiStyle: UIUserInterfaceStyle = scheme == .dark ? .dark : .light
        window.overrideUserInterfaceStyle = uiStyle
        let wrapped = view
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, scheme)
            .environment(\.dynamicTypeSize, typeSize)
            .frame(width: width, height: height)
        let host = hostForMeasurement(wrapped, at: typeSize)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = uiStyle
        host.traitOverrides.horizontalSizeClass = .compact
        host.view.frame = bounds
        window.rootViewController = host
        window.isHidden = false
        return HostedHarness14338(window: window, host: host, bounds: bounds)
    }

    private struct OCRBox14338 {
        let text: String
        let minYPoints: CGFloat
        var minXPoints: CGFloat = 0
    }

    private func ocrBoxes(
        _ image: UIImage, canvasHeight: CGFloat, bandCount: Int = 1
    ) throws -> [OCRBox14338] {
        let cg = try XCTUnwrap(image.cgImage)
        let scale = CGFloat(cg.height) / canvasHeight
        let overlap = Int(40 * scale)
        return try (0..<bandCount).flatMap { band -> [OCRBox14338] in
            let start = cg.height * band / bandCount
            let end = cg.height * (band + 1) / bandCount
            let cropStart = max(0, start - overlap)
            let cropEnd = min(cg.height, end + overlap)
            let crop = try XCTUnwrap(cg.cropping(to: CGRect(
                x: 0, y: cropStart, width: cg.width, height: cropEnd - cropStart
            )))
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate
            req.usesLanguageCorrection = bandCount > 1
            if bandCount > 1 {
                req.recognitionLanguages = ["en-US"]
                req.customWords = ["Red Sox", "Premiership"]
            }
            try VNImageRequestHandler(cgImage: crop, options: [:]).perform([req])
            return (req.results ?? []).compactMap { obs in
                let midY = CGFloat(cropStart) + (1 - obs.boundingBox.midY) * CGFloat(crop.height)
                guard (CGFloat(start)..<CGFloat(end)).contains(midY),
                      let text = obs.topCandidates(1).first?.string else { return nil }
                let top = CGFloat(cropStart) + (1 - obs.boundingBox.maxY) * CGFloat(crop.height)
                let left = obs.boundingBox.minX * CGFloat(crop.width)
                return OCRBox14338(text: text, minYPoints: top / scale, minXPoints: left / scale)
            }
        }
    }

    private func assertBandPixelsStationary(
        _ before: UIImage,
        _ after: UIImage,
        topPoints: CGFloat,
        bandHeightPoints: CGFloat,
        canvasHeightPoints: CGFloat,
        file: StaticString = #filePath,
        line: UInt = #line
    ) throws {
        let cgBefore = try XCTUnwrap(before.cgImage, file: file, line: line)
        let cgAfter = try XCTUnwrap(after.cgImage, file: file, line: line)
        XCTAssertEqual(cgBefore.width, cgAfter.width, file: file, line: line)
        XCTAssertEqual(cgBefore.height, cgAfter.height, file: file, line: line)

        let scale = CGFloat(cgBefore.height) / canvasHeightPoints
        let y0 = max(0, Int((topPoints * scale).rounded(.down)))
        let y1 = min(cgBefore.height, Int(((topPoints + bandHeightPoints) * scale).rounded(.down)))
        let rect = CGRect(x: 0, y: y0, width: cgBefore.width, height: max(1, y1 - y0))
        let cropBefore = try XCTUnwrap(cgBefore.cropping(to: rect), file: file, line: line)
        let cropAfter = try XCTUnwrap(cgAfter.cropping(to: rect), file: file, line: line)

        let dataBefore = try XCTUnwrap(UIImage(cgImage: cropBefore).pngData(), file: file, line: line)
        let dataAfter = try XCTUnwrap(UIImage(cgImage: cropAfter).pngData(), file: file, line: line)
        XCTAssertEqual(dataBefore, dataAfter, "Rendered pixels shifted or changed count within band \(rect)", file: file, line: line)
    }

    private func renderOutDir() -> URL? {
        guard let dir = ProcessInfo.processInfo.environment["BUILDER_C_RENDER_14338_DIR"],
              !dir.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    // MARK: - 1. Rules 2-5 Table (Follows, Pins, Interests, Nothing Set, Taps, Band Order)

    func testRules2To5TableFollowsPinsInterestsNoSignalUserTapsAndBandOrder() throws {
        let sampleISO = "2026-12-03T01:00:00Z"
        let items: [FeedItem] = try [
            decodeItem(makeEventJSON(id: 101, sport: "americanfootball_nfl", sportName: "NFL", status: "scheduled", away: "Bills", home: "Chiefs", commenceISO: sampleISO, awayAbbrev: "BUF", homeAbbrev: "KC", awayHex: "#00338D", homeHex: "#E31837")),
            decodeItem(makeEventJSON(id: 102, sport: "basketball_nba", sportName: "NBA", status: "scheduled", away: "Heat", home: "Celtics", commenceISO: sampleISO, awayTeamId: 14, homeTeamId: 2, awayAbbrev: "MIA", homeAbbrev: "BOS", awayHex: "#98002E", homeHex: "#007A33")),
            decodeItem(makeEventJSON(id: 103, sport: "baseball_mlb", sportName: "MLB", status: "scheduled", away: "Yankees", home: "Red Sox", commenceISO: sampleISO, awayAbbrev: "NYY", homeAbbrev: "BOS", awayHex: "#132448", homeHex: "#BD3039")),
            decodeItem(makeEventJSON(id: 104, sport: "icehockey_nhl", sportName: "NHL", status: "scheduled", away: "Stars", home: "Bruins", commenceISO: sampleISO, awayAbbrev: "DAL", homeAbbrev: "BOS", awayHex: "#006847", homeHex: "#FFB81C")),
            decodeItem(makeEventJSON(id: 105, sport: "americanfootball_ncaaf", sportName: "NCAAF", status: "scheduled", away: "Alabama", home: "Georgia", commenceISO: sampleISO, awayAbbrev: "ALA", homeAbbrev: "UGA", awayHex: "#9E1B32", homeHex: "#BA0C2F")),
            decodeItem(makeEventJSON(id: 106, sport: "mma_mixed_martial_arts", sportName: "MMA", status: "scheduled", away: "Fighter A", home: "Fighter B", commenceISO: sampleISO, awayAbbrev: "FA", homeAbbrev: "FB", awayHex: "#111111", homeHex: "#333333")),
            decodeItem(makeEventJSON(id: 107, sport: "soccer_spl", sportName: "Premiership – Scotland", status: "scheduled", away: "Rangers", home: "Celtic", commenceISO: sampleISO, awayAbbrev: "RAN", homeAbbrev: "CEL", awayHex: "#1B458F", homeHex: "#018749")),
        ]
        // Groups in big-leagues order: NFL(0), NBA(1), MLB(2), NHL(3), NCAAF(4), Premiership-Scotland(15), MMA(20).
        let groups = SportsLeagueBands401B.grouped(items, band: .upcoming)
        XCTAssertEqual(
            groups.map(\.leagueKey),
            ["americanfootball_nfl", "basketball_nba", "baseball_mlb", "icehockey_nhl", "americanfootball_ncaaf", "soccer_spl", "mma_mixed_martial_arts"]
        )

        struct CaseRow {
            let name: String
            let follows: [FollowedSubject295A]
            let pinned: Set<Int>
            let affinities: [String: Double]
            let overrides: [String: Bool]
            let expectedOpen: [String]
            let expectedClosed: [String]
        }

        let cases: [CaseRow] = [
            CaseRow(
                name: "Nothing set -> Rule 3 opens top 5 big leagues with games",
                follows: [],
                pinned: [],
                affinities: [:],
                overrides: [:],
                expectedOpen: ["americanfootball_nfl", "basketball_nba", "baseball_mlb", "icehockey_nhl", "americanfootball_ncaaf"],
                expectedClosed: ["soccer_spl", "mma_mixed_martial_arts"]
            ),
            CaseRow(
                name: "Non-sport affinities only (Politics/Economics) still treats sports as nothing set",
                follows: [.subject(slug: "politics", name: "Politics", affinityCategory: "politics")],
                pinned: [],
                affinities: ["politics": 1.0, "economics": 0.3],
                overrides: [:],
                expectedOpen: ["americanfootball_nfl", "basketball_nba", "baseball_mlb", "icehockey_nhl", "americanfootball_ncaaf"],
                expectedClosed: ["soccer_spl", "mma_mixed_martial_arts"]
            ),
            CaseRow(
                name: "Follow team + pinned game + More / Normal open only those; Less & Hide close",
                follows: [.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba")],
                pinned: [104], // NHL pinned game
                affinities: [
                    "baseball": AffinityLevel.more.rawValue,
                    "soccer": AffinityLevel.normal.rawValue,
                    "mma": AffinityLevel.less.rawValue,
                    "nfl": AffinityLevel.hide.rawValue
                ],
                overrides: [:],
                expectedOpen: ["basketball_nba", "baseball_mlb", "icehockey_nhl", "soccer_spl"],
                expectedClosed: ["americanfootball_nfl", "americanfootball_ncaaf", "mma_mixed_martial_arts"]
            ),
            CaseRow(
                name: "Hiding one sport and turning one down closes those and leaves the first 5 of the rest open (#14346)",
                follows: [],
                pinned: [],
                affinities: ["nfl": AffinityLevel.hide.rawValue, "hockey": AffinityLevel.less.rawValue],
                overrides: [:],
                expectedOpen: ["basketball_nba", "baseball_mlb", "americanfootball_ncaaf", "soccer_spl", "mma_mixed_martial_arts"],
                expectedClosed: ["americanfootball_nfl", "icehockey_nhl"]
            ),
            CaseRow(
                name: "Followed team matched by teamId without sportKey opens its league",
                follows: [.team(slug: "celtics", teamId: 2, name: "Boston Celtics", sportKey: nil)],
                pinned: [],
                affinities: ["nba": 0.0],
                overrides: [:],
                expectedOpen: ["basketball_nba"],
                expectedClosed: ["americanfootball_nfl", "baseball_mlb", "icehockey_nhl", "americanfootball_ncaaf", "soccer_spl", "mma_mixed_martial_arts"]
            ),
            CaseRow(
                name: "League follow opens matching league",
                follows: [.league(slug: "nhl", sportKey: "icehockey_nhl", name: "NHL")],
                pinned: [],
                affinities: ["nba": 0.0],
                overrides: [:],
                expectedOpen: ["icehockey_nhl"],
                expectedClosed: ["americanfootball_nfl", "basketball_nba", "baseball_mlb", "americanfootball_ncaaf", "soccer_spl", "mma_mixed_martial_arts"]
            ),
            CaseRow(
                name: "Rule 4: reader's own taps override defaults in both directions",
                follows: [.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba")],
                pinned: [104],
                affinities: ["baseball": 1.0, "soccer": 0.3],
                overrides: [
                    "basketball_nba": false,          // collapsed even though followed
                    "mma_mixed_martial_arts": true    // expanded even though closed by default
                ],
                expectedOpen: ["baseball_mlb", "icehockey_nhl", "soccer_spl", "mma_mixed_martial_arts"],
                expectedClosed: ["americanfootball_nfl", "basketball_nba", "americanfootball_ncaaf"]
            )
        ]

        for row in cases {
            let state = SportsLeagueVisibility14338.resolvedOpenState(
                allGroupsAcrossBands: groups,
                followedSubjects: row.follows,
                pinnedEventIDs: row.pinned,
                sportAffinities: row.affinities,
                userOverrides: row.overrides
            )
            let partitioned = SportsLeagueVisibility14338.partitionedForBand(groups, openStateByLeague: state)
            XCTAssertEqual(partitioned.open.map(\.leagueKey), row.expectedOpen, "Failed open list for: \(row.name)")
            XCTAssertEqual(partitioned.closed.map(\.leagueKey), row.expectedClosed, "Failed closed list for: \(row.name)")
        }

        // Verify persistence stores keep reader taps and cached server interests across reload.
        let defaults = makeIsolatedDefaults()
        let store1 = SportsLeagueExpansionStore14338(defaults: defaults)
        store1.setExpanded(false, forLeagueKey: "BASKETBALL_NBA")
        store1.setExpanded(true, forLeagueKey: "soccer_spl")
        let store2 = SportsLeagueExpansionStore14338(defaults: defaults)
        XCTAssertEqual(store2.loadOverrides(), ["basketball_nba": false, "soccer_spl": true])

        let interestsCache = SportsInterestsCache14338(defaults: defaults)
        interestsCache.saveFromServedPreferences(["golf_pga": 1.0, "soccer": 0.3, "mma": 0.1])
        XCTAssertEqual(interestsCache.loadTileAffinities()["golf"], 1.0)
        XCTAssertEqual(interestsCache.loadTileAffinities()["soccer"], 0.3)
        XCTAssertEqual(interestsCache.loadTileAffinities()["mma"], 0.1)
    }

    // MARK: - 2. Rule 1 Closed Row Summary Format

    func testClosedRowSummaryIncludesCountAndLiveCount() throws {
        let sampleISO = "2026-12-03T01:00:00Z"
        let scotland = try decodeItem(makeEventJSON(id: 201, sport: "soccer_spl", sportName: "Premiership – Scotland", status: "scheduled", away: "Rangers", home: "Celtic", commenceISO: sampleISO, awayAbbrev: "RAN", homeAbbrev: "CEL", awayHex: "#1B458F", homeHex: "#018749"))
        let upcomingGroups = SportsLeagueBands401B.grouped([scotland], band: .upcoming)
        XCTAssertEqual(SportsLeagueVisibility14338.closedRowSummary(for: upcomingGroups[0]), "Premiership – Scotland · 1 game")

        let nhlLive1 = try decodeItem(makeEventJSON(id: 202, sport: "icehockey_nhl", sportName: "NHL", status: "live", away: "Stars", home: "Bruins", commenceISO: sampleISO, awayScore: 2, homeScore: 1, awayAbbrev: "DAL", homeAbbrev: "BOS", awayHex: "#006847", homeHex: "#FFB81C"))
        let nhlLive2 = try decodeItem(makeEventJSON(id: 203, sport: "icehockey_nhl", sportName: "NHL", status: "live", away: "Leafs", home: "Habs", commenceISO: sampleISO, awayScore: 1, homeScore: 1, awayAbbrev: "TOR", homeAbbrev: "MTL", awayHex: "#00205B", homeHex: "#AF1E2D"))
        let liveGroups = SportsLeagueBands401B.grouped([nhlLive1, nhlLive2], band: .live)
        XCTAssertEqual(SportsLeagueVisibility14338.closedRowSummary(for: liveGroups[0]), "NHL · 2 games · 2 live")
    }

    // MARK: - 3. Rule 6 & Rule 7 Refresh Stability (Live on Rendered FeedView)

    func testFeedRefreshDoesNotChangeLeagueOpenStateOrFuturesHeadingCount() async throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-02T22:00:00Z")!
        let upISO = "2026-12-03T01:00:00Z"

        let nbaJSON = makeEventJSON(id: 301, sport: "basketball_nba", sportName: "NBA", status: "scheduled", away: "Heat", home: "Celtics", commenceISO: upISO, awayTeamId: 14, homeTeamId: 2, awayAbbrev: "MIA", homeAbbrev: "BOS", awayHex: "#98002E", homeHex: "#007A33")
        let scotlandJSON = makeEventJSON(id: 302, sport: "soccer_spl", sportName: "Premiership – Scotland", status: "scheduled", away: "Rangers", home: "Celtic", commenceISO: upISO, awayAbbrev: "RAN", homeAbbrev: "CEL", awayHex: "#1B458F", homeHex: "#018749")
        let mmaNewJSON = makeEventJSON(id: 303, sport: "mma_mixed_martial_arts", sportName: "MMA", status: "scheduled", away: "Apex Alpha", home: "Apex Beta", commenceISO: upISO, awayAbbrev: "AA", homeAbbrev: "AB", awayHex: "#111111", homeHex: "#222222")

        let propLabels = ["Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot", "Golf", "Hotel"]
        let eightFutures = propLabels.enumerated().map { idx, tag in
            makeFuturesJSON(id: 901 + idx, name: "NBA Award \(tag)", leader: idx == 0 ? "Boston Celtics" : "Denver Nuggets")
        }
        let sevenFutures = Array(eightFutures.dropLast())

        let sixFutures = Array(sevenFutures.dropLast())

        let feed1 = try makeFeedResponse(itemsJSON: [nbaJSON, scotlandJSON] + eightFutures)
        // Background refresh drops the 8th futures market AND adds a brand-new MMA league.
        let feed2 = try makeFeedResponse(itemsJSON: [nbaJSON, scotlandJSON, mmaNewJSON] + sevenFutures)
        // Next background refresh drops to 6 futures with no new league above Futures.
        let feed3 = try makeFeedResponse(itemsJSON: [nbaJSON, scotlandJSON, mmaNewJSON] + sixFutures)

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba"))
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)

        let provider = FakeSportsProvider14338(feeds: [feed1, feed2, feed3])
        let vm = FeedViewModel(client: provider, telemetry: nil, clock: { now }, autoRefreshEnabled: false)

        let view = FeedView(
            viewModel: vm,
            leagueExpansionDefaults: defaults,
            sportAffinitiesOverride: ["nba": 1.0, "soccer": 0.0, "mma": 1.0]
        )
        .environment(\.followManager295A, followManager)
        .environmentObject(pinManager)
        .environmentObject(NavigationCoordinator())

        let harness = mountHarness(view, scheme: .light, typeSize: .large, width: 390, height: 1700)
        defer { harness.tearDown() }

        let beforeImg = await pumpUntil(harness: harness) {
            provider.mainCallCount >= 1 && vm.mainAnswered && !vm.siblingsPending && !vm.loading
        }
        XCTAssertGreaterThanOrEqual(provider.mainCallCount, 1)
        let beforeBoxes = try ocrBoxes(beforeImg, canvasHeight: 1700)
        let beforeText = beforeBoxes.map(\.text).joined(separator: "\n")
        XCTAssertTrue(beforeText.contains("Heat") && beforeText.contains("Celtics"), "NBA must start open: \(beforeText)")
        let celticsBefore = try XCTUnwrap(beforeBoxes.first { $0.text.contains("Celtics") }, "NBA card missing: \(beforeText)")
        let premiershipBefore = try XCTUnwrap(beforeBoxes.first { $0.text.contains("Premiership") }, "Closed league row missing: \(beforeText)")
        XCTAssertFalse(beforeText.contains("Rangers"), "Closed league games must stay hidden: \(beforeText)")
        XCTAssertFalse(beforeText.contains("NBA Award Alpha"), "Bottom Futures shelf leaves game nights under #14515 / 584:B: \(beforeText)")
        XCTAssertTrue(beforeText.contains("That's all for Today"), "Closing line missing on Today game night: \(beforeText)")

        // Trigger a background refresh (without pull-to-refresh or leaving the tab).
        // Already-drawn leagues stay open/closed, new MMA league appends closed (never dropped), and NBA stays stationary.
        _ = followManager.toggle(.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba"))
        await vm.startLoad()

        let afterImg = harness.pumpAndSnapshot(loops: 10)
        let afterBoxes = try ocrBoxes(afterImg, canvasHeight: 1700)
        let afterText = afterBoxes.map(\.text).joined(separator: "\n")
        XCTAssertTrue(afterText.contains("Heat") && afterText.contains("Celtics"), "Open NBA league must stay open on background refresh: \(afterText)")
        XCTAssertFalse(afterText.contains("Rangers"), "Closed league must stay closed on background refresh: \(afterText)")
        let premiershipAfter = try XCTUnwrap(afterBoxes.first { $0.text.contains("Premiership") }, "Premiership closed row missing after refresh: \(afterText)")
        let mmaAfter = try XCTUnwrap(afterBoxes.first { $0.text.contains("MMA") && ($0.text.contains("1 game") || $0.text.contains("1game")) }, "New post-lock league must append closed instead of being dropped: \(afterText)")
        // Vision OCR occasionally merges/splits the leading SF symbol onto `Premiership`'s box (~3.7pt top bearing)
        // when `.insetGrouped` rounds a 1-row section into a 2-row grouped card; verify <6pt alignment here plus
        // exact 0-byte pixel stationarity on the NBA card above it and on `Premiership` once section row count stabilizes.
        XCTAssertLessThan(abs(premiershipAfter.minYPoints - premiershipBefore.minYPoints), 6.0, "Closed Premiership row must hold vertical position when MMA appends below")
        XCTAssertGreaterThan(mmaAfter.minYPoints, premiershipAfter.minYPoints, "Newly appended MMA league must appear below existing Premiership row")
        XCTAssertFalse(afterText.contains("Apex Alpha"), "Brand-new league arriving mid-screen must stay closed instead of expanding into view: \(afterText)")
        XCTAssertFalse(afterText.contains("NBA Award Alpha"), "Bottom Futures shelf must stay off game nights after refresh: \(afterText)")
        let nbaCardHeight = max(40, (premiershipBefore.minYPoints - 28) - (celticsBefore.minYPoints - 18))
        try assertBandPixelsStationary(
            beforeImg,
            afterImg,
            topPoints: max(0, celticsBefore.minYPoints - 18),
            bandHeightPoints: nbaCardHeight,
            canvasHeightPoints: 1700
        )

        // Second background poll: NBA card and closed Premiership row both remain 0-byte pixel-stationary.
        await vm.startLoad()
        let afterImg3 = harness.pumpAndSnapshot(loops: 10)
        let afterBoxes3 = try ocrBoxes(afterImg3, canvasHeight: 1700)
        let afterText3 = afterBoxes3.map(\.text).joined(separator: "\n")
        XCTAssertTrue(afterText3.contains("Heat") && afterText3.contains("Celtics"), "NBA must remain open across second background poll: \(afterText3)")
        XCTAssertFalse(afterText3.contains("NBA Award Alpha"), "Bottom Futures shelf remains off game nights: \(afterText3)")
        try assertBandPixelsStationary(
            afterImg,
            afterImg3,
            topPoints: max(0, celticsBefore.minYPoints - 18),
            bandHeightPoints: nbaCardHeight,
            canvasHeightPoints: 1700
        )
        try assertBandPixelsStationary(
            afterImg,
            afterImg3,
            topPoints: premiershipAfter.minYPoints + 6,
            bandHeightPoints: 18,
            canvasHeightPoints: 1700
        )
    }

    func testBackfillGameArrivingWhileSiblingsPendingAppearsWithoutRefreshAndPostLockAppends() async throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-02T22:00:00Z")!
        let upISO = "2026-12-03T01:00:00Z"

        let nbaMainJSON = makeEventJSON(id: 801, sport: "basketball_nba", sportName: "NBA", status: "scheduled", away: "Heat", home: "Celtics", commenceISO: upISO, awayTeamId: 14, homeTeamId: 2, awayAbbrev: "MIA", homeAbbrev: "BOS", awayHex: "#98002E", homeHex: "#007A33")
        let nhlBackfillLiveJSON = makeEventJSON(id: 802, sport: "icehockey_nhl", sportName: "NHL", status: "live", away: "Stars", home: "Bruins", commenceISO: upISO, awayScore: 3, homeScore: 2, awayAbbrev: "DAL", homeAbbrev: "BOS", awayHex: "#006847", homeHex: "#FFB81C")
        let nbaBackfill2JSON = makeEventJSON(id: 803, sport: "basketball_nba", sportName: "NBA", status: "scheduled", away: "Knicks", home: "Bucks", commenceISO: "2026-12-03T02:00:00Z", awayAbbrev: "NYK", homeAbbrev: "MIL", awayHex: "#006BB6", homeHex: "#00471B")
        let nbaPostLock3JSON = makeEventJSON(id: 804, sport: "basketball_nba", sportName: "NBA", status: "scheduled", away: "Sixers", home: "Warriors", commenceISO: "2026-12-03T03:00:00Z", awayAbbrev: "PHI", homeAbbrev: "GSW", awayHex: "#006BB6", homeHex: "#1D428A")

        let mainFeed1 = try makeFeedResponse(itemsJSON: [nbaMainJSON])
        let backfill1 = try makeFeedResponse(itemsJSON: [nhlBackfillLiveJSON, nbaBackfill2JSON])
        let emptyBackfill = try makeFeedResponse(itemsJSON: [])
        let mainFeed2 = try makeFeedResponse(itemsJSON: [nbaMainJSON, nhlBackfillLiveJSON, nbaBackfill2JSON, nbaPostLock3JSON])

        let gate = AsyncGate14338()
        let provider = FakeSportsProvider14338(
            feeds: [mainFeed1, mainFeed2],
            backfills: [backfill1, emptyBackfill],
            backfillGate: { callIndex in
                if callIndex == 1 {
                    await gate.wait()
                }
            }
        )

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.league(slug: "nba", sportKey: "basketball_nba", name: "NBA"))
        _ = followManager.toggle(.league(slug: "nhl", sportKey: "icehockey_nhl", name: "NHL"))
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)

        let vm = FeedViewModel(client: provider, telemetry: nil, clock: { now }, autoRefreshEnabled: false, siblingDeadline: 5)
        let view = FeedView(
            viewModel: vm,
            leagueExpansionDefaults: defaults,
            sportAffinitiesOverride: ["nba": 1.0, "hockey": 1.0]
        )
        .environment(\.followManager295A, followManager)
        .environmentObject(pinManager)
        .environmentObject(NavigationCoordinator())

        let harness = mountHarness(view, scheme: .light, typeSize: .large, width: 390, height: 1520)
        defer {
            gate.release()
            harness.tearDown()
        }

        let midImg = await pumpUntil(harness: harness) {
            provider.mainCallCount >= 1 && vm.mainAnswered && !vm.loading
        }
        XCTAssertTrue(vm.siblingsPending, "Siblings must still be pending while backfill is gated")
        let midBoxes = try ocrBoxes(midImg, canvasHeight: 1520)
        let midText = midBoxes.map(\.text).joined(separator: "\n")
        XCTAssertTrue(midText.contains("Heat") && midText.contains("Celtics"), "Main NBA game should paint immediately: \(midText)")

        // Release backfill while on screen with zero user refresh -> live NHL + 2nd NBA game must appear without pull-to-refresh.
        gate.release()
        _ = await pumpUntil(harness: harness) {
            !vm.siblingsPending && vm.items.count >= 3
        }
        XCTAssertFalse(vm.siblingsPending)

        let postBackfillBoxes = try ocrBoxes(harness.pumpAndSnapshot(loops: 10), canvasHeight: 1520)
        let postBackfillText = postBackfillBoxes.map(\.text).joined(separator: "\n")
        XCTAssertTrue(postBackfillText.contains("Stars") && postBackfillText.contains("Bruins"), "Backfill live NHL game must appear without pull-to-refresh: \(postBackfillText)")
        XCTAssertTrue(postBackfillText.contains("Knicks") && postBackfillText.contains("Bucks"), "Backfill 2nd NBA game must appear without pull-to-refresh: \(postBackfillText)")

        // Post-lock background refresh brings a 3rd NBA game -> appended at the end of NBA below the first two.
        await vm.startLoad()
        let postLockBoxes = try ocrBoxes(harness.pumpAndSnapshot(loops: 10), canvasHeight: 1520)
        let postLockText = postLockBoxes.map(\.text).joined(separator: "\n")
        XCTAssertTrue(postLockText.contains("Sixers") && postLockText.contains("Warriors"), "Post-lock new game must not be dropped: \(postLockText)")
        let nba1Y = try XCTUnwrap(postLockBoxes.first { $0.text.contains("Celtics") }).minYPoints
        let nba2Y = try XCTUnwrap(postLockBoxes.first { $0.text.contains("Bucks") }).minYPoints
        let nba3Y = try XCTUnwrap(postLockBoxes.first { $0.text.contains("Warriors") }).minYPoints
        XCTAssertLessThan(nba1Y, nba2Y)
        XCTAssertLessThan(nba2Y, nba3Y, "New post-lock game must append below already-drawn cards in its league")
    }

    func testSportFilterChipsHoldHorizontalPositionWhenBackfillBringsNFLLater14341() async throws {
        // Reproduce Sports [Signed out]: main lands with NBA + Soccer (no NFL yet),
        // putting NFL after NBA + Soccer; ~1s later backfill brings today's NFL game,
        // which previously yanked the NFL pill ~171pt leftward across the top of the screen.
        let now = Date()
        let iso = ISO8601DateFormatter()
        let upISO = iso.string(from: now.addingTimeInterval(3600))

        let nbaJSON = makeEventJSON(
            id: 9801, sport: "basketball_nba", sportName: "NBA", status: "live",
            away: "Heat", home: "Celtics", commenceISO: upISO,
            awayScore: 54, homeScore: 58, awayAbbrev: "MIA", homeAbbrev: "BOS",
            awayHex: "#98002E", homeHex: "#007A33"
        )
        let soccerJSON = makeEventJSON(
            id: 9802, sport: "soccer_spain_la_liga", sportName: "La Liga", status: "live",
            away: "Valencia", home: "Atletico Madrid", commenceISO: upISO,
            awayScore: 1, homeScore: 1, awayAbbrev: "VAL", homeAbbrev: "ATM",
            awayHex: "#FF6600", homeHex: "#CC2222"
        )
        let nflBackfillJSON = makeEventJSON(
            id: 9803, sport: "americanfootball_nfl", sportName: "NFL", status: "scheduled",
            away: "Bills", home: "Chiefs", commenceISO: upISO,
            awayAbbrev: "BUF", homeAbbrev: "KC",
            awayHex: "#00338D", homeHex: "#E31837"
        )

        let mainFeed = try makeFeedResponse(itemsJSON: [nbaJSON, soccerJSON])
        let backfillFeed = try makeFeedResponse(itemsJSON: [nflBackfillJSON])

        let gate = AsyncGate14338()
        let provider = FakeSportsProvider14338(
            feeds: [mainFeed],
            backfills: [backfillFeed],
            backfillGate: { callIndex in
                if callIndex == 1 {
                    await gate.wait()
                }
            }
        )

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults)
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let vm = FeedViewModel(client: provider, telemetry: nil, clock: { now }, autoRefreshEnabled: false, siblingDeadline: 5)

        let view = FeedView(
            viewModel: vm,
            leagueExpansionDefaults: defaults,
            sportAffinitiesOverride: [:],
            dayRowNowOverride: now,
            dayRowCalendarOverride: .current
        )
        .environment(\.followManager295A, followManager)
        .environmentObject(pinManager)
        .environmentObject(NavigationCoordinator())

        let harness = mountHarness(view, scheme: .light, typeSize: .large, width: 390, height: 1000)
        defer {
            gate.release()
            harness.tearDown()
        }

        let midImg = await pumpUntil(harness: harness) {
            provider.mainCallCount >= 1 && vm.mainAnswered && !vm.loading
        }
        XCTAssertTrue(vm.siblingsPending)
        let midBoxes = try ocrBoxes(midImg, canvasHeight: 1000)
        let pillBandBoxesBefore = midBoxes.filter { $0.minYPoints >= 145 && $0.minYPoints <= 185 }
        let nflBefore = try XCTUnwrap(
            pillBandBoxesBefore.first { $0.text.contains("NFL") },
            "NFL pill missing before backfill in pill band: \(pillBandBoxesBefore)"
        )

        gate.release()
        _ = await pumpUntil(harness: harness) {
            !vm.siblingsPending && vm.items.contains { $0.id == "event:9803" }
        }

        let afterImg = harness.pumpAndSnapshot(loops: 10)
        let afterBoxes = try ocrBoxes(afterImg, canvasHeight: 1000)
        let pillBandBoxesAfter = afterBoxes.filter { $0.minYPoints >= 145 && $0.minYPoints <= 185 }
        let nflAfter = try XCTUnwrap(
            pillBandBoxesAfter.first { $0.text.contains("NFL") },
            "NFL pill missing after backfill in pill band: \(pillBandBoxesAfter)"
        )

        XCTAssertEqual(
            nflBefore.minXPoints,
            nflAfter.minXPoints,
            accuracy: 1.0,
            "NFL pill shifted horizontally when backfill landed (\(nflBefore.minXPoints)pt -> \(nflAfter.minXPoints)pt)"
        )
    }

    func testForegroundReturnNextDayRebuildsListsWithTodaysGames() async throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-02T22:00:00Z")!
        let day1ISO = "2026-12-03T01:00:00Z"
        let day2ISO = "2026-12-03T02:00:00Z"

        let yesterdayLive = makeEventJSON(id: 901, sport: "basketball_nba", sportName: "NBA", status: "live", away: "Lakers", home: "Suns", commenceISO: day1ISO, awayScore: 98, homeScore: 95, awayAbbrev: "LAL", homeAbbrev: "PHX", awayHex: "#552583", homeHex: "#1D1160")
        let yesterdayUpcoming = makeEventJSON(id: 902, sport: "basketball_nba", sportName: "NBA", status: "scheduled", away: "Heat", home: "Celtics", commenceISO: day1ISO, awayAbbrev: "MIA", homeAbbrev: "BOS", awayHex: "#98002E", homeHex: "#007A33")
        let todayLive = makeEventJSON(id: 951, sport: "basketball_nba", sportName: "NBA", status: "live", away: "Knicks", home: "Nets", commenceISO: day2ISO, awayScore: 40, homeScore: 38, awayAbbrev: "NYK", homeAbbrev: "BKN", awayHex: "#006BB6", homeHex: "#111111")
        let todayUpcoming = makeEventJSON(id: 952, sport: "basketball_nba", sportName: "NBA", status: "scheduled", away: "Bulls", home: "Bucks", commenceISO: day2ISO, awayAbbrev: "CHI", homeAbbrev: "MIL", awayHex: "#CE1141", homeHex: "#00471B")

        let day1Feed = try makeFeedResponse(itemsJSON: [yesterdayLive, yesterdayUpcoming])
        let day2Feed = try makeFeedResponse(itemsJSON: [todayLive, todayUpcoming])

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.league(slug: "nba", sportKey: "basketball_nba", name: "NBA"))
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)

        let provider = FakeSportsProvider14338(feeds: [day1Feed, day2Feed])
        let vm = FeedViewModel(client: provider, telemetry: nil, clock: { now }, autoRefreshEnabled: false)

        let phaseController = ScenePhaseController14338()
        let hostView = ScenePhaseHost14338(controller: phaseController) {
            FeedView(
                viewModel: vm,
                leagueExpansionDefaults: defaults,
                sportAffinitiesOverride: ["nba": 1.0]
            )
            .environment(\.followManager295A, followManager)
            .environmentObject(pinManager)
            .environmentObject(NavigationCoordinator())
        }

        let harness = mountHarness(hostView, scheme: .light, typeSize: .large, width: 390, height: 1520)
        defer { harness.tearDown() }

        let nightImg = await pumpUntil(harness: harness) {
            provider.mainCallCount >= 1 && vm.mainAnswered && !vm.siblingsPending && !vm.loading
        }
        let nightBoxes = try ocrBoxes(nightImg, canvasHeight: 1520)
        let nightText = nightBoxes.map(\.text).joined(separator: "\n")
        XCTAssertTrue(nightText.contains("Lakers") && nightText.contains("Celtics"), "Night 1 games must be visible before backgrounding: \(nightText)")

        // App goes to background overnight, then returns to foreground the next morning.
        let callsBeforeForeground = provider.mainCallCount
        phaseController.phase = .background
        _ = harness.pumpAndSnapshot(loops: 6)
        phaseController.phase = .active

        let morningImg = await pumpUntil(harness: harness) {
            provider.mainCallCount > callsBeforeForeground
                && vm.mainAnswered
                && !vm.siblingsPending
                && vm.items.contains(where: { $0.event?.id == 951 })
        }

        let morningBoxes = try ocrBoxes(morningImg, canvasHeight: 1520)
        let morningText = morningBoxes.map(\.text).joined(separator: "\n")
        XCTAssertTrue(morningText.contains("Knicks") && morningText.contains("Nets"), "Foreground return must show today's live game: \(morningText)")
        XCTAssertTrue(morningText.contains("Bulls") && morningText.contains("Bucks"), "Foreground return must show today's upcoming game: \(morningText)")
        XCTAssertFalse(morningText.contains("Lakers") || morningText.contains("Suns") || morningText.contains("Celtics") || morningText.contains("Heat"),
                       "Yesterday's departed games must not stay drawn after foreground return: \(morningText)")
    }

    func testDepartedGameIsNotDrawnWithStaleNumbersAfterExplicitRebuild() async throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-02T22:00:00Z")!
        let iso = "2026-12-03T01:00:00Z"

        let departedLiveJSON = makeEventJSON(id: 971, sport: "basketball_nba", sportName: "NBA", status: "live", away: "Clippers", home: "Kings", commenceISO: iso, awayScore: 88, homeScore: 84, awayAbbrev: "LAC", homeAbbrev: "SAC", awayHex: "#C8102E", homeHex: "#5A2D81")
        let survivingUpcomingJSON = makeEventJSON(id: 972, sport: "basketball_nba", sportName: "NBA", status: "scheduled", away: "Nuggets", home: "Spurs", commenceISO: iso, awayAbbrev: "DEN", homeAbbrev: "SAS", awayHex: "#0E2240", homeHex: "#111111")
        let survivingUpdatedJSON = makeEventJSON(id: 972, sport: "basketball_nba", sportName: "NBA", status: "live", away: "Nuggets", home: "Spurs", commenceISO: iso, awayScore: 52, homeScore: 49, awayAbbrev: "DEN", homeAbbrev: "SAS", awayHex: "#0E2240", homeHex: "#111111")

        let day1Feed = try makeFeedResponse(itemsJSON: [departedLiveJSON, survivingUpcomingJSON])
        let day2Feed = try makeFeedResponse(itemsJSON: [survivingUpdatedJSON])

        // 1. Unit check on SportsTabSessionStability14338: reset + reconcile drops departed game 971.
        let groupLive1 = SportsLeagueBands401B.grouped([try decodeItem(departedLiveJSON)], band: .live)
        let groupUp1 = SportsLeagueBands401B.grouped([try decodeItem(survivingUpcomingJSON)], band: .upcoming)
        let groupLive2 = SportsLeagueBands401B.grouped([try decodeItem(survivingUpdatedJSON)], band: .live)

        var stability = SportsTabSessionStability14338()
        stability.reconcile(
            liveGroups: groupLive1,
            upcomingGroups: groupUp1,
            justHappenedGroups: [],
            followedSubjects: [],
            pinnedEventIDs: [],
            sportAffinities: ["nba": 1.0],
            userOverrides: [:],
            freshShelfCards: [],
            freshShelfLeads: false,
            siblingsPending: false
        )
        XCTAssertEqual(stability.lockedLiveGroups.flatMap(\.items).compactMap(\.event?.id), [971])
        stability.resetForExplicitReload()
        stability.reconcile(
            liveGroups: groupLive2,
            upcomingGroups: [],
            justHappenedGroups: [],
            followedSubjects: [],
            pinnedEventIDs: [],
            sportAffinities: ["nba": 1.0],
            userOverrides: [:],
            freshShelfCards: [],
            freshShelfLeads: false,
            siblingsPending: false
        )
        XCTAssertEqual(stability.lockedLiveGroups.flatMap(\.items).compactMap(\.event?.id), [972])
        XCTAssertTrue(stability.lockedUpcomingGroups.isEmpty)

        // 2. End-to-end rendered FeedView check: foreground return discards game 971 and its stale 88-84 score.
        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.league(slug: "nba", sportKey: "basketball_nba", name: "NBA"))
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)

        let provider = FakeSportsProvider14338(feeds: [day1Feed, day2Feed])
        let vm = FeedViewModel(client: provider, telemetry: nil, clock: { now }, autoRefreshEnabled: false)

        let phaseController = ScenePhaseController14338()
        let hostView = ScenePhaseHost14338(controller: phaseController) {
            FeedView(
                viewModel: vm,
                leagueExpansionDefaults: defaults,
                sportAffinitiesOverride: ["nba": 1.0]
            )
            .environment(\.followManager295A, followManager)
            .environmentObject(pinManager)
            .environmentObject(NavigationCoordinator())
        }

        let harness = mountHarness(hostView, scheme: .light, typeSize: .large, width: 390, height: 1520)
        defer { harness.tearDown() }

        let beforeImg = await pumpUntil(harness: harness) {
            provider.mainCallCount >= 1 && vm.mainAnswered && !vm.siblingsPending && !vm.loading
        }
        let beforeText = try ocrBoxes(beforeImg, canvasHeight: 1520).map(\.text).joined(separator: "\n")
        XCTAssertTrue(beforeText.contains("Clippers") && beforeText.contains("Kings"), "Initial departed game should be visible before reload: \(beforeText)")

        let callsBeforeForeground = provider.mainCallCount
        phaseController.phase = .background
        _ = harness.pumpAndSnapshot(loops: 6)
        phaseController.phase = .active

        let afterImg = await pumpUntil(harness: harness) {
            provider.mainCallCount > callsBeforeForeground
                && vm.mainAnswered
                && !vm.siblingsPending
                && !vm.items.contains(where: { $0.event?.id == 971 })
                && vm.items.contains(where: { $0.event?.id == 972 })
        }
        let afterText = try ocrBoxes(afterImg, canvasHeight: 1520).map(\.text).joined(separator: "\n")
        XCTAssertTrue(afterText.contains("Nuggets") && afterText.contains("Spurs"), "Surviving updated game must render: \(afterText)")
        XCTAssertFalse(afterText.contains("Clippers") || afterText.contains("Kings") || afterText.contains("88") || afterText.contains("84"),
                       "Departed game must not keep rendering with stale numbers after explicit rebuild: \(afterText)")
    }

    // MARK: - 4. Rendered 390pt Proofs (3 Open + Closed in .large/.xxxLarge, Nothing Set Top-5 Open)

    func testRendered390ThreeOpenLeaguesAndNothingSetDefaultOpenLightDark() async throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-02T22:00:00Z")!
        let upISO = "2026-12-03T01:00:00Z"

        let sevenLeagueItems: [String] = [
            makeEventJSON(id: 401, sport: "americanfootball_nfl", sportName: "NFL", status: "scheduled", away: "Bills", home: "Chiefs", commenceISO: upISO, awayAbbrev: "BUF", homeAbbrev: "KC", awayHex: "#00338D", homeHex: "#E31837"),
            makeEventJSON(id: 402, sport: "basketball_nba", sportName: "NBA", status: "scheduled", away: "Heat", home: "Celtics", commenceISO: upISO, awayTeamId: 14, homeTeamId: 2, awayAbbrev: "MIA", homeAbbrev: "BOS", awayHex: "#98002E", homeHex: "#007A33"),
            makeEventJSON(id: 403, sport: "baseball_mlb", sportName: "MLB", status: "scheduled", away: "Yankees", home: "Red Sox", commenceISO: upISO, awayAbbrev: "NYY", homeAbbrev: "BOS", awayHex: "#132448", homeHex: "#BD3039"),
            makeEventJSON(id: 404, sport: "icehockey_nhl", sportName: "NHL", status: "scheduled", away: "Stars", home: "Bruins", commenceISO: upISO, awayAbbrev: "DAL", homeAbbrev: "BOS", awayHex: "#006847", homeHex: "#FFB81C"),
            makeEventJSON(id: 405, sport: "americanfootball_ncaaf", sportName: "NCAAF", status: "scheduled", away: "Alabama", home: "Georgia", commenceISO: upISO, awayAbbrev: "ALA", homeAbbrev: "UGA", awayHex: "#9E1B32", homeHex: "#BA0C2F"),
            makeEventJSON(id: 406, sport: "basketball_ncaab", sportName: "NCAAB", status: "scheduled", away: "Duke", home: "Kansas", commenceISO: upISO, awayAbbrev: "DUKE", homeAbbrev: "KU", awayHex: "#003087", homeHex: "#0051BA"),
            makeEventJSON(id: 407, sport: "soccer_spl", sportName: "Premiership – Scotland", status: "scheduled", away: "Rangers", home: "Celtic", commenceISO: upISO, awayAbbrev: "RAN", homeAbbrev: "CEL", awayHex: "#1B458F", homeHex: "#018749"),
        ]
        let feed = try makeFeedResponse(itemsJSON: sevenLeagueItems)
        let outDir = renderOutDir()

        // Scenario A: 3 open leagues (NBA follow + MLB Normal + NHL pin), 4 closed leagues.
        let defaultsA = makeIsolatedDefaults()
        let followA = FollowManager295A(defaults: defaultsA)
        _ = followA.toggle(.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba"))
        let pinA = PinManager(defaults: defaultsA, allowLegacyGuestPins: false)
        pinA.togglePin(type: "event", id: 404)

        let affinitiesA: [String: Double] = [
            "baseball": AffinityLevel.normal.rawValue,
            "nfl": AffinityLevel.hide.rawValue,
            "college_football": AffinityLevel.less.rawValue,
            "college_basketball": AffinityLevel.hide.rawValue,
            "soccer": AffinityLevel.hide.rawValue
        ]

        let scenarioASizes: [(label: String, typeSize: DynamicTypeSize, height: CGFloat, scheme: ColorScheme)] = [
            ("after-14338-three-open-large-light-390.png", .large, 1660, .light),
            ("after-14338-three-open-large-dark-390.png", .large, 1660, .dark),
            ("after-14338-three-open-xxxLarge-light-390.png", .xxxLarge, 2440, .light),
            ("after-14338-three-open-xxxLarge-dark-390.png", .xxxLarge, 2440, .dark),
        ]

        for cfg in scenarioASizes {
            let vm = FeedViewModel(client: FakeSportsProvider14338(feeds: [feed]), telemetry: nil, clock: { now }, autoRefreshEnabled: false)
            await vm.startLoad()
            let view = FeedView(viewModel: vm, leagueExpansionDefaults: defaultsA, sportAffinitiesOverride: affinitiesA)
                .environment(\.followManager295A, followA)
                .environmentObject(pinA)
                .environmentObject(NavigationCoordinator())

            let harness = mountHarness(view, scheme: cfg.scheme, typeSize: cfg.typeSize, width: 390, height: cfg.height)
            let img = harness.pumpAndSnapshot(loops: 10)
            harness.tearDown()

            // A tall render makes the full-screen OCR lose smaller row labels.
            let bands = cfg.typeSize == .xxxLarge ? 3 : 1
            let boxes = try ocrBoxes(img, canvasHeight: cfg.height, bandCount: bands)
            let text = boxes.map(\.text).joined(separator: "\n")
            XCTAssertFalse(text.contains("…"), "Unexpected ellipsis in \(cfg.label): \(text)")

            // Note: pinned NHL game also renders in top Pinned section, while NBA & MLB appear in Upcoming open leagues.
            XCTAssertTrue(text.contains("Heat") && text.contains("Celtics"), "Missing open NBA game in \(cfg.label): \(text)")
            XCTAssertTrue(text.contains("Yankees") && text.contains("Red Sox"), "Missing open MLB game in \(cfg.label): \(text)")
            XCTAssertTrue(text.contains("Stars") && text.contains("Bruins"), "Missing open NHL game in \(cfg.label): \(text)")

            // Closed league games stay hidden; closed 1-line summaries render below open leagues.
            XCTAssertFalse(text.contains("Bills"), "Closed NFL game leaked in \(cfg.label): \(text)")
            XCTAssertFalse(text.contains("Alabama"), "Closed NCAAF game leaked in \(cfg.label): \(text)")
            XCTAssertFalse(text.contains("Duke"), "Closed NCAAB game leaked in \(cfg.label): \(text)")
            XCTAssertFalse(text.contains("Rangers"), "Closed Premiership game leaked in \(cfg.label): \(text)")

            let nflClosed = try XCTUnwrap(boxes.first { $0.text.contains("NFL") && ($0.text.contains("1 game") || $0.text.contains("1 aame") || $0.text.contains("1game")) }, "Missing closed NFL row in \(cfg.label): \(text)")
            let scotlandClosed = try XCTUnwrap(boxes.first { $0.text.contains("Premiership") && $0.text.contains("1 game") }, "Missing closed Premiership row in \(cfg.label): \(text)")
            let mlbGameBox = try XCTUnwrap(boxes.first { $0.text.contains("Yankees") }, "Missing open MLB card in \(cfg.label): \(text)")
            XCTAssertGreaterThan(nflClosed.minYPoints, mlbGameBox.minYPoints, "Open leagues must appear above closed ones in \(cfg.label)")
            XCTAssertGreaterThan(scotlandClosed.minYPoints, nflClosed.minYPoints, "Closed leagues must keep big-leagues order in \(cfg.label)")

            if let outDir, let png = img.pngData() {
                try png.write(to: outDir.appendingPathComponent(cfg.label), options: .atomic)
            }
        }

        // Scenario B: Nothing set -> first 5 big leagues open (NFL, NBA, MLB, NHL, NCAAF), 6th-7th closed.
        let defaultsB = makeIsolatedDefaults()
        let followB = FollowManager295A(defaults: defaultsB)
        let pinB = PinManager(defaults: defaultsB, allowLegacyGuestPins: false)

        for (label, scheme) in [
            ("after-14338-nothing-set-large-light-390.png", ColorScheme.light),
            ("after-14338-nothing-set-large-dark-390.png", ColorScheme.dark),
        ] {
            let vm = FeedViewModel(client: FakeSportsProvider14338(feeds: [feed]), telemetry: nil, clock: { now }, autoRefreshEnabled: false)
            await vm.startLoad()
            let view = FeedView(viewModel: vm, leagueExpansionDefaults: defaultsB, sportAffinitiesOverride: [:])
                .environment(\.followManager295A, followB)
                .environmentObject(pinB)
                .environmentObject(NavigationCoordinator())

            let harness = mountHarness(view, scheme: scheme, typeSize: .large, width: 390, height: 1850)
            let img = harness.pumpAndSnapshot(loops: 10)
            harness.tearDown()

            let boxes = try ocrBoxes(img, canvasHeight: 1850)
            let text = boxes.map(\.text).joined(separator: "\n")
            XCTAssertFalse(text.contains("…"), "Unexpected ellipsis in \(label): \(text)")

            for openTeam in ["Bills", "Celtics", "Yankees", "Bruins", "Alabama"] {
                XCTAssertTrue(text.contains(openTeam), "Top-5 default league team '\(openTeam)' missing in \(label): \(text)")
            }
            XCTAssertFalse(text.contains("Duke"), "6th league (NCAAB) must start closed when nothing is set in \(label): \(text)")
            XCTAssertFalse(text.contains("Rangers"), "7th league (Premiership) must start closed when nothing is set in \(label): \(text)")
            XCTAssertTrue(boxes.contains { $0.text.contains("NCAAB") && $0.text.contains("1 game") }, "Missing closed NCAAB 1-line row in \(label): \(text)")
            XCTAssertTrue(boxes.contains { $0.text.contains("Premiership") && $0.text.contains("1 game") }, "Missing closed Premiership 1-line row in \(label): \(text)")

            if let outDir, let png = img.pngData() {
                try png.write(to: outDir.appendingPathComponent(label), options: .atomic)
            }
        }
    }

    // MARK: - 5. Round Two Hold-Still Guards (#14341)

    func testSearchFooterHoldsVerticalPositionWhenWave2BackfillLands14341() async throws {
        let now = Date()
        let iso = ISO8601DateFormatter()
        let upISO = iso.string(from: now.addingTimeInterval(3600))

        let nbaJSON = makeEventJSON(
            id: 9811, sport: "basketball_nba", sportName: "NBA", status: "scheduled",
            away: "Heat", home: "Celtics", commenceISO: upISO,
            awayAbbrev: "MIA", homeAbbrev: "BOS",
            awayHex: "#98002E", homeHex: "#007A33"
        )
        let nflOpenJSON = makeEventJSON(
            id: 9812, sport: "americanfootball_nfl", sportName: "NFL", status: "scheduled",
            away: "Dolphins", home: "Jets", commenceISO: upISO,
            awayAbbrev: "MIA", homeAbbrev: "NYJ",
            awayHex: "#008E97", homeHex: "#125740"
        )
        let nflClosedBackfillJSON = makeEventJSON(
            id: 9813, sport: "americanfootball_nfl", sportName: "NFL", status: "scheduled",
            away: "Bills", home: "Chiefs", commenceISO: upISO,
            awayAbbrev: "BUF", homeAbbrev: "KC",
            awayHex: "#00338D", homeHex: "#E31837"
        )

        let mainFeed = try makeFeedResponse(itemsJSON: [nbaJSON, nflOpenJSON])
        let backfillFeed = try makeFeedResponse(itemsJSON: [nflClosedBackfillJSON])

        let gate = AsyncGate14338()
        let provider = FakeSportsProvider14338(
            feeds: [mainFeed],
            backfills: [backfillFeed],
            backfillGate: { callIndex in
                if callIndex == 1 {
                    await gate.wait()
                }
            }
        )

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.league(slug: "nba", sportKey: "basketball_nba", name: "NBA"))
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let vm = FeedViewModel(client: provider, telemetry: nil, clock: { now }, autoRefreshEnabled: false, siblingDeadline: 5)

        let view = FeedView(
            viewModel: vm,
            leagueExpansionDefaults: defaults,
            sportAffinitiesOverride: ["nba": 1.0],
            dayRowNowOverride: now,
            dayRowCalendarOverride: .current
        )
        .environment(\.followManager295A, followManager)
        .environmentObject(pinManager)
        .environmentObject(NavigationCoordinator())

        let harness = mountHarness(view, scheme: .light, typeSize: .large, width: 390, height: 1000)
        defer {
            gate.release()
            harness.tearDown()
        }

        let midImg = await pumpUntil(harness: harness) {
            provider.mainCallCount >= 1 && vm.mainAnswered && !vm.loading
        }
        _ = harness.pumpAndSnapshot(loops: 4)
        XCTAssertTrue(vm.siblingsPending)
        let axSearchBefore = try XCTUnwrap(
            DailyGameAXTreeCall227.element(in: harness.host, matchingLabel: { $0.contains("Search any team") }),
            "Missing Search AX element before Wave 2"
        ).accessibilityFrame.minY

        gate.release()
        _ = await pumpUntil(harness: harness) {
            !vm.siblingsPending && vm.items.contains { $0.id == "event:9813" }
        }

        let afterImg = harness.pumpAndSnapshot(loops: 10)
        try FileManager.default.createDirectory(atPath: "/tmp/renders-14341-sports", withIntermediateDirectories: true)
        if let beforeData = midImg.pngData() {
            try beforeData.write(to: URL(fileURLWithPath: "/tmp/renders-14341-sports/before-14341-wave2-footer-390.png"), options: .atomic)
        }
        if let afterData = afterImg.pngData() {
            try afterData.write(to: URL(fileURLWithPath: "/tmp/renders-14341-sports/after-14341-wave2-footer-390.png"), options: .atomic)
        }
        let afterBoxes = try ocrBoxes(afterImg, canvasHeight: 1000)
        let afterText = afterBoxes.map(\.text).joined(separator: "\n")
        XCTAssertTrue(afterText.contains("That's all for"), "Closing line missing after Wave 2: \(afterText)")
        let axSearchAfter = try XCTUnwrap(
            DailyGameAXTreeCall227.element(in: harness.host, matchingLabel: { $0.contains("Search any team") }),
            "Missing Search AX element after Wave 2"
        ).accessibilityFrame.minY
        _ = midImg
        XCTAssertEqual(
            axSearchAfter,
            axSearchBefore,
            accuracy: 0.5,
            "Search footer row shifted vertically when Wave 2 backfill completed (\(axSearchBefore)pt -> \(axSearchAfter)pt)"
        )
    }

    func testBackgroundReturnHoldsFilterPillsAndSectionsStillWhenSurvivingGamesStay14341() async throws {
        let now = Date()
        let iso = ISO8601DateFormatter()
        let upISO = iso.string(from: now.addingTimeInterval(3600))

        let soccerJSON = makeEventJSON(
            id: 9821, sport: "soccer_spain_la_liga", sportName: "La Liga", status: "scheduled",
            away: "Valencia", home: "Atletico Madrid", commenceISO: upISO,
            awayAbbrev: "VAL", homeAbbrev: "ATM",
            awayHex: "#FF6600", homeHex: "#CC2222"
        )
        let mlbJSON = makeEventJSON(
            id: 9822, sport: "baseball_mlb", sportName: "MLB", status: "scheduled",
            away: "Yankees", home: "Red Sox", commenceISO: upISO,
            awayAbbrev: "NYY", homeAbbrev: "BOS",
            awayHex: "#0C2340", homeHex: "#BD3039"
        )
        let nflJSON = makeEventJSON(
            id: 9823, sport: "americanfootball_nfl", sportName: "NFL", status: "scheduled",
            away: "Bills", home: "Chiefs", commenceISO: upISO,
            awayAbbrev: "BUF", homeAbbrev: "KC",
            awayHex: "#00338D", homeHex: "#E31837"
        )
        let nflUpdatedJSON = makeEventJSON(
            id: 9823, sport: "americanfootball_nfl", sportName: "NFL", status: "scheduled",
            away: "Bills", home: "Chiefs", commenceISO: upISO,
            awayAbbrev: "BUF", homeAbbrev: "KC",
            awayHex: "#00338D", homeHex: "#E31837"
        )
        let soccerUpdatedJSON = makeEventJSON(
            id: 9821, sport: "soccer_spain_la_liga", sportName: "La Liga", status: "scheduled",
            away: "Valencia", home: "Atletico Madrid", commenceISO: upISO,
            awayAbbrev: "VAL", homeAbbrev: "ATM",
            awayHex: "#FF6600", homeHex: "#CC2222",
            homeProbability: 0.68
        )

        let feed1 = try makeFeedResponse(itemsJSON: [soccerJSON, mlbJSON, nflJSON])
        // Call 324 Rule 3: background return where only numbers/clock update and bands do not change
        // must update rows in place without shifting filter pills or section headers.
        let feed2 = try makeFeedResponse(itemsJSON: [soccerUpdatedJSON, mlbJSON, nflUpdatedJSON])

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.league(slug: "soccer_spain_la_liga", sportKey: "soccer_spain_la_liga", name: "La Liga"))
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)

        let provider = FakeSportsProvider14338(feeds: [feed1, feed2])
        let vm = FeedViewModel(client: provider, telemetry: nil, clock: { now }, autoRefreshEnabled: false)

        let phaseController = ScenePhaseController14338()
        let hostView = ScenePhaseHost14338(controller: phaseController) {
            FeedView(
                viewModel: vm,
                leagueExpansionDefaults: defaults,
                sportAffinitiesOverride: [:],
                dayRowNowOverride: now,
                dayRowCalendarOverride: .current
            )
            .environment(\.followManager295A, followManager)
            .environmentObject(pinManager)
            .environmentObject(NavigationCoordinator())
        }

        let harness = mountHarness(hostView, scheme: .light, typeSize: .large, width: 834, height: 1100)
        defer { harness.tearDown() }

        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let beforeImg = await pumpUntil(harness: harness) {
            provider.mainCallCount >= 1 && vm.mainAnswered && !vm.siblingsPending && !vm.loading
        }
        let beforeBoxes = try ocrBoxes(beforeImg, canvasHeight: 1100)
        let pillRowBefore = beforeBoxes.filter { $0.minYPoints >= 140 && $0.minYPoints <= 195 }
        _ = try XCTUnwrap(
            pillRowBefore.first { $0.text.contains("Soccer") },
            "Soccer pill missing before return: \(pillRowBefore)"
        )
        _ = try XCTUnwrap(
            beforeBoxes.first { $0.text.contains("Upcoming") },
            "Upcoming header missing before return: \(beforeBoxes)"
        )
        let soccerAXBefore = try XCTUnwrap(
            DailyGameAXTreeCall227.element(in: harness.host, matchingLabel: { $0 == "Soccer" }),
            "Soccer pill AX element missing before return"
        ).accessibilityFrame
        let upcomingAXBefore = try XCTUnwrap(
            DailyGameAXTreeCall227.element(in: harness.host, matchingLabel: { $0.hasPrefix("Upcoming") }),
            "Upcoming header AX element missing before return"
        ).accessibilityFrame

        let callsBeforeReturn = provider.mainCallCount
        phaseController.phase = .background
        _ = harness.pumpAndSnapshot(loops: 6)
        phaseController.phase = .active

        _ = await pumpUntil(harness: harness) {
            provider.mainCallCount > callsBeforeReturn
                && vm.mainAnswered
                && !vm.siblingsPending
                && (vm.items.first { $0.event?.id == 9821 }?.event?.currentOdds?.homeProbability ?? 0) > 0.65
        }
        let afterImg = harness.pumpAndSnapshot(loops: 10)
        let afterBoxes = try ocrBoxes(afterImg, canvasHeight: 1100)
        let pillRowAfter = afterBoxes.filter { $0.minYPoints >= 140 && $0.minYPoints <= 195 }
        _ = try XCTUnwrap(
            pillRowAfter.first { $0.text.contains("Soccer") },
            "Soccer pill missing after return: \(pillRowAfter)"
        )
        _ = try XCTUnwrap(
            afterBoxes.first { $0.text.contains("Upcoming") },
            "Upcoming header missing after return: \(afterBoxes)"
        )
        let soccerAXAfter = try XCTUnwrap(
            DailyGameAXTreeCall227.element(in: harness.host, matchingLabel: { $0 == "Soccer" }),
            "Soccer pill AX element missing after return"
        ).accessibilityFrame
        let upcomingAXAfter = try XCTUnwrap(
            DailyGameAXTreeCall227.element(in: harness.host, matchingLabel: { $0.hasPrefix("Upcoming") }),
            "Upcoming header AX element missing after return"
        ).accessibilityFrame

        let afterText = afterBoxes.map(\.text).joined(separator: "\n")
        XCTAssertTrue(
            afterText.contains("68%"),
            "Updated odds (68%) must render in place on numbers-only return, got: \(afterText)"
        )
        let pillStripDiffCount = try changedPixelsCount14341(
            between: beforeImg,
            and: afterImg,
            minYPoints: 140,
            maxYPoints: 195,
            canvasHeight: 1100
        )
        XCTAssertEqual(
            pillStripDiffCount,
            0,
            "Filter pill strip drew different pixels on numbers-only return (\(pillStripDiffCount) pixels changed in y=140..195pt)"
        )
        XCTAssertEqual(
            soccerAXAfter.minX,
            soccerAXBefore.minX,
            accuracy: 1.0,
            "Filter pill shifted horizontally on numbers-only return (\(soccerAXBefore.minX)pt -> \(soccerAXAfter.minX)pt)"
        )
        XCTAssertEqual(
            upcomingAXAfter.minY,
            upcomingAXBefore.minY,
            accuracy: 1.0,
            "Upcoming header shifted vertically on numbers-only return (\(upcomingAXBefore.minY)pt -> \(upcomingAXAfter.minY)pt)"
        )
    }

    private func changedPixelsCount14341(
        between beforeImg: UIImage,
        and afterImg: UIImage,
        minYPoints: CGFloat,
        maxYPoints: CGFloat,
        canvasHeight: CGFloat
    ) throws -> Int {
        let beforeCG = try XCTUnwrap(beforeImg.cgImage)
        let afterCG = try XCTUnwrap(afterImg.cgImage)
        XCTAssertEqual(beforeCG.width, afterCG.width)
        XCTAssertEqual(beforeCG.height, afterCG.height)
        let width = beforeCG.width
        let height = beforeCG.height
        let scale = CGFloat(height) / canvasHeight
        let yStart = max(0, Int(floor(minYPoints * scale)))
        let yEnd = min(height, Int(ceil(maxYPoints * scale)))
        let bandHeight = max(0, yEnd - yStart)
        guard bandHeight > 0 else { return 0 }
        let cropRect = CGRect(x: 0, y: yStart, width: width, height: bandHeight)
        let beforeCrop = try XCTUnwrap(beforeCG.cropping(to: cropRect))
        let afterCrop = try XCTUnwrap(afterCG.cropping(to: cropRect))

        func rgbaBytes(_ cg: CGImage) throws -> [UInt8] {
            var bytes = [UInt8](repeating: 0, count: width * bandHeight * 4)
            let space = CGColorSpaceCreateDeviceRGB()
            let bitmapInfo = CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue
            let ctx = try XCTUnwrap(
                CGContext(
                    data: &bytes,
                    width: width,
                    height: bandHeight,
                    bitsPerComponent: 8,
                    bytesPerRow: width * 4,
                    space: space,
                    bitmapInfo: bitmapInfo
                )
            )
            ctx.draw(cg, in: CGRect(x: 0, y: 0, width: width, height: bandHeight))
            return bytes
        }

        let a = try rgbaBytes(beforeCrop)
        let b = try rgbaBytes(afterCrop)
        var diffPixels = 0
        var idx = 0
        while idx < a.count {
            if a[idx] != b[idx] || a[idx + 1] != b[idx + 1] || a[idx + 2] != b[idx + 2] || a[idx + 3] != b[idx + 3] {
                diffPixels += 1
            }
            idx += 4
        }
        return diffPixels
    }

    func testUpcomingGamePromotedToLiveOnReturnMovesOutOfUpcomingIntoLiveNow390() async throws {
        let now = Date()
        let iso = ISO8601DateFormatter()
        let upISO = iso.string(from: now.addingTimeInterval(3600))

        let soccerJSON = makeEventJSON(
            id: 9821, sport: "soccer_spain_la_liga", sportName: "La Liga", status: "scheduled",
            away: "Valencia", home: "Atletico Madrid", commenceISO: upISO,
            awayAbbrev: "VAL", homeAbbrev: "ATM",
            awayHex: "#FF6600", homeHex: "#CC2222"
        )
        let mlbScheduledJSON = makeEventJSON(
            id: 9822, sport: "baseball_mlb", sportName: "MLB", status: "scheduled",
            away: "Yankees", home: "Red Sox", commenceISO: upISO,
            awayAbbrev: "NYY", homeAbbrev: "BOS",
            awayHex: "#0C2340", homeHex: "#BD3039"
        )
        let mlbLiveJSON = makeEventJSON(
            id: 9822, sport: "baseball_mlb", sportName: "MLB", status: "live",
            away: "Yankees", home: "Red Sox", commenceISO: upISO,
            awayScore: 4, homeScore: 2, awayAbbrev: "NYY", homeAbbrev: "BOS",
            awayHex: "#0C2340", homeHex: "#BD3039"
        )

        let feed1 = try makeFeedResponse(itemsJSON: [soccerJSON, mlbScheduledJSON])
        let feed2 = try makeFeedResponse(itemsJSON: [mlbLiveJSON, soccerJSON])

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.league(slug: "soccer_spain_la_liga", sportKey: "soccer_spain_la_liga", name: "La Liga"))
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)

        let provider = FakeSportsProvider14338(feeds: [feed1, feed2])
        let vm = FeedViewModel(client: provider, telemetry: nil, clock: { now }, autoRefreshEnabled: false)

        let phaseController = ScenePhaseController14338()
        let hostView = ScenePhaseHost14338(controller: phaseController) {
            FeedView(
                viewModel: vm,
                leagueExpansionDefaults: defaults,
                sportAffinitiesOverride: ["baseball": 1.0],
                dayRowNowOverride: now,
                dayRowCalendarOverride: .current
            )
            .environment(\.followManager295A, followManager)
            .environmentObject(pinManager)
            .environmentObject(NavigationCoordinator())
        }

        let harness = mountHarness(hostView, scheme: .light, typeSize: .large, width: 390, height: 1000)
        defer { harness.tearDown() }

        let beforeImg = await pumpUntil(harness: harness) {
            provider.mainCallCount >= 1 && vm.mainAnswered && !vm.siblingsPending && !vm.loading
        }
        let beforeBoxes = try ocrBoxes(beforeImg, canvasHeight: 1000)
        let beforeText = beforeBoxes.map(\.text).joined(separator: "\n")
        XCTAssertTrue(beforeText.contains("Upcoming"), "Missing Upcoming before return: \(beforeText)")

        let callsBefore = provider.mainCallCount
        phaseController.phase = .background
        _ = harness.pumpAndSnapshot(loops: 6)
        phaseController.phase = .active

        _ = await pumpUntil(harness: harness) {
            provider.mainCallCount > callsBefore
                && vm.mainAnswered
                && !vm.siblingsPending
                && (vm.items.first { $0.event?.id == 9822 }?.event?.status == "live")
        }
        let afterImg = harness.pumpAndSnapshot(loops: 10)
        let afterBoxes = try ocrBoxes(afterImg, canvasHeight: 1000)
        let afterText = afterBoxes.map(\.text).joined(separator: "\n")
        let liveNowHeaders = afterBoxes.filter { $0.text.contains("Live Now") }
        XCTAssertEqual(liveNowHeaders.count, 1, "Call 324: expected exactly one Live Now header, got \(liveNowHeaders.count): \(afterText)")
        let liveNowAfter = try XCTUnwrap(liveNowHeaders.first, "Missing Live Now after promotion: \(afterText)")
        let upcomingAfter = try XCTUnwrap(afterBoxes.first { $0.text.contains("Upcoming") }, "Missing Upcoming after promotion: \(afterText)")
        let yankeesAfter = try XCTUnwrap(afterBoxes.first { $0.text.contains("Yankees") }, "Missing promoted Yankees game: \(afterText)")

        XCTAssertLessThan(liveNowAfter.minYPoints, upcomingAfter.minYPoints, "Call 324: Live Now must sit above Upcoming")
        XCTAssertGreaterThan(yankeesAfter.minYPoints, liveNowAfter.minYPoints, "Promoted 9822 must sit inside Live Now")
        XCTAssertLessThan(yankeesAfter.minYPoints, upcomingAfter.minYPoints, "Promoted 9822 must appear before Upcoming")

        // Call 324 Rule 4: after that single rebuild on return, the screen holds still across
        // sustained subsequent runloop + poll intervals (10-second stability check).
        let axLiveAtSettle = try XCTUnwrap(
            DailyGameAXTreeCall227.element(in: harness.host, matchingLabel: { $0.hasPrefix("Live Now") }),
            "Missing Live Now AX element at settle"
        ).accessibilityFrame.minY
        let axUpcomingAtSettle = try XCTUnwrap(
            DailyGameAXTreeCall227.element(in: harness.host, matchingLabel: { $0.hasPrefix("Upcoming") }),
            "Missing Upcoming AX element at settle"
        ).accessibilityFrame.minY

        let deadline = Date().addingTimeInterval(10.0)
        while Date() < deadline {
            _ = harness.pumpAndSnapshot(loops: 4)
            try await Task.sleep(for: .milliseconds(250))
        }
        let axLiveLater = try XCTUnwrap(
            DailyGameAXTreeCall227.element(in: harness.host, matchingLabel: { $0.hasPrefix("Live Now") })
        ).accessibilityFrame.minY
        let axUpcomingLater = try XCTUnwrap(
            DailyGameAXTreeCall227.element(in: harness.host, matchingLabel: { $0.hasPrefix("Upcoming") })
        ).accessibilityFrame.minY
        XCTAssertEqual(axLiveLater, axLiveAtSettle, accuracy: 0.5, "Live Now shifted after 10s return hold")
        XCTAssertEqual(axUpcomingLater, axUpcomingAtSettle, accuracy: 0.5, "Upcoming shifted after 10s return hold")

        if let renderDir = ProcessInfo.processInfo.environment["BL_SPORTS_RENDER_DIR"], !renderDir.isEmpty {
            try FileManager.default.createDirectory(atPath: renderDir, withIntermediateDirectories: true)
            if let beforeData = beforeImg.pngData() {
                try beforeData.write(to: URL(fileURLWithPath: "\(renderDir)/before-14341-call324-sports-return-390.png"), options: .atomic)
            }
            if let afterData = afterImg.pngData() {
                try afterData.write(to: URL(fileURLWithPath: "\(renderDir)/after-14341-call324-sports-return-390.png"), options: .atomic)
            }
        }
    }

    func testReturnWithExistingLiveBandAndSecondGameGoingLiveKeepsSingleLiveNowHeaderCall324() async throws {
        let now = Date()
        let iso = ISO8601DateFormatter()
        let upISO = iso.string(from: now.addingTimeInterval(3600))
        let liveISO = iso.string(from: now.addingTimeInterval(-1800))

        let liveNba = makeEventJSON(
            id: 9841, sport: "basketball_nba", sportName: "NBA", status: "live",
            away: "Celtics", home: "Heat", commenceISO: liveISO,
            awayScore: 54, homeScore: 49, awayAbbrev: "BOS", homeAbbrev: "MIA",
            awayHex: "#007A33", homeHex: "#98002E"
        )
        let upcomingMlb = makeEventJSON(
            id: 9842, sport: "baseball_mlb", sportName: "MLB", status: "scheduled",
            away: "Yankees", home: "Red Sox", commenceISO: upISO,
            awayAbbrev: "NYY", homeAbbrev: "BOS",
            awayHex: "#0C2340", homeHex: "#BD3039"
        )
        let liveMlb = makeEventJSON(
            id: 9842, sport: "baseball_mlb", sportName: "MLB", status: "live",
            away: "Yankees", home: "Red Sox", commenceISO: upISO,
            awayScore: 2, homeScore: 1, awayAbbrev: "NYY", homeAbbrev: "BOS",
            awayHex: "#0C2340", homeHex: "#BD3039"
        )
        let upcomingSoccer = makeEventJSON(
            id: 9843, sport: "soccer_spain_la_liga", sportName: "La Liga", status: "scheduled",
            away: "Valencia", home: "Atletico Madrid", commenceISO: upISO,
            awayAbbrev: "VAL", homeAbbrev: "ATM",
            awayHex: "#FF6600", homeHex: "#CC2222"
        )

        let feed1 = try makeFeedResponse(itemsJSON: [liveNba, upcomingMlb, upcomingSoccer])
        let feed2 = try makeFeedResponse(itemsJSON: [liveNba, liveMlb, upcomingSoccer])

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.league(slug: "basketball_nba", sportKey: "basketball_nba", name: "NBA"))
        _ = followManager.toggle(.league(slug: "soccer_spain_la_liga", sportKey: "soccer_spain_la_liga", name: "La Liga"))
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)

        let provider = FakeSportsProvider14338(feeds: [feed1, feed2])
        let vm = FeedViewModel(client: provider, telemetry: nil, clock: { now }, autoRefreshEnabled: false)

        let phaseController = ScenePhaseController14338()
        let hostView = ScenePhaseHost14338(controller: phaseController) {
            FeedView(
                viewModel: vm,
                leagueExpansionDefaults: defaults,
                sportAffinitiesOverride: ["basketball": 1.0, "baseball": 0.9],
                dayRowNowOverride: now,
                dayRowCalendarOverride: .current
            )
            .environment(\.followManager295A, followManager)
            .environmentObject(pinManager)
            .environmentObject(NavigationCoordinator())
        }

        let harness = mountHarness(hostView, scheme: .light, typeSize: .large, width: 390, height: 1000)
        defer { harness.tearDown() }

        _ = await pumpUntil(harness: harness) {
            provider.mainCallCount >= 1 && vm.mainAnswered && !vm.siblingsPending && !vm.loading
        }

        let callsBefore = provider.mainCallCount
        phaseController.phase = .background
        _ = harness.pumpAndSnapshot(loops: 6)
        phaseController.phase = .active

        _ = await pumpUntil(harness: harness) {
            provider.mainCallCount > callsBefore
                && vm.mainAnswered
                && !vm.siblingsPending
                && (vm.items.first { $0.event?.id == 9842 }?.event?.status == "live")
        }
        let afterImg = harness.pumpAndSnapshot(loops: 10)
        let afterBoxes = try ocrBoxes(afterImg, canvasHeight: 1000)
        let afterText = afterBoxes.map(\.text).joined(separator: "\n")
        let liveNowHeaders = afterBoxes.filter { $0.text.contains("Live Now") }
        XCTAssertEqual(liveNowHeaders.count, 1, "Call 324: existing live band + second live game must produce ONE Live Now header, got: \(afterText)")
        let liveNowHeader = try XCTUnwrap(liveNowHeaders.first)
        let upcomingHeader = try XCTUnwrap(afterBoxes.first { $0.text.contains("Upcoming") })
        XCTAssertLessThan(liveNowHeader.minYPoints, upcomingHeader.minYPoints)
    }

    func testReconcileAfterReturnCall324UpdatesNumbersWhenBandsMatchAndRebuildsOnceWhenBandChanges() throws {
        let now = Date()
        let iso = ISO8601DateFormatter()
        let upISO = iso.string(from: now.addingTimeInterval(3600))

        func decodeItem(_ json: String) throws -> FeedItem {
            let decoder = JSONDecoder()
            decoder.keyDecodingStrategy = .convertFromSnakeCase
            return try decoder.decode(FeedItem.self, from: Data(json.utf8))
        }

        let upcomingSoccer = try decodeItem(makeEventJSON(
            id: 9831, sport: "soccer_spain_la_liga", sportName: "La Liga", status: "scheduled",
            away: "Valencia", home: "Atletico Madrid", commenceISO: upISO,
            awayAbbrev: "VAL", homeAbbrev: "ATM", awayHex: "#FF6600", homeHex: "#CC2222"
        ))
        let scheduledMlb = try decodeItem(makeEventJSON(
            id: 9832, sport: "baseball_mlb", sportName: "MLB", status: "scheduled",
            away: "Yankees", home: "Red Sox", commenceISO: upISO,
            awayAbbrev: "NYY", homeAbbrev: "BOS", awayHex: "#0C2340", homeHex: "#BD3039"
        ))
        let liveMlbInitial = try decodeItem(makeEventJSON(
            id: 9832, sport: "baseball_mlb", sportName: "MLB", status: "live",
            away: "Yankees", home: "Red Sox", commenceISO: upISO,
            awayScore: 3, homeScore: 2, awayAbbrev: "NYY", homeAbbrev: "BOS",
            awayHex: "#0C2340", homeHex: "#BD3039"
        ))
        let liveMlbUpdatedScore = try decodeItem(makeEventJSON(
            id: 9832, sport: "baseball_mlb", sportName: "MLB", status: "live",
            away: "Yankees", home: "Red Sox", commenceISO: upISO,
            awayScore: 5, homeScore: 2, awayAbbrev: "NYY", homeAbbrev: "BOS",
            awayHex: "#0C2340", homeHex: "#BD3039"
        ))

        let upcomingSoccerGroup = SportsLeagueGroup401B(
            leagueKey: "soccer_spain_la_liga", title: "La Liga", systemImage: "soccerball",
            priorityRank: 1, items: [upcomingSoccer]
        )
        let scheduledMlbGroup = SportsLeagueGroup401B(
            leagueKey: "baseball_mlb", title: "MLB", systemImage: "baseball.fill",
            priorityRank: 2, items: [scheduledMlb]
        )
        let liveMlbInitialGroup = SportsLeagueGroup401B(
            leagueKey: "baseball_mlb", title: "MLB", systemImage: "baseball.fill",
            priorityRank: 2, items: [liveMlbInitial]
        )
        let liveMlbUpdatedGroup = SportsLeagueGroup401B(
            leagueKey: "baseball_mlb", title: "MLB", systemImage: "baseball.fill",
            priorityRank: 2, items: [liveMlbUpdatedScore]
        )

        var stability = SportsTabSessionStability14338()
        stability.reconcile(
            liveGroups: [],
            upcomingGroups: [upcomingSoccerGroup, scheduledMlbGroup],
            justHappenedGroups: [],
            followedSubjects: [],
            pinnedEventIDs: [],
            sportAffinities: [:],
            userOverrides: ["soccer_spain_la_liga": true],
            freshShelfCards: [],
            freshShelfLeads: false,
            siblingsPending: false
        )

        // Return where MLB 9832 went live: rebuilt once with Live Now first; La Liga keeps open state.
        stability.reconcileAfterReturn(
            liveGroups: [liveMlbInitialGroup],
            upcomingGroups: [upcomingSoccerGroup],
            justHappenedGroups: [],
            followedSubjects: [],
            pinnedEventIDs: [],
            sportAffinities: [:],
            userOverrides: [:],
            freshShelfCards: [],
            freshShelfLeads: false,
            siblingsPending: false
        )
        XCTAssertEqual(stability.lockedLiveGroups.flatMap(\.items).compactMap { $0.event?.id }, [9832])
        XCTAssertEqual(stability.lockedUpcomingGroups.flatMap(\.items).compactMap { $0.event?.id }, [9831])
        XCTAssertEqual(stability.leagueOpenState["soccer_spain_la_liga"], true)

        // Return where no band changed: updated in place with 0 band rebuild.
        stability.reconcileAfterReturn(
            liveGroups: [liveMlbUpdatedGroup],
            upcomingGroups: [upcomingSoccerGroup],
            justHappenedGroups: [],
            followedSubjects: [],
            pinnedEventIDs: [],
            sportAffinities: [:],
            userOverrides: [:],
            freshShelfCards: [],
            freshShelfLeads: false,
            siblingsPending: false
        )
        let updatedLive = stability.lockedLiveGroups.flatMap(\.items).compactMap(\.event)
        XCTAssertEqual(updatedLive.map(\.id), [9832])
        XCTAssertEqual(updatedLive.first?.awayScore, 5)
    }
}
#endif
