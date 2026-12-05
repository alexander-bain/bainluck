import XCTest
@testable import Bain_Luck

/// #14701 — Checker Lists 34 & 50 on iOS:
///  1. List 50 VoiceOver parity on comparison cells, quiet-age marks, source marks,
///     Final Winner caption, and Calibration ECE / timestamp hooks.
///  2. List 34 ruled-copy source guard: never say "curated" or "price/prices/priced/unpriced"
///     as a substitute for probability in reader-facing UI strings (narrowly exempting
///     real-world economics prices, web-pinned CalibrationCorrections copy, internal
///     labeler review prompts, and machine wire/debug strings).
final class NoRuledWordsAndVoiceOverParity14701Tests: XCTestCase {
    private static var iosSourceRoot: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // BainLuckTests
            .deletingLastPathComponent() // Bain Luck
            .appendingPathComponent("Bain Luck")
    }

    // MARK: - List 50: VoiceOver parity

    @MainActor
    func testEventPropsMatrixComparisonAccessibilityLabelUsesBoundedValues() {
        XCTAssertEqual(
            EventPropsMatrixLayout.comparisonAccessibilityLabel(base: 0.52, now: 0.64, change: "+12%"),
            "Pregame 52%, now 64%, +12%"
        )
        XCTAssertEqual(
            EventPropsMatrixLayout.comparisonAccessibilityLabel(base: 0.002, now: 0.998, change: nil),
            "Pregame <1%, now >99%"
        )
    }

    func testPriceAgeMarkVoiceOverDistinguishesOpenVsSettledRows() {
        XCTAssertEqual(
            PriceAgeMarkView.voiceOverLabel(age: "2d ago", sentence: nil, isSettled: false),
            "No recent probability, 2d ago"
        )
        XCTAssertEqual(
            PriceAgeMarkView.voiceOverLabel(age: "2d ago", sentence: "Updated Oct 1.", isSettled: false),
            "No recent probability, 2d ago. Updated Oct 1."
        )
        XCTAssertEqual(
            PriceAgeMarkView.voiceOverLabel(age: "2d ago", sentence: nil, isSettled: true),
            "2d ago"
        )
        XCTAssertEqual(
            PriceAgeMarkView.voiceOverLabel(age: "2d ago", sentence: "Updated Oct 1.", isSettled: true),
            "2d ago. Updated Oct 1."
        )
    }

    func testSourceMarkAccessibilityLabelDistinguishesLiveVsSettled() {
        let openMark = SourceMark(
            state: .blend,
            sources: [SourceMark.Source(key: "kalshi", name: "Kalshi", probability: 0.55, observedAt: nil)]
        )
        let settledMark = SourceMark(
            state: .settled,
            sources: [SourceMark.Source(key: "kalshi", name: "Kalshi", probability: 1.0, observedAt: nil)]
        )
        XCTAssertEqual(SourceMarkButton.accessibilityLabelText(for: openMark), "Where this number comes from")
        XCTAssertEqual(SourceMarkButton.accessibilityLabelText(for: settledMark), "Where this result comes from")
    }

    @MainActor
    func testCalibrationAccessibilityHooksUseHumanUnitsAndAvoidRawISO() throws {
        XCTAssertEqual(
            CalibrationSurfaceView.eceAccessibilityValue(ece: 1.84, mce: 2.16),
            "n-weighted 1.8 percentage points, per-bucket 2.2 percentage points"
        )
        let calibrationViewURL = Self.iosSourceRoot.appendingPathComponent("Views/CalibrationView.swift")
        let source = try String(contentsOf: calibrationViewURL, encoding: .utf8)
        XCTAssertFalse(
            source.contains(".accessibilityValue(viewModel.parity.generatedAt)"),
            "VoiceOver must read the formatted Updated label, never a raw ISO timestamp"
        )
        XCTAssertTrue(
            source.contains("Self.eceAccessibilityValue(ece: viewModel.cohortECE, mce: viewModel.cohortMCE)"),
            "ECE card must speak human percentage points instead of bare 4-decimal numbers"
        )
    }

    // MARK: - List 34: Ruled vocabulary guard

    func testReaderFacingSwiftLiteralsAvoidCuratedAndProbabilityPriceWord() throws {
        let fm = FileManager.default
        let root = Self.iosSourceRoot
        guard let enumerator = fm.enumerator(at: root, includingPropertiesForKeys: [.isRegularFileKey]) else {
            return XCTFail("Could not enumerate \(root.path)")
        }

        // Narrow exemptions documented on #14701:
        // - CalibrationCorrections.swift: web-pinned CORRECTION_TITLE_OVERRIDES
        //   (correctionsLogCopyParity7759 requires byte parity until web changes).
        // - EconomicsView.swift: real-world goods/consumer/gas prices allowed by Ruling 138.
        // - DiscoverLabelingViewModel.swift: internal labeler-only review sheet copy.
        // - EventDetailViewModel.swift: internal developer log string.
        let exemptFiles: Set<String> = [
            "Utilities/CalibrationCorrections.swift",
            "Views/EconomicsView.swift",
            "ViewModels/DiscoverLabelingViewModel.swift",
            "ViewModels/EventDetailViewModel.swift",
        ]

        let priceRegex = try NSRegularExpression(pattern: "\\b(un)?pric(e|es|ed)\\b", options: [.caseInsensitive])
        let curatedRegex = try NSRegularExpression(pattern: "\\bcurated\\b", options: [.caseInsensitive])
        let keyShapedRegex = try NSRegularExpression(pattern: "^[a-z0-9_.:/+-]*$")

        var offenders: [String] = []
        for case let fileURL as URL in enumerator where fileURL.pathExtension == "swift" {
            let relPath = fileURL.path.replacingOccurrences(of: root.path + "/", with: "")
            if exemptFiles.contains(relPath) { continue }

            let raw = try String(contentsOf: fileURL, encoding: .utf8)
            for literal in Self.extractSwiftStringLiterals(from: raw) {
                let fullRange = NSRange(location: 0, length: literal.utf16.count)
                if keyShapedRegex.firstMatch(in: literal, range: fullRange) != nil { continue }

                if curatedRegex.firstMatch(in: literal, range: fullRange) != nil {
                    offenders.append("\(relPath): \"curated\" in \(literal)")
                }
                if priceRegex.firstMatch(in: literal, range: fullRange) != nil {
                    offenders.append("\(relPath): \"price*\" in \(literal)")
                }
            }
        }

        XCTAssertEqual(offenders, [], "Found ruled words in reader-facing iOS strings")
    }

    private static func extractSwiftStringLiterals(from source: String) -> [String] {
        // Strip /* ... */ and // comments outside URLs, plus nested \(...) interpolations.
        var text = source.replacingOccurrences(
            of: "/\\*[\\s\\S]*?\\*/",
            with: "",
            options: .regularExpression
        )
        text = text.replacingOccurrences(
            of: "(?m)^[ \\t]*//.*$",
            with: "",
            options: .regularExpression
        )
        text = text.replacingOccurrences(
            of: "(?<!:)//.*$",
            with: "",
            options: .regularExpression
        )
        while true {
            let stripped = text.replacingOccurrences(
                of: "\\\\\\((?:[^()]*|\\([^()]*\\))*\\)",
                with: "",
                options: .regularExpression
            )
            if stripped == text { break }
            text = stripped
        }

        var results: [String] = []
        if let blockRegex = try? NSRegularExpression(pattern: "\"\"\"([\\s\\S]*?)\"\"\"") {
            let matches = blockRegex.matches(in: text, range: NSRange(location: 0, length: text.utf16.count))
            for m in matches.reversed() {
                if let r = Range(m.range(at: 1), in: text),
                   let full = Range(m.range, in: text) {
                    results.append(String(text[r]))
                    text.replaceSubrange(full, with: "\"\"")
                }
            }
        }
        if let lineRegex = try? NSRegularExpression(pattern: "\"((?:[^\"\\\\\\n]|\\\\.)*)\"") {
            let matches = lineRegex.matches(in: text, range: NSRange(location: 0, length: text.utf16.count))
            for m in matches {
                if let r = Range(m.range(at: 1), in: text) {
                    results.append(String(text[r]))
                }
            }
        }
        return results
    }
}
