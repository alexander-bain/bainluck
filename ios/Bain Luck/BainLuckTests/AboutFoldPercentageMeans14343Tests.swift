import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// `#14343` — Preferences keeps a single `"About Bain Luck"` row and folds
/// `"What a percentage means"` (worked `64%` card) into the first section of `AboutView`,
/// removing duplicated `"How to read it."` copy and routing every legacy entry point to About.
@MainActor
final class AboutFoldPercentageMeans14343Tests: XCTestCase {

    private static var viewsDirectory: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Views", isDirectory: true)
    }

    private func makePreferencesFixture() throws -> PreferencesResponse {
        let json = """
        {
          "home_location": "San Francisco, CA",
          "sport_affinities": {
            "nfl": 1.0,
            "nba": 0.75,
            "ncaab": 0.5
          },
          "onboarding_completed": true,
          "favorites": [
            {"team_id": 1, "team_name": "San Francisco 49ers", "relation_type": "follow", "sport_key": "americanfootball_nfl", "logo_url": null, "source": "espn"}
          ],
          "push_preferences": {
            "daily_challenge": true,
            "big_moves": true,
            "morning_digest": false
          }
        }
        """
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(PreferencesResponse.self, from: Data(json.utf8))
    }

    /// Vision `boundingBox.midY` is bottom-up (1.0 at top of image, 0.0 at bottom),
    /// so we sort top-to-bottom (`a.midY > b.midY`) and return `(text, topRatio)`.
    private func renderAndRecognizeTopDown<V: View>(
        _ content: V,
        width: CGFloat,
        height: CGFloat,
        colorScheme: ColorScheme,
        exportName: String? = nil
    ) throws -> (UIImage, [(text: String, midY: CGFloat)]) {
        let screen = NavigationStack {
            content
        }
        .environment(\.colorScheme, colorScheme)
        .frame(width: width, height: height)

        let host = hostForMeasurement(screen, at: .large)
        let uiStyle: UIUserInterfaceStyle = colorScheme == .dark ? .dark : .light
        host.overrideUserInterfaceStyle = uiStyle
        host.view.frame = CGRect(origin: .zero, size: CGSize(width: width, height: height))

        let window: UIWindow
        if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first {
            window = UIWindow(windowScene: scene)
        } else {
            window = UIWindow(frame: host.view.frame)
        }
        window.frame = host.view.frame
        window.overrideUserInterfaceStyle = uiStyle
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let until = Date().addingTimeInterval(0.45)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        } while Date() < until

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        let image = UIGraphicsImageRenderer(bounds: host.view.bounds, format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }

        if let exportName,
           let dir = ProcessInfo.processInfo.environment["ABOUT_14343_EXPORT_DIR"],
           !dir.isEmpty {
            let outDir = URL(fileURLWithPath: dir, isDirectory: true)
            try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
            let data = try XCTUnwrap(image.pngData())
            try data.write(to: outDir.appendingPathComponent("\(exportName).png"))
        }

        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        try VNImageRequestHandler(cgImage: XCTUnwrap(image.cgImage), options: [:]).perform([req])
        let items: [(String, CGFloat)] = (req.results ?? [])
            .compactMap { obs in
                guard let text = obs.topCandidates(1).first?.string else { return nil }
                return (text, obs.boundingBox.midY)
            }
            .sorted { $0.1 > $1.1 }
        return (image, items)
    }

    private func assertNoTruncationOrHyphenation(_ lines: [String], label: String) {
        let joined = lines.joined(separator: "\n")
        XCTAssertFalse(
            joined.contains("…") || joined.contains("..."),
            "\(label) truncated with ellipsis:\n\(joined)"
        )
        let broken = lines.filter { line in
            let t = line.trimmingCharacters(in: .whitespacesAndNewlines)
            guard t.hasSuffix("-") else { return false }
            let chars = Array(t)
            return chars.count >= 2 && chars[chars.count - 2].isLetter
        }
        XCTAssertTrue(broken.isEmpty, "\(label) hyphenated mid-word \(broken):\n\(joined)")
    }

    func testPreferencesShowsSingleAboutRowLightAndDark390px() throws {
        let prefsSource = try String(
            contentsOf: Self.viewsDirectory.appendingPathComponent("PreferencesView.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(prefsSource.contains(#"Text("About Bain Luck")"#))
        XCTAssertFalse(
            prefsSource.contains(#"Text("What a percentage means")"#),
            "PreferencesView must no longer show a separate 'What a percentage means' row"
        )

        let prefs = try makePreferencesFixture()
        for (scheme, suffix) in [(ColorScheme.light, "light"), (ColorScheme.dark, "dark")] {
            let (_, items) = try renderAndRecognizeTopDown(
                PreferencesView(loadedPrefsForTest: prefs, scrollToActionsForTest: true)
                    .environmentObject(AuthManager(restoreOnInit: false))
                    .environmentObject(NavigationCoordinator()),
                width: 390,
                height: 844,
                colorScheme: scheme,
                exportName: "preferences-390-\(suffix)"
            )
            let lines = items.map(\.text)
            assertNoTruncationOrHyphenation(lines, label: "Preferences \(suffix) 390")
            let normalized = lines.joined(separator: "\n").lowercased()
            XCTAssertTrue(
                normalized.contains("about bain luck"),
                "Preferences \(suffix) missing 'About Bain Luck' row:\n\(lines.joined(separator: "\n"))"
            )
            XCTAssertFalse(
                normalized.contains("what a percentage means"),
                "Preferences \(suffix) still shows separate 'What a percentage means' row:\n\(lines.joined(separator: "\n"))"
            )
        }
    }

    func testAboutOpensWithPercentageExplainerFirstWithoutDuplicationLightAndDark390px() throws {
        let aboutSource = try String(
            contentsOf: Self.viewsDirectory.appendingPathComponent("AboutView.swift"),
            encoding: .utf8
        )
        XCTAssertFalse(aboutSource.contains("howToReadCard"), "AboutView must not render duplicate howToReadCard")
        XCTAssertFalse(aboutSource.contains("How to read it."), "AboutView must not repeat 'How to read it.'")
        XCTAssertFalse(aboutSource.contains("two times in three"), "AboutView must not repeat 'two times in three'")

        for (scheme, suffix) in [(ColorScheme.light, "light"), (ColorScheme.dark, "dark")] {
            let (_, items) = try renderAndRecognizeTopDown(
                AboutView().environmentObject(NavigationCoordinator()),
                width: 390,
                height: 1720,
                colorScheme: scheme,
                exportName: "about-390-\(suffix)"
            )
            let lines = items.map(\.text)
            assertNoTruncationOrHyphenation(lines, label: "About \(suffix) 390")

            let lowerItems = items.map { ($0.text.lowercased(), $0.midY) }
            let sectionIdx = try XCTUnwrap(
                lowerItems.firstIndex(where: { $0.0.contains("what a percentage means") }),
                "About \(suffix) missing 'What a percentage means' section"
            )
            let workedCardIdx = try XCTUnwrap(
                lowerItems.firstIndex(where: { $0.0.contains("what 64% means") }),
                "About \(suffix) missing 'What 64% means' card"
            )
            let heroIdx = try XCTUnwrap(
                lowerItems.firstIndex(where: { $0.0.contains("the real score for") }),
                "About \(suffix) missing hero heading"
            )
            XCTAssertLessThan(sectionIdx, heroIdx, "'What a percentage means' must appear above About hero (\(suffix))")
            XCTAssertLessThan(workedCardIdx, heroIdx, "'What 64% means' card must appear above About hero (\(suffix))")

            let full = lowerItems.map(\.0).joined(separator: " ")
            for verbatimLine in [
                "what a percentage means",
                "what 64% means",
                "about 2 times out of 3",
                "across 10 games where a team starts at 64%",
                "the 64% favorite wins 6 or 7 times, and the 36% underdog still wins 3 or 4 times",
                "36% happening.",
                "the real score for everything.",
                "one number.",
                "this is not a gambling product.",
                "we keep score on ourselves.",
                "start exploring",
            ] {
                XCTAssertTrue(full.contains(verbatimLine), "About \(suffix) missing '\(verbatimLine)'")
            }

            for duplicatedOrRetired in [
                "how to read it.",
                "two times in three",
                "example: about 2 times in 3",
            ] {
                XCTAssertFalse(
                    full.contains(duplicatedOrRetired),
                    "About \(suffix) contains duplicated copy '\(duplicatedOrRetired)'"
                )
            }
        }
    }

    func testEveryOldEntryPointLandsOnAboutWithPercentageSectionFirst() throws {
        // 1. Legacy AboutBainLuckView212A entry point renders AboutView starting with "What a percentage means".
        let (_, legacyItems) = try renderAndRecognizeTopDown(
            AboutBainLuckView212A().environmentObject(NavigationCoordinator()),
            width: 390,
            height: 1720,
            colorScheme: .light
        )
        let legacyLower = legacyItems.map { $0.text.lowercased() }
        let legacySectionIdx = try XCTUnwrap(legacyLower.firstIndex(where: { $0.contains("what a percentage means") }))
        let legacyHeroIdx = try XCTUnwrap(legacyLower.firstIndex(where: { $0.contains("the real score for") }))
        XCTAssertLessThan(legacySectionIdx, legacyHeroIdx)

        // 2. RouteDestination(.about) renders AboutView starting with "What a percentage means".
        let (_, routeItems) = try renderAndRecognizeTopDown(
            RouteDestination(route: .about).environmentObject(NavigationCoordinator()),
            width: 390,
            height: 1720,
            colorScheme: .light
        )
        let routeLower = routeItems.map { $0.text.lowercased() }
        let routeSectionIdx = try XCTUnwrap(routeLower.firstIndex(where: { $0.contains("what a percentage means") }))
        let routeHeroIdx = try XCTUnwrap(routeLower.firstIndex(where: { $0.contains("the real score for") }))
        XCTAssertLessThan(routeSectionIdx, routeHeroIdx)

        // 3. Deep links & universal links (`bainluck://about`, `bainluck://what-a-percentage-means`,
        //    `https://bainluck.com/about`, `https://www.bainluck.com/what-a-percentage-means`) route to `.about`.
        for urlString in [
            "bainluck://about",
            "bainluck://what-a-percentage-means",
            "https://bainluck.com/about",
            "https://www.bainluck.com/what-a-percentage-means",
        ] {
            let coordinator = NavigationCoordinator()
            let handled = coordinator.handleURL(try XCTUnwrap(URL(string: urlString)))
            XCTAssertTrue(handled, "Expected NavigationCoordinator to handle \(urlString)")
            XCTAssertEqual(coordinator.selectedTab, .myStuff, "Expected .myStuff tab for \(urlString)")
            RunLoop.current.run(until: Date().addingTimeInterval(0.25))
            XCTAssertEqual(coordinator.pendingRoute, .about, "Expected .about pendingRoute for \(urlString)")
        }

        // 4. Preferences, MyStuffView, MyStuffLandingView295A, and LeaguesView point to About / Route.about.
        for (file, needle) in [
            ("PreferencesView.swift", "AboutView()"),
            ("MyStuffView.swift", "Route.about"),
            ("MyStuffLandingView295A.swift", "Route.about"),
            ("LeaguesView.swift", "route: .about"),
        ] {
            let src = try String(contentsOf: Self.viewsDirectory.appendingPathComponent(file), encoding: .utf8)
            XCTAssertTrue(src.contains(needle), "\(file) must route to \(needle)")
        }
    }
}
