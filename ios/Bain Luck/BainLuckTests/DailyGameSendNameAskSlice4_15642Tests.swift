import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Guards `#15642` Slice 4 ("Name asked once at Send", `Call 186`, `Call 312` item 2):
/// - Signed-in account given names are never saved or sent until the player taps Send & confirms.
/// - `entry_key` from `POST /api/guess/groups/{code}/entries` is persisted and used by `PATCH` when
///   renaming an already-submitted stand-in (`"Player XXXX"`).
/// - `"What should we call you?"` renders cleanly at 390pt light + AX5 with `>= 44pt` tap targets.
@MainActor
final class DailyGameSendNameAskSlice4_15642Tests: XCTestCase {

    func testEntryKeyDecodedAndPatchedOnCommitSendNameAndCall186Holds() async throws {
        let suite = "Slice4SendName.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        let store = DailyGameGroupStore12619(defaults: defaults)
        let signedInGivenName = DailyGameChallengeLink639A.givenName(from: "Jordan Lee")
        XCTAssertEqual(signedInGivenName, "Jordan")

        // Call 186 before tapping Send: account name is never stored automatically.
        XCTAssertNil(store.boardName)
        XCTAssertFalse(store.hasExplicitBoardName)
        XCTAssertFalse(store.hasAnsweredSendNameAsk)
        let standIn = store.effectiveBoardName(generator: { 4821 })
        XCTAssertEqual(standIn, "Player 4821")

        let initialJSON = Data(#"""
        {
          "day": "2024-01-15",
          "edition_code": "s4a",
          "group_code": "grp12345",
          "entry_id": 201,
          "entry_key": "key-201-secret-token",
          "entries": [
            {
              "day": "2024-01-15",
              "entry_id": 201,
              "nickname": "Player 4821",
              "answers": [10, 20, 30],
              "step_times": [5, 5, 5],
              "points": 225,
              "step_points": [75, 75, 75],
              "step_labels": ["5/5", "5/5", "5/5"],
              "total_time_seconds": 15
            }
          ]
        }
        """#.utf8)
        let decodedPost = try JSONDecoder().decode(DailyGameGroupBoardResponse12619.self, from: initialJSON)
        XCTAssertEqual(decodedPost.entryId, 201)
        XCTAssertEqual(decodedPost.entryKey, "key-201-secret-token")

        final class CapturedPatch: @unchecked Sendable {
            var calls: [(group: String, entryId: Int, entryKey: String, nickname: String)] = []
        }
        let captured = CapturedPatch()

        let autoSender = DailyGameBoardAutoSenderCall211(
            store: store,
            submitter: { _, _ in decodedPost },
            codeGenerator: { "grp12345" },
            playerNumberGenerator: { 4821 }
        )
        let autoOutcome = await autoSender.sendFinishedGame(
            dayPT: "2024-01-15",
            answers: [10, 20, 30],
            stepTimes: [5, 5, 5],
            incomingGroupCode: "grp12345"
        )
        XCTAssertEqual(autoOutcome, .sent(groupCode: "grp12345", nickname: "Player 4821", entryId: 201))
        XCTAssertEqual(store.submittedEntryId(groupCode: "grp12345", dayPT: "2024-01-15"), 201)
        XCTAssertEqual(store.submittedEntryKey(groupCode: "grp12345", dayPT: "2024-01-15"), "key-201-secret-token")
        XCTAssertNil(store.boardName)

        let vm = DailyGameGroupBoardViewModel12619(
            renamer: { code, entryId, entryKey, nickname in
                captured.calls.append((code, entryId, entryKey, nickname))
                return DailyGameGroupBoardResponse12619(
                    day: "2024-01-15",
                    editionCode: "s4a",
                    groupCode: code,
                    entries: [
                        DailyGameGroupBoardEntry12619(
                            entryId: entryId,
                            nickname: nickname,
                            answers: [10, 20, 30],
                            stepTimes: [5, 5, 5],
                            points: 225,
                            stepPoints: [75, 75, 75],
                            totalTimeSeconds: 15
                        )
                    ]
                )
            }
        )

        // Invalid nickname rejected cleanly without saving or marking answered
        let invalidResult = await vm.commitSendName15642(
            dayPT: "2024-01-15",
            answers: [10, 20, 30],
            stepTimes: [5, 5, 5],
            incomingGroupCode: "grp12345",
            rawName: "!!!",
            store: store
        )
        XCTAssertTrue(invalidResult.blockedByNameError)
        XCTAssertFalse(store.hasAnsweredSendNameAsk)
        XCTAssertTrue(captured.calls.isEmpty)

        // Valid nickname patches the existing group entry using entry_key
        let validResult = await vm.commitSendName15642(
            dayPT: "2024-01-15",
            answers: [10, 20, 30],
            stepTimes: [5, 5, 5],
            incomingGroupCode: "grp12345",
            rawName: "Maya",
            store: store
        )
        XCTAssertFalse(validResult.blockedByNameError)
        XCTAssertTrue(validResult.posted)
        XCTAssertEqual(validResult.nickname, "Maya")
        XCTAssertEqual(store.boardName, "Maya")
        XCTAssertEqual(store.submittedNickname(groupCode: "grp12345", dayPT: "2024-01-15"), "Maya")
        XCTAssertTrue(store.hasAnsweredSendNameAsk)
        XCTAssertEqual(captured.calls.count, 1)
        XCTAssertEqual(captured.calls[0].group, "grp12345")
        XCTAssertEqual(captured.calls[0].entryId, 201)
        XCTAssertEqual(captured.calls[0].entryKey, "key-201-secret-token")
        XCTAssertEqual(captured.calls[0].nickname, "Maya")

        let shareURL = DailyGameChallengeLink639A.buildURL(
            score: 225,
            maxScore: 300,
            playerName: validResult.nickname,
            day: "2024-01-15",
            groupCode: "grp12345"
        )
        let components = URLComponents(url: shareURL, resolvingAgainstBaseURL: false)
        let nItem = components?.queryItems?.first { (item: URLQueryItem) in item.name == "n" }
        XCTAssertEqual(nItem?.value, "Maya")
    }

    func testSkipAndCall312PrefillLeaveAccountNameUnsavedWhenSkipped() {
        let suite = "Slice4Skip.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        let store = DailyGameGroupStore12619(defaults: defaults)
        // Prefill is populated ONLY when opening on tap, never stored in boardName.
        let prefill = store.prefilledChangeName(signedInGivenName: "Jordan")
        XCTAssertEqual(prefill, "Jordan")
        XCTAssertNil(store.boardName)

        // Simulating tapping Skip:
        store.markSendNameAskAnswered()
        XCTAssertTrue(store.hasAnsweredSendNameAsk)
        XCTAssertNil(store.boardName)
        XCTAssertFalse(store.hasExplicitBoardName)
    }

    func testSendNameAskRendersAt390EmptyPrefilledAndAX5WithoutTruncation() throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let copyStrings = [
            DailyGameCopy12619.sendNameHeading,
            DailyGameCopy12619.sendNameBody,
            DailyGameCopy12619.sendNameSaveCTA,
            DailyGameCopy12619.sendNameSkipCTA,
            DailyGameCopy12619.sendNameInvalidError,
        ]
        for str in copyStrings {
            XCTAssertFalse(str.contains("\u{2014}") || str.contains("\u{2013}") || str.contains("--"), "Long dash in: \(str)")
            let lower = str.lowercased()
            for banned in ["bet", "bets", "betting", "wager", "wagers", "sportsbook", "bookmaker", "oddsmaker", "odds"] {
                XCTAssertFalse(lower.range(of: "\\b\(banned)\\b", options: .regularExpression) != nil, "Banned word \(banned) in: \(str)")
            }
        }

        // 1. Empty state
        let emptyRendered = try Self.renderCard(draft: "", width: 390, height: 280, dynamicType: .large, fileName: "slice4-name-ask-390.png") { host in
            let saveEl = try XCTUnwrap(Self.waitForInteractiveElement(identifiedBy: "dailyGame15642.sendName.save", matchingLabelContains: DailyGameCopy12619.sendNameSaveCTA, in: host))
            let skipEl = try XCTUnwrap(Self.waitForInteractiveElement(identifiedBy: "dailyGame15642.sendName.skip", matchingLabelContains: DailyGameCopy12619.sendNameSkipCTA, in: host))
            XCTAssertGreaterThanOrEqual(saveEl.accessibilityFrame.height, 44.0)
            XCTAssertGreaterThanOrEqual(skipEl.accessibilityFrame.height, 44.0)
        }
        let emptyJoined = emptyRendered.strings.joined(separator: " | ")
        XCTAssertTrue(emptyJoined.contains(DailyGameCopy12619.sendNameHeading), emptyJoined)
        XCTAssertTrue(emptyJoined.contains(DailyGameCopy12619.sendNameSaveCTA), emptyJoined)
        XCTAssertTrue(emptyJoined.contains(DailyGameCopy12619.sendNameSkipCTA), emptyJoined)

        // 2. Prefilled state (Maya)
        let filledRendered = try Self.renderCard(draft: "Maya", width: 390, height: 280, dynamicType: .large, fileName: "slice4-name-filled-390.png")
        let filledJoined = filledRendered.strings.joined(separator: " | ")
        XCTAssertTrue(filledJoined.contains("Maya"), filledJoined)

        // 3. AX5 non-truncation
        _ = try Self.renderCard(draft: "Maya", width: 390, height: 480, dynamicType: .accessibility5, fileName: nil)
    }

    // MARK: - Render Helper

    private struct CardHarness: View {
        @State var draft: String

        var body: some View {
            VStack(alignment: .leading, spacing: 8) {
                Text(DailyGameCopy12619.challengeHeading(score: 72))
                    .font(.headline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                DailyGameSendNameAskCard15642(
                    draft: $draft,
                    isBusy: false,
                    serverError: nil,
                    onClearError: {},
                    onSaveAndSend: {},
                    onSkip: {}
                )
            }
            .padding(14)
            .background(DS.cardBg)
            .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).stroke(DS.border, lineWidth: 1))
            .padding(16)
            .background(DS.surface)
        }
    }

    private static func renderCard(
        draft: String,
        width: CGFloat,
        height: CGFloat,
        dynamicType: DynamicTypeSize,
        fileName: String?,
        afterMount: ((UIViewController) throws -> Void)? = nil
    ) throws -> (host: UIViewController, strings: [String]) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let wrapped = CardHarness(draft: draft)
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.dynamicTypeSize, dynamicType)
            .frame(width: width, height: height, alignment: .top)
            .background(DS.surface)
        let host = hostForMeasurement(wrapped, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = dynamicType == .accessibility5
            ? .accessibilityExtraExtraExtraLarge
            : .large

        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(scenes.first { $0.activationState == .foregroundActive } ?? scenes.first)
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: width, height: height)
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        host.view.frame = window.bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2
        let img = UIGraphicsImageRenderer(size: CGSize(width: width, height: height), format: fmt).image { ctx in
            UIColor.white.setFill()
            ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
            if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                window.layer.render(in: ctx.cgContext)
            }
        }
        if let fileName,
           let outRaw = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_SAVE_15642_SLICE4_RENDERS_DIR"]
            ?? ProcessInfo.processInfo.environment["BL_SAVE_15642_SLICE4_RENDERS_DIR"],
           !outRaw.isEmpty {
            let dir = URL(fileURLWithPath: outRaw, isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try XCTUnwrap(img.pngData()).write(to: dir.appendingPathComponent(fileName))
        }
        let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
        XCTAssertTrue(ellipses.isEmpty, "Unexpected truncation in \(fileName ?? "card"): \(ellipses)")
        try afterMount?(host)
        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        return (host, strings)
    }

    private static func waitForInteractiveElement(
        identifiedBy identifier: String,
        matchingLabelContains token: String,
        in host: UIViewController,
        timeout: TimeInterval = 1.0
    ) -> NSObject? {
        let deadline = Date().addingTimeInterval(timeout)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            if let found = DailyGameAXTreeCall227.element(identifiedBy: identifier, in: host)
                ?? findInteractiveElement(matchingLabelContains: token, in: host) {
                return found
            }
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        } while Date() < deadline
        return DailyGameAXTreeCall227.element(identifiedBy: identifier, in: host)
            ?? findInteractiveElement(matchingLabelContains: token, in: host)
    }

    private static func findInteractiveElement(matchingLabelContains token: String, in root: NSObject) -> NSObject? {
        if let label = root.accessibilityLabel,
           label.localizedCaseInsensitiveContains(token),
           (root.accessibilityTraits.contains(.button) || root.accessibilityTraits.contains(.link)) {
            return root
        }
        for child in DailyGameAXTreeCall227.children(of: root) {
            if let found = findInteractiveElement(matchingLabelContains: token, in: child) {
                return found
            }
        }
        return nil
    }
}
