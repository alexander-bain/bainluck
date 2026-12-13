import SwiftUI
import UIKit
import UserNotifications
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class PinManagementHoldStill14341Tests: XCTestCase {

    private struct TextObservation14341 {
        let text: String
        let topY: CGFloat
    }

    private final class TraitContainer14341: UIViewController {
        let child: UIViewController
        let customTraits: UITraitCollection

        init(child: UIViewController, traits: UITraitCollection) {
            self.child = child
            self.customTraits = traits
            super.init(nibName: nil, bundle: nil)
        }

        @available(*, unavailable)
        required init?(coder: NSCoder) { fatalError("unused") }

        override func viewDidLoad() {
            super.viewDidLoad()
            addChild(child)
            child.view.frame = view.bounds
            child.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            view.addSubview(child.view)
            child.didMove(toParent: self)
            setOverrideTraitCollection(customTraits, forChild: child)
        }
    }

    private func snapshot(_ container: UIViewController, height: CGFloat) -> UIImage {
        container.view.setNeedsLayout()
        container.view.layoutIfNeeded()
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: CGSize(width: 390, height: height), format: fmt).image { _ in
            container.view.drawHierarchy(in: container.view.bounds, afterScreenUpdates: true)
        }
    }

    private func ocrObservations(_ image: UIImage, heightPt: CGFloat) throws -> [TextObservation14341] {
        guard let cg = image.cgImage else { return [] }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { obs in
            guard let top = obs.topCandidates(1).first else { return nil }
            let topNormalized = 1.0 - (obs.boundingBox.origin.y + obs.boundingBox.size.height)
            return TextObservation14341(text: top.string, topY: topNormalized * heightPt)
        }
    }

    private func topY(containing needle: String, in observations: [TextObservation14341]) -> CGFloat? {
        observations
            .filter { $0.text.localizedCaseInsensitiveContains(needle) }
            .map(\.topY)
            .min()
    }

    private func makeHostedPinManagement(
        pinManager: PinManager,
        lookup: @escaping PinManagementViewModel.Lookup,
        notificationStatusReader: @escaping @Sendable () async -> UNAuthorizationStatus,
        dynamicTypeSize: DynamicTypeSize = .large,
        height: CGFloat = 920
    ) -> (UIWindow, TraitContainer14341) {
        let width: CGFloat = 390
        let uiSize: UIContentSizeCategory = dynamicTypeSize == .xxxLarge ? .extraExtraExtraLarge : .large

        let view = PinManagementView(
            lookupForTest: lookup,
            notificationStatusReaderForTest: notificationStatusReader
        )
        .frame(width: width, height: height, alignment: .topLeading)
        .background(Color(UIColor.systemGroupedBackground))
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)
        .environment(\.dynamicTypeSize, dynamicTypeSize)
        .environmentObject(pinManager)

        let host = hostForMeasurement(view, at: dynamicTypeSize)
        let traits = UITraitCollection(traitsFrom: [
            UITraitCollection(horizontalSizeClass: .compact),
            UITraitCollection(userInterfaceStyle: .light),
            UITraitCollection(preferredContentSizeCategory: uiSize),
        ])
        let container = TraitContainer14341(child: host, traits: traits)
        let frame = CGRect(x: 0, y: 0, width: width, height: height)
        container.view.frame = frame

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = container
        window.isHidden = false
        window.makeKeyAndVisible()
        container.view.setNeedsLayout()
        container.view.layoutIfNeeded()
        return (window, container)
    }

    private func assertBandPixelsStationary14341(
        _ before: UIImage,
        _ after: UIImage,
        topPt: CGFloat,
        bandHeightPt: CGFloat,
        canvasHeightPt: CGFloat,
        label: String,
        file: StaticString = #filePath,
        line: UInt = #line
    ) throws {
        let cgBefore = try XCTUnwrap(before.cgImage, file: file, line: line)
        let cgAfter = try XCTUnwrap(after.cgImage, file: file, line: line)
        XCTAssertEqual(cgBefore.width, cgAfter.width, file: file, line: line)
        XCTAssertEqual(cgBefore.height, cgAfter.height, file: file, line: line)
        let scale = CGFloat(cgBefore.height) / canvasHeightPt
        let y0 = max(0, Int((topPt * scale).rounded(.down)))
        let y1 = min(cgBefore.height, Int(((topPt + bandHeightPt) * scale).rounded(.down)))
        let rect = CGRect(x: 0, y: y0, width: cgBefore.width, height: max(1, y1 - y0))
        let cropBefore = try XCTUnwrap(cgBefore.cropping(to: rect), file: file, line: line)
        let cropAfter = try XCTUnwrap(cgAfter.cropping(to: rect), file: file, line: line)
        let dataBefore = try XCTUnwrap(UIImage(cgImage: cropBefore).pngData(), file: file, line: line)
        let dataAfter = try XCTUnwrap(UIImage(cgImage: cropAfter).pngData(), file: file, line: line)
        XCTAssertEqual(dataBefore, dataAfter, "\(label) shifted in rendered pixels within band \(rect)", file: file, line: line)
    }

    func testWarmCachedPinsAndDeniedNotificationsHoldStillAcrossRefreshAndMetadataResolution() async throws {
        let prevAuth = UserDefaults.standard.object(forKey: "bainluck_last_known_notification_auth_status_v1")
        let prevCachedEnum = NotificationManager.shared.cachedAuthorizationStatus
        let suite = "PinManagementHoldStill14341.\(UUID())"
        let defaults = UserDefaults(suiteName: suite)!

        defer {
            defaults.removePersistentDomain(forName: suite)
            if let prevAuth {
                UserDefaults.standard.set(prevAuth, forKey: "bainluck_last_known_notification_auth_status_v1")
            } else {
                UserDefaults.standard.removeObject(forKey: "bainluck_last_known_notification_auth_status_v1")
            }
            NotificationManager.shared.recordAuthorizationStatus(prevCachedEnum)
        }

        // Seed cached account pins so PinManagementView starts in .loading with savedPins non-empty.
        defaults.set(try JSONEncoder().encode([101]), forKey: "bainluck_pins.user.A.Events")
        defaults.set(try JSONEncoder().encode([201]), forKey: "bainluck_pins.user.A.Futures")
        NotificationManager.shared.recordAuthorizationStatus(.denied)

        let pinManager = PinManager(
            defaults: defaults,
            allowLegacyGuestPins: false,
            initialBinding: PinAccountBinding(userID: "A", authenticated: true),
            serverLoad: {
                try? await Task.sleep(for: .milliseconds(350))
                return PinsResponse(events: [101], futures: [201])
            }
        )

        let lookup: PinManagementViewModel.Lookup = { pin in
            try? await Task.sleep(for: .milliseconds(380))
            return pin.type == "event"
                ? .available(title: "Celtics at Knicks")
                : .available(title: "NBA Champion")
        }

        let outDir = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_14341_PINS_RENDER_DIR"]
            ?? ProcessInfo.processInfo.environment["BL_14341_PINS_RENDER_DIR"]

        for (size, tag, h) in [
            (DynamicTypeSize.large, "default", CGFloat(920)),
            (DynamicTypeSize.xxxLarge, "xxxl", CGFloat(1220)),
        ] {
            let (window, container) = makeHostedPinManagement(
                pinManager: pinManager,
                lookup: lookup,
                notificationStatusReader: {
                    try? await Task.sleep(for: .milliseconds(250))
                    return .denied
                },
                dynamicTypeSize: size,
                height: h
            )
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }

            // Frame 0 while loadPins & metadata lookups are still in flight (150ms < 350ms):
            // no inline "Loading pinned items..." row above Games/Markets, no "Loading details..." 2nd line,
            // and open Settings banner already rendered from cached .denied status.
            try? await Task.sleep(for: .milliseconds(150))
            let img0 = snapshot(container, height: h)
            let obs0 = try ocrObservations(img0, heightPt: h)
            let t0Text = obs0.map(\.text).joined(separator: " ")
            XCTAssertFalse(t0Text.localizedCaseInsensitiveContains("Loading pinned"), "Transient loading row shifted sections [\(tag)]: \(t0Text)")
            XCTAssertFalse(t0Text.localizedCaseInsensitiveContains("Loading details"), "Transient Loading details subtitle would shrink row [\(tag)]: \(t0Text)")
            XCTAssertTrue(t0Text.localizedCaseInsensitiveContains("open Settings"), "Cached denied status missing at t=0 [\(tag)]: \(t0Text)")

            let marketsY0 = try XCTUnwrap(topY(containing: "Markets (1)", in: obs0), "Missing Markets (1) at t=0 [\(tag)] in \(obs0.map(\.text))")
            let notifY0 = try XCTUnwrap(topY(containing: "Notifications", in: obs0), "Missing Notifications at t=0 [\(tag)]")

            // Frame 1 after loadPins + metadata settle (~700ms)
            try? await Task.sleep(for: .milliseconds(700))
            let img1 = snapshot(container, height: h)
            let obs1 = try ocrObservations(img1, heightPt: h)
            let t1Text = obs1.map(\.text).joined(separator: " ")
            XCTAssertTrue(t1Text.contains("Celtics at Knicks"), "Missing resolved game title [\(tag)]: \(t1Text)")
            XCTAssertTrue(t1Text.contains("NBA Champion"), "Missing resolved market title [\(tag)]: \(t1Text)")

            _ = try XCTUnwrap(topY(containing: "Markets (1)", in: obs1), "Missing Markets (1) at t=1 [\(tag)]")
            _ = try XCTUnwrap(topY(containing: "Notifications", in: obs1), "Missing Notifications at t=1 [\(tag)]")
            try assertBandPixelsStationary14341(img0, img1, topPt: marketsY0 - 2, bandHeightPt: 20, canvasHeightPt: h, label: "Markets (1) [\(tag)]")
            try assertBandPixelsStationary14341(img0, img1, topPt: notifY0 - 2, bandHeightPt: 20, canvasHeightPt: h, label: "Notifications [\(tag)]")

            if let outDir, !outDir.isEmpty {
                let dir = URL(fileURLWithPath: outDir, isDirectory: true)
                try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
                try XCTUnwrap(img1.pngData()).write(to: dir.appendingPathComponent("pins-after-\(tag)-390.png"))
            }
        }
    }
}
