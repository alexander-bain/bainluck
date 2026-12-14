import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Guards Call 311: open Daily, Rodeo, and Showdown cards show their context line
/// directly under the statement while the question is open, keep context on reveal,
/// and keep the primary action button on the first screen on a small phone.
@MainActor
final class OpenCardContextCall311Tests: XCTestCase {

    func testDailyOpenAndRevealShowContextWithoutGrowingOffSmallPhone() async throws {
        let edition = try Self.makeFixtureEdition()
        let suiteName = "Call311.Daily.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
        let store = DailyGameGroupStore12619(defaults: defaults)

        // Open card on a small phone (375x667, Card 2 without Card-1 intro banner, sliders & binary).
        let openVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        openVM.seedForTesting(
            edition,
            startAtIndex: 1,
            answers: [0],
            phase: .playingCard,
            secondsRemaining: 12,
            betCheckCompletedOnDevice: true
        )

        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let openRender = try await Self.render(
            NavigationStack { DailyGameView12619(vm: openVM, groupStore: store) },
            size: CGSize(width: 390, height: 844),
            dynamicType: .large,
            fileName: "call311-daily-open-default-390.png"
        )
        let axDump = DailyGameAXTreeCall227.strings(in: openRender.host)
        let promptFrame = try XCTUnwrap(
            Self.frame(ofIdentifier: "dailyGame12619.cardPrompt", in: openRender.host, window: openRender.window)
                ?? Self.frame(matchingText: "Team B clears the second round", in: openRender.host, window: openRender.window),
            "Missing open Daily card prompt; axStrings=\(axDump.prefix(20))"
        )
        let openContext = try XCTUnwrap(
            DailyGameAXTreeCall227.element(identifiedBy: "dailyGame12619.cardContext", in: openRender.host)
                ?? Self.element(matchingText: "Roster snapshot before kickoff.", in: openRender.host),
            "Call 311: open Daily card must show card.context under the statement; axStrings=\(axDump.prefix(25))"
        )
        let contextFrame = openRender.window.convert(openContext.accessibilityFrame, from: nil)
        let lockInFrame = try XCTUnwrap(
            Self.frame(ofIdentifier: "dailyGame.lockIn", in: openRender.host, window: openRender.window)
                ?? Self.frame(matchingText: "Lock in", in: openRender.host, window: openRender.window),
            "Missing dailyGame.lockIn frame; axStrings=\(axDump)"
        )
        XCTAssertTrue((openContext.accessibilityLabel ?? "").contains("Roster snapshot before kickoff."))
        XCTAssertLessThan(promptFrame.maxY, contextFrame.minY, "Context must appear below the statement")
        XCTAssertLessThan(contextFrame.maxY, lockInFrame.minY, "Context must appear above the Lock in button")
        XCTAssertLessThanOrEqual(lockInFrame.maxY, 844, "Lock in must stay on first screen (390x844)")

        // Small phone height check (375x667) at default text size
        let smallOpen = try await Self.render(
            NavigationStack { DailyGameView12619(vm: openVM, groupStore: store) },
            size: CGSize(width: 375, height: 667),
            dynamicType: .large,
            fileName: nil
        )
        let smallLockInFrame = try XCTUnwrap(
            Self.frame(ofIdentifier: "dailyGame.lockIn", in: smallOpen.host, window: smallOpen.window)
                ?? Self.frame(matchingText: "Lock in", in: smallOpen.host, window: smallOpen.window)
        )
        XCTAssertLessThanOrEqual(
            smallLockInFrame.maxY,
            667,
            "Lock in must remain on the first screen on a 375x667 small phone (got maxY=\(smallLockInFrame.maxY))"
        )

        // Largest text picture (390 wide, AX5)
        _ = try await Self.render(
            NavigationStack { DailyGameView12619(vm: openVM, groupStore: store) },
            size: CGSize(width: 390, height: 2400),
            dynamicType: .accessibility5,
            fileName: "call311-daily-open-ax5-390.png"
        )

        // Reveal card keeps card.context visible
        let revealVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        revealVM.seedForTesting(
            edition,
            startAtIndex: 1,
            answers: [0, 1],
            phase: .revealedCard(DailyGameViewModel12619.CardReveal(
                cardIndex: 1,
                guess: 1,
                points: 20,
                timedOut: false,
                coinTapIndex: nil
            )),
            betCheckCompletedOnDevice: true
        )
        let revealRender = try await Self.render(
            NavigationStack { DailyGameView12619(vm: revealVM, groupStore: store) },
            size: CGSize(width: 390, height: 844),
            dynamicType: .large,
            fileName: "call311-daily-reveal-default-390.png"
        )
        let revealContext = try XCTUnwrap(
            DailyGameAXTreeCall227.element(identifiedBy: "dailyGame12619.cardContext", in: revealRender.host)
                ?? Self.element(matchingText: "Roster snapshot before kickoff.", in: revealRender.host),
            "Reveal Daily card must keep card.context"
        )
        XCTAssertTrue((revealContext.accessibilityLabel ?? "").contains("Roster snapshot before kickoff."))
    }

    func testRodeoAndShowdownShowContextUnderStatementOpenAndReveal() async throws {
        let suiteName = "Call311.RodeoShowdown.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let bank = (0..<12).map { idx in
            RodeoCard14919(
                id: "call311-card-\(idx + 1)",
                cardId: 500 + idx,
                marketId: 6000 + idx,
                outcomeId: 7000 + idx,
                topic: .sports,
                prompt: "Harbor City wins the opening series",
                sub: "Early season projection from three books.",
                answer: 54
            )
        }

        DailyGameAXTreeCall227.ensureAutomationEnabled()
        // Rodeo open + reveal
        let rodeoVM = RodeoViewModel14973(
            progressStore: RodeoProgressStore14973(defaults: defaults),
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            randomSource: { 0.5 },
            initialBank: bank,
            initialPhase: .guess,
            initialGuess: 48
        )
        let rodeoOpen = try await Self.render(
            NavigationStack { RodeoView14973(vm: rodeoVM) },
            size: CGSize(width: 390, height: 844),
            dynamicType: .large,
            fileName: "call311-rodeo-open-default-390.png"
        )
        let rodeoPrompt = try XCTUnwrap(Self.frame(ofIdentifier: "rodeo14973.cardPrompt", in: rodeoOpen.host, window: rodeoOpen.window)
            ?? Self.frame(matchingText: "Harbor City wins the opening series", in: rodeoOpen.host, window: rodeoOpen.window))
        let rodeoSub = try XCTUnwrap(Self.frame(ofIdentifier: "rodeo14973.cardSub", in: rodeoOpen.host, window: rodeoOpen.window)
            ?? Self.frame(matchingText: "Early season projection from three books.", in: rodeoOpen.host, window: rodeoOpen.window))
        let rodeoLock = try XCTUnwrap(
            Self.frame(ofIdentifier: "rodeo14973.lock", in: rodeoOpen.host, window: rodeoOpen.window)
                ?? Self.frame(matchingText: "Lock it in", in: rodeoOpen.host, window: rodeoOpen.window),
            "Missing rodeo14973.lock; strings=\(DailyGameAXTreeCall227.strings(in: rodeoOpen.host))"
        )
        XCTAssertLessThan(rodeoPrompt.maxY, rodeoSub.minY, "Rodeo context subline must render under prompt")
        XCTAssertLessThan(rodeoSub.maxY, rodeoLock.minY, "Rodeo context subline must appear before slider/lock")
        XCTAssertLessThanOrEqual(rodeoLock.maxY, 844, "Rodeo Lock button must stay on 390x844 first screen")

        _ = try await Self.render(
            NavigationStack { RodeoView14973(vm: rodeoVM) },
            size: CGSize(width: 390, height: 2400),
            dynamicType: .accessibility5,
            fileName: "call311-rodeo-open-ax5-390.png"
        )

        rodeoVM.lockGuess()
        let rodeoReveal = try await Self.render(
            NavigationStack { RodeoView14973(vm: rodeoVM) },
            size: CGSize(width: 390, height: 844),
            dynamicType: .large,
            fileName: nil
        )
        let rodeoRevealSub = try XCTUnwrap(Self.frame(ofIdentifier: "rodeo14973.cardSub", in: rodeoReveal.host, window: rodeoReveal.window)
            ?? Self.frame(matchingText: "Early season projection from three books.", in: rodeoReveal.host, window: rodeoReveal.window))
        XCTAssertGreaterThan(rodeoRevealSub.height, 0, "Rodeo keeps context on reveal")

        // Showdown open + reveal
        let showdownVM = ShowdownViewModel14973(
            randomSource: { 0.5 },
            winChanceRounds: 100,
            seenStore: ShowdownSeenStore14973(defaults: defaults),
            initialBank: bank
        )
        showdownVM.updateTypedName(at: 0, value: "Maya")
        showdownVM.updateTypedName(at: 1, value: "Devon")
        showdownVM.startRound()

        let showdownOpen = try await Self.render(
            NavigationStack { ShowdownView14973(viewModel: showdownVM) },
            size: CGSize(width: 390, height: 844),
            dynamicType: .large,
            fileName: "call311-showdown-open-default-390.png"
        )
        let showdownPrompt = try XCTUnwrap(Self.frame(ofIdentifier: "showdown14973.cardPrompt", in: showdownOpen.host, window: showdownOpen.window)
            ?? Self.frame(matchingText: "Harbor City wins the opening series", in: showdownOpen.host, window: showdownOpen.window))
        let showdownSub = try XCTUnwrap(Self.frame(ofIdentifier: "showdown14973.cardSub", in: showdownOpen.host, window: showdownOpen.window)
            ?? Self.frame(matchingText: "Early season projection from three books.", in: showdownOpen.host, window: showdownOpen.window))
        let showdownButton = try XCTUnwrap(
            Self.frame(ofIdentifier: "showdown14973.showWorldNumber", in: showdownOpen.host, window: showdownOpen.window)
                ?? Self.frame(matchingText: "Show the world", in: showdownOpen.host, window: showdownOpen.window),
            "Missing showdown CTA; strings=\(DailyGameAXTreeCall227.strings(in: showdownOpen.host))"
        )
        XCTAssertLessThan(showdownPrompt.maxY, showdownSub.minY, "Showdown context subline must render under prompt")
        XCTAssertLessThan(showdownSub.maxY, showdownButton.minY, "Showdown context subline must appear before controls")
        XCTAssertLessThanOrEqual(showdownButton.maxY, 844, "Showdown CTA must stay on 390x844 first screen")

        _ = try await Self.render(
            NavigationStack { ShowdownView14973(viewModel: showdownVM) },
            size: CGSize(width: 390, height: 2400),
            dynamicType: .accessibility5,
            fileName: "call311-showdown-open-ax5-390.png"
        )

        showdownVM.revealCurrentCard()
        let showdownReveal = try await Self.render(
            NavigationStack { ShowdownView14973(viewModel: showdownVM) },
            size: CGSize(width: 390, height: 844),
            dynamicType: .large,
            fileName: nil
        )
        let showdownRevealSub = try XCTUnwrap(Self.frame(ofIdentifier: "showdown14973.cardSub", in: showdownReveal.host, window: showdownReveal.window)
            ?? Self.frame(matchingText: "Early season projection from three books.", in: showdownReveal.host, window: showdownReveal.window))
        XCTAssertGreaterThan(showdownRevealSub.height, 0, "Showdown keeps context on reveal")
    }

    // MARK: - Helpers

    private struct RenderedHost {
        let host: UIViewController
        let window: UIWindow
    }

    private static func render<V: View>(
        _ content: V,
        size: CGSize,
        dynamicType: DynamicTypeSize,
        fileName: String?
    ) async throws -> RenderedHost {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let scene = try XCTUnwrap(scenes.first { $0.activationState == .foregroundActive } ?? scenes.first)

        let wrapped = content
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)
            .frame(width: size.width, height: size.height, alignment: .top)
            .background(DS.surface)

        let host = hostForMeasurement(wrapped, at: dynamicType)
        host.view.backgroundColor = UIColor.white
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(origin: .zero, size: size)
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.frame = window.bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        try? await Task.sleep(nanoseconds: 180_000_000)
        host.view.layoutIfNeeded()

        if let fileName,
           let outRaw = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_SAVE_CALL311_RENDERS_DIR"]
            ?? ProcessInfo.processInfo.environment["BL_SAVE_CALL311_RENDERS_DIR"],
           !outRaw.isEmpty {
            let dir = URL(fileURLWithPath: outRaw, isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2
            let image = UIGraphicsImageRenderer(size: size, format: fmt).image { ctx in
                UIColor.white.setFill()
                ctx.fill(CGRect(origin: .zero, size: size))
                if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) {
                    window.layer.render(in: ctx.cgContext)
                }
            }
            if let data = image.pngData() {
                try data.write(to: dir.appendingPathComponent(fileName))
            }
        }
        return RenderedHost(host: host, window: window)
    }

    private static func frame(ofIdentifier id: String, in root: NSObject, window: UIWindow) -> CGRect? {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        guard let el = DailyGameAXTreeCall227.element(identifiedBy: id, in: root) else { return nil }
        let r = window.convert(el.accessibilityFrame, from: nil)
        return (!r.isNull && !r.isEmpty) ? r : nil
    }

    private static func element(matchingText needle: String, in root: NSObject) -> NSObject? {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        while !queue.isEmpty {
            let current = queue.removeFirst()
            let label = current.accessibilityLabel ?? ""
            let title = (current as? UILabel)?.text ?? (current as? UIButton)?.currentTitle ?? ""
            if label.localizedCaseInsensitiveContains(needle) || title.localizedCaseInsensitiveContains(needle) {
                return current
            }
            for child in DailyGameAXTreeCall227.children(of: current) {
                if visited.insert(ObjectIdentifier(child)).inserted {
                    queue.append(child)
                }
            }
        }
        return nil
    }

    private static func frame(matchingText prefix: String, in root: NSObject, window: UIWindow) -> CGRect? {
        guard let el = element(matchingText: prefix, in: root) else { return nil }
        let r = window.convert(el.accessibilityFrame, from: nil)
        return (!r.isNull && !r.isEmpty) ? r : nil
    }

    private static func makeFixtureEdition() throws -> DailyGameEdition12619 {
        let json = """
        {
          "day": "2026-12-10",
          "today_day": "2026-12-10",
          "is_today": true,
          "edition_code": "K9",
          "frozen_at": "2026-12-10T14:00:00Z",
          "pack": {
            "id": "2026-12-10",
            "code": "K9",
            "asOf": "Thu Dec 10, 6:00 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Pick higher or lower."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number."}
            ],
            "coinTaps": [0, 1, 0, 1, 0, 2, 1, 0, 3, 1, null, null, null, null, null],
            "topics": ["Sports", "Stars", "Odd stuff"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"⚽","extras":["🥅"],"prompt":"Home side wins opening match","short":"Home opener","context":"Fixture line from three venues.","answer":24},
              {"id":"e2","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏀","extras":["🏟️"],"prompt":"Team B clears the second round","short":"Round 2","context":"Roster snapshot before kickoff.","answer":62},
              {"id":"e3","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🛰️","extras":["🚀"],"prompt":"Launch occurs before Friday","short":"Rocket launch","context":"Manifest.","answer":12},
              {"id":"e4","kind":"side","flavor":"side","ours":false,"topic":"Stars","emoji":"🎬","extras":["🏆"],"prompt":"Film opens above target","short":"Box office","context":"Box office.","answer":70},
              {"id":"e5","kind":"side","flavor":"side","ours":false,"topic":"Stars","emoji":"🎵","extras":["🎤"],"prompt":"Tour opens in June","short":"Summer tour","context":"Schedule.","answer":74},
              {"id":"m1","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛳","extras":["🏆"],"prompt":"Player wins tournament","short":"Golf open","context":"Odds.","answer":15,"options":[7,15,28,42]},
              {"id":"m2","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"🏈","extras":["🏟️"],"prompt":"Conference favorite seeded first","short":"Seed one","context":"Odds.","answer":32,"options":[11,18,26,32]},
              {"id":"m3","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"❄️","extras":["🌡️"],"prompt":"First snow before month end","short":"First snow","context":"Forecast.","answer":68,"options":[35,51,68,84]},
              {"id":"m4","kind":"four","flavor":"four","ours":false,"topic":"Stars","emoji":"📺","extras":["⭐"],"prompt":"Series tops weekly chart","short":"Weekly chart","context":"Ratings.","answer":41,"options":[10,19,24,41]},
              {"id":"m5","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"🚆","extras":["🗺️"],"prompt":"Ridership exceeds target","short":"Transit","context":"Report.","answer":21,"options":[9,21,36,52]},
              {"id":"h1","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏒","extras":["🥅"],"prompt":"Home club reaches playoffs","short":"Playoffs","context":"Standings.","answer":64,"roastHigh":"Bullish.","roastLow":"Conservative."},
              {"id":"h2","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"⚡","extras":["🔋"],"prompt":"Grid share tops 12%","short":"Grid share","context":"Quarterly data.","answer":38,"roastHigh":"Optimistic.","roastLow":"Cautious."},
              {"id":"h3","kind":"chance","flavor":"straight","ours":false,"topic":"Stars","emoji":"🎮","extras":["📀"],"prompt":"Game ships 10M copies","short":"10M copies","context":"Tracking.","answer":73,"roastHigh":"Confident.","roastLow":"Reserved."},
              {"id":"h4","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"⚾","extras":["🏟️"],"prompt":"Club repeats division title","short":"Division title","context":"Projection.","answer":77,"roastHigh":"Steady.","roastLow":"Longshot take."},
              {"id":"h5","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🌧️","extras":["☔"],"prompt":"Rain measured Friday","short":"Friday rain","context":"Forecast.","answer":81,"roastHigh":"Likely wet.","roastLow":"Dry bet."}
            ]
          }
        }
        """
        let data = try XCTUnwrap(json.data(using: .utf8))
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: data)
    }
}
