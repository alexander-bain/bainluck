import Combine
import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// Regression guards for Coordinator Call 548 (`#16138`, Report 352):
/// When local name state is empty after account restore, both Daily result graphs
/// (`Points, card by card` and `Chance of winning, card by card`) resolve the self label
/// strictly from a verified visible self row for the same active group, day, and entry id,
/// preserving stand-in, blocking, blank/You, no-match, and outside-group rules.
@MainActor
final class DailyGameRestoredGraphName548Tests: XCTestCase {

    func testRestoredEmptyStoreUsesVerifiedSelfRowOnBothGraphsAndBoardBeforeAndAfterReload() async throws {
        let edition = try Self.makeFixtureEdition()
        let pack = edition.pack
        let soraAnswers = [1, 0, 1, 1, 0, 1, 2, 1, 0, 2, 55, 42, 68, 71, 60]
        let minaAnswers = [0, 0, 1, 0, 1, 2, 2, 0, 1, 1, 60, 40, 70, 65, 58]
        let soraSteps = Self.stepTotals(pack: pack, answers: soraAnswers)
        let minaSteps = Self.stepTotals(pack: pack, answers: minaAnswers)
        let pureLuckRow = DailyGameStepBoardRowModel15642.pureLuck(from: pack, playerScore: soraSteps.total)

        let soraEntry = DailyGameGroupBoardEntry12619(
            entryId: 101, nickname: "Sora", answers: soraAnswers.map { Optional($0) },
            points: soraSteps.total, stepPoints: soraSteps.points, stepLabels: soraSteps.labels, totalTimeSeconds: 42
        )
        let minaEntry = DailyGameGroupBoardEntry12619(
            entryId: 201, nickname: "Mina", answers: minaAnswers.map { Optional($0) },
            points: minaSteps.total, stepPoints: minaSteps.points, stepLabels: minaSteps.labels, totalTimeSeconds: 38
        )
        let pairBoard = DailyGameGroupBoardResponse12619(
            day: edition.day, editionCode: edition.editionCode, groupCode: "pair548a",
            entries: [soraEntry, minaEntry], entryId: 101, entryKey: "sora-k"
        )

        // Before and after reload with empty local name state (playerName: "You"),
        // selfGroupEntryId = 101 must resolve "Sora" on the group board AND both graphs.
        for stage in ["before_reload", "after_reload"] {
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in pairBoard })
            await groupVM.load(groupCode: "pair548a", day: edition.day)
            if stage == "after_reload" {
                await groupVM.load(groupCode: "pair548a", day: edition.day)
            }

            let boardView = ScrollView {
                DailyGameGroupBoardCard12619(
                    vm: groupVM,
                    groupCode: "pair548a",
                    day: edition.day,
                    currentPlayerEntryId: 101,
                    currentPlayerNickname: nil,
                    stepNames: pack.steps.map(\.name),
                    pureLuckRow: pureLuckRow
                ).padding(16)
            }
            let boardOut = try await Self.render(boardView, size: CGSize(width: 390, height: 520), dynamicType: .large)
            let boardAX = DailyGameAXTreeCall227.collectScrollAwareStrings(in: boardOut.host).joined(separator: " | ")
            XCTAssertTrue(boardAX.contains("Sora"), "\(stage): group board missing Sora: \(boardAX)")
            XCTAssertTrue(boardAX.contains("Mina"), "\(stage): group board missing Mina: \(boardAX)")
            boardOut.window.isHidden = true
            boardOut.window.rootViewController = nil

            let model = DailyGameResultGraphsModelCall213.build(
                pack: pack,
                playerAnswers: soraAnswers,
                playerName: "You",
                coinSliders: pack.coinSliders,
                groupEntries: pairBoard.entries,
                selfGroupEntryId: 101,
                groupBoardStatus: .loaded
            )
            XCTAssertEqual(model.playerName, "Sora", "\(stage): restored self label must be Sora, not You")
            XCTAssertTrue(model.series.contains { $0.isSelf && $0.name == "Sora" }, "\(stage): self series missing Sora: \(model.series.map(\.name))")
            XCTAssertTrue(model.series.contains { !$0.isSelf && $0.name == "Mina" }, "\(stage): group series missing Mina: \(model.series.map(\.name))")
            XCTAssertFalse(model.showsAloneInGroupNote)

            let graphsOut = try await Self.render(
                ScrollView { DailyGameResultGraphsViewCall213(model: model).padding(16) },
                size: CGSize(width: 390, height: 900),
                dynamicType: .large
            )
            let cg = try XCTUnwrap(graphsOut.image.cgImage)
            let topImg = UIImage(
                cgImage: try XCTUnwrap(cg.cropping(to: CGRect(x: 0, y: 0, width: cg.width, height: Int(Double(cg.height) * 0.42)))),
                scale: graphsOut.image.scale,
                orientation: .up
            )
            let botImg = UIImage(
                cgImage: try XCTUnwrap(cg.cropping(to: CGRect(x: 0, y: Int(Double(cg.height) * 0.34), width: cg.width, height: Int(Double(cg.height) * 0.45)))),
                scale: graphsOut.image.scale,
                orientation: .up
            )
            let topOCR = try Self.recognizeText(in: topImg)
            let botOCR = try Self.recognizeText(in: botImg)
            XCTAssertTrue(topOCR.contains("Sora") && topOCR.contains("Mina"), "\(stage): Points graph OCR missing Sora/Mina: \(topOCR)")
            XCTAssertTrue(botOCR.contains("Sora") && botOCR.contains("Mina"), "\(stage): Chance graph OCR missing Sora/Mina: \(botOCR)")
            if stage == "after_reload", let captureDir = ProcessInfo.processInfo.environment["CAPTURE_548_DIR"].map({ URL(fileURLWithPath: $0) }) {
                try FileManager.default.createDirectory(at: captureDir, withIntermediateDirectories: true)
                let combinedSize = CGSize(width: 390, height: 1180)
                let combinedView = VStack(alignment: .leading, spacing: 12) {
                    DailyGameGroupBoardCard12619(
                        vm: groupVM,
                        groupCode: "pair548a",
                        day: edition.day,
                        currentPlayerEntryId: 101,
                        currentPlayerNickname: nil,
                        stepNames: pack.steps.map(\.name),
                        pureLuckRow: pureLuckRow
                    )
                    DailyGameResultGraphsViewCall213(model: model)
                    Spacer(minLength: 0)
                }
                .padding(16)
                .frame(width: 390, height: 1180, alignment: .topLeading)
                .background(DS.surface)
                let combinedOut = try await Self.render(combinedView, size: combinedSize, dynamicType: .large)
                try XCTUnwrap(combinedOut.image.pngData()).write(to: captureDir.appendingPathComponent("call548-restored-graphs-after-390.png"))
                combinedOut.window.isHidden = true
                combinedOut.window.rootViewController = nil
            }
            graphsOut.window.isHidden = true
            graphsOut.window.rootViewController = nil
        }
    }

    func testMismatchedGroupDayAndChangedAccountControls548() async throws {
        let edition = try Self.makeFixtureEdition()
        let pack = edition.pack
        let soraAnswers = [1, 0, 1, 1, 0, 1, 2, 1, 0, 2, 55, 42, 68, 71, 60]
        let steps = Self.stepTotals(pack: pack, answers: soraAnswers)

        let otherBoard = DailyGameGroupBoardResponse12619(
            day: edition.day, editionCode: edition.editionCode, groupCode: "other548b",
            entries: [
                DailyGameGroupBoardEntry12619(
                    entryId: 101, nickname: "WrongGroup", answers: soraAnswers.map { Optional($0) },
                    points: steps.total, stepPoints: steps.points, stepLabels: steps.labels, totalTimeSeconds: 40
                )
            ]
        )
        let wrongDayBoard = DailyGameGroupBoardResponse12619(
            day: "2026-12-19", editionCode: "OLD", groupCode: "pair548a",
            entries: [
                DailyGameGroupBoardEntry12619(
                    entryId: 101, nickname: "WrongDay", answers: soraAnswers.map { Optional($0) },
                    points: steps.total, stepPoints: steps.points, stepLabels: steps.labels, totalTimeSeconds: 40
                )
            ]
        )

        let suite = "Call548.Controls.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = DailyGameGroupStore12619(defaults: defaults)
        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
        let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        vm.seedForTesting(edition, startAtIndex: 14, answers: soraAnswers, phase: .finished)

        // Mismatched group: active groupCode is pair548a, loaded board is other548b.
        let otherVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in otherBoard })
        await otherVM.load(groupCode: "other548b", day: edition.day)
        let mismatchGroupView = DailyGameView12619(
            vm: vm, isSignedIn: true, playerName: nil, groupCode: "pair548a",
            groupBoardVM: otherVM, groupStore: store, publicBoardVM: DailyGamePublicBoardViewModel12619()
        )
        XCTAssertEqual(mismatchGroupView.resultGraphBoardStatus15797(forPackId: pack.id), .loading)
        XCTAssertTrue(mismatchGroupView.activeResultGraphEntries15797(forPackId: pack.id).isEmpty)
        let mismatchGroupModel = DailyGameResultGraphsModelCall213.build(
            pack: pack, playerAnswers: soraAnswers, playerName: "You", coinSliders: pack.coinSliders,
            groupEntries: mismatchGroupView.activeResultGraphEntries15797(forPackId: pack.id),
            selfGroupEntryId: mismatchGroupView.resolvedResultGraphSelfEntryId15797(forPackId: pack.id),
            groupBoardStatus: mismatchGroupView.resultGraphBoardStatus15797(forPackId: pack.id)
        )
        XCTAssertEqual(mismatchGroupModel.playerName, "You")

        // Mismatched day: active groupCode matches, board.day != pack.id.
        let wrongDayVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in wrongDayBoard })
        await wrongDayVM.load(groupCode: "pair548a", day: "2026-12-19")
        let mismatchDayView = DailyGameView12619(
            vm: vm, isSignedIn: true, playerName: nil, groupCode: "pair548a",
            groupBoardVM: wrongDayVM, groupStore: store, publicBoardVM: DailyGamePublicBoardViewModel12619()
        )
        XCTAssertEqual(mismatchDayView.resultGraphBoardStatus15797(forPackId: pack.id), .loading)
        XCTAssertTrue(mismatchDayView.activeResultGraphEntries15797(forPackId: pack.id).isEmpty)

        // Changed account: no local receipt and no restored entry matching 101 -> stays "You".
        let matchingBoard = DailyGameGroupBoardResponse12619(
            day: edition.day, editionCode: edition.editionCode, groupCode: "pair548a",
            entries: [
                DailyGameGroupBoardEntry12619(
                    entryId: 101, nickname: "PriorAcct", answers: soraAnswers.map { Optional($0) },
                    points: steps.total, stepPoints: steps.points, stepLabels: steps.labels, totalTimeSeconds: 40
                )
            ]
        )
        let matchingVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in matchingBoard })
        await matchingVM.load(groupCode: "pair548a", day: edition.day)
        let changedAcctView = DailyGameView12619(
            vm: vm, isSignedIn: true, accountUserId: "user-548-second", playerName: nil, groupCode: "pair548a",
            groupBoardVM: matchingVM, groupStore: store, publicBoardVM: DailyGamePublicBoardViewModel12619()
        )
        XCTAssertNil(changedAcctView.resolvedResultGraphSelfEntryId15797(forPackId: pack.id))
        let changedAcctModel = DailyGameResultGraphsModelCall213.build(
            pack: pack, playerAnswers: soraAnswers, playerName: "You", coinSliders: pack.coinSliders,
            groupEntries: changedAcctView.activeResultGraphEntries15797(forPackId: pack.id),
            selfGroupEntryId: changedAcctView.resolvedResultGraphSelfEntryId15797(forPackId: pack.id),
            groupBoardStatus: changedAcctView.resultGraphBoardStatus15797(forPackId: pack.id)
        )
        XCTAssertEqual(changedAcctModel.playerName, "You")
    }

    func testRestoredWithoutIdNeverPromotesEqualAnswerPeerAndIgnoresRetainedLocalReceipt548() async throws {
        let edition = try Self.makeFixtureEdition()
        let pack = edition.pack
        let answers = [1, 0, 1, 1, 0, 1, 2, 1, 0, 2, 55, 42, 68, 71, 60]
        let steps = Self.stepTotals(pack: pack, answers: answers)

        let peerWithEqualAnswers = DailyGameGroupBoardEntry12619(
            entryId: 201, nickname: "Mina", answers: answers.map { Optional($0) },
            points: steps.total, stepPoints: steps.points, stepLabels: steps.labels, totalTimeSeconds: 38
        )
        let priorAcctEntry = DailyGameGroupBoardEntry12619(
            entryId: 101, nickname: "PriorAcct", answers: answers.map { Optional($0) },
            points: steps.total, stepPoints: steps.points, stepLabels: steps.labels, totalTimeSeconds: 42
        )
        let board = DailyGameGroupBoardResponse12619(
            day: edition.day, editionCode: edition.editionCode, groupCode: "pair548a",
            entries: [priorAcctEntry, peerWithEqualAnswers]
        )
        let boardVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in board })
        await boardVM.load(groupCode: "pair548a", day: edition.day)

        // Subcase A: restored account game with boardEntryId == nil + peer with equal answers
        // + retained local submittedEntryId=101 and boardName="PriorAcct" from a previous account.
        let suiteA = "Call548.NoId.\(UUID().uuidString)"
        let defaultsA = UserDefaults(suiteName: suiteA)!
        defaultsA.removePersistentDomain(forName: suiteA)
        defer { defaultsA.removePersistentDomain(forName: suiteA) }
        let storeA = DailyGameGroupStore12619(defaults: defaultsA)
        storeA.saveBoardName("PriorAcct")
        storeA.saveKeptGroupCode("pair548a")
        storeA.recordSubmitted(groupCode: "pair548a", dayPT: edition.day, nickname: "PriorAcct", entryId: 101)
        let trackerA = DailyGameReturnPing12619(defaults: defaultsA, deliveryAllowed: { false })
        let answersJSON = answers.enumerated().map { idx, val in
            "{\"card_index\":\(idx),\"card_id\":\"\(pack.cards[idx].id)\",\"guess_value\":\(val)}"
        }.joined(separator: ",")
        let makeAccountJSON: (String) -> Data = { entryIdLiteral in
            Data("""
            {
              "day_pt": "\(edition.day)",
              "daily_played": true,
              "daily_days_played": 2,
              "daily_streak": 2,
              "daily_game": {
                "day_pt": "\(edition.day)",
                "client_game_id": "web-daily-\(edition.day)",
                "edition_code": "\(edition.editionCode)",
                "board_entry_id": \(entryIdLiteral),
                "step_times": [10, 12, 14],
                "meta_json": { "group_code": "pair548a" },
                "answers": [\(answersJSON)]
              }
            }
            """.utf8)
        }

        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [Call548AccountStub.self]
        let api = APIClient(session: URLSession(configuration: cfg))
        let fmt = ISO8601DateFormatter()
        let packDate = try XCTUnwrap(fmt.date(from: "\(edition.day)T18:00:00Z"))

        Call548AccountStub.payload = makeAccountJSON("null")
        let vmNoId = DailyGameViewModel12619(loader: { edition }, tracker: trackerA, anonymousBackTomorrowRecorder: { _ in }, runClockLoop: false)
        await vmNoId.load(restoreSavedCompletion: false, expectedDayPT: edition.day)
        await vmNoId.refreshForPlayDoor(accountUserID: "user-548-b", date: packDate, api: api)
        XCTAssertNotNil(vmNoId.restoredAccountGame)
        XCTAssertNil(vmNoId.restoredAccountGame?.boardEntryId)

        let viewNoId = DailyGameView12619(
            vm: vmNoId, isSignedIn: true, accountUserId: "user-548-b", playerName: nil, groupCode: "pair548a",
            groupBoardVM: boardVM, groupStore: storeA, publicBoardVM: DailyGamePublicBoardViewModel12619()
        )
        XCTAssertNil(viewNoId.resolvedResultGraphSelfEntryId15797(forPackId: pack.id), "Must NOT infer peer by equal answers or reuse retained prior-account entryId")
        XCTAssertEqual(viewNoId.resolvedResultGraphPlayerName548(), "You")
        let modelNoId = DailyGameResultGraphsModelCall213.build(
            pack: pack, playerAnswers: answers,
            playerName: viewNoId.resolvedResultGraphPlayerName548(),
            coinSliders: pack.coinSliders,
            groupEntries: viewNoId.activeResultGraphEntries15797(forPackId: pack.id),
            selfGroupEntryId: viewNoId.resolvedResultGraphSelfEntryId15797(forPackId: pack.id),
            groupBoardStatus: viewNoId.resultGraphBoardStatus15797(forPackId: pack.id)
        )
        XCTAssertEqual(modelNoId.playerName, "You")

        // Subcase B: account B restores verified entryId=201 ("Mina") while local store still holds account A's 101 ("PriorAcct").
        Call548AccountStub.payload = makeAccountJSON("201")
        let vmB = DailyGameViewModel12619(loader: { edition }, tracker: trackerA, anonymousBackTomorrowRecorder: { _ in }, runClockLoop: false)
        await vmB.load(restoreSavedCompletion: false, expectedDayPT: edition.day)
        await vmB.refreshForPlayDoor(accountUserID: "user-548-b", date: packDate, api: api)
        XCTAssertEqual(vmB.restoredAccountGame?.boardEntryId, 201)

        let viewB = DailyGameView12619(
            vm: vmB, isSignedIn: true, accountUserId: "user-548-b", playerName: nil, groupCode: "pair548a",
            groupBoardVM: boardVM, groupStore: storeA, publicBoardVM: DailyGamePublicBoardViewModel12619()
        )
        XCTAssertEqual(viewB.resolvedResultGraphSelfEntryId15797(forPackId: pack.id), 201)
        let modelB = DailyGameResultGraphsModelCall213.build(
            pack: pack, playerAnswers: answers,
            playerName: viewB.resolvedResultGraphPlayerName548(),
            coinSliders: pack.coinSliders,
            groupEntries: viewB.activeResultGraphEntries15797(forPackId: pack.id),
            selfGroupEntryId: viewB.resolvedResultGraphSelfEntryId15797(forPackId: pack.id),
            groupBoardStatus: viewB.resultGraphBoardStatus15797(forPackId: pack.id)
        )
        XCTAssertEqual(modelB.playerName, "Mina")

        // Subcase C: blocked local nickname never displays on graphs.
        let blockedLocal = DailyGameResultGraphsModelCall213.build(
            pack: pack, playerAnswers: answers, playerName: "Sora", coinSliders: pack.coinSliders,
            groupEntries: [peerWithEqualAnswers], selfGroupEntryId: nil,
            blockedNicknames: ["sora"], groupBoardStatus: .loaded
        )
        XCTAssertEqual(blockedLocal.playerName, "You")
    }

    func testConsentAnonymousBlockedNoMatchAndNonLoadedFallbacksStayYou() throws {
        let edition = try Self.makeFixtureEdition()
        let pack = edition.pack
        let answers = [1, 0, 1, 1, 0, 1, 2, 1, 0, 2, 55, 42, 68, 71, 60]
        let steps = Self.stepTotals(pack: pack, answers: answers)

        func makeEntry(id: Int, nick: String) -> DailyGameGroupBoardEntry12619 {
            DailyGameGroupBoardEntry12619(
                entryId: id, nickname: nick, answers: answers.map { Optional($0) },
                points: steps.total, stepPoints: steps.points, stepLabels: steps.labels, totalTimeSeconds: 40
            )
        }

        // Stand-in Player XXXX on self row stays "You".
        let standInModel = DailyGameResultGraphsModelCall213.build(
            pack: pack, playerAnswers: answers, playerName: "You", coinSliders: pack.coinSliders,
            groupEntries: [makeEntry(id: 101, nick: "Player 4321")], selfGroupEntryId: 101, groupBoardStatus: .loaded
        )
        XCTAssertEqual(standInModel.playerName, "You")

        // Explicit stand-in playerName stays "You" even if row has a name (anonymous preference preserved).
        let explicitStandInModel = DailyGameResultGraphsModelCall213.build(
            pack: pack, playerAnswers: answers, playerName: "Player 4321", coinSliders: pack.coinSliders,
            groupEntries: [makeEntry(id: 101, nick: "Sora")], selfGroupEntryId: 101, groupBoardStatus: .loaded
        )
        XCTAssertEqual(explicitStandInModel.playerName, "You")

        // Blocked nickname on self row stays "You".
        let blockedModel = DailyGameResultGraphsModelCall213.build(
            pack: pack, playerAnswers: answers, playerName: "You", coinSliders: pack.coinSliders,
            groupEntries: [makeEntry(id: 101, nick: "Sora")], selfGroupEntryId: 101,
            blockedNicknames: ["sora"], groupBoardStatus: .loaded
        )
        XCTAssertEqual(blockedModel.playerName, "You")

        // Blank / "You" nickname on self row stays "You".
        for bad in ["", "   ", "You", "you"] {
            let blankModel = DailyGameResultGraphsModelCall213.build(
                pack: pack, playerAnswers: answers, playerName: "You", coinSliders: pack.coinSliders,
                groupEntries: [makeEntry(id: 101, nick: bad)], selfGroupEntryId: 101, groupBoardStatus: .loaded
            )
            XCTAssertEqual(blankModel.playerName, "You", "Expected You for selfRow nickname '\(bad)'")
        }

        // No match (nil selfGroupEntryId or ID absent in entries) stays "You".
        let nilIdModel = DailyGameResultGraphsModelCall213.build(
            pack: pack, playerAnswers: answers, playerName: "You", coinSliders: pack.coinSliders,
            groupEntries: [makeEntry(id: 201, nick: "Mina")], selfGroupEntryId: nil, groupBoardStatus: .loaded
        )
        XCTAssertEqual(nilIdModel.playerName, "You")
        let missingIdModel = DailyGameResultGraphsModelCall213.build(
            pack: pack, playerAnswers: answers, playerName: "You", coinSliders: pack.coinSliders,
            groupEntries: [makeEntry(id: 201, nick: "Mina")], selfGroupEntryId: 999, groupBoardStatus: .loaded
        )
        XCTAssertEqual(missingIdModel.playerName, "You")

        // Non-loaded board statuses never resolve self name from stale entries.
        for status in [DailyGameResultGraphsGroupState15797.noGroup, .loading, .failed] {
            let nonLoaded = DailyGameResultGraphsModelCall213.build(
                pack: pack, playerAnswers: answers, playerName: "You", coinSliders: pack.coinSliders,
                groupEntries: [makeEntry(id: 101, nick: "Sora")], selfGroupEntryId: 101, groupBoardStatus: status
            )
            XCTAssertEqual(nonLoaded.playerName, "You", "Status \(status) must not resolve self label from group row")
        }

        // Same-name non-self entry is not duplicated once self label resolves to "Sora".
        let dedupModel = DailyGameResultGraphsModelCall213.build(
            pack: pack, playerAnswers: answers, playerName: "You", coinSliders: pack.coinSliders,
            groupEntries: [makeEntry(id: 101, nick: "Sora"), makeEntry(id: 201, nick: "Mina")],
            selfGroupEntryId: 101, groupBoardStatus: .loaded
        )
        XCTAssertEqual(dedupModel.series.filter { $0.name == "Sora" }.count, 1)
    }

    func testOutsideGroupFinisherStaysOutOfGroupGraphsWhileVisibleOnEveryoneToday() async throws {
        let edition = try Self.makeFixtureEdition()
        let pack = edition.pack
        let soraAnswers = [1, 0, 1, 1, 0, 1, 2, 1, 0, 2, 55, 42, 68, 71, 60]
        let minaAnswers = [0, 0, 1, 0, 1, 2, 2, 0, 1, 1, 60, 40, 70, 65, 58]
        let soraSteps = Self.stepTotals(pack: pack, answers: soraAnswers)
        let minaSteps = Self.stepTotals(pack: pack, answers: minaAnswers)
        let pureLuck = Self.stepTotals(pack: pack, answers: DailyGameWinChanceA9.coinEntry(for: pack).guesses.map { $0 ?? 0 })

        let soraOnly = [
            DailyGameGroupBoardEntry12619(
                entryId: 101, nickname: "Sora", answers: soraAnswers.map { Optional($0) },
                points: soraSteps.total, stepPoints: soraSteps.points, stepLabels: soraSteps.labels, totalTimeSeconds: 42
            )
        ]
        let soloModel = DailyGameResultGraphsModelCall213.build(
            pack: pack, playerAnswers: soraAnswers, playerName: "You", coinSliders: pack.coinSliders,
            groupEntries: soraOnly, selfGroupEntryId: 101, groupBoardStatus: .loaded
        )
        XCTAssertEqual(soloModel.playerName, "Sora")
        XCTAssertTrue(soloModel.showsAloneInGroupNote)
        XCTAssertFalse(soloModel.series.contains { $0.name == "Mina" })

        let pubBoard = DailyGamePublicBoardResponse12619(
            day: edition.day, editionCode: edition.editionCode,
            steps: [
                DailyGamePublicBoardStep12619(name: "Easy"),
                DailyGamePublicBoardStep12619(name: "Medium"),
                DailyGamePublicBoardStep12619(name: "Hard"),
            ],
            totalCount: 2, page: 1, pageSize: 20, totalPages: 1,
            entries: [
                DailyGamePublicBoardEntry12619(entryId: 201, rank: 1, nickname: "Mina", points: minaSteps.total, stepPoints: minaSteps.points, stepLabels: minaSteps.labels),
                DailyGamePublicBoardEntry12619(entryId: 101, rank: 2, nickname: "Sora", points: soraSteps.total, stepPoints: soraSteps.points, stepLabels: soraSteps.labels),
            ],
            me: DailyGamePublicBoardEntry12619(entryId: 101, rank: 2, nickname: "Sora", points: soraSteps.total),
            pureLuck: DailyGamePublicBoardPureLuck12619(rank: 3, points: pureLuck.total, stepPoints: pureLuck.points, stepLabels: pureLuck.labels)
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubBoard })
        await pubVM.load(day: edition.day, page: 1, entryId: 101)
        let pubOut = try await Self.render(
            ScrollView {
                DailyGamePublicBoardCard12619(
                    vm: pubVM, currentPlayerEntryId: 101, onPageChange: { _ in }, onRetry: {},
                    isToday: true, groupEntryIds: [101], playerScore: soraSteps.total
                ).padding(16)
            },
            size: CGSize(width: 390, height: 520),
            dynamicType: .large
        )
        let pubAX = DailyGameAXTreeCall227.collectScrollAwareStrings(in: pubOut.host).joined(separator: " | ")
        XCTAssertTrue(pubAX.contains("Sora") && pubAX.contains("Mina"))
        pubOut.window.isHidden = true
        pubOut.window.rootViewController = nil
    }

    // MARK: - Helpers

    private struct RenderOutput {
        let host: UIViewController
        let window: UIWindow
        let image: UIImage
    }

    private static func render<V: View>(
        _ view: V,
        size: CGSize,
        dynamicType: DynamicTypeSize
    ) async throws -> RenderOutput {
        let host = hostForMeasurement(view.environment(\.colorScheme, .light), at: dynamicType)
        let frame = CGRect(origin: .zero, size: size)
        host.view.frame = frame
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        try? await Task.sleep(nanoseconds: 250_000_000)
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        let img = UIGraphicsImageRenderer(size: size).image { _ in
            window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        return RenderOutput(host: host, window: window, image: img)
    }

    private static func recognizeText(in image: UIImage) throws -> String {
        guard let cg = image.cgImage else { return "" }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        let handler = VNImageRequestHandler(cgImage: cg, options: [:])
        try handler.perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " | ")
    }

    private static func stepTotals(pack: DailyGamePack12619, answers: [Int]) -> (total: Int, points: [Int], labels: [String]) {
        var total = 0
        var points: [Int] = []
        var labels: [String] = []
        for s in 0..<3 {
            let start = s * pack.perRound
            let end = min(start + pack.perRound, pack.cards.count)
            var stepPts = 0
            var right = 0
            var isTapStep = true
            for i in start..<end {
                let card = pack.cards[i]
                let guess = i < answers.count ? answers[i] : nil
                stepPts += DailyGameScoring12619.pointsFor(card, guess: guess)
                if DailyGameScoring12619.isTap(card) {
                    if let guess, DailyGameScoring12619.pointsFor(card, guess: guess) > 0 {
                        right += 1
                    }
                } else {
                    isTapStep = false
                }
            }
            total += stepPts
            points.append(stepPts)
            labels.append(isTapStep ? "\(right) of \(end - start)" : "\(stepPts)")
        }
        return (total, points, labels)
    }

    private static func makeFixtureEdition() throws -> DailyGameEdition12619 {
        let json = """
        {
          "day": "2026-12-20",
          "today_day": "2026-12-20",
          "is_today": true,
          "edition_code": "R548",
          "frozen_at": "2026-12-20T08:09:00Z",
          "pack": {
            "id": "2026-12-20",
            "code": "R548",
            "asOf": "Sun Dec 20, 12:09 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Pick higher or lower."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number."}
            ],
            "coinTaps": [0, 1, 0, 1, 0, 2, 1, 0, 3, 1, null, null, null, null, null],
            "coinSliders": [null, null, null, null, null, null, null, null, null, null, 50, 50, 50, 50, 50],
            "topics": ["Sports", "Stars", "Odd stuff"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"⚽","extras":["🥅"],"prompt":"Home side wins opener","short":"Opener","context":"Invented.","answer":24},
              {"id":"e2","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏀","extras":["🏟️"],"prompt":"Road team wins series","short":"Series","context":"Invented.","answer":62},
              {"id":"e3","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🛰️","extras":["🚀"],"prompt":"Launch occurs Friday","short":"Launch","context":"Invented.","answer":12},
              {"id":"e4","kind":"side","flavor":"side","ours":false,"topic":"Stars","emoji":"🎬","extras":["🏆"],"prompt":"Film opens above mark","short":"Film","context":"Invented.","answer":70},
              {"id":"e5","kind":"side","flavor":"side","ours":false,"topic":"Stars","emoji":"🎵","extras":["🎤"],"prompt":"Tour starts in June","short":"Tour","context":"Invented.","answer":74},
              {"id":"m1","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛳","extras":["🏆"],"prompt":"Player wins open","short":"Open","context":"Invented.","answer":15,"options":[7,15,28,42]},
              {"id":"m2","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"🏈","extras":["🏟️"],"prompt":"Seed one takes division","short":"Seed one","context":"Invented.","answer":32,"options":[11,18,26,32]},
              {"id":"m3","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"❄️","extras":["🌡️"],"prompt":"First snow before Friday","short":"Snow","context":"Invented.","answer":68,"options":[35,51,68,84]},
              {"id":"m4","kind":"four","flavor":"four","ours":false,"topic":"Stars","emoji":"📺","extras":["⭐"],"prompt":"Series tops chart","short":"Chart","context":"Invented.","answer":41,"options":[10,19,24,41]},
              {"id":"m5","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"🚆","extras":["🗺️"],"prompt":"Ridership exceeds target","short":"Transit","context":"Invented.","answer":21,"options":[9,21,36,52]},
              {"id":"h1","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏒","extras":["🥅"],"prompt":"Club reaches playoffs","short":"Playoffs","context":"Invented.","answer":64,"roastHigh":"Bullish.","roastLow":"Conservative."},
              {"id":"h2","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"⚡","extras":["🔋"],"prompt":"Grid share tops 12%","short":"Grid share","context":"Invented.","answer":38,"roastHigh":"Optimistic.","roastLow":"Cautious."},
              {"id":"h3","kind":"chance","flavor":"straight","ours":false,"topic":"Stars","emoji":"🎮","extras":["📀"],"prompt":"Game ships 10M copies","short":"Copies","context":"Invented.","answer":73,"roastHigh":"Confident.","roastLow":"Reserved."},
              {"id":"h4","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"⚾","extras":["🏟️"],"prompt":"Club repeats title","short":"Title","context":"Invented.","answer":77,"roastHigh":"Steady.","roastLow":"Longshot."},
              {"id":"h5","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🌧️","extras":["☔"],"prompt":"Rain measured Friday","short":"Rain","context":"Invented.","answer":81,"roastHigh":"Wet.","roastLow":"Dry."}
            ]
          }
        }
        """
        let data = try XCTUnwrap(json.data(using: .utf8))
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: data)
    }

    func testFreshSessionAutoSyncRestoredIdlessResolvesBothGraphsAndPreservesPriorExclusion548() async throws {
        let edition = try Self.makeFixtureEdition()
        let pack = edition.pack
        let soraAnswers: [Int?] = [1, 0, 1, 1, 0, 1, 2, 1, 0, 2, 55, 42, 68, 71, 60]
        let minaAnswers: [Int?] = [0, 0, 1, 0, 1, 2, 2, 0, 1, 1, 60, 40, 70, 65, 58]
        let soraSteps = Self.stepTotals(pack: pack, answers: soraAnswers.map { $0 ?? 0 })
        let minaSteps = Self.stepTotals(pack: pack, answers: minaAnswers.map { $0 ?? 0 })

        let soraEntry = DailyGameGroupBoardEntry12619(
            entryId: 101, nickname: "Sora", answers: soraAnswers,
            points: soraSteps.total, stepPoints: soraSteps.points, stepLabels: soraSteps.labels, totalTimeSeconds: 42
        )
        let minaEntry = DailyGameGroupBoardEntry12619(
            entryId: 201, nickname: "Mina", answers: minaAnswers,
            points: minaSteps.total, stepPoints: minaSteps.points, stepLabels: minaSteps.labels, totalTimeSeconds: 38
        )
        let pairBoard = DailyGameGroupBoardResponse12619(
            day: edition.day, editionCode: edition.editionCode, groupCode: "pair548a",
            entries: [soraEntry, minaEntry], entryId: 101, entryKey: "sora-k"
        )

        func makeVM(boardEntryId: Int?) async throws -> DailyGameViewModel12619 {
            let suite = "Call548FreshVM.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suite)!
            defaults.removePersistentDomain(forName: suite)
            let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: tracker,
                anonymousBackTomorrowRecorder: { _ in },
                runClockLoop: false,
                todayDayPT: edition.day
            )
            let payload = DailyGameAccountSyncBuilder15290.buildDailyPayload(
                pack: pack, dayPT: edition.day, answers: soraAnswers, stepTimes: [5, 6, 7],
                boardEntryId: boardEntryId, groupCode: "pair548a", source: "live"
            )
            var gameDict = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(payload)) as? [String: Any])
            gameDict["client_game_id"] = "web-daily-\(edition.day)"
            Call548AccountStub.payload = try JSONSerialization.data(withJSONObject: [
                "day_pt": edition.day, "daily_played": true, "daily_days_played": 2, "daily_streak": 2,
                "daily_game": gameDict,
            ])
            let cfg = URLSessionConfiguration.ephemeral
            cfg.protocolClasses = [Call548AccountStub.self]
            let api = APIClient(session: URLSession(configuration: cfg))
            let dt = try XCTUnwrap(ISO8601DateFormatter().date(from: "\(edition.day)T18:00:00Z"))
            await vm.refreshForPlayDoor(accountUserID: "user-548-fresh", date: dt, api: api)
            XCTAssertEqual(vm.phase, .finished)
            return vm
        }

        func renderStrings(_ view: DailyGameView12619) -> [String] {
            DailyGameAXTreeCall227.ensureAutomationEnabled()
            let bounds = CGRect(x: 0, y: 0, width: 390, height: 1800)
            let host = hostForMeasurement(NavigationStack { view }.environment(\.colorScheme, .light), at: .large)
            host.view.frame = bounds
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let win = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            win.frame = bounds
            win.rootViewController = host
            win.isHidden = false
            win.makeKeyAndVisible()
            defer { win.isHidden = true; win.rootViewController = nil }
            for _ in 0..<18 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.03))
            }
            return DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
        }

        // Case 1: Fresh restore (board_entry_id: nil) -> autoSyncFinishedBoard saves 101 (Sora).
        let store1 = DailyGameGroupStore12619(defaults: UserDefaults(suiteName: "Call548S1.\(UUID().uuidString)")!)
        store1.saveBoardName("Sora")
        let tracker1 = DailyGameReturnPing12619(defaults: UserDefaults(suiteName: "Call548T1.\(UUID().uuidString)")!, endpointURLProvider: { nil }, deliveryAllowed: { false })
        var submits1 = 0
        let sender1 = DailyGameBoardAutoSenderCall211(
            store: store1,
            tracker: tracker1,
            submitter: { _, _ in
                submits1 += 1
                return pairBoard
            },
            codeGenerator: { "pair548a" },
            playerNumberGenerator: { 4100 }
        )
        let vm1 = try await makeVM(boardEntryId: nil)
        let grpVM1 = DailyGameGroupBoardViewModel12619(loader: { _, _ in pairBoard })
        let pubVM1 = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
            DailyGamePublicBoardResponse12619(day: edition.day, editionCode: edition.editionCode, totalCount: 0, page: 1, totalPages: 1, entries: [])
        })
        await grpVM1.load(groupCode: "pair548a", day: edition.day)
        let sync1 = DailyGameAccountSyncController15290(store: DailyGameAccountSyncStore15290(defaults: UserDefaults(suiteName: "Call548Sync1.\(UUID().uuidString)")!))
        sync1.seedForTesting(state: .saved)
        let view1 = DailyGameView12619(
            vm: vm1, isSignedIn: true, accountUserId: "user-548-fresh", playerName: "Sora",
            groupCode: nil, groupBoardVM: grpVM1, groupStore: store1, publicBoardVM: pubVM1,
            accountSyncController: sync1, boardAutoSender: sender1, initialMoreDetailsExpanded15642: true
        )
        let strings1 = renderStrings(view1)
        XCTAssertEqual(submits1, 1, "Fresh restore with nil board_entry_id must auto-sync once")
        XCTAssertTrue(strings1.contains(DailyGameResultGraphsCopyCall213.pointsTitle), "Missing points graph title: \(strings1)")
        XCTAssertTrue(strings1.contains(DailyGameResultGraphsCopyCall213.winChanceTitle), "Missing win-chance graph title: \(strings1)")
        XCTAssertTrue(
            strings1.contains { $0.contains("Mina") && $0.contains("Sora") && $0.contains("Pure Luck") && !$0.contains("You") },
            "Fresh save legend must show Mina, Pure Luck, Sora without You: \(strings1)"
        )
        XCTAssertFalse(
            strings1.contains { $0.contains("Mina") && $0.contains("Sora") && $0.contains("You") },
            "Fresh save legend must never double-count self as You + Sora: \(strings1)"
        )

        // Case 2: Prior-account row PRESENT on board (entryId 99, "Prior") alongside peer (201, "Mina").
        // Cached same-group rejoin AND cached share preparation (0 new board submissions) must NEVER
        // promote retained entryId 99 to self or sync it to the new account.
        let priorAnswers: [Int?] = [0, 1, 0, 1, 1, 0, 1, 0, 1, 0, 50, 52, 48, 55, 45]
        let priorSteps = Self.stepTotals(pack: pack, answers: priorAnswers.map { $0 ?? 0 })
        let priorEntry = DailyGameGroupBoardEntry12619(
            entryId: 99, nickname: "Prior", answers: priorAnswers,
            points: priorSteps.total, stepPoints: priorSteps.points, stepLabels: priorSteps.labels, totalTimeSeconds: 41
        )
        let retainedBoard = DailyGameGroupBoardResponse12619(
            day: edition.day, editionCode: edition.editionCode, groupCode: "pair548a",
            entries: [priorEntry, minaEntry]
        )
        let store2 = DailyGameGroupStore12619(defaults: UserDefaults(suiteName: "Call548S2.\(UUID().uuidString)")!)
        store2.recordSubmitted(groupCode: "pair548a", dayPT: edition.day, nickname: "Prior", entryId: 99, entryKey: "prior-k")
        store2.saveKeptGroupCode("pair548a")
        store2.saveBoardName("Prior")
        let vm2 = try await makeVM(boardEntryId: nil)
        var cachedPostCalls = 0
        let grpVM2 = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in retainedBoard },
            submitter: { _, _ in
                cachedPostCalls += 1
                return retainedBoard
            }
        )
        await grpVM2.load(groupCode: "pair548a", day: edition.day)
        final class SyncCounter: @unchecked Sendable {
            private let lock = NSLock()
            private var value = 0
            func inc() { lock.lock(); value += 1; lock.unlock() }
            var count: Int { lock.lock(); defer { lock.unlock() }; return value }
        }
        let accountSyncPosts = SyncCounter()
        let dayForSync = edition.day
        let syncStore2 = DailyGameAccountSyncStore15290(defaults: UserDefaults(suiteName: "Call548Sync2.\(UUID().uuidString)")!)
        let sync2 = DailyGameAccountSyncController15290(
            store: syncStore2,
            saveHandler: { payload in
                accountSyncPosts.inc()
                return DailyGameSyncSaveResponse15290(
                    status: "saved",
                    game: DailyGameSyncedGame15290(
                        id: 777, gameKind: "daily", dayPt: dayForSync,
                        clientGameId: payload.clientGameId, editionCode: payload.editionCode,
                        boardEntryId: payload.boardEntryId, score: payload.score,
                        correctCount: payload.correctCount, cardsCount: payload.cardsCount,
                        avgMiss: payload.avgMiss, stepTimes: payload.stepTimes, completedAt: nil
                    )
                )
            }
        )
        sync2.seedForTesting(state: .saved)
        let view2 = DailyGameView12619(
            vm: vm2, isSignedIn: true, accountUserId: "user-548-fresh", playerName: nil,
            groupCode: "pair548a", groupBoardVM: grpVM2, groupStore: store2,
            publicBoardVM: DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                DailyGamePublicBoardResponse12619(day: edition.day, editionCode: edition.editionCode, totalCount: 0, page: 1, totalPages: 1, entries: [])
            }),
            accountSyncController: sync2, initialMoreDetailsExpanded15642: true
        )
        // Rejoin same group via cached path (0 new board submissions).
        let joinErr = await view2.joinFriendBoard(rawInput: "pair548a", pack: pack)
        XCTAssertNil(joinErr)
        // Share preparation with retained explicit name via cached path (0 new board submissions).
        await view2.runChallengeSend(usingName: "Prior", persistExplicitName: true)
        XCTAssertEqual(cachedPostCalls, 0, "Cached rejoin and share preparation must make zero new board submissions")
        XCTAssertEqual(accountSyncPosts.count, 0, "Cached rejoin and share preparation must never sync retained prior-account entryId 99")
        XCTAssertTrue(syncStore2.loadPending(userId: "user-548-fresh").isEmpty, "Retained prior-account entryId 99 must not be queued for account sync")
        XCTAssertNil(view2.resolvedResultGraphSelfEntryId15797(forPackId: edition.day), "Prior-account retained local ID 99 must stay excluded on graphs")
        let strings2 = renderStrings(view2)
        XCTAssertTrue(strings2.contains(DailyGameResultGraphsCopyCall213.pointsTitle), "Missing points graph title: \(strings2)")
        XCTAssertTrue(strings2.contains(DailyGameResultGraphsCopyCall213.winChanceTitle), "Missing win-chance graph title: \(strings2)")
        XCTAssertTrue(
            strings2.contains { $0.contains("Mina") && $0.contains("Prior") && $0.contains("You") && !$0.contains("Pure Luck") },
            "Prior-account row must remain distinct from You (3-player legend omits Pure Luck): \(strings2)"
        )
    }

    func testSecondGroupFreshAddWithRestoredFirstGroupIdDeduplicatesBothGraphs548() async throws {
        let edition = try Self.makeFixtureEdition()
        let pack = edition.pack
        let soraAnswers: [Int?] = [1, 0, 1, 1, 0, 1, 2, 1, 0, 2, 55, 42, 68, 71, 60]
        let minaAnswers: [Int?] = [0, 0, 1, 0, 1, 2, 2, 0, 1, 1, 60, 40, 70, 65, 58]
        let soraSteps = Self.stepTotals(pack: pack, answers: soraAnswers.map { $0 ?? 0 })
        let minaSteps = Self.stepTotals(pack: pack, answers: minaAnswers.map { $0 ?? 0 })

        let soraTarget = DailyGameGroupBoardEntry12619(
            entryId: 601, nickname: "Sora", answers: soraAnswers,
            points: soraSteps.total, stepPoints: soraSteps.points, stepLabels: soraSteps.labels, totalTimeSeconds: 42
        )
        let minaTarget = DailyGameGroupBoardEntry12619(
            entryId: 202, nickname: "Mina", answers: minaAnswers,
            points: minaSteps.total, stepPoints: minaSteps.points, stepLabels: minaSteps.labels, totalTimeSeconds: 39
        )
        let targetBeforePeer = DailyGameGroupBoardResponse12619(
            day: edition.day, editionCode: edition.editionCode, groupCode: "group548b",
            entries: [soraTarget], entryId: 601, entryKey: "sora-b"
        )
        let targetWithPeer = DailyGameGroupBoardResponse12619(
            day: edition.day, editionCode: edition.editionCode, groupCode: "group548b",
            entries: [soraTarget, minaTarget], entryId: 601, entryKey: "sora-b"
        )

        func findAddButton(in host: UIViewController) -> NSObject? {
            DailyGameAXTreeCall227.ensureAutomationEnabled()
            return DailyGameAXTreeCall227.element(identifiedBy: "dailyGame12619.groupBoard.addScore", in: host)
                ?? DailyGameAXTreeCall227.element(in: host) { $0 == DailyGameCopy12619.boardAddMyScoreCTA }
        }

        final class Counter: @unchecked Sendable {
            private let lock = NSLock()
            private var value = 0
            func inc() { lock.lock(); value += 1; lock.unlock() }
            var count: Int { lock.lock(); defer { lock.unlock() }; return value }
        }

        for metaGroup in [Optional("group548a"), nil] {
            let suite = "Call548G2.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suite)!
            defaults.removePersistentDomain(forName: suite)
            let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
            let vm = DailyGameViewModel12619(
                loader: { edition }, tracker: tracker, anonymousBackTomorrowRecorder: { _ in },
                runClockLoop: false, todayDayPT: edition.day
            )
            let payload = DailyGameAccountSyncBuilder15290.buildDailyPayload(
                pack: pack, dayPT: edition.day, answers: soraAnswers, stepTimes: [5, 6, 7],
                boardEntryId: 501, groupCode: metaGroup, source: "live"
            )
            var gameDict = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(payload)) as? [String: Any])
            gameDict["client_game_id"] = "web-daily-\(edition.day)"
            Call548AccountStub.payload = try JSONSerialization.data(withJSONObject: [
                "day_pt": edition.day, "daily_played": true, "daily_days_played": 2, "daily_streak": 2,
                "daily_game": gameDict,
            ])
            let cfg = URLSessionConfiguration.ephemeral
            cfg.protocolClasses = [Call548AccountStub.self]
            let api = APIClient(session: URLSession(configuration: cfg))
            let dt = try XCTUnwrap(ISO8601DateFormatter().date(from: "\(edition.day)T18:00:00Z"))
            await vm.refreshForPlayDoor(accountUserID: "user-548-g2", date: dt, api: api)
            XCTAssertEqual(vm.phase, .finished)

            let store = DailyGameGroupStore12619(defaults: UserDefaults(suiteName: "Call548G2S.\(UUID().uuidString)")!)
            store.saveBoardName("Sora")
            let targetPosts = Counter()
            let grpVM = DailyGameGroupBoardViewModel12619(
                loader: { _, _ in targetWithPeer },
                submitter: { _, _ in
                    targetPosts.inc()
                    return targetBeforePeer
                }
            )
            await grpVM.load(groupCode: "group548b", day: edition.day)
            let syncPosts = Counter()
            let syncStore = DailyGameAccountSyncStore15290(defaults: UserDefaults(suiteName: "Call548G2Sync.\(UUID().uuidString)")!)
            let dayForSync = edition.day
            let sync = DailyGameAccountSyncController15290(
                store: syncStore,
                saveHandler: { p in
                    syncPosts.inc()
                    return DailyGameSyncSaveResponse15290(
                        status: "saved",
                        game: DailyGameSyncedGame15290(
                            id: 888, gameKind: "daily", dayPt: dayForSync,
                            clientGameId: p.clientGameId, editionCode: p.editionCode,
                            boardEntryId: p.boardEntryId, score: p.score,
                            correctCount: p.correctCount, cardsCount: p.cardsCount,
                            avgMiss: p.avgMiss, stepTimes: p.stepTimes, completedAt: nil
                        )
                    )
                }
            )
            sync.seedForTesting(state: .saved)
            let autoSender = DailyGameBoardAutoSenderCall211(
                store: store,
                tracker: tracker,
                submitter: { _, _ in
                    targetPosts.inc()
                    return targetBeforePeer
                },
                codeGenerator: { "group548b" },
                playerNumberGenerator: { 4200 }
            )
            let view = DailyGameView12619(
                vm: vm, isSignedIn: true, accountUserId: "user-548-g2", playerName: "Sora",
                groupCode: "group548b", groupBoardVM: grpVM, groupStore: store,
                publicBoardVM: DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                    DailyGamePublicBoardResponse12619(day: edition.day, editionCode: edition.editionCode, totalCount: 0, page: 1, totalPages: 1, entries: [])
                }),
                accountSyncController: sync, boardAutoSender: autoSender, initialMoreDetailsExpanded15642: true
            )
            let bounds = CGRect(x: 0, y: 0, width: 390, height: 1800)
            let host = hostForMeasurement(NavigationStack { view }.environment(\.colorScheme, .light), at: .large)
            host.view.frame = bounds
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let win = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            win.frame = bounds
            win.rootViewController = host
            win.isHidden = false
            win.makeKeyAndVisible()
            defer { win.isHidden = true; win.rootViewController = nil }

            func pumpUntil(timeout: TimeInterval = 5, _ condition: () -> Bool) async -> Bool {
                let deadline = Date().addingTimeInterval(timeout)
                while Date() < deadline {
                    host.view.setNeedsLayout()
                    host.view.layoutIfNeeded()
                    if condition() { return true }
                    await Task.yield()
                    try? await Task.sleep(for: .milliseconds(40))
                }
                return condition()
            }

            let showedAddCTA = await pumpUntil {
                DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).contains(DailyGameCopy12619.boardAddMyScoreCTA)
            }
            XCTAssertTrue(showedAddCTA, "metaGroup=\(String(describing: metaGroup)): pendingJoinPanel add button CTA must appear for second group")
            var addBtn: NSObject?
            let foundAdd = await pumpUntil {
                addBtn = findAddButton(in: host)
                return addBtn != nil
            }
            XCTAssertTrue(foundAdd, "metaGroup=\(String(describing: metaGroup)): pendingJoinPanel add button must appear for second group")
            XCTAssertTrue(addBtn?.accessibilityActivate() ?? false)
            let posted = await pumpUntil { targetPosts.count == 1 }
            XCTAssertTrue(posted, "metaGroup=\(String(describing: metaGroup)): fresh add to second group must post once (submissionError=\(String(describing: grpVM.submissionError)))")
            XCTAssertEqual(targetPosts.count, 1, "metaGroup=\(String(describing: metaGroup)): fresh add to second group must post once")
            XCTAssertEqual(syncPosts.count, 0, "Fresh add to second group must not overwrite restored first-group boardEntryId 501 in account sync")
            XCTAssertTrue(syncStore.loadPending(userId: "user-548-g2").isEmpty)

            // Peer refresh on second group (601 + Mina 202).
            await grpVM.load(groupCode: "group548b", day: edition.day)
            let legendSettled = await pumpUntil {
                DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).contains {
                    $0.contains("Mina") && $0.contains("Sora") && $0.contains("Pure Luck") && !$0.contains("You")
                }
            }
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
            XCTAssertTrue(strings.contains(DailyGameResultGraphsCopyCall213.pointsTitle), "metaGroup=\(String(describing: metaGroup)): missing points graph title")
            XCTAssertTrue(strings.contains(DailyGameResultGraphsCopyCall213.winChanceTitle), "metaGroup=\(String(describing: metaGroup)): missing win-chance graph title")
            XCTAssertTrue(
                legendSettled,
                "metaGroup=\(String(describing: metaGroup)): second-group add legend must show Mina, Pure Luck, Sora without You: \(strings)"
            )
            XCTAssertFalse(
                strings.contains { $0.contains("Mina") && $0.contains("Sora") && $0.contains("You") },
                "metaGroup=\(String(describing: metaGroup)): second-group add legend must never double-count self as You + Sora: \(strings)"
            )
        }
    }

    func testInPlaceJoinUpdatesActiveGroupAndBothGraphLegends548() async throws {
        let edition = try Self.makeFixtureEdition()
        let pack = edition.pack
        let soraAnswers: [Int?] = [1, 0, 1, 1, 0, 1, 2, 1, 0, 2, 55, 42, 68, 71, 60]
        let minaAnswers: [Int?] = [0, 0, 1, 0, 1, 2, 2, 0, 1, 1, 60, 40, 70, 65, 58]
        let renAnswers: [Int?] = [1, 1, 0, 1, 0, 0, 2, 1, 1, 0, 48, 55, 62, 64, 53]
        let soraSteps = Self.stepTotals(pack: pack, answers: soraAnswers.map { $0 ?? 0 })
        let minaSteps = Self.stepTotals(pack: pack, answers: minaAnswers.map { $0 ?? 0 })
        let renSteps = Self.stepTotals(pack: pack, answers: renAnswers.map { $0 ?? 0 })

        func soraEntry(_ id: Int) -> DailyGameGroupBoardEntry12619 {
            DailyGameGroupBoardEntry12619(
                entryId: id, nickname: "Sora", answers: soraAnswers,
                points: soraSteps.total, stepPoints: soraSteps.points, stepLabels: soraSteps.labels, totalTimeSeconds: 42
            )
        }
        let minaPeer = DailyGameGroupBoardEntry12619(
            entryId: 202, nickname: "Mina", answers: minaAnswers,
            points: minaSteps.total, stepPoints: minaSteps.points, stepLabels: minaSteps.labels, totalTimeSeconds: 39
        )
        let renPeer = DailyGameGroupBoardEntry12619(
            entryId: 301, nickname: "Ren", answers: renAnswers,
            points: renSteps.total, stepPoints: renSteps.points, stepLabels: renSteps.labels, totalTimeSeconds: 37
        )

        final class BoardState: @unchecked Sendable {
            private let lock = NSLock()
            private var boards: [String: DailyGameGroupBoardResponse12619]
            var posts: [String] = []
            init(boards: [String: DailyGameGroupBoardResponse12619]) { self.boards = boards }
            func get(_ code: String) -> DailyGameGroupBoardResponse12619 {
                lock.lock(); defer { lock.unlock() }
                return boards[code]!
            }
            func set(_ code: String, _ resp: DailyGameGroupBoardResponse12619) {
                lock.lock(); defer { lock.unlock() }
                boards[code] = resp
            }
            func recordPost(_ code: String) {
                lock.lock(); defer { lock.unlock() }
                posts.append(code)
            }
        }

        func findTextField(in view: UIView) -> UITextField? {
            if let tf = view as? UITextField,
               tf.accessibilityIdentifier == "dailyGame12619.groupBoard.joinInput"
                || tf.placeholder == DailyGameCopy12619.boardJoinPlaceholder {
                return tf
            }
            for sub in view.subviews {
                if let found = findTextField(in: sub) { return found }
            }
            return nil
        }

        struct Scenario {
            let label: String
            let metaGroup: String
            let restoredEntryId: Int
            let routeGroup: String?
            let initialAddCode: String?
            let initialPeerName: String?
            let joinCode: String
            let joinSelfId: Int
            let joinPeer: DailyGameGroupBoardEntry12619
            let joinPeerName: String
            let forbiddenPeerName: String?
        }

        let scenarios: [Scenario] = [
            Scenario(
                label: "A_restored_route_B_join_A",
                metaGroup: "group548a",
                restoredEntryId: 501,
                routeGroup: "group548b",
                initialAddCode: "group548b",
                initialPeerName: "Mina",
                joinCode: "group548a",
                joinSelfId: 501,
                joinPeer: renPeer,
                joinPeerName: "Ren",
                forbiddenPeerName: "Mina"
            ),
            Scenario(
                label: "B_restored_route_A_join_B",
                metaGroup: "group548b",
                restoredEntryId: 502,
                routeGroup: "group548a",
                initialAddCode: "group548a",
                initialPeerName: "Ren",
                joinCode: "group548b",
                joinSelfId: 502,
                joinPeer: minaPeer,
                joinPeerName: "Mina",
                forbiddenPeerName: "Ren"
            ),
            Scenario(
                label: "A_restored_no_route_join_B",
                metaGroup: "group548a",
                restoredEntryId: 501,
                routeGroup: nil,
                initialAddCode: nil,
                initialPeerName: nil,
                joinCode: "group548b",
                joinSelfId: 601,
                joinPeer: minaPeer,
                joinPeerName: "Mina",
                forbiddenPeerName: "Ren"
            ),
        ]

        for sc in scenarios {
            let suite = "Call548Join.\(sc.label).\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suite)!
            defaults.removePersistentDomain(forName: suite)
            let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
            let vm = DailyGameViewModel12619(
                loader: { edition }, tracker: tracker, anonymousBackTomorrowRecorder: { _ in },
                runClockLoop: false, todayDayPT: edition.day
            )
            let payload = DailyGameAccountSyncBuilder15290.buildDailyPayload(
                pack: pack, dayPT: edition.day, answers: soraAnswers, stepTimes: [5, 6, 7],
                boardEntryId: sc.restoredEntryId, groupCode: sc.metaGroup, source: "live"
            )
            var gameDict = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(payload)) as? [String: Any])
            gameDict["client_game_id"] = "web-daily-\(edition.day)"
            Call548AccountStub.payload = try JSONSerialization.data(withJSONObject: [
                "day_pt": edition.day, "daily_played": true, "daily_days_played": 2, "daily_streak": 2,
                "daily_game": gameDict,
            ])
            let cfg = URLSessionConfiguration.ephemeral
            cfg.protocolClasses = [Call548AccountStub.self]
            let api = APIClient(session: URLSession(configuration: cfg))
            let dt = try XCTUnwrap(ISO8601DateFormatter().date(from: "\(edition.day)T18:00:00Z"))
            await vm.refreshForPlayDoor(accountUserID: "user-548-join", date: dt, api: api)
            XCTAssertEqual(vm.phase, .finished, sc.label)

            let boardA = DailyGameGroupBoardResponse12619(
                day: edition.day, editionCode: edition.editionCode, groupCode: "group548a",
                entries: sc.joinCode == "group548a" ? [soraEntry(sc.joinSelfId), renPeer] : [soraEntry(602), renPeer],
                entryId: sc.joinCode == "group548a" ? sc.joinSelfId : 602, entryKey: "sora-a"
            )
            let boardB = DailyGameGroupBoardResponse12619(
                day: edition.day, editionCode: edition.editionCode, groupCode: "group548b",
                entries: sc.joinCode == "group548b" ? [soraEntry(sc.joinSelfId), minaPeer] : [soraEntry(601), minaPeer],
                entryId: sc.joinCode == "group548b" ? sc.joinSelfId : 601, entryKey: "sora-b"
            )
            let boardState = BoardState(boards: ["group548a": boardA, "group548b": boardB])
            let grpVM = DailyGameGroupBoardViewModel12619(
                loader: { code, _ in boardState.get(code) },
                submitter: { code, _ in
                    boardState.recordPost(code)
                    return boardState.get(code)
                }
            )
            let store = DailyGameGroupStore12619(defaults: UserDefaults(suiteName: "Call548JoinS.\(sc.label).\(UUID().uuidString)")!)
            store.saveBoardName("Sora")
            let syncStore = DailyGameAccountSyncStore15290(defaults: UserDefaults(suiteName: "Call548JoinSync.\(sc.label).\(UUID().uuidString)")!)
            let sync = DailyGameAccountSyncController15290(store: syncStore)
            sync.seedForTesting(state: .saved)
            let autoSender = DailyGameBoardAutoSenderCall211(
                store: store,
                tracker: tracker,
                submitter: { code, _ in
                    boardState.recordPost(code)
                    return boardState.get(code)
                },
                codeGenerator: { sc.metaGroup },
                playerNumberGenerator: { 4300 }
            )
            if let route = sc.routeGroup {
                await grpVM.load(groupCode: route, day: edition.day)
            } else {
                await grpVM.load(groupCode: sc.metaGroup, day: edition.day)
            }

            let view = DailyGameView12619(
                vm: vm, isSignedIn: true, accountUserId: "user-548-join", playerName: "Sora",
                groupCode: sc.routeGroup, groupBoardVM: grpVM, groupStore: store,
                publicBoardVM: DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                    DailyGamePublicBoardResponse12619(day: edition.day, editionCode: edition.editionCode, totalCount: 0, page: 1, totalPages: 1, entries: [])
                }),
                accountSyncController: sync, boardAutoSender: autoSender, initialMoreDetailsExpanded15642: true
            )
            let bounds = CGRect(x: 0, y: 0, width: 390, height: 1800)
            let host = hostForMeasurement(NavigationStack { view }.environment(\.colorScheme, .light), at: .large)
            host.view.frame = bounds
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let win = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            win.frame = bounds
            win.rootViewController = host
            win.isHidden = false
            win.makeKeyAndVisible()
            defer { win.isHidden = true; win.rootViewController = nil }

            func pumpUntil(timeout: TimeInterval = 5, _ condition: () -> Bool) async -> Bool {
                let deadline = Date().addingTimeInterval(timeout)
                while Date() < deadline {
                    host.view.setNeedsLayout()
                    host.view.layoutIfNeeded()
                    if condition() { return true }
                    await Task.yield()
                    try? await Task.sleep(for: .milliseconds(40))
                }
                return condition()
            }

            DailyGameAXTreeCall227.ensureAutomationEnabled()
            if let initialCode = sc.initialAddCode, let initialPeer = sc.initialPeerName {
                var addBtn: NSObject?
                let foundAdd = await pumpUntil {
                    addBtn = DailyGameAXTreeCall227.element(identifiedBy: "dailyGame12619.groupBoard.addScore", in: host)
                        ?? DailyGameAXTreeCall227.element(in: host) { $0 == DailyGameCopy12619.boardAddMyScoreCTA }
                    return addBtn != nil
                }
                XCTAssertTrue(foundAdd, "\(sc.label): add button missing for \(initialCode)")
                XCTAssertTrue(addBtn?.accessibilityActivate() ?? false, sc.label)
                let added = await pumpUntil { boardState.posts.contains(initialCode) }
                XCTAssertTrue(added, "\(sc.label): expected post to \(initialCode)")
                let initialLegend = await pumpUntil {
                    DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).contains {
                        $0.contains(initialPeer) && $0.contains("Sora") && $0.contains("Pure Luck") && !$0.contains("You")
                    }
                }
                XCTAssertTrue(initialLegend, "\(sc.label): initial legend for \(initialCode) missing \(initialPeer)/Sora")
            }

            var joinField: UITextField?
            let foundField = await pumpUntil {
                joinField = findTextField(in: host.view)
                return joinField != nil
            }
            XCTAssertTrue(foundField, "\(sc.label): Join text field missing")
            guard let tf = joinField else { continue }
            tf.becomeFirstResponder()
            tf.text = ""
            tf.insertText(sc.joinCode)
            tf.sendActions(for: .editingChanged)
            _ = await pumpUntil(timeout: 0.4) { tf.text == sc.joinCode }

            var joinBtn: NSObject?
            let foundJoinBtn = await pumpUntil {
                joinBtn = DailyGameAXTreeCall227.element(identifiedBy: "dailyGame12619.groupBoard.joinSubmit", in: host)
                    ?? DailyGameAXTreeCall227.element(in: host) { $0 == DailyGameCopy12619.boardJoinCTA }
                return joinBtn != nil
            }
            XCTAssertTrue(foundJoinBtn, "\(sc.label): Join submit button missing")
            XCTAssertTrue(joinBtn?.accessibilityActivate() ?? false, sc.label)

            let joined = await pumpUntil {
                if case .loaded(let loaded) = grpVM.state {
                    return loaded.groupCode == sc.joinCode && boardState.posts.contains(sc.joinCode)
                }
                return false
            }
            XCTAssertTrue(joined, "\(sc.label): in-place Join did not load \(sc.joinCode)")

            let joinedLegend = await pumpUntil {
                let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
                let matchingLegends = strings.filter {
                    $0.contains(sc.joinPeerName) && $0.contains("Sora") && $0.contains("Pure Luck") && !$0.contains("You")
                }
                return matchingLegends.count >= 2 && !strings.contains("Loading group graphs.")
            }
            let stringsAfter = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
            XCTAssertTrue(stringsAfter.contains(DailyGameResultGraphsCopyCall213.pointsTitle), "\(sc.label): missing points title")
            XCTAssertTrue(stringsAfter.contains(DailyGameResultGraphsCopyCall213.winChanceTitle), "\(sc.label): missing win-chance title")
            XCTAssertFalse(stringsAfter.contains("Loading group graphs."), "\(sc.label): graphs stuck loading after in-place Join: \(stringsAfter)")
            XCTAssertTrue(joinedLegend, "\(sc.label): expected both legends to show \(sc.joinPeerName), Pure Luck, Sora without You: \(stringsAfter)")
            if let forbidden = sc.forbiddenPeerName {
                XCTAssertFalse(
                    stringsAfter.contains { $0.contains(forbidden) && $0.contains("Pure Luck") },
                    "\(sc.label): stale legend for \(forbidden) persisted after joining \(sc.joinCode): \(stringsAfter)"
                )
            }
        }
    }

    func testRefusedAndLateJoinNeverOverrideNewerLinkOrAccount548() async throws {
        let edition = try Self.makeFixtureEdition()
        let pack = edition.pack
        let soraAnswers: [Int?] = [1, 0, 1, 1, 0, 1, 2, 1, 0, 2, 55, 42, 68, 71, 60]
        let minaAnswers: [Int?] = [0, 0, 1, 0, 1, 2, 2, 0, 1, 1, 60, 40, 70, 65, 58]
        let renAnswers: [Int?] = [1, 1, 0, 1, 0, 0, 2, 1, 1, 0, 48, 55, 62, 64, 53]
        let kaiAnswers: [Int?] = [0, 1, 1, 0, 0, 2, 1, 0, 1, 2, 50, 44, 66, 61, 55]
        let soraSteps = Self.stepTotals(pack: pack, answers: soraAnswers.map { $0 ?? 0 })
        let minaSteps = Self.stepTotals(pack: pack, answers: minaAnswers.map { $0 ?? 0 })
        let renSteps = Self.stepTotals(pack: pack, answers: renAnswers.map { $0 ?? 0 })
        let kaiSteps = Self.stepTotals(pack: pack, answers: kaiAnswers.map { $0 ?? 0 })

        let soraEntry = { (id: Int) in
            DailyGameGroupBoardEntry12619(
                entryId: id, nickname: "Sora", answers: soraAnswers,
                points: soraSteps.total, stepPoints: soraSteps.points, stepLabels: soraSteps.labels, totalTimeSeconds: 42
            )
        }
        let minaPeer = DailyGameGroupBoardEntry12619(
            entryId: 202, nickname: "Mina", answers: minaAnswers,
            points: minaSteps.total, stepPoints: minaSteps.points, stepLabels: minaSteps.labels, totalTimeSeconds: 39
        )
        let renPeer = DailyGameGroupBoardEntry12619(
            entryId: 301, nickname: "Ren", answers: renAnswers,
            points: renSteps.total, stepPoints: renSteps.points, stepLabels: renSteps.labels, totalTimeSeconds: 37
        )
        let kaiPeer = DailyGameGroupBoardEntry12619(
            entryId: 401, nickname: "Kai", answers: kaiAnswers,
            points: kaiSteps.total, stepPoints: kaiSteps.points, stepLabels: kaiSteps.labels, totalTimeSeconds: 35
        )

        let boardA = DailyGameGroupBoardResponse12619(
            day: edition.day, editionCode: edition.editionCode, groupCode: "group548a",
            entries: [soraEntry(501), renPeer], entryId: 501, entryKey: "sora-a"
        )
        let boardB = DailyGameGroupBoardResponse12619(
            day: edition.day, editionCode: edition.editionCode, groupCode: "group548b",
            entries: [soraEntry(601), minaPeer], entryId: 601, entryKey: "sora-b"
        )
        let boardC = DailyGameGroupBoardResponse12619(
            day: edition.day, editionCode: edition.editionCode, groupCode: "group548c",
            entries: [soraEntry(701), kaiPeer], entryId: 701, entryKey: "sora-c"
        )
        let allBoards = ["group548a": boardA, "group548b": boardB, "group548c": boardC]

        final class JoinHostState: ObservableObject {
            @Published var routeGroup: String?
            @Published var accountUserId: String?
            @Published var isSignedIn: Bool
            init(routeGroup: String?, accountUserId: String?, isSignedIn: Bool = true) {
                self.routeGroup = routeGroup
                self.accountUserId = accountUserId
                self.isSignedIn = isSignedIn
            }
        }
        struct JoinWrapperView: View {
            @ObservedObject var hostState: JoinHostState
            let vm: DailyGameViewModel12619
            let grpVM: DailyGameGroupBoardViewModel12619
            let store: DailyGameGroupStore12619
            let pubVM: DailyGamePublicBoardViewModel12619
            let sync: DailyGameAccountSyncController15290
            let autoSender: DailyGameBoardAutoSenderCall211
            var body: some View {
                NavigationStack {
                    DailyGameView12619(
                        vm: vm,
                        isSignedIn: hostState.isSignedIn,
                        accountUserId: hostState.accountUserId,
                        playerName: "Sora",
                        groupCode: hostState.routeGroup,
                        groupBoardVM: grpVM,
                        groupStore: store,
                        publicBoardVM: pubVM,
                        accountSyncController: sync,
                        boardAutoSender: autoSender,
                        initialMoreDetailsExpanded15642: true
                    )
                }
            }
        }
        final class AsyncGate: @unchecked Sendable {
            private let lock = NSLock()
            private var entered = false
            private var released = false
            private var enterCont: CheckedContinuation<Void, Never>?
            private var releaseCont: CheckedContinuation<Void, Never>?
            func markEntered() {
                lock.lock(); entered = true; let c = enterCont; enterCont = nil; lock.unlock(); c?.resume()
            }
            func waitEntered() async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if entered { lock.unlock(); cont.resume() }
                    else { enterCont = cont; lock.unlock() }
                }
            }
            func release() {
                lock.lock(); released = true; let c = releaseCont; releaseCont = nil; lock.unlock(); c?.resume()
            }
            func waitRelease() async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if released { lock.unlock(); cont.resume() }
                    else { releaseCont = cont; lock.unlock() }
                }
            }
        }
        final class PostRecorder: @unchecked Sendable {
            private let lock = NSLock()
            private var items: [String] = []
            func append(_ s: String) { lock.lock(); items.append(s); lock.unlock() }
            func all() -> [String] { lock.lock(); defer { lock.unlock() }; return items }
        }

        func findTextField(in view: UIView) -> UITextField? {
            if let tf = view as? UITextField,
               tf.accessibilityIdentifier == "dailyGame12619.groupBoard.joinInput"
                || tf.placeholder == DailyGameCopy12619.boardJoinPlaceholder {
                return tf
            }
            for sub in view.subviews {
                if let found = findTextField(in: sub) { return found }
            }
            return nil
        }

        func makeVM() async throws -> DailyGameViewModel12619 {
            let suite = "Call548Late.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suite)!
            defaults.removePersistentDomain(forName: suite)
            let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
            let vm = DailyGameViewModel12619(
                loader: { edition }, tracker: tracker, anonymousBackTomorrowRecorder: { _ in },
                runClockLoop: false, todayDayPT: edition.day
            )
            let payload = DailyGameAccountSyncBuilder15290.buildDailyPayload(
                pack: pack, dayPT: edition.day, answers: soraAnswers, stepTimes: [5, 6, 7],
                boardEntryId: 501, groupCode: "group548a", source: "live"
            )
            var gameDict = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(payload)) as? [String: Any])
            gameDict["client_game_id"] = "web-daily-\(edition.day)"
            Call548AccountStub.payload = try JSONSerialization.data(withJSONObject: [
                "day_pt": edition.day, "daily_played": true, "daily_days_played": 2, "daily_streak": 2,
                "daily_game": gameDict,
            ])
            let cfg = URLSessionConfiguration.ephemeral
            cfg.protocolClasses = [Call548AccountStub.self]
            let api = APIClient(session: URLSession(configuration: cfg))
            let dt = try XCTUnwrap(ISO8601DateFormatter().date(from: "\(edition.day)T18:00:00Z"))
            await vm.refreshForPlayDoor(accountUserID: "user-548-late", date: dt, api: api)
            return vm
        }

        func submitJoin(in host: UIViewController, code: String) async throws {
            func pump(timeout: TimeInterval = 5, _ cond: () -> Bool) async -> Bool {
                let dl = Date().addingTimeInterval(timeout)
                while Date() < dl {
                    host.view.setNeedsLayout()
                    host.view.layoutIfNeeded()
                    if cond() { return true }
                    await Task.yield()
                    try? await Task.sleep(for: .milliseconds(40))
                }
                return cond()
            }
            var tf: UITextField?
            let gotTF = await pump { tf = findTextField(in: host.view); return tf != nil }
            XCTAssertTrue(gotTF, "Join text field missing")
            guard let field = tf else { return }
            field.becomeFirstResponder()
            field.text = ""
            field.insertText(code)
            field.sendActions(for: .editingChanged)
            _ = await pump(timeout: 0.4) { field.text == code }
            var btn: NSObject?
            let gotBtn = await pump {
                btn = DailyGameAXTreeCall227.element(identifiedBy: "dailyGame12619.groupBoard.joinSubmit", in: host)
                    ?? DailyGameAXTreeCall227.element(in: host) { $0 == DailyGameCopy12619.boardJoinCTA }
                return btn != nil
            }
            XCTAssertTrue(gotBtn, "Join submit button missing")
            XCTAssertTrue(btn?.accessibilityActivate() ?? false)
        }

        func mountHost(_ wrapper: JoinWrapperView) -> (UIViewController, UIWindow) {
            DailyGameAXTreeCall227.ensureAutomationEnabled()
            let bounds = CGRect(x: 0, y: 0, width: 390, height: 1800)
            let host = hostForMeasurement(wrapper.environment(\.colorScheme, .light), at: .large)
            host.view.frame = bounds
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let win = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            win.frame = bounds
            win.rootViewController = host
            win.isHidden = false
            win.makeKeyAndVisible()
            return (host, win)
        }

        func pumpUntil(_ host: UIViewController, timeout: TimeInterval = 5, _ cond: () -> Bool) async -> Bool {
            let dl = Date().addingTimeInterval(timeout)
            while Date() < dl {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                if cond() { return true }
                await Task.yield()
                try? await Task.sleep(for: .milliseconds(40))
            }
            return cond()
        }

        // Case 1: Refused Join (posted == false) must NEVER switch active selection or legends.
        do {
            let vm = try await makeVM()
            let store = DailyGameGroupStore12619(defaults: UserDefaults(suiteName: "Call548Ref.\(UUID().uuidString)")!)
            store.saveBoardName("Sora")
            store.saveKeptGroupCode("group548a")
            let tracker = DailyGameReturnPing12619(defaults: UserDefaults(suiteName: "Call548RefT.\(UUID().uuidString)")!, endpointURLProvider: { nil }, deliveryAllowed: { false })
            let grpVM = DailyGameGroupBoardViewModel12619(
                loader: { code, _ in allBoards[code]! },
                submitter: { _, _ in throw URLError(.badServerResponse) }
            )
            await grpVM.load(groupCode: "group548a", day: edition.day)
            let sync = DailyGameAccountSyncController15290(store: DailyGameAccountSyncStore15290(defaults: UserDefaults(suiteName: "Call548RefSy.\(UUID().uuidString)")!))
            sync.seedForTesting(state: .saved)
            let autoSender = DailyGameBoardAutoSenderCall211(store: store, tracker: tracker, submitter: { code, _ in allBoards[code]! }, codeGenerator: { "group548a" }, playerNumberGenerator: { 4401 })
            let hostState = JoinHostState(routeGroup: "group548a", accountUserId: "user-548-late")
            let (host, win) = mountHost(JoinWrapperView(
                hostState: hostState, vm: vm, grpVM: grpVM, store: store,
                pubVM: DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                    DailyGamePublicBoardResponse12619(day: edition.day, editionCode: edition.editionCode, totalCount: 0, page: 1, totalPages: 1, entries: [])
                }),
                sync: sync, autoSender: autoSender
            ))
            defer { win.isHidden = true; win.rootViewController = nil }

            let initialA = await pumpUntil(host) {
                DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).filter {
                    $0.contains("Ren") && $0.contains("Sora") && $0.contains("Pure Luck") && !$0.contains("You")
                }.count >= 2
            }
            XCTAssertTrue(initialA)

            try await submitJoin(in: host, code: "group548b")
            let showedError = await pumpUntil(host) { grpVM.submissionError != nil }
            XCTAssertTrue(showedError, "Refused Join must surface submission error")
            XCTAssertEqual(store.keptGroupCode, "group548a", "Refused Join must not overwrite keptGroupCode")
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
            XCTAssertEqual(
                strings.filter { $0.contains("Ren") && $0.contains("Sora") && $0.contains("Pure Luck") && !$0.contains("You") }.count,
                2,
                "Refused Join must keep both legends on group A (Ren, Pure Luck, Sora): \(strings)"
            )
            XCTAssertFalse(strings.contains { $0.contains("Mina") && $0.contains("Pure Luck") }, "Refused Join must never show refused group B legend")
        }

        // Case 2: Late Join reply arriving AFTER newer incoming link C must NEVER override link C (both legends stay on Kai/Sora).
        do {
            let vm = try await makeVM()
            let suiteLkS = "Call548Lk.\(UUID().uuidString)"
            let store = DailyGameGroupStore12619(defaults: UserDefaults(suiteName: suiteLkS)!)
            store.saveBoardName("Sora")
            let tracker = DailyGameReturnPing12619(defaults: UserDefaults(suiteName: "Call548LkT.\(UUID().uuidString)")!, endpointURLProvider: { nil }, deliveryAllowed: { false })
            let gateB = AsyncGate()
            let posts = PostRecorder()
            let grpVM = DailyGameGroupBoardViewModel12619(
                loader: { code, _ in allBoards[code]! },
                submitter: { code, _ in
                    posts.append(code)
                    if code == "group548b" {
                        gateB.markEntered()
                        await gateB.waitRelease()
                    }
                    return allBoards[code]!
                }
            )
            await grpVM.load(groupCode: "group548a", day: edition.day)
            let sync = DailyGameAccountSyncController15290(store: DailyGameAccountSyncStore15290(defaults: UserDefaults(suiteName: "Call548LkSy.\(UUID().uuidString)")!))
            sync.seedForTesting(state: .saved)
            let autoSender = DailyGameBoardAutoSenderCall211(store: store, tracker: tracker, submitter: { code, _ in allBoards[code]! }, codeGenerator: { "group548a" }, playerNumberGenerator: { 4402 })
            let hostState = JoinHostState(routeGroup: "group548a", accountUserId: "user-548-late")
            let (host, win) = mountHost(JoinWrapperView(
                hostState: hostState, vm: vm, grpVM: grpVM, store: store,
                pubVM: DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                    DailyGamePublicBoardResponse12619(day: edition.day, editionCode: edition.editionCode, totalCount: 0, page: 1, totalPages: 1, entries: [])
                }),
                sync: sync, autoSender: autoSender
            ))
            defer { win.isHidden = true; win.rootViewController = nil }

            try await submitJoin(in: host, code: "group548b")
            await gateB.waitEntered()
            // Incoming newer link C arrives while Join B is in flight.
            hostState.routeGroup = "group548c"
            await grpVM.load(groupCode: "group548c", day: edition.day)
            // Release late Join B reply.
            gateB.release()
            try? await Task.sleep(for: .milliseconds(250))

            let keptLinkCPending = await pumpUntil(host) {
                DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).filter {
                    $0.contains("Kai") && $0.contains("Sora") && $0.contains("You")
                }.count >= 2
            }
            let stringsPending = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
            XCTAssertTrue(keptLinkCPending, "Late Join B reply must never override newer incoming link C (pending C shows You, Sora, Kai): \(stringsPending)")
            XCTAssertFalse(stringsPending.contains { $0.contains("Mina") && $0.contains("Pure Luck") }, "Late Join B must not replace link C legend: \(stringsPending)")

            // Now add score to link C and refresh peers: both legends deduplicate to Kai, Pure Luck, Sora (no You, no Mina).
            var addBtnC: NSObject?
            let gotAddC = await pumpUntil(host) {
                addBtnC = DailyGameAXTreeCall227.element(identifiedBy: "dailyGame12619.groupBoard.addScore", in: host)
                    ?? DailyGameAXTreeCall227.element(in: host) { $0 == DailyGameCopy12619.boardAddMyScoreCTA }
                return addBtnC != nil
            }
            XCTAssertTrue(gotAddC, "Case 2: add button missing for link C")
            XCTAssertTrue(addBtnC?.accessibilityActivate() ?? false)
            _ = await pumpUntil(host) { posts.all().contains("group548c") }
            await grpVM.load(groupCode: "group548c", day: edition.day)
            let keptLinkC = await pumpUntil(host) {
                DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).filter {
                    $0.contains("Kai") && $0.contains("Sora") && $0.contains("Pure Luck") && !$0.contains("You")
                }.count >= 2
            }
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
            XCTAssertTrue(keptLinkC, "Case 2: after adding to link C, both legends must show Kai, Pure Luck, Sora without You: \(strings)")
            XCTAssertFalse(strings.contains { $0.contains("Mina") && $0.contains("Pure Luck") }, "Late Join B must not replace link C legend: \(strings)")
            let relaunchedC = DailyGameGroupStore12619(defaults: UserDefaults(suiteName: suiteLkS)!)
            XCTAssertEqual(relaunchedC.keptGroupCode, "group548c", "Case 2: relaunched store must keep newer link C")
        }

        // Case 2b: Reverse completion order — Join B completes FIRST (both legends show Mina/Sora),
        // THEN incoming link C arrives and overrides both legends to C after peer refresh.
        do {
            let vm = try await makeVM()
            let store = DailyGameGroupStore12619(defaults: UserDefaults(suiteName: "Call548Rev.\(UUID().uuidString)")!)
            store.saveBoardName("Sora")
            let tracker = DailyGameReturnPing12619(defaults: UserDefaults(suiteName: "Call548RevT.\(UUID().uuidString)")!, endpointURLProvider: { nil }, deliveryAllowed: { false })
            let postsRev = PostRecorder()
            let grpVM = DailyGameGroupBoardViewModel12619(
                loader: { code, _ in allBoards[code]! },
                submitter: { code, _ in
                    postsRev.append(code)
                    return allBoards[code]!
                }
            )
            await grpVM.load(groupCode: "group548a", day: edition.day)
            let sync = DailyGameAccountSyncController15290(store: DailyGameAccountSyncStore15290(defaults: UserDefaults(suiteName: "Call548RevSy.\(UUID().uuidString)")!))
            sync.seedForTesting(state: .saved)
            let autoSender = DailyGameBoardAutoSenderCall211(store: store, tracker: tracker, submitter: { code, _ in allBoards[code]! }, codeGenerator: { "group548a" }, playerNumberGenerator: { 4404 })
            let hostState = JoinHostState(routeGroup: "group548a", accountUserId: "user-548-late")
            let (host, win) = mountHost(JoinWrapperView(
                hostState: hostState, vm: vm, grpVM: grpVM, store: store,
                pubVM: DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                    DailyGamePublicBoardResponse12619(day: edition.day, editionCode: edition.editionCode, totalCount: 0, page: 1, totalPages: 1, entries: [])
                }),
                sync: sync, autoSender: autoSender
            ))
            defer { win.isHidden = true; win.rootViewController = nil }

            try await submitJoin(in: host, code: "group548b")
            let joinedB = await pumpUntil(host) {
                DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).filter {
                    $0.contains("Mina") && $0.contains("Sora") && $0.contains("Pure Luck") && !$0.contains("You")
                }.count >= 2
            }
            XCTAssertTrue(joinedB, "Reverse order: completed Join B must show Mina, Pure Luck, Sora on both legends")

            // Newer incoming link C arrives after Join B has already completed.
            hostState.routeGroup = "group548c"
            await grpVM.load(groupCode: "group548c", day: edition.day)
            let pendingC = await pumpUntil(host) {
                DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).filter {
                    $0.contains("Kai") && $0.contains("Sora") && $0.contains("You")
                }.count >= 2
            }
            XCTAssertTrue(pendingC, "Reverse order: newer link C before adding must show You, Sora, Kai (never Mina)")

            // Now add score to link C and refresh peers: both legends show Kai, Pure Luck, Sora.
            var addBtnRev: NSObject?
            let gotAddRev = await pumpUntil(host) {
                addBtnRev = DailyGameAXTreeCall227.element(identifiedBy: "dailyGame12619.groupBoard.addScore", in: host)
                    ?? DailyGameAXTreeCall227.element(in: host) { $0 == DailyGameCopy12619.boardAddMyScoreCTA }
                return addBtnRev != nil
            }
            XCTAssertTrue(gotAddRev, "Reverse order: add button missing for link C")
            XCTAssertTrue(addBtnRev?.accessibilityActivate() ?? false)
            _ = await pumpUntil(host) { postsRev.all().contains("group548c") }
            await grpVM.load(groupCode: "group548c", day: edition.day)
            let switchedC = await pumpUntil(host) {
                DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).filter {
                    $0.contains("Kai") && $0.contains("Sora") && $0.contains("Pure Luck") && !$0.contains("You")
                }.count >= 2
            }
            let stringsC = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
            XCTAssertTrue(switchedC, "Reverse order: newer link C after completed Join B must show Kai, Pure Luck, Sora on both legends: \(stringsC)")
            XCTAssertFalse(stringsC.contains { $0.contains("Mina") && $0.contains("Pure Luck") }, "Reverse order: stale Mina legend persisted after link C: \(stringsC)")
        }

        // Case 2c: Newer link targets the PENDING group B itself while typed Join B is in flight (both success and refusal).
        // Must NEVER roll back store.keptGroupCode to A; both legends must match B.
        for joinSucceeds in [true, false] {
            let vm = try await makeVM()
            let suiteSameS = "Call548Same.\(joinSucceeds).\(UUID().uuidString)"
            let store = DailyGameGroupStore12619(defaults: UserDefaults(suiteName: suiteSameS)!)
            store.saveBoardName("Sora")
            store.saveKeptGroupCode("group548a")
            let tracker = DailyGameReturnPing12619(defaults: UserDefaults(suiteName: "Call548SameT.\(joinSucceeds).\(UUID().uuidString)")!, endpointURLProvider: { nil }, deliveryAllowed: { false })
            let gateB = AsyncGate()
            let grpVM = DailyGameGroupBoardViewModel12619(
                loader: { code, _ in allBoards[code]! },
                submitter: { code, _ in
                    if code == "group548b" {
                        gateB.markEntered()
                        await gateB.waitRelease()
                        if !joinSucceeds {
                            throw URLError(.badServerResponse)
                        }
                    }
                    return allBoards[code]!
                }
            )
            await grpVM.load(groupCode: "group548a", day: edition.day)
            let sync = DailyGameAccountSyncController15290(store: DailyGameAccountSyncStore15290(defaults: UserDefaults(suiteName: "Call548SameSy.\(joinSucceeds).\(UUID().uuidString)")!))
            sync.seedForTesting(state: .saved)
            let autoSender = DailyGameBoardAutoSenderCall211(store: store, tracker: tracker, submitter: { code, _ in allBoards[code]! }, codeGenerator: { "group548a" }, playerNumberGenerator: { 4405 })
            let hostState = JoinHostState(routeGroup: "group548a", accountUserId: "user-548-late")
            let (host, win) = mountHost(JoinWrapperView(
                hostState: hostState, vm: vm, grpVM: grpVM, store: store,
                pubVM: DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                    DailyGamePublicBoardResponse12619(day: edition.day, editionCode: edition.editionCode, totalCount: 0, page: 1, totalPages: 1, entries: [])
                }),
                sync: sync, autoSender: autoSender
            ))
            defer { win.isHidden = true; win.rootViewController = nil }

            try await submitJoin(in: host, code: "group548b")
            await gateB.waitEntered()
            // Newer incoming link targets B itself while typed Join B is still in flight.
            hostState.routeGroup = "group548b"
            _ = await pumpUntil(host, timeout: 0.3) { store.keptGroupCode == "group548b" }
            XCTAssertEqual(store.keptGroupCode, "group548b", "joinSucceeds=\(joinSucceeds): newer link B must save B")

            // Release the older Join B with success or refusal.
            gateB.release()
            try? await Task.sleep(for: .milliseconds(300))

            XCTAssertEqual(store.keptGroupCode, "group548b", "joinSucceeds=\(joinSucceeds): stale Join B reply must NEVER roll back newer link B to A")
            let relaunchedB = DailyGameGroupStore12619(defaults: UserDefaults(suiteName: suiteSameS)!)
            XCTAssertEqual(relaunchedB.keptGroupCode, "group548b", "joinSucceeds=\(joinSucceeds): relaunched store must keep newer link B")
            let matchesB = await pumpUntil(host) {
                DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).filter {
                    $0.contains("Mina") && $0.contains("Sora") && !$0.contains("Ren")
                }.count >= 2
            }
            let stringsB = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
            XCTAssertTrue(matchesB, "joinSucceeds=\(joinSucceeds): both legends must stay on group B (Mina/Sora): \(stringsB)")
        }

        // Case 3: Late Join reply arriving AFTER account switch must NEVER override active selection,
        // NEVER persist group548b across relaunch (both prior A and prior nil, both success and refusal),
        // AND must immediately keep/restore both A legends without a manual refresh when route is A.
        for priorKept in [Optional("group548a"), nil] {
            for joinSucceeds in [true, false] {
                let vm = try await makeVM()
                let suiteAcS = "Call548Ac.\(priorKept ?? "nil").\(joinSucceeds).\(UUID().uuidString)"
                let acDefaults = UserDefaults(suiteName: suiteAcS)!
                acDefaults.removePersistentDomain(forName: suiteAcS)
                let store = DailyGameGroupStore12619(defaults: acDefaults)
                store.saveBoardName("Sora")
                store.saveKeptGroupCode(priorKept)
                let tracker = DailyGameReturnPing12619(defaults: UserDefaults(suiteName: "Call548AcT.\(UUID().uuidString)")!, endpointURLProvider: { nil }, deliveryAllowed: { false })
                let gateB = AsyncGate()
                let grpVM = DailyGameGroupBoardViewModel12619(
                    loader: { code, _ in allBoards[code]! },
                    submitter: { code, _ in
                        if code == "group548b" {
                            gateB.markEntered()
                            await gateB.waitRelease()
                            if !joinSucceeds {
                                throw URLError(.badServerResponse)
                            }
                        }
                        return allBoards[code]!
                    }
                )
                await grpVM.load(groupCode: "group548a", day: edition.day)
                let sync = DailyGameAccountSyncController15290(store: DailyGameAccountSyncStore15290(defaults: UserDefaults(suiteName: "Call548AcSy.\(UUID().uuidString)")!))
                sync.seedForTesting(state: .saved)
                let autoSender = DailyGameBoardAutoSenderCall211(store: store, tracker: tracker, submitter: { code, _ in allBoards[code]! }, codeGenerator: { "group548a" }, playerNumberGenerator: { 4403 })
                let hostState = JoinHostState(routeGroup: "group548a", accountUserId: "user-548-first")
                let (host, win) = mountHost(JoinWrapperView(
                    hostState: hostState, vm: vm, grpVM: grpVM, store: store,
                    pubVM: DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                        DailyGamePublicBoardResponse12619(day: edition.day, editionCode: edition.editionCode, totalCount: 0, page: 1, totalPages: 1, entries: [])
                    }),
                    sync: sync, autoSender: autoSender
                ))
                defer { win.isHidden = true; win.rootViewController = nil }

                _ = await pumpUntil(host, timeout: 0.2) { false }
                if priorKept == nil {
                    store.saveKeptGroupCode(nil)
                }
                XCTAssertEqual(store.keptGroupCode, priorKept, "prior=\(priorKept ?? "nil") succeed=\(joinSucceeds): keptGroupCode before Join B must equal priorKept")

                try await submitJoin(in: host, code: "group548b")
                await gateB.waitEntered()
                // Account switches while Join B is in flight (no newer link).
                hostState.accountUserId = "user-548-second"
                _ = await pumpUntil(host, timeout: 0.3) { false }
                gateB.release()
                try? await Task.sleep(for: .milliseconds(300))

                let label = "prior=\(priorKept ?? "nil") succeed=\(joinSucceeds)"
                XCTAssertEqual(store.keptGroupCode, priorKept, "\(label): stale Join B after account switch must restore priorKept")
                let relaunchedStore = DailyGameGroupStore12619(defaults: UserDefaults(suiteName: suiteAcS)!)
                XCTAssertEqual(relaunchedStore.keptGroupCode, priorKept, "\(label): relaunched store must never retain stale group548b")

                let restoredA = await pumpUntil(host) {
                    let s = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
                    return !s.contains("Loading group graphs.") && s.filter {
                        $0.contains("Ren") && $0.contains("Sora") && $0.contains("Pure Luck")
                    }.count >= 2
                }
                let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
                XCTAssertTrue(strings.contains(DailyGameResultGraphsCopyCall213.pointsTitle), "\(label): Missing points graph title after account switch: \(strings)")
                XCTAssertTrue(strings.contains(DailyGameResultGraphsCopyCall213.winChanceTitle), "\(label): Missing chance graph title after account switch: \(strings)")
                XCTAssertTrue(restoredA, "\(label): Late Join B after account switch must keep/restore both A legends without manual refresh: \(strings)")
                XCTAssertFalse(strings.contains { $0.contains("Mina") && $0.contains("Pure Luck") }, "\(label): Late Join B after account switch must not select group B: \(strings)")
            }
        }
    }

    // MARK: - 10. Cold restart while held + account switch during second await (Coordinator 7933817357 / Checker 7933313369)

    func testAccountSwitchDuringSecondAwaitAndColdRestartWhileHeldKeepActiveAndPersistedGroup548() async throws {
        final class JoinHostState: ObservableObject {
            @Published var routeGroup: String?
            @Published var accountUserId: String?
            init(routeGroup: String?, accountUserId: String?) {
                self.routeGroup = routeGroup
                self.accountUserId = accountUserId
            }
        }
        struct WrapperView: View {
            @ObservedObject var hostState: JoinHostState
            let vm: DailyGameViewModel12619
            let grpVM: DailyGameGroupBoardViewModel12619
            let store: DailyGameGroupStore12619
            let pubVM: DailyGamePublicBoardViewModel12619
            let sync: DailyGameAccountSyncController15290
            let autoSender: DailyGameBoardAutoSenderCall211
            var body: some View {
                NavigationStack {
                    DailyGameView12619(
                        vm: vm,
                        isSignedIn: true,
                        accountUserId: hostState.accountUserId,
                        playerName: "Sora",
                        groupCode: hostState.routeGroup,
                        groupBoardVM: grpVM,
                        groupStore: store,
                        publicBoardVM: pubVM,
                        accountSyncController: sync,
                        boardAutoSender: autoSender,
                        initialMoreDetailsExpanded15642: true
                    )
                }
            }
        }
        final class AsyncGate: @unchecked Sendable {
            private let lock = NSLock()
            private var entered = false
            private var released = false
            private var enterCont: CheckedContinuation<Void, Never>?
            private var releaseCont: CheckedContinuation<Void, Never>?
            func markEntered() {
                lock.lock(); entered = true; let c = enterCont; enterCont = nil; lock.unlock(); c?.resume()
            }
            func waitEntered() async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if entered { lock.unlock(); cont.resume() }
                    else { enterCont = cont; lock.unlock() }
                }
            }
            func release() {
                lock.lock(); released = true; let c = releaseCont; releaseCont = nil; lock.unlock(); c?.resume()
            }
            func waitRelease() async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if released { lock.unlock(); cont.resume() }
                    else { releaseCont = cont; lock.unlock() }
                }
            }
        }

        let edition = try Self.makeFixtureEdition()
        let pack = edition.pack
        let ownPicks = DailyGameScoring12619.submissionAnswers(pack: pack, answers: [0, 1, 64])
        let boardA = DailyGameGroupBoardResponse12619(
            day: edition.day, editionCode: edition.editionCode, groupCode: "group548a",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 11, nickname: "Ren", answers: [1, 0, 20], stepTimes: [5, 5, 5], points: 20, stepPoints: [10, 5, 5], totalTimeSeconds: 15),
                DailyGameGroupBoardEntry12619(entryId: 12, nickname: "Sora", answers: ownPicks, stepTimes: [5, 5, 5], points: 180, stepPoints: [60, 60, 60], totalTimeSeconds: 15),
            ]
        )
        let boardB = DailyGameGroupBoardResponse12619(
            day: edition.day, editionCode: edition.editionCode, groupCode: "group548b",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 21, nickname: "Mina", answers: [1, 0, 25], stepTimes: [6, 6, 6], points: 25, stepPoints: [10, 5, 10], totalTimeSeconds: 18),
                DailyGameGroupBoardEntry12619(entryId: 22, nickname: "Sora", answers: ownPicks, stepTimes: [6, 6, 6], points: 180, stepPoints: [60, 60, 60], totalTimeSeconds: 18),
            ]
        )
        let boardC = DailyGameGroupBoardResponse12619(
            day: edition.day, editionCode: edition.editionCode, groupCode: "group548c",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 31, nickname: "Kai", answers: [1, 0, 30], stepTimes: [4, 4, 4], points: 30, stepPoints: [10, 10, 10], totalTimeSeconds: 12),
                DailyGameGroupBoardEntry12619(entryId: 32, nickname: "Sora", answers: ownPicks, stepTimes: [4, 4, 4], points: 180, stepPoints: [60, 60, 60], totalTimeSeconds: 12),
            ]
        )
        let boards = ["group548a": boardA, "group548b": boardB, "group548c": boardC]

        func makeVM() async throws -> DailyGameViewModel12619 {
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: DailyGameReturnPing12619(defaults: UserDefaults(suiteName: "Call548S2T.\(UUID().uuidString)")!, endpointURLProvider: { nil }, deliveryAllowed: { false }),
                anonymousBackTomorrowRecorder: { _ in },
                runClockLoop: false
            )
            await vm.load(restoreSavedCompletion: false, expectedDayPT: edition.day)
            vm.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)
            return vm
        }
        func mount(_ wrapper: WrapperView) -> (UIViewController, UIWindow) {
            DailyGameAXTreeCall227.ensureAutomationEnabled()
            let bounds = CGRect(x: 0, y: 0, width: 390, height: 1800)
            let host = hostForMeasurement(wrapper.environment(\.colorScheme, .light), at: .large)
            host.view.frame = bounds
            let win = UIWindow(frame: bounds)
            win.rootViewController = host
            win.isHidden = false
            win.makeKeyAndVisible()
            return (host, win)
        }
        func pump(_ host: UIViewController, timeout: TimeInterval = 5, _ cond: () -> Bool) async -> Bool {
            let dl = Date().addingTimeInterval(timeout)
            while Date() < dl {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                if cond() { return true }
                await Task.yield()
                try? await Task.sleep(for: .milliseconds(40))
            }
            return cond()
        }
        func findTextField(in view: UIView) -> UITextField? {
            if let tf = view as? UITextField,
               tf.accessibilityIdentifier == "dailyGame12619.groupBoard.joinField"
                || tf.placeholder == DailyGameCopy12619.boardJoinPlaceholder {
                return tf
            }
            for sub in view.subviews {
                if let found = findTextField(in: sub) { return found }
            }
            return nil
        }
        func submitJoin(in host: UIViewController, code: String) async throws {
            var tf: UITextField?
            let gotTF = await pump(host) {
                tf = findTextField(in: host.view)
                return tf != nil
            }
            XCTAssertTrue(gotTF)
            guard let field = tf else { return }
            field.becomeFirstResponder()
            field.text = ""
            field.insertText(code)
            field.sendActions(for: .editingChanged)
            _ = await pump(host, timeout: 0.4) { field.text == code }
            var btn: NSObject?
            let gotBtn = await pump(host) {
                btn = DailyGameAXTreeCall227.element(identifiedBy: "dailyGame12619.groupBoard.joinSubmit", in: host)
                    ?? DailyGameAXTreeCall227.element(in: host) { $0 == DailyGameCopy12619.boardJoinCTA }
                return btn != nil
            }
            XCTAssertTrue(gotBtn)
            XCTAssertTrue(btn?.accessibilityActivate() ?? false)
        }

        // Case A: Cold restart while first Join B post is held — fresh store must NEVER contain group548b.
        for priorKept in [Optional("group548a"), nil] {
            let suite = "Call548Cold.\(priorKept ?? "nil").\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suite)!
            defaults.removePersistentDomain(forName: suite)
            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Sora")
            store.saveKeptGroupCode(priorKept)
            let gatePost = AsyncGate()
            let grpVM = DailyGameGroupBoardViewModel12619(
                loader: { code, _ in boards[code]! },
                submitter: { code, _ in
                    if code == "group548b" {
                        gatePost.markEntered()
                        await gatePost.waitRelease()
                    }
                    return boards[code]!
                }
            )
            let vm = try await makeVM()
            let sync = DailyGameAccountSyncController15290(store: DailyGameAccountSyncStore15290(defaults: UserDefaults(suiteName: "Call548ColdSy.\(UUID().uuidString)")!))
            sync.seedForTesting(state: .saved)
            let autoSender = DailyGameBoardAutoSenderCall211(
                store: store,
                tracker: DailyGameReturnPing12619(defaults: UserDefaults(suiteName: "Call548ColdT.\(UUID().uuidString)")!, endpointURLProvider: { nil }, deliveryAllowed: { false }),
                submitter: { code, _ in boards[code]! },
                codeGenerator: { "group548a" },
                playerNumberGenerator: { 4401 }
            )
            let hostState = JoinHostState(routeGroup: nil, accountUserId: "user-548-1")
            let (host, win) = mount(WrapperView(
                hostState: hostState, vm: vm, grpVM: grpVM, store: store,
                pubVM: DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                    DailyGamePublicBoardResponse12619(day: edition.day, editionCode: edition.editionCode, totalCount: 0, page: 1, totalPages: 1, entries: [])
                }),
                sync: sync, autoSender: autoSender
            ))
            defer { win.isHidden = true; win.rootViewController = nil }

            _ = await pump(host, timeout: 0.25) { false }
            if priorKept == nil {
                store.saveKeptGroupCode(nil)
            }
            XCTAssertEqual(store.keptGroupCode, priorKept, "prior=\(priorKept ?? "nil"): keptGroupCode before Join B must equal priorKept")

            try await submitJoin(in: host, code: "group548b")
            await gatePost.waitEntered()
            let freshDuringPost = DailyGameGroupStore12619(defaults: UserDefaults(suiteName: suite)!)
            XCTAssertEqual(freshDuringPost.keptGroupCode, priorKept, "prior=\(priorKept ?? "nil"): fresh store while Join B post is held must NOT persist group548b")
            gatePost.release()
            try? await Task.sleep(for: .milliseconds(250))
        }

        // Case B: Account switch during second await (groupBoardVM.load for B) with NO route and NO restored game.
        // Both persisted store AND active displayed legends must stay on A (never B).
        do {
            let suite = "Call548S2.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suite)!
            defaults.removePersistentDomain(forName: suite)
            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Sora")
            store.saveKeptGroupCode("group548a")
            store.recordSubmitted(groupCode: "group548a", dayPT: edition.day, nickname: "Sora", entryId: 12, entryKey: "k-a")
            store.recordSubmitted(groupCode: "group548b", dayPT: edition.day, nickname: "Sora", entryId: 22, entryKey: "k-b")
            let gateLoadB = AsyncGate()
            let grpVM = DailyGameGroupBoardViewModel12619(
                loader: { code, _ in
                    if code == "group548b" {
                        gateLoadB.markEntered()
                        await gateLoadB.waitRelease()
                    }
                    return boards[code]!
                },
                submitter: { code, _ in boards[code]! }
            )
            await grpVM.load(groupCode: "group548a", day: edition.day)
            let vm = try await makeVM()
            let sync = DailyGameAccountSyncController15290(store: DailyGameAccountSyncStore15290(defaults: UserDefaults(suiteName: "Call548S2Sy.\(UUID().uuidString)")!))
            sync.seedForTesting(state: .saved)
            let autoSender = DailyGameBoardAutoSenderCall211(
                store: store,
                tracker: DailyGameReturnPing12619(defaults: UserDefaults(suiteName: "Call548S2T.\(UUID().uuidString)")!, endpointURLProvider: { nil }, deliveryAllowed: { false }),
                submitter: { code, _ in boards[code]! },
                codeGenerator: { "group548a" },
                playerNumberGenerator: { 4402 }
            )
            let hostState = JoinHostState(routeGroup: nil, accountUserId: "user-548-first")
            let (host, win) = mount(WrapperView(
                hostState: hostState, vm: vm, grpVM: grpVM, store: store,
                pubVM: DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                    DailyGamePublicBoardResponse12619(day: edition.day, editionCode: edition.editionCode, totalCount: 0, page: 1, totalPages: 1, entries: [])
                }),
                sync: sync, autoSender: autoSender
            ))
            defer { win.isHidden = true; win.rootViewController = nil }

            try await submitJoin(in: host, code: "group548b")
            await gateLoadB.waitEntered()
            // Switch accounts during the second await (groupBoardVM.load for B).
            hostState.accountUserId = "user-548-second"
            _ = await pump(host, timeout: 0.25) { false }
            let freshDuringLoad = DailyGameGroupStore12619(defaults: UserDefaults(suiteName: suite)!)
            XCTAssertEqual(freshDuringLoad.keptGroupCode, "group548a", "Second await held: persisted store must remain on A")
            gateLoadB.release()
            try? await Task.sleep(for: .milliseconds(300))

            XCTAssertEqual(store.keptGroupCode, "group548a", "Second await account switch: store must remain on A")
            let relaunched = DailyGameGroupStore12619(defaults: UserDefaults(suiteName: suite)!)
            XCTAssertEqual(relaunched.keptGroupCode, "group548a", "Second await account switch: relaunched store must remain on A")
            let stayedOnA = await pump(host) {
                let s = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
                return s.filter { $0.contains("Ren") && $0.contains("Sora") && $0.contains("Pure Luck") }.count >= 2
            }
            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
            XCTAssertTrue(stayedOnA, "Second await account switch: active legends must stay on A (Ren/Sora/Pure Luck): \(strings)")
            XCTAssertFalse(strings.contains { $0.contains("Mina") && $0.contains("Pure Luck") }, "Second await account switch: active legends must NOT show B (Mina): \(strings)")
        }

        // Case C: Newer link C arriving during second await must be respected (not rolled back to A).
        do {
            let suite = "Call548S2C.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suite)!
            defaults.removePersistentDomain(forName: suite)
            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Sora")
            store.saveKeptGroupCode("group548a")
            store.recordSubmitted(groupCode: "group548a", dayPT: edition.day, nickname: "Sora", entryId: 12, entryKey: "k-a")
            store.recordSubmitted(groupCode: "group548b", dayPT: edition.day, nickname: "Sora", entryId: 22, entryKey: "k-b")
            let gateLoadB = AsyncGate()
            let grpVM = DailyGameGroupBoardViewModel12619(
                loader: { code, _ in
                    if code == "group548b" {
                        gateLoadB.markEntered()
                        await gateLoadB.waitRelease()
                    }
                    return boards[code]!
                },
                submitter: { code, _ in boards[code]! }
            )
            await grpVM.load(groupCode: "group548a", day: edition.day)
            let vm = try await makeVM()
            let sync = DailyGameAccountSyncController15290(store: DailyGameAccountSyncStore15290(defaults: UserDefaults(suiteName: "Call548S2CSy.\(UUID().uuidString)")!))
            sync.seedForTesting(state: .saved)
            let autoSender = DailyGameBoardAutoSenderCall211(
                store: store,
                tracker: DailyGameReturnPing12619(defaults: UserDefaults(suiteName: "Call548S2CT.\(UUID().uuidString)")!, endpointURLProvider: { nil }, deliveryAllowed: { false }),
                submitter: { code, _ in boards[code]! },
                codeGenerator: { "group548a" },
                playerNumberGenerator: { 4404 }
            )
            let hostState = JoinHostState(routeGroup: nil, accountUserId: "user-548-first")
            let (host, win) = mount(WrapperView(
                hostState: hostState, vm: vm, grpVM: grpVM, store: store,
                pubVM: DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                    DailyGamePublicBoardResponse12619(day: edition.day, editionCode: edition.editionCode, totalCount: 0, page: 1, totalPages: 1, entries: [])
                }),
                sync: sync, autoSender: autoSender
            ))
            defer { win.isHidden = true; win.rootViewController = nil }

            try await submitJoin(in: host, code: "group548b")
            await gateLoadB.waitEntered()
            hostState.routeGroup = "group548c"
            _ = await pump(host, timeout: 0.25) { false }
            gateLoadB.release()
            try? await Task.sleep(for: .milliseconds(300))

            XCTAssertEqual(store.keptGroupCode, "group548c", "Newer link C during second await must stay in store")
            let relaunched = DailyGameGroupStore12619(defaults: UserDefaults(suiteName: suite)!)
            XCTAssertEqual(relaunched.keptGroupCode, "group548c", "Newer link C during second await must survive relaunch")
        }
    }

    // MARK: - Checker 7980032692 regressions (`JOIN_TARGET_MISMATCH` & `SECOND_GROUP_SELF_MISSING`)

    func testSendChallengeAfterInPlaceJoinTargetsJoinedGroupNotRouteOrMeta548() async throws {
        let edition = try Self.makeFixtureEdition()
        let pack = edition.pack
        let soraAnswers: [Int?] = [1, 0, 1, 1, 0, 1, 2, 1, 0, 2, 55, 42, 68, 71, 60]
        let minaAnswers: [Int?] = [0, 0, 1, 0, 1, 2, 2, 0, 1, 1, 60, 40, 70, 65, 58]
        let renAnswers: [Int?] = [1, 1, 0, 1, 0, 0, 2, 1, 1, 0, 48, 55, 62, 64, 53]
        let soraSteps = Self.stepTotals(pack: pack, answers: soraAnswers.map { $0 ?? 0 })
        let minaSteps = Self.stepTotals(pack: pack, answers: minaAnswers.map { $0 ?? 0 })
        let renSteps = Self.stepTotals(pack: pack, answers: renAnswers.map { $0 ?? 0 })

        func soraEntry(_ id: Int) -> DailyGameGroupBoardEntry12619 {
            DailyGameGroupBoardEntry12619(
                entryId: id, nickname: "Sora", answers: soraAnswers,
                points: soraSteps.total, stepPoints: soraSteps.points, stepLabels: soraSteps.labels, totalTimeSeconds: 42
            )
        }
        let minaPeer = DailyGameGroupBoardEntry12619(
            entryId: 702, nickname: "Mina", answers: minaAnswers,
            points: minaSteps.total, stepPoints: minaSteps.points, stepLabels: minaSteps.labels, totalTimeSeconds: 38
        )
        let renPeer = DailyGameGroupBoardEntry12619(
            entryId: 703, nickname: "Ren", answers: renAnswers,
            points: renSteps.total, stepPoints: renSteps.points, stepLabels: renSteps.labels, totalTimeSeconds: 40
        )

        final class BoardRecorder: @unchecked Sendable {
            private let lock = NSLock()
            let boards: [String: DailyGameGroupBoardResponse12619]
            var posts: [String] = []
            var loads: [String] = []
            init(boards: [String: DailyGameGroupBoardResponse12619]) { self.boards = boards }
            func get(_ code: String) -> DailyGameGroupBoardResponse12619 { boards[code]! }
            func recordPost(_ code: String) { lock.lock(); posts.append(code); lock.unlock() }
            func recordLoad(_ code: String) { lock.lock(); loads.append(code); lock.unlock() }
            func snapshotPosts() -> [String] { lock.lock(); defer { lock.unlock() }; return posts }
            func snapshotLoads() -> [String] { lock.lock(); defer { lock.unlock() }; return loads }
        }

        struct Case548 {
            let label: String
            let metaGroup: String?
            let restoredEntryId: Int?
            let routeGroup: String?
            let joinCode: String
            let joinSelfId: Int
            let joinPeer: DailyGameGroupBoardEntry12619
        }

        let cases: [Case548] = [
            Case548(label: "A_restored_route_B_join_A", metaGroup: "group548a", restoredEntryId: 501, routeGroup: "group548b", joinCode: "group548a", joinSelfId: 501, joinPeer: renPeer),
            Case548(label: "B_restored_route_A_join_B", metaGroup: "group548b", restoredEntryId: 502, routeGroup: "group548a", joinCode: "group548b", joinSelfId: 502, joinPeer: minaPeer),
            Case548(label: "A_restored_no_route_join_B", metaGroup: "group548a", restoredEntryId: 501, routeGroup: nil, joinCode: "group548b", joinSelfId: 601, joinPeer: minaPeer),
            // Controls: matching route and no-route/no-restore.
            Case548(label: "control_matching_route_A", metaGroup: "group548a", restoredEntryId: 501, routeGroup: "group548a", joinCode: "group548a", joinSelfId: 501, joinPeer: renPeer),
            Case548(label: "control_no_route_no_restore_join_B", metaGroup: nil, restoredEntryId: nil, routeGroup: nil, joinCode: "group548b", joinSelfId: 601, joinPeer: minaPeer),
        ]

        for sc in cases {
            let suite = "Call548Send.\(sc.label).\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suite)!
            defaults.removePersistentDomain(forName: suite)
            let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
            let vm = DailyGameViewModel12619(
                loader: { edition }, tracker: tracker, anonymousBackTomorrowRecorder: { _ in },
                runClockLoop: false, todayDayPT: edition.day
            )
            let payload = DailyGameAccountSyncBuilder15290.buildDailyPayload(
                pack: pack, dayPT: edition.day, answers: soraAnswers, stepTimes: [5, 6, 7],
                boardEntryId: sc.restoredEntryId, groupCode: sc.metaGroup, source: "live"
            )
            var gameDict = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(payload)) as? [String: Any])
            gameDict["client_game_id"] = "web-daily-\(edition.day)"
            Call548AccountStub.payload = try JSONSerialization.data(withJSONObject: [
                "day_pt": edition.day, "daily_played": true, "daily_days_played": 2, "daily_streak": 2,
                "daily_game": gameDict,
            ])
            let cfg = URLSessionConfiguration.ephemeral
            cfg.protocolClasses = [Call548AccountStub.self]
            let api = APIClient(session: URLSession(configuration: cfg))
            let dt = try XCTUnwrap(ISO8601DateFormatter().date(from: "\(edition.day)T18:00:00Z"))
            await vm.refreshForPlayDoor(accountUserID: "user-548-send", date: dt, api: api)
            XCTAssertEqual(vm.phase, .finished, sc.label)

            let boardA = DailyGameGroupBoardResponse12619(
                day: edition.day, editionCode: edition.editionCode, groupCode: "group548a",
                entries: sc.joinCode == "group548a" ? [soraEntry(sc.joinSelfId), renPeer] : [soraEntry(602), renPeer],
                entryId: sc.joinCode == "group548a" ? sc.joinSelfId : 602, entryKey: "sora-a"
            )
            let boardB = DailyGameGroupBoardResponse12619(
                day: edition.day, editionCode: edition.editionCode, groupCode: "group548b",
                entries: sc.joinCode == "group548b" ? [soraEntry(sc.joinSelfId), minaPeer] : [soraEntry(601), minaPeer],
                entryId: sc.joinCode == "group548b" ? sc.joinSelfId : 601, entryKey: "sora-b"
            )
            let recorder = BoardRecorder(boards: ["group548a": boardA, "group548b": boardB])
            let grpVM = DailyGameGroupBoardViewModel12619(
                loader: { code, _ in recorder.recordLoad(code); return recorder.get(code) },
                submitter: { code, _ in recorder.recordPost(code); return recorder.get(code) }
            )
            let store = DailyGameGroupStore12619(defaults: UserDefaults(suiteName: "Call548SendS.\(sc.label).\(UUID().uuidString)")!)
            store.saveBoardName("Sora")
            let sync = DailyGameAccountSyncController15290(store: DailyGameAccountSyncStore15290(defaults: UserDefaults(suiteName: "Call548SendSy.\(sc.label).\(UUID().uuidString)")!))
            sync.seedForTesting(state: .saved)
            let autoSender = DailyGameBoardAutoSenderCall211(
                store: store, tracker: tracker,
                submitter: { code, _ in recorder.recordPost(code); return recorder.get(code) },
                codeGenerator: { sc.metaGroup ?? "group548a" },
                playerNumberGenerator: { 4301 }
            )
            if let route = sc.routeGroup {
                await grpVM.load(groupCode: route, day: edition.day)
            } else if let meta = sc.metaGroup {
                await grpVM.load(groupCode: meta, day: edition.day)
            }
            let view = DailyGameView12619(
                vm: vm, isSignedIn: true, accountUserId: "user-548-send", playerName: "Sora",
                groupCode: sc.routeGroup, groupBoardVM: grpVM, groupStore: store,
                publicBoardVM: DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                    DailyGamePublicBoardResponse12619(day: edition.day, editionCode: edition.editionCode, totalCount: 0, page: 1, totalPages: 1, entries: [])
                }),
                accountSyncController: sync, boardAutoSender: autoSender, initialMoreDetailsExpanded15642: true
            )
            let host = hostForMeasurement(NavigationStack { view }.environment(\.colorScheme, .light), at: .large)
            let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 1800))
            window.rootViewController = host
            window.makeKeyAndVisible()
            defer {
                host.presentedViewController?.dismiss(animated: false)
                window.isHidden = true
                window.rootViewController = nil
            }
            host.view.layoutIfNeeded()

            func findTF(in root: UIView) -> UITextField? {
                if let tf = root as? UITextField { return tf }
                for sub in root.subviews { if let f = findTF(in: sub) { return f } }
                return nil
            }
            func pumpUntil(timeout: TimeInterval = 2.0, _ pred: () -> Bool) async -> Bool {
                let deadline = Date().addingTimeInterval(timeout)
                while Date() < deadline {
                    host.view.layoutIfNeeded()
                    if pred() { return true }
                    await Task.yield()
                    try? await Task.sleep(for: .milliseconds(40))
                }
                host.view.layoutIfNeeded()
                return pred()
            }

            var joinField: UITextField?
            let foundJoinField = await pumpUntil { joinField = findTF(in: host.view); return joinField != nil }
            XCTAssertTrue(foundJoinField, sc.label)
            guard let tf = joinField else { continue }
            tf.becomeFirstResponder()
            tf.text = ""
            tf.insertText(sc.joinCode)
            tf.sendActions(for: .editingChanged)
            _ = await pumpUntil(timeout: 0.4) { tf.text == sc.joinCode }

            var joinBtn: NSObject?
            let foundJoinBtn = await pumpUntil {
                joinBtn = DailyGameAXTreeCall227.element(identifiedBy: "dailyGame12619.groupBoard.joinSubmit", in: host)
                    ?? DailyGameAXTreeCall227.element(in: host) { $0 == DailyGameCopy12619.boardJoinCTA }
                return joinBtn != nil
            }
            XCTAssertTrue(foundJoinBtn, sc.label)
            XCTAssertTrue(joinBtn?.accessibilityActivate() ?? false, sc.label)
            let joinSettled = await pumpUntil {
                if case .loaded(let loaded) = grpVM.state {
                    return loaded.groupCode == sc.joinCode && store.keptGroupCode == sc.joinCode
                }
                return false
            }
            XCTAssertTrue(joinSettled, "\(sc.label): Join did not settle on \(sc.joinCode)")

            let postsBeforeSend = recorder.snapshotPosts().count
            let loadsBeforeSend = recorder.snapshotLoads().count

            var sendBtn: NSObject?
            let foundSendBtn = await pumpUntil {
                sendBtn = DailyGameAXTreeCall227.element(identifiedBy: "dailyGame12619.challenge.send", in: host)
                    ?? DailyGameAXTreeCall227.element(in: host) { $0 == DailyGameCopy12619.challengeShareCTA }
                return sendBtn != nil
            }
            XCTAssertTrue(foundSendBtn, "\(sc.label): Send challenge button missing")
            XCTAssertTrue(sendBtn?.accessibilityActivate() ?? false, sc.label)

            _ = await pumpUntil(timeout: 0.8) {
                host.presentedViewController != nil
                    || recorder.snapshotPosts().count > postsBeforeSend
                    || recorder.snapshotLoads().count > loadsBeforeSend
            }
            host.presentedViewController?.dismiss(animated: false)

            XCTAssertEqual(store.keptGroupCode, sc.joinCode, "\(sc.label): keptGroupCode drifted away from joined group \(sc.joinCode)")
            let wrongPosts = recorder.snapshotPosts().dropFirst(postsBeforeSend).filter { $0 != sc.joinCode }
            let wrongLoads = recorder.snapshotLoads().dropFirst(loadsBeforeSend).filter { $0 != sc.joinCode }
            XCTAssertTrue(wrongPosts.isEmpty, "\(sc.label): Send challenge posted to wrong group(s): \(wrongPosts)")
            XCTAssertTrue(wrongLoads.isEmpty, "\(sc.label): Send challenge loaded wrong group(s): \(wrongLoads)")
            if case .loaded(let loaded) = grpVM.state {
                XCTAssertEqual(loaded.groupCode, sc.joinCode, "\(sc.label): Send challenge switched active board away from \(sc.joinCode)")
            } else {
                XCTFail("\(sc.label): expected .loaded board after Send challenge")
            }
        }
    }

    func testSecondGroupFreshAddKeepsBoardSelfAndWinnerAcrossAll16Permutations548() async throws {
        let edition = try Self.makeFixtureEdition()
        let pack = edition.pack
        let soraAnswers: [Int?] = [1, 0, 1, 1, 0, 1, 2, 1, 0, 2, 55, 42, 68, 71, 60]
        let peerAnswers: [Int?] = [0, 0, 1, 0, 1, 2, 2, 0, 1, 1, 60, 40, 70, 65, 58]
        let soraSteps = Self.stepTotals(pack: pack, answers: soraAnswers.map { $0 ?? 0 })
        let peerSteps = Self.stepTotals(pack: pack, answers: peerAnswers.map { $0 ?? 0 })

        final class SyncCapture: @unchecked Sendable {
            private let lock = NSLock()
            var count = 0
            func inc() { lock.lock(); count += 1; lock.unlock() }
            func get() -> Int { lock.lock(); defer { lock.unlock() }; return count }
        }

        let idPairs: [(first: Int, second: Int)] = [(101, 202), (202, 101)]
        let rowOrders = ["self_first", "peer_first"]
        let scoreOrders = [true, false] // selfWins
        let metaGroups: [String?] = ["group548a", nil]

        var tested = 0
        for (firstId, secondId) in idPairs {
            for rowOrder in rowOrders {
                for selfWins in scoreOrders {
                    for metaGroup in metaGroups {
                        tested += 1
                        let label = "f\(firstId)_s\(secondId)_\(rowOrder)_\(selfWins ? "win" : "lose")_m\(metaGroup ?? "nil")"
                        let soraPoints = selfWins ? max(soraSteps.total, peerSteps.total) + 10 : min(soraSteps.total, peerSteps.total) - 10
                        let peerPoints = selfWins ? min(soraSteps.total, peerSteps.total) : max(soraSteps.total, peerSteps.total) + 10
                        let selfRow = DailyGameGroupBoardEntry12619(
                            entryId: secondId, nickname: "Sora", answers: soraAnswers,
                            points: soraPoints, stepPoints: soraSteps.points, stepLabels: soraSteps.labels, totalTimeSeconds: 30
                        )
                        let peerRow = DailyGameGroupBoardEntry12619(
                            entryId: 303, nickname: "Mina", answers: peerAnswers,
                            points: peerPoints, stepPoints: peerSteps.points, stepLabels: peerSteps.labels, totalTimeSeconds: 35
                        )
                        let orderedEntries = rowOrder == "self_first" ? [selfRow, peerRow] : [peerRow, selfRow]
                        let secondBoard = DailyGameGroupBoardResponse12619(
                            day: edition.day, editionCode: edition.editionCode, groupCode: "group548b",
                            entries: orderedEntries, entryId: secondId, entryKey: "k-\(secondId)"
                        )

                        let defaults = UserDefaults(suiteName: "Call548G2P.\(label).\(UUID().uuidString)")!
                        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
                        let vm = DailyGameViewModel12619(
                            loader: { edition }, tracker: tracker, anonymousBackTomorrowRecorder: { _ in },
                            runClockLoop: false, todayDayPT: edition.day
                        )
                        let payload = DailyGameAccountSyncBuilder15290.buildDailyPayload(
                            pack: pack, dayPT: edition.day, answers: soraAnswers, stepTimes: [5, 6, 7],
                            boardEntryId: firstId, groupCode: metaGroup, source: "live"
                        )
                        var gameDict = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(payload)) as? [String: Any])
                        gameDict["client_game_id"] = "web-daily-\(edition.day)"
                        Call548AccountStub.payload = try JSONSerialization.data(withJSONObject: [
                            "day_pt": edition.day, "daily_played": true, "daily_days_played": 2, "daily_streak": 2,
                            "daily_game": gameDict,
                        ])
                        let cfg = URLSessionConfiguration.ephemeral
                        cfg.protocolClasses = [Call548AccountStub.self]
                        let api = APIClient(session: URLSession(configuration: cfg))
                        let dt = try XCTUnwrap(ISO8601DateFormatter().date(from: "\(edition.day)T18:00:00Z"))
                        await vm.refreshForPlayDoor(accountUserID: "user-548-perm", date: dt, api: api)
                        XCTAssertEqual(vm.restoredAccountGame?.boardEntryId, firstId, label)

                        let syncCapture = SyncCapture()
                        let syncStore = DailyGameAccountSyncStore15290(defaults: UserDefaults(suiteName: "Call548G2PSy.\(label).\(UUID().uuidString)")!)
                        let dayForSync = edition.day
                        let sync = DailyGameAccountSyncController15290(
                            store: syncStore,
                            saveHandler: { p in
                                syncCapture.inc()
                                return DailyGameSyncSaveResponse15290(
                                    status: "saved",
                                    game: DailyGameSyncedGame15290(
                                        id: 888, gameKind: "daily", dayPt: dayForSync,
                                        clientGameId: p.clientGameId, editionCode: p.editionCode,
                                        boardEntryId: p.boardEntryId, score: p.score,
                                        correctCount: p.correctCount, cardsCount: p.cardsCount,
                                        avgMiss: p.avgMiss, stepTimes: p.stepTimes, completedAt: nil
                                    )
                                )
                            }
                        )
                        sync.seedForTesting(state: .saved)
                        let crownDefaults = UserDefaults(suiteName: "Call548G2PCr.\(label).\(UUID().uuidString)")!
                        let crownSwitch = DailyGameWinnerCrownSwitch640A(
                            defaults: crownDefaults,
                            supportsAlternateIcons: { true },
                            isArtworkInstalled: { true },
                            currentIconName: { nil },
                            setIconName: { _ in }
                        )
                        let grpStore = DailyGameGroupStore12619(defaults: UserDefaults(suiteName: "Call548G2PS.\(label).\(UUID().uuidString)")!)
                        grpStore.saveBoardName("Sora")
                        let grpPosts = SyncCapture()
                        let grpVM = DailyGameGroupBoardViewModel12619(
                            loader: { _, _ in secondBoard },
                            submitter: { _, _ in grpPosts.inc(); return secondBoard },
                            snapshotStore: grpStore
                        )
                        let pubVM = DailyGamePublicBoardViewModel12619(
                            loader: { _, _, _, _ in
                                DailyGamePublicBoardResponse12619(day: edition.day, editionCode: edition.editionCode, totalCount: 0, page: 1, totalPages: 1, entries: [])
                            },
                            snapshotStore: grpStore
                        )
                        await grpVM.load(groupCode: "group548b", day: edition.day)

                        let view = DailyGameView12619(
                            vm: vm, isSignedIn: true, accountUserId: "user-548-perm", playerName: "Sora",
                            groupCode: "group548b", groupBoardVM: grpVM, groupStore: grpStore,
                            crownSwitch: crownSwitch, publicBoardVM: pubVM, accountSyncController: sync,
                            initialMoreDetailsExpanded15642: true
                        )
                        let bounds = CGRect(x: 0, y: 0, width: 390, height: 1800)
                        let host = hostForMeasurement(NavigationStack { view }.environment(\.colorScheme, .light), at: .large)
                        let win = UIWindow(frame: bounds)
                        win.rootViewController = host
                        win.makeKeyAndVisible()
                        defer { win.isHidden = true; win.rootViewController = nil }

                        func pumpUntil(timeout: TimeInterval = 3.0, _ cond: () -> Bool) async -> Bool {
                            let deadline = Date().addingTimeInterval(timeout)
                            while Date() < deadline {
                                host.view.layoutIfNeeded()
                                if cond() { return true }
                                await Task.yield()
                                try? await Task.sleep(for: .milliseconds(40))
                            }
                            host.view.layoutIfNeeded()
                            return cond()
                        }

                        var addBtn: NSObject?
                        let foundAddBtn = await pumpUntil {
                            addBtn = DailyGameAXTreeCall227.element(identifiedBy: "dailyGame12619.groupBoard.addMyScore", in: host)
                                ?? DailyGameAXTreeCall227.element(in: host) { $0 == DailyGameCopy12619.boardAddMyScoreCTA }
                            return addBtn != nil
                        }
                        XCTAssertTrue(foundAddBtn, "\(label): addMyScore button missing")
                        XCTAssertTrue(addBtn?.accessibilityActivate() ?? false, label)
                        let didPost = await pumpUntil { grpPosts.get() == 1 }
                        XCTAssertTrue(didPost, "\(label): fresh second-group add did not post")
                        XCTAssertEqual(syncCapture.get(), 0, "\(label): must NOT overwrite restored first-group receipt \(firstId)")
                        XCTAssertTrue(syncStore.loadPending(userId: "user-548-perm").isEmpty, label)

                        // Refresh second-group board and verify BOTH graphs, board self marker, and winner crown offer.
                        await grpVM.load(groupCode: "group548b", day: edition.day)
                        let settled = await pumpUntil {
                            let strs = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
                            let hasGraphs = strs.filter {
                                $0.contains("Mina") && $0.contains("Sora") && $0.contains("Pure Luck") && !$0.contains("You")
                            }.count >= 2
                            let hasCrown = strs.contains("Wear the crown on your Home Screen.")
                            return hasGraphs && (hasCrown == selfWins)
                        }
                        let strs = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
                        XCTAssertTrue(settled, "\(label): expected graphs settled and crownOffer=\(selfWins); strings=\(strs)")
                        let moreActionsCount = strs.filter { $0 == "More row actions" }.count
                        XCTAssertEqual(moreActionsCount, 1, "\(label): expected only peer Mina reportable (self Sora marked), got \(moreActionsCount)")
                        let hasCrown = strs.contains("Wear the crown on your Home Screen.")
                        XCTAssertEqual(hasCrown, selfWins, "\(label): crownOffer text expected \(selfWins)")
                    }
                }
            }
        }
        XCTAssertEqual(tested, 16)
    }
}

private nonisolated final class Call548AccountStub: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var payload = Data()
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let resp = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: resp, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Self.payload)
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
