import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: draws a made-up screen 390 points wide and writes the picture
/// and every stop VoiceOver makes on it to a folder the hosted job reads back.
@MainActor
final class SweepShot1223 {
    let host: UIViewController
    let window: UIWindow
    let bounds: CGRect

    init<V: View>(
        _ view: V, height: CGFloat, scheme: ColorScheme = .light, loops: Int = 14, size: DynamicTypeSize = .large
    ) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let style: UIUserInterfaceStyle = scheme == .dark ? .dark : .light
        let frame = CGRect(x: 0, y: 0, width: 390, height: height)
        let spare = UserDefaults(suiteName: "SweepShot1223.spare") ?? .standard
        let hosted = hostForMeasurement(
            view
                // Spares, so a view that asks for one never stops the run. A view's own come first.
                .environmentObject(PinManager(defaults: spare, allowLegacyGuestPins: false))
                .environmentObject(AuthManager(restoreOnInit: false))
                .environmentObject(NavigationCoordinator())
                .environment(\.colorScheme, scheme)
                .environment(\.horizontalSizeClass, .compact)
                .frame(width: 390, height: height, alignment: .top),
            at: size
        )
        hosted.safeAreaRegions = []
        hosted.overrideUserInterfaceStyle = style
        hosted.traitOverrides.horizontalSizeClass = .compact
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let made: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        made.frame = frame
        made.overrideUserInterfaceStyle = style
        made.rootViewController = hosted
        made.isHidden = false
        made.makeKeyAndVisible()
        hosted.view.frame = frame
        self.host = hosted
        self.window = made
        self.bounds = frame
        settle(loops)
    }

    func settle(_ loops: Int) {
        for _ in 0..<loops {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.04))
        }
    }

    /// Lets loads and dismissals finish: the main queue runs while this waits.
    func wait(_ seconds: Double) async {
        let until = Date().addingTimeInterval(seconds)
        while Date() < until {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try? await Task.sleep(for: .milliseconds(40))
        }
    }

    /// The whole window, with any sheet that is open over the screen.
    func saveWindow(_ name: String) throws {
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        fmt.preferredRange = .standard
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        let png = try XCTUnwrap(image.pngData())
        try png.write(to: Self.folder().appendingPathComponent("\(name).png"))
    }

    func close() {
        window.isHidden = true
        window.rootViewController = nil
    }

    static func folder() throws -> URL {
        let url = URL(fileURLWithPath: "/tmp/sweep1223/out", isDirectory: true)
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    func save(_ name: String) throws {
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        fmt.preferredRange = .standard
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }
        let png = try XCTUnwrap(image.pngData())
        try png.write(to: Self.folder().appendingPathComponent("\(name).png"))
    }

    static func saveText(_ lines: [String], _ name: String) throws {
        let text = lines.joined(separator: "\n") + "\n"
        try Data(text.utf8).write(to: folder().appendingPathComponent("\(name).txt"))
    }

    /// Every stop VoiceOver makes, in order: words, value, role, named actions.
    func spokenStops() -> [String] {
        var seen: Set<ObjectIdentifier> = []
        var out: [String] = []
        walk(host.view, seen: &seen, out: &out)
        return out
    }

    private func walk(_ element: NSObject, seen: inout Set<ObjectIdentifier>, out: inout [String]) {
        guard seen.insert(ObjectIdentifier(element)).inserted else { return }
        if let view = element as? UIView, view.isHidden || view.alpha < 0.01 { return }
        if element.accessibilityElementsHidden { return }
        if element.isAccessibilityElement {
            let words = (element.accessibilityLabel ?? "").replacingOccurrences(of: "\n", with: " ")
            var parts = ["\"\(words)\""]
            if let value = element.accessibilityValue, !value.isEmpty { parts.append("value \"\(value)\"") }
            let traits = element.accessibilityTraits
            var roles: [String] = []
            if traits.contains(.header) { roles.append("heading") }
            if traits.contains(.button) { roles.append("button") }
            if traits.contains(.selected) { roles.append("selected") }
            if traits.contains(.image) { roles.append("image") }
            if !roles.isEmpty { parts.append(roles.joined(separator: " ")) }
            let actions = (element.accessibilityCustomActions ?? []).map { $0.name }
            if !actions.isEmpty { parts.append("actions [\(actions.joined(separator: " | "))]") }
            out.append(parts.joined(separator: " ; "))
            return
        }
        var children: [NSObject] = []
        if let given = element.accessibilityElements as? [NSObject], !given.isEmpty {
            children = given
        } else {
            let count = element.accessibilityElementCount()
            if count != NSNotFound && count > 0 {
                for index in 0..<count {
                    if let child = element.accessibilityElement(at: index) as? NSObject {
                        children.append(child)
                    }
                }
            }
        }
        if children.isEmpty, let view = element as? UIView {
            children = view.subviews
        }
        for child in children {
            walk(child, seen: &seen, out: &out)
        }
    }
}
