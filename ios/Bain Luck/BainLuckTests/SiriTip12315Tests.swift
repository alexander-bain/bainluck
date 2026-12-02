import SwiftUI
import XCTest
@testable import Bain_Luck

/// #12315 — the Siri hint in My Stuff hides for good once closed or used.
/// (The Spotlight half went live separately as #12479, with its own tests in
/// SpotlightAbbreviations12315Tests.)
@MainActor
final class SiriTip12315Tests: XCTestCase {
    // MARK: - The Siri hint

    func testTheHintHidesOnceClosedOnceUsedAndWhileTipsAreHidden() {
        XCTAssertTrue(SiriProbabilityTipRule12315.shows(dismissed: false, used: false, option: .normal))
        XCTAssertTrue(SiriProbabilityTipRule12315.shows(dismissed: false, used: false, option: .reset))
        XCTAssertFalse(SiriProbabilityTipRule12315.shows(dismissed: true, used: false, option: .normal))
        XCTAssertFalse(SiriProbabilityTipRule12315.shows(dismissed: false, used: true, option: .normal))
        XCTAssertFalse(SiriProbabilityTipRule12315.shows(dismissed: false, used: false, option: .hidden))
    }

    func testOnlyAResetLaunchBringsTheHintBack() throws {
        let suite = "SiriTip12315Tests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        SiriProbabilityTipRule12315.markUsed(defaults)
        defaults.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        for option in [ContextualTipLaunchOption10876.normal, .hidden] {
            XCTAssertEqual(SiriProbabilityTipRule12315.apply(option, to: defaults), option)
            XCTAssertTrue(defaults.bool(forKey: SiriProbabilityTipRule12315.usedKey), "\(option) forgot a use")
            XCTAssertTrue(defaults.bool(forKey: SiriProbabilityTipRule12315.dismissedKey), "\(option) forgot a close")
        }
        XCTAssertEqual(SiriProbabilityTipRule12315.apply(.reset, to: defaults), .reset)
        XCTAssertFalse(defaults.bool(forKey: SiriProbabilityTipRule12315.usedKey))
        XCTAssertFalse(defaults.bool(forKey: SiriProbabilityTipRule12315.dismissedKey))
    }

    /// Running either Siri probability shortcut counts as having learned it,
    /// whatever the answer. `perform()` reads the network, so the call is held
    /// by its source.
    func testSiriShortcutsMarkTheHintUsedBeforeAnswering() throws {
        let intentsSource = try String(contentsOf: Self.appDir.appendingPathComponent("Intents/BainLuckIntents10873.swift"),
                                       encoding: .utf8)
        let getProb = try XCTUnwrap(intentsSource.range(of: "struct GetProbabilityIntent10873"))
        let getProbPerform = try XCTUnwrap(intentsSource.range(of: "func perform()", range: getProb.upperBound..<intentsSource.endIndex))
        let getProbAnswer = try XCTUnwrap(intentsSource.range(of: "try await answer(now:", range: getProbPerform.upperBound..<intentsSource.endIndex))
        XCTAssertTrue(intentsSource[getProbPerform.upperBound..<getProbAnswer.lowerBound].contains("SiriProbabilityTipRule12315.markUsed()"),
                      "Get Probability no longer marks the Siri hint used")

        let teamSource = try String(contentsOf: Self.appDir.appendingPathComponent("Intents/TeamGame208B.swift"),
                                    encoding: .utf8)
        let teamIntent = try XCTUnwrap(teamSource.range(of: "struct TeamChanceIntent208B"))
        let teamPerform = try XCTUnwrap(teamSource.range(of: "func perform()", range: teamIntent.upperBound..<teamSource.endIndex))
        let teamAnswer = try XCTUnwrap(teamSource.range(of: "await answer(now:", range: teamPerform.upperBound..<teamSource.endIndex))
        XCTAssertTrue(teamSource[teamPerform.upperBound..<teamAnswer.lowerBound].contains("SiriProbabilityTipRule12315.markUsed()"),
                      "Ask About a Team no longer marks the Siri hint used")
    }

    /// #12461 / #13662 Item 11 — the hint models a real conversational phrase
    /// backed by `BainLuckShortcuts10873`, never the removed "Get a probability
    /// from Bain Luck" phrase, and never raw `${team}` template syntax.
    func testTheHintUsesARegisteredNonParameterizedShortcutPhrase() throws {
        let tipSource = try String(contentsOf: Self.appDir.appendingPathComponent("Tips/SiriProbabilityTip12315.swift"),
                                   encoding: .utf8)
        XCTAssertTrue(SiriProbabilityTip12315.examplePhraseText.contains("Bain Luck"),
                      "The Siri hint copy must name Bain Luck")
        XCTAssertEqual(SiriProbabilityTip12315.examplePhraseText,
                       "Say \"Ask Bain Luck if the Celtics will win\"")
        #if os(iOS)
        XCTAssertTrue(MyStuffSiriTipsSheet12315.siriPhrases.contains("Ask Bain Luck if the Celtics will win"))
        #endif
        XCTAssertFalse(tipSource.contains("Lakers"),
                       "Example team must be Celtics everywhere, not Lakers (#13743)")
        XCTAssertFalse(SiriProbabilityTip12315.examplePhraseText.contains("${"),
                       "The Siri hint copy must never expose template syntax")
        XCTAssertTrue(tipSource.contains("MyStuffSiriTipsSheet12315"),
                      "Tapping the Siri hint must present the short Tips sheet")
        XCTAssertTrue(tipSource.contains("Ask hands-free for win probability"),
                      "Tips sheet copy must stay accurate to live-game win probability responses")
        XCTAssertFalse(tipSource.contains("a live score or"),
                       "Live games speak win probability only per ProbabilityAnswer10873.gameBothSides")
        XCTAssertTrue(tipSource.contains("dynamicTypeSize.isAccessibilitySize"),
                      "Siri tip card must switch to stacked layout for largest Dynamic Type sizes")
        XCTAssertFalse(tipSource.contains("Get a probability from Bain Luck"),
                       "The removed phrase must not appear in the Siri hint source")

        let intentsSource = try String(contentsOf: Self.appDir.appendingPathComponent("Intents/BainLuckIntents10873.swift"),
                                       encoding: .utf8)
        let shortcuts = try XCTUnwrap(intentsSource.range(of: "struct BainLuckShortcuts10873"))
        let shortcutsBody = intentsSource[shortcuts.lowerBound...]
        XCTAssertTrue(shortcutsBody.contains("intent: TeamChanceIntent208B()"),
                      "TeamChanceIntent208B must be registered in BainLuckShortcuts10873")
        XCTAssertTrue(shortcutsBody.contains("Ask \\(.applicationName) if the \\(\\.$team) will win"),
                      "Expected registered team phrase in BainLuckShortcuts10873")
        XCTAssertTrue(shortcutsBody.contains("intent: GetProbabilityIntent10873()"),
                      "GetProbabilityIntent10873 must be registered in BainLuckShortcuts10873")
    }

    #if os(iOS)
    private func renderInWindow<V: View>(
        width: CGFloat,
        height: CGFloat,
        @ViewBuilder content: () -> V
    ) -> UIImage {
        let host = hostForMeasurement(
            content()
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact),
            at: .large
        )
        host.overrideUserInterfaceStyle = .light
        let rect = CGRect(x: 0, y: 0, width: width, height: height)
        host.view.frame = rect

        let window: UIWindow
        if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first {
            window = UIWindow(windowScene: scene)
        } else {
            window = UIWindow(frame: rect)
        }
        window.frame = rect
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.05))
        let img = UIGraphicsImageRenderer(size: rect.size).image { _ in
            window.drawHierarchy(in: rect, afterScreenUpdates: true)
        }
        window.isHidden = true
        window.rootViewController = nil
        return img
    }

    func testDefaultTextSizeRenderSiriTipAndTipsSheet390() throws {
        UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey)
        UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.usedKey)

        let cardBanner = renderInWindow(width: 390, height: 140) {
            VStack(alignment: .leading, spacing: 8) {
                Text("MY STUFF SIRI TIP · DEFAULT TEXT (390pt)")
                    .font(.caption.bold())
                    .foregroundStyle(.secondary)
                    .padding(.horizontal, 16)
                SiriProbabilityTip12315()
            }
            .padding(.top, 8)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
            .background(Color(.systemGroupedBackground))
        }

        let sheetImg = renderInWindow(width: 390, height: 700) {
            MyStuffSiriTipsSheet12315()
        }

        let pad: CGFloat = 12
        let width: CGFloat = 390
        let totalHeight = cardBanner.size.height + pad + 20 + sheetImg.size.height
        let composite = UIGraphicsImageRenderer(size: CGSize(width: width, height: totalHeight)).image { ctx in
            UIColor.systemGroupedBackground.setFill()
            ctx.fill(CGRect(x: 0, y: 0, width: width, height: totalHeight))
            cardBanner.draw(in: CGRect(x: 0, y: 0, width: width, height: cardBanner.size.height))
            let attrs: [NSAttributedString.Key: Any] = [
                .font: UIFont.boldSystemFont(ofSize: 12),
                .foregroundColor: UIColor.secondaryLabel,
            ]
            NSString(string: "TIPS SHEET · DEFAULT TEXT (390pt)").draw(
                at: CGPoint(x: 16, y: cardBanner.size.height + pad),
                withAttributes: attrs
            )
            sheetImg.draw(in: CGRect(x: 0, y: cardBanner.size.height + pad + 20, width: width, height: sheetImg.size.height))
        }
        let data = try XCTUnwrap(composite.pngData())
        XCTAssertGreaterThan(data.count, 10000)

        if let dir = ProcessInfo.processInfo.environment["SIRI_13743_RENDER_DIR"], !dir.isEmpty {
            let url = URL(fileURLWithPath: dir, isDirectory: true)
            try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
            try data.write(to: url.appendingPathComponent("sheet-13743-siri-celtics-390.png"), options: .atomic)
        }
    }
    #endif

    private static var appDir: URL {
        URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("Bain Luck")
    }
}
