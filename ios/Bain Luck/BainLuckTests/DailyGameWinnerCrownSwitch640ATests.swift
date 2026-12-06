import Foundation
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGameWinnerCrownSwitch640ATests: XCTestCase {

    private func makeDefaults() -> (UserDefaults, String) {
        let suiteName = "DailyGameCrown640A.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return (defaults, suiteName)
    }

    func testBundleDefaultsKeep423AListIntactAndStaySafeBeforeCrownArtworkArrives() async throws {
        XCTAssertEqual(
            AppIconChoice423A.alternateIconNames,
            ["AppIconWinter", "AppIconNewYearsEve", "AppIconHappy"]
        )
        XCTAssertTrue(DailyGameWinnerCrownIcon640A.isArtworkInstalled())
        XCTAssertFalse(
            DailyGameWinnerCrownIcon640A.isArtworkInstalled(bundleInfo: [
                "CFBundleIcons": [
                    "CFBundleAlternateIcons": [
                        "AppIconWinter": [:],
                    ]
                ]
            ])
        )

        XCTAssertTrue(
            DailyGameWinnerCrownIcon640A.isArtworkInstalled(bundleInfo: [
                "CFBundleIcons": [
                    "CFBundleAlternateIcons": [
                        "AppIconWinter": [:],
                        "AppIconCrownWinner": [:],
                    ]
                ]
            ])
        )

        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var calls: [String?] = []
        let crownSwitch = DailyGameWinnerCrownSwitch640A(
            defaults: defaults,
            supportsAlternateIcons: { true },
            isArtworkInstalled: { false },
            currentIconName: { nil },
            setIconName: { calls.append($0) }
        )

        let outcome = try await crownSwitch.syncForGroupStanding(
            dayPT: "2026-12-04",
            isDayGroupWinner: true
        )
        XCTAssertEqual(outcome, .artworkNotInstalled)
        XCTAssertTrue(calls.isEmpty)
        XCTAssertNil(crownSwitch.crownedDayPT)

        // Ensure `.shared` itself keeps the silent switch inactive until Builder C's offer card lands.
        let sharedOutcome = try await DailyGameWinnerCrownSwitch640A.shared.syncForGroupStanding(
            dayPT: "2026-12-04",
            isDayGroupWinner: true
        )
        XCTAssertEqual(sharedOutcome, .artworkNotInstalled)
    }

    func testOriginalToCrownToOriginalRoundTrip() async throws {
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var current: String? = nil
        var calls: [String?] = []
        let crownSwitch = DailyGameWinnerCrownSwitch640A(
            defaults: defaults,
            supportsAlternateIcons: { true },
            isArtworkInstalled: { true },
            currentIconName: { current },
            setIconName: { name in
                calls.append(name)
                current = name
            }
        )

        let applied = try await crownSwitch.syncForGroupStanding(dayPT: "2026-12-04", isDayGroupWinner: true)
        XCTAssertEqual(applied, .appliedCrown(dayPT: "2026-12-04"))
        XCTAssertEqual(current, "AppIconCrownWinner")
        XCTAssertEqual(crownSwitch.crownedDayPT, "2026-12-04")

        let idempotent = try await crownSwitch.syncForGroupStanding(dayPT: "2026-12-04", isDayGroupWinner: true)
        XCTAssertEqual(idempotent, .alreadyCrowned(dayPT: "2026-12-04"))

        let restored = try await crownSwitch.syncForGroupStanding(dayPT: "2026-12-05", isDayGroupWinner: false)
        XCTAssertEqual(restored, .restoredIcon(nil))
        XCTAssertNil(current)
        XCTAssertNil(crownSwitch.crownedDayPT)
        XCTAssertEqual(calls, ["AppIconCrownWinner", nil])
    }

    func testSettingsWinterChoiceIsPreservedAcrossCrownCycleAndManualSwitchIsNotClobbered() async throws {
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        var current: String? = "AppIconWinter"
        var calls: [String?] = []
        let crownSwitch = DailyGameWinnerCrownSwitch640A(
            defaults: defaults,
            supportsAlternateIcons: { true },
            isArtworkInstalled: { true },
            currentIconName: { current },
            setIconName: { name in
                calls.append(name)
                current = name
            }
        )

        let applied = try await crownSwitch.syncForGroupStanding(dayPT: "2026-12-04", isDayGroupWinner: true)
        XCTAssertEqual(applied, .appliedCrown(dayPT: "2026-12-04"))
        XCTAssertEqual(current, "AppIconCrownWinner")

        let restored = try await crownSwitch.syncForGroupStanding(dayPT: "2026-12-05", isDayGroupWinner: false)
        XCTAssertEqual(restored, .restoredIcon("AppIconWinter"))
        XCTAssertEqual(current, "AppIconWinter")
        XCTAssertEqual(calls, ["AppIconCrownWinner", "AppIconWinter"])

        // Reader manually switches to New Year's Eve in Settings while crown is no longer active.
        current = "AppIconNewYearsEve"
        let noChange = try await crownSwitch.syncForGroupStanding(dayPT: "2026-12-06", isDayGroupWinner: false)
        XCTAssertEqual(noChange, .noChange)
        XCTAssertEqual(current, "AppIconNewYearsEve")
        XCTAssertEqual(calls, ["AppIconCrownWinner", "AppIconWinter"])
    }

    func testSwitchFailurePreservesPriorIconAndDoesNotRecordCrownedDay() async {
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        struct IconError: Error {}
        var current: String? = "AppIconWinter"
        let crownSwitch = DailyGameWinnerCrownSwitch640A(
            defaults: defaults,
            supportsAlternateIcons: { true },
            isArtworkInstalled: { true },
            currentIconName: { current },
            setIconName: { _ in throw IconError() }
        )

        do {
            try await crownSwitch.syncForGroupStanding(dayPT: "2026-12-04", isDayGroupWinner: true)
            XCTFail("Expected IconError")
        } catch is IconError {
            XCTAssertEqual(current, "AppIconWinter")
            XCTAssertNil(crownSwitch.crownedDayPT)
        } catch {
            XCTFail("Unexpected error: \(error)")
        }
    }
}
