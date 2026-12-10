import SwiftUI
import XCTest
@testable import Bain_Luck

private actor UnavailableScriptedService15454: ContainerHubLoading {
    enum Outcome: Sendable {
        case failure404
        case response(ContainerHubResponse)
    }

    private let outcome: Outcome

    init(_ outcome: Outcome) {
        self.outcome = outcome
    }

    func load(slug: String) async throws -> ContainerHubResponse {
        switch outcome {
        case .failure404:
            throw APIError.httpError(statusCode: 404, body: nil)
        case .response(let response):
            return response
        }
    }
}

final class ContainerHubUnavailable15454Tests: XCTestCase {
    func testUnavailablePresentationNoteMatchesRequiredCopy() throws {
        let response = try ContainerHubFixture.decode { object in
            object["state"] = "unavailable"
            object["slug"] = "sample-list-15454"
        }
        let presentation = ContainerHubPresentation(response: response)
        XCTAssertEqual(presentation.note, ContainerHubView.unavailableMessage)
        XCTAssertEqual(presentation.note, "Nothing on this list right now.")
    }

    #if os(iOS)
    @MainActor
    func testHTTP404RendersNothingOnThisListMessageAndBackToDiscover() throws {
        let strings = try mountAndCollectStrings(
            ContainerHubView(
                slug: "sample-list-15454",
                displayName: "Sample List",
                service: UnavailableScriptedService15454(.failure404)
            ),
            expectingSubstring: "Nothing on this list right now."
        )
        XCTAssertTrue(
            strings.contains { $0.localizedCaseInsensitiveContains("Nothing on this list right now.") },
            "Expected unavailable sentence in \(strings)"
        )
        XCTAssertTrue(
            strings.contains { $0.localizedCaseInsensitiveContains("Back to Discover") },
            "Expected Back to Discover button in \(strings)"
        )
    }

    @MainActor
    func testResponseUnavailableStateRendersNothingOnThisListMessageAndBackToDiscover() throws {
        let response = try ContainerHubFixture.decode { object in
            object["state"] = "unavailable"
            object["slug"] = "sample-list-15454"
        }
        let strings = try mountAndCollectStrings(
            ContainerHubView(
                slug: response.slug,
                displayName: "Sample List",
                service: UnavailableScriptedService15454(.response(response))
            ),
            expectingSubstring: "Nothing on this list right now."
        )
        XCTAssertTrue(
            strings.contains { $0.localizedCaseInsensitiveContains("Nothing on this list right now.") },
            "Expected unavailable sentence in \(strings)"
        )
        XCTAssertTrue(
            strings.contains { $0.localizedCaseInsensitiveContains("Back to Discover") },
            "Expected Back to Discover button in \(strings)"
        )
    }

    @MainActor
    func testEmptyAndWithdrawnResponsesNeverRenderAnEmptyScreen() throws {
        for state in ["empty", "withdrawn"] {
            let response = try ContainerHubFixture.decode { object in
                object["state"] = state
                object["slug"] = "sample-list-15454"
            }
            let strings = try mountAndCollectStrings(
                ContainerHubView(
                    slug: response.slug,
                    displayName: "Sample List",
                    service: UnavailableScriptedService15454(.response(response))
                ),
                expectingSubstring: "Back to Discover"
            )
            XCTAssertTrue(
                strings.contains { $0.localizedCaseInsensitiveContains("Back to Discover") },
                "State \(state) missing Back to Discover in \(strings)"
            )
            XCTAssertTrue(
                strings.contains { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && $0 != "Back to Discover" && $0 != "Sample List" },
                "State \(state) must display a non-empty message, got \(strings)"
            )
        }
    }

    @MainActor
    private func mountAndCollectStrings<V: View>(
        _ view: V,
        expectingSubstring expected: String
    ) throws -> [String] {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let host = hostForMeasurement(view, at: .large)
        host.overrideUserInterfaceStyle = .light
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 760)
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let deadline = Date().addingTimeInterval(2.5)
        var collected: [String] = []
        while Date() < deadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
            collected = DailyGameAXTreeCall227.strings(in: window)
            if collected.contains(where: { $0.localizedCaseInsensitiveContains(expected) }) {
                break
            }
        }
        return collected
    }
    #endif
}
