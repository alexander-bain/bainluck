import Foundation
import XCTest
@testable import Bain_Luck

/// `#14566` (`608: A`) — Door `S` anonymous funnel step counter contract, isolation, deduplication, and coalescing.
final class AnonymousFunnelCounts608ATests: XCTestCase {
    private var isolatedDefaults: UserDefaults!
    private var suiteName: String!

    override func setUp() {
        super.setUp()
        suiteName = "AnonymousFunnelCounts608ATests.\(UUID().uuidString)"
        isolatedDefaults = UserDefaults(suiteName: suiteName)
        isolatedDefaults.removePersistentDomain(forName: suiteName)
    }

    override func tearDown() {
        isolatedDefaults.removePersistentDomain(forName: suiteName)
        isolatedDefaults = nil
        super.tearDown()
    }

    func testClosedStepNamesMatchServerContractAndDoorIsAlwaysS() {
        let expected: Set<String> = [
            "arrived",
            "first_card_answered",
            "easy_finished",
            "all_fifteen_finished",
            "market_tap_through",
            "first_follow",
            "reminder_yes",
            "reminder_no",
            "account_yes",
            "account_no",
            "invite_sent",
            "opened_next_day",
            "opened_within_week",
            "d1_back_yes",
            "d1_back_maybe",
            "d1_back_no",
        ]
        XCTAssertEqual(Set(AnonymousFunnelStep608A.allCases.map(\.rawValue)), expected)
        XCTAssertEqual(AnonymousFunnelCounts608A.appDoor, "S")
        XCTAssertEqual(
            AnonymousFunnelCounts608A.endpointURL.absoluteString,
            "https://api.bainluck.com/api/funnel/count"
        )

        let fixedNow = ISO8601DateFormatter().date(from: "2026-12-05T18:00:00Z")!
        for (choice, expectedRaw) in [
            (DailyGameBackTomorrowChoice12619.yes, "d1_back_yes"),
            (.maybe, "d1_back_maybe"),
            (.no, "d1_back_no"),
        ] {
            let defaultsSuite = "BackTomorrowStep.\(UUID().uuidString)"
            let d = UserDefaults(suiteName: defaultsSuite)!
            d.removePersistentDomain(forName: defaultsSuite)
            defer { d.removePersistentDomain(forName: defaultsSuite) }
            var seenSteps: [String] = []
            let svc = AnonymousFunnelCounts608A(
                defaults: d,
                now: { fixedNow },
                appVersionProvider: { "1.1.0" },
                deliveryAllowed: { true },
                sender: { body, _, completion in
                    if let obj = try? JSONSerialization.jsonObject(with: body) as? [String: Any],
                       let step = obj["step"] as? String {
                        seenSteps.append(step)
                    }
                    completion(true)
                }
            )
            svc.recordBackTomorrowChoice(choice)
            XCTAssertEqual(seenSteps, [expectedRaw])
        }
    }

    func testSingleAndBatchedPayloadsCarryOnlyClosedAllowedKeysAndNeverForbiddenFields() throws {
        var capturedBodies: [Data] = []
        let fixedNow = ISO8601DateFormatter().date(from: "2026-12-04T09:00:00Z")! // 2026-12-04 01:00 PT
        let service = AnonymousFunnelCounts608A(
            defaults: isolatedDefaults,
            now: { fixedNow },
            appVersionProvider: { "1.0.10" },
            deliveryAllowed: { true },
            sender: { body, _, completion in
                capturedBodies.append(body)
                completion(true)
            }
        )

        service.handleAppLaunch()
        XCTAssertEqual(capturedBodies.count, 1)

        let singleObj = try XCTUnwrap(
            JSONSerialization.jsonObject(with: capturedBodies[0]) as? [String: Any]
        )
        XCTAssertEqual(Set(singleObj.keys), AnonymousFunnelCounts608A.allowedPayloadKeys)
        XCTAssertEqual(singleObj["step"] as? String, "arrived")
        XCTAssertEqual(singleObj["door"] as? String, "S")
        XCTAssertEqual(singleObj["day_pt"] as? String, "2026-12-04")
        XCTAssertEqual(singleObj["app_version"] as? String, "1.0.10")
        XCTAssertEqual(singleObj["count"] as? Int, 1)

        // Coalesce multiple steps into one batch envelope (`{"items": [...]}`).
        service.recordFirstFollow()
        service.recordMarketTapThrough()
        service.flush()

        XCTAssertEqual(capturedBodies.count, 2)
        let batchObj = try XCTUnwrap(
            JSONSerialization.jsonObject(with: capturedBodies[1]) as? [String: Any]
        )
        XCTAssertEqual(Set(batchObj.keys), ["items"])
        let items = try XCTUnwrap(batchObj["items"] as? [[String: Any]])
        XCTAssertEqual(items.count, 2)

        let forbiddenKeys: Set<String> = [
            "user_id", "userId", "device_id", "deviceId", "session_id", "sessionId",
            "x-session-id", "card_id", "cardId", "answer", "email", "token",
            "authorization", "idfa", "idfv", "ip",
        ]
        for item in items {
            XCTAssertEqual(Set(item.keys), AnonymousFunnelCounts608A.allowedPayloadKeys)
            XCTAssertEqual(item["door"] as? String, "S")
            XCTAssertEqual(item["count"] as? Int, 1)
            XCTAssertTrue(Set(item.keys).isDisjoint(with: forbiddenKeys))
        }
        XCTAssertEqual(Set(items.compactMap { $0["step"] as? String }), ["market_tap_through", "first_follow"])
    }

    func testEachStepEmitsAtMostOncePerInstall() throws {
        var sentSteps: [String] = []
        let day1 = ISO8601DateFormatter().date(from: "2026-12-04T09:00:00Z")!
        let day2 = ISO8601DateFormatter().date(from: "2026-12-05T09:00:00Z")!
        let service = AnonymousFunnelCounts608A(
            defaults: isolatedDefaults,
            now: { day1 },
            appVersionProvider: { "1.0.10" },
            deliveryAllowed: { true },
            sender: { body, _, completion in
                let obj = try? JSONSerialization.jsonObject(with: body) as? [String: Any]
                if let items = obj?["items"] as? [[String: Any]] {
                    sentSteps.append(contentsOf: items.compactMap { $0["step"] as? String })
                } else if let step = obj?["step"] as? String {
                    sentSteps.append(step)
                }
                completion(true)
            }
        )

        service.recordFirstFollow()
        service.flush(date: day1)
        service.recordFirstFollow()
        service.flush(date: day1)
        // Even on the next calendar day or after app relaunch, the same step never double-counts.
        let relaunched = AnonymousFunnelCounts608A(
            defaults: isolatedDefaults,
            now: { day2 },
            appVersionProvider: { "1.0.10" },
            deliveryAllowed: { true },
            sender: { body, _, completion in
                let obj = try? JSONSerialization.jsonObject(with: body) as? [String: Any]
                if let items = obj?["items"] as? [[String: Any]] {
                    sentSteps.append(contentsOf: items.compactMap { $0["step"] as? String })
                } else if let step = obj?["step"] as? String {
                    sentSteps.append(step)
                }
                completion(true)
            }
        )
        relaunched.recordFirstFollow()
        relaunched.flush(date: day2)

        XCTAssertEqual(sentSteps, ["first_follow"])
    }

    func testReturnDayDerivationEmitsNextDayAndWithinWeekOnceInPacificTime() {
        var sentByCall: [[String]] = []
        var currentNow = ISO8601DateFormatter().date(from: "2026-12-04T06:00:00Z")! // Dec 3 22:00 PT
        let service = AnonymousFunnelCounts608A(
            defaults: isolatedDefaults,
            now: { currentNow },
            appVersionProvider: { "1.0.10" },
            deliveryAllowed: { true },
            sender: { body, _, completion in
                let obj = try? JSONSerialization.jsonObject(with: body) as? [String: Any]
                if let items = obj?["items"] as? [[String: Any]] {
                    sentByCall.append(items.compactMap { $0["step"] as? String })
                } else if let step = obj?["step"] as? String {
                    sentByCall.append([step])
                }
                completion(true)
            }
        )

        // Day 0 (Dec 3 PT): arrived only
        service.handleAppLaunch(date: currentNow)
        XCTAssertEqual(sentByCall, [["arrived"]])

        // Day 1 (Dec 4 PT): opened_next_day + opened_within_week (not arrived again)
        currentNow = ISO8601DateFormatter().date(from: "2026-12-04T18:00:00Z")! // Dec 4 10:00 PT
        service.handleAppLaunch(date: currentNow)
        XCTAssertEqual(sentByCall.last, ["opened_next_day", "opened_within_week"])

        // Day 5 (Dec 8 PT): neither return bucket re-fires
        currentNow = ISO8601DateFormatter().date(from: "2026-12-08T18:00:00Z")!
        service.handleAppLaunch(date: currentNow)
        XCTAssertEqual(sentByCall.count, 2)
    }

    func testFailedSendRetriesAndDropsExpiredPendingItemsAfterOneDay() {
        var succeed = false
        var sendCount = 0
        var now = ISO8601DateFormatter().date(from: "2026-12-04T18:00:00Z")!
        let service = AnonymousFunnelCounts608A(
            defaults: isolatedDefaults,
            now: { now },
            appVersionProvider: { "1.0.10" },
            deliveryAllowed: { true },
            sender: { _, _, completion in
                sendCount += 1
                completion(succeed)
            }
        )

        service.recordEasyFinished()
        XCTAssertEqual(sendCount, 1)

        // Retry same day succeeds
        succeed = true
        service.flush(date: now)
        XCTAssertEqual(sendCount, 2)

        // Subsequent flush sends nothing more
        service.flush(date: now)
        XCTAssertEqual(sendCount, 2)

        // Item recorded on Dec 4 and still pending on Dec 7 (>1 day PT) is pruned cleanly without hitting server
        succeed = false
        service.recordAllFifteenFinished()
        XCTAssertEqual(sendCount, 3)
        now = ISO8601DateFormatter().date(from: "2026-12-07T18:00:00Z")!
        service.flush(date: now)
        XCTAssertEqual(sendCount, 3)
    }

    func testAppVersionSanitizationMatchesStrictServerRegex() {
        XCTAssertEqual(AnonymousFunnelCounts608A.sanitizedAppVersion("1.0.10"), "1.0.10")
        XCTAssertEqual(AnonymousFunnelCounts608A.sanitizedAppVersion(" 1.0.9\n"), "1.0.9")
        XCTAssertEqual(AnonymousFunnelCounts608A.sanitizedAppVersion("1.0.9-beta"), "0.0.0")
        XCTAssertEqual(AnonymousFunnelCounts608A.sanitizedAppVersion(nil), "0.0.0")
    }

    func testDefaultDeliveryGuardDisabledInDebugSimulatorAndTests() {
        XCTAssertFalse(AnonymousFunnelCounts608A.isProductionDeliveryAllowed)
    }

    func testPreexistingInstallMarkersExcludeDoorSCountsAcrossDaysAndDownstreamSteps() {
        let markerSetups: [(String, (UserDefaults) -> Void)] = [
            ("onboarded", { $0.set(true, forKey: FirstRunStorageKeys212A.onboardedKey) }),
            ("telemetry_consent", { $0.set("declined", forKey: TelemetryConsent.storageKey) }),
            ("prior_sessions", { $0.set(3, forKey: AnonymousLifecycleCounts424A.sessionCountStorageName) }),
            ("424a_initialized", { $0.set(true, forKey: "bl_424a_init") }),
        ]

        let day0 = ISO8601DateFormatter().date(from: "2026-12-04T18:00:00Z")!
        let day1 = ISO8601DateFormatter().date(from: "2026-12-05T18:00:00Z")!
        let day5 = ISO8601DateFormatter().date(from: "2026-12-09T18:00:00Z")!

        for (label, seedMarker) in markerSetups {
            let suite = "com.bainluck.tests.608a.preexisting.\(label).\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suite)!
            defaults.removePersistentDomain(forName: suite)
            seedMarker(defaults)

            var sendCount = 0
            let service = AnonymousFunnelCounts608A(
                defaults: defaults,
                now: { day0 },
                appVersionProvider: { "1.0.10" },
                deliveryAllowed: { true },
                sender: { _, _, completion in
                    sendCount += 1
                    completion(true)
                }
            )

            service.handleAppLaunch(date: day0)
            service.handleAppLaunch(date: day1)
            service.handleAppLaunch(date: day5)
            XCTAssertNil(defaults.string(forKey: "bl_608a_s_first_open_day_pt"), "marker=\(label)")
            XCTAssertFalse(service.recordStep(.firstFollow, flushImmediately: true), "marker=\(label)")
            XCTAssertFalse(service.recordStep(.marketTapThrough, flushImmediately: true), "marker=\(label)")
            XCTAssertFalse(service.recordStep(.accountYes, flushImmediately: true), "marker=\(label)")
            XCTAssertEqual(sendCount, 0, "marker=\(label)")

            defaults.removePersistentDomain(forName: suite)
        }
    }

    func testFreshInstallContinuesRecordingAfter424AInitializesOnLaterLaunches() {
        var sentSteps: [String] = []
        let day0 = ISO8601DateFormatter().date(from: "2026-12-04T18:00:00Z")!
        let day1 = ISO8601DateFormatter().date(from: "2026-12-05T18:00:00Z")!
        var now = day0

        let service = AnonymousFunnelCounts608A(
            defaults: isolatedDefaults,
            now: { now },
            appVersionProvider: { "1.0.10" },
            deliveryAllowed: { true },
            sender: { body, _, completion in
                let obj = try? JSONSerialization.jsonObject(with: body) as? [String: Any]
                if let items = obj?["items"] as? [[String: Any]] {
                    sentSteps.append(contentsOf: items.compactMap { $0["step"] as? String })
                } else if let step = obj?["step"] as? String {
                    sentSteps.append(step)
                }
                completion(true)
            }
        )

        // Fresh install runs 608: A launch BEFORE 424: A sets bl_424a_init or session count.
        service.handleAppLaunch(date: now)
        XCTAssertEqual(sentSteps, ["arrived"])

        // Simulate 424: A subsequently initializing on that same fresh install.
        isolatedDefaults.set(true, forKey: "bl_424a_init")
        isolatedDefaults.set(1, forKey: AnonymousLifecycleCounts424A.sessionCountStorageName)

        now = day1
        service.handleAppLaunch(date: now)
        service.recordFirstFollow()
        service.flush(date: now)
        XCTAssertEqual(sentSteps, ["arrived", "opened_next_day", "opened_within_week", "first_follow"])
    }

    func testLaunchOrderAndInteractiveSignInOnlyWiring() throws {
        let testURL = URL(fileURLWithPath: #filePath)
        let iosRoot = testURL.deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("Bain Luck")
        let appSource = try String(contentsOf: iosRoot.appendingPathComponent("Bain_LuckApp.swift"), encoding: .utf8)
        let authSource = try String(contentsOf: iosRoot.appendingPathComponent("Services/AuthManager.swift"), encoding: .utf8)

        let idx608 = try XCTUnwrap(appSource.range(of: "AnonymousFunnelCounts608A.shared.handleAppLaunch()")?.lowerBound)
        let idx424 = try XCTUnwrap(appSource.range(of: "AnonymousLifecycleCounts424A.shared.handleAppLaunch()")?.lowerBound)
        XCTAssertLessThan(idx608, idx424, "608: A must evaluate fresh-install state before 424: A writes its init markers")

        XCTAssertFalse(
            appSource.contains("recordAccountChoice"),
            "PinAccountBinding / restore observers must not emit account_yes"
        )

        let appleLoginRange = try XCTUnwrap(authSource.range(of: "AnalyticsService.trackLogin(method: \"apple\")"))
        let appleWindow = String(authSource[appleLoginRange.upperBound..<authSource.index(appleLoginRange.upperBound, offsetBy: 160)])
        XCTAssertTrue(appleWindow.contains("AnonymousFunnelCounts608A.shared.recordAccountChoice(accepted: true)"))

        let googleLoginRange = try XCTUnwrap(authSource.range(of: "AnalyticsService.trackLogin(method: \"google\")"))
        let googleWindow = String(authSource[googleLoginRange.upperBound..<authSource.index(googleLoginRange.upperBound, offsetBy: 160)])
        XCTAssertTrue(googleWindow.contains("AnonymousFunnelCounts608A.shared.recordAccountChoice(accepted: true)"))

        let restoreRange = try XCTUnwrap(authSource.range(of: "private func restoreSession()"))
        let appleSectionStart = try XCTUnwrap(authSource.range(of: "// MARK: - Apple Sign-In"))
        let restoreBody = String(authSource[restoreRange.lowerBound..<appleSectionStart.lowerBound])
        XCTAssertFalse(restoreBody.contains("recordAccountChoice"))

        let silentRange = try XCTUnwrap(authSource.range(of: "private func attemptSilentGoogleRestore()"))
        let networkRange = try XCTUnwrap(authSource.range(of: "private func checkNetworkAvailable()"))
        let silentBody = String(authSource[silentRange.lowerBound..<networkRange.lowerBound])
        XCTAssertFalse(silentBody.contains("recordAccountChoice"))
    }
}
