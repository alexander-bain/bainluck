import CryptoKit
import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyLabeling14562Tests: XCTestCase {

    // MARK: - Eligibility & Access Gating

    func testUnlistedReaderIsDeniedAndBadgeRemainsZero() async {
        let suiteName = "DailyLabeling14562Tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(
                id: 901,
                email: "reader@example.com",
                displayName: "Casual Reader",
                photoUrl: nil,
                onboardingCompleted: true,
                createdAt: nil
            ),
            accessLevel: nil
        )

        let store = DailyLabelingStore14562 {
            XCTFail("Unlisted reader must never fetch labeling batches")
            return Self.sampleBatchList(remaining: 5)
        }

        await auth.refreshAccessLevel(
            fetchAccess: { throw APIError.httpError(statusCode: 403, body: "Not authorized") },
            badgeStore: store,
            defaults: defaults
        )

        XCTAssertFalse(auth.isListedLabeler)
        XCTAssertFalse(auth.isAdmin)
        XCTAssertEqual(auth.accessLevel, "reader")
        XCTAssertEqual(store.remainingDailyCount, 0)
        XCTAssertFalse(store.hasPendingDailyCards)
    }

    func testListedLabelerNonAdminSeesDailyBadgeAndDemotionClearsIt() async {
        let suiteName = "DailyLabeling14562Tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let auth = AuthManager(restoreOnInit: false)
        auth.clearCachedAccessLevel(for: 902, defaults: .standard)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(
                id: 902,
                email: "helper@example.com",
                displayName: "Listed Helper",
                photoUrl: nil,
                onboardingCompleted: true,
                createdAt: nil
            ),
            accessLevel: nil
        )

        let store = DailyLabelingStore14562 {
            Self.sampleBatchList(remaining: 4)
        }

        await auth.refreshAccessLevel(
            fetchAccess: {
                AccessLevelMeResponse14562(
                    authorized: true,
                    method: "account",
                    email: "helper@example.com",
                    displayName: "Listed Helper",
                    accessLevel: "labeler",
                    userId: 902
                )
            },
            badgeStore: store,
            defaults: defaults
        )

        XCTAssertTrue(auth.isListedLabeler)
        XCTAssertFalse(auth.isAdmin, "A listed helper must not gain full admin privilege")
        XCTAssertEqual(store.remainingDailyCount, 4)
        XCTAssertTrue(store.hasPendingDailyCards)

        // Demoting the helper clears access and zeroes the badge immediately.
        await auth.refreshAccessLevel(
            fetchAccess: { throw APIError.httpError(statusCode: 403, body: "Removed") },
            badgeStore: store,
            defaults: defaults
        )

        XCTAssertFalse(auth.isListedLabeler)
        XCTAssertEqual(store.remainingDailyCount, 0)
        XCTAssertFalse(store.hasPendingDailyCards)
    }

    func testStandingLabelTriageDoesNotMatchDailyAndDailyPrefixWinsWhenListedSecond() async {
        let standingBatch = UnifiedBatchSummaryOption14562(
            batchId: "label-triage-v1",
            surface: "label_triage",
            questionKind: "keep_fix_drop",
            title: "Keep, fix, or drop a card",
            shortLabel: "Keep, fix, or drop",
            intro: "Standing triage queue.",
            exampleCount: 2,
            totalItems: 25,
            completedCount: 5
        )
        let serverDaily = UnifiedBatchSummaryOption14562(
            batchId: "label-triage-daily-2025-04-15",
            surface: "label_triage",
            questionKind: "keep_fix_drop",
            title: "Today's Discover Cards",
            shortLabel: "Today's set",
            intro: "Check today's cards.",
            exampleCount: 1,
            totalItems: 10,
            completedCount: 3
        )
        let oldFormDaily = UnifiedBatchSummaryOption14562(
            batchId: "daily-2025-04-15",
            surface: "daily_triage",
            questionKind: "keep_fix_drop",
            title: "Retired Form",
            shortLabel: "Retired",
            intro: "No server path emits this.",
            exampleCount: 0,
            totalItems: 5,
            completedCount: 0
        )

        XCTAssertFalse(standingBatch.isDailyTriage, "Standing label-triage-v1 on surface label_triage must not count as today's set")
        XCTAssertFalse(oldFormDaily.isDailyTriage, "Retired daily_triage/daily- strings are no longer matched")
        XCTAssertTrue(serverDaily.isDailyTriage)

        // Put standing label-triage-v1 AHEAD of today's daily set.
        let batchesInServerOrder = [standingBatch, serverDaily]
        let listResponse = UnifiedBatchListResponse14562(
            grader: "casey",
            allowedCategories: ["sports"],
            dailyStreak: 2,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            dailyStatusMessage: nil,
            batches: batchesInServerOrder
        )

        let store = DailyLabelingStore14562 { listResponse }
        store.apply(batchList: listResponse)

        XCTAssertEqual(store.primaryDailyBatch?.batchId, "label-triage-daily-2025-04-15")
        XCTAssertEqual(store.remainingDailyCount, 7)
        XCTAssertTrue(store.hasPendingDailyCards)

        // Opening Today's Labeling picks label-triage-daily-2025-04-15 ahead of standing label-triage-v1.
        var fetchedDetailBatchId: String?
        let vm = DailyLabelingViewModel14562(
            fetchBatchesHandler: { listResponse },
            fetchBatchDetailHandler: { batchId in
                fetchedDetailBatchId = batchId
                return Self.sampleBatchDetail(itemCount: 2, batchId: batchId)
            }
        )
        await vm.load()
        XCTAssertEqual(fetchedDetailBatchId, "label-triage-daily-2025-04-15")
        XCTAssertEqual(vm.selectedBatchId, "label-triage-daily-2025-04-15")
    }

    func testSignedOutAccountIsNeverListedLabeler() async {
        let suiteName = "DailyLabeling14562Tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let auth = AuthManager(restoreOnInit: false)
        let store = DailyLabelingStore14562 {
            XCTFail("Signed-out caller must not fetch labeling batches")
            return Self.sampleBatchList(remaining: 2)
        }

        await auth.refreshAccessLevel(
            fetchAccess: {
                AccessLevelMeResponse14562(
                    authorized: true,
                    method: "account",
                    email: nil,
                    displayName: nil,
                    accessLevel: "labeler",
                    userId: nil
                )
            },
            badgeStore: store,
            defaults: defaults
        )

        XCTAssertFalse(auth.isListedLabeler)
        XCTAssertEqual(store.remainingDailyCount, 0)
    }

    // MARK: - Answering & Badge Clear Flow

    func testAnsweringDailyCardsUpdatesFeedbackAndClearsBadgeAtZero() async {
        let store = DailyLabelingStore14562.shared
        store.apply(batchList: Self.sampleBatchList(remaining: 2))
        XCTAssertEqual(store.remainingDailyCount, 2)

        var submitIndex = 0
        let vm = DailyLabelingViewModel14562(
            fetchBatchesHandler: { Self.sampleBatchList(remaining: 2) },
            fetchBatchDetailHandler: { _ in Self.sampleBatchDetail(itemCount: 2) },
            submitAnswerHandler: { req in
                submitIndex += 1
                if submitIndex == 1 {
                    return UnifiedLabelAnswerResponse14562(
                        status: "ok",
                        batchId: req.batchId,
                        surface: "label_triage",
                        itemKey: req.itemKey,
                        position: req.position,
                        answer: req.answer,
                        grader: "helper",
                        expert: false,
                        checkFeedback: AnswerCheckFeedback14562(
                            isCheck: true,
                            checkKind: "planted",
                            caught: true,
                            expectedAnswer: "drop",
                            line: "Last card: Right — planted mistake caught."
                        ),
                        checkScore: CheckScoreSummary14562(
                            checksCorrect: 1,
                            checksTotal: 1,
                            accuracyPct: 100
                        ),
                        dailyStreak: 4
                    )
                }
                return UnifiedLabelAnswerResponse14562(
                    status: "ok",
                    batchId: req.batchId,
                    surface: "daily_triage",
                    itemKey: req.itemKey,
                    position: req.position,
                    answer: req.answer,
                    grader: "helper",
                    expert: false,
                    checkFeedback: nil,
                    checkScore: CheckScoreSummary14562(
                        checksCorrect: 1,
                        checksTotal: 1,
                        accuracyPct: 100
                    ),
                    dailyStreak: 5
                )
            }
        )

        await vm.load()
        XCTAssertEqual(vm.remainingCount, 2)
        XCTAssertEqual(vm.currentItem?.itemKey, "card-1")

        let dropChoice = LabelChoiceSpec14562(value: "drop", label: "Drop", hint: "Wrong or stale")
        await vm.submit(choice: dropChoice)

        XCTAssertEqual(vm.remainingCount, 1)
        XCTAssertEqual(store.remainingDailyCount, 1)
        XCTAssertEqual(vm.lastFeedbackLine, "Last card: Right — planted mistake caught.")
        XCTAssertEqual(vm.checkScore?.checksCorrect, 1)
        XCTAssertEqual(vm.dailyStreak, 4)

        let keepChoice = LabelChoiceSpec14562(value: "keep", label: "Keep", hint: "Looks right")
        await vm.submit(choice: keepChoice)

        XCTAssertEqual(vm.remainingCount, 0)
        XCTAssertNil(vm.currentItem)
        XCTAssertEqual(store.remainingDailyCount, 0)
        XCTAssertFalse(store.hasPendingDailyCards)
        XCTAssertEqual(vm.dailyStreak, 5)

        store.reset()
    }

    func testSwitchingToEmptyBatchMidSubmitDoesNotCrashOrRemoveOtherSetCard() async throws {
        let store = DailyLabelingStore14562.shared
        store.reset()
        defer { store.reset() }

        let batchA = UnifiedBatchSummaryOption14562(
            batchId: "label-triage-daily-2026-12-04",
            surface: "label_triage",
            questionKind: "keep_fix_drop",
            title: "Today's Discover Cards",
            shortLabel: "Today's set",
            intro: "Check each card.",
            exampleCount: 0,
            totalItems: 5,
            completedCount: 3
        )
        let batchB = UnifiedBatchSummaryOption14562(
            batchId: "eval-empty",
            surface: "ranking_eval",
            questionKind: "keep_fix_drop",
            title: "Ranking Review",
            shortLabel: "Ranking",
            intro: "Empty set.",
            exampleCount: 0,
            totalItems: 2,
            completedCount: 2
        )
        let listResponse = UnifiedBatchListResponse14562(
            grader: "helper",
            allowedCategories: nil,
            dailyStreak: 4,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            dailyStatusMessage: nil,
            batches: [batchA, batchB]
        )
        let detailA = Self.sampleBatchDetail(itemCount: 2)
        let detailB = UnifiedBatchDetailResponse14562(
            batchId: "eval-empty",
            surface: "ranking_eval",
            questionKind: "keep_fix_drop",
            title: "Ranking Review",
            shortLabel: "Ranking",
            intro: "Empty set.",
            instructions: [],
            choices: detailA.choices,
            examples: [],
            totalItems: 2,
            alreadyCompleted: 2,
            checkScore: nil,
            dailyStreak: 4,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            items: []
        )

        var startedContinuation: CheckedContinuation<Void, Never>?
        var resumeContinuation: CheckedContinuation<Void, Never>?

        let vm = DailyLabelingViewModel14562(
            fetchBatchesHandler: { listResponse },
            fetchBatchDetailHandler: { batchId in
                batchId == "eval-empty" ? detailB : detailA
            },
            submitAnswerHandler: { req in
                startedContinuation?.resume()
                startedContinuation = nil
                await withCheckedContinuation { cont in
                    resumeContinuation = cont
                }
                return UnifiedLabelAnswerResponse14562(
                    status: "ok",
                    batchId: req.batchId,
                    surface: "label_triage",
                    itemKey: req.itemKey,
                    position: req.position,
                    answer: req.answer,
                    grader: "helper",
                    expert: false,
                    checkFeedback: nil,
                    checkScore: nil,
                    dailyStreak: 5
                )
            }
        )

        await vm.load()
        XCTAssertEqual(vm.selectedBatchId, "label-triage-daily-2026-12-04")
        XCTAssertEqual(vm.remainingItems.count, 2)

        await withCheckedContinuation { started in
            startedContinuation = started
            Task { @MainActor in
                await vm.submit(choice: LabelChoiceSpec14562(value: "keep", label: "Keep", hint: "Looks right"))
            }
        }
        XCTAssertTrue(vm.isSubmitting)

        try await vm.selectBatch("eval-empty")
        XCTAssertEqual(vm.selectedBatchId, "eval-empty")
        XCTAssertTrue(vm.remainingItems.isEmpty)

        resumeContinuation?.resume()
        resumeContinuation = nil

        for _ in 0..<20 where vm.isSubmitting {
            await Task.yield()
        }

        XCTAssertFalse(vm.isSubmitting)
        XCTAssertNil(vm.errorMessage)
        XCTAssertEqual(vm.selectedBatchId, "eval-empty")
        XCTAssertTrue(vm.remainingItems.isEmpty)
        XCTAssertEqual(vm.batches.first(where: { $0.batchId == "label-triage-daily-2026-12-04" })?.remainingCount, 1)
    }

    func testNonDailySetDoesNotInflateRemainingDailyCount() {
        let store = DailyLabelingStore14562()
        let evalOnly = UnifiedBatchSummaryOption14562(
            batchId: "eval-1",
            surface: "ranking_eval",
            questionKind: "keep_fix_drop",
            title: "Ranking Review",
            shortLabel: "Ranking",
            intro: "Side set",
            exampleCount: 0,
            totalItems: 5,
            completedCount: 0
        )
        store.apply(batchList: UnifiedBatchListResponse14562(
            grader: "helper",
            allowedCategories: nil,
            dailyStreak: 2,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            dailyStatusMessage: nil,
            batches: [evalOnly]
        ))

        XCTAssertEqual(store.remainingDailyCount, 0)
        XCTAssertFalse(store.hasPendingDailyCards)
        XCTAssertNil(store.primaryDailyBatch)

        let dailyBatch = UnifiedBatchSummaryOption14562(
            batchId: "label-triage-daily-2026-12-04",
            surface: "label_triage",
            questionKind: "keep_fix_drop",
            title: "Today's Discover Cards",
            shortLabel: "Today's set",
            intro: "Daily set",
            exampleCount: 0,
            totalItems: 5,
            completedCount: 3
        )
        store.apply(batchList: UnifiedBatchListResponse14562(
            grader: "helper",
            allowedCategories: nil,
            dailyStreak: 2,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            dailyStatusMessage: nil,
            batches: [evalOnly, dailyBatch]
        ))

        XCTAssertEqual(store.remainingDailyCount, 2)
        XCTAssertTrue(store.hasPendingDailyCards)
        XCTAssertEqual(store.primaryDailyBatch?.batchId, "label-triage-daily-2026-12-04")
    }

    func testUnlistedReaderAsksOnceAndSkipsForegroundReChecksFor24Hours() async {
        let suiteName = "DailyLabeling14562Tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let auth = AuthManager(restoreOnInit: false)
        let reader = AuthUser(
            id: 904,
            email: "reader904@example.com",
            displayName: "Casual Reader",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )
        auth.setAuthenticatedUserForTest14562(reader, accessLevel: nil)

        var fetchCount = 0
        let store = DailyLabelingStore14562 {
            XCTFail("Unlisted reader must never fetch labeling batches")
            return Self.sampleBatchList(remaining: 0)
        }
        let fetcher: () async throws -> AccessLevelMeResponse14562 = {
            fetchCount += 1
            throw APIError.httpError(statusCode: 403, body: "Labeler access required")
        }

        let start = Date(timeIntervalSince1970: 1_700_000_000)
        await auth.refreshAccessLevel(
            trigger: .launch,
            fetchAccess: fetcher,
            badgeStore: store,
            defaults: defaults,
            now: start
        )
        XCTAssertEqual(fetchCount, 1)
        XCTAssertEqual(auth.accessLevel, "reader")
        XCTAssertFalse(auth.isListedLabeler)

        // Five background/foreground cycles during the same launch make zero new calls.
        for i in 1...5 {
            await auth.refreshAccessLevel(
                trigger: .foreground,
                fetchAccess: fetcher,
                badgeStore: store,
                defaults: defaults,
                now: start.addingTimeInterval(Double(i * 60))
            )
        }
        XCTAssertEqual(fetchCount, 1)

        // A fresh launch within 24h for the same cached reader still makes zero calls.
        let relaunch = AuthManager(restoreOnInit: false)
        relaunch.setAuthenticatedUserForTest14562(reader, accessLevel: nil)
        await relaunch.refreshAccessLevel(
            trigger: .launch,
            fetchAccess: fetcher,
            badgeStore: store,
            defaults: defaults,
            now: start.addingTimeInterval(23 * 60 * 60)
        )
        XCTAssertEqual(fetchCount, 1)
        XCTAssertEqual(relaunch.accessLevel, "reader")

        // After 24h + 1s, a fresh launch asks once again.
        await relaunch.refreshAccessLevel(
            trigger: .launch,
            fetchAccess: fetcher,
            badgeStore: store,
            defaults: defaults,
            now: start.addingTimeInterval(24 * 60 * 60 + 1)
        )
        XCTAssertEqual(fetchCount, 2)

        // A listed labeler CAN re-check on foreground.
        let labeler = AuthUser(
            id: 905,
            email: "labeler905@example.com",
            displayName: "Listed Labeler",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )
        auth.setAuthenticatedUserForTest14562(labeler, accessLevel: nil)
        var labelerFetchCount = 0
        let labelerFetcher: () async throws -> AccessLevelMeResponse14562 = {
            labelerFetchCount += 1
            return AccessLevelMeResponse14562(
                authorized: true,
                method: "db",
                email: labeler.email,
                displayName: labeler.displayName,
                accessLevel: "labeler",
                userId: labeler.id
            )
        }
        let labelerStore = DailyLabelingStore14562 {
            Self.sampleBatchList(remaining: 1)
        }
        await auth.refreshAccessLevel(
            trigger: .launch,
            fetchAccess: labelerFetcher,
            badgeStore: labelerStore,
            defaults: defaults,
            now: start
        )
        await auth.refreshAccessLevel(
            trigger: .foreground,
            fetchAccess: labelerFetcher,
            badgeStore: labelerStore,
            defaults: defaults,
            now: start.addingTimeInterval(60)
        )
        XCTAssertEqual(labelerFetchCount, 2)
        XCTAssertTrue(auth.isListedLabeler)
        XCTAssertEqual(labelerStore.remainingDailyCount, 1)

        auth.clearCachedAccessLevel(for: reader.id, defaults: defaults)
        auth.clearCachedAccessLevel(for: labeler.id, defaults: defaults)
        store.reset()
        labelerStore.reset()
    }

    func testCardPercentFormatterAndStreakWording() {
        XCTAssertEqual(UnifiedLabelCard14562.formattedPercent(percent: 0), "<1%")
        XCTAssertEqual(UnifiedLabelCard14562.formattedPercent(percent: 100), ">99%")
        XCTAssertEqual(UnifiedLabelCard14562.formattedPercent(percent: 50), "50%")
        XCTAssertEqual(TodayLabelingRow14562.streakText(1), "1 day in a row")
        XCTAssertEqual(TodayLabelingRow14562.streakText(5), "5 days in a row")
    }

    // MARK: - 390pt Light / Dark / Default / AX5 Render Proof

    func testDailyLabelingRendersAt390PtAcrossLightDarkDefaultAndAX5() throws {
        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(
                id: 903,
                email: "helper@example.com",
                displayName: "Listed Helper",
                photoUrl: nil,
                onboardingCompleted: true,
                createdAt: nil
            ),
            accessLevel: "labeler"
        )

        let model = DailyLabelingViewModel14562(
            preloadedDetail: Self.sampleBatchDetail(
                itemCount: 2,
                title: "Today's Discover cards (2026-12-04)"
            ),
            batches: Self.sampleBatchList(remaining: 2).batches
        )
        XCTAssertEqual(model.activeChoices.map(\.label), ["Keep", "Fix", "Drop"])
        let view = VStack(spacing: 12) {
            TodayLabelingRow14562(remainingCount: 3, dailyStreak: 4, surfaceStyle: .card)
                .padding(.horizontal, 16)
                .padding(.top, 12)
            DailyLabelingView14562(viewModelForTest: model)
                .environmentObject(auth)
        }
        .background(Color.pageBackground)

        let configs: [(String, UIUserInterfaceStyle, DynamicTypeSize, CGFloat)] = [
            ("light-default", .light, .large, 980),
            ("dark-default", .dark, .large, 980),
            ("light-ax5", .light, .accessibility5, 1650),
            ("dark-ax5", .dark, .accessibility5, 1650),
        ]

        let exportDir = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_RENDER_DIR_14562"]
            ?? ProcessInfo.processInfo.environment["BL_RENDER_DIR_14562"]
        if let exportDir, !exportDir.isEmpty {
            try FileManager.default.createDirectory(atPath: exportDir, withIntermediateDirectories: true)
        }

        for (slug, style, dynSize, height) in configs {
            let root = view.frame(width: 390)
            let image = renderAt390(root: root, style: style, dynamicTypeSize: dynSize, height: height)
            XCTAssertGreaterThan(image.size.width, 380)
            if slug.hasSuffix("-default") {
                let req = VNRecognizeTextRequest()
                // Read the same screenshot we export. Check spelling separately on the model above.
                req.recognitionLanguages = ["en-US"]
                req.recognitionLevel = .accurate
                req.usesLanguageCorrection = true
                try VNImageRequestHandler(data: XCTUnwrap(image.pngData()), options: [:]).perform([req])
                let lines = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
                let text = lines.joined(separator: " ")
                XCTAssertTrue(text.localizedCaseInsensitiveContains("Waiting for you"),
                              "A single ordinary set needs a visible inbox row.")
                XCTAssertTrue(text.contains("Fri Dec 4"), "Expected 'Fri Dec 4' in [\(slug)]: \(text)")
                XCTAssertFalse(text.contains("2026-12-04"), "ISO date leaked in [\(slug)]: \(text)")
                XCTAssertTrue(text.contains("Keep") && text.contains("Fix") && text.contains("Drop"),
                              "Expected readable Keep/Fix/Drop in [\(slug)]: \(text)")
            }
            if let exportDir, !exportDir.isEmpty, let png = image.pngData() {
                try png.write(to: URL(fileURLWithPath: "\(exportDir)/daily-labeling-\(slug).png"))
            }
        }
    }

    func testHeadingFormatsISODateAsWeekdayMonthDay() {
        XCTAssertEqual(
            DailyLabelingView14562.formattedHeadingTitle("Today's Discover cards (2026-12-04)"),
            "Today's Discover cards (Fri Dec 4)"
        )
        XCTAssertEqual(
            DailyLabelingView14562.formattedHeadingTitle("Discover cards (2026-12-05)"),
            "Discover cards (Sat Dec 5)"
        )
        XCTAssertEqual(
            DailyLabelingView14562.formattedHeadingTitle("Today's Discover Cards"),
            "Today's Discover Cards"
        )
    }

    func testDailyReminderDeniedNoticeAndOpenSettingsButtonRenderCleanlyAt390PtAcrossLightDarkAndAX5() throws {
        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(
                id: 904,
                email: "helper@example.com",
                displayName: "Listed Helper",
                photoUrl: nil,
                onboardingCompleted: true,
                createdAt: nil
            ),
            accessLevel: "labeler"
        )

        func renderNoticeView(denied: Bool, style: UIUserInterfaceStyle, dynSize: DynamicTypeSize, height: CGFloat) throws -> String {
            let root = DailyLabelingView14562(
                viewModelForTest: DailyLabelingViewModel14562(
                    preloadedDetail: Self.sampleBatchDetail(itemCount: 1, title: "Today's Discover cards (2026-12-04)"),
                    batches: Self.sampleBatchList(remaining: 1).batches
                ),
                reminderPermissionNotGrantedForTest: denied
            )
            .environmentObject(auth)
            .frame(width: 390)

            let image = renderAt390(root: root, style: style, dynamicTypeSize: dynSize, height: height)
            let cg = try XCTUnwrap(image.cgImage)
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate
            req.usesLanguageCorrection = false
            try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
            return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
        }

        for (slug, style, dynSize, height) in [
            ("light-default", UIUserInterfaceStyle.light, DynamicTypeSize.large, CGFloat(844)),
            ("dark-default", UIUserInterfaceStyle.dark, DynamicTypeSize.large, CGFloat(844)),
            ("light-ax5", UIUserInterfaceStyle.light, DynamicTypeSize.accessibility5, CGFloat(1650)),
        ] {
            let text = try renderNoticeView(denied: true, style: style, dynSize: dynSize, height: height)
            XCTAssertTrue(
                text.contains("Notifications are off for Bain Luck"),
                "Expected permission-not-granted message in [\(slug)]: \(text)"
            )
            XCTAssertTrue(
                text.contains(LabelerDailyReminder14562.openSettingsButtonTitle),
                "Expected Open Notification Settings button in [\(slug)]: \(text)"
            )
        }

        let hiddenText = try renderNoticeView(denied: false, style: .light, dynSize: .large, height: 844)
        XCTAssertFalse(hiddenText.contains(LabelerDailyReminder14562.openSettingsButtonTitle))
    }

    func testDailyReminderCardWithTimePickerRendersCleanlyAt390LightDefaultAndAX5() throws {
        let exportDir = ProcessInfo.processInfo.environment["BUILDER_C_EXPORT_15110_DIR"]
        if let exportDir, !exportDir.isEmpty {
            try FileManager.default.createDirectory(atPath: exportDir, withIntermediateDirectories: true)
        }

        let card = LabelerDailyReminderCard14562(
            userId: 904,
            isListedLabeler: true,
            remainingCount: 2,
            reminderEnabled: .constant(true),
            reminderTime: .constant(LabelerDailyReminder14562.ReminderTimeOfDay(hour: 9, minute: 15)),
            permissionNotGranted: .constant(false),
            awaitingSettingsReturn: .constant(false)
        )
        .padding(16)
        .frame(width: 390)
        .background(Color.pageBackground)

        for (slug, dynSize, height) in [
            ("default", DynamicTypeSize.large, CGFloat(240)),
            ("ax5", DynamicTypeSize.accessibility5, CGFloat(640)),
        ] {
            let image = renderAt390(root: card, style: .light, dynamicTypeSize: dynSize, height: height)
            let cg = try XCTUnwrap(image.cgImage)
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate
            req.usesLanguageCorrection = false
            try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
            let lines = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
            let joined = lines.joined(separator: " ")
            XCTAssertFalse(lines.contains { $0.contains("…") || $0.contains("...") }, "[\(slug)] truncated: \(joined)")
            XCTAssertTrue(joined.localizedCaseInsensitiveContains("Reminder time"), "[\(slug)] missing Reminder time: \(joined)")
            XCTAssertTrue(joined.contains("9:15"), "[\(slug)] missing 9:15 time: \(joined)")

            if let exportDir, !exportDir.isEmpty, let png = image.pngData() {
                try png.write(to: URL(fileURLWithPath: "\(exportDir)/15110-reminder-card-on-390-light-\(slug).png"))
            }
        }
    }

    func testCall373Part1FourChoicesRender2x2AtPhoneWidthAndAcceptDynamicServerChoices() async throws {
        let exportDir = "/tmp/bf-call373-part1-renders"
        let shouldExport = FileManager.default.fileExists(atPath: "\(exportDir)/.capture-after")

        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(id: 903, email: "helper@example.com", displayName: "Listed Helper", photoUrl: nil, onboardingCompleted: true, createdAt: nil),
            accessLevel: "labeler"
        )
        let base = Self.sampleBatchDetail(itemCount: 1, title: "Discover cards")
        let fourChoices = [
            LabelChoiceSpec14562(value: "keep", label: "Keep", hint: "Good as it is."),
            LabelChoiceSpec14562(value: "fix", label: "Fix", hint: "Good subject, wrong words. Say what to change in the note."),
            LabelChoiceSpec14562(value: "dull", label: "Dull", hint: "Nothing wrong with it, but not interesting."),
            LabelChoiceSpec14562(value: "drop", label: "Drop", hint: "Wrong or broken. Not worth fixing."),
        ]
        let detail4 = UnifiedBatchDetailResponse14562(
            batchId: base.batchId,
            surface: base.surface,
            questionKind: base.questionKind,
            title: base.title,
            shortLabel: "Mixed cards",
            intro: base.intro,
            instructions: base.instructions,
            choices: fourChoices,
            examples: [],
            totalItems: base.totalItems,
            alreadyCompleted: base.alreadyCompleted,
            checkScore: base.checkScore,
            dailyStreak: base.dailyStreak,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            items: base.items
        )

        func recognizeObservations(_ image: UIImage) throws -> [(text: String, box: CGRect)] {
            let cg = try XCTUnwrap(image.cgImage)
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate
            req.usesLanguageCorrection = false
            try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
            return (req.results ?? []).compactMap { obs in
                guard let top = obs.topCandidates(1).first?.string else { return nil }
                return (top, obs.boundingBox)
            }
        }

        let phoneView = DailyLabelingView14562(
            viewModelForTest: DailyLabelingViewModel14562(
                preloadedDetail: detail4,
                batches: Self.sampleBatchList(remaining: 1).batches
            )
        )
        .environmentObject(auth)
        .frame(width: 390)
        .background(Color.pageBackground)

        let phoneImage = renderAt390(root: phoneView, style: .light, dynamicTypeSize: .large, height: 844)
        let obs = try recognizeObservations(phoneImage)
        let lines = obs.map(\.text)
        let joined = lines.joined(separator: " ")
        XCTAssertFalse(lines.contains { $0.contains("…") || $0.contains("...") }, "Truncated 2x2 choice copy: \(joined)")
        for expected in ["Keep", "Fix", "Dull", "Drop", "Good as it is.", "Not worth fixing."] {
            XCTAssertTrue(joined.contains(expected), "Missing '\(expected)' in 4-button render: \(joined)")
        }

        let keepBox = try XCTUnwrap(obs.first(where: { $0.text == "Keep" })?.box, "Missing Keep label box: \(lines)")
        let fixBox = try XCTUnwrap(obs.first(where: { $0.text == "Fix" })?.box, "Missing Fix label box: \(lines)")
        let dullBox = try XCTUnwrap(obs.first(where: { $0.text == "Dull" })?.box, "Missing Dull label box: \(lines)")
        let dropBox = try XCTUnwrap(obs.first(where: { $0.text == "Drop" })?.box, "Missing Drop label box: \(lines)")
        // Vision normalized coords: y=0 bottom, y=1 top. Top row: Keep | Fix; bottom row: Dull | Drop.
        XCTAssertLessThan(abs(keepBox.midY - fixBox.midY), 0.04, "Keep and Fix must share top row: \(keepBox) vs \(fixBox)")
        XCTAssertLessThan(abs(dullBox.midY - dropBox.midY), 0.04, "Dull and Drop must share bottom row: \(dullBox) vs \(dropBox)")
        XCTAssertLessThan(keepBox.midX, fixBox.midX, "Keep should sit left of Fix")
        XCTAssertLessThan(dullBox.midX, dropBox.midX, "Dull should sit left of Drop")
        XCTAssertGreaterThan(keepBox.midY, dullBox.midY + 0.05, "Keep/Fix row should sit above Dull/Drop row: \(keepBox) vs \(dullBox)")

        // AX5: scroll to bottom of viewport and assert the stacked choices render cleanly with zero truncation.
        let ax5Height: CGFloat = 1400
        let ax5Host = hostForMeasurement(phoneView, at: .accessibility5)
        ax5Host.view.frame = CGRect(x: 0, y: 0, width: 390, height: ax5Height)
        let ax5Scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let ax5Window: UIWindow = ax5Scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: ax5Host.view.frame)
        ax5Window.frame = ax5Host.view.frame
        ax5Window.overrideUserInterfaceStyle = .light
        ax5Window.rootViewController = ax5Host
        ax5Window.isHidden = false
        ax5Window.makeKeyAndVisible()
        defer {
            ax5Window.isHidden = true
            ax5Window.rootViewController = nil
        }
        for _ in 0..<4 {
            ax5Host.view.setNeedsLayout()
            ax5Host.view.layoutIfNeeded()
            try? await Task.sleep(nanoseconds: 30_000_000)
        }
        func findScroll(in root: UIView) -> UIScrollView? {
            if let s = root as? UIScrollView { return s }
            for sub in root.subviews {
                if let found = findScroll(in: sub) { return found }
            }
            return nil
        }
        if let scroll = findScroll(in: ax5Host.view) {
            let maxY = max(0, scroll.contentSize.height - scroll.bounds.height)
            scroll.setContentOffset(CGPoint(x: 0, y: maxY), animated: false)
            for _ in 0..<4 {
                ax5Host.view.setNeedsLayout()
                ax5Host.view.layoutIfNeeded()
                try? await Task.sleep(nanoseconds: 30_000_000)
            }
        }
        let ax5Fmt = UIGraphicsImageRendererFormat()
        ax5Fmt.scale = 2.0
        ax5Fmt.opaque = true
        let ax5Image = UIGraphicsImageRenderer(size: CGSize(width: 390, height: ax5Height), format: ax5Fmt).image { _ in
            ax5Host.view.drawHierarchy(in: ax5Host.view.bounds, afterScreenUpdates: true)
        }
        let ax5Lines = try recognizeObservations(ax5Image).map(\.text)
        let ax5Joined = ax5Lines.joined(separator: " ")
        XCTAssertFalse(
            ax5Lines.contains { !$0.contains("Optional note") && ($0.contains("…") || $0.contains("...")) },
            "AX5 truncated choice copy: \(ax5Joined)"
        )
        for expected in [
            "Keep", "Good as it is.",
            "Fix", "Say what to change in the note.",
            "Dull", "Nothing wrong with it, but not interesting.",
            "Drop", "Wrong or broken. Not worth fixing.",
        ] {
            XCTAssertTrue(ax5Joined.contains(expected), "AX5 missing '\(expected)': \(ax5Joined)")
        }

        // Dynamic server-driven choices (proving no button text is hardcoded in the view).
        let customChoices = [
            LabelChoiceSpec14562(value: "keep", label: "Bravo", hint: "Custom line one."),
            LabelChoiceSpec14562(value: "fix", label: "Revise", hint: "Custom line two."),
            LabelChoiceSpec14562(value: "dull", label: "Muted", hint: "Custom line three."),
            LabelChoiceSpec14562(value: "drop", label: "Cut", hint: "Custom line four."),
        ]
        let customDetail = UnifiedBatchDetailResponse14562(
            batchId: base.batchId,
            surface: base.surface,
            questionKind: base.questionKind,
            title: base.title,
            shortLabel: "Mixed cards",
            intro: base.intro,
            instructions: [],
            choices: customChoices,
            examples: [],
            totalItems: base.totalItems,
            alreadyCompleted: base.alreadyCompleted,
            checkScore: nil,
            dailyStreak: 0,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            items: base.items
        )
        let customView = DailyLabelingView14562(
            viewModelForTest: DailyLabelingViewModel14562(preloadedDetail: customDetail, batches: [])
        )
        .environmentObject(auth)
        .frame(width: 390)
        .background(Color.pageBackground)

        let customJoined = try recognizeObservations(
            renderAt390(root: customView, style: .light, dynamicTypeSize: .large, height: 844)
        ).map(\.text).joined(separator: " ")
        for expected in ["Bravo", "Revise", "Muted", "Cut"] {
            XCTAssertTrue(customJoined.contains(expected), "Expected server choice '\(expected)': \(customJoined)")
        }
        XCTAssertFalse(customJoined.contains("Dull"), "View must draw server choice labels, not hardcoded text: \(customJoined)")

        // Wire value submission: tapping Dull sends `"dull"`.
        var submittedAnswers: [String] = []
        let submitVM = DailyLabelingViewModel14562(
            fetchBatchesHandler: { Self.sampleBatchList(remaining: 1) },
            fetchBatchDetailHandler: { _ in detail4 },
            submitAnswerHandler: { req in
                submittedAnswers.append(req.answer)
                return UnifiedLabelAnswerResponse14562(
                    status: "ok",
                    batchId: req.batchId,
                    surface: detail4.surface,
                    itemKey: req.itemKey,
                    position: req.position,
                    answer: req.answer,
                    grader: "helper",
                    expert: false,
                    checkFeedback: nil,
                    checkScore: detail4.checkScore,
                    dailyStreak: 4
                )
            }
        )
        await submitVM.load()
        await submitVM.submit(choice: fourChoices[2])
        XCTAssertEqual(submittedAnswers, ["dull"])

        if shouldExport {
            try FileManager.default.createDirectory(atPath: exportDir, withIntermediateDirectories: true)
            try XCTUnwrap(phoneImage.pngData()).write(to: URL(fileURLWithPath: "\(exportDir)/after-4buttons-390.png"))
        }
    }

    func testCall373OneLabelingRowAndNoDiscoverLabelingForAnyone() async throws {
        let exportDir = "/tmp/bf-call371-item6-renders"
        let shouldExport = FileManager.default.fileExists(atPath: "\(exportDir)/.capture-after")

        func ocrLines(_ image: UIImage) throws -> [String] {
            let cg = try XCTUnwrap(image.cgImage)
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate
            req.usesLanguageCorrection = false
            try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
            return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        }

        let prefsJSON = """
        {
          "home_location": null,
          "sport_affinities": {},
          "onboarding_completed": true,
          "favorites": [],
          "push_preferences": {
            "daily_challenge": true,
            "big_moves": true,
            "morning_digest": true
          }
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        let prefs = try dec.decode(PreferencesResponse.self, from: Data(prefsJSON.utf8))

        // Non-owner listed helper whose access is elevated to `admin` (`isAdmin == true && isOwnerAccount == false`).
        let helperAdminAuth = AuthManager(restoreOnInit: false)
        helperAdminAuth.setAuthenticatedUserForTest14562(
            AuthUser(
                id: 905,
                email: "helper@example.com",
                displayName: "Listed Helper",
                photoUrl: nil,
                onboardingCompleted: true,
                createdAt: nil
            ),
            accessLevel: "admin"
        )
        XCTAssertTrue(helperAdminAuth.isListedLabeler)
        XCTAssertTrue(helperAdminAuth.isAdmin)
        XCTAssertFalse(helperAdminAuth.isOwnerAccount)

        let helperPrefsView = NavigationStack {
            PreferencesView(loadedPrefsForTest: prefs)
                .frame(maxWidth: 390, maxHeight: .infinity)
        }
        .environmentObject(helperAdminAuth)
        .environment(\.colorScheme, .light)
        .frame(width: 390, height: 844)

        let helperPrefsImg = try await renderScrolledAt390(view: helperPrefsView, height: 844, scrollFraction: 1.0)
        let helperPrefsText = try ocrLines(helperPrefsImg).joined(separator: " ")
        XCTAssertTrue(helperPrefsText.contains("Labeling"), "Expected single 'Labeling' row in Preferences: \(helperPrefsText)")
        XCTAssertFalse(helperPrefsText.contains("Today's Labeling"), "Old row title leaked: \(helperPrefsText)")
        XCTAssertFalse(helperPrefsText.contains("Discover Labeling"), "Discover Labeling row must be removed: \(helperPrefsText)")

        let helperLabelingView = NavigationStack {
            DailyLabelingView14562(
                viewModelForTest: DailyLabelingViewModel14562(
                    preloadedDetail: Self.sampleBatchDetail(itemCount: 0, title: "Discover cards"),
                    batches: Self.sampleBatchList(remaining: 0).batches
                )
            )
            .environmentObject(helperAdminAuth)
        }
        .environment(\.colorScheme, .light)
        .frame(width: 390, height: 844)

        let helperLabelingImg = try await renderScrolledAt390(view: helperLabelingView, height: 844, scrollFraction: 0.0)
        let helperLabelingText = try ocrLines(helperLabelingImg).joined(separator: " ")
        XCTAssertTrue(helperLabelingText.contains("Labeling"), "Expected 'Labeling' title: \(helperLabelingText)")
        XCTAssertFalse(helperLabelingText.contains("Today's Labeling"), "Old nav title leaked: \(helperLabelingText)")
        XCTAssertFalse(helperLabelingText.contains("Older tool"), "Older tool must not appear: \(helperLabelingText)")
        XCTAssertFalse(helperLabelingText.contains("Discover Labeling"), "Discover Labeling must not appear: \(helperLabelingText)")

        // Owner account (`isOwnerAccount == true`): also sees one Labeling row and NO Discover Labeling / Older tool.
        let ownerAuth = AuthManager(restoreOnInit: false)
        ownerAuth.setAuthenticatedUserForTest14562(
            AuthUser(
                id: GroupingMachineryGate12288.ownerUserId,
                email: "owner@example.com",
                displayName: "Owner",
                photoUrl: nil,
                onboardingCompleted: true,
                createdAt: nil
            ),
            accessLevel: "owner"
        )
        XCTAssertTrue(ownerAuth.isOwnerAccount)

        let ownerPrefsView = NavigationStack {
            PreferencesView(loadedPrefsForTest: prefs)
                .frame(maxWidth: 390, maxHeight: .infinity)
        }
        .environmentObject(ownerAuth)
        .environment(\.colorScheme, .light)
        .frame(width: 390, height: 844)

        let ownerPrefsImg = try await renderScrolledAt390(view: ownerPrefsView, height: 844, scrollFraction: 1.0)
        let ownerPrefsText = try ocrLines(ownerPrefsImg).joined(separator: " ")
        XCTAssertTrue(ownerPrefsText.contains("Labeling"), "Owner should see 'Labeling' row in Preferences: \(ownerPrefsText)")
        XCTAssertFalse(ownerPrefsText.contains("Discover Labeling"), "Discover Labeling must not appear in Preferences: \(ownerPrefsText)")

        let ownerLabelingView = NavigationStack {
            DailyLabelingView14562(
                viewModelForTest: DailyLabelingViewModel14562(
                    preloadedDetail: Self.sampleBatchDetail(itemCount: 0, title: "Discover cards"),
                    batches: Self.sampleBatchList(remaining: 0).batches
                )
            )
            .environmentObject(ownerAuth)
        }
        .environment(\.colorScheme, .light)
        .frame(width: 390, height: 844)

        let ownerLabelingImg = try await renderScrolledAt390(view: ownerLabelingView, height: 844, scrollFraction: 0.0)
        let ownerLabelingText = try ocrLines(ownerLabelingImg).joined(separator: " ")
        XCTAssertTrue(ownerLabelingText.contains("Labeling"), "Owner Labeling screen missing title: \(ownerLabelingText)")
        XCTAssertFalse(ownerLabelingText.contains("Older tool"), "Owner Labeling screen must not keep Older tool under Call 373: \(ownerLabelingText)")
        XCTAssertFalse(ownerLabelingText.contains("Discover Labeling"), "Owner Labeling screen must not keep Discover Labeling under Call 373: \(ownerLabelingText)")

        // Source contract: DiscoverLabelingView and the separate entry rows are gone.
        let iosRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck")
        XCTAssertFalse(FileManager.default.fileExists(atPath: iosRoot.appendingPathComponent("Views/DiscoverLabelingView.swift").path))
        for rel in ["Views/MyStuffView.swift", "Views/PreferencesView.swift", "Views/DailyLabelingView14562.swift"] {
            let src = try String(contentsOf: iosRoot.appendingPathComponent(rel), encoding: .utf8)
            XCTAssertFalse(src.contains("Discover Labeling"), "\(rel) must not contain 'Discover Labeling'")
        }

        if shouldExport {
            try FileManager.default.createDirectory(atPath: exportDir, withIntermediateDirectories: true)
            try XCTUnwrap(helperPrefsImg.pngData()).write(to: URL(fileURLWithPath: "\(exportDir)/after-prefs-helper-390.png"))
            try XCTUnwrap(ownerLabelingImg.pngData()).write(to: URL(fileURLWithPath: "\(exportDir)/after-labeling-owner-390.png"))
        }
    }

    private func renderScrolledAt390<V: View>(
        view: V,
        height: CGFloat,
        scrollFraction: CGFloat
    ) async throws -> UIImage {
        let host = hostForMeasurement(view, at: .large)
        host.overrideUserInterfaceStyle = .light
        host.additionalSafeAreaInsets = .zero
        host.view.frame = CGRect(x: 0, y: 0, width: 390, height: height)
        host.view.backgroundColor = .systemGroupedBackground

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: host.view.frame)
        window.frame = host.view.frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        for _ in 0..<5 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try? await Task.sleep(nanoseconds: 40_000_000)
        }

        func findScrollView(in root: UIView) -> UIScrollView? {
            if let s = root as? UIScrollView { return s }
            for sub in root.subviews {
                if let found = findScrollView(in: sub) { return found }
            }
            return nil
        }

        if let scrollView = findScrollView(in: host.view) {
            let maxOffsetY = max(0, scrollView.contentSize.height - scrollView.bounds.height)
            let targetY = min(maxOffsetY, max(0, maxOffsetY * scrollFraction))
            scrollView.setContentOffset(CGPoint(x: 0, y: targetY), animated: false)
            for _ in 0..<4 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                try? await Task.sleep(nanoseconds: 30_000_000)
            }
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(bounds: host.view.bounds, format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
    }

    private func ocrText(_ image: UIImage) throws -> String {
        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: " ")
            .replacingOccurrences(of: "•", with: "·")
    }

    func testFunPairAt390UsesBothTitlesAndClassWithoutNumbers() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let payload = try decoder.decode(UnifiedCardPayload14562.self, from: Data("""
        {
          "layout": "fun_pair", "context_line": "Rivals",
          "card_a": {"label": "A", "title": "Blue orchard", "preview_rows": [{"label": "Ignore", "percent": 12}]},
          "card_b": {"label": "B", "title": "Gold orchard"}
        }
        """.utf8))
        let pair = UnifiedLabelCard14562(kind: "compare_pair", prompt: "Fun together?", card: payload)
            .padding(16)
            .frame(width: 390)
            .background(Color.pageBackground)
        let rendered = try ocrText(renderAt390(root: pair, style: .light, dynamicTypeSize: .large, height: 420))
            .lowercased()
        for word in ["rivals", "blue", "gold"] {
            XCTAssertTrue(rendered.contains(word), rendered)
        }
        XCTAssertFalse(rendered.contains("ignore") || rendered.contains("%"))
    }

    func testCall371Item7FormatsRawISODatesAcrossCardKindsInReadersFormat() throws {
        let exportDir = "/tmp/bf-call371-item7-renders"
        let shouldExport = FileManager.default.fileExists(atPath: "\(exportDir)/.capture-after")

        XCTAssertEqual(UnifiedLabelCard14562.formattedEyebrowDate("2028-07-26"), "Jul 26, 2028")
        XCTAssertEqual(UnifiedLabelCard14562.formattedEyebrowDate("2028-07-26T00:00:00Z"), "Jul 26, 2028")
        XCTAssertEqual(UnifiedLabelCard14562.formattedEyebrowDate("2028-02-30"), "2028-02-30")
        XCTAssertEqual(UnifiedLabelCard14562.formattedEyebrowDate("Nov 30, 2025"), "Nov 30, 2025")
        XCTAssertEqual(UnifiedLabelCard14562.formattedEyebrowDate("2026–27 Season"), "2026–27 Season")

        let singleCard = UnifiedLabelCard14562(
            kind: "keep_fix_drop",
            prompt: "Worth showing in Discover?",
            card: UnifiedCardPayload14562(
                marketId: nil,
                title: "Will Northbridge Lab open a third studio?",
                headline: "Northbridge Lab 62% to open a third studio",
                source: "blended",
                category: "Tech",
                dateLine: "2028-07-26",
                layout: "binary",
                previewRows: [
                    ReaderCardRow14562(label: "Yes", percent: 62, displayValue: nil),
                    ReaderCardRow14562(label: "No", percent: 38, displayValue: nil),
                ],
                footerNote: "Blended from prediction markets",
                probabilityText: nil,
                outcomes: nil,
                rulesNote: nil,
                claimText: nil,
                issueContext: nil,
                contextLine: nil,
                cardA: nil,
                cardB: nil,
                whatToCheck: ["Check if a casual reader understands what happens next."]
            )
        )
        .padding(16)
        .frame(width: 390)
        .background(Color.pageBackground)

        let singleImage = renderAt390(root: singleCard, style: .light, dynamicTypeSize: .large, height: 420)
        let singleText = try ocrText(singleImage)
        XCTAssertFalse(singleText.contains("2028-07-26"), "Raw ISO date leaked in keep_fix_drop: \(singleText)")
        XCTAssertTrue(singleText.contains("TECH · JUL 26, 2028"), "Expected formatted top line in keep_fix_drop: \(singleText)")

        let claimCard = UnifiedLabelCard14562(
            kind: "claim_truth",
            prompt: "Is this claim true?",
            card: UnifiedCardPayload14562(
                marketId: 900001,
                title: "Harbor Cinema weekend opening threshold",
                headline: nil,
                source: nil,
                category: "Entertainment",
                dateLine: "2028-07-26",
                layout: nil,
                previewRows: nil,
                footerNote: nil,
                probabilityText: nil,
                outcomes: ["Yes", "No"],
                rulesNote: "Counts Friday-Sunday box office.",
                claimText: "Opens before summer 2029.",
                issueContext: nil,
                contextLine: nil,
                cardA: nil,
                cardB: nil,
                whatToCheck: ["Check the summary claim."]
            )
        )
        .padding(16)
        .frame(width: 390)
        .background(Color.pageBackground)

        let claimText = try ocrText(renderAt390(root: claimCard, style: .light, dynamicTypeSize: .large, height: 460))
        XCTAssertFalse(claimText.contains("2028-07-26"), "Raw ISO date leaked in claim_truth: \(claimText)")
        XCTAssertTrue(claimText.contains("ENTERTAINMENT · JUL 26, 2028"), "Expected formatted top line in claim_truth: \(claimText)")

        let pairCard = UnifiedLabelCard14562(
            kind: "compare_pair",
            prompt: "Which framing is clearer?",
            card: UnifiedCardPayload14562(
                marketId: nil,
                title: nil,
                headline: nil,
                source: nil,
                category: nil,
                dateLine: nil,
                layout: nil,
                previewRows: nil,
                footerNote: nil,
                probabilityText: nil,
                outcomes: nil,
                rulesNote: nil,
                claimText: nil,
                issueContext: nil,
                contextLine: nil,
                cardA: ComparePairSide14562(
                    label: "Card A",
                    category: "Science",
                    eyebrowDate: "2028-07-26",
                    title: "Redwood Observatory mirror alignment",
                    headline: nil,
                    layout: "binary",
                    previewRows: [
                        ReaderCardRow14562(label: "Yes", percent: 71, displayValue: nil),
                        ReaderCardRow14562(label: "No", percent: 29, displayValue: nil),
                    ],
                    footerNote: nil,
                    subtitle: nil,
                    bullets: nil
                ),
                cardB: ComparePairSide14562(
                    label: "Card B",
                    category: "Science",
                    eyebrowDate: "Nov 30, 2025",
                    title: "Redwood Observatory test launch",
                    headline: nil,
                    layout: "binary",
                    previewRows: [
                        ReaderCardRow14562(label: "Yes", percent: 55, displayValue: nil),
                        ReaderCardRow14562(label: "No", percent: 45, displayValue: nil),
                    ],
                    footerNote: nil,
                    subtitle: nil,
                    bullets: nil
                ),
                whatToCheck: ["Compare which card is clearer on a phone."]
            )
        )
        .padding(16)
        .frame(width: 390)
        .background(Color.pageBackground)

        let pairText = try ocrText(renderAt390(root: pairCard, style: .light, dynamicTypeSize: .large, height: 680))
        XCTAssertFalse(pairText.contains("2028-07-26"), "Raw ISO date leaked in compare_pair: \(pairText)")
        XCTAssertTrue(pairText.contains("SCIENCE · JUL 26, 2028"), "Expected formatted top line in compare_pair A: \(pairText)")
        XCTAssertTrue(pairText.contains("SCIENCE · NOV 30, 2025"), "Expected preserved date in compare_pair B: \(pairText)")

        if shouldExport {
            try FileManager.default.createDirectory(atPath: exportDir, withIntermediateDirectories: true)
            try XCTUnwrap(singleImage.pngData()).write(to: URL(fileURLWithPath: "\(exportDir)/after-card-date-390.png"))
        }
    }


    func testCall371Item3IntroShowsOncePerSetAndReopensFromHowToAnswer() throws {
        let suiteName = "DailyLabelingIntro371Tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let exportDir = "/tmp/bf-call371-item3-renders"
        let shouldExport = FileManager.default.fileExists(atPath: "\(exportDir)/.capture-after")

        func ocrText(_ image: UIImage) throws -> String {
            let cg = try XCTUnwrap(image.cgImage)
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate
            req.usesLanguageCorrection = false
            try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
            return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
        }

        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(id: 903, email: "helper@example.com", displayName: "Listed Helper", photoUrl: nil, onboardingCompleted: true, createdAt: nil),
            accessLevel: "labeler"
        )
        let base = Self.sampleBatchDetail(itemCount: 2, title: "Discover cards")
        let freshDetail = UnifiedBatchDetailResponse14562(
            batchId: base.batchId,
            surface: base.surface,
            questionKind: base.questionKind,
            title: base.title,
            shortLabel: "Mixed cards",
            intro: base.intro,
            instructions: base.instructions,
            choices: [
                LabelChoiceSpec14562(value: "keep", label: "Keep", hint: "Good as it is."),
                LabelChoiceSpec14562(value: "fix", label: "Fix", hint: "Good subject, wrong words."),
                LabelChoiceSpec14562(value: "drop", label: "Drop", hint: "Wrong or broken."),
            ],
            examples: [], // Call 369 sets carry no practice cards and still get the intro screen
            totalItems: 2,
            alreadyCompleted: 0,
            checkScore: nil,
            dailyStreak: 0,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            items: base.items
        )

        // 1. Fresh set, never seen by user 903 -> intro screen shows with prompt, choices + lines, card count.
        XCTAssertTrue(DailyLabelingIntroGate371.shouldShowAutomatically(detail: freshDetail, userId: 903, defaults: defaults))
        let introView = DailyLabelingView14562(
            viewModelForTest: DailyLabelingViewModel14562(
                preloadedDetail: freshDetail,
                batches: Self.sampleBatchList(remaining: 2).batches
            ),
            introDefaultsForTest: defaults
        )
        .environmentObject(auth)
        .frame(width: 390)
        .background(Color.pageBackground)

        let introImg = renderAt390(root: introView, style: .light, dynamicTypeSize: .large, height: 844)
        let introText = try ocrText(introImg)
        for expected in [
            "Should a casual fan see this card on Discover today?",
            "Keep cards that are clear, timely, and accurate.",
            "Fix cards with confusing text or minor wording issues.",
            "2 cards",
            "Keep", "Good as it is.",
            "Fix", "Good subject, wrong words.",
            "Drop", "Wrong or broken.",
            "Start cards",
        ] {
            XCTAssertTrue(introText.contains(expected), "Intro screen missing '\(expected)': \(introText)")
        }
        XCTAssertFalse(introText.contains("Nuggets 62% favorite on the road"), "Card 1 must wait behind Start cards: \(introText)")

        // 2. Marking seen suppresses auto-intro for (user 903, same batchId), shows Card 1 + "How to answer" link.
        DailyLabelingIntroGate371.markSeen(userId: 903, batchId: freshDetail.batchId, defaults: defaults)
        XCTAssertFalse(DailyLabelingIntroGate371.shouldShowAutomatically(detail: freshDetail, userId: 903, defaults: defaults))
        // Other person OR other batch still sees intro once.
        XCTAssertTrue(DailyLabelingIntroGate371.shouldShowAutomatically(detail: freshDetail, userId: 904, defaults: defaults))
        let otherBatch = UnifiedBatchDetailResponse14562(
            batchId: "other-batch-371",
            surface: freshDetail.surface,
            questionKind: freshDetail.questionKind,
            title: freshDetail.title,
            shortLabel: freshDetail.shortLabel,
            intro: freshDetail.intro,
            instructions: [],
            choices: freshDetail.choices,
            examples: [],
            totalItems: 2,
            alreadyCompleted: 0,
            checkScore: nil,
            dailyStreak: 0,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            items: freshDetail.items
        )
        XCTAssertTrue(DailyLabelingIntroGate371.shouldShowAutomatically(detail: otherBatch, userId: 903, defaults: defaults))

        let cardView = DailyLabelingView14562(
            viewModelForTest: DailyLabelingViewModel14562(
                preloadedDetail: freshDetail,
                batches: Self.sampleBatchList(remaining: 2).batches
            ),
            introDefaultsForTest: defaults
        )
        .environmentObject(auth)
        .frame(width: 390)
        .background(Color.pageBackground)

        let cardImg = renderAt390(root: cardView, style: .light, dynamicTypeSize: .large, height: 844)
        let cardText = try ocrText(cardImg)
        XCTAssertTrue(cardText.contains("Nuggets 62% favorite on the road"), "Expected Card 1 after intro seen: \(cardText)")
        XCTAssertTrue(cardText.contains("How to answer"), "Expected 'How to answer' link on card: \(cardText)")
        XCTAssertFalse(cardText.contains("0 worked examples"), "Call 369 empty-examples set must not show 0 worked examples: \(cardText)")

        // 3. Reopening via "How to answer" displays intro with "Back to card".
        let reopenedView = DailyLabelingView14562(
            viewModelForTest: DailyLabelingViewModel14562(
                preloadedDetail: freshDetail,
                batches: Self.sampleBatchList(remaining: 2).batches
            ),
            introDefaultsForTest: defaults,
            showIntroForTest: true
        )
        .environmentObject(auth)
        .frame(width: 390)
        .background(Color.pageBackground)
        let reopenedText = try ocrText(renderAt390(root: reopenedView, style: .light, dynamicTypeSize: .large, height: 844))
        XCTAssertTrue(reopenedText.contains("Back to card"), "Reopened intro should offer Back to card: \(reopenedText)")

        if shouldExport {
            try FileManager.default.createDirectory(atPath: exportDir, withIntermediateDirectories: true)
            try XCTUnwrap(introImg.pngData()).write(to: URL(fileURLWithPath: "\(exportDir)/after-intro-item3-390.png"))
            try XCTUnwrap(cardImg.pngData()).write(to: URL(fileURLWithPath: "\(exportDir)/after-card-link-item3-390.png"))
        }
    }

    func testCall371Item4AndCall373Part3EndScreenOrderUsedForSavedAndNextWaitingSet() async throws {
        let exportDir = "/tmp/bf-call371-item4-renders"
        let shouldExport = FileManager.default.fileExists(atPath: "\(exportDir)/.capture-after")

        // 1. Decode optional `used_for` when supplied and allow omission cleanly.
        let listJSON = """
        {
          "grader": "helper",
          "daily_streak": 4,
          "batches": [
            {
              "batch_id": "label-triage-daily-2026-12-04",
              "surface": "label_triage",
              "question_kind": "keep_fix_drop",
              "title": "Discover cards",
              "short_label": "Today's set",
              "intro": "Check cards.",
              "example_count": 0,
              "total_items": 5,
              "completed_count": 5,
              "used_for": "Trains which market cards appear at the top of Discover."
            }
          ]
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        let decodedList = try dec.decode(UnifiedBatchListResponse14562.self, from: Data(listJSON.utf8))
        XCTAssertEqual(decodedList.batches.first?.usedFor, "Trains which market cards appear at the top of Discover.")

        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(id: 903, email: "helper@example.com", displayName: "Listed Helper", photoUrl: nil, onboardingCompleted: true, createdAt: nil),
            accessLevel: "labeler"
        )

        let baseDone = Self.sampleBatchDetail(itemCount: 0, title: "Discover cards")
        let doneWithUsedFor = UnifiedBatchDetailResponse14562(
            batchId: baseDone.batchId,
            surface: baseDone.surface,
            questionKind: baseDone.questionKind,
            title: baseDone.title,
            shortLabel: baseDone.shortLabel,
            intro: baseDone.intro,
            instructions: baseDone.instructions,
            choices: baseDone.choices,
            examples: baseDone.examples,
            totalItems: baseDone.totalItems,
            alreadyCompleted: baseDone.alreadyCompleted,
            checkScore: baseDone.checkScore,
            dailyStreak: baseDone.dailyStreak,
            flaggedResolvedCount: baseDone.flaggedResolvedCount,
            flaggedResolvedMessage: "1 card you flagged was changed this week",
            items: [],
            usedFor: "Trains which market cards appear at the top of Discover."
        )
        let nextWaiting = UnifiedBatchSummaryOption14562(
            batchId: "label-rodeo-v1",
            surface: "rodeo",
            questionKind: "keep_fix_drop",
            title: "Rodeo cards",
            shortLabel: "Rodeo",
            intro: "Check Rodeo picks.",
            exampleCount: 0,
            totalItems: 10,
            completedCount: 3
        )

        func recognizeObservations(_ image: UIImage) throws -> [(text: String, box: CGRect)] {
            let cg = try XCTUnwrap(image.cgImage)
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate
            req.usesLanguageCorrection = false
            try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
            return (req.results ?? []).compactMap { obs in
                guard let top = obs.topCandidates(1).first?.string else { return nil }
                return (top, obs.boundingBox)
            }
        }

        let view = DailyLabelingView14562(
            viewModelForTest: DailyLabelingViewModel14562(
                preloadedDetail: doneWithUsedFor,
                batches: Self.sampleBatchList(remaining: 0).batches + [nextWaiting]
            )
        )
        .environmentObject(auth)
        .frame(width: 390)
        .background(Color.pageBackground)

        let image = renderAt390(root: view, style: .light, dynamicTypeSize: .large, height: 844)
        let obs = try recognizeObservations(image)
        let joined = obs.map(\.text).joined(separator: " ")

        XCTAssertFalse(joined.contains("Saved under owner"), "Old saved line leaked: \(joined)")
        XCTAssertFalse(joined.contains("separate helper pool"), "Old saved line leaked: \(joined)")

        func midY(containing needle: String, below upperY: CGFloat = 1.0) throws -> CGFloat {
            let match = try XCTUnwrap(
                obs.first(where: { $0.box.midY < upperY && $0.text.contains(needle) }),
                "Missing '\(needle)' below \(upperY) in end screen: \(obs.map(\.text))"
            )
            return match.box.midY
        }

        // Strict Call 371 item 4 + Call 373 part 3 vertical order (higher Vision midY = higher on screen).
        let yAnswered = try midY(containing: "You answered 5 of 5 cards.")
        let yChecks = try midY(containing: "Hidden test cards: 2 of 2 right.", below: yAnswered)
        let yUsedFor = try midY(containing: "Trains which market cards", below: yAnswered)
        let yFlags = try midY(containing: "Flags that changed a card:", below: yAnswered)
        let ySaved = try midY(containing: "Saved.", below: yAnswered)
        let yNext = try midY(containing: "Next waiting set: Rodeo (7 left)", below: yAnswered)

        XCTAssertGreaterThan(yAnswered, yChecks)
        XCTAssertGreaterThan(yChecks, yUsedFor)
        XCTAssertGreaterThan(yUsedFor, yFlags)
        XCTAssertGreaterThan(yFlags, ySaved)
        XCTAssertGreaterThan(ySaved, yNext)

        // 2. When `used_for` is absent, show non-blank plain-words fallback; omit next button when no waiting set remains.
        let fallbackView = DailyLabelingView14562(
            viewModelForTest: DailyLabelingViewModel14562(
                preloadedDetail: Self.sampleBatchDetail(itemCount: 0, title: "Discover cards"),
                batches: Self.sampleBatchList(remaining: 0).batches
            )
        )
        .environmentObject(auth)
        .frame(width: 390)
        .background(Color.pageBackground)

        let fallbackJoined = try recognizeObservations(
            renderAt390(root: fallbackView, style: .light, dynamicTypeSize: .large, height: 844)
        ).map(\.text).joined(separator: " ")
        XCTAssertTrue(fallbackJoined.contains("This set does not yet list what it is used for."), "Expected non-blank fallback when used_for is absent: \(fallbackJoined)")
        XCTAssertFalse(fallbackJoined.contains("Next waiting set:"), "Next waiting set button must not show when no waiting set exists: \(fallbackJoined)")

        // 3. Selecting the next waiting set switches to it cleanly.
        var selectedBatches: [String] = []
        let switchVM = DailyLabelingViewModel14562(
            fetchBatchesHandler: {
                UnifiedBatchListResponse14562(
                    grader: "helper",
                    allowedCategories: nil,
                    dailyStreak: 4,
                    flaggedResolvedCount: 0,
                    flaggedResolvedMessage: nil,
                    dailyStatusMessage: nil,
                    batches: Self.sampleBatchList(remaining: 0).batches + [nextWaiting]
                )
            },
            fetchBatchDetailHandler: { batchId in
                selectedBatches.append(batchId)
                return batchId == nextWaiting.batchId
                    ? Self.sampleBatchDetail(itemCount: 1, batchId: nextWaiting.batchId, title: "Rodeo cards")
                    : doneWithUsedFor
            }
        )
        try await switchVM.selectBatch(nextWaiting.batchId)
        XCTAssertEqual(selectedBatches, [nextWaiting.batchId])
        XCTAssertEqual(switchVM.selectedBatchId, nextWaiting.batchId)
        XCTAssertEqual(switchVM.remainingCount, 1)

        if shouldExport {
            try FileManager.default.createDirectory(atPath: exportDir, withIntermediateDirectories: true)
            try XCTUnwrap(image.pngData()).write(to: URL(fileURLWithPath: "\(exportDir)/after-end-screen-390.png"))
        }
    }

    // MARK: - Call 475 Wording Digest

    func testIdeasBatchesSendDisplayedTitleSha256AndOrdinaryBatchesOmitIt() async throws {
        let trimmedTitle = "Will it snow at Paperport Extra 1?"
        let expectedSha = SHA256.hash(data: Data(trimmedTitle.utf8))
            .map { String(format: "%02x", $0) }
            .joined()

        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase

        for batchId in ["label-guess-ideas-v1-daily-2026-12-19", "label-guess-ideas-v1-extra-01"] {
            let item = UnifiedLabelItem14562(
                itemKey: "fun:kalshi:extra-1",
                position: 1,
                kind: "keep_fix_drop",
                prompt: "Should this card be in the game?",
                card: UnifiedCardPayload14562(
                    marketId: nil,
                    title: "  \(trimmedTitle)  ",
                    headline: nil,
                    source: "kalshi",
                    category: "Weather",
                    dateLine: nil,
                    layout: nil,
                    previewRows: nil,
                    footerNote: nil,
                    probabilityText: nil,
                    outcomes: nil,
                    rulesNote: nil,
                    claimText: nil,
                    issueContext: nil,
                    contextLine: nil,
                    cardA: nil,
                    cardB: nil,
                    whatToCheck: nil
                ),
                choices: [LabelChoiceSpec14562(value: "keep", label: "Keep", hint: "")]
            )
            let detail = UnifiedBatchDetailResponse14562(
                batchId: batchId,
                surface: "label_triage",
                questionKind: "keep_fix_drop",
                title: "Extra set",
                shortLabel: "Extra",
                intro: "Check each card.",
                instructions: ["Pick one."],
                choices: [LabelChoiceSpec14562(value: "keep", label: "Keep", hint: "")],
                examples: [],
                totalItems: 1,
                alreadyCompleted: 0,
                checkScore: nil,
                dailyStreak: 0,
                flaggedResolvedCount: 0,
                flaggedResolvedMessage: nil,
                items: [item],
                usedFor: nil
            )
            var captured: UnifiedLabelAnswerRequest14562?
            let vm = DailyLabelingViewModel14562(
                fetchBatchesHandler: { Self.sampleBatchList(remaining: 1) },
                fetchBatchDetailHandler: { _ in detail },
                submitAnswerHandler: { req in
                    captured = req
                    return UnifiedLabelAnswerResponse14562(
                        status: "ok",
                        batchId: req.batchId,
                        surface: detail.surface,
                        itemKey: req.itemKey,
                        position: req.position,
                        answer: req.answer,
                        grader: "helper",
                        expert: false,
                        checkFeedback: nil,
                        checkScore: nil,
                        dailyStreak: 0
                    )
                }
            )
            try await vm.selectBatch(batchId)
            await vm.submit(choice: LabelChoiceSpec14562(value: "keep", label: "Keep", hint: ""))

            let req = try XCTUnwrap(captured)
            XCTAssertEqual(req.displayedTitleSha256, expectedSha)
            let encoded = try JSONSerialization.jsonObject(with: encoder.encode(req)) as? [String: Any]
            XCTAssertEqual(encoded?["displayed_title_sha256"] as? String, expectedSha)
        }

        let ordinaryDetail = Self.sampleBatchDetail(itemCount: 1, batchId: "label-triage-daily-2026-12-04")
        var ordinaryCaptured: UnifiedLabelAnswerRequest14562?
        let ordinaryVM = DailyLabelingViewModel14562(
            fetchBatchesHandler: { Self.sampleBatchList(remaining: 1) },
            fetchBatchDetailHandler: { _ in ordinaryDetail },
            submitAnswerHandler: { req in
                ordinaryCaptured = req
                return UnifiedLabelAnswerResponse14562(
                    status: "ok",
                    batchId: req.batchId,
                    surface: ordinaryDetail.surface,
                    itemKey: req.itemKey,
                    position: req.position,
                    answer: req.answer,
                    grader: "helper",
                    expert: false,
                    checkFeedback: nil,
                    checkScore: nil,
                    dailyStreak: 0
                )
            }
        )
        try await ordinaryVM.selectBatch("label-triage-daily-2026-12-04")
        await ordinaryVM.submit(choice: ordinaryDetail.choices[0])

        let ordinaryReq = try XCTUnwrap(ordinaryCaptured)
        XCTAssertNil(ordinaryReq.displayedTitleSha256)
        let ordinaryJSON = try JSONSerialization.jsonObject(with: encoder.encode(ordinaryReq)) as? [String: Any]
        XCTAssertNil(ordinaryJSON?["displayed_title_sha256"])

        let listQuery = APIClient.unifiedLabelBatchesQuery14562()
        XCTAssertEqual(listQuery["cu_inbox"], "1")
        XCTAssertEqual(listQuery["ideas_wording_digest"], "1")
        XCTAssertNil(listQuery["retro_assignment_digest"])
    }


    // MARK: - Helpers

    private func renderAt390<V: View>(
        root: V,
        style: UIUserInterfaceStyle,
        dynamicTypeSize: DynamicTypeSize,
        height: CGFloat
    ) -> UIImage {
        let host = hostForMeasurement(root, at: dynamicTypeSize)
        let frame = CGRect(x: 0, y: 0, width: 390, height: height)
        host.view.frame = frame

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = style
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: frame.size, format: fmt).image { _ in
            host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
    }

    private static func sampleBatchList(remaining: Int) -> UnifiedBatchListResponse14562 {
        UnifiedBatchListResponse14562(
            grader: "helper",
            allowedCategories: ["sports", "politics"],
            dailyStreak: 4,
            flaggedResolvedCount: 1,
            flaggedResolvedMessage: "1 card you flagged was changed this week",
            dailyStatusMessage: nil,
            batches: [
                UnifiedBatchSummaryOption14562(
                    batchId: "label-triage-daily-2026-12-04",
                    surface: "label_triage",
                    questionKind: "keep_fix_drop",
                    title: "Today's Discover Cards",
                    shortLabel: "Today's set",
                    intro: "Check each Discover card as a casual reader sees it.",
                    exampleCount: 1,
                    totalItems: 5,
                    completedCount: max(0, 5 - remaining)
                )
            ]
        )
    }

    private static func sampleBatchDetail(
        itemCount: Int,
        batchId: String = "label-triage-daily-2026-12-04",
        title: String = "Today's Discover Cards"
    ) -> UnifiedBatchDetailResponse14562 {
        let card1 = UnifiedLabelItem14562(
            itemKey: "card-1",
            position: 1,
            kind: "keep_fix_drop",
            prompt: "Should a casual fan see this card on Discover today?",
            card: UnifiedCardPayload14562(
                marketId: nil,
                title: "Lakers vs. Nuggets — Winner",
                headline: "Nuggets 62% favorite on the road",
                source: "blended",
                category: "NBA",
                dateLine: "Tonight · 7:00 PM PT",
                layout: "binary",
                previewRows: [
                    ReaderCardRow14562(label: "Nuggets", percent: 62, displayValue: nil),
                    ReaderCardRow14562(label: "Lakers", percent: 38, displayValue: nil),
                ],
                footerNote: "Blended from sportsbooks and prediction markets",
                probabilityText: nil,
                outcomes: nil,
                rulesNote: nil,
                claimText: nil,
                issueContext: nil,
                contextLine: nil,
                cardA: nil,
                cardB: nil,
                whatToCheck: ["Check whether headline, team names, and percentages match."]
            )
        )
        let card2 = UnifiedLabelItem14562(
            itemKey: "card-2",
            position: 2,
            kind: "keep_fix_drop",
            prompt: "Should a casual fan see this card on Discover today?",
            card: UnifiedCardPayload14562(
                marketId: nil,
                title: "2028 Presidential Election Winner",
                headline: nil,
                source: "blended",
                category: "Politics",
                dateLine: "Nov 2028",
                layout: "rows",
                previewRows: [
                    ReaderCardRow14562(label: "Candidate A", percent: 34, displayValue: nil),
                    ReaderCardRow14562(label: "Candidate B", percent: 29, displayValue: nil),
                ],
                footerNote: nil,
                probabilityText: nil,
                outcomes: nil,
                rulesNote: nil,
                claimText: nil,
                issueContext: nil,
                contextLine: nil,
                cardA: nil,
                cardB: nil,
                whatToCheck: ["Check that labels are clear without insider jargon."]
            )
        )
        let items = Array([card1, card2].prefix(itemCount))
        return UnifiedBatchDetailResponse14562(
            batchId: batchId,
            surface: "label_triage",
            questionKind: "keep_fix_drop",
            title: title,
            shortLabel: "Today's set",
            intro: "Check each Discover card as a casual reader sees it.",
            instructions: [
                "Keep cards that are clear, timely, and accurate.",
                "Fix cards with confusing text or minor wording issues."
            ],
            choices: [
                LabelChoiceSpec14562(value: "keep", label: "Keep", hint: "Clear and accurate"),
                LabelChoiceSpec14562(value: "fix", label: "Fix", hint: "Needs small repair"),
                LabelChoiceSpec14562(value: "drop", label: "Drop", hint: "Broken or outdated"),
            ],
            examples: [
                UnifiedLabelExample14562(
                    itemKey: "ex-1",
                    kind: "keep_fix_drop",
                    prompt: "Should a casual fan see this card?",
                    card: card1.card,
                    correctAnswer: "keep",
                    ruleTip: "Matches headline and odds cleanly.",
                    explanation: "Teams, date, and blended percentage all read clearly."
                )
            ],
            totalItems: 5,
            alreadyCompleted: 5 - items.count,
            checkScore: CheckScoreSummary14562(checksCorrect: 2, checksTotal: 2, accuracyPct: 100),
            dailyStreak: 4,
            flaggedResolvedCount: 1,
            flaggedResolvedMessage: "1 card you flagged was changed this week",
            items: items
        )
    }

    func testOutOfOrderBatchDetailLoadDoesNotOverwriteNewerSelection() async throws {
        var gateStartedContinuation: CheckedContinuation<Void, Never>?
        var releaseAContinuation: CheckedContinuation<Void, Never>?

        let batchAList = UnifiedBatchListResponse14562(
            grader: "helper",
            allowedCategories: nil,
            dailyStreak: 4,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            dailyStatusMessage: nil,
            batches: [
                UnifiedBatchSummaryOption14562(
                    batchId: "batch-a",
                    surface: "label_triage",
                    questionKind: "keep_fix_drop",
                    title: "Batch A",
                    shortLabel: "A",
                    intro: "A",
                    exampleCount: 0,
                    totalItems: 1,
                    completedCount: 0
                ),
                UnifiedBatchSummaryOption14562(
                    batchId: "batch-b",
                    surface: "label_triage",
                    questionKind: "keep_fix_drop",
                    title: "Batch B",
                    shortLabel: "B",
                    intro: "B",
                    exampleCount: 0,
                    totalItems: 2,
                    completedCount: 0
                ),
            ]
        )

        let vm = DailyLabelingViewModel14562(
            fetchBatchesHandler: { batchAList },
            fetchBatchDetailHandler: { batchId in
                if batchId == "batch-a" {
                    await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
                        releaseAContinuation = cont
                        gateStartedContinuation?.resume()
                        gateStartedContinuation = nil
                    }
                    return Self.sampleBatchDetail(itemCount: 1, batchId: "batch-a")
                }
                return Self.sampleBatchDetail(itemCount: 2, batchId: "batch-b")
            }
        )

        let taskA = Task {
            try await vm.selectBatch("batch-a")
        }
        await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
            if releaseAContinuation != nil {
                cont.resume()
            } else {
                gateStartedContinuation = cont
            }
        }

        // Newer selection finishes before stale batch-a resolves.
        try await vm.selectBatch("batch-b")
        XCTAssertEqual(vm.selectedBatchId, "batch-b")
        XCTAssertEqual(vm.detail?.batchId, "batch-b")
        XCTAssertEqual(vm.remainingItems.count, 2)

        releaseAContinuation?.resume()
        releaseAContinuation = nil
        try await taskA.value

        // Late arrival of batch-a must not overwrite batch-b.
        XCTAssertEqual(vm.selectedBatchId, "batch-b")
        XCTAssertEqual(vm.detail?.batchId, "batch-b")
        XCTAssertEqual(vm.remainingItems.count, 2)
    }

    func testReloadIfPacificDayChangedReplacesYesterdayBatchAcrossMidnight() async {
        var currentDayPT = "2026-12-05"
        var listFetches = 0

        let vm = DailyLabelingViewModel14562(
            fetchBatchesHandler: {
                listFetches += 1
                let activeId = "label-triage-daily-\(currentDayPT)"
                return UnifiedBatchListResponse14562(
                    grader: "helper",
                    allowedCategories: nil,
                    dailyStreak: 4,
                    flaggedResolvedCount: 0,
                    flaggedResolvedMessage: nil,
                    dailyStatusMessage: nil,
                    batches: [
                        UnifiedBatchSummaryOption14562(
                            batchId: activeId,
                            surface: "label_triage",
                            questionKind: "keep_fix_drop",
                            title: "Set \(currentDayPT)",
                            shortLabel: currentDayPT,
                            intro: "Intro",
                            exampleCount: 0,
                            totalItems: 2,
                            completedCount: 0
                        )
                    ]
                )
            },
            fetchBatchDetailHandler: { batchId in
                Self.sampleBatchDetail(itemCount: 2, batchId: batchId)
            },
            pacificDayProvider: { currentDayPT }
        )

        await vm.load()
        XCTAssertEqual(listFetches, 1)
        XCTAssertEqual(vm.selectedBatchId, "label-triage-daily-2026-12-05")
        XCTAssertEqual(vm.detail?.batchId, "label-triage-daily-2026-12-05")

        // Calling on the same Pacific day does not disturb the open set.
        await vm.reloadIfPacificDayChanged()
        XCTAssertEqual(listFetches, 1)
        XCTAssertEqual(vm.detail?.batchId, "label-triage-daily-2026-12-05")

        // Pacific midnight crosses -> yesterday's open set reloads to today's batch.
        currentDayPT = "2026-12-06"
        await vm.reloadIfPacificDayChanged()
        XCTAssertEqual(listFetches, 2)
        XCTAssertEqual(vm.selectedBatchId, "label-triage-daily-2026-12-06")
        XCTAssertEqual(vm.detail?.batchId, "label-triage-daily-2026-12-06")
    }

    func test14562Outside100WalksAll126CardsWithValidPerCardChoicesAndPrompts() async throws {
        // Exact mirror of backend/app/utils/outside_test_set.py OUTSIDE_KIND_TO_DB / encode_outside_grade.
        let encodeOutsideGrade: (String, String) -> String? = { kind, answer in
            let norm = answer.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            switch (kind, norm) {
            case ("discover_single", "shareable"): return "shareable"
            case ("discover_single", "interesting"): return "interesting"
            case ("discover_single", "neither"): return "neither"
            case ("grouping_judge", "amazing"): return "shareable"
            case ("grouping_judge", "fine"): return "interesting"
            case ("grouping_judge", "no"): return "neither"
            case ("keep_fix_drop", "great"): return "great"
            case ("keep_fix_drop", "keep"): return "shareable"
            case ("keep_fix_drop", "fix"): return "interesting"
            case ("keep_fix_drop", "dull"): return "dull"
            case ("keep_fix_drop", "drop"): return "neither"
            case ("compare_pair", "a"): return "shareable"
            case ("compare_pair", "tie"): return "interesting"
            case ("compare_pair", "b"): return "neither"
            default: return nil
            }
        }

        let fixtureURL = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("Fixtures")
            .appendingPathComponent("outside_100_batch_payload_14562.json")
        let data = try Data(contentsOf: fixtureURL)
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let detail = try decoder.decode(UnifiedBatchDetailResponse14562.self, from: data)

        XCTAssertEqual(detail.batchId, "label-outside-test-100-v1")
        XCTAssertEqual(detail.items.count, 126, "100-cards fixture should hold all 126 cards")

        let summary = UnifiedBatchSummaryOption14562(
            batchId: detail.batchId,
            surface: detail.surface,
            questionKind: detail.questionKind,
            title: detail.title,
            shortLabel: detail.shortLabel,
            intro: detail.intro,
            exampleCount: detail.examples.count,
            totalItems: detail.totalItems,
            completedCount: detail.alreadyCompleted
        )

        let listResponse = UnifiedBatchListResponse14562(
            grader: "helper",
            allowedCategories: nil,
            dailyStreak: detail.dailyStreak,
            flaggedResolvedCount: detail.flaggedResolvedCount,
            flaggedResolvedMessage: detail.flaggedResolvedMessage,
            dailyStatusMessage: nil,
            batches: [summary]
        )

        var submittedKinds: [String: Int] = [:]
        var submittedCount = 0

        let vm = DailyLabelingViewModel14562(
            fetchBatchesHandler: { listResponse },
            fetchBatchDetailHandler: { _ in detail },
            submitAnswerHandler: { req in
                guard let matching = detail.items.first(where: { $0.itemKey == req.itemKey }) else {
                    throw NSError(domain: "Outside100Mock", code: 404, userInfo: [NSLocalizedDescriptionKey: "unknown item"])
                }
                guard encodeOutsideGrade(matching.kind, req.answer) != nil else {
                    throw NSError(
                        domain: "Outside100Mock",
                        code: 422,
                        userInfo: [
                            NSLocalizedDescriptionKey: "Refused pos \(req.position) (\(matching.itemKey), kind=\(matching.kind)): invalid answer '\(req.answer)'",
                        ]
                    )
                }
                submittedKinds[matching.kind, default: 0] += 1
                submittedCount += 1
                return UnifiedLabelAnswerResponse14562(
                    // The route stores the encoded grade but echoes the submitted choice.
                    status: "ok",
                    batchId: req.batchId,
                    surface: detail.surface,
                    itemKey: req.itemKey,
                    position: req.position,
                    answer: req.answer,
                    grader: req.grader ?? "helper",
                    expert: req.expert,
                    checkFeedback: nil,
                    checkScore: nil,
                    dailyStreak: nil
                )
            }
        )
        await vm.load(preferredBatchId: detail.batchId)

        for step in 1...126 {
            let item = try XCTUnwrap(vm.currentItem, "Expected item at step \(step)")
            let prompt = detail.effectivePrompt(for: item)
            XCTAssertFalse(
                prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                "Card \(item.position) (\(item.itemKey)) prompt/question resolved blank"
            )
            let choices = detail.effectiveChoices(for: item)
            XCTAssertEqual(vm.activeChoices, choices)
            for stale in detail.choices where !choices.contains(where: { $0.value == stale.value }) {
                XCTAssertFalse(vm.canSubmit(stale))
            }
            XCTAssertFalse(choices.isEmpty, "Card \(item.position) (\(item.itemKey)) resolved empty choices")
            for choice in choices {
                XCTAssertNotNil(
                    encodeOutsideGrade(item.kind, choice.value),
                    "Card \(item.position) (\(item.itemKey), kind=\(item.kind)) choice '\(choice.value)' would be refused by encode_label_grade"
                )
            }
            await vm.submit(choice: choices[0])
            XCTAssertNil(
                vm.errorMessage,
                "Submit failed at card \(item.position) (\(item.itemKey), kind=\(item.kind)): \(vm.errorMessage ?? "")"
            )
        }

        XCTAssertEqual(submittedCount, 126)
        XCTAssertEqual(vm.completedCount, 126)
        XCTAssertEqual(vm.remainingCount, 0)
        XCTAssertNil(vm.currentItem)
        XCTAssertEqual(submittedKinds["discover_single"], 108)
        XCTAssertEqual(submittedKinds["grouping_judge"], 8)
        XCTAssertEqual(submittedKinds["keep_fix_drop"], 6)
        XCTAssertEqual(submittedKinds["compare_pair"], 4)

        // Fallback & question-only coverage: nil/empty choices fall back to set choices,
        // and omitted prompt or blank prompt falls back to item.question.
        let questionOnlyJSON = """
        {
          "item_key": "fallback-q-only",
          "position": 999,
          "kind": "discover_single",
          "question": "Fallback question text?",
          "card": { "title": "Fallback Card" }
        }
        """.data(using: .utf8)!
        let decodedQOnly = try decoder.decode(UnifiedLabelItem14562.self, from: questionOnlyJSON)
        XCTAssertEqual(detail.effectivePrompt(for: decodedQOnly), "Fallback question text?")
        XCTAssertEqual(detail.effectiveChoices(for: decodedQOnly), detail.choices)

        let blankPromptEmptyChoices = UnifiedLabelItem14562(
            itemKey: "fallback-empty",
            position: 1000,
            kind: "discover_single",
            prompt: "   ",
            question: "Question when prompt blank?",
            card: UnifiedCardPayload14562(
                marketId: nil, title: "Blank Prompt", headline: nil, source: nil, category: nil,
                dateLine: nil, layout: nil, previewRows: nil, footerNote: nil, probabilityText: nil,
                outcomes: nil, rulesNote: nil, claimText: nil, issueContext: nil, contextLine: nil,
                cardA: nil, cardB: nil, whatToCheck: nil
            ),
            choices: []
        )
        XCTAssertEqual(detail.effectivePrompt(for: blankPromptEmptyChoices), "Question when prompt blank?")
        XCTAssertEqual(detail.effectiveChoices(for: blankPromptEmptyChoices), detail.choices)
    }

    func test14562GroupingJudgeCardRendersPerCardChoicesAndQuestion() throws {
        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(
                id: 902,
                email: "helper@example.com",
                displayName: "Listed Helper",
                photoUrl: nil,
                onboardingCompleted: true,
                createdAt: nil
            ),
            accessLevel: "labeler"
        )
        let groupingChoices = [
            LabelChoiceSpec14562(value: "amazing", label: "Amazing", hint: "Fit cleanly together"),
            LabelChoiceSpec14562(value: "fine", label: "Fine", hint: "Reasonable grouping"),
            LabelChoiceSpec14562(value: "no", label: "No", hint: "Mismatched markets"),
        ]
        let setChoices = [
            LabelChoiceSpec14562(value: "shareable", label: "Shareable", hint: "Send to a friend"),
            LabelChoiceSpec14562(value: "interesting", label: "Interesting", hint: "Worth showing"),
            LabelChoiceSpec14562(value: "neither", label: "Neither", hint: "Skip this card"),
        ]
        let item = UnifiedLabelItem14562(
            itemKey: "fictional-grouping-8",
            position: 8,
            kind: "grouping_judge",
            prompt: "",
            question: "Do these items belong together as one card?",
            card: UnifiedCardPayload14562(
                marketId: nil,
                title: "Midwest Rail Milestones",
                headline: "Three regional transit milestones grouped together",
                source: nil,
                category: "Tech",
                dateLine: "Nov 24",
                layout: "rows",
                previewRows: [
                    ReaderCardRow14562(label: "Lakeshore line opens before 2029", percent: 62, displayValue: nil),
                    ReaderCardRow14562(label: "River bridge upgrade funded", percent: 78, displayValue: nil),
                ],
                footerNote: nil,
                probabilityText: nil,
                outcomes: nil,
                rulesNote: nil,
                claimText: nil,
                issueContext: nil,
                contextLine: nil,
                cardA: nil,
                cardB: nil,
                whatToCheck: nil
            ),
            choices: groupingChoices
        )
        let detail = UnifiedBatchDetailResponse14562(
            batchId: "fictional-100-set",
            surface: "label_outside_100",
            questionKind: "discover_single",
            title: "100 cards",
            shortLabel: "100 cards",
            intro: "Set intro fallback",
            instructions: [],
            choices: setChoices,
            examples: [],
            totalItems: 10,
            alreadyCompleted: 7,
            checkScore: nil,
            dailyStreak: nil,
            flaggedResolvedCount: nil,
            flaggedResolvedMessage: nil,
            items: [item]
        )
        let summary = UnifiedBatchSummaryOption14562(
            batchId: detail.batchId,
            surface: detail.surface,
            questionKind: detail.questionKind,
            title: detail.title,
            shortLabel: detail.shortLabel,
            intro: detail.intro,
            exampleCount: 0,
            totalItems: detail.totalItems,
            completedCount: detail.alreadyCompleted
        )
        let vm = DailyLabelingViewModel14562(preloadedDetail: detail, batches: [summary])
        let root = NavigationStack {
            DailyLabelingView14562(viewModelForTest: vm)
                .environmentObject(auth)
        }
        let image = renderAt390(root: root, style: .light, dynamicTypeSize: .large, height: 740)
        if FileManager.default.fileExists(atPath: "/tmp/bf-14562-renders/.capture"),
           let png = image.pngData()
        {
            let target = ProcessInfo.processInfo.environment["BF_14562_RENDER_OUT"]
                ?? "/tmp/bf-14562-renders/after-per-card-choices-390.png"
            try png.write(to: URL(fileURLWithPath: target))
        }
        let cg = try XCTUnwrap(image.cgImage)
        let bandHeight = max(1, cg.height / 2)
        let stepY = max(1, cg.height / 4)
        var ocrTokens: [String] = []
        var y = 0
        while y < cg.height {
            let rect = CGRect(x: 0, y: y, width: cg.width, height: min(bandHeight, cg.height - y))
            if let slice = cg.cropping(to: rect) {
                let req = VNRecognizeTextRequest()
                req.recognitionLevel = .accurate
                req.usesLanguageCorrection = false
                try VNImageRequestHandler(cgImage: slice, options: [:]).perform([req])
                ocrTokens.append(contentsOf: (req.results ?? []).compactMap { $0.topCandidates(1).first?.string })
            }
            if y + bandHeight >= cg.height { break }
            y += stepY
        }
        let joined = ocrTokens.joined(separator: " ")

        XCTAssertTrue(joined.contains("Do these items belong together as one card?"), "Missing per-card question: \(joined)")
        XCTAssertTrue(joined.contains("Amazing"), "Missing Amazing button: \(joined)")
        XCTAssertTrue(joined.contains("Fine"), "Missing Fine button: \(joined)")
        XCTAssertTrue(joined.contains("No"), "Missing No button: \(joined)")
        XCTAssertFalse(joined.contains("Shareable"), "Drew set-level Shareable instead of card choices: \(joined)")
        XCTAssertFalse(joined.contains("Neither"), "Drew set-level Neither instead of card choices: \(joined)")
    }

    func test14562WorkedExamplesDisclosureShowsAllFiveExamplesPromisedByHeader() throws {
        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(
                id: 906,
                email: "helper@example.com",
                displayName: "Listed Helper",
                photoUrl: nil,
                onboardingCompleted: true,
                createdAt: nil
            ),
            accessLevel: "labeler"
        )

        let exampleSpecs: [(key: String, title: String, answer: String, explanation: String)] = [
            ("ex-1", "Example Alpha", "keep", "Clear milestone with clean wording."),
            ("ex-2", "Example Bravo", "fix", "Good match with truncated headline."),
            ("ex-3", "Example Charlie", "drop", "Duplicate threshold filler card."),
            ("ex-4", "Example Delta", "keep", "Broad interest with balanced odds."),
            ("ex-5", "Example Echo", "fix", "Needs clearer date line for readers."),
        ]

        let examples = exampleSpecs.map { spec in
            UnifiedLabelExample14562(
                itemKey: spec.key,
                kind: "keep_fix_drop",
                prompt: "Keep, fix, or drop?",
                card: UnifiedCardPayload14562(
                    marketId: nil,
                    title: spec.title,
                    headline: nil,
                    source: nil,
                    category: "Sports",
                    dateLine: "Dec 12",
                    layout: "binary",
                    previewRows: [
                        ReaderCardRow14562(label: "Yes", percent: 60, displayValue: nil),
                        ReaderCardRow14562(label: "No", percent: 40, displayValue: nil),
                    ],
                    footerNote: nil,
                    probabilityText: nil,
                    outcomes: nil,
                    rulesNote: nil,
                    claimText: nil,
                    issueContext: nil,
                    contextLine: nil,
                    cardA: nil,
                    cardB: nil,
                    whatToCheck: nil
                ),
                correctAnswer: spec.answer,
                ruleTip: "Tip",
                explanation: spec.explanation
            )
        }

        let base = Self.sampleBatchDetail(itemCount: 1, title: "Discover cards")
        let detail5 = UnifiedBatchDetailResponse14562(
            batchId: base.batchId,
            surface: base.surface,
            questionKind: base.questionKind,
            title: base.title,
            shortLabel: "Mixed cards",
            intro: base.intro,
            instructions: ["Check headline clarity first."],
            choices: base.choices,
            examples: examples,
            totalItems: base.totalItems,
            alreadyCompleted: 0,
            checkScore: nil,
            dailyStreak: nil,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            items: base.items
        )

        let summary = UnifiedBatchSummaryOption14562(
            batchId: detail5.batchId,
            surface: detail5.surface,
            questionKind: detail5.questionKind,
            title: detail5.title,
            shortLabel: detail5.shortLabel,
            intro: detail5.intro,
            exampleCount: examples.count,
            totalItems: detail5.totalItems,
            completedCount: 0
        )

        let vm = DailyLabelingViewModel14562(preloadedDetail: detail5, batches: [summary])
        vm.showExamples = true

        let view = NavigationStack {
            DailyLabelingView14562(viewModelForTest: vm, showIntroForTest: false)
                .environmentObject(auth)
        }
        let image = renderAt390(root: view, style: .light, dynamicTypeSize: .large, height: 2650)
        if FileManager.default.fileExists(atPath: "/tmp/bf-14562-examples-renders/.capture"),
           let png = image.pngData()
        {
            let target = ProcessInfo.processInfo.environment["BF_14562_EXAMPLES_OUT"]
                ?? "/tmp/bf-14562-examples-renders/after-five-examples-390.png"
            try png.write(to: URL(fileURLWithPath: target))
        }

        let cg = try XCTUnwrap(image.cgImage)
        let bandHeight = max(1, cg.height / 2)
        let stepY = max(1, cg.height / 4)
        var ocrTokens: [String] = []
        var y = 0
        while y < cg.height {
            let rect = CGRect(x: 0, y: y, width: cg.width, height: min(bandHeight, cg.height - y))
            if let slice = cg.cropping(to: rect) {
                let req = VNRecognizeTextRequest()
                req.recognitionLevel = .accurate
                req.usesLanguageCorrection = false
                try VNImageRequestHandler(cgImage: slice, options: [:]).perform([req])
                ocrTokens.append(contentsOf: (req.results ?? []).compactMap { $0.topCandidates(1).first?.string })
            }
            if y + bandHeight >= cg.height { break }
            y += stepY
        }
        let joined = ocrTokens.joined(separator: " ")

        XCTAssertTrue(joined.contains("5 worked examples"), "Expected header promising 5 worked examples: \(joined)")
        for spec in exampleSpecs {
            XCTAssertTrue(joined.contains(spec.title), "Missing \(spec.title) when 5 worked examples promised: \(joined)")
        }
    }

    func test14562WorkedExamplesRenderClaimBothPairSidesAndHumanChoiceLabel() throws {
        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(
                id: 912,
                email: "helper@example.com",
                displayName: "Listed Helper",
                photoUrl: nil,
                onboardingCompleted: true,
                createdAt: nil
            ),
            accessLevel: "labeler"
        )

        let claimChoices = [
            LabelChoiceSpec14562(value: "supported", label: "Supported", hint: "Evidence backs the claim."),
            LabelChoiceSpec14562(value: "not_supported", label: "Not supported", hint: "Evidence disagrees or is missing."),
        ]
        let pairChoices = [
            LabelChoiceSpec14562(value: "card_a", label: "Card A", hint: "Left framing is clearer."),
            LabelChoiceSpec14562(value: "tie", label: "Tie", hint: "Both read equally well."),
            LabelChoiceSpec14562(value: "card_b", label: "Card B", hint: "Right framing is clearer."),
        ]

        let claimExample = UnifiedLabelExample14562(
            itemKey: "ex-claim-1",
            kind: "claim_truth",
            prompt: "Does the source back this claim?",
            card: UnifiedCardPayload14562(
                marketId: nil,
                title: "Metro Rail Schedule Market",
                headline: nil,
                source: nil,
                category: "Transit",
                dateLine: "Jun 15, 2027",
                layout: nil,
                previewRows: nil,
                footerNote: nil,
                probabilityText: nil,
                outcomes: ["Yes", "No"],
                rulesNote: "Checks opening revenue service date.",
                claimText: "Metro rail Phase 2 opens in spring 2027.",
                issueContext: nil,
                contextLine: nil,
                cardA: nil,
                cardB: nil,
                whatToCheck: nil
            ),
            choices: claimChoices,
            correctAnswer: "not_supported",
            ruleTip: "Check exact dates in rules.",
            explanation: "Official rules list fall instead of spring."
        )

        let pairExample = UnifiedLabelExample14562(
            itemKey: "ex-pair-2",
            kind: "compare_pair",
            prompt: "Which framing is clearer?",
            card: UnifiedCardPayload14562(
                marketId: nil,
                title: nil,
                headline: nil,
                source: nil,
                category: nil,
                dateLine: nil,
                layout: nil,
                previewRows: nil,
                footerNote: nil,
                probabilityText: nil,
                outcomes: nil,
                rulesNote: nil,
                claimText: nil,
                issueContext: nil,
                contextLine: nil,
                cardA: ComparePairSide14562(
                    label: "Card A",
                    category: "Transit",
                    eyebrowDate: "Jul 10",
                    title: "Harbor Ferry Express",
                    headline: nil,
                    layout: "binary",
                    previewRows: [
                        ReaderCardRow14562(label: "Yes", percent: 68, displayValue: nil),
                        ReaderCardRow14562(label: "No", percent: 32, displayValue: nil),
                    ],
                    footerNote: nil,
                    subtitle: nil,
                    bullets: nil
                ),
                cardB: ComparePairSide14562(
                    label: "Card B",
                    category: "Transit",
                    eyebrowDate: "Jul 10",
                    title: "Harbor Ferry Local",
                    headline: nil,
                    layout: "binary",
                    previewRows: [
                        ReaderCardRow14562(label: "Yes", percent: 41, displayValue: nil),
                        ReaderCardRow14562(label: "No", percent: 59, displayValue: nil),
                    ],
                    footerNote: nil,
                    subtitle: nil,
                    bullets: nil
                ),
                whatToCheck: nil
            ),
            choices: pairChoices,
            correctAnswer: "card_a",
            ruleTip: "Prefer the plainest rider wording.",
            explanation: "Card A states the route name clearly."
        )

        let base = Self.sampleBatchDetail(itemCount: 1, title: "Mixed examples set")
        let detail = UnifiedBatchDetailResponse14562(
            batchId: "mixed-examples-guide-guard",
            surface: "label_triage",
            questionKind: "claim_truth",
            title: "Mixed examples set",
            shortLabel: "Mixed examples",
            intro: base.intro,
            instructions: ["Check the claim or both cards before grading."],
            choices: claimChoices,
            examples: [claimExample, pairExample],
            totalItems: 4,
            alreadyCompleted: 1,
            checkScore: nil,
            dailyStreak: nil,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            items: base.items
        )
        let summary = UnifiedBatchSummaryOption14562(
            batchId: detail.batchId,
            surface: detail.surface,
            questionKind: detail.questionKind,
            title: detail.title,
            shortLabel: detail.shortLabel,
            intro: detail.intro,
            exampleCount: detail.examples.count,
            totalItems: detail.totalItems,
            completedCount: detail.alreadyCompleted
        )
        let vm = DailyLabelingViewModel14562(preloadedDetail: detail, batches: [summary])
        vm.showExamples = true

        let view = NavigationStack {
            DailyLabelingView14562(viewModelForTest: vm, showIntroForTest: false)
                .environmentObject(auth)
        }
        let image = renderAt390(root: view, style: .light, dynamicTypeSize: .large, height: 1700)
        if FileManager.default.fileExists(atPath: "/tmp/bf-14562-examples-guide-renders/.capture"),
           let png = image.pngData()
        {
            let target = ProcessInfo.processInfo.environment["BF_14562_EXAMPLES_RENDER_OUT"]
                ?? "/tmp/bf-14562-examples-guide-renders/after-examples-claim-pair-390.png"
            try png.write(to: URL(fileURLWithPath: target))
        }

        let cg = try XCTUnwrap(image.cgImage)
        let bandHeight = max(1, cg.height / 2)
        let stepY = max(1, cg.height / 4)
        var ocrTokens: [String] = []
        var y = 0
        while y < cg.height {
            let rect = CGRect(x: 0, y: y, width: cg.width, height: min(bandHeight, cg.height - y))
            if let slice = cg.cropping(to: rect) {
                let req = VNRecognizeTextRequest()
                req.recognitionLevel = .accurate
                req.usesLanguageCorrection = false
                try VNImageRequestHandler(cgImage: slice, options: [:]).perform([req])
                ocrTokens.append(contentsOf: (req.results ?? []).compactMap { $0.topCandidates(1).first?.string })
            }
            if y + bandHeight >= cg.height { break }
            y += stepY
        }
        let joined = ocrTokens.joined(separator: " ")

        XCTAssertTrue(joined.contains("Metro rail Phase 2 opens in spring 2027"), "Claim example omitted claimText: \(joined)")
        XCTAssertTrue(joined.contains("Not supported"), "Expected human choice label 'Not supported': \(joined)")
        XCTAssertFalse(joined.contains("NOT_SUPPORTED"), "Raw internal underscore value leaked: \(joined)")
        XCTAssertFalse(joined.contains("CARD_A"), "Raw internal underscore value leaked: \(joined)")
        XCTAssertFalse(joined.contains("_"), "Underscore leaked in example answer: \(joined)")
        XCTAssertTrue(joined.contains("Harbor Ferry Express"), "Compare example omitted Card A title: \(joined)")
        XCTAssertTrue(joined.contains("Harbor Ferry Local"), "Compare example omitted Card B title: \(joined)")
    }

    func test14562ReopenedGuideOnMixedSetShowsCurrentCardChoicesQuestionAndLiveCountLeft() throws {
        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(
                id: 913,
                email: "helper@example.com",
                displayName: "Listed Helper",
                photoUrl: nil,
                onboardingCompleted: true,
                createdAt: nil
            ),
            accessLevel: "labeler"
        )

        let setChoices = [
            LabelChoiceSpec14562(value: "shareable", label: "Shareable", hint: "Send to a friend."),
            LabelChoiceSpec14562(value: "interesting", label: "Interesting", hint: "Worth showing."),
            LabelChoiceSpec14562(value: "neither", label: "Neither", hint: "Skip this card."),
        ]
        let groupingChoices = [
            LabelChoiceSpec14562(value: "amazing", label: "Amazing", hint: "Cleanly belong together."),
            LabelChoiceSpec14562(value: "fine", label: "Fine", hint: "Reasonable grouping."),
            LabelChoiceSpec14562(value: "no", label: "No", hint: "Mismatched markets."),
        ]

        let remainingItems = (3...10).map { pos in
            UnifiedLabelItem14562(
                itemKey: "mixed-item-\(pos)",
                position: pos,
                kind: "grouping_judge",
                prompt: "",
                question: "Do these items belong together as one card?",
                card: UnifiedCardPayload14562(
                    marketId: nil,
                    title: "Midwest Rail Bundle \(pos)",
                    headline: nil,
                    source: nil,
                    category: "Transit",
                    dateLine: "Nov 24",
                    layout: "rows",
                    previewRows: [
                        ReaderCardRow14562(label: "Lakeshore extension opens", percent: 62, displayValue: nil),
                        ReaderCardRow14562(label: "River bridge funded", percent: 78, displayValue: nil),
                    ],
                    footerNote: nil,
                    probabilityText: nil,
                    outcomes: nil,
                    rulesNote: nil,
                    claimText: nil,
                    issueContext: nil,
                    contextLine: nil,
                    cardA: nil,
                    cardB: nil,
                    whatToCheck: nil
                ),
                choices: groupingChoices
            )
        }

        let detail = UnifiedBatchDetailResponse14562(
            batchId: "mixed-100-guide-guard",
            surface: "label_outside_100",
            questionKind: "discover_single",
            title: "100 cards",
            shortLabel: "100 cards",
            intro: "Set level fallback intro.",
            instructions: ["Judge the card currently on screen."],
            choices: setChoices,
            examples: [],
            totalItems: 10,
            alreadyCompleted: 0,
            checkScore: nil,
            dailyStreak: nil,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            items: remainingItems
        )
        let summary = UnifiedBatchSummaryOption14562(
            batchId: detail.batchId,
            surface: detail.surface,
            questionKind: detail.questionKind,
            title: detail.title,
            shortLabel: detail.shortLabel,
            intro: detail.intro,
            exampleCount: 0,
            totalItems: detail.totalItems,
            completedCount: 2
        )
        let vm = DailyLabelingViewModel14562(preloadedDetail: detail, batches: [summary])

        let view = DailyLabelingView14562(viewModelForTest: vm, showIntroForTest: true)
            .environmentObject(auth)
            .frame(width: 390)
            .background(Color.pageBackground)

        let image = renderAt390(root: view, style: .light, dynamicTypeSize: .large, height: 844)
        if FileManager.default.fileExists(atPath: "/tmp/bf-14562-examples-guide-renders/.capture"),
           let png = image.pngData()
        {
            let target = ProcessInfo.processInfo.environment["BF_14562_GUIDE_RENDER_OUT"]
                ?? "/tmp/bf-14562-examples-guide-renders/after-reopened-mixed-guide-390.png"
            try png.write(to: URL(fileURLWithPath: target))
        }

        let cg = try XCTUnwrap(image.cgImage)
        let bandHeight = max(1, cg.height / 2)
        let stepY = max(1, cg.height / 4)
        var ocrTokens: [String] = []
        var y = 0
        while y < cg.height {
            let rect = CGRect(x: 0, y: y, width: cg.width, height: min(bandHeight, cg.height - y))
            if let slice = cg.cropping(to: rect) {
                let req = VNRecognizeTextRequest()
                req.recognitionLevel = .accurate
                req.usesLanguageCorrection = false
                try VNImageRequestHandler(cgImage: slice, options: [:]).perform([req])
                ocrTokens.append(contentsOf: (req.results ?? []).compactMap { $0.topCandidates(1).first?.string })
            }
            if y + bandHeight >= cg.height { break }
            y += stepY
        }
        let joined = ocrTokens.joined(separator: " ")

        XCTAssertTrue(joined.contains("8 left of 10 cards"), "Expected live remaining count in reopened guide: \(joined)")
        XCTAssertTrue(joined.contains("Do these items belong together as one card?"), "Expected active card question: \(joined)")
        XCTAssertTrue(joined.contains("Amazing"), "Missing active card choice Amazing: \(joined)")
        XCTAssertTrue(joined.contains("Fine"), "Missing active card choice Fine: \(joined)")
        XCTAssertTrue(joined.contains("No"), "Missing active card choice No: \(joined)")
        XCTAssertFalse(joined.contains("Shareable"), "Reopened guide leaked default set choices Shareable: \(joined)")
        XCTAssertFalse(joined.contains("Interesting"), "Reopened guide leaked default set choices Interesting: \(joined)")
        XCTAssertFalse(joined.contains("Neither"), "Reopened guide leaked default set choices Neither: \(joined)")
    }

    func test15876Call380MarketCardShowsTitleFirstAndGameCardKeepsPromptFirst() throws {
        let marketLines = UnifiedLabelCard14562.orderedCardLines(
            prompt: "Should a reader see this card as-is, fix a detail, or drop it?",
            source: "polymarket, kalshi",
            category: "Weather",
            title: "Meadowlark County Annual Snowfall Winner",
            headline: "North Ridge leads at 58%; resolves end of season"
        )
        XCTAssertEqual(marketLines.primary, "Meadowlark County Annual Snowfall Winner")
        XCTAssertEqual(marketLines.secondary, "North Ridge leads at 58%; resolves end of season")

        let dedupMarket = UnifiedLabelCard14562.orderedCardLines(
            prompt: "Should a reader see this card as-is?",
            source: "polymarket",
            category: "Weather",
            title: "Meadowlark County Annual Snowfall Winner",
            headline: "Meadowlark County Annual Snowfall Winner"
        )
        XCTAssertEqual(dedupMarket.primary, "Meadowlark County Annual Snowfall Winner")
        XCTAssertNil(dedupMarket.secondary)

        let gameLines = UnifiedLabelCard14562.orderedCardLines(
            prompt: "Keep, fix, or drop this game card?",
            source: "guess_rodeo:machine",
            category: "Rodeo · Sports",
            title: "Settled by official league standings at end of season.",
            headline: "Harbor Falcons clinch the regional championship"
        )
        XCTAssertEqual(gameLines.primary, "Harbor Falcons clinch the regional championship")
        XCTAssertEqual(gameLines.secondary, "Settled by official league standings at end of season.")

        let marketCard = UnifiedLabelCard14562(
            kind: "keep_fix_drop",
            prompt: "Should a reader see this card as-is, fix a detail, or drop it?",
            card: UnifiedCardPayload14562(
                marketId: nil,
                title: "Meadowlark County Annual Snowfall Winner",
                headline: "North Ridge leads at 58%; resolves end of season",
                source: "polymarket, kalshi",
                category: "Weather",
                dateLine: "Season Finals",
                layout: "binary",
                previewRows: [
                    ReaderCardRow14562(label: "Yes", percent: 58, displayValue: nil),
                    ReaderCardRow14562(label: "No", percent: 42, displayValue: nil),
                ],
                footerNote: "Blended from prediction markets",
                probabilityText: nil,
                outcomes: nil,
                rulesNote: nil,
                claimText: nil,
                issueContext: nil,
                contextLine: nil,
                cardA: nil,
                cardB: nil,
                whatToCheck: ["Check whether a reader can scan this quickly."]
            )
        )
        .padding(16)
        .frame(width: 390)
        .background(Color.pageBackground)

        let gameCard = UnifiedLabelCard14562(
            kind: "keep_fix_drop",
            prompt: "Keep, fix, or drop this game card?",
            card: UnifiedCardPayload14562(
                marketId: nil,
                title: "Settled by official league standings at end of season.",
                headline: "Harbor Falcons clinch the regional championship",
                source: "guess_rodeo:machine",
                category: "Rodeo · Sports",
                dateLine: "srv-101 · machine candidate",
                layout: "rows",
                previewRows: [
                    ReaderCardRow14562(label: "The answer", percent: 61, displayValue: nil),
                ],
                footerNote: nil,
                probabilityText: nil,
                outcomes: nil,
                rulesNote: nil,
                claimText: nil,
                issueContext: nil,
                contextLine: nil,
                cardA: nil,
                cardB: nil,
                whatToCheck: ["Check whether the statement is clear."]
            )
        )
        .padding(16)
        .frame(width: 390)
        .background(Color.pageBackground)

        func ocrJoined(_ image: UIImage) throws -> String {
            let cg = try XCTUnwrap(image.cgImage)
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate
            req.usesLanguageCorrection = false
            try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
            return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
        }

        let marketImage = renderAt390(root: marketCard, style: .light, dynamicTypeSize: .large, height: 420)
        let gameImage = renderAt390(root: gameCard, style: .light, dynamicTypeSize: .large, height: 420)

        if FileManager.default.fileExists(atPath: "/tmp/bf-call380-card-renders/.capture") {
            if let png = marketImage.pngData() {
                try png.write(to: URL(fileURLWithPath: "/tmp/bf-call380-card-renders/market-card-title-first-390.png"))
            }
            if let png = gameImage.pngData() {
                try png.write(to: URL(fileURLWithPath: "/tmp/bf-call380-card-renders/game-card-prompt-first-390.png"))
            }
        }

        let marketText = try ocrJoined(marketImage)
        let titlePos = try XCTUnwrap(marketText.range(of: "Meadowlark County Annual Snowfall Winner")?.lowerBound, "Missing market title: \(marketText)")
        let capPos = try XCTUnwrap(marketText.range(of: "North Ridge leads at 58%")?.lowerBound, "Missing market caption: \(marketText)")
        XCTAssertLessThan(titlePos, capPos, "Expected market title before caption: \(marketText)")

        let gameText = try ocrJoined(gameImage)
        let promptPos = try XCTUnwrap(gameText.range(of: "Harbor Falcons clinch the regional championship")?.lowerBound, "Missing game prompt: \(gameText)")
        let descPos = try XCTUnwrap(gameText.range(of: "Settled by official league standings")?.lowerBound, "Missing game secondary line: \(gameText)")
        XCTAssertLessThan(promptPos, descPos, "Expected game statement before secondary line: \(gameText)")
    }

    @MainActor
    func test15876Call380FixPanelReasonOptionsFormattingAndNoteIsolation() async throws {
        XCTAssertEqual(DailyLabelFixReasons14562.options.map(\.label), [
            "Name unclear",
            "Second line unclear",
            "Wrong fact",
        ])
        XCTAssertEqual(DailyLabelFixReasons14562.options.map(\.tag), [
            "[name]",
            "[second]",
            "[fact]",
        ])
        XCTAssertEqual(DailyLabelFixReasons14562.maxNoteLength, 300)
        XCTAssertEqual(DailyLabelFixReasons14562.maxFixNoteInputLength, 150)
        XCTAssertEqual(DailyLabelFixReasons14562.maxOptionalNoteInputLength, 140)
        XCTAssertEqual(DailyLabelFixReasons14562.formatFixReasonNote(reasonTag: "[name]", fixText: "", optionalText: nil), "[name]")
        XCTAssertEqual(DailyLabelFixReasons14562.formatFixReasonNote(reasonTag: "[second]", fixText: "Too vague", optionalText: "Seen in card"), "[second] Too vague Seen in card")
        XCTAssertEqual(DailyLabelFixReasons14562.formatFixReasonNote(reasonTag: "[fact]", fixText: "[fact] Already tagged", optionalText: nil), "[fact] Already tagged")
        XCTAssertEqual(DailyLabelFixReasons14562.formatFixReasonNote(reasonTag: nil, fixText: "  Custom fix  ", optionalText: "Extra"), "Custom fix Extra")
        let fullLength = DailyLabelFixReasons14562.formatFixReasonNote(
            reasonTag: "[second]",
            fixText: String(repeating: "f", count: 150),
            optionalText: String(repeating: "o", count: 140)
        )
        XCTAssertEqual(fullLength.count, 300)
        XCTAssertTrue(fullLength.hasPrefix("[second] "))

        // Verify Fix tap opens in place, Back isolates fixNoteText, and Keep never leaks it.
        var submitted: [(answer: String, note: String?)] = []
        let detail = Self.sampleBatchDetail(itemCount: 2, title: "Discover cards")
        let summary = UnifiedBatchSummaryOption14562(
            batchId: detail.batchId,
            surface: detail.surface,
            questionKind: detail.questionKind,
            title: detail.title,
            shortLabel: detail.shortLabel,
            intro: detail.intro,
            exampleCount: detail.examples.count,
            totalItems: detail.totalItems,
            completedCount: 0
        )
        let vm = DailyLabelingViewModel14562(
            fetchBatchesHandler: {
                UnifiedBatchListResponse14562(
                    grader: "tester",
                    allowedCategories: nil,
                    dailyStreak: 0,
                    flaggedResolvedCount: 0,
                    flaggedResolvedMessage: nil,
                    dailyStatusMessage: nil,
                    batches: [summary]
                )
            },
            fetchBatchDetailHandler: { _ in detail },
            submitAnswerHandler: { req in
                submitted.append((req.answer, req.note))
                return UnifiedLabelAnswerResponse14562(
                    status: "ok",
                    batchId: req.batchId,
                    surface: "daily_triage",
                    itemKey: req.itemKey,
                    position: req.position,
                    answer: req.answer,
                    grader: "tester",
                    expert: false,
                    checkFeedback: nil,
                    checkScore: nil,
                    dailyStreak: nil
                )
            }
        )
        await vm.load()

        let keepChoice = LabelChoiceSpec14562(value: "keep", label: "Keep", hint: "Good.")
        let fixChoice = LabelChoiceSpec14562(value: "fix", label: "Fix", hint: "Needs work.")

        vm.noteText = "Keep-side note"
        await vm.triggerChoice(fixChoice)
        XCTAssertEqual(vm.pendingFixChoice?.value, "fix", "Tapping Fix should open note prompt in place without submitting")
        XCTAssertTrue(submitted.isEmpty)

        vm.fixNoteText = "Fix-only draft"
        vm.cancelFixPrompt()
        XCTAssertNil(vm.pendingFixChoice)
        await vm.triggerChoice(keepChoice)
        XCTAssertEqual(submitted.count, 1)
        XCTAssertEqual(submitted[0].answer, "keep")
        XCTAssertEqual(submitted[0].note, "Keep-side note", "Backing out of Fix must never leak fixNoteText into Keep")

        await vm.triggerChoice(fixChoice)
        XCTAssertEqual(vm.pendingFixChoice?.value, "fix")
        vm.noteText = "Header unclear"
        vm.fixNoteText = "Needs team name"
        let taggedNote = DailyLabelFixReasons14562.formatFixReasonNote(
            reasonTag: "[name]",
            fixText: vm.fixNoteText,
            optionalText: vm.noteText
        )
        await vm.submit(choice: fixChoice, noteOverride: taggedNote)
        XCTAssertEqual(submitted.count, 2)
        XCTAssertEqual(submitted[1].answer, "fix")
        XCTAssertEqual(submitted[1].note, "[name] Needs team name Header unclear")
        XCTAssertNil(vm.pendingFixChoice)
        XCTAssertEqual(vm.fixNoteText, "")
        XCTAssertEqual(vm.noteText, "")

        // Rendered Fix panel snapshot & OCR check at 390pt.
        let renderVM = DailyLabelingViewModel14562(preloadedDetail: detail, batches: [summary])
        renderVM.noteText = "Header unclear"
        renderVM.pendingFixChoice = fixChoice
        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(
                id: 915,
                email: "helper@example.com",
                displayName: "Listed Helper",
                photoUrl: nil,
                onboardingCompleted: true,
                createdAt: nil
            ),
            accessLevel: "labeler"
        )
        let view = NavigationStack {
            DailyLabelingView14562(viewModelForTest: renderVM, showIntroForTest: false)
                .environmentObject(auth)
        }
        let image = renderAt390(root: view, style: .light, dynamicTypeSize: .large, height: 1180)
        if FileManager.default.fileExists(atPath: "/tmp/bf-call380-card-renders/.capture"),
           let png = image.pngData()
        {
            try png.write(to: URL(fileURLWithPath: "/tmp/bf-call380-card-renders/fix-panel-reasons-390.png"))
        }

        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        let joined = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")

        XCTAssertTrue(joined.contains("Header unclear"), "Optional note should stay visible while Fix panel is open: \(joined)")
        XCTAssertTrue(joined.contains("Tap a reason to save, or write your own."), "Missing Fix heading: \(joined)")
        XCTAssertTrue(joined.contains("Name unclear"), "Missing Name unclear button: \(joined)")
        XCTAssertTrue(joined.contains("Second line unclear"), "Missing Second line unclear button: \(joined)")
        XCTAssertTrue(joined.contains("Wrong fact"), "Missing Wrong fact button: \(joined)")
        XCTAssertTrue(joined.contains("Back"), "Missing Back button: \(joined)")
        XCTAssertTrue(joined.contains("Save Fix"), "Missing Save Fix button: \(joined)")
    }

    func test14562FixNoteScalarCapMatchesServerLimitWithCombiningMarks() {
        // Decomposed e + U+0301 counts as 1 Swift grapheme cluster but 2 Python Unicode scalars.
        let decomposedChar = "e\u{0301}"
        let fixWithCombining = String(repeating: "a", count: 149) + decomposedChar // 150 graphemes, 151 scalars
        XCTAssertEqual(fixWithCombining.count, 150)
        XCTAssertEqual(fixWithCombining.unicodeScalars.count, 151)

        let cappedFix = DailyLabelFixReasons14562.truncateToMaxScalars(
            fixWithCombining,
            maxScalars: DailyLabelFixReasons14562.maxFixNoteInputLength
        )
        XCTAssertEqual(cappedFix.unicodeScalars.count, 150)

        let optionalText = String(repeating: "b", count: 140)
        let formatted = DailyLabelFixReasons14562.formatFixReasonNote(
            reasonTag: "[second]",
            fixText: cappedFix,
            optionalText: optionalText
        )
        XCTAssertLessThanOrEqual(formatted.unicodeScalars.count, DailyLabelFixReasons14562.maxNoteLength)
        XCTAssertEqual(formatted.unicodeScalars.count, 300)

        let combinedOverflow = String(repeating: "x", count: 155) + String(repeating: decomposedChar, count: 80)
        let hardCapped = DailyLabelFixReasons14562.formatFixReasonNote(
            reasonTag: "[second]",
            fixText: combinedOverflow,
            optionalText: optionalText
        )
        XCTAssertLessThanOrEqual(hardCapped.unicodeScalars.count, DailyLabelFixReasons14562.maxNoteLength)
    }

    func test14562FixPanelButtonsExposeFiveDistinctAccessibilityIdentifiers() throws {
        let viewPath = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Views/DailyLabelingView14562.swift")
        let source = try String(contentsOf: viewPath, encoding: .utf8)

        XCTAssertFalse(
            source.contains(#".accessibilityIdentifier("daily-labeling-fix-panel-14562")"#),
            "Enclosing Fix panel VStack must not carry an accessibilityIdentifier that hides child buttons."
        )
        for identifier in [
            "daily-labeling-fix-back-14562",
            "daily-labeling-save-fix-14562",
            "daily-labeling-fix-reason-\\(reason.id)-14562",
        ] {
            XCTAssertTrue(
                source.contains(#".accessibilityIdentifier("\#(identifier)")"#),
                "Missing distinct button identifier: \(identifier)"
            )
        }
        XCTAssertEqual(
            Set(DailyLabelFixReasons14562.options.map { "daily-labeling-fix-reason-\($0.id)-14562" }).count,
            DailyLabelFixReasons14562.options.count
        )
    }

    @MainActor
    func test14562Call387FiveChoicesGreatRendersUnclippedAt390PtDefaultAndAX5AndShowsSavedGreat() throws {
        // 1. Decode stored great answer across prior_answer / saved_answer / owner_answer and map cleanly.
        let greatItemJSON = """
        {
          "item_key": "mkt-901",
          "position": 1,
          "kind": "keep_fix_drop",
          "prompt": "Should a casual fan see this card on Discover today?",
          "prior_answer": "great",
          "card": {
            "market_id": 901,
            "title": "Harbor Falcons vs. Bay Pelicans - Winner",
            "headline": "Falcons 62% favorite on the road",
            "category": "Sports",
            "date_line": "NBA · TONIGHT · 7:00 PM PT",
            "layout": "bars",
            "preview_rows": [
              {"label": "Harbor Falcons", "percent": 62},
              {"label": "Bay Pelicans", "percent": 38}
            ],
            "footer_note": "Blended from sportsbooks and prediction markets",
            "outcomes": [],
            "what_to_check": ["Check whether headline and odds match."]
          }
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        let decodedPrior = try dec.decode(UnifiedLabelItem14562.self, from: Data(greatItemJSON.utf8))
        XCTAssertEqual(decodedPrior.effectiveSavedAnswer, "great")
        XCTAssertEqual(UnifiedLabelItem14562.formatSavedAnswerLabel("great"), "Great")
        XCTAssertEqual(UnifiedLabelItem14562.formatSavedAnswerLabel("keep"), "Keep")
        XCTAssertNotEqual(
            DailyLabelingView14562.choiceColor(for: "great"),
            DailyLabelingView14562.choiceColor(for: "keep")
        )

        let savedOnlyJSON = greatItemJSON.replacingOccurrences(of: #""prior_answer": "great""#, with: #""saved_answer": "great""#)
        XCTAssertEqual(try dec.decode(UnifiedLabelItem14562.self, from: Data(savedOnlyJSON.utf8)).effectiveSavedAnswer, "great")
        let ownerOnlyJSON = greatItemJSON.replacingOccurrences(of: #""prior_answer": "great""#, with: #""owner_answer": "great""#)
        XCTAssertEqual(try dec.decode(UnifiedLabelItem14562.self, from: Data(ownerOnlyJSON.utf8)).effectiveSavedAnswer, "great")

        let fiveChoices = [
            LabelChoiceSpec14562(value: "great", label: "Great", hint: "One of the best. A card you would show a friend."),
            LabelChoiceSpec14562(value: "keep", label: "Keep", hint: "Looks right and ready for readers."),
            LabelChoiceSpec14562(value: "fix", label: "Fix", hint: "Good event, needs a wording fix."),
            LabelChoiceSpec14562(value: "dull", label: "Dull", hint: "Too niche or low stakes for Discover."),
            LabelChoiceSpec14562(value: "drop", label: "Drop", hint: "Off-brand, confusing, or broken."),
        ]
        let detail = UnifiedBatchDetailResponse14562(
            batchId: "call387-great",
            surface: "daily_triage",
            questionKind: "keep_fix_drop",
            title: "Discover cards",
            shortLabel: "Discover",
            intro: "Mark the best cards Great and test all five choices.",
            instructions: [],
            choices: fiveChoices,
            examples: [],
            totalItems: 5,
            alreadyCompleted: 1,
            checkScore: nil,
            dailyStreak: 3,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            items: [decodedPrior]
        )
        let summary = UnifiedBatchSummaryOption14562(
            batchId: detail.batchId,
            surface: detail.surface,
            questionKind: detail.questionKind,
            title: detail.title,
            shortLabel: detail.shortLabel,
            intro: detail.intro,
            exampleCount: 0,
            totalItems: detail.totalItems,
            completedCount: detail.alreadyCompleted
        )
        let renderVM = DailyLabelingViewModel14562(preloadedDetail: detail, batches: [summary])
        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(
                id: 915,
                email: "helper@example.com",
                displayName: "Listed Helper",
                photoUrl: nil,
                onboardingCompleted: true,
                createdAt: nil
            ),
            accessLevel: "labeler"
        )
        let view = NavigationStack {
            DailyLabelingView14562(viewModelForTest: renderVM, showIntroForTest: false)
                .environmentObject(auth)
        }

        let defaultImg = renderAt390(root: view, style: .light, dynamicTypeSize: .large, height: 1080)
        // Compact card/no batch list for AX5 render so the full buttons section stays within UIKit 2x drawHierarchy backing limits while still rendering the real DailyLabelingView14562 + card + Saved answer + all 5 choice buttons at 390pt AX5.
        let ax5ItemJSON = """
        {
          "item_key": "mkt-901",
          "position": 1,
          "kind": "keep_fix_drop",
          "prompt": "Keep on Discover?",
          "prior_answer": "great",
          "card": {
            "market_id": 901,
            "title": "Harbor Falcons",
            "category": "Sports",
            "layout": "bars",
            "preview_rows": [
              {"label": "Yes", "percent": 62}
            ]
          }
        }
        """
        let ax5Item = try dec.decode(UnifiedLabelItem14562.self, from: Data(ax5ItemJSON.utf8))
        let ax5Detail = UnifiedBatchDetailResponse14562(
            batchId: "call387-great",
            surface: "daily_triage",
            questionKind: "keep_fix_drop",
            title: "Discover",
            shortLabel: "Discover",
            intro: "Five choices.",
            instructions: [],
            choices: fiveChoices,
            examples: [],
            totalItems: 5,
            alreadyCompleted: 1,
            checkScore: nil,
            dailyStreak: nil,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            items: [ax5Item]
        )
        let ax5VM = DailyLabelingViewModel14562(preloadedDetail: ax5Detail, batches: [])
        let ax5View = NavigationStack {
            DailyLabelingView14562(viewModelForTest: ax5VM, showIntroForTest: false)
                .environmentObject(auth)
        }
        let ax5Img = renderAt390(root: ax5View, style: .light, dynamicTypeSize: .accessibility5, height: 2450)
        if FileManager.default.fileExists(atPath: "/tmp/bf-call387-renders/.capture") {
            if let png = defaultImg.pngData() {
                try png.write(to: URL(fileURLWithPath: "/tmp/bf-call387-renders/great-five-buttons-390-default.png"))
            }
            if let png = ax5Img.pngData() {
                try png.write(to: URL(fileURLWithPath: "/tmp/bf-call387-renders/great-five-buttons-390-ax5.png"))
            }
        }

        for (label, img) in [("default", defaultImg), ("ax5", ax5Img)] {
            let cg = try XCTUnwrap(img.cgImage)
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate
            req.usesLanguageCorrection = false
            try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
            let joined = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
            for expected in ["Saved answer:", "Great", "Keep", "Fix", "Dull", "Drop"] {
                XCTAssertTrue(joined.contains(expected), "\(label) missing '\(expected)' in OCR: \(joined)")
            }
            XCTAssertFalse(joined.contains("…"), "\(label) truncated text in OCR: \(joined)")
        }
    }
}
