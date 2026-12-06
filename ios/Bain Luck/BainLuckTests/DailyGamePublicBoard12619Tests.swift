import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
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

            let img = Self.renderPhoneFittingView(
                content,
                width: v.width,
                style: v.style,
                dynamicType: v.dynamicType,
                contentSize: v.uiSize
            )
            let ocr = try Self.recognizeText(in: XCTUnwrap(img.cgImage))
            let flat = ocr.replacingOccurrences(of: " | ", with: " ")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Oddly Fun"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Everyone who played today"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("You finished 5th of 28."), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Page 1 of 2"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Previous"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Next"), "\(v.name): \(ocr)")
            XCTAssertFalse(flat.contains("Pre-"), "\(v.name) hyphenated Previous: \(ocr)")
            XCTAssertFalse(flat.contains("…") || flat.contains("..."), "\(v.name) truncated: \(ocr)")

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

        let prePlayImg = Self.renderPhoneFittingView(
            prePlayView,
            width: 390,
            style: .light,
            dynamicType: .large,
            contentSize: .large
        )
        let prePlayOCR = try Self.recognizeText(in: XCTUnwrap(prePlayImg.cgImage))
        let prePlayFlat = prePlayOCR.replacingOccurrences(of: " | ", with: " ")
        XCTAssertTrue(prePlayFlat.localizedCaseInsensitiveContains("Hide today's board"), "preplay: \(prePlayOCR)")
        XCTAssertTrue(prePlayFlat.localizedCaseInsensitiveContains("Everyone who played today"), "preplay: \(prePlayOCR)")
        XCTAssertFalse(prePlayFlat.contains("…") || prePlayFlat.contains("..."), "preplay truncated: \(prePlayOCR)")
        if let outDir {
            let url = URL(fileURLWithPath: outDir).appendingPathComponent("public-board-preplay-390-light.png")
            try XCTUnwrap(prePlayImg.pngData()).write(to: url)
        }
    }

    private static func renderPhoneFittingView<V: View>(
        _ view: V,
        width: CGFloat,
        style: UIUserInterfaceStyle,
        dynamicType: DynamicTypeSize,
        contentSize: UIContentSizeCategory
    ) -> UIImage {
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
        return UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }
    }

    private static func recognizeText(in cgImage: CGImage) throws -> String {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
        try handler.perform([request])
        let strings = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        return strings.joined(separator: " | ")
    }
    #endif
}
