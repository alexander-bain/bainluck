import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

@MainActor
final class NoFakePaused520A14177Tests: XCTestCase {
    private nonisolated final class Client520A: SportsFeedProviding, @unchecked Sendable {
        let feed: FeedResponse
        init(feed: FeedResponse) { self.feed = feed }
        nonisolated func fetchSportsFeed() async throws -> FeedResponse { feed }
        nonisolated func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse {
            let d = JSONDecoder()
            d.keyDecodingStrategy = .convertFromSnakeCase
            return try d.decode(FeedResponse.self, from: Data(#"{"items":[],"total":0,"limit":50,"offset":0,"has_more":false}"#.utf8))
        }
        nonisolated func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse {
            let d = JSONDecoder()
            d.keyDecodingStrategy = .convertFromSnakeCase
            return try d.decode(GroupedFeedResponse.self, from: Data(#"{"feed":[],"total":0,"limit":50,"offset":0}"#.utf8))
        }
    }

    private func makeDecoder() -> JSONDecoder {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return dec
    }

    private func decodeEvent(_ json: String) throws -> FeedEventData {
        try makeDecoder().decode(FeedEventData.self, from: Data(json.utf8))
    }

    private func decodeEventDetail(_ json: String) throws -> EventDetail {
        try makeDecoder().decode(EventDetail.self, from: Data(json.utf8))
    }

    func testRule1LiveSectionTitleIsNeverLiveAndPaused() {
        XCTAssertEqual(EventState.liveSectionTitle(hasSuspended: false), "Live Now")
        XCTAssertEqual(EventState.liveSectionTitle(hasSuspended: true), "Live Now")
    }

    func testRule2AndCall67AllowlistSeparatesPausedDelaysStumpsAndLivePeriods() {
        for raw in [
            "suspended",
            "Play Suspended",
            "  suspended - weather ",
            "Suspended - Rain",
            "SUSPENDED - DARKNESS",
            "interrupted",
        ] {
            XCTAssertEqual(EventState.authorityPausedLabel(raw), "Paused", raw)
            XCTAssertEqual(EventState.authoritySourceStoppageLabel(raw), "Paused", raw)
            XCTAssertEqual(EventState.suspendedLabel(authorityPeriod: raw), "Paused", raw)
        }

        XCTAssertEqual(EventState.authorityDelayLabel("  rain delay "), "Rain Delay")
        XCTAssertEqual(EventState.authorityDelayLabel("Weather Delay"), "Weather Delay")
        XCTAssertEqual(EventState.authorityDelayLabel("lightning delay"), "Lightning Delay")
        XCTAssertEqual(EventState.authorityDelayLabel("Delayed"), "Delayed")
        XCTAssertEqual(EventState.authorityDelayLabel("stumps"), "Stumps")

        XCTAssertNil(EventState.authorityPausedLabel("Rain Delay"))
        XCTAssertNil(EventState.authorityPausedLabel("Stumps"))
        XCTAssertEqual(EventState.suspendedLabel(authorityPeriod: "Rain Delay"), "Rain Delay")
        XCTAssertEqual(EventState.suspendedLabel(authorityPeriod: "Stumps"), "Stumps")

        for period in ["2nd Half", "Top 5th", "Q3", "2nd Set", "10:00 - 1st Quarter", nil] {
            XCTAssertNil(EventState.authorityPausedLabel(period))
            XCTAssertNil(EventState.authoritySourceStoppageLabel(period))
            XCTAssertEqual(EventState.suspendedLabel(authorityPeriod: period), "No result reported")
        }
    }

    func testRule3AndRule5BidirectionalSportMaxDurationsAndFeedBucketing() async throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-01T18:00:00Z")!

        // Basketball: 3.5h silent limit -> 3h stays live under Live Now; 4.2h files under finished & leaves My Stuff.
        let bballInsideJSON = """
        {
          "id": 9141771,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "home_team": "Celtics",
          "away_team": "Knicks",
          "commence_time": "2026-12-01T15:00:00Z",
          "status": "suspended",
          "home_score": 44,
          "away_score": 41,
          "current_odds": {"home_probability": 0.61, "away_probability": 0.39}
        }
        """
        let bballPastJSON = """
        {
          "id": 9141772,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "home_team": "Heat",
          "away_team": "Bulls",
          "commence_time": "2026-12-01T13:50:00Z",
          "status": "suspended",
          "current_odds": {"home_probability": 0.55, "away_probability": 0.45}
        }
        """
        let bballInside = try decodeEvent(bballInsideJSON)
        let bballPast = try decodeEvent(bballPastJSON)

        XCTAssertTrue(EventState.isSilentWithinLiveWindow(of: bballInside, now: now))
        XCTAssertFalse(EventState.isAgedOutSuspendedWithoutResult(of: bballInside, now: now))
        XCTAssertEqual(EventState.section(of: bballInside, now: now), .live)

        XCTAssertFalse(EventState.isSilentWithinLiveWindow(of: bballPast, now: now))
        XCTAssertTrue(EventState.isAgedOutSuspendedWithoutResult(of: bballPast, now: now))
        XCTAssertEqual(EventState.section(of: bballPast, now: now), .finished)

        // FeedViewModel: silent inside sits in liveNow; silent past moves out of liveNow so count matches what it holds.
        let feedJSON = """
        {"items":[{"type":"event","score":90,"data":\(bballInsideJSON)},{"type":"event","score":80,"data":\(bballPastJSON)}],"total":2,"limit":50,"offset":0,"has_more":false}
        """
        let feed = try makeDecoder().decode(FeedResponse.self, from: Data(feedJSON.utf8))
        let feedVM = FeedViewModel(
            client: Client520A(feed: feed),
            telemetry: nil,
            clock: { now },
            autoRefreshEnabled: false
        )
        await feedVM.load()
        XCTAssertEqual(feedVM.liveNow.map { $0.event?.id }, [9141771])

        // DiscoverSingleGameCard190C renders silent inside as live with probability and NO score.
        let cardModel = DiscoverSingleGameCard190C.build(event: bballInside, prematch: nil, now: now)
        XCTAssertTrue(cardModel.isLive)
        XCTAssertFalse(cardModel.isSuspended)
        XCTAssertFalse(cardModel.rows.isEmpty)
        XCTAssertTrue(cardModel.rows.allSatisfy { $0.scoreText == nil })

        // Tennis Rule 5: 20h past kickoff with NO source stoppage ages out (>6h); WITH "Play Suspended" stays under Live Now (<=30h).
        let tennisSilent20h = try decodeEvent("""
        {
          "id": 9141773,
          "sport": "tennis_atp_us_open",
          "home_team": "Alcaraz",
          "away_team": "Sinner",
          "commence_time": "2026-11-30T22:00:00Z",
          "status": "suspended"
        }
        """)
        let tennisSource20h = try decodeEvent("""
        {
          "id": 9141774,
          "sport": "tennis_atp_us_open",
          "home_team": "Alcaraz",
          "away_team": "Sinner",
          "commence_time": "2026-11-30T22:00:00Z",
          "status": "suspended",
          "espn": {"period": "Play Suspended"}
        }
        """)
        XCTAssertEqual(EventState.section(of: tennisSilent20h, now: now), .finished)
        XCTAssertEqual(EventState.section(of: tennisSource20h, now: now), .live)
    }

    func testEventHeadlineAndLiveActivityDoNotFabricatePaused() throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-01T18:00:00Z")!

        let detailSilentInside = try decodeEventDetail("""
        {
          "id": 9141775,
          "sport": "soccer_epl",
          "sport_name": "EPL",
          "home_team": "Arsenal",
          "away_team": "Chelsea",
          "commence_time": "2026-12-01T16:30:00Z",
          "status": "suspended",
          "home_score": 1,
          "away_score": 0,
          "hero_probability": 0.58,
          "hero_probability_away": 0.20,
          "hero_probability_draw": 0.22
        }
        """)
        let insideModel = try XCTUnwrap(
            EventSportHeadlines12472.resolve(
                event: detailSilentInside,
                awayFullName: detailSilentInside.awayTeam,
                homeFullName: detailSilentInside.homeTeam,
                liveStatusText: nil,
                hasScore: false,
                numberStreams: false,
                now: now
            )
        )
        XCTAssertEqual(insideModel.kind.phase, .during)
        XCTAssertEqual(insideModel.liveBadgeText, "LIVE")
        XCTAssertNil(insideModel.plainMetaText)

        let detailSourcePaused = try decodeEventDetail("""
        {
          "id": 9141776,
          "sport": "baseball_mlb",
          "sport_name": "MLB",
          "home_team": "Yankees",
          "away_team": "Red Sox",
          "commence_time": "2026-12-01T15:00:00Z",
          "status": "suspended",
          "espn": {"period": "Play Suspended"},
          "hero_probability": 0.52,
          "hero_probability_away": 0.48
        }
        """)
        let pausedModel = try XCTUnwrap(
            EventSportHeadlines12472.resolve(
                event: detailSourcePaused,
                awayFullName: detailSourcePaused.awayTeam,
                homeFullName: detailSourcePaused.homeTeam,
                liveStatusText: nil,
                hasScore: false,
                numberStreams: false,
                now: now
            )
        )
        XCTAssertEqual(pausedModel.kind.phase, .during)
        XCTAssertEqual(pausedModel.plainMetaText, "MLB · Paused")

        // Call 67 Live Activity: lifecycle == .suspended alone NEVER prints Paused.
        let silentSnapshot = try XCTUnwrap(
            GameActivitySnapshot(
                eventID: 9141777,
                homeTeam: "Home",
                awayTeam: "Away",
                status: "suspended",
                homeScore: 44,
                awayScore: 41,
                homeProbability: 0.6,
                awayProbability: 0.4
            )
        )
        XCTAssertEqual(silentSnapshot.lifecycle, .suspended)
        XCTAssertEqual(silentSnapshot.statusLabel, "Live")
        XCTAssertNotEqual(silentSnapshot.statusLabel, "Paused")

        let sourceSnapshot = try XCTUnwrap(
            GameActivitySnapshot(
                eventID: 9141778,
                homeTeam: "Home",
                awayTeam: "Away",
                lifecycle: .suspended,
                homeScore: 2,
                awayScore: 1,
                homeProbability: 0.6,
                awayProbability: 0.4,
                periodLabel: "Play Suspended"
            )
        )
        XCTAssertEqual(sourceSnapshot.statusLabel, "Paused")
    }

    @MainActor
    func testRender390ptSimulatorProofSheetsIfRequested() throws {
        let env = ProcessInfo.processInfo.environment
        guard let outputDir = [
            env["BL_RENDER_14177_DIR"],
            env["TEST_RUNNER_BL_RENDER_14177_DIR"],
            env["SIMCTL_CHILD_BL_RENDER_14177_DIR"],
        ]
        .compactMap({ $0 })
        .first(where: { !$0.isEmpty }) else {
            return
        }

        // Real production silent row INSIDE sport length (15356857, tennis_other, ~1.69h elapsed, 69% / 31%)
        // plus real production silent row PAST sport length (15356593, tennis_atp, ~18.61h elapsed)
        // captured 2026-12-01T18:06Z, evaluated at fixed capture instant, plus clearly labeled SAMPLE source stoppages.
        let capturedNow = ISO8601DateFormatter().date(from: "2026-12-01T18:06:00Z")!

        let realInside = try decodeEvent("""
        {
          "id": 15356857,
          "sport": "tennis_other",
          "sport_name": "Tennis Challenger",
          "home_team": "Caripi/Pietri",
          "away_team": "Arnaboldi/Martin",
          "commence_time": "2026-12-01T16:25:00+00:00",
          "status": "suspended",
          "current_odds": {"home_probability": 0.69, "away_probability": 0.31}
        }
        """)

        let realPast = try decodeEvent("""
        {
          "id": 15356593,
          "sport": "tennis_atp",
          "sport_name": "ATP Tour",
          "home_team": "Tsitsipas",
          "away_team": "Sakellaridis",
          "commence_time": "2026-11-30T23:30:00+00:00",
          "status": "suspended",
          "current_odds": {"home_probability": 0.385, "away_probability": 0.615}
        }
        """)

        let samplePaused = try decodeEvent("""
        {
          "id": 99141771,
          "sport": "baseball_mlb",
          "sport_name": "MLB · SAMPLE SOURCE STOPPAGE",
          "home_team": "Sample Home",
          "away_team": "Sample Away",
          "commence_time": "2026-12-01T15:30:00+00:00",
          "status": "suspended",
          "home_score": 3,
          "away_score": 2,
          "espn": {"period": "Play Suspended"},
          "current_odds": {"home_probability": 0.64, "away_probability": 0.36}
        }
        """)

        let sampleDelay = try decodeEvent("""
        {
          "id": 99141772,
          "sport": "baseball_mlb",
          "sport_name": "MLB · SAMPLE RAIN DELAY",
          "home_team": "Sample Rockies",
          "away_team": "Sample Marlins",
          "commence_time": "2026-12-01T16:00:00+00:00",
          "status": "live",
          "home_score": 1,
          "away_score": 1,
          "espn": {"period": "Rain Delay"},
          "current_odds": {"home_probability": 0.54, "away_probability": 0.46}
        }
        """)

        XCTAssertEqual(EventState.section(of: realInside, now: capturedNow), .live)
        XCTAssertEqual(EventState.section(of: realPast, now: capturedNow), .finished)
        XCTAssertEqual(EventState.section(of: samplePaused, now: capturedNow), .live)
        XCTAssertEqual(EventState.section(of: sampleDelay, now: capturedNow), .live)

        func renderSlice<V: View>(_ content: V, typeSize: DynamicTypeSize, scale: CGFloat) -> UIImage {
            let wrapped = content
                .padding(.horizontal, 16)
                .padding(.vertical, 12)
                .frame(width: 390, alignment: .leading)
                .fixedSize(horizontal: false, vertical: true)
                .background(Color(.systemGroupedBackground))
                .dynamicTypeSize(typeSize)
                .environment(\.colorScheme, .light)
                .environmentObject(NavigationCoordinator())
                .environmentObject(PinManager(defaults: .standard, allowLegacyGuestPins: false))
                .environmentObject(AuthManager(restoreOnInit: false))
            let hc = hostForMeasurement(wrapped, at: typeSize)
            hc.sizingOptions = [.intrinsicContentSize]
            hc.view.insetsLayoutMarginsFromSafeArea = false
            let targetWidth: CGFloat = 390
            hc.view.bounds = CGRect(x: 0, y: 0, width: targetWidth, height: 2000)
            let sizeFit = hc.sizeThatFits(in: CGSize(width: targetWidth, height: UIView.layoutFittingExpandedSize.height))
            let finalSize = CGSize(
                width: targetWidth,
                height: max(ceil(sizeFit.height), ceil(hc.view.intrinsicContentSize.height)) + 16
            )
            hc.view.frame = CGRect(origin: .zero, size: finalSize)
            let window = UIWindow(frame: hc.view.frame)
            window.rootViewController = hc
            window.isHidden = false
            defer { window.isHidden = true }

            let until = Date().addingTimeInterval(0.2)
            repeat {
                hc.view.setNeedsLayout()
                hc.view.layoutIfNeeded()
                RunLoop.current.run(until: min(until, Date().addingTimeInterval(0.01)))
            } while Date() < until

            let format = UIGraphicsImageRendererFormat()
            format.scale = scale
            return UIGraphicsImageRenderer(size: finalSize, format: format).image { _ in
                hc.view.drawHierarchy(in: hc.view.bounds, afterScreenUpdates: true)
            }
        }

        let fm = FileManager.default
        try fm.createDirectory(atPath: outputDir, withIntermediateDirectories: true)

        for (filename, label, size) in [
            ("sheet-14177-default.png", "Default", DynamicTypeSize.large),
            ("sheet-14177-ax5.png", "AX5", DynamicTypeSize.accessibility5),
        ] {
            let scale: CGFloat = size == .accessibility5 ? 2.0 : 3.0
            let headerSlice = renderSlice(VStack(alignment: .leading, spacing: 10) {
                VStack(alignment: .leading, spacing: 3) {
                    Text("SIMULATOR SHEET — #14177 (520: A + Call 67)")
                        .font(.caption.weight(.bold))
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                    Text("390pt · \(label) · Real API rows + labeled sample stoppage")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                HStack {
                    Text(EventState.liveSectionTitle(hasSuspended: true))
                        .font(.headline.weight(.bold))
                    Text("3")
                        .font(.caption.weight(.semibold))
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .background(Color.red.opacity(0.12))
                        .foregroundStyle(.red)
                        .clipShape(Capsule())
                }
            }, typeSize: size, scale: scale)

            let card1Slice = renderSlice(VStack(alignment: .leading, spacing: 6) {
                Text("Real silent inside sport length (id 15356857, 1.69h)")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                EventCardView(event: realInside, reason: nil, showsTeamFollowBar: false)
            }, typeSize: size, scale: scale)

            let card2Slice = renderSlice(VStack(alignment: .leading, spacing: 6) {
                Text("SAMPLE SOURCE-REPORTED STOPPAGE (Play Suspended -> Paused)")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                EventCardView(event: samplePaused, reason: nil, showsTeamFollowBar: false)
            }, typeSize: size, scale: scale)

            let card3Slice = renderSlice(VStack(alignment: .leading, spacing: 6) {
                Text("SAMPLE SOURCE-REPORTED STOPPAGE (Rain Delay -> keeps word)")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                EventCardView(event: sampleDelay, reason: nil, showsTeamFollowBar: false)
            }, typeSize: size, scale: scale)

            let card4Slice = renderSlice(VStack(alignment: .leading, spacing: 8) {
                Divider()
                HStack {
                    Text("Finished")
                        .font(.headline.weight(.bold))
                    Text("1")
                        .font(.caption.weight(.semibold))
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .background(Color.secondary.opacity(0.14))
                        .foregroundStyle(.secondary)
                        .clipShape(Capsule())
                }
                Text("Real silent past sport length (id 15356593, 18.61h > 6h)")
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                EventCardView(event: realPast, reason: nil, showsTeamFollowBar: false)
            }, typeSize: size, scale: scale)

            let slices = [headerSlice, card1Slice, card2Slice, card3Slice, card4Slice]
            let totalHeight = slices.reduce(CGFloat(0)) { $0 + $1.size.height }
            let format = UIGraphicsImageRendererFormat()
            format.scale = scale
            let stitched = UIGraphicsImageRenderer(size: CGSize(width: 390, height: totalHeight), format: format).image { _ in
                var y: CGFloat = 0
                for slice in slices {
                    slice.draw(at: CGPoint(x: 0, y: y))
                    y += slice.size.height
                }
            }
            let data = try XCTUnwrap(stitched.pngData())
            try data.write(to: URL(fileURLWithPath: outputDir).appendingPathComponent(filename))
        }
    }
}
