import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGameGroupBoard12619Tests: XCTestCase {
    override class func setUp() { super.setUp(); setAutomation(true) }
    override class func tearDown() { setAutomation(false); super.tearDown() }

    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }

    private func accessibilityElement(namedOrPrefixed target: String, in root: NSObject) -> NSObject? {
        if let id = (root as? UIAccessibilityIdentification)?.accessibilityIdentifier, id == target {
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
            if let found = accessibilityElement(namedOrPrefixed: target, in: child) { return found }
        }
        return nil
    }

    private func firstTextField(id: String? = nil, in view: UIView) -> UITextField? {
        if let tf = view as? UITextField, id == nil || tf.accessibilityIdentifier == id { return tf }
        for subview in view.subviews {
            if let found = firstTextField(id: id, in: subview) { return found }
        }
        return nil
    }

    private func containsActivityViewController(in vc: UIViewController?) -> Bool {
        guard let vc else { return false }
        if vc is UIActivityViewController { return true }
        if let presented = vc.presentedViewController, containsActivityViewController(in: presented) { return true }
        return vc.children.contains { containsActivityViewController(in: $0) }
    }

    func testDecodesBackendGroupBoardPayload() throws {
        let json = """
        {
          "day": "2026-12-04",
          "edition_code": "4M",
          "group_code": "crew8f2a99",
          "entries": [
            {
              "entry_id": 41,
              "nickname": "Sam",
              "answers": [0, 1, 64],
              "step_times": [12, 18, 25],
              "points": 165,
              "step_points": [50, 60, 55],
              "step_labels": ["Easy", "Medium", "Hard"],
              "total_time_seconds": 55
            },
            {
              "entry_id": 42,
              "nickname": "Quinn",
              "answers": [1, 1, 60],
              "step_times": [15, 20, 29],
              "points": 150,
              "step_points": [40, 60, 50],
              "step_labels": ["Easy", "Medium", "Hard"],
              "total_time_seconds": 64
            }
          ]
        }
        """
        let decoded = try JSONDecoder().decode(DailyGameGroupBoardResponse12619.self, from: Data(json.utf8))
        XCTAssertEqual(decoded.day, "2026-12-04")
        XCTAssertEqual(decoded.editionCode, "4M")
        XCTAssertEqual(decoded.groupCode, "crew8f2a99")
        XCTAssertEqual(decoded.entries.count, 2)
        XCTAssertEqual(decoded.entries[0].entryId, 41)
        XCTAssertEqual(decoded.entries[0].points, 165)
        XCTAssertEqual(decoded.entries[0].totalTimeSeconds, 55)
    }

    func testGroupCodeValidationGenerationRankingAndDayWinnerLogic() {
        XCTAssertTrue(DailyGameGroupBoardLogic12619.isValidGroupCode("crew8f2a99"))
        XCTAssertFalse(DailyGameGroupBoardLogic12619.isValidGroupCode("short"))
        XCTAssertFalse(DailyGameGroupBoardLogic12619.isValidGroupCode("Crew-Bad"))
        let generated = DailyGameGroupBoardLogic12619.generateGroupCode()
        XCTAssertEqual(generated.count, 10)
        XCTAssertTrue(DailyGameGroupBoardLogic12619.isValidGroupCode(generated))

        let sam = DailyGameGroupBoardEntry12619(entryId: 1, nickname: "Sam", points: 165, totalTimeSeconds: 50)
        let mayaTie = DailyGameGroupBoardEntry12619(entryId: 2, nickname: "Maya", points: 165, totalTimeSeconds: 50)
        let quinn = DailyGameGroupBoardEntry12619(entryId: 3, nickname: "Quinn", points: 140, totalTimeSeconds: 60)

        let ranked = DailyGameGroupBoardLogic12619.rankedRows(from: [quinn, sam, mayaTie])
        XCTAssertEqual(ranked.map(\.entry.nickname), ["Maya", "Sam", "Quinn"])
        XCTAssertEqual(ranked.map(\.rank), [1, 1, 3])
        XCTAssertEqual(ranked.map(\.isLeader), [true, true, false])

        // Solo entry does not earn a day winner crown (640: A).
        XCTAssertFalse(DailyGameGroupBoardLogic12619.isCurrentPlayerDayWinner(entries: [sam], playerNickname: "Sam"))
        // 2+ players: leader wins, runner-up does not.
        XCTAssertTrue(DailyGameGroupBoardLogic12619.isCurrentPlayerDayWinner(entries: [sam, quinn], playerNickname: "sam"))
        XCTAssertFalse(DailyGameGroupBoardLogic12619.isCurrentPlayerDayWinner(entries: [sam, quinn], playerNickname: "Quinn"))
    }

    func testViewModelHandlesLoadFailureSubmitAndDuplicateConflictHonesty() async {
        struct Boom: Error {}

        let failVM = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in throw Boom() }
        )
        await failVM.load(groupCode: "crew8f2a99")
        guard case .failed(let message) = failVM.state else {
            return XCTFail("Expected .failed state on transport error, never empty")
        }
        XCTAssertEqual(message, "Could not load this group's board right now.")

        let expectedBoard = DailyGameGroupBoardResponse12619(
            day: "2026-12-04",
            editionCode: "4M",
            groupCode: "crew8f2a99",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 10, nickname: "Sam", points: 170, totalTimeSeconds: 45),
                DailyGameGroupBoardEntry12619(entryId: 11, nickname: "Quinn", points: 150, totalTimeSeconds: 60),
            ]
        )
        let okVM = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in expectedBoard },
            submitter: { _, _ in
                throw APIError.httpError(
                    statusCode: 409,
                    body: #"{"detail":"That nickname already finished in this group today."}"#
                )
            }
        )
        await okVM.load(groupCode: "crew8f2a99")
        XCTAssertEqual(okVM.state, .loaded(expectedBoard))

        let didSubmit = await okVM.submit(
            groupCode: "crew8f2a99",
            submission: DailyGameGroupEntrySubmission12619(nickname: "Sam", answers: [0], stepTimes: [10])
        )
        XCTAssertFalse(didSubmit)
        XCTAssertEqual(okVM.submissionError, "That nickname already finished in this group today.")
    }

    func testRendersGroupStandingsAt390ptLightAndAX5() async throws {
        let board = DailyGameGroupBoardResponse12619(
            day: "2026-12-04",
            editionCode: "4M",
            groupCode: "crew8f2a99",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 1, nickname: "Sam", points: 175, totalTimeSeconds: 45),
                DailyGameGroupBoardEntry12619(entryId: 2, nickname: "Quinn", points: 150, totalTimeSeconds: 60),
            ]
        )
        let vm = DailyGameGroupBoardViewModel12619(loader: { _, _ in board })
        await vm.load(groupCode: "crew8f2a99")
        let card = DailyGameGroupBoardCard12619(
            vm: vm,
            groupCode: "crew8f2a99",
            day: "2026-12-04",
            currentPlayerNickname: "Sam"
        )

        let defaultWrapped = card
            .frame(width: 358, alignment: .leading)
            .padding(16)
            .background(Color.white)
            .environment(\.colorScheme, .light)
        let defaultRenderer = rendererForMeasurement(defaultWrapped, at: .large)
        defaultRenderer.scale = 2
        let img = try XCTUnwrap(defaultRenderer.uiImage)
        XCTAssertGreaterThan(img.size.width, 0)

        let host = hostForMeasurement(defaultWrapped, at: .large)
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.frame = bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        let lines = DailyGameAXTreeCall227.strings(in: host)
        window.isHidden = true
        window.rootViewController = nil
        let joined = lines.joined(separator: " | ")
        XCTAssertTrue(joined.contains("Your group"), "Missing heading: \(joined)")
        XCTAssertTrue(joined.contains("You"), "Missing reader row 'You': \(joined)")
        XCTAssertFalse(joined.contains("Sam (You)"), "Reader row must say 'You', never 'Sam (You)': \(joined)")
        XCTAssertTrue(joined.contains("175 points"), "Missing leader points: \(joined)")
        XCTAssertFalse(joined.contains("175 pts"), "Should use 'points', not 'pts': \(joined)")
        XCTAssertTrue(joined.contains("Quinn"), "Missing second player: \(joined)")

        let ax5Wrapped = card
            .frame(width: 358, alignment: .leading)
            .padding(16)
            .background(Color.white)
            .environment(\.colorScheme, .light)
        let ax5Renderer = rendererForMeasurement(ax5Wrapped, at: .accessibility5)
        ax5Renderer.scale = 2
        let ax5Img = try XCTUnwrap(ax5Renderer.uiImage)
        XCTAssertGreaterThan(ax5Img.size.width, 0)
    }

    func testSoloBoardHidesCrownAndDailyGameViewMountsGroupBoardOnFinish() async throws {
        let soloBoard = DailyGameGroupBoardResponse12619(
            day: "2026-12-04",
            editionCode: "4M",
            groupCode: "crew8f2a99",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 1, nickname: "Sam", points: 175, totalTimeSeconds: 45),
            ]
        )
        let soloVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in soloBoard })
        await soloVM.load(groupCode: "crew8f2a99")
        let soloCard = DailyGameGroupBoardCard12619(
            vm: soloVM,
            groupCode: "crew8f2a99",
            day: "2026-12-04",
            currentPlayerNickname: "Sam"
        )
        let soloSource = try String(
            contentsOf: URL(fileURLWithPath: #filePath)
                .deletingLastPathComponent()
                .deletingLastPathComponent()
                .appendingPathComponent("Bain Luck/Components/DailyGameGroupBoardCard12619.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(soloSource.contains("rows.count >= 2 && entry.points == topHumanPoints"))
        XCTAssertFalse(soloSource.contains("pts"))
        let soloTableRows = DailyGameGroupBoardCard12619.tableRows15642(
            rows: DailyGameGroupBoardLogic12619.annotatedRows(
                from: soloBoard.entries,
                currentPlayerEntryId: 1,
                currentPlayerNickname: "Sam",
                senderNickname: nil
            ),
            day: soloBoard.day,
            groupCode: soloBoard.groupCode,
            reportController: .shared
        )
        XCTAssertFalse(soloTableRows.contains(where: \.showCrown))

        let soloWrapped = soloCard
            .frame(width: 358, alignment: .leading)
            .padding(16)
            .background(Color.white)
            .environment(\.colorScheme, .light)
        let soloRenderer = rendererForMeasurement(soloWrapped, at: .large)
        soloRenderer.scale = 2
        let soloImg = try XCTUnwrap(soloRenderer.uiImage)
        XCTAssertGreaterThan(soloImg.size.width, 0)

        let editionJSON = """
        {
          "day": "2026-12-04",
          "today_day": "2026-12-04",
          "is_today": true,
          "edition_code": "4M",
          "frozen_at": "2026-12-04T08:00:00Z",
          "pack": {
            "id": "2026-12-04",
            "code": "4M",
            "asOf": "4:00 PM PT",
            "perRound": 1,
            "steps": [{"name": "Easy", "how": "Pick"}],
            "coinTaps": [0],
            "topics": ["Sports"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏀","prompt":"Celtics win 55+","short":"Celtics 55+","context":"82 games","answer":64}
            ]
          }
        }
        """
        let edition = try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(editionJSON.utf8))
        let tracker = DailyGameReturnPing12619(defaults: UserDefaults(suiteName: "MountTest.\(UUID().uuidString)")!)
        let gameVM = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        await gameVM.load(restoreSavedCompletion: false)
        XCTAssertEqual(gameVM.phase, .betCheckGate)
        gameVM.selectBetCheck(.no)
        gameVM.beginCard1AfterBetCheck()
        gameVM.selectTapOption(0)
        gameVM.lockInCurrentAnswer()
        gameVM.advanceAfterReveal()
        XCTAssertEqual(gameVM.phase, .finished)

        let suite = "MountTestGroup.\(UUID().uuidString)"
        let groupDefaults = UserDefaults(suiteName: suite)!
        groupDefaults.removePersistentDomain(forName: suite)
        defer { groupDefaults.removePersistentDomain(forName: suite) }
        let groupStore = DailyGameGroupStore12619(defaults: groupDefaults)
        groupStore.saveBoardName("Sam")
        groupStore.saveKeptGroupCode("crew8f2a99")
        groupStore.recordSubmitted(groupCode: "crew8f2a99", dayPT: "2026-12-04", nickname: "Sam")

        let pubBoard = DailyGamePublicBoardResponse12619(
            day: "2026-12-04",
            editionCode: "4M",
            totalCount: 0,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [],
            me: nil
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard })
        await pubVM.load(day: "2026-12-04", page: 1, entryId: 1)
        let autoSender = DailyGameBoardAutoSenderCall211(
            store: groupStore,
            tracker: tracker,
            submitter: { _, _ in soloBoard }
        )

        let finishedView = NavigationStack {
            DailyGameView12619(
                vm: gameVM,
                playerName: "Sam",
                groupCode: "crew8f2a99",
                groupBoardVM: soloVM,
                groupStore: groupStore,
                publicBoardVM: pubVM,
                boardAutoSender: autoSender
            )
        }
        .environment(\.colorScheme, .light)
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.dynamicTypeSize, .large)

        let bounds = CGRect(x: 0, y: 0, width: 390, height: 1150)
        let host = hostForMeasurement(finishedView.frame(width: 390, height: 1150), at: .large)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = UIUserInterfaceStyle.light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = UIUserInterfaceStyle.light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.frame = bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.05))
        let mountImg = UIGraphicsImageRenderer(bounds: bounds).image { _ in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }
        XCTAssertGreaterThan(mountImg.size.width, 0)
        let mountLines = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        window.isHidden = true
        window.rootViewController = nil
        let mountJoined = mountLines.joined(separator: " | ")
        XCTAssertTrue(mountJoined.contains("Your group"), "DailyGameView finished state should mount group board: \(mountJoined)")
        // #14822 Row 09: 1-person solo board still shows that player's row alongside the invite.
        XCTAssertTrue(mountJoined.contains("175 points"), "Solo mounted group board should still draw 1-person points row: \(mountJoined)")
        XCTAssertTrue(mountJoined.contains(DailyGameCopy12619.checklistChallengeTitle), "Solo mounted group board should invite a friend: \(mountJoined)")

        // When 2+ players are on the board, the mounted group board displays points.
        let twoPlayerBoard = DailyGameGroupBoardResponse12619(
            day: "2026-12-04",
            editionCode: "4M",
            groupCode: "crew8f2a99",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 1, nickname: "Sam", points: 175, totalTimeSeconds: 45),
                DailyGameGroupBoardEntry12619(entryId: 2, nickname: "Quinn", points: 150, totalTimeSeconds: 60),
            ]
        )
        let twoVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in twoPlayerBoard })
        await twoVM.load(groupCode: "crew8f2a99", day: "2026-12-04")
        let twoView = NavigationStack {
            DailyGameView12619(
                vm: gameVM,
                playerName: "Sam",
                groupCode: "crew8f2a99",
                groupBoardVM: twoVM,
                groupStore: groupStore,
                publicBoardVM: pubVM,
                boardAutoSender: autoSender
            )
        }
        .environment(\.colorScheme, .light)
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.dynamicTypeSize, .large)
        let twoHost = hostForMeasurement(twoView.frame(width: 390, height: 1150), at: .large)
        twoHost.safeAreaRegions = []
        twoHost.overrideUserInterfaceStyle = UIUserInterfaceStyle.light
        let twoWindow: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        twoWindow.frame = bounds
        twoWindow.overrideUserInterfaceStyle = UIUserInterfaceStyle.light
        twoWindow.rootViewController = twoHost
        twoWindow.isHidden = false
        twoWindow.makeKeyAndVisible()
        twoHost.view.frame = bounds
        twoHost.view.setNeedsLayout()
        twoHost.view.layoutIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.05))
        let twoLines = DailyGameAXTreeCall227.collectScrollAwareStrings(in: twoHost)
        twoWindow.isHidden = true
        twoWindow.rootViewController = nil
        let twoJoined = twoLines.joined(separator: " | ")
        XCTAssertTrue(twoJoined.contains("Your group"), "Mounted 2-player board should show Your group: \(twoJoined)")
        XCTAssertTrue(twoJoined.contains("175 points"), "Mounted 2-player group board should show player points: \(twoJoined)")
    }

    func testGuessUniversalAndNativeLinksRouteToPlayTabWithGroupWhenEnabled() throws {
        let disabledNav = NavigationCoordinator()
        disabledNav.usesSidebarQuickLinks = false
        disabledNav.dailyGameEnabledForTabRouting = false
        disabledNav.selectedTab = .discover

        XCTAssertFalse(
            disabledNav.handleURL(try XCTUnwrap(URL(string: "https://bainluck.com/guess?group=crew8f2a99&day=2026-12-04")))
        )
        XCTAssertFalse(
            disabledNav.handleURL(try XCTUnwrap(URL(string: "bainluck://guess?group=crew8f2a99&day=2026-12-04")))
        )
        XCTAssertEqual(disabledNav.selectedTab, .discover)
        XCTAssertNil(disabledNav.activeDailyGameGroupCode)

        let enabledNav = NavigationCoordinator()
        enabledNav.usesSidebarQuickLinks = false
        enabledNav.dailyGameEnabledForTabRouting = true
        enabledNav.selectedTab = .discover

        XCTAssertTrue(
            enabledNav.handleURL(try XCTUnwrap(URL(string: "https://bainluck.com/guess?group=crew8f2a99")))
        )
        XCTAssertEqual(enabledNav.selectedTab, .play)
        XCTAssertEqual(enabledNav.activeDailyGameGroupCode, "crew8f2a99")
        XCTAssertNil(enabledNav.pendingRoute)

        enabledNav.selectedTab = .feed
        XCTAssertTrue(
            enabledNav.handleURL(try XCTUnwrap(URL(string: "bainluck://guess?group=crew2abcde")))
        )
        XCTAssertEqual(enabledNav.selectedTab, .play)
        XCTAssertEqual(enabledNav.activeDailyGameGroupCode, "crew2abcde")

        XCTAssertTrue(
            enabledNav.handleURL(try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?group=bad!&day=invalid")))
        )
        XCTAssertEqual(enabledNav.selectedTab, .play)
        XCTAssertNil(enabledNav.activeDailyGameGroupCode)
    }

    func testDailyGameRevealPageAlignsTopInsteadOfMidScreenCentered() async throws {
        let editionJSON = """
        {
          "day": "2026-12-04",
          "today_day": "2026-12-04",
          "is_today": true,
          "edition_code": "4M",
          "frozen_at": "2026-12-04T14:00:00Z",
          "pack": {
            "id": "2026-12-04",
            "code": "4M",
            "asOf": "Fri Dec 4, 6:00 AM PT",
            "perRound": 1,
            "steps": [{"name": "Easy", "how": "Above or below 50%?"}],
            "coinTaps": [0],
            "topics": ["Sports"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏒","prompt":"Top-aligned reveal card","short":"Reveal","context":"Context.","answer":24}
            ]
          }
        }
        """
        let edition = try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(editionJSON.utf8))
        let tracker = DailyGameReturnPing12619(defaults: UserDefaults(suiteName: "RevealTop.\(UUID().uuidString)")!)
        let gameVM = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        await gameVM.load(restoreSavedCompletion: false)
        XCTAssertEqual(gameVM.phase, .betCheckGate)
        gameVM.selectBetCheck(.no)
        gameVM.beginCard1AfterBetCheck()
        gameVM.selectTapOption(0)
        gameVM.lockInCurrentAnswer()
        if case .revealedCard = gameVM.phase {} else {
            XCTFail("Expected revealedCard phase before capture, got \(gameVM.phase)")
        }

        let view = NavigationStack {
            DailyGameView12619(vm: gameVM)
        }
        .environment(\.colorScheme, .light)
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.dynamicTypeSize, .large)

        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let host = hostForMeasurement(view.frame(width: 390, height: 844), at: .large)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = UIUserInterfaceStyle.light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = UIUserInterfaceStyle.light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.frame = bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.05))
        let img = UIGraphicsImageRenderer(bounds: bounds).image { _ in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }
        XCTAssertGreaterThan(img.size.width, 0)
        let headerEl = DailyGameAXTreeCall227.element(in: host) { $0.contains("Oddly Fun") }
        let headerMaxY: CGFloat? = headerEl.map { el in
            let frameInWindow = window.convert(el.accessibilityFrame, from: nil)
            return 1.0 - (frameInWindow.minY / bounds.height)
        }
        window.isHidden = true
        window.rootViewController = nil

        let maxY = try XCTUnwrap(headerMaxY, "Expected 'Oddly Fun' header in reveal render")
        XCTAssertGreaterThan(maxY, 0.72, "Reveal block header must sit near the top under the title, got AX maxY=\(maxY)")
    }

    func testGivenNameExtractsFirstWordAndNeverCutsTwoWordDisplayNameMidSecondWord() {
        XCTAssertEqual(DailyGameChallengeLink639A.givenName(from: "Jordan Example"), "Jordan")
        XCTAssertEqual(DailyGameChallengeLink639A.givenName(from: "  Jordan   Example-Lee  "), "Jordan")
        XCTAssertEqual(DailyGameChallengeLink639A.givenName(from: "Mary"), "Mary")
        XCTAssertEqual(DailyGameChallengeLink639A.givenName(from: "VeryLongGivenName Example"), "VeryLongGive")
        XCTAssertNil(DailyGameChallengeLink639A.givenName(from: "You Example"))
        XCTAssertNil(DailyGameChallengeLink639A.givenName(from: "   "))
        XCTAssertNil(DailyGameChallengeLink639A.givenName(from: nil))

        let given = DailyGameChallengeLink639A.givenName(from: "Jordan Example")
        let url = DailyGameChallengeLink639A.buildURL(
            score: 165,
            maxScore: 225,
            playerName: given,
            day: "2026-12-04",
            groupCode: "crew8f2a99"
        )
        let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
        XCTAssertEqual(items.first(where: { $0.name == "n" })?.value, "Jordan")
        XCTAssertFalse(url.absoluteString.contains("Jordan%20Examp"))
    }

    func testReloadKeepsPreviousLoadedBoardDuringAndAfterFailedRefresh() async throws {
        let boardV1 = DailyGameGroupBoardResponse12619(
            day: "2026-12-04",
            editionCode: "4M",
            groupCode: "crew8f2a99",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 1, nickname: "Jordan", points: 165, totalTimeSeconds: 42),
            ]
        )
        enum RefreshError: Error { case offline }
        var shouldFail = false
        var seenStatesDuringLoad: [DailyGameGroupBoardViewModel12619.LoadState] = []

        var vmRef: DailyGameGroupBoardViewModel12619?
        let vm = DailyGameGroupBoardViewModel12619(loader: { _, _ in
            let currentState = await MainActor.run { vmRef?.state }
            let failing = await MainActor.run { () -> Bool in
                if let currentState { seenStatesDuringLoad.append(currentState) }
                return shouldFail
            }
            if failing { throw RefreshError.offline }
            return boardV1
        })
        vmRef = vm

        await vm.load(groupCode: "crew8f2a99", day: "2026-12-04")
        XCTAssertEqual(vm.state, .loaded(boardV1))
        XCTAssertNotNil(vm.lastRefreshedAt)
        XCTAssertNil(vm.refreshError)

        shouldFail = true
        await vm.load(groupCode: "crew8f2a99", day: "2026-12-04")
        XCTAssertEqual(vm.state, .loaded(boardV1), "Failed refresh must keep last loaded board instead of showing error")
        XCTAssertEqual(seenStatesDuringLoad.last, .loaded(boardV1), "Reload must not flash .loading while previous board is shown")
        XCTAssertEqual(vm.refreshError, "Could not refresh the board right now.")

        shouldFail = false
        await vm.load(groupCode: "crew8f2a99", day: "2026-12-04")
        XCTAssertNil(vm.refreshError)
        XCTAssertNotNil(vm.lastRefreshedAt)

        let gameViewSource = try String(
            contentsOf: URL(fileURLWithPath: #filePath)
                .deletingLastPathComponent()
                .deletingLastPathComponent()
                .appendingPathComponent("Bain Luck/Views/DailyGameView12619.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(gameViewSource.contains(".refreshable {"))
        XCTAssertTrue(gameViewSource.contains("await reloadGroupBoardAndCrown(groupCode: activeGroupCode, day: effectiveGroupDay)"))
    }

    func testStepTimesSubmissionParityAndPiece6bChallengeGroupLifecycle() async throws {
        let editionJSON = """
        {
          "day": "2026-12-04",
          "today_day": "2026-12-04",
          "is_today": true,
          "edition_code": "4M",
          "frozen_at": "2026-12-04T08:00:00Z",
          "pack": {
            "id": "2026-12-04",
            "code": "4M",
            "asOf": "4:00 AM PT",
            "perRound": 1,
            "steps": [
              {"name": "Easy", "how": "Pick"},
              {"name": "Medium", "how": "Pick"},
              {"name": "Hard", "how": "Slide"}
            ],
            "coinTaps": [0, 0],
            "topics": ["Sports"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏒","prompt":"Card 1","short":"C1","context":"C","answer":24},
              {"id":"m1","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛳","prompt":"Card 2","short":"C2","context":"C","answer":15,"options":[7,15,28,42]},
              {"id":"h1","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏀","prompt":"Card 3","short":"C3","context":"C","answer":64}
            ]
          }
        }
        """
        let edition = try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(editionJSON.utf8))
        let suiteName = "Piece6b.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        let store = DailyGameGroupStore12619(defaults: defaults)
        let gameVM = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        await gameVM.load(restoreSavedCompletion: false)
        XCTAssertEqual(gameVM.phase, .betCheckGate)
        gameVM.selectBetCheck(.no)
        gameVM.beginCard1AfterBetCheck()

        // Card 1: correct after 4s
        gameVM.advanceClock(by: 4)
        gameVM.selectTapOption(0)
        gameVM.lockInCurrentAnswer()
        gameVM.advanceAfterReveal()
        gameVM.advanceToNextStep()

        // Card 2: past 30s stays answerable (`703: A`), records elapsed step time, wrong option scores 0 pts
        gameVM.advanceClock(by: 30)
        XCTAssertEqual(gameVM.phase, .playingCard)
        gameVM.selectTapOption(0)
        gameVM.lockInCurrentAnswer()
        gameVM.advanceAfterReveal()
        gameVM.advanceToNextStep()

        // Card 3: slider at 64 after 7s -> 20 pts
        gameVM.advanceClock(by: 7)
        gameVM.updateSliderGuess(64)
        gameVM.lockInCurrentAnswer()
        gameVM.advanceAfterReveal()
        if case .finished = gameVM.phase {} else {
            return XCTFail("Expected finished phase")
        }

        XCTAssertEqual(gameVM.submissionStepTimes, [4, 30, 7])
        let cleanAnswers = DailyGameScoring12619.submissionAnswers(pack: edition.pack, answers: gameVM.answers)
        XCTAssertEqual(cleanAnswers.count, 3)
        XCTAssertEqual(cleanAnswers[0], 0)
        XCTAssertNotEqual(cleanAnswers[1], 1) // wrong option so server scores 0 pts like timeout
        XCTAssertEqual(cleanAnswers[2], 64)
        let serverMirrorPoints = zip(edition.pack.cards, cleanAnswers).reduce(0) { $0 + DailyGameScoring12619.pointsFor($1.0, guess: $1.1) }
        XCTAssertEqual(serverMirrorPoints, gameVM.totalPoints)

        // First send creates kept group, saves cleaned name, posts once.
        var submittedCalls: [(String, DailyGameGroupEntrySubmission12619)] = []
        let boardVM = DailyGameGroupBoardViewModel12619(
            submitter: { code, submission in
                submittedCalls.append((code, submission))
                return DailyGameGroupBoardResponse12619(
                    day: submission.day ?? "2026-12-04",
                    editionCode: "4M",
                    groupCode: code,
                    entries: [
                        DailyGameGroupBoardEntry12619(
                            entryId: 10,
                            nickname: submission.nickname,
                            answers: submission.answers,
                            stepTimes: submission.stepTimes,
                            points: serverMirrorPoints,
                            totalTimeSeconds: submission.stepTimes.reduce(0, +)
                        ),
                        DailyGameGroupBoardEntry12619(entryId: 11, nickname: "Quinn", points: 10, totalTimeSeconds: 50),
                    ]
                )
            }
        )

        let first = await boardVM.prepareChallengeSend(
            dayPT: "2026-12-04",
            answers: cleanAnswers,
            stepTimes: gameVM.submissionStepTimes,
            incomingGroupCode: nil,
            boardName: "  Jordan   Example-Extra ",
            store: store,
            generator: { "crew8f2a99" }
        )
        XCTAssertEqual(first.groupCode, "crew8f2a99")
        XCTAssertTrue(first.posted)
        XCTAssertFalse(first.blockedByNameError)
        XCTAssertEqual(submittedCalls.count, 1)
        XCTAssertEqual(submittedCalls[0].1.nickname, "Jordan Examp")
        XCTAssertEqual(submittedCalls[0].1.stepTimes, [4, 30, 7])
        XCTAssertEqual(store.keptGroupCode, "crew8f2a99")
        XCTAssertEqual(store.boardName, "Jordan Examp")

        // Crown follows board name (not account name).
        if case .loaded(let loadedBoard) = boardVM.state {
            XCTAssertTrue(
                DailyGameGroupBoardLogic12619.isCurrentPlayerDayWinner(
                    entries: loadedBoard.entries,
                    playerNickname: store.boardName
                )
            )
            XCTAssertFalse(
                DailyGameGroupBoardLogic12619.isCurrentPlayerDayWinner(
                    entries: loadedBoard.entries,
                    playerNickname: "AccountName"
                )
            )
        } else {
            XCTFail("Expected loaded board after submit")
        }

        // Second send on the same day does NOT post again or create a second group.
        let second = await boardVM.prepareChallengeSend(
            dayPT: "2026-12-04",
            answers: cleanAnswers,
            stepTimes: gameVM.submissionStepTimes,
            incomingGroupCode: nil,
            boardName: "Jordan Examp",
            store: store,
            generator: { "shouldnotrun" }
        )
        XCTAssertEqual(second.groupCode, "crew8f2a99")
        XCTAssertTrue(second.posted)
        XCTAssertEqual(submittedCalls.count, 1)

        // Later day reuses the same kept group (`443: A`) and submits once for the new day.
        let nextDay = await boardVM.prepareChallengeSend(
            dayPT: "2026-12-05",
            answers: cleanAnswers,
            stepTimes: gameVM.submissionStepTimes,
            incomingGroupCode: nil,
            boardName: "Jordan Examp",
            store: store,
            generator: { "shouldnotrun" }
        )
        XCTAssertEqual(nextDay.groupCode, "crew8f2a99")
        XCTAssertTrue(nextDay.posted)
        XCTAssertEqual(submittedCalls.count, 2)
    }

    func testRefusedNameBlocksShareWhileNetworkFailureAllowsShareAndKeepsTryAgain() async {
        let suiteName = "Piece6bErrors.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let store = DailyGameGroupStore12619(defaults: defaults)
        enum FailureKind { case nicknameRefused, serverDown }
        var failure: FailureKind = .nicknameRefused

        let vm = DailyGameGroupBoardViewModel12619(
            submitter: { _, _ in
                switch failure {
                case .nicknameRefused:
                    throw APIError.httpError(
                        statusCode: 422,
                        body: #"{"detail":"Please pick another board name.","reason":"nickname_refused"}"#
                    )
                case .serverDown:
                    throw APIError.httpError(statusCode: 503, body: nil)
                }
            }
        )

        let refused = await vm.prepareChallengeSend(
            dayPT: "2026-12-04",
            answers: [0],
            stepTimes: [5],
            incomingGroupCode: "friendgroup1",
            boardName: "BadName",
            store: store
        )
        XCTAssertFalse(refused.posted)
        XCTAssertTrue(refused.blockedByNameError)
        XCTAssertNil(store.boardName, "A refused board name must not be saved locally before server acceptance")
        XCTAssertEqual(vm.submissionError, "Please pick another board name.")

        failure = .serverDown
        let offline = await vm.prepareChallengeSend(
            dayPT: "2026-12-04",
            answers: [0],
            stepTimes: [5],
            incomingGroupCode: "friendgroup1",
            boardName: "Sam",
            store: store
        )
        XCTAssertFalse(offline.posted)
        XCTAssertFalse(offline.blockedByNameError, "Non-name failures must still allow sharing and offer Try again")
        XCTAssertEqual(store.boardName, "Sam")
        XCTAssertEqual(offline.groupCode, "friendgroup1")
        XCTAssertEqual(vm.submissionError, "Could not add your score right now.")
    }

    func testTimedOutSliderSubmissionUsesEachPartsFarEndForZeroPoints() throws {
        let editionJSON = """
        {
          "day": "2026-12-04",
          "today_day": "2026-12-04",
          "is_today": true,
          "edition_code": "4M",
          "frozen_at": "2026-12-04T08:00:00Z",
          "pack": {
            "id": "2026-12-04",
            "code": "4M",
            "asOf": "4:00 AM PT",
            "perRound": 1,
            "steps": [
              {"name": "Easy", "how": "Slide"},
              {"name": "Medium", "how": "Slide"},
              {"name": "Hard", "how": "Slide"}
            ],
            "coinTaps": [0, 0],
            "topics": ["Sports"],
            "cards": [
              {
                "id": "duo-opposite",
                "kind": "duo",
                "flavor": "interval",
                "ours": false,
                "topic": "Sports",
                "emoji": "🏀",
                "prompt": "Opposite ends",
                "short": "Duo 1",
                "context": "C",
                "parts": [
                  {"label": "Home", "percent": 10, "answer": 10},
                  {"label": "Away", "percent": 90, "answer": 90}
                ]
              },
              {
                "id": "duo-same",
                "kind": "duo",
                "flavor": "interval",
                "ours": false,
                "topic": "Sports",
                "emoji": "🏈",
                "prompt": "Same end",
                "short": "Duo 2",
                "context": "C",
                "parts": [
                  {"label": "Home", "percent": 10, "answer": 10},
                  {"label": "Away", "percent": 20, "answer": 20}
                ]
              },
              {
                "id": "chance-high",
                "kind": "chance",
                "flavor": "straight",
                "ours": false,
                "topic": "Sports",
                "emoji": "⚽",
                "prompt": "Chance",
                "short": "Chance",
                "context": "C",
                "answer": 80
              }
            ]
          }
        }
        """
        let edition = try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(editionJSON.utf8))
        let submitted = DailyGameScoring12619.submissionAnswers(pack: edition.pack, answers: [nil, nil, nil])
        XCTAssertEqual(submitted.count, 3)

        XCTAssertEqual(
            submitted[0],
            100 * DailyGameScoring12619.duoBase + 0,
            "Opposite-end duo (10% / 90%) must send (100, 0) so each part scores 0 instead of 5"
        )
        XCTAssertEqual(
            DailyGameScoring12619.pointsFor(edition.pack.cards[0], guess: submitted[0]),
            0
        )

        XCTAssertEqual(
            submitted[1],
            100 * DailyGameScoring12619.duoBase + 100,
            "Same-end duo (10% / 20%) must send (100, 100) for 0 points"
        )
        XCTAssertEqual(
            DailyGameScoring12619.pointsFor(edition.pack.cards[1], guess: submitted[1]),
            0
        )

        XCTAssertEqual(submitted[2], 0)
        XCTAssertEqual(
            DailyGameScoring12619.pointsFor(edition.pack.cards[2], guess: submitted[2]),
            0
        )
    }

    @MainActor
    func testGroupBoardLoaderRequestsEditionDayWhenFinishedResultsAppear() async throws {
        let editionJSON = """
        {
          "day": "2026-12-03",
          "today_day": "2026-12-04",
          "is_today": false,
          "edition_code": "4M",
          "frozen_at": "2026-12-03T08:00:00Z",
          "pack": {
            "id": "2026-12-03",
            "code": "4M",
            "asOf": "4:00 AM PT",
            "perRound": 1,
            "steps": [{"name": "Easy", "how": "Pick"}],
            "coinTaps": [0],
            "topics": ["Sports"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏒","prompt":"Card 1","short":"C1","context":"C","answer":24}
            ]
          }
        }
        """
        let edition = try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(editionJSON.utf8))
        let suiteName = "Piece6bLoaderDay.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        let store = DailyGameGroupStore12619(defaults: defaults)
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-03",
                answers: [0],
                timedOutIndices: []
            )
        )

        var requestedBoards: [(String, String?)] = []
        let gameVM = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        await gameVM.load()

        let boardVM = DailyGameGroupBoardViewModel12619 { code, day in
            await MainActor.run { requestedBoards.append((code, day)) }
            return DailyGameGroupBoardResponse12619(
                day: day ?? "2026-12-03",
                editionCode: "4M",
                groupCode: code,
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 1, nickname: "Jordan", points: 10, totalTimeSeconds: 5),
                ]
            )
        }
        let view = DailyGameView12619(
            vm: gameVM,
            isSignedIn: true,
            playerName: "Jordan",
            groupCode: "crew8f2a99",
            groupBoardVM: boardVM,
            groupStore: store
        )
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let host = hostForMeasurement(view.frame(width: 390, height: 844), at: .large)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        for _ in 0..<25 where requestedBoards.isEmpty {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertEqual(requestedBoards.first?.0, "crew8f2a99")
        XCTAssertEqual(requestedBoards.first?.1, "2026-12-03")
    }

    /// Updated for `#15024` (688) / Call 184 (replacing Decision `654: B`'s pre-add deferral on Send challenge):
    /// opening `.finished` with no saved name auto-submits under `"Player XXXX"` with no tap,
    /// `Send challenge` opens the share sheet immediately, and tapping `Change name` saves `"River"`
    /// for subsequent boards without double-posting to today's already-submitted board.
    func testFirstChallengeSendOpensNameSheetThenShareSheetAndShowsBoard() async throws {
        let editionJSON = """
        {
          "day": "2026-12-04",
          "today_day": "2026-12-04",
          "is_today": true,
          "edition_code": "4M",
          "frozen_at": "2026-12-04T08:00:00Z",
          "pack": {
            "id": "2026-12-04",
            "code": "4M",
            "asOf": "4:00 AM PT",
            "perRound": 1,
            "steps": [{"name": "Easy", "how": "Pick"}],
            "coinTaps": [0],
            "topics": ["Sports"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏒","prompt":"Card 1","short":"C1","context":"C","answer":24}
            ]
          }
        }
        """
        let edition = try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(editionJSON.utf8))
        let suiteName = "Piece6bFirstSendFlow.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        let store = DailyGameGroupStore12619(defaults: defaults)
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-04",
                answers: [0],
                timedOutIndices: []
            )
        )

        let gameVM = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        await gameVM.load()

        var submitCount = 0
        var renameCalls = 0
        var submittedNicknames: [String] = []
        let boardSubmitter: DailyGameBoardAutoSenderCall211.Submitter = { code, submission in
            submitCount += 1
            submittedNicknames.append(submission.nickname)
            return DailyGameGroupBoardResponse12619(
                day: "2026-12-04",
                editionCode: "4M",
                groupCode: code,
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 1, nickname: submission.nickname, points: 10, totalTimeSeconds: 5),
                    DailyGameGroupBoardEntry12619(entryId: 2, nickname: "Quinn", points: 5, totalTimeSeconds: 9),
                ],
                entryId: 1,
                entryKey: "key-1"
            )
        }
        let boardVM = DailyGameGroupBoardViewModel12619(
            loader: { code, _ in
                DailyGameGroupBoardResponse12619(
                    day: "2026-12-04",
                    editionCode: "4M",
                    groupCode: code,
                    entries: [
                        DailyGameGroupBoardEntry12619(entryId: 1, nickname: submittedNicknames.first ?? "Player 1234", points: 10, totalTimeSeconds: 5),
                        DailyGameGroupBoardEntry12619(entryId: 2, nickname: "Quinn", points: 5, totalTimeSeconds: 9),
                    ],
                    entryId: 1,
                    entryKey: "key-1"
                )
            },
            submitter: boardSubmitter,
            renamer: { code, entryId, _, nickname in
                renameCalls += 1
                return DailyGameGroupBoardResponse12619(
                    day: "2026-12-04",
                    editionCode: "4M",
                    groupCode: code,
                    entries: [
                        DailyGameGroupBoardEntry12619(entryId: entryId, nickname: nickname, points: 10, totalTimeSeconds: 5),
                        DailyGameGroupBoardEntry12619(entryId: 2, nickname: "Quinn", points: 5, totalTimeSeconds: 9),
                    ],
                    entryId: entryId,
                    entryKey: "key-1"
                )
            }
        )
        let boardAutoSender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: boardSubmitter
        )

        let view = NavigationStack {
            DailyGameView12619(
                vm: gameVM,
                isSignedIn: true,
                playerName: nil,
                groupCode: nil,
                groupBoardVM: boardVM,
                groupStore: store,
                boardAutoSender: boardAutoSender
            )
        }
        .environment(\.colorScheme, .light)
        .environment(\.horizontalSizeClass, .compact)

        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(scenes.first { $0.activationState == .foregroundActive } ?? scenes.first)
        let previousKey = scene.windows.first { $0.isKeyWindow }
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let host = hostForMeasurement(view.frame(width: 390, height: 844), at: .large)
        host.overrideUserInterfaceStyle = .light
        let window = UIWindow(windowScene: scene)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            host.dismiss(animated: false)
            window.isHidden = true
            window.rootViewController = nil
            previousKey?.makeKey()
        }

        func pumpUntil(timeout: TimeInterval = 5, _ condition: () -> Bool) async -> Bool {
            let deadline = Date().addingTimeInterval(timeout)
            while Date() < deadline {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                if condition() { return true }
                try? await Task.sleep(nanoseconds: 50_000_000)
            }
            return condition()
        }

        // 1. Opening finished view auto-submits under "Player XXXX" with no extra tap.
        let autoAdded = await pumpUntil(timeout: 5) { submitCount == 1 }
        XCTAssertTrue(autoAdded, "Finishing Daily must auto-submit to the group board with no tap")
        XCTAssertTrue(submittedNicknames.first?.hasPrefix("Player ") == true)
        XCTAssertNil(store.boardName, "Default Player XXXX must leave explicit store.boardName unset until user renames")

        // 2. Tap "Send challenge" -> opens inline "What should we call you?" ask (#15642 Slice 4);
        // tapping "Skip" remembers answered once without saving a name and opens the share sheet.
        var sendControl: NSObject?
        let foundSend = await pumpUntil {
            sendControl = self.accessibilityElement(namedOrPrefixed: "dailyGame12619.challenge.send", in: host.view)
                ?? self.accessibilityElement(namedOrPrefixed: "Send challenge", in: host.view)
            return sendControl != nil
        }
        XCTAssertTrue(foundSend, "Send challenge button must render on finished view")
        XCTAssertTrue(try XCTUnwrap(sendControl).accessibilityActivate())

        var skipControl: NSObject?
        let openedSendNameAsk = await pumpUntil(timeout: 5) {
            skipControl = self.accessibilityElement(namedOrPrefixed: "dailyGame15642.sendName.skip", in: host.view)
                ?? self.accessibilityElement(namedOrPrefixed: DailyGameCopy12619.sendNameSkipCTA, in: host.view)
            return skipControl != nil
        }
        XCTAssertTrue(openedSendNameAsk, "First Send challenge tap when unnamed must open inline What should we call you? ask")
        XCTAssertNil(host.presentedViewController, "Share sheet must wait until Save and send or Skip is tapped")
        XCTAssertTrue(try XCTUnwrap(skipControl).accessibilityActivate())

        let openedShareSheet = await pumpUntil(timeout: 6) {
            guard let presented = host.presentedViewController else { return false }
            return self.containsActivityViewController(in: presented)
        }
        XCTAssertTrue(openedShareSheet, "Tapping Skip must present share sheet cleanly")
        XCTAssertNil(store.boardName, "Skipping the Send name ask must leave explicit store.boardName unset")
        XCTAssertTrue(store.hasAnsweredSendNameAsk, "Skipping must remember the Send name ask was answered")

        // 3. Dismiss share sheet, then rename inline via "You are on this group's board as ..." -> PATCH "River" without double-posting.
        host.dismiss(animated: true)
        let dismissedShare = await pumpUntil { host.presentedViewController == nil }
        XCTAssertTrue(dismissedShare)

        var textField: UITextField?
        let foundField = await pumpUntil(timeout: 5) {
            textField = self.firstTextField(id: "dailyGame15642.unnamedRename.input", in: host.view)
            return textField != nil
        }
        XCTAssertTrue(foundField, "Inline unnamed board rename input must render when still Player XXXX")
        let tf = try XCTUnwrap(textField)
        tf.becomeFirstResponder()
        RunLoop.main.run(until: Date().addingTimeInterval(0.05))
        tf.insertText("River")
        if tf.text != "River" {
            tf.text = "River"
            tf.sendActions(for: .editingChanged)
        }

        var saveControl: NSObject?
        let foundSave = await pumpUntil(timeout: 5) {
            saveControl = DailyGameAXTreeCall227.element(identifiedBy: "dailyGame15642.unnamedRename.save", in: host)
                ?? self.accessibilityElement(namedOrPrefixed: "dailyGame15642.unnamedRename.save", in: host.view)
                ?? DailyGameAXTreeCall227.element(in: host) { $0 == DailyGameCopy12619.boardRenameSaveCTA }
            guard let el = saveControl else { return false }
            return !el.accessibilityTraits.contains(.notEnabled)
        }
        XCTAssertTrue(foundSave)
        XCTAssertTrue(try XCTUnwrap(saveControl).accessibilityActivate())

        let savedRiver = await pumpUntil(timeout: 8) { store.boardName == "River" && renameCalls == 1 }
        XCTAssertTrue(savedRiver)
        XCTAssertEqual(submitCount, 1, "Saving a new name via PATCH must not post a duplicate entry today")
    }

    func testChangeNameSheetWarnsDisablesAndNeverSavesInvalidOrRefusedName15642() async throws {
        let editionJSON = """
        {
          "day": "2026-12-04",
          "today_day": "2026-12-04",
          "is_today": true,
          "edition_code": "4M",
          "frozen_at": "2026-12-04T08:00:00Z",
          "pack": {
            "id": "2026-12-04",
            "code": "4M",
            "asOf": "4:00 AM PT",
            "perRound": 1,
            "steps": [{"name": "Easy", "how": "Pick"}],
            "coinTaps": [0],
            "topics": ["Sports"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏒","prompt":"Card 1","short":"C1","context":"C","answer":24}
            ]
          }
        }
        """
        let edition = try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(editionJSON.utf8))
        let suiteName = "ChangeNameWarnGuard.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        let store = DailyGameGroupStore12619(defaults: defaults)
        store.saveBoardName("Maya")
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-04",
                answers: [0],
                timedOutIndices: []
            )
        )

        let gameVM = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        await gameVM.load()

        var submitCount = 0
        let boardSubmitter: DailyGameBoardAutoSenderCall211.Submitter = { code, submission in
            submitCount += 1
            return DailyGameGroupBoardResponse12619(
                day: "2026-12-04",
                editionCode: "4M",
                groupCode: code,
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 1, nickname: submission.nickname, points: 10, totalTimeSeconds: 5),
                    DailyGameGroupBoardEntry12619(entryId: 2, nickname: "Quinn", points: 5, totalTimeSeconds: 9),
                ],
                entryId: 1,
                entryKey: "key-1"
            )
        }
        let boardVM = DailyGameGroupBoardViewModel12619(
            loader: { code, _ in
                DailyGameGroupBoardResponse12619(
                    day: "2026-12-04",
                    editionCode: "4M",
                    groupCode: code,
                    entries: [
                        DailyGameGroupBoardEntry12619(entryId: 1, nickname: "Maya", points: 10, totalTimeSeconds: 5),
                        DailyGameGroupBoardEntry12619(entryId: 2, nickname: "Quinn", points: 5, totalTimeSeconds: 9),
                    ]
                )
            },
            submitter: boardSubmitter
        )
        let boardAutoSender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: boardSubmitter
        )

        let view = NavigationStack {
            DailyGameView12619(
                vm: gameVM,
                isSignedIn: true,
                playerName: nil,
                groupCode: nil,
                groupBoardVM: boardVM,
                groupStore: store,
                boardAutoSender: boardAutoSender
            )
        }
        .environment(\.colorScheme, .light)
        .environment(\.horizontalSizeClass, .compact)

        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(scenes.first { $0.activationState == .foregroundActive } ?? scenes.first)
        let previousKey = scene.windows.first { $0.isKeyWindow }
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let host = hostForMeasurement(view.frame(width: 390, height: 844), at: .large)
        host.overrideUserInterfaceStyle = .light
        let window = UIWindow(windowScene: scene)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            host.dismiss(animated: false)
            window.isHidden = true
            window.rootViewController = nil
            previousKey?.makeKey()
        }

        func pumpUntil(timeout: TimeInterval = 5, _ condition: () -> Bool) async -> Bool {
            let deadline = Date().addingTimeInterval(timeout)
            while Date() < deadline {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                if condition() { return true }
                try? await Task.sleep(nanoseconds: 50_000_000)
            }
            return condition()
        }

        let autoSubmitted = await pumpUntil(timeout: 5) { submitCount == 1 }
        XCTAssertTrue(autoSubmitted)

        // 1. Inline stand-in rename rejects invalid "Sam#": warning appears, Save is disabled, store remains nil.
        host.dismiss(animated: false)
        window.rootViewController = nil
        do {
            let standInDefaults = UserDefaults(suiteName: "InvalidInline.\(UUID().uuidString)")!
            let standInStore = DailyGameGroupStore12619(defaults: standInDefaults)
            let standInTracker = DailyGameReturnPing12619(defaults: standInDefaults, deliveryAllowed: { false })
            standInTracker.saveLocalCompletion(
                DailyGameReturnPing12619.CompletionSnapshot(dayPT: "2026-12-04", answers: [0], timedOutIndices: [])
            )
            let standInGameVM = DailyGameViewModel12619(loader: { edition }, tracker: standInTracker, runClockLoop: false)
            await standInGameVM.load()
            var standInSubmitted = false
            var currentNick = "Player 4821"
            let standInSubmitter: DailyGameBoardAutoSenderCall211.Submitter = { code, submission in
                standInSubmitted = true
                currentNick = submission.nickname
                return DailyGameGroupBoardResponse12619(
                    day: "2026-12-04",
                    editionCode: "4M",
                    groupCode: code,
                    entries: [DailyGameGroupBoardEntry12619(entryId: 1, nickname: currentNick, points: 10, totalTimeSeconds: 5)],
                    entryId: 1,
                    entryKey: "key-1"
                )
            }
            let standInBoardVM = DailyGameGroupBoardViewModel12619(
                loader: { code, _ in
                    DailyGameGroupBoardResponse12619(
                        day: "2026-12-04",
                        editionCode: "4M",
                        groupCode: code,
                        entries: [DailyGameGroupBoardEntry12619(entryId: 1, nickname: currentNick, points: 10, totalTimeSeconds: 5)],
                        entryId: 1,
                        entryKey: "key-1"
                    )
                },
                submitter: standInSubmitter
            )
            let standInPublicVM = DailyGamePublicBoardViewModel12619(
                loader: { day, page, pageSize, _ in
                    DailyGamePublicBoardResponse12619(
                        day: day ?? "2026-12-04",
                        editionCode: "4M",
                        totalCount: 0,
                        page: page,
                        pageSize: pageSize,
                        totalPages: 1,
                        entries: [],
                        me: nil
                    )
                }
            )
            let standInBounds = CGRect(x: 0, y: 0, width: 390, height: 2400)
            let standInHost = hostForMeasurement(
                NavigationStack {
                    DailyGameView12619(
                        vm: standInGameVM,
                        isSignedIn: true,
                        playerName: nil,
                        groupCode: nil,
                        groupBoardVM: standInBoardVM,
                        groupStore: standInStore,
                        publicBoardVM: standInPublicVM,
                        boardAutoSender: DailyGameBoardAutoSenderCall211(
                            store: standInStore,
                            tracker: standInTracker,
                            submitter: standInSubmitter,
                            playerNumberGenerator: { 4821 }
                        )
                    )
                }
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact)
                .frame(width: 390, height: 2400, alignment: .top),
                at: .large
            )
            standInHost.safeAreaRegions = []
            standInHost.overrideUserInterfaceStyle = .light
            standInHost.traitOverrides.horizontalSizeClass = .compact
            window.frame = standInBounds
            window.overrideUserInterfaceStyle = .light
            window.rootViewController = standInHost
            window.makeKeyAndVisible()
            standInHost.view.frame = standInBounds
            standInHost.view.setNeedsLayout()
            standInHost.view.layoutIfNeeded()
            var field: UITextField?
            var latestStrings = ""
            let fieldDeadline = Date().addingTimeInterval(6)
            while Date() < fieldDeadline {
                standInHost.view.setNeedsLayout()
                standInHost.view.layoutIfNeeded()
                latestStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: standInHost).joined(separator: " | ")
                field = self.firstTextField(id: "dailyGame15642.unnamedRename.input", in: standInHost.view)
                if standInSubmitted && latestStrings.contains("You are on this group's board as") && field != nil { break }
                await Task.yield()
                try? await Task.sleep(for: .milliseconds(50))
            }
            XCTAssertTrue(standInSubmitted, "Expected stand-in board entry to auto-submit; strings=\(latestStrings)")
            let tf = try XCTUnwrap(field, "Expected inline rename UITextField; strings=\(latestStrings)")
            tf.becomeFirstResponder()
            RunLoop.main.run(until: Date().addingTimeInterval(0.05))
            tf.text = ""
            tf.sendActions(for: .editingChanged)
            tf.insertText("Sam#")
            if tf.text != "Sam#" {
                tf.text = "Sam#"
                tf.sendActions(for: .editingChanged)
            }
            standInHost.view.setNeedsLayout()
            standInHost.view.layoutIfNeeded()

            var warningShown = false
            var warnStrings = ""
            let warnDeadline = Date().addingTimeInterval(5)
            while Date() < warnDeadline {
                standInHost.view.setNeedsLayout()
                standInHost.view.layoutIfNeeded()
                warnStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: standInHost).joined(separator: " | ")
                if warnStrings.contains(DailyGameCopy12619.sendNameInvalidError) {
                    warningShown = true
                    break
                }
                await Task.yield()
                try? await Task.sleep(for: .milliseconds(40))
            }
            XCTAssertTrue(warningShown, "Invalid character warning must show in inline rename card; tf=\(tf.text ?? "<nil>"); strings=\(warnStrings)")
            let saveEl = DailyGameAXTreeCall227.element(identifiedBy: "dailyGame15642.unnamedRename.save", in: standInHost)
                ?? DailyGameAXTreeCall227.element(in: standInHost) { $0 == DailyGameCopy12619.boardRenameSaveCTA }
            XCTAssertTrue(try XCTUnwrap(saveEl).accessibilityTraits.contains(.notEnabled), "Save button must stay disabled when warning is shown")
            XCTAssertNil(standInStore.boardName, "Warned-against name must never persist")
            tf.resignFirstResponder()
        }
        store.saveBoardName("Maya")

        // 2. Store + ViewModel guards: invalid chars and HTTP 422 refusals never persist locally.
        XCTAssertNil(store.saveBoardName("Sam#"))
        XCTAssertEqual(store.boardName, "Maya")

        var addCalls = 0
        let refusedVM = DailyGameGroupBoardViewModel12619(
            submitter: { _, _ in
                addCalls += 1
                throw APIError.httpError(
                    statusCode: 422,
                    body: #"{"detail":"Please choose another name.","reason":"nickname_refused"}"#
                )
            },
            renamer: { _, _, _, _ in
                throw APIError.httpError(
                    statusCode: 422,
                    body: #"{"detail":"Please choose another name.","reason":"nickname_refused"}"#
                )
            }
        )
        let badCharAdd = await refusedVM.addScoreToBoard(
            dayPT: "2026-12-04",
            answers: [0],
            stepTimes: [5],
            groupCode: "grp98765",
            boardName: "Sam#",
            store: store
        )
        XCTAssertFalse(badCharAdd.posted)
        XCTAssertTrue(badCharAdd.blockedByNameError)
        XCTAssertEqual(addCalls, 0)
        XCTAssertEqual(store.boardName, "Maya")

        let refusedAdd = await refusedVM.addScoreToBoard(
            dayPT: "2026-12-04",
            answers: [0],
            stepTimes: [5],
            groupCode: "grp98765",
            boardName: "BlockedAlias",
            store: store
        )
        XCTAssertFalse(refusedAdd.posted)
        XCTAssertTrue(refusedAdd.blockedByNameError)
        XCTAssertEqual(refusedVM.submissionError, "Please choose another name.")
        XCTAssertEqual(store.boardName, "Maya")

        store.recordSubmitted(groupCode: "grp98765", dayPT: "2026-12-04", nickname: "Maya", entryId: 10, entryKey: "k10")
        let refusedRename = await refusedVM.commitSendName15642(
            dayPT: "2026-12-04",
            answers: [0],
            stepTimes: [5],
            incomingGroupCode: "grp98765",
            rawName: "BlockedAlias",
            store: store
        )
        XCTAssertFalse(refusedRename.posted)
        XCTAssertTrue(refusedRename.blockedByNameError)
        XCTAssertEqual(refusedVM.submissionError, "Please choose another name.")
        XCTAssertEqual(store.boardName, "Maya")
        XCTAssertFalse(store.hasAnsweredSendNameAsk)

        // 3. Non-name 422 and non-refusal failures show the safe non-name message and save nothing locally.
        let nonName422VM = DailyGameGroupBoardViewModel12619(
            submitter: { _, _ in
                throw APIError.httpError(statusCode: 422, body: #"{"detail":"Invalid answer count."}"#)
            },
            renamer: { _, _, _, _ in
                throw APIError.httpError(statusCode: 422, body: #"{"detail":"Invalid entry key."}"#)
            }
        )
        let nonNameAdd = await nonName422VM.addScoreToBoard(
            dayPT: "2026-12-04",
            answers: [0],
            stepTimes: [5],
            groupCode: "grp54321",
            boardName: "Morgan",
            store: store
        )
        XCTAssertFalse(nonNameAdd.posted)
        XCTAssertFalse(nonNameAdd.blockedByNameError, "Non-name 422 must not flag nickname refusal")
        XCTAssertEqual(nonName422VM.submissionError, "Could not add your score right now.")
        XCTAssertEqual(store.boardName, "Maya")

        let nonNameRename = await nonName422VM.commitSendName15642(
            dayPT: "2026-12-04",
            answers: [0],
            stepTimes: [5],
            incomingGroupCode: "grp98765",
            rawName: "Morgan",
            store: store
        )
        XCTAssertFalse(nonNameRename.posted)
        XCTAssertFalse(nonNameRename.blockedByNameError, "Non-name 422 rename must not flag nickname refusal")
        XCTAssertEqual(nonName422VM.submissionError, "Could not update your name right now.")
        XCTAssertEqual(store.boardName, "Maya")
        XCTAssertFalse(store.hasAnsweredSendNameAsk)

        let offlineRenameVM = DailyGameGroupBoardViewModel12619(
            renamer: { _, _, _, _ in
                throw APIError.httpError(statusCode: 503, body: nil)
            }
        )
        let offlineRename = await offlineRenameVM.commitSendName15642(
            dayPT: "2026-12-04",
            answers: [0],
            stepTimes: [5],
            incomingGroupCode: "grp98765",
            rawName: "Morgan",
            store: store
        )
        XCTAssertFalse(offlineRename.posted)
        XCTAssertFalse(offlineRename.blockedByNameError)
        XCTAssertEqual(offlineRenameVM.submissionError, "Could not update your name right now.")
        XCTAssertEqual(store.boardName, "Maya")
        XCTAssertFalse(store.hasAnsweredSendNameAsk)
    }

    func testEntryIdIdentifiesOwnRowAndDayWinnerAfterNameChange() async throws {
        let suite = "entryId15330.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }

        let store = DailyGameGroupStore12619(defaults: defaults)
        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        tracker.saveLocalCompletion(.init(
            dayPT: "2026-12-07",
            answers: Array(repeating: 0, count: 15),
            timedOutIndices: [],
            stepTimes: [5, 5, 5]
        ))

        let ownEntry = DailyGameGroupBoardEntry12619(entryId: 402, nickname: "Sam", points: 120, totalTimeSeconds: 45)
        let rivalNamedJordan = DailyGameGroupBoardEntry12619(entryId: 405, nickname: "Jordan", points: 100, totalTimeSeconds: 50)
        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: { code, _ in
                DailyGameGroupBoardResponse12619(
                    day: "2026-12-07",
                    editionCode: "ED-TEST",
                    groupCode: code,
                    entries: [ownEntry, rivalNamedJordan]
                )
            }
        )
        store.saveBoardName("Sam")
        let outcome = await sender.sendFinishedGame(dayPT: "2026-12-07", answers: [0], stepTimes: [5, 5, 5], incomingGroupCode: "crew8f2a99")
        guard case .sent(let sentCode, _, let sentEntryId) = outcome else {
            return XCTFail("Expected .sent outcome")
        }
        XCTAssertEqual(sentCode, "crew8f2a99")
        XCTAssertEqual(sentEntryId, 402)
        XCTAssertEqual(store.submittedEntryId(groupCode: "crew8f2a99", dayPT: "2026-12-07"), 402)

        // Player renames local boardName to collide with another entry's nickname.
        store.saveBoardName("Jordan")
        XCTAssertEqual(store.submittedEntryId(groupCode: "crew8f2a99", dayPT: "2026-12-07"), 402)

        let storedId = store.submittedEntryId(groupCode: "crew8f2a99", dayPT: "2026-12-07")
        let rows = DailyGameGroupBoardLogic12619.annotatedRows(
            from: [ownEntry, rivalNamedJordan],
            currentPlayerEntryId: storedId,
            currentPlayerNickname: store.boardName,
            senderNickname: nil
        )
        XCTAssertEqual(rows.first(where: { $0.ranked.entry.entryId == 402 })?.isSelf, true)
        XCTAssertEqual(rows.first(where: { $0.ranked.entry.entryId == 405 })?.isSelf, false)

        XCTAssertTrue(
            DailyGameGroupBoardLogic12619.isCurrentPlayerDayWinner(
                entries: [ownEntry, rivalNamedJordan],
                currentPlayerEntryId: storedId,
                playerNickname: "Jordan"
            )
        )
        XCTAssertFalse(
            DailyGameGroupBoardLogic12619.isCurrentPlayerDayWinner(
                entries: [ownEntry, rivalNamedJordan],
                currentPlayerEntryId: 999,
                playerNickname: "Sam"
            )
        )

        #if os(iOS)
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let publicBoard = DailyGamePublicBoardResponse12619(
            day: "2026-12-07",
            editionCode: "ED-TEST",
            totalCount: 2,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [
                DailyGamePublicBoardEntry12619(entryId: 405, rank: 1, nickname: "Jordan", points: 130, totalTimeSeconds: 40),
                DailyGamePublicBoardEntry12619(entryId: 402, rank: 2, nickname: "Quiet Heron", points: 120, totalTimeSeconds: 45),
            ],
            me: nil
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in publicBoard })
        await pubVM.load(day: "2026-12-07", page: 1, entryId: storedId)

        let card = DailyGamePublicBoardCard12619(
            vm: pubVM,
            currentPlayerEntryId: storedId,
            onPageChange: { _ in },
            onRetry: {}
        )
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(scenes.first { $0.activationState == .foregroundActive } ?? scenes.first)
        let previousKey = scene.windows.first { $0.isKeyWindow }
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 640)
        let host = hostForMeasurement(
            card.padding().background(DS.surface).frame(width: 390, height: 640),
            at: .large
        )
        let window = UIWindow(windowScene: scene)
        window.frame = bounds
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
            previousKey?.makeKey()
        }
        let deadline = Date().addingTimeInterval(3)
        var foundYou = false
        while Date() < deadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
            if DailyGameAXTreeCall227.strings(in: host).contains(where: { $0 == "You" }) {
                foundYou = true
                break
            }
        }
        XCTAssertTrue(foundYou)
        let allStrings = DailyGameAXTreeCall227.strings(in: host)
        let flat = allStrings.joined(separator: " | ")
        XCTAssertFalse(flat.contains("Quiet Heron"), "Reader's own row must read 'You', never assigned nickname: \(flat)")
        XCTAssertTrue(flat.contains("You"), "Own row matched by entry_id must retain You even when nickname is an assigned name: \(flat)")
        let menuStrings = allStrings.filter { $0 == "More row actions" }
        XCTAssertEqual(menuStrings.count, 1, "Only the non-self row (Jordan) may render Report menu: \(allStrings)")
        if let menuEl = DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0 == "More row actions" }),
           let jordanEl = DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0.contains("Jordan") }),
           let selfEl = DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0 == "You" }) {
            XCTAssertLessThan(
                abs(menuEl.accessibilityFrame.midY - jordanEl.accessibilityFrame.midY),
                abs(menuEl.accessibilityFrame.midY - selfEl.accessibilityFrame.midY),
                "Report control must sit on rival row 405 (Jordan), never on own row 402 (You)"
            )
        } else {
            XCTFail("Expected Jordan, You, and one Report menu control in rendered public board: \(allStrings)")
        }
        #endif
    }
}
