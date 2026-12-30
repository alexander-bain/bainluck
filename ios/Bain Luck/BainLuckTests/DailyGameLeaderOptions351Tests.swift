import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// Regression guard for Report #351 (`#16286`, Call 524):
/// A 4-option `.leader` Daily card must surface an explicit `"4 options"` count cue
/// (default and AX5, no truncation) and keep option 3 visibly peeking above the sticky
/// `"Lock in"` footer at 390×844 default text size.
@MainActor
final class DailyGameLeaderOptions351Tests: XCTestCase {

    func testFourOptionLeaderCardShowsCountCueAndOption3PeeksAboveLockIn() async throws {
        let edition = try Self.makeFourOptionLeaderEdition(day: Self.todayPacificDay(), isToday: true)
        let suiteName = "Report351.Leader.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
        let store = DailyGameGroupStore12619(defaults: defaults)
        let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        // Index 9 (10th card, Medium 5 of 5) with realistic 3-line prompt & 2-line context.
        vm.seedForTesting(
            edition,
            startAtIndex: 9,
            answers: Array(repeating: 0, count: 9),
            phase: .playingCard,
            secondsRemaining: 12,
            betCheckCompletedOnDevice: true
        )

        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let rootView = TabView {
            NavigationStack { DailyGameView12619(vm: vm, groupStore: store) }
                .tabItem { Label("Play", systemImage: "gamecontroller") }
        }

        // 1) Default text size at 390x844 inside a real TabView (same Pacific day, no earlier-Daily banner).
        let defaultRender = try await Self.render(rootView, size: CGSize(width: 390, height: 844), dynamicType: .large)
        XCTAssertFalse(
            vm.newerDailyAvailable,
            "Same-day Pacific fixture must not show the earlier-Daily banner"
        )
        let defaultOCR = try Self.recognizeText(in: defaultRender.image)
        XCTAssertTrue(
            defaultOCR.contains("4 options"),
            "Default 390x844 4-option leader card must show '4 options' cue; OCR=\(defaultOCR)"
        )
        XCTAssertFalse(defaultOCR.contains("…"), "Default 390x844 OCR must not truncate: \(defaultOCR)")

        let lockInFrame = try XCTUnwrap(
            Self.frame(ofIdentifier: "dailyGame.lockIn", in: defaultRender.host, window: defaultRender.window)
                ?? Self.frame(matchingText: "Lock in", in: defaultRender.host, window: defaultRender.window),
            "Missing sticky Lock in button"
        )
        let footerTopFromContainer = Self.frame(ofIdentifier: "dailyGame.lockInFooter", in: defaultRender.host, window: defaultRender.window)?.minY
        let actualFooterTop = min(footerTopFromContainer ?? (lockInFrame.minY - 11), lockInFrame.minY - 11)
        let opt3Frame = try XCTUnwrap(
            Self.frame(matchingText: "North Strings", in: defaultRender.host, window: defaultRender.window),
            "Missing option 3 frame ('North Strings')"
        )
        let peekPoints = actualFooterTop - opt3Frame.minY
        print("[Report351 default 390x844] opt3.minY=\(opt3Frame.minY) footerTop=\(actualFooterTop) footerContainerMinY=\(String(describing: footerTopFromContainer)) lockIn.minY=\(lockInFrame.minY) peek=\(peekPoints)")
        XCTAssertGreaterThanOrEqual(
            peekPoints,
            24,
            "Option 3 must visibly peek at least 24pt above the actual footer top on 390x844 (opt3.minY=\(opt3Frame.minY), footerTop=\(actualFooterTop))"
        )
        XCTAssertTrue(
            defaultOCR.contains("North Strings"),
            "Option 3 label ('North Strings') must be visibly readable above the footer divider on 390x844; OCR=\(defaultOCR)"
        )

        // Optional PNG capture only when explicitly requested via env var.
        let captureDir = ProcessInfo.processInfo.environment["CAPTURE_351_DIR"].map { URL(fileURLWithPath: $0) }
        if let captureDir {
            try FileManager.default.createDirectory(at: captureDir, withIntermediateDirectories: true)
            try XCTUnwrap(defaultRender.image.pngData()).write(to: captureDir.appendingPathComponent("report351-default-390x844.png"))
        }

        // Unconditionally verify a scrollable container exists, overflows the visible area above the sticky footer
        // (accounting for top/bottom adjustedContentInset), and scrolling to the true bottom brings option 4
        // ('Pine Percussion') fully above the sticky footer divider with readable OCR.
        let sv = try XCTUnwrap(
            Self.findScrollView(in: defaultRender.host.view),
            "Expected scrollable container on 4-option leader card at 390x844"
        )
        let minOffset = -sv.adjustedContentInset.top
        let rawMaxOffset = sv.contentSize.height - sv.bounds.height + sv.adjustedContentInset.bottom
        let visibleHeight = sv.bounds.height - sv.adjustedContentInset.top - sv.adjustedContentInset.bottom
        print("[Report351 scroll metrics] content=\(sv.contentSize.height) bounds=\(sv.bounds.height) insetTop=\(sv.adjustedContentInset.top) insetBottom=\(sv.adjustedContentInset.bottom) visible=\(visibleHeight) minOffset=\(minOffset) rawMaxOffset=\(rawMaxOffset)")
        XCTAssertGreaterThan(
            rawMaxOffset,
            minOffset,
            "Expected scrollable overflow on 4-option leader card at 390x844 (content=\(sv.contentSize.height), visible=\(visibleHeight), minOffset=\(minOffset), maxOffset=\(rawMaxOffset))"
        )
        let targetOffset = max(minOffset, rawMaxOffset)
        sv.setContentOffset(CGPoint(x: 0, y: targetOffset), animated: false)
        defaultRender.host.view.setNeedsLayout()
        defaultRender.host.view.layoutIfNeeded()
        try? await Task.sleep(nanoseconds: 120_000_000)
        defaultRender.host.view.layoutIfNeeded()

        let opt4Frame = try XCTUnwrap(
            Self.frame(matchingText: "Pine Percussion", in: defaultRender.host, window: defaultRender.window),
            "Option 4 ('Pine Percussion') must be reachable after scrolling to bottom at 390x844"
        )
        XCTAssertGreaterThan(opt4Frame.height, 0, "Option 4 frame must have positive height")
        XCTAssertLessThanOrEqual(
            opt4Frame.maxY,
            actualFooterTop + 1,
            "Option 4 must sit cleanly above the actual footer top after scrolling (opt4.maxY=\(opt4Frame.maxY), footerTop=\(actualFooterTop))"
        )

        let scrolledFmt = UIGraphicsImageRendererFormat()
        scrolledFmt.scale = 2
        scrolledFmt.opaque = true
        let scrolledImg = UIGraphicsImageRenderer(size: CGSize(width: 390, height: 844), format: scrolledFmt).image { ctx in
            UIColor.white.setFill()
            ctx.fill(CGRect(origin: .zero, size: CGSize(width: 390, height: 844)))
            if !defaultRender.host.view.drawHierarchy(in: defaultRender.host.view.bounds, afterScreenUpdates: true) {
                defaultRender.host.view.layer.render(in: ctx.cgContext)
            }
        }
        let scrolledOCR = try Self.recognizeText(in: scrolledImg)
        print("[Report351 scrolled 390x844] targetOffset=\(targetOffset) opt4.maxY=\(opt4Frame.maxY) footerTop=\(actualFooterTop) hasOpt4=\(scrolledOCR.contains("Pine Percussion"))")
        XCTAssertTrue(
            scrolledOCR.contains("Pine Percussion"),
            "Option 4 ('Pine Percussion') must be readable in OCR after scrolling at 390x844; OCR=\(scrolledOCR)"
        )
        defaultRender.window.isHidden = true
        defaultRender.window.rootViewController = nil

        // 2) AX5 text size at 390pt wide (taller viewport to inspect below-the-fold scrolled card) shows "4 options" cleanly.
        let axRender = try await Self.render(rootView, size: CGSize(width: 390, height: 2800), dynamicType: .accessibility5)
        let axOCR = try Self.recognizeText(in: axRender.image)
        XCTAssertTrue(
            axOCR.contains("4 options"),
            "AX5 390x844 4-option leader card must show '4 options' cue; OCR=\(axOCR)"
        )
        XCTAssertFalse(axOCR.contains("…"), "AX5 390x844 OCR must not truncate: \(axOCR)")
        if let captureDir {
            try XCTUnwrap(axRender.image.pngData()).write(to: captureDir.appendingPathComponent("report351-ax5-390x2800.png"))
        }
        axRender.window.isHidden = true
        axRender.window.rootViewController = nil

        // 3) Selecting last option (index 3), switching to index 1, reselecting index 3, and locking in persists index 3.
        vm.selectTapOption(3)
        XCTAssertEqual(vm.draftGuess, 3)
        vm.selectTapOption(1)
        XCTAssertEqual(vm.draftGuess, 1)
        vm.selectTapOption(3)
        XCTAssertEqual(vm.draftGuess, 3)
        vm.lockInCurrentAnswer()
        XCTAssertEqual(vm.answers[9], 3, "Lock in must commit selected final option index 3")
    }

    /// Separate rollover coverage: an earlier Pacific-day edition shows `"This is an earlier Daily."`
    /// banner (reducing initial option-3 peek), while keeping `"4 options"` visible and option 4
    /// scrollable and selectable above the sticky `"Lock in"` footer.
    func testEarlierDailyBannerKeepsCueVisibleAndOption4Scrollable() async throws {
        let edition = try Self.makeFourOptionLeaderEdition(day: "2026-12-20", isToday: true)
        let suiteName = "Report351.Rollover.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
        let store = DailyGameGroupStore12619(defaults: defaults)
        let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        vm.seedForTesting(
            edition,
            startAtIndex: 9,
            answers: Array(repeating: 0, count: 9),
            phase: .playingCard,
            secondsRemaining: 12,
            betCheckCompletedOnDevice: true
        )

        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let rootView = TabView {
            NavigationStack { DailyGameView12619(vm: vm, groupStore: store) }
                .tabItem { Label("Play", systemImage: "gamecontroller") }
        }

        let render = try await Self.render(rootView, size: CGSize(width: 390, height: 844), dynamicType: .large)
        let ocr = try Self.recognizeText(in: render.image)
        XCTAssertTrue(ocr.contains("4 options"), "Rollover card must still show '4 options'; OCR=\(ocr)")

        let lockInFrame = try XCTUnwrap(
            Self.frame(ofIdentifier: "dailyGame.lockIn", in: render.host, window: render.window)
                ?? Self.frame(matchingText: "Lock in", in: render.host, window: render.window)
        )
        let footerTopFromContainer = Self.frame(ofIdentifier: "dailyGame.lockInFooter", in: render.host, window: render.window)?.minY
        let actualFooterTop = min(footerTopFromContainer ?? (lockInFrame.minY - 11), lockInFrame.minY - 11)
        let sv = try XCTUnwrap(Self.findScrollView(in: render.host.view))
        let targetOffset = max(-sv.adjustedContentInset.top, sv.contentSize.height - sv.bounds.height + sv.adjustedContentInset.bottom)
        sv.setContentOffset(CGPoint(x: 0, y: targetOffset), animated: false)
        render.host.view.setNeedsLayout()
        render.host.view.layoutIfNeeded()
        try? await Task.sleep(nanoseconds: 120_000_000)
        render.host.view.layoutIfNeeded()

        let opt4Frame = try XCTUnwrap(
            Self.frame(matchingText: "Pine Percussion", in: render.host, window: render.window),
            "Option 4 must remain reachable after scrolling under the earlier-Daily banner"
        )
        XCTAssertLessThanOrEqual(opt4Frame.maxY, actualFooterTop + 1)
        render.window.isHidden = true
        render.window.rootViewController = nil

        vm.selectTapOption(3)
        vm.lockInCurrentAnswer()
        XCTAssertEqual(vm.answers[9], 3)
    }

    // MARK: - Helpers

    private static func todayPacificDay() -> String {
        DailyGameBadge625A.pacificDayString(for: Date())
    }

    private struct RenderOutput {
        let host: UIViewController
        let window: UIWindow
        let image: UIImage
    }

    private static func findScrollView(in view: UIView) -> UIScrollView? {
        if let sv = view as? UIScrollView { return sv }
        for sub in view.subviews {
            if let found = findScrollView(in: sub) { return found }
        }
        return nil
    }

    private static func render<V: View>(_ view: V, size: CGSize, dynamicType: DynamicTypeSize) async throws -> RenderOutput {
        let host = hostForMeasurement(
            view.environment(\.colorScheme, .light),
            at: dynamicType
        )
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
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2
        fmt.opaque = true
        let img = UIGraphicsImageRenderer(size: size, format: fmt).image { ctx in
            UIColor.white.setFill()
            ctx.fill(frame)
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }
        return RenderOutput(host: host, window: window, image: img)
    }

    private static func recognizeText(in image: UIImage) throws -> String {
        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " | ")
    }

    private static func frame(ofIdentifier id: String, in root: NSObject, window: UIWindow) -> CGRect? {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        guard let el = DailyGameAXTreeCall227.element(identifiedBy: id, in: root) else { return nil }
        let r = window.convert(el.accessibilityFrame, from: nil)
        return (!r.isNull && !r.isEmpty) ? r : nil
    }

    private static func frame(matchingText needle: String, in root: NSObject, window: UIWindow) -> CGRect? {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        while !queue.isEmpty {
            let current = queue.removeFirst()
            let label = current.accessibilityLabel ?? ""
            let title = (current as? UILabel)?.text ?? (current as? UIButton)?.currentTitle ?? ""
            if label.localizedCaseInsensitiveContains(needle) || title.localizedCaseInsensitiveContains(needle) {
                let r = window.convert(current.accessibilityFrame, from: nil)
                if !r.isNull && !r.isEmpty { return r }
            }
            for child in DailyGameAXTreeCall227.children(of: current) {
                if visited.insert(ObjectIdentifier(child)).inserted {
                    queue.append(child)
                }
            }
        }
        return nil
    }

    private static func makeFourOptionLeaderEdition(day: String, isToday: Bool) throws -> DailyGameEdition12619 {
        let prompt = "Which of these groups is most likely to headline the 2027 Harbor Sound music festival?"
        let context = "Two groups can share top billing on the main stage. A name printed on the poster alone won't count."
        let json = """
        {
          "day": "\(day)",
          "today_day": "\(day)",
          "is_today": \(isToday),
          "edition_code": "R351",
          "frozen_at": "\(day)T08:09:00Z",
          "pack": {
            "id": "\(day)",
            "code": "R351",
            "asOf": "\(day), 12:09 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Pick higher or lower."},
              {"name": "Medium", "how": "Pick the favorite."},
              {"name": "Hard", "how": "Slide to the number."}
            ],
            "coinTaps": [0, 1, 0, 1, 0, 2, 1, 0, 3, 1, null, null, null, null, null],
            "topics": ["Sports", "Stars", "Odd stuff"],
            "cards": [
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"⚽","extras":["🥅"],"prompt":"Home side wins opener","short":"Opener","context":"Invented line.","answer":24},
              {"id":"e2","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏀","extras":["🏟️"],"prompt":"Road team wins series","short":"Series","context":"Invented line.","answer":62},
              {"id":"e3","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🛰️","extras":["🚀"],"prompt":"Launch occurs Friday","short":"Launch","context":"Invented line.","answer":12},
              {"id":"e4","kind":"side","flavor":"side","ours":false,"topic":"Stars","emoji":"🎬","extras":["🏆"],"prompt":"Film opens above mark","short":"Film","context":"Invented line.","answer":70},
              {"id":"e5","kind":"side","flavor":"side","ours":false,"topic":"Stars","emoji":"🎵","extras":["🎤"],"prompt":"Tour starts in June","short":"Tour","context":"Invented line.","answer":74},
              {"id":"m1","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛳","extras":["🏆"],"prompt":"Player wins open","short":"Open","context":"Invented line.","answer":15,"options":[7,15,28,42]},
              {"id":"m2","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"🏈","extras":["🏟️"],"prompt":"Seed one takes division","short":"Seed one","context":"Invented line.","answer":32,"options":[11,18,26,32]},
              {"id":"m3","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"❄️","extras":["🌡️"],"prompt":"First snow before Friday","short":"Snow","context":"Invented line.","answer":68,"options":[35,51,68,84]},
              {"id":"m4","kind":"four","flavor":"four","ours":false,"topic":"Stars","emoji":"📺","extras":["⭐"],"prompt":"Series tops chart","short":"Chart","context":"Invented line.","answer":41,"options":[10,19,24,41]},
              {"id":"m5","kind":"leader","flavor":"leader","ours":false,"topic":"Stars","emoji":"🎸","extras":[],"prompt":"\(prompt)","short":"Festival headliner","context":"\(context)","options":[{"label":"Harbor Quartet","short":"Harbor Quartet","emoji":"🎤","percent":38},{"label":"Cedar Brass","short":"Cedar Brass","emoji":"🎧","percent":29},{"label":"North Strings","short":"North Strings","emoji":"🎻","percent":19},{"label":"Pine Percussion","short":"Pine Percussion","emoji":"🥁","percent":14}]},
              {"id":"h1","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏒","extras":["🥅"],"prompt":"Club reaches playoffs","short":"Playoffs","context":"Invented line.","answer":64,"roastHigh":"Bullish.","roastLow":"Conservative."},
              {"id":"h2","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"⚡","extras":["🔋"],"prompt":"Grid share tops 12%","short":"Grid share","context":"Invented line.","answer":38,"roastHigh":"Optimistic.","roastLow":"Cautious."},
              {"id":"h3","kind":"chance","flavor":"straight","ours":false,"topic":"Stars","emoji":"🎮","extras":["📀"],"prompt":"Game ships 10M copies","short":"Copies","context":"Invented line.","answer":73,"roastHigh":"Confident.","roastLow":"Reserved."},
              {"id":"h4","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"⚾","extras":["🏟️"],"prompt":"Club repeats title","short":"Title","context":"Invented line.","answer":77,"roastHigh":"Steady.","roastLow":"Longshot."},
              {"id":"h5","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🌧️","extras":["☔"],"prompt":"Rain measured Friday","short":"Rain","context":"Invented line.","answer":81,"roastHigh":"Wet.","roastLow":"Dry."}
            ]
          }
        }
        """
        let data = try XCTUnwrap(json.data(using: .utf8))
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: data)
    }
}
