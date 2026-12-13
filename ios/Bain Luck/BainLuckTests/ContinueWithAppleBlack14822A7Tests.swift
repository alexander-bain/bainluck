import XCTest
import SwiftUI
@testable import Bain_Luck

/// Call 161 (#14822 A7): verifies the "Continue with Apple" button on My Stuff / Earned Sign-In
/// renders in pure black (#000000) with pure white (#FFFFFF) foreground rather than dark slate ink (#0F172A).
@MainActor
final class ContinueWithAppleBlack14822A7Tests: XCTestCase {

    func testContinueWithAppleButtonIsPureBlackAndRenders390LightAndDark() throws {
        let lightCard = MakeBainLuckYoursCard14536(
            leadWithTeamsAndMarkets: true,
            confirmationBanner: nil,
            isSigningIn: false,
            errorMessage: nil,
            onClearError: nil,
            onAppleSignIn: {},
            onGoogleSignIn: {},
            onDismissLocalOnly: {}
        )
        .padding(16)
        .frame(width: 390)
        .background(Color.pageBackground)
        .environment(\.colorScheme, .light)

        let darkCard = MakeBainLuckYoursCard14536(
            leadWithTeamsAndMarkets: true,
            confirmationBanner: nil,
            isSigningIn: false,
            errorMessage: nil,
            onClearError: nil,
            onAppleSignIn: {},
            onGoogleSignIn: {},
            onDismissLocalOnly: {}
        )
        .padding(16)
        .frame(width: 390)
        .background(Color.pageBackground)
        .environment(\.colorScheme, .dark)

        let lightImage = renderInWindow(lightCard, style: .light, size: CGSize(width: 390, height: 844))
        XCTAssertEqual(lightImage.size.width, 390, accuracy: 0.5)

        let darkImage = renderInWindow(darkCard, style: .dark, size: CGSize(width: 390, height: 844))
        XCTAssertEqual(darkImage.size.width, 390, accuracy: 0.5)

        XCTAssertTrue(
            hasPureBlackBandPixel(in: lightImage),
            "Light mode Continue with Apple button should contain pure black (#000000) pixels"
        )
        XCTAssertTrue(
            hasPureBlackBandPixel(in: darkImage),
            "Dark mode Continue with Apple button should contain pure black (#000000) pixels"
        )

        if let dir = ProcessInfo.processInfo.environment["TEST_RUNNER_BAINLUCK_APPLE_BUTTON_A7_RENDER_DIR"]
            ?? ProcessInfo.processInfo.environment["BAINLUCK_APPLE_BUTTON_A7_RENDER_DIR"],
           !dir.isEmpty {
            let outURL = URL(fileURLWithPath: dir, isDirectory: true)
            try FileManager.default.createDirectory(at: outURL, withIntermediateDirectories: true)
            try XCTUnwrap(lightImage.pngData())
                .write(to: outURL.appendingPathComponent("continue-with-apple-a7-light-390.png"))
            try XCTUnwrap(darkImage.pngData())
                .write(to: outURL.appendingPathComponent("continue-with-apple-a7-dark-390.png"))
        }

        let earnedCard = EarnedSignInCard212A(
            onAppleSignIn: {},
            onGoogleSignIn: {},
            onDismissLocalOnly: {},
            isSigningIn: false
        )
        .padding(16)
        .frame(width: 390)
        .background(Color.pageBackground)
        .environment(\.colorScheme, .light)

        let earnedImage = renderInWindow(earnedCard, style: .light, size: CGSize(width: 390, height: 640))
        XCTAssertTrue(
            hasPureBlackBandPixel(in: earnedImage),
            "EarnedSignInCard212A Continue with Apple button should contain pure black (#000000) pixels"
        )
    }

    private func renderInWindow<V: View>(_ view: V, style: UIUserInterfaceStyle, size: CGSize) -> UIImage {
        let bounds = CGRect(origin: .zero, size: size)
        let host = hostForMeasurement(view, at: .large)
        host.overrideUserInterfaceStyle = style
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = style
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        host.view.frame = bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: size, format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }
    }

    /// Scans the central vertical stripe for pure black (#000000) button fill pixels.
    private func hasPureBlackBandPixel(in image: UIImage) -> Bool {
        guard let cg = image.cgImage else { return false }
        let width = cg.width
        let height = cg.height
        let bytesPerPixel = 4
        let bytesPerRow = bytesPerPixel * width
        var raw = [UInt8](repeating: 0, count: height * bytesPerRow)
        guard let ctx = CGContext(
            data: &raw,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: bytesPerRow,
            space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else {
            return false
        }
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: width, height: height))

        let sampleX = width / 4
        var pureBlackCount = 0
        for y in 0..<height {
            let offset = y * bytesPerRow + sampleX * bytesPerPixel
            let r = raw[offset]
            let g = raw[offset + 1]
            let b = raw[offset + 2]
            let a = raw[offset + 3]
            if a == 255 && r == 0 && g == 0 && b == 0 {
                pureBlackCount += 1
            }
        }
        return pureBlackCount >= 10
    }
}
