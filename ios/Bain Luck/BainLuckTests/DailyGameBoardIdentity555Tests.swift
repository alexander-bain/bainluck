import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

/// Regression guards for Coordinator Call 555 (`#16138`, Checker `7920098528`, Report 352):
/// Restored Daily group and public boards must resolve self identity strictly from verified
/// restored/session entry IDs — never by equal-answer inference, prior-account local store
/// entry IDs/nicknames, or stale cached `pubBoard.me`.
@MainActor
final class DailyGameBoardIdentity555Tests: XCTestCase {

    private var createdSuiteNames: [String] = []

    override class func setUp() {
        super.setUp()
        forceAutomationEnabled555()
    }

    private nonisolated static func forceAutomationEnabled555() {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(1)
    }

    override func tearDown() {
        for suite in createdSuiteNames {
            UserDefaults(suiteName: suite)?.removePersistentDomain(forName: suite)
        }
        createdSuiteNames.removeAll()
        Call555AccountOrigin.handler = nil
        super.tearDown()
    }

    private func makeDefaults(_ prefix: String = "Call555") -> UserDefaults {
        let suite = "\(prefix).\(UUID().uuidString)"
        createdSuiteNames.append(suite)
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return defaults
    }

    private func makeEdition(day: String = "2026-12-21") throws -> DailyGameEdition12619 {
        let json = """
        {
          "day": "\(day)",
          "today_day": "\(day)",
          "is_today": true,
          "edition_code": "555M",
          "frozen_at": "\(day)T08:00:00Z",
          "pack": {
            "id": "\(day)",
            "code": "555M",
            "asOf": "Mon Dec 21, 6:00 AM PT",
            "perRound": 1,
            "steps": [
              {"name": "Easy", "how": "Above or below 50%?"},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number."}
            ],
            "coinTaps": [0, 1, null],
            "topics": ["Civic", "Science", "Odd stuff"],
            "cards": [
              {"id":"c555-1","kind":"side","flavor":"side","ours":false,"topic":"Civic","emoji":"⛴️","extras":["🌊","🌉"],"prompt":"Northline Ferry opens a winter route","short":"Winter route","context":"Schedule.","answer":24},
              {"id":"c555-2","kind":"four","flavor":"four","ours":false,"topic":"Science","emoji":"🛰️","extras":["🚀","🌕"],"prompt":"Orbital payload deploys on window one","short":"Orbital deploy","context":"Manifest.","answer":68,"options":[35,51,68,84]},
              {"id":"c555-3","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🔋","extras":["⚡","☀️"],"prompt":"Grid solar hits new monthly peak","short":"Solar peak","context":"Outlook.","answer":64}
            ]
          }
        }
        """
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(json.utf8))
    }

    private let sampleAnswers: [Int?] = [0, 2, 64]
    private let sampleStepTimes: [Int] = [6, 8, 10]
    private let dayPT = "2026-12-21"
    private let groupCode = "grp555test"

    private func makeAPI() -> APIClient {
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [Call555AccountOrigin.self]
        return APIClient(session: URLSession(configuration: config))
    }

    private func makeRestoredVM(
        edition: DailyGameEdition12619,
        boardEntryId: Int?,
        groupCode: String?,
        accountUserID: String = "user-555-new",
        answers: [Int?]? = nil
    ) async throws -> DailyGameViewModel12619 {
        let useAnswers = answers ?? sampleAnswers
        let defaults = makeDefaults("Call555VM")
        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: tracker,
            anonymousBackTomorrowRecorder: { _ in },
            runClockLoop: false,
            todayDayPT: edition.day
        )
        let payload = DailyGameAccountSyncBuilder15290.buildDailyPayload(
            pack: edition.pack,
            dayPT: edition.day,
            answers: useAnswers,
            stepTimes: sampleStepTimes,
            boardEntryId: boardEntryId,
            groupCode: groupCode,
            source: "live"
        )
        var gameDict = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(payload)) as? [String: Any])
        gameDict["client_game_id"] = "web-daily-\(edition.day)"
        let reply = try JSONSerialization.data(withJSONObject: [
            "day_pt": edition.day,
            "daily_played": true,
            "daily_days_played": 2,
            "daily_streak": 2,
            "daily_game": gameDict,
        ])
        Call555AccountOrigin.handler = { req in
            if req.url?.path == "/api/guess/me/stats" {
                return (200, Data(#"{"available":false,"days_played":0,"current_streak":0,"best_streak":0,"accuracy_by_topic":{},"recent_plays":[]}"#.utf8))
            }
            return (200, reply)
        }
        let date = try XCTUnwrap(ISO8601DateFormatter().date(from: "\(edition.day)T18:00:00Z"))
        await vm.refreshForPlayDoor(accountUserID: accountUserID, date: date, api: makeAPI())
        XCTAssertEqual(vm.phase, .finished)
        return vm
    }

    private func renderStrings<V: View>(_ view: V, height: CGFloat = 1400) -> [String] {
        Self.forceAutomationEnabled555()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
        var collected: [String] = []
        for mountAttempt in 0..<4 {
            let host = hostForMeasurement(
                NavigationStack { view }
                    .environment(\.colorScheme, .light),
                at: .large
            )
            host.view.frame = bounds
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            window.frame = bounds
            window.rootViewController = host
            window.isHidden = false
            window.makeKeyAndVisible()
            for _ in 0..<10 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.03))
            }
            collected = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
            window.isHidden = true
            window.rootViewController = nil
            if collected.count > 10 {
                break
            }
            if mountAttempt < 3 {
                Self.forceAutomationEnabled555()
                RunLoop.current.run(until: Date().addingTimeInterval(0.15))
            }
        }
        return collected
    }

    nonisolated private func makeEntry(
        id: Int,
        nickname: String,
        answers: [Int],
        points: Int,
        seconds: Int
    ) -> DailyGameGroupBoardEntry12619 {
        DailyGameGroupBoardEntry12619(
            entryId: id,
            nickname: nickname,
            answers: answers.map { Optional($0) },
            points: points,
            stepPoints: [points / 3, points / 3, points - 2 * (points / 3)],
            stepLabels: ["Easy", "Med", "Hard"],
            totalTimeSeconds: seconds
        )
    }

    nonisolated private func makePublicEntry(
        id: Int,
        rank: Int,
        nickname: String,
        points: Int,
        seconds: Int
    ) -> DailyGamePublicBoardEntry12619 {
        DailyGamePublicBoardEntry12619(
            entryId: id,
            rank: rank,
            nickname: nickname,
            points: points,
            stepPoints: [points / 3, points / 3, points - 2 * (points / 3)],
            stepLabels: ["Easy", "Med", "Hard"],
            totalTimeSeconds: seconds
        )
    }

    private func makeView(
        vm: DailyGameViewModel12619,
        groupBoardVM: DailyGameGroupBoardViewModel12619,
        groupStore: DailyGameGroupStore12619,
        publicBoardVM: DailyGamePublicBoardViewModel12619,
        reportController: DailyGameBoardReportController15010? = nil,
        isSignedIn: Bool = true,
        accountUserId: String? = "user-555-new",
        playerName: String? = "Sora",
        groupCode: String? = "grp555test"
    ) -> DailyGameView12619 {
        let syncDefaults = makeDefaults("Call555Sync")
        let syncCtrl = DailyGameAccountSyncController15290(store: DailyGameAccountSyncStore15290(defaults: syncDefaults))
        syncCtrl.seedForTesting(state: .saved)
        return DailyGameView12619(
            vm: vm,
            isSignedIn: isSignedIn,
            accountUserId: accountUserId,
            playerName: playerName,
            groupCode: groupCode,
            groupBoardVM: groupBoardVM,
            groupStore: groupStore,
            publicBoardVM: publicBoardVM,
            boardReportController: reportController,
            accountSyncController: syncCtrl,
            initialMoreDetailsExpanded15642: true
        )
    }

    // MARK: - 1. NO_RESTORED_ID_ONE_EQUAL_PEER (both ID orientations × both row orders)

    func testNoRestoredIdOneEqualPeerNeverClaimsPeerAndPreservesBlockAndReport555() async throws {
        let edition = try makeEdition(day: dayPT)
        let ownPicks = DailyGameScoring12619.submissionAnswers(pack: edition.pack, answers: sampleAnswers)
        let diffPicks = [ownPicks[0] == 0 ? 1 : 0, ownPicks[1], ownPicks[2]]
        let orientations = [(901, 902), (902, 901)]

        for (peerId, otherId) in orientations {
            for peerFirst in [true, false] {
                let peerEntry = makeEntry(id: peerId, nickname: "Devon", answers: ownPicks, points: 180, seconds: 22)
                let otherEntry = makeEntry(id: otherId, nickname: "Riley", answers: diffPicks, points: 120, seconds: 30)
                let entries = peerFirst ? [peerEntry, otherEntry] : [otherEntry, peerEntry]
                let groupBoard = DailyGameGroupBoardResponse12619(
                    day: dayPT, editionCode: "555M", groupCode: groupCode, entries: entries
                )
                let amberPub = makePublicEntry(id: 903, rank: 3, nickname: "Amber", points: 110, seconds: 40)
                let pubEntries = (peerFirst
                    ? [
                        makePublicEntry(id: peerId, rank: 1, nickname: "Devon", points: 180, seconds: 22),
                        makePublicEntry(id: otherId, rank: 2, nickname: "Riley", points: 120, seconds: 30),
                    ]
                    : [
                        makePublicEntry(id: otherId, rank: 1, nickname: "Riley", points: 120, seconds: 30),
                        makePublicEntry(id: peerId, rank: 2, nickname: "Devon", points: 180, seconds: 22),
                    ]) + [amberPub]
                let pubBoard = DailyGamePublicBoardResponse12619(
                    day: dayPT, editionCode: "555M", totalCount: 3, page: 1, totalPages: 1,
                    entries: pubEntries, me: nil
                )

                var capturedRequestEntryIds: [Int?] = []
                let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupBoard })
                let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, entryId in
                    capturedRequestEntryIds.append(entryId)
                    return pubBoard
                })
                await groupVM.load(groupCode: groupCode, day: dayPT)
                await pubVM.load(day: dayPT, page: 1, entryId: nil)

                let vm = try await makeRestoredVM(edition: edition, boardEntryId: nil, groupCode: groupCode)
                let store = DailyGameGroupStore12619(defaults: makeDefaults("Call555G1"))
                let reportDefaults = makeDefaults("Call555R1")
                let blockedDefaults = makeDefaults("Call555B1")
                let reportCtrl = DailyGameBoardReportController15010(
                    store: DailyGameBoardReportedStore15010(defaults: reportDefaults),
                    blockedStore: DailyGameBoardBlockedNamesStore15642(defaults: blockedDefaults)
                )

                let view = makeView(
                    vm: vm, groupBoardVM: groupVM, groupStore: store,
                    publicBoardVM: pubVM, reportController: reportCtrl
                )
                let strings = renderStrings(view)
                let flat = strings.joined(separator: " | ")

                XCTAssertTrue(flat.contains("Devon"), "orient=\(peerId)/\(otherId) peerFirst=\(peerFirst): equal-answer peer must keep own name, got: \(flat)")
                XCTAssertFalse(flat.contains("Devon (You)"), "orient=\(peerId)/\(otherId) peerFirst=\(peerFirst): equal-answer peer must not be labeled You")
                XCTAssertEqual(
                    strings.filter { $0 == "More row actions" }.count,
                    5,
                    "Both peer rows on both boards plus Amber (public-only) must remain reportable: \(strings)"
                )

                // Blocking equal-answer peer "Devon" must hide Devon's rows on both boards (only the block toast banner names Devon).
                reportCtrl.blockName("Devon")
                let blockedStrings = renderStrings(view)
                let blockedRowsOnly = blockedStrings.filter { !$0.hasPrefix("Blocked Devon.") }
                XCTAssertFalse(blockedRowsOnly.contains("Devon"), "Blocked equal-answer peer Devon row must be hidden on both boards: \(blockedRowsOnly)")
                XCTAssertFalse(blockedRowsOnly.contains("180 points"), "Blocked equal-answer peer Devon score row must be hidden on both boards: \(blockedRowsOnly)")
                XCTAssertTrue(blockedRowsOnly.contains("Blocked") == false || blockedRowsOnly.contains("Riley"))
                XCTAssertTrue(blockedRowsOnly.contains("Riley"), "Unblocked peer Riley must remain visible")

                // Reset and verify explicit public board request carries nil entryId (never peerId).
                XCTAssertTrue(capturedRequestEntryIds.allSatisfy { $0 == nil }, "Public request must not send peerId: \(capturedRequestEntryIds)")
            }
        }
    }

    // MARK: - 2. NO_RESTORED_ID_TWO_EQUAL_PEERS

    func testNoRestoredIdTwoEqualPeersNeverClaimsEither555() async throws {
        let edition = try makeEdition(day: dayPT)
        let ownPicks = DailyGameScoring12619.submissionAnswers(pack: edition.pack, answers: sampleAnswers)
        let e1 = makeEntry(id: 901, nickname: "Devon", answers: ownPicks, points: 180, seconds: 22)
        let e2 = makeEntry(id: 902, nickname: "Kieran", answers: ownPicks, points: 180, seconds: 25)
        let groupBoard2 = DailyGameGroupBoardResponse12619(day: dayPT, editionCode: "555M", groupCode: groupCode, entries: [e1, e2])
        let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupBoard2 })
        let pubBoard2 = DailyGamePublicBoardResponse12619(
            day: self.dayPT, editionCode: "555M", totalCount: 3, page: 1, totalPages: 1,
            entries: [
                makePublicEntry(id: 901, rank: 1, nickname: "Devon", points: 180, seconds: 22),
                makePublicEntry(id: 902, rank: 2, nickname: "Kieran", points: 180, seconds: 25),
                makePublicEntry(id: 903, rank: 3, nickname: "Amber", points: 110, seconds: 40),
            ],
            me: nil
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard2 })
        await groupVM.load(groupCode: groupCode, day: dayPT)
        await pubVM.load(day: dayPT, page: 1, entryId: nil)

        let vm = try await makeRestoredVM(edition: edition, boardEntryId: nil, groupCode: groupCode)
        let store = DailyGameGroupStore12619(defaults: makeDefaults("Call555G2"))
        let strings = renderStrings(makeView(vm: vm, groupBoardVM: groupVM, groupStore: store, publicBoardVM: pubVM))
        let flat = strings.joined(separator: " | ")
        XCTAssertTrue(flat.contains("Devon"))
        XCTAssertTrue(flat.contains("Kieran"))
        XCTAssertEqual(strings.filter { $0 == "More row actions" }.count, 5, "Neither equal peer should be treated as self (plus Amber on public): \(strings)")
    }

    // MARK: - 3. ACCOUNT_SWITCH_PRIOR_LOCAL_ID (VALID_RESTORED_ID)

    func testAccountSwitchPriorLocalIdPrefersValidRestoredIdOverPriorLocalIdAndNickname555() async throws {
        let edition = try makeEdition(day: dayPT)
        let ownPicks = DailyGameScoring12619.submissionAnswers(pack: edition.pack, answers: sampleAnswers)
        let diffPicks = [ownPicks[0] == 0 ? 1 : 0, ownPicks[1], ownPicks[2]]
        let orientations = [(901, 902), (902, 901)]

        for (priorId, newRestoredId) in orientations {
            for priorFirst in [true, false] {
                let priorEntry = makeEntry(id: priorId, nickname: "Mina", answers: diffPicks, points: 130, seconds: 31)
                let newEntry = makeEntry(id: newRestoredId, nickname: "Sora", answers: ownPicks, points: 180, seconds: 22)
                let entries = priorFirst ? [priorEntry, newEntry] : [newEntry, priorEntry]
                let groupBoard3 = DailyGameGroupBoardResponse12619(day: dayPT, editionCode: "555M", groupCode: groupCode, entries: entries)
                let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupBoard3 })
                let amberPub3 = makePublicEntry(id: 903, rank: 3, nickname: "Amber", points: 110, seconds: 40)
                let pubEntries = (priorFirst
                    ? [
                        makePublicEntry(id: priorId, rank: 1, nickname: "Mina", points: 130, seconds: 31),
                        makePublicEntry(id: newRestoredId, rank: 2, nickname: "Sora", points: 180, seconds: 22),
                    ]
                    : [
                        makePublicEntry(id: newRestoredId, rank: 1, nickname: "Sora", points: 180, seconds: 22),
                        makePublicEntry(id: priorId, rank: 2, nickname: "Mina", points: 130, seconds: 31),
                    ]) + [amberPub3]
                let pubMe = makePublicEntry(id: newRestoredId, rank: priorFirst ? 2 : 1, nickname: "Sora", points: 180, seconds: 22)
                let pubBoard3 = DailyGamePublicBoardResponse12619(
                    day: dayPT, editionCode: "555M", totalCount: 3, page: 1, totalPages: 1,
                    entries: pubEntries, me: pubMe
                )
                let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard3 })
                await groupVM.load(groupCode: groupCode, day: dayPT)
                await pubVM.load(day: dayPT, page: 1, entryId: newRestoredId)

                let vm = try await makeRestoredVM(edition: edition, boardEntryId: newRestoredId, groupCode: groupCode)
                let store = DailyGameGroupStore12619(defaults: makeDefaults("Call555G3"))
                store.saveBoardName("Mina")
                store.recordSubmitted(groupCode: groupCode, dayPT: dayPT, nickname: "Mina", entryId: priorId, entryKey: "prior-key")

                let strings = renderStrings(makeView(vm: vm, groupBoardVM: groupVM, groupStore: store, publicBoardVM: pubVM))
                let flat = strings.joined(separator: " | ")
                XCTAssertTrue(flat.contains("Mina"), "Prior account Mina must stay visible as a peer row: \(flat)")
                XCTAssertFalse(flat.contains("Mina (You)"), "Prior account Mina must never be marked You")
                XCTAssertTrue(flat.contains("You"), "Restored self Sora must show You: \(flat)")
                XCTAssertEqual(strings.filter { $0 == "More row actions" }.count, 3, "Only Mina (1 per board) plus Amber (public-only) should have report menu, never Sora: \(strings)")
            }
        }
    }

    // MARK: - 4. ACCOUNT_SWITCH_PRIOR_LOCAL_ID (ABSENT_RESTORED_ID)

    func testAccountSwitchPriorLocalIdWithAbsentRestoredIdNeverUsesPriorLocalIdOrNickname555() async throws {
        let edition = try makeEdition(day: dayPT)
        let ownPicks = DailyGameScoring12619.submissionAnswers(pack: edition.pack, answers: sampleAnswers)
        let diffPicks = [ownPicks[0] == 0 ? 1 : 0, ownPicks[1], ownPicks[2]]
        let priorEntry = makeEntry(id: 901, nickname: "Mina", answers: diffPicks, points: 130, seconds: 31)
        let peerEntry = makeEntry(id: 902, nickname: "Devon", answers: ownPicks, points: 180, seconds: 22)

        let groupBoard45 = DailyGameGroupBoardResponse12619(day: dayPT, editionCode: "555M", groupCode: groupCode, entries: [priorEntry, peerEntry])
        let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupBoard45 })
        let pubBoard4 = DailyGamePublicBoardResponse12619(
            day: self.dayPT, editionCode: "555M", totalCount: 3, page: 1, totalPages: 1,
            entries: [
                makePublicEntry(id: 901, rank: 1, nickname: "Mina", points: 130, seconds: 31),
                makePublicEntry(id: 902, rank: 2, nickname: "Devon", points: 180, seconds: 22),
                makePublicEntry(id: 903, rank: 3, nickname: "Amber", points: 110, seconds: 40),
            ],
            me: nil
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard4 })
        await groupVM.load(groupCode: groupCode, day: dayPT)
        await pubVM.load(day: dayPT, page: 1, entryId: nil)

        let vm = try await makeRestoredVM(edition: edition, boardEntryId: nil, groupCode: groupCode)
        let store = DailyGameGroupStore12619(defaults: makeDefaults("Call555G4"))
        store.saveBoardName("Mina")
        store.recordSubmitted(groupCode: groupCode, dayPT: dayPT, nickname: "Mina", entryId: 901, entryKey: "prior-key")

        let strings = renderStrings(makeView(vm: vm, groupBoardVM: groupVM, groupStore: store, publicBoardVM: pubVM))
        let flat = strings.joined(separator: " | ")
        XCTAssertTrue(flat.contains("Mina"))
        XCTAssertTrue(flat.contains("Devon"))
        XCTAssertFalse(flat.contains("Mina (You)"))
        XCTAssertFalse(flat.contains("Devon (You)"))
        XCTAssertEqual(strings.filter { $0 == "More row actions" }.count, 5, "Neither Mina nor Devon may be claimed as self (plus Amber on public): \(strings)")
    }

    // MARK: - 5. ACCOUNT_SWITCH_CACHED_ME_ONLY

    func testAccountSwitchCachedPublicMeWithoutRestoredIdIsNeverShownAsSelfOrPlaceBanner555() async throws {
        let edition = try makeEdition(day: dayPT)
        let diffPicks = [1, 2, 64]
        let priorEntry = makeEntry(id: 901, nickname: "Mina", answers: diffPicks, points: 130, seconds: 31)
        let peerEntry = makeEntry(id: 902, nickname: "Devon", answers: diffPicks, points: 120, seconds: 35)
        let cachedMe = makePublicEntry(id: 901, rank: 1, nickname: "Mina", points: 130, seconds: 31)

        let groupBoard45 = DailyGameGroupBoardResponse12619(day: dayPT, editionCode: "555M", groupCode: groupCode, entries: [priorEntry, peerEntry])
        let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupBoard45 })
        let pubBoard5 = DailyGamePublicBoardResponse12619(
            day: self.dayPT, editionCode: "555M", totalCount: 3, page: 1, totalPages: 1,
            entries: [
                cachedMe,
                makePublicEntry(id: 902, rank: 2, nickname: "Devon", points: 120, seconds: 35),
                makePublicEntry(id: 903, rank: 3, nickname: "Amber", points: 110, seconds: 40),
            ],
            me: cachedMe
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard5 })
        await groupVM.load(groupCode: groupCode, day: dayPT)
        await pubVM.load(day: dayPT, page: 1, entryId: 901)

        // New account has NO restored board_entry_id and NO local submission.
        let vm = try await makeRestoredVM(edition: edition, boardEntryId: nil, groupCode: groupCode)
        let store = DailyGameGroupStore12619(defaults: makeDefaults("Call555G5"))
        let strings = renderStrings(makeView(vm: vm, groupBoardVM: groupVM, groupStore: store, publicBoardVM: pubVM))
        let flat = strings.joined(separator: " | ")

        XCTAssertTrue(
            flat.contains("Everyone today") && flat.contains("Mina") && flat.contains("Devon") && flat.contains("Amber"),
            "Intended group and public boards must render before checking identity: \(flat)"
        )
        XCTAssertFalse(flat.contains("You are 1st of 3"), "Cached stale me must not render place banner: \(flat)")
        XCTAssertFalse(flat.contains("1st of 3"), "Cached stale me must not render day rank link: \(flat)")
        XCTAssertEqual(strings.filter { $0 == "More row actions" }.count, 5, "Cached stale me must stay reportable (plus Amber on public): \(strings)")
    }

    // MARK: - 6. SEPARATE_STALE_RESPONSE_CONTROL (no double-self while refresh pending/failed)

    func testStalePublicMeNeverCausesDoubleSelfOrWrongPlaceBannerWithValidRestoredId555() async throws {
        let oldMe = makePublicEntry(id: 901, rank: 2, nickname: "Mina", points: 140, seconds: 30)
        let newSelf = makePublicEntry(id: 902, rank: 1, nickname: "Sora", points: 180, seconds: 22)
        let staleBoard = DailyGamePublicBoardResponse12619(
            day: dayPT, editionCode: "555M", totalCount: 2, page: 1, totalPages: 1,
            entries: [newSelf, oldMe], me: oldMe
        )
        let freshBoard = DailyGamePublicBoardResponse12619(
            day: dayPT, editionCode: "555M", totalCount: 2, page: 1, totalPages: 1,
            entries: [newSelf, oldMe], me: newSelf
        )

        var shouldFailRefresh = false
        var returnFresh = false
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
            if shouldFailRefresh {
                throw APIError.httpError(statusCode: 500, body: "boom")
            }
            return returnFresh ? freshBoard : staleBoard
        })
        await pubVM.load(day: dayPT, page: 1, entryId: 901)

        // Failed refresh retains stale response where me=901 while explicit currentPlayerEntryId=902.
        shouldFailRefresh = true
        await pubVM.load(day: dayPT, page: 1, entryId: 902)
        XCTAssertNotNil(pubVM.refreshError)

        let card = DailyGamePublicBoardCard12619(
            vm: pubVM,
            currentPlayerEntryId: 902,
            onPageChange: { _ in },
            onRetry: {},
            reportController: DailyGameBoardReportController15010(
                store: DailyGameBoardReportedStore15010(defaults: makeDefaults("Call555RS")),
                blockedStore: DailyGameBoardBlockedNamesStore15642(defaults: makeDefaults("Call555BS"))
            ),
            isToday: true,
            allowServerMeWithoutExplicitId: false
        )
        let staleStrings = renderStrings(card.padding(16), height: 700)
        let staleFlat = staleStrings.joined(separator: " | ")
        XCTAssertFalse(staleFlat.contains("You are 2nd of 2"), "Stale me=901 must not display place summary when explicit ID is 902: \(staleFlat)")
        XCTAssertEqual(staleStrings.filter { $0 == "More row actions" }.count, 1, "Only oldMe (901) must be reportable — zero double-self: \(staleStrings)")
        XCTAssertTrue(staleFlat.contains("Mina"), "Stale me=901 must keep its own name Mina: \(staleFlat)")

        // After matching refresh returns me=902, place summary appears for 902.
        shouldFailRefresh = false
        returnFresh = true
        await pubVM.load(day: dayPT, page: 1, entryId: 902)
        let freshStrings = renderStrings(card.padding(16), height: 700)
        let freshFlat = freshStrings.joined(separator: " | ")
        XCTAssertTrue(freshFlat.contains("You are 1st of 2") || freshFlat.contains("1st of 2"), "Matching me=902 must show place summary: \(freshFlat)")
        XCTAssertEqual(freshStrings.filter { $0 == "More row actions" }.count, 1, "Only rival Mina (901) should have report menu: \(freshStrings)")
    }

    // MARK: - 7. VERIFIED_SAME_ACCOUNT_AND_ANONYMOUS_CONTROLS

    func testAnonymousLocalPlayPreservesLocalEntryIdAndPublicMeFallback555() async throws {
        let edition = try makeEdition(day: dayPT)
        let defaults = makeDefaults("Call555Anon")
        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: dayPT,
                answers: sampleAnswers,
                timedOutIndices: [],
                stepTimes: sampleStepTimes
            )
        )
        let vm = DailyGameViewModel12619(
            loader: { edition },
            tracker: tracker,
            anonymousBackTomorrowRecorder: { _ in },
            runClockLoop: false,
            todayDayPT: dayPT
        )
        await vm.load(restoreSavedCompletion: true, expectedDayPT: dayPT)
        XCTAssertNil(vm.restoredAccountGame)
        XCTAssertEqual(vm.phase, .finished)

        let ownPicks = DailyGameScoring12619.submissionAnswers(pack: edition.pack, answers: sampleAnswers)
        let selfEntry = makeEntry(id: 905, nickname: "Sora", answers: ownPicks, points: 180, seconds: 22)
        let peerEntry = makeEntry(id: 906, nickname: "Devon", answers: ownPicks, points: 170, seconds: 28)
        let selfPub = makePublicEntry(id: 905, rank: 1, nickname: "Sora", points: 180, seconds: 22)
        let peerPub = makePublicEntry(id: 906, rank: 2, nickname: "Devon", points: 170, seconds: 28)

        let amberPub7 = makePublicEntry(id: 903, rank: 3, nickname: "Amber", points: 110, seconds: 40)
        let groupBoard7 = DailyGameGroupBoardResponse12619(day: dayPT, editionCode: "555M", groupCode: groupCode, entries: [selfEntry, peerEntry])
        let pubBoard7 = DailyGamePublicBoardResponse12619(
            day: dayPT, editionCode: "555M", totalCount: 3, page: 1, totalPages: 1,
            entries: [selfPub, peerPub, amberPub7], me: selfPub
        )
        let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupBoard7 })
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard7 })
        await groupVM.load(groupCode: groupCode, day: dayPT)
        await pubVM.load(day: dayPT, page: 1, entryId: 905)

        let store = DailyGameGroupStore12619(defaults: makeDefaults("Call555G7"))
        store.saveBoardName("Sora")
        store.recordSubmitted(groupCode: groupCode, dayPT: dayPT, nickname: "Sora", entryId: 905, entryKey: "anon-key")

        let strings = renderStrings(makeView(
            vm: vm, groupBoardVM: groupVM, groupStore: store, publicBoardVM: pubVM,
            isSignedIn: false, accountUserId: nil, playerName: nil
        ))
        let flat = strings.joined(separator: " | ")
        XCTAssertTrue(flat.contains("You"), "Anonymous local submission must still mark self as You: \(flat)")
        XCTAssertEqual(strings.filter { $0 == "More row actions" }.count, 3, "Only peer Devon (1 per board) plus Amber (public-only) should have report menu in anonymous mode: \(strings)")
    }

    // MARK: - 8. FRESH_REQUEST_CANONICAL_ALIAS (OWN_SCORE_DENOMINATOR, ties, stale, absent)

    func testFreshCanonicalAliasExcludesOwnScoreWithoutPromotingStaleMeOrBreakingTies555() async throws {
        // Strict top score = 200 across 30 unique games; peer scores sit below 200.
        let aliasMe = makePublicEntry(id: 900, rank: 1, nickname: "Sora", points: 200, seconds: 20)
        let peerLow = makePublicEntry(id: 910, rank: 2, nickname: "Devon", points: 140, seconds: 30)
        var countsStrict: [String: Int] = ["200": 1, "140": 29]
        let curveStrict = DailyGamePublicBoardScoreCurve12619(
            source: "players",
            sampleCount: 30,
            playerCount: 30,
            playerThreshold: 30,
            randomGamesCount: 10_000,
            randomCounts: [:],
            playerCounts: countsStrict
        )
        let aliasBoard = DailyGamePublicBoardResponse12619(
            day: dayPT, editionCode: "555M", totalCount: 30, page: 1, totalPages: 1,
            entries: [aliasMe, peerLow], me: aliasMe, scoreCurve: curveStrict
        )

        var nextBoard = aliasBoard
        var failRefresh = false
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
            if failRefresh { throw APIError.httpError(statusCode: 500, body: "offline") }
            return nextBoard
        })

        // Fresh request for explicit ID 950 collapsed server-side into canonical me.entryId 900.
        await pubVM.load(day: dayPT, page: 1, entryId: 950)
        let verifiedAlias = pubVM.verifiedMe555(for: aliasBoard, expectedEntryId: 950, allowWithoutExplicitId: false)
        XCTAssertEqual(verifiedAlias?.entryId, 900, "Fresh canonical alias must be accepted for current request 950")
        let curveModelStrict = try XCTUnwrap(
            DailyGameScoreCurveModel704A.build(
                scoreCurve: curveStrict,
                playerScore: 200,
                possibleTopScore: 200,
                excludedOwnScore: verifiedAlias?.points
            )
        )
        XCTAssertEqual(curveModelStrict.beatPercent, 100, "Strict top after excluding canonical alias own score must be 100% (not 96%)")

        // Without exclusion (control), denominator includes self -> 96%.
        let curveModelUnexcluded = try XCTUnwrap(
            DailyGameScoreCurveModel704A.build(
                scoreCurve: curveStrict,
                playerScore: 200,
                possibleTopScore: 200,
                excludedOwnScore: nil
            )
        )
        XCTAssertEqual(curveModelUnexcluded.beatPercent, 96)

        // Genuine tied top score: excluding 1 own score leaves tied peer in denominator.
        countsStrict["200"] = 2
        countsStrict["140"] = 28
        let curveTied = DailyGamePublicBoardScoreCurve12619(
            source: "players",
            sampleCount: 30,
            playerCount: 30,
            playerThreshold: 30,
            randomGamesCount: 10_000,
            randomCounts: [:],
            playerCounts: countsStrict
        )
        let curveModelTied = try XCTUnwrap(
            DailyGameScoreCurveModel704A.build(
                scoreCurve: curveTied,
                playerScore: 200,
                possibleTopScore: 200,
                excludedOwnScore: verifiedAlias?.points
            )
        )
        XCTAssertLessThan(curveModelTied.beatPercent, 100, "Genuine tied peer at 200 must keep denominator < 100%")

        // Absent ID on restored game must never accept alias or server me.
        XCTAssertNil(pubVM.verifiedMe555(for: aliasBoard, expectedEntryId: nil, allowWithoutExplicitId: false))

        // Stale response control: failed refresh for 902 leaves lastLoadedRequestEntryId555 == 950.
        failRefresh = true
        await pubVM.load(day: dayPT, page: 1, entryId: 902)
        XCTAssertNil(pubVM.verifiedMe555(for: aliasBoard, expectedEntryId: 902, allowWithoutExplicitId: false), "Stale me from 950 must not satisfy expected ID 902")
        XCTAssertNotNil(pubVM.refreshError)

        // Direct ID match succeeds cleanly on card rendering (single self, no duplicate).
        failRefresh = false
        let directBoard = DailyGamePublicBoardResponse12619(
            day: dayPT, editionCode: "555M", totalCount: 30, page: 1, totalPages: 1,
            entries: [aliasMe, peerLow], me: aliasMe, scoreCurve: curveStrict
        )
        nextBoard = directBoard
        await pubVM.load(day: dayPT, page: 1, entryId: 950)
        let card = DailyGamePublicBoardCard12619(
            vm: pubVM,
            currentPlayerEntryId: 950,
            onPageChange: { _ in },
            onRetry: {},
            reportController: DailyGameBoardReportController15010(
                store: DailyGameBoardReportedStore15010(defaults: makeDefaults("Call555AliasR")),
                blockedStore: DailyGameBoardBlockedNamesStore15642(defaults: makeDefaults("Call555AliasB"))
            ),
            isToday: true,
            allowServerMeWithoutExplicitId: false
        )
        let strings = renderStrings(card.padding(16), height: 700)
        let flat = strings.joined(separator: " | ")
        XCTAssertTrue(flat.contains("You finished 1st of 30"), "Fresh alias must display place banner: \(flat)")
        XCTAssertEqual(strings.filter { $0 == "More row actions" }.count, 1, "Only rival Devon (910) should be reportable — canonical alias 900 is self: \(strings)")
    }

    // MARK: - 9. STANDALONE_MANUAL_JOIN after account switch (Checker 7932508763 / Coordinator 7932583456)

    func testManualSameGroupRejoinAfterAccountSwitchNeverPromotesPriorLocalId555() async throws {
        final class EntryIdRecorder: @unchecked Sendable {
            private let lock = NSLock()
            private var values: [Int?] = []
            func append(_ v: Int?) { lock.lock(); values.append(v); lock.unlock() }
            func last() -> Int? { lock.lock(); defer { lock.unlock() }; return values.last ?? nil }
            func count() -> Int { lock.lock(); defer { lock.unlock() }; return values.count }
        }
        final class PostCounter: @unchecked Sendable {
            private let lock = NSLock()
            private var value = 0
            func inc() { lock.lock(); value += 1; lock.unlock() }
            func get() -> Int { lock.lock(); defer { lock.unlock() }; return value }
        }

        let edition = try makeEdition(day: dayPT)
        let ownPicks = DailyGameScoring12619.submissionAnswers(pack: edition.pack, answers: sampleAnswers)
        let diffPicks = [ownPicks[0] == 0 ? 1 : 0, ownPicks[1], ownPicks[2]]
        let priorEntry = makeEntry(id: 901, nickname: "Mina", answers: diffPicks, points: 130, seconds: 31)
        let peerEntry = makeEntry(id: 902, nickname: "Devon", answers: ownPicks, points: 180, seconds: 22)
        let pubRows = [
            makePublicEntry(id: 901, rank: 1, nickname: "Mina", points: 130, seconds: 31),
            makePublicEntry(id: 902, rank: 2, nickname: "Devon", points: 180, seconds: 22),
            makePublicEntry(id: 903, rank: 3, nickname: "Amber", points: 110, seconds: 40),
        ]

        for (label, orderedEntries) in [("prior_first", [priorEntry, peerEntry]), ("peer_first", [peerEntry, priorEntry])] {
            let groupBoard = DailyGameGroupBoardResponse12619(
                day: dayPT, editionCode: "555M", groupCode: groupCode, entries: orderedEntries
            )
            let pubBoard = DailyGamePublicBoardResponse12619(
                day: dayPT, editionCode: "555M", totalCount: 3, page: 1, totalPages: 1,
                entries: pubRows, me: pubRows[0]
            )
            let posts = PostCounter()
            let pubEntryIds = EntryIdRecorder()
            let groupVM = DailyGameGroupBoardViewModel12619(
                loader: { _, _ in groupBoard },
                submitter: { _, _ in
                    posts.inc()
                    return groupBoard
                }
            )
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, entryId in
                pubEntryIds.append(entryId)
                return pubBoard
            })
            await groupVM.load(groupCode: groupCode, day: dayPT)
            await pubVM.load(day: dayPT, page: 1, entryId: nil)

            let vm = try await makeRestoredVM(edition: edition, boardEntryId: nil, groupCode: groupCode)
            let store = DailyGameGroupStore12619(defaults: makeDefaults("Call555Man.\(label)"))
            store.saveBoardName("Sora")
            store.recordSubmitted(groupCode: groupCode, dayPT: dayPT, nickname: nil, entryId: 901, entryKey: "prior-key")

            let view = makeView(vm: vm, groupBoardVM: groupVM, groupStore: store, publicBoardVM: pubVM)
            let joinErr = await view.joinFriendBoard(rawInput: groupCode, pack: edition.pack)
            XCTAssertNil(joinErr, "\(label): cached manual rejoin returns nil")
            XCTAssertEqual(posts.get(), 0, "\(label): cached manual rejoin must make 0 new board submissions")
            XCTAssertNil(pubEntryIds.last(), "\(label): public board request after cached manual rejoin must NOT send prior local entryId 901")

            let strings = renderStrings(view, height: 1800)
            XCTAssertEqual(
                strings.filter { $0 == "More row actions" }.count,
                5,
                "\(label): prior Mina (901) and peer Devon (902) must both remain reportable on group+public plus Amber: \(strings)"
            )
            let graphLegends = strings.filter {
                $0.contains("Mina") && $0.contains("Devon") && !$0.contains("Pure Luck")
                    && ($0.contains("Sora") || $0.contains("You"))
            }
            XCTAssertGreaterThanOrEqual(
                graphLegends.count,
                2,
                "\(label): both Points and Chance graphs must keep both peers (Mina, Devon) distinct from self (Sora/You), omitting Pure Luck (coinOn = people.count <= 2): \(strings)"
            )
        }
    }

    // MARK: - 10. DISTINCT_PLAYER_DUPLICATE_RECEIPT HTTP 200 (Checker 7933194958 / Coordinator 7933817618)

    func testDistinctPlayerDuplicateReceiptHttp200NeverPromotesOtherPlayerOrDropsPeer555() async throws {
        final class EntryIdRecorder: @unchecked Sendable {
            private let lock = NSLock()
            private var values: [Int?] = []
            func append(_ v: Int?) { lock.lock(); values.append(v); lock.unlock() }
            func last() -> Int? { lock.lock(); defer { lock.unlock() }; return values.last ?? nil }
        }

        let edition = try makeEdition(day: dayPT)
        let ownPicks = DailyGameScoring12619.submissionAnswers(pack: edition.pack, answers: sampleAnswers)
        let peerMina = makeEntry(id: 901, nickname: "Mina", answers: ownPicks, points: 180, seconds: 22)
        let peerDevon = makeEntry(id: 902, nickname: "Devon", answers: ownPicks, points: 180, seconds: 22)
        let pubRows = [
            makePublicEntry(id: 901, rank: 1, nickname: "Mina", points: 180, seconds: 22),
            makePublicEntry(id: 902, rank: 2, nickname: "Devon", points: 180, seconds: 22),
            makePublicEntry(id: 903, rank: 3, nickname: "Amber", points: 110, seconds: 40),
        ]

        // (a) HTTP 200 duplicate receipt belonging to a different player (Mina 901, entryKey == nil), submitted as Sora.
        for (label, orderedEntries) in [("prior_first", [peerMina, peerDevon]), ("peer_first", [peerDevon, peerMina])] {
            let duplicateBoard = DailyGameGroupBoardResponse12619(
                day: dayPT, editionCode: "555D", groupCode: groupCode,
                entries: orderedEntries, entryId: 901, entryKey: nil
            )
            XCTAssertFalse(
                DailyGameGroupBoardViewModel12619.isOwnedSubmissionReceipt555(board: duplicateBoard, submittedNickname: "Sora"),
                "\(label): HTTP 200 receipt whose entryId 901 belongs to Mina (no entryKey) must NOT be treated as Sora's"
            )
            let pubBoard = DailyGamePublicBoardResponse12619(
                day: dayPT, editionCode: "555D", totalCount: 3, page: 1, totalPages: 1,
                entries: pubRows, me: pubRows[0]
            )
            let pubEntryIds = EntryIdRecorder()
            let groupVM = DailyGameGroupBoardViewModel12619(
                loader: { _, _ in duplicateBoard },
                submitter: { _, _ in duplicateBoard }
            )
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, entryId in
                pubEntryIds.append(entryId)
                return pubBoard
            })
            await pubVM.load(day: dayPT, page: 1, entryId: nil)

            let vm = try await makeRestoredVM(edition: edition, boardEntryId: nil, groupCode: groupCode)
            let store = DailyGameGroupStore12619(defaults: makeDefaults("Call555Dup.\(label)"))
            store.saveBoardName("Sora")

            let view = makeView(vm: vm, groupBoardVM: groupVM, groupStore: store, publicBoardVM: pubVM)
            let joinErr = await view.joinFriendBoard(rawInput: groupCode, pack: edition.pack)
            XCTAssertNil(joinErr, "\(label): HTTP 200 duplicate still loads group board cleanly")
            XCTAssertFalse(groupVM.lastSubmitVerifiedOwnReceipt555, "\(label): duplicate receipt must not mark verified own receipt")
            XCTAssertNil(store.submittedEntryId(groupCode: groupCode, dayPT: dayPT), "\(label): must NOT persist Mina's entryId 901 as Sora's")
            XCTAssertNil(pubEntryIds.last(), "\(label): public board request must NOT send Mina's entryId 901")

            let strings = renderStrings(view, height: 1800)
            XCTAssertEqual(
                strings.filter { $0 == "More row actions" }.count,
                5,
                "\(label): Mina (901) and Devon (902) must remain reportable on both boards plus Amber: \(strings)"
            )
            let graphLegends = strings.filter {
                $0.contains("Mina") && $0.contains("Devon") && !$0.contains("Pure Luck")
                    && ($0.contains("Sora") || $0.contains("You"))
            }
            XCTAssertGreaterThanOrEqual(
                graphLegends.count,
                2,
                "\(label): both Points and Chance graphs must keep Mina and Devon distinct from self: \(strings)"
            )

            // Auto-sender path must also refuse to record/promote Mina's entryId 901.
            let senderStore = DailyGameGroupStore12619(defaults: makeDefaults("Call555DupS.\(label)"))
            senderStore.saveBoardName("Sora")
            let sender = DailyGameBoardAutoSenderCall211(
                store: senderStore,
                tracker: DailyGameReturnPing12619(
                    defaults: makeDefaults("Call555DupT.\(label)"),
                    endpointURLProvider: { nil },
                    deliveryAllowed: { false }
                ),
                submitter: { _, _ in duplicateBoard },
                codeGenerator: { self.groupCode },
                playerNumberGenerator: { 5551 }
            )
            let outcome = await sender.sendFinishedGame(
                dayPT: dayPT, answers: ownPicks, stepTimes: [10, 12, 14],
                preferredNickname: "Sora", incomingGroupCode: groupCode
            )
            if case .sent(_, _, let returnedId) = outcome {
                XCTAssertNil(returnedId, "\(label): auto-sender must return entryId=nil for another player's duplicate receipt")
            } else {
                XCTFail("\(label): expected .sent with entryId=nil, got \(outcome)")
            }
            XCTAssertNil(senderStore.submittedEntryId(groupCode: groupCode, dayPT: dayPT))
        }

        // (b) Controls: TRUE_REPLAY_REUSED (same nickname, entryKey == nil) and FRESH_201 (non-empty entryKey).
        let selfReplayRow = makeEntry(id: 915, nickname: "Sora", answers: ownPicks, points: 180, seconds: 22)
        let trueReplayBoard = DailyGameGroupBoardResponse12619(
            day: dayPT, editionCode: "555D", groupCode: groupCode,
            entries: [peerMina, selfReplayRow], entryId: 915, entryKey: nil
        )
        let replayStore = DailyGameGroupStore12619(defaults: makeDefaults("Call555Rep"))
        let replayVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in trueReplayBoard }, submitter: { _, _ in trueReplayBoard })
        let replayRes = await replayVM.addScoreToBoard(
            dayPT: dayPT, answers: ownPicks, stepTimes: [10, 12, 14],
            groupCode: groupCode, boardName: "Sora", store: replayStore
        )
        XCTAssertTrue(replayRes.posted)
        XCTAssertTrue(replayVM.lastSubmitVerifiedOwnReceipt555, "Genuine replay matching Sora's own nickname must remain accepted")
        XCTAssertEqual(replayStore.submittedEntryId(groupCode: groupCode, dayPT: dayPT), 915)

        let fresh201Board = DailyGameGroupBoardResponse12619(
            day: dayPT, editionCode: "555D", groupCode: groupCode,
            entries: [peerMina, selfReplayRow], entryId: 915, entryKey: "fresh-key-555"
        )
        XCTAssertTrue(
            DailyGameGroupBoardViewModel12619.isOwnedSubmissionReceipt555(board: fresh201Board, submittedNickname: "Sora"),
            "Fresh 201 receipt with entryKey must always be treated as owned"
        )
    }

    func testOwnershipCheckRejectsContradictoryEntryKeyAndPreservesEntryIdLessOwnRow555() async {
        let dayPT = "2026-12-21"
        let groupCode = "grp555own"
        let priorRow = DailyGameGroupBoardEntry12619(
            entryId: 101, nickname: "PriorPlayer", answers: [0, 1, 64], stepTimes: [10, 12, 14],
            points: 180, totalTimeSeconds: 36
        )
        let ownRow = DailyGameGroupBoardEntry12619(
            entryId: 401, nickname: "Sora", answers: [0, 1, 64], stepTimes: [10, 12, 14],
            points: 180, totalTimeSeconds: 36
        )

        // 1. Contradictory entryKey (PROBE_V6_555): entryKey present, entryId 101 belongs to PriorPlayer, submitted as Player 4401.
        let contradictoryBoard = DailyGameGroupBoardResponse12619(
            day: dayPT, editionCode: "555C", groupCode: groupCode,
            entries: [priorRow], entryId: 101, entryKey: "k-prior"
        )
        XCTAssertFalse(
            DailyGameGroupBoardViewModel12619.isOwnedSubmissionReceipt555(
                board: contradictoryBoard, submittedNickname: "Player 4401"
            ),
            "Contradictory entryKey must NOT let Player 4401 claim PriorPlayer's entryId 101"
        )
        let contraStore = DailyGameGroupStore12619(defaults: makeDefaults("Call555Contra"))
        let contraSender = DailyGameBoardAutoSenderCall211(
            store: contraStore,
            tracker: DailyGameReturnPing12619(
                defaults: makeDefaults("Call555ContraT"),
                endpointURLProvider: { nil },
                deliveryAllowed: { false }
            ),
            submitter: { _, _ in contradictoryBoard },
            codeGenerator: { groupCode },
            playerNumberGenerator: { 4401 }
        )
        let contraOutcome = await contraSender.sendFinishedGame(
            dayPT: dayPT, answers: [0, 1, 64], stepTimes: [10, 12, 14],
            incomingGroupCode: groupCode
        )
        if case .sent(_, _, let returnedId) = contraOutcome {
            XCTAssertNil(returnedId, "Auto-sender must return entryId=nil for contradictory entryKey")
        } else {
            XCTFail("Expected .sent with entryId=nil, got \(contraOutcome)")
        }
        XCTAssertNil(contraStore.submittedEntryId(groupCode: groupCode, dayPT: dayPT))

        // 2. Own row with entryId == nil and entryKey == nil (normal repeat/legacy response): preserved and deduplicated to 1 POST.
        let entryIdLessOwnBoard = DailyGameGroupBoardResponse12619(
            day: dayPT, editionCode: "555L", groupCode: groupCode,
            entries: [ownRow], entryId: nil, entryKey: nil
        )
        XCTAssertTrue(
            DailyGameGroupBoardViewModel12619.isOwnedSubmissionReceipt555(
                board: entryIdLessOwnBoard, submittedNickname: "Sora"
            ),
            "Own row in entries must be preserved when board.entryId and entryKey are both nil"
        )
        final class Counter: @unchecked Sendable {
            private let lock = NSLock()
            private var value = 0
            func inc() { lock.lock(); value += 1; lock.unlock() }
            func get() -> Int { lock.lock(); defer { lock.unlock() }; return value }
        }
        let posts = Counter()
        let ownStore = DailyGameGroupStore12619(defaults: makeDefaults("Call555OwnLegacy"))
        let ownSender = DailyGameBoardAutoSenderCall211(
            store: ownStore,
            tracker: DailyGameReturnPing12619(
                defaults: makeDefaults("Call555OwnLegacyT"),
                endpointURLProvider: { nil },
                deliveryAllowed: { false }
            ),
            submitter: { _, _ in
                posts.inc()
                return entryIdLessOwnBoard
            },
            codeGenerator: { groupCode },
            playerNumberGenerator: { 5552 }
        )
        let first = await ownSender.sendFinishedGame(
            dayPT: dayPT, answers: [0, 1, 64], stepTimes: [10, 12, 14],
            preferredNickname: "Sora", incomingGroupCode: groupCode
        )
        XCTAssertEqual(first, .sent(groupCode: groupCode, nickname: "Sora", entryId: 401))
        XCTAssertEqual(ownStore.submittedEntryId(groupCode: groupCode, dayPT: dayPT), 401)
        XCTAssertEqual(ownStore.boardName, "Sora")
        let second = await ownSender.sendFinishedGame(
            dayPT: dayPT, answers: [0, 1, 64], stepTimes: [10, 12, 14],
            preferredNickname: "Sora", incomingGroupCode: groupCode
        )
        XCTAssertEqual(second, .alreadySent(groupCode: groupCode, nickname: "Sora"))
        XCTAssertEqual(posts.get(), 1, "Legitimate repeat visit must NOT submit twice")

        // 3. Foreign-only entries with entryId == nil and entryKey == nil: rejected.
        let foreignOnlyBoard = DailyGameGroupBoardResponse12619(
            day: dayPT, editionCode: "555F", groupCode: groupCode,
            entries: [priorRow], entryId: nil, entryKey: nil
        )
        XCTAssertFalse(
            DailyGameGroupBoardViewModel12619.isOwnedSubmissionReceipt555(
                board: foreignOnlyBoard, submittedNickname: "Sora"
            ),
            "Foreign-only entries with nil entryId/entryKey must be rejected"
        )
    }

    // MARK: - 11. Checker 7977069460 / Coordinator 7977098020 regressions

    func testRejectedPeerReceiptNeverSavesConfirmedSelfSnapshotOnJoinOrAdd555() async throws {
        let edition = try makeEdition(day: dayPT)
        let ownPicks = DailyGameScoring12619.submissionAnswers(pack: edition.pack, answers: sampleAnswers)
        let peerMina = makeEntry(id: 901, nickname: "Mina", answers: ownPicks, points: 180, seconds: 22)
        let driftedMina = makeEntry(id: 901, nickname: "Mina", answers: ownPicks, points: 140, seconds: 22)

        for packVersion in [Optional("pv-match"), Optional<String>.none] {
            let duplicateBoard = DailyGameGroupBoardResponse12619(
                day: dayPT, editionCode: "555D", groupCode: groupCode,
                entries: [peerMina], entryId: 901, entryKey: nil, packVersion: packVersion
            )
            let driftedBoard = DailyGameGroupBoardResponse12619(
                day: dayPT, editionCode: "555D", groupCode: groupCode,
                entries: [driftedMina], entryId: 901, entryKey: nil, packVersion: packVersion
            )
            let tag = packVersion ?? "nil"

            // Join path (`autoAddFinishedScoreDetailed`)
            let joinStore = DailyGameGroupStore12619(defaults: makeDefaults("Call555SnapJoin.\(tag)"))
            let joinVM = DailyGameGroupBoardViewModel12619(
                loader: { _, _ in driftedBoard },
                submitter: { _, _ in duplicateBoard },
                snapshotStore: joinStore
            )
            let joinRes = await joinVM.autoAddFinishedScoreDetailed(
                dayPT: dayPT, answers: ownPicks, stepTimes: [10, 12, 14],
                incomingGroupCode: groupCode, store: joinStore, packVersion: "pv-match"
            )
            XCTAssertTrue(joinRes.posted)
            XCTAssertFalse(joinVM.lastSubmitVerifiedOwnReceipt555, "Join \(tag): peer receipt must not verify ownership")
            XCTAssertNil(joinStore.submittedEntryId(groupCode: groupCode, dayPT: dayPT), "Join \(tag): must not persist peer entryId")
            XCTAssertNil(joinStore.confirmedSelfSnapshot(groupCode: groupCode, dayPT: dayPT), "Join \(tag): must not save peer as confirmed self snapshot")
            await joinVM.load(groupCode: groupCode, day: dayPT)
            XCTAssertNil(joinVM.refreshError, "Join \(tag): subsequent refresh must not fail from poisoned peer snapshot")

            // Add path (`addScoreToBoardDetailed`)
            let addStore = DailyGameGroupStore12619(defaults: makeDefaults("Call555SnapAdd.\(tag)"))
            let addVM = DailyGameGroupBoardViewModel12619(
                loader: { _, _ in driftedBoard },
                submitter: { _, _ in duplicateBoard },
                snapshotStore: addStore
            )
            let addRes = await addVM.addScoreToBoardDetailed(
                dayPT: dayPT, answers: ownPicks, stepTimes: [10, 12, 14],
                groupCode: groupCode, boardName: "Sora", store: addStore, packVersion: "pv-match"
            )
            XCTAssertTrue(addRes.posted)
            XCTAssertFalse(addVM.lastSubmitVerifiedOwnReceipt555, "Add \(tag): peer receipt must not verify ownership")
            XCTAssertNil(addStore.submittedEntryId(groupCode: groupCode, dayPT: dayPT), "Add \(tag): must not persist peer entryId")
            XCTAssertNil(addStore.confirmedSelfSnapshot(groupCode: groupCode, dayPT: dayPT), "Add \(tag): must not save peer as confirmed self snapshot")
            await addVM.load(groupCode: groupCode, day: dayPT)
            XCTAssertNil(addVM.refreshError, "Add \(tag): subsequent refresh must not fail from poisoned peer snapshot")
        }

        // Control: owned submission STILL saves confirmed self snapshot and catches genuine drift on refresh.
        let ownRow = makeEntry(id: 915, nickname: "Sora", answers: ownPicks, points: 180, seconds: 22)
        let ownDrifted = makeEntry(id: 915, nickname: "Sora", answers: ownPicks, points: 150, seconds: 22)
        let ownedBoard = DailyGameGroupBoardResponse12619(
            day: dayPT, editionCode: "555D", groupCode: groupCode,
            entries: [ownRow], entryId: 915, entryKey: "k-915", packVersion: "pv-match"
        )
        let ownedDriftedBoard = DailyGameGroupBoardResponse12619(
            day: dayPT, editionCode: "555D", groupCode: groupCode,
            entries: [ownDrifted], entryId: 915, entryKey: nil, packVersion: "pv-match"
        )
        let ownStore = DailyGameGroupStore12619(defaults: makeDefaults("Call555SnapCtrl"))
        let ownVM = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in ownedDriftedBoard },
            submitter: { _, _ in ownedBoard },
            snapshotStore: ownStore
        )
        let ownRes = await ownVM.addScoreToBoardDetailed(
            dayPT: dayPT, answers: ownPicks, stepTimes: [10, 12, 14],
            groupCode: groupCode, boardName: "Sora", store: ownStore, packVersion: "pv-match"
        )
        XCTAssertTrue(ownRes.posted)
        XCTAssertTrue(ownVM.lastSubmitVerifiedOwnReceipt555)
        XCTAssertEqual(ownStore.confirmedSelfSnapshot(groupCode: groupCode, dayPT: dayPT)?.entryId, 915)
        await ownVM.load(groupCode: groupCode, day: dayPT)
        XCTAssertEqual(ownVM.refreshError, DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
    }

    func testPriorPlayerSnapshotNeverBlocksRestoredAccountPublicBoard555() async {
        let store = DailyGameGroupStore12619(defaults: makeDefaults("Call555PubSwitch"))
        store.saveConfirmedSelfSnapshot(
            DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                groupCode: groupCode,
                day: dayPT,
                packVersion: "pv-1",
                entryId: 101,
                nickname: "Alex",
                points: 180,
                stepPoints: [60, 60, 60]
            )
        )

        let cases: [(label: String, points: Int, steps: [Int])] = [
            ("different_total", 140, [40, 50, 50]),
            ("same_total_different_steps", 180, [50, 70, 60]),
        ]
        for testCase in cases {
            let playerB = makePublicEntry(id: 202, rank: 2, nickname: "Sora", points: testCase.points, seconds: 30)
            let bWithSteps = DailyGamePublicBoardEntry12619(
                entryId: playerB.entryId,
                rank: playerB.rank,
                nickname: playerB.nickname,
                points: testCase.points,
                stepPoints: testCase.steps,
                totalTimeSeconds: 30
            )
            let board = DailyGamePublicBoardResponse12619(
                day: dayPT, editionCode: "555P", totalCount: 2, page: 1, totalPages: 1,
                entries: [bWithSteps], me: bWithSteps
            )
            let pubVM = DailyGamePublicBoardViewModel12619(
                loader: { _, _, _, _ in board },
                snapshotStore: store
            )
            await pubVM.load(day: dayPT, page: 1, entryId: 202, groupCode: groupCode, isRestoredAccount: true)
            XCTAssertFalse(pubVM.lastLoadDetectedConflict545, "\(testCase.label): Player A snapshot must not block restored Player B")
            if case .loaded(let loaded) = pubVM.state {
                XCTAssertEqual(loaded.me?.entryId, 202)
            } else {
                XCTFail("\(testCase.label): expected .loaded for restored Player B, got \(pubVM.state)")
            }
        }

        // Control 1: genuine same-player drift for restored Player B (matching entryId 202) STILL conflicts.
        store.saveConfirmedSelfSnapshot(
            DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                groupCode: groupCode,
                day: dayPT,
                packVersion: "pv-1",
                entryId: 202,
                nickname: "Sora",
                points: 120,
                stepPoints: [40, 40, 40]
            )
        )
        let driftedB = DailyGamePublicBoardEntry12619(
            entryId: 202, rank: 2, nickname: "Sora", points: 140, stepPoints: [40, 50, 50], totalTimeSeconds: 30
        )
        let driftedBBoard = DailyGamePublicBoardResponse12619(
            day: dayPT, editionCode: "555P", totalCount: 2, page: 1, totalPages: 1,
            entries: [driftedB], me: driftedB
        )
        let driftVM = DailyGamePublicBoardViewModel12619(
            loader: { _, _, _, _ in driftedBBoard },
            snapshotStore: store
        )
        await driftVM.load(day: dayPT, page: 1, entryId: 202, groupCode: groupCode, isRestoredAccount: true)
        XCTAssertTrue(driftVM.lastLoadDetectedConflict545, "Genuine same-player drift for restored Player B must still fail")

        // Control 2: anonymous/non-restored comparison preserves existing strict behavior.
        let anonBoard = DailyGamePublicBoardResponse12619(
            day: dayPT, editionCode: "555P", totalCount: 2, page: 1, totalPages: 1,
            entries: [DailyGamePublicBoardEntry12619(
                entryId: 303, rank: 2, nickname: "Devon", points: 90, stepPoints: [30, 30, 30], totalTimeSeconds: 30
            )],
            me: DailyGamePublicBoardEntry12619(
                entryId: 303, rank: 2, nickname: "Devon", points: 90, stepPoints: [30, 30, 30], totalTimeSeconds: 30
            )
        )
        XCTAssertTrue(
            DailyGamePublicBoardViewModel12619.isConflictingPublicBoard545(
                incoming: anonBoard,
                snapshots: store.confirmedSelfSnapshots(dayPT: dayPT),
                entryId: 303,
                groupCode: groupCode,
                isRestoredAccount: false
            ),
            "Non-restored strict conflict check must remain unchanged"
        )
    }

    func testGraphNameAndWinnerUseVerifiedIdentityAfterAccountSwitch555() async throws {
        let edition = try makeEdition(day: dayPT)
        let ownPicks = DailyGameScoring12619.submissionAnswers(pack: edition.pack, answers: sampleAnswers)
        let priorAlex = makeEntry(id: 101, nickname: "Alex", answers: ownPicks, points: 190, seconds: 18)
        let restoredSora = makeEntry(id: 202, nickname: "Sora", answers: ownPicks, points: 150, seconds: 25)
        let peerDevon = makeEntry(id: 303, nickname: "Devon", answers: ownPicks, points: 120, seconds: 30)

        // 1. Restored Player B with boardEntryId=202 while previous Player A's name ("Alex") is saved in groupStore.
        let store1 = DailyGameGroupStore12619(defaults: makeDefaults("Call555GraphName"))
        store1.saveBoardName("Alex")
        store1.recordSubmitted(groupCode: groupCode, dayPT: dayPT, nickname: "Alex", entryId: 101, entryKey: "k-alex")
        let vm1 = try await makeRestoredVM(edition: edition, boardEntryId: 202, groupCode: groupCode, accountUserID: "user-sora")
        let board1 = DailyGameGroupBoardResponse12619(
            day: dayPT, editionCode: "555G", groupCode: groupCode,
            entries: [priorAlex, restoredSora]
        )
        let gvm1 = DailyGameGroupBoardViewModel12619(loader: { _, _ in board1 }, snapshotStore: store1)
        let pubVM1 = DailyGamePublicBoardViewModel12619(snapshotStore: store1)
        let viewBeforeLoad = makeView(vm: vm1, groupBoardVM: gvm1, groupStore: store1, publicBoardVM: pubVM1)
        XCTAssertEqual(
            viewBeforeLoad.resolvedResultGraphPlayerName555(forPackId: edition.pack.id),
            "You",
            "Before group board loads, restored account must never inherit prior saved name Alex"
        )
        await gvm1.load(groupCode: groupCode, day: dayPT)
        let viewAfterLoad = makeView(vm: vm1, groupBoardVM: gvm1, groupStore: store1, publicBoardVM: pubVM1)
        let graphPlayerName = viewAfterLoad.resolvedResultGraphPlayerName555(forPackId: edition.pack.id)
        XCTAssertEqual(graphPlayerName, "Sora")
        let graphModel = DailyGameResultGraphsModelCall213.build(
            pack: edition.pack,
            playerAnswers: sampleAnswers,
            playerName: graphPlayerName,
            coinSliders: edition.pack.coinSliders,
            groupEntries: board1.entries,
            selfGroupEntryId: 202,
            groupBoardStatus: .loaded
        )
        let seriesNames = graphModel.series.map(\.name)
        XCTAssertTrue(seriesNames.contains("Sora"), "Graph must show Sora as self: \(seriesNames)")
        XCTAssertTrue(seriesNames.contains("Alex"), "Graph must keep prior player Alex as peer: \(seriesNames)")

        // 2. Restored Player B with boardEntryId=nil when Alex leads a 2-player board in BOTH row orders.
        for (label, entries) in [("alex_first", [priorAlex, peerDevon]), ("peer_first", [peerDevon, priorAlex])] {
            let store2 = DailyGameGroupStore12619(defaults: makeDefaults("Call555Win.\(label)"))
            store2.saveBoardName("Alex")
            store2.recordSubmitted(groupCode: groupCode, dayPT: dayPT, nickname: "Alex", entryId: 101, entryKey: "k-alex")
            let vm2 = try await makeRestoredVM(edition: edition, boardEntryId: nil, groupCode: groupCode, accountUserID: "user-sora-noid")
            let board2 = DailyGameGroupBoardResponse12619(
                day: dayPT, editionCode: "555W", groupCode: groupCode, entries: entries
            )
            let gvm2 = DailyGameGroupBoardViewModel12619(loader: { _, _ in board2 }, snapshotStore: store2)
            let pubVM2 = DailyGamePublicBoardViewModel12619(snapshotStore: store2)
            await gvm2.load(groupCode: groupCode, day: dayPT)
            let view2 = makeView(vm: vm2, groupBoardVM: gvm2, groupStore: store2, publicBoardVM: pubVM2)
            XCTAssertFalse(
                view2.isCurrentBoardWinner,
                "\(label): restored account without entryId must NOT claim prior player Alex's win"
            )
        }

        // 3. Control: restored Player B with verified boardEntryId=202 leading the 2-player board IS winner.
        let leadingSora = makeEntry(id: 202, nickname: "Sora", answers: ownPicks, points: 210, seconds: 20)
        let board3 = DailyGameGroupBoardResponse12619(
            day: dayPT, editionCode: "555W", groupCode: groupCode, entries: [leadingSora, priorAlex]
        )
        let gvm3 = DailyGameGroupBoardViewModel12619(loader: { _, _ in board3 }, snapshotStore: store1)
        await gvm3.load(groupCode: groupCode, day: dayPT)
        let view3 = makeView(vm: vm1, groupBoardVM: gvm3, groupStore: store1, publicBoardVM: pubVM1)
        XCTAssertTrue(view3.isCurrentBoardWinner, "Restored account with verified leading entryId must still be winner")
    }
}

private nonisolated final class Call555AccountOrigin: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var handler: ((URLRequest) -> (Int, Data))?
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let (status, body) = Self.handler?(request) ?? (404, Data())
        let response = HTTPURLResponse(
            url: request.url!,
            statusCode: status,
            httpVersion: nil,
            headerFields: ["Content-Type": "application/json"]
        )!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: body)
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
