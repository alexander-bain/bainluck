import XCTest
@testable import Bain_Luck

/// #13263 — every price on "Where this number comes from" says when it is from: its
/// age when the server knows when it was read, else "As of 5:48 AM", the time the
/// server stored exactly that number. A price with neither says nothing.
final class SourceSheetRecordedTime13263Tests: XCTestCase {
    /// 6:00 AM Pacific on January 15, 2020, fixed (gotcha #44).
    private let now = Date(timeIntervalSince1970: 1_579_096_800)
    private let pacific = TimeZone(identifier: "America/Los_Angeles")!

    private func mark(_ sources: String, snakeCase: Bool = true) throws -> SourceMark {
        let decoder = JSONDecoder()
        if snakeCase { decoder.keyDecodingStrategy = .convertFromSnakeCase }
        return try decoder.decode(
            SourceMark.self,
            from: Data(#"{"state": "blend", "sources": [\#(sources)]}"#.utf8)
        )
    }

    private let stored = #"{"key": "kalshi", "name": "Kalshi", "probability": 0.61, "observed_at": null, "recorded_at": "2020-01-15T13:48:00Z"}"#
    private let storedYesterday = #"{"key": "polymarket", "name": "Polymarket", "probability": 0.6, "observed_at": null, "recorded_at": "2020-01-15T03:05:00.250000Z"}"#
    private let read = #"{"key": "betting", "name": "Sportsbooks", "probability": 0.63, "observed_at": "2020-01-15T13:55:00Z", "recorded_at": "2020-01-15T13:56:00Z", "count": 6}"#
    private let undated = #"{"key": "espn", "name": "ESPN", "probability": 0.64, "observed_at": null}"#

    func testEveryRowSaysWhenItsPriceIsFrom() throws {
        let served = try mark([stored, storedYesterday, read, undated].joined(separator: ","))
        // The app's shared clock writes these times, so this holds with or without a
        // time zone after them.
        let clock = { (time: String) in SourceMarkSheet.asOf(time, now: self.now, timeZone: self.pacific) }
        XCTAssertEqual(SourceMarkSheet.lines(served, now: now, timeZone: pacific), [
            .init(name: "Kalshi", price: "61%", age: clock("2020-01-15T13:48:00Z")),
            .init(name: "Polymarket", price: "60%", age: clock("2020-01-15T03:05:00.250000Z")),
            .init(name: "Sportsbooks (6)", price: "63%", age: "5m ago"),
            .init(name: "ESPN", price: "64%", age: nil),
        ])
        XCTAssertEqual(clock("2020-01-15T13:48:00Z")?.hasPrefix("As of 5:48 AM"), true)
        XCTAssertEqual(clock("2020-01-15T03:05:00.250000Z")?.hasPrefix("As of Jan 14, 7:05 PM"), true)
    }

    func testBothKeySpellingsDecodeAndAnUnreadableTimeSaysNothing() throws {
        XCTAssertEqual(try mark(stored).sources.first?.recordedAt, "2020-01-15T13:48:00Z")
        XCTAssertEqual(try mark(stored, snakeCase: false).sources.first?.recordedAt, "2020-01-15T13:48:00Z")
        for bad in ["\"this morning\"", "7", "null"] {
            let row = #"{"key": "kalshi", "name": "Kalshi", "probability": 0.61, "observed_at": null, "recorded_at": \#(bad)}"#
            let lines = SourceMarkSheet.lines(try mark(row), now: now, timeZone: pacific)
            XCTAssertEqual(lines, [.init(name: "Kalshi", price: "61%", age: nil)], "\(bad) keeps the row and prints no time")
        }
    }

    func testOneVenueSaysItInItsOneLine() throws {
        let one = SourceMark(state: .single, sources: [
            .init(key: "kalshi", name: "Kalshi", probability: 0.61, observedAt: nil, recordedAt: "2020-01-15T13:48:00Z"),
        ])
        let time = try XCTUnwrap(SourceMarkSheet.asOf("2020-01-15T13:48:00Z", now: now))
        XCTAssertTrue(time.hasPrefix("As of "))
        XCTAssertEqual(SourceMarkSheet.singleUnscaledAttribution(one, headline: "61%", now: now), "From Kalshi · \(time)")
        XCTAssertNil(SourceMarkSheet.asOf(nil, now: now))
    }
}
