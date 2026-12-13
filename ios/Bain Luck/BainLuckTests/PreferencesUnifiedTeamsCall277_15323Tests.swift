import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
#endif

/// `#15323` Part 2 / Call 277: one `Teams` section combining followed, local, and
/// alma-mater teams (each once, followed order first), separate `Rivals` only when
/// non-empty, and removal clearing all three non-rival lists together.
@MainActor
final class PreferencesUnifiedTeamsCall277_15323Tests: XCTestCase {

    private static let snakeDecoder: JSONDecoder = {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }()

    private actor RemovalRecorder {
        private(set) var calls: [(teamId: Int, relationType: String)] = []
        func record(teamId: Int, relationType: String) {
            calls.append((teamId, relationType))
        }
    }

    private func decodePrefs(_ json: String) throws -> PreferencesResponse {
        try Self.snakeDecoder.decode(PreferencesResponse.self, from: Data(json.utf8))
    }

    func testTeamOnTwoListsIsOneUnifiedRowFollowedOrderFirstAndRivalExcluded() throws {
        let prefs = try decodePrefs("""
        {
          "home_location": "Harbor City",
          "sport_affinities": { "nba": 1.0, "nfl": 0.75 },
          "onboarding_completed": true,
          "favorites": [
            { "team_id": 91003, "team_name": "Northbrook Owls", "relation_type": "alma_mater", "sport_key": "basketball_ncaab" },
            { "team_id": 91001, "team_name": "Harbor City Comets", "relation_type": "local", "sport_key": "basketball_nba" },
            { "team_id": 91005, "team_name": "Redwood Bears", "relation_type": "rival", "sport_key": "americanfootball_nfl" },
            { "team_id": 91002, "team_name": "Cedar Valley Foxes", "relation_type": "follow", "sport_key": "americanfootball_nfl" },
            { "team_id": 91001, "team_name": "Harbor City Comets", "relation_type": "follow", "sport_key": "basketball_nba" },
            { "team_id": 91004, "team_name": "Silver Lake Wolves", "relation_type": "local", "sport_key": "baseball_mlb" }
          ]
        }
        """)

        let vm = PreferencesViewModel(loadedPrefs: prefs)

        // Followed list order comes first (`91002`, `91001`), then remaining local (`91004`),
        // then remaining alma-mater (`91003`). Rival-only (`91005`) is excluded.
        XCTAssertEqual(vm.unifiedTeams.map(\.teamId), [91002, 91001, 91004, 91003])
        XCTAssertFalse(vm.unifiedTeams.contains(where: { $0.teamId == 91005 }))
        XCTAssertEqual(vm.rivalTeams.map(\.teamId), [91005])
        XCTAssertEqual(vm.uniqueTeamCount, 5)
    }

    func testRemovingUnifiedTeamClearsAllMergedListsWithoutTouchingRivals() async throws {
        let prefs = try decodePrefs("""
        {
          "home_location": "Harbor City",
          "sport_affinities": { "nba": 1.0 },
          "onboarding_completed": true,
          "favorites": [
            { "team_id": 91001, "team_name": "Harbor City Comets", "relation_type": "follow", "sport_key": "basketball_nba" },
            { "team_id": 91001, "team_name": "Harbor City Comets", "relation_type": "local", "sport_key": "basketball_nba" },
            { "team_id": 91006, "team_name": "Pinecrest Hawks", "relation_type": "follow", "sport_key": "basketball_ncaab" },
            { "team_id": 91006, "team_name": "Pinecrest Hawks", "relation_type": "alma_mater", "sport_key": "basketball_ncaab" },
            { "team_id": 91006, "team_name": "Pinecrest Hawks", "relation_type": "rival", "sport_key": "basketball_ncaab" }
          ]
        }
        """)

        let recorder = RemovalRecorder()
        let vm = PreferencesViewModel(loadedPrefs: prefs) { teamId, relationType in
            await recorder.record(teamId: teamId, relationType: relationType)
        }

        await vm.removeFromUnifiedTeamsAsync(teamId: 91001)
        XCTAssertFalse(vm.unifiedTeams.contains(where: { $0.teamId == 91001 }))
        XCTAssertFalse(vm.followTeams.contains(where: { $0.teamId == 91001 }))
        XCTAssertFalse(vm.localTeams.contains(where: { $0.teamId == 91001 }))

        await vm.removeFromUnifiedTeamsAsync(teamId: 91006)
        XCTAssertFalse(vm.unifiedTeams.contains(where: { $0.teamId == 91006 }))
        XCTAssertFalse(vm.followTeams.contains(where: { $0.teamId == 91006 }))
        XCTAssertFalse(vm.almaMaterTeams.contains(where: { $0.teamId == 91006 }))
        // Rival entry stays untouched when removing from unified Teams
        XCTAssertEqual(vm.rivalTeams.map(\.teamId), [91006])

        let recorded = await recorder.calls
        XCTAssertEqual(recorded.count, 4)
        XCTAssertEqual(recorded[0].teamId, 91001)
        XCTAssertEqual(recorded[0].relationType, "follow")
        XCTAssertEqual(recorded[1].teamId, 91001)
        XCTAssertEqual(recorded[1].relationType, "local")
        XCTAssertEqual(recorded[2].teamId, 91006)
        XCTAssertEqual(recorded[2].relationType, "follow")
        XCTAssertEqual(recorded[3].teamId, 91006)
        XCTAssertEqual(recorded[3].relationType, "alma_mater")
    }

    #if os(iOS)
    private func renderPreferences(
        prefs: PreferencesResponse,
        height: CGFloat = 1150,
        saveFilename: String? = nil
    ) throws -> (strings: [String], ocr: String) {
        let suite = "PrefsCall277-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        let pins = PinManager(
            defaults: defaults,
            serverLoad: { PinsResponse(events: [], futures: []) },
            serverSync: { _, _, _ in }
        )

        let view = NavigationStack {
            PreferencesView(loadedPrefsForTest: prefs)
        }
        .environmentObject(AuthManager(restoreOnInit: false))
        .environmentObject(NavigationCoordinator())
        .environmentObject(pins)
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)
        .frame(width: 390, height: height)

        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
        let host = hostForMeasurement(view, at: .large)
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        host.view.frame = bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }

        if let saveFilename,
           let rawDir = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_SAVE_PREFS_CALL277_DIR"]
            ?? ProcessInfo.processInfo.environment["BL_SAVE_PREFS_CALL277_DIR"],
           !rawDir.isEmpty,
           let png = image.pngData() {
            let url = URL(fileURLWithPath: rawDir, isDirectory: true)
            try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
            try png.write(to: url.appendingPathComponent(saveFilename))
        }

        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        let ocr = (req.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: " ")

        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        return (strings, ocr)
    }

    func testPreferencesShowsSingleTeamsSectionAndSeparateRivalsOnlyWhenPresent() throws {
        let withRival = try decodePrefs("""
        {
          "home_location": "Harbor City",
          "sport_affinities": { "nba": 1.0, "nfl": 0.75 },
          "onboarding_completed": true,
          "favorites": [
            { "team_id": 91001, "team_name": "Harbor City Comets", "relation_type": "follow", "sport_key": "basketball_nba" },
            { "team_id": 91001, "team_name": "Harbor City Comets", "relation_type": "local", "sport_key": "basketball_nba" },
            { "team_id": 91002, "team_name": "Cedar Valley Foxes", "relation_type": "follow", "sport_key": "americanfootball_nfl" },
            { "team_id": 91003, "team_name": "Northbrook Owls", "relation_type": "alma_mater", "sport_key": "basketball_ncaab" },
            { "team_id": 91005, "team_name": "Redwood Bears", "relation_type": "rival", "sport_key": "americanfootball_nfl" }
          ]
        }
        """)

        let (strings, ocr) = try renderPreferences(
            prefs: withRival,
            height: 1150,
            saveFilename: "preferences-unified-teams-390.png"
        )

        XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Harbor City Comets"), "Missing Comets in OCR: \(ocr)")
        XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Cedar Valley Foxes"), "Missing Foxes in OCR: \(ocr)")
        XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Northbrook Owls"), "Missing Owls in OCR: \(ocr)")
        XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Redwood Bears"), "Missing Redwood Bears in OCR: \(ocr)")

        // Duplicate local/follow team renders once
        XCTAssertEqual(strings.filter { $0 == "Harbor City Comets" }.count, 1, "Duplicate row rendered in AX strings: \(strings)")
        // Top heart badge counts Teams only (3); "Your Teams" header keeps Teams + Rivals (4)
        XCTAssertTrue(strings.contains("3 Teams"), "Expected heart badge to count Teams only (3): \(strings)")
        XCTAssertFalse(strings.contains("4 Teams"), "Heart badge must exclude rivals: \(strings)")
        let yourTeamsIdx = try XCTUnwrap(strings.firstIndex { $0.contains("Your Teams") })
        XCTAssertEqual(Array(strings.dropFirst(yourTeamsIdx).prefix(3)), ["🏆 Your Teams", "4", "items"])
        // Doubled "TEAMS" sub-heading and old group headers are gone; only Rivals keeps a group header
        XCTAssertFalse(strings.contains("Following"), "Old Following header still rendered: \(strings)")
        XCTAssertFalse(strings.contains("Local"), "Old Local header still rendered: \(strings)")
        XCTAssertFalse(strings.contains("Alma Maters"), "Old Alma Maters header still rendered: \(strings)")
        XCTAssertFalse(ocr.localizedCaseInsensitiveContains("Alma Maters"), "Old Alma Maters text rendered in OCR: \(ocr)")
        XCTAssertFalse(strings.contains("Teams"), "Doubled 'Teams' sub-heading must not render under 'Your Teams': \(strings)")
        XCTAssertFalse(strings.contains("❤️"), "Doubled heart sub-heading must not render under 'Your Teams': \(strings)")
        XCTAssertTrue(strings.contains("Rivals"), "Missing Rivals group header when rival present: \(strings)")
        XCTAssertTrue(ocr.localizedCaseInsensitiveContains("RIVALS"), "Missing RIVALS in OCR: \(ocr)")

        let cometsIdx = try XCTUnwrap(strings.firstIndex(of: "Harbor City Comets"))
        let rivalsIdx = try XCTUnwrap(strings.firstIndex(of: "Rivals"))
        let owlsIdx = try XCTUnwrap(strings.firstIndex(of: "Northbrook Owls"))
        let bearsIdx = try XCTUnwrap(strings.firstIndex(of: "Redwood Bears"))
        XCTAssertLessThan(yourTeamsIdx, cometsIdx)
        XCTAssertLessThan(owlsIdx, rivalsIdx, "Unified Teams must end before Rivals")
        XCTAssertLessThan(rivalsIdx, bearsIdx, "Rival-only team belongs under Rivals, not Teams")

        // When no rivals exist, Rivals section is omitted
        let withoutRival = try decodePrefs("""
        {
          "home_location": "Harbor City",
          "sport_affinities": { "nba": 1.0 },
          "onboarding_completed": true,
          "favorites": [
            { "team_id": 91001, "team_name": "Harbor City Comets", "relation_type": "follow", "sport_key": "basketball_nba" },
            { "team_id": 91003, "team_name": "Northbrook Owls", "relation_type": "alma_mater", "sport_key": "basketball_ncaab" }
          ]
        }
        """)
        let (noRivalStrings, _) = try renderPreferences(prefs: withoutRival, height: 950)
        XCTAssertFalse(noRivalStrings.contains("Teams"))
        XCTAssertFalse(noRivalStrings.contains("Rivals"), "Rivals header must hide when empty: \(noRivalStrings)")
    }
    #endif
}
