import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
#endif

@MainActor
final class DailyGamePublicBoard12619Tests: XCTestCase {

    func testDecodesPublicBoardPayloadMatchingWebContractWithAndWithoutMe() throws {
        let json = """
        {
          "day": "2026-12-05",
          "edition_code": "ED-TEST-01",
          "steps": [
            { "name": "Warm-up" },
            { "name": "Medium" },
            { "name": "Hard" }
          ],
          "total_count": 24,
          "page": 1,
          "page_size": 20,
          "total_pages": 2,
          "entries": [
            {
              "entry_id": 101,
              "rank": 1,
              "nickname": "Sam",
              "points": 165,
              "step_points": [55, 55, 55],
              "step_labels": ["55", "55", "55"],
              "total_time_seconds": 84
            },
            {
              "entry_id": 102,
              "rank": 2,
              "nickname": "Quinn",
              "points": 140,
              "step_points": [45, 50, 45],
              "step_labels": ["45", "50", "45"],
              "total_time_seconds": 96
            }
          ],
          "me": {
            "entry_id": 102,
            "rank": 2,
            "nickname": "Quinn",
            "points": 140,
            "step_points": [45, 50, 45],
            "step_labels": ["45", "50", "45"],
            "total_time_seconds": 96
          }
        }
        """.data(using: .utf8)!

        let decoded = try JSONDecoder().decode(DailyGamePublicBoardResponse12619.self, from: json)
        XCTAssertEqual(decoded.day, "2026-12-05")
        XCTAssertEqual(decoded.editionCode, "ED-TEST-01")
        XCTAssertEqual(decoded.steps.map(\.name), ["Warm-up", "Medium", "Hard"])
        XCTAssertEqual(decoded.totalCount, 24)
        XCTAssertEqual(decoded.page, 1)
        XCTAssertEqual(decoded.pageSize, 20)
        XCTAssertEqual(decoded.totalPages, 2)
        XCTAssertEqual(decoded.entries.count, 2)
        XCTAssertEqual(decoded.me?.entryId, 102)
        XCTAssertEqual(decoded.me?.rank, 2)
    }

    func testOrdinalFormattingCoversTeensAndTens() {
        XCTAssertEqual(DailyGamePublicBoardLogic12619.ordinal(1), "1st")
        XCTAssertEqual(DailyGamePublicBoardLogic12619.ordinal(2), "2nd")
        XCTAssertEqual(DailyGamePublicBoardLogic12619.ordinal(3), "3rd")
        XCTAssertEqual(DailyGamePublicBoardLogic12619.ordinal(4), "4th")
        XCTAssertEqual(DailyGamePublicBoardLogic12619.ordinal(11), "11th")
        XCTAssertEqual(DailyGamePublicBoardLogic12619.ordinal(12), "12th")
        XCTAssertEqual(DailyGamePublicBoardLogic12619.ordinal(13), "13th")
        XCTAssertEqual(DailyGamePublicBoardLogic12619.ordinal(21), "21st")
        XCTAssertEqual(DailyGamePublicBoardLogic12619.ordinal(22), "22nd")
        XCTAssertEqual(DailyGamePublicBoardLogic12619.ordinal(23), "23rd")
        XCTAssertEqual(DailyGamePublicBoardLogic12619.ordinal(101), "101st")
    }

    func testViewModelPreservesLoadedBoardWhenPageReloadFailsAndPassesEntryId() async {
        struct Boom: Error {}
        var calls: [(day: String?, page: Int, pageSize: Int, entryId: Int?)] = []
        var shouldFail = false

        let page1 = DailyGamePublicBoardResponse12619(
            day: "2026-12-05",
            editionCode: "ED-TEST",
            totalCount: 25,
            page: 1,
            pageSize: 20,
            totalPages: 2,
            entries: [
                DailyGamePublicBoardEntry12619(entryId: 1, rank: 1, nickname: "Sam", points: 170),
                DailyGamePublicBoardEntry12619(entryId: 2, rank: 2, nickname: "Quinn", points: 155),
            ],
            me: DailyGamePublicBoardEntry12619(entryId: 2, rank: 2, nickname: "Quinn", points: 155)
        )
        let page2 = DailyGamePublicBoardResponse12619(
            day: "2026-12-05",
            editionCode: "ED-TEST",
            totalCount: 25,
            page: 2,
            pageSize: 20,
            totalPages: 2,
            entries: [
                DailyGamePublicBoardEntry12619(entryId: 21, rank: 21, nickname: "Taylor", points: 80)
            ],
            me: page1.me
        )

        let vm = DailyGamePublicBoardViewModel12619(
            loader: { day, page, size, entryId in
                calls.append((day, page, size, entryId))
                if shouldFail { throw Boom() }
                return page == 2 ? page2 : page1
            }
        )

        await vm.load(day: "2026-12-05", page: 1, entryId: 2)
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(calls[0].pageSize, 20)
        XCTAssertEqual(calls[0].entryId, 2)
        guard case .loaded(let loaded1) = vm.state else {
            return XCTFail("Expected loaded state")
        }
        XCTAssertEqual(loaded1.entries.count, 2)
        XCTAssertNil(vm.refreshError)

        shouldFail = true
        await vm.load(day: "2026-12-05", page: 2, entryId: 2)
        XCTAssertEqual(vm.refreshError, DailyGameCopy12619.publicBoardRefreshError)
        guard case .loaded(let preserved) = vm.state else {
            return XCTFail("Loaded board must remain visible on refresh failure")
        }
        XCTAssertEqual(preserved.page, 1)

        shouldFail = false
        await vm.load(day: "2026-12-05", page: 2, entryId: 2)
        XCTAssertNil(vm.refreshError)
        XCTAssertEqual(vm.currentPage, 2)
        guard case .loaded(let loaded2) = vm.state else {
            return XCTFail("Expected page 2 loaded")
        }
        XCTAssertEqual(loaded2.entries.first?.nickname, "Taylor")
    }

    func testPureLuckBoundaryInsertionShowsAtTopOfNextPageOnlyWhenPreviousDidNotDrawIt() {
        let p1Strict = [
            DailyGamePublicBoardEntry12619(entryId: 1, rank: 1, nickname: "Sam", points: 100),
            DailyGamePublicBoardEntry12619(entryId: 2, rank: 2, nickname: "Quinn", points: 70),
        ]
        let p2Strict = [
            DailyGamePublicBoardEntry12619(entryId: 3, rank: 3, nickname: "Jordan", points: 60),
            DailyGamePublicBoardEntry12619(entryId: 4, rank: 4, nickname: "Avery", points: 40),
        ]
        let p3Strict = [
            DailyGamePublicBoardEntry12619(entryId: 5, rank: 5, nickname: "Taylor", points: 35),
        ]
        let pureLuckStrict = DailyGamePublicBoardPureLuck12619(rank: 3, points: 65)
        let strictCounts = [100: 1, 70: 1, 60: 1, 40: 1, 35: 1]

        // 1. Strict gap between page 1 (last 70) and page 2 (first 60): shows at top of page 2, never page 1 or 3.
        for useCounts in [true, false] {
            let counts: [Int: Int]? = useCounts ? strictCounts : nil
            let r1 = DailyGamePublicBoardLogic12619.mergedDisplayRows(
                entries: p1Strict,
                pureLuck: pureLuckStrict,
                page: 1,
                totalPages: 3,
                pageSize: 2,
                previousPageLastPoints: nil,
                playerScoreCounts: counts
            )
            XCTAssertFalse(r1.contains { if case .pureLuck = $0 { return true }; return false })

            let r2 = DailyGamePublicBoardLogic12619.mergedDisplayRows(
                entries: p2Strict,
                pureLuck: pureLuckStrict,
                page: 2,
                totalPages: 3,
                pageSize: 2,
                previousPageLastPoints: useCounts ? nil : 70,
                playerScoreCounts: counts
            )
            XCTAssertEqual(r2.first?.id, "pure-luck")
            XCTAssertEqual(r2.filter { if case .pureLuck = $0 { return true }; return false }.count, 1)

            let r3 = DailyGamePublicBoardLogic12619.mergedDisplayRows(
                entries: p3Strict,
                pureLuck: pureLuckStrict,
                page: 3,
                totalPages: 3,
                pageSize: 2,
                previousPageLastPoints: useCounts ? nil : 40,
                playerScoreCounts: counts
            )
            XCTAssertFalse(r3.contains { if case .pureLuck = $0 { return true }; return false })
        }

        // Rank-only fallback when neither counts nor previousPageLastPoints is supplied.
        let r2RankOnly = DailyGamePublicBoardLogic12619.mergedDisplayRows(
            entries: p2Strict,
            pureLuck: pureLuckStrict,
            page: 2,
            totalPages: 3,
            pageSize: 2
        )
        XCTAssertEqual(r2RankOnly.first?.id, "pure-luck")
        let r3RankOnly = DailyGamePublicBoardLogic12619.mergedDisplayRows(
            entries: p3Strict,
            pureLuck: pureLuckStrict,
            page: 3,
            totalPages: 3,
            pageSize: 2
        )
        XCTAssertFalse(r3RankOnly.contains { if case .pureLuck = $0 { return true }; return false })

        // 2. Tie at bottom of page 1 (last 65), lower first on page 2 (60): page 1 omits, page 2 puts Pure Luck at top.
        let p1TieEnd = [
            DailyGamePublicBoardEntry12619(entryId: 11, rank: 1, nickname: "Sam", points: 100),
            DailyGamePublicBoardEntry12619(entryId: 12, rank: 2, nickname: "Quinn", points: 65),
        ]
        let pureLuckTied = DailyGamePublicBoardPureLuck12619(rank: 2, points: 65)
        let tieEndCounts = [100: 1, 65: 1, 60: 1, 40: 1]
        XCTAssertFalse(DailyGamePublicBoardLogic12619.mergedDisplayRows(
            entries: p1TieEnd, pureLuck: pureLuckTied, page: 1, totalPages: 2, pageSize: 2, playerScoreCounts: tieEndCounts
        ).contains { if case .pureLuck = $0 { return true }; return false })
        XCTAssertEqual(DailyGamePublicBoardLogic12619.mergedDisplayRows(
            entries: p2Strict, pureLuck: pureLuckTied, page: 2, totalPages: 2, pageSize: 2, playerScoreCounts: tieEndCounts
        ).first?.id, "pure-luck")
        XCTAssertEqual(DailyGamePublicBoardLogic12619.mergedDisplayRows(
            entries: p2Strict, pureLuck: pureLuckTied, page: 2, totalPages: 2, pageSize: 2, previousPageLastPoints: 65
        ).first?.id, "pure-luck")

        // 3. Tie spanning page 1 (last 65) and page 2 (first 65): stays below tied human on page 2.
        let p2TieStart = [
            DailyGamePublicBoardEntry12619(entryId: 13, rank: 2, nickname: "Jordan", points: 65),
            DailyGamePublicBoardEntry12619(entryId: 14, rank: 4, nickname: "Avery", points: 40),
        ]
        let spanningCounts = [100: 1, 65: 2, 40: 1]
        let r2Span = DailyGamePublicBoardLogic12619.mergedDisplayRows(
            entries: p2TieStart, pureLuck: pureLuckTied, page: 2, totalPages: 2, pageSize: 2, previousPageLastPoints: 65, playerScoreCounts: spanningCounts
        )
        XCTAssertEqual(r2Span.map(\.id), ["human-13", "pure-luck", "human-14"])

        // 4. Already drawn on page 1 -> must not repeat on page 2 even with previousPageLastPoints or counts.
        let p1Drawn = [
            DailyGamePublicBoardEntry12619(entryId: 21, rank: 1, nickname: "Sam", points: 100),
            DailyGamePublicBoardEntry12619(entryId: 22, rank: 2, nickname: "Quinn", points: 55),
        ]
        let drawnCounts = [100: 1, 55: 1, 50: 1, 40: 1]
        let plAlready = DailyGamePublicBoardPureLuck12619(rank: 2, points: 70)
        XCTAssertEqual(DailyGamePublicBoardLogic12619.mergedDisplayRows(
            entries: p1Drawn, pureLuck: plAlready, page: 1, totalPages: 2, pageSize: 2, playerScoreCounts: drawnCounts
        ).map(\.id), ["human-21", "pure-luck", "human-22"])
        XCTAssertFalse(DailyGamePublicBoardLogic12619.mergedDisplayRows(
            entries: p2Strict, pureLuck: plAlready, page: 2, totalPages: 2, pageSize: 2, previousPageLastPoints: 55, playerScoreCounts: drawnCounts
        ).contains { if case .pureLuck = $0 { return true }; return false })

        // 5. Lower than all humans across 2 pages -> appended only on last page.
        let plLast = DailyGamePublicBoardPureLuck12619(rank: 5, points: 10)
        XCTAssertFalse(DailyGamePublicBoardLogic12619.mergedDisplayRows(
            entries: p1Strict, pureLuck: plLast, page: 1, totalPages: 2, pageSize: 2, playerScoreCounts: tieEndCounts
        ).contains { if case .pureLuck = $0 { return true }; return false })
        XCTAssertEqual(DailyGamePublicBoardLogic12619.mergedDisplayRows(
            entries: p2Strict, pureLuck: plLast, page: 2, totalPages: 2, pageSize: 2, previousPageLastPoints: 70, playerScoreCounts: tieEndCounts
        ).last?.id, "pure-luck")

        // 6. Higher than all humans -> top of page 1, omitted on page 2.
        let plFirst = DailyGamePublicBoardPureLuck12619(rank: 1, points: 120)
        XCTAssertEqual(DailyGamePublicBoardLogic12619.mergedDisplayRows(
            entries: p1Strict, pureLuck: plFirst, page: 1, totalPages: 2, pageSize: 2, playerScoreCounts: tieEndCounts
        ).first?.id, "pure-luck")
        XCTAssertFalse(DailyGamePublicBoardLogic12619.mergedDisplayRows(
            entries: p2Strict, pureLuck: plFirst, page: 2, totalPages: 2, pageSize: 2, previousPageLastPoints: 70, playerScoreCounts: tieEndCounts
        ).contains { if case .pureLuck = $0 { return true }; return false })
    }

    func testPublicBoardViewModelTracksPreviousPageLastPointsAndResetsOnNewDay() async {
        let day1Page1 = DailyGamePublicBoardResponse12619(
            day: "2026-12-07",
            editionCode: "ED-1",
            totalCount: 4,
            page: 1,
            pageSize: 2,
            totalPages: 2,
            entries: [
                DailyGamePublicBoardEntry12619(entryId: 1, rank: 1, nickname: "Sam", points: 100),
                DailyGamePublicBoardEntry12619(entryId: 2, rank: 2, nickname: "Quinn", points: 70),
            ],
            pureLuck: DailyGamePublicBoardPureLuck12619(rank: 3, points: 65)
        )
        let day1Page2 = DailyGamePublicBoardResponse12619(
            day: "2026-12-07",
            editionCode: "ED-1",
            totalCount: 4,
            page: 2,
            pageSize: 2,
            totalPages: 2,
            entries: [
                DailyGamePublicBoardEntry12619(entryId: 3, rank: 3, nickname: "Jordan", points: 60),
                DailyGamePublicBoardEntry12619(entryId: 4, rank: 4, nickname: "Avery", points: 40),
            ],
            pureLuck: DailyGamePublicBoardPureLuck12619(rank: 3, points: 65)
        )
        let day2Page2 = DailyGamePublicBoardResponse12619(
            day: "2026-12-08",
            editionCode: "ED-2",
            totalCount: 4,
            page: 2,
            pageSize: 2,
            totalPages: 2,
            entries: [
                DailyGamePublicBoardEntry12619(entryId: 5, rank: 3, nickname: "Taylor", points: 50),
            ]
        )

        let vm = DailyGamePublicBoardViewModel12619(
            loader: { day, page, _, _ in
                if day == "2026-12-08" { return day2Page2 }
                return page == 2 ? day1Page2 : day1Page1
            }
        )

        await vm.load(day: "2026-12-07", page: 1)
        await vm.load(day: "2026-12-07", page: 2)
        XCTAssertEqual(vm.previousPageLastPoints(for: 2), 70)
        XCTAssertNil(vm.previousPageLastPoints(for: 1))

        await vm.load(day: "2026-12-08", page: 2)
        XCTAssertNil(vm.previousPageLastPoints(for: 2))
    }

    func testDecodesPublicBoardScoreCurvePayload() throws {
        let json = """
        {
          "day": "2026-12-07",
          "edition_code": "ED-CURVE",
          "steps": [{"name": "Easy"}, {"name": "Medium"}, {"name": "Hard"}],
          "total_count": 2,
          "page": 1,
          "page_size": 20,
          "total_pages": 1,
          "entries": [
            {"entry_id": 1, "rank": 1, "nickname": "Sam", "points": 90, "step_points": [30, 30, 30], "step_labels": ["30", "30", "30"], "total_time_seconds": 45},
            {"entry_id": 2, "rank": 2, "nickname": "Quinn", "points": 70, "step_points": [25, 25, 20], "step_labels": ["25", "25", "20"], "total_time_seconds": 52}
          ],
          "score_curve": {
            "source": "random_games",
            "sample_count": 10000,
            "player_count": 2,
            "player_threshold": 30,
            "random_games_count": 10000,
            "random_counts": {"50": 4000, "80": 6000},
            "player_counts": {"90": 1, "70": 1}
          }
        }
        """.data(using: .utf8)!

        let decoded = try JSONDecoder().decode(DailyGamePublicBoardResponse12619.self, from: json)
        XCTAssertEqual(decoded.scoreCurve?.source, "random_games")
        XCTAssertEqual(decoded.scoreCurve?.playerCount, 2)
        XCTAssertEqual(decoded.scoreCurve?.playerThreshold, 30)
        XCTAssertEqual(decoded.scoreCurve?.randomGamesCount, 10000)
        XCTAssertEqual(decoded.scoreCurve?.parsedRandomCounts, [50: 4000, 80: 6000])
        XCTAssertEqual(decoded.scoreCurve?.parsedPlayerCounts, [90: 1, 70: 1])
    }

    #if os(iOS)
    func testOddlyFunCopyReplacesOldNameEverywhereExpected() {
        XCTAssertEqual(DailyGameCopy12619.navigationTitle, "Oddly Fun")
        XCTAssertEqual(DailyGameCopy12619.inlineHeaderTitle, "Oddly Fun")
        XCTAssertEqual(
            DailyGameMorningReminder14725.notificationContent(streak: 2).title,
            "Oddly Fun is ready"
        )
    }

    func testRendersPublicBoardAndPrePlayScreenAt390AndAX5WithMadeUpNames() async throws {
        let sampleNames = [
            "Sam", "Quinn", "Jordan", "Avery", "Taylor",
            "Riley", "Casey", "Morgan", "Parker", "Rowan",
            "Devon", "Blake", "Hayden", "Skyler", "Cameron",
            "Drew", "Emerson", "Finley", "Reese", "Kendall",
        ]
        let entries = sampleNames.enumerated().map { idx, name in
            DailyGamePublicBoardEntry12619(
                entryId: 100 + idx,
                rank: idx + 1,
                nickname: name,
                points: 185 - (idx * 5)
            )
        }
        let meEntry = entries[4] // Taylor at 5th
        let board = DailyGamePublicBoardResponse12619(
            day: "2026-12-05",
            editionCode: "ED-TEST",
            totalCount: 28,
            page: 1,
            pageSize: 20,
            totalPages: 2,
            entries: entries,
            me: meEntry
        )
        let vm = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in board })
        await vm.load(day: "2026-12-05", page: 1, entryId: meEntry.entryId)

        let outDir = ProcessInfo.processInfo.environment["EXPORT_PUBLIC_BOARD_DIR"]
        if let outDir {
            try FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)
        }

        let variants: [(name: String, style: UIUserInterfaceStyle, scheme: ColorScheme, dynamicType: DynamicTypeSize, uiSize: UIContentSizeCategory, width: CGFloat)] = [
            ("public-board-finished-390-light", .light, .light, .large, .large, 390),
            ("public-board-finished-390-dark", .dark, .dark, .large, .large, 390),
            ("public-board-finished-390-ax5-light", .light, .light, .accessibility5, .accessibilityExtraExtraExtraLarge, 390),
        ]

        let boardForVariant: (DynamicTypeSize) -> DailyGamePublicBoardResponse12619 = { dt in
            DailyGamePublicBoardResponse12619(
                day: "2026-12-05",
                editionCode: "ED-TEST",
                totalCount: 28,
                page: 1,
                pageSize: 20,
                totalPages: 2,
                entries: dt.isAccessibilitySize ? Array(entries.prefix(6)) : entries,
                me: meEntry
            )
        }

        for v in variants {
            let variantVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in boardForVariant(v.dynamicType) })
            await variantVM.load(day: "2026-12-05", page: 1, entryId: meEntry.entryId)
            let content = VStack(alignment: .leading, spacing: 14) {
                Text(DailyGameCopy12619.inlineHeaderTitle)
                    .font(.title3.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                DailyGamePublicBoardCard12619(
                    vm: variantVM,
                    currentPlayerEntryId: meEntry.entryId,
                    onPageChange: { _ in },
                    onRetry: {}
                )
            }
            .padding(16)
            .background(DS.surface)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, v.scheme)
            .environment(\.dynamicTypeSize, v.dynamicType)

            let rendered = Self.renderPhoneFittingView(
                content,
                width: v.width,
                style: v.style,
                dynamicType: v.dynamicType,
                contentSize: v.uiSize
            )
            let img = rendered.image
            let ocr = rendered.strings.joined(separator: " | ")
            let flat = ocr.replacingOccurrences(of: " | ", with: " ")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Oddly Fun"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Everyone today"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("You finished 5th of 28."), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Page 1 of 2"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Previous"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Next"), "\(v.name): \(ocr)")
            XCTAssertFalse(flat.contains("Pre-"), "\(v.name) hyphenated Previous: \(ocr)")
            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
            XCTAssertTrue(ellipses.isEmpty, "\(v.name) truncated: \(ellipses)")

            if let outDir {
                let url = URL(fileURLWithPath: outDir).appendingPathComponent("\(v.name).png")
                try XCTUnwrap(img.pngData()).write(to: url)
            }
        }

        let prePlayBoard = DailyGamePublicBoardResponse12619(
            day: "2026-12-05",
            editionCode: "ED-TEST",
            totalCount: 28,
            page: 1,
            pageSize: 20,
            totalPages: 2,
            entries: entries,
            me: nil
        )
        let prePlayVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in prePlayBoard })
        await prePlayVM.load(day: "2026-12-05", page: 1, entryId: nil)

        let prePlayView = VStack(alignment: .leading, spacing: 14) {
            Text(DailyGameCopy12619.inlineHeaderTitle)
                .font(.title3.weight(.bold))
                .foregroundStyle(DS.textPrimary)
            Button {} label: {
                Text(DailyGameCopy12619.publicBoardHideButton)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(DS.textPrimary)
                    .frame(maxWidth: .infinity, minHeight: 40)
                    .padding(.horizontal, 14)
                    .background(DS.cardBg)
                    .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .stroke(DS.border, lineWidth: 1)
                    )
            }
            .buttonStyle(.plain)
            DailyGamePublicBoardCard12619(
                vm: prePlayVM,
                currentPlayerEntryId: nil,
                onPageChange: { _ in },
                onRetry: {}
            )
        }
        .padding(16)
        .background(DS.surface)
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)
        .environment(\.dynamicTypeSize, .large)

        let prePlayRendered = Self.renderPhoneFittingView(
            prePlayView,
            width: 390,
            style: .light,
            dynamicType: .large,
            contentSize: .large
        )
        let prePlayImg = prePlayRendered.image
        let prePlayOCR = prePlayRendered.strings.joined(separator: " | ")
        let prePlayFlat = prePlayOCR.replacingOccurrences(of: " | ", with: " ")
        XCTAssertTrue(prePlayFlat.localizedCaseInsensitiveContains("Hide today's board"), "preplay: \(prePlayOCR)")
        XCTAssertTrue(prePlayFlat.localizedCaseInsensitiveContains("Everyone today"), "preplay: \(prePlayOCR)")
        let prePlayEllipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: prePlayImg)
        XCTAssertTrue(prePlayEllipses.isEmpty, "preplay truncated: \(prePlayEllipses)")
        if let outDir {
            let url = URL(fileURLWithPath: outDir).appendingPathComponent("public-board-preplay-390-light.png")
            try XCTUnwrap(prePlayImg.pngData()).write(to: url)
        }
    }

    func testAssignedNameOnPublicBoardStillShowsYouBadgeOnEntryIdRow() async throws {
        let board = DailyGamePublicBoardResponse12619(
            day: "2026-12-07",
            editionCode: "ED-TEST",
            totalCount: 2,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [
                DailyGamePublicBoardEntry12619(entryId: 42, rank: 2, nickname: "Quiet Heron", points: 110, totalTimeSeconds: 50),
                DailyGamePublicBoardEntry12619(entryId: 43, rank: 1, nickname: "Jordan", points: 130, totalTimeSeconds: 40),
            ],
            me: nil
        )
        let vm = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in board })
        await vm.load(day: "2026-12-07", page: 1, entryId: 42)
        let rendered = Self.renderPhoneFittingView(
            DailyGamePublicBoardCard12619(
                vm: vm,
                currentPlayerEntryId: 42,
                onPageChange: { _ in },
                onRetry: {}
            )
            .padding(16)
            .background(DS.surface),
            width: 390,
            style: .light,
            dynamicType: .large,
            contentSize: .large
        )
        let flat = rendered.strings.joined(separator: " ")
        XCTAssertFalse(flat.contains("Quiet Heron"), "Reader's own row must read 'You', not assigned nickname: \(flat)")
        XCTAssertTrue(flat.contains("You"), "Reader's row must say 'You' on entryId 42: \(flat)")
    }

    func testPureLuckRowHasRandomPillAndNoRankNumberOnPublicBoard() async throws {
        let board = DailyGamePublicBoardResponse12619(
            day: "2026-12-08",
            editionCode: "ED-TEST",
            totalCount: 2,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [
                DailyGamePublicBoardEntry12619(entryId: 101, rank: 1, nickname: "Maya", points: 165, stepPoints: [50, 50, 65], stepLabels: ["5 of 5", "5 of 5", "65 pts"], totalTimeSeconds: 40),
                DailyGamePublicBoardEntry12619(entryId: 102, rank: 2, nickname: "Devon", points: 95, stepPoints: [30, 30, 35], stepLabels: ["3 of 5", "3 of 5", "35 pts"], totalTimeSeconds: 44),
            ],
            me: DailyGamePublicBoardEntry12619(entryId: 102, rank: 2, nickname: "Devon", points: 95, stepPoints: [30, 30, 35], stepLabels: ["3 of 5", "3 of 5", "35 pts"], totalTimeSeconds: 44),
            pureLuck: DailyGamePublicBoardPureLuck12619(
                nickname: "Pure Luck",
                isPureLuck: true,
                rank: 3,
                points: 124,
                stepPoints: [40, 50, 34],
                stepLabels: ["4 of 5", "2 of 5", "34 pts"],
                totalTimeSeconds: 0
            )
        )
        let vm = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in board })
        await vm.load(day: "2026-12-08", page: 1, entryId: 102)
        let rendered = Self.renderPhoneFittingView(
            DailyGamePublicBoardCard12619(
                vm: vm,
                currentPlayerEntryId: 102,
                onPageChange: { _ in },
                onRetry: {}
            )
            .padding(16)
            .background(DS.surface),
            width: 390,
            style: .light,
            dynamicType: .large,
            contentSize: .large
        )
        let flat = rendered.strings.joined(separator: " ")
        XCTAssertTrue(flat.contains("Pure Luck"), "Missing Pure Luck row: \(flat)")
        XCTAssertTrue(flat.contains("Random"), "Missing Random pill on Pure Luck row: \(flat)")
        XCTAssertFalse(flat.contains("#3"), "Pure Luck must never display a rank number (#3) on Everyone today: \(flat)")
        XCTAssertTrue(flat.contains("Maya") && flat.contains("#1") && flat.contains("You") && flat.contains("#2"), "Human rows keep rank subtitles: \(flat)")
        XCTAssertTrue(try DailyGameAXTreeCall227.drawnEllipsisLines(in: rendered.image).isEmpty)
        if let outDir = ProcessInfo.processInfo.environment["EXPORT_PUBLIC_BOARD_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_PUBLIC_BOARD_DIR"] {
            try FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)
            let url = URL(fileURLWithPath: outDir).appendingPathComponent("public-board-pure-luck-no-rank-390.png")
            try XCTUnwrap(rendered.image.pngData()).write(to: url)
        }
    }

    func testPureLuckPublicBoardPoseMatchesPlayerWinLossTieAtLargeAndAX5() async throws {
        func makeBoard(mePoints: Int?, pureLuckPoints: Int = 124) -> DailyGamePublicBoardResponse12619 {
            let meEntry = mePoints.map {
                DailyGamePublicBoardEntry12619(
                    entryId: 102,
                    rank: 2,
                    nickname: "Devon",
                    points: $0,
                    stepPoints: [30, 30, max(0, $0 - 60)],
                    stepLabels: ["3 of 5", "3 of 5", "\(max(0, $0 - 60)) pts"],
                    totalTimeSeconds: 44
                )
            }
            return DailyGamePublicBoardResponse12619(
                day: "2026-12-08",
                editionCode: "ED-TEST",
                totalCount: 2,
                page: 1,
                pageSize: 20,
                totalPages: 1,
                entries: [
                    DailyGamePublicBoardEntry12619(entryId: 101, rank: 1, nickname: "Maya", points: 165, stepPoints: [50, 50, 65], stepLabels: ["5 of 5", "5 of 5", "65 pts"], totalTimeSeconds: 40),
                    meEntry ?? DailyGamePublicBoardEntry12619(entryId: 103, rank: 2, nickname: "Riley", points: 90, stepPoints: [30, 30, 30], stepLabels: ["3 of 5", "3 of 5", "30 pts"], totalTimeSeconds: 50),
                ],
                me: meEntry,
                pureLuck: DailyGamePublicBoardPureLuck12619(
                    nickname: "Pure Luck",
                    isPureLuck: true,
                    rank: 3,
                    points: pureLuckPoints,
                    stepPoints: [40, 50, 34],
                    stepLabels: ["4 of 5", "2 of 5", "34 pts"],
                    totalTimeSeconds: 0
                )
            )
        }

        let cases: [(name: String, mePoints: Int?, fallbackScore: Int?, size: DynamicTypeSize, cat: UIContentSizeCategory, expectedLabel: String, forbidden: [String])] = [
            ("win-large-22pt", 140, nil, .large, .large, PureLuckPose716A.grumpy.accessibilityLabel, [PureLuckPose716A.ooh.accessibilityLabel]),
            ("win-ax5-24pt", 140, nil, .accessibility5, .accessibilityExtraExtraExtraLarge, PureLuckPose716A.grumpy.accessibilityLabel, [PureLuckPose716A.ooh.accessibilityLabel]),
            ("win-fallback-score", nil, 140, .large, .large, PureLuckPose716A.grumpy.accessibilityLabel, [PureLuckPose716A.ooh.accessibilityLabel]),
            ("loss-large-22pt", 95, nil, .large, .large, PureLuckPose716A.ooh.accessibilityLabel, [PureLuckPose716A.grumpy.accessibilityLabel]),
            ("tie-large-22pt", 124, nil, .large, .large, PureLuckPose716A.idle.accessibilityLabel, [PureLuckPose716A.grumpy.accessibilityLabel, PureLuckPose716A.ooh.accessibilityLabel]),
            ("preplay-no-score", nil, nil, .large, .large, PureLuckPose716A.idle.accessibilityLabel, [PureLuckPose716A.grumpy.accessibilityLabel, PureLuckPose716A.ooh.accessibilityLabel]),
        ]

        for c in cases {
            let board = makeBoard(mePoints: c.mePoints)
            let vm = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in board })
            await vm.load(day: "2026-12-08", page: 1, entryId: c.mePoints != nil ? 102 : nil)
            let rendered = Self.renderPhoneFittingView(
                DailyGamePublicBoardCard12619(
                    vm: vm,
                    currentPlayerEntryId: c.mePoints != nil ? 102 : nil,
                    onPageChange: { _ in },
                    onRetry: {},
                    playerScore: c.fallbackScore
                )
                .padding(16)
                .background(DS.surface),
                width: 390,
                style: .light,
                dynamicType: c.size,
                contentSize: c.cat
            )
            let joined = rendered.strings.joined(separator: " | ")
            XCTAssertTrue(rendered.strings.contains(c.expectedLabel), "Case \(c.name) missing '\(c.expectedLabel)' in: \(joined)")
            for bad in c.forbidden {
                XCTAssertFalse(rendered.strings.contains(bad), "Case \(c.name) unexpectedly showed '\(bad)' in: \(joined)")
            }
        }
    }

    private static func renderPhoneFittingView<V: View>(
        _ view: V,
        width: CGFloat,
        style: UIUserInterfaceStyle,
        dynamicType: DynamicTypeSize,
        contentSize: UIContentSizeCategory
    ) -> (image: UIImage, strings: [String]) {
        let host = hostForMeasurement(view, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = style
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = contentSize

        let targetSize = host.sizeThatFits(in: CGSize(width: width, height: .greatestFiniteMagnitude))
        let bounds = CGRect(x: 0, y: 0, width: width, height: max(400, ceil(targetSize.height)))
        host.view.frame = bounds

        let window: UIWindow
        if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first {
            window = UIWindow(windowScene: scene)
        } else {
            window = UIWindow(frame: bounds)
        }
        window.frame = bounds
        window.overrideUserInterfaceStyle = style
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let deadline = Date().addingTimeInterval(0.25)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.015))
        } while Date() < deadline

        let fmt = UIGraphicsImageRendererFormat()
        // Keep tall 20-row AX5 captures under Simulator Metal's 8192px texture height cap.
        fmt.scale = dynamicType.isAccessibilitySize ? 1.5 : 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }
        let strings = DailyGameAXTreeCall227.strings(in: host)
        return (image, strings)
    }
    #endif
}
