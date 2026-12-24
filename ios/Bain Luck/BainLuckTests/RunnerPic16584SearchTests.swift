import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: a search list for #16584.
@MainActor
final class RunnerPic16584SearchTests: XCTestCase {
    func testDrawsTheSearchList() async throws {
        for side in ["before", "now"] {
            let given = try RunnerGiven1224.answer("16584_\(side)")
            try await RunnerSearch1224.draw(given["search"], "16584-search-\(side)", height: 760)
        }
    }
}
