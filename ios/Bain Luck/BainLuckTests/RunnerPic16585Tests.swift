import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: Discover cards of long lists of dates and prices for #16585.
@MainActor
final class RunnerPic16585Tests: XCTestCase {
    func testDrawsTheCards() async throws {
        for side in ["before", "now"] {
            let given = try RunnerGiven1224.answer("16585_\(side)")
            let list = try XCTUnwrap(given["list"] as? [String: Any])
            for key in ["dates", "prices", "long"] {
                let item = try RunnerGiven1224.read(FeedItem.self, list[key])
                let data = try XCTUnwrap(item.futures, key)
                let card = VStack(alignment: .leading, spacing: 0) {
                    HeatMapCardView(data: data, navigationPath: .constant(NavigationPath()))
                }
                .padding(16)
                .frame(width: 390, alignment: .topLeading)
                .background(DS.surface)
                let shot = RunnerShot1224(card, height: 340)
                await shot.wait(0.6)
                try shot.save("16585-\(key)-\(side)")
                shot.close()
            }
        }
    }
}
