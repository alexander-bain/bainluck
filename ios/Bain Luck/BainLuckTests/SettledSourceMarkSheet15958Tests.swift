import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #15958 (owner report #342): when a reader opens the source-attribution sheet from a
/// settled card (for example a pinned finished game on My Stuff), the sheet must title
/// itself "Where this result comes from", drop the live-blend product blurb, and name
/// the settled source ("Source" -> "ESPN", "Kalshi", etc.) rather than printing only
/// the generic blurb and "Official result" with no source.
@MainActor
final class SettledSourceMarkSheet15958Tests: XCTestCase {

    private let fixedNow = ISO8601DateFormatter().date(from: "2026-12-10T22:00:00Z")!

    private func captureView<V: View>(
        _ view: V,
        width: CGFloat = 390,
        fixedHeight: CGFloat,
        scheme: ColorScheme = .light,
        at size: DynamicTypeSize = .large
    ) -> UIImage {
        let bg = scheme == .dark ? Color.black : Color(UIColor.systemGroupedBackground)
        let root = view
            .frame(width: width, height: fixedHeight, alignment: .topLeading)
            .background(bg)
            .environment(\.colorScheme, scheme)

        let host = hostForMeasurement(root, at: size)
        host.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
        let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) }
            ?? UIWindow(frame: CGRect(x: 0, y: 0, width: width, height: fixedHeight))
        window.frame = CGRect(x: 0, y: 0, width: width, height: fixedHeight)
        host.view.frame = window.bounds
        window.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        for _ in 0..<3 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: CGSize(width: width, height: fixedHeight), format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
    }

    private func ocrTexts(_ image: UIImage) throws -> [String] {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: XCTUnwrap(image.cgImage)).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }

    func testPinnedSettledEventSheetNamesSourceAndOmitsLiveBlendBlurb() throws {
        let settledAt = fixedNow.addingTimeInterval(-7_200).ISO8601Format()
        let pastCommence = fixedNow.addingTimeInterval(-18_000).ISO8601Format()
        let json = """
        {
          "id": 99015958,
          "sport": "basketball_nba",
          "home_team": "Northside Falcons",
          "away_team": "Harbor Owls",
          "commence_time": "\(pastCommence)",
          "status": "completed",
          "home_score": 112,
          "away_score": 104,
          "source_mark": {
            "state": "settled",
            "sources": [],
            "settled": {"source": "espn", "result": "Won", "at": "\(settledAt)"}
          },
          "away_source_mark": {
            "state": "settled",
            "sources": [],
            "settled": {"source": "espn", "result": "Lost", "at": "\(settledAt)"}
          }
        }
        """
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let event = try decoder.decode(FeedEventData.self, from: Data(json.utf8))

        // Pinned finished game rendered by EventCardView on My Stuff
        let cardResolved = try XCTUnwrap(
            EventCardView.resolvedCardSourceMark(
                event: event,
                canStillBeGraded: false,
                currentAwayIsWithheld: false,
                prematch: nil,
                prematchAwayIsWithheld: false
            )
        )
        XCTAssertEqual(SourceMarkButton.accessibilityLabelText(for: cardResolved.mark), "Where this result comes from")
        XCTAssertEqual(SourceMarkSheet.title(for: cardResolved.mark), "Where this result comes from")
        XCTAssertEqual(
            SourceMarkSheet.settledSourceLine(cardResolved.mark),
            .init(name: "Source", price: "ESPN", age: nil)
        )
        XCTAssertEqual(
            SourceMarkSheet.displayLines(cardResolved.mark, now: fixedNow),
            [
                .init(name: "Official result", price: "Won", age: "2h ago"),
                .init(name: "Source", price: "ESPN", age: nil),
            ]
        )

        let sheet = SourceMarkSheet(
            mark: cardResolved.mark,
            number: cardResolved.number,
            subject: cardResolved.subject,
            isPregame: cardResolved.isPregame,
            now: fixedNow
        )
        let defaultLight = captureView(sheet, width: 390, fixedHeight: 420, scheme: .light, at: .large)
        let defaultJoined = try ocrTexts(defaultLight).joined(separator: " ")

        XCTAssertTrue(defaultJoined.contains("Where this result comes from"), "Expected settled title in: \(defaultJoined)")
        XCTAssertTrue(defaultJoined.contains("Falcons"), "Expected subject in: \(defaultJoined)")
        XCTAssertTrue(defaultJoined.contains("Official result"), "Expected Official result row in: \(defaultJoined)")
        XCTAssertTrue(defaultJoined.contains("Won"), "Expected Won verdict in: \(defaultJoined)")
        XCTAssertTrue(defaultJoined.contains("2h ago"), "Expected recorded age in: \(defaultJoined)")
        XCTAssertTrue(defaultJoined.contains("Source"), "Expected Source row label in: \(defaultJoined)")
        XCTAssertTrue(defaultJoined.contains("ESPN"), "Expected named settled source in: \(defaultJoined)")
        XCTAssertFalse(defaultJoined.lowercased().contains("gambling product"), "Settled sheet must not show live-blend product blurb: \(defaultJoined)")
        XCTAssertFalse(defaultJoined.lowercased().contains("thoughtfully blended"), "Settled sheet must not claim a live blend: \(defaultJoined)")
        XCTAssertFalse(defaultJoined.contains("…"), "No truncation at default text size: \(defaultJoined)")

        let ax5Light = captureView(sheet, width: 390, fixedHeight: 760, scheme: .light, at: .accessibility5)
        let ax5Joined = try ocrTexts(ax5Light).joined(separator: " ")
        XCTAssertTrue(ax5Joined.contains("Official result"), "Expected Official result at AX5: \(ax5Joined)")
        XCTAssertTrue(ax5Joined.contains("ESPN"), "Expected ESPN at AX5: \(ax5Joined)")
        XCTAssertFalse(ax5Joined.contains("…"), "No truncation at AX5: \(ax5Joined)")

        let dirURL = URL(fileURLWithPath: "/tmp/renders-15958", isDirectory: true)
        if FileManager.default.fileExists(atPath: dirURL.path) {
            let defaultDark = captureView(sheet, width: 390, fixedHeight: 420, scheme: .dark, at: .large)
            try XCTUnwrap(defaultLight.pngData()).write(to: dirURL.appendingPathComponent("15958-settled-sheet-light-390.png"))
            try XCTUnwrap(defaultDark.pngData()).write(to: dirURL.appendingPathComponent("15958-settled-sheet-dark-390.png"))
        }
    }

    func testSettledSourceNameMappingsAndDeduplicationAndOpenBlendPreserved() {
        let mappings: [(String?, String?)] = [
            ("espn", "ESPN"),
            ("ESPN", "ESPN"),
            ("mlb", "MLB"),
            ("statpal", "StatPal"),
            ("kalshi", "Kalshi"),
            ("polymarket", "Polymarket"),
            ("datagolf", "DataGolf"),
            ("datagolf_settlement", "DataGolf"),
            ("odds_api", "Sportsbooks"),
            ("betting", "Sportsbooks"),
            ("api_settlement", "Venue settlement"),
            ("clob_authoritative", "Venue settlement"),
            ("box_score", "Box score"),
            ("scoring_plays", "Play-by-play"),
            ("game_score", "Final score"),
            ("leaderboard", "Official leaderboard"),
            ("unknown_raw_writer", nil),
            (nil, nil),
        ]
        for (raw, expected) in mappings {
            XCTAssertEqual(SourceMarkSheet.settledSourceName(for: raw), expected, "Mapping mismatch for \(String(describing: raw))")
        }

        // Duplicate empty-price source entry matching settled.source is not repeated twice
        let markWithDuplicateSource = SourceMark(
            state: .settled,
            sources: [.init(key: "espn", name: "ESPN", probability: nil, observedAt: nil)],
            settled: .init(source: "espn", result: "Won", at: nil)
        )
        XCTAssertEqual(
            SourceMarkSheet.displayLines(markWithDuplicateSource, now: fixedNow),
            [
                .init(name: "Official result", price: "Won", age: nil),
                .init(name: "Source", price: "ESPN", age: nil),
            ]
        )

        // Unknown raw key fails quiet without leaking raw identifier
        let unknownMark = SourceMark(
            state: .settled,
            sources: [],
            settled: .init(source: "internal_custom_writer", result: "Won", at: nil)
        )
        XCTAssertNil(SourceMarkSheet.settledSourceLine(unknownMark))
        XCTAssertEqual(
            SourceMarkSheet.displayLines(unknownMark, now: fixedNow),
            [.init(name: "Official result", price: "Won", age: nil)]
        )

        // Open blended mark keeps "Where this number comes from" title
        let openMark = SourceMark(
            state: .blend,
            sources: [
                .init(key: "kalshi", name: "Kalshi", probability: 0.61, observedAt: nil),
                .init(key: "polymarket", name: "Polymarket", probability: 0.63, observedAt: nil),
            ]
        )
        XCTAssertEqual(SourceMarkSheet.title(for: openMark), "Where this number comes from")
    }
}
