import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: Discover cards for #16592.
@MainActor
final class RunnerPic16592Tests: XCTestCase {
    private func draw(_ item: FeedItem, _ name: String) async throws {
        let data = try XCTUnwrap(item.futures, name)
        let caption = DiscoverCaption.feedCaption(
            contextSummary: item.contextSummary, headline: item.headline, reason: item.reason, hookDescription: data.hookDescription)
        let card = VStack(alignment: .leading, spacing: 0) {
            NativeFuturesDiscoverCard(
                data: data,
                feedContext: caption,
                expandedContext: nil,
                navigationPath: .constant(NavigationPath())
            )
        }
        .padding(16)
        .frame(width: 390, alignment: .topLeading)
        .background(DS.surface)
        let shot = RunnerShot1224(card, height: 460)
        await shot.wait(1.2)
        try shot.save(name)
        shot.close()
    }

    func testDrawsTheCards() async throws {
        let cases: [(key: String, name: String)] = [
            ("move-lose", "leader"), ("move-team", "team"), ("led-none", "other-logo"), ("none-mars", "subject"),
            ("bare-person", "no-picture-person"), ("bare-film", "no-picture-film"),
        ]
        for side in ["before", "now"] {
            let given = try RunnerGiven1224.answer("16592_\(side)")
            let list = try XCTUnwrap(given["list"] as? [String: Any])
            let fresh = try RunnerGiven1224.read(DiscoverPriceCards.self, given["refresh"])
            for one in cases {
                let opened = try RunnerGiven1224.read(FeedItem.self, list[one.key])
                if one.key.hasPrefix("move") {
                    // the page was opened, then new prices came: the app's own step takes them in
                    if side == "now" { try await draw(opened, "16592-\(one.name)-opened") }
                    var epochs: [String: Double] = [:]
                    let after = DiscoverPriceRefresh.apply(fresh, to: [opened], epochs: &epochs)
                    try await draw(XCTUnwrap(after.first), "16592-\(one.name)-\(side)")
                } else {
                    try await draw(opened, "16592-\(one.name)-\(side)")
                }
            }
        }
    }
}
