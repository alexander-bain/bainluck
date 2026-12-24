import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

// Scratch only, never merged. See RunnerPictures1224.swift.

/// The app's search screen with an answer in it.
struct RunnerOfflineDiscovery1224: ContainerDiscoveryLoading {
    func load(_ request: ContainerDiscoveryRequest) async throws -> ContainerDiscoveryResponse {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(ContainerDiscoveryResponse.self, from: Data(#"{"collections":[]}"#.utf8))
    }
}

struct RunnerOfflinePublicSets1224: BrowsePublicSetsLoading {
    func loadPublicSets() async throws -> [BrowsePublicSet402A] { [] }
}

@MainActor
enum RunnerSearch1224 {
    static func draw(_ answer: Any?, _ name: String, height: CGFloat = 1000) async throws {
        let response = try RunnerGiven1224.read(SearchResponse.self, answer)
        let screen = SearchView(
            discoveryService: RunnerOfflineDiscovery1224(),
            previewSets: [],
            publicSetsService: RunnerOfflinePublicSets1224(),
            preloadedResults: response
        )
        .environmentObject(NavigationCoordinator())
        let shot = RunnerShot1224(screen, height: height)
        await shot.wait(0.8)
        try shot.save(name)
        shot.close()
    }
}
