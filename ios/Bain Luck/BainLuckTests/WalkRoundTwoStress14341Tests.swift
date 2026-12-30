import Combine
import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit

/// #14341 ("Screens hold still", Round Two): deterministic multi-condition & multi-width walk.
///
/// Covers `5b`, `5c`, and `5d` conditions that production HTTP cannot force deterministically:
/// - **Conditions (`5c`):**
///   1. Every answer delayed (3s simulated network wave — loading -> loaded)
///   2. Second wave delayed (8s simulated second-wave — backfill / late stats / division race / chart history)
///   3. Cold start with nothing saved (isolated fresh UserDefaults, cleared stores)
///   4. Return from background after 5 minutes (scenePhase `.background -> .active` + 300s clock)
/// - **Screens (`5b`):** Sports (signed out + follows), Play (before playing, result w/ late stats,
///   Rodeo, Showdown), Futures (many outcomes, Yes/No), Game (live, finished soccer draw, finished tennis),
///   Collection, Team, League, Sign-in card, First run.
/// - **Sizes (`5d`):** `390pt .large`, `390pt .accessibility5` (AX5), `834pt .regular` (iPad).
///
/// Asserts by default that all empirical walk cells hold still (`<= 1.0 pt`), while still emitting
/// the full table to stdout and `/tmp/walk_14341/stress-table.md` (`BL_14341_SKIP_ASSERT=1` disables
/// the assertion for exploratory diagnosis).
@MainActor
final class WalkRoundTwoStress14341Tests: XCTestCase {

    // MARK: - Types

    private struct StressRow {
        let screen: String
        let condition: String
        let widthLabel: String
        let pass: Bool
        let maxShiftPt: CGFloat
        let notes: String
    }

    private struct StressHost {
        let window: UIWindow
        let host: UIViewController

        func layout(loops: Int = 6) async {
            for _ in 0..<loops {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try? await Task.sleep(for: .milliseconds(25))
            }
        }

        func tearDown() {
            host.willMove(toParent: nil)
            window.rootViewController = nil
            window.isHidden = true
        }
    }

    private struct CapturedNode {
        /// The identifier, or the beginning of the spoken text. Not always unique, see `moves`.
        let name: String
        let label: String
        let rect: CGRect
    }

    /// One element in two snapshots: how far it moved, and how much its height changed.
    private struct Move {
        let node: CapturedNode
        let dx: CGFloat
        let dy: CGFloat
        let dh: CGFloat
        var size: CGFloat { max(abs(dx), max(abs(dy), abs(dh))) }

        init(from old: CapturedNode, to new: CapturedNode) {
            node = new
            dx = new.rect.minX - old.rect.minX
            dy = new.rect.minY - old.rect.minY
            dh = new.rect.height - old.rect.height
        }
    }

    private struct SceneClockPhaseHost<Content: View>: View {
        @ObservedObject var state: ScenePhaseController
        let content: () -> Content
        var body: some View {
            content().environment(\.scenePhase, state.phase)
        }
    }

    @MainActor
    private final class ScenePhaseController: ObservableObject {
        @Published var phase: ScenePhase = .active
    }

    private final class PlayStatsState: ObservableObject {
        @Published var isPlayedToday: Bool = true
        @Published var summary: PlayDoorWelcomeBackSummary15310? = nil
        @Published var myStats: DailyGameMyStats15594? = nil
    }

    private struct PlayStatsHost: View {
        @ObservedObject var state: PlayStatsState
        var body: some View {
            NavigationStack {
                PlayDoorView14973(
                    isPlayedToday: state.isPlayedToday,
                    hasFinishedAnyGame: true,
                    isSignedIn: true,
                    returningSummary: state.summary,
                    myStats: state.myStats,
                    dailyDestination: { Text("Daily") },
                    rodeoDestination: { Text("Rodeo") },
                    showdownDestination: { Text("Showdown") }
                )
            }
        }
    }

    private nonisolated final class StubSportsProvider: SportsFeedProviding, @unchecked Sendable {
        private let lock = NSLock()
        private var mains: [FeedResponse]
        private var backfills: [FeedResponse]
        private var backfillCallCount = 0
        private let onMainDelay: TimeInterval
        private let onBackfillGate: (@Sendable (Int) async -> Void)?

        init(
            mains: [FeedResponse],
            backfills: [FeedResponse] = [],
            mainDelay: TimeInterval = 0,
            backfillGate: (@Sendable (Int) async -> Void)? = nil
        ) {
            self.mains = mains
            self.backfills = backfills
            self.onMainDelay = mainDelay
            self.onBackfillGate = backfillGate
        }

        nonisolated func fetchSportsFeed() async throws -> FeedResponse {
            if onMainDelay > 0 {
                try? await Task.sleep(for: .seconds(onMainDelay))
            }
            return lock.withLock {
                mains.count > 1 ? mains.removeFirst() : mains[0]
            }
        }

        nonisolated func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse {
            let callIndex = lock.withLock { () -> Int in
                backfillCallCount += 1
                return backfillCallCount
            }
            if let onBackfillGate {
                await onBackfillGate(callIndex)
            }
            return lock.withLock {
                if backfills.count > 1 { return backfills.removeFirst() }
                if let first = backfills.first { return first }
                return try! JSONDecoder().decode(
                    FeedResponse.self,
                    from: Data(#"{"items":[],"total":0,"limit":200,"offset":0,"has_more":false}"#.utf8)
                )
            }
        }

        nonisolated func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse {
            try JSONDecoder().decode(
                GroupedFeedResponse.self,
                from: Data(#"{"feed":[],"total":0,"limit":20,"offset":0}"#.utf8)
            )
        }
    }

    private nonisolated final class AsyncGate: @unchecked Sendable {
        private let lock = NSLock()
        private var continuations: [CheckedContinuation<Void, Never>] = []
        private var opened = false

        func wait() async {
            if lock.withLock({ opened }) { return }
            await withCheckedContinuation { c in
                let now = lock.withLock { () -> Bool in
                    if opened { return true }
                    continuations.append(c)
                    return false
                }
                if now { c.resume() }
            }
        }

        func release() {
            let pending: [CheckedContinuation<Void, Never>] = lock.withLock {
                opened = true
                let out = continuations
                continuations.removeAll()
                return out
            }
            for c in pending {
                c.resume()
            }
        }
    }

    private struct StubContainerService: ContainerHubLoading {
        let response: ContainerHubResponse
        let pairedSets: [PairedMetricSet]
        let delaySeconds: TimeInterval

        nonisolated func load(slug: String) async throws -> ContainerHubResponse {
            if delaySeconds > 0 { try? await Task.sleep(for: .seconds(delaySeconds)) }
            return response
        }
        nonisolated func loadPairedMetrics(slug: String) async -> [PairedMetricSet] {
            pairedSets
        }
    }

    private final class StubStreamHandle: LiveStreamHandle, @unchecked Sendable {
        var isClosed = false
        func on(_ event: String, _ callback: @escaping @MainActor (String) -> Void) {}
        func close() { isClosed = true }
    }

    private nonisolated final class StubFuturesClient: FuturesDetailProviding, @unchecked Sendable {
        let detail: FuturesMarketDetail
        let delaySeconds: TimeInterval
        init(detail: FuturesMarketDetail, delaySeconds: TimeInterval = 0) {
            self.detail = detail
            self.delaySeconds = delaySeconds
        }
        nonisolated func fetchFuturesDetail(id: Int) async throws -> FuturesMarketDetail {
            if delaySeconds > 0 { try? await Task.sleep(for: .seconds(delaySeconds)) }
            return detail
        }
    }

    // MARK: - Setup

    private let baseNow = ISO8601DateFormatter().date(from: "2026-12-13T18:00:00Z")!

    override class func setUp() {
        super.setUp()
        setAutomation(true)
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }

    override class func tearDown() {
        setAutomation(false)
        super.tearDown()
    }

    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }

    override func setUp() async throws {
        try await super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }

    private func makeDefaults() -> UserDefaults {
        let suite = "bainluck.walk14341.stress.\(UUID().uuidString)"
        let d = UserDefaults(suiteName: suite)!
        d.removePersistentDomain(forName: suite)
        addTeardownBlock { d.removePersistentDomain(forName: suite) }
        return d
    }

    private func mount<V: View>(
        _ view: V,
        width: CGFloat,
        height: CGFloat = 920,
        size: DynamicTypeSize = .large
    ) -> StressHost {
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        let sizeClass: UserInterfaceSizeClass = width >= 700 ? .regular : .compact
        let uiSizeClass: UIUserInterfaceSizeClass = width >= 700 ? .regular : .compact
        let host = hostForMeasurement(
            view
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, sizeClass)
                .frame(width: width, height: height),
            at: size
        )
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = uiSizeClass
        host.view.frame = bounds
        window.rootViewController = host
        window.makeKeyAndVisible()
        return StressHost(window: window, host: host)
    }

    private func snapshotNodes(in root: UIView) -> [CapturedNode] {
        var list: [CapturedNode] = []
        var visited = Set<ObjectIdentifier>()

        func walk(_ obj: NSObject) {
            let oid = ObjectIdentifier(obj)
            guard visited.insert(oid).inserted, list.count < 350 else { return }

            let ident: String = (obj as? UIAccessibilityIdentification)?.accessibilityIdentifier
                ?? {
                    let sel = NSSelectorFromString("accessibilityIdentifier")
                    guard obj.responds(to: sel) else { return nil }
                    return obj.perform(sel)?.takeUnretainedValue() as? String
                }() ?? ""
            let rawIdent = ident.trimmingCharacters(in: .whitespacesAndNewlines)
            let rawLabel = (obj.accessibilityLabel ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if !rawIdent.isEmpty || !rawLabel.isEmpty {
                let frame = (obj as? UIView).map { $0.convert($0.bounds, to: nil) } ?? obj.accessibilityFrame
                if frame.width > 1, frame.height > 1, !rawLabel.contains("Vertical scroll bar"), !rawLabel.contains("Horizontal scroll bar") {
                    let name = !rawIdent.isEmpty ? rawIdent : String(rawLabel.prefix(36))
                    list.append(CapturedNode(name: name, label: rawLabel.isEmpty ? rawIdent : rawLabel, rect: frame))
                }
            }

            if let els = obj.accessibilityElements as? [NSObject] {
                for el in els { walk(el) }
            }
            let count = obj.accessibilityElementCount()
            if count != NSNotFound, count > 0 {
                for i in 0..<min(count, 250) {
                    if let el = obj.accessibilityElement(at: i) as? NSObject {
                        walk(el)
                    }
                }
            }
            if let v = obj as? UIView {
                for sub in v.subviews { walk(sub) }
            }
        }
        walk(root)
        return list
    }

    /// What every element did between two snapshots. Elements are matched by name, and copies with the
    /// same name in the order in which the walk met them.
    ///
    /// That order alone is not enough. A game that is pinned and also stands in its league is on the page
    /// twice, with the same spoken text, and an update can change the order in which UIKit hands out the
    /// rows of a list although neither card moved. So copies are matched by their place as well, each
    /// with the nearest one, and the match that moves them less counts (#12982). When the page really
    /// jumps, at least one copy has nothing left at its old place, and both matches say so.
    private func moves(_ before: [CapturedNode], _ after: [CapturedNode]) -> [Move] {
        func matchedAsMet(_ old: [CapturedNode], _ new: [CapturedNode]) -> [Move] {
            zip(old, new).map { Move(from: $0, to: $1) }
        }
        func matchedByPlace(_ old: [CapturedNode], _ new: [CapturedNode]) -> [Move] {
            var free = new
            var result: [Move] = []
            for copy in old {
                let candidates = free.map { Move(from: copy, to: $0) }
                guard let nearest = candidates.indices.min(by: { candidates[$0].size < candidates[$1].size }) else { break }
                result.append(candidates[nearest])
                free.remove(at: nearest)
            }
            return result
        }
        func largest(_ moves: [Move]) -> CGFloat {
            moves.map(\.size).max() ?? 0
        }

        let earlier = Dictionary(grouping: before, by: \.name)
        let later = Dictionary(grouping: after, by: \.name)
        var result: [Move] = []
        var done = Set<String>()
        for name in after.map(\.name) where done.insert(name).inserted {
            let old = earlier[name] ?? []
            let new = later[name] ?? []
            let asMet = matchedAsMet(old, new)
            let byPlace = matchedByPlace(old, new)
            result.append(contentsOf: largest(byPlace) < largest(asMet) ? byPlace : asMet)
        }
        return result
    }

    private func maxDiff(before: [CapturedNode], after: [CapturedNode], ignorePrefix: [String] = []) -> (shift: CGFloat, note: String) {
        guard before.count >= 2 && after.count >= 2 else {
            return (max(0, CGFloat(after.count - before.count)), "Sparse nodes (\(before.count) -> \(after.count))")
        }
        let compared = moves(before, after).filter { move in
            !ignorePrefix.contains { move.node.label.hasPrefix($0) || move.node.name.hasPrefix($0) }
        }
        let shift = compared.map(\.size).max() ?? 0
        guard shift > 1.0, let first = compared.first(where: { $0.size == shift }) else {
            return (shift, "Held still (\(before.count) nodes)")
        }
        // A page that jumps moves nearly all of them, a single row that grows only what is below it.
        let moved = compared.filter { $0.size > 1.0 }.count
        let distance = String(format: "Δx=%.1fpt Δy=%.1fpt hΔ=%.1fpt", first.dx, first.dy, first.dh)
        return (shift, "\"\(first.node.label.prefix(26))\" \(distance) (\(before.count)->\(after.count)), \(moved) of \(compared.count) moved")
    }

    // MARK: - Fixtures (strictly synthetic, made-up names/data)

    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(type, from: Data(json.utf8))
    }

    private func makeSportsFeed(includeNFLToday: Bool) throws -> FeedResponse {
        let futureToday = ISO8601DateFormatter().string(from: baseNow.addingTimeInterval(3600))
        let futureLater = ISO8601DateFormatter().string(from: baseNow.addingTimeInterval(48 * 3600))
        let nflTime = includeNFLToday ? futureToday : futureLater
        return try decode(FeedResponse.self, """
        {
          "items": [
            {
              "type": "event", "score": 88,
              "data": {
                "id": 9901, "sport": "basketball_nba", "sport_name": "NBA", "status": "scheduled",
                "away_team": "Harbor Hawks", "home_team": "Metro Owls", "commence_time": "\(futureToday)",
                "away_team_data": { "team_id": 2, "abbreviation": "HHK", "primary_color": "#0055AA" },
                "home_team_data": { "team_id": 18, "abbreviation": "MOW", "primary_color": "#AA2200" },
                "current_odds": { "away_probability": 0.54, "home_probability": 0.46 }
              }
            },
            {
              "type": "event", "score": 72,
              "data": {
                "id": 9902, "sport": "americanfootball_nfl", "sport_name": "NFL", "status": "scheduled",
                "away_team": "River Bears", "home_team": "Summit Foxes", "commence_time": "\(nflTime)",
                "away_team_data": { "team_id": 560, "abbreviation": "RBR", "primary_color": "#224488" },
                "home_team_data": { "team_id": 561, "abbreviation": "SFX", "primary_color": "#882244" },
                "current_odds": { "away_probability": 0.61, "home_probability": 0.39 }
              }
            }
          ],
          "total": 2, "limit": 50, "offset": 0, "has_more": false
        }
        """)
    }

    private func makeHeadlineEvent(live: Bool, includeProj: Bool, soccerDraw: Bool = false, tennis: Bool = false) throws -> EventDetail {
        let proj = includeProj ? #","projected_home_score": 108.0, "projected_away_score": 103.0"# : ""
        let sport = soccerDraw ? "soccer_epl" : (tennis ? "tennis_atp" : "basketball_nba")
        let status = (soccerDraw || tennis) ? "completed" : (live ? "live" : "scheduled")
        let drawProb = soccerDraw ? #","draw_probability": 1.0"# : ""
        let preDraw = soccerDraw ? #","draw_probability": 0.28"# : ""
        return try decode(EventDetail.self, """
        {
          "id": 9910, "sport": "\(sport)",
          "home_team": "Harbor Hawks", "away_team": "Metro Owls",
          "commence_time": "2026-12-13T16:00:00Z",
          "status": "\(status)", "home_score": 82, "away_score": 79,
          "home_team_data": { "slug": "harbor-hawks", "abbreviation": "HHK", "primary_color": "#0055AA" },
          "away_team_data": { "slug": "metro-owls", "abbreviation": "MOW", "primary_color": "#AA2200" },
          "current_odds": { "home_probability": 0.58, "away_probability": \(soccerDraw ? "0.0" : "0.42") \(drawProb) \(proj) },
          "prematch_odds": { "home_probability": 0.52, "away_probability": \(soccerDraw ? "0.20" : "0.48") \(preDraw) },
          "win_probability_sources": { "betting": { "value": 0.58, "display_name": "Sportsbooks" }, "kalshi": { "value": 0.57, "display_name": "Kalshi" } },
          "source_mark": { "state": "blend", "sources": [{ "key": "betting", "name": "Sportsbooks", "probability": 0.58 }, { "key": "kalshi", "name": "Kalshi", "probability": 0.57 }] }
        }
        """)
    }

    // MARK: - Main Stress Walk Runner

    func testRoundTwoStressWalkReportsTable14341() async throws {
        var rows: [StressRow] = []

        let widths: [(label: String, width: CGFloat, size: DynamicTypeSize)] = [
            ("iPhone 390", 390, .large),
            ("AX5 390", 390, .accessibility5),
            ("iPad 834", 834, .large),
        ]

        // 1. Sports (3 follows + 2 pins): 8s wave-2 backfill + 5-minute background return (with 3s delayed return backfill)
        do {
            let mainNoNFLToday = try makeSportsFeed(includeNFLToday: false)
            let backfillWithNFLToday = try makeSportsFeed(includeNFLToday: true)

            for w in widths {
                let wave1BackfillGate = AsyncGate()
                let returnBackfillGate = AsyncGate()
                let clockLock = NSLock()
                var simClock = baseNow
                let defaults = makeDefaults()
                let follow = FollowManager295A(defaults: defaults)
                _ = follow.toggle(.team(slug: "harbor-hawks", teamId: 2, name: "Harbor Hawks", sportKey: "basketball_nba"))
                let pin = PinManager(defaults: defaults, allowLegacyGuestPins: false)
                pin.togglePin(type: "event", id: 9901)

                let provider = StubSportsProvider(
                    mains: [mainNoNFLToday, mainNoNFLToday],
                    backfills: [backfillWithNFLToday, backfillWithNFLToday],
                    backfillGate: { callIndex in
                        if callIndex == 1 {
                            await wave1BackfillGate.wait()
                        } else {
                            await returnBackfillGate.wait()
                        }
                    }
                )
                let vm = FeedViewModel(
                    client: provider,
                    telemetry: nil,
                    clock: { clockLock.withLock { simClock } },
                    autoRefreshEnabled: false
                )
                let sceneCtrl = ScenePhaseController()
                let view = SceneClockPhaseHost(state: sceneCtrl) {
                    FeedView(
                        viewModel: vm,
                        leagueExpansionDefaults: defaults,
                        sportAffinitiesOverride: [:],
                        dayRowNowOverride: self.baseNow
                    )
                    .environment(\.followManager295A, follow)
                    .environmentObject(pin)
                    .environmentObject(NavigationCoordinator())
                }
                let hosted = mount(view, width: w.width, height: 900, size: w.size)
                await vm.startLoad()
                await hosted.layout()
                let wave1Nodes = snapshotNodes(in: hosted.host.view)

                // Release wave 2 backfill
                wave1BackfillGate.release()
                try? await Task.sleep(for: .milliseconds(150))
                await hosted.layout()
                let wave2Nodes = snapshotNodes(in: hosted.host.view)
                let wave2Diff = maxDiff(before: wave1Nodes, after: wave2Nodes)
                rows.append(StressRow(
                    screen: "Sports (follows+pins)",
                    condition: "Wave 2 delayed (backfill)",
                    widthLabel: w.label,
                    pass: wave2Diff.shift <= 1.0,
                    maxShiftPt: wave2Diff.shift,
                    notes: wave2Diff.note
                ))

                // Simulate 5-minute background return while return backfill is delayed 3 seconds
                sceneCtrl.phase = .background
                await hosted.layout(loops: 2)
                clockLock.withLock { simClock = baseNow.addingTimeInterval(300) }
                sceneCtrl.phase = .active
                try? await Task.sleep(for: .milliseconds(250))
                await hosted.layout()
                let bgNodes = snapshotNodes(in: hosted.host.view)
                let bgDiff = maxDiff(before: wave2Nodes, after: bgNodes)
                try? await Task.sleep(for: .seconds(3.0))
                await hosted.layout()
                let bgHeldNodes = snapshotNodes(in: hosted.host.view)
                let bgHeldDiff = maxDiff(before: bgNodes, after: bgHeldNodes)
                returnBackfillGate.release()
                try? await Task.sleep(for: .milliseconds(250))
                await hosted.layout()
                let postBackfillNodes = snapshotNodes(in: hosted.host.view)
                let postBackfillDiff = maxDiff(before: bgHeldNodes, after: postBackfillNodes)
                let combinedBgShift = max(bgDiff.shift, bgHeldDiff.shift)
                rows.append(StressRow(
                    screen: "Sports (follows+pins)",
                    condition: "Background return (+5m)",
                    widthLabel: w.label,
                    pass: combinedBgShift <= 1.0,
                    maxShiftPt: combinedBgShift,
                    notes: bgHeldDiff.shift > 1.0 ? "Post-return shift: \(bgHeldDiff.note)" : bgDiff.note
                ))
                rows.append(StressRow(
                    screen: "Sports (follows+pins)",
                    condition: "Return backfill (3s delayed)",
                    widthLabel: w.label,
                    pass: postBackfillDiff.shift <= 1.0,
                    maxShiftPt: postBackfillDiff.shift,
                    notes: postBackfillDiff.note
                ))
                hosted.tearDown()
            }
        }

        // 2. Play Result / Door with stats arriving late (`5b`)
        for w in widths {
            let state = PlayStatsState()
            let hostView = PlayStatsHost(state: state)
            let hosted = mount(hostView, width: w.width, height: 900, size: w.size)
            await hosted.layout()
            let before = snapshotNodes(in: hosted.host.view)

            state.summary = PlayDoorWelcomeBackSummary15310(givenName: "Alex", gamesPlayed: 7, streakDays: 3)
            state.myStats = DailyGameMyStats15594(
                available: true,
                error: nil,
                daysPlayed: 7,
                currentStreak: 3,
                bestStreak: 5,
                bestScore: 265,
                averageScore: 215.0,
                accuracyByTopic: [
                    "Sports": .init(hits: 15, cards: 20, earnedPoints: 260, maxPoints: 400, accuracy: 0.75)
                ],
                recentPlays: []
            )
            await hosted.layout()
            let after = snapshotNodes(in: hosted.host.view)
            let diff = maxDiff(before: before, after: after)
            rows.append(StressRow(
                screen: "Play (result late stats)",
                condition: "Wave 2 delayed (stats + summary)",
                widthLabel: w.label,
                pass: diff.shift <= 1.0,
                maxShiftPt: diff.shift,
                notes: diff.note
            ))
            hosted.tearDown()
        }

        // 3. Game (Live): EKG control flip (+42pt) + `Proj.` wave 2 arrival (-44pt)
        do {
            let evNoProj = try makeHeadlineEvent(live: true, includeProj: false)
            let evWithProj = try makeHeadlineEvent(live: true, includeProj: true)
            let defaults = makeDefaults()
            let now = baseNow

            func makeCard(_ ev: EventDetail, tracker: EkgTracker) -> some View {
                let model = EventSportHeadlines12472.resolve(
                    event: ev, awayFullName: ev.awayTeam, homeFullName: ev.homeTeam,
                    liveStatusText: "Q3 5:10", hasScore: true, numberStreams: true,
                    ladderHome: nil, ladderAway: nil, gameMarkets: nil, now: now
                )
                return EventSportHeadlineCard12472(
                    model: model,
                    colors: (away: .blue, home: .red),
                    ekgTracker: tracker,
                    liveUpdateStatus: .live,
                    displayAsOf: now,
                    updateStream: LiveUpdateStream(),
                    showUpdateStream: .constant(false),
                    showProbabilityDetails: .constant(false),
                    priceStreamingEligible: true,
                    lastReceivedAt: now,
                    confirmedAt: now,
                    revealForecast: nil
                )
                .padding(16)
            }

            let obs1 = EkgTracker.Observation(
                eventId: 9910, transportOpen: true,
                confirmedAt: now.addingTimeInterval(-1), priceObservedAt: now.addingTimeInterval(-1), activityAt: now.addingTimeInterval(-1)
            )
            let obs2 = EkgTracker.Observation(
                eventId: 9910, transportOpen: true,
                confirmedAt: now, priceObservedAt: now, activityAt: now
            )
            let pulseTracker = EkgTracker().stepped(obs1, now: now.addingTimeInterval(-2)).stepped(obs2, now: now)

            for w in widths {
                let h1 = mount(makeCard(evNoProj, tracker: .empty), width: w.width, height: 500, size: w.size)
                await h1.layout()
                let s1 = snapshotNodes(in: h1.host.view)
                h1.tearDown()

                let h2 = mount(makeCard(evWithProj, tracker: pulseTracker), width: w.width, height: 500, size: w.size)
                await h2.layout()
                let s2 = snapshotNodes(in: h2.host.view)
                h2.tearDown()

                let diff = maxDiff(before: s1, after: s2)
                rows.append(StressRow(
                    screen: "Game (live)",
                    condition: "Wave 2 EKG + Proj. arrival",
                    widthLabel: w.label,
                    pass: diff.shift <= 1.0,
                    maxShiftPt: diff.shift,
                    notes: diff.note
                ))
            }
            _ = defaults
        }

        // 4. Team Page: Wave 1 team -> Wave 2 division race arriving late
        do {
            let teamResp = try decode(TeamPageResponse.self, """
            {
              "team": {
                "id": 2, "slug": "harbor-hawks", "name": "Harbor Hawks", "abbreviation": "HHK",
                "location": "Harbor", "sport_key": "basketball_nba", "sport_name": "NBA",
                "primary_color": "#0055AA", "secondary_color": "#AAAAAA", "record": "12-3"
              },
              "championship_path": [
                { "tier": 1, "label": "Make Playoffs", "market_name": "Make Playoffs", "market_id": 8803, "probability": 0.94, "rank": 1 }
              ],
              "upcoming_events": [
                {
                  "id": 9920, "sport": "basketball_nba", "sport_name": "NBA",
                  "away_team": "Harbor Hawks", "home_team": "Metro Owls",
                  "commence_time": "2026-12-20T00:00:00Z", "status": "scheduled",
                  "hero_probability": 0.42, "hero_probability_away": 0.58
                }
              ],
              "recent_events": [], "futures": []
            }
            """)
            let gridResp = try decode(ChampionshipGridResponse.self, """
            {
              "league": "nba", "name": "NBA Playoffs", "season": "2026-27",
              "columns": [{ "key": "title", "label": "Champion", "order": 1 }],
              "teams": [{ "name": "Harbor Hawks", "team_id": 2, "conference": "East", "division": "Atlantic", "cells": { "title": { "merged_probability": 0.24 } } }],
              "movers": [], "team_count": 1, "sources_available": ["kalshi"]
            }
            """)

            for w in widths {
                let d1 = makeDefaults()
                let p1 = PinManager(defaults: d1, allowLegacyGuestPins: false)
                let h1 = mount(
                    NavigationStack {
                        TeamDetailView(slug: "harbor-hawks", loadedPageForTest: teamResp, raceForTest: nil)
                    }
                    .environment(\.followManager295A, FollowManager295A(defaults: d1))
                    .environmentObject(p1)
                    .environmentObject(NavigationCoordinator()),
                    width: w.width, height: 920, size: w.size
                )
                await h1.layout()
                let s1 = snapshotNodes(in: h1.host.view)
                h1.tearDown()

                let d2 = makeDefaults()
                let p2 = PinManager(defaults: d2, allowLegacyGuestPins: false)
                let race = TeamDivisionRace.build(grid: gridResp, teamId: 2, teamName: "Harbor Hawks")
                let h2 = mount(
                    NavigationStack {
                        TeamDetailView(slug: "harbor-hawks", loadedPageForTest: teamResp, raceForTest: race)
                    }
                    .environment(\.followManager295A, FollowManager295A(defaults: d2))
                    .environmentObject(p2)
                    .environmentObject(NavigationCoordinator()),
                    width: w.width, height: 920, size: w.size
                )
                await h2.layout()
                let s2 = snapshotNodes(in: h2.host.view)
                h2.tearDown()

                let diff = maxDiff(before: s1, after: s2)
                rows.append(StressRow(
                    screen: "Team page",
                    condition: "Wave 2 division race delayed",
                    widthLabel: w.label,
                    pass: diff.shift <= 1.0,
                    maxShiftPt: diff.shift,
                    notes: diff.note
                ))
            }
        }

        print("STRESS_STEP 5 Futures many")
        // 5. Futures (many outcomes & Yes/No), Collection, Rodeo, Showdown, Sign-in, First run (width & AX5)
        do {
            let manyDetail = try decode(FuturesMarketDetail.self, """
            {
              "id": 9951, "name": "Who wins the 2027 Harbor Cup?", "status": "open", "source": "kalshi",
              "outcome_count": 4,
              "outcomes": [
                { "id": 1, "name": "Harbor Hawks", "probability": 0.42 },
                { "id": 2, "name": "Metro Owls", "probability": 0.28 },
                { "id": 3, "name": "River Bears", "probability": 0.18 },
                { "id": 4, "name": "Summit Foxes", "probability": 0.12 }
              ]
            }
            """)
            let timeline = try decode(ProbabilityTimelineResponse.self, """
            {
              "market_id": 9951,
              "market_name": "Who wins the 2027 Harbor Cup?",
              "hours": 168,
              "top": 0,
              "bucket_seconds": 3600,
              "timeline": [],
              "outcomes": []
            }
            """)

            for w in widths {
                let d = makeDefaults()
                let p = PinManager(defaults: d, allowLegacyGuestPins: false)
                let vmLoading = FuturesDetailViewModel(marketId: 9951, client: StubFuturesClient(detail: manyDetail), makeStreamHandle: { _ in StubStreamHandle() })
                let vmLoaded = FuturesDetailViewModel(marketId: 9951, client: StubFuturesClient(detail: manyDetail), makeStreamHandle: { _ in StubStreamHandle() })
                await vmLoaded.load()

                let hBefore = mount(
                    NavigationStack { FuturesDetailView(marketId: 9951, viewModelForTest: vmLoading, preloadedTimelineForTest: nil) }
                        .environmentObject(AuthManager(restoreOnInit: false))
                        .environmentObject(NavigationCoordinator())
                        .environmentObject(p)
                        .environment(\.followManager295A, FollowManager295A(defaults: d)),
                    width: w.width, height: 920, size: w.size
                )
                await hBefore.layout()
                let sBefore = snapshotNodes(in: hBefore.host.view)
                vmLoading.setVisible(false)
                hBefore.tearDown()

                let hAfter = mount(
                    NavigationStack { FuturesDetailView(marketId: 9951, viewModelForTest: vmLoaded, preloadedTimelineForTest: timeline) }
                        .environmentObject(AuthManager(restoreOnInit: false))
                        .environmentObject(NavigationCoordinator())
                        .environmentObject(p)
                        .environment(\.followManager295A, FollowManager295A(defaults: d)),
                    width: w.width, height: 920, size: w.size
                )
                await hAfter.layout()
                let sAfter = snapshotNodes(in: hAfter.host.view)
                vmLoaded.setVisible(false)
                hAfter.tearDown()

                let diff = maxDiff(before: sBefore, after: sAfter)
                let lateFill = (sBefore.count < 4 && sAfter.count >= 4)
                rows.append(StressRow(
                    screen: "Futures (many outcomes)",
                    condition: "Wave 1 -> Wave 2 (3s load)",
                    widthLabel: w.label,
                    pass: !lateFill && diff.shift <= 1.0,
                    maxShiftPt: diff.shift,
                    notes: lateFill ? "Loaded late from \(sBefore.count) -> \(sAfter.count) nodes" : diff.note
                ))
            }
        }

        print("STRESS_STEP 6 Futures YesNo")
        // 6. Futures (Yes or No · 3s load)
        do {
            let yesNoDetail = try decode(FuturesMarketDetail.self, """
            {
              "id": 9952, "name": "Will Harbor finish above .500?", "status": "open", "source": "kalshi",
              "outcome_count": 2,
              "outcomes": [
                { "id": 1, "name": "Yes", "probability": 0.64 },
                { "id": 2, "name": "No", "probability": 0.36 }
              ]
            }
            """)
            let timeline = try decode(ProbabilityTimelineResponse.self, """
            {
              "market_id": 9952,
              "market_name": "Will Harbor finish above .500?",
              "hours": 168,
              "top": 0,
              "bucket_seconds": 3600,
              "timeline": [],
              "outcomes": []
            }
            """)
            for w in widths {
                let d = makeDefaults()
                let p = PinManager(defaults: d, allowLegacyGuestPins: false)
                let vmLoading = FuturesDetailViewModel(marketId: 9952, client: StubFuturesClient(detail: yesNoDetail), makeStreamHandle: { _ in StubStreamHandle() })
                let vmLoaded = FuturesDetailViewModel(marketId: 9952, client: StubFuturesClient(detail: yesNoDetail), makeStreamHandle: { _ in StubStreamHandle() })
                await vmLoaded.load()

                let hBefore = mount(
                    NavigationStack { FuturesDetailView(marketId: 9952, viewModelForTest: vmLoading, preloadedTimelineForTest: nil) }
                        .environmentObject(AuthManager(restoreOnInit: false))
                        .environmentObject(NavigationCoordinator())
                        .environmentObject(p)
                        .environment(\.followManager295A, FollowManager295A(defaults: d)),
                    width: w.width, height: 920, size: w.size
                )
                await hBefore.layout()
                let sBefore = snapshotNodes(in: hBefore.host.view)
                vmLoading.setVisible(false)
                hBefore.tearDown()

                let hAfter = mount(
                    NavigationStack { FuturesDetailView(marketId: 9952, viewModelForTest: vmLoaded, preloadedTimelineForTest: timeline) }
                        .environmentObject(AuthManager(restoreOnInit: false))
                        .environmentObject(NavigationCoordinator())
                        .environmentObject(p)
                        .environment(\.followManager295A, FollowManager295A(defaults: d)),
                    width: w.width, height: 920, size: w.size
                )
                await hAfter.layout()
                let sAfter = snapshotNodes(in: hAfter.host.view)
                vmLoaded.setVisible(false)
                hAfter.tearDown()

                let diff = maxDiff(before: sBefore, after: sAfter)
                let lateFill = (sBefore.count < 4 && sAfter.count >= 4)
                rows.append(StressRow(
                    screen: "Futures (Yes or No)",
                    condition: "Wave 1 -> Wave 2 (3s load)",
                    widthLabel: w.label,
                    pass: !lateFill && diff.shift <= 1.0,
                    maxShiftPt: diff.shift,
                    notes: lateFill ? "Loaded late from \(sBefore.count) -> \(sAfter.count) nodes" : diff.note
                ))
            }
        }

        print("STRESS_STEP 7 Play before")
        // 7. Play (before playing): Cold start nothing saved + examples prefetch firing while screen is mounted
        do {
            let exData = [
                GuessFirstScreenExample14966(percent: 62, clause: "Harbor wins by 7?", emoji: "🏈"),
                GuessFirstScreenExample14966(percent: 48, clause: "Film tops weekend?", emoji: "🎬"),
                GuessFirstScreenExample14966(percent: 31, clause: "Rain over 0.1 in?", emoji: "🌧️"),
            ]
            for w in widths {
                let store = PlayDoorExamplesStore14966(loader: { exData })
                let mountedView = NavigationStack {
                    PlayDoorView14973(
                        isPlayedToday: false,
                        hasFinishedAnyGame: false,
                        isSignedIn: false,
                        preloadedExamples: nil,
                        examplesStore: store,
                        dailyDestination: { Text("Daily") },
                        rodeoDestination: { Text("Rodeo") },
                        showdownDestination: { Text("Showdown") }
                    )
                }
                let h = mount(mountedView, width: w.width, height: 900, size: w.size)
                await h.layout()
                let s1 = snapshotNodes(in: h.host.view)
                await store.prefetch()
                await h.layout()
                let s2 = snapshotNodes(in: h.host.view)
                h.tearDown()

                let diff = maxDiff(before: s1, after: s2)
                rows.append(StressRow(
                    screen: "Play (before playing)",
                    condition: "Cold start -> late prefetch",
                    widthLabel: w.label,
                    pass: diff.shift <= 1.0,
                    maxShiftPt: diff.shift,
                    notes: diff.note
                ))
            }
        }

        print("STRESS_STEP 8 Finished soccer/tennis")
        // 8. Finished games: Soccer draw & Tennis match (`8s /history wave 2`)
        do {
            let soccerEv = try makeHeadlineEvent(live: false, includeProj: false, soccerDraw: true, tennis: false)
            let soccerHistory = try decode(EventHistoryResponse.self, """
            {
              "event_id": 9910, "home_team": "Harbor Hawks", "away_team": "Metro Owls", "status": "completed",
              "history": [],
              "aggregate_line": [
                { "timestamp": "2026-12-13T16:05:00Z", "home_probability": 0.52, "away_probability": 0.20, "draw_probability": 0.28 },
                { "timestamp": "2026-12-13T17:50:00Z", "home_probability": 0.0, "away_probability": 0.0, "draw_probability": 1.0 }
              ],
              "win_prob_history": {
                "betting": [
                  { "timestamp": "2026-12-13T16:05:00Z", "home_probability": 0.52, "away_probability": 0.20, "draw_probability": 0.28 },
                  { "timestamp": "2026-12-13T17:50:00Z", "home_probability": 0.0, "away_probability": 0.0, "draw_probability": 1.0 }
                ]
              },
              "win_prob_sources": { "betting": { "display_name": "Sportsbooks", "weight": 3.0 } }
            }
            """)

            let tennisEv = try makeHeadlineEvent(live: false, includeProj: false, soccerDraw: false, tennis: true)
            let tennisHistory = try decode(EventHistoryResponse.self, """
            {
              "event_id": 9910, "home_team": "Harbor Hawks", "away_team": "Metro Owls", "status": "completed",
              "history": [],
              "aggregate_line": [
                { "timestamp": "2026-12-13T16:05:00Z", "home_probability": 0.52 },
                { "timestamp": "2026-12-13T17:50:00Z", "home_probability": 1.0 }
              ],
              "win_prob_history": {
                "betting": [
                  { "timestamp": "2026-12-13T16:05:00Z", "home_probability": 0.52 },
                  { "timestamp": "2026-12-13T17:50:00Z", "home_probability": 1.0 }
                ],
                "kalshi": [
                  { "timestamp": "2026-12-13T16:05:00Z", "home_probability": 0.51 },
                  { "timestamp": "2026-12-13T17:50:00Z", "home_probability": 0.99 }
                ]
              },
              "win_prob_sources": { "betting": { "display_name": "Sportsbooks", "weight": 3.0 }, "kalshi": { "display_name": "Kalshi", "weight": 0.8 } }
            }
            """)

            for (label, ev, hist) in [
                ("Game (finished soccer draw)", soccerEv, soccerHistory),
                ("Game (finished tennis)", tennisEv, tennisHistory),
            ] {
                let exp = EventDetailView.loadingChartLegendExpectation14341(for: ev)
                for w in widths {
                    let loadingView = VStack(spacing: 12) {
                        OddsChartView(
                            eventId: ev.id, commenceTime: ev.commenceTime, status: ev.status,
                            homeTeamName: ev.homeTeam, awayTeamName: ev.awayTeam,
                            homeTeamAbbrev: "HHK", awayTeamAbbrev: "MOW", sportKey: ev.sport,
                            servedHomeProbability: ev.currentOdds?.homeProbability,
                            servedAwayProbability: ev.currentOdds?.awayProbability,
                            preloadedHistory: nil, preloadedHistoryGeneration: 0,
                            expectsLegendWhileLoading: exp.blendSources,
                            expectsThreeLineLegendWhileLoading: exp.threeLineSoccer
                        )
                        Text("Below Chart Anchor").accessibilityIdentifier("belowChartAnchor")
                    }
                    let loadedView = VStack(spacing: 12) {
                        OddsChartView(
                            eventId: ev.id, commenceTime: ev.commenceTime, status: ev.status,
                            homeTeamName: ev.homeTeam, awayTeamName: ev.awayTeam,
                            homeTeamAbbrev: "HHK", awayTeamAbbrev: "MOW", sportKey: ev.sport,
                            servedHomeProbability: ev.currentOdds?.homeProbability,
                            servedAwayProbability: ev.currentOdds?.awayProbability,
                            preloadedHistory: hist, preloadedHistoryGeneration: 1,
                            expectsLegendWhileLoading: exp.blendSources,
                            expectsThreeLineLegendWhileLoading: exp.threeLineSoccer
                        )
                        Text("Below Chart Anchor").accessibilityIdentifier("belowChartAnchor")
                    }

                    let h1 = mount(loadingView, width: w.width, height: 700, size: w.size)
                    await h1.layout()
                    let s1 = snapshotNodes(in: h1.host.view)
                    h1.tearDown()

                    let h2 = mount(loadedView, width: w.width, height: 700, size: w.size)
                    await h2.layout()
                    let s2 = snapshotNodes(in: h2.host.view)
                    h2.tearDown()

                    let diff = maxDiff(before: s1, after: s2)
                    rows.append(StressRow(
                        screen: label,
                        condition: "Wave 2 chart history delayed",
                        widthLabel: w.label,
                        pass: diff.shift <= 1.0,
                        maxShiftPt: diff.shift,
                        notes: diff.note
                    ))
                }
            }
        }

        print("STRESS_STEP 9 League")
        // 9. League Page (`gridFetch at 0s, leagueMarketsFetch delayed wave 2`) & Collection (`3s load`)
        do {
            let grid = try decode(ChampionshipGridResponse.self, """
            {
              "league": "nba", "name": "NBA", "season": "2026-27",
              "columns": [{ "key": "title", "label": "Champion", "order": 1 }],
              "teams": [{ "name": "Harbor Hawks", "team_id": 2, "conference": "East", "cells": { "title": { "merged_probability": 0.24 } } }],
              "movers": [], "team_count": 1, "sources_available": ["kalshi"]
            }
            """)
            let populatedMarkets = try decode(LeagueMarketsResponse.self, """
            {
              "sport_key": "basketball_nba", "total_markets": 1, "sections": {},
              "upcoming_games": [
                {
                  "id": 9960, "sport": "basketball_nba", "home_team": "Harbor Hawks", "away_team": "Metro Owls",
                  "commence_time": "2026-12-20T00:00:00Z", "status": "scheduled",
                  "current_odds": { "home_probability": 0.56, "away_probability": 0.44 }
                }
              ],
              "recent_results": []
            }
            """)
            for w in widths {
                let ld = makeDefaults()
                let lp = PinManager(defaults: ld, allowLegacyGuestPins: false)
                let lf = FollowManager295A(defaults: ld)
                let marketsGate = AsyncGate()
                let vm = LeagueGridViewModel(
                    slug: "nba",
                    useSharedCache: false,
                    gridFetch: { _ in grid },
                    leagueMarketsFetch: { _ in
                        await marketsGate.wait()
                        return populatedMarkets
                    }
                )
                let h = mount(
                    NavigationStack { LeagueGridView(slug: "nba", preloadedViewModel: vm) }
                        .environmentObject(lp)
                        .environmentObject(NavigationCoordinator())
                        .environment(\.followManager295A, lf),
                    width: w.width, height: 900, size: w.size
                )
                await h.layout()
                let s1 = snapshotNodes(in: h.host.view)
                marketsGate.release()
                try? await Task.sleep(for: .milliseconds(200))
                await h.layout()
                let s2 = snapshotNodes(in: h.host.view)
                h.tearDown()

                let diff = maxDiff(before: s1, after: s2)
                rows.append(StressRow(
                    screen: "League page",
                    condition: "Grid immediate -> markets wave 2",
                    widthLabel: w.label,
                    pass: diff.shift <= 1.0,
                    maxShiftPt: diff.shift,
                    notes: diff.note
                ))
            }

            let containerResp = try decode(ContainerHubResponse.self, """
            {
              "slug": "harbor-week-15",
              "title": "Harbor Week 15",
              "status": "open",
              "revision": 1,
              "sections": [
                {
                  "title": "Games",
                  "members": [
                    {
                      "type": "event",
                      "card": {
                        "type": "event",
                        "score": 80,
                        "data": {
                          "id": 9961, "sport": "basketball_nba", "sport_name": "NBA", "status": "scheduled",
                          "away_team": "Harbor Hawks", "home_team": "Metro Owls",
                          "commence_time": "2026-12-20T00:00:00Z",
                          "away_team_data": { "abbreviation": "HHK", "primary_color": "#0055AA" },
                          "home_team_data": { "abbreviation": "MOW", "primary_color": "#AA2200" },
                          "current_odds": { "away_probability": 0.55, "home_probability": 0.45 }
                        }
                      }
                    }
                  ]
                }
              ]
            }
            """)
            for w in widths {
                let cd = makeDefaults()
                let cp = PinManager(defaults: cd, allowLegacyGuestPins: false)
                let cf = FollowManager295A(defaults: cd)
                let hubService = StubContainerService(response: containerResp, pairedSets: [], delaySeconds: 0.05)
                let ch = mount(
                    NavigationStack { ContainerHubView(slug: "harbor-week-15", displayName: "Harbor Week 15", service: hubService) }
                        .environmentObject(cp)
                        .environmentObject(NavigationCoordinator())
                        .environment(\.followManager295A, cf),
                    width: w.width, height: 900, size: w.size
                )
                try? await Task.sleep(for: .milliseconds(250))
                await ch.layout()
                let c1 = snapshotNodes(in: ch.host.view)
                await ch.layout(loops: 4)
                let c2 = snapshotNodes(in: ch.host.view)
                ch.tearDown()
                let cDiff = maxDiff(before: c1, after: c2)
                rows.append(StressRow(
                    screen: "Collection",
                    condition: "Loaded settle",
                    widthLabel: w.label,
                    pass: cDiff.shift <= 1.0,
                    maxShiftPt: cDiff.shift,
                    notes: cDiff.note
                ))
            }
        }

        print("STRESS_STEP 10 Rodeo/Showdown/SignIn/Welcome")
        // 10. Rodeo, Showdown, Sign-in card, First run (steady width & AX5 check)
        do {
            let cards = [
                RodeoCard14919(id: "r-1", topic: .sports, prompt: "Harbor wins tonight.", sub: "League matchup.", answer: 61),
                RodeoCard14919(id: "r-2", topic: .spaceAndTech, prompt: "Rocket lands cleanly.", sub: "Launch window.", answer: 72),
            ]
            for w in widths {
                let d1 = makeDefaults()
                let rVM = RodeoViewModel14973(
                    progressStore: RodeoProgressStore14973(defaults: d1),
                    seenStore: ShowdownSeenStore14973(defaults: d1),
                    initialBank: cards
                )
                let hR = mount(NavigationStack { RodeoView14973(vm: rVM) }, width: w.width, height: 900, size: w.size)
                await hR.layout()
                let r1 = snapshotNodes(in: hR.host.view)
                await hR.layout(loops: 4)
                let r2 = snapshotNodes(in: hR.host.view)
                hR.tearDown()
                let rDiff = maxDiff(before: r1, after: r2)
                rows.append(StressRow(screen: "Play · Rodeo", condition: "Rendered settle", widthLabel: w.label, pass: rDiff.shift <= 1.0, maxShiftPt: rDiff.shift, notes: rDiff.note))

                let d2 = makeDefaults()
                let sVM = ShowdownViewModel14973(seenStore: ShowdownSeenStore14973(defaults: d2), initialBank: cards)
                let hS = mount(NavigationStack { ShowdownView14973(viewModel: sVM, sharePlayEnabled: false) }, width: w.width, height: 900, size: w.size)
                await hS.layout()
                let sd1 = snapshotNodes(in: hS.host.view)
                await hS.layout(loops: 4)
                let sd2 = snapshotNodes(in: hS.host.view)
                hS.tearDown()
                let sDiff = maxDiff(before: sd1, after: sd2)
                rows.append(StressRow(screen: "Play · Showdown", condition: "Rendered settle", widthLabel: w.label, pass: sDiff.shift <= 1.0, maxShiftPt: sDiff.shift, notes: sDiff.note))

                let hSign = mount(MakeBainLuckYoursCard14536(onAppleSignIn: {}, onGoogleSignIn: {}, onDismissLocalOnly: {}), width: w.width, height: 600, size: w.size)
                await hSign.layout()
                let si1 = snapshotNodes(in: hSign.host.view)
                await hSign.layout(loops: 4)
                let si2 = snapshotNodes(in: hSign.host.view)
                hSign.tearDown()
                let signDiff = maxDiff(before: si1, after: si2)
                rows.append(StressRow(screen: "Sign-in sheet", condition: "Rendered settle", widthLabel: w.label, pass: signDiff.shift <= 1.0, maxShiftPt: signDiff.shift, notes: signDiff.note))

                // Real First Run flow (in presentation order on a brand-new install):
                // 1) TelemetryConsentPrompt ("Help us find what's broken?")
                let hConsent = mount(
                    TelemetryConsentPrompt { _ in },
                    width: w.width,
                    height: 900,
                    size: w.size
                )
                await hConsent.layout()
                let c1 = snapshotNodes(in: hConsent.host.view)
                try? await Task.sleep(for: .seconds(3.0))
                await hConsent.layout()
                let c2 = snapshotNodes(in: hConsent.host.view)
                hConsent.tearDown()
                let consentDiff = maxDiff(before: c1, after: c2)
                rows.append(StressRow(screen: "First run · TelemetryConsentPrompt", condition: "3s settle", widthLabel: w.label, pass: consentDiff.shift <= 1.0, maxShiftPt: consentDiff.shift, notes: consentDiff.note))

                // 2) FirstRunChecklistRootView364A launch sheet with 3s delayed discover/sports loaders
                let firstRunFeedItems = (try? makeSportsFeed(includeNFLToday: true).items) ?? []
                let dLaunch = makeDefaults()
                let launchGate = AsyncGate()
                let launchCoord = FirstRunChecklistCoordinatorVM364A(
                    defaults: dLaunch,
                    discoverLoader: {
                        await launchGate.wait()
                        return firstRunFeedItems
                    },
                    sportsLoader: {
                        await launchGate.wait()
                        return firstRunFeedItems
                    }
                )
                let hFirstLaunch = mount(
                    FirstRunChecklistRootView364A(
                        entryPoint: "first_launch",
                        coordinatorVM: launchCoord
                    )
                    .environment(\.followManager295A, FollowManager295A(defaults: dLaunch))
                    .environment(\.firstRunChecklistStore364A, FirstRunChecklistStore364A(defaults: dLaunch))
                    .environmentObject(AuthManager(restoreOnInit: false))
                    .environmentObject(PinManager(defaults: dLaunch, allowLegacyGuestPins: false)),
                    width: w.width,
                    height: 900,
                    size: w.size
                )
                await hFirstLaunch.layout()
                let f1 = snapshotNodes(in: hFirstLaunch.host.view)
                try? await Task.sleep(for: .seconds(3.0))
                launchGate.release()
                try? await Task.sleep(for: .milliseconds(250))
                await hFirstLaunch.layout()
                let f2 = snapshotNodes(in: hFirstLaunch.host.view)
                hFirstLaunch.tearDown()
                let firstDiff = maxDiff(before: f1, after: f2)
                rows.append(StressRow(screen: "First run · Checklist launch sheet", condition: "3s delayed load", widthLabel: w.label, pass: firstDiff.shift <= 1.0, maxShiftPt: firstDiff.shift, notes: firstDiff.note))

                // 3) Six pushed real checklist step views inside FirstRunChecklistRootView364A
                let stepCases: [(id: FirstRunChecklistRowID364A, title: String, delayLoad: Bool)] = [
                    (.playToday, "First run · Step 1 Play today", false),
                    (.lookUp, "First run · Step 2 Look up", false),
                    (.follow, "First run · Step 3 Follow", false),
                    (.exploreSets, "First run · Step 4 Explore sets", true),
                    (.syncDevices, "First run · Step 5 Sign in", false),
                    (.alerts, "First run · Step 6 Alerts", false),
                ]
                for stepCase in stepCases {
                    let dStep = makeDefaults()
                    let stepGate = AsyncGate()
                    let stepCoord = FirstRunChecklistCoordinatorVM364A(
                        defaults: dStep,
                        discoverLoader: {
                            if stepCase.delayLoad { await stepGate.wait() }
                            return firstRunFeedItems
                        },
                        sportsLoader: {
                            if stepCase.delayLoad { await stepGate.wait() }
                            return firstRunFeedItems
                        }
                    )
                    let hStep = mount(
                        FirstRunChecklistRootView364A(
                            initialStep: stepCase.id,
                            standaloneStep: true,
                            entryPoint: "first_launch",
                            coordinatorVM: stepCoord
                        )
                        .environment(\.followManager295A, FollowManager295A(defaults: dStep))
                        .environment(\.firstRunChecklistStore364A, FirstRunChecklistStore364A(defaults: dStep))
                        .environmentObject(AuthManager(restoreOnInit: false))
                        .environmentObject(PinManager(defaults: dStep, allowLegacyGuestPins: false)),
                        width: w.width,
                        height: 900,
                        size: w.size
                    )
                    await hStep.layout()
                    let st1 = snapshotNodes(in: hStep.host.view)
                    if stepCase.delayLoad {
                        try? await Task.sleep(for: .seconds(3.0))
                        stepGate.release()
                    } else {
                        try? await Task.sleep(for: .milliseconds(250))
                    }
                    await hStep.layout()
                    let st2 = snapshotNodes(in: hStep.host.view)
                    hStep.tearDown()
                    let stDiff = maxDiff(before: st1, after: st2)
                    rows.append(StressRow(
                        screen: stepCase.title,
                        condition: stepCase.delayLoad ? "3s delayed sets" : "Rendered settle",
                        widthLabel: w.label,
                        pass: stDiff.shift <= 1.0,
                        maxShiftPt: stDiff.shift,
                        notes: stDiff.note
                    ))
                }
            }
        }

        print("STRESS_STEP 11 Done sections")
        // Format and emit table
        var lines: [String] = [
            "Stress & Multi-Width Walk Score: **\(rows.filter(\.pass).count) / \(rows.count)**",
            "",
            "| Screen | Condition | Width | Holds still | Max shift (pt) | Notes |",
            "|---|---|---|---|---|---|",
        ]
        for r in rows {
            lines.append("| \(r.screen) | \(r.condition) | \(r.widthLabel) | \(r.pass ? "PASS" : "FAIL") | \(String(format: "%.1f", r.maxShiftPt)) | \(r.notes) |")
        }
        let table = lines.joined(separator: "\n")
        print("\nWALK14341_STRESS_BEGIN\n\(table)\nWALK14341_STRESS_END\n")
        try? FileManager.default.createDirectory(atPath: "/tmp/walk_14341", withIntermediateDirectories: true)
        try? table.write(toFile: "/tmp/walk_14341/stress-table.md", atomically: true, encoding: .utf8)

        if ProcessInfo.processInfo.environment["BL_14341_SKIP_ASSERT"] != "1" {
            XCTAssertGreaterThan(rows.count, 0, "Expected non-empty walk stress table")
            let fails = rows.filter { !$0.pass }.map { "\($0.screen) [\($0.condition), \($0.widthLabel)]: \($0.notes)" }
            XCTAssertEqual(fails.count, 0, fails.joined(separator: "\n"))
        }
    }

    func testSportsReturnWithThreeSecondDelayedBackfillHoldsStill14341() async throws {
        let mainNoNFLToday = try makeSportsFeed(includeNFLToday: false)
        let backfillWithNFLToday = try makeSportsFeed(includeNFLToday: true)
        let widths: [(label: String, width: CGFloat, size: DynamicTypeSize)] = [
            ("iPhone 390", 390, .large),
            ("AX5 390", 390, .accessibility5),
            ("iPad 834", 834, .large),
        ]

        for w in widths {
            let wave1Gate = AsyncGate()
            let returnGate = AsyncGate()
            let clockLock = NSLock()
            var simClock = baseNow
            let defaults = makeDefaults()
            let follow = FollowManager295A(defaults: defaults)
            _ = follow.toggle(.team(slug: "harbor-hawks", teamId: 2, name: "Harbor Hawks", sportKey: "basketball_nba"))
            let pin = PinManager(defaults: defaults, allowLegacyGuestPins: false)
            pin.togglePin(type: "event", id: 9901)

            let provider = StubSportsProvider(
                mains: [mainNoNFLToday, mainNoNFLToday],
                backfills: [backfillWithNFLToday, backfillWithNFLToday],
                backfillGate: { callIndex in
                    if callIndex == 1 {
                        await wave1Gate.wait()
                    } else {
                        await returnGate.wait()
                    }
                }
            )
            let vm = FeedViewModel(
                client: provider,
                telemetry: nil,
                clock: { clockLock.withLock { simClock } },
                autoRefreshEnabled: false
            )
            let sceneCtrl = ScenePhaseController()
            let view = SceneClockPhaseHost(state: sceneCtrl) {
                FeedView(
                    viewModel: vm,
                    leagueExpansionDefaults: defaults,
                    sportAffinitiesOverride: [:],
                    dayRowNowOverride: self.baseNow
                )
                .environment(\.followManager295A, follow)
                .environmentObject(pin)
                .environmentObject(NavigationCoordinator())
            }
            let hosted = mount(view, width: w.width, height: 900, size: w.size)
            await vm.startLoad()
            await hosted.layout()
            wave1Gate.release()
            try? await Task.sleep(for: .milliseconds(150))
            await hosted.layout()
            let beforeReturn = snapshotNodes(in: hosted.host.view)

            sceneCtrl.phase = .background
            await hosted.layout(loops: 2)
            clockLock.withLock { simClock = baseNow.addingTimeInterval(300) }
            sceneCtrl.phase = .active
            try? await Task.sleep(for: .seconds(3.0))
            await hosted.layout()
            let beforeReturnBackfill = snapshotNodes(in: hosted.host.view)
            returnGate.release()
            try? await Task.sleep(for: .milliseconds(250))
            await hosted.layout()
            let afterReturnBackfill = snapshotNodes(in: hosted.host.view)
            hosted.tearDown()

            let immediateDiff = maxDiff(before: beforeReturn, after: beforeReturnBackfill)
            let backfillDiff = maxDiff(before: beforeReturnBackfill, after: afterReturnBackfill)
            XCTAssertLessThanOrEqual(
                immediateDiff.shift,
                1.0,
                "Sports background return (+5m, 3s pending backfill) shifted on \(w.label): \(immediateDiff.note)"
            )
            XCTAssertLessThanOrEqual(
                backfillDiff.shift,
                1.0,
                "Sports 3s-delayed return backfill shifted on \(w.label): \(backfillDiff.note)"
            )
        }
    }
}
#endif
