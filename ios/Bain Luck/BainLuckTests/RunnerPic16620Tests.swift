import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: the whole Discover tab for #16620, when the server is late.
@MainActor
final class RunnerPic16620Tests: XCTestCase {
    private nonisolated struct StubDiscoverProvider: DiscoverFeedProviding {
        let response: FeedResponse
        func fetchDiscoverFeed(
            limit: Int,
            offset: Int,
            eventPct: Double?,
            cacheTTL: TimeInterval?
        ) async throws -> FeedResponse {
            response
        }
    }

    private nonisolated struct EmptyMachineryLoader: MachineryPreviewLoading12288 {
        func loadPreview(user: AuthUser?) async throws -> [MachineryPreviewEntry] { [] }
    }

    private func draw(_ answer: Any?, _ name: String) async throws {
        let response = try RunnerGiven1224.read(FeedResponse.self, answer)
        let model = DiscoverViewModel(client: StubDiscoverProvider(response: response), lastGood: nil, telemetry: nil)
        let place = MacReadingPlace<DiscoverViewModel>()
        _ = place.models { model }
        _ = await model.load()
        let shot = RunnerShot1224(
            DiscoverView(macPlace: place, machineryPreviewLoader: EmptyMachineryLoader()), height: 2400)
        await shot.wait(2.0)
        try shot.save(name)
        shot.close()
    }

    func testDrawsDiscoverWhenTheServerIsLate() async throws {
        for side in ["before", "now"] {
            let given = try RunnerGiven1224.answer("16620_\(side)")
            try await draw(given["late"], "16620-late-\(side)")
        }
    }

    func testDrawsDiscoverWhenTheQuestionsDoNotCome() async throws {
        for side in ["before", "now"] {
            let given = try RunnerGiven1224.answer("16620_questions_\(side)")
            try await draw(given["questions-late"], "16620-questions-late-\(side)")
        }
    }
}
