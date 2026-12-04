import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
import Vision
#endif
import XCTest
@testable import Bain_Luck

#if os(iOS)
private nonisolated struct MockEventDetailClient12312: EventDetailProviding {
    let event: EventDetail
    let relatedFutures: RelatedFuturesResponse
    let gameMarkets: GameMarketsResponse
    let lineMovement: LineMovementResponse

    func fetchEvent(id: Int) async throws -> EventDetail { event }
    func fetchEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        let json = """
        {
          "event_id": \(event.id),
          "home_team": "\(event.homeTeam)",
          "away_team": "\(event.awayTeam)",
          "status": "\(event.status ?? "live")",
          "history": []
        }
        """
        return try dec.decode(EventHistoryResponse.self, from: Data(json.utf8))
    }
    func fetchRelatedFutures(eventId: Int) async throws -> RelatedFuturesResponse { relatedFutures }
    func fetchTeamProgression(eventId: Int) async throws -> TeamProgressionResponse {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(
            TeamProgressionResponse.self,
            from: Data(#"{"event_id":\#(event.id)}"#.utf8)
        )
    }
    func fetchGameMarkets(eventId: Int) async throws -> GameMarketsResponse { gameMarkets }
    func fetchLineMovement(eventId: Int) async throws -> LineMovementResponse { lineMovement }
}

private nonisolated struct MockMyStuffClient12312: MyStuffFeedProviding {
    let feed: FeedResponse
    let futures: TeamFuturesResponse
    func fetchMyTeamsFeed() async throws -> FeedResponse { feed }
    func fetchMyTeamFuturesSection(limit: Int) async throws -> TeamFuturesResponse { futures }
}

/// #12312 — Larger Text (`.accessibility5`) coverage across Discover, Game Page,
/// and My Stuff on iPhone (`390 pt`, Light Mode). Exports PNG captures when
/// `TEST_RUNNER_EXPORT_12312_DIR` is set and asserts zero truncation/overflow.
@MainActor
final class LargerTextMainScreens12312Tests: XCTestCase {

    private var exportDir: URL? {
        let raw = ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_12312_DIR"]
            ?? ProcessInfo.processInfo.environment["EXPORT_12312_DIR"]
        guard let raw, !raw.isEmpty else { return nil }
        return URL(fileURLWithPath: raw, isDirectory: true)
    }

    private var captureOnly: Bool {
        (ProcessInfo.processInfo.environment["TEST_RUNNER_CAPTURE_ONLY_12312"]
            ?? ProcessInfo.processInfo.environment["CAPTURE_ONLY_12312"]) == "1"
    }

    private func makeDecoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    // MARK: - Renderers

    private func uiCategory(for dynamicTypeSize: DynamicTypeSize) -> UIContentSizeCategory {
        switch dynamicTypeSize {
        case .accessibility5: return .accessibilityExtraExtraExtraLarge
        case .accessibility4: return .accessibilityExtraExtraLarge
        case .accessibility3: return .accessibilityExtraLarge
        case .accessibility2: return .accessibilityLarge
        case .accessibility1: return .accessibilityMedium
        case .xxxLarge: return .extraExtraExtraLarge
        case .xxLarge: return .extraExtraLarge
        case .xLarge: return .extraLarge
        default: return .large
        }
    }

    private func renderIntrinsic<V: View>(
        _ view: V,
        width: CGFloat = 390,
        dynamicTypeSize: DynamicTypeSize = .accessibility5,
        colorScheme: ColorScheme = .light,
        padOuter: Bool = true
    ) -> (image: UIImage, measuredWidth: CGFloat) {
        let uiCategory = self.uiCategory(for: dynamicTypeSize)
        let uiStyle: UIUserInterfaceStyle = colorScheme == .dark ? .dark : .light
        let bg = colorScheme == .dark ? Color.black : Color(uiColor: .systemGroupedBackground)

        let styled = Group {
            if padOuter {
                view
                    .frame(width: max(1, width - 32))
                    .padding(16)
            } else {
                view
            }
        }
        .fixedSize(horizontal: false, vertical: true)
        .frame(width: width)
        .background(bg)
        .ignoresSafeArea()
        .environment(\.colorScheme, colorScheme)
        .environment(\.dynamicTypeSize, dynamicTypeSize)
        .environment(\.horizontalSizeClass, .compact)
        .environmentObject(NavigationCoordinator())
        .environmentObject(PinManager())

        let host = hostForMeasurement(styled, at: dynamicTypeSize)
        host.overrideUserInterfaceStyle = uiStyle
        host.additionalSafeAreaInsets = .zero
        host.view.insetsLayoutMarginsFromSafeArea = false
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = uiCategory
        host.view.traitOverrides.preferredContentSizeCategory = uiCategory

        let initialSize = CGSize(width: width, height: 10)
        host.view.frame = CGRect(origin: .zero, size: initialSize)
        let measuredInitial = host.sizeThatFits(in: CGSize(width: width, height: 8000))
        let initialBounds = CGRect(origin: .zero, size: CGSize(width: width, height: max(120, ceil(measuredInitial.height) + 16)))

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: initialBounds)
        window.frame = initialBounds
        window.overrideUserInterfaceStyle = uiStyle
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        for _ in 0..<4 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let measuredFinal = host.sizeThatFits(in: CGSize(width: width, height: 8000))
        let finalHeight = max(120, ceil(measuredFinal.height))
        let finalBounds = CGRect(origin: .zero, size: CGSize(width: width, height: finalHeight))
        window.frame = finalBounds
        host.view.frame = finalBounds
        host.view.backgroundColor = colorScheme == .dark ? .black : .systemGroupedBackground
        for _ in 0..<4 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = finalHeight > 2600 ? 1.0 : (finalHeight > 1800 ? 1.5 : 2.0)
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: finalBounds.size, format: fmt).image { _ in
            _ = window.drawHierarchy(in: finalBounds, afterScreenUpdates: true)
        }
        return (image, measuredFinal.width)
    }

    private func renderViewport<V: View>(
        _ view: V,
        width: CGFloat = 390,
        height: CGFloat = 2400,
        dynamicTypeSize: DynamicTypeSize = .accessibility5,
        colorScheme: ColorScheme = .light
    ) -> UIImage {
        let uiCategory = self.uiCategory(for: dynamicTypeSize)
        let uiStyle: UIUserInterfaceStyle = colorScheme == .dark ? .dark : .light
        let auth = AuthManager()
        auth.user = AuthUser(
            id: 9001,
            email: nil,
            displayName: "Reader",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )
        auth.isLoading = false
        let checklistDefaults = UserDefaults(suiteName: "test.12312.checklist.\(UUID().uuidString)")!
        let checklist = FirstRunChecklistStore364A(defaults: checklistDefaults)
        checklist.dismissFromMyStuff()

        let wrapped = view
            .frame(width: width, height: height, alignment: .topLeading)
            .environment(\.colorScheme, colorScheme)
            .environment(\.dynamicTypeSize, dynamicTypeSize)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.firstRunChecklistStore364A, checklist)
            .environmentObject(NavigationCoordinator())
            .environmentObject(PinManager())
            .environmentObject(auth)

        let host = hostForMeasurement(wrapped, at: dynamicTypeSize)
        host.overrideUserInterfaceStyle = uiStyle
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = uiCategory
        host.view.traitOverrides.preferredContentSizeCategory = uiCategory

        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = uiStyle
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        host.view.frame = bounds
        host.view.backgroundColor = colorScheme == .dark ? .black : .systemGroupedBackground
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = height > 2600 ? 1.0 : (height > 2000 ? 1.5 : 2.0)
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            _ = window.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }
    }

    private func firstScrollView(in view: UIView) -> UIScrollView? {
        if let scroll = view as? UIScrollView { return scroll }
        for sub in view.subviews {
            if let found = firstScrollView(in: sub) { return found }
        }
        return nil
    }

    private func renderScrollableViewport<V: View>(
        _ view: V,
        width: CGFloat = 390,
        height: CGFloat = 2400,
        dynamicTypeSize: DynamicTypeSize = .accessibility5,
        colorScheme: ColorScheme = .light
    ) -> [UIImage] {
        let uiCategory = self.uiCategory(for: dynamicTypeSize)
        let uiStyle: UIUserInterfaceStyle = colorScheme == .dark ? .dark : .light
        let auth = AuthManager()
        auth.user = AuthUser(
            id: 9001,
            email: nil,
            displayName: "Reader",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )
        auth.isLoading = false
        let checklistDefaults = UserDefaults(suiteName: "test.12312.checklist.\(UUID().uuidString)")!
        let checklist = FirstRunChecklistStore364A(defaults: checklistDefaults)
        checklist.dismissFromMyStuff()

        let wrapped = view
            .frame(width: width, height: height, alignment: .topLeading)
            .environment(\.colorScheme, colorScheme)
            .environment(\.dynamicTypeSize, dynamicTypeSize)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.firstRunChecklistStore364A, checklist)
            .environmentObject(NavigationCoordinator())
            .environmentObject(PinManager())
            .environmentObject(auth)

        let host = hostForMeasurement(wrapped, at: dynamicTypeSize)
        host.overrideUserInterfaceStyle = uiStyle
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = uiCategory
        host.view.traitOverrides.preferredContentSizeCategory = uiCategory

        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = uiStyle
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        host.view.frame = bounds
        host.view.backgroundColor = colorScheme == .dark ? .black : .systemGroupedBackground
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = height > 2600 ? 1.25 : (height > 2000 ? 1.5 : 2.0)
        fmt.opaque = true

        var images: [UIImage] = []
        images.append(
            UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                _ = window.drawHierarchy(in: bounds, afterScreenUpdates: true)
            }
        )
        if let scroll = firstScrollView(in: window) {
            let minOffsetY = -scroll.adjustedContentInset.top
            let maxOffsetY = max(minOffsetY, scroll.contentSize.height + scroll.adjustedContentInset.bottom - scroll.bounds.height)
            if maxOffsetY > minOffsetY + 1 {
                scroll.setContentOffset(CGPoint(x: 0, y: maxOffsetY), animated: false)
                for _ in 0..<6 {
                    host.view.setNeedsLayout()
                    host.view.layoutIfNeeded()
                    RunLoop.current.run(until: Date().addingTimeInterval(0.04))
                }
                images.append(
                    UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                        _ = window.drawHierarchy(in: bounds, afterScreenUpdates: true)
                    }
                )
            }
        }
        return images
    }

    private func ocrLines(in image: UIImage) throws -> [String] {
        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }

    private func saveIfEnabled(_ image: UIImage, name: String) throws {
        guard let dir = exportDir else { return }
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        try XCTUnwrap(image.pngData()).write(
            to: dir.appendingPathComponent("\(name).png"),
            options: .atomic
        )
    }

    private func verifyRender(
        _ image: UIImage,
        measuredWidth: CGFloat? = nil,
        name: String,
        requiredTokens: [String],
        enforceNoEllipsis: Bool = true,
        file: StaticString = #filePath,
        line: UInt = #line
    ) throws {
        try verifyRender(
            [image],
            measuredWidth: measuredWidth,
            name: name,
            requiredTokens: requiredTokens,
            enforceNoEllipsis: enforceNoEllipsis,
            file: file,
            line: line
        )
    }

    private func verifyRender(
        _ images: [UIImage],
        measuredWidth: CGFloat? = nil,
        name: String,
        requiredTokens: [String],
        enforceNoEllipsis: Bool = true,
        file: StaticString = #filePath,
        line: UInt = #line
    ) throws {
        for (idx, image) in images.enumerated() {
            let suffixName = idx == 0 ? name : "\(name)-scroll\(idx)"
            try saveIfEnabled(image, name: suffixName)
        }
        var lines: [String] = []
        for image in images {
            lines.append(contentsOf: try ocrLines(in: image))
        }
        let joined = lines.joined(separator: " | ")
        let normalized = joined
            .replacingOccurrences(of: "- | ", with: "")
            .replacingOccurrences(of: "- ", with: "")
            .replacingOccurrences(of: " | ", with: " ")
            .replacingOccurrences(of: "\u{0422}PC", with: "TPC")
            .replacingOccurrences(of: "Maclntyre", with: "MacIntyre")
            .replacingOccurrences(of: "\\s*/\\s*", with: " / ", options: .regularExpression)
            .replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression)
        print("12312_OCR[\(name)] (w=\(measuredWidth.map { String(format: "%.1f", $0) } ?? "viewport")): \(joined)")
        if captureOnly { return }

        if let measuredWidth {
            XCTAssertLessThanOrEqual(
                measuredWidth,
                391.0,
                "\(name): exceeded 390pt viewport width (\(measuredWidth)pt)",
                file: file,
                line: line
            )
        }
        if enforceNoEllipsis {
            XCTAssertFalse(
                joined.contains("\u{2026}") || joined.contains("..."),
                "\(name): truncated text found in OCR: \(joined)",
                file: file,
                line: line
            )
        }
        for token in requiredTokens {
            XCTAssertTrue(
                normalized.localizedCaseInsensitiveContains(token),
                "\(name): missing '\(token)' in OCR: \(joined)",
                file: file,
                line: line
            )
        }
    }

    // MARK: - Discover Cards

    func testDiscoverMainCardsAtAX5AndDefault390() throws {
        // 1. DistributionCardView
        let distJSON = #"""
        {
          "id": 1231201,
          "name": "Which movie wins the biggest worldwide opening weekend of summer 2026?",
          "llm_sport_category": "entertainment",
          "source": "polymarket",
          "source_count": 2,
          "sources": ["polymarket", "kalshi"],
          "resolution_date": "2026-07-15T00:00:00Z",
          "discover_card": {
            "card_type": "outcome_distribution",
            "remaining_outcome_count": 24,
            "distribution_outcomes": [
              { "label": "Oklahoma City Thunder Championship Parade", "probability": 0.48, "rendered_percent": 48, "movement": 0.03 },
              { "label": "The Hunger Games: Sunrise on the Reaping", "probability": 0.004, "rendered_percent": 0, "movement": -0.01 }
            ]
          }
        }
        """#
        let dist = try makeDecoder().decode(FeedFuturesData.self, from: Data(distJSON.utf8))
        for (suffix, size) in [("ax5", DynamicTypeSize.accessibility5), ("xxxl", DynamicTypeSize.xxxLarge), ("xxl", DynamicTypeSize.xxLarge), ("xl", DynamicTypeSize.xLarge), ("large", DynamicTypeSize.large)] {
            let cap = renderIntrinsic(
                DistributionCardView(data: dist, navigationPath: .constant(NavigationPath())),
                dynamicTypeSize: size
            )
            let tokens = suffix != "large"
                ? [
                    "Which movie wins",
                    "Oklahoma City Thunder Championship Parade",
                    "The Hunger Games: Sunrise on the Reaping",
                    "Field and remaining outcomes",
                    "Distribution",
                    "2 sources",
                    "48%",
                    "<1%",
                    "+24"
                ]
                : [
                    "Which movie wins",
                    "Field and remaining outcomes",
                    "Distribution",
                    "2 sources",
                    "48%",
                    "<1%",
                    "+24"
                ]
            try verifyRender(
                cap.image,
                measuredWidth: cap.measuredWidth,
                name: "01-discover-distribution-\(suffix)",
                requiredTokens: tokens,
                enforceNoEllipsis: suffix != "large"
            )
        }

        // 2. NativeConceptDiscoverCard (active + settled WHAT-HIT)
        let activeConceptJSON = #"""
        {
          "key": "cycling:tour-de-france-2026",
          "name": "Tour de France General Classification Yellow Jersey Winner 2026",
          "domain": "cycling",
          "sport_label": "Cycling",
          "status": "scheduled",
          "start_date": "2026-12-10T10:00:00Z",
          "is_marquee": true,
          "leader": {
            "name": "Tadej Pogacar UAE Team Emirates",
            "probability": 0.62,
            "movement_24h": 0.04,
            "field_size": 30
          }
        }
        """#
        let settledConceptJSON = #"""
        {
          "key": "ufc:ufc-325-las-vegas",
          "name": "UFC 325 Championship Main Event in Las Vegas",
          "domain": "ufc",
          "sport_label": "UFC",
          "status": "completed",
          "marquee_whathit": true,
          "winner": "Alexandre Pantoja",
          "result_summary": "Submission Round 3 over Kai Asakura"
        }
        """#
        let activeConcept = try makeDecoder().decode(FeedConceptData.self, from: Data(activeConceptJSON.utf8))
        let settledConcept = try makeDecoder().decode(FeedConceptData.self, from: Data(settledConceptJSON.utf8))
        for (suffix, size) in [("ax5", DynamicTypeSize.accessibility5), ("xxxl", DynamicTypeSize.xxxLarge), ("xxl", DynamicTypeSize.xxLarge), ("xl", DynamicTypeSize.xLarge), ("large", DynamicTypeSize.large)] {
            let view = VStack(spacing: 14) {
                NativeConceptDiscoverCard(
                    data: activeConcept,
                    headline: "Starts soon",
                    feedContext: "Mountain stages open across the Pyrenees with Pogacar favored.",
                    navigationPath: .constant(NavigationPath())
                )
                NativeConceptDiscoverCard(
                    data: settledConcept,
                    headline: nil,
                    feedContext: nil,
                    navigationPath: .constant(NavigationPath())
                )
            }
            let cap = renderIntrinsic(view, dynamicTypeSize: size)
            let tokens = suffix != "large"
                ? [
                    "Tour de France General Classification",
                    "Tadej Pogacar UAE Team Emirates",
                    "62%",
                    "field of 30",
                    "Alexandre Pantoja",
                    "WON",
                    "Submission Round 3 over Kai Asakura"
                ]
                : [
                    "Tour de France General Classification",
                    "Tadej Pogacar",
                    "62%",
                    "field of 30",
                    "Alexandre Pantoja",
                    "WON",
                    "Submission Round 3"
                ]
            try verifyRender(
                cap.image,
                measuredWidth: cap.measuredWidth,
                name: "02-discover-concept-\(suffix)",
                requiredTokens: tokens,
                enforceNoEllipsis: suffix != "large"
            )
        }

        // 3. NativeTournamentDiscoverCard (long tournament + long runner surnames)
        let tourneyJSON = #"""
        {
          "key": "pga-players-championship-2026",
          "name": "THE PLAYERS Championship at TPC Sawgrass Stadium Course",
          "tour": "pga",
          "tour_label": "PGA TOUR",
          "venue": "TPC Sawgrass",
          "location": "Ponte Vedra Beach, FL",
          "schedule_status": "in_progress",
          "marquee_whathit": false,
          "golfers": [
            {"name": "Scottie Scheffler", "probability": 0.39, "rendered_percent": 39, "rank": 1, "movement_24h": 0.084},
            {"name": "Aberg-Christensen", "probability": 0.18, "rendered_percent": 18, "rank": 2, "movement_24h": 0.021},
            {"name": "MacIntyre-Campbell", "probability": 0.12, "rendered_percent": 12, "rank": 3, "movement_24h": -0.011},
            {"name": "Fleetwood-Hovland", "probability": 0.09, "rendered_percent": 9, "rank": 4, "movement_24h": 0.005}
          ]
        }
        """#
        let tourney = try makeDecoder().decode(FeedTournamentData.self, from: Data(tourneyJSON.utf8))
        for (suffix, size) in [("ax5", DynamicTypeSize.accessibility5), ("xxxl", DynamicTypeSize.xxxLarge), ("xxl", DynamicTypeSize.xxLarge), ("xl", DynamicTypeSize.xLarge), ("large", DynamicTypeSize.large)] {
            let cap = renderIntrinsic(
                NativeTournamentDiscoverCard(
                    data: tourney,
                    feedContext: "Round 3 underway in Ponte Vedra Beach with gusting coastal winds.",
                    navigationPath: .constant(NavigationPath())
                ),
                dynamicTypeSize: size
            )
            let tokens = suffix != "large"
                ? [
                    "PLAYERS Championship",
                    "Scottie Scheffler",
                    "Aberg",
                    "Christensen",
                    "MacIntyre",
                    "Campbell",
                    "Fleetwood",
                    "Hovland",
                    "39%",
                    "18%"
                ]
                : [
                    "PLAYERS Championship",
                    "Scottie Scheffler",
                    "39%",
                    "18%"
                ]
            try verifyRender(
                cap.image,
                measuredWidth: cap.measuredWidth,
                name: "03-discover-tournament-\(suffix)",
                requiredTokens: tokens,
                enforceNoEllipsis: suffix != "large"
            )
        }

        // 4. NativeGuessCard (event matchup)
        let guessEventJSON = #"""
        {
          "id": 1231204,
          "sport": "americanfootball_nfl",
          "sport_name": "NFL",
          "home_team": "Washington Commanders",
          "away_team": "San Francisco 49ers",
          "status": "scheduled",
          "commence_time": "2026-12-06T18:00:00Z",
          "home_team_data": { "abbreviation": "WAS", "short_name": "Washington Commanders", "primary_color": "#5A1414" },
          "away_team_data": { "abbreviation": "SF", "short_name": "San Francisco 49ers", "primary_color": "#AA0000" },
          "current_odds": { "home_probability": 0.42, "away_probability": 0.58 }
        }
        """#
        let guessEvent = try makeDecoder().decode(FeedEventData.self, from: Data(guessEventJSON.utf8))
        for (suffix, size) in [("ax5", DynamicTypeSize.accessibility5), ("xxxl", DynamicTypeSize.xxxLarge), ("xxl", DynamicTypeSize.xxLarge), ("xl", DynamicTypeSize.xLarge), ("large", DynamicTypeSize.large)] {
            let cap = renderIntrinsic(
                NativeGuessCard(event: guessEvent, fixedThresholdForTest: 55),
                dynamicTypeSize: size
            )
            try verifyRender(
                cap.image,
                measuredWidth: cap.measuredWidth,
                name: "04-discover-guess-\(suffix)",
                requiredTokens: [
                    "What's the probability?",
                    "49ers",
                    "Commanders",
                    "Higher",
                    "Lower"
                ]
            )
        }

        // 5. DiscoverPairedMetricCardView (footer links width overflow check)
        let pairedJSON = #"""
        {
          "set_id": "academy-awards-2027-picture",
          "category": "entertainment",
          "kicker": "ACADEMY AWARDS 2027 · BEST PICTURE",
          "title": "One Battle After Another leads Best Picture",
          "subtitle": "Sorted by wins %, ties broken by nominated %",
          "stage_1_label": "Nominated",
          "stage_2_label": "Wins Best Picture",
          "stage_1_settled": false,
          "stage_1_market": { "id": 5165726 },
          "stage_2_market": { "id": 6173044 },
          "entries": [
            { "subject_key": "item-1", "subject": "One Battle After Another", "detail": "Warner Bros.", "stage_1_market_id": 5165726, "stage_1_probability": 0.94, "stage_2_market_id": 6173044, "stage_2_probability": 0.44 },
            { "subject_key": "item-2", "subject": "The Odyssey", "detail": "Universal Pictures", "stage_1_market_id": 5165726, "stage_1_probability": 0.87, "stage_2_market_id": 6173044, "stage_2_probability": 0.29 }
          ]
        }
        """#
        let pairedSet = try makeDecoder().decode(PairedMetricSet.self, from: Data(pairedJSON.utf8))
        for (suffix, size) in [("ax5", DynamicTypeSize.accessibility5), ("xxxl", DynamicTypeSize.xxxLarge), ("xxl", DynamicTypeSize.xxLarge), ("xl", DynamicTypeSize.xLarge), ("large", DynamicTypeSize.large)] {
            let card = DiscoverPairedMetricCardView(
                set: pairedSet,
                form: .pairedBarsTop5Expandable,
                allowsRouteLinks: true,
                containerDestination: ("academy-awards-2027", "Academy Awards 2027"),
                onOpenMarket: { _ in },
                onOpenCollection: { _, _ in }
            )
            let cap = renderIntrinsic(card, dynamicTypeSize: size)
            try verifyRender(
                cap.image,
                measuredWidth: cap.measuredWidth,
                name: "05-discover-paired-metric-\(suffix)",
                requiredTokens: [
                    "One Battle After Another",
                    "Wins Best Picture market",
                    "Academy Awards 2027 collection"
                ],
                enforceNoEllipsis: suffix != "large"
            )
        }

        // 6. FuturesCardView
        let futuresCardJSON = #"""
        {
          "id": 1231206,
          "name": "Who will win the 2027 NBA Finals Championship?",
          "llm_sport_category": "basketball",
          "source_count": 2,
          "sources": ["kalshi", "polymarket"],
          "top_outcomes": [
            { "id": 1, "name": "Oklahoma City Thunder", "probability": 0.34, "rendered_percent": 34, "rank": 1, "movement": 0.02 },
            { "id": 2, "name": "Minnesota Timberwolves", "probability": 0.18, "rendered_percent": 18, "rank": 2, "movement": -0.01 },
            { "id": 3, "name": "San Francisco Warriors", "probability": 0.09, "rendered_percent": 9, "rank": 3 }
          ],
          "outcome_count": 16
        }
        """#
        let futuresCardData = try makeDecoder().decode(FeedFuturesData.self, from: Data(futuresCardJSON.utf8))
        for (suffix, size) in [("ax5", DynamicTypeSize.accessibility5), ("xxxl", DynamicTypeSize.xxxLarge), ("xxl", DynamicTypeSize.xxLarge), ("xl", DynamicTypeSize.xLarge), ("large", DynamicTypeSize.large)] {
            let cap = renderIntrinsic(
                FuturesCardView(futures: futuresCardData)
                    .padding(14)
                    .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 14)),
                dynamicTypeSize: size
            )
            try verifyRender(
                cap.image,
                measuredWidth: cap.measuredWidth,
                name: "06-discover-futures-\(suffix)",
                requiredTokens: [
                    "2027 NBA Finals Championship",
                    "Oklahoma City Thunder",
                    "Minnesota Timberwolves",
                    "34%",
                    "18%"
                ]
            )
        }
    }

    // MARK: - Game Page (EventDetailView Game Info / Sources / Line Movement + Player Props + Related Futures)

    func testGamePageSectionsAtAX5AndDefault390() async throws {
        let eventJSON = #"""
        {
          "id": 1231210,
          "sport": "americanfootball_nfl",
          "home_team": "Washington Commanders",
          "away_team": "San Francisco 49ers",
          "commence_time": "2026-11-29T18:00:00Z",
          "status": "live",
          "home_score": 21,
          "away_score": 24,
          "home_team_data": { "abbreviation": "WAS", "record": "8-4", "primary_color": "#5A1414" },
          "away_team_data": { "abbreviation": "SF", "record": "9-3", "primary_color": "#AA0000" },
          "current_odds": {
            "home_probability": 0.37,
            "away_probability": 0.63,
            "home_rendered_percent": 37,
            "away_rendered_percent": 63,
            "projected_home_score": 27.5,
            "projected_away_score": 30.2,
            "updated_at": "2026-11-29T19:45:00Z"
          },
          "opening_odds": {
            "home_probability": 0.45,
            "away_probability": 0.55,
            "home_rendered_percent": 45,
            "away_rendered_percent": 55
          },
          "espn": {
            "period": "3",
            "game_clock": "6:12",
            "broadcast": "CBS / Paramount+"
          },
          "win_probability_sources": {
            "betting": { "value": 0.36, "display_name": "Sportsbooks" },
            "kalshi": { "value": 0.38, "display_name": "Kalshi" },
            "polymarket": { "value": 0.37, "display_name": "Polymarket" }
          },
          "bookmaker_odds": [
            { "bookmaker": "DraftKings", "home_moneyline": 145, "away_moneyline": -170, "home_probability": 0.38, "away_probability": 0.62, "spread": 3.5, "over_under": 49.5 },
            { "bookmaker": "FanDuel", "home_moneyline": 150, "away_moneyline": -175, "home_probability": 0.37, "away_probability": 0.63, "spread": 3.5, "over_under": 49.0 }
          ]
        }
        """#
        let emptyRelatedJSON = #"""
        { "event_id": 1231210, "home_team": "Washington Commanders", "away_team": "San Francisco 49ers" }
        """#
        let emptyMarketsJSON = #"""
        { "event_id": 1231210, "home_team": "Washington Commanders", "away_team": "San Francisco 49ers", "status": "live" }
        """#
        let lineMovementJSON = #"""
        {
          "event_id": 1231210,
          "movements": [
            {
              "timestamp_start": "2026-11-29T18:10:00Z",
              "timestamp_end": "2026-11-29T18:35:00Z",
              "home_prob_before": 0.45,
              "home_prob_after": 0.37,
              "change": -0.08,
              "magnitude": 0.08,
              "direction": "down",
              "context": "Fourth-down conversion on the San Francisco 49ers opening drive.",
              "is_major": true
            }
          ],
          "explanation": "San Francisco pushed ahead in the third quarter on back-to-back scoring drives.",
          "disagreement_explanation": "Prediction markets lean 3 points lower on Washington than sportsbooks.",
          "disagreement_data": {
            "sportsbook_home_prob": 0.36,
            "prediction_market_home_prob": 0.39,
            "source": "kalshi",
            "divergence": 0.03
          }
        }
        """#
        let detail = try makeDecoder().decode(EventDetail.self, from: Data(eventJSON.utf8))
        let emptyRelated = try makeDecoder().decode(RelatedFuturesResponse.self, from: Data(emptyRelatedJSON.utf8))
        let emptyMarkets = try makeDecoder().decode(GameMarketsResponse.self, from: Data(emptyMarketsJSON.utf8))
        let lineMove = try makeDecoder().decode(LineMovementResponse.self, from: Data(lineMovementJSON.utf8))

        let client = MockEventDetailClient12312(
            event: detail,
            relatedFutures: emptyRelated,
            gameMarkets: emptyMarkets,
            lineMovement: lineMove
        )
        let vm = EventDetailViewModel(eventId: detail.id, client: client)
        await vm.load(fresh: false, awaitingOptionalSections: true)

        let priorExpand = UserDefaults.standard.object(forKey: LaunchRig.expandSectionsKey)
        UserDefaults.standard.set(true, forKey: LaunchRig.expandSectionsKey)
        defer {
            if let priorExpand {
                UserDefaults.standard.set(priorExpand, forKey: LaunchRig.expandSectionsKey)
            } else {
                UserDefaults.standard.removeObject(forKey: LaunchRig.expandSectionsKey)
            }
        }

        for (suffix, size, height) in [
            ("ax5", DynamicTypeSize.accessibility5, CGFloat(2550)),
            ("xxxl", DynamicTypeSize.xxxLarge, CGFloat(1950)),
            ("xxl", DynamicTypeSize.xxLarge, CGFloat(1750)),
            ("xl", DynamicTypeSize.xLarge, CGFloat(1600)),
            ("large", DynamicTypeSize.large, CGFloat(1450))
        ] {
            let view = NavigationStack {
                EventDetailView(eventId: detail.id)
                    .withLoadedEventForTest12278(detail, viewModel: vm)
            }
            let img = renderViewport(view, width: 390, height: height, dynamicTypeSize: size)
            let detailTokens: [String] = switch suffix {
            case "ax5":
                ["Latest number's", "Sportsbooks", "Kalshi", "Polymarket", "Game Info", "CBS / Paramount+"]
            case "xxxl":
                ["Latest number's", "Sports", "books", "Kalshi", "Game Info", "CBS / Paramount+"]
            default:
                ["Latest number's", "books", "Kalshi", "Game Info", "CBS / Paramount+"]
            }
            try verifyRender(
                img,
                name: "07-game-page-detail-\(suffix)",
                requiredTokens: detailTokens,
                enforceNoEllipsis: suffix != "large"
            )
        }

        if let priorExpand {
            UserDefaults.standard.set(priorExpand, forKey: LaunchRig.expandSectionsKey)
        } else {
            UserDefaults.standard.removeObject(forKey: LaunchRig.expandSectionsKey)
        }

        // 8. PlayerPropsCardView (long team names + participation rule + unpriced finished stat)
        let propsJSON = #"""
        [
          {
            "market_name": "Passing Yards",
            "outcome_name": "Brock Purdy: 250+ Passing Yards",
            "threshold": 250,
            "over_probability": 0.64,
            "source": "kalshi",
            "movement": 0.05,
            "player_team": "away",
            "pregame_mark": 0.59,
            "actual": 274,
            "hit": true
          },
          {
            "market_name": "Passing Yards",
            "outcome_name": "Jayden Daniels: 225+ Passing Yards",
            "threshold": 225,
            "over_probability": 0.52,
            "source": "polymarket",
            "player_team": "home",
            "actual": 210,
            "hit": false
          },
          {
            "market_name": "Receptions",
            "outcome_name": "Terry McLaurin: 6+ Receptions",
            "threshold": 6,
            "over_probability": null,
            "source": "kalshi",
            "player_team": "home",
            "actual": 7,
            "hit": true
          }
        ]
        """#
        let props = try makeDecoder().decode([GameMarketPlayerProp].self, from: Data(propsJSON.utf8))
        for (suffix, size) in [("ax5", DynamicTypeSize.accessibility5), ("xxxl", DynamicTypeSize.xxxLarge), ("xxl", DynamicTypeSize.xxLarge), ("xl", DynamicTypeSize.xLarge), ("large", DynamicTypeSize.large)] {
            let cap = renderIntrinsic(
                PlayerPropsCardView(
                    playerProps: props,
                    homeTeam: "Washington Commanders",
                    awayTeam: "San Francisco 49ers",
                    homeColor: Color(hex: "#5A1414"),
                    awayColor: Color(hex: "#AA0000"),
                    eventStatus: "completed",
                    commenceTime: Date(timeIntervalSince1970: 1_795_000_000),
                    homeAbbreviation: "Commanders",
                    awayAbbreviation: "49ers",
                    sportKey: "americanfootball_nfl"
                ),
                dynamicTypeSize: size
            )
            try verifyRender(
                cap.image,
                measuredWidth: cap.measuredWidth,
                name: "08-game-page-player-props-\(suffix)",
                requiredTokens: [
                    "Player Props",
                    "49ers",
                    "Commanders",
                    "Brock Purdy",
                    "Passing Yards",
                    "Receptions",
                    "Final 7"
                ]
            )
        }

        // 9. RelatedFuturesView (Season Futures: Awards, Season Outlook 2-col, Stat Leaders, Trade Watch)
        let relatedJSON = #"""
        {
          "event_id": 1231210,
          "home_team": "Washington Commanders",
          "away_team": "San Francisco 49ers",
          "home_team_futures": [
            {
              "market_id": 9101,
              "market_name": "AP NFL Offensive Rookie of the Year",
              "clean_label": "Offensive Rookie of the Year",
              "display_category": "award",
              "category": "award",
              "source": "kalshi",
              "outcome_id": 91011,
              "outcome_name": "Jayden Daniels",
              "probability": 0.44,
              "probability_change_24h": 0.03
            },
            {
              "market_id": 9102,
              "market_name": "Washington Commanders Regular Season Wins Over 10.5",
              "clean_label": "Regular Season Wins Over 10.5",
              "display_category": "season_stat",
              "category": "win_total",
              "source": "polymarket",
              "outcome_id": 91021,
              "outcome_name": "Washington Commanders",
              "probability": 0.58
            },
            {
              "market_id": 9103,
              "market_name": "NFC Championship Winner 2026-27",
              "clean_label": "NFC Championship Winner",
              "display_category": "championship",
              "category": "championship",
              "source": "kalshi",
              "outcome_id": 91031,
              "outcome_name": "Washington Commanders",
              "probability": 0.16,
              "rank": 5
            }
          ],
          "away_team_futures": [
            {
              "market_id": 9201,
              "market_name": "AP NFL Offensive Player of the Year",
              "clean_label": "Offensive Player of the Year",
              "display_category": "award",
              "category": "award",
              "source": "kalshi",
              "outcome_id": 92011,
              "outcome_name": "Christian McCaffrey",
              "probability": 0.31,
              "probability_change_24h": -0.02
            },
            {
              "market_id": 9202,
              "market_name": "San Francisco 49ers Regular Season Wins Over 11.5",
              "clean_label": "Regular Season Wins Over 11.5",
              "display_category": "season_stat",
              "category": "win_total",
              "source": "kalshi",
              "outcome_id": 92021,
              "outcome_name": "San Francisco 49ers",
              "probability": 0.67
            },
            {
              "market_id": 9203,
              "market_name": "Will Deebo Samuel be traded before the deadline?",
              "clean_label": "Deebo Samuel Trade Watch",
              "display_category": "trade",
              "category": "trade",
              "source": "polymarket",
              "outcome_id": 92031,
              "outcome_name": "Yes",
              "probability": 0.22
            }
          ]
        }
        """#
        let related = try makeDecoder().decode(RelatedFuturesResponse.self, from: Data(relatedJSON.utf8))
        for (suffix, size) in [("ax5", DynamicTypeSize.accessibility5), ("xxxl", DynamicTypeSize.xxxLarge), ("xxl", DynamicTypeSize.xxLarge), ("xl", DynamicTypeSize.xLarge), ("large", DynamicTypeSize.large)] {
            let cap = renderIntrinsic(
                RelatedFuturesView(
                    eventId: 1231210,
                    awayTeamColor: Color(hex: "#AA0000"),
                    homeTeamColor: Color(hex: "#5A1414"),
                    awayTeam: "San Francisco 49ers",
                    homeTeam: "Washington Commanders",
                    sportKey: "americanfootball_nfl",
                    preloadedData: related
                ),
                dynamicTypeSize: size
            )
            let tokens = suffix != "large"
                ? [
                    "Season",
                    "Futures",
                    "Jayden Daniels",
                    "Christian McCaffrey",
                    "Regular Season Wins Over 11.5",
                    "Regular Season Wins Over 10.5",
                    "Will Deebo Samuel be traded before the deadline?",
                    "67%",
                    "58%"
                ]
                : [
                    "Season Futures",
                    "Jayden Daniels",
                    "Christian McCaffrey",
                    "Regular Season Wins Over 11.5",
                    "Regular Season Wins Over 10.5",
                    "67%",
                    "58%"
                ]
            try verifyRender(
                cap.image,
                measuredWidth: cap.measuredWidth,
                name: "09-game-page-related-futures-\(suffix)",
                requiredTokens: tokens,
                enforceNoEllipsis: suffix != "large"
            )
        }

        // 12. RelatedMarketsCatalogView (open state with long market names)
        let catalogRows = RelatedMarketsCatalog.rows(
            home: related.homeTeamFutures ?? [],
            away: related.awayTeamFutures ?? []
        )
        for (suffix, size, height) in [
            ("ax5", DynamicTypeSize.accessibility5, CGFloat(2400)),
            ("xxxl", DynamicTypeSize.xxxLarge, CGFloat(860)),
            ("xxl", DynamicTypeSize.xxLarge, CGFloat(740)),
            ("xl", DynamicTypeSize.xLarge, CGFloat(640)),
            ("large", DynamicTypeSize.large, CGFloat(520))
        ] {
            let catalogView = ScrollView {
                RelatedMarketsCatalogView(
                    rows: catalogRows,
                    accent: Color(hex: "#AA0000"),
                    initiallyOpen: true
                )
                .padding(16)
                .background(Color.cardBackground)
                .clipShape(RoundedRectangle(cornerRadius: 16))
                .padding(16)
            }
            let img = renderViewport(catalogView, width: 390, height: height, dynamicTypeSize: size)
            try verifyRender(
                img,
                name: "12-game-page-related-catalog-\(suffix)",
                requiredTokens: [
                    "Browse",
                    "related",
                    "markets",
                    "Player of the Year",
                    "Christian McCaffrey",
                    "Offensive Rookie of the Year",
                    "Jayden Daniels"
                ],
                enforceNoEllipsis: suffix != "large"
            )
        }
    }

    // MARK: - My Stuff

    func testMyStuffAtAX5AndDefault390() async throws {
        // 10. MyStuffLandingView295A (Moved markets + Next for you)
        let movedMarket = MyStuffMarketItem295A(
            id: "8801:okc",
            marketId: 8801,
            marketTitle: "2027 NBA Finals Championship Winner",
            outcomeLabel: "Oklahoma City Thunder",
            subjectName: "Oklahoma City Thunder",
            logoUrl: nil,
            primaryColor: "#007AC1",
            probability: 0.34,
            changePoints: 6,
            movementNote: "Up 6 points since your last visit",
            sourceMark: nil
        )
        let nextMarket = MyStuffMarketItem295A(
            id: "8802:min",
            marketId: 8802,
            marketTitle: "Win Western Conference Championship",
            outcomeLabel: "Minnesota Timberwolves",
            subjectName: "Minnesota Timberwolves",
            logoUrl: nil,
            primaryColor: "#0C2340",
            probability: 0.22,
            changePoints: nil,
            movementNote: nil,
            sourceMark: nil
        )
        let snapshot = MyStuffLandingViewModel295A.PreloadedSnapshot(
            liveEvents: [],
            nextEvents: [],
            nextMarkets: [nextMarket],
            movedEntries: [
                MyStuffMovedEntry295A(
                    id: "moved-8801",
                    movementSummary: "Up 6 points since your last visit",
                    magnitudePoints: 6,
                    payload: .market(movedMarket)
                )
            ],
            discoverItems: []
        )

        let defaults = UserDefaults(suiteName: "test.12312.mystuff.\(UUID().uuidString)")!
        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.team(slug: "oklahoma-city-thunder", teamId: 11, name: "Oklahoma City Thunder", sportKey: "basketball_nba"))

        for (suffix, size, height) in [
            ("ax5", DynamicTypeSize.accessibility5, CGFloat(2200)),
            ("xxxl", DynamicTypeSize.xxxLarge, CGFloat(1650)),
            ("xxl", DynamicTypeSize.xxLarge, CGFloat(1500)),
            ("xl", DynamicTypeSize.xLarge, CGFloat(1350)),
            ("large", DynamicTypeSize.large, CGFloat(1200))
        ] {
            let landing = NavigationStack {
                MyStuffLandingView295A(
                    landingVM: MyStuffLandingViewModel295A(preloaded: snapshot),
                    path: .constant(NavigationPath()),
                    onOpenDiscover: {},
                    onManagePins: {},
                    onRefresh: {}
                )
                .navigationTitle("My Stuff")
                .navigationBarTitleDisplayMode(.large)
            }
            .environment(\.followManager295A, followManager)

            let imgs = renderScrollableViewport(landing, width: 390, height: height, dynamicTypeSize: size)
            try verifyRender(
                imgs,
                name: "10-mystuff-landing-\(suffix)",
                requiredTokens: (size.isAccessibilitySize ? ["Next", "for you"] : ["Next for you"]) + [
                    "Minnesota Timberwolves",
                    "Win Western Conference Championship",
                    "Moved",
                    "since your last visit",
                    "Oklahoma City Thunder",
                    "2027 NBA Finals Championship Winner",
                    "34%",
                    "See all on Discover",
                    "About Bain Luck"
                ]
            )
        }

        // 11. MyStuffView (PlayoffJourneyCard + TeamFuturesSection)
        let myFeedJSON = #"""
        {
          "items": [
            {
              "type": "futures",
              "score": 99,
              "data": {
                "id": 913169,
                "name": "Who will win the 2027 NBA Finals Championship?",
                "llm_sport_category": "basketball",
                "top_outcomes": [
                  { "id": 1, "name": "Minnesota Timberwolves", "probability": 0.11, "rank": 5 }
                ]
              }
            }
          ],
          "total": 1,
          "limit": 100,
          "offset": 0,
          "has_more": false
        }
        """#
        let myFuturesJSON = #"""
        {
          "items": [
            {"outcome_id": 1, "outcome_name": "Minnesota Timberwolves", "market_id": 501, "market_name": "Make the NBA Playoffs", "probability": 0.82, "matched_team": {"id": 10, "name": "Minnesota Timberwolves", "primary_color": "#0C2340"}},
            {"outcome_id": 2, "outcome_name": "Minnesota Timberwolves", "market_id": 503, "market_name": "Win Western Conference Championship", "probability": 0.22, "matched_team": {"id": 10, "name": "Minnesota Timberwolves", "primary_color": "#0C2340"}},
            {"outcome_id": 3, "outcome_name": "Minnesota Timberwolves", "market_id": 504, "market_name": "2027 NBA Finals Championship Winner", "probability": 0.11, "matched_team": {"id": 10, "name": "Minnesota Timberwolves", "primary_color": "#0C2340"}},
            {"outcome_id": 4, "outcome_name": "Anthony Edwards", "market_id": 508, "market_name": "NBA Most Valuable Player 2026-27", "probability": 0.14, "matched_team": {"id": 10, "name": "Minnesota Timberwolves", "primary_color": "#0C2340"}},
            {"outcome_id": 5, "outcome_name": "San Francisco 49ers", "market_id": 509, "market_name": "Win NFC West Division", "probability": 0.56, "matched_team": {"id": 20, "name": "San Francisco 49ers", "primary_color": "#AA0000"}}
          ],
          "team_ids": [10, 20],
          "total_count": 5
        }
        """#
        let myFeed = try makeDecoder().decode(FeedResponse.self, from: Data(myFeedJSON.utf8))
        let myFutures = try makeDecoder().decode(TeamFuturesResponse.self, from: Data(myFuturesJSON.utf8))
        let myClient = MockMyStuffClient12312(feed: myFeed, futures: myFutures)
        let myVM = MyStuffViewModel(client: myClient, telemetry: nil, autoRefreshEnabled: false)
        await myVM.startLoad()

        for (suffix, size, height) in [
            ("ax5", DynamicTypeSize.accessibility5, CGFloat(2680)),
            ("xxxl", DynamicTypeSize.xxxLarge, CGFloat(1950)),
            ("xxl", DynamicTypeSize.xxLarge, CGFloat(1700)),
            ("xl", DynamicTypeSize.xLarge, CGFloat(1500)),
            ("large", DynamicTypeSize.large, CGFloat(1200))
        ] {
            let imgs = renderScrollableViewport(MyStuffView(viewModelForTest: myVM), width: 390, height: height, dynamicTypeSize: size)
            try verifyRender(
                imgs,
                name: "11-mystuff-futures-\(suffix)",
                requiredTokens: [
                    "Minnesota Timberwolves",
                    "PLAYOFFS",
                    "Anthony Edwards",
                    "TEAM MARKETS",
                    "San Francisco 49ers"
                ]
            )
        }
    }
}
#endif
