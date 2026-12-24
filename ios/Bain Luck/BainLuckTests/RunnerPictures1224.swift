import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

// Scratch only, on a throwaway branch that is never merged. These files draw screens of the app from answers of the
// server that stand beside them in tools/runner-pictures-1224. Everything in the answers is made up, and small drawings
// stand in for logos and photographs. The tests assert nothing about the app beyond "the picture was drawn".

/// Every address of a logo or a photograph in the made-up answers gets a small drawing. Nothing else is touched.
nonisolated final class RunnerDrawings1224: URLProtocol, @unchecked Sendable {
    static let folder: URL = {
        var url = URL(fileURLWithPath: #filePath)
        for _ in 0..<4 { url.deleteLastPathComponent() }
        return url.appendingPathComponent("tools/runner-pictures-1224", isDirectory: true)
    }()

    static let names: [(part: String, file: String)] = [
        ("example.invalid/larkmoor-compute", "firm-l"),
        ("nhl/500/made-up-gulls", "crest-gulls"),
        ("nhl/500/made-up-owls", "crest-owls"),
        ("mlb/500/made-up-1", "club-gulls"),
        ("mlb/500/made-up-2", "club-pilots"),
        ("mlb/500/made-up-3", "club-foxes"),
        ("Rear_of_rack", "rack"),
        ("Earthrise", "earth"),
        ("United_States_Capitol", "dome"),
        ("New_York_Stock_Exchange", "hall"),
        ("Lightning_in_Dallas", "bolt"),
        ("container_ship", "ship"),
        ("image.tmdb.org", "film"),
        ("wikimedia.org", "plain"),
        ("espncdn.com", "plain"),
    ]

    static func drawing(for url: URL?) -> Data? {
        guard let address = url?.absoluteString,
              let hit = names.first(where: { address.contains($0.part) }) else { return nil }
        return try? Data(contentsOf: folder.appendingPathComponent("\(hit.file).png"))
    }

    override class func canInit(with request: URLRequest) -> Bool { drawing(for: request.url) != nil }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let data = Self.drawing(for: request.url) ?? Data()
        let response = HTTPURLResponse(
            url: request.url!, statusCode: 200, httpVersion: "HTTP/1.1", headerFields: ["Content-Type": "image/png"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}

@MainActor
enum RunnerGiven1224 {
    /// One answer file, for example 16592_before.json. Its picture addresses are answered from the drawings.
    static func answer(_ name: String) throws -> [String: Any] {
        _ = URLProtocol.registerClass(RunnerDrawings1224.self)
        let data = try Data(contentsOf: RunnerDrawings1224.folder.appendingPathComponent("\(name).json"))
        let answer = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any], name)
        for address in Set(addresses(in: answer)) {
            guard let url = URL(string: address), let drawing = RunnerDrawings1224.drawing(for: url),
                  let response = HTTPURLResponse(
                      url: url, statusCode: 200, httpVersion: "HTTP/1.1",
                      headerFields: ["Content-Type": "image/png", "Cache-Control": "public, max-age=31536000"]) else { continue }
            URLCache.shared.storeCachedResponse(CachedURLResponse(response: response, data: drawing), for: URLRequest(url: url))
        }
        return answer
    }

    private static func addresses(in value: Any) -> [String] {
        if let text = value as? String { return text.hasPrefix("http") ? [text] : [] }
        if let list = value as? [Any] { return list.flatMap { addresses(in: $0) } }
        if let map = value as? [String: Any] { return map.values.flatMap { addresses(in: $0) } }
        return []
    }

    /// A part of an answer through the app's own model.
    static func read<T: Decodable>(_ type: T.Type, _ value: Any?) throws -> T {
        let data = try JSONSerialization.data(withJSONObject: XCTUnwrap(value))
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(type, from: data)
    }
}

/// Puts a screen, 390 points wide and light, into a window of the app and writes the picture and every stop that
/// VoiceOver makes on it to a folder which the hosted job reads back.
@MainActor
final class RunnerShot1224 {
    let host: UIViewController
    let window: UIWindow
    let bounds: CGRect
    private let suiteName: String

    init<V: View>(_ view: V, height: CGFloat) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let frame = CGRect(x: 0, y: 0, width: 390, height: height)
        let suiteName = "RunnerShot1224.\(UUID().uuidString)"
        let spare = UserDefaults(suiteName: suiteName) ?? .standard
        self.suiteName = suiteName
        let follows = FollowManager295A(defaults: spare)
        let alerts = GameAlertsPromptController295A(defaults: spare, requestPermissionHandler: {})
        let hosted = hostForMeasurement(
            view
                .environmentObject(PinManager(defaults: spare, allowLegacyGuestPins: false))
                .environmentObject(AuthManager(restoreOnInit: false))
                .environmentObject(NavigationCoordinator())
                .environment(\.followManager295A, follows)
                .environment(\.gameAlertsPrompt295A, alerts)
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact)
                .frame(width: 390, height: height, alignment: .top),
            at: .large
        )
        hosted.safeAreaRegions = []
        hosted.overrideUserInterfaceStyle = .light
        hosted.traitOverrides.horizontalSizeClass = .compact
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let made: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        made.frame = frame
        made.overrideUserInterfaceStyle = .light
        made.rootViewController = hosted
        made.isHidden = false
        made.makeKeyAndVisible()
        hosted.view.frame = frame
        self.host = hosted
        self.window = made
        self.bounds = frame
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.04))
        }
    }

    /// Lets loads finish: the main queue runs while this waits.
    func wait(_ seconds: Double) async {
        let until = Date().addingTimeInterval(seconds)
        while Date() < until {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try? await Task.sleep(for: .milliseconds(40))
        }
    }

    /// The picture as PNG, and beside it what VoiceOver says on it.
    func save(_ name: String) throws {
        let folder = URL(fileURLWithPath: "/tmp/runner-pictures", isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let format = UIGraphicsImageRendererFormat()
        format.scale = 2.0
        format.opaque = true
        format.preferredRange = .standard
        let image = UIGraphicsImageRenderer(size: bounds.size, format: format).image { context in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: context.cgContext)
            }
        }
        let png = try XCTUnwrap(image.pngData(), "no picture for \(name)")
        try png.write(to: folder.appendingPathComponent("\(name).png"))
        let words = DailyGameAXTreeCall227.strings(in: host.view).map { $0.replacingOccurrences(of: "\n", with: " ") }
        try Data((words.joined(separator: "\n") + "\n").utf8).write(to: folder.appendingPathComponent("\(name).txt"))
    }

    func close() {
        window.isHidden = true
        window.rootViewController = nil
        UserDefaults.standard.removePersistentDomain(forName: suiteName)
    }
}
