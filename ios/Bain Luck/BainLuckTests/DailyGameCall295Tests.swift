import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
#endif

/// Guard tests and 390pt light-mode proof renders for `#14822` (`Call 295`: Checker rows 9, 1, 7, 10, and 3).
@MainActor
final class DailyGameCall295Tests: XCTestCase {

    private var exportDirURL: URL? {
        if let raw = ProcessInfo.processInfo.environment["EXPORT_CALL295_DIR"], !raw.isEmpty {
            return URL(fileURLWithPath: raw)
        }
        return nil
    }

    private func makeDecoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    private func pacificCalendar() -> Calendar {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "America/Los_Angeles")!
        return cal
    }

    private func makeSetupFeedItems(
        teamAway: String,
        teamHome: String,
        status: String,
        commenceTimeISO: String
    ) throws -> [FeedItem] {
        let json = """
        {
          "items": [
            {
              "type": "event",
              "score": 92,
              "data": {
                "id": 990101,
                "sport": "basketball_nba",
                "home_team": "\(teamHome)",
                "away_team": "\(teamAway)",
                "status": "\(status)",
                "commence_time": "\(commenceTimeISO)",
                "prematch_odds": {"home_probability": 0.56, "away_probability": 0.44},
                "current_odds": {"home_probability": 0.62, "away_probability": 0.38, "home_rendered_percent": 62, "away_rendered_percent": 38}
              }
            }
          ]
        }
        """
        struct FeedWrap: Decodable { let items: [FeedItem] }
        return try makeDecoder().decode(FeedWrap.self, from: Data(json.utf8)).items
    }

    private func makeSyntheticEdition(
        day: String,
        todayDay: String,
        isToday: Bool
    ) throws -> DailyGameEdition12619 {
        let json = """
        {
          "day": "\(day)",
          "today_day": "\(todayDay)",
          "is_today": \(isToday ? "true" : "false"),
          "edition_code": "M1",
          "frozen_at": "\(day)T14:00:00Z",
          "pack": {
            "id": "\(day)",
            "code": "M1",
            "asOf": "Dec 1, 6:00 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Pick higher or lower."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number."}
            ],
            "coinTaps": [0, 1, 0, 1, 0, 2, 1, 0, 3, 1, null, null, null, null, null],
            "topics": ["Sports", "Stars", "Odd stuff"],
            "cards": [
              {"id":"c1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"⚽","extras":["🥅"],"prompt":"Home side wins opening match","short":"Home opener","context":"Fixture line.","answer":24},
              {"id":"c2","kind":"versus","flavor":"versus","ours":true,"topic":"Sports","emoji":"🏀","prompt":"Which is more likely?","short":"A or B","context":"Projections.","options":[{"label":"Team A wins","short":"Team A","emoji":"🏀","percent":31},{"label":"Team B wins","short":"Team B","emoji":"⚾","percent":62}]},
              {"id":"c3","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🛰️","extras":["🚀"],"prompt":"Launch occurs before Friday","short":"Rocket launch","context":"Manifest.","answer":12},
              {"id":"c4","kind":"versus","flavor":"versus","ours":true,"topic":"Stars","emoji":"🎬","prompt":"Which happens first?","short":"Film vs Show","context":"Box office.","options":[{"label":"Film tops $100M","short":"Film","emoji":"🍿","percent":70},{"label":"Show wins award","short":"Show","emoji":"🏆","percent":18}]},
              {"id":"c5","kind":"side","flavor":"side","ours":false,"topic":"Stars","emoji":"🎵","extras":["🎤"],"prompt":"Tour opens in June","short":"Summer tour","context":"Schedule.","answer":74},
              {"id":"c6","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛳","extras":["🏆"],"prompt":"Player wins open","short":"Golf open","context":"Odds.","answer":15,"options":[7,15,28,42]},
              {"id":"c7","kind":"leader","flavor":"leader","ours":false,"topic":"Sports","emoji":"🏈","prompt":"Pick the division favorite","short":"Favorite","context":"Odds.","independent":false,"options":[{"label":"North","short":"North","emoji":"🔴","percent":32},{"label":"South","short":"South","emoji":"🔵","percent":26},{"label":"East","short":"East","emoji":"🟣","percent":18},{"label":"West","short":"West","emoji":"🟠","percent":11}]},
              {"id":"c8","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"❄️","extras":["🌡️"],"prompt":"First frost before month end","short":"First frost","context":"Forecast.","answer":68,"options":[35,51,68,84]},
              {"id":"c9","kind":"leader","flavor":"leader","ours":false,"topic":"Stars","emoji":"📺","prompt":"Highest rated episode","short":"Finale","context":"Ratings.","independent":false,"options":[{"label":"One","short":"One","emoji":"⭐","percent":41},{"label":"Two","short":"Two","emoji":"🌙","percent":24},{"label":"Three","short":"Three","emoji":"🎬","percent":19},{"label":"Four","short":"Four","emoji":"🎭","percent":10}]},
              {"id":"c10","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"🚆","extras":["🗺️"],"prompt":"Ridership exceeds target","short":"Transit","context":"Report.","answer":21,"options":[9,21,36,52]},
              {"id":"c11","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏒","extras":["🥅"],"prompt":"Home club reaches finals","short":"Finals","context":"Standings.","answer":64,"roastHigh":"Bullish.","roastLow":"Conservative."},
              {"id":"c12","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"⚡","extras":["🔋"],"prompt":"Grid share tops 12%","short":"Grid share","context":"Quarterly data.","answer":38,"roastHigh":"Optimistic.","roastLow":"Cautious."},
              {"id":"c13","kind":"chance","flavor":"straight","ours":false,"topic":"Stars","emoji":"🎮","extras":["📀"],"prompt":"Game ships 10M copies","short":"10M copies","context":"Tracking.","answer":73,"roastHigh":"Confident.","roastLow":"Reserved."},
              {"id":"c14","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"⚾","extras":["🏟️"],"prompt":"Club repeats title","short":"Title","context":"Projection.","answer":77,"roastHigh":"Steady.","roastLow":"Longshot take."},
              {"id":"c15","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🌧️","extras":["☔"],"prompt":"Rain measured Friday","short":"Friday rain","context":"Forecast.","answer":81,"roastHigh":"Likely wet.","roastLow":"Dry bet."}
            ]
          }
        }
        """
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(json.utf8))
    }

    // MARK: - Row 1: Setup preview timing (now/Live, today/Today, tonight/Tonight, tomorrow/Tomorrow)

    func testRow1SetupPreviewLabelsMatchGameClockAndStartWithHeading() throws {
        let cal = pacificCalendar()
        let iso = ISO8601DateFormatter()
        // 10:00 AM PT on Dec 4, 2026 (= 18:00 UTC)
        let now = try XCTUnwrap(iso.date(from: "2026-12-04T18:00:00Z"))

        let suite = "Call295.Row1.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }

        // 1. Game already under way (in_progress, started 30m ago)
        let liveItems = try makeSetupFeedItems(
            teamAway: "Northside Foxes",
            teamHome: "Harbor Hawks",
            status: "in_progress",
            commenceTimeISO: "2026-12-04T17:30:00Z"
        )
        let liveContent = FirstRunChecklistExtractor364A.buildContent(from: liveItems, defaults: defaults, now: now, calendar: cal)
        XCTAssertTrue(liveContent.lookupRowPreview?.subtitle.contains("Hawks now 62%") == true, "Got: \(liveContent.lookupRowPreview?.subtitle ?? "nil")")
        XCTAssertTrue(liveContent.followRowPreview?.subtitle.contains("Hawks now 62%") == true)
        XCTAssertTrue(liveContent.alertsRowPreview?.subtitle.contains("Hawks now 62%") == true)
        XCTAssertEqual(liveContent.lookupExamples.first?.badgeText, "Live")
        XCTAssertEqual(liveContent.lookupExamples.first?.title, "Hawks now")

        // 2. Game later today before 5:00 PM PT (1:30 PM PT = 21:30 UTC)
        let todayItems = try makeSetupFeedItems(
            teamAway: "Eastport Owls",
            teamHome: "Valley Bears",
            status: "scheduled",
            commenceTimeISO: "2026-12-04T21:30:00Z"
        )
        let todayContent = FirstRunChecklistExtractor364A.buildContent(from: todayItems, defaults: defaults, now: now, calendar: cal)
        XCTAssertTrue(todayContent.lookupRowPreview?.subtitle.contains("Bears today 62%") == true)
        XCTAssertEqual(todayContent.lookupExamples.first?.badgeText, "Today")
        XCTAssertEqual(todayContent.lookupExamples.first?.title, "Bears today")

        // 3. Game later today from 5:00 PM PT (7:00 PM PT = 2026-12-05T03:00:00Z)
        let tonightItems = try makeSetupFeedItems(
            teamAway: "Summit Wolves",
            teamHome: "Creek Ravens",
            status: "scheduled",
            commenceTimeISO: "2026-12-05T03:00:00Z"
        )
        let tonightContent = FirstRunChecklistExtractor364A.buildContent(from: tonightItems, defaults: defaults, now: now, calendar: cal)
        XCTAssertTrue(tonightContent.lookupRowPreview?.subtitle.contains("Ravens tonight 62%") == true)
        XCTAssertEqual(tonightContent.lookupExamples.first?.badgeText, "Tonight")
        XCTAssertEqual(tonightContent.lookupExamples.first?.title, "Ravens tonight")

        // 4. Game tomorrow (11:00 AM PT on Dec 5 = 2026-12-05T19:00:00Z)
        let tomorrowItems = try makeSetupFeedItems(
            teamAway: "Ridge Stags",
            teamHome: "Bay Seals",
            status: "scheduled",
            commenceTimeISO: "2026-12-05T19:00:00Z"
        )
        let tomorrowContent = FirstRunChecklistExtractor364A.buildContent(from: tomorrowItems, defaults: defaults, now: now, calendar: cal)
        XCTAssertTrue(tomorrowContent.lookupRowPreview?.subtitle.contains("Seals tomorrow 62%") == true)
        XCTAssertTrue(tomorrowContent.followRowPreview?.subtitle.contains("Seals tomorrow 62%") == true)
        XCTAssertTrue(tomorrowContent.alertsRowPreview?.subtitle.contains("Seals tomorrow 62%") == true)
        XCTAssertEqual(tomorrowContent.lookupExamples.first?.badgeText, "Tomorrow")
        XCTAssertEqual(tomorrowContent.lookupExamples.first?.title, "Seals tomorrow")

        // 5. Game 30 hours ahead across two midnights (Fri Dec 4 7:00 PM PT -> Sun Dec 6 1:00 AM PT = 2026-12-06T09:00:00Z): weekday, never "tomorrow"
        let fridayEveningNow = ISO8601DateFormatter().date(from: "2026-12-05T03:00:00Z")!
        let sundayItems = try makeSetupFeedItems(
            teamAway: "Ridge Stags",
            teamHome: "Bay Seals",
            status: "scheduled",
            commenceTimeISO: "2026-12-06T09:00:00Z"
        )
        let sundayContent = FirstRunChecklistExtractor364A.buildContent(
            from: sundayItems,
            defaults: defaults,
            now: fridayEveningNow,
            calendar: cal
        )
        XCTAssertTrue(sundayContent.lookupRowPreview?.subtitle.contains("Seals Sunday 62%") == true, "Got: \(sundayContent.lookupRowPreview?.subtitle ?? "nil")")
        XCTAssertTrue(sundayContent.followRowPreview?.subtitle.contains("Seals Sunday 62%") == true)
        XCTAssertTrue(sundayContent.alertsRowPreview?.subtitle.contains("Seals Sunday 62%") == true)
        XCTAssertEqual(sundayContent.lookupExamples.first?.badgeText, "Sunday")
        XCTAssertEqual(sundayContent.lookupExamples.first?.title, "Seals Sunday")

        #if os(iOS)
        // Render 390pt light-mode setup sheets for "under way" (now) and "tomorrow"
        for (name, content, token) in [
            ("call295-row1-setup-live-390.png", liveContent, "now 62%"),
            ("call295-row1-setup-tomorrow-390.png", tomorrowContent, "tomorrow 62%"),
        ] {
            let checklistView = FirstRunChecklistView364A(
                content: content,
                state: .constant(.untouched)
            )
            .environment(\.colorScheme, .light)

            let (host, window) = Self.mountWindow(checklistView, width: 390, height: 844)
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")
            XCTAssertTrue(strings.contains(token), "\(name) missing '\(token)': \(strings)")
            XCTAssertFalse(strings.localizedCaseInsensitiveContains("tonight"), "\(name) must not say tonight: \(strings)")
            try saveSnapshot(window: window, fileName: name)
        }
        #endif
    }

    // MARK: - Row 9: Account Sign in button on Play tab route

    #if os(iOS)
    func testRow9PlayTabAccountSignInButtonAlwaysOpensSignInChoicesWhenCallbackOmitted() throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let suite = "Call295.Row9.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }

        let edition = try makeSyntheticEdition(day: "2026-12-07", todayDay: "2026-12-07", isToday: true)
        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        tracker.recordBetCheckAnswered()
        let groupStore = DailyGameGroupStore12619(defaults: defaults)
        let boardVM = DailyGameGroupBoardViewModel12619(loader: { code, _ in
            DailyGameGroupBoardResponse12619(
                day: "2026-12-07",
                editionCode: "M1",
                groupCode: code,
                entries: []
            )
        })
        let publicBoardVM = DailyGamePublicBoardViewModel12619(loader: { day, page, pageSize, _ in
            DailyGamePublicBoardResponse12619(
                day: day ?? "2026-12-07",
                editionCode: "M1",
                steps: [],
                totalCount: 0,
                page: page,
                pageSize: pageSize,
                totalPages: 1,
                entries: [],
                me: nil,
                pureLuck: nil,
                scoreCurve: nil
            )
        })
        let vm = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        vm.seedForTesting(edition, startAtIndex: 14, answers: Array(repeating: 0, count: 15), phase: .finished)
        while vm.postResultAsk != .account && vm.postResultAsk != .done {
            vm.advancePostResultAsk(isSignedIn: false)
        }
        XCTAssertEqual(vm.postResultAsk, .account)

        var appleTaps = 0
        var googleTaps = 0
        // Intentionally omit `onRequestSignIn` — matching `DailyGameTabHost12619.dailyGameContent(groupCode:)`.
        let view = NavigationStack {
            DailyGameView12619(
                vm: vm,
                isSignedIn: false,
                onAppleSignIn: { appleTaps += 1 },
                onGoogleSignIn: { googleTaps += 1 },
                groupBoardVM: boardVM,
                groupStore: groupStore,
                publicBoardVM: publicBoardVM
            )
        }
        .environment(\.colorScheme, .light)

        let (host, window) = Self.mountWindow(view, width: 390, height: 844)
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        // Scroll `.account` card into view and locate its Sign in button (not the lower panel's Sign in).
        let signInControl = try XCTUnwrap(
            Self.scrollToFindButton(
                identifiedBy: "dailyGame12619.ask.account.signIn",
                afterHeading: DailyGameCopy12619.accountHeading,
                beforeHeading: DailyGameCopy12619.publicBoardHeading,
                buttonLabel: DailyGameCopy12619.accountSignInCTA,
                in: host
            ),
            "Missing Save your score Sign in button"
        )
        // Guard against silent no-op: tapping Sign in MUST reveal Apple & Google sign-in controls.
        XCTAssertTrue(signInControl.accessibilityActivate(), "Sign in button failed to activate")

        let appleBtn = try XCTUnwrap(
            Self.waitForButton(
                identifiedBy: "dailyGame12619.ask.account.appleSignIn",
                afterHeading: DailyGameCopy12619.accountHeading,
                beforeHeading: DailyGameCopy12619.publicBoardHeading,
                buttonLabel: PlayDoorCopy14973.appleSignInButton,
                in: host
            ),
            "Tapping Save your score -> Sign in on Play tab must reveal Continue with Apple"
        )
        let googleBtn = try XCTUnwrap(
            Self.waitForButton(
                identifiedBy: "dailyGame12619.ask.account.googleSignIn",
                afterHeading: DailyGameCopy12619.accountHeading,
                beforeHeading: DailyGameCopy12619.publicBoardHeading,
                buttonLabel: PlayDoorCopy14973.googleSignInButton,
                in: host
            ),
            "Tapping Save your score -> Sign in on Play tab must reveal Continue with Google"
        )
        if let accountCard = Self.accessibilityElement(identifiedBy: "dailyGame12619.ask.account", in: host) {
            try Self.scrollElementIntoView(accountCard, in: host)
        } else {
            try Self.scrollElementIntoView(appleBtn, in: host)
        }
        try saveSnapshot(window: window, fileName: "call295-row9-signin-open-390.png")

        XCTAssertTrue(appleBtn.accessibilityActivate())
        XCTAssertTrue(googleBtn.accessibilityActivate())
        XCTAssertEqual(appleTaps, 1)
        XCTAssertEqual(googleTaps, 1)
    }
    #endif

    // MARK: - Row 7: Kept-on-phone vs sent-but-board-unreadable line

    #if os(iOS)
    func testRow7GuestSummaryShowsBoardReadFailedLineWhenSentAndNeverKeptOnPhone() async throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let edition = try makeSyntheticEdition(day: "2026-12-07", todayDay: "2026-12-07", isToday: true)

        // 0. Exact copy-rule check: today's solo public board keeps "today's board";
        // inside a group or on an earlier day says "this game's board".
        XCTAssertEqual(
            DailyGameCopy12619.boardSentReadFailedNote(isTodaysDaily: true, isGroupBoard: false),
            "Your score is on today's board. It could not be loaded just now."
        )
        XCTAssertEqual(
            DailyGameCopy12619.boardSentReadFailedNote(isTodaysDaily: true, isGroupBoard: true),
            "Your score is on this game's board. It could not be loaded just now."
        )
        XCTAssertEqual(
            DailyGameCopy12619.boardSentReadFailedNote(isTodaysDaily: false, isGroupBoard: false),
            "Your score is on this game's board. It could not be loaded just now."
        )
        XCTAssertEqual(
            DailyGameCopy12619.boardSentReadFailedNote(isTodaysDaily: false, isGroupBoard: true),
            "Your score is on this game's board. It could not be loaded just now."
        )

        // 1. Not sent + board failed -> shows "Kept on this phone for now".
        do {
            let suite = "Call295.Row7.Unsent.\(UUID().uuidString)"
            let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
            tracker.recordBetCheckAnswered()
            let groupStore = DailyGameGroupStore12619(defaults: defaults)
            groupStore.saveKeptGroupCode("sample0001")
            let boardVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in
                throw APIError.httpError(statusCode: 503, body: "unavailable")
            })
            await boardVM.load(groupCode: "sample0001", day: "2026-12-07")
            let autoSender = DailyGameBoardAutoSenderCall211(
                store: groupStore,
                tracker: tracker,
                submitter: { _, _ in throw APIError.httpError(statusCode: 503, body: "offline") }
            )
            let vm = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 14, answers: Array(repeating: 0, count: 15), phase: .finished)

            let (host, window) = Self.mountWindow(
                NavigationStack {
                    DailyGameView12619(
                        vm: vm,
                        isSignedIn: false,
                        groupBoardVM: boardVM,
                        groupStore: groupStore,
                        boardAutoSender: autoSender
                    )
                },
                width: 390,
                height: 844
            )
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")
            XCTAssertTrue(strings.contains(DailyGameCopy12619.keptOnPhoneNote), "Expected keptOnPhoneNote when not sent: \(strings)")
            XCTAssertFalse(strings.contains(DailyGameCopy12619.boardSentReadFailedNote))
            XCTAssertFalse(strings.contains(DailyGameCopy12619.boardSentReadFailedThisGameNote))
        }

        // 2. Sent inside a group + board read failed -> shows "Your score is on this game's board. It could not be loaded just now." and NEVER today's board or keptOnPhoneNote.
        do {
            let suite = "Call295.Row7.Sent.\(UUID().uuidString)"
            let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
            tracker.recordBetCheckAnswered()
            let groupStore = DailyGameGroupStore12619(defaults: defaults)
            groupStore.saveKeptGroupCode("sample0002")
            groupStore.recordSubmitted(groupCode: "sample0002", dayPT: "2026-12-07", nickname: "Sam", entryId: 9001)
            let boardVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in
                throw APIError.httpError(statusCode: 503, body: "unavailable")
            })
            await boardVM.load(groupCode: "sample0002", day: "2026-12-07")
            let autoSender = DailyGameBoardAutoSenderCall211(
                store: groupStore,
                tracker: tracker,
                submitter: { _, _ in throw APIError.httpError(statusCode: 503, body: "unused") }
            )
            let vm = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 14, answers: Array(repeating: 0, count: 15), phase: .finished)

            let (host, window) = Self.mountWindow(
                NavigationStack {
                    DailyGameView12619(
                        vm: vm,
                        isSignedIn: false,
                        groupBoardVM: boardVM,
                        groupStore: groupStore,
                        boardAutoSender: autoSender
                    )
                },
                width: 390,
                height: 844
            )
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")
            XCTAssertTrue(
                strings.contains("Your score is on this game's board. It could not be loaded just now."),
                "Expected sent-but-unreadable group line: \(strings)"
            )
            XCTAssertFalse(
                strings.contains(DailyGameCopy12619.boardSentReadFailedNote),
                "Group board read failed must not say today's board note: \(strings)"
            )
            XCTAssertFalse(
                strings.contains(DailyGameCopy12619.keptOnPhoneNote),
                "Sent score must never claim keptOnPhoneNote when board read failed: \(strings)"
            )
        }

        // 3. Earlier day's Daily (isShowingTodaysDaily == false) + sent + board read failed -> says "this game's board", never today's board note.
        do {
            let earlier = try makeSyntheticEdition(day: "2026-12-03", todayDay: "2026-12-04", isToday: false)
            let suite = "Call295.Row7.Earlier.\(UUID().uuidString)"
            let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
            tracker.recordBetCheckAnswered()
            let groupStore = DailyGameGroupStore12619(defaults: defaults)
            groupStore.saveKeptGroupCode("sample0003")
            groupStore.recordSubmitted(groupCode: "sample0003", dayPT: "2026-12-03", nickname: "Sam", entryId: 9002)
            let boardVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in
                throw APIError.httpError(statusCode: 503, body: "unavailable")
            })
            await boardVM.load(groupCode: "sample0003", day: "2026-12-03")
            let autoSender = DailyGameBoardAutoSenderCall211(
                store: groupStore,
                tracker: tracker,
                submitter: { _, _ in throw APIError.httpError(statusCode: 503, body: "unused") }
            )
            let vm = DailyGameViewModel12619(loader: { earlier }, tracker: tracker, runClockLoop: false)
            vm.seedForTesting(earlier, startAtIndex: 14, answers: Array(repeating: 0, count: 15), phase: .finished)
            XCTAssertFalse(vm.isShowingTodaysDaily)

            let (host, window) = Self.mountWindow(
                NavigationStack {
                    DailyGameView12619(
                        vm: vm,
                        isSignedIn: false,
                        groupBoardVM: boardVM,
                        groupStore: groupStore,
                        boardAutoSender: autoSender
                    )
                },
                width: 390,
                height: 844
            )
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")
            XCTAssertTrue(
                strings.contains("Your score is on this game's board. It could not be loaded just now."),
                "Expected sent-but-unreadable earlier-day line: \(strings)"
            )
            XCTAssertFalse(
                strings.contains(DailyGameCopy12619.boardSentReadFailedNote),
                "Earlier day's Daily must not say today's board note when board read failed: \(strings)"
            )
            XCTAssertFalse(
                strings.contains(DailyGameCopy12619.keptOnPhoneNote),
                "Sent score must never claim keptOnPhoneNote when board read failed: \(strings)"
            )
        }
    }
    #endif

    // MARK: - Row 10: Earlier Daily resumed after midnight ("See your result", "Your Result")

    #if os(iOS)
    func testRow10EarlierDailyAfterMidnightUsesYourResultInsteadOfTodaysResult() async throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let old = try makeSyntheticEdition(day: "2026-12-03", todayDay: "2026-12-03", isToday: true)
        let later = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-04T08:05:00Z"))

        let suite = "Call295.Row10.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        tracker.recordBetCheckAnswered()
        let vm = DailyGameViewModel12619(loader: { old }, tracker: tracker, runClockLoop: false)
        vm.seedForTesting(old, startAtIndex: 14, answers: Array(repeating: 0, count: 14), phase: .playingCard)
        await vm.reloadIfPacificDayChanged(date: later)
        XCTAssertTrue(vm.newerDailyAvailable)
        XCTAssertFalse(vm.isShowingTodaysDaily)

        // Lock card 15 -> revealedCard CTA must say "See your result", never "See today's result".
        vm.updateSliderGuess(50)
        vm.lockInCurrentAnswer()
        guard case .revealedCard = vm.phase else {
            return XCTFail("Expected revealedCard phase, got \(vm.phase)")
        }

        do {
            let (host, window) = Self.mountWindow(NavigationStack { DailyGameView12619(vm: vm) }, width: 390, height: 844)
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")
            XCTAssertTrue(strings.contains("See your result"), "Expected 'See your result' after midnight: \(strings)")
            XCTAssertFalse(strings.contains("See today's result"), "Must not say 'See today's result' after midnight: \(strings)")
        }

        // Advance to finished recap -> heading must say "Your Result", never "Today's Result".
        vm.advanceAfterReveal()
        XCTAssertEqual(vm.phase, .finished)
        do {
            let (host, window) = Self.mountWindow(NavigationStack { DailyGameView12619(vm: vm) }, width: 390, height: 844)
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")
            XCTAssertTrue(
                strings.contains("You beat Pure Luck.") || strings.contains("Pure Luck wins. Ouch.") || strings.contains("You tied Pure Luck."),
                "Expected solo result headline after midnight: \(strings)"
            )
            XCTAssertFalse(strings.contains("Today's Result"), "Must not say 'Today's Result' after midnight: \(strings)")
        }
    }
    #endif

    // MARK: - Row 3: iPad copy on sync card & denied alerts screen

    #if os(iOS)
    func testRow3IPadSaysIPadAndPhoneKeepsIPhoneOnSyncAndDeniedAlerts() throws {
        // 1. EarnedSignInCard212A on iPad vs iPhone
        do {
            let (hostPad, winPad) = Self.mountWindow(
                EarnedSignInCard212A(
                    onAppleSignIn: {},
                    onGoogleSignIn: {},
                    onDismissLocalOnly: {},
                    isPadOverride: true
                ),
                width: 700,
                height: 600
            )
            defer {
                winPad.isHidden = true
                winPad.rootViewController = nil
            }
            let padStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hostPad).joined(separator: " ")
            XCTAssertTrue(padStrings.contains("Keep on this iPad only"), padStrings)
            XCTAssertTrue(padStrings.contains("already work on this iPad without an account"), padStrings)
            XCTAssertFalse(padStrings.contains("paired Watch"), padStrings)
            XCTAssertTrue(padStrings.contains("replace this iPad"), padStrings)
            XCTAssertFalse(padStrings.contains("Keep on this iPhone only"), padStrings)

            let (hostPhone, winPhone) = Self.mountWindow(
                EarnedSignInCard212A(
                    onAppleSignIn: {},
                    onGoogleSignIn: {},
                    onDismissLocalOnly: {},
                    isPadOverride: false
                ),
                width: 390,
                height: 600
            )
            defer {
                winPhone.isHidden = true
                winPhone.rootViewController = nil
            }
            let phoneStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hostPhone).joined(separator: " ")
            XCTAssertTrue(phoneStrings.contains("Keep on this iPhone only"), phoneStrings)
            XCTAssertTrue(phoneStrings.contains("this iPhone and paired Watch"), phoneStrings)
            XCTAssertFalse(phoneStrings.contains("Keep on this iPad only"), phoneStrings)
        }

        // 2. FirstRunAlertsStepView364A denied notice & button on iPad vs iPhone
        do {
            let (hostPad, winPad) = Self.mountWindow(
                FirstRunAlertsStepView364A(
                    alertsDenied: true,
                    isPadOverride: true
                ),
                width: 700,
                height: 760
            )
            defer {
                winPad.isHidden = true
                winPad.rootViewController = nil
            }
            let padStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hostPad).joined(separator: " ")
            XCTAssertTrue(padStrings.contains("iPad Settings"), padStrings)
            XCTAssertTrue(padStrings.contains("Open iPad Settings"), padStrings)
            XCTAssertFalse(padStrings.contains("iPhone Settings"), padStrings)

            let (hostPhone, winPhone) = Self.mountWindow(
                FirstRunAlertsStepView364A(
                    alertsDenied: true,
                    isPadOverride: false
                ),
                width: 390,
                height: 760
            )
            defer {
                winPhone.isHidden = true
                winPhone.rootViewController = nil
            }
            let phoneStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hostPhone).joined(separator: " ")
            XCTAssertTrue(phoneStrings.contains("iPhone Settings"), phoneStrings)
            XCTAssertTrue(phoneStrings.contains("Open iPhone Settings"), phoneStrings)
            XCTAssertFalse(phoneStrings.contains("iPad Settings"), phoneStrings)
        }
    }

    // MARK: - Helpers

    private static func mountWindow<V: View>(
        _ view: V,
        width: CGFloat,
        height: CGFloat
    ) -> (UIViewController, UIWindow) {
        let host = hostForMeasurement(view, at: .large)
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        host.view.frame = bounds
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        pumpLayout(host)
        return (host, window)
    }

    private static func pumpLayout(_ host: UIViewController) {
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        }
    }

    private static func scrollToFindButton(
        identifiedBy identifier: String,
        afterHeading startHeading: String,
        beforeHeading endHeading: String,
        buttonLabel: String,
        in host: UIViewController
    ) -> NSObject? {
        if let hit = waitForButton(
            identifiedBy: identifier,
            afterHeading: startHeading,
            beforeHeading: endHeading,
            buttonLabel: buttonLabel,
            in: host
        ) {
            return hit
        }
        guard let sv = firstScrollView(in: host.view) else { return nil }
        let startY = -sv.adjustedContentInset.top
        let maxY = max(startY, sv.contentSize.height + sv.adjustedContentInset.bottom - sv.bounds.height)
        var y = startY
        let step = max(180, sv.bounds.height * 0.45)
        while y <= maxY + 1 {
            sv.setContentOffset(CGPoint(x: 0, y: min(y, maxY)), animated: false)
            pumpLayout(host)
            if let hit = findButton(
                identifiedBy: identifier,
                afterHeading: startHeading,
                beforeHeading: endHeading,
                buttonLabel: buttonLabel,
                in: host
            ) {
                return hit
            }
            if y >= maxY { break }
            y += step
        }
        return nil
    }

    private static func waitForButton(
        identifiedBy identifier: String,
        afterHeading startHeading: String,
        beforeHeading endHeading: String,
        buttonLabel: String,
        in host: UIViewController
    ) -> NSObject? {
        for _ in 0..<12 {
            pumpLayout(host)
            if let el = findButton(
                identifiedBy: identifier,
                afterHeading: startHeading,
                beforeHeading: endHeading,
                buttonLabel: buttonLabel,
                in: host
            ) {
                return el
            }
        }
        return nil
    }

    private static func findButton(
        identifiedBy identifier: String,
        afterHeading startHeading: String,
        beforeHeading endHeading: String,
        buttonLabel: String,
        in host: UIViewController
    ) -> NSObject? {
        if let exact = accessibilityElement(identifiedBy: identifier, in: host) {
            return exact
        }
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        var nodes: [NSObject] = []
        var visited: Set<ObjectIdentifier> = []
        func dfs(_ obj: NSObject) {
            guard visited.insert(ObjectIdentifier(obj)).inserted else { return }
            nodes.append(obj)
            for child in DailyGameAXTreeCall227.children(of: obj) {
                dfs(child)
            }
        }
        dfs(host)
        var inSection = false
        for obj in nodes {
            let label = obj.accessibilityLabel?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if !inSection {
                if label == startHeading { inSection = true }
                continue
            }
            if label == endHeading {
                break
            }
            let isButton = obj.accessibilityTraits.contains(.button) || obj is UIButton
            if isButton && label == buttonLabel {
                return obj
            }
        }
        return nil
    }

    private static func accessibilityElement(identifiedBy identifier: String, in root: NSObject) -> NSObject? {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        while !queue.isEmpty {
            let obj = queue.removeFirst()
            if (obj as? UIAccessibilityIdentification)?.accessibilityIdentifier == identifier {
                return obj
            }
            for child in DailyGameAXTreeCall227.children(of: obj) {
                if visited.insert(ObjectIdentifier(child)).inserted {
                    queue.append(child)
                }
            }
        }
        return nil
    }

    private static func firstScrollView(in view: UIView) -> UIScrollView? {
        if let sv = view as? UIScrollView { return sv }
        for sub in view.subviews {
            if let found = firstScrollView(in: sub) { return found }
        }
        return nil
    }

    private static func scrollElementIntoView(_ element: NSObject, in host: UIViewController) throws {
        guard let sv = firstScrollView(in: host.view) else { return }
        let frameInScroll: CGRect
        if let view = element as? UIView {
            frameInScroll = view.convert(view.bounds, to: sv)
        } else {
            let axRect = (element.value(forKey: "accessibilityFrame") as? NSValue)?.cgRectValue ?? .zero
            frameInScroll = host.view.convert(axRect, from: nil)
        }
        let targetY = max(-sv.adjustedContentInset.top, frameInScroll.midY - sv.bounds.height * 0.5)
        let maxY = max(-sv.adjustedContentInset.top, sv.contentSize.height + sv.adjustedContentInset.bottom - sv.bounds.height)
        sv.setContentOffset(CGPoint(x: 0, y: min(targetY, maxY)), animated: false)
        pumpLayout(host)
    }

    private func saveSnapshot(window: UIWindow, fileName: String) throws {
        guard let dir = exportDirURL else { return }
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let fmt = UIGraphicsImageRendererFormat(for: UITraitCollection(traitsFrom: [
            UITraitCollection(displayScale: 2.0),
            UITraitCollection(userInterfaceStyle: .light),
        ]))
        fmt.opaque = true
        let img = UIGraphicsImageRenderer(bounds: window.bounds, format: fmt).image { ctx in
            UIColor.white.setFill()
            ctx.fill(window.bounds)
            if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                window.layer.render(in: ctx.cgContext)
            }
        }
        if let data = img.pngData() {
            try data.write(to: dir.appendingPathComponent(fileName))
        }
    }
    #endif
}
