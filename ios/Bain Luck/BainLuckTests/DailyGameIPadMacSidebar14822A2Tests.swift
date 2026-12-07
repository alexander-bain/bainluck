import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
#if canImport(AppKit)
import AppKit
#endif
import Vision
import XCTest
@testable import Bain_Luck

/// #14822 A2: Play is shown in both the iPad full-width sidebar and the Mac sidebar
/// when `dailyGameEnabled` is true, while Browse stays visible in both.
@MainActor
final class DailyGameIPadMacSidebar14822A2Tests: XCTestCase {

    // MARK: - Sidebar Destinations & Routing

    func testSidebarDestinationsIncludePlayAndKeepBrowseWhenEnabled() {
        let onItems = MacMainWindow10878.destinations(dailyGameEnabled: true)
        XCTAssertEqual(onItems.map(\.tab), [.myStuff, .discover, .play, .feed, .leagues, .search])
        XCTAssertEqual(onItems.map(\.title), ["My Stuff", "Discover", "Play", "Sports", "Browse", "Search"])

        let offItems = MacMainWindow10878.destinations(dailyGameEnabled: false)
        XCTAssertEqual(offItems.map(\.tab), [.myStuff, .discover, .feed, .leagues, .search])
        XCTAssertEqual(offItems.map(\.title), ["My Stuff", "Discover", "Sports", "Browse", "Search"])

        XCTAssertFalse(MacMainWindow10878.detailOnlyTabs(dailyGameEnabled: true).contains(.play))
        XCTAssertTrue(MacMainWindow10878.detailOnlyTabs(dailyGameEnabled: false).contains(.play))

        XCTAssertEqual(
            MacMainWindow10878.highlightedSidebarTab(for: .play, dailyGameEnabled: true),
            .play
        )
        XCTAssertEqual(
            MacMainWindow10878.highlightedSidebarTab(for: .play, dailyGameEnabled: false),
            .leagues
        )
    }

    func testGuessUniversalAndCustomLinksSelectPlayInSidebarLayout() throws {
        for raw in ["bainluck://guess", "https://bainluck.com/guess"] {
            let nav = NavigationCoordinator()
            nav.usesSidebarQuickLinks = true
            nav.dailyGameEnabledForTabRouting = true
            nav.selectedTab = .discover
            XCTAssertTrue(nav.handleURL(try XCTUnwrap(URL(string: raw))), raw)
            XCTAssertEqual(nav.selectedTab, .play, raw)
            XCTAssertEqual(
                MacMainWindow10878.highlightedSidebarTab(
                    for: nav.selectedTab,
                    dailyGameEnabled: nav.dailyGameEnabledForTabRouting
                ),
                .play,
                raw
            )
        }
    }

    // MARK: - Shared Helpers

    private func renderOutDir() -> URL? {
        guard let dir = ProcessInfo.processInfo.environment["BL_A2_RENDER_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_BL_A2_RENDER_DIR"],
              !dir.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func ocrStrings(cgImage: CGImage) throws -> [String] {
        let req = VNRecognizeTextRequest()
        #if os(macOS)
        req.recognitionLevel = .fast
        req.usesCPUOnly = true
        #else
        req.recognitionLevel = .accurate
        #endif
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cgImage, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }

    // MARK: - iPad Full-Width Sidebar Render (OS = iOS)

    #if os(iOS)
    func testIPadFullWidthSidebarShowsPlayAndBrowseTogether() throws {
        let nav = NavigationCoordinator()
        nav.dailyGameEnabledForTabRouting = true
        nav.usesSidebarQuickLinks = true
        nav.selectedTab = .preferences

        let auth = AuthManager()
        let pin = PinManager()

        let width: CGFloat = 1180
        let height: CGFloat = 820
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)

        let rootView = MainTabView(initialColumnVisibility: .all)
            .environmentObject(nav)
            .environmentObject(auth)
            .environmentObject(pin)
            .environment(\.horizontalSizeClass, .regular)
            .environment(\.colorScheme, .light)
            .frame(width: width, height: height)

        let host = hostForMeasurement(rootView, at: .large)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .regular

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        host.view.frame = bounds
        for _ in 0..<10 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }

        if let outDir = renderOutDir(), let png = image.pngData() {
            try png.write(to: outDir.appendingPathComponent("a2-ipad-sidebar-play-browse.png"))
        }

        let cg = try XCTUnwrap(image.cgImage)
        let lines = try ocrStrings(cgImage: cg)
        let joined = lines.joined(separator: " | ")
        XCTAssertTrue(lines.contains { $0.contains("Play") }, "Missing 'Play' in iPad full-width sidebar: \(joined)")
        XCTAssertTrue(lines.contains { $0.contains("Browse") }, "Missing 'Browse' in iPad full-width sidebar: \(joined)")
        XCTAssertTrue(lines.contains { $0.contains("Discover") }, "Missing 'Discover' in iPad full-width sidebar: \(joined)")
    }
    #endif

    // MARK: - Mac Sidebar Render (OS = macOS)

    #if os(macOS)
    func testMacSidebarWindowShowsPlayAndBrowseTogether() async throws {
        let nav = NavigationCoordinator()
        nav.dailyGameEnabledForTabRouting = true
        nav.usesSidebarQuickLinks = true
        nav.selectedTab = .preferences

        let auth = AuthManager()
        let pin = PinManager()

        let size = NSSize(width: 1100, height: 760)
        let rect = NSRect(origin: .zero, size: size)
        let window = NSWindow(
            contentRect: rect,
            styleMask: [.titled],
            backing: .buffered,
            defer: false
        )
        window.isReleasedWhenClosed = false
        window.appearance = NSAppearance(named: .aqua)

        let rootView = MacMainWindowView()
            .environmentObject(nav)
            .environmentObject(auth)
            .environmentObject(pin)
            .environment(\.colorScheme, .light)
            .frame(width: size.width, height: size.height)

        let hosting = NSHostingView(rootView: rootView)
        hosting.frame = rect
        window.contentView = hosting
        window.makeKeyAndOrderFront(nil)
        window.orderFrontRegardless()
        defer {
            window.contentView = nil
            window.orderOut(nil)
        }

        for _ in 0..<10 {
            try? await Task.sleep(nanoseconds: 50_000_000)
        }

        guard let view = window.contentView else {
            XCTFail("Missing window contentView")
            return
        }
        guard let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else {
            XCTFail("Could not allocate bitmap representation for MacMainWindowView")
            return
        }
        view.cacheDisplay(in: view.bounds, to: rep)

        if let png = rep.representation(using: .png, properties: [:]) {
            let attachment = XCTAttachment(data: png, uniformTypeIdentifier: "public.png")
            attachment.name = "a2-mac-sidebar-play-browse.png"
            attachment.lifetime = .keepAlways
            add(attachment)
            if let outDir = renderOutDir() {
                try? png.write(to: outDir.appendingPathComponent("a2-mac-sidebar-play-browse.png"))
            }
        }

        let cg = try XCTUnwrap(rep.cgImage)
        var lines: [String] = []
        do {
            lines = try ocrStrings(cgImage: cg)
        } catch {
            // Fallback when macOS App Sandbox blocks ANE/E5RT text recognition models:
            // inspect every NSTextField and accessibility label rendered inside the window.
            func collectLabels(_ view: NSView) -> [String] {
                var out: [String] = []
                if let tf = view as? NSTextField, !tf.stringValue.isEmpty {
                    out.append(tf.stringValue)
                }
                if let label = view.accessibilityLabel(), !label.isEmpty {
                    out.append(label)
                }
                for sub in view.subviews {
                    out.append(contentsOf: collectLabels(sub))
                }
                return out
            }
            lines = collectLabels(view)
        }
        let joined = lines.joined(separator: " | ")
        XCTAssertTrue(lines.contains { $0.contains("Play") }, "Missing 'Play' in Mac sidebar: \(joined)")
        XCTAssertTrue(lines.contains { $0.contains("Browse") }, "Missing 'Browse' in Mac sidebar: \(joined)")
        XCTAssertTrue(lines.contains { $0.contains("Discover") }, "Missing 'Discover' in Mac sidebar: \(joined)")
    }
    #endif
}
