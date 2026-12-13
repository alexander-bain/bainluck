import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

@MainActor
final class WelcomeViewHoldsStill14341Tests: XCTestCase {

    override class func setUp() {
        super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }

    private struct AXItemFrame14341 {
        let label: String
        let frame: CGRect
    }

    private func collectAXItems(in root: NSObject) -> [AXItemFrame14341] {
        var out: [AXItemFrame14341] = []
        var visited = Set<ObjectIdentifier>()

        func walk(_ node: NSObject) {
            let oid = ObjectIdentifier(node)
            guard visited.insert(oid).inserted else { return }

            let rawLabel = (node.accessibilityLabel ?? "")
                .trimmingCharacters(in: .whitespacesAndNewlines)
            if !rawLabel.isEmpty, node.accessibilityFrame != .zero {
                out.append(AXItemFrame14341(label: rawLabel, frame: node.accessibilityFrame))
            }

            for child in DailyGameAXTreeCall227.children(of: node) {
                walk(child)
            }
        }

        walk(root)
        return out
    }

    private func hasVerticalScrollView(in view: UIView) -> Bool {
        if view is UIScrollView, !(view is UICollectionView) {
            return true
        }
        for sub in view.subviews {
            if hasVerticalScrollView(in: sub) {
                return true
            }
        }
        return false
    }

    private func assertFirstRunHoldsStill(
        size: CGSize,
        dynamicType: DynamicTypeSize,
        label context: String
    ) async throws {
        let scene = try XCTUnwrap(
            UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        )
        let previous = scene.windows.first { $0.isKeyWindow }
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(origin: .zero, size: size)

        let host = hostForMeasurement(
            WelcomeView()
                .environment(\.colorScheme, .light)
                .environment(\.dynamicTypeSize, dynamicType),
            at: dynamicType
        )
        host.view.frame = window.frame
        window.rootViewController = host
        window.makeKeyAndVisible()

        defer {
            window.isHidden = true
            previous?.makeKeyAndVisible()
        }

        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        let firstPass = collectAXItems(in: host.view)

        for _ in 0..<4 {
            RunLoop.main.run(until: Date().addingTimeInterval(0.03))
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
        }
        let settledPass = collectAXItems(in: host.view)

        let firstByLabel = Dictionary(firstPass.map { ($0.label, $0.frame) }, uniquingKeysWith: { a, _ in a })
        let settledByLabel = Dictionary(settledPass.map { ($0.label, $0.frame) }, uniquingKeysWith: { a, _ in a })

        var moved: [String] = []
        for (lbl, rectA) in firstByLabel {
            guard let rectB = settledByLabel[lbl] else { continue }
            let dx = abs(rectA.origin.x - rectB.origin.x)
            let dy = abs(rectA.origin.y - rectB.origin.y)
            let dw = abs(rectA.width - rectB.width)
            let dh = abs(rectA.height - rectB.height)
            let maxDelta = max(dx, dy, dw, dh)
            if maxDelta > 1.0 {
                moved.append("\(lbl): \(rectA) -> \(rectB) (maxDelta=\(String(format: "%.2f", maxDelta))pt)")
            }
        }
        XCTAssertTrue(
            moved.isEmpty,
            "\(context): WelcomeView moved across layout loops: \(moved.joined(separator: "; "))"
        )
        XCTAssertTrue(
            settledByLabel.keys.contains("Page one of four"),
            "\(context): Deterministic SwiftUI page indicator must announce 'Page one of four', got: \(Array(settledByLabel.keys))"
        )

        if dynamicType == .accessibility5 {
            XCTAssertTrue(
                hasVerticalScrollView(in: host.view),
                "\(context): WelcomeView pages should be vertically scrollable at AX5"
            )
        }

        if let renderDir = ProcessInfo.processInfo.environment["BL_WELCOME_RENDER_DIR"], !renderDir.isEmpty {
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            let img = UIGraphicsImageRenderer(bounds: window.bounds, format: fmt).image { _ in
                window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
            }
            if let data = img.pngData() {
                let dirURL = URL(fileURLWithPath: renderDir, isDirectory: true)
                try? FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
                try? data.write(to: dirURL.appendingPathComponent("welcome-after-\(context).png"))
            }
        }
    }

    func testWelcomeViewHoldsStillAcrossPhoneAX5AndIPadWidths14341() async throws {
        try await assertFirstRunHoldsStill(size: CGSize(width: 390, height: 844), dynamicType: .large, label: "390x844-large")
        try await assertFirstRunHoldsStill(size: CGSize(width: 390, height: 844), dynamicType: .accessibility5, label: "390x844-AX5")
        try await assertFirstRunHoldsStill(size: CGSize(width: 834, height: 1194), dynamicType: .large, label: "834x1194-large")
    }
}
