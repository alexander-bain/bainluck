import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

#if os(iOS)
@MainActor
final class FilmBoxOfficeCard14555Tests: XCTestCase {

    // MARK: - Unit Tests (Ruling 603 Truth Kicker + 592: A Pill + Leader Resolution)

    func testTruthKickerReadsOpeningWeekendOnlyOnFirstWeekend() {
        XCTAssertEqual(FilmBoxOfficeCard14555.kickerText(weekendNumber: 1), "Opening weekend")
        XCTAssertEqual(FilmBoxOfficeCard14555.kickerText(weekendNumber: 2), "Weekend box office")
        XCTAssertEqual(FilmBoxOfficeCard14555.kickerText(weekendNumber: 3), "Weekend box office")
        XCTAssertEqual(
            FilmBoxOfficeCard14555.hungerGamesThirdWeekendFixture.truthKicker,
            "Weekend box office"
        )
        XCTAssertEqual(
            FilmBoxOfficeCard14555.violentNightOpeningWeekendFixture.truthKicker,
            "Opening weekend"
        )
    }

    func testChancePillAndLeaderSelection() {
        let hg = FilmBoxOfficeCard14555.hungerGamesThirdWeekendFixture
        XCTAssertEqual(hg.badgeText, "40% chance")
        XCTAssertEqual(FilmBoxOfficeCard14555.leaderIndex(in: hg.ranges), 2)
        XCTAssertEqual(hg.ranges.map(\.percent).reduce(0, +), 100)

        let implicitRanges = [
            FilmBoxOfficeRange14555(label: "Low", percent: 15),
            FilmBoxOfficeRange14555(label: "High", percent: 55),
        ]
        XCTAssertEqual(FilmBoxOfficeCard14555.leaderIndex(in: implicitRanges), 1)
    }

    func testChancePillBoundsHundredOnlyWhileOpen() {
        XCTAssertEqual(FilmBoxOfficeCard14555.chancePillText(percent: 99), "99% chance")
        XCTAssertEqual(FilmBoxOfficeCard14555.chancePillText(percent: 100, isOpenMarket: true), ">99% chance")
        XCTAssertEqual(FilmBoxOfficeCard14555.chancePillText(percent: 100, isOpenMarket: false), "100% chance")
    }

    func testColumnPercentBoundsHundredOnlyWhileOpen() {
        XCTAssertEqual(FilmBoxOfficeCard14555.columnPercentText(99), "99%")
        XCTAssertEqual(FilmBoxOfficeCard14555.columnPercentText(100, isOpenMarket: true), ">99%")
        XCTAssertEqual(FilmBoxOfficeCard14555.columnPercentText(100, isOpenMarket: false), "100%")
    }

    func testSpokenPercentBoundsHundredOnlyWhileOpen() {
        XCTAssertEqual(FilmBoxOfficeCard14555.spokenPercentText(99), "99 percent")
        XCTAssertEqual(FilmBoxOfficeCard14555.spokenPercentText(100, isOpenMarket: true), "more than 99 percent")
        XCTAssertEqual(FilmBoxOfficeCard14555.spokenPercentText(100, isOpenMarket: false), "100 percent")
    }

    func testServedHundredUsesOpenMarketBounds() throws {
        let json = """
        {
          "film_title": "Sleepers",
          "most_likely_range_label": "$4M–$5M",
          "most_likely_percent": 100,
          "ranges": [
            { "label": "$4M–$5M", "probability": 0.996, "rendered_percent": 100, "is_leader": true },
            { "label": "$5M+", "probability": 0.004, "rendered_percent": 0 }
          ]
        }
        """
        let served = try JSONDecoder().decode(ServedBoxOfficeCard14555.self, from: Data(json.utf8))
        let card = try XCTUnwrap(FilmBoxOfficeCard14555.fromServed(served))
        let range = try XCTUnwrap(card.ranges.first)
        XCTAssertEqual(served.ranges.first?.renderedPercent, 100)
        XCTAssertEqual(range.percent, 100)
        XCTAssertEqual(card.badgeText, ">99% chance")
        XCTAssertEqual(FilmBoxOfficeCard14555.columnPercentText(range.percent, isOpenMarket: card.isOpenMarket), ">99%")
        XCTAssertEqual(FilmBoxOfficeCard14555.spokenPercentText(range.percent, isOpenMarket: card.isOpenMarket), "more than 99 percent")
    }

    // MARK: - Hosted 390 pt Light Tests (Default + Largest Standard Text)

    func testBuiltDrawing1CardRendersLegiblyAt390PtLightDefaultAndLargestText() throws {
        let hg = FilmBoxOfficeCard14555.hungerGamesThirdWeekendFixture

        let defaultImg = try renderCard390Light(data: hg, typeSize: .large, height: 460)
        let defaultText = try recognizeText(in: defaultImg)
        XCTAssertTrue(defaultText.uppercased().contains("WEEKEND BOX OFFICE"), "Later weekend must use Weekend box office kicker: \(defaultText)")
        XCTAssertFalse(defaultText.uppercased().contains("OPENING WEEKEND"), "3rd weekend fixture must NOT show Opening weekend kicker: \(defaultText)")
        XCTAssertTrue(defaultText.contains("Hunger Games"), "Expected title in default render: \(defaultText)")
        XCTAssertTrue(defaultText.contains("$22.5M"), "Expected top range in default render: \(defaultText)")
        XCTAssertTrue(defaultText.contains("40% chance"), "Expected 592: A badge text in default render: \(defaultText)")
        XCTAssertTrue(defaultText.contains("12%"), "Expected column 1 percent: \(defaultText)")
        XCTAssertTrue(defaultText.contains("27%"), "Expected column 2 percent: \(defaultText)")
        XCTAssertTrue(defaultText.contains("40%"), "Expected column 3 percent: \(defaultText)")
        XCTAssertTrue(defaultText.contains("21%"), "Expected column 4 percent: \(defaultText)")

        let largestImg = try renderCard390Light(data: hg, typeSize: .xxxLarge, height: 670)
        let largestText = try recognizeText(in: largestImg)
        XCTAssertTrue(largestText.uppercased().contains("WEEKEND BOX OFFICE"), "Expected kicker at xxxLarge: \(largestText)")
        XCTAssertTrue(largestText.contains("Reaping"), "Title must not truncate at xxxLarge: \(largestText)")
        XCTAssertTrue(largestText.contains("40% chance"), "Chance pill must render untruncated at xxxLarge: \(largestText)")
        XCTAssertTrue(largestText.contains("Under"), "Expected first range column label at xxxLarge: \(largestText)")
        XCTAssertTrue(largestText.contains("$25M+"), "Expected fourth range column label at xxxLarge: \(largestText)")

        // Opening weekend fixture uses Opening weekend kicker
        let openingImg = try renderCard390Light(
            data: FilmBoxOfficeCard14555.violentNightOpeningWeekendFixture,
            typeSize: .large,
            height: 460
        )
        let openingText = try recognizeText(in: openingImg)
        XCTAssertTrue(openingText.uppercased().contains("OPENING WEEKEND"), "First weekend must read Opening weekend: \(openingText)")
    }

    func testWayBMultiFilmPillsRenderWithoutEllipsisAndKeepUniformCardHeight() throws {
        let slate = FilmBoxOfficeCard14555.weekendSlateFixture
        XCTAssertEqual(slate.map(\.shortPillTitle), ["Hunger Games", "Violent Night 2", "Behemoth!"])
        XCTAssertFalse(slate.contains(where: { $0.shortPillTitle.contains("...") || $0.shortPillTitle.contains("…") }))

        for typeSize in [DynamicTypeSize.large, .xxxLarge] {
            let canvasHeight: CGFloat = typeSize == .xxxLarge ? 740 : 510
            let sizeZero = try measureSlateCardSize(
                films: slate,
                selectedIndex: 0,
                typeSize: typeSize,
                height: canvasHeight
            )
            let sizeOne = try measureSlateCardSize(
                films: slate,
                selectedIndex: 1,
                typeSize: typeSize,
                height: canvasHeight
            )
            let sizeTwo = try measureSlateCardSize(
                films: slate,
                selectedIndex: 2,
                typeSize: typeSize,
                height: canvasHeight
            )
            XCTAssertEqual(sizeZero.height, sizeOne.height, accuracy: 0.5, "Switching pills must not change card height at \(typeSize)")
            XCTAssertEqual(sizeZero.height, sizeTwo.height, accuracy: 0.5, "Switching to film 2 must not change card height at \(typeSize)")
        }

        let defaultSlateImg = try renderSlate390Light(films: slate, selectedIndex: 0, typeSize: .large, height: 500)
        let defaultText = try recognizeText(in: defaultSlateImg)
        XCTAssertTrue(defaultText.contains("Hunger Games"), "Expected first pill in render: \(defaultText)")
        XCTAssertTrue(defaultText.contains("Violent Night 2"), "Expected second pill in render: \(defaultText)")
        XCTAssertTrue(defaultText.uppercased().contains("WEEKEND BOX OFFICE"), "Active film 0 uses Weekend box office: \(defaultText)")
        XCTAssertFalse(defaultText.contains("..."), "Pills must never truncate with ellipsis: \(defaultText)")

        let switchedSlateImg = try renderSlate390Light(films: slate, selectedIndex: 1, typeSize: .large, height: 500)
        let switchedText = try recognizeText(in: switchedSlateImg)
        XCTAssertTrue(switchedText.uppercased().contains("OPENING WEEKEND"), "Active film 1 uses Opening weekend: \(switchedText)")
        XCTAssertTrue(switchedText.contains("$8M"), "Expected Violent Night 2 range when selected: \(switchedText)")
        XCTAssertTrue(switchedText.contains("58% chance"), "Expected Violent Night 2 chance pill: \(switchedText)")

        let largestSlateImg = try renderSlate390Light(films: slate, selectedIndex: 0, typeSize: .xxxLarge, height: 740)
        let largestText = try recognizeText(in: largestSlateImg)
        XCTAssertTrue(largestText.contains("Hunger Games"), "Expected Hunger Games pill at xxxLarge: \(largestText)")
        XCTAssertTrue(largestText.contains("40% chance"), "Expected 40% chance pill at xxxLarge: \(largestText)")
        XCTAssertFalse(largestText.contains("..."), "No ellipsis truncation at xxxLarge: \(largestText)")
    }

    func testSevenColumnOpenMarketUsesUnderOnePercentAndEndsPlusLeaderLabels() throws {
        XCTAssertEqual(FilmBoxOfficeCard14555.columnPercentText(0), "<1%")
        XCTAssertEqual(FilmBoxOfficeCard14555.columnPercentText(14), "14%")
        XCTAssertEqual(FilmBoxOfficeCard14555.chancePillText(percent: 0), "<1% chance")

        let seven = FilmBoxOfficeCard14555.sevenRangeOpenMarketFixture
        XCTAssertEqual(seven.ranges.count, 7)

        let defaultImg = try renderCard390Light(data: seven, typeSize: .large, height: 470)
        let defaultText = try recognizeText(in: defaultImg)
        XCTAssertTrue(defaultText.contains("<1%"), "Open-market 0% range must print <1%: \(defaultText)")
        XCTAssertFalse(defaultText.contains(" 0%"), "Open-market 0% range must never print 0%: \(defaultText)")
        XCTAssertTrue(defaultText.contains("14%"), "Expected 14% column: \(defaultText)")
        XCTAssertTrue(defaultText.contains("26%"), "Expected 26% column: \(defaultText)")
        XCTAssertTrue(defaultText.contains("31%"), "Expected leader 31% column: \(defaultText)")
        XCTAssertTrue(defaultText.contains("19%"), "Expected 19% column: \(defaultText)")
        XCTAssertTrue(defaultText.contains("10%"), "Expected 10% column: \(defaultText)")
        XCTAssertTrue(defaultText.contains("<2m"), "Expected left end label <2m: \(defaultText)")
        XCTAssertTrue(defaultText.contains("4m") && defaultText.contains("5m"), "Expected leader label 4m–5m: \(defaultText)")
        XCTAssertTrue(defaultText.contains("7m+"), "Expected right end label 7m+: \(defaultText)")
        XCTAssertFalse(defaultText.contains("..."), "Seven-column card must not truncate: \(defaultText)")

        let largestImg = try renderCard390Light(data: seven, typeSize: .xxxLarge, height: 670)
        let largestText = try recognizeText(in: largestImg)
        XCTAssertTrue(largestText.contains("<1%"), "Expected <1% at xxxLarge: \(largestText)")
        XCTAssertTrue(largestText.contains("31%"), "Expected leader 31% at xxxLarge: \(largestText)")
        XCTAssertTrue(largestText.contains("<2m"), "Expected left end label <2m at xxxLarge: \(largestText)")
        XCTAssertTrue(largestText.contains("7m+"), "Expected right end label 7m+ at xxxLarge: \(largestText)")
        XCTAssertFalse(largestText.contains("..."), "No ellipsis on 7-column card at xxxLarge: \(largestText)")

        let env = ProcessInfo.processInfo.environment
        if let outDir = env["RENDER_14555_SEVEN_DIR"] ?? env["TEST_RUNNER_RENDER_14555_SEVEN_DIR"],
           !outDir.isEmpty {
            let dir = URL(fileURLWithPath: outDir, isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try XCTUnwrap(defaultImg.pngData()).write(
                to: dir.appendingPathComponent("14555-7col-light-default-390.png")
            )
            try XCTUnwrap(largestImg.pngData()).write(
                to: dir.appendingPathComponent("14555-7col-light-largest-390.png")
            )
        }
    }

    func testSevenColumnLeaderLabelAlignsUnderActualColumnAtIndices1And5AndZeroGatesOpenMarket() throws {
        XCTAssertEqual(FilmBoxOfficeCard14555.columnPercentText(0, isOpenMarket: true), "<1%")
        XCTAssertEqual(FilmBoxOfficeCard14555.columnPercentText(0, isOpenMarket: false), "0%")
        XCTAssertEqual(FilmBoxOfficeCard14555.chancePillText(percent: 0, isOpenMarket: true), "<1% chance")
        XCTAssertEqual(FilmBoxOfficeCard14555.chancePillText(percent: 0, isOpenMarket: false), "0% chance")
        XCTAssertEqual(FilmBoxOfficeCard14555.spokenPercentText(0, isOpenMarket: false), "0 percent")
        XCTAssertLessThan(FilmBoxOfficeCard14555.denseLeaderCenterFraction(index: 1, count: 7), 0.30)
        XCTAssertGreaterThan(FilmBoxOfficeCard14555.denseLeaderCenterFraction(index: 5, count: 7), 0.70)

        let leftLeaderCard = FilmBoxOfficeCardData14555(
            id: "fixture-7col-leader-index-1",
            filmTitle: "Sleepers",
            weekendNumber: 1,
            regionSubtitle: "US & Canada",
            categoryTag: "ENTERTAINMENT",
            posterMonogram: "SL",
            posterPalette: .slateIndigo,
            summaryHeading: "Most likely opening total",
            mostLikelyRangeLabel: "2m–3m",
            mostLikelyPercent: 41,
            ranges: [
                FilmBoxOfficeRange14555(label: "<2m", percent: 5),
                FilmBoxOfficeRange14555(label: "2m–3m", percent: 41, isLeader: true),
                FilmBoxOfficeRange14555(label: "3m–4m", percent: 24),
                FilmBoxOfficeRange14555(label: "4m–5m", percent: 15),
                FilmBoxOfficeRange14555(label: "5m–6m", percent: 9),
                FilmBoxOfficeRange14555(label: "6m–7m", percent: 4),
                FilmBoxOfficeRange14555(label: "7m+", percent: 2),
            ]
        )
        let leftImg = try renderCard390Light(data: leftLeaderCard, typeSize: .large, height: 470)
        let leftObs = try recognizeObservations(in: leftImg)
        let leftLeaderBox = try XCTUnwrap(
            leftObs
                .filter { ($0.text.contains("2m") && $0.text.contains("3m")) && !$0.text.contains("chance") && !$0.text.contains("Most") }
                .min(by: { $0.midYFraction < $1.midYFraction }),
            "Missing index-1 leader label on axis in OCR: \(leftObs.map(\.text))"
        )
        XCTAssertLessThan(
            leftLeaderBox.midXFraction,
            0.44,
            "Leader at index 1 ('2m–3m') must sit in left half under bar 1, got midX=\(leftLeaderBox.midXFraction)"
        )

        let rightLeaderCard = FilmBoxOfficeCardData14555(
            id: "fixture-7col-leader-index-5",
            filmTitle: "Sleepers",
            weekendNumber: 1,
            regionSubtitle: "US & Canada",
            categoryTag: "ENTERTAINMENT",
            posterMonogram: "SL",
            posterPalette: .slateIndigo,
            summaryHeading: "Most likely opening total",
            mostLikelyRangeLabel: "6m–7m",
            mostLikelyPercent: 39,
            ranges: [
                FilmBoxOfficeRange14555(label: "<2m", percent: 2),
                FilmBoxOfficeRange14555(label: "2m–3m", percent: 4),
                FilmBoxOfficeRange14555(label: "3m–4m", percent: 9),
                FilmBoxOfficeRange14555(label: "4m–5m", percent: 15),
                FilmBoxOfficeRange14555(label: "5m–6m", percent: 24),
                FilmBoxOfficeRange14555(label: "6m–7m", percent: 39, isLeader: true),
                FilmBoxOfficeRange14555(label: "7m+", percent: 7),
            ]
        )
        let rightImg = try renderCard390Light(data: rightLeaderCard, typeSize: .large, height: 470)
        let rightObs = try recognizeObservations(in: rightImg)
        let rightLeaderBox = try XCTUnwrap(
            rightObs
                .filter { ($0.text.contains("6m") && $0.text.contains("7m")) && !$0.text.contains("chance") && !$0.text.contains("Most") }
                .min(by: { $0.midYFraction < $1.midYFraction }),
            "Missing index-5 leader label on axis in OCR: \(rightObs.map(\.text))"
        )
        XCTAssertGreaterThan(
            rightLeaderBox.midXFraction,
            0.56,
            "Leader at index 5 ('6m–7m') must sit in right half under bar 5, got midX=\(rightLeaderBox.midXFraction)"
        )
    }

    func testServedBoxOfficeCardDecodesDisplayLabelsThroughDiscoverRoundupCardView() throws {
        let json = """
        {
          "kicker": "Opening weekend",
          "tag": "Entertainment",
          "footer": "See all opening weekends",
          "order": "sequence",
          "presentation": "rows",
          "rows": [
            {
              "market_id": 81001,
              "outcome_id": 91004,
              "label": "Sleepers · 4m–5m",
              "probability": 0.31,
              "rendered_percent": 31,
              "box_office_card": {
                "market_id": 81001,
                "film_title": "Sleepers",
                "short_pill_title": "Sleepers",
                "weekend_number": 1,
                "weekend_label": "Opening weekend",
                "kicker": "Opening weekend",
                "region_subtitle": "US & Canada",
                "weekend_dates": "Dec 12–14",
                "resolution_date": "2026-12-15",
                "most_likely_range_label": "4m–5m",
                "most_likely_display_label": "$4M–$5M",
                "most_likely_percent": 31,
                "ranges": [
                  { "outcome_id": 91001, "label": "<2m", "display_label": "Under $2M", "probability": 0.0, "rendered_percent": 0, "is_leader": false },
                  { "outcome_id": 91002, "label": "2m–3m", "display_label": "$2M–$3M", "probability": 0.14, "rendered_percent": 14, "is_leader": false },
                  { "outcome_id": 91003, "label": "3m–4m", "display_label": "$3M–$4M", "probability": 0.26, "rendered_percent": 26, "is_leader": false },
                  { "outcome_id": 91004, "label": "4m–5m", "display_label": "$4M–$5M", "probability": 0.31, "rendered_percent": 31, "is_leader": true },
                  { "outcome_id": 91005, "label": "5m–6m", "display_label": "$5M–$6M", "probability": 0.19, "rendered_percent": 19, "is_leader": false },
                  { "outcome_id": 91006, "label": "6m–7m", "display_label": "$6M–$7M", "probability": 0.10, "rendered_percent": 10, "is_leader": false },
                  { "outcome_id": 91007, "label": "7m+", "display_label": "$7M+", "probability": 0.0, "rendered_percent": 0, "is_leader": false }
                ]
              }
            },
            {
              "market_id": 81002,
              "outcome_id": 92002,
              "label": "Dust · $10M–$12M",
              "probability": 0.44,
              "rendered_percent": 44,
              "box_office_card": {
                "market_id": 81002,
                "film_title": "Dust",
                "short_pill_title": "Dust",
                "weekend_number": null,
                "weekend_label": null,
                "kicker": "Weekend box office",
                "region_subtitle": "US & Canada",
                "weekend_dates": null,
                "resolution_date": "2026-12-15",
                "most_likely_range_label": "10m-12m",
                "most_likely_display_label": "$10M–$12M",
                "most_likely_percent": 44,
                "ranges": [
                  { "outcome_id": 92001, "label": "<10m", "display_label": "Under $10M", "probability": 0.22, "rendered_percent": 22, "is_leader": false },
                  { "outcome_id": 92002, "label": "10m-12m", "display_label": "$10M–$12M", "probability": 0.44, "rendered_percent": 44, "is_leader": true },
                  { "outcome_id": 92003, "label": "12m+", "display_label": "$12M+", "probability": 0.34, "rendered_percent": 34, "is_leader": false }
                ]
              }
            },
            {
              "market_id": 81003,
              "outcome_id": 93001,
              "label": "Harbor · 25m+",
              "probability": 0.52,
              "rendered_percent": 52,
              "box_office_card": {
                "market_id": 81003,
                "film_title": "Harbor",
                "short_pill_title": "Harbor",
                "weekend_number": 3,
                "weekend_label": "3rd weekend",
                "kicker": "Weekend box office",
                "region_subtitle": "US & Canada",
                "weekend_dates": "Dec 12–14",
                "resolution_date": "2026-12-15",
                "most_likely_range_label": "25m+",
                "most_likely_display_label": "$25M+",
                "most_likely_percent": 52,
                "ranges": [
                  { "outcome_id": 93001, "label": "<20m", "display_label": "Under $20M", "probability": 0.16, "rendered_percent": 16, "is_leader": false },
                  { "outcome_id": 93002, "label": "20m-25m", "display_label": "$20M–$25M", "probability": 0.32, "rendered_percent": 32, "is_leader": false },
                  { "outcome_id": 93003, "label": "25m+", "display_label": "$25M+", "probability": 0.52, "rendered_percent": 52, "is_leader": true }
                ]
              }
            }
          ]
        }
        """

        let contract = try JSONDecoder().decode(FeedRoundupContract.self, from: Data(json.utf8))
        let model = try XCTUnwrap(
            DiscoverRoundupCardModel.build(
                title: "Weekend Box Office",
                contract: contract
            )
        )
        XCTAssertEqual(model.boxOfficeFilms14555.count, 3)

        let film0 = model.boxOfficeFilms14555[0]
        XCTAssertEqual(film0.mostLikelyRangeLabel, "$4M–$5M")
        XCTAssertEqual(film0.ranges.first?.label, "Under $2M")
        XCTAssertEqual(film0.ranges.last?.label, "$7M+")

        // Unknown weekend_number stays honest ("Weekend box office"), never fabricating "Opening weekend".
        let film1 = model.boxOfficeFilms14555[1]
        XCTAssertEqual(film1.truthKicker, "Weekend box office")
        XCTAssertFalse(film1.weekendDetailLine.contains("1st"))
        XCTAssertEqual(film1.mostLikelyRangeLabel, "$10M–$12M")

        let ref = try XCTUnwrap(
            FeedThemeCollectionRef(
                slug: "roundup-opening-weekend-slate",
                name: "Box Office",
                revision: 1,
                collectionCount: 3
            )
        )

        let defaultImg = try renderCanvas390Light(typeSize: .large, height: 540) {
            DiscoverRoundupCardView(model: model, collectionRef: ref, onOpenCollection: { _ in })
        }
        let defaultText = try recognizeText(in: defaultImg)
        XCTAssertTrue(defaultText.contains("Sleepers"), "Expected film title: \(defaultText)")
        XCTAssertTrue(defaultText.contains("$4M") && defaultText.contains("$5M"), "Expected dollar sign most_likely_display_label: \(defaultText)")
        XCTAssertTrue(defaultText.contains("Under $2M"), "Expected left end display_label with $: \(defaultText)")
        XCTAssertTrue(defaultText.contains("$7M+"), "Expected right end display_label with $: \(defaultText)")
        XCTAssertTrue(defaultText.contains("31% chance"), "Expected 31% chance pill: \(defaultText)")
        XCTAssertTrue(defaultText.contains("<1%"), "Expected <1% for zero tail columns: \(defaultText)")
        XCTAssertFalse(defaultText.contains(" 0%"), "Must never print 0% for open zero ranges: \(defaultText)")
        XCTAssertFalse(defaultText.contains("..."), "Served card must not truncate: \(defaultText)")

        let largestImg = try renderCanvas390Light(typeSize: .xxxLarge, height: 740) {
            DiscoverRoundupCardView(model: model, collectionRef: ref, onOpenCollection: { _ in })
        }
        let largestText = try recognizeText(in: largestImg)
        XCTAssertTrue(largestText.contains("$4M") && largestText.contains("$5M"), "Expected dollar sign summary at xxxLarge: \(largestText)")
        XCTAssertTrue(largestText.contains("Under $2M"), "Expected Under $2M at xxxLarge: \(largestText)")
        XCTAssertTrue(largestText.contains("$7M+"), "Expected $7M+ at xxxLarge: \(largestText)")
        XCTAssertFalse(largestText.contains("..."), "No ellipsis at xxxLarge: \(largestText)")

        let env = ProcessInfo.processInfo.environment
        if let outDir = env["RENDER_14555_SERVED_DIR"] ?? env["TEST_RUNNER_RENDER_14555_SERVED_DIR"],
           !outDir.isEmpty {
            let dir = URL(fileURLWithPath: outDir, isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try XCTUnwrap(defaultImg.pngData()).write(
                to: dir.appendingPathComponent("14555-served-light-default-390.png")
            )
            try XCTUnwrap(largestImg.pngData()).write(
                to: dir.appendingPathComponent("14555-served-light-largest-390.png")
            )
        }
    }

    func testRenders14555BuiltCardPicturesWhenRequested() throws {
        let env = ProcessInfo.processInfo.environment
        guard let outDir = env["RENDER_14555_BUILD_DIR"] ?? env["TEST_RUNNER_RENDER_14555_BUILD_DIR"],
              !outDir.isEmpty else {
            return
        }
        let dir = URL(fileURLWithPath: outDir, isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)

        let slate = FilmBoxOfficeCard14555.weekendSlateFixture

        let wayBDefault = try renderSlate390Light(films: slate, selectedIndex: 0, typeSize: .large, height: 500)
        try XCTUnwrap(wayBDefault.pngData()).write(
            to: dir.appendingPathComponent("14555-way-b-light-default-390.png")
        )

        let wayBFilm2 = try renderSlate390Light(films: slate, selectedIndex: 1, typeSize: .large, height: 500)
        try XCTUnwrap(wayBFilm2.pngData()).write(
            to: dir.appendingPathComponent("14555-way-b-film2-light-default-390.png")
        )

        let wayBLargest = try renderSlate390Light(films: slate, selectedIndex: 0, typeSize: .xxxLarge, height: 740)
        try XCTUnwrap(wayBLargest.pngData()).write(
            to: dir.appendingPathComponent("14555-way-b-light-largest-390.png")
        )
    }

    // MARK: - Hosting & OCR

    private func renderCard390Light(
        data: FilmBoxOfficeCardData14555,
        typeSize: DynamicTypeSize,
        height: CGFloat
    ) throws -> UIImage {
        try renderCanvas390Light(typeSize: typeSize, height: height) {
            FilmBoxOfficeCardView14555(data: data)
        }
    }

    private func renderSlate390Light(
        films: [FilmBoxOfficeCardData14555],
        selectedIndex: Int,
        typeSize: DynamicTypeSize,
        height: CGFloat
    ) throws -> UIImage {
        try renderCanvas390Light(typeSize: typeSize, height: height) {
            FilmBoxOfficeCardView14555(films: films, initialSelectedIndex: selectedIndex)
        }
    }

    private func measureSlateCardSize(
        films: [FilmBoxOfficeCardData14555],
        selectedIndex: Int,
        typeSize: DynamicTypeSize,
        height: CGFloat
    ) throws -> CGSize {
        let host = hostForMeasurement(
            FilmBoxOfficeCardView14555(films: films, initialSelectedIndex: selectedIndex)
                .frame(width: 358),
            at: typeSize
        )
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) }
            ?? UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: height))
        window.frame = CGRect(x: 0, y: 0, width: 390, height: height)
        host.view.frame = window.bounds
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        return host.sizeThatFits(in: CGSize(width: 358, height: CGFloat.greatestFiniteMagnitude))
    }

    private func renderCanvas390Light<Content: View>(
        typeSize: DynamicTypeSize,
        height: CGFloat,
        @ViewBuilder content: () -> Content
    ) throws -> UIImage {
        let canvas = ZStack(alignment: .top) {
            DS.surface.ignoresSafeArea()
            content()
                .padding(.horizontal, 16)
                .padding(.top, 16)
        }
        .environment(\.colorScheme, .light)

        let host = hostForMeasurement(canvas, at: typeSize)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) }
            ?? UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: height))
        window.frame = CGRect(x: 0, y: 0, width: 390, height: height)
        host.view.frame = window.bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: CGSize(width: 390, height: height), format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
    }

    private func recognizeText(in image: UIImage) throws -> String {
        try recognizeObservations(in: image)
            .map(\.text)
            .joined(separator: " | ")
    }

    private func recognizeObservations(in image: UIImage) throws -> [(text: String, midXFraction: CGFloat, midYFraction: CGFloat)] {
        let cg = try XCTUnwrap(image.cgImage)
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["en-US"]
        let handler = VNImageRequestHandler(cgImage: cg)
        try handler.perform([request])
        return (request.results ?? []).compactMap { obs in
            guard let text = obs.topCandidates(1).first?.string else { return nil }
            return (text: text, midXFraction: obs.boundingBox.midX, midYFraction: obs.boundingBox.midY)
        }
    }
}
#endif
