import Foundation
import ObjectiveC
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged. Stands in for the server behind the real Taste Arena screen, its real
/// model and its real client. The pairs are made up. Like the server, it keeps the pair it dealt for a
/// key and never deals a card twice without one.
nonisolated final class ArenaStandIn1223: @unchecked Sendable {
    static let shared = ArenaStandIn1223()

    private let lock = NSLock()
    private var original: IMP?
    private var answered = 0
    private var waiting: [String: Any]?
    private var kept: [String: [String: Any]] = [:]
    private var offered: [String: Any]?
    private var losesNextReply = false
    private var asks = 0
    private var firstKey: String?
    private var lines: [String] = []

    func start(answered: Int, pair: [String: Any], losesFirstReply: Bool) {
        lock.lock(); defer { lock.unlock() }
        self.answered = answered
        waiting = pair
        kept = [:]
        offered = nil
        losesNextReply = losesFirstReply
        asks = 0
        firstKey = nil
    }

    func note(_ line: String) {
        lock.lock(); defer { lock.unlock() }
        lines.append(line)
    }

    func takeLines() -> [String] {
        lock.lock(); defer { lock.unlock() }
        let out = lines
        lines = []
        return out
    }

    /// The app blocks its own server under test. This answers the Arena's addresses instead and leaves
    /// every other request blocked.
    func install() {
        guard original == nil,
              let method = class_getInstanceMethod(
                ProductionNetworkBlockerURLProtocol15087.self, #selector(URLProtocol.startLoading))
        else { return }
        let old = method_getImplementation(method)
        original = old
        let answer: @convention(block) (AnyObject) -> Void = { object in
            typealias Load = @convention(c) (AnyObject, Selector) -> Void
            guard let proto = object as? URLProtocol, let url = proto.request.url,
                  url.path.hasPrefix("/api/admin/taste-arena/")
            else {
                unsafeBitCast(old, to: Load.self)(object, #selector(URLProtocol.startLoading))
                return
            }
            guard let body = ArenaStandIn1223.shared.reply(to: url),
                  let data = try? JSONSerialization.data(withJSONObject: body),
                  let response = HTTPURLResponse(
                    url: url, statusCode: 200, httpVersion: "HTTP/1.1",
                    headerFields: ["Content-Type": "application/json"])
            else {
                proto.client?.urlProtocol(proto, didFailWithError: URLError(.networkConnectionLost))
                return
            }
            proto.client?.urlProtocol(proto, didReceive: response, cacheStoragePolicy: .notAllowed)
            proto.client?.urlProtocol(proto, didLoad: data)
            proto.client?.urlProtocolDidFinishLoading(proto)
        }
        method_setImplementation(method, imp_implementationWithBlock(answer))
    }

    func uninstall() {
        guard let old = original,
              let method = class_getInstanceMethod(
                ProductionNetworkBlockerURLProtocol15087.self, #selector(URLProtocol.startLoading))
        else { return }
        method_setImplementation(method, old)
        original = nil
    }

    private var clover: [String: Any] {
        [
            "xp": 360 + answered, "stage": 3, "stage_name": "Line Hound", "min_xp": 320, "next_stage_xp": 650,
            "streak": 4, "duels_today": answered / 2, "duels_total": answered / 2, "mood": "curious",
            "last_quip": "Two cards, zero spoilers. Guess first, judge second.",
        ]
    }

    /// No reward is set, so no amount shows in the picture.
    private var wallet: [String: Any] {
        [
            "rate_cents": 0, "earned_today_cents": 0, "unpaid_balance_cents": 0, "lifetime_paid_cents": 0,
            "recent_payouts": [Any](),
        ]
    }

    private func deck(_ mode: String, _ label: String, offeredCards: Int, pairable: Int) -> [String: Any] {
        [
            "mode": mode, "wave_label": "Wave 21", "batch_id": NSNull(), "batch_label": label,
            "completed_cards": answered, "answered_cards": answered, "offered_unanswered_cards": offeredCards,
            "unpaired_cards": 0, "total_cards": 50, "remaining_cards": pairable,
            "all_answered": mode == "wave_complete", "no_pairs_available": mode == "no_pairs_left",
            "wave_complete": mode == "wave_complete",
        ]
    }

    private func stop(_ deck: [String: Any]) -> [String: Any] {
        let blank: [String: Any] = [
            "id": 0, "title": "", "category": "", "date_line": "", "kind": "binary", "options": [Any](),
        ]
        return ["duel_id": "stop_made_up", "card_a": blank, "card_b": blank, "deck": deck]
    }

    private func reply(to url: URL) -> [String: Any]? {
        lock.lock(); defer { lock.unlock() }
        switch url.lastPathComponent {
        case "state":
            return [
                "user_id": 7, "clover": clover, "wallet": wallet, "is_owner": false, "has_previous_duel": false,
            ]
        case "next-duel":
            let key = URLComponents(url: url, resolvingAgainstBaseURL: false)?
                .queryItems?.first { $0.name == "client_request_id" }?.value
            asks += 1
            let sent = key == nil ? "no key"
                : firstKey == nil ? "a key" : key == firstKey ? "the same key again" : "a new key"
            if firstKey == nil { firstKey = key }
            let result: [String: Any]
            let dealt: String
            if let key, let before = kept[key] {
                result = before
                dealt = "the pair already dealt for that key"
            } else if var pair = waiting {
                pair["deck"] = deck(
                    "staged_wave", "Wave 21 · Discover", offeredCards: 0, pairable: 50 - answered)
                waiting = nil
                offered = pair
                if let key { kept[key] = pair }
                result = pair
                dealt = "a pair not shown before"
            } else if answered >= 50 {
                result = stop(deck("wave_complete", "Wave 21 Complete", offeredCards: 0, pairable: 0))
                dealt = "no pair: every card in the set is answered"
            } else {
                result = stop(deck(
                    "no_pairs_left", "Wave 21 · No pairs left", offeredCards: offered == nil ? 0 : 2, pairable: 0))
                dealt = "no pair: the last two cards were already offered"
            }
            let lost = losesNextReply
            losesNextReply = false
            lines.append("request \(asks) for a pair: the app sent \(sent); the server answers with \(dealt)"
                + (lost ? "; that reply is lost on the way" : ""))
            return lost ? nil : result
        case "turn":
            guard let pair = offered else { return nil }
            answered = min(50, answered + 2)
            offered = nil
            lines.append("the answer for the pair on screen is saved")
            let first: [[String: Any]] = shares(pair["card_a"], [58, 42])
            let second: [[String: Any]] = shares(pair["card_b"], [46, 33, 21])
            return [
                "actual_a": 58, "actual_b": 46, "options_a": first, "options_b": second,
                "reveal_line_a": "Nailed the favorite · Marlow Finch leads at 58%.",
                "reveal_line_b": "Plot twist · 13 pts off — The Paper Lighthouse leads at 46%.",
                "accuracy_a_pts": 0, "accuracy_b_pts": 13, "earned_cents": 0, "xp_gained": 14, "stage_up": false,
                "revised": false, "clover_state": clover, "wallet": wallet,
                "quip": "Clean round. Real preferences beat guesswork every day.",
            ]
        default:
            return nil
        }
    }

    private func shares(_ card: Any?, _ percents: [Int]) -> [[String: Any]] {
        let options = (card as? [String: Any])?["options"] as? [[String: Any]] ?? []
        var out: [[String: Any]] = []
        for (option, percent) in zip(options, percents) {
            var row = option
            row["pct"] = percent
            out.append(row)
        }
        return out
    }
}

/// Scratch only, never merged: the Arena on a phone, with made-up pairs.
@MainActor
final class SweepPicJArenaTests: XCTestCase {
    private let keptKeys = "taste_arena_pending_deal_keys"

    override func setUp() {
        super.setUp()
        UserDefaults.standard.removeObject(forKey: keptKeys)
        ArenaStandIn1223.shared.install()
    }

    override func tearDown() {
        ArenaStandIn1223.shared.uninstall()
        UserDefaults.standard.removeObject(forKey: keptKeys)
        super.tearDown()
    }

    private func card(_ id: Int, _ title: String, _ category: String, _ line: String, _ names: [String]) -> [String: Any] {
        let labels: [String] = names.isEmpty ? ["Yes", "No"] : names
        var options: [[String: Any]] = []
        for (index, name) in labels.enumerated() {
            options.append(["index": index, "id": "\(id)-\(index)", "label": name])
        }
        return [
            "id": id, "title": title, "category": category, "date_line": line,
            "kind": names.isEmpty ? "binary" : "multi", "options": options,
        ]
    }

    private var firstPair: [String: Any] {
        [
            "duel_id": "made_up_first",
            "card_a": card(801, "Will the Harbor Bridge open before spring?", "News", "Closes Mar 20", []),
            "card_b": card(802, "Will it snow in Larkmoor on New Year's Day?", "Weather", "Closes Jan 1", []),
        ]
    }

    private var lastPair: [String: Any] {
        [
            "duel_id": "made_up_last",
            "card_a": card(849, "Who wins the Larkmoor Open final?", "Tennis", "Sunday", ["Marlow Finch", "Juniper Vale"]),
            "card_b": card(850, "Which film wins Best Picture at the Lantern Awards?", "Film", "Closes Feb 28",
                           ["The Paper Lighthouse", "Nine Quiet Rivers", "Salt and Comets"]),
        ]
    }

    private func open(_ height: CGFloat) async -> SweepShot1223 {
        let shot = SweepShot1223(TasteArenaView(), height: height, loops: 2)
        await shot.wait(2.5)
        return shot
    }

    private func find(_ shot: SweepShot1223, _ words: String) -> NSObject? {
        DailyGameAXTreeCall227.element(in: shot.host.view, matchingLabel: { $0.contains(words) })
    }

    /// Presses the button that carries `words`, as a person would.
    private func press(_ shot: SweepShot1223, _ words: String) async {
        guard let button = find(shot, words) else {
            ArenaStandIn1223.shared.note("could not find \(words)")
            return
        }
        if !button.accessibilityActivate() { ArenaStandIn1223.shared.note("\(words) did not take the press") }
        await shot.wait(0.8)
    }

    /// The top of the screen only: the line under an answered pair carries a reward, which stays out.
    private func saveTop(_ shot: SweepShot1223, _ name: String, points: CGFloat) throws {
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        fmt.preferredRange = .standard
        let size = CGSize(width: shot.bounds.width, height: points)
        let image = UIGraphicsImageRenderer(size: size, format: fmt).image { _ in
            _ = shot.host.view.drawHierarchy(in: shot.host.view.bounds, afterScreenUpdates: true)
        }
        let png = try XCTUnwrap(image.pngData())
        try png.write(to: SweepShot1223.folder().appendingPathComponent("\(name).png"))
    }

    func testTheFirstPairOfASet() async throws {
        ArenaStandIn1223.shared.start(answered: 0, pair: firstPair, losesFirstReply: false)
        let shot = await open(1000)
        try shot.save("arena-1-first-pair")
        try SweepShot1223.saveText(shot.spokenStops(), "arena-1-first-pair-spoken")
        try SweepShot1223.saveText(ArenaStandIn1223.shared.takeLines(), "arena-1-requests")
        shot.close()
    }

    func testTheLastPairWhoseReplyWasLostThenAnswered() async throws {
        ArenaStandIn1223.shared.start(answered: 48, pair: lastPair, losesFirstReply: true)
        let lost = await open(420)
        try lost.save("arena-2-the-reply-was-lost")
        lost.close()

        let again = await open(1140)
        let pairIsBack = find(again, "Who wins the Larkmoor Open final?") != nil
        ArenaStandIn1223.shared.note(pairIsBack
            ? "opened again: the last pair is on screen" : "opened again: no pair on screen")
        try again.save("arena-3-opened-again")
        try SweepShot1223.saveText(again.spokenStops(), "arena-3-opened-again-spoken")

        if pairIsBack {
            await press(again, "Marlow Finch")
            await press(again, "Nine Quiet Rivers")
            await press(again, "Card A was more fun")
            await again.wait(1.5)
            if let saved = find(again, "Round saved"), saved.accessibilityFrame.minY > 200 {
                try saveTop(again, "arena-4-the-last-pair-answered", points: saved.accessibilityFrame.minY - 24)
                ArenaStandIn1223.shared.note("the pair on screen shows what the crowd says")
            } else {
                ArenaStandIn1223.shared.note("the answered pair was not found on screen")
            }
            await press(again, "Next duel")
            await again.wait(1.5)
            try again.save("arena-5-the-set-is-finished")
        }
        try SweepShot1223.saveText(ArenaStandIn1223.shared.takeLines(), "arena-3-requests")
        again.close()
    }
}
