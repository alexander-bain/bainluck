import SwiftUI
#if os(iOS)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

/// Guards Ruling `858: A`: iPhone Daily board name and group-board flow match the website:
/// - Inline `"You are on this group's board as <Player XXXX>"` with blank `"Your name"` input + `PATCH` `"Save"`.
/// - Ask once & remember (`markSendNameAskAnswered` + `saveBoardName`), website wording & first-word prefill default.
/// - Friend `?group=` link when already finished today keeps the friend's board first with `"Add my game to this board"`
///   and posts nothing without the player's say-so (no silent cross-group submission, no leaked account `playerName`).
@MainActor
final class DailyGameBoardParity858ATests: XCTestCase {
    #if os(iOS)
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
    #endif

    private func makeDefaults(_ suffix: String = UUID().uuidString) -> (UserDefaults, String) {
        let suiteName = "DailyGameBoardParity858A.\(suffix)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return (defaults, suiteName)
    }

    private func makeEdition(
        day: String = "2026-12-18",
        todayDay: String = "2026-12-18",
        isToday: Bool = true
    ) throws -> DailyGameEdition12619 {
        let json = """
        {
          "day": "\(day)",
          "today_day": "\(todayDay)",
          "is_today": \(isToday ? "true" : "false"),
          "edition_code": "8P",
          "frozen_at": "\(day)T08:00:00Z",
          "pack": {
            "id": "\(day)",
            "code": "8P",
            "asOf": "4:00 AM PT",
            "perRound": 1,
            "steps": [
              {"name": "Easy", "how": "Tap"},
              {"name": "Medium", "how": "Pick"},
              {"name": "Hard", "how": "Slide"}
            ],
            "coinTaps": [0, 0, null],
            "coinSliders": [null, null, 50],
            "topics": ["Sports"],
            "cards": [
              {"id":"p1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"⚽","prompt":"Side prompt 1","short":"S1","context":"Context 1","answer":25,"roast":"[NAME] went bold."},
              {"id":"p2","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛳","prompt":"Four prompt 2","short":"F2","context":"Context 2","answer":40,"percentOptions":[10,25,40,60]},
              {"id":"p3","kind":"chance","flavor":"chance","ours":false,"topic":"Sports","emoji":"🏒","prompt":"Slider prompt 3","short":"C3","context":"Context 3","answer":70}
            ]
          }
        }
        """
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(json.utf8))
    }

    func testCopyAndStoreDefaultsMatchWebsiteRules858A() throws {
        let (defaults, suite) = makeDefaults("Defaults")
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = DailyGameGroupStore12619(defaults: defaults)

        XCTAssertEqual(
            store.prefilledChangeName(signedInGivenName: "Alex Bain"),
            "Alex",
            "Website firstNameSuggestion prefills only the first token of signed-in displayName"
        )
        XCTAssertEqual(store.prefilledChangeName(signedInGivenName: "You"), "")
        XCTAssertEqual(
            DailyGameCopy12619.sendNameBody(dayPT: "2026-12-18"),
            "Your friend sees this on the invite. Your name and score show on today's board."
        )
        XCTAssertEqual(
            DailyGameCopy12619.sendNameBody(dayPT: "2026-12-16", isToday: false),
            "Your friend sees this on the invite. Your name and score show on that day's board."
        )
        XCTAssertEqual(
            DailyGameCopy12619.sendNameBody(dayPT: "2026-12-10", isToday: false),
            "Your friend sees this on the invite and the group board."
        )
        XCTAssertEqual(DailyGameCopy12619.sendNameSavingCTA, "Saving…")
        XCTAssertEqual(DailyGameCopy12619.boardAddMyScoreCTA, "Add my game to this board")
    }

    #if os(iOS)
    func testSignedInPlayerDefaultsToFirstNameWithoutBlankStandIn() async throws {
        let edition = try makeEdition()
        let (defaults, suite) = makeDefaults("SignedInFirstName")
        defer { defaults.removePersistentDomain(forName: suite) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
        let store = DailyGameGroupStore12619(defaults: defaults)
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(dayPT: edition.day, answers: [0, 2, 70], timedOutIndices: [])
        )

        var submittedNicknames: [String] = []
        let submitter: DailyGameBoardAutoSenderCall211.Submitter = { code, submission in
            submittedNicknames.append(submission.nickname)
            return DailyGameGroupBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                groupCode: code,
                entries: [
                    DailyGameGroupBoardEntry12619(
                        entryId: 95,
                        nickname: submission.nickname,
                        points: 185,
                        stepPoints: [50, 65, 70],
                        stepLabels: ["50", "65", "70"],
                        totalTimeSeconds: 32
                    )
                ],
                entryId: 95,
                entryKey: "k-95"
            )
        }
        let groupVM = DailyGameGroupBoardViewModel12619(
            loader: { code, _ in
                DailyGameGroupBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    groupCode: code,
                    entries: [
                        DailyGameGroupBoardEntry12619(
                            entryId: 95,
                            nickname: submittedNicknames.last ?? "Jordan",
                            points: 185,
                            stepPoints: [50, 65, 70],
                            stepLabels: ["50", "65", "70"],
                            totalTimeSeconds: 32
                        )
                    ],
                    entryId: 95,
                    entryKey: "k-95"
                )
            },
            submitter: submitter
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
            DailyGamePublicBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                totalCount: 2,
                page: 1,
                pageSize: 20,
                totalPages: 1,
                entries: [
                    DailyGamePublicBoardEntry12619(entryId: 95, rank: 1, nickname: submittedNicknames.last ?? "Jordan", points: 185, stepPoints: [50, 65, 70], stepLabels: ["50", "65", "70"]),
                    DailyGamePublicBoardEntry12619(entryId: 96, rank: 2, nickname: "Sam", points: 150, stepPoints: [40, 50, 60], stepLabels: ["40", "50", "60"]),
                ],
                me: DailyGamePublicBoardEntry12619(entryId: 95, rank: 1, nickname: submittedNicknames.last ?? "Jordan", points: 185),
                pureLuck: DailyGamePublicBoardPureLuck12619(rank: 3, points: 110, stepPoints: [30, 40, 40], stepLabels: ["30", "40", "40"])
            )
        })
        let autoSender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: submitter,
            playerNumberGenerator: { 4821 }
        )
        let gameVM = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        await gameVM.load()

        let mounted = mountView(
            NavigationStack {
                DailyGameView12619(
                    vm: gameVM,
                    isSignedIn: true,
                    playerName: "Jordan Example",
                    groupCode: nil,
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM,
                    boardAutoSender: autoSender
                )
            }
        )
        defer { mounted.tearDown() }

        let posted = await pumpUntil(host: mounted.host) { submittedNicknames.count == 1 }
        XCTAssertTrue(posted, "Signed-in finish must auto-post once")
        XCTAssertEqual(submittedNicknames.first, "Jordan", "Must use clean first name, never surname or Player XXXX")
        XCTAssertNil(store.boardName, "Inferred signed-in first name must NOT persist as an explicit device choice")

        // Sign out and play the next day on the same device: guest must get Player 4821, NOT Jordan.
        let day2 = try makeEdition(day: "2026-12-19", todayDay: "2026-12-19", isToday: true)
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(dayPT: day2.day, answers: [0, 2, 70], timedOutIndices: [])
        )
        let gameVM2 = DailyGameViewModel12619(loader: { day2 }, tracker: tracker, runClockLoop: false)
        await gameVM2.load()
        let guestMounted = mountView(
            NavigationStack {
                DailyGameView12619(
                    vm: gameVM2,
                    isSignedIn: false,
                    playerName: nil,
                    groupCode: nil,
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM,
                    boardAutoSender: autoSender
                )
            }
        )
        defer { guestMounted.tearDown() }
        let guestPosted = await pumpUntil(host: guestMounted.host) { submittedNicknames.count == 2 }
        XCTAssertTrue(guestPosted)
        XCTAssertEqual(submittedNicknames.last, "Player 4821", "Guest after sign-out must not reuse signed-in user's inferred name")
    }

    func testUnmatchedPlayerGetsWorkingSeeBoardButtonForOneScoreAndFullGroupOverlap() async throws {
        let edition = try makeEdition()

        // Case A: 1 other score on today's board, viewer unmatched, pure solo (groupCode: nil) ->
        // "Everyone today" starts expanded in Section 3 with "See all 1 today · Hide board" (not "first to play"),
        // collapses on tap to "See board", and re-expands on second tap.
        do {
            let (defaults, suite) = makeDefaults("UnmatchedOneScore")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let store = DailyGameGroupStore12619(defaults: defaults)
            tracker.saveLocalCompletion(
                DailyGameReturnPing12619.CompletionSnapshot(dayPT: edition.day, answers: [0, 2, 70], timedOutIndices: [])
            )
            let groupVM = DailyGameGroupBoardViewModel12619(
                loader: { code, _ in
                    DailyGameGroupBoardResponse12619(day: edition.day, editionCode: edition.editionCode, groupCode: code, entries: [])
                }
            )
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                DailyGamePublicBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    totalCount: 1,
                    page: 1,
                    pageSize: 20,
                    totalPages: 1,
                    entries: [
                        DailyGamePublicBoardEntry12619(entryId: 201, rank: 1, nickname: "Sam", points: 150, stepPoints: [40, 50, 60], stepLabels: ["40", "50", "60"]),
                    ],
                    me: nil,
                    pureLuck: DailyGamePublicBoardPureLuck12619(rank: 2, points: 110, stepPoints: [30, 40, 40], stepLabels: ["30", "40", "40"])
                )
            })
            let gameVM = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
            await gameVM.load()
            let mounted = mountView(
                NavigationStack {
                    DailyGameView12619(
                        vm: gameVM,
                        isSignedIn: false,
                        playerName: nil,
                        groupCode: nil,
                        groupBoardVM: groupVM,
                        groupStore: store,
                        publicBoardVM: pubVM
                    )
                }
            )
            defer { mounted.tearDown() }
            let foundExpanded = await pumpUntil(host: mounted.host) {
                let s = DailyGameAXTreeCall227.collectScrollAwareStrings(in: mounted.host).joined(separator: " | ")
                return s.contains("See all 1 today") && s.contains("Hide board") && s.contains("Everyone today")
            }
            XCTAssertTrue(foundExpanded, "Solo unmatched 1-score board must auto-expand Everyone today with Hide board")
            let hideBtn = try XCTUnwrap(findButton(id: "dailyGame12619.everyoneTodayLink", label: "See all 1 today · Hide board", in: mounted.host))
            XCTAssertTrue(hideBtn.accessibilityActivate())
            let collapsed = await pumpUntil(host: mounted.host) {
                let s = DailyGameAXTreeCall227.collectScrollAwareStrings(in: mounted.host).joined(separator: " | ")
                return s.contains("See all 1 today") && s.contains("See board") && !s.contains("Everyone today")
            }
            XCTAssertTrue(collapsed, "Tapping Hide board must collapse Everyone today panel")
            let showBtn = try XCTUnwrap(findButton(id: "dailyGame12619.everyoneTodayLink", label: "See all 1 today · See board", in: mounted.host))
            XCTAssertTrue(showBtn.accessibilityActivate())
            let reopened = await pumpUntil(host: mounted.host) {
                let s = DailyGameAXTreeCall227.collectScrollAwareStrings(in: mounted.host).joined(separator: " | ")
                return s.contains("Everyone today") && s.contains("Hide board")
            }
            XCTAssertTrue(reopened, "Tapping See board must reopen Everyone today panel")
        }

        // Case B: 2 scores both in group, viewer unmatched -> must NOT collapse to full overlap; button must render Everyone today.
        do {
            let (defaults, suite) = makeDefaults("UnmatchedTwoScores")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let store = DailyGameGroupStore12619(defaults: defaults)
            tracker.saveLocalCompletion(
                DailyGameReturnPing12619.CompletionSnapshot(dayPT: edition.day, answers: [0, 2, 70], timedOutIndices: [])
            )
            let groupVM = DailyGameGroupBoardViewModel12619(
                loader: { code, _ in
                    DailyGameGroupBoardResponse12619(
                        day: edition.day,
                        editionCode: edition.editionCode,
                        groupCode: code,
                        entries: [
                            DailyGameGroupBoardEntry12619(entryId: 301, nickname: "Mara", points: 170, stepPoints: [50, 60, 60], stepLabels: ["50", "60", "60"], totalTimeSeconds: 30),
                            DailyGameGroupBoardEntry12619(entryId: 302, nickname: "Devon", points: 160, stepPoints: [40, 60, 60], stepLabels: ["40", "60", "60"], totalTimeSeconds: 35),
                        ]
                    )
                }
            )
            await groupVM.load(groupCode: "crew999900", day: edition.day)
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                DailyGamePublicBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    totalCount: 2,
                    page: 1,
                    pageSize: 20,
                    totalPages: 1,
                    entries: [
                        DailyGamePublicBoardEntry12619(entryId: 301, rank: 1, nickname: "Mara", points: 170, stepPoints: [50, 60, 60], stepLabels: ["50", "60", "60"]),
                        DailyGamePublicBoardEntry12619(entryId: 302, rank: 2, nickname: "Devon", points: 160, stepPoints: [40, 60, 60], stepLabels: ["40", "60", "60"]),
                    ],
                    me: nil,
                    pureLuck: DailyGamePublicBoardPureLuck12619(rank: 3, points: 110, stepPoints: [30, 40, 40], stepLabels: ["30", "40", "40"])
                )
            })
            let gameVM = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
            await gameVM.load()
            let mounted = mountView(
                NavigationStack {
                    DailyGameView12619(
                        vm: gameVM,
                        isSignedIn: false,
                        playerName: nil,
                        groupCode: "crew999900",
                        groupBoardVM: groupVM,
                        groupStore: store,
                        publicBoardVM: pubVM
                    )
                }
            )
            defer { mounted.tearDown() }
            let foundBtn = await pumpUntil(host: mounted.host) {
                let s = DailyGameAXTreeCall227.collectScrollAwareStrings(in: mounted.host).joined(separator: " | ")
                return s.contains("See all 2 today") && s.contains("See board")
            }
            XCTAssertTrue(foundBtn, "Unmatched 2-score group overlap must show See all 2 today · See board")
            let btn = try XCTUnwrap(findButton(id: "dailyGame12619.everyoneTodayLink", label: "See all 2 today · See board", in: mounted.host))
            XCTAssertTrue(btn.accessibilityActivate())
            let opened = await pumpUntil(host: mounted.host) {
                let s = DailyGameAXTreeCall227.collectScrollAwareStrings(in: mounted.host).joined(separator: " | ")
                return s.contains("Everyone today") && s.contains("Hide board")
            }
            XCTAssertTrue(opened, "Tapping See board on unmatched overlap must render Everyone today panel")
        }
    }
    #endif

    #if os(iOS)
    func testInlineUnnamedBoardRenamePatchesEntryUpdatesBoardAndAsksOnce858A() async throws {
        let edition = try makeEdition()
        let (defaults, suite) = makeDefaults("InlineRename")
        defer { defaults.removePersistentDomain(forName: suite) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
        let store = DailyGameGroupStore12619(defaults: defaults)
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(dayPT: edition.day, answers: [0, 2, 70], timedOutIndices: [])
        )

        var currentBoardNick = "Player 4821"
        var patchCalls: [(groupCode: String, entryId: Int, entryKey: String, nickname: String)] = []

        let submitter: DailyGameBoardAutoSenderCall211.Submitter = { code, submission in
            currentBoardNick = submission.nickname
            return DailyGameGroupBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                groupCode: code,
                entries: [
                    DailyGameGroupBoardEntry12619(
                        entryId: 91,
                        nickname: currentBoardNick,
                        points: 185,
                        stepPoints: [50, 65, 70],
                        stepLabels: ["50", "65", "70"],
                        totalTimeSeconds: 32
                    )
                ],
                entryId: 91,
                entryKey: "k-91"
            )
        }

        let groupVM = DailyGameGroupBoardViewModel12619(
            loader: { code, _ in
                DailyGameGroupBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    groupCode: code,
                    entries: [
                        DailyGameGroupBoardEntry12619(
                            entryId: 91,
                            nickname: currentBoardNick,
                            points: 185,
                            stepPoints: [50, 65, 70],
                            stepLabels: ["50", "65", "70"],
                            totalTimeSeconds: 32
                        )
                    ],
                    entryId: 91,
                    entryKey: "k-91"
                )
            },
            submitter: submitter,
            renamer: { code, entryId, entryKey, nickname in
                patchCalls.append((code, entryId, entryKey, nickname))
                currentBoardNick = nickname
                return DailyGameGroupBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    groupCode: code,
                    entries: [
                        DailyGameGroupBoardEntry12619(
                            entryId: entryId,
                            nickname: nickname,
                            points: 185,
                            stepPoints: [50, 65, 70],
                            stepLabels: ["50", "65", "70"],
                            totalTimeSeconds: 32
                        )
                    ],
                    entryId: entryId,
                    entryKey: entryKey
                )
            }
        )

        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
            DailyGamePublicBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                steps: [
                    DailyGamePublicBoardStep12619(name: "Easy"),
                    DailyGamePublicBoardStep12619(name: "Medium"),
                    DailyGamePublicBoardStep12619(name: "Hard"),
                ],
                totalCount: 3,
                page: 1,
                pageSize: 20,
                totalPages: 1,
                entries: [
                    DailyGamePublicBoardEntry12619(entryId: 91, rank: 1, nickname: currentBoardNick, points: 185, stepPoints: [50, 65, 70], stepLabels: ["50", "65", "70"]),
                    DailyGamePublicBoardEntry12619(entryId: 92, rank: 2, nickname: "Sam", points: 150, stepPoints: [40, 50, 60], stepLabels: ["40", "50", "60"]),
                ],
                me: DailyGamePublicBoardEntry12619(entryId: 91, rank: 1, nickname: currentBoardNick, points: 185),
                pureLuck: DailyGamePublicBoardPureLuck12619(rank: 3, points: 110, stepPoints: [30, 40, 40], stepLabels: ["30", "40", "40"])
            )
        })

        let autoSender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: submitter,
            playerNumberGenerator: { 4821 }
        )

        let gameVM = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        await gameVM.load()

        let mounted = mountView(
            NavigationStack {
                DailyGameView12619(
                    vm: gameVM,
                    isSignedIn: false,
                    playerName: nil,
                    groupCode: nil,
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM,
                    boardAutoSender: autoSender
                )
            }
        )
        defer { mounted.tearDown() }

        let inlineCardAppeared = await pumpUntil(host: mounted.host) {
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: mounted.host).joined(separator: " | ")
            return strings.contains("You are on this group's board as Player 4821")
        }
        XCTAssertTrue(inlineCardAppeared, "Must show website inline rename heading after solo finish")

        let beforeStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: mounted.host).joined(separator: " | ")
        XCTAssertTrue(beforeStrings.contains("Your name and score show on today's board. Up to 12 characters."), beforeStrings)
        XCTAssertFalse(beforeStrings.contains("On today's board as"), "Must not show old non-PATCHing bar: \(beforeStrings)")
        XCTAssertFalse(beforeStrings.contains("Change name"), "Must not show old Change name button: \(beforeStrings)")
        XCTAssertFalse(beforeStrings.contains("Alex"), "Signed-in account name must not prefill/leak into unnamed board UI: \(beforeStrings)")

        captureSnapshotIfRequested(host: mounted.host, window: mounted.window, fileName: "858a-unnamed-rename-390.png")

        let input = try XCTUnwrap(findTextField(id: "dailyGame15642.unnamedRename.input", in: mounted.host.view))
        XCTAssertEqual(input.text ?? "", "", "Website inline rename field starts empty, never prefilled with account name")
        await typeIntoTextField(input, text: "Devon", host: mounted.host)

        var saveEl: NSObject?
        let saveReady = await pumpUntil(host: mounted.host) {
            saveEl = self.findButton(
                id: "dailyGame15642.unnamedRename.save",
                label: DailyGameCopy12619.boardRenameSaveCTA,
                in: mounted.host
            )
            guard let el = saveEl else { return false }
            return !el.accessibilityTraits.contains(.notEnabled)
        }
        XCTAssertTrue(saveReady, "Save button must become enabled after entering Devon")
        XCTAssertTrue(try XCTUnwrap(saveEl).accessibilityActivate())

        let patched = await pumpUntil(host: mounted.host) { patchCalls.count == 1 && store.boardName == "Devon" }
        XCTAssertTrue(patched, "Tapping Save must call PATCH once and remember Devon")
        XCTAssertEqual(patchCalls.first?.entryId, 91)
        XCTAssertEqual(patchCalls.first?.entryKey, "k-91")
        XCTAssertEqual(patchCalls.first?.nickname, "Devon")
        XCTAssertTrue(store.hasAnsweredSendNameAsk, "Inline rename must mark ask-once complete")

        let dismissedInline = await pumpUntil(host: mounted.host) {
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: mounted.host).joined(separator: " | ")
            return !strings.contains("You are on this group's board as")
                && strings.contains("Devon")
        }
        XCTAssertTrue(dismissedInline, "Named board must hide rename card and display Devon on Your group")

        captureSnapshotIfRequested(host: mounted.host, window: mounted.window, fileName: "858a-named-board-390.png")

        // Sending challenge afterwards must open share sheet directly without asking again.
        var sendEl: NSObject?
        let foundSend = await pumpUntil(host: mounted.host) {
            sendEl = self.findButton(
                id: "dailyGame12619.challenge.send",
                label: DailyGameCopy12619.challengeShareCTA,
                in: mounted.host
            )
            return sendEl != nil
        }
        XCTAssertTrue(foundSend)
        XCTAssertTrue(try XCTUnwrap(sendEl).accessibilityActivate())
        let sharedDirectly = await pumpUntil(host: mounted.host) { mounted.host.presentedViewController != nil }
        XCTAssertTrue(sharedDirectly, "Remembered name must open share directly without re-asking")
        XCTAssertNil(DailyGameAXTreeCall227.element(identifiedBy: "dailyGame15642.sendName.heading", in: mounted.host))
    }

    func testOpeningFriendGroupAfterFinishingSetsTapGateWithoutAutoPosting858A() async throws {
        let edition = try makeEdition()
        let (defaults, suite) = makeDefaults("PendingJoin")
        defer { defaults.removePersistentDomain(forName: suite) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
        let store = DailyGameGroupStore12619(defaults: defaults)
        store.saveKeptGroupCode("own12345ab")
        store.recordSubmitted(groupCode: "own12345ab", dayPT: edition.day, nickname: "Player 4821", entryId: 11, entryKey: "k-11")
        store.saveSenderNickname("Maya", forGroupCode: "crew998877")
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(dayPT: edition.day, answers: [0, 2, 70], timedOutIndices: [])
        )

        var friendBoardEntries: [DailyGameGroupBoardEntry12619] = [
            DailyGameGroupBoardEntry12619(entryId: 20, nickname: "Maya", points: 170, stepPoints: [50, 60, 60], stepLabels: ["50", "60", "60"], totalTimeSeconds: 30),
        ]
        var postedGroups: [(groupCode: String, nickname: String)] = []

        let submitter: DailyGameBoardAutoSenderCall211.Submitter = { code, submission in
            postedGroups.append((code, submission.nickname))
            friendBoardEntries.append(
                DailyGameGroupBoardEntry12619(entryId: 21, nickname: submission.nickname, points: 185, stepPoints: [50, 65, 70], stepLabels: ["50", "65", "70"], totalTimeSeconds: 29)
            )
            return DailyGameGroupBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                groupCode: code,
                entries: friendBoardEntries,
                entryId: 21,
                entryKey: "k-21"
            )
        }

        let groupVM = DailyGameGroupBoardViewModel12619(
            loader: { code, _ in
                DailyGameGroupBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    groupCode: code,
                    entries: friendBoardEntries
                )
            },
            submitter: submitter
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
            DailyGamePublicBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                totalCount: 1,
                page: 1,
                pageSize: 20,
                totalPages: 1,
                entries: []
            )
        })
        let autoSender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: submitter,
            playerNumberGenerator: { 4821 }
        )

        // App-open catch-up must ALSO post nothing when any group already submitted today.
        store.saveKeptGroupCode("crew998877")
        let catchUp = await DailyGameAppOpenCatchUpCall211.runIfNeeded(
            dayPT: edition.day,
            store: store,
            tracker: tracker,
            sender: autoSender,
            packLoader: { _ in edition }
        )
        if case .alreadySent = catchUp {} else {
            XCTFail("Catch-up must not silently submit to friend group after another board already submitted today: \(catchUp)")
        }
        store.saveKeptGroupCode("own12345ab")
        XCTAssertTrue(postedGroups.isEmpty)

        let gameVM = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        await gameVM.load()

        let mounted = mountView(
            NavigationStack {
                DailyGameView12619(
                    vm: gameVM,
                    isSignedIn: true,
                    playerName: "Alex Bain",
                    groupCode: "crew998877",
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM,
                    boardAutoSender: autoSender
                )
            }
        )
        defer { mounted.tearDown() }

        let showedTapGate = await pumpUntil(host: mounted.host) {
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: mounted.host).joined(separator: " | ")
            return strings.contains("Add my game to this board")
        }
        XCTAssertTrue(showedTapGate, "Opening friend link after finishing must show 'Add my game to this board' tap gate")
        XCTAssertEqual(postedGroups.count, 0, "Friend's board must NEVER receive an entry without player's say-so")

        let stringsBeforeTap = DailyGameAXTreeCall227.collectScrollAwareStrings(in: mounted.host).joined(separator: " | ")
        XCTAssertTrue(stringsBeforeTap.contains("You already finished this day's cards."), stringsBeforeTap)
        XCTAssertTrue(stringsBeforeTap.contains("Add your game to this group's board so everyone here sees your score."), stringsBeforeTap)
        XCTAssertTrue(stringsBeforeTap.contains("Maya"), stringsBeforeTap)
        XCTAssertFalse(stringsBeforeTap.contains("Alex"), "Account playerName must never go onto friend board or UI without say-so")

        captureSnapshotIfRequested(host: mounted.host, window: mounted.window, fileName: "858a-pending-join-390.png")

        var addBtn: NSObject?
        let foundAdd = await pumpUntil(host: mounted.host) {
            addBtn = self.findButton(
                id: "dailyGame12619.groupBoard.addScore",
                label: DailyGameCopy12619.boardAddMyScoreCTA,
                in: mounted.host
            )
            return addBtn != nil
        }
        XCTAssertTrue(foundAdd)
        XCTAssertTrue(try XCTUnwrap(addBtn).accessibilityActivate())

        let postedAfterTap = await pumpUntil(host: mounted.host) { postedGroups.count == 1 }
        XCTAssertTrue(postedAfterTap, "Tapping 'Add my game to this board' posts once with explicit say-so")
        XCTAssertEqual(postedGroups.first?.groupCode, "crew998877")
        XCTAssertNotEqual(postedGroups.first?.nickname, "Alex")
    }

    func testSignedInPlayerNameDoesNotLeakIntoRoastWithoutSaySoAndPublicRowShowsNamePlusYouPill858A() async throws {
        let edition = try makeEdition()
        let (defaults, suite) = makeDefaults("RoastAndPublic")
        defer { defaults.removePersistentDomain(forName: suite) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
        let store = DailyGameGroupStore12619(defaults: defaults)
        let gameVM = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        await gameVM.load()
        gameVM.seedForTesting(
            edition,
            startAtIndex: 0,
            answers: [25],
            phase: .revealedCard(
                DailyGameViewModel12619.CardReveal(
                    cardIndex: 0,
                    guess: 25,
                    points: 100,
                    timedOut: false,
                    coinTapIndex: 0
                )
            )
        )

        let revealMounted = mountView(
            NavigationStack {
                DailyGameView12619(
                    vm: gameVM,
                    isSignedIn: true,
                    playerName: "Alex Bain",
                    groupStore: store
                )
            }
        )
        defer { revealMounted.tearDown() }

        let settledReveal = await pumpUntil(host: revealMounted.host) {
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: revealMounted.host).joined(separator: " | ")
            return strings.contains("Easy") || strings.contains("You went bold.")
        }
        XCTAssertTrue(settledReveal)
        let revealJoined = DailyGameAXTreeCall227.collectScrollAwareStrings(in: revealMounted.host).joined(separator: " | ")
        XCTAssertFalse(revealJoined.contains("Alex"), "Live reveal/roast must never use signed-in account name before say-so: \(revealJoined)")

        // Named self row on Public Board ("Everyone today") renders chosen nickname + "You" pill.
        let pubBoard = DailyGamePublicBoardResponse12619(
            day: edition.day,
            editionCode: edition.editionCode,
            steps: [
                DailyGamePublicBoardStep12619(name: "Easy"),
                DailyGamePublicBoardStep12619(name: "Medium"),
                DailyGamePublicBoardStep12619(name: "Hard"),
            ],
            totalCount: 2,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [
                DailyGamePublicBoardEntry12619(entryId: 91, rank: 1, nickname: "Devon", points: 185, stepPoints: [50, 65, 70], stepLabels: ["50", "65", "70"]),
                DailyGamePublicBoardEntry12619(entryId: 92, rank: 2, nickname: "Sam", points: 150, stepPoints: [40, 50, 60], stepLabels: ["40", "50", "60"]),
            ],
            me: DailyGamePublicBoardEntry12619(entryId: 91, rank: 1, nickname: "Devon", points: 185)
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard })
        await pubVM.load(day: edition.day, page: 1, entryId: 91)
        let pubMounted = mountView(
            DailyGamePublicBoardCard12619(
                vm: pubVM,
                currentPlayerEntryId: 91,
                onPageChange: { _ in },
                onRetry: {},
                reportController: DailyGameBoardReportController15010(
                    store: DailyGameBoardReportedStore15010(defaults: defaults),
                    blockedStore: DailyGameBoardBlockedNamesStore15642(defaults: defaults)
                ),
                isToday: true,
                groupEntryIds: []
            )
            .padding(16)
            .background(DS.surface),
            height: 600
        )
        defer { pubMounted.tearDown() }
        let pubStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: pubMounted.host).joined(separator: " | ")
        XCTAssertTrue(pubStrings.contains("Devon"), "Public board named self row must show chosen name: \(pubStrings)")
        XCTAssertTrue(pubStrings.contains("You"), "Public board named self row must carry You badge: \(pubStrings)")
    }

    func testPastDayContextAndFirstToPlayWordingMatchWebsite858A() async throws {
        let edition = try makeEdition(day: "2026-12-16", todayDay: "2026-12-18", isToday: false)
        let (defaults, suite) = makeDefaults("PastDay")
        defer { defaults.removePersistentDomain(forName: suite) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
        let store = DailyGameGroupStore12619(defaults: defaults)
        store.saveKeptGroupCode("past1234ab")
        store.recordSubmitted(groupCode: "past1234ab", dayPT: edition.day, nickname: "Player 4821", entryId: 55, entryKey: "k-55")
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(dayPT: edition.day, answers: [0, 2, 70], timedOutIndices: [])
        )

        let groupVM = DailyGameGroupBoardViewModel12619(loader: { code, _ in
            DailyGameGroupBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                groupCode: code,
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 55, nickname: "Player 4821", points: 185, stepPoints: [50, 65, 70], stepLabels: ["50", "65", "70"], totalTimeSeconds: 29)
                ],
                entryId: 55,
                entryKey: "k-55"
            )
        })
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
            DailyGamePublicBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                totalCount: 1,
                page: 1,
                pageSize: 20,
                totalPages: 1,
                entries: [
                    DailyGamePublicBoardEntry12619(entryId: 55, rank: 1, nickname: "Player 4821", points: 185)
                ],
                me: DailyGamePublicBoardEntry12619(entryId: 55, rank: 1, nickname: "Player 4821", points: 185)
            )
        })
        let gameVM = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        await gameVM.load()

        let mounted = mountView(
            NavigationStack {
                DailyGameView12619(
                    vm: gameVM,
                    isSignedIn: false,
                    playerName: nil,
                    groupCode: "past1234ab",
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM
                )
            }
        )
        defer { mounted.tearDown() }

        let loaded = await pumpUntil(host: mounted.host) {
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: mounted.host).joined(separator: " | ")
            return strings.contains("You were the first on Dec 16.")
        }
        XCTAssertTrue(loaded, "Past day sole player must say 'You were the first on Dec 16.'")
        let joined = DailyGameAXTreeCall227.collectScrollAwareStrings(in: mounted.host).joined(separator: " | ")
        XCTAssertTrue(joined.contains("Your score is on Dec 16's board."), joined)
        XCTAssertTrue(joined.contains("Your name and score show on that day's board. Up to 12 characters."), joined)
        XCTAssertFalse(joined.contains("Your score is on today's board."), joined)
    }

    func testCallerGivenNameAndPrefillRejectLongEmailsAndTwoWordReservedNames() async throws {
        let edition = try makeEdition()
        let (defaults, suite) = makeDefaults("CallerEmailValidation")
        defer { defaults.removePersistentDomain(forName: suite) }

        let store = DailyGameGroupStore12619(defaults: defaults)
        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
        var postedNicknames: [String] = []
        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: { code, sub in
                postedNicknames.append(sub.nickname)
                return DailyGameGroupBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    groupCode: code,
                    entries: [
                        DailyGameGroupBoardEntry12619(entryId: 1, nickname: sub.nickname, points: 100, stepPoints: [30, 30, 40], stepLabels: ["30", "30", "40"], totalTimeSeconds: 20)
                    ],
                    entryId: 1,
                    entryKey: "k-1"
                )
            },
            playerNumberGenerator: { 4821 }
        )

        // Direct caller behavior matching DailyGameView12619 & FirstRunChecklistRootView364A.
        for badDisplayName in ["abcdefghijkl@example.com", "Pure Luck", "abcdefghijkl!#"] {
            XCTAssertNil(DailyGameChallengeLink639A.givenName(from: badDisplayName), badDisplayName)
            XCTAssertEqual(store.prefilledChangeName(signedInGivenName: badDisplayName), "", badDisplayName)
        }
        XCTAssertEqual(DailyGameChallengeLink639A.givenName(from: "Jordan Lee"), "Jordan")
        XCTAssertEqual(DailyGameChallengeLink639A.givenName(from: "VeryLongGivenName Example"), "VeryLongGive")

        let longEmailPrefill = store.prefilledChangeName(
            signedInGivenName: DailyGameChallengeLink639A.givenName(from: "abcdefghijkl@example.com")
        )
        _ = await sender.sendFinishedGame(
            dayPT: edition.day,
            answers: [0, 2, 70],
            stepTimes: [5, 5, 5],
            preferredNickname: longEmailPrefill.isEmpty ? nil : longEmailPrefill,
            persistPreferredNickname: false,
            incomingGroupCode: "email12345ab"
        )
        XCTAssertEqual(postedNicknames.last, "Player 4821")

        let reservedPrefill = store.prefilledChangeName(
            signedInGivenName: DailyGameChallengeLink639A.givenName(from: "Pure Luck")
        )
        _ = await sender.sendFinishedGame(
            dayPT: edition.day,
            answers: [0, 2, 70],
            stepTimes: [5, 5, 5],
            preferredNickname: reservedPrefill.isEmpty ? nil : reservedPrefill,
            persistPreferredNickname: false,
            incomingGroupCode: "rsv12345abcd"
        )
        XCTAssertEqual(postedNicknames.last, "Player 4821")

        let validPrefill = store.prefilledChangeName(
            signedInGivenName: DailyGameChallengeLink639A.givenName(from: "Jordan Lee")
        )
        _ = await sender.sendFinishedGame(
            dayPT: edition.day,
            answers: [0, 2, 70],
            stepTimes: [5, 5, 5],
            preferredNickname: validPrefill.isEmpty ? nil : validPrefill,
            persistPreferredNickname: false,
            incomingGroupCode: "valid12345ab"
        )
        XCTAssertEqual(postedNicknames.last, "Jordan")
        XCTAssertNil(store.boardName, "Inferred signed-in name must not persist to device boardName")
    }

    func testAppOpenCatchUpUsesCleanFirstNameWhenOfflineFinishMatchesSignedInAccountAndPreservesFallbacks() async throws {
        let edition = try makeEdition()

        func makeHarness(_ label: String, owner: String?) -> (UserDefaults, String, DailyGameGroupStore12619, DailyGameReturnPing12619, DailyGameBoardAutoSenderCall211, () -> [String]) {
            let (defaults, suite) = makeDefaults(label)
            let store = DailyGameGroupStore12619(defaults: defaults)
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            tracker.saveLocalCompletion(
                DailyGameReturnPing12619.CompletionSnapshot(
                    dayPT: edition.day,
                    answers: [0, 2, 70],
                    timedOutIndices: [],
                    stepTimes: [5, 5, 5],
                    accountUserID: owner
                )
            )
            var posted: [String] = []
            let sender = DailyGameBoardAutoSenderCall211(
                store: store,
                tracker: tracker,
                submitter: { code, sub in
                    posted.append(sub.nickname)
                    return DailyGameGroupBoardResponse12619(
                        day: edition.day,
                        editionCode: edition.editionCode,
                        groupCode: code,
                        entries: [
                            DailyGameGroupBoardEntry12619(entryId: 1, nickname: sub.nickname, points: 100, stepPoints: [30, 30, 40], stepLabels: ["30", "30", "40"], totalTimeSeconds: 15)
                        ],
                        entryId: 1,
                        entryKey: "k-1"
                    )
                },
                playerNumberGenerator: { 4821 }
            )
            return (defaults, suite, store, tracker, sender, { posted })
        }

        // 1. Auth pending on cold launch holds off; once restored with matching account, posts clean first name without persisting.
        do {
            let (defaults, suite, store, tracker, sender, posted) = makeHarness("CatchUpMatch", owner: "acct-42")
            defer { defaults.removePersistentDomain(forName: suite) }

            let pending = await DailyGameAppOpenCatchUpCall211.runIfNeeded(
                dayPT: edition.day,
                store: store,
                tracker: tracker,
                sender: sender,
                isSignedIn: false,
                accountUserID: nil,
                signedInDisplayName: nil,
                isAuthPending: true,
                packLoader: { _ in edition }
            )
            XCTAssertEqual(pending, .staleIgnored)
            XCTAssertTrue(posted().isEmpty)

            let outcome = await DailyGameAppOpenCatchUpCall211.runIfNeeded(
                dayPT: edition.day,
                store: store,
                tracker: tracker,
                sender: sender,
                isSignedIn: true,
                accountUserID: "acct-42",
                signedInDisplayName: "Jordan Lee",
                isAuthPending: false,
                packLoader: { _ in edition }
            )
            if case .sent(_, let nickname, _) = outcome {
                XCTAssertEqual(nickname, "Jordan")
            } else {
                XCTFail("Expected .sent with Jordan, got \(outcome)")
            }
            XCTAssertEqual(posted(), ["Jordan"])
            XCTAssertNil(store.boardName)
        }

        // 2. Mismatched account falls back to Player NNNN.
        do {
            let (defaults, suite, store, tracker, sender, posted) = makeHarness("CatchUpMismatch", owner: "acct-42")
            defer { defaults.removePersistentDomain(forName: suite) }

            _ = await DailyGameAppOpenCatchUpCall211.runIfNeeded(
                dayPT: edition.day,
                store: store,
                tracker: tracker,
                sender: sender,
                isSignedIn: true,
                accountUserID: "acct-99",
                signedInDisplayName: "Devon Park",
                isAuthPending: false,
                packLoader: { _ in edition }
            )
            XCTAssertEqual(posted(), ["Player 4821"])
        }

        // 3. Guest reopen falls back to Player NNNN.
        do {
            let (defaults, suite, store, tracker, sender, posted) = makeHarness("CatchUpGuest", owner: "acct-42")
            defer { defaults.removePersistentDomain(forName: suite) }

            _ = await DailyGameAppOpenCatchUpCall211.runIfNeeded(
                dayPT: edition.day,
                store: store,
                tracker: tracker,
                sender: sender,
                isSignedIn: false,
                accountUserID: nil,
                signedInDisplayName: nil,
                isAuthPending: false,
                packLoader: { _ in edition }
            )
            XCTAssertEqual(posted(), ["Player 4821"])
        }

        // 4. Matching account with email display name falls back to Player NNNN.
        do {
            let (defaults, suite, store, tracker, sender, posted) = makeHarness("CatchUpEmail", owner: "acct-42")
            defer { defaults.removePersistentDomain(forName: suite) }

            _ = await DailyGameAppOpenCatchUpCall211.runIfNeeded(
                dayPT: edition.day,
                store: store,
                tracker: tracker,
                sender: sender,
                isSignedIn: true,
                accountUserID: "acct-42",
                signedInDisplayName: "abcdefghijkl@example.com",
                isAuthPending: false,
                packLoader: { _ in edition }
            )
            XCTAssertEqual(posted(), ["Player 4821"])
        }
    }

    // MARK: - Helpers

    private func mountView<V: View>(_ view: V, height: CGFloat = 2400) -> (host: UIViewController, window: UIWindow, tearDown: () -> Void) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        let host = hostForMeasurement(
            view
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact)
                .frame(width: 390, height: height, alignment: .top),
            at: .large
        )
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.frame = bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        return (host, window, {
            window.isHidden = true
            window.rootViewController = nil
        })
    }

    private func pumpUntil(host: UIViewController, timeout: TimeInterval = 5, _ condition: () -> Bool) async -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            if condition() { return true }
            await Task.yield()
            try? await Task.sleep(for: .milliseconds(40))
        }
        return condition()
    }

    private func findButton(id targetId: String, label targetLabel: String, in host: UIViewController) -> NSObject? {
        if let byId = DailyGameAXTreeCall227.element(identifiedBy: targetId, in: host)
            ?? findElement(id: targetId, in: host.view) {
            return byId
        }
        return DailyGameAXTreeCall227.element(in: host) { label in
            label == targetLabel
        }
    }

    private func findElement(id target: String, in root: NSObject) -> NSObject? {
        if let ident = (root as? UIAccessibilityIdentification)?.accessibilityIdentifier, ident == target {
            return root
        }
        if let label = root.accessibilityLabel, label == target || label.hasPrefix(target) {
            return root
        }
        var children: [NSObject] = []
        if let elements = root.accessibilityElements as? [NSObject] { children += elements }
        let count = root.accessibilityElementCount()
        if count != NSNotFound, count > 0 {
            children += (0..<count).compactMap { root.accessibilityElement(at: $0) as? NSObject }
        }
        if let view = root as? UIView { children += view.subviews }
        for child in children {
            if let found = findElement(id: target, in: child) { return found }
        }
        return nil
    }

    private func findTextField(id target: String, in root: UIView) -> UITextField? {
        if let tf = root as? UITextField {
            if tf.accessibilityIdentifier == target { return tf }
        }
        for subview in root.subviews {
            if let found = findTextField(id: target, in: subview) { return found }
        }
        return nil
    }

    private func typeIntoTextField(_ tf: UITextField, text: String, host: UIViewController) async {
        tf.becomeFirstResponder()
        RunLoop.main.run(until: Date().addingTimeInterval(0.05))
        tf.text = ""
        tf.sendActions(for: .editingChanged)
        tf.insertText(text)
        if tf.text != text {
            tf.text = text
            tf.sendActions(for: .editingChanged)
        }
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        await Task.yield()
        try? await Task.sleep(for: .milliseconds(60))
    }

    private func captureSnapshotIfRequested(host: UIViewController, window: UIWindow, fileName: String) {
        let env = ProcessInfo.processInfo.environment
        guard let dir = env["TEST_RUNNER_PARITY_858A_RENDER_DIR"] ?? env["PARITY_858A_RENDER_DIR"],
              !dir.isEmpty else {
            return
        }
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        let captureRect = CGRect(x: 0, y: 0, width: 390, height: 1450)
        let format = UIGraphicsImageRendererFormat()
        format.scale = 2
        let image = UIGraphicsImageRenderer(size: captureRect.size, format: format).image { ctx in
            UIColor.white.setFill()
            ctx.fill(captureRect)
            if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                window.layer.render(in: ctx.cgContext)
            }
        }
        let dirURL = URL(fileURLWithPath: dir, isDirectory: true)
        try? FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
        if let data = image.pngData() {
            try? data.write(to: dirURL.appendingPathComponent(fileName))
        }
    }
    #endif
}
