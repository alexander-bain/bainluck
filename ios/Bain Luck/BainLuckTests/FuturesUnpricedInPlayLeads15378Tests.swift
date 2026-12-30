import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
#endif

/// `#15378` Fault 3: when no option still in play on an open market has a recent
/// probability, the page must lead with `"No recent probability"`, list the live
/// in-play options by name, fold eliminated/settled losers under `"N are out"`,
/// and never print a settled loser as `"0%"` with an `"As of"` clock.
@MainActor
final class FuturesUnpricedInPlayLeads15378Tests: XCTestCase {

    private let referenceNow = ISO8601DateFormatter().date(from: "2026-12-09T20:00:00Z")!

    private func makeDecoder() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    private func makeMarket() -> FuturesMarketDetail {
        let outcomes: [[String: Any]] = [
            // 4 live options still in play, withheld / no recent probability
            ["id": 1, "name": "Harbor Lantern", "observed_at": "2026-11-13T18:00:00Z", "last_updated": "2026-11-13T18:00:00Z"],
            ["id": 2, "name": "Silver Pines", "observed_at": "2026-11-14T10:00:00Z", "last_updated": "2026-11-14T10:00:00Z"],
            ["id": 3, "name": "Copper Valley", "observed_at": "2026-11-13T12:00:00Z", "last_updated": "2026-11-13T12:00:00Z"],
            ["id": 4, "name": "Cedar Ridge"],
            // 2 authoritatively settled losers on open market that still carry raw 0.0 + old lastUpdated
            [
                "id": 5, "name": "Maple Drift", "probability": 0.0,
                "is_winner": false, "resolution_source": "api_settlement",
                "observed_at": "2026-11-13T18:00:00Z", "last_updated": "2026-11-13T18:00:00Z",
            ],
            [
                "id": 6, "name": "Northbound", "probability": 0.0,
                "is_winner": false, "resolution_source": "clob_authoritative",
                "observed_at": "2026-11-14T09:00:00Z", "last_updated": "2026-11-14T09:00:00Z",
            ],
            // 4 options explicitly flagged is_out
            ["id": 7, "name": "Ironwood", "is_out": true],
            ["id": 8, "name": "Sunlit Creek", "is_out": true],
            ["id": 9, "name": "Granite Peak", "is_out": true],
            ["id": 10, "name": "Riverbend", "is_out": true],
        ]
        let payload: [String: Any] = [
            "id": 70239553,
            "name": "Made-up Award Winner",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "status": "active",
            "source": "polymarket",
            "mutually_exclusive": true,
            "outcomes": outcomes,
        ]
        let data = try! JSONSerialization.data(withJSONObject: payload)
        return try! makeDecoder().decode(FuturesMarketDetail.self, from: data)
    }

    func testSettledLosersReadOutAndLiveInPlayOptionsLeadWhenUnpriced() {
        let market = makeMarket()
        XCTAssertNil(futuresDetailHeroOutcome(market))

        let page = FuturesAtlasPresentation11666.build(market: market, now: referenceNow)
        XCTAssertNil(page.header.selectedOutcomeName)
        XCTAssertEqual(page.header.primaryDisplay, .noRecentProbability(lastRecordedText: nil))

        XCTAssertFalse(page.body.hasAnyLiveNumber)
        XCTAssertTrue(page.body.leadsWithUnpricedInPlay)
        XCTAssertTrue(page.body.listedRows.isEmpty)

        XCTAssertEqual(
            page.body.inPlayWithoutRecentPrice.map(\.name),
            ["Cedar Ridge", "Copper Valley", "Harbor Lantern", "Silver Pines"]
        )
        XCTAssertEqual(page.body.outRows.count, 6)
        XCTAssertTrue(page.body.outRows.allSatisfy { $0.displayValue == .out })
        XCTAssertFalse(page.body.allRows.contains {
            if case .chance = $0.displayValue { return true }
            return false
        })

        XCTAssertEqual(OutOutcomesDisclosure15378(names: ["One"]).summary, "1 is out")
        XCTAssertEqual(OutOutcomesDisclosure15378(names: page.body.outRows.map(\.name)).summary, "6 are out")
    }

    /// Two options with a number and two that are out: a page of four rows.
    private func makePricedMarket(status: String) -> FuturesMarketDetail {
        let settled = status == "resolved"
        let outcomes: [[String: Any]] = [
            [
                "id": 1, "name": "Harbor Lantern", "probability": settled ? 1.0 : 0.42,
                "is_winner": settled,
                "observed_at": "2026-12-09T19:50:00Z", "last_updated": "2026-12-09T19:50:00Z",
            ],
            [
                "id": 2, "name": "Silver Pines", "probability": settled ? 0.0 : 0.21,
                "is_winner": false,
                "observed_at": "2026-12-09T19:50:00Z", "last_updated": "2026-12-09T19:50:00Z",
            ],
            [
                "id": 3, "name": "Maple Drift", "probability": 0.0,
                "is_winner": false, "resolution_source": "api_settlement",
                "observed_at": "2026-11-13T18:00:00Z", "last_updated": "2026-11-13T18:00:00Z",
            ],
            [
                "id": 4, "name": "Northbound", "probability": 0.0,
                "is_winner": false, "resolution_source": "api_settlement",
                "observed_at": "2026-11-13T18:00:00Z", "last_updated": "2026-11-13T18:00:00Z",
            ],
        ]
        let payload: [String: Any] = [
            "id": 70239553,
            "name": "Made-up Award Winner",
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "status": status,
            "source": "polymarket",
            "mutually_exclusive": true,
            "outcomes": outcomes,
        ]
        let data = try! JSONSerialization.data(withJSONObject: payload)
        return try! makeDecoder().decode(FuturesMarketDetail.self, from: data)
    }

    /// Fault 4: "Chance over time" drew flat lines near zero for the options that were out.
    func testTheChartDrawsNoLineForAnOptionThatIsOut() {
        // No option still in play has a number: the page puts the words where the chart would be.
        let unpriced = FuturesAtlasPresentation11666.build(market: makeMarket(), now: referenceNow)
        XCTAssertTrue(unpriced.body.leadsWithUnpricedInPlay)
        XCTAssertEqual(FuturesAtlasPresentation11666.chartContenderNames15378(for: unpriced.body), [])

        // Some do: the chart draws those, and the options that are out stay in the rows only.
        let priced = FuturesAtlasPresentation11666.build(
            market: makePricedMarket(status: "active"), now: referenceNow
        )
        XCTAssertFalse(priced.body.leadsWithUnpricedInPlay)
        XCTAssertEqual(priced.body.outRows.map(\.name).sorted(), ["Maple Drift", "Northbound"])
        XCTAssertEqual(
            FuturesAtlasPresentation11666.chartContenderNames15378(for: priced.body),
            ["Harbor Lantern", "Silver Pines"]
        )

        // Settled: every headline row keeps its line, the losers included.
        let settled = FuturesAtlasPresentation11666.build(
            market: makePricedMarket(status: "resolved"), now: referenceNow
        )
        XCTAssertTrue(settled.body.isResolved)
        let settledNames = FuturesAtlasPresentation11666.chartContenderNames15378(for: settled.body)
        XCTAssertEqual(
            settledNames,
            FuturesAtlasPresentation11666.firstScreenHeadlineRows192A(for: settled.body).map(\.name)
        )
        XCTAssertTrue(settledNames.contains("Maple Drift"))
    }

    #if os(iOS)
    func testUnpricedInPlayCardLeadsWithLiveNamesAndFoldsOutOptionsAt390Light() throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let market = makeMarket()
        let page = FuturesAtlasPresentation11666.build(market: market, now: referenceNow)
        let unpricedInPlayRows = Array(
            page.body.inPlayWithoutRecentPrice.prefix(FuturesAtlasPresentation11666.firstScreenHeadlineLimit192A)
        )
        let outNames = page.body.outRows.map(\.name)

        let card = FuturesAtlasHeadlineCard192A(
            market: market,
            header: page.header,
            headlineRows: [],
            allFieldLabel: nil,
            onOpenDetails: {},
            onOpenFullField: {},
            foldedNames: page.body.foldedNames,
            unpricedInPlayRows: unpricedInPlayRows,
            outNames: outNames
        )
        .padding(16)
        .frame(width: 390, height: 480, alignment: .top)
        .background(DS.surface)
        .environment(\.colorScheme, .light)
        .environment(\.horizontalSizeClass, .compact)

        let bounds = CGRect(x: 0, y: 0, width: 390, height: 480)
        let host = hostForMeasurement(card, at: .large)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        host.view.frame = bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }

        if let rawDir = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_SAVE_FUTURES_15378_DIR"]
            ?? ProcessInfo.processInfo.environment["BL_SAVE_FUTURES_15378_DIR"],
           !rawDir.isEmpty,
           let png = image.pngData() {
            let url = URL(fileURLWithPath: rawDir, isDirectory: true)
            try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
            try png.write(to: url.appendingPathComponent("futures-unpriced-inplay-390.png"))
        }

        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        let joined = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")

        XCTAssertTrue(joined.localizedCaseInsensitiveContains("No recent probability"), "OCR: \(joined)")
        for name in ["Harbor Lantern", "Silver Pines", "Copper Valley", "Cedar Ridge"] {
            XCTAssertTrue(joined.localizedCaseInsensitiveContains(name), "Missing live option '\(name)' in OCR: \(joined)")
        }
        XCTAssertTrue(joined.localizedCaseInsensitiveContains("6 are out"), "Missing '6 are out' in OCR: \(joined)")
        XCTAssertFalse(joined.contains("0%"), "Must never print settled loser as 0%: \(joined)")
        XCTAssertFalse(joined.localizedCaseInsensitiveContains("As of"), "Must not show 'As of' for unpriced market: \(joined)")
        XCTAssertFalse(joined.localizedCaseInsensitiveContains("Maple Drift"), "Out losers must stay folded: \(joined)")
        XCTAssertFalse(joined.localizedCaseInsensitiveContains("Northbound"), "Out losers must stay folded: \(joined)")
    }
    #endif
}
