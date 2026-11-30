import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

/// Rulings 488 & 489: A (#12538) — No gambling words ("HIT" / "MISS") on any finished
/// prop or market result anywhere in the app. Marks use a check / cross; where a word
/// is needed it says "Happened" or "Did not happen"; VoiceOver says "happened" and
/// "did not happen" for the marks.
final class NoGamblingPropVerdictWords488Tests: XCTestCase {

    private static let bannedWords = ["hit", "miss", "missed"]

    private func assertNoBannedWords(_ text: String, context: String, file: StaticString = #filePath, line: UInt = #line) {
        let lower = text.lowercased()
        let tokens = lower.split { !$0.isLetter && !$0.isNumber }.map(String.init)
        for bad in Self.bannedWords {
            XCTAssertFalse(
                tokens.contains(bad),
                "\(context) must not print banned gambling word '\(bad)': got '\(text)'",
                file: file,
                line: line
            )
        }
    }

    func testGradedPropLabelsAndVoiceOverAcrossAllSurfaces() {
        // 1. EventAtlasFootballCards11666
        XCTAssertEqual(EventAtlasFootballCards11666.milestoneVerdictBadgeText(.won), "✓ Happened")
        XCTAssertEqual(EventAtlasFootballCards11666.milestoneVerdictBadgeText(.lost), "✗ Did not happen")
        XCTAssertEqual(EventAtlasFootballCards11666.milestoneVerdictAccessibilityLabel(.won), "happened")
        XCTAssertEqual(EventAtlasFootballCards11666.milestoneVerdictAccessibilityLabel(.lost), "did not happen")
        for v: EventAtlasFootballCards11666.Verdict in [.won, .lost, .unconfirmed] {
            assertNoBannedWords(EventAtlasFootballCards11666.milestoneVerdictBadgeText(v), context: "football milestone badge")
            assertNoBannedWords(EventAtlasFootballCards11666.milestoneVerdictAccessibilityLabel(v), context: "football milestone VoiceOver")
        }

        let sacksCard = EventAtlasFootballCards11666.PairedMilestonesCard(
            family: .sacks,
            phase: .after,
            awayShort: "Eagles",
            homeShort: "Cowboys",
            awayActual: 4,
            homeActual: 2,
            groups: []
        )
        let footballKey = EventAtlasFootballCards11666.pairedMilestonesMarkKey(for: sacksCard)
        XCTAssertEqual(footballKey.last?.label, "✓ Happened / ✗ Did not happen")
        for item in footballKey {
            assertNoBannedWords(item.label, context: "paired milestones mark key")
        }
        assertNoBannedWords(EventAtlasStoryCards11666.markKeyAccessibilitySummary(footballKey), context: "mark key VoiceOver")
        XCTAssertTrue(
            EventAtlasStoryCards11666.markKeyAccessibilitySummary(footballKey).contains("happened or did not happen")
        )

        // 2. EventAtlasStoryCards11666 milestone & NBA ladder
        let wonRung = NFLMilestoneCard9483.Rung(threshold: 100, chance: 0.45, observedAt: nil, rowID: "r1", hit: true)
        let lostRung = NFLMilestoneCard9483.Rung(threshold: 150, chance: 0.14, observedAt: nil, rowID: "r2", hit: false)
        XCTAssertEqual(EventAtlasStoryCards11666.milestoneVerdict(wonRung, basis: .pregameMark, expanded: false), "✓ Happened")
        XCTAssertEqual(EventAtlasStoryCards11666.milestoneVerdict(lostRung, basis: .pregameMark, expanded: true), "✗ Did not happen · details")

        // 3. NBALadderCardView9483 (non-Atlas readout)
        let wonPoint = NBALadderCard9483.Point(
            optionKey: "o:1",
            x: 204.5,
            label: "Over 204.5",
            side: .game,
            chance: 0.55,
            now: nil,
            observedAt: nil,
            result: true,
            detail: .init(label: "Over 204.5", marketName: "Totals", source: "kalshi", quoted: nil, observedAt: nil, baseline: 0.55, baselineObservedAt: nil, result: true)
        )
        let lostPoint = NBALadderCard9483.Point(
            optionKey: "o:2",
            x: 206.5,
            label: "Over 206.5",
            side: .game,
            chance: nil,
            now: nil,
            observedAt: nil,
            result: false,
            detail: .init(label: "Over 206.5", marketName: "Totals", source: "kalshi", quoted: nil, observedAt: nil, baseline: nil, baselineObservedAt: nil, result: false)
        )
        let nbaCard = NBALadderCard9483(
            family: .total,
            phase: .after,
            points: [wonPoint, lostPoint],
            actual: 205,
            forecast: nil,
            awayShort: "Warriors",
            homeShort: "Clippers"
        )
        XCTAssertEqual(NBALadderCardView9483.readout(nbaCard, wonPoint).sub, "Happened")
        XCTAssertEqual(NBALadderCardView9483.readout(nbaCard, lostPoint).sub, "Did not happen")
        XCTAssertEqual(EventAtlasStoryCards11666.ladderReadout(nbaCard, wonPoint).sub, "Before tip-off · ✓ Happened")
        XCTAssertEqual(EventAtlasStoryCards11666.ladderReadout(nbaCard, lostPoint).sub, "Pregame chance unavailable · ✗ Did not happen")

        // 4. MarketMapRail settled totals ladder + VoiceOver
        XCTAssertEqual(MarketMapRail.totalLadderResultLabel(.over), "✓")
        XCTAssertEqual(MarketMapRail.totalLadderResultLabel(.under), "✗")
        XCTAssertEqual(MarketMapRail.totalLadderResultAccessibilityLabel(.over), "happened")
        XCTAssertEqual(MarketMapRail.totalLadderResultAccessibilityLabel(.under), "did not happen")
        for r: MarketMapRail.TotalLadderResult in [.over, .under, .push] {
            assertNoBannedWords(MarketMapRail.totalLadderResultLabel(r), context: "market map verdict mark")
            assertNoBannedWords(MarketMapRail.totalLadderResultAccessibilityLabel(r), context: "market map VoiceOver")
        }

        // 5. Finished player-prop rungs draw a check or cross, never a grey minus (489: A follow-up)
        XCTAssertEqual(PlayerPropsCardView.rungVerdictSystemName(isHit: true), "checkmark")
        XCTAssertEqual(PlayerPropsCardView.rungVerdictSystemName(isHit: false), "xmark")
        let playerPropsPath = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Components/PlayerPropsCardView.swift")
        let playerPropsSource = try? String(contentsOf: playerPropsPath, encoding: .utf8)
        XCTAssertNotNil(playerPropsSource)
        if let src = playerPropsSource {
            XCTAssertTrue(src.contains("unpricedRungRow"))
            XCTAssertTrue(src.contains("rungRow"))
            XCTAssertFalse(
                src.contains("Image(systemName: isHit ? \"checkmark\" : \"minus\")"),
                "Finished player-prop rung rows must draw xmark, never minus, when they did not happen"
            )
            let occurrences = src.components(separatedBy: "Self.rungVerdictSystemName(isHit: isHit)").count - 1
            XCTAssertGreaterThanOrEqual(occurrences, 2, "Both unpricedRungRow and rungRow must use rungVerdictSystemName")
        }
    }

    func testEventPropsMatrixActualOnlyUsesChecksCrossesAndSpokenHappened() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .appendingPathComponent("Fixtures/game-markets-10236-during-matrix.route.json")
        var dict = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
        var during = try XCTUnwrap(dict["during_player_props"] as? [String: Any])
        var rows = try XCTUnwrap(during["rows"] as? [[String: Any]])
        rows = rows.map { row in
            var copy = row
            let key = (copy["question_key"] as? String) ?? ""
            copy["current"] = ["state": "actual_only", "probability": NSNull(), "basis": NSNull(), "observed_at": NSNull()]
            copy["result"] = ["actual": 2, "hit": key.contains("ge:2") || key.contains("ge:1")]
            return copy
        }
        during["rows"] = rows
        dict["during_player_props"] = during
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let gm = try decoder.decode(GameMarketsResponse.self, from: JSONSerialization.data(withJSONObject: dict))
        let props = try XCTUnwrap(gm.duringPlayerProps)
        let now = ISO8601DateFormatter().date(from: "2026-10-03T07:09:00Z")!

        let wonRow = try XCTUnwrap(props.rows.first { $0.questionKey == "s:aaron judge|hits|full_game|ge:2|over" })
        let lostRow = try XCTUnwrap(props.rows.first { $0.questionKey == "s:aaron judge|hits|full_game|ge:4|over" })

        XCTAssertEqual(EventPropsMatrixLayout.cellText(wonRow, now: now), "✓")
        XCTAssertEqual(EventPropsMatrixLayout.cellText(lostRow, now: now), "✗")
        XCTAssertEqual(EventPropsMatrixLayout.detailResultText(wonRow, now: now), "✓ Happened")
        XCTAssertEqual(EventPropsMatrixLayout.detailResultText(lostRow, now: now), "✗ Did not happen")
        XCTAssertEqual(EventPropsMatrixLayout.detailResultAccessibilityLabel(wonRow, now: now), "happened")
        XCTAssertEqual(EventPropsMatrixLayout.detailResultAccessibilityLabel(lostRow, now: now), "did not happen")

        let stat = props.stats.first
        let wonVoiceOver = EventPropsMatrixLayout.accessibilityLabel(wonRow, stat: stat, now: now)
        let lostVoiceOver = EventPropsMatrixLayout.accessibilityLabel(lostRow, stat: stat, now: now)
        XCTAssertTrue(wonVoiceOver.hasSuffix(", happened"))
        XCTAssertTrue(lostVoiceOver.hasSuffix(", did not happen"))
    }

    func testPropsChanceCaptionUsesAtLeastAndFieldUsesLeading() {
        let started = Date(timeIntervalSince1970: 1_700_000_000)
        let beforeStart = started.addingTimeInterval(-3600)
        let afterStart = started.addingTimeInterval(3600)

        for (status, now, graded) in [
            ("live", afterStart, false),
            ("scheduled", beforeStart, false),
            ("suspended", beforeStart, false),
            ("completed", afterStart, true),
            (nil as String?, afterStart, false),
        ] {
            XCTAssertEqual(
                EventState.propsChanceCaption(status, commenceTime: started, now: now, hasGradedRung: graded),
                "chance of at least"
            )
        }

        XCTAssertEqual(
            EventState.propsChanceCaption("suspended", commenceTime: started, now: afterStart, hasGradedRung: false),
            "last quoted chance"
        )
        XCTAssertEqual(
            EventState.propsChanceCaption("completed", commenceTime: started, now: afterStart, hasGradedRung: false),
            "last quoted chance"
        )

        // Non-threshold "Most ..." fields must NOT gain "at least"
        XCTAssertEqual(
            PlayerPropsField.caption(eventStatus: "live", commenceTime: started, now: afterStart, isGraded: false),
            "chance of leading"
        )
        XCTAssertEqual(
            PlayerPropsField.caption(eventStatus: "completed", commenceTime: started, now: afterStart, isGraded: true),
            "chance of leading"
        )
    }

    func testNoNonTestSwiftFileContainsGamblingVerdictLiterals() throws {
        // Guard across iPhone, iPad, Mac, Watch, Widget, Clip, Notifications, and Intents:
        // fail if any non-comment prop/market verdict string literal uses "✓ HIT", "✗ MISS",
        // "HIT", "MISS", "What hit", "WHAT-HIT", "result: hit", "result: missed", or unallowlisted
        // graded "Hit" / "Miss" / "Missed" strings.
        let iosRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // BainLuckTests
            .deletingLastPathComponent() // ios/Bain Luck

        let targets = [
            iosRoot.appendingPathComponent("Bain Luck"),
            iosRoot.appendingPathComponent("BainLuckWatch Watch App"),
            iosRoot.appendingPathComponent("BainLuckWidget"),
            iosRoot.appendingPathComponent("BainLuckClip"),
        ]

        let bannedPatterns = [
            "✓ HIT",
            "✗ MISS",
            "WHAT-HIT",
            "What hit",
            "what hit",
            "chance of hitting",
            "Chance of hitting",
            "\"HIT\"",
            "\"MISS\"",
            "\"Hit\"",
            "\"Miss\"",
            "\"Missed\"",
            "result: hit",
            "result: missed",
        ]

        // Non-prop-verdict literals explicitly left untouched (sport term, guess game, stats, telemetry, college abbrev)
        let allowedLiteralsByFile: [String: Set<String>] = [
            "EventAtlasGolfTournament11666.swift": ["case \"makeCut\": return \"Missed cut\""],
            "DiscoverView.swift": ["let result = correct ? \"Got it right\" : \"Missed it\""],
            "PlayerStatCardView.swift": ["\"hits\": (\"H\", \"Hits\"),"],
            "CalibrationStaleness.swift": ["return \"\\(count(missed)) \\(noun) come and gone without a new snapshot.\""],
            "EventPropsMatrixCurrentnessActivation10236.swift": ["Button(\"Run changes, then open Judge 2+ hits\") { model.start() }"],
            "SportsLoadLocalTrace.swift": ["let knownArms = [\"hit\", \"stale_hit\", \"miss\", \"client_ttl\", \"coalesced\", \"unknown\"]"],
            "TeamShortName.swift": ["\"state\", \"st\", \"tech\", \"college\", \"university\", \"am\", \"miss\", \"dame\","],
        ]

        let fm = FileManager.default
        var violations: [String] = []
        for dir in targets {
            guard let enumerator = fm.enumerator(at: dir, includingPropertiesForKeys: [.isRegularFileKey]) else {
                continue
            }
            for case let fileURL as URL in enumerator where fileURL.pathExtension == "swift" {
                let text = try String(contentsOf: fileURL, encoding: .utf8)
                let filename = fileURL.lastPathComponent
                let allow = allowedLiteralsByFile[filename] ?? []
                for (idx, rawLine) in text.components(separatedBy: .newlines).enumerated() {
                    let trimmed = rawLine.trimmingCharacters(in: .whitespaces)
                    if trimmed.hasPrefix("//") || trimmed.hasPrefix("///") { continue }
                    if allow.contains(where: { trimmed.contains($0) }) { continue }
                    for pat in bannedPatterns where rawLine.contains(pat) {
                        violations.append("\(filename):\(idx + 1): \(trimmed)")
                    }
                }
            }
        }
        XCTAssertTrue(
            violations.isEmpty,
            "Found banned HIT/MISS verdict string(s) in non-test Swift code:\n\(violations.joined(separator: "\n"))"
        )
    }
}
