import SwiftUI
import XCTest
@testable import Bain_Luck

@MainActor
final class DatedGroupInvitationTests: XCTestCase {
    func testPriorDayInvitationNeverAttachesTodaysAnswersToTheGroup() throws {
        let nav = NavigationCoordinator()
        nav.dailyGameEnabledForTabRouting = true
        let now = Date()
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = try XCTUnwrap(TimeZone(identifier: "America/Los_Angeles"))
        let yesterday = DailyGameBadge625A.pacificDayString(
            for: try XCTUnwrap(calendar.date(byAdding: .day, value: -1, to: now))
        )
        let base = "bainluck://guess?group=daygroup12"
        XCTAssertTrue(nav.handleURL(try XCTUnwrap(URL(string: base))))
        XCTAssertEqual(nav.activeDailyGameGroupCode, "daygroup12")
        XCTAssertTrue(nav.handleURL(try XCTUnwrap(URL(string: "\(base)&day=\(yesterday)"))))
        XCTAssertEqual(nav.selectedTab, .play)
        XCTAssertNil(nav.activeDailyGameGroupCode)

        let heading = DailyGameGroupBoardLogic12619.earlierBoardHeading(forDayPT: "2026-12-08")
        XCTAssertEqual(heading, "Board for Tuesday, December 8")
        XCTAssertFalse(heading.contains("2026-12-08"))
    }

    #if os(iOS)
    func testEarlierGroupBoardSheetRendersCleanlyAt390AndAX5WithMadeUpNames() async throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let outDir = (ProcessInfo.processInfo.environment["BL_15395_RENDER_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_BL_15395_RENDER_DIR"])
            .map { URL(fileURLWithPath: $0, isDirectory: true) }
        if let outDir {
            try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
        }

        let day = "2026-12-03"
        let response = DailyGameGroupBoardResponse12619(
            day: day,
            editionCode: "fixture",
            groupCode: "crew8f2a99",
            entries: [
                .init(entryId: 1, nickname: "Jordan", points: 184, totalTimeSeconds: 92),
                .init(entryId: 2, nickname: "Taylor", points: 171, totalTimeSeconds: 108),
            ]
        )
        let vm = DailyGameGroupBoardViewModel12619(loader: { _, _ in response })
        await vm.load(groupCode: "crew8f2a99", day: day)

        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        for (size, suffix) in [
            (DynamicTypeSize.large, "default"),
            (DynamicTypeSize.accessibility5, "ax5"),
        ] {
            let sheet = EarlierGroupBoardSheet(
                board: .init(group: "crew8f2a99", day: day),
                model: vm
            )
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)
            .frame(width: 390, height: 844)
            let host = hostForMeasurement(sheet, at: size)
            host.safeAreaRegions = []
            host.overrideUserInterfaceStyle = .light
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            window.frame = bounds
            window.overrideUserInterfaceStyle = .light
            window.rootViewController = host
            window.isHidden = false
            window.makeKeyAndVisible()
            for _ in 0..<8 {
                host.view.frame = bounds
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.main.run(until: Date().addingTimeInterval(0.03))
            }
            let img = UIGraphicsImageRenderer(bounds: bounds).image { _ in
                _ = host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
            }
            if let outDir {
                try img.pngData()?.write(to: outDir.appendingPathComponent("15395-row18-earlier-board-\(suffix)-390.png"))
            }
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
            XCTAssertTrue(strings.contains { $0.contains("Board for Thursday, December 3") }, "Missing title at \(suffix): \(strings)")
            XCTAssertFalse(strings.contains { $0.contains(day) }, "Heading leaked stored day form at \(suffix): \(strings)")
            XCTAssertTrue(strings.contains { $0.contains("Jordan") }, "Missing entry row at \(suffix): \(strings)")
            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
            XCTAssertTrue(ellipses.isEmpty, "Unexpected truncation in EarlierGroupBoardSheet at \(suffix): \(ellipses)")
            window.isHidden = true
            window.rootViewController = nil
        }
    }
    #endif
}
