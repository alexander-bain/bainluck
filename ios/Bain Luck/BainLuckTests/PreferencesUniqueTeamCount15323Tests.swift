import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
#endif

/// `#15323` Part 1: counts unique teams by `teamId` across Following / Local / Alma Maters / Rivals
/// so a team appearing in multiple lists is counted once in the profile summary and "Your Teams" header.
@MainActor
final class PreferencesUniqueTeamCount15323Tests: XCTestCase {

    private static let snakeDecoder: JSONDecoder = {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }()

    private func samplePrefsWithDuplicateLocalTeam() throws -> PreferencesResponse {
        try Self.snakeDecoder.decode(PreferencesResponse.self, from: Data("""
        {
          "home_location": "Harbor City",
          "sport_affinities": { "nba": 1.0, "nfl": 0.75 },
          "onboarding_completed": true,
          "favorites": [
            { "team_id": 91001, "team_name": "Harbor City Comets", "relation_type": "follow", "sport_key": "basketball_nba" },
            { "team_id": 91001, "team_name": "Harbor City Comets", "relation_type": "local", "sport_key": "basketball_nba" },
            { "team_id": 91002, "team_name": "Cedar Valley Foxes", "relation_type": "follow", "sport_key": "americanfootball_nfl" },
            { "team_id": 91003, "team_name": "Northbrook Owls", "relation_type": "alma_mater", "sport_key": "basketball_ncaab" }
          ]
        }
        """.utf8))
    }

    func testOneTeamInTwoListsIsCountedOnce() throws {
        let prefs = try samplePrefsWithDuplicateLocalTeam()
        let vm = PreferencesViewModel(loadedPrefs: prefs)

        XCTAssertEqual(vm.followTeams.count, 2)
        XCTAssertEqual(vm.localTeams.count, 1)
        XCTAssertEqual(vm.almaMaterTeams.count, 1)
        XCTAssertEqual(vm.uniqueTeamCount, 3)
    }

    #if os(iOS)
    func testPreferencesTopShowsUniqueTeamCountAt390ptLightMode() throws {
        let prefs = try samplePrefsWithDuplicateLocalTeam()
        let suite = "Prefs15323Tests-\(UUID().uuidString)"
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
        .frame(width: 390, height: 900)

        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 900)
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

        if let rawDir = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_SAVE_PREFS_15323_DIR"]
            ?? ProcessInfo.processInfo.environment["BL_SAVE_PREFS_15323_DIR"],
           !rawDir.isEmpty,
           let png = image.pngData() {
            let url = URL(fileURLWithPath: rawDir, isDirectory: true)
            try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
            try png.write(to: url.appendingPathComponent("preferences-top-default-390.png"))
        }

        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        let joined = (req.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: " ")

        XCTAssertTrue(joined.localizedCaseInsensitiveContains("Your Teams"), "Missing 'Your Teams' in OCR: \(joined)")
        XCTAssertTrue(joined.localizedCaseInsensitiveContains("3 items"), "Missing '3 items' in OCR: \(joined)")
        XCTAssertTrue(joined.localizedCaseInsensitiveContains("Harbor City Comets"), "Missing 'Harbor City Comets' in OCR: \(joined)")
        XCTAssertTrue(joined.localizedCaseInsensitiveContains("Cedar Valley Foxes"), "Missing 'Cedar Valley Foxes' in OCR: \(joined)")

        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        let teamsHeaderIdx = try XCTUnwrap(strings.firstIndex { $0.contains("Your Teams") }, "Missing 'Your Teams' in AX strings: \(strings)")
        let headerSlice = Array(strings.dropFirst(teamsHeaderIdx).prefix(3))
        XCTAssertEqual(headerSlice, ["🏆 Your Teams", "3", "items"], "Expected unique team count beside 'Your Teams': \(strings)")
        XCTAssertTrue(strings.contains("3 Teams"), "Expected unique team count in profile Teams stat badge: \(strings)")
        XCTAssertFalse(strings.contains("4 Teams"), "Teams stat badge must not sum duplicates across lists: \(strings)")
    }
    #endif
}
