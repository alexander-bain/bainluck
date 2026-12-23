import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: the Play tab before and after today's game, with a made-up account of 3 games.
@MainActor
final class SweepPicCPlayTests: XCTestCase {
    private func edition(day: String) throws -> DailyGameEdition12619 {
        let json = """
        {
          "day": "\(day)",
          "today_day": "\(day)",
          "is_today": true,
          "edition_code": "W1",
          "frozen_at": "\(day)T14:00:00Z",
          "pack": {
            "id": "\(day)",
            "code": "W1",
            "asOf": "Dec 10, 6:00 AM PT",
            "perRound": 1,
            "steps": [
              {"name": "Easy", "how": "Pick higher or lower."}
            ],
            "coinTaps": [0],
            "topics": ["Odd stuff"],
            "cards": [
              {"id":"c1","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🛰️","extras":["🚀"],"prompt":"Launch occurs before Friday","short":"Rocket launch","context":"Manifest.","answer":42}
            ]
          }
        }
        """
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(json.utf8))
    }

    private func draw(_ vm: DailyGameViewModel12619, date: Date, _ name: String, schemes: [ColorScheme]) throws {
        for scheme in schemes {
            let view = NavigationStack {
                PlayDoorView14973(
                    isPlayedToday: vm.hasCompletedTodayOnDevice(date: date),
                    hasFinishedAnyGame: vm.hasFinishedAnyGame(date: date),
                    isSignedIn: true,
                    returningSummary: vm.returningPlayDoorSummary(date: date, playerGivenName: nil),
                    dailyDestination: { Text("Daily") },
                    rodeoDestination: { Text("Rodeo") },
                    showdownDestination: { Text("Showdown") }
                )
            }
            let shot = SweepShot1223(view, height: 844, scheme: scheme)
            try shot.save("\(name)-\(scheme == .dark ? "dark" : "light")")
            if scheme == .light {
                try SweepShot1223.saveText(shot.spokenStops(), "\(name)-spoken")
            }
            shot.close()
        }
    }

    func testPlayTabBeforeAndAfterTodaysGame() async throws {
        let suite = "SweepPicC.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let day = "2026-12-10"
        let made = try edition(day: day)
        let date = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-10T20:00:00Z"))
        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [SweepAccountStub1223.self]
        let api = APIClient(session: URLSession(configuration: cfg))
        await api.setAuthTokenProvider { "stub-session-token" }

        // 1. The account holds 3 games, 3 days in a row; today's game is not played yet.
        SweepAccountStub1223.replyJSON = [
            "day_pt": day, "daily_played": false, "daily_game": NSNull(), "daily_days_played": 3, "daily_streak": 3,
        ]
        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        let vm = DailyGameViewModel12619(loader: { made }, tracker: tracker, runClockLoop: false)
        await vm.refreshForPlayDoor(accountUserID: "acct-sample", date: date, api: api)
        try draw(vm, date: date, "play-1-before-todays-game", schemes: [.light])

        // 2. Today's game is finished on this phone and its save is still on the way.
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(dayPT: day, answers: [0], timedOutIndices: [])
        )
        await vm.refreshForPlayDoor(accountUserID: "acct-sample", date: date, api: api)
        try draw(vm, date: date, "play-2-finished-save-on-its-way", schemes: [.light, .dark])

        // 3. The save has arrived: the account holds 4 and 4.
        SweepAccountStub1223.replyJSON = [
            "day_pt": day,
            "daily_played": true,
            "daily_game": [
                "day_pt": day,
                "client_game_id": "ios-daily-2026-12-10",
                "edition_code": "W1",
                "step_times": [0],
                "answers": [["card_index": 0, "card_id": "c1", "guess_value": 0]],
            ],
            "daily_days_played": 4,
            "daily_streak": 4,
        ]
        await vm.refreshForPlayDoor(accountUserID: "acct-sample", date: date, api: api)
        try draw(vm, date: date, "play-3-save-arrived", schemes: [.light])
    }
}

private nonisolated final class SweepAccountStub1223: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var replyJSON: [String: Any] = [:]

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let isExpected = request.httpMethod == "GET" && request.url?.path == "/api/guess/me/games"
        let status = isExpected ? 200 : 400
        let data = (try? JSONSerialization.data(withJSONObject: Self.replyJSON)) ?? Data("{}".utf8)
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}
