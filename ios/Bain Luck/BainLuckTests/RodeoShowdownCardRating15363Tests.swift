import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
#endif

/// `#15363` Gap 1 — The Daily's card thumbs bar (`DailyGameCardRatingBar15018`) also appears on
/// revealed served cards (`srv-NN`) in `RodeoView14973` and `ShowdownView14973`, sends one tap to
/// `POST /api/guess/rate`, surfaces `"Not saved. Tap again."` on failure, and retries cleanly.
@MainActor
final class RodeoShowdownCardRating15363Tests: XCTestCase {
    #if canImport(UIKit)
    override class func setUp() {
        super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }
    #endif

    #if os(iOS)
    override func setUp() async throws {
        try await super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }
    #endif

    private func makeDefaults() -> (UserDefaults, String) {
        let suite = "RodeoShowdownCardRating15363.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return (defaults, suite)
    }

    private func makeBank(cardId: String = "srv-101") -> [RodeoCard14919] {
        (0..<12).map { idx in
            RodeoCard14919(
                id: idx == 0 ? cardId : "srv-\(200 + idx)",
                topic: .sports,
                prompt: "Synthetic card \(idx + 1) for thumbs rating test",
                sub: "Made-up example card for testing.",
                answer: 62
            )
        }
    }

    func testIsServedCardIdMatchesServerRodeoCardIdRule() {
        XCTAssertTrue(RodeoCard14919.isServedCardId("srv-1"))
        XCTAssertTrue(RodeoCard14919.isServedCardId("srv-420"))
        XCTAssertFalse(RodeoCard14919.isServedCardId("sd-1"))
        XCTAssertFalse(RodeoCard14919.isServedCardId("c01"))
        XCTAssertFalse(RodeoCard14919.isServedCardId("srv-abc"))
    }

    #if os(iOS)
    private func hostView<V: View>(
        _ view: V,
        height: CGFloat = 920
    ) -> (UIViewController, UIWindow, UIImage) {
        let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
        let wrapped = AnyView(
            NavigationStack { view }
                .frame(width: 390, height: height, alignment: .top)
                .background(DS.surface)
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact)
        )
        let host = hostForMeasurement(wrapped, at: .large)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.frame = bounds
        pump(host)

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }
        return (host, window, image)
    }

    private func pump(_ host: UIViewController, rounds: Int = 8) {
        for _ in 0..<rounds {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }
    }

    private func exportPNGIfRequested(_ image: UIImage, fileName: String) throws {
        let env = ProcessInfo.processInfo.environment
        guard let raw = env["TEST_RUNNER_EXPORT_15363_DIR"] ?? env["EXPORT_15363_DIR"],
              !raw.isEmpty,
              let png = image.pngData() else { return }
        let url = URL(fileURLWithPath: raw, isDirectory: true)
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        try png.write(to: url.appendingPathComponent(fileName))
    }

    func testRodeoRevealShowsCardThumbsSendsAndRetriesFailedVote() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let bank = makeBank(cardId: "srv-101")
        let response = RodeoCardsResponse14919(
            cards: bank,
            readAt: "2026-12-09T14:00:00Z",
            count: bank.count,
            byTopic: ["sports": bank.count],
            minPercent: 10,
            maxPercent: 90,
            readyForSwitch: true
        )
        let vm = RodeoViewModel14973(
            cardsFetcher: { response },
            progressStore: RodeoProgressStore14973(defaults: defaults),
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            randomSource: { 0.0 },
            initialBank: bank
        )

        var shouldFail = true
        var sentRequests: [DailyGameCardRatingRequest15018] = []
        let controller = DailyGameCardRatingController15018(
            store: DailyGameCardRatingStore15018(defaults: defaults),
            submitter: { req in
                sentRequests.append(req)
                if shouldFail {
                    throw APIError.httpError(statusCode: 503, body: "")
                }
                return DailyGameCardRatingResponse15018(
                    status: "recorded",
                    day: req.day,
                    cardId: req.cardId,
                    target: req.target,
                    vote: req.vote.rawValue
                )
            }
        )

        // Before locking a guess, the thumbs bar is hidden.
        do {
            let (host, window, _) = hostView(
                RodeoView14973(vm: vm, cardRatingController: controller, ratingDay: "2026-12-09")
            )
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }
            let preText = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")
            XCTAssertFalse(preText.contains(DailyGameCopy12619.cardRatingPrompt))
        }

        // Lock guess -> reveal -> thumbs bar renders, sends, shows error on failure, and retries on next tap.
        let ratedCardId = try XCTUnwrap(vm.currentCard?.id)
        XCTAssertTrue(RodeoCard14919.isServedCardId(ratedCardId))
        vm.setGuess(58)
        vm.lockGuess()
        XCTAssertEqual(vm.phase, .reveal)

        let (host, window, image) = hostView(
            RodeoView14973(vm: vm, cardRatingController: controller, ratingDay: "2026-12-09")
        )
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        try exportPNGIfRequested(image, fileName: "15363-rodeo-thumbs-390.png")
        let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: image)
        XCTAssertTrue(ellipses.isEmpty, "Unexpected truncation ellipses on Rodeo reveal: \(ellipses)")

        let revealText = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")
        XCTAssertTrue(revealText.contains(DailyGameCopy12619.cardRatingPrompt))

        let upBtn = try XCTUnwrap(
            DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0 == DailyGameCopy12619.cardRatingUpAccessibilityLabel })
        )
        XCTAssertTrue(upBtn.accessibilityActivate())
        for _ in 0..<25 where sentRequests.isEmpty || controller.isSending(day: "2026-12-09", cardId: ratedCardId) {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        pump(host)
        XCTAssertEqual(sentRequests.count, 1)
        XCTAssertEqual(sentRequests[0].cardId, ratedCardId)
        XCTAssertEqual(sentRequests[0].vote, .up)
        XCTAssertNil(controller.vote(forDay: "2026-12-09", cardId: ratedCardId))
        XCTAssertEqual(
            controller.errorMessage(forDay: "2026-12-09", cardId: ratedCardId),
            DailyGameCopy12619.cardRatingNotSaved
        )
        let errText = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")
        XCTAssertTrue(errText.contains(DailyGameCopy12619.cardRatingNotSaved))

        // Retry with server healthy -> succeeds and locks selection.
        shouldFail = false
        let retryBtn = try XCTUnwrap(
            DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0 == DailyGameCopy12619.cardRatingUpAccessibilityLabel })
        )
        XCTAssertTrue(retryBtn.accessibilityActivate())
        for _ in 0..<25 where sentRequests.count < 2 || controller.isSending(day: "2026-12-09", cardId: ratedCardId) {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertEqual(sentRequests.count, 2)
        XCTAssertEqual(controller.vote(forDay: "2026-12-09", cardId: ratedCardId), .up)
        XCTAssertNil(controller.errorMessage(forDay: "2026-12-09", cardId: ratedCardId))
    }

    func testShowdownRevealShowsCardThumbsSendsAndRetriesFailedVote() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let bank = makeBank(cardId: "srv-202")
        let response = RodeoCardsResponse14919(
            cards: bank,
            readAt: "2026-12-09T14:00:00Z",
            count: bank.count,
            byTopic: ["sports": bank.count],
            minPercent: 10,
            maxPercent: 90,
            readyForSwitch: true
        )
        let vm = ShowdownViewModel14973(
            cardsFetcher: { response },
            randomSource: { 0.0 },
            winChanceRounds: 50,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            initialBank: bank
        )
        vm.startRound()

        var shouldFail = true
        var sentRequests: [DailyGameCardRatingRequest15018] = []
        let controller = DailyGameCardRatingController15018(
            store: DailyGameCardRatingStore15018(defaults: defaults),
            submitter: { req in
                sentRequests.append(req)
                if shouldFail {
                    throw APIError.httpError(statusCode: 503, body: "")
                }
                return DailyGameCardRatingResponse15018(
                    status: "recorded",
                    day: req.day,
                    cardId: req.cardId,
                    target: req.target,
                    vote: req.vote.rawValue
                )
            }
        )

        // During guess phase, the thumbs bar is hidden.
        XCTAssertEqual(vm.phase, .guess)
        do {
            let (host, window, _) = hostView(
                ShowdownView14973(viewModel: vm, cardRatingController: controller, ratingDay: "2026-12-09"),
                height: 980
            )
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }
            let preText = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")
            XCTAssertFalse(preText.contains(DailyGameCopy12619.cardRatingPrompt))
        }

        // Reveal -> thumbs bar renders, fails cleanly with retry copy, then retries to .down.
        let ratedCardId = try XCTUnwrap(vm.currentCard?.id)
        XCTAssertTrue(RodeoCard14919.isServedCardId(ratedCardId))
        vm.revealCurrentCard()
        XCTAssertEqual(vm.phase, .reveal)

        let (host, window, image) = hostView(
            ShowdownView14973(viewModel: vm, cardRatingController: controller, ratingDay: "2026-12-09"),
            height: 980
        )
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        try exportPNGIfRequested(image, fileName: "15363-showdown-thumbs-390.png")
        let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: image)
        XCTAssertTrue(ellipses.isEmpty, "Unexpected truncation ellipses on Showdown reveal: \(ellipses)")

        let revealText = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")
        XCTAssertTrue(revealText.contains(DailyGameCopy12619.cardRatingPrompt))

        let downBtn = try XCTUnwrap(
            DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0 == DailyGameCopy12619.cardRatingDownAccessibilityLabel })
        )
        XCTAssertTrue(downBtn.accessibilityActivate())
        for _ in 0..<25 where sentRequests.isEmpty || controller.isSending(day: "2026-12-09", cardId: ratedCardId) {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        pump(host)
        XCTAssertEqual(sentRequests.count, 1)
        XCTAssertEqual(sentRequests[0].cardId, ratedCardId)
        XCTAssertEqual(sentRequests[0].vote, .down)
        XCTAssertNil(controller.vote(forDay: "2026-12-09", cardId: ratedCardId))
        XCTAssertEqual(
            controller.errorMessage(forDay: "2026-12-09", cardId: ratedCardId),
            DailyGameCopy12619.cardRatingNotSaved
        )
        let errText = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")
        XCTAssertTrue(errText.contains(DailyGameCopy12619.cardRatingNotSaved))

        // Retry with server healthy -> succeeds and locks selection.
        shouldFail = false
        let retryBtn = try XCTUnwrap(
            DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0 == DailyGameCopy12619.cardRatingDownAccessibilityLabel })
        )
        XCTAssertTrue(retryBtn.accessibilityActivate())
        for _ in 0..<25 where sentRequests.count < 2 || controller.isSending(day: "2026-12-09", cardId: ratedCardId) {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        XCTAssertEqual(sentRequests.count, 2)
        XCTAssertEqual(controller.vote(forDay: "2026-12-09", cardId: ratedCardId), .down)
        XCTAssertNil(controller.errorMessage(forDay: "2026-12-09", cardId: ratedCardId))
    }
    #endif
}
