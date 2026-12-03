import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// `#12672` (Decision 189; Atlas `#12744` `AboutPage189.tsx` reference) — Native About screen
/// carries the verbatim approved text, retires `"The same knowledge as a betting app. None of the pull."`,
/// prints `64%` as the sole percentage on the page (Truth-pillar invariant), keeps the single bottom
/// fine-print `"Picture credits"` link (`Ruling 195-A`), and renders cleanly at `390 px`.
@MainActor
final class AboutApprovedCopy12672Tests: XCTestCase {

    func testApprovedCopyMatches12672VerbatimAndRetiresOldTagline() {
        XCTAssertEqual(AboutCopy12672.heroTitle, "The real score for everything.")
        XCTAssertEqual(
            AboutCopy12672.heroSubtitle,
            "What the world thinks will happen, as one clear percentage."
        )
        XCTAssertEqual(
            AboutCopy12672.heroLead,
            "A scoreboard tells you who's ahead. It doesn't tell you who's going to win. Bain Luck does: for tonight's game, next year's election, the Oscars, the weather, the Fed."
        )
        XCTAssertEqual(AboutCopy12672.oneNumberTitle, "One number.")
        XCTAssertEqual(
            AboutCopy12672.oneNumberBody,
            SourceAttributionCopy14490.sentence
        )
        XCTAssertEqual(
            SourceAttributionCopy14490.sentence,
            "This is NOT a gambling product. We show you one clean number, thoughtfully blended from algorithms, prediction markets, and sportsbooks. Nothing to bet, nothing to buy."
        )
        XCTAssertEqual(AboutCopy12672.howToReadTitle, "How to read it.")
        XCTAssertEqual(
            AboutCopy12672.howToReadBody,
            "64% means it happens about two times in three. It's the world's best guess, not a promise. Watch it move; the movement is the story."
        )
        XCTAssertEqual(AboutCopy12672.keepScoreTitle, "We keep score on ourselves.")
        XCTAssertEqual(
            AboutCopy12672.keepScoreBody,
            "Every finished game and settled market is checked against what we showed."
        )
        XCTAssertEqual(AboutCopy12672.keepScoreLink, "See how we've done.")
        XCTAssertEqual(AboutCopy12672.primaryCTA, "Start exploring")

        let joined = AboutCopy12672.allCopyStrings.joined(separator: "\n")
        XCTAssertFalse(joined.localizedCaseInsensitiveContains("None of the pull"))
        XCTAssertFalse(joined.localizedCaseInsensitiveContains("same knowledge as a betting app"))

        // Truth-pillar invariant (#12744): 64% is the sole numeric percentage printed anywhere in About copy.
        let regex = try! NSRegularExpression(pattern: #"\d+(?:\.\d+)?%"#)
        let matches = regex.matches(in: joined, range: NSRange(joined.startIndex..., in: joined))
            .compactMap { Range($0.range, in: joined).map { String(joined[$0]) } }
        XCTAssertFalse(matches.isEmpty)
        XCTAssertEqual(Set(matches), ["64%"], "Only the approved 64% illustration may appear on About: \(matches)")
    }

    func testAboutViewExportsFull390pxRender() throws {
        // Render full unscrolled content height at 390 px so every approved card, CTA,
        // and the final bottom fine-print row are visible in one 390 px sheet.
        let fullHeight: CGFloat = 1520
        let screen = NavigationStack {
            AboutView()
        }
        .environmentObject(NavigationCoordinator())
        .environment(\.colorScheme, .light)
        .frame(width: 390, height: fullHeight)

        let host = hostForMeasurement(screen, at: .large)
        host.overrideUserInterfaceStyle = .light
        host.view.frame = CGRect(x: 0, y: 0, width: 390, height: fullHeight)

        let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: host.view.frame)
        window.frame = host.view.frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let until = Date().addingTimeInterval(0.25)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        } while Date() < until

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        let image = UIGraphicsImageRenderer(bounds: host.view.bounds, format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
        XCTAssertEqual(Int(image.size.width.rounded()), 390)

        let env = ProcessInfo.processInfo.environment
        let exportDir = env["ABOUT_12672_EXPORT_DIR"]
            ?? env["TEST_RUNNER_ABOUT_12672_EXPORT_DIR"]
            ?? env["SIMCTL_CHILD_ABOUT_12672_EXPORT_DIR"]
            ?? ""
        if !exportDir.isEmpty {
            let dirURL = URL(fileURLWithPath: exportDir, isDirectory: true)
            try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
            let data = try XCTUnwrap(image.pngData())
            try data.write(to: dirURL.appendingPathComponent("about-12672-approved-390.png"))
        }
    }

    func testSourceAttributionSingleHomeAndOrder14490() throws {
        let canonicalSentence = "This is NOT a gambling product. We show you one clean number, thoughtfully blended from algorithms, prediction markets, and sportsbooks. Nothing to bet, nothing to buy."
        let canonicalOrder = "algorithms, prediction markets, and sportsbooks"
        XCTAssertEqual(SourceAttributionCopy14490.sentence, canonicalSentence)
        XCTAssertEqual(SourceAttributionCopy14490.leadSentence, "This is NOT a gambling product.")
        XCTAssertEqual(
            SourceAttributionCopy14490.trailingSentences,
            "We show you one clean number, thoughtfully blended from algorithms, prediction markets, and sportsbooks. Nothing to bet, nothing to buy."
        )
        XCTAssertEqual(
            "\(SourceAttributionCopy14490.leadSentence) \(SourceAttributionCopy14490.trailingSentences)",
            SourceAttributionCopy14490.sentence
        )
        XCTAssertTrue(
            SourceAttributionCopy14490.sentence.contains(canonicalOrder),
            "sentence must list sources in exact canonical order"
        )
        XCTAssertEqual(
            AboutCopy12672.oneNumberBody,
            SourceAttributionCopy14490.sentence,
            "About One number body must equal the single 579 canonical constant"
        )
        XCTAssertEqual(
            SourceAttributionCopy14490.sourcesDiagramLine,
            "Algorithms + Prediction markets + Sportsbooks"
        )

        let projectRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck")

        let aboutSrc = try String(contentsOf: projectRoot.appendingPathComponent("Views/AboutView.swift"), encoding: .utf8)
        XCTAssertFalse(
            aboutSrc.contains("\"Prediction markets + Sportsbooks\""),
            "Old About diagram source list/order literal must not appear in AboutView.swift"
        )
        XCTAssertTrue(
            aboutSrc.contains("Text(\"Algorithms\")"),
            "AboutView horizontal diagram must lead with Algorithms"
        )
        XCTAssertFalse(
            aboutSrc.contains("notBettingCard"),
            "579 replaces both One number and Not betting paragraphs on About with the single sentence"
        )
        XCTAssertTrue(
            aboutSrc.contains("SourceAttributionCopy14490.sourcesDiagramLine"),
            "AboutView stacked diagram must use SourceAttributionCopy14490.sourcesDiagramLine"
        )

        let firstRunSrc = try String(
            contentsOf: projectRoot.appendingPathComponent("Views/FirstRunChecklistView364A.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(
            firstRunSrc.contains("SourceAttributionSentenceView14490()"),
            "579 requires FirstRunChecklistView364A to render SourceAttributionSentenceView14490"
        )
        XCTAssertFalse(firstRunSrc.contains("firstScreenOwnerLine2"))
        XCTAssertFalse(firstRunSrc.contains("firstScreenOwnerLine3"))

        let sourceMarkSrc = try String(
            contentsOf: projectRoot.appendingPathComponent("Components/SourceMarkView12581.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(
            sourceMarkSrc.contains("SourceAttributionSentenceView14490()"),
            "579 requires SourceMarkSheet to render SourceAttributionSentenceView14490"
        )

        let futuresAtlasSrc = try String(
            contentsOf: projectRoot.appendingPathComponent("Components/FuturesAtlasPresentation11666.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(
            futuresAtlasSrc.contains("SourceAttributionSentenceView14490()"),
            "579 requires Market Details sheet to render SourceAttributionSentenceView14490"
        )

        // Export Default + Accessibility 3 SourceMarkSheet captures at 390pt showing semibold lead + primary body.
        let sampleMark = SourceMark(
            state: .blend,
            sources: [
                .init(key: "betting", name: "Sportsbooks", probability: 0.64, observedAt: nil, count: 6),
                .init(key: "kalshi", name: "Kalshi", probability: 0.65, observedAt: nil),
                .init(key: "stat_model", name: "Our model", probability: 0.63, observedAt: nil),
            ],
            method: "Bain Luck blend · the weighted middle of these sources"
        )
        let env = ProcessInfo.processInfo.environment
        let exportDir = env["ABOUT_12672_EXPORT_DIR"]
            ?? env["TEST_RUNNER_ABOUT_12672_EXPORT_DIR"]
            ?? env["SIMCTL_CHILD_ABOUT_12672_EXPORT_DIR"]
            ?? ""

        try exportSourceMarkRender14490(
            mark: sampleMark,
            dynamicTypeSize: .large,
            height: 600,
            filename: "source-mark-sheet-14490-390.png",
            exportDir: exportDir
        )
        try exportSourceMarkRender14490(
            mark: sampleMark,
            dynamicTypeSize: .accessibility3,
            height: 1160,
            filename: "source-mark-sheet-14490-ax3-390.png",
            exportDir: exportDir
        )
    }

    private func exportSourceMarkRender14490(
        mark: SourceMark,
        dynamicTypeSize: DynamicTypeSize,
        height: CGFloat,
        filename: String,
        exportDir: String
    ) throws {
        let sheetScreen = SourceMarkSheet(
            mark: mark,
            number: 0.64,
            subject: "UCF Knights",
            isPregame: false,
            showsTenths: false
        )
        .environment(\.colorScheme, ColorScheme.light)
        .frame(width: 390, height: height)

        let host = hostForMeasurement(sheetScreen, at: dynamicTypeSize)
        host.overrideUserInterfaceStyle = UIUserInterfaceStyle.light
        host.view.frame = CGRect(x: 0, y: 0, width: 390, height: height)
        let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: host.view.frame)
        window.frame = host.view.frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        let until = Date().addingTimeInterval(0.25)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        } while Date() < until

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        let img = UIGraphicsImageRenderer(bounds: host.view.bounds, format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
        if !exportDir.isEmpty {
            let dirURL = URL(fileURLWithPath: exportDir, isDirectory: true)
            try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
            let pngData: Data = try XCTUnwrap(img.pngData())
            try pngData.write(to: dirURL.appendingPathComponent(filename))
        }
    }

    func testPreferencesPrivacySectionHasNoWatchDiagnosticsOrUncontrolledRows14488() throws {
        let projectRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck")
        let prefsSrc = try String(
            contentsOf: projectRoot.appendingPathComponent("Views/PreferencesView.swift"),
            encoding: .utf8
        )

        XCTAssertFalse(prefsSrc.contains("watchDiagnosticsInfoRow"), "Item 6 requires removing watchDiagnosticsInfoRow")
        XCTAssertFalse(prefsSrc.contains("Apple Watch diagnostics"), "Item 6 requires removing Apple Watch diagnostics copy")
        XCTAssertFalse(prefsSrc.contains("preferences.watchDiagnosticsInfo"), "Item 6 requires removing stale Watch diagnostics accessibility id")

        let startMarker = "private var privacySection: some View {"
        let endMarker = "private var anonymousCountsDisclosureRow: some View {"
        guard let startRange = prefsSrc.range(of: startMarker),
              let endRange = prefsSrc.range(of: endMarker, range: startRange.upperBound..<prefsSrc.endIndex)
        else {
            XCTFail("Could not locate privacySection bounds in PreferencesView.swift")
            return
        }
        let sectionBody = String(prefsSrc[startRange.lowerBound..<endRange.lowerBound])
        XCTAssertTrue(sectionBody.contains("analyticsConsentRow"))
        XCTAssertTrue(sectionBody.contains("anonymousCountsDisclosureRow"))
        let rowCalls = sectionBody.components(separatedBy: .newlines)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { $0.hasSuffix("Row") || $0.contains("Row.") }
        let allowed = Set(["analyticsConsentRow", "anonymousCountsDisclosureRow"])
        for call in rowCalls {
            XCTAssertTrue(
                allowed.contains(call),
                "Privacy section must not contain uncontrolled info row '\(call)' without an action or destination"
            )
        }
    }
}
