import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: a widget link that arrives while a sheet is open, on the app's own
/// tab screen. "Before" sends the link the way the app does today; "after" the way this change does.
@MainActor
final class SweepPicFLinkTests: XCTestCase {
    private func sheet() -> UIViewController {
        let mark = SourceMark(
            state: .blend,
            sources: [
                SourceMark.Source(key: "kalshi", name: "Kalshi", probability: 0.61, observedAt: nil),
                SourceMark.Source(key: "polymarket", name: "Polymarket", probability: 0.63, observedAt: nil),
            ],
            settled: nil,
            method: nil,
            settlementNote: nil
        )
        let shown = UIHostingController(
            rootView: SourceMarkSheet(mark: mark, number: 0.62, renderedPercent: 62, subject: "Harbor City Comets")
        )
        shown.modalPresentationStyle = .pageSheet
        return shown
    }

    private func root(_ nav: NavigationCoordinator, _ pins: PinManager) -> some View {
        MainTabView()
            .environmentObject(nav)
            .environmentObject(AuthManager(restoreOnInit: false))
            .environmentObject(pins)
    }

    func testAWidgetLinkWhileASheetIsOpen() async throws {
        let suite = "SweepPicF.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let link = try XCTUnwrap(URL(string: "bainluck://my-stuff"))
        var lines: [String] = []
        for closes in [false, true] {
            let nav = NavigationCoordinator()
            let pins = PinManager(defaults: defaults, allowLegacyGuestPins: false)
            let shot = SweepShot1223(root(nav, pins), height: 844)
            nav.selectedTab = .preferences
            await shot.wait(0.8)
            shot.host.present(sheet(), animated: false)
            await shot.wait(0.8)
            if !closes { try shot.saveWindow("link-1-sheet-open") }
            if closes {
                LinkInFront12482.open(link, with: nav)
            } else {
                _ = nav.handleURL(link)
            }
            await shot.wait(1.5)
            try shot.saveWindow(closes ? "link-3-after-the-tap-now" : "link-2-after-the-tap-before")
            lines.append(
                "\(closes ? "now" : "before"): tab is \(nav.selectedTab), a sheet is still open: \(shot.host.presentedViewController != nil)"
            )
            shot.host.dismiss(animated: false)
            await shot.wait(0.4)
            shot.close()
        }
        try SweepShot1223.saveText(lines, "link-while-a-sheet-is-open")
    }
}
