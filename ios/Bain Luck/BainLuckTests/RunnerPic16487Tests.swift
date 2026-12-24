import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: search lists for #16487.
@MainActor
final class RunnerPic16487Tests: XCTestCase {
    func testDrawsTheSearchLists() async throws {
        let cases: [(query: String, name: String)] = [("dhv", "namesake"), ("Dana Harlow-Vale", "at-least"), ("danny", "danny")]
        for side in ["before", "now"] {
            let given = try RunnerGiven1224.answer("16487_\(side)")
            for one in cases {
                try await RunnerSearch1224.draw(given[one.query], "16487-\(one.name)-\(side)", height: 1100)
            }
        }
    }
}
