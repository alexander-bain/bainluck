import Foundation
import XCTest
@testable import Bain_Luck

/// Call 281 (TRUE-NOW): no reader-facing iOS string may claim signing in
/// unlocks, opens, or is required for the Rodeo or Showdown.
final class NoSignInUnlocksRodeoShowdownCall281Tests: XCTestCase {
    func testChecklistSignInLineReflectsAccountScorePersistence() {
        XCTAssertEqual(DailyGameCopy12619.checklistSignInLine, "Keeps your scores day to day.")
        XCTAssertFalse(DailyGameCopy12619.checklistSignInLine.localizedCaseInsensitiveContains("rodeo"))
        XCTAssertFalse(DailyGameCopy12619.checklistSignInLine.localizedCaseInsensitiveContains("showdown"))
        XCTAssertFalse(DailyGameCopy12619.checklistSignInLine.localizedCaseInsensitiveContains("unlock"))
    }

    func testNoReaderFacingAppStringClaimsSignInUnlocksOpensOrIsNeededForRodeoOrShowdown() throws {
        let testFileURL = URL(fileURLWithPath: #filePath)
        let iosAppDir = testFileURL
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck", isDirectory: true)
        XCTAssertTrue(FileManager.default.fileExists(atPath: iosAppDir.path))

        let stringLiteralRegex = try NSRegularExpression(pattern: #""([^"\\]|\\.)*""#)
        let forbiddenRegex = try NSRegularExpression(
            pattern: #"(?:sign(?:ing)?\s+in|signed\s+in|account).{0,45}(?:unlocks?|opens?|needs?|required?|for).{0,45}(?:rodeo|showdown)|(?:unlocks?|opens?|requires?|needed for).{0,35}(?:the\s+)?(?:rodeo|showdown)|(?:rodeo|showdown).{0,45}(?:requires?|needs?).{0,35}(?:sign(?:ing)?\s+in|an?\s+account)"#,
            options: [.caseInsensitive]
        )

        let enumerator = try XCTUnwrap(
            FileManager.default.enumerator(
                at: iosAppDir,
                includingPropertiesForKeys: nil,
                options: [.skipsHiddenFiles]
            )
        )
        var scannedCount = 0
        for case let fileURL as URL in enumerator where fileURL.pathExtension == "swift" {
            scannedCount += 1
            let contents = try String(contentsOf: fileURL, encoding: .utf8)
            for (lineIndex, rawLine) in contents.components(separatedBy: .newlines).enumerated() {
                let line = rawLine.trimmingCharacters(in: .whitespaces)
                if line.hasPrefix("//") || line.hasPrefix("///") { continue }
                let nsRange = NSRange(rawLine.startIndex..<rawLine.endIndex, in: rawLine)
                for match in stringLiteralRegex.matches(in: rawLine, range: nsRange) {
                    guard let range = Range(match.range, in: rawLine) else { continue }
                    let literal = String(rawLine[range])
                    let litRange = NSRange(literal.startIndex..<literal.endIndex, in: literal)
                    XCTAssertNil(
                        forbiddenRegex.firstMatch(in: literal, range: litRange),
                        "Forbidden sign-in gate copy for Rodeo/Showdown in \(fileURL.lastPathComponent):\(lineIndex + 1): \(literal)"
                    )
                }
            }
        }
        XCTAssertGreaterThan(scannedCount, 20)
    }
}
