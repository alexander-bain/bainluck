import Foundation
import XCTest
@testable import Bain_Luck

/// Decision `675: B` (#14973) — The Play tab uses SF Symbol `target` across iPhone, iPad, and Mac.
final class PlayTabIcon675BTests: XCTestCase {
    func testMacSidebarPlayDestinationUsesTargetSymbol() {
        let items = MacMainWindow10878.destinations(dailyGameEnabled: true)
        let playItem = items.first { $0.tab == .play }
        XCTAssertEqual(playItem?.title, "Play")
        XCTAssertEqual(playItem?.systemImage, "target")
    }

    func testPhoneAndIPadPlayTabsUseTargetSymbolAndNotPercent() throws {
        let viewsDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Views", isDirectory: true)

        let mainTabSrc = try String(contentsOf: viewsDir.appendingPathComponent("MainTabView.swift"), encoding: .utf8)
        let targetCount = mainTabSrc.components(separatedBy: "Label(\"Play\", systemImage: \"target\")").count - 1
        XCTAssertEqual(targetCount, 2, "Both iPhone tab bar and iPad sidebar must set Play icon to 'target'")
        XCTAssertFalse(mainTabSrc.contains("Label(\"Play\", systemImage: \"percent\")"))

        let macSrc = try String(contentsOf: viewsDir.appendingPathComponent("MacMainWindowView.swift"), encoding: .utf8)
        XCTAssertTrue(macSrc.contains("SidebarItem(tab: .play, title: \"Play\", systemImage: \"target\")"))
        XCTAssertFalse(macSrc.contains("SidebarItem(tab: .play, title: \"Play\", systemImage: \"percent\")"))
    }
}
