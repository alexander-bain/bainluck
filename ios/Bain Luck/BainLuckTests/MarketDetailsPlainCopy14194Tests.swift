import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #14194 — A market's information sheet uses plain reader words and omits
/// missing facts instead of printing engineering notes (`not a pre-event pin`,
/// `Schedule only; does not establish settlement.`, `Full venue rules are not
/// supplied in this payload.`), keeps its `"Attribution"` row unchanged, titles
/// the chart table's entity column `"Outcome"` instead of `"Participant"`, and
/// strips methodology/explanation prose and finished-game `"<1%"` readouts from
/// `"Probability Sources"` (`EventModelsView`).
@MainActor
final class MarketDetailsPlainCopy14194Tests: XCTestCase {

    private let referenceNow = ISO8601DateFormatter().date(from: "2026-12-01T21:55:00Z")!
    private let ptZone = TimeZone(identifier: "America/Los_Angeles")!

    private static let forbiddenSentences = [
        "not a pre-event pin",
        "Opening observation time not supplied",
        "does not establish settlement",
        "Schedule only; does not establish settlement",
        "not supplied in this payload",
        "Full venue rules are not supplied",
        "Observation time not supplied",
        "Not supplied",
    ]

    private func makeDecoder() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    private func makeMarket(
        name: String = "Will the U.S. confirm that aliens exist?",
        outcomeName: String = "Before 2029",
        openingProbability: Double? = 0.36,
        probability: Double? = 0.21,
        observedAt: String? = "2026-12-01T21:52:00Z",
        resolutionDate: String? = "2029-01-20T08:00:00Z",
        description: String? = nil,
        bookmakers: [String]? = ["kalshi"]
    ) throws -> FuturesMarketDetail {
        var outcome: [String: Any] = [
            "id": 101,
            "name": outcomeName,
        ]
        if let openingProbability { outcome["opening_probability"] = openingProbability }
        if let probability { outcome["probability"] = probability }
        if let observedAt {
            outcome["observed_at"] = observedAt
            outcome["last_updated"] = observedAt
        }
        var dict: [String: Any] = [
            "id": 99914194,
            "name": name,
            "category": "politics",
            "status": "active",
            "source": "kalshi",
            "mutually_exclusive": true,
            "outcomes": [outcome],
        ]
        if let resolutionDate { dict["resolution_date"] = resolutionDate }
        if let description { dict["description"] = description }
        if let bookmakers { dict["bookmakers"] = bookmakers }
        let data = try JSONSerialization.data(withJSONObject: dict)
        return try makeDecoder().decode(FuturesMarketDetail.self, from: data)
    }

    private func makeTimelineOutcome(name: String, prob: Double, change24h: Double? = nil) throws -> TimelineOutcomeMeta {
        var dict: [String: Any] = [
            "name": name,
            "current_probability": prob,
        ]
        if let change24h { dict["probability_change_24h"] = change24h }
        let data = try JSONSerialization.data(withJSONObject: dict)
        return try makeDecoder().decode(TimelineOutcomeMeta.self, from: data)
    }

    private func renderToImage<V: View>(
        _ view: V,
        colorScheme: ColorScheme,
        dynamicTypeSize: DynamicTypeSize = .large
    ) throws -> UIImage {
        let wrapped = view
            .frame(width: 390, alignment: .leading)
            .fixedSize(horizontal: false, vertical: true)
            .background(Color(.systemGroupedBackground))
            .environment(\.colorScheme, colorScheme)
        let hc = hostForMeasurement(wrapped, at: dynamicTypeSize)
        hc.sizingOptions = [.intrinsicContentSize]
        hc.view.insetsLayoutMarginsFromSafeArea = false
        hc.view.bounds = CGRect(x: 0, y: 0, width: 390, height: 1800)
        let sizeFit = hc.sizeThatFits(in: CGSize(width: 390, height: UIView.layoutFittingExpandedSize.height))
        let finalSize = CGSize(
            width: 390,
            height: max(ceil(sizeFit.height), ceil(hc.view.intrinsicContentSize.height)) + 12
        )
        hc.view.frame = CGRect(origin: .zero, size: finalSize)
        let window = UIWindow(frame: hc.view.frame)
        window.overrideUserInterfaceStyle = colorScheme == .dark ? .dark : .light
        window.rootViewController = hc
        window.isHidden = false
        defer { window.isHidden = true }

        let until = Date().addingTimeInterval(0.2)
        repeat {
            hc.view.setNeedsLayout()
            hc.view.layoutIfNeeded()
            RunLoop.current.run(until: min(until, Date().addingTimeInterval(0.01)))
        } while Date() < until

        let format = UIGraphicsImageRendererFormat()
        format.scale = 2.0
        return UIGraphicsImageRenderer(size: finalSize, format: format).image { _ in
            hc.view.drawHierarchy(in: hc.view.bounds, afterScreenUpdates: true)
        }
    }

    private func recognizeText(in image: UIImage) throws -> [String] {
        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }

    // MARK: - Model & Missing-Fact Omission

    func testDetailsSheetModelDropsAllThreeEngineeringNotesAndMissingPlaceholders() throws {
        let alienMarket = try makeMarket()
        let presentation = FuturesAtlasPresentation11666.build(
            market: alienMarket,
            now: referenceNow,
            timeZone: ptZone
        )
        let sheet = presentation.detailsSheet

        XCTAssertEqual(sheet.openingChanceValue, "36%")
        XCTAssertNil(sheet.openingChanceNote)
        XCTAssertEqual(sheet.currentOrSettlementValue, "21%")
        XCTAssertEqual(sheet.currentOrSettlementNote, "As of 1:52 PM PT")
        XCTAssertNotNil(sheet.scheduledResolutionValue)
        XCTAssertNil(sheet.scheduledResolutionNote)
        XCTAssertEqual(sheet.attributionSummary, "Kalshi")
        XCTAssertNil(sheet.settlementRules, "missing venue description omits settlement rules")

        let fields = [
            sheet.openingChanceValue,
            sheet.openingChanceNote,
            sheet.currentOrSettlementValue,
            sheet.currentOrSettlementNote,
            sheet.scheduledResolutionValue,
            sheet.scheduledResolutionNote,
            sheet.attributionSummary,
            sheet.settlementRules,
        ].compactMap { $0 }

        for field in fields {
            for forbidden in Self.forbiddenSentences {
                XCTAssertFalse(
                    field.localizedCaseInsensitiveContains(forbidden),
                    "Forbidden engineering text '\(forbidden)' leaked into '\(field)'"
                )
            }
        }
    }

    func testDetailsSheetModelOmitsMissingOptionalFactsUnderStandingRuling5() throws {
        let sparseMarket = try makeMarket(
            openingProbability: nil,
            probability: 0.44,
            observedAt: nil,
            resolutionDate: nil,
            description: "   "
        )
        let sheet = FuturesAtlasPresentation11666.build(
            market: sparseMarket,
            now: referenceNow,
            timeZone: ptZone
        ).detailsSheet

        XCTAssertNil(sheet.openingChanceValue)
        XCTAssertNil(sheet.openingChanceNote)
        XCTAssertNil(sheet.currentOrSettlementNote)
        XCTAssertNil(sheet.scheduledResolutionValue)
        XCTAssertNil(sheet.scheduledResolutionNote)
        XCTAssertNil(sheet.settlementRules)
    }

    private func makeEventModelsFixtures(
        status: String,
        statModelValue: Double = 0.64,
        espnValue: Double = 0.58,
        kalshiValue: Double = 0.61
    ) throws -> (EventDetail, EventHistoryResponse) {
        let eventJSON = """
        {
          "id": 999141940,
          "sport": "basketball_nba",
          "home_team": "Boston Celtics",
          "away_team": "New York Knicks",
          "commence_time": "2026-12-01T23:00:00Z",
          "status": "\(status)",
          "win_probability_sources": {
            "stat_model": { "value": \(statModelValue), "display_name": "Bain Luck Model", "type": "model", "color": "#8b5cf6" },
            "espn": { "value": \(espnValue), "display_name": "ESPN", "type": "model", "color": "#f97316" },
            "kalshi": { "value": \(kalshiValue), "display_name": "Kalshi", "type": "market", "color": "#22c55e" }
          }
        }
        """
        let historyJSON = """
        {
          "event_id": 999141940,
          "home_team": "Boston Celtics",
          "away_team": "New York Knicks",
          "status": "\(status)",
          "history": [],
          "win_prob_sources": {
            "stat_model": {
              "display_name": "Bain Luck Model",
              "type": "model",
              "color": "#8b5cf6",
              "methodology": "Clock sports: Based on Hal Stern's research. Final margin modeled as N(score_diff + spread × remaining_fraction, base_std × √remaining_fraction). Baseball: Remaining runs modeled as Poisson(runs_per_half_inning × half_innings_remaining).",
              "attribution": "Bain Luck Model"
            },
            "espn": {
              "display_name": "ESPN",
              "type": "model",
              "color": "#f97316",
              "methodology": "ESPN's internal win probability model, same data shown on ESPN.com game pages. Methodology is not publicly documented.",
              "attribution": "ESPN"
            },
            "kalshi": {
              "display_name": "Kalshi",
              "type": "market",
              "color": "#22c55e",
              "methodology": "The midpoint of the bid/ask spread for the 'Yes' contract on the game outcome market. Kalshi contracts settle at $1 if the event occurs and $0 otherwise, so the price directly represents the market's implied probability.",
              "attribution": "Kalshi"
            }
          }
        }
        """
        let decoder = makeDecoder()
        let event = try decoder.decode(EventDetail.self, from: Data(eventJSON.utf8))
        let history = try decoder.decode(EventHistoryResponse.self, from: Data(historyJSON.utf8))
        return (event, history)
    }

    // MARK: - Rendered View OCR Guards (Done-when #1, #2, #3, #4, #7, #8)

    func testRenderedDetailsSheetKeepsAttributionOmitsMissingRowsAndDropsEngineeringNotes() throws {
        let alienMarket = try makeMarket()
        let details = FuturesAtlasPresentation11666.build(
            market: alienMarket,
            now: referenceNow,
            timeZone: ptZone
        ).detailsSheet

        // Render the inner body rows cleanly (ScrollView inside UIHostingController collapses without a height constraint).
        let view = VStack(alignment: .leading, spacing: 14) {
            FuturesAtlasDetailsSheetView11666(details: details)
                .frame(height: 600)
        }
        let img = try renderToImage(view, colorScheme: .light)
        let joined = try recognizeText(in: img).joined(separator: "\n")

        XCTAssertTrue(joined.localizedCaseInsensitiveContains("Attribution"), "Expected 'Attribution' row label in OCR:\n\(joined)")
        XCTAssertFalse(joined.localizedCaseInsensitiveContains("Settlement rules"), "Empty rules row should be omitted in OCR:\n\(joined)")

        for forbidden in Self.forbiddenSentences {
            XCTAssertFalse(
                joined.localizedCaseInsensitiveContains(forbidden),
                "Forbidden note '\(forbidden)' appeared in rendered details sheet OCR:\n\(joined)"
            )
        }
    }

    func testEventModelsViewLiveShowsSourceNamesAndNumbersWithoutFormulasOrMarketJargon() throws {
        let (liveEvent, liveHistory) = try makeEventModelsFixtures(status: "live")
        let view = EventModelsView(
            eventId: liveEvent.id,
            preloadedEvent: liveEvent,
            preloadedHistory: liveHistory
        )
        .frame(height: 320)

        let img = try renderToImage(view, colorScheme: .light)
        let joined = try recognizeText(in: img).joined(separator: "\n")

        for required in ["Bain Luck Model", "ESPN", "Kalshi", "64%", "58%", "61%"] {
            XCTAssertTrue(
                joined.localizedCaseInsensitiveContains(required),
                "Expected '\(required)' on live Probability Sources page, got:\n\(joined)"
            )
        }
        for forbidden in [
            "Hal Stern",
            "score_diff",
            "Poisson",
            "not publicly documented",
            "bid/ask",
            "contract",
            "$1",
            "$0",
            "Why multiple sources",
            "price",
        ] {
            XCTAssertFalse(
                joined.localizedCaseInsensitiveContains(forbidden),
                "Forbidden jargon/formula '\(forbidden)' leaked on Probability Sources page:\n\(joined)"
            )
        }
    }

    func testEventModelsViewFinishedWithholdsModelProbabilitiesIncludingUnderOnePercent() throws {
        let (finalEvent, finalHistory) = try makeEventModelsFixtures(
            status: "completed",
            statModelValue: 0.004,
            espnValue: 0.996,
            kalshiValue: 0.004
        )
        let view = EventModelsView(
            eventId: finalEvent.id,
            preloadedEvent: finalEvent,
            preloadedHistory: finalHistory
        )
        .frame(height: 320)

        let img = try renderToImage(view, colorScheme: .light)
        let joined = try recognizeText(in: img).joined(separator: "\n")

        for required in ["Bain Luck Model", "ESPN", "Kalshi"] {
            XCTAssertTrue(
                joined.localizedCaseInsensitiveContains(required),
                "Expected '\(required)' on finished Probability Sources page, got:\n\(joined)"
            )
        }
        for forbidden in ["<1%", "1%", "99%", "100%", "0%"] {
            XCTAssertFalse(
                joined.contains(forbidden),
                "Finished game must not print open-game percentage '\(forbidden)' on Probability Sources:\n\(joined)"
            )
        }
    }

    func testRenderedLeaderboardHeaderReadsOutcomeNeverParticipant() throws {
        let rows = [
            try makeTimelineOutcome(name: "Before 2027", prob: 0.12, change24h: nil),
            try makeTimelineOutcome(name: "2027 - 2028", prob: 0.21, change24h: -0.02),
            try makeTimelineOutcome(name: "Before 2029", prob: 0.36, change24h: 0.01),
        ]
        let columns = EvolutionLeaderboardGeometry.columns(for: rows, at: .large, renderedPercents: [12, 21, 36])
        let table = VStack(spacing: 0) {
            EvolutionLeaderboardHeader(columns: columns)
            ForEach(Array(rows.enumerated()), id: \.offset) { idx, row in
                EvolutionLeaderboardRow(
                    position: idx + 1,
                    outcome: row,
                    color: .blue,
                    isSelected: idx == 2,
                    isHighlighted: false,
                    columns: columns,
                    renderedPercent: [12, 21, 36][idx]
                )
            }
        }
        let img = try renderToImage(table, colorScheme: .light)
        let joined = try recognizeText(in: img).joined(separator: "\n")

        XCTAssertTrue(joined.localizedCaseInsensitiveContains("Outcome"), "Expected 'Outcome' table header in OCR:\n\(joined)")
        XCTAssertFalse(joined.localizedCaseInsensitiveContains("Participant"), "'Participant' table header leaked in OCR:\n\(joined)")
    }

    // MARK: - 390pt Light & Dark Simulator Proof Sheets (Done-when #5)

    func testRender390ptLightAndDarkProofSheetsIfRequested() throws {
        let env = ProcessInfo.processInfo.environment
        guard let outputDir = [
            env["BL_RENDER_14194_DIR"],
            env["TEST_RUNNER_BL_RENDER_14194_DIR"],
            env["SIMCTL_CHILD_BL_RENDER_14194_DIR"],
        ]
        .compactMap({ $0 })
        .first(where: { !$0.isEmpty }) else {
            return
        }

        let alienMarket = try makeMarket()
        let details = FuturesAtlasPresentation11666.build(
            market: alienMarket,
            now: referenceNow,
            timeZone: ptZone
        ).detailsSheet

        let dateRows = [
            try makeTimelineOutcome(name: "Before 2027", prob: 0.12, change24h: nil),
            try makeTimelineOutcome(name: "2027–2028", prob: 0.21, change24h: -0.02),
            try makeTimelineOutcome(name: "2029 or later", prob: 0.67, change24h: 0.02),
        ]
        let columns = EvolutionLeaderboardGeometry.columns(for: dateRows, at: .large, renderedPercents: [12, 21, 67])
        let (liveModelsEvent, liveModelsHistory) = try makeEventModelsFixtures(status: "live")
        let (finalModelsEvent, finalModelsHistory) = try makeEventModelsFixtures(
            status: "completed",
            statModelValue: 0.004,
            espnValue: 0.996,
            kalshiValue: 0.004
        )

        func buildSheet(modeLabel: String) -> some View {
            VStack(alignment: .leading, spacing: 14) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("SIMULATOR SHEET — #14194 (\(modeLabel))")
                        .font(.caption.weight(.bold))
                        .foregroundStyle(.secondary)
                    Text("Info sheet (\"Attribution\"), table (\"Outcome\"), & Probability Sources (live + finished)")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }

                FuturesAtlasDetailsSheetView11666(details: details)
                    .frame(height: 460)
                    .clipShape(RoundedRectangle(cornerRadius: 14))

                Text("Full chart table (dates under \"Outcome\")")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)

                VStack(spacing: 0) {
                    EvolutionLeaderboardHeader(columns: columns)
                    ForEach(Array(dateRows.enumerated()), id: \.offset) { idx, row in
                        EvolutionLeaderboardRow(
                            position: idx + 1,
                            outcome: row,
                            color: [.blue, .orange, .green][idx],
                            isSelected: idx == 1,
                            isHighlighted: false,
                            columns: columns,
                            renderedPercent: [12, 21, 67][idx]
                        )
                    }
                }
                .background(Color(.secondarySystemGroupedBackground))
                .clipShape(RoundedRectangle(cornerRadius: 12))

                Text("Probability Sources — live game (names + numbers, no formulas)")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)

                EventModelsView(
                    eventId: liveModelsEvent.id,
                    preloadedEvent: liveModelsEvent,
                    preloadedHistory: liveModelsHistory
                )
                .frame(height: 300)
                .clipShape(RoundedRectangle(cornerRadius: 12))

                Text("Probability Sources — finished game (no \"<1%\" beside models)")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)

                EventModelsView(
                    eventId: finalModelsEvent.id,
                    preloadedEvent: finalModelsEvent,
                    preloadedHistory: finalModelsHistory
                )
                .frame(height: 300)
                .clipShape(RoundedRectangle(cornerRadius: 12))
            }
            .padding(14)
        }

        let fm = FileManager.default
        try fm.createDirectory(atPath: outputDir, withIntermediateDirectories: true)

        for (filename, label, scheme) in [
            ("sheet-14194-light.png", "390pt · Light", ColorScheme.light),
            ("sheet-14194-dark.png", "390pt · Dark", ColorScheme.dark),
        ] {
            let img = try renderToImage(buildSheet(modeLabel: label), colorScheme: scheme)
            let data = try XCTUnwrap(img.pngData())
            try data.write(to: URL(fileURLWithPath: outputDir).appendingPathComponent(filename))
        }
    }
}
