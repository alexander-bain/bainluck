import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: the sheet behind the information button of a market without options, for #16449.
@MainActor
final class RunnerPic16449SheetTests: XCTestCase {
    func testDrawsTheSheetBehindTheInformationButton() async throws {
        let cases: [(id: String, name: String)] = [("1", "sheet"), ("21", "sheet-past")]
        for side in ["before", "now"] {
            let given = try RunnerGiven1224.answer("16449_\(side)")
            let pages = try XCTUnwrap(given["pages"] as? [String: Any])
            for one in cases {
                let page = try XCTUnwrap(pages[one.id] as? [String: Any], one.id)
                let market = try RunnerGiven1224.read(FuturesMarketDetail.self, page["detail"])
                let zone = try XCTUnwrap(TimeZone(identifier: "America/Los_Angeles"))
                let sheet = FuturesAtlasPresentation11666.build(market: market, now: Date(), timeZone: zone).detailsSheet
                let shot = RunnerShot1224(FuturesAtlasDetailsSheetView11666(details: sheet), height: 700)
                await shot.wait(0.6)
                try shot.save("16449-\(one.name)-\(side)")
                shot.close()
            }
        }
    }
}
