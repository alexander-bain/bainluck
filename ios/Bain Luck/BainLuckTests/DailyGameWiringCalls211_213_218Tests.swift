import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGameWiringCalls211_213_218Tests: XCTestCase {
    private var createdSuiteNames: [String] = []

    override func tearDown() {
        for suite in createdSuiteNames {
            UserDefaults(suiteName: suite)?.removePersistentDomain(forName: suite)
        }
        createdSuiteNames.removeAll()
        super.tearDown()
    }

    private func loadServerBuiltEdition() throws -> DailyGameEdition12619 {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Fixtures", isDirectory: true)
            .appendingPathComponent("ServerBuilt", isDirectory: true)
            .appendingPathComponent("guess_today.json")
        let data = try Data(contentsOf: url)
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: data)
    }

    private func makeIsolatedStore() -> DailyGameGroupStore12619 {
        let suite = "WireCall211Group.\(UUID().uuidString)"
        createdSuiteNames.append(suite)
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return DailyGameGroupStore12619(defaults: defaults)
    }

    private func makeIsolatedTracker() -> DailyGameReturnPing12619 {
        let suite = "WireCall211Tracker.\(UUID().uuidString)"
        createdSuiteNames.append(suite)
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
    }

    private final class CounterBox: @unchecked Sendable {
        var packLoads = 0
        var submits = 0
        var groupLoads = 0
        var publicLoads = 0
        var postedEntries: [DailyGameGroupBoardEntry12619] = []
    }

    func testAppOpenCatchUpMakesZeroCallsWithoutSavedGameAndSubmitsOnceWhenSaved() async throws {
        let edition = try loadServerBuiltEdition()
        let dayPT = edition.day ?? edition.pack.id
        let store = makeIsolatedStore()
        let tracker = makeIsolatedTracker()
        let counts = CounterBox()

        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: { groupCode, submission in
                counts.submits += 1
                return DailyGameGroupBoardResponse12619(
                    day: submission.day ?? dayPT,
                    editionCode: edition.pack.code,
                    groupCode: groupCode,
                    entries: [
                        DailyGameGroupBoardEntry12619(
                            entryId: 912,
                            nickname: submission.nickname,
                            answers: submission.answers,
                            stepTimes: submission.stepTimes,
                            points: 210,
                            totalTimeSeconds: 38
                        )
                    ]
                )
            },
            codeGenerator: { "wire211code" },
            playerNumberGenerator: { 5150 }
        )

        let packLoader: DailyGameAppOpenCatchUpCall211.PackLoader = { _ in
            counts.packLoads += 1
            return edition
        }

        let noGame = await DailyGameAppOpenCatchUpCall211.runIfNeeded(
            dayPT: dayPT,
            store: store,
            tracker: tracker,
            sender: sender,
            packLoader: packLoader
        )
        XCTAssertEqual(noGame, .skippedNoSavedGame)
        XCTAssertEqual(counts.packLoads, 0)
        XCTAssertEqual(counts.submits, 0)

        let savedAnswers = DailyGameScoring12619.submissionAnswers(
            pack: edition.pack,
            answers: Array(repeating: 0, count: edition.pack.cards.count)
        )
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: dayPT,
                answers: savedAnswers.map { Optional($0) },
                timedOutIndices: [],
                stepTimes: [8, 12, 10]
            )
        )

        let firstOpen = await DailyGameAppOpenCatchUpCall211.runIfNeeded(
            dayPT: dayPT,
            store: store,
            tracker: tracker,
            sender: sender,
            packLoader: packLoader
        )
        XCTAssertEqual(firstOpen, .sent(groupCode: "wire211code", nickname: "Player 5150", entryId: 912))
        XCTAssertEqual(counts.packLoads, 1)
        XCTAssertEqual(counts.submits, 1)

        let secondOpen = await DailyGameAppOpenCatchUpCall211.runIfNeeded(
            dayPT: dayPT,
            store: store,
            tracker: tracker,
            sender: sender,
            packLoader: packLoader
        )
        XCTAssertEqual(secondOpen, .alreadySent(groupCode: "wire211code", nickname: "Player 5150"))
        XCTAssertEqual(counts.packLoads, 1)
        XCTAssertEqual(counts.submits, 1)
    }

    func testFinishPostsOnceReloadsBoardSecondLookMakesNoneAndCatchUpMakesNone() async throws {
        let edition = try loadServerBuiltEdition()
        let dayPT = edition.day ?? edition.pack.id
        let store = makeIsolatedStore()
        let tracker = makeIsolatedTracker()
        let counts = CounterBox()

        let answers = DailyGameScoring12619.submissionAnswers(
            pack: edition.pack,
            answers: Array(repeating: 0, count: edition.pack.cards.count)
        ).map { Optional($0) }

        let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        vm.seedForTesting(
            edition,
            startAtIndex: max(0, edition.pack.cards.count - 1),
            answers: answers,
            phase: .finished,
            backTomorrowChoice: .yes,
            postResultAsk: .done
        )

        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: dayPT,
                answers: answers,
                timedOutIndices: [],
                stepTimes: [8, 10, 12]
            )
        )

        let expectedPlayerTotal = vm.totalPoints
        let expectedPureLuckTotal = vm.pureLuckTotalPoints

        let sender = DailyGameBoardAutoSenderCall211(
            store: store,
            tracker: tracker,
            submitter: { groupCode, submission in
                counts.submits += 1
                let created = DailyGameGroupBoardEntry12619(
                    entryId: 940,
                    nickname: submission.nickname,
                    answers: submission.answers,
                    stepTimes: submission.stepTimes,
                    points: expectedPlayerTotal,
                    totalTimeSeconds: 30
                )
                counts.postedEntries = [created]
                return DailyGameGroupBoardResponse12619(
                    day: submission.day ?? dayPT,
                    editionCode: edition.pack.code,
                    groupCode: groupCode,
                    entries: counts.postedEntries
                )
            },
            codeGenerator: { "finishcode1" },
            playerNumberGenerator: { 7331 }
        )

        let groupVM = DailyGameGroupBoardViewModel12619(
            loader: { groupCode, _ in
                counts.groupLoads += 1
                return DailyGameGroupBoardResponse12619(
                    day: dayPT,
                    editionCode: edition.pack.code,
                    groupCode: groupCode,
                    entries: counts.postedEntries
                )
            },
            submitter: { _, _ in
                XCTFail("GroupViewModel submitter should not bypass shared DailyGameBoardAutoSenderCall211")
                return DailyGameGroupBoardResponse12619(
                    day: dayPT,
                    editionCode: edition.pack.code,
                    groupCode: "finishcode1",
                    entries: []
                )
            }
        )

        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, entryId in
            counts.publicLoads += 1
            let pubEntries = counts.postedEntries.map {
                DailyGamePublicBoardEntry12619(
                    entryId: $0.entryId,
                    rank: 1,
                    nickname: $0.nickname,
                    points: $0.points,
                    totalTimeSeconds: $0.totalTimeSeconds
                )
            }
            let meRow = pubEntries.first { $0.entryId == (entryId ?? -1) } ?? pubEntries.first
            return DailyGamePublicBoardResponse12619(
                day: dayPT,
                editionCode: edition.pack.code,
                totalCount: pubEntries.count,
                page: 1,
                pageSize: 20,
                totalPages: 1,
                entries: pubEntries,
                me: meRow,
                pureLuck: DailyGamePublicBoardPureLuck12619(points: expectedPureLuckTotal)
            )
        })

        let view = DailyGameView12619(
            vm: vm,
            isSignedIn: false,
            playerName: nil,
            groupBoardVM: groupVM,
            groupStore: store,
            publicBoardVM: pubVM,
            boardAutoSender: sender
        )

        await view.autoSyncFinishedBoard(pack: edition.pack)
        XCTAssertEqual(counts.submits, 1)
        XCTAssertEqual(counts.groupLoads, 1)
        XCTAssertEqual(counts.publicLoads, 1)
        XCTAssertEqual(groupVM.rankedRows.map(\.entry.nickname), ["Player 7331"])
        if case .loaded(let loadedPublic) = pubVM.state {
            XCTAssertEqual(loadedPublic.entries.map(\.nickname), ["Player 7331"])
            XCTAssertEqual(loadedPublic.me?.entryId, 940)
            XCTAssertEqual(loadedPublic.pureLuck?.points, vm.pureLuckTotalPoints)
        } else {
            XCTFail("Expected loaded public board right after solo finish")
        }

        // Second look at the result makes zero additional submissions.
        await view.autoSyncFinishedBoard(pack: edition.pack)
        XCTAssertEqual(counts.submits, 1)

        // Startup catch-up after an already-sent game makes zero pack loads and zero submits.
        let catchUp = await DailyGameAppOpenCatchUpCall211.runIfNeeded(
            dayPT: dayPT,
            store: store,
            tracker: tracker,
            sender: sender,
            packLoader: { _ in
                counts.packLoads += 1
                return edition
            }
        )
        XCTAssertEqual(catchUp, .alreadySent(groupCode: "finishcode1", nickname: "Player 7331"))
        XCTAssertEqual(counts.packLoads, 0)
        XCTAssertEqual(counts.submits, 1)
    }

    func testPublicBoardDecodesAndRendersPureLuckRowWithRandomPillAndNoRankNumber() throws {
        let json = """
        {
          "day": "2026-12-08",
          "edition_code": "4M",
          "steps": [{"name": "Easy"}, {"name": "Medium"}, {"name": "Hard"}],
          "total_count": 2,
          "page": 1,
          "page_size": 20,
          "total_pages": 1,
          "entries": [
            {"entry_id": 101, "rank": 1, "nickname": "Maya", "points": 165, "step_points": [50, 50, 65], "step_labels": ["5 of 5", "5 of 5", "65 pts"], "total_time_seconds": 40},
            {"entry_id": 102, "rank": 2, "nickname": "Devon", "points": 95, "step_points": [30, 30, 35], "step_labels": ["3 of 5", "3 of 5", "35 pts"], "total_time_seconds": 44}
          ],
          "me": {"entry_id": 102, "rank": 2, "nickname": "Devon", "points": 95, "step_points": [30, 30, 35], "step_labels": ["3 of 5", "3 of 5", "35 pts"], "total_time_seconds": 44},
          "pure_luck": {
            "nickname": "Pure Luck",
            "is_pure_luck": true,
            "rank": 2,
            "points": 124,
            "step_points": [40, 50, 34],
            "step_labels": ["4 of 5", "2 of 5", "34 pts"],
            "total_time_seconds": 0
          }
        }
        """
        let decoded = try JSONDecoder().decode(
            DailyGamePublicBoardResponse12619.self,
            from: XCTUnwrap(json.data(using: .utf8))
        )
        let rows = DailyGamePublicBoardLogic12619.mergedDisplayRows(
            entries: decoded.entries,
            pureLuck: decoded.pureLuck,
            page: decoded.page,
            totalPages: decoded.totalPages
        )
        XCTAssertEqual(rows.count, 3)
        if case .pureLuck(let row) = rows[1] {
            XCTAssertEqual(row.points, 124)
            XCTAssertEqual(row.nickname, "Pure Luck")
        } else {
            XCTFail("Expected Pure Luck inserted in score order at index 1 (between 165 and 95)")
        }

        let loadedVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in decoded })
        let exp = expectation(description: "publicBoardLoaded")
        Task {
            await loadedVM.load(day: "2026-12-08", page: 1, entryId: 102)
            exp.fulfill()
        }
        wait(for: [exp], timeout: 2.0)

        #if canImport(UIKit)
        let boardView = DailyGamePublicBoardCard12619(
            vm: loadedVM,
            currentPlayerEntryId: 102,
            onPageChange: { _ in },
            onRetry: {}
        )
        .frame(width: 390)
        .padding(8)
        .background(DS.surface)
        let boardRendered = try Self.captureHostedScrollView(boardView, width: 390, height: 640)
        _ = try XCTUnwrap(boardRendered.image.cgImage)
        let ocr = boardRendered.strings.joined(separator: " ")
        XCTAssertTrue(ocr.contains("Pure Luck"), "Missing Pure Luck row: \(ocr)")
        XCTAssertTrue(ocr.contains("Random"), "Missing Random pill: \(ocr)")
        XCTAssertTrue(ocr.contains("124 points"), "Missing Pure Luck points: \(ocr)")
        XCTAssertFalse(ocr.contains("House"), "Unexpected House pill: \(ocr)")
        XCTAssertTrue(ocr.contains("Maya") && ocr.contains("#1") && ocr.contains("You") && ocr.contains("#2"), "Human rows keep rank numbers: \(ocr)")
        #endif
    }

    func testExportThree390ptScreenshotsWhenRequested() throws {
        let edition = try loadServerBuiltEdition()
        let dayPT = edition.day ?? edition.pack.id
        let store = makeIsolatedStore()
        store.saveBoardName("Taylor")
        store.saveKeptGroupCode("wireview123")

        let answers = DailyGameScoring12619.submissionAnswers(
            pack: edition.pack,
            answers: Array(repeating: 0, count: edition.pack.cards.count)
        ).map { Optional($0) }
        let playerTotal = DailyGameWinChanceA9.totalPoints(pack: edition.pack, guesses: answers)
        let pureLuckPoints = DailyGameWinChanceA9.totalPoints(
            pack: edition.pack,
            guesses: DailyGameWinChanceA9.coinEntry(for: edition.pack).guesses
        )

        let pubResponse = DailyGamePublicBoardResponse12619(
            day: dayPT,
            editionCode: edition.pack.code,
            totalCount: 2,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [
                DailyGamePublicBoardEntry12619(
                    entryId: 901,
                    rank: 1,
                    nickname: "Taylor",
                    points: playerTotal,
                    totalTimeSeconds: 42
                ),
                DailyGamePublicBoardEntry12619(
                    entryId: 902,
                    rank: 2,
                    nickname: "Maya",
                    points: max(20, playerTotal - 25),
                    totalTimeSeconds: 51
                ),
            ],
            me: DailyGamePublicBoardEntry12619(
                entryId: 901,
                rank: 1,
                nickname: "Taylor",
                points: playerTotal,
                totalTimeSeconds: 42
            ),
            pureLuck: DailyGamePublicBoardPureLuck12619(
                nickname: "Pure Luck",
                isPureLuck: true,
                rank: 2,
                points: pureLuckPoints
            )
        )
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubResponse })
        let groupBoard = DailyGameGroupBoardResponse12619(
            day: dayPT,
            editionCode: edition.pack.code,
            groupCode: "wireview123",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 901, nickname: "Taylor", points: playerTotal, totalTimeSeconds: 42),
            ]
        )
        let groupVM = DailyGameGroupBoardViewModel12619(
            loader: { _, _ in groupBoard },
            submitter: { _, _ in groupBoard }
        )
        let preloadExp = expectation(description: "preloadBoards")
        Task {
            await pubVM.load(day: dayPT, page: 1, entryId: 901)
            await groupVM.load(groupCode: "wireview123", day: dayPT)
            preloadExp.fulfill()
        }
        wait(for: [preloadExp], timeout: 2.0)

        let outDir: URL? = {
            if let path = ProcessInfo.processInfo.environment["SPEED_EXPORT_15108_DIR"], !path.isEmpty {
                return URL(fileURLWithPath: path, isDirectory: true)
            }
            return nil
        }()
        if let outDir {
            try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
        }

        // 1. Finished result screen with Pure Luck "Random" row + both graphs.
        let finishedVM = DailyGameViewModel12619(runClockLoop: false)
        finishedVM.seedForTesting(
            edition,
            startAtIndex: max(0, edition.pack.cards.count - 1),
            answers: answers,
            phase: .finished,
            backTomorrowChoice: .yes,
            postResultAsk: .done
        )
        let finishedView = NavigationStack {
            DailyGameView12619(
                vm: finishedVM,
                isSignedIn: false,
                playerName: "Taylor",
                groupBoardVM: groupVM,
                groupStore: store,
                publicBoardVM: pubVM,
                initialMoreDetailsExpanded15642: true
            )
        }

        // 2. Screen after Easy with both graphs so far open.
        let afterEasyVM = DailyGameViewModel12619(runClockLoop: false)
        afterEasyVM.seedForTesting(
            edition,
            startAtIndex: 4,
            answers: Array(answers.prefix(5)) + Array(repeating: nil, count: max(0, edition.pack.cards.count - 5)),
            phase: .stepComplete(0)
        )
        let afterEasyView = NavigationStack {
            DailyGameView12619(
                vm: afterEasyVM,
                isSignedIn: false,
                playerName: "Taylor",
                groupBoardVM: groupVM,
                groupStore: store,
                publicBoardVM: pubVM
            )
        }

        // 3. Card 6 in play with graphs opened from the scores bar.
        let inPlayVM = DailyGameViewModel12619(runClockLoop: false)
        inPlayVM.seedForTesting(
            edition,
            startAtIndex: 5,
            answers: Array(answers.prefix(5)) + Array(repeating: nil, count: max(0, edition.pack.cards.count - 5)),
            phase: .playingCard
        )
        let inPlayView = NavigationStack {
            DailyGameView12619(
                vm: inPlayVM,
                isSignedIn: false,
                playerName: "Taylor",
                groupBoardVM: groupVM,
                groupStore: store,
                publicBoardVM: pubVM,
                initialShowInPlayGraphsCall218: true
            )
        }

        #if canImport(UIKit)
        let resultRendered = try Self.captureHostedScrollView(finishedView, width: 390, height: 844)
        let resultImg = resultRendered.image
        let resultOcr = resultRendered.strings.joined(separator: " ")
        XCTAssertTrue(resultOcr.contains("Points, card by card"), "Result missing points graph: \(resultOcr)")
        XCTAssertTrue(resultOcr.contains("Chance of winning, card by card"), "Result missing chance graph: \(resultOcr)")
        XCTAssertTrue(resultOcr.contains("Pure Luck") && resultOcr.contains("Random"), "Result missing Pure Luck Random row: \(resultOcr)")

        let easyRendered = try Self.captureHostedScrollView(afterEasyView, width: 390, height: 844)
        let easyImg = easyRendered.image
        let easyOcr = easyRendered.strings.joined(separator: " ")
        XCTAssertTrue(easyOcr.contains("Points, card by card"), "After-Easy missing points graph: \(easyOcr)")
        XCTAssertTrue(easyOcr.contains("Chance of winning, card by card"), "After-Easy missing chance graph: \(easyOcr)")

        let inPlayRendered = try Self.captureHostedScrollView(inPlayView, width: 390, height: 844)
        let inPlayImg = inPlayRendered.image
        let inPlayOcr = inPlayRendered.strings.joined(separator: " ")
        XCTAssertTrue(inPlayOcr.contains("Points, card by card"), "In-play missing points graph: \(inPlayOcr)")
        XCTAssertTrue(inPlayOcr.contains("Chance of winning, card by card"), "In-play missing chance graph: \(inPlayOcr)")

        if let outDir {
            try XCTUnwrap(resultImg.pngData()).write(to: outDir.appendingPathComponent("15108-result-graphs-390.png"))
            try XCTUnwrap(easyImg.pngData()).write(to: outDir.appendingPathComponent("15108-after-easy-graphs-390.png"))
            try XCTUnwrap(inPlayImg.pngData()).write(to: outDir.appendingPathComponent("15108-in-play-graphs-390.png"))
        }
        #endif
    }

    #if canImport(UIKit)
    private static func firstScrollView(in view: UIView) -> UIScrollView? {
        if let sv = view as? UIScrollView, sv.contentSize.height > 100 {
            return sv
        }
        for sub in view.subviews {
            if let found = firstScrollView(in: sub) {
                return found
            }
        }
        return nil
    }

    private static func captureHostedScrollView<V: View>(
        _ view: V,
        width: CGFloat,
        height: CGFloat
    ) throws -> (image: UIImage, strings: [String]) {
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let host = hostForMeasurement(
            view.frame(width: width, height: height, alignment: .top)
                .background(DS.surface)
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact),
            at: .large
        )
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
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

        let fmt = UIGraphicsImageRendererFormat(for: UITraitCollection(traitsFrom: [
            UITraitCollection(displayScale: 2.0),
            UITraitCollection(userInterfaceStyle: .light),
        ]))
        fmt.opaque = true

        guard let sv = firstScrollView(in: host.view), sv.contentSize.height > sv.bounds.height + 10 else {
            let single = UIGraphicsImageRenderer(bounds: window.bounds, format: fmt).image { ctx in
                UIColor.white.setFill()
                ctx.fill(window.bounds)
                if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                    window.layer.render(in: ctx.cgContext)
                }
            }
            return (single, DailyGameAXTreeCall227.strings(in: host))
        }

        let topInset = sv.adjustedContentInset.top
        let startY = -topInset
        let maxOffset = max(startY, sv.contentSize.height + sv.adjustedContentInset.bottom - sv.bounds.height)
        var slices: [(CGFloat, UIImage)] = []
        var axStrings = DailyGameAXTreeCall227.strings(in: host)
        var axSeen = Set(axStrings)
        var y = startY
        let overlap: CGFloat = max(140, topInset + 80)
        let cropTopPt: CGFloat = max(110, topInset + 20)
        while true {
            let clampedY = min(y, maxOffset)
            sv.setContentOffset(CGPoint(x: 0, y: clampedY), animated: false)
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
            for s in DailyGameAXTreeCall227.strings(in: host) where axSeen.insert(s).inserted {
                axStrings.append(s)
            }
            let slice = UIGraphicsImageRenderer(bounds: window.bounds, format: fmt).image { ctx in
                UIColor.white.setFill()
                ctx.fill(window.bounds)
                if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                    window.layer.render(in: ctx.cgContext)
                }
            }
            slices.append((clampedY - startY, slice))
            if clampedY >= maxOffset - 0.5 { break }
            y += max(300, height - overlap)
        }

        let stitchFmt = UIGraphicsImageRendererFormat(for: UITraitCollection(traitsFrom: [
            UITraitCollection(displayScale: 2.0),
            UITraitCollection(userInterfaceStyle: .light),
        ]))
        stitchFmt.opaque = true
        let fullSize = CGSize(width: width, height: (slices.last?.0 ?? 0) + height)
        let stitched = UIGraphicsImageRenderer(size: fullSize, format: stitchFmt).image { ctx in
            UIColor.white.setFill()
            ctx.fill(CGRect(origin: .zero, size: fullSize))
            for (index, pair) in slices.enumerated() {
                let (relOffsetY, slice) = pair
                if index == 0 {
                    slice.draw(in: CGRect(x: 0, y: 0, width: width, height: height))
                } else if let cgSlice = slice.cgImage {
                    let scale = slice.scale
                    let cropRectPx = CGRect(
                        x: 0,
                        y: cropTopPt * scale,
                        width: CGFloat(cgSlice.width),
                        height: CGFloat(cgSlice.height) - cropTopPt * scale
                    )
                    if let cropped = cgSlice.cropping(to: cropRectPx) {
                        UIImage(cgImage: cropped, scale: scale, orientation: .up).draw(
                            in: CGRect(x: 0, y: relOffsetY + cropTopPt, width: width, height: height - cropTopPt)
                        )
                    }
                }
            }
        }
        return (stitched, axStrings)
    }
    #endif
}
