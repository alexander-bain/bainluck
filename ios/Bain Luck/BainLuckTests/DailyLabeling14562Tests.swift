import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyLabeling14562Tests: XCTestCase {

    // MARK: - Eligibility & Access Gating

    func testUnlistedReaderIsDeniedAndBadgeRemainsZero() async {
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
            badgeStore: store
        )

        XCTAssertFalse(auth.isListedLabeler)
        XCTAssertFalse(auth.isAdmin)
        XCTAssertEqual(auth.accessLevel, "reader")
        XCTAssertEqual(store.remainingDailyCount, 0)
        XCTAssertFalse(store.hasPendingDailyCards)
    }

    func testListedLabelerNonAdminSeesDailyBadgeAndDemotionClearsIt() async {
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
            badgeStore: store
        )

        XCTAssertTrue(auth.isListedLabeler)
        XCTAssertFalse(auth.isAdmin, "A listed helper must not gain full admin privilege")
        XCTAssertEqual(store.remainingDailyCount, 4)
        XCTAssertTrue(store.hasPendingDailyCards)

        // Demoting the helper clears access and zeroes the badge immediately.
        await auth.refreshAccessLevel(
            fetchAccess: { throw APIError.httpError(statusCode: 403, body: "Removed") },
            badgeStore: store
        )

        XCTAssertFalse(auth.isListedLabeler)
        XCTAssertEqual(store.remainingDailyCount, 0)
        XCTAssertFalse(store.hasPendingDailyCards)
    }

    func testSignedOutAccountIsNeverListedLabeler() async {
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
            badgeStore: store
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
                        surface: "daily_triage",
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
                    preloadedDetail: Self.sampleBatchDetail(itemCount: 2),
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

        let exportDir = ProcessInfo.processInfo.environment["BL_RENDER_DIR_14562"]
        if let exportDir, !exportDir.isEmpty {
            try FileManager.default.createDirectory(atPath: exportDir, withIntermediateDirectories: true)
        }

        for (slug, style, dynSize, height) in configs {
            let root = view.frame(width: 390)
            let image = renderAt390(root: root, style: style, dynamicTypeSize: dynSize, height: height)
            XCTAssertGreaterThan(image.size.width, 380)
            if let exportDir, !exportDir.isEmpty, let png = image.pngData() {
                try png.write(to: URL(fileURLWithPath: "\(exportDir)/daily-labeling-\(slug).png"))
            }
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
                    batchId: "daily-2026-12-04",
                    surface: "daily_triage",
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

    private static func sampleBatchDetail(itemCount: Int) -> UnifiedBatchDetailResponse14562 {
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
            batchId: "daily-2026-12-04",
            surface: "daily_triage",
            questionKind: "keep_fix_drop",
            title: "Today's Discover Cards",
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
}
