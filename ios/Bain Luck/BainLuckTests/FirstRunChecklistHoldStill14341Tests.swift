import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit

/// #14341: First-run checklist launch sheet must hold still when delayed discover/sports feeds arrive.
@MainActor
final class FirstRunChecklistHoldStill14341Tests: XCTestCase {

    private struct CapturedNode {
        let key: String
        let label: String
        let rect: CGRect
    }

    private let baseNow = ISO8601DateFormatter().date(from: "2026-12-13T18:00:00Z")!

    private func makeDefaults() -> UserDefaults {
        let suite = "bainluck.checklist14341.\(UUID().uuidString)"
        let d = UserDefaults(suiteName: suite)!
        d.removePersistentDomain(forName: suite)
        addTeardownBlock { d.removePersistentDomain(forName: suite) }
        return d
    }

    private func makeFeedItems(future: Bool = true) throws -> [FeedItem] {
        let anchor = future ? Date().addingTimeInterval(3600) : baseNow.addingTimeInterval(3600)
        let futureToday = ISO8601DateFormatter().string(from: anchor)
        let json = """
        {
          "items": [
            {
              "type": "event",
              "score": 95,
              "data": {
                "id": 9901,
                "sport": "basketball_nba",
                "home_team": "Boston Celtics",
                "away_team": "Harbor Hawks",
                "status": "scheduled",
                "commence_time": "\(futureToday)",
                "current_odds": {"home_probability": 0.62, "away_probability": 0.38, "home_rendered_percent": 62, "away_rendered_percent": 38}
              }
            },
            {
              "type": "event",
              "score": 90,
              "data": {
                "id": 9902,
                "sport": "icehockey_nhl",
                "home_team": "Metro Bears",
                "away_team": "Chicago Bulls",
                "status": "scheduled",
                "commence_time": "\(futureToday)",
                "current_odds": {"home_probability": 0.66, "away_probability": 0.34, "home_rendered_percent": 66, "away_rendered_percent": 34}
              }
            },
            {
              "type": "event",
              "score": 85,
              "data": {
                "id": 9903,
                "sport": "americanfootball_nfl",
                "home_team": "Detroit Lions",
                "away_team": "Bay Pelicans",
                "status": "scheduled",
                "commence_time": "\(futureToday)",
                "current_odds": {"home_probability": 0.71, "away_probability": 0.29, "home_rendered_percent": 71, "away_rendered_percent": 29}
              }
            },
            {
              "type": "bundle",
              "data": {
                "id": "story:champ-9910",
                "title": "Harbor League Finals",
                "category": "sports",
                "items": [],
                "collection_ref": {
                  "slug": "harbor-finals",
                  "title": "Harbor League Finals",
                  "kind": "championship"
                },
                "roundup_contract": {
                  "machinery_card": {
                    "slug": "harbor-finals",
                    "title": "Who wins the Harbor League Finals?",
                    "category": "Sports",
                    "outcome_count": 2,
                    "outcome_rows": [
                      {"name": "Harbor Hawks", "probability": 0.44},
                      {"name": "Metro Bears", "probability": 0.31}
                    ]
                  }
                }
              }
            }
          ],
          "total": 4,
          "limit": 10,
          "offset": 0,
          "has_more": false
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(FeedResponse.self, from: Data(json.utf8)).items
    }

    private func snapshotNodes(in root: UIView) -> [CapturedNode] {
        var list: [CapturedNode] = []
        var counts: [String: Int] = [:]
        var visited = Set<ObjectIdentifier>()

        func walk(_ obj: NSObject) {
            let oid = ObjectIdentifier(obj)
            guard visited.insert(oid).inserted, list.count < 350 else { return }

            let ident: String = (obj as? UIAccessibilityIdentification)?.accessibilityIdentifier
                ?? {
                    let sel = NSSelectorFromString("accessibilityIdentifier")
                    guard obj.responds(to: sel) else { return nil }
                    return obj.perform(sel)?.takeUnretainedValue() as? String
                }() ?? ""
            let rawIdent = ident.trimmingCharacters(in: .whitespacesAndNewlines)
            let rawLabel = (obj.accessibilityLabel ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if !rawIdent.isEmpty || !rawLabel.isEmpty {
                let frame = (obj as? UIView).map { $0.convert($0.bounds, to: nil) } ?? obj.accessibilityFrame
                if frame.width > 1, frame.height > 1, !rawLabel.contains("Vertical scroll bar"), !rawLabel.contains("Horizontal scroll bar") {
                    let base = !rawIdent.isEmpty ? rawIdent : String(rawLabel.prefix(36))
                    let n = (counts[base] ?? 0) + 1
                    counts[base] = n
                    list.append(CapturedNode(key: "\(base)#\(n)", label: rawLabel.isEmpty ? rawIdent : rawLabel, rect: frame))
                }
            }
            if let els = obj.accessibilityElements as? [NSObject] {
                for el in els { walk(el) }
            }
            let count = obj.accessibilityElementCount()
            if count != NSNotFound, count > 0 {
                for i in 0..<min(count, 250) {
                    if let child = obj.accessibilityElement(at: i) as? NSObject {
                        walk(child)
                    }
                }
            }
            if let v = obj as? UIView {
                for sub in v.subviews { walk(sub) }
            }
        }
        walk(root)
        return list
    }

    private actor AsyncGate14341 {
        private var released = false
        private var waiters: [CheckedContinuation<Void, Never>] = []
        func wait() async {
            if released { return }
            await withCheckedContinuation { waiters.append($0) }
        }
        func release() {
            released = true
            let pending = waiters
            waiters.removeAll()
            pending.forEach { $0.resume() }
        }
    }

    func testChecklistLaunchSheetHoldsStillWhenDelayedRowsArrive14341() async throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let widths: [(label: String, width: CGFloat, size: DynamicTypeSize)] = [
            ("iPhone 390", 390, .large),
            ("AX5 390", 390, .accessibility5),
            ("iPad 834", 834, .large),
        ]

        for futureFlag in [false, true] {
            let items = try makeFeedItems(future: futureFlag)
            for w in widths {
                let d = makeDefaults()
                let gate = AsyncGate14341()
                let coord = FirstRunChecklistCoordinatorVM364A(
                    defaults: d,
                    discoverLoader: {
                        await gate.wait()
                        return items
                    },
                    sportsLoader: {
                        await gate.wait()
                        return items
                    }
                )
                let bounds = CGRect(x: 0, y: 0, width: w.width, height: 900)
                let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
                let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
                window.frame = bounds
                window.overrideUserInterfaceStyle = .light
                let sizeClass: UserInterfaceSizeClass = w.width >= 700 ? .regular : .compact
                let uiSizeClass: UIUserInterfaceSizeClass = w.width >= 700 ? .regular : .compact
                let view = FirstRunChecklistRootView364A(
                    entryPoint: "first_launch",
                    coordinatorVM: coord
                )
                .environment(\.followManager295A, FollowManager295A(defaults: d))
                .environment(\.firstRunChecklistStore364A, FirstRunChecklistStore364A(defaults: d))
                .environmentObject(AuthManager(restoreOnInit: false))
                .environmentObject(PinManager(defaults: d, allowLegacyGuestPins: false))
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, sizeClass)
                .frame(width: w.width, height: 900)

                let host = hostForMeasurement(view, at: w.size)
                host.safeAreaRegions = []
                host.overrideUserInterfaceStyle = .light
                host.traitOverrides.horizontalSizeClass = uiSizeClass
                host.view.frame = bounds
                window.rootViewController = host
                window.makeKeyAndVisible()
                defer {
                    host.willMove(toParent: nil)
                    window.rootViewController = nil
                    window.isHidden = true
                }

                for _ in 0..<6 {
                    host.view.setNeedsLayout()
                    host.view.layoutIfNeeded()
                    try? await Task.sleep(for: .milliseconds(25))
                }
                let before = snapshotNodes(in: host.view)

                try? await Task.sleep(for: .milliseconds(150))
                await gate.release()
                try? await Task.sleep(for: .milliseconds(250))
                for _ in 0..<6 {
                    host.view.setNeedsLayout()
                    host.view.layoutIfNeeded()
                    try? await Task.sleep(for: .milliseconds(25))
                }
                let after = snapshotNodes(in: host.view)

                let byKey = Dictionary(before.map { ($0.key, $0) }, uniquingKeysWith: { f, _ in f })
                var worstShift: CGFloat = 0
                var worstDesc = ""
                for node in after {
                    guard let prev = byKey[node.key] else { continue }
                    let dx = node.rect.minX - prev.rect.minX
                    let dy = node.rect.minY - prev.rect.minY
                    let dh = node.rect.height - prev.rect.height
                    let s = max(abs(dx), max(abs(dy), abs(dh)))
                    if s > worstShift {
                        worstShift = s
                        worstDesc = "\(node.key) '\(node.label.prefix(26))' dx=\(String(format: "%.1f", dx)) dy=\(String(format: "%.1f", dy)) dh=\(String(format: "%.1f", dh))"
                    }
                }
                XCTAssertLessThanOrEqual(
                    worstShift,
                    1.0,
                    "[future=\(futureFlag) \(w.label)] Checklist launch sheet shifted \(String(format: "%.1f", worstShift))pt: \(worstDesc)"
                )
            }
        }
    }

    private func makeTwoLineFeedItems() throws -> [FeedItem] {
        let futureToday = ISO8601DateFormatter().string(from: Date().addingTimeInterval(3600))
        let json = """
        {
          "items": [
            {
              "type": "event",
              "score": 95,
              "data": {
                "id": 9911,
                "sport": "basketball_nba",
                "home_team": "Harbor City Cavaliers",
                "away_team": "Northside Hawks",
                "status": "scheduled",
                "commence_time": "\(futureToday)",
                "current_odds": {"home_probability": 0.62, "away_probability": 0.38, "home_rendered_percent": 62, "away_rendered_percent": 38}
              }
            },
            {
              "type": "event",
              "score": 90,
              "data": {
                "id": 9912,
                "sport": "icehockey_nhl",
                "home_team": "Pacific Bay Bruins",
                "away_team": "Metro Bears",
                "status": "scheduled",
                "commence_time": "\(futureToday)",
                "current_odds": {"home_probability": 0.66, "away_probability": 0.34, "home_rendered_percent": 66, "away_rendered_percent": 34}
              }
            },
            {
              "type": "event",
              "score": 85,
              "data": {
                "id": 9913,
                "sport": "americanfootball_nfl",
                "home_team": "Riverfront Ravens",
                "away_team": "Bay Pelicans",
                "status": "scheduled",
                "commence_time": "\(futureToday)",
                "current_odds": {"home_probability": 0.71, "away_probability": 0.29, "home_rendered_percent": 71, "away_rendered_percent": 29}
              }
            },
            {
              "type": "bundle",
              "score": 88,
              "data": {
                "id": "story:champ-9920",
                "title": "Academy Awards: Best Picture",
                "kind": "roundup",
                "items": [],
                "collection_ref": {
                  "slug": "best-picture-awards",
                  "name": "Academy Awards: Best Picture"
                },
                "roundup": {
                  "kicker": "ENTERTAINMENT \u{00B7} BEST PICTURE",
                  "tag": "ENTERTAINMENT",
                  "footer": "Open set",
                  "rows": [
                    {"market_id": 99201, "label": "Harbor Dawn Film", "probability": 0.44, "rendered_percent": 44},
                    {"market_id": 99202, "label": "Signal Hill", "probability": 0.31, "rendered_percent": 31}
                  ],
                  "machinery_card": {
                    "slug": "best-picture-awards",
                    "form_id": "contender_spotlight",
                    "kicker": "ENTERTAINMENT \u{00B7} BEST PICTURE",
                    "title": "Who wins Best Picture?",
                    "footer": "Open set",
                    "rows": [
                      {"outcome_id": 1, "market_id": 99201, "name": "Harbor Dawn Championship Film", "probability": 0.44, "rendered_percent": 44},
                      {"outcome_id": 2, "market_id": 99202, "name": "Signal Hill", "probability": 0.31, "rendered_percent": 31}
                    ]
                  }
                }
              }
            }
          ],
          "total": 4,
          "limit": 10,
          "offset": 0,
          "has_more": false
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(FeedResponse.self, from: Data(json.utf8)).items
    }

    func testChecklistLaunchSheetHoldsStillWithTwoLineSetAndAlertExamples14341() async throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let items = try makeTwoLineFeedItems()
        let widths: [(label: String, width: CGFloat, size: DynamicTypeSize)] = [
            ("iPhone 390", 390, .large),
            ("AX5 390", 390, .accessibility5),
            ("iPad 834", 834, .large),
        ]

        for w in widths {
            let d = makeDefaults()
            let gate = AsyncGate14341()
            let coord = FirstRunChecklistCoordinatorVM364A(
                defaults: d,
                discoverLoader: {
                    await gate.wait()
                    return items
                },
                sportsLoader: {
                    await gate.wait()
                    return items
                }
            )
            let bounds = CGRect(x: 0, y: 0, width: w.width, height: 900)
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            window.frame = bounds
            window.overrideUserInterfaceStyle = .light
            let sizeClass: UserInterfaceSizeClass = w.width >= 700 ? .regular : .compact
            let uiSizeClass: UIUserInterfaceSizeClass = w.width >= 700 ? .regular : .compact
            let view = FirstRunChecklistRootView364A(
                entryPoint: "first_launch",
                coordinatorVM: coord
            )
            .environment(\.followManager295A, FollowManager295A(defaults: d))
            .environment(\.firstRunChecklistStore364A, FirstRunChecklistStore364A(defaults: d))
            .environmentObject(AuthManager(restoreOnInit: false))
            .environmentObject(PinManager(defaults: d, allowLegacyGuestPins: false))
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, sizeClass)
            .frame(width: w.width, height: 900)

            let host = hostForMeasurement(view, at: w.size)
            host.safeAreaRegions = []
            host.overrideUserInterfaceStyle = .light
            host.traitOverrides.horizontalSizeClass = uiSizeClass
            host.view.frame = bounds
            window.rootViewController = host
            window.makeKeyAndVisible()
            defer {
                host.willMove(toParent: nil)
                window.rootViewController = nil
                window.isHidden = true
            }

            for _ in 0..<6 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try? await Task.sleep(for: .milliseconds(25))
            }
            let before = snapshotNodes(in: host.view)

            try? await Task.sleep(for: .milliseconds(150))
            await gate.release()
            try? await Task.sleep(for: .milliseconds(250))
            for _ in 0..<6 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try? await Task.sleep(for: .milliseconds(25))
            }
            let after = snapshotNodes(in: host.view)
            XCTAssertTrue(
                coord.content.setsRowPreview?.subtitle.contains("Harbor Dawn") == true,
                "Expected loaded sets subtitle, got: \(coord.content.setsRowPreview?.subtitle ?? "nil")"
            )

            let byKey = Dictionary(before.map { ($0.key, $0) }, uniquingKeysWith: { f, _ in f })
            var worstShift: CGFloat = 0
            var worstDesc = ""
            for node in after {
                guard let prev = byKey[node.key] else { continue }
                let dx = node.rect.minX - prev.rect.minX
                let dy = node.rect.minY - prev.rect.minY
                let dh = node.rect.height - prev.rect.height
                let s = max(abs(dx), max(abs(dy), abs(dh)))
                if s > worstShift {
                    worstShift = s
                    worstDesc = "\(node.key) '\(node.label.prefix(26))' dx=\(String(format: "%.1f", dx)) dy=\(String(format: "%.1f", dy)) dh=\(String(format: "%.1f", dh))"
                }
            }
            XCTAssertLessThanOrEqual(
                worstShift,
                1.0,
                "[\(w.label)] Two-line checklist shifted \(String(format: "%.1f", worstShift))pt: \(worstDesc)"
            )
        }
    }
}
#endif
