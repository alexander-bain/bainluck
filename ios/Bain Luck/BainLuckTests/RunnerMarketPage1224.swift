import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

// Scratch only, never merged. See RunnerPictures1224.swift.

/// The app's page of one market.
nonisolated final class RunnerMarket1224: FuturesDetailProviding, @unchecked Sendable {
    let detail: FuturesMarketDetail
    init(_ detail: FuturesMarketDetail) { self.detail = detail }
    nonisolated func fetchFuturesDetail(id: Int) async throws -> FuturesMarketDetail { detail }
}

final class RunnerQuiet1224: LiveStreamHandle, @unchecked Sendable {
    var isClosed = false
    func on(_ event: String, _ callback: @escaping @MainActor (String) -> Void) {}
    func close() { isClosed = true }
}

@MainActor
enum RunnerMarketPage1224 {
    static func draw(_ page: Any?, _ name: String, height: CGFloat = 1100) async throws {
        let parts = try XCTUnwrap(page as? [String: Any], name)
        let detail = try RunnerGiven1224.read(FuturesMarketDetail.self, parts["detail"])
        // An answer that the app cannot read stays unread here too; the chart then does what it does on a phone.
        let timeline = try? RunnerGiven1224.read(ProbabilityTimelineResponse.self, parts["timeline"])
        if timeline == nil { print("RUNNER PICTURE \(name): the app cannot read the answer for the chart") }
        let model = FuturesDetailViewModel(
            marketId: detail.id, client: RunnerMarket1224(detail), makeStreamHandle: { _ in RunnerQuiet1224() })
        await model.load()
        let screen = NavigationStack {
            FuturesDetailView(marketId: detail.id, viewModelForTest: model, preloadedTimelineForTest: timeline)
        }
        let shot = RunnerShot1224(screen, height: height)
        await shot.wait(1.2)
        try shot.save(name)
        model.setVisible(false)
        shot.close()
    }
}
