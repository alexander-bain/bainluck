import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: the Sports list and a search for #16584.
@MainActor
final class RunnerPic16584Tests: XCTestCase {
    private nonisolated final class SportsFeedStub: SportsFeedProviding, @unchecked Sendable {
        let feed: FeedResponse
        init(feed: FeedResponse) { self.feed = feed }
        nonisolated func fetchSportsFeed() async throws -> FeedResponse { feed }
        nonisolated func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse {
            let d = JSONDecoder()
            d.keyDecodingStrategy = .convertFromSnakeCase
            return try d.decode(
                FeedResponse.self,
                from: Data(#"{"items":[],"total":0,"limit":50,"offset":0,"has_more":false}"#.utf8)
            )
        }
        nonisolated func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse {
            let d = JSONDecoder()
            d.keyDecodingStrategy = .convertFromSnakeCase
            return try d.decode(
                GroupedFeedResponse.self,
                from: Data(#"{"feed":[],"total":0,"limit":50,"offset":0}"#.utf8)
            )
        }
    }

    func testDrawsTheSportsList() async throws {
        for side in ["before", "now"] {
            let given = try RunnerGiven1224.answer("16584_\(side)")
            let feed = try RunnerGiven1224.read(FeedResponse.self, given["sports"])
            let model = FeedViewModel(client: SportsFeedStub(feed: feed), telemetry: nil, autoRefreshEnabled: false)
            await model.startLoad()
            let shot = RunnerShot1224(FeedView(viewModel: model), height: 900)
            await shot.wait(1.2)
            try shot.save("16584-game-card-\(side)")
            shot.close()
        }
    }
}
