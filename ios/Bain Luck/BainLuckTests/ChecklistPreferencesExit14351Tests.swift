import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #14351 — Opening the checklist from Preferences must always provide a visible
/// way back (`Done` in the top bar across every progress state including `5 of 5`,
/// plus `Back to Preferences` in the completed footer) and clear the sheet/cover cleanly.
@MainActor
final class ChecklistPreferencesExit14351Tests: XCTestCase {

    private var repoRoot: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
    }

    private func ocrTokens<V: View>(
        for view: V,
        width: CGFloat = 390,
        height: CGFloat = 844,
        style: UIUserInterfaceStyle = .light,
        dynamicTypeSize: DynamicTypeSize = .large
    ) throws -> String {
        let host = hostForMeasurement(view, at: dynamicTypeSize)
        host.overrideUserInterfaceStyle = style
        let frame = CGRect(x: 0, y: 0, width: width, height: height)
        host.view.frame = frame

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = style
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: frame.size, format: fmt).image { _ in
            host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
    }

    func testPreferencesEntryAlwaysShowsDoneAcrossPartialAndAllDoneStatesAt390PtLightDarkAndAX5() throws {
        let content = FirstRunChecklistExtractor364A.buildContent(from: [], now: Date(timeIntervalSince1970: 1_765_000_000))
        let partialState = FirstRunChecklistState364A(
            completedRows: [.lookUp, .follow],
            selectedSetSlugs: [],
            followedCount: 2,
            dismissedFromMyStuff: false
        )

        for (slug, state) in [("partial", partialState), ("all-done", FirstRunChecklistState364A.allDone)] {
            for (styleName, style, dynSize, height) in [
                ("light", UIUserInterfaceStyle.light, DynamicTypeSize.large, CGFloat(844)),
                ("dark", UIUserInterfaceStyle.dark, DynamicTypeSize.large, CGFloat(844)),
                ("ax5", UIUserInterfaceStyle.light, DynamicTypeSize.accessibility5, CGFloat(1400)),
            ] {
                let text = try ocrTokens(
                    for: FirstRunChecklistView364A(
                        content: content,
                        state: .constant(state),
                        entryPoint: "preferences"
                    ),
                    width: 390,
                    height: height,
                    style: style,
                    dynamicTypeSize: dynSize
                )
                XCTAssertTrue(
                    text.contains("Done"),
                    "Preferences checklist must show Done exit button in [\(slug)/\(styleName)]: \(text)"
                )
                XCTAssertFalse(
                    text.contains("Skip"),
                    "Preferences checklist must say Done instead of Skip in [\(slug)/\(styleName)]: \(text)"
                )
                if state == .allDone {
                    XCTAssertTrue(
                        text.contains("Back to Preferences"),
                        "Completed Preferences checklist must offer Back to Preferences in [\(styleName)]: \(text)"
                    )
                    XCTAssertFalse(
                        text.contains("Go to Discover"),
                        "Completed Preferences checklist must not say Go to Discover in [\(styleName)]: \(text)"
                    )
                }
            }
        }
    }

    func testFirstLaunchEntryPreservesSkipAndGoToDiscover() throws {
        let content = FirstRunChecklistExtractor364A.buildContent(from: [], now: Date(timeIntervalSince1970: 1_765_000_000))
        let untouchedText = try ocrTokens(
            for: FirstRunChecklistView364A(
                content: content,
                state: .constant(.untouched),
                entryPoint: "first_launch"
            )
        )
        XCTAssertTrue(untouchedText.contains("Skip"), "First launch untouched checklist must keep Skip: \(untouchedText)")

        let completedText = try ocrTokens(
            for: FirstRunChecklistView364A(
                content: content,
                state: .constant(.allDone),
                entryPoint: "first_launch"
            )
        )
        XCTAssertTrue(completedText.contains("Go to Discover"), "First launch completed checklist must keep Go to Discover: \(completedText)")
        XCTAssertFalse(completedText.contains("Done"), "First launch completed checklist must not show Done: \(completedText)")
    }

    func testPreferencesWiresChecklistDismissalAndForwardsEntryPoint() throws {
        let viewsDir = repoRoot.appendingPathComponent("ios/Bain Luck/Bain Luck/Views")
        let prefsSrc = try String(contentsOf: viewsDir.appendingPathComponent("PreferencesView.swift"), encoding: .utf8)
        let onboardingSrc = try String(contentsOf: viewsDir.appendingPathComponent("OnboardingView.swift"), encoding: .utf8)
        let rootSrc = try String(contentsOf: viewsDir.appendingPathComponent("FirstRunChecklistRootView364A.swift"), encoding: .utf8)

        XCTAssertTrue(prefsSrc.contains("OnboardingView(entryPoint: \"preferences\")"))
        XCTAssertTrue(prefsSrc.contains(".environment(\\.checklistComplete14351, { activeOnboardingSheet = nil })"))
        XCTAssertTrue(onboardingSrc.contains("var onComplete: () -> Void = {}"))
        XCTAssertTrue(rootSrc.contains("entryPoint: entryPoint"))
        XCTAssertTrue(rootSrc.contains("checklistComplete?()"))
    }
}
