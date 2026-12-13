import Foundation
import XCTest
@testable import Bain_Luck

/// #14703 — An open market never prints "0%" or "100%" on the iPhone
/// game/series question matrix or through hand-rolled raw probability templates.
@MainActor
final class OpenExtremePercent14703Tests: XCTestCase {
    private static var iosSourceRoot: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck")
    }

    func testQuestionMatrixOpenQuotedExtremesPrintLt1AndGt99() {
        XCTAssertEqual(EventQuestionMatrixSection10238.valueText(.quoted(0.0)), "<1%")
        XCTAssertEqual(EventQuestionMatrixSection10238.valueText(.quoted(0.004)), "<1%")
        XCTAssertEqual(EventQuestionMatrixSection10238.valueText(.quoted(0.996)), ">99%")
        XCTAssertEqual(EventQuestionMatrixSection10238.valueText(.quoted(1.0)), ">99%")

        XCTAssertEqual(EventQuestionMatrixSection10238.valueText(.won), "Won")
        XCTAssertEqual(EventQuestionMatrixSection10238.valueText(.lost), "Lost")
        XCTAssertEqual(EventQuestionMatrixSection10238.valueText(.unavailable), "Unavailable")
    }

    func testQuestionMatrixExactPercentGuardsExactOpenEndpoints() {
        XCTAssertEqual(EventQuestionMatrixSection10238.exactPercent(0.0), "<1%")
        XCTAssertEqual(EventQuestionMatrixSection10238.exactPercent(1.0), ">99%")
        XCTAssertEqual(EventQuestionMatrixSection10238.exactPercent(0.000001), "<0.001%")
        XCTAssertEqual(EventQuestionMatrixSection10238.exactPercent(0.999999), ">99.999%")
        XCTAssertEqual(EventQuestionMatrixSection10238.exactPercent(0.004), "0.4%")
        XCTAssertEqual(EventQuestionMatrixSection10238.exactPercent(0.996), "99.6%")
    }

    func testStandardFormatterBandsFourExtremesToLt1AndGt99() {
        XCTAssertEqual(formatProbability(0.0), "<1%")
        XCTAssertEqual(formatProbability(0.004), "<1%")
        XCTAssertEqual(formatProbability(0.996), ">99%")
        XCTAssertEqual(formatProbability(1.0), ">99%")
    }

    func testNoMatrixEndpointBypassOrHandRoundedPercentOutsideNamedFormatters() throws {
        let matrixFile = Self.iosSourceRoot
            .appendingPathComponent("Components")
            .appendingPathComponent("EventQuestionMatrixSection10238.swift")
        let matrixSource = try String(contentsOf: matrixFile, encoding: .utf8)
        XCTAssertFalse(matrixSource.contains("return \"0%\""), "EventQuestionMatrixSection10238 must not return literal 0% for open quotes")
        XCTAssertFalse(matrixSource.contains("return \"100%\""), "EventQuestionMatrixSection10238 must not return literal 100% for open quotes")

        let fm = FileManager.default
        let readerDirs = ["Views", "Components", "Utilities", "Models"]
        let namedFormatterAllowlist: Set<String> = [
            "FormattingUtilities.swift"
        ]
        let forbiddenRegex = try NSRegularExpression(
            pattern: #"rounded\(\)\)%|"%.0f%%"|"%d%%""#
        )
        var violations: [String] = []

        for dir in readerDirs {
            let dirURL = Self.iosSourceRoot.appendingPathComponent(dir)
            guard let enumerator = fm.enumerator(at: dirURL, includingPropertiesForKeys: nil) else { continue }
            for case let fileURL as URL in enumerator where fileURL.pathExtension == "swift" {
                let filename = fileURL.lastPathComponent
                if namedFormatterAllowlist.contains(filename) { continue }
                let content = try String(contentsOf: fileURL, encoding: .utf8)
                let range = NSRange(content.startIndex..<content.endIndex, in: content)
                if forbiddenRegex.firstMatch(in: content, range: range) != nil {
                    violations.append("\(dir)/\(filename)")
                }
            }
        }

        XCTAssertTrue(
            violations.isEmpty,
            "Reader-facing Swift files must use named formatters rather than hand-rounding %: \(violations)"
        )
    }
}
