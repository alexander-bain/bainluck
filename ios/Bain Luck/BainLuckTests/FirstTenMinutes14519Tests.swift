import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// Guards & 390pt renders for `#14519` (Items 2, 3, 4, 6, 7):
/// 2. Browse topic tiles never truncate `"Entertainment"` at `.large` or `.xLarge` on 390pt.
/// 3. Explore sort toolbar button exposes visible `"Soonest"` text beside the clock icon.
/// 4. Non-ceremony/non-release entertainment markets do not get `"Ceremony & Release Outlook"`.
/// 6. Following a team renders the team on My Stuff above quiet card placeholders without a spinner first.
/// 7. Non-sports market charts read `"Chance over time"` (politics, entertainment, economics), keeping `"Title Odds History"` / `"Prop History"`.
@MainActor
final class FirstTenMinutes14519Tests: XCTestCase {

    private func makeDecoder() -> JSONDecoder {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return dec
    }

    private func makeMarket(
        id: Int,
        name: String,
        category: String? = nil,
        llmSportCategory: String? = nil,
        sport: String? = nil,
        outcomes: [[String: Any]]? = nil
    ) throws -> FuturesMarketDetail {
        let resolvedOutcomes: [[String: Any]] = outcomes ?? [
            ["id": 1, "name": "Yes", "probability": 0.42, "opening_probability": 0.35],
            ["id": 2, "name": "No", "probability": 0.58, "opening_probability": 0.65],
        ]
        var dict: [String: Any] = [
            "id": id,
            "name": name,
            "status": "open",
            "outcomes": resolvedOutcomes,
        ]
        if let category { dict["category"] = category }
        if let llmSportCategory { dict["llm_sport_category"] = llmSportCategory }
        if let sport { dict["sport"] = sport }
        let data = try JSONSerialization.data(withJSONObject: dict)
        return try makeDecoder().decode(FuturesMarketDetail.self, from: data)
    }

    private func ocrStrings(_ image: UIImage) throws -> [String] {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        let cg = try XCTUnwrap(image.cgImage)
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }

    private func renderSnapshot<V: View>(
        _ view: V,
        size: DynamicTypeSize = .large,
        scheme: ColorScheme = .light,
        width: CGFloat = 390,
        height: CGFloat = 560,
        exportName: String? = nil
    ) throws -> (UIImage, UIView) {
        let wrapped = view
            .frame(width: width, height: height)
            .background(Color(uiColor: .systemGroupedBackground))
            .dynamicTypeSize(size)
            .environment(\.colorScheme, scheme)

        let hc = hostForMeasurement(wrapped, at: size)
        hc.view.bounds = CGRect(x: 0, y: 0, width: width, height: height)
        hc.view.frame = hc.view.bounds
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
        let img = UIGraphicsImageRenderer(size: CGSize(width: width, height: height), format: format).image { _ in
            hc.view.drawHierarchy(in: hc.view.bounds, afterScreenUpdates: true)
        }
        if let exportName,
           let dir = ProcessInfo.processInfo.environment["EXPORT_14519_RENDER_DIR"],
           !dir.isEmpty {
            let dirURL = URL(fileURLWithPath: dir, isDirectory: true)
            try? FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
            try img.pngData()?.write(to: dirURL.appendingPathComponent(exportName))
        }
        return (img, hc.view)
    }

    private func hasActivityIndicator(in view: UIView) -> Bool {
        if view is UIActivityIndicatorView { return !view.isHidden }
        return view.subviews.contains(where: hasActivityIndicator)
    }

    // MARK: - Item 2: Browse topic tiles untruncated at .large and .xLarge

    func testBrowseTopicTilesDoNotTruncateEntertainmentAtDefaultAndOneSizeUp390() throws {
        for (size, suffix) in [(DynamicTypeSize.large, "large"), (.xLarge, "xlarge")] {
            let (img, _) = try renderSnapshot(
                LeaguesView.categoriesSampleForTest()
                    .environmentObject(NavigationCoordinator()),
                size: size,
                height: 360,
                exportName: "14519-item2-browse-topics-\(suffix)-390.png"
            )
            let lines = try ocrStrings(img)
            let joined = lines.joined(separator: " ")
            XCTAssertTrue(lines.contains { $0.contains("Entertainment") }, "Missing full 'Entertainment' at \(suffix): \(joined)")
            XCTAssertFalse(joined.contains("Entertainm…"), "Truncated 'Entertainm…' at \(suffix): \(joined)")
            XCTAssertFalse(joined.contains("…"), "Unexpected truncation in Browse topic tiles at \(suffix): \(joined)")
        }
    }

    // MARK: - Item 3: Explore toolbar sort control has visible & spoken label

    func testExploreToolbarSortControlShowsLabelBesideClockIcon() throws {
        let vm = FuturesListViewModel()
        let root = NavigationStack {
            FuturesListView(viewModel: vm)
        }
        let (img, _) = try renderSnapshot(
            root,
            height: 440,
            exportName: "14519-item3-explore-sort-390.png"
        )
        let lines = try ocrStrings(img)
        let joined = lines.joined(separator: " ")
        XCTAssertTrue(joined.contains("Soonest"), "Expected visible sort label 'Soonest' beside clock in toolbar: \(joined)")

        let source = try String(
            contentsOfFile: URL(fileURLWithPath: #filePath)
                .deletingLastPathComponent()
                .deletingLastPathComponent()
                .appendingPathComponent("Bain Luck/Views/FuturesListView.swift")
                .path,
            encoding: .utf8
        )
        XCTAssertTrue(source.contains(#"accessibilityLabel("Sort markets: \(viewModel.sortOption.label)")"#))
    }

    // MARK: - Item 4: Domain context label guards celebrity/non-ceremony entertainment

    func testEntertainmentCeremonyLabelOnlyForAwardsOrReleasesNotPregnancyMarket() throws {
        let pregnancy = try makeMarket(
            id: 7001,
            name: "Will Taylor Swift announce a pregnancy in 2026?",
            category: "entertainment",
            llmSportCategory: "entertainment"
        )
        XCTAssertNil(FuturesAtlasPresentation11666.domainContextLabel(for: pregnancy))

        let marriage = try makeMarket(
            id: 7002,
            name: "Will Travis Kelce and Taylor Swift get married in 2026?",
            category: "entertainment",
            llmSportCategory: "entertainment"
        )
        XCTAssertNil(FuturesAtlasPresentation11666.domainContextLabel(for: marriage))

        let oscars = try makeMarket(
            id: 7003,
            name: "Oscars 2027 Best Picture Winner",
            category: "entertainment",
            llmSportCategory: "entertainment",
            outcomes: [
                ["id": 1, "name": "Movie A", "probability": 0.40],
                ["id": 2, "name": "Movie B", "probability": 0.35],
                ["id": 3, "name": "Movie C", "probability": 0.25],
            ]
        )
        XCTAssertEqual(FuturesAtlasPresentation11666.domainContextLabel(for: oscars), "Ceremony & Release Outlook")

        let album = try makeMarket(
            id: 7004,
            name: "New Frank Ocean album release before 2027?",
            category: "entertainment",
            llmSportCategory: "entertainment"
        )
        XCTAssertEqual(FuturesAtlasPresentation11666.domainContextLabel(for: album), "Ceremony & Release Outlook")
    }

    // MARK: - Item 6: My Stuff post-follow initial load shows no spinner above team chip

    func testMyStuffWithFollowedTeamShowsTeamStripWithNoSpinnerFirst() async throws {
        let suite = "FirstTenMinutes14519.Item6.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        let celtics = FollowedSubject295A.team(
            slug: "boston-celtics",
            teamId: 2,
            name: "Boston Celtics",
            sportKey: "basketball_nba"
        )
        let followMgr = FollowManager295A(defaults: defaults, initialSubjects: [celtics])
        let pinMgr = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let checklist = FirstRunChecklistStore364A(defaults: defaults)
        let emptyFeed = try makeDecoder().decode(
            FeedResponse.self,
            from: Data(#"{"items":[],"total":0,"limit":12,"offset":0,"has_more":false}"#.utf8)
        )

        let landingVM = MyStuffLandingViewModel295A(
            defaults: defaults,
            singleSubjectHydrator: { _ in
                try? await Task.sleep(for: .seconds(4))
                return MyStuffLandingViewModel295A.HydratedSubjectPack()
            },
            discoverFetcher: {
                try? await Task.sleep(for: .seconds(4))
                return emptyFeed
            }
        )
        landingVM.lockInitialPresentationIfNeeded(savedPins: [], hasTopStrip: true)
        let loadingTask = Task {
            await landingVM.refresh(
                followedSubjects: [celtics],
                savedPins: [],
                pinContent: [:],
                signedInItems: [],
                signedInTeamFutures: nil
            )
        }
        defer { loadingTask.cancel() }
        try? await Task.sleep(for: .milliseconds(50))
        XCTAssertTrue(landingVM.loading, "Expected landingVM to be actively loading during initial placeholder check")

        var path = NavigationPath()
        let view = NavigationStack {
            MyStuffLandingView295A(
                landingVM: landingVM,
                path: Binding(get: { path }, set: { path = $0 }),
                onOpenDiscover: {},
                onManagePins: {},
                onRefresh: {},
                showsEarnedSignIn212A: false
            )
            .navigationTitle("My Stuff")
        }
        .environment(\.followManager295A, followMgr)
        .environment(\.firstRunChecklistStore364A, checklist)
        .environmentObject(pinMgr)

        let (img, renderedView) = try renderSnapshot(
            view,
            height: 460,
            exportName: "14519-item6-mystuff-no-spinner-390.png"
        )
        let lines = try ocrStrings(img)
        XCTAssertTrue(lines.contains { $0.contains("Boston Celtics") }, "Expected followed team chip on My Stuff: \(lines)")
        XCTAssertFalse(lines.joined(separator: " ").contains("Loading your stuff"), "Expected no 'Loading your stuff' spinner banner when team is followed")
        XCTAssertFalse(hasActivityIndicator(in: renderedView), "Expected no spinner before followed team cards load")
    }

    // MARK: - Item 7: Non-sports charts read "Chance over time"

    func testNonSportsChartsUseChanceOverTimeAcrossPoliticsEntertainmentAndEconomics() throws {
        let politics = try makeMarket(
            id: 7101,
            name: "U.S. House Control 2026 Winner",
            llmSportCategory: "politics"
        )
        let entertainment = try makeMarket(
            id: 7102,
            name: "Will Taylor Swift announce a pregnancy in 2026?",
            llmSportCategory: "entertainment"
        )
        let economics = try makeMarket(
            id: 7103,
            name: "Fed interest rate cut in December 2026?",
            llmSportCategory: "economics"
        )
        let nbaFinals = try makeMarket(
            id: 7104,
            name: "2026-27 NBA Champion",
            llmSportCategory: "basketball",
            outcomes: [
                ["id": 1, "name": "Celtics", "probability": 0.28],
                ["id": 2, "name": "Thunder", "probability": 0.24],
                ["id": 3, "name": "Knicks", "probability": 0.14],
            ]
        )

        XCTAssertEqual(FuturesAtlasPresentation11666.chartCardTitle192A(market: politics, shape: .twoWayDuel), "Chance over time")
        XCTAssertEqual(FuturesAtlasPresentation11666.chartCardTitle192A(market: entertainment, shape: .twoWayDuel), "Chance over time")
        XCTAssertEqual(FuturesAtlasPresentation11666.chartCardTitle192A(market: economics, shape: .twoWayDuel), "Chance over time")
        XCTAssertEqual(FuturesAtlasPresentation11666.chartCardTitle192A(market: nbaFinals, shape: .mutuallyExclusiveField), "Title Odds History")

        // Render Item 4 + Item 7 combined on 390pt for the entertainment pregnancy market.
        let timelineJSON = """
        {
          "market_id": 7102,
          "market_name": "Will Taylor Swift announce a pregnancy in 2026?",
          "hours": 168,
          "top": 2,
          "bucket_seconds": 3600,
          "coverage_hours": 120.0,
          "observation_times": 48,
          "outcomes": [
            {"id": 1, "name": "Yes", "current_probability": 0.42, "rendered_percent": 42},
            {"id": 2, "name": "No", "current_probability": 0.58, "rendered_percent": 58}
          ],
          "timeline": [
            {"timestamp": "2026-11-26T04:00:00Z", "outcomes": {"Yes": 0.35, "No": 0.65}},
            {"timestamp": "2026-12-03T03:00:00Z", "outcomes": {"Yes": 0.42, "No": 0.58}}
          ]
        }
        """
        let timeline = try makeDecoder().decode(ProbabilityTimelineResponse.self, from: Data(timelineJSON.utf8))
        let suite = "FirstTenMinutes14519.Item4And7.\(UUID().uuidString)"
        let def = UserDefaults(suiteName: suite)!
        def.removePersistentDomain(forName: suite)
        defer { def.removePersistentDomain(forName: suite) }
        let pinMgr = PinManager(defaults: def, allowLegacyGuestPins: false)

        let page = NavigationStack {
            ScrollView {
                FuturesAtlasPageView11666(
                    market: entertainment,
                    marketId: 7102,
                    shareMessage: "Share",
                    onShare: {},
                    golfTournamentStart: nil,
                    golfTournamentEnd: nil,
                    chartRefreshToken: 0,
                    representation: .source,
                    preloadedTimeline: timeline,
                    referenceNow: ISO8601DateFormatter().date(from: "2026-12-03T03:15:00Z")!
                )
            }
            .navigationTitle("Market Details")
            .navigationBarTitleDisplayMode(.inline)
        }
        .environmentObject(pinMgr)

        let (img, _) = try renderSnapshot(
            page,
            height: 760,
            exportName: "14519-item4-and-7-pregnancy-chart-390.png"
        )
        let joined = try ocrStrings(img).joined(separator: " ")
        XCTAssertTrue(joined.contains("Chance over time"), "Expected 'Chance over time' chart heading: \(joined)")
        XCTAssertFalse(joined.contains("Ceremony & Release Outlook"), "Unexpected ceremony subtitle on non-ceremony market: \(joined)")
    }
}
