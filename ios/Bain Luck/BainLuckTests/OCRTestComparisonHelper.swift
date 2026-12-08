import Foundation
#if canImport(UIKit)
import UIKit
#endif
import XCTest

/// Shared OCR comparison and accessibility-text helpers for render tests (Call 202).
///
/// Vision text recognition on small or decorated SwiftUI renders occasionally
/// substitutes Cyrillic homoglyphs (`О`/`С`/`Т`), reads adjacent SF Symbols
/// (`✓`, `›`, `~`, `)`) as stray characters (`V`, `~`, `)`), or misreads a
/// small-font glyph (`tield of 30` for `field of 30`). Tests checking rendered
/// words rather than pixel-exact kerning normalize through this one helper while
/// preserving truncation (`…`, `...`) and width assertions verbatim.
enum OCRTestText {

    private static let homoglyphMap: [Character: Character] = [
        "\u{0410}": "A", "\u{0430}": "a", // Cyrillic А / а
        "\u{0412}": "B",                  // Cyrillic В
        "\u{0421}": "C", "\u{0441}": "c", // Cyrillic С / с
        "\u{0415}": "E", "\u{0435}": "e", // Cyrillic Е / е
        "\u{041D}": "H",                  // Cyrillic Н
        "\u{0406}": "I", "\u{0456}": "i", // Cyrillic І / і
        "\u{041A}": "K", "\u{043A}": "k", // Cyrillic К / к
        "\u{041C}": "M",                  // Cyrillic М
        "\u{041E}": "O", "\u{043E}": "o", // Cyrillic О / о
        "\u{0420}": "P", "\u{0440}": "p", // Cyrillic Р / р
        "\u{0422}": "T",                  // Cyrillic Т
        "\u{0425}": "X", "\u{0445}": "x", // Cyrillic Х / х
        "\u{0423}": "Y", "\u{0443}": "y", // Cyrillic У / у
        "\u{0401}": "E", "\u{0451}": "e", // Cyrillic Ё / ё
        "\u{0391}": "A", "\u{0392}": "B", // Greek Α / Β
        "\u{0395}": "E", "\u{0396}": "Z", // Greek Ε / Ζ
        "\u{0397}": "H", "\u{0399}": "I", // Greek Η / Ι
        "\u{039A}": "K", "\u{039C}": "M", // Greek Κ / Μ
        "\u{039D}": "N", "\u{039F}": "O", // Greek Ν / Ο
        "\u{03A1}": "P", "\u{03A4}": "T", // Greek Ρ / Τ
        "\u{03A7}": "X",                  // Greek Χ
    ]

    private static let decorativeCharacters = CharacterSet(
        charactersIn: "›»«•·~♥✓✔✕✖"
    )

    private static let isolatedSymbolTokens: Set<String> = [
        ")", "(", "]", "[", ">", "<", "-", "—", "–", "/", "\\", "*", "+", "=", "•", "·", "~", "|"
    ]

    /// Explicit set of stray single-glyph icon misreads (`V` / `v` / `o` from a checkmark,
    /// circle, or chevron) allowed at most once between adjacent words of a phrase.
    private static let allowedStrayIconGlyphs: Set<String> = [
        "V", "v", "o", "O", ">", "›", "•", "·", "✓", "✔", "✕", "×"
    ]

    /// Known single-token small-font Vision OCR misreads where the rendered copy
    /// is verified and truncation is still checked separately.
    private static let knownOCRWordConfusions: [String: Set<String>] = [
        "field": ["tield"],
    ]

    /// Fold homoglyphs, clean decorative chevrons/symbols and hyphen line-wraps,
    /// and collapse whitespace without erasing truncation ellipses.
    static func normalize(_ raw: String) -> String {
        // Collapse Vision line-break separators and hyphenated wraps BEFORE
        // stripping remaining decorative pipe/chevron glyphs.
        let unwrapped = raw
            .replacingOccurrences(of: "- | ", with: "")
            .replacingOccurrences(of: "- ", with: "")
            .replacingOccurrences(of: " | ", with: " ")
            .replacingOccurrences(of: "|", with: " ")

        var folded = String()
        folded.reserveCapacity(unwrapped.count)
        for ch in unwrapped {
            if let ascii = homoglyphMap[ch] {
                folded.append(ascii)
            } else if ch.unicodeScalars.allSatisfy({ decorativeCharacters.contains($0) }) {
                folded.append(" ")
            } else {
                folded.append(ch)
            }
        }
        folded = folded
            .replacingOccurrences(of: "Maclntyre", with: "MacIntyre")
            .replacingOccurrences(of: "\\s*/\\s*", with: " / ", options: .regularExpression)

        let cleanedTokens = folded
            .components(separatedBy: .whitespacesAndNewlines)
            .filter { !$0.isEmpty }
            .flatMap { token -> [String] in
                if isolatedSymbolTokens.contains(token) {
                    return []
                }
                // Strip stray leading chevron misreads like ")See" / ")see" or trailing "(",
                // while preserving balanced parenthetical tokens like "(1".
                var trimmed = token
                if trimmed.hasPrefix(")") && !trimmed.hasPrefix("()") {
                    trimmed.removeFirst()
                }
                if trimmed.hasSuffix("(") {
                    trimmed.removeLast()
                }
                return trimmed.isEmpty ? [] : [trimmed]
            }
        return cleanedTokens.joined(separator: " ")
    }

    /// True if `rawText` contains `phrase` after homoglyph/symbol normalization,
    /// tolerating either an inserted single-glyph symbol misread between phrase
    /// words (e.g. `"Following Boston V Celtics"`) or known small-font glyph
    /// confusions (e.g. `"tield of 30"`).
    static func contains(
        _ rawText: String,
        phrase: String,
        caseInsensitive: Bool = true
    ) -> Bool {
        let haystack = normalize(rawText)
        let needle = normalize(phrase)
        guard !needle.isEmpty else { return true }

        let compareHaystack = caseInsensitive ? haystack.lowercased() : haystack
        let compareNeedle = caseInsensitive ? needle.lowercased() : needle
        if compareHaystack.contains(compareNeedle) {
            return true
        }

        let needleWords = needle.split(separator: " ").map(String.init)
        let haystackWords = haystack.split(separator: " ").map(String.init)
        guard needleWords.count >= 2, haystackWords.count >= needleWords.count else {
            return false
        }

        for startIdx in 0..<haystackWords.count {
            if matchPhrase(
                haystackWords: haystackWords,
                startIdx: startIdx,
                needleWords: needleWords,
                caseInsensitive: caseInsensitive
            ) {
                return true
            }
        }
        return false
    }

    private static func matchPhrase(
        haystackWords: [String],
        startIdx: Int,
        needleWords: [String],
        caseInsensitive: Bool
    ) -> Bool {
        var hi = startIdx
        var ni = 0
        var usedStray = false
        while ni < needleWords.count {
            guard hi < haystackWords.count else { return false }
            if wordsMatch(haystackWords[hi], needleWords[ni], caseInsensitive: caseInsensitive) {
                hi += 1
                ni += 1
                continue
            }
            // Allow at most ONE named stray icon-misread glyph ("V", "v", "o", ">", ...)
            // per phrase, strictly BETWEEN adjacent expected words, never at index 0.
            if ni > 0 && !usedStray && allowedStrayIconGlyphs.contains(haystackWords[hi]),
               hi + 1 < haystackWords.count,
               wordsMatch(haystackWords[hi + 1], needleWords[ni], caseInsensitive: caseInsensitive)
            {
                usedStray = true
                hi += 2
                ni += 1
                continue
            }
            return false
        }
        return true
    }

    private static func wordsMatch(_ actual: String, _ expected: String, caseInsensitive: Bool) -> Bool {
        let a = caseInsensitive ? actual.lowercased() : actual
        let e = caseInsensitive ? expected.lowercased() : expected
        if a == e { return true }
        let cleanA = actual.trimmingCharacters(in: CharacterSet.punctuationCharacters)
        let cleanE = expected.trimmingCharacters(in: CharacterSet.punctuationCharacters)
        let cmpA = caseInsensitive ? cleanA.lowercased() : cleanA
        let cmpE = caseInsensitive ? cleanE.lowercased() : cleanE
        if cmpA == cmpE { return true }
        if let variants = knownOCRWordConfusions[cleanE.lowercased()], variants.contains(cleanA.lowercased()) {
            return true
        }
        return false
    }
}

#if canImport(UIKit)
@MainActor
enum OCRTestAccessibility {
    /// Collect rendered accessibility labels and values from a hosted UIKit hierarchy
    /// for word-level copy assertions where small/low-contrast pill buttons trigger OCR noise.
    static func texts(in rootView: UIView) -> [String] {
        var collected: [String] = []
        var visited = Set<ObjectIdentifier>()

        func appendValue(_ raw: String?) {
            guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
                return
            }
            collected.append(trimmed)
        }

        func walkObject(_ obj: Any) {
            let anyObj = obj as AnyObject
            let oid = ObjectIdentifier(anyObj)
            guard visited.insert(oid).inserted else { return }

            if let view = obj as? UIView {
                appendValue(view.accessibilityLabel)
                appendValue(view.accessibilityValue)
                if let label = view as? UILabel {
                    appendValue(label.text)
                } else if let button = view as? UIButton {
                    appendValue(button.title(for: .normal))
                }
                let elemCount = view.accessibilityElementCount()
                if elemCount != NSNotFound && elemCount > 0 {
                    for i in 0..<elemCount {
                        if let childElem = view.accessibilityElement(at: i) {
                            walkObject(childElem)
                        }
                    }
                }
                if let elements = view.accessibilityElements {
                    for elem in elements {
                        walkObject(elem)
                    }
                }
                for subview in view.subviews {
                    walkObject(subview)
                }
            } else if let elem = obj as? UIAccessibilityElement {
                appendValue(elem.accessibilityLabel)
                appendValue(elem.accessibilityValue)
            } else if let container = obj as? NSObject {
                appendValue(container.accessibilityLabel)
                appendValue(container.accessibilityValue)
                if let elements = container.accessibilityElements {
                    for child in elements {
                        walkObject(child)
                    }
                }
            }
        }

        walkObject(rootView)
        var seen = Set<String>()
        return collected.filter { seen.insert($0).inserted }
    }
}
#endif

final class OCRTestComparisonHelperTests: XCTestCase {
    func testHomoglyphsIconMisreadsChevronsAndGlyphConfusion() {
        XCTAssertTrue(OCRTestText.contains("\u{041E}KC by about 2", phrase: "OKC by about 2", caseInsensitive: false))
        XCTAssertTrue(OCRTestText.contains("\u{041E}K\u{0421} by about 2", phrase: "OKC by about 2", caseInsensitive: false))
        XCTAssertTrue(OCRTestText.contains("Following Boston V Celtics — added to My Stuff", phrase: "Following Boston Celtics", caseInsensitive: false))
        XCTAssertTrue(OCRTestText.contains("62% tield of 30", phrase: "field of 30", caseInsensitive: true))
        XCTAssertTrue(OCRTestText.contains("~ Look anything up ) See what the world expects", phrase: "look anything up", caseInsensitive: true))
        XCTAssertTrue(OCRTestText.contains("~ Look anything up ) See what the world expects", phrase: "see what the world expects", caseInsensitive: true))
        XCTAssertTrue(OCRTestText.contains("THE | PLAYERS | Champi- | onship | 12% Maclntyre-Campbell", phrase: "PLAYERS Championship", caseInsensitive: true))
        XCTAssertTrue(OCRTestText.contains("THE | PLAYERS | Champi- | onship | 12% Maclntyre-Campbell", phrase: "MacIntyre", caseInsensitive: true))
        XCTAssertTrue(OCRTestText.contains("#2 Minnesota | Timber- | wolves", phrase: "Minnesota Timberwolves", caseInsensitive: true))

        // Real truncation, non-icon single-letter words, or two strays in one phrase must fail.
        XCTAssertFalse(OCRTestText.contains("OKC by abo…", phrase: "OKC by about 2", caseInsensitive: false))
        XCTAssertFalse(OCRTestText.contains("Lakers by about 2", phrase: "OKC by about 2", caseInsensitive: false))
        XCTAssertFalse(OCRTestText.contains("Following Boston Celtics", phrase: "Following Miami Heat", caseInsensitive: false))
        XCTAssertFalse(OCRTestText.contains("Following Boston x Celtics", phrase: "Following Boston Celtics", caseInsensitive: false))
        XCTAssertFalse(OCRTestText.contains("Following Boston V Celtics o Today", phrase: "Following Boston Celtics Today", caseInsensitive: false))
    }
}
