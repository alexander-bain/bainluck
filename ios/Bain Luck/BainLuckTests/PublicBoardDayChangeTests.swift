import XCTest
@testable import Bain_Luck

@MainActor
final class PublicBoardDayChangeTests: XCTestCase {
    func testOfflineNewDayCannotShowYesterdaysScores() async {
        let first = "2030-01-10"
        let next = "2030-01-11"
        let vm = DailyGamePublicBoardViewModel12619 { day, _, _, _ in
            guard day == first else { throw URLError(.notConnectedToInternet) }
            return DailyGamePublicBoardResponse12619(
                day: first, editionCode: "fixture", totalCount: 1, page: 1, totalPages: 1,
                entries: [.init(entryId: 8, rank: 1, nickname: "Guest", points: 25)]
            )
        }
        await vm.loadIfNeeded(day: first)
        XCTAssertEqual(vm.previousPageLastPoints(for: 2), 25)
        await vm.loadIfNeeded(day: next)
        XCTAssertEqual(vm.state, .failed(DailyGameCopy12619.publicBoardLoadError))
        XCTAssertNil(vm.previousPageLastPoints(for: 2))
    }
}
