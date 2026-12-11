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
    func testHTTP404RendersNothingOnThisListMessageAndBackButton() throws {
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
            strings.contains("Back"),
            "Expected Back button in \(strings)"
        )
        XCTAssertFalse(
            strings.contains { $0.localizedCaseInsensitiveContains("Back to Discover") },
            "Back button must not hardcode Discover in \(strings)"
        )
    }

    @MainActor
    func testResponseUnavailableStateRendersNothingOnThisListMessageAndBackButton() throws {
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
            strings.contains("Back"),
            "Expected Back button in \(strings)"
        )
        XCTAssertFalse(
            strings.contains { $0.localizedCaseInsensitiveContains("Back to Discover") },
            "Back button must not hardcode Discover in \(strings)"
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
                expectingSubstring: "Back"
            )
            XCTAssertTrue(
                strings.contains("Back"),
                "State \(state) missing Back button in \(strings)"
            )
            XCTAssertFalse(
                strings.contains { $0.localizedCaseInsensitiveContains("Back to Discover") },
                "State \(state) Back button must not hardcode Discover in \(strings)"
            )
            XCTAssertTrue(
                strings.contains { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && $0 != "Back" && $0 != "Sample List" },
                "State \(state) must display a non-empty message, got \(strings)"
            )
        }
    }

    @MainActor
    func testUnavailableAndEmptyMessagesRenderInPrimaryInkNotSecondaryGrey() throws {
        let secondaryLum = try measureReferenceInkLuminance(DS.textSecondary)
        let primaryLum = try measureReferenceInkLuminance(DS.textPrimary)
        XCTAssertLessThan(
            primaryLum + 0.15,
            secondaryLum,
            "Sanity: DS.textPrimary (\(primaryLum)) must be noticeably darker than DS.textSecondary (\(secondaryLum))"
        )

        let (_, unavailMsgLum) = try renderAndMeasureMessageLuminance(
            NavigationStack {
                ContainerHubView(
                    slug: "sample-list-15454",
                    displayName: "Sample List",
                    service: UnavailableScriptedService15454(.failure404)
                )
            },
            messageSubstring: ContainerHubView.unavailableMessage
        )
        XCTAssertLessThan(
            unavailMsgLum,
            secondaryLum - 0.15,
            "Unavailable message luminance \(unavailMsgLum) should be primary ink (<\(secondaryLum - 0.15)), not secondary grey (\(secondaryLum))"
        )

        let emptyResponse = try ContainerHubFixture.decode { object in
            object["state"] = "empty"
            object["slug"] = "sample-list-15454"
        }
        let emptyNote = try XCTUnwrap(ContainerHubPresentation(response: emptyResponse).note)
        let (_, emptyMsgLum) = try renderAndMeasureMessageLuminance(
            NavigationStack {
                ContainerHubView(
                    slug: emptyResponse.slug,
                    displayName: "Sample List",
                    service: UnavailableScriptedService15454(.response(emptyResponse))
                )
            },
            messageSubstring: emptyNote
        )
        XCTAssertLessThan(
            emptyMsgLum,
            secondaryLum - 0.15,
            "Empty-hub message luminance \(emptyMsgLum) should be primary ink (<\(secondaryLum - 0.15)), not secondary grey (\(secondaryLum))"
        )
    }

    @MainActor
    private func measureReferenceInkLuminance(_ color: Color) throws -> Double {
        let host = hostForMeasurement(
            ZStack {
                Color.white
                Text("Nothing on this list right now.")
                    .font(.subheadline)
                    .foregroundStyle(color)
            },
            at: .large
        )
        host.overrideUserInterfaceStyle = .light
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: 320, height: 80)
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        let format = UIGraphicsImageRendererFormat()
        format.scale = 2.0
        let image = UIGraphicsImageRenderer(bounds: window.bounds, format: format).image { _ in
            window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        return try XCTUnwrap(darkestGlyphLuminance(in: image, cropRect: nil))
    }

    @MainActor
    private func renderAndMeasureMessageLuminance<V: View>(
        _ view: V,
        messageSubstring: String
    ) throws -> (UIImage, Double) {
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

        var messageFrame: CGRect?
        let deadline = Date().addingTimeInterval(3.0)
        while Date() < deadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
            if let found = findAXFrame(in: window, matchingSubstring: messageSubstring) {
                messageFrame = found
                break
            }
        }
        let targetFrame = try XCTUnwrap(
            messageFrame,
            "Did not locate accessibility frame for '\(messageSubstring)' in \(DailyGameAXTreeCall227.strings(in: window))"
        )
        let format = UIGraphicsImageRendererFormat()
        format.scale = 2.0
        let image = UIGraphicsImageRenderer(bounds: window.bounds, format: format).image { _ in
            window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        let lum = try XCTUnwrap(darkestGlyphLuminance(in: image, cropRect: targetFrame))
        return (image, lum)
    }

    @MainActor
    private func findAXFrame(in root: Any, matchingSubstring substring: String) -> CGRect? {
        if let object = root as? NSObject {
            let label = [object.accessibilityLabel, object.accessibilityValue as? String]
                .compactMap { $0 }
                .joined(separator: " ")
            if object.isAccessibilityElement,
               label.localizedCaseInsensitiveContains(substring),
               !object.accessibilityFrame.isEmpty {
                return object.accessibilityFrame
            }
            let count = object.accessibilityElementCount()
            if count > 0 && count != NSNotFound {
                for index in 0..<count {
                    if let child = object.accessibilityElement(at: index),
                       let hit = findAXFrame(in: child, matchingSubstring: substring) {
                        return hit
                    }
                }
            }
        }
        if let view = root as? UIView {
            for subview in view.subviews {
                if let hit = findAXFrame(in: subview, matchingSubstring: substring) {
                    return hit
                }
            }
        }
        return nil
    }

    private func darkestGlyphLuminance(in image: UIImage, cropRect: CGRect?) -> Double? {
        guard let cg = image.cgImage else { return nil }
        let width = cg.width
        let height = cg.height
        let bytesPerPixel = 4
        let bytesPerRow = bytesPerPixel * width
        var raw = [UInt8](repeating: 255, count: height * bytesPerRow)
        guard let ctx = CGContext(
            data: &raw,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: bytesPerRow,
            space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue
        ) else { return nil }
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: width, height: height))

        let scale = image.scale
        let x0 = max(0, Int(floor((cropRect?.minX ?? 0) * scale)))
        let x1 = min(width, Int(ceil((cropRect?.maxX ?? CGFloat(width) / scale) * scale)))
        let y0 = max(0, Int(floor((cropRect?.minY ?? 0) * scale)))
        let y1 = min(height, Int(ceil((cropRect?.maxY ?? CGFloat(height) / scale) * scale)))

        var darkest: Double?
        for py in y0..<y1 {
            for px in x0..<x1 {
                let idx = py * bytesPerRow + px * bytesPerPixel
                let r = Double(raw[idx]) / 255.0
                let g = Double(raw[idx + 1]) / 255.0
                let b = Double(raw[idx + 2]) / 255.0
                if max(r, max(g, b)) > 0.92 { continue }
                let lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
                if darkest == nil || lum < darkest! {
                    darkest = lum
                }
            }
        }
        return darkest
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
