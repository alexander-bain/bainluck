import XCTest
@testable import Bain_Luck

final class NoEmDashJob2Tests: XCTestCase {

    func testFirstFinishedGamePitchBannerHasNoLongDash() {
        let moment = AccountPitchMoment14536(kind: .firstFinishedGame, subjectName: nil)
        XCTAssertEqual(moment.confirmationBannerText, "Game finished. Saved on this iPhone")
        XCTAssertFalse(moment.confirmationBannerText.contains("—"))
        XCTAssertFalse(moment.confirmationBannerText.contains("–"))
    }
}
