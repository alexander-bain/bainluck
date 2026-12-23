import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// #14432 (563: A) — Suspended-and-started game pages ("Ended · no result reported"):
/// - Keep "Ended · no result reported" (and never fall back to "Final").
/// - Remove "Checking for updates" / live update status and any reading line under the chart
///   ("No recent probability" replaces any banned "No price yet" text where needed).
/// - End the chart at its last real point with its time.
/// - Mark any last observed score "Last seen", never bare "Score" or "Final".
@MainActor
final class SuspendedNoResult563A14432Tests: XCTestCase {

    private let now = ISO8601DateFormatter().date(from: "2026-12-03T18:00:00Z")!

    private func decoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    private func decodeEventDetail(_ json: String) throws -> EventDetail {
        try decoder().decode(EventDetail.self, from: Data(json.utf8))
    }

    private func decodeHistory(_ object: [String: Any]) throws -> EventHistoryResponse {
        let data = try JSONSerialization.data(withJSONObject: object)
        return try decoder().decode(EventHistoryResponse.self, from: data)
    }

    // MARK: - EventState.isEndedWithoutResult

    func testEventStateEndedWithoutResultCoversOnlyTrueEndedNoResultGames() {
        let past18h = now.addingTimeInterval(-18 * 3600)
        let recent30m = now.addingTimeInterval(-30 * 60)
        let future2h = now.addingTimeInterval(2 * 3600)

        XCTAssertTrue(
            EventState.isEndedWithoutResult(
                "suspended",
                commenceTime: past18h,
                sportKey: "icehockey_ahl",
                now: now
            )
        )
        XCTAssertFalse(
            EventState.isEndedWithoutResult(
                "suspended",
                commenceTime: recent30m,
                sportKey: "icehockey_ahl",
                now: now
            )
        )
        XCTAssertFalse(
            EventState.isEndedWithoutResult(
                "suspended",
                commenceTime: future2h,
                sportKey: "icehockey_ahl",
                now: now
            )
        )
        XCTAssertFalse(
            EventState.isEndedWithoutResult(
                "suspended",
                commenceTime: past18h,
                sportKey: "baseball_mlb",
                authorityPeriod: "Rain Delay",
                now: now
            )
        )
        XCTAssertFalse(
            EventState.isEndedWithoutResult(
                "suspended",
                commenceTime: past18h,
                sportKey: "baseball_mlb",
                authorityPeriod: "Postponed",
                now: now
            )
        )
        XCTAssertFalse(
            EventState.isEndedWithoutResult(
                "suspended",
                commenceTime: past18h,
                sportKey: "icehockey_ahl",
                venueSettled: true,
                now: now
            )
        )
        XCTAssertFalse(
            EventState.isEndedWithoutResult(
                "suspended",
                commenceTime: past18h,
                sportKey: "mma_mixed_martial_arts",
                venueClosedNoWinner: true,
                now: now
            )
        )
        XCTAssertFalse(
            EventState.isEndedWithoutResult(
                "completed",
                commenceTime: past18h,
                sportKey: "icehockey_ahl",
                now: now
            )
        )
        XCTAssertFalse(
            EventState.isEndedWithoutResult(
                "live",
                commenceTime: past18h,
                sportKey: "icehockey_ahl",
                now: now
            )
        )
    }

    // MARK: - Hero Headline Contracts

    func testAHLNoResultSpecimenHeadline15356344() throws {
        let ahl = try decodeEventDetail("""
        {
          "id": 15356344,
          "sport": "icehockey_ahl",
          "sport_name": "AHL",
          "home_team": "Rochester Americans",
          "away_team": "Cleveland Monsters",
          "commence_time": "2026-12-03T00:00:00Z",
          "status": "suspended"
        }
        """)

        let hasScore = EventDetailView.showsScore(
            status: ahl.status, away: ahl.awayScore, home: ahl.homeScore
        ) && ahl.scoreSourceUnavailable != true
        XCTAssertFalse(hasScore)

        let model = EventSportHeadlines12472.resolve(
            event: ahl,
            awayFullName: ahl.awayTeam,
            homeFullName: ahl.homeTeam,
            liveStatusText: nil,
            hasScore: hasScore,
            numberStreams: false,
            now: now
        )

        XCTAssertEqual(model.kind.phase, .after)
        XCTAssertEqual(model.plainMetaText, "AHL · Ended · no result reported")
        XCTAssertNil(model.liveBadgeText)
        XCTAssertTrue(model.columns.isEmpty)
        XCTAssertTrue(model.rows.allSatisfy(\.cells.isEmpty))
        XCTAssertTrue(model.rows.allSatisfy { $0.won == nil })
        XCTAssertNil(model.finalColumnHeaders)
        XCTAssertNil(model.liveColumnHeaders)
        XCTAssertFalse(model.showsEkg)
        XCTAssertNil(model.probabilityUnavailableNotice)
    }

    func testMLSLastSeenScoreSpecimenHeadline15355871() throws {
        let mls = try decodeEventDetail("""
        {
          "id": 15355871,
          "sport": "soccer_usa_mls",
          "sport_name": "MLS",
          "home_team": "St. Louis CITY SC",
          "away_team": "Los Angeles FC",
          "commence_time": "2026-12-03T00:00:00Z",
          "status": "suspended",
          "home_score": 1,
          "away_score": 0,
          "home_team_data": {"abbreviation": "STL"},
          "away_team_data": {"abbreviation": "LAFC"}
        }
        """)

        let hasScore = EventDetailView.showsScore(
            status: mls.status, away: mls.awayScore, home: mls.homeScore
        ) && mls.scoreSourceUnavailable != true
        XCTAssertTrue(hasScore)

        let model = EventSportHeadlines12472.resolve(
            event: mls,
            awayFullName: mls.awayTeam,
            homeFullName: mls.homeTeam,
            liveStatusText: nil,
            hasScore: hasScore,
            numberStreams: false,
            now: now
        )

        XCTAssertEqual(model.kind.phase, .after)
        XCTAssertEqual(model.plainMetaText, "MLS · Ended · no result reported")
        XCTAssertNil(model.liveBadgeText)
        XCTAssertEqual(model.columns.map(\.header), ["Last seen"])
        XCTAssertEqual(model.rows.map(\.cells), [["0"], ["1"]])
        XCTAssertTrue(model.rows.allSatisfy { $0.won == nil })
        XCTAssertNil(model.finalColumnHeaders)
        XCTAssertEqual(model.liveColumnHeaders?.score, "Last seen")
        XCTAssertFalse(model.showsEkg)
    }

    // MARK: - Live Update Status & Chart Contracts

    @MainActor
    private final class EndedNoResultClient14432: EventDetailProviding {
        struct Down: Error {}
        let detail: EventDetail
        let history: EventHistoryResponse
        init(_ detail: EventDetail, _ history: EventHistoryResponse) {
            self.detail = detail
            self.history = history
        }
        func fetchEvent(id: Int) async throws -> EventDetail { detail }
        func fetchEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse { history }
        func fetchRelatedFutures(eventId: Int) async throws -> RelatedFuturesResponse { throw Down() }
        func fetchTeamProgression(eventId: Int) async throws -> TeamProgressionResponse { throw Down() }
        func fetchGameMarkets(eventId: Int) async throws -> GameMarketsResponse { throw Down() }
        func fetchLineMovement(eventId: Int) async throws -> LineMovementResponse { throw Down() }
    }

    func testEventDetailViewModelHidesLiveUpdateStatusForEndedNoResult() async throws {
        let detail = try decodeEventDetail("""
        {
          "id": 15355871,
          "sport": "soccer_usa_mls",
          "sport_name": "MLS",
          "home_team": "St. Louis CITY SC",
          "away_team": "Los Angeles FC",
          "commence_time": "2026-12-01T00:00:00Z",
          "status": "suspended"
        }
        """)
        let history = try decodeHistory([
            "event_id": 15355871,
            "home_team": "St. Louis CITY SC",
            "away_team": "Los Angeles FC",
            "status": "suspended",
            "history": [],
        ])
        let vm = EventDetailViewModel(
            eventId: 15355871,
            client: EndedNoResultClient14432(detail, history),
            now: { self.now.timeIntervalSince1970 }
        )
        await vm.load()
        vm.stopRefresh()
        XCTAssertEqual(vm.event?.id, 15355871)
        XCTAssertEqual(vm.liveUpdateStatus, .hidden)
    }

    func testEventDetailPageUpdateStatusUsesDisplayClockInsteadOfWallClockForSuspendedGame() async throws {
        // Wall clock is NOW, while the page's display clock is pinned to `commence + 30m`
        // (inside MLS's live window even though wall clock is days past) or `commence + 18h`.
        let oldCommenceISO = "2026-12-01T00:00:00Z"
        let oldCommence = try XCTUnwrap(ISO8601DateFormatter().date(from: oldCommenceISO))
        let oldDetail = try decodeEventDetail("""
        {
          "id": 15355872,
          "sport": "soccer_usa_mls",
          "sport_name": "MLS",
          "home_team": "St. Louis CITY SC",
          "away_team": "Los Angeles FC",
          "commence_time": "\(oldCommenceISO)",
          "status": "suspended"
        }
        """)
        let oldHistory = try decodeHistory([
            "event_id": 15355872,
            "home_team": "St. Louis CITY SC",
            "away_team": "Los Angeles FC",
            "status": "suspended",
            "history": [],
        ])
        let oldVM = EventDetailViewModel(
            eventId: 15355872,
            client: EndedNoResultClient14432(oldDetail, oldHistory)
        )
        await oldVM.load()
        oldVM.stopRefresh()
        // Without the page display clock, wall clock Date() is days after commence -> .hidden.
        XCTAssertEqual(oldVM.liveUpdateStatus, .hidden)

        // Initializing EventDetailView with displayAsOf inside the live window overrides wall clock `Date()`.
        _ = EventDetailView(
            eventId: 15355872,
            viewModel: oldVM,
            displayAsOf: oldCommence.addingTimeInterval(30 * 60)
        )
        XCTAssertEqual(
            oldVM.liveUpdateStatus, .autoRefresh,
            "Page display clock inside live window must keep update status active even when wall clock is days later"
        )

        // Inverse: commence_time is 30m before wall-clock Date() (within live window on wall clock),
        // while the page's display clock is 18h past commence_time (outside live window).
        let recentCommence = Date().addingTimeInterval(-30 * 60)
        let recentCommenceISO = ISO8601DateFormatter().string(from: recentCommence)
        let recentDetail = try decodeEventDetail("""
        {
          "id": 15355873,
          "sport": "soccer_usa_mls",
          "sport_name": "MLS",
          "home_team": "St. Louis CITY SC",
          "away_team": "Los Angeles FC",
          "commence_time": "\(recentCommenceISO)",
          "status": "suspended"
        }
        """)
        let recentHistory = try decodeHistory([
            "event_id": 15355873,
            "home_team": "St. Louis CITY SC",
            "away_team": "Los Angeles FC",
            "status": "suspended",
            "history": [],
        ])
        let recentVM = EventDetailViewModel(
            eventId: 15355873,
            client: EndedNoResultClient14432(recentDetail, recentHistory)
        )
        await recentVM.load()
        recentVM.stopRefresh()
        // On wall clock alone, recentCommence is within live window -> .autoRefresh.
        XCTAssertEqual(recentVM.liveUpdateStatus, .autoRefresh)

        _ = EventDetailView(
            eventId: 15355873,
            viewModel: recentVM,
            displayAsOf: recentCommence.addingTimeInterval(18 * 3600)
        )
        XCTAssertEqual(
            recentVM.liveUpdateStatus, .hidden,
            "Page display clock past live window must hide update status even when wall clock is within live window"
        )
    }

    func testOddsChartEndLabelIncludesTimeForEndedNoResult() {
        let pt = TimeZone(identifier: "America/Los_Angeles")!
        let ahlEnd = ISO8601DateFormatter().date(from: "2026-12-03T02:36:00Z")! // 6:36 PM PT
        let mlsEnd = ISO8601DateFormatter().date(from: "2026-12-03T03:52:00Z")! // 7:52 PM PT

        XCTAssertEqual(
            OddsChartView.endLabelText9483(
                probability: 0.89,
                sides: .homeAndAway,
                homeShort: "Americans",
                awayShort: "Monsters",
                endedAt: ahlEnd,
                timeZone: pt
            ),
            "Americans 89% · 6:36 PM PT"
        )
        XCTAssertEqual(
            OddsChartView.endLabelText9483(
                probability: 0.92,
                sides: .homeAndAway,
                homeShort: "STL",
                awayShort: "LAFC",
                endedAt: mlsEnd,
                timeZone: pt
            ),
            "STL 92% · 7:52 PM PT"
        )
        XCTAssertEqual(
            OddsChartView.endLabelText9483(
                probability: 0.89,
                sides: .homeAndAway,
                homeShort: "Americans",
                awayShort: "Monsters"
            ),
            "Americans 89%"
        )
    }

    func testOddsChartEmptyMessageDropsYetForEndedNoResult() {
        XCTAssertEqual(
            OddsChartView.emptyChartMessage(
                range: .all,
                hasAnyPointInRange: true,
                allIsDrawable: true,
                status: "suspended",
                endedWithoutResult: true
            ),
            "Not enough readings to draw a line."
        )
        XCTAssertEqual(
            OddsChartView.emptyChartMessage(
                range: .sinceStart,
                hasAnyPointInRange: false,
                allIsDrawable: false,
                status: "suspended",
                endedWithoutResult: true
            ),
            "No readings since the start."
        )
    }

    // MARK: - 390pt Simulator Renders

    @MainActor
    func testRender390ptAHLAndMLSProofsIfRequested() throws {
        let env = ProcessInfo.processInfo.environment
        guard let outputDir = [
            env["BL_RENDER_14432_DIR"],
            env["TEST_RUNNER_BL_RENDER_14432_DIR"],
            env["SIMCTL_CHILD_BL_RENDER_14432_DIR"],
        ]
        .compactMap({ $0 })
        .first(where: { !$0.isEmpty }) else {
            return
        }

        let pt = TimeZone(identifier: "America/Los_Angeles")!
        let renderNow = ISO8601DateFormatter().date(from: "2026-12-03T18:00:00Z")!

        let ahlDetail = try decodeEventDetail("""
        {
          "id": 15356344,
          "sport": "icehockey_ahl",
          "sport_name": "AHL",
          "home_team": "Rochester Americans",
          "away_team": "Cleveland Monsters",
          "commence_time": "2026-12-03T00:00:00Z",
          "status": "suspended"
        }
        """)
        let ahlHistory = try decodeHistory([
            "event_id": 15356344,
            "home_team": "Rochester Americans",
            "away_team": "Cleveland Monsters",
            "status": "suspended",
            "history": [],
            "win_prob_history": [
                "polymarket": [
                    ["timestamp": "2026-12-03T00:00:00Z", "home_probability": 0.54],
                    ["timestamp": "2026-12-03T01:00:00Z", "home_probability": 0.67],
                    ["timestamp": "2026-12-03T01:45:00Z", "home_probability": 0.78],
                    ["timestamp": "2026-12-03T02:36:00Z", "home_probability": 0.89],
                ]
            ],
            "aggregate_line": [
                ["timestamp": "2026-12-03T00:00:00Z", "home_probability": 0.54],
                ["timestamp": "2026-12-03T01:00:00Z", "home_probability": 0.67],
                ["timestamp": "2026-12-03T01:45:00Z", "home_probability": 0.78],
                ["timestamp": "2026-12-03T02:36:00Z", "home_probability": 0.89],
            ],
        ])

        let mlsDetail = try decodeEventDetail("""
        {
          "id": 15355871,
          "sport": "soccer_usa_mls",
          "sport_name": "MLS",
          "home_team": "St. Louis CITY SC",
          "away_team": "Los Angeles FC",
          "commence_time": "2026-12-03T00:00:00Z",
          "status": "suspended",
          "home_score": 1,
          "away_score": 0,
          "home_team_data": {"abbreviation": "STL"},
          "away_team_data": {"abbreviation": "LAFC"}
        }
        """)
        let mlsHistory = try decodeHistory([
            "event_id": 15355871,
            "home_team": "St. Louis CITY SC",
            "away_team": "Los Angeles FC",
            "status": "suspended",
            "history": [],
            "win_prob_history": [
                "polymarket": [
                    ["timestamp": "2026-12-03T00:00:00Z", "home_probability": 0.46],
                    ["timestamp": "2026-12-03T01:30:00Z", "home_probability": 0.68],
                    ["timestamp": "2026-12-03T02:45:00Z", "home_probability": 0.84],
                    ["timestamp": "2026-12-03T03:52:00Z", "home_probability": 0.92],
                ]
            ],
            "aggregate_line": [
                ["timestamp": "2026-12-03T00:00:00Z", "home_probability": 0.46],
                ["timestamp": "2026-12-03T01:30:00Z", "home_probability": 0.68],
                ["timestamp": "2026-12-03T02:45:00Z", "home_probability": 0.84],
                ["timestamp": "2026-12-03T03:52:00Z", "home_probability": 0.92],
            ],
        ])

        func buildProofView(event: EventDetail, history: EventHistoryResponse, label: String) -> some View {
            let hasScore = EventDetailView.showsScore(
                status: event.status, away: event.awayScore, home: event.homeScore
            ) && event.scoreSourceUnavailable != true
            let model = EventSportHeadlines12472.resolve(
                event: event,
                awayFullName: event.awayTeam,
                homeFullName: event.homeTeam,
                liveStatusText: nil,
                hasScore: hasScore,
                numberStreams: false,
                now: renderNow
            )
            let colors = TeamTextContrast.surfaceColorHexes(
                awayHex: event.awayTeamData?.primaryColor,
                homeHex: event.homeTeamData?.primaryColor,
                colorScheme: .light,
                checkHueFamily: true
            )
            let chartVM = OddsChartViewModel(eventId: event.id, preloaded: history)
            return VStack(alignment: .leading, spacing: 12) {
                Text(label)
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)
                EventSportHeadlineCard12472(
                    model: model,
                    colors: (away: Color(hex: colors.away), home: Color(hex: colors.home)),
                    ekgTracker: EkgTracker(),
                    liveUpdateStatus: .hidden,
                    displayAsOf: renderNow,
                    updateStream: LiveUpdateStream(),
                    showUpdateStream: .constant(false),
                    showProbabilityDetails: .constant(false),
                    priceStreamingEligible: false,
                    lastReceivedAt: nil,
                    confirmedAt: nil,
                    revealForecast: nil
                )
                OddsChartView(
                    eventId: event.id,
                    teamColors: (away: Color(hex: colors.away), home: Color(hex: colors.home)),
                    commenceTime: event.commenceTime,
                    status: event.status,
                    venueSettled: false,
                    homeTeamName: event.homeTeam,
                    awayTeamName: event.awayTeam,
                    homeTeamAbbrev: event.homeTeamData?.abbreviation,
                    awayTeamAbbrev: event.awayTeamData?.abbreviation,
                    sportKey: event.sport,
                    venueClosedNoWinner: false,
                    authorityPeriod: nil,
                    homeScore: event.homeScore,
                    awayScore: event.awayScore,
                    refreshStreaming: false,
                    liveUpdateStatus: .hidden,
                    liveEdge: nil,
                    quoteIsCurrent: false,
                    servedHomeProbability: event.id == 15355871 ? 0.92 : 0.89,
                    servedAwayProbability: event.id == 15355871 ? 0.08 : 0.11,
                    preloadedHistory: history,
                    preloadedHistoryGeneration: 1,
                    model: chartVM
                )
                .background(Color.cardBackground)
                .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 16, style: .continuous)
                        .stroke(HeadlineStyleTable199.cardBorderInk, lineWidth: 1)
                )
            }
            .padding(16)
            .frame(width: 390, alignment: .leading)
            .fixedSize(horizontal: false, vertical: true)
            .background(Color(.systemGroupedBackground))
            .dynamicTypeSize(.large)
            .environment(\.colorScheme, .light)
            .environment(\.timeZone, pt)
            .environment(\.scenePhase, .active)
            .environmentObject(NavigationCoordinator())
            .environmentObject(PinManager(defaults: .standard, allowLegacyGuestPins: false))
            .environmentObject(AuthManager(restoreOnInit: false))
        }

        func renderPNG<V: View>(_ view: V, to path: String) throws {
            let hc = hostForMeasurement(view, at: .large)
            hc.sizingOptions = [.intrinsicContentSize]
            hc.view.insetsLayoutMarginsFromSafeArea = false
            hc.view.bounds = CGRect(x: 0, y: 0, width: 390, height: 1400)
            let size = hc.sizeThatFits(in: CGSize(width: 390, height: UIView.layoutFittingExpandedSize.height))
            let finalSize = CGSize(width: 390, height: max(ceil(size.height), 520))
            hc.view.frame = CGRect(origin: .zero, size: finalSize)
            let window = UIWindow(frame: hc.view.frame)
            window.rootViewController = hc
            window.isHidden = false
            defer { window.isHidden = true }

            let until = Date().addingTimeInterval(0.35)
            repeat {
                hc.view.setNeedsLayout()
                hc.view.layoutIfNeeded()
                RunLoop.current.run(until: min(until, Date().addingTimeInterval(0.02)))
            } while Date() < until

            let format = UIGraphicsImageRendererFormat()
            format.scale = 3.0
            let img = UIGraphicsImageRenderer(size: finalSize, format: format).image { _ in
                hc.view.drawHierarchy(in: hc.view.bounds, afterScreenUpdates: true)
            }
            let data = try XCTUnwrap(img.pngData())
            try data.write(to: URL(fileURLWithPath: path))
        }

        try FileManager.default.createDirectory(atPath: outputDir, withIntermediateDirectories: true)
        try renderPNG(
            buildProofView(event: ahlDetail, history: ahlHistory, label: "iPhone 390pt · Light · AHL 15356344 (Ended, no score)"),
            to: "\(outputDir)/ahl-15356344-390-light.png"
        )
        try renderPNG(
            buildProofView(event: mlsDetail, history: mlsHistory, label: "iPhone 390pt · Light · MLS 15355871 (Ended, Last seen 1–0)"),
            to: "\(outputDir)/mls-15355871-390-light.png"
        )
    }
}
