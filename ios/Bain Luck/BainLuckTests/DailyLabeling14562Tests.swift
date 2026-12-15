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

        let view = VStack(spacing: 12) {
            TodayLabelingRow14562(remainingCount: 3, dailyStreak: 4, surfaceStyle: .card)
                .padding(.horizontal, 16)
                .padding(.top, 12)
            DailyLabelingView14562(
                viewModelForTest: DailyLabelingViewModel14562(
                    preloadedDetail: Self.sampleBatchDetail(
                        itemCount: 2,
                        title: "Today's Discover cards (2026-12-04)"
                    ),
                    batches: Self.sampleBatchList(remaining: 2).batches
                )
            )
            .environmentObject(auth)
        }
        .background(Color.pageBackground)

        let configs: [(String, UIUserInterfaceStyle, DynamicTypeSize, CGFloat)] = [
            ("light-default", .light, .large, 844),
            ("dark-default", .dark, .large, 844),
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
            if slug.hasSuffix("-default"), let cg = image.cgImage {
                let req = VNRecognizeTextRequest()
                req.recognitionLevel = .accurate
                req.usesLanguageCorrection = false
                try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
                let lines = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
                let text = lines.joined(separator: " ")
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
}
