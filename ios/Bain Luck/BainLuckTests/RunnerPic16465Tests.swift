import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: market pages and a search list for #16465.
@MainActor
final class RunnerPic16465Tests: XCTestCase {
    func testDrawsTheMarketPages() async throws {
        let cases: [(id: String, name: String)] = [
            ("21", "settled"), ("15", "withdrawn"), ("11", "withdrawn-series"), ("31", "old-number"),
        ]
        for side in ["before", "now"] {
            let given = try RunnerGiven1224.answer("16465_\(side)")
            let pages = try XCTUnwrap(given["pages"] as? [String: Any])
            for one in cases {
                try await RunnerMarketPage1224.draw(pages[one.id], "16465-\(one.name)-\(side)")
            }
        }
    }
}
