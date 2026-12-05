import Foundation
import XCTest
@testable import Bain_Luck

/// Decision 644: A (#14724) — enforces one word per user action across iPhone, Widget, and Intents:
/// Follow for teams/leagues/people, Pin for one game or market (never "Save"), and Live Activity
/// everywhere for Lock Screen tracking.
final class Vocabulary644ATests: XCTestCase {

    private func repoRoot(filePath: StaticString = #filePath) -> URL {
        URL(fileURLWithPath: "\(filePath)")
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
    }

    private func readIOSFile(_ relativePath: String) throws -> String {
        let url = repoRoot().appendingPathComponent("ios/Bain Luck").appendingPathComponent(relativePath)
        let raw = try String(contentsOf: url, encoding: .utf8)
        let withoutBlockComments = raw.replacingOccurrences(
            of: #"/\*[\s\S]*?\*/"#,
            with: "",
            options: .regularExpression
        )
        return withoutBlockComments
            .split(separator: "\n", omittingEmptySubsequences: false)
            .map { line in
                if let commentRange = line.range(of: "//") {
                    let prefix = line[..<commentRange.lowerBound]
                    // Ignore `//` inside URL string literals like `https://`.
                    if !prefix.hasSuffix(":") {
                        return String(prefix)
                    }
                }
                return String(line)
            }
            .joined(separator: "\n")
    }

    func testLockScreenTipUsesLiveActivityAndNeverFollowOrPin() throws {
        let tips = try readIOSFile("Bain Luck/Tips/ContextualTips10876.swift")
        XCTAssertTrue(tips.contains("Text(\"Live Activity on your Lock Screen\")"))
        XCTAssertFalse(tips.contains("Follow this game on your Lock Screen"))
        XCTAssertFalse(tips.contains("Pin it to your Lock Screen"))
    }

    func testPinSurfacesUsePinNeverSave() throws {
        let pinFiles = [
            "Bain Luck/Components/PinButton.swift",
            "Bain Luck/Services/PinManager.swift",
            "Bain Luck/Views/PinManagementView.swift",
            "Bain Luck/Models/PinManagementModels.swift",
            "Bain Luck/Tips/SiriProbabilityTip12315.swift",
        ]
        let forbiddenPinLiterals = [
            "Saving pin",
            "Still saving",
            "Couldn't save pin",
            "Refresh your saved pins",
            "Refresh saved pins",
            "Loading saved pins",
            "Retry saved pins",
            "No saved ",
            "Saved \\(type",
            "A saved \\(type",
            "\"Saving…\"",
            "save it here",
        ]
        for rel in pinFiles {
            let source = try readIOSFile(rel)
            for forbidden in forbiddenPinLiterals {
                XCTAssertFalse(
                    source.contains(forbidden),
                    "\(rel) still contains disallowed save/saved copy '\(forbidden)'"
                )
            }
        }
    }

    func testWidgetAndIntentsUsePinnedNeverSavedOrFollowForBookmarks() throws {
        let widgetAndIntentFiles = [
            "Bain Luck/Widgets10875/SavedWidgetBridge10875.swift",
            "Bain Luck/Widgets10875/SavedWidgetTimeline10875.swift",
            "BainLuckWidget/SavedItemWidget10875.swift",
            "BainLuckWidget/SavedItemWidgetIntent10875.swift",
            "BainLuckWidget/SavedWidgetLooks12466.swift",
            "BainLuckWidget/SavedItemControl12305.swift",
            "BainLuckWidget/RefreshSavedWidgetIntent12305.swift",
            "Bain Luck/Intents/BainLuckIntents10873.swift",
        ]
        let forbiddenLiterals = [
            "Saved game",
            "Saved market",
            "saved game",
            "saved market",
            "saved items",
            "saved widget",
            "Saved on another account",
            "No longer saved",
            "no longer saved",
            "Follow one of your",
        ]
        for rel in widgetAndIntentFiles {
            let source = try readIOSFile(rel)
            for forbidden in forbiddenLiterals {
                XCTAssertFalse(
                    source.contains(forbidden),
                    "\(rel) still contains disallowed copy '\(forbidden)'"
                )
            }
        }

        // Verify positive runtime/message mapping too.
        let bridge = SavedWidgetSubject10875(kind: .game, id: 1)
        XCTAssertEqual(bridge.fallbackTitle, "Pinned game")
        XCTAssertEqual(SavedWidgetSubject10875(kind: .market, id: 2).fallbackTitle, "Pinned market")

        let notConfigured = SavedWidgetMessage10875(.notConfigured)
        XCTAssertEqual(notConfigured.title, "Choose a pinned game or market")
        let openApp = SavedWidgetMessage10875(.openApp)
        XCTAssertEqual(openApp.detail, "Your pinned games and markets will appear here.")
        XCTAssertEqual(openApp.lockScreenDetail, "View pinned")
        let otherAccount = SavedWidgetMessage10875(.otherAccount)
        XCTAssertEqual(otherAccount.title, "Pinned on another account")
        XCTAssertEqual(otherAccount.detail, "Edit the widget to choose from your pinned items.")
        let removed = SavedWidgetMessage10875(.removed(title: nil))
        XCTAssertEqual(removed.title, "No longer pinned")
    }

    func testSearchInBainLuckRoutesPinnedAndLegacyMyStuffPhrases() {
        for phrase in ["my stuff", "my saved games", "saved", "my pins", "my pinned games", "pinned"] {
            XCTAssertEqual(
                SearchInBainLuckTerm10873.destination(for: phrase),
                IntentLinks10873.myStuff,
                "Expected '\(phrase)' to route to My Stuff"
            )
        }
    }
}
