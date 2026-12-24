import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: pages of markets without options for #16449.
@MainActor
final class RunnerPic16449Tests: XCTestCase {
    func testDrawsTheMarketPages() async throws {
        let cases: [(id: String, name: String)] = [("1", "no-options"), ("21", "no-options-past")]
        for side in ["before", "now"] {
            let given = try RunnerGiven1224.answer("16449_\(side)")
            let pages = try XCTUnwrap(given["pages"] as? [String: Any])
            for one in cases {
                try await RunnerMarketPage1224.draw(pages[one.id], "16449-\(one.name)-\(side)", height: 900)
            }
        }
    }
}
