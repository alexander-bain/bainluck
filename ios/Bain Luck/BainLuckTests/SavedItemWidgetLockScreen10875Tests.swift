import XCTest
import SwiftUI
import WidgetKit
#if canImport(UIKit)
import UIKit
import Vision
#endif
@testable import Bain_Luck

/// #10875 R1 — on the Lock Screen a verdict longer than Won / Lost / Draw is
/// never one truncated line. Native walked the circular widget printing
/// "Under / Result unk…" and the rectangular one "Under   Result unk…" for
/// *Marchi vs. Lokoli: Match O/U 21.5* (#698's settled coin flip). Lane1 found
/// the same squeeze on a venue-settled game, whose verdict is the venue's own
/// words: a team name ("Seattle Se…") or "No final score has been recorded".
///
/// Every reading here comes through the real rules, one per branch that
/// produces a headline verdict or figure. The views only call
/// `SavedLockScreenFit10875`; the last test holds them to that.
@MainActor
final class SavedItemWidgetLockScreen10875Tests: XCTestCase {

    private let t0 = Date(timeIntervalSince1970: 1_792_000_000) // 2026-10-17T20:26:40Z

    private func iso(_ date: Date) -> String {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f.string(from: date)
    }

    private func game(status: String = "live", sport: String = "icehockey_nhl", homeScore: Int? = 2,
                      awayScore: Int? = 1, source: String = "blend", extra: String = "",
                      side: SavedWidgetGameSide10875? = nil) throws -> SavedWidgetReading10875 {
        let json = """
        {"id": 15327330, "sport": "\(sport)", "home_team": "Colorado Avalanche", "away_team": "Toronto Maple Leafs",
         "status": "\(status)", "commence_time": "\(iso(t0.addingTimeInterval(-3600)))",
         "home_score": \(homeScore.map(String.init) ?? "null"), "away_score": \(awayScore.map(String.init) ?? "null"),
         "home_team_data": {"abbreviation": "COL"}, "away_team_data": {"abbreviation": "TOR"},
         "current_odds": {"home_probability": 0.62, "away_probability": 0.38},
         "hero_probability_source": "\(source)", "hero_probability_observed_at": "\(iso(t0.addingTimeInterval(-60)))"\(extra)}
        """
        let e = try SavedWidgetDetailDecoding10875.decoder().decode(SavedWidgetEventDetail10875.self, from: Data(json.utf8))
        return SavedWidgetReadingRules10875.game(e, side: side, now: t0)
    }

    private func venueSettled(_ result: String) throws -> SavedWidgetReading10875 {
        try game(status: "suspended", extra: ", \"venue_settled\": true, \"venue_settled_result\": \"\(result)\"")
    }

    private func market(_ legs: String, status: String = "open") throws -> SavedWidgetMarketDetail10875 {
        try SavedWidgetDetailDecoding10875.decoder().decode(SavedWidgetMarketDetail10875.self, from: Data("""
        {"id": 7, "name": "Winner", "status": "\(status)", "outcomes": [\(legs)]}
        """.utf8))
    }

    /// The banked `/futures/62134744` body Native walked (the frozen #698 fixture).
    private func marchiUnder() throws -> SavedWidgetReading10875 {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .appendingPathComponent("Fixtures/settledDisplay698.0cd6a6c695.json")
        let fixture = try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as! [String: Any]
        let spec = (fixture["specimens"] as! [String: Any])["62134744"] as! [String: Any]
        let body = try JSONSerialization.data(withJSONObject: spec["served"] as! [String: Any])
        let m = try SavedWidgetDetailDecoding10875.decoder().decode(SavedWidgetMarketDetail10875.self, from: body)
        return SavedWidgetReadingRules10875.market(m, outcomeID: 234738382, now: t0)
    }

    /// Every verdict- or figure-producing branch, through the real rules.
    private func everyBranch() throws -> [(String, SavedWidgetReading10875)] {
        let stamp = iso(t0.addingTimeInterval(-60))
        return [
            ("noResult market (Result unknown)", try marchiUnder()),
            ("venue-settled, served winner", try venueSettled("Toronto Maple Leafs wins")),
            ("venue-settled, team name", try venueSettled("Toronto Maple Leafs")),
            ("venue-settled, long words", try venueSettled("Maple Leafs win in overtime")),
            ("venue-settled, fallback", try venueSettled("")),
            ("venue-settled, short score", try venueSettled("1-2")),
            ("final, won", try game(status: "completed", extra: ", \"hero_settled_result\": \"away\"", side: .away)),
            ("final, lost", try game(status: "completed", extra: ", \"hero_settled_result\": \"away\"", side: .home)),
            ("final, draw", try game(status: "completed", sport: "soccer_epl", homeScore: 1, side: .home)),
            ("final, no result", try game(status: "completed", homeScore: nil, awayScore: nil)),
            ("game figure", try game()),
            ("market figure", SavedWidgetReadingRules10875.market(try market("""
                {"id": 1, "name": "A", "probability": 0.6, "last_updated": "\(stamp)"},
                {"id": 2, "name": "B", "probability": 0.4, "last_updated": "\(stamp)"}
                """), outcomeID: 2, now: t0)),
            ("market won", SavedWidgetReadingRules10875.market(try market("""
                {"id": 1, "name": "A", "probability": 1.0, "is_winner": true, "resolution_source": "api_settlement"},
                {"id": 2, "name": "B", "probability": 0.0, "is_winner": false, "resolution_source": "api_settlement"}
                """, status: "resolved"), outcomeID: 1, now: t0)),
            ("outcome no longer listed", SavedWidgetReadingRules10875.market(try market("""
                {"id": 1, "name": "A", "probability": 0.6, "last_updated": "\(stamp)"}
                """), outcomeID: 99, now: t0)),
        ]
    }

    // MARK: - The ring

    func testTheRingNeverHoldsMoreThanSevenLetters() throws {
        for (name, r) in try everyBranch() {
            let value = SavedLockScreenFit10875.ringValue(r)
            XCTAssertLessThanOrEqual(value.count, SavedLockScreenFit10875.ringLimit,
                                     "\(name): the ring was given \"\(value)\", which truncates")
        }
    }

    func testTheRingSaysUnknownForASettledCoinFlip() throws {
        let r = try marchiUnder()
        XCTAssertEqual(r.headline?.verdict, "Result unknown", "the specimen is no longer the #698 coin flip")
        XCTAssertEqual(r.headline?.shortLabel, "Under")
        XCTAssertEqual(SavedLockScreenFit10875.ringValue(r), "Unknown",
                       "the ring did not stand a word for \"Result unknown\" (mutant: headline.verdict)")
        XCTAssertNotEqual(SavedLockScreenFit10875.ringValue(r), "Lost")
    }

    func testTheRingNamesAVenueWinnerByItsShortName() throws {
        // The served shape: venue_settlement's WINNER_SENTENCE, "{participant} wins".
        let r = try venueSettled("Toronto Maple Leafs wins")
        XCTAssertEqual(r.headline?.shortLabel, "Settled")
        XCTAssertEqual(SavedLockScreenFit10875.ringValue(r), "TOR",
                       "the served winner sentence was not shortened to its team (mutant: drop the \" wins\" arm)")
        XCTAssertEqual(SavedLockScreenFit10875.ringValue(try venueSettled("Toronto Maple Leafs")), "TOR",
                       "the bare team name was not shortened to its team")
        XCTAssertEqual(SavedLockScreenFit10875.ringValue(try venueSettled("")), "—",
                       "the venue fallback sentence was squeezed into the ring")
        XCTAssertEqual(SavedLockScreenFit10875.ringValue(try venueSettled("Maple Leafs win in overtime")), "—")
        XCTAssertEqual(SavedLockScreenFit10875.ringValue(try venueSettled("1-2")), "1-2", "a score that fits was hidden")
    }

    func testTheRingKeepsWhatFitsToday() throws {
        let won = try game(status: "completed", extra: ", \"hero_settled_result\": \"away\"", side: .away)
        XCTAssertEqual(SavedLockScreenFit10875.ringValue(won), "Won")
        let lost = try game(status: "completed", extra: ", \"hero_settled_result\": \"away\"", side: .home)
        XCTAssertEqual(SavedLockScreenFit10875.ringValue(lost), "Lost")
        XCTAssertEqual(SavedLockScreenFit10875.ringValue(try game(status: "completed", sport: "soccer_epl",
                                                                  homeScore: 1, side: .home)), "Draw")
        XCTAssertEqual(SavedLockScreenFit10875.ringValue(try game()), "62%")
        XCTAssertEqual(SavedLockScreenFit10875.ringValue(try game(status: "completed", homeScore: nil, awayScore: nil)),
                       "Final")
        let gone = try everyBranch().first { $0.0 == "outcome no longer listed" }!.1
        XCTAssertEqual(SavedLockScreenFit10875.ringValue(gone), "—")
    }

    func testAnOpeningLineHasNoCircularGaugeOrPercentage() throws {
        let opening = try game(status: "scheduled", source: "opening",
                               extra: ", \"hero_probability\": 0.60, \"hero_probability_away\": 0.40")
        XCTAssertEqual(opening.phase, .openingLine)
        XCTAssertEqual(opening.headline?.figure, "60%")
        XCTAssertEqual(opening.priceCaption, "Opening line")
        XCTAssertTrue(opening.spoken.contains("Opening line:"))
        XCTAssertNil(SavedLockScreenFit10875.ringHeadline(opening))
        XCTAssertEqual(SavedLockScreenFit10875.ringValue(opening), "—")
        XCTAssertEqual(SavedLockScreenFit10875.ringHeadline(try game())?.figure, "62%")
    }

    func testALiveOpeningPayloadKeepsTheScoreAndWithholdsTheChance() throws {
        let opening = try game(source: "opening",
                               extra: ", \"hero_probability\": 0.60, \"hero_probability_away\": 0.40")
        XCTAssertEqual(opening.phase, .unavailable)
        XCTAssertEqual(opening.status, "Live · 1–2")
        XCTAssertNil(opening.headline)
        XCTAssertNil(opening.shares)
        XCTAssertEqual(SavedLockScreenFit10875.ringValue(opening), "—")
    }

    // MARK: - The rectangle

    func testALongVerdictGetsItsOwnLineAndTheNameMovesBelow() throws {
        let r = try marchiUnder()
        XCTAssertEqual(SavedLockScreenFit10875.rectangleOwnLineVerdict(r), "Result unknown",
                       "\"Result unknown\" shared a line with the outcome name")
        XCTAssertEqual(SavedLockScreenFit10875.rectangleFooter(r, caption: "Last recorded 50% · Sep 24, 2:57 AM"),
                       "Under · Last recorded 50% · Sep 24, 2:57 AM", "the outcome the verdict belongs to was dropped")
        for words in ["Toronto Maple Leafs wins", "Toronto Maple Leafs", "Maple Leafs win in overtime", "", "1-2"] {
            let venue = try venueSettled(words)
            XCTAssertNotNil(SavedLockScreenFit10875.rectangleOwnLineVerdict(venue),
                            "the venue's \"\(words)\" shared a line with its label")
            XCTAssertEqual(SavedLockScreenFit10875.rectangleFooter(venue, caption: venue.status), "Settled",
                           "the footer said Settled twice")
        }
    }

    func testEveryVerdictOutsideTheShortSetIsOnItsOwnLine() throws {
        for (name, r) in try everyBranch() {
            guard r.phase != .unavailable, let verdict = r.headline?.verdict else { continue }
            let own = SavedLockScreenFit10875.rectangleOwnLineVerdict(r)
            if SavedLockScreenFit10875.shortVerdicts.contains(verdict) {
                XCTAssertNil(own, "\(name): \"\(verdict)\" left its line beside the name")
            } else {
                XCTAssertEqual(own, verdict, "\(name): \"\(verdict)\" shared one truncating line")
            }
        }
    }

    func testWonLostDrawAndFiguresKeepTheirLayout() throws {
        for (name, r) in try everyBranch() where r.headline?.verdict == nil
            || SavedLockScreenFit10875.shortVerdicts.contains(r.headline?.verdict ?? "") {
            XCTAssertNil(SavedLockScreenFit10875.rectangleOwnLineVerdict(r), "\(name) changed layout")
        }
        let gone = try everyBranch().first { $0.0 == "outcome no longer listed" }!.1
        XCTAssertNil(SavedLockScreenFit10875.rectangleOwnLineVerdict(gone),
                     "the vanished-outcome notice left its own branch")
    }

    // MARK: - The views use these rules

    func testTheLockScreenViewsDrawThroughTheseRules() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("BainLuckWidget/SavedItemWidget10875.swift")
        let source = try String(contentsOf: url, encoding: .utf8)
        XCTAssertTrue(source.contains("Text(SavedLockScreenFit10875.ringValue(reading))"),
                      "the circular widget no longer draws its value through ringValue")
        XCTAssertTrue(source.contains("SavedLockScreenFit10875.rectangleOwnLineVerdict(reading)"),
                      "the rectangular widget no longer asks whether the verdict needs its own line")
        let looks = try String(contentsOf: url.deletingLastPathComponent()
            .appendingPathComponent("SavedWidgetLooks12466.swift"), encoding: .utf8)
        XCTAssertTrue(looks.contains("if let headline = SavedLockScreenFit10875.ringHeadline(model.reading),"),
                      "the circular gauge no longer checks if its figure can stand without a caption")
    }

    /// R2 — Native re-walked ae42c81d36 at real size: the venue-settled
    /// rectangle drew "SBW vs ANH / Akita Northern Happinets… / Settled",
    /// the verdict one 12.7 pt line. Subject + a two-line verdict + footer is
    /// four lines in a three-line rectangle, so the verdict lost. The view now
    /// tries that layout and, when it does not fit, moves the footer onto the
    /// subject line so the verdict keeps both lines.
    func testATwoLineVerdictTakesTheFootersLineNotItsOwnSecondLine() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("BainLuckWidget/SavedItemWidget10875.swift")
        let source = try String(contentsOf: url, encoding: .utf8)
        guard let start = source.range(of: "struct SavedRectangular10875: View {"),
              let end = source.range(of: "struct SavedCircular10875: View {", range: start.upperBound..<source.endIndex) else {
            return XCTFail("the rectangular widget view moved")
        }
        let rectangle = String(source[start.upperBound..<end.lowerBound])
        guard let fits = rectangle.range(of: "ViewThatFits(in: .vertical) {") else {
            return XCTFail("the own-line verdict is drawn in one layout, which cuts a two-line verdict to one")
        }
        let afterFits = String(rectangle[fits.upperBound...])
        let three = afterFits.range(of: "subjectLine\n                    ownLine(verdict)\n                    footerLine")
        let folded = afterFits.range(of: "Text(\" · \\(footer)\")")
        XCTAssertNotNil(three, "the first choice is no longer subject / verdict / footer (\"Result unknown\" fits it)")
        XCTAssertNotNil(folded, "the fallback no longer carries the footer on the subject line")
        if let three, let folded {
            XCTAssertLessThan(three.lowerBound, folded.lowerBound,
                              "the folded layout is tried first, so a verdict that fits one line loses its footer line")
        }
        XCTAssertTrue(rectangle.contains(".lineLimit(2)"), "the own-line verdict can no longer wrap to a second line")

        // R2a — offline, the footer is "Offline · Oct 15, 3:42 PM", about the
        // rectangle's whole width. The subject must win the folded line, or a
        // settled game shows its clock and not which game it is.
        guard let hstack = afterFits.range(of: "HStack(spacing: 0) {"),
              let close = afterFits.range(of: "\n                    }", range: hstack.upperBound..<afterFits.endIndex) else {
            return XCTFail("the folded subject line is no longer an HStack")
        }
        let foldedLine = String(afterFits[hstack.upperBound..<close.lowerBound])
        XCTAssertTrue(foldedLine.contains("subjectLine\n                            .layoutPriority(1)"),
                      "the subject no longer outranks the footer, so an offline footer pushes the game off its line")
        guard let footerText = foldedLine.range(of: "Text(\" · \\(footer)\")") else {
            return XCTFail("the folded line no longer carries the footer")
        }
        XCTAssertFalse(foldedLine[footerText.upperBound...].contains("layoutPriority"),
                       "the footer carries a layout priority, so it takes its width before the subject")
    }

    /// R3 — Native's offline Lock Screen read on 9be33a5b6a: a settled game
    /// has no observed clock, so its footer read "Offline · last update" (cut
    /// to "Offline…"), a caption that names a time it does not have. With no
    /// clock the caption is just "Offline"; with one it keeps the clock.
    func testAnOfflineReadingWithNoClockSaysOnlyOffline() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("BainLuckWidget/SavedItemWidget10875.swift")
        let source = try String(contentsOf: url, encoding: .utf8)
        guard let start = source.range(of: "static func caption("),
              let end = source.range(of: "switch reading.phase", range: start.upperBound..<source.endIndex) else {
            return XCTFail("the caption function moved")
        }
        let offlineArm = String(source[start.upperBound..<end.lowerBound])
        XCTAssertFalse(offlineArm.contains("last update"),
                       "an offline reading with no clock names a 'last update' it cannot date")
        XCTAssertTrue(offlineArm.contains("?? \"Offline\""),
                      "an offline reading with no clock no longer says just \"Offline\"")
        XCTAssertTrue(offlineArm.contains("\"Offline · \\($0)\""),
                      "an offline reading with a clock no longer shows that clock")
        XCTAssertTrue(offlineArm.contains("if reading.phase == .openingLine { return \"Opening line · Offline\" }"),
                      "the offline caption no longer identifies an opening line")
    }

    // MARK: - #14342 Lock Screen circular futures outcome label

    func testFuturesCircularNeverDrawsBarePercentAndUsesRegisteredShortName14342() throws {
        // 1. Short outcomes stay verbatim; longer registered outcomes use registered short names, never initials.
        // For Yes/No markets, print the subject's short form if it fits, keeping Yes/No only when nothing fits.
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("Yes", isGame: false), "Yes")
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("Yes", subject: "Rate Cut", isGame: false), "Rate Cut")
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("Yes", subject: "Fed Cut", isGame: false), "Fed Cut")
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("Yes", subject: "Will Fed cut?", isGame: false), "Fed cut")
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("Yes", subject: "Will Paris Saint-Germain?", isGame: false), "PSG")
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("No", subject: "Fed?", isGame: false), "No Fed")
        // #14461: Keep "No " visible only when the full short subject fits after it; never clip "Rate Cut" to "No Rate".
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("No", subject: "Rate Cut", isGame: false), "No")
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("No", subject: "Will Paris Saint-Germain?", isGame: false), "No PSG")
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("No", subject: "Will the Celtics?", isGame: false), "No")
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("Yes", subject: "Rate Cut by Dec", isGame: false), "Rate Cut")
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("No", subject: "Will the Celtics win a championship?", isGame: false), "No")

        // A two-row Yes/No market (outcomeID == nil) keeps isGame == false across Lock Screen surfaces.
        let twoRowYesJSON = """
        {"id": 9410, "name": "Rate Cut", "status": "open", "lead_outcome_id": 1,
         "outcomes": [
           {"id": 1, "name": "Yes", "probability": 0.68, "observed_at": "\(iso(t0.addingTimeInterval(-60)))"},
           {"id": 2, "name": "No", "probability": 0.32, "observed_at": "\(iso(t0.addingTimeInterval(-60)))"}
         ]}
        """
        let twoRowMarket = try SavedWidgetDetailDecoding10875.decoder().decode(SavedWidgetMarketDetail10875.self, from: Data(twoRowYesJSON.utf8))
        let yesReading = SavedWidgetReadingRules10875.market(twoRowMarket, outcomeID: nil, now: t0)
        XCTAssertFalse(yesReading.isGame)
        XCTAssertEqual(
            LockScreenSmallSlotFit13430.circularSubjectLabel(
                try XCTUnwrap(SavedLockScreenFit10875.ringHeadline(yesReading)?.shortLabel),
                subject: yesReading.shortSubject,
                isGame: yesReading.isGame
            ),
            "Rate Cut"
        )
        let noReading = SavedWidgetReadingRules10875.market(twoRowMarket, outcomeID: 2, now: t0)
        XCTAssertFalse(noReading.isGame)
        XCTAssertEqual(
            LockScreenSmallSlotFit13430.circularSubjectLabel(
                try XCTUnwrap(SavedLockScreenFit10875.ringHeadline(noReading)?.shortLabel),
                subject: noReading.shortSubject,
                isGame: noReading.isGame
            ),
            "No"
        )
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("Under", isGame: false), "Under")
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("Celtics", isGame: false), "Celtics")
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("Boston Celtics", isGame: false), "Celtics")
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("Oklahoma City Thunder", isGame: false), "Thunder")
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("San Francisco 49ers", isGame: false), "49ers")
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("Los Angeles Lakers", isGame: false), "Lakers")
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("Gavin Newsom", isGame: false), "Newsom")
        XCTAssertEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("Czech Republic", isGame: false), "Czech Republic")
        XCTAssertNotEqual(LockScreenSmallSlotFit13430.circularSubjectLabel("Boston Celtics", isGame: false), "BC")

        // 2. Both circular Lock Screen views wire through the shared rule (never blanking non-game outcomes).
        let widgetDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("BainLuckWidget")
        let looksSource = try String(contentsOf: widgetDir.appendingPathComponent("SavedWidgetLooks12466.swift"), encoding: .utf8)
        XCTAssertFalse(
            looksSource.contains("model.isGame ? headline.shortLabel : \"\""),
            "SavedLockCircle12466 must never drop a futures outcome's label behind a bare Gauge percent"
        )
        XCTAssertTrue(
            looksSource.contains("LockScreenSmallSlotFit13430.circularSubjectLabel(")
                && looksSource.contains("subject: model.reading.shortSubject")
                && looksSource.contains("isGame: model.reading.isGame"),
            "SavedLockCircle12466 must render its notch label through circularSubjectLabel with reading.isGame"
        )
        let savedSource = try String(contentsOf: widgetDir.appendingPathComponent("SavedItemWidget10875.swift"), encoding: .utf8)
        XCTAssertTrue(
            savedSource.contains("LockScreenSmallSlotFit13430.circularSubjectLabel(")
                && savedSource.contains("subject: reading.shortSubject")
                && savedSource.contains("isGame: reading.isGame"),
            "SavedCircular10875 must route its non-gauge circular label through circularSubjectLabel with reading.isGame"
        )
    }

    #if os(iOS)
    func testLockScreenFuturesCircularCompositeRendersBesideWeather14342() throws {
        let stamp = iso(t0.addingTimeInterval(-60))
        func marketEntry(id: Int, marketName: String, outcomeID: Int, outcomeName: String, prob: Double) throws -> SavedItemWidgetEntry10875 {
            let json = """
            {"id": \(id), "name": "\(marketName)", "status": "open", "lead_outcome_id": \(outcomeID),
             "outcomes": [{"id": \(outcomeID), "name": "\(outcomeName)", "probability": \(prob), "observed_at": "\(stamp)"}]}
            """
            let m = try SavedWidgetDetailDecoding10875.decoder().decode(SavedWidgetMarketDetail10875.self, from: Data(json.utf8))
            let subject = SavedWidgetSubject10875(kind: .market, id: id)
            let selection = SavedWidgetSelection10875(scope: "guest", subject: subject, side: nil, outcomeID: outcomeID)
            return SavedItemWidgetEntry10875(
                date: t0,
                selection: selection,
                content: .detail(.market(m), offline: false)
            )
        }

        let celticsEntry = try marketEntry(id: 9401, marketName: "NBA Champion", outcomeID: 1, outcomeName: "Boston Celtics", prob: 0.32)
        let yesEntry = try marketEntry(id: 9402, marketName: "Rate Cut", outcomeID: 2, outcomeName: "Yes", prob: 0.68)
        let ninersEntry = try marketEntry(id: 9403, marketName: "Super Bowl Winner", outcomeID: 3, outcomeName: "San Francisco 49ers", prob: 0.18)

        let outDir = URL(fileURLWithPath: "/tmp/render_14342", isDirectory: true)
        try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)

        for (fileName, dt, label) in [
            ("lockscreen-14342-default-390.png", DynamicTypeSize.large, "Default text size (.large)"),
            ("lockscreen-14342-xxxl-390.png", DynamicTypeSize.xxxLarge, "Large standard (.xxxLarge)"),
        ] {
            let composite = LockScreenCompositePreview14342(
                subtitle: "390pt Lock Screen · \(label)",
                celticsModel: SavedLookModel12466(reading: try XCTUnwrap(celticsEntry.reading), entry: celticsEntry),
                yesModel: SavedLookModel12466(reading: try XCTUnwrap(yesEntry.reading), entry: yesEntry),
                ninersModel: SavedLookModel12466(reading: try XCTUnwrap(ninersEntry.reading), entry: ninersEntry)
            )
            .environment(\.colorScheme, .dark)
            .environment(\.widgetRenderingMode, .vibrant)

            let renderer = rendererForMeasurement(composite, at: dt)
            renderer.scale = 3
            let image = try XCTUnwrap(renderer.uiImage)
            let png = try XCTUnwrap(image.pngData())
            try png.write(to: outDir.appendingPathComponent(fileName))
        }
    }

    // MARK: - #14461 Binary vs Multi-Outcome circular widget labels + Light/Dark Lock Screen renders

    func testBinaryCircularNeverShowsStandaloneYesOrNoAndShortensLongTitles14461() throws {
        // Yes-or-no markets across short titles, long questions, people/teams, and single words too long to fit.
        // "No" keeps its negation visible ("No <short>" within circularLabelLimit, or "No" when no clean subject fits).
        let yesOrNoWithCompactLabel: [(outcome: String, subject: String, expected: String)] = [
            ("Yes", "Will the Fed cut rates in December?", "Fed cut"),
            ("Yes", "Will Bitcoin be above $100k on Dec 31?", "Bitcoin"),
            ("Yes", "Will Donald Trump win the election?", "Trump"),
            ("Yes", "2026 NBA Eastern Conference Champion", "NBA East"),
            ("No", "Will Donald Trump win the election?", "No Trump"),
            ("No", "Will Paris Saint-Germain?", "No PSG"),
            ("No", "Fed?", "No Fed"),
            ("Yes", "Unemployment?", "Jobless"),
        ]
        for tc in yesOrNoWithCompactLabel {
            let label = LockScreenSmallSlotFit13430.circularSubjectLabel(
                tc.outcome,
                subject: tc.subject,
                isGame: false
            )
            XCTAssertNotEqual(label.lowercased(), "yes", "Standalone Yes for \(tc.subject)")
            XCTAssertNotEqual(label.lowercased(), "no", "Standalone No for \(tc.subject)")
            XCTAssertLessThanOrEqual(label.count, LockScreenSmallSlotFit13430.circularLabelLimit, "\(tc.subject) exceeded limit: \(label)")
            XCTAssertEqual(label, tc.expected, "Unexpected circular label for \(tc.outcome) / \(tc.subject)")
        }

        // Long single words without a hand-picked short label never mid-word clip: fall back to "Yes".
        XCTAssertEqual(
            LockScreenSmallSlotFit13430.circularSubjectLabel("Yes", subject: "Supercalifragilistic?", isGame: false),
            "Yes"
        )

        // Subjects that would drop words after "No " or run past circularLabelLimit fall back to "No" alone.
        for uncompactedNoSubject in [
            "Rate Cut by Dec",
            "Will the Celtics win a championship?",
            "Will Bitcoin be above $100k on Dec 31?",
        ] {
            XCTAssertEqual(
                LockScreenSmallSlotFit13430.circularSubjectLabel("No", subject: uncompactedNoSubject, isGame: false),
                "No"
            )
        }

        // Real decoded reading flow for a realistic long yes-or-no question (never shows bare "Yes").
        let fedJSON = """
        {"id": 9501, "name": "Will the Fed cut rates in December?", "status": "open", "lead_outcome_id": 1,
         "outcomes": [
           {"id": 1, "name": "Yes", "probability": 0.74, "observed_at": "\(iso(t0.addingTimeInterval(-60)))"},
           {"id": 2, "name": "No", "probability": 0.26, "observed_at": "\(iso(t0.addingTimeInterval(-60)))"}
         ]}
        """
        let fedMarket = try SavedWidgetDetailDecoding10875.decoder().decode(SavedWidgetMarketDetail10875.self, from: Data(fedJSON.utf8))
        let fedYes = SavedWidgetReadingRules10875.market(fedMarket, outcomeID: nil, now: t0)
        XCTAssertEqual(
            LockScreenSmallSlotFit13430.circularSubjectLabel(
                try XCTUnwrap(SavedLockScreenFit10875.ringHeadline(fedYes)?.shortLabel),
                subject: fedYes.shortSubject,
                isGame: fedYes.isGame
            ),
            "Fed cut"
        )

        // Multi-outcome markets keep the outcome's short label as today.
        let multiJSON = """
        {"id": 9502, "name": "2026 NBA Eastern Conference Champion", "status": "open", "lead_outcome_id": 10,
         "outcomes": [
           {"id": 10, "name": "Boston Celtics", "probability": 0.41, "observed_at": "\(iso(t0.addingTimeInterval(-60)))"},
           {"id": 11, "name": "New York Knicks", "probability": 0.24, "observed_at": "\(iso(t0.addingTimeInterval(-60)))"}
         ]}
        """
        let multiMarket = try SavedWidgetDetailDecoding10875.decoder().decode(SavedWidgetMarketDetail10875.self, from: Data(multiJSON.utf8))
        let multiReading = SavedWidgetReadingRules10875.market(multiMarket, outcomeID: 10, now: t0)
        XCTAssertEqual(
            LockScreenSmallSlotFit13430.circularSubjectLabel(
                try XCTUnwrap(SavedLockScreenFit10875.ringHeadline(multiReading)?.shortLabel),
                subject: multiReading.shortSubject,
                isGame: multiReading.isGame
            ),
            "Celtics"
        )
    }

    func testLockScreenBinaryAndMultiOutcomeCircularLightAndDark14461() throws {
        let stamp = iso(t0.addingTimeInterval(-60))
        func marketEntry(id: Int, marketName: String, outcomeID: Int, outcomeName: String, prob: Double) throws -> SavedItemWidgetEntry10875 {
            let json = """
            {"id": \(id), "name": "\(marketName)", "status": "open", "lead_outcome_id": \(outcomeID),
             "outcomes": [{"id": \(outcomeID), "name": "\(outcomeName)", "probability": \(prob), "observed_at": "\(stamp)"}]}
            """
            let m = try SavedWidgetDetailDecoding10875.decoder().decode(SavedWidgetMarketDetail10875.self, from: Data(json.utf8))
            let subject = SavedWidgetSubject10875(kind: .market, id: id)
            let selection = SavedWidgetSelection10875(scope: "guest", subject: subject, side: nil, outcomeID: outcomeID)
            return SavedItemWidgetEntry10875(
                date: t0,
                selection: selection,
                content: .detail(.market(m), offline: false)
            )
        }

        let fedEntry = try marketEntry(id: 9511, marketName: "Will the Fed cut rates in December?", outcomeID: 1, outcomeName: "Yes", prob: 0.74)
        let btcEntry = try marketEntry(id: 9512, marketName: "Will Bitcoin be above $100k on Dec 31?", outcomeID: 2, outcomeName: "Yes", prob: 0.58)
        let unempEntry = try marketEntry(id: 9513, marketName: "Unemployment?", outcomeID: 3, outcomeName: "Yes", prob: 0.31)
        let celticsEntry = try marketEntry(id: 9514, marketName: "NBA Champion", outcomeID: 4, outcomeName: "Boston Celtics", prob: 0.32)

        let outDir = URL(fileURLWithPath: "/tmp/render_14461", isDirectory: true)
        try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)

        for (fileName, scheme, dt, label) in [
            ("lockscreen-14461-light-default-390.png", ColorScheme.light, DynamicTypeSize.large, "Light · Default (.large)"),
            ("lockscreen-14461-dark-default-390.png", ColorScheme.dark, DynamicTypeSize.large, "Dark · Default (.large)"),
            ("lockscreen-14461-light-xxxl-390.png", ColorScheme.light, DynamicTypeSize.xxxLarge, "Light · Large (.xxxLarge)"),
            ("lockscreen-14461-dark-xxxl-390.png", ColorScheme.dark, DynamicTypeSize.xxxLarge, "Dark · Large (.xxxLarge)"),
        ] {
            let composite = LockScreenCompositePreview14461(
                subtitle: "390pt Lock Screen · \(label)",
                isLight: scheme == .light,
                slots: [
                    ("Fed Dec", SavedLookModel12466(reading: try XCTUnwrap(fedEntry.reading), entry: fedEntry)),
                    ("BTC $100k", SavedLookModel12466(reading: try XCTUnwrap(btcEntry.reading), entry: btcEntry)),
                    ("Long word", SavedLookModel12466(reading: try XCTUnwrap(unempEntry.reading), entry: unempEntry)),
                    ("Multi", SavedLookModel12466(reading: try XCTUnwrap(celticsEntry.reading), entry: celticsEntry)),
                ]
            )
            .environment(\.colorScheme, scheme)
            .environment(\.widgetRenderingMode, .vibrant)

            let renderer = rendererForMeasurement(composite, at: dt)
            renderer.scale = 3
            let image = try XCTUnwrap(renderer.uiImage)
            let ocr = try recognizeTextLines(in: image).joined(separator: " ")
            XCTAssertFalse(ocr.contains("…") || ocr.contains("..."), "\(fileName) clipped with ellipsis: \(ocr)")
            let axText = accessibilityStrings(for: composite, scheme: scheme, dynamicType: dt).joined(separator: " ")
            for expected in ["Fed cut", "Bitcoin", "Jobless", "Celtics"] {
                XCTAssertTrue(axText.contains(expected), "\(fileName) missing '\(expected)' in AX tree: \(axText)")
            }
            let tokens = axText.split(whereSeparator: { !$0.isLetter && !$0.isNumber }).map { $0.lowercased() }
            XCTAssertFalse(tokens.contains("yes"), "\(fileName) showed standalone Yes in AX tree: \(axText)")
            XCTAssertFalse(tokens.contains("no"), "\(fileName) showed standalone No in AX tree: \(axText)")
            let png = try XCTUnwrap(image.pngData())
            try png.write(to: outDir.appendingPathComponent(fileName))
        }
    }

    private func accessibilityStrings<V: View>(
        for view: V,
        scheme: ColorScheme,
        dynamicType: DynamicTypeSize
    ) -> [String] {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let host = hostForMeasurement(
            view.environment(\.dynamicTypeSize, dynamicType),
            at: dynamicType
        )
        let style: UIUserInterfaceStyle = scheme == .dark ? .dark : .light
        host.overrideUserInterfaceStyle = style
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 340)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let previous = scene?.windows.first { $0.isKeyWindow }
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = style
        host.view.frame = window.bounds
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
            previous?.makeKey()
        }
        for _ in 0..<3 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }
        return DailyGameAXTreeCall227.strings(in: window)
    }

    private func recognizeTextLines(in image: UIImage) throws -> [String] {
        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }
    #endif
}

#if os(iOS)
private struct LockScreenCompositePreview14461: View {
    let subtitle: String
    let isLight: Bool
    let slots: [(String, SavedLookModel12466)]

    var body: some View {
        let textPrimary: Color = isLight ? Color(red: 0.08, green: 0.11, blue: 0.17) : .white
        let textSecondary: Color = isLight ? Color(red: 0.25, green: 0.30, blue: 0.40) : .white.opacity(0.75)
        let bgColors: [Color] = isLight
            ? [Color(red: 0.89, green: 0.93, blue: 0.98), Color(red: 0.82, green: 0.87, blue: 0.95)]
            : [Color(red: 0.11, green: 0.17, blue: 0.28), Color(red: 0.06, green: 0.09, blue: 0.16)]

        ZStack {
            LinearGradient(colors: bgColors, startPoint: .topLeading, endPoint: .bottomTrailing)
            VStack(spacing: 14) {
                Text("Thursday, Dec 3")
                    .font(.system(size: 17, weight: .semibold))
                    .foregroundStyle(textSecondary)
                Text("9:41")
                    .font(.system(size: 76, weight: .bold, design: .rounded).monospacedDigit())
                    .foregroundStyle(textPrimary.opacity(0.92))
                HStack(spacing: 18) {
                    ForEach(Array(slots.enumerated()), id: \.offset) { _, item in
                        VStack(spacing: 6) {
                            ZStack {
                                Circle().fill(isLight ? Color.black.opacity(0.08) : Color.white.opacity(0.14))
                                SavedLockCircle12466(model: item.1)
                                    .frame(width: 58, height: 58)
                            }
                            .frame(width: 62, height: 62)
                            Text(item.0)
                                .font(.caption2)
                                .foregroundStyle(textSecondary)
                                .lineLimit(1)
                                .minimumScaleFactor(0.7)
                        }
                    }
                }
                .foregroundStyle(textPrimary)
                Text(subtitle)
                    .font(.caption2.monospaced())
                    .foregroundStyle(textSecondary)
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 24)
        }
        .frame(width: 390, height: 340)
    }
}

private struct LockScreenCompositePreview14342: View {
    let subtitle: String
    let celticsModel: SavedLookModel12466
    let yesModel: SavedLookModel12466
    let ninersModel: SavedLookModel12466

    var body: some View {
        ZStack {
            LinearGradient(
                colors: [Color(red: 0.11, green: 0.17, blue: 0.28), Color(red: 0.06, green: 0.09, blue: 0.16)],
                startPoint: .topLeading,
                endPoint: .bottomTrailing
            )
            VStack(spacing: 14) {
                Text("Wednesday, Dec 2")
                    .font(.system(size: 17, weight: .semibold))
                    .foregroundStyle(.white.opacity(0.85))
                Text("9:41")
                    .font(.system(size: 76, weight: .bold, design: .rounded).monospacedDigit())
                    .foregroundStyle(.white.opacity(0.92))
                HStack(spacing: 18) {
                    slot(label: "Weather") {
                        Gauge(value: 0.40) {
                            Image(systemName: "cloud.rain.fill")
                        } currentValueLabel: {
                            Text("40%").monospacedDigit().minimumScaleFactor(0.5)
                        }
                        .gaugeStyle(.accessoryCircular)
                    }
                    slot(label: "NBA Champion") {
                        SavedLockCircle12466(model: celticsModel)
                    }
                    slot(label: "Rate Cut") {
                        SavedLockCircle12466(model: yesModel)
                    }
                    slot(label: "Super Bowl") {
                        SavedLockCircle12466(model: ninersModel)
                    }
                }
                .foregroundStyle(.white)
                Text(subtitle)
                    .font(.caption2.monospaced())
                    .foregroundStyle(.white.opacity(0.65))
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 24)
        }
        .frame(width: 390, height: 340)
    }

    @ViewBuilder
    private func slot<Content: View>(label: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(spacing: 6) {
            ZStack {
                Circle().fill(.white.opacity(0.14))
                content()
                    .frame(width: 58, height: 58)
            }
            .frame(width: 62, height: 62)
            Text(label)
                .font(.caption2)
                .foregroundStyle(.white.opacity(0.7))
                .lineLimit(1)
                .minimumScaleFactor(0.7)
        }
    }
}
#endif
