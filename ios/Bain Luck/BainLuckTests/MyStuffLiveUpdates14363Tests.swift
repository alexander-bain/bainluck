import Combine
import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

private final class ScriptedMyStuffFeedProvider14363: MyStuffFeedProviding, @unchecked Sendable {
    private let lock = NSLock()
    private var responses: [FeedResponse]
    private var index = 0
    private(set) var recordedBypassFlags: [Bool] = []
    private(set) var callCount = 0

    init(responses: [FeedResponse]) {
        self.responses = responses
    }

    func appendResponse(_ response: FeedResponse) {
        lock.withLock {
            responses.append(response)
        }
    }

    nonisolated func fetchMyTeamsFeed() async throws -> FeedResponse {
        try await fetchMyTeamsFeed(bypassCache: false)
    }

    nonisolated func fetchMyTeamsFeed(bypassCache: Bool) async throws -> FeedResponse {
        lock.withLock {
            recordedBypassFlags.append(bypassCache)
            callCount += 1
            let safeIndex = min(index, max(0, responses.count - 1))
            if index + 1 < responses.count {
                index += 1
            }
            return responses[safeIndex]
        }
    }

    nonisolated func fetchMyTeamFuturesSection(limit: Int) async throws -> TeamFuturesResponse {
        _ = limit
        return TeamFuturesResponse(items: [], teamIds: [], totalCount: 0)
    }
}

@MainActor
private final class ScenePhaseDriver14363: ObservableObject {
    @Published var phase: ScenePhase = .active
}

private struct ScenePhaseHostedMyStuff14363: View {
    @ObservedObject var driver: ScenePhaseDriver14363
    let landingVM: MyStuffLandingViewModel295A
    let pinContent: SavedPinContentViewModel
    let feedVM: MyStuffViewModel

    var body: some View {
        NavigationStack {
            MyStuffView(
                landingVMForTest: landingVM,
                pinContentForTest: pinContent,
                feedVMForTest: feedVM
            )
        }
        .environment(\.scenePhase, driver.phase)
    }
}

@MainActor
final class MyStuffLiveUpdates14363Tests: XCTestCase {
    private struct OCRBox14363 {
        let text: String
        let minYPoints: CGFloat
    }

    private func makeIsolatedDefaults() -> UserDefaults {
        let suite = "MyStuffLiveUpdates14363.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return defaults
    }

    private func makeEventJSON(
        id: Int,
        sport: String = "basketball_nba",
        sportName: String = "NBA",
        awayTeam: String,
        homeTeam: String,
        commenceTime: String,
        status: String,
        awayScore: Int? = nil,
        homeScore: Int? = nil,
        awayProb: Double = 0.50,
        homeProb: Double = 0.50
    ) -> String {
        let awayScorePart = awayScore.map { "\"away_score\": \($0)," } ?? ""
        let homeScorePart = homeScore.map { "\"home_score\": \($0)," } ?? ""
        return """
        {
          "type": "event",
          "score": 92,
          "data": {
            "id": \(id),
            "sport": "\(sport)",
            "sport_name": "\(sportName)",
            "away_team": "\(awayTeam)",
            "home_team": "\(homeTeam)",
            "commence_time": "\(commenceTime)",
            "status": "\(status)",
            \(awayScorePart)
            \(homeScorePart)
            "current_odds": {"away_probability": \(awayProb), "home_probability": \(homeProb)}
          }
        }
        """
    }

    private func decodeFeedResponse(itemsJSON: [String]) throws -> FeedResponse {
        let raw = #"{"items":[\#(itemsJSON.joined(separator: ","))],"total":\#(itemsJSON.count),"limit":50,"offset":0,"has_more":false}"#
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(FeedResponse.self, from: Data(raw.utf8))
    }

    private func makeSignedInAuth() -> AuthManager {
        let auth = AuthManager(restoreOnInit: false)
        auth.isLoading = false
        auth.user = AuthUser(
            id: 901_4363,
            email: "reader@example.com",
            displayName: "Reader",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )
        return auth
    }

    private func mountHarness<V: View>(
        _ view: V,
        width: CGFloat = 390,
        height: CGFloat = 920,
        typeSize: DynamicTypeSize = .large,
        scheme: ColorScheme = .light
    ) -> (host: UIViewController, window: UIWindow) {
        let wrapped = view
            .frame(width: width, height: height)
            .environment(\.colorScheme, scheme)
            .environment(\.horizontalSizeClass, .compact)
        let host = hostForMeasurement(wrapped, at: typeSize)
        let style: UIUserInterfaceStyle = scheme == .dark ? .dark : .light
        host.overrideUserInterfaceStyle = style
        let rect = CGRect(x: 0, y: 0, width: width, height: height)
        host.view.frame = rect

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: rect)
        window.frame = rect
        window.overrideUserInterfaceStyle = style
        window.rootViewController = host
        window.makeKeyAndVisible()
        return (host, window)
    }

    private func snapshot(host: UIViewController, scheme: ColorScheme = .light) -> UIImage {
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(bounds: host.view.bounds, format: fmt).image { ctx in
            let bg = (scheme == .dark) ? UIColor(white: 0.08, alpha: 1.0) : UIColor.white
            bg.setFill()
            ctx.fill(host.view.bounds)
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }
    }

    private func ocrBoxes(_ image: UIImage, canvasHeight: CGFloat = 920) throws -> [OCRBox14363] {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        let cg = try XCTUnwrap(image.cgImage)
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { obs in
            guard let text = obs.topCandidates(1).first?.string else { return nil }
            return OCRBox14363(text: text, minYPoints: (1.0 - obs.boundingBox.maxY) * canvasHeight)
        }
    }

    private func rasterVerticalShiftPoints(
        before: UIImage,
        after: UIImage,
        aroundMinYPoints approxY: CGFloat,
        bandHeightPoints: CGFloat = 14,
        maxXPoints: CGFloat = 180
    ) throws -> CGFloat {
        let cg1 = try XCTUnwrap(before.cgImage)
        let cg2 = try XCTUnwrap(after.cgImage)
        XCTAssertEqual(cg1.width, cg2.width)
        XCTAssertEqual(cg1.height, cg2.height)
        let scale = max(1, Int(before.scale.rounded()))
        let w = cg1.width
        let h = cg1.height
        let byteCount = w * h * 4
        var b1 = [UInt8](repeating: 0, count: byteCount)
        var b2 = [UInt8](repeating: 0, count: byteCount)
        let cs = CGColorSpaceCreateDeviceRGB()
        let info = CGImageAlphaInfo.premultipliedLast.rawValue
        guard let c1 = CGContext(data: &b1, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4, space: cs, bitmapInfo: info),
              let c2 = CGContext(data: &b2, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4, space: cs, bitmapInfo: info) else {
            return .greatestFiniteMagnitude
        }
        let rect = CGRect(x: 0, y: 0, width: w, height: h)
        c1.draw(cg1, in: rect)
        c2.draw(cg2, in: rect)

        let y0 = max(4 * scale, min(h - 1, Int(approxY * CGFloat(scale))))
        let y1 = max(y0 + 1, min(h - 4 * scale, y0 + Int(bandHeightPoints * CGFloat(scale))))
        let xMax = max(1, min(w, Int(maxXPoints * CGFloat(scale))))

        var zeroDiff = 0
        for y in y0..<y1 {
            for x in 0..<xMax {
                let i = (y * w + x) * 4
                if abs(Int(b1[i]) - Int(b2[i])) > 4 || abs(Int(b1[i + 1]) - Int(b2[i + 1])) > 4 || abs(Int(b1[i + 2]) - Int(b2[i + 2])) > 4 {
                    zeroDiff += 1
                }
            }
        }
        if zeroDiff == 0 { return 0 }

        let maxShiftPx = 20 * scale
        var bestDy = 0
        var bestDiff = zeroDiff
        for dy in (-maxShiftPx)...maxShiftPx where dy != 0 {
            var diff = 0
            for y in y0..<y1 {
                let yy = y + dy
                if yy < 0 || yy >= h {
                    diff += xMax
                    continue
                }
                for x in 0..<xMax {
                    let i1 = (y * w + x) * 4
                    let i2 = (yy * w + x) * 4
                    if abs(Int(b1[i1]) - Int(b2[i2])) > 4 || abs(Int(b1[i1 + 1]) - Int(b2[i2 + 1])) > 4 || abs(Int(b1[i1 + 2]) - Int(b2[i2 + 2])) > 4 {
                        diff += 1
                    }
                }
            }
            if diff < bestDiff {
                bestDiff = diff
                bestDy = dy
            }
        }
        return CGFloat(abs(bestDy)) / CGFloat(scale)
    }

    private func waitUntil(
        host: UIViewController,
        timeout: TimeInterval = 5.0,
        condition: @MainActor () -> Bool
    ) async {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            if condition() { return }
            try? await Task.sleep(for: .milliseconds(50))
        }
    }

    // MARK: - 1. Done When #1: Live game updates score & number via VM with headers stationary

    func testLiveGameUpdatesScoreAndProbViaViewModelWithoutShiftingHeaders() async throws {
        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }

        let defaults = makeIsolatedDefaults()
        let now = Date()
        let liveStartISO = ISO8601DateFormatter().string(from: now.addingTimeInterval(-3600))
        let upcomingISO = ISO8601DateFormatter().string(from: now.addingTimeInterval(3 * 3600))

        let liveInitial = makeEventJSON(
            id: 9143631,
            awayTeam: "Boston Celtics",
            homeTeam: "Dallas Mavericks",
            commenceTime: liveStartISO,
            status: "live",
            awayScore: 100,
            homeScore: 101,
            awayProb: 0.57,
            homeProb: 0.43
        )
        let upcomingFixed = makeEventJSON(
            id: 9143632,
            sport: "icehockey_nhl",
            sportName: "NHL",
            awayTeam: "Boston Bruins",
            homeTeam: "Toronto Maple Leafs",
            commenceTime: upcomingISO,
            status: "scheduled",
            awayProb: 0.55,
            homeProb: 0.45
        )
        let liveUpdated = makeEventJSON(
            id: 9143631,
            awayTeam: "Boston Celtics",
            homeTeam: "Dallas Mavericks",
            commenceTime: liveStartISO,
            status: "live",
            awayScore: 108,
            homeScore: 103,
            awayProb: 0.72,
            homeProb: 0.28
        )

        let feed1 = try decodeFeedResponse(itemsJSON: [liveInitial, upcomingFixed])
        let feed2 = try decodeFeedResponse(itemsJSON: [liveUpdated, upcomingFixed])
        let emptyDiscover = try decodeFeedResponse(itemsJSON: [])

        let celtics = FollowedSubject295A.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba")
        let followManager = FollowManager295A(defaults: defaults, initialSubjects: [celtics])
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let pinContent = SavedPinContentViewModel()
        let checklistStore = FirstRunChecklistStore364A(defaults: defaults)
        let navCoordinator = NavigationCoordinator()
        let authManager = makeSignedInAuth()

        let landingVM = MyStuffLandingViewModel295A(
            defaults: defaults,
            subjectHydrator: { _ in [] },
            discoverFetcher: { emptyDiscover },
            nowProvider: { now }
        )
        let provider = ScriptedMyStuffFeedProvider14363(responses: [feed1, feed2])
        let feedVM = MyStuffViewModel(
            client: provider,
            telemetry: nil,
            clock: { now },
            autoRefreshEnabled: true,
            requiredAttempts: 1,
            retryBackoff: 0
        )

        let driver = ScenePhaseDriver14363()
        let hosted = ScenePhaseHostedMyStuff14363(
            driver: driver,
            landingVM: landingVM,
            pinContent: pinContent,
            feedVM: feedVM
        )
        .environment(\.followManager295A, followManager)
        .environment(\.firstRunChecklistStore364A, checklistStore)
        .environmentObject(authManager)
        .environmentObject(navCoordinator)
        .environmentObject(pinManager)

        let (host, window) = mountHarness(hosted, width: 390, height: 920)
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        await waitUntil(host: host) {
            landingVM.hasSettledInitialLoad && !landingVM.liveEvents.isEmpty && !landingVM.nextEvents.isEmpty && feedVM.feedPublishRevision >= 1
        }
        try await Task.sleep(for: .milliseconds(150))

        let initialImg = snapshot(host: host)
        let initialOCR = try ocrBoxes(initialImg, canvasHeight: 920)
        let liveHeaderBefore = try XCTUnwrap(initialOCR.first { $0.text.contains("Live Now") }, "OCR: \(initialOCR.map(\.text))")
        let nextHeaderBefore = try XCTUnwrap(initialOCR.first { $0.text.contains("Next for you") }, "OCR: \(initialOCR.map(\.text))")
        XCTAssertTrue(initialOCR.contains { $0.text.contains("100") })
        XCTAssertTrue(initialOCR.contains { $0.text.contains("101") })
        XCTAssertTrue(initialOCR.contains { $0.text.contains("57%") })

        // Feed the second live result through MyStuffViewModel (the 15s refresh rail) WITHOUT calling landingVM.refresh by hand.
        await feedVM.startLoad(bypassCache: true)
        await waitUntil(host: host) {
            landingVM.liveEvents.first?.event.awayScore == 108 && landingVM.liveEvents.first?.event.homeScore == 103
        }
        try await Task.sleep(for: .milliseconds(150))

        let updatedImg = snapshot(host: host)
        let updatedOCR = try ocrBoxes(updatedImg, canvasHeight: 920)
        XCTAssertTrue(updatedOCR.contains { $0.text.contains("108") }, "Expected updated score 108 on card: \(updatedOCR.map(\.text))")
        XCTAssertTrue(updatedOCR.contains { $0.text.contains("103") }, "Expected updated score 103 on card: \(updatedOCR.map(\.text))")
        XCTAssertTrue(updatedOCR.contains { $0.text.contains("72%") }, "Expected updated prob 72% on card: \(updatedOCR.map(\.text))")
        XCTAssertTrue(updatedOCR.contains { $0.text.contains("28%") }, "Expected updated prob 28% on card: \(updatedOCR.map(\.text))")

        _ = try XCTUnwrap(updatedOCR.first { $0.text.contains("Live Now") })
        _ = try XCTUnwrap(updatedOCR.first { $0.text.contains("Next for you") })
        let liveShift = try rasterVerticalShiftPoints(before: initialImg, after: updatedImg, aroundMinYPoints: liveHeaderBefore.minYPoints)
        let nextShift = try rasterVerticalShiftPoints(before: initialImg, after: updatedImg, aroundMinYPoints: nextHeaderBefore.minYPoints)
        XCTAssertLessThanOrEqual(liveShift, 0.5)
        XCTAssertLessThanOrEqual(nextShift, 0.5)
        XCTAssertEqual(provider.recordedBypassFlags.last, true)
    }

    // MARK: - 2. Done When #2: Tip-off while open shows live state on same row with zero header shifts

    func testTipOffWhileOpenShowsLiveStateInSameRowWithoutShiftingHeaders() async throws {
        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }

        let defaults = makeIsolatedDefaults()
        let now = Date()
        let tipOffSoonISO = ISO8601DateFormatter().string(from: now.addingTimeInterval(4 * 60))

        let upcomingCeltics = makeEventJSON(
            id: 9143634,
            awayTeam: "Boston Celtics",
            homeTeam: "New York Knicks",
            commenceTime: tipOffSoonISO,
            status: "scheduled",
            awayProb: 0.52,
            homeProb: 0.48
        )
        let discoverHeat = makeEventJSON(
            id: 9143639,
            awayTeam: "Miami Heat",
            homeTeam: "Chicago Bulls",
            commenceTime: ISO8601DateFormatter().string(from: now.addingTimeInterval(5 * 3600)),
            status: "scheduled",
            awayProb: 0.61,
            homeProb: 0.39
        )
        let liveCeltics = makeEventJSON(
            id: 9143634,
            awayTeam: "Boston Celtics",
            homeTeam: "New York Knicks",
            commenceTime: tipOffSoonISO,
            status: "live",
            awayScore: 14,
            homeScore: 9,
            awayProb: 0.64,
            homeProb: 0.36
        )

        let feed1 = try decodeFeedResponse(itemsJSON: [upcomingCeltics])
        let feed2 = try decodeFeedResponse(itemsJSON: [liveCeltics])
        let discoverFeed = try decodeFeedResponse(itemsJSON: [discoverHeat])

        let celtics = FollowedSubject295A.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba")
        let followManager = FollowManager295A(defaults: defaults, initialSubjects: [celtics])
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let pinContent = SavedPinContentViewModel()
        let checklistStore = FirstRunChecklistStore364A(defaults: defaults)
        let navCoordinator = NavigationCoordinator()
        let authManager = makeSignedInAuth()

        let landingVM = MyStuffLandingViewModel295A(
            defaults: defaults,
            subjectHydrator: { _ in [] },
            discoverFetcher: { discoverFeed },
            nowProvider: { now }
        )
        let provider = ScriptedMyStuffFeedProvider14363(responses: [feed1, feed2])
        let feedVM = MyStuffViewModel(
            client: provider,
            telemetry: nil,
            clock: { now },
            autoRefreshEnabled: true,
            requiredAttempts: 1,
            retryBackoff: 0
        )

        let driver = ScenePhaseDriver14363()
        let hosted = ScenePhaseHostedMyStuff14363(
            driver: driver,
            landingVM: landingVM,
            pinContent: pinContent,
            feedVM: feedVM
        )
        .environment(\.followManager295A, followManager)
        .environment(\.firstRunChecklistStore364A, checklistStore)
        .environmentObject(authManager)
        .environmentObject(navCoordinator)
        .environmentObject(pinManager)

        let (host, window) = mountHarness(hosted, width: 390, height: 920)
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        await waitUntil(host: host) {
            landingVM.hasSettledInitialLoad && !landingVM.nextEvents.isEmpty && !landingVM.discoverItems.isEmpty
        }
        try await Task.sleep(for: .milliseconds(150))

        XCTAssertTrue(feedVM.hasImminentTipOff, "Imminent tip-off game must arm auto-refresh before tip-off")
        XCTAssertTrue(feedVM.refreshArmed)
        XCTAssertTrue(landingVM.liveEvents.isEmpty)

        let beforeImg = snapshot(host: host)
        let beforeOCR = try ocrBoxes(beforeImg, canvasHeight: 920)
        let nextHeaderBefore = try XCTUnwrap(beforeOCR.first { $0.text.contains("Next for you") })
        let discoverHeaderBefore = try XCTUnwrap(beforeOCR.first { $0.text.contains("From Discover") })
        let celticsBefore = try XCTUnwrap(beforeOCR.first { $0.text.contains("Celtics") && $0.minYPoints > nextHeaderBefore.minYPoints })

        // Tip-off arrives passively through MyStuffViewModel.
        await feedVM.startLoad(bypassCache: true)
        await waitUntil(host: host) {
            landingVM.nextEvents.first?.event.status == "live" && landingVM.nextEvents.first?.event.awayScore == 14
        }
        try await Task.sleep(for: .milliseconds(150))

        // Live Now header must NOT appear above Next for you during passive open state; Celtics updates in place.
        XCTAssertTrue(landingVM.liveEvents.isEmpty)
        XCTAssertEqual(landingVM.nextEvents.map(\.event.id), [9143634])
        XCTAssertEqual(landingVM.nextEvents.first?.event.homeScore, 9)

        let afterImg = snapshot(host: host)
        let afterOCR = try ocrBoxes(afterImg, canvasHeight: 920)
        XCTAssertFalse(afterOCR.contains { $0.text.contains("Live Now") }, "Live Now header must not be inserted while open")
        XCTAssertTrue(afterOCR.contains { $0.text.contains("14") })
        XCTAssertTrue(afterOCR.contains { $0.text.contains("9") })
        XCTAssertTrue(afterOCR.contains { $0.text.contains("64%") })

        let nextHeaderAfter = try XCTUnwrap(afterOCR.first { $0.text.contains("Next for you") })
        _ = try XCTUnwrap(afterOCR.first { $0.text.contains("From Discover") })
        _ = try XCTUnwrap(afterOCR.first { $0.text.contains("Celtics") && $0.minYPoints > nextHeaderAfter.minYPoints })
        let nextShift = try rasterVerticalShiftPoints(before: beforeImg, after: afterImg, aroundMinYPoints: nextHeaderBefore.minYPoints)
        let discoverShift = try rasterVerticalShiftPoints(before: beforeImg, after: afterImg, aroundMinYPoints: discoverHeaderBefore.minYPoints)
        let celticsShift = try rasterVerticalShiftPoints(before: beforeImg, after: afterImg, aroundMinYPoints: celticsBefore.minYPoints, bandHeightPoints: 12, maxXPoints: 140)
        XCTAssertLessThanOrEqual(nextShift, 0.5)
        XCTAssertLessThanOrEqual(discoverShift, 0.5)
        XCTAssertLessThanOrEqual(celticsShift, 0.5)
    }

    // MARK: - 3. Done When #3: Background -> foreground rebuilds in natural top-to-bottom order

    func testBackgroundThenForegroundRebuildsSectionsInNaturalOrder() async throws {
        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }

        let defaults = makeIsolatedDefaults()
        let now = Date()
        let tipOffSoonISO = ISO8601DateFormatter().string(from: now.addingTimeInterval(3 * 60))

        let upcomingLakers = makeEventJSON(
            id: 9143635,
            awayTeam: "Los Angeles Lakers",
            homeTeam: "Phoenix Suns",
            commenceTime: tipOffSoonISO,
            status: "scheduled",
            awayProb: 0.49,
            homeProb: 0.51
        )
        let liveLakers = makeEventJSON(
            id: 9143635,
            awayTeam: "Los Angeles Lakers",
            homeTeam: "Phoenix Suns",
            commenceTime: tipOffSoonISO,
            status: "live",
            awayScore: 22,
            homeScore: 18,
            awayProb: 0.62,
            homeProb: 0.38
        )
        let upcomingNuggets = makeEventJSON(
            id: 9143636,
            awayTeam: "Denver Nuggets",
            homeTeam: "Golden State Warriors",
            commenceTime: ISO8601DateFormatter().string(from: now.addingTimeInterval(4 * 3600)),
            status: "scheduled",
            awayProb: 0.58,
            homeProb: 0.42
        )

        let feed1 = try decodeFeedResponse(itemsJSON: [upcomingLakers, upcomingNuggets])
        let feed2 = try decodeFeedResponse(itemsJSON: [liveLakers, upcomingNuggets])
        let emptyDiscover = try decodeFeedResponse(itemsJSON: [])

        let lakers = FollowedSubject295A.team(slug: "los-angeles-lakers", teamId: 13, name: "Los Angeles Lakers", sportKey: "basketball_nba")
        let followManager = FollowManager295A(defaults: defaults, initialSubjects: [lakers])
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let pinContent = SavedPinContentViewModel()
        let checklistStore = FirstRunChecklistStore364A(defaults: defaults)
        let navCoordinator = NavigationCoordinator()
        let authManager = makeSignedInAuth()

        let landingVM = MyStuffLandingViewModel295A(
            defaults: defaults,
            subjectHydrator: { _ in [] },
            discoverFetcher: { emptyDiscover },
            nowProvider: { now }
        )
        let provider = ScriptedMyStuffFeedProvider14363(responses: [feed1, feed2])
        let feedVM = MyStuffViewModel(
            client: provider,
            telemetry: nil,
            clock: { now },
            autoRefreshEnabled: true,
            requiredAttempts: 1,
            retryBackoff: 0
        )

        let driver = ScenePhaseDriver14363()
        let hosted = ScenePhaseHostedMyStuff14363(
            driver: driver,
            landingVM: landingVM,
            pinContent: pinContent,
            feedVM: feedVM
        )
        .environment(\.followManager295A, followManager)
        .environment(\.firstRunChecklistStore364A, checklistStore)
        .environmentObject(authManager)
        .environmentObject(navCoordinator)
        .environmentObject(pinManager)

        let (host, window) = mountHarness(hosted, width: 390, height: 920)
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        await waitUntil(host: host) {
            landingVM.hasSettledInitialLoad && landingVM.nextEvents.count == 2
        }

        // First: Lakers tips off while open -> stays inside Next for you in place.
        await feedVM.startLoad(bypassCache: true)
        await waitUntil(host: host) {
            landingVM.nextEvents.first?.event.status == "live"
        }
        XCTAssertTrue(landingVM.liveEvents.isEmpty)
        XCTAssertTrue(feedVM.refreshArmed)

        // Second: app moves to background -> stops timer, prepares rebuild on next foreground return.
        driver.phase = .background
        await waitUntil(host: host) { !feedVM.refreshArmed }
        XCTAssertFalse(feedVM.refreshArmed)

        // App returns to foreground -> rebuilds in natural top-to-bottom order with Live Now first.
        let countBeforeForeground = provider.callCount
        let feed3 = try decodeFeedResponse(itemsJSON: [liveLakers, upcomingNuggets])
        provider.appendResponse(feed3)
        driver.phase = .active

        await waitUntil(host: host) {
            provider.callCount > countBeforeForeground
                && landingVM.liveEvents.map(\.event.id) == [9143635]
                && landingVM.nextEvents.map(\.event.id) == [9143636]
        }
        try await Task.sleep(for: .milliseconds(150))

        XCTAssertEqual(provider.recordedBypassFlags.last, true)
        XCTAssertEqual(landingVM.liveEvents.map(\.event.id), [9143635])
        XCTAssertEqual(landingVM.nextEvents.map(\.event.id), [9143636])

        let rebuildImg = snapshot(host: host)
        let rebuildOCR = try ocrBoxes(rebuildImg, canvasHeight: 920)
        let liveHeader = try XCTUnwrap(rebuildOCR.first { $0.text.contains("Live Now") })
        let nextHeader = try XCTUnwrap(rebuildOCR.first { $0.text.contains("Next for you") })
        XCTAssertLessThan(liveHeader.minYPoints, nextHeader.minYPoints, "Live Now must rebuild above Next for you")
    }

    // MARK: - 4. Build #5: Newly found followed game gets a row even when Discover fails & Next/Moved are absent

    func testPassiveRefreshWhenDiscoverFailsGivesNewlyFoundFollowedGameARow() async throws {
        let defaults = makeIsolatedDefaults()
        let now = Date()
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase

        let liveCeltics = try dec.decode(FeedEventData.self, from: Data("""
        {
          "id": 9143637,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "away_team": "Boston Celtics",
          "home_team": "Miami Heat",
          "commence_time": "\(ISO8601DateFormatter().string(from: now.addingTimeInterval(-1800)))",
          "status": "live",
          "away_score": 45,
          "home_score": 41,
          "current_odds": {"away_probability": 0.56, "home_probability": 0.44}
        }
        """.utf8))
        let newFollowedUpcoming = try dec.decode(FeedEventData.self, from: Data("""
        {
          "id": 9143638,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "away_team": "Boston Celtics",
          "home_team": "Atlanta Hawks",
          "commence_time": "\(ISO8601DateFormatter().string(from: now.addingTimeInterval(6 * 3600)))",
          "status": "scheduled",
          "current_odds": {"away_probability": 0.66, "home_probability": 0.34}
        }
        """.utf8))
        let discoverFeed = try decodeFeedResponse(itemsJSON: [
            makeEventJSON(
                id: 9143640,
                awayTeam: "Orlando Magic",
                homeTeam: "Detroit Pistons",
                commenceTime: ISO8601DateFormatter().string(from: now.addingTimeInterval(7 * 3600)),
                status: "scheduled"
            )
        ])

        var shouldFailDiscover = false
        let celtics = FollowedSubject295A.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba")
        let vm = MyStuffLandingViewModel295A(
            defaults: defaults,
            subjectHydrator: { _ in [] },
            discoverFetcher: {
                if shouldFailDiscover { throw URLError(.cannotConnectToHost) }
                return discoverFeed
            },
            nowProvider: { now }
        )

        let itemLive = FeedItem(
            type: "event",
            score: 90,
            reason: nil,
            headline: nil,
            contextSummary: nil,
            event: liveCeltics,
            futures: nil,
            tournament: nil,
            concept: nil,
            bundle: nil,
            personalized: nil,
            baseScore: nil,
            multiplier: nil,
            personalizationReasons: nil
        )
        let itemUpcoming = FeedItem(
            type: "event",
            score: 85,
            reason: nil,
            headline: nil,
            contextSummary: nil,
            event: newFollowedUpcoming,
            futures: nil,
            tournament: nil,
            concept: nil,
            bundle: nil,
            personalized: nil,
            baseScore: nil,
            multiplier: nil,
            personalizationReasons: nil
        )

        // First settle with Live Now + From Discover (neither Next for you nor Moved drawn).
        await vm.refresh(
            followedSubjects: [celtics],
            savedPins: [],
            pinContent: [:],
            signedInItems: [itemLive],
            signedInTeamFutures: nil,
            userInitiated: false
        )
        XCTAssertEqual(vm.liveEvents.map(\.event.id), [9143637])
        XCTAssertTrue(vm.nextEvents.isEmpty)
        XCTAssertTrue(vm.movedEntries.isEmpty)
        XCTAssertEqual(vm.discoverItems.compactMap { $0.event?.id }, [9143640])

        // Passive refresh where Discover fails and a new followed game (9143638) arrives: it must get a row.
        shouldFailDiscover = true
        await vm.refresh(
            followedSubjects: [celtics],
            savedPins: [],
            pinContent: [:],
            signedInItems: [itemLive, itemUpcoming],
            signedInTeamFutures: nil,
            userInitiated: false
        )
        let allShownIDs = Set(
            vm.liveEvents.map(\.event.id)
                + vm.nextEvents.map(\.event.id)
                + vm.discoverItems.compactMap { $0.event?.id }
        )
        XCTAssertTrue(allShownIDs.contains(9143638), "Newly found followed game must be placed even when Discover failed")
        XCTAssertTrue(vm.nextEvents.isEmpty, "Next for you must not appear above From Discover")
        XCTAssertEqual(vm.discoverItems.compactMap { $0.event?.id }, [9143640, 9143638])
    }

    // MARK: - 5. Renders (.large + .xxxLarge, Light + Dark) & Env-Gated Recording

    func testExportRendersAndOptionalRecording14363() async throws {
        let renderDirPath = ProcessInfo.processInfo.environment["BUILDER_C_RENDER_14363_DIR"]
        let shouldRecord = ProcessInfo.processInfo.environment["BUILDER_C_RECORD_14363"] == "1"
        guard renderDirPath != nil || shouldRecord else { return }

        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }

        let defaults = makeIsolatedDefaults()
        let now = Date()
        let liveISO = ISO8601DateFormatter().string(from: now.addingTimeInterval(-3600))
        let nextISO = ISO8601DateFormatter().string(from: now.addingTimeInterval(3 * 3600))

        let tickPayloads: [(Int, Int, Double, Double)] = [
            (100, 101, 0.57, 0.43),
            (104, 101, 0.63, 0.37),
            (104, 106, 0.46, 0.54),
            (109, 106, 0.68, 0.32),
            (113, 108, 0.79, 0.21),
        ]
        let upcomingItem = makeEventJSON(
            id: 9143652,
            sport: "icehockey_nhl",
            sportName: "NHL",
            awayTeam: "Boston Bruins",
            homeTeam: "Toronto Maple Leafs",
            commenceTime: nextISO,
            status: "scheduled",
            awayProb: 0.54,
            homeProb: 0.46
        )
        let responses = try tickPayloads.map { (away, home, awayP, homeP) in
            try decodeFeedResponse(itemsJSON: [
                makeEventJSON(
                    id: 9143651,
                    awayTeam: "Boston Celtics",
                    homeTeam: "Los Angeles Clippers",
                    commenceTime: liveISO,
                    status: "live",
                    awayScore: away,
                    homeScore: home,
                    awayProb: awayP,
                    homeProb: homeP
                ),
                upcomingItem,
            ])
        }
        let emptyDiscover = try decodeFeedResponse(itemsJSON: [])

        if let renderDirPath {
            let outDir = URL(fileURLWithPath: renderDirPath, isDirectory: true)
            try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)

            let specs: [(String, DynamicTypeSize, ColorScheme, CGFloat)] = [
                ("after-14363-large-light-390.png", .large, .light, 852),
                ("after-14363-large-dark-390.png", .large, .dark, 852),
                ("after-14363-xxxLarge-light-390.png", .xxxLarge, .light, 1120),
                ("after-14363-xxxLarge-dark-390.png", .xxxLarge, .dark, 1120),
            ]
            for (filename, dtSize, scheme, height) in specs {
                let d = makeIsolatedDefaults()
                let celtics = FollowedSubject295A.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba")
                let fm = FollowManager295A(defaults: d, initialSubjects: [celtics])
                let pm = PinManager(defaults: d, allowLegacyGuestPins: false)
                let pc = SavedPinContentViewModel()
                let cs = FirstRunChecklistStore364A(defaults: d)
                let nav = NavigationCoordinator()
                let auth = makeSignedInAuth()
                let lvm = MyStuffLandingViewModel295A(defaults: d, subjectHydrator: { _ in [] }, discoverFetcher: { emptyDiscover }, nowProvider: { now })
                let prov = ScriptedMyStuffFeedProvider14363(responses: [responses[0], responses.last!])
                let fvm = MyStuffViewModel(client: prov, telemetry: nil, clock: { now }, autoRefreshEnabled: false, requiredAttempts: 1, retryBackoff: 0)
                let drv = ScenePhaseDriver14363()
                let root = ScenePhaseHostedMyStuff14363(driver: drv, landingVM: lvm, pinContent: pc, feedVM: fvm)
                    .environment(\.followManager295A, fm)
                    .environment(\.firstRunChecklistStore364A, cs)
                    .environmentObject(auth)
                    .environmentObject(nav)
                    .environmentObject(pm)
                let (host, window) = mountHarness(root, width: 390, height: height, typeSize: dtSize, scheme: scheme)
                await waitUntil(host: host) {
                    lvm.hasSettledInitialLoad && !lvm.liveEvents.isEmpty && !lvm.nextEvents.isEmpty
                }
                if dtSize == .large && scheme == .light {
                    await fvm.startLoad(bypassCache: true)
                    await waitUntil(host: host) { lvm.liveEvents.first?.event.awayScore == 113 }
                }
                try await Task.sleep(for: .milliseconds(200))
                let img = snapshot(host: host, scheme: scheme)
                try img.pngData()?.write(to: outDir.appendingPathComponent(filename))
                window.isHidden = true
                window.rootViewController = nil
            }
        }

        if shouldRecord {
            let outDir = URL(fileURLWithPath: renderDirPath ?? "/tmp/renders-14363-after", isDirectory: true)
            try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)

            let d = makeIsolatedDefaults()
            let celtics = FollowedSubject295A.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba")
            let fm = FollowManager295A(defaults: d, initialSubjects: [celtics])
            let pm = PinManager(defaults: d, allowLegacyGuestPins: false)
            let pc = SavedPinContentViewModel()
            let cs = FirstRunChecklistStore364A(defaults: d)
            let nav = NavigationCoordinator()
            let auth = makeSignedInAuth()
            let lvm = MyStuffLandingViewModel295A(defaults: d, subjectHydrator: { _ in [] }, discoverFetcher: { emptyDiscover }, nowProvider: { now })
            let prov = ScriptedMyStuffFeedProvider14363(responses: responses)
            let fvm = MyStuffViewModel(client: prov, telemetry: nil, clock: { now }, autoRefreshEnabled: false, requiredAttempts: 1, retryBackoff: 0)
            let drv = ScenePhaseDriver14363()
            let root = ScenePhaseHostedMyStuff14363(driver: drv, landingVM: lvm, pinContent: pc, feedVM: fvm)
                .environment(\.followManager295A, fm)
                .environment(\.firstRunChecklistStore364A, cs)
                .environmentObject(auth)
                .environmentObject(nav)
                .environmentObject(pm)
            let (host, window) = mountHarness(root, width: 390, height: 852, typeSize: .large, scheme: .light)
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }

            await waitUntil(host: host) {
                lvm.hasSettledInitialLoad && !lvm.liveEvents.isEmpty
            }
            try await Task.sleep(for: .milliseconds(500))
            try snapshot(host: host, scheme: .light).pngData()?.write(to: outDir.appendingPathComponent("after-14363-frame-1.png"))

            for idx in 1..<tickPayloads.count {
                try await Task.sleep(for: .milliseconds(1800))
                await fvm.startLoad(bypassCache: true)
                let expectedAway = tickPayloads[idx].0
                await waitUntil(host: host) {
                    lvm.liveEvents.first?.event.awayScore == expectedAway
                }
                try await Task.sleep(for: .milliseconds(350))
                try snapshot(host: host, scheme: .light).pngData()?.write(to: outDir.appendingPathComponent("after-14363-frame-\(idx + 1).png"))
            }
        }
    }
}
