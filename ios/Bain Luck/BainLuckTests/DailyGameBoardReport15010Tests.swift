import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
#endif

@MainActor
final class DailyGameBoardReport15010Tests: XCTestCase {

    private func makeDefaults() -> (UserDefaults, String) {
        let suiteName = "DailyGameReport15010.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return (defaults, suiteName)
    }

    func testReportableRowDecidedByRowKindNeverByNameAndKeeps666A() {
        XCTAssertTrue(DailyGameBoardReportPayload15010.isReportableRow(isCurrentPlayer: false, entryId: 202))
        // #14822 Row 09: another human player carrying the house name still gets Report.
        XCTAssertTrue(DailyGameBoardReportPayload15010.isReportableRow(isCurrentPlayer: false, isHouseRow: false, entryId: 99))
        // Ruling 666: A stays: never Report on the viewer's own row.
        XCTAssertFalse(DailyGameBoardReportPayload15010.isReportableRow(isCurrentPlayer: true, isHouseRow: false, entryId: 101))
        // The house's own row never gets Report.
        XCTAssertFalse(DailyGameBoardReportPayload15010.isReportableRow(isCurrentPlayer: false, isHouseRow: true, entryId: 99))
        XCTAssertFalse(DailyGameBoardReportPayload15010.isReportableRow(isCurrentPlayer: false, entryId: 0))
    }

    func testSubmissionPayloadsForPublicAndGroupBoardsSendDayAndOptionalGroupCode() throws {
        let pub = DailyGameBoardReportPayload15010.makeRequest(
            day: "2026-12-07",
            board: .publicBoard,
            groupCode: "grp15010ab"
        )
        XCTAssertEqual(pub.day, "2026-12-07")
        XCTAssertNil(pub.groupCode, "Public board report must never send group_code")

        let grp = DailyGameBoardReportPayload15010.makeRequest(
            day: "2026-12-07",
            board: .group,
            groupCode: "grp15010ab"
        )
        XCTAssertEqual(grp.day, "2026-12-07")
        XCTAssertEqual(grp.groupCode, "grp15010ab")

        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        let pubRaw = String(decoding: try encoder.encode(pub), as: UTF8.self)
        XCTAssertTrue(pubRaw.contains("\"day\":\"2026-12-07\""), pubRaw)
        XCTAssertFalse(pubRaw.contains("group_code"), pubRaw)

        let grpRaw = String(decoding: try encoder.encode(grp), as: UTF8.self)
        XCTAssertTrue(grpRaw.contains("\"group_code\":\"grp15010ab\""), grpRaw)
        XCTAssertFalse(grpRaw.contains("answers"))
        XCTAssertFalse(grpRaw.contains("guesses"))
        XCTAssertFalse(grpRaw.contains("step_times"))
    }

    func testTwoTapConfirmationPersistsPerDayAndRefusals429Or404HideNothingAndAllowRetry() async {
        enum MockFailure: Error {
            case network
        }
        final class MockSubmitter: @unchecked Sendable {
            var sentRequests: [(Int, DailyGameGuessEntryReportRequest15642)] = []
            var nextError: Error? = APIError.httpError(statusCode: 429, body: nil)
            func send(entryId: Int, body: DailyGameGuessEntryReportRequest15642) throws -> DailyGameGuessEntryReportResponse15642 {
                sentRequests.append((entryId, body))
                if let err = nextError { throw err }
                return DailyGameGuessEntryReportResponse15642(status: "reported", entryId: entryId, day: body.day)
            }
        }
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let mock = MockSubmitter()
        let store = DailyGameBoardReportedStore15010(defaults: defaults)
        let controller = DailyGameBoardReportController15010(store: store) { entryId, body in
            try mock.send(entryId: entryId, body: body)
        }

        XCTAssertEqual(controller.state(for: 202, day: "2026-12-07"), .idle)

        controller.beginConfirm(entryId: 202, day: "2026-12-07")
        XCTAssertEqual(controller.state(for: 202, day: "2026-12-07"), .confirming)

        controller.cancelConfirm(entryId: 202)
        XCTAssertEqual(controller.state(for: 202, day: "2026-12-07"), .idle)

        // 429 refusal hides nothing and shows rate-limit message.
        controller.beginConfirm(entryId: 202, day: "2026-12-07")
        await controller.submitReport(
            day: "2026-12-07",
            board: .group,
            groupCode: "grp15010ab",
            entryId: 202
        )
        XCTAssertEqual(mock.sentRequests.count, 1)
        XCTAssertEqual(
            controller.state(for: 202, day: "2026-12-07"),
            .failed(DailyGameCopy12619.boardReportRateLimitedError)
        )
        XCTAssertNil(controller.lastReportSuccess15642)
        XCTAssertTrue(store.reportedEntryIds(for: "2026-12-07").isEmpty)

        // 404 refusal also hides nothing and shows generic error.
        mock.nextError = APIError.httpError(statusCode: 404, body: nil)
        await controller.submitReport(
            day: "2026-12-07",
            board: .group,
            groupCode: "grp15010ab",
            entryId: 202
        )
        XCTAssertEqual(
            controller.state(for: 202, day: "2026-12-07"),
            .failed(DailyGameCopy12619.boardReportError)
        )
        XCTAssertTrue(store.reportedEntryIds(for: "2026-12-07").isEmpty)

        // Network failure also hides nothing.
        mock.nextError = MockFailure.network
        await controller.submitReport(
            day: "2026-12-07",
            board: .group,
            groupCode: "grp15010ab",
            entryId: 202
        )
        XCTAssertEqual(
            controller.state(for: 202, day: "2026-12-07"),
            .failed(DailyGameCopy12619.boardReportError)
        )

        // Retrying succeeds and emits board refresh event + persists across reload on same day.
        mock.nextError = nil
        await controller.submitReport(
            day: "2026-12-07",
            board: .group,
            groupCode: "grp15010ab",
            entryId: 202
        )
        XCTAssertEqual(mock.sentRequests.count, 4)
        XCTAssertEqual(controller.state(for: 202, day: "2026-12-07"), .reported)
        XCTAssertEqual(controller.lastReportSuccess15642?.entryId, 202)
        XCTAssertEqual(controller.lastReportSuccess15642?.groupCode, "grp15010ab")

        let reloaded = DailyGameBoardReportController15010(store: DailyGameBoardReportedStore15010(defaults: defaults))
        XCTAssertEqual(reloaded.state(for: 202, day: "2026-12-07"), .reported)
        XCTAssertEqual(reloaded.state(for: 202, day: "2026-12-08"), .idle)
    }

    func testCopyContainsNoLongDash() {
        XCTAssertEqual(DailyGameCopy12619.boardReportConfirmed, "Reported and hidden.")
        XCTAssertEqual(DailyGameCopy12619.boardReportError, "Could not send that report right now.")
        XCTAssertEqual(DailyGameCopy12619.boardReportRateLimitedError, "Too many reports right now. Please try again later.")
        XCTAssertFalse(DailyGameCopy12619.boardReportError.contains(DailyGameCopy12619.boardReportRetry))
        let strings = [
            DailyGameCopy12619.boardReportButton,
            DailyGameCopy12619.boardReportConfirmPrompt,
            DailyGameCopy12619.boardReportConfirmAction,
            DailyGameCopy12619.boardReportCancel,
            DailyGameCopy12619.boardReportSending,
            DailyGameCopy12619.boardReportConfirmed,
            DailyGameCopy12619.boardReportError,
            DailyGameCopy12619.boardReportRateLimitedError,
            DailyGameCopy12619.boardReportRetry,
        ]
        for s in strings {
            XCTAssertFalse(s.contains("—"), "Long dash found in: \(s)")
        }
    }

    #if os(iOS)
    func testGroupAndPublicBoardsRenderReportStatesCleanlyAt390ptDefaultAndAX5() async throws {
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        struct Boom: Error {}
        let store = DailyGameBoardReportedStore15010(defaults: defaults)
        _ = store.markReported(day: "2026-12-07", entryId: 103)

        let controller = DailyGameBoardReportController15010(store: store) { entryId, body in
            if entryId == 104 {
                throw Boom()
            }
            return DailyGameGuessEntryReportResponse15642(status: "reported", entryId: entryId, day: body.day)
        }
        // Trigger failed state for entry 104, confirmed hidden report for 106 ("Drew"), and confirming for 102.
        await controller.submitReport(day: "2026-12-07", board: .publicBoard, groupCode: nil, entryId: 104)
        await controller.submitReport(day: "2026-12-07", board: .group, groupCode: "grp15010ab", entryId: 106)
        controller.beginConfirm(entryId: 102, day: "2026-12-07")

        let sam = DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Sam", points: 150, totalTimeSeconds: 82)
        let quinn = DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Quinn", points: 135, totalTimeSeconds: 95)
        let morgan = DailyGameGroupBoardEntry12619(entryId: 103, nickname: "Morgan", points: 120, totalTimeSeconds: 105)
        let drew = DailyGameGroupBoardEntry12619(entryId: 106, nickname: "Drew", points: 110, totalTimeSeconds: 112)
        let groupBoard = DailyGameGroupBoardResponse12619(
            day: "2026-12-07",
            editionCode: "ED-TEST",
            groupCode: "grp15010ab",
            entries: [sam, quinn, morgan, drew]
        )
        let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupBoard }, submitter: { _, _ in groupBoard })
        await groupVM.load(groupCode: "grp15010ab", day: "2026-12-07")

        let pubEntries = [
            DailyGamePublicBoardEntry12619(entryId: 101, rank: 1, nickname: "Sam", points: 150),
            DailyGamePublicBoardEntry12619(entryId: 104, rank: 2, nickname: "Taylor", points: 140),
            DailyGamePublicBoardEntry12619(entryId: 105, rank: 3, nickname: "Jordan", points: 125),
        ]
        let pubBoard = DailyGamePublicBoardResponse12619(
            day: "2026-12-07",
            editionCode: "ED-TEST",
            totalCount: 12,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: pubEntries,
            me: pubEntries[0]
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard })
        await pubVM.load(day: "2026-12-07", page: 1, entryId: 101)

        let outDir = ProcessInfo.processInfo.environment["EXPORT_15010_REPORT_DIR"]
        if let outDir {
            try FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)
        }

        let variants: [(name: String, dynamicType: DynamicTypeSize, uiSize: UIContentSizeCategory, height: CGFloat)] = [
            ("board-report-390-light", .large, .large, 860),
            ("board-report-390-ax5-light", .accessibility5, .accessibilityExtraExtraExtraLarge, 1800),
        ]

        for v in variants {
            let content = ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    DailyGameGroupBoardCard12619(
                        vm: groupVM,
                        groupCode: "grp15010ab",
                        day: "2026-12-07",
                        currentPlayerNickname: "Sam",
                        reportController: controller
                    )
                    DailyGamePublicBoardCard12619(
                        vm: pubVM,
                        currentPlayerEntryId: 101,
                        onPageChange: { _ in },
                        onRetry: {},
                        reportController: controller
                    )
                }
                .padding(16)
            }
            .background(DS.surface)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, v.dynamicType)

            let rendered = Self.renderPhoneFittingView(
                content,
                width: 390,
                fallbackHeight: v.height,
                style: .light,
                dynamicType: v.dynamicType,
                contentSize: v.uiSize
            )
            let img = rendered.image
            let ocr = rendered.strings.joined(separator: " | ")
            let flat = ocr.replacingOccurrences(of: " | ", with: " ")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Report this name?"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("More row actions"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Reported and hidden."), "\(v.name): \(ocr)")
            XCTAssertFalse(flat.localizedCaseInsensitiveContains("Morgan"), "\(v.name) must hide reported entry Morgan: \(ocr)")
            XCTAssertFalse(flat.localizedCaseInsensitiveContains("Drew"), "\(v.name) must hide reported entry Drew: \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Try again"), "\(v.name): \(ocr)")
            XCTAssertTrue(flat.localizedCaseInsensitiveContains("Report"), "\(v.name): \(ocr)")
            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
            XCTAssertTrue(ellipses.isEmpty, "\(v.name) truncated: \(ellipses)")

            if let outDir {
                let url = URL(fileURLWithPath: outDir).appendingPathComponent("\(v.name).png")
                try XCTUnwrap(img.pngData()).write(to: url)
            }
        }
    }

    func testRow09ReportByRowKindOnBoardsAndOnePlayerGroupAt390pt() async throws {
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let controller = DailyGameBoardReportController15010(
            store: DailyGameBoardReportedStore15010(defaults: defaults)
        ) { entryId, body in
            DailyGameGuessEntryReportResponse15642(status: "reported", entryId: entryId, day: body.day)
        }

        let mayaGroup = DailyGameGroupBoardEntry12619(entryId: 201, nickname: "Maya", points: 150, totalTimeSeconds: 70)
        let humanPureLuckGroup = DailyGameGroupBoardEntry12619(entryId: 202, nickname: "Pure Luck", points: 140, totalTimeSeconds: 82)
        let twoGroupBoard = DailyGameGroupBoardResponse12619(
            day: "2026-12-09",
            editionCode: "ED-TEST",
            groupCode: "grp14822r9",
            entries: [mayaGroup, humanPureLuckGroup]
        )
        let twoGroupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in twoGroupBoard }, submitter: { _, _ in twoGroupBoard })
        await twoGroupVM.load(groupCode: "grp14822r9", day: "2026-12-09")

        let mayaPublic = DailyGamePublicBoardEntry12619(entryId: 201, rank: 1, nickname: "Maya", points: 150)
        let humanPureLuckPublic = DailyGamePublicBoardEntry12619(entryId: 202, rank: 2, nickname: "Pure Luck", points: 140)
        let pubBoardWithHumanPureLuck = DailyGamePublicBoardResponse12619(
            day: "2026-12-09",
            editionCode: "ED-TEST",
            totalCount: 12,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [mayaPublic, humanPureLuckPublic],
            me: mayaPublic,
            pureLuck: DailyGamePublicBoardPureLuck12619(nickname: "Pure Luck", isPureLuck: true, rank: 3, points: 95)
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoardWithHumanPureLuck })
        await pubVM.load(day: "2026-12-09", page: 1, entryId: 201)

        let pubBoardHouseOnly = DailyGamePublicBoardResponse12619(
            day: "2026-12-09",
            editionCode: "ED-TEST",
            totalCount: 11,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [mayaPublic],
            me: mayaPublic,
            pureLuck: DailyGamePublicBoardPureLuck12619(nickname: "Pure Luck", isPureLuck: true, rank: 2, points: 95)
        )
        let pubHouseOnlyVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoardHouseOnly })
        await pubHouseOnlyVM.load(day: "2026-12-09", page: 1, entryId: 201)

        let soloOtherEntry = DailyGameGroupBoardEntry12619(entryId: 301, nickname: "Pure Luck", points: 130, totalTimeSeconds: 90)
        let soloOtherBoard = DailyGameGroupBoardResponse12619(
            day: "2026-12-09",
            editionCode: "ED-TEST",
            groupCode: "solo14822a",
            entries: [soloOtherEntry]
        )
        let soloOtherVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in soloOtherBoard }, submitter: { _, _ in soloOtherBoard })
        await soloOtherVM.load(groupCode: "solo14822a", day: "2026-12-09")

        let soloSelfBoard = DailyGameGroupBoardResponse12619(
            day: "2026-12-09",
            editionCode: "ED-TEST",
            groupCode: "solo14822b",
            entries: [mayaGroup]
        )
        let soloSelfVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in soloSelfBoard }, submitter: { _, _ in soloSelfBoard })
        await soloSelfVM.load(groupCode: "solo14822b", day: "2026-12-09")

        let twoGroupCard = DailyGameGroupBoardCard12619(
            vm: twoGroupVM,
            groupCode: "grp14822r9",
            day: "2026-12-09",
            currentPlayerNickname: "Maya",
            reportController: controller
        )
        let renderedTwoGroup = Self.renderPhoneFittingView(
            twoGroupCard
                .padding(16)
                .background(DS.surface)
                .environment(\.horizontalSizeClass, .compact)
                .environment(\.colorScheme, .light)
                .environment(\.dynamicTypeSize, .large),
            width: 390,
            fallbackHeight: 260,
            style: .light,
            dynamicType: .large,
            contentSize: .large
        )
        let twoGroupFlat = renderedTwoGroup.strings.joined(separator: " ")
        XCTAssertTrue(twoGroupFlat.contains("Pure Luck"), twoGroupFlat)
        XCTAssertTrue(twoGroupFlat.contains("140 points"), twoGroupFlat)
        XCTAssertEqual(
            renderedTwoGroup.strings.filter { $0 == "More row actions" }.count,
            1,
            "Human row named Pure Luck gets row menu; Maya's own row keeps 666: A: \(renderedTwoGroup.strings)"
        )
        XCTAssertTrue(try DailyGameAXTreeCall227.drawnEllipsisLines(in: renderedTwoGroup.image).isEmpty)

        let pubBoardCard = DailyGamePublicBoardCard12619(
            vm: pubVM,
            currentPlayerEntryId: 201,
            onPageChange: { _ in },
            onRetry: {},
            reportController: controller
        )
        let renderedPub = Self.renderPhoneFittingView(
            pubBoardCard
                .padding(16)
                .background(DS.surface)
                .environment(\.horizontalSizeClass, .compact)
                .environment(\.colorScheme, .light)
                .environment(\.dynamicTypeSize, .large),
            width: 390,
            fallbackHeight: 340,
            style: .light,
            dynamicType: .large,
            contentSize: .large
        )
        let pubFlat = renderedPub.strings.joined(separator: " ")
        XCTAssertTrue(pubFlat.contains("Random"), pubFlat)
        XCTAssertTrue(pubFlat.contains("95 points"), pubFlat)
        XCTAssertEqual(
            renderedPub.strings.filter { $0 == "More row actions" }.count,
            1,
            "Public board shows row menu once (for human row named Pure Luck, never house or own): \(renderedPub.strings)"
        )
        XCTAssertTrue(try DailyGameAXTreeCall227.drawnEllipsisLines(in: renderedPub.image).isEmpty)

        let pubBoardHouseOnlyCard = DailyGamePublicBoardCard12619(
            vm: pubHouseOnlyVM,
            currentPlayerEntryId: 201,
            onPageChange: { _ in },
            onRetry: {},
            reportController: controller
        )
        let renderedPubHouseOnly = Self.renderPhoneFittingView(
            pubBoardHouseOnlyCard
                .padding(16)
                .background(DS.surface)
                .environment(\.horizontalSizeClass, .compact)
                .environment(\.colorScheme, .light)
                .environment(\.dynamicTypeSize, .large),
            width: 390,
            fallbackHeight: 300,
            style: .light,
            dynamicType: .large,
            contentSize: .large
        )
        let pubHouseOnlyFlat = renderedPubHouseOnly.strings.joined(separator: " ")
        XCTAssertTrue(pubHouseOnlyFlat.contains("Random"), pubHouseOnlyFlat)
        XCTAssertEqual(
            renderedPubHouseOnly.strings.filter { $0 == "More row actions" }.count,
            0,
            "Own row + house Pure Luck row must show 0 Report menus: \(renderedPubHouseOnly.strings)"
        )
        XCTAssertTrue(try DailyGameAXTreeCall227.drawnEllipsisLines(in: renderedPubHouseOnly.image).isEmpty)

        // 1-player group with another player's row carrying house name -> row + Report visible.
        let soloOtherCard = DailyGameGroupBoardCard12619(
            vm: soloOtherVM,
            groupCode: "solo14822a",
            day: "2026-12-09",
            currentPlayerNickname: "Maya",
            reportController: controller,
            onChallengeFriend: {}
        )
        .padding(16)
        .background(DS.surface)
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)
        .environment(\.dynamicTypeSize, .large)

        let renderedSoloOther = Self.renderPhoneFittingView(
            soloOtherCard,
            width: 390,
            fallbackHeight: 340,
            style: .light,
            dynamicType: .large,
            contentSize: .large
        )
        let soloOtherFlat = renderedSoloOther.strings.joined(separator: " ")
        XCTAssertTrue(soloOtherFlat.contains("Pure Luck"), soloOtherFlat)
        XCTAssertTrue(soloOtherFlat.contains("130 points"), soloOtherFlat)
        XCTAssertEqual(
            renderedSoloOther.strings.filter { $0 == "More row actions" }.count,
            1,
            "1-player group row of another human named Pure Luck must show Report menu: \(renderedSoloOther.strings)"
        )
        XCTAssertTrue(try DailyGameAXTreeCall227.drawnEllipsisLines(in: renderedSoloOther.image).isEmpty)

        // 1-player group with viewer's own row -> row visible, NO Report button (666: A).
        let soloSelfCard = DailyGameGroupBoardCard12619(
            vm: soloSelfVM,
            groupCode: "solo14822b",
            day: "2026-12-09",
            currentPlayerNickname: "Maya",
            reportController: controller,
            onChallengeFriend: {}
        )
        .padding(16)
        .background(DS.surface)
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)
        .environment(\.dynamicTypeSize, .large)

        let renderedSoloSelf = Self.renderPhoneFittingView(
            soloSelfCard,
            width: 390,
            fallbackHeight: 340,
            style: .light,
            dynamicType: .large,
            contentSize: .large
        )
        let soloSelfFlat = renderedSoloSelf.strings.joined(separator: " ")
        XCTAssertTrue(soloSelfFlat.contains("You"), soloSelfFlat)
        XCTAssertFalse(soloSelfFlat.contains("Maya (You)"), soloSelfFlat)
        XCTAssertTrue(soloSelfFlat.contains("150 points"), soloSelfFlat)
        XCTAssertEqual(
            renderedSoloSelf.strings.filter { $0 == "More row actions" }.count,
            0,
            "1-player own row must never show Report menu: \(renderedSoloSelf.strings)"
        )
        XCTAssertTrue(try DailyGameAXTreeCall227.drawnEllipsisLines(in: renderedSoloSelf.image).isEmpty)

        let combinedView = VStack(alignment: .leading, spacing: 14) {
            twoGroupCard
            pubBoardCard
        }
        .padding(16)
        .background(DS.surface)
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)
        .environment(\.dynamicTypeSize, .large)

        let renderedCombined = Self.renderPhoneFittingView(
            combinedView,
            width: 390,
            fallbackHeight: 540,
            style: .light,
            dynamicType: .large,
            contentSize: .large
        )
        XCTAssertTrue(try DailyGameAXTreeCall227.drawnEllipsisLines(in: renderedCombined.image).isEmpty)

        if let outDir = ProcessInfo.processInfo.environment["EXPORT_14822_ROW09_DIR"] {
            try FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)
            let url = URL(fileURLWithPath: outDir).appendingPathComponent("14822-row09-boards-390.png")
            try XCTUnwrap(renderedCombined.image.pngData()).write(to: url)
        }
    }

    private static func renderPhoneFittingView<V: View>(
        _ view: V,
        width: CGFloat,
        fallbackHeight: CGFloat,
        style: UIUserInterfaceStyle,
        dynamicType: DynamicTypeSize,
        contentSize: UIContentSizeCategory
    ) -> (image: UIImage, strings: [String]) {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let host = hostForMeasurement(view, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = style
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = contentSize

        let targetSize = host.sizeThatFits(in: CGSize(width: width, height: .greatestFiniteMagnitude))
        let resolvedHeight = max(fallbackHeight, ceil(targetSize.height))
        let bounds = CGRect(x: 0, y: 0, width: width, height: resolvedHeight)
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
        window.makeKeyAndVisible()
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
        fmt.scale = 3.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
            _ = ctx
        }
        var strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        if strings.isEmpty, let cg = image.cgImage {
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate
            req.usesLanguageCorrection = false
            try? VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
            strings = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        }
        return (image, strings)
    }

    func testCall278ReportedNameLeavesPublicAndGroupBoardsImmediatelyAcrossReloadAndLaterDays() async throws {
        let (defaults, suiteName) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suiteName) }

        final class BoardReloadSpy: @unchecked Sendable {
            var sentRequests: [(Int, DailyGameGuessEntryReportRequest15642)] = []
            var groupLoadCount = 0
            var publicLoadCount = 0
        }
        let spy = BoardReloadSpy()
        let controller = DailyGameBoardReportController15010(
            store: DailyGameBoardReportedStore15010(defaults: defaults)
        ) { entryId, body in
            spy.sentRequests.append((entryId, body))
            return DailyGameGuessEntryReportResponse15642(status: "reported", entryId: entryId, day: body.day)
        }

        let samGroup = DailyGameGroupBoardEntry12619(entryId: 401, nickname: "Sam", points: 155, totalTimeSeconds: 70)
        let badGroup = DailyGameGroupBoardEntry12619(entryId: 501, nickname: "BadAlias278", points: 140, totalTimeSeconds: 80)
        let groupDay1 = DailyGameGroupBoardResponse12619(
            day: "2026-12-07",
            editionCode: "ED-1",
            groupCode: "grpcall278",
            entries: [samGroup, badGroup]
        )
        let groupDay1AfterHide = DailyGameGroupBoardResponse12619(
            day: "2026-12-07",
            editionCode: "ED-1",
            groupCode: "grpcall278",
            entries: [samGroup]
        )
        let groupVM = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in
                spy.groupLoadCount += 1
                return spy.sentRequests.isEmpty ? groupDay1 : groupDay1AfterHide
            },
            submitter: { _, _ in groupDay1 }
        )
        await groupVM.load(groupCode: "grpcall278", day: "2026-12-07")

        let samPub = DailyGamePublicBoardEntry12619(entryId: 401, rank: 1, nickname: "Sam", points: 155)
        let badPub = DailyGamePublicBoardEntry12619(entryId: 501, rank: 2, nickname: "BadAlias278", points: 140)
        let pubDay1 = DailyGamePublicBoardResponse12619(
            day: "2026-12-07",
            editionCode: "ED-1",
            totalCount: 5,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [samPub, badPub],
            me: samPub,
            pureLuck: DailyGamePublicBoardPureLuck12619(nickname: "Pure Luck", isPureLuck: true, rank: 3, points: 95)
        )
        let pubDay1AfterHide = DailyGamePublicBoardResponse12619(
            day: "2026-12-07",
            editionCode: "ED-1",
            totalCount: 4,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [samPub],
            me: samPub,
            pureLuck: DailyGamePublicBoardPureLuck12619(nickname: "Pure Luck", isPureLuck: true, rank: 2, points: 95)
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
            spy.publicLoadCount += 1
            return spy.sentRequests.isEmpty ? pubDay1 : pubDay1AfterHide
        })
        await pubVM.load(day: "2026-12-07", page: 1, entryId: 401)

        func renderBoth(
            groupVM: DailyGameGroupBoardViewModel12619,
            pubVM: DailyGamePublicBoardViewModel12619,
            day: String,
            controller: DailyGameBoardReportController15010
        ) -> String {
            let content = VStack(alignment: .leading, spacing: 14) {
                DailyGameGroupBoardCard12619(
                    vm: groupVM,
                    groupCode: "grpcall278",
                    day: day,
                    currentPlayerNickname: "Sam",
                    reportController: controller
                )
                DailyGamePublicBoardCard12619(
                    vm: pubVM,
                    currentPlayerEntryId: 401,
                    onPageChange: { _ in },
                    onRetry: {},
                    reportController: controller
                )
            }
            .padding(16)
            .background(DS.surface)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, .large)

            return Self.renderPhoneFittingView(
                content,
                width: 390,
                fallbackHeight: 540,
                style: .light,
                dynamicType: .large,
                contentSize: .large
            ).strings.joined(separator: " ")
        }

        // Before report: visible on both boards
        let before = renderBoth(groupVM: groupVM, pubVM: pubVM, day: "2026-12-07", controller: controller)
        XCTAssertTrue(before.contains("BadAlias278"), before)
        let loadsBefore = (group: spy.groupLoadCount, publicBoard: spy.publicLoadCount)

        // Host both boards while reporting so `.onChange(of: reportController.lastReportSuccess15642)` triggers refresh.
        let liveBoards = VStack(alignment: .leading, spacing: 14) {
            DailyGameGroupBoardCard12619(
                vm: groupVM,
                groupCode: "grpcall278",
                day: "2026-12-07",
                currentPlayerNickname: "Sam",
                reportController: controller
            )
            DailyGamePublicBoardCard12619(
                vm: pubVM,
                currentPlayerEntryId: 401,
                onPageChange: { _ in },
                onRetry: {},
                reportController: controller
            )
        }
        let host = hostForMeasurement(liveBoards.frame(width: 390), at: .large)
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let prevWindow = scenes.first?.windows.first { $0.isKeyWindow }
        let window = scenes.first.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 700))
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 700)
        host.view.frame = window.bounds
        window.rootViewController = host
        window.makeKeyAndVisible()
        for _ in 0..<5 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try await Task.sleep(nanoseconds: 40_000_000)
        }

        // Report on group board: request carries day + group_code, entry 501 disappears and both boards refresh
        await controller.submitReport(
            day: "2026-12-07",
            board: .group,
            groupCode: "grpcall278",
            entryId: 501
        )
        let refreshDeadline = Date().addingTimeInterval(2.5)
        while Date() < refreshDeadline && (spy.groupLoadCount <= loadsBefore.group || spy.publicLoadCount <= loadsBefore.publicBoard) {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try await Task.sleep(nanoseconds: 40_000_000)
        }
        window.isHidden = true
        prevWindow?.makeKeyAndVisible()

        XCTAssertEqual(spy.sentRequests.count, 1)
        XCTAssertEqual(spy.sentRequests[0].0, 501)
        XCTAssertEqual(spy.sentRequests[0].1.day, "2026-12-07")
        XCTAssertEqual(spy.sentRequests[0].1.groupCode, "grpcall278")
        XCTAssertNil(defaults.object(forKey: "bainluck_guess_hidden_names_v1"))
        XCTAssertGreaterThan(spy.groupLoadCount, loadsBefore.group, "Group board must refresh after 200 report")
        XCTAssertGreaterThan(spy.publicLoadCount, loadsBefore.publicBoard, "Public board must refresh after 200 report")

        let afterReport = renderBoth(groupVM: groupVM, pubVM: pubVM, day: "2026-12-07", controller: controller)
        XCTAssertFalse(afterReport.contains("BadAlias278"), "Reported entry 501 must leave both boards today: \(afterReport)")
        XCTAssertTrue(afterReport.contains("Reported and hidden."), afterReport)
        XCTAssertTrue(afterReport.contains("You"), afterReport)

        // Fresh controller reload on same day: entry 501 stays gone, another entryId (502) with same text is NOT hidden
        defaults.set(["badalias278"], forKey: "bainluck_guess_hidden_names_v1")
        let reloaded = DailyGameBoardReportController15010(store: DailyGameBoardReportedStore15010(defaults: defaults))
        XCTAssertNil(defaults.object(forKey: "bainluck_guess_hidden_names_v1"))
        let afterReload = renderBoth(groupVM: groupVM, pubVM: pubVM, day: "2026-12-07", controller: reloaded)
        XCTAssertFalse(afterReload.contains("BadAlias278"), "Reported entry 501 must stay gone on reload: \(afterReload)")
        XCTAssertFalse(
            reloaded.isEntryHidden(entryId: 502, day: "2026-12-07", isCurrentPlayer: false),
            "Same display name on a different entryId must never be hidden"
        )

        // Later day (2026-12-08) with another entry carrying the same text (assigned names repeat across days): stays visible
        let groupDay2 = DailyGameGroupBoardResponse12619(
            day: "2026-12-08",
            editionCode: "ED-2",
            groupCode: "grpcall278",
            entries: [
                samGroup,
                DailyGameGroupBoardEntry12619(entryId: 601, nickname: "BadAlias278", points: 130, totalTimeSeconds: 90),
            ]
        )
        let groupVM2 = DailyGameGroupBoardViewModel12619(loader: { _, _ in groupDay2 }, submitter: { _, _ in groupDay2 })
        await groupVM2.load(groupCode: "grpcall278", day: "2026-12-08")

        let pubDay2 = DailyGamePublicBoardResponse12619(
            day: "2026-12-08",
            editionCode: "ED-2",
            totalCount: 4,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [
                samPub,
                DailyGamePublicBoardEntry12619(entryId: 601, rank: 2, nickname: "BadAlias278", points: 130),
            ],
            me: samPub,
            pureLuck: DailyGamePublicBoardPureLuck12619(nickname: "Pure Luck", isPureLuck: true, rank: 3, points: 95)
        )
        let pubVM2 = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubDay2 })
        await pubVM2.load(day: "2026-12-08", page: 1, entryId: 401)

        let nextDay = renderBoth(groupVM: groupVM2, pubVM: pubVM2, day: "2026-12-08", controller: reloaded)
        XCTAssertTrue(nextDay.contains("BadAlias278"), "Same name on a later day must remain visible (hidden state is keyed by entryId and day only): \(nextDay)")
        XCTAssertTrue(nextDay.contains("You"), nextDay)
    }
    #endif
}
