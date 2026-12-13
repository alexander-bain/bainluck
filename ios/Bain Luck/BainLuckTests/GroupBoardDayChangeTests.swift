import XCTest
@testable import Bain_Luck

@MainActor
final class GroupBoardDayChangeTests: XCTestCase {
    func testSameGroupsOfflineNewDayCannotShowYesterdaysStandings() async {
        let first = "2030-01-10"
        let next = "2030-01-11"
        let code = "crew8f2a99"
        let vm = DailyGameGroupBoardViewModel12619(loader: { group, day in
            guard day == first else { throw URLError(.notConnectedToInternet) }
            return DailyGameGroupBoardResponse12619(day: first, editionCode: "fixture", groupCode: group,
                entries: [.init(entryId: 8, nickname: "Guest", points: 25, totalTimeSeconds: 10)])
        })
        await vm.load(groupCode: code, day: first)
        XCTAssertEqual(vm.rankedRows.count, 1)
        await vm.load(groupCode: code, day: next)
        XCTAssertEqual(vm.rankedRows.count, 0)
        guard case .failed = vm.state else { return XCTFail("Show today's load failure") }
        XCTAssertNil(vm.lastRefreshedAt)
    }
}
