import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: a search list for #16465.
@MainActor
final class RunnerPic16465SearchTests: XCTestCase {
    func testDrawsTheSearchList() async throws {
        for side in ["before", "now"] {
            let given = try RunnerGiven1224.answer("16465_\(side)")
            let search = try XCTUnwrap(given["search"] as? [String: Any])
            try await RunnerSearch1224.draw(search["nominee"], "16465-search-\(side)")
        }
    }
}
