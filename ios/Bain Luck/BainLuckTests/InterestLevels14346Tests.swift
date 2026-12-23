import XCTest
@testable import Bain_Luck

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
