import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Hands Discover one prepared answer after another.
private nonisolated final class ScriptedFeed14346: DiscoverFeedProviding, @unchecked Sendable {
    private let lock = NSLock()
    private var pages: [FeedResponse]

    init(_ pages: [FeedResponse]) { self.pages = pages }

    nonisolated func fetchDiscoverFeed(
        limit: Int, offset: Int, eventPct: Double?, cacheTTL: TimeInterval?
    ) async throws -> FeedResponse {
        lock.withLock { pages.removeFirst() }
    }
}

/// Decision 548: A (#14346): More, Normal, Less and Hide, and Hide is real. In the same
/// screen, a choice the account did not get says so and can be sent again (#15268).
@MainActor
final class InterestLevels14346Tests: XCTestCase {

    /// Holds what the model sent, and refuses while `refuses` is true.
    private actor SaveLog {
        private(set) var sent: [[String: Double]] = []
        private var refuses: Bool

        init(refuses: Bool = false) { self.refuses = refuses }

        func accept() { refuses = false }

        func save(_ affinities: [String: Double]) throws {
            sent.append(affinities)
            if refuses { throw URLError(.notConnectedToInternet) }
        }
    }

    private func makeModel(served: [String: Double], log: SaveLog) -> PreferencesViewModel {
        let model = PreferencesViewModel(
            morningDigestUpdater: { $0 },
            interestsSaver: { affinities in try await log.save(affinities) }
        )
        model.apply(loaded: PreferencesResponse(
            homeLocation: nil,
            sportAffinities: served,
            onboardingCompleted: true,
            favorites: [],
            pushPreferences: nil
        ))
        return model
    }

    private func waitForSaves(_ count: Int, in log: SaveLog) async {
        for _ in 0..<400 {
            let saved = await log.sent.count
            if saved >= count { return }
            try? await Task.sleep(nanoseconds: 5_000_000)
        }
    }

    // MARK: - What a stored value means

    func testEveryStoredValueReadsAsOneOfTheFourNames() {
        let expected: [(stored: Double?, level: AffinityLevel)] = [
            (1.0, .more),
            (0.3, .normal),
            (0.1, .less),
            (0.0, .less),   // the old "Nah" ranked a sport down; it never hid one
            (-1.0, .hide),
            (nil, .normal), // never touched: ranked as it comes
        ]
        for (stored, level) in expected {
            XCTAssertEqual(AffinityLevel.level(forStored: stored), level, "stored \(String(describing: stored))")
        }
        for level in AffinityLevel.allCases {
            XCTAssertEqual(AffinityLevel.level(forStored: level.rawValue), level, "\(level.label) must read back as itself")
        }
    }

    func testAHideSetOnTheWebsiteShowsAsHideInTheApp() {
        let model = makeModel(served: ["golf_pga": -1.0, "golf_dp_world": -1.0, "golf_lpga": -1.0, "golf_liv": -1.0, "nfl": 1.0], log: SaveLog())
        XCTAssertEqual(model.affinityLevel(for: "golf"), .hide)
        XCTAssertEqual(model.chosenInterests14346.map(\.key), ["nfl", "golf"], "More first, then Hide")
    }

    func testTheShortListLeavesOutWhatIsNormalOrLess() {
        let model = makeModel(served: ["nfl": 0.3, "nba": 0.1, "hockey": 0.0], log: SaveLog())
        XCTAssertTrue(model.chosenInterests14346.isEmpty)
    }

    // MARK: - What a tap sends

    func testChoosingHideSendsMinusOneAtOnceAndWritesNothingElse() async {
        let log = SaveLog()
        let model = makeModel(served: ["nfl": 1.0, "motorsport": 1.0], log: log)
        let reachedDiscover = expectation(forNotification: .savedInterestsDidChange14346, object: nil)

        model.setAffinity("cricket", level: .hide)
        await waitForSaves(1, in: log)

        let sent = await log.sent
        XCTAssertEqual(sent, [["cricket": -1.0, "nfl": 1.0, "motorsport": 1.0]],
                       "one save, with the untouched sports left out and the web-only one kept")
        await fulfillment(of: [reachedDiscover], timeout: 2)
        XCTAssertFalse(model.interestsNotSaved)
    }

    // MARK: - Discover after a Hide

    private func page(ids: [Int], notice: String? = nil) throws -> FeedResponse {
        let items = ids.map { id in
            """
            {"type":"futures","score":90,"data":{"id":\(id),"name":"Made-up market \(id)","llm_sport_category":"economics","source":"kalshi","status":"open","top_outcomes":[{"id":\(id * 10),"name":"A","probability":0.55,"rank":1}],"outcome_count":1}}
            """
        }.joined(separator: ",")
        let said = notice.map { #","hidden_sports_notice":"\#($0)""# } ?? ""
        let json = """
        {"items":[\(items)],"total":\(ids.count),"limit":20,"offset":0,"has_more":false\(said)}
        """
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(FeedResponse.self, from: Data(json.utf8))
    }

    func testAReaderWhoHidEverythingIsToldSoAndGetsCardsBackAfterUndoingIt() async throws {
        let said = "Some sports are hidden on Discover."
        let first = try page(ids: [1, 2, 3])
        let hidden = try page(ids: [], notice: said)
        let undone = try page(ids: [2])
        let vm = DiscoverViewModel(client: ScriptedFeed14346([first, hidden, undone]), lastGood: nil, telemetry: nil)
        vm.openingEditionEnabled = false

        await vm.load()
        XCTAssertEqual(vm.items.count, 3)
        XCTAssertNil(vm.hiddenSportsNotice)
        XCTAssertFalse(vm.everyCardIsHidden14346)

        await vm.reloadForSavedInterests14346()
        XCTAssertTrue(vm.items.isEmpty, "the hidden cards are gone")
        XCTAssertEqual(vm.hiddenSportsNotice, said)
        XCTAssertTrue(vm.everyCardIsHidden14346, "an empty page says why it is empty")

        await vm.reloadForSavedInterests14346()
        XCTAssertEqual(vm.items.count, 1, "a sport no longer hidden comes back without a pull")
        XCTAssertNil(vm.hiddenSportsNotice)
        XCTAssertFalse(vm.everyCardIsHidden14346)
    }

    func testTheEndCardSaysSportsAreHiddenAndOpensTheChoices() throws {
        var opened = 0
        let card = NativeFeedEndCard(
            onRefresh: {},
            phase: .idle,
            hiddenSportsNotice: "Some sports are hidden on Discover.",
            onReviewInterests: { opened += 1 }
        )
        let host = hostForMeasurement(card.frame(width: 358))
        let frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        window.frame = frame
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.2))

        let words = DailyGameAXTreeCall227.text(in: host)
        XCTAssertTrue(words.contains("Some sports are hidden on Discover."), words)
        let link = try XCTUnwrap(
            DailyGameAXTreeCall227.element(identifiedBy: "discover-review-interests-14346", in: host), words
        )
        XCTAssertTrue(link.accessibilityActivate())
        XCTAssertEqual(opened, 1)
    }

    // MARK: - A save the account did not get (#15268)

    func testARefusedSaveSaysSoKeepsTheChoiceAndTryAgainSendsItOnce() async {
        let log = SaveLog(refuses: true)
        let model = makeModel(served: ["nfl": 1.0], log: log)
        XCTAssertFalse(model.interestsNotSaved, "a page that saved nothing has nothing to say")

        model.setAffinity("tennis", level: .hide)
        await waitForSaves(1, in: log)
        for _ in 0..<400 where !model.interestsNotSaved {
            try? await Task.sleep(nanoseconds: 5_000_000)
        }
        XCTAssertTrue(model.interestsNotSaved)
        XCTAssertFalse(model.savingInterests)
        XCTAssertEqual(model.affinityLevel(for: "tennis"), .hide, "the choice stays on the screen")

        await log.accept()
        await model.saveInterests()
        XCTAssertFalse(model.interestsNotSaved, "a save that landed clears the notice")
        let sent = await log.sent
        XCTAssertEqual(sent.count, 2)
        XCTAssertEqual(sent.last, ["nfl": 1.0, "tennis": -1.0], "Try again sends what the reader sees")
    }

    func testAnotherAccountNeverSeesTheNotice() async {
        let log = SaveLog(refuses: true)
        let model = makeModel(served: ["nfl": 1.0], log: log)
        await model.saveInterests()
        XCTAssertTrue(model.interestsNotSaved)
        model.forgetUnsavedInterests()
        XCTAssertFalse(model.interestsNotSaved)
    }

    func testTheNoticeStandsBesideTheChoicesAndOffersToTryAgain() throws {
        let view = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Views/PreferencesView.swift")
        let source = try String(contentsOf: view, encoding: .utf8)
        let start = try XCTUnwrap(source.range(of: "private var interestsSection: some View {"))
        let end = try XCTUnwrap(source.range(of: "private func affinityCard(", range: start.upperBound..<source.endIndex))
        let section = String(source[start.upperBound..<end.lowerBound])
        XCTAssertEqual(PreferencesView.interestsNotSavedCopy15268, "Not saved to your account.")
        XCTAssertTrue(section.contains("if viewModel.interestsNotSaved {"))
        XCTAssertTrue(section.contains("Task { await viewModel.saveInterests() }"))
        XCTAssertTrue(section.contains("\"Try again\""))
    }
}
