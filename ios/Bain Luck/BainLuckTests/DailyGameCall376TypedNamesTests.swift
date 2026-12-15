import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
#endif

/// Guards Call 376 (#15642): the public board request carries `typed_names=true`,
/// both Daily board name prompts carry their required notices,
/// and typed-name public board rows expose Report/Block while excluding blocked names.
@MainActor
final class DailyGameCall376TypedNamesTests: XCTestCase {

    private nonisolated final class Call376BoardStubURLProtocol: URLProtocol, @unchecked Sendable {
        private static let lock = NSLock()
        nonisolated(unsafe) private static var capturedRequests: [URLRequest] = []
        nonisolated(unsafe) private static var responseData = Data()

        static func reset(responseData: Data) {
            lock.withLock {
                capturedRequests = []
                self.responseData = responseData
            }
        }

        static var recordedRequests: [URLRequest] {
            lock.withLock { capturedRequests }
        }

        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

        override func startLoading() {
            let body: Data = Self.lock.withLock {
                Self.capturedRequests.append(request)
                return Self.responseData
            }
            guard let url = request.url else {
                client?.urlProtocol(self, didFailWithError: URLError(.badURL))
                return
            }
            let response = HTTPURLResponse(
                url: url,
                statusCode: 200,
                httpVersion: "HTTP/1.1",
                headerFields: ["Content-Type": "application/json"]
            )!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: body)
            client?.urlProtocolDidFinishLoading(self)
        }

        override func stopLoading() {}
    }

    private static let syntheticBoardJSON = Data(#"""
    {
      "day": "2024-01-15",
      "edition_code": "ED-SYNTH-376",
      "page": 1,
      "page_size": 20,
      "total_count": 3,
      "total_pages": 1,
      "steps": [
        { "name": "Easy" },
        { "name": "Medium" },
        { "name": "Hard" }
      ],
      "entries": [
        {
          "entry_id": 101,
          "rank": 1,
          "nickname": "Sam",
          "points": 240,
          "step_points": [80, 80, 80],
          "step_labels": ["1/1", "1/1", "1/1"],
          "total_time_seconds": 60
        },
        {
          "entry_id": 102,
          "rank": 2,
          "nickname": "Maya",
          "points": 210,
          "step_points": [70, 70, 70],
          "step_labels": ["1/1", "1/1", "1/1"],
          "total_time_seconds": 72
        },
        {
          "entry_id": 103,
          "rank": 3,
          "nickname": "River",
          "points": 180,
          "step_points": [60, 60, 60],
          "step_labels": ["1/1", "1/1", "1/1"],
          "total_time_seconds": 85
        }
      ],
      "pure_luck": {
        "nickname": "Pure Luck",
        "is_pure_luck": true,
        "rank": 4,
        "points": 150,
        "step_points": [50, 50, 50],
        "step_labels": ["1/1", "1/1", "1/1"],
        "total_time_seconds": 90
      },
      "me": {
        "entry_id": 102,
        "rank": 2,
        "nickname": "Maya",
        "points": 210,
        "step_points": [70, 70, 70],
        "step_labels": ["1/1", "1/1", "1/1"],
        "total_time_seconds": 72
      }
    }
    """#.utf8)

    override func tearDown() {
        Call376BoardStubURLProtocol.reset(responseData: Data())
        super.tearDown()
    }

    func testPublicBoardRequestIncludesTypedNamesMarkerCall376() async throws {
        Call376BoardStubURLProtocol.reset(responseData: Self.syntheticBoardJSON)
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [Call376BoardStubURLProtocol.self]
        let client = APIClient(session: URLSession(configuration: config))

        let board = try await client.fetchDailyGamePublicBoard12619(
            day: "2024-01-15",
            page: 2,
            pageSize: 20,
            entryId: 102
        )
        XCTAssertEqual(board.entries.map(\.nickname), ["Sam", "Maya", "River"])

        let request = try XCTUnwrap(Call376BoardStubURLProtocol.recordedRequests.last)
        let url = try XCTUnwrap(request.url)
        let components = try XCTUnwrap(URLComponents(url: url, resolvingAgainstBaseURL: false))
        XCTAssertTrue(url.path.hasSuffix("/api/guess/board"))
        let query = Dictionary(
            uniqueKeysWithValues: (components.queryItems ?? []).map { ($0.name, $0.value ?? "") }
        )
        XCTAssertEqual(query["typed_names"], "true", "GET /api/guess/board must carry typed_names=true marker")
        XCTAssertEqual(query["day"], "2024-01-15")
        XCTAssertEqual(query["page"], "2")
        XCTAssertEqual(query["page_size"], "20")
        XCTAssertEqual(query["entry_id"], "102")
    }

    func testNameBoxCopySaysNameAndScoreShowOnTodaysBoardCall376() throws {
        let expectedSend = "Your friend sees this on the invite. Your name and score show on today's board."
        let expectedSheet = "Your name and score show on today's board. Up to 12 characters."
        XCTAssertEqual(DailyGameCopy12619.sendNameBody, expectedSend)
        XCTAssertEqual(DailyGameCopy12619.boardNameSheetBody, expectedSheet)
        for str in [DailyGameCopy12619.sendNameBody, DailyGameCopy12619.boardNameSheetBody] {
            XCTAssertFalse(str.contains("\u{2014}") || str.contains("\u{2013}") || str.contains("--"))
            let lower = str.lowercased()
            for banned in ["bet", "bets", "betting", "wager", "wagers", "sportsbook", "bookmaker", "oddsmaker", "odds"] {
                XCTAssertFalse(lower.range(of: "\\b\(banned)\\b", options: .regularExpression) != nil)
            }
        }

        #if os(iOS)
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        for (size, name) in [(DynamicTypeSize.large, "call376-send-name-390.png"), (DynamicTypeSize.accessibility5, "call376-send-name-ax5-390.png")] {
            let rendered = Self.renderAtPhoneWidth(
                DailyGameSendNameAskCard15642(
                    draft: .constant(""),
                    isBusy: false,
                    serverError: nil,
                    onClearError: {},
                    onSaveAndSend: {},
                    onSkip: {}
                )
                .padding(16)
                .background(DS.surface),
                dynamicType: size,
                height: size.isAccessibilitySize ? 460 : 300,
                fileName: name
            )
            let joined = rendered.strings.joined(separator: " | ")
            XCTAssertTrue(joined.contains(expectedSend), "Rendered send-name box (\(name)) missing expected notice: \(joined)")
        }
        #endif
    }

    func testPublicBoardTypedNamesExposeReportAndBlockAndHideBlockedRowsCall376() async throws {
        let response = try JSONDecoder().decode(DailyGamePublicBoardResponse12619.self, from: Self.syntheticBoardJSON)
        let vm = DailyGamePublicBoardViewModel12619 { _, _, _, _ in response }
        await vm.load(day: "2024-01-15", page: 1, entryId: 102)

        let suite = "Call376PublicBoard.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        let controller = DailyGameBoardReportController15010(
            store: DailyGameBoardReportedStore15010(defaults: defaults),
            blockedStore: DailyGameBoardBlockedNamesStore15642(defaults: defaults)
        ) { _, _ in
            DailyGameGuessEntryReportResponse15642(status: "reported", entryId: 101, day: "2024-01-15")
        }

        #if os(iOS)
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let before = Self.renderAtPhoneWidth(
            DailyGamePublicBoardCard12619(
                vm: vm,
                currentPlayerEntryId: 102,
                onPageChange: { _ in },
                onRetry: {},
                reportController: controller,
                isToday: true,
                groupEntryIds: []
            )
            .padding(16)
            .background(DS.surface),
            dynamicType: .large,
            height: 560,
            fileName: "call376-public-board-390.png"
        )
        let beforeJoined = before.strings.joined(separator: " | ")
        XCTAssertTrue(beforeJoined.contains("Sam"), beforeJoined)
        XCTAssertTrue(beforeJoined.contains("River"), beforeJoined)
        XCTAssertTrue(beforeJoined.contains("You"), beforeJoined)
        let menuActionCount = before.strings.filter { $0 == "More row actions" }.count
        XCTAssertEqual(menuActionCount, 2, "Every non-self typed-name row must expose More row actions (Report & Block): \(beforeJoined)")

        controller.blockName("River")
        let after = Self.renderAtPhoneWidth(
            DailyGamePublicBoardCard12619(
                vm: vm,
                currentPlayerEntryId: 102,
                onPageChange: { _ in },
                onRetry: {},
                reportController: controller,
                isToday: true,
                groupEntryIds: []
            )
            .padding(16)
            .background(DS.surface),
            dynamicType: .large,
            height: 520,
            fileName: "call376-public-board-blocked-390.png"
        )
        let visibleBoardText = after.strings.filter { !$0.contains("Blocked River") }.joined(separator: " | ")
        XCTAssertFalse(visibleBoardText.contains("River"), "Blocked typed name must not appear anywhere on the public board")
        XCTAssertTrue(visibleBoardText.contains("Sam"), visibleBoardText)
        #endif
    }

    #if os(iOS)
    private static func renderAtPhoneWidth<V: View>(
        _ view: V,
        dynamicType: DynamicTypeSize,
        height: CGFloat,
        fileName: String
    ) -> (strings: [String], image: UIImage) {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = scenes.first { $0.activationState == .foregroundActive } ?? scenes.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: height))
        window.frame = CGRect(x: 0, y: 0, width: 390, height: height)
        window.overrideUserInterfaceStyle = .light
        let host = UIHostingController(
            rootView: view
                .environment(\.colorScheme, .light)
                .environment(\.dynamicTypeSize, dynamicType)
                .frame(width: 390)
        )
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        host.view.frame = window.bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2
        let img = UIGraphicsImageRenderer(size: CGSize(width: 390, height: height), format: fmt).image { ctx in
            UIColor.white.setFill()
            ctx.fill(CGRect(x: 0, y: 0, width: 390, height: height))
            if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                window.layer.render(in: ctx.cgContext)
            }
        }
        let dir = ProcessInfo.processInfo.environment["CALL376_RENDER_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_CALL376_RENDER_DIR"]
            ?? NSTemporaryDirectory()
        if let png = img.pngData() {
            let dirURL = URL(fileURLWithPath: dir, isDirectory: true)
            try? FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
            try? png.write(to: dirURL.appendingPathComponent(fileName))
        }
        let labels = DailyGameAXTreeCall227.strings(in: host.view)
        return (labels, img)
    }
    #endif
}
