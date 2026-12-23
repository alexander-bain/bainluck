import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

#if os(iOS)
/// #12527 — Guard + behavior + simulator ON/OFF visual verification for Reduce Motion.
@MainActor
final class ReduceMotionGuard12527Tests: XCTestCase {

    // MARK: - Guard Scanner

    private static let helperPathSuffix = "Bain Luck/Utilities/ReduceMotionSupport.swift"
    private static let keyframeExemptSuffix = "Bain Luck/Components/EkgHeartbeatView.swift"
    private static let deferredBuilderCDraftSuffixes: Set<String> = [
        "Bain Luck/Views/FeedView.swift",   // #13749 (Builder C open draft)
        "Bain Luck/Views/SearchView.swift", // #13750 (Builder C open draft)
    ]

    private static let forbiddenPatterns: [(name: String, regex: NSRegularExpression)] = {
        let specs: [(String, String)] = [
            ("withAnimation", #"\bwithAnimation\b"#),
            (".animation(", #"\.animation\s*\("#),
            (".transition(", #"\.transition\s*\("#),
            (".repeatForever", #"\.repeatForever\b"#),
            (".keyframeAnimator", #"\.keyframeAnimator\b"#),
            (".phaseAnimator", #"\.phaseAnimator\b"#),
            (".contentTransition(.numericText", #"\.contentTransition\s*\(\s*\.numericText"#),
        ]
        return specs.map { name, pattern in
            (name, try! NSRegularExpression(pattern: pattern, options: []))
        }
    }()

    nonisolated static func stripCommentsAndStrings(_ source: String) -> String {
        var result = ""
        result.reserveCapacity(source.count)
        let chars = Array(source)
        var i = 0
        var blockDepth = 0
        var inLineComment = false
        var inString = false

        while i < chars.count {
            let c = chars[i]
            let next: Character? = (i + 1 < chars.count) ? chars[i + 1] : nil

            if inLineComment {
                if c == "\n" {
                    inLineComment = false
                    result.append(c)
                }
                i += 1
                continue
            }

            if blockDepth > 0 {
                if c == "/" && next == "*" {
                    blockDepth += 1
                    i += 2
                    continue
                }
                if c == "*" && next == "/" {
                    blockDepth -= 1
                    i += 2
                    continue
                }
                if c == "\n" { result.append(c) }
                i += 1
                continue
            }

            if inString {
                if c == "\\" && next != nil {
                    i += 2
                    continue
                }
                if c == "\"" {
                    inString = false
                    result.append("\"")
                }
                i += 1
                continue
            }

            if c == "/" && next == "/" {
                inLineComment = true
                i += 2
                continue
            }
            if c == "/" && next == "*" {
                blockDepth = 1
                i += 2
                continue
            }
            if c == "\"" {
                inString = true
                result.append("\"")
                i += 1
                continue
            }

            result.append(c)
            i += 1
        }
        return result
    }

    nonisolated static func findViolations(in source: String) -> [(line: Int, pattern: String)] {
        let stripped = stripCommentsAndStrings(source)
        let lines = stripped.components(separatedBy: "\n")
        var hits: [(line: Int, pattern: String)] = []
        for (idx, line) in lines.enumerated() {
            let range = NSRange(line.startIndex..<line.endIndex, in: line)
            for (name, regex) in forbiddenPatterns {
                if regex.firstMatch(in: line, options: [], range: range) != nil {
                    hits.append((idx + 1, name))
                }
            }
        }
        return hits
    }

    private func iosRootURL() throws -> URL {
        var url = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        for _ in 0..<8 {
            let candidate = url.appendingPathComponent("ios/Bain Luck/Bain Luck/Utilities/ReduceMotionSupport.swift")
            if FileManager.default.fileExists(atPath: candidate.path) {
                return url.appendingPathComponent("ios/Bain Luck", isDirectory: true)
            }
            url.deleteLastPathComponent()
        }
        throw NSError(domain: "ReduceMotionGuard12527", code: 1, userInfo: [
            NSLocalizedDescriptionKey: "Could not locate ios/Bain Luck root from \(#filePath)",
        ])
    }

    private func relativePath(of fileURL: URL, under root: URL) -> String {
        let full = fileURL.standardizedFileURL.path
        let base = root.standardizedFileURL.path + "/"
        if full.hasPrefix(base) {
            return String(full.dropFirst(base.count))
        }
        return full
    }

    func testEveryAnimatingFileUsesReduceMotionSupport() throws {
        let root = try iosRootURL()
        let fm = FileManager.default
        guard let enumerator = fm.enumerator(
            at: root,
            includingPropertiesForKeys: [.isRegularFileKey],
            options: [.skipsHiddenFiles]
        ) else {
            XCTFail("Failed to enumerate \(root.path)")
            return
        }

        var unexpectedViolations: [String] = []
        var sawHelper = false
        var sawKeyframeExempt = false

        for case let fileURL as URL in enumerator {
            let path = fileURL.path
            guard path.hasSuffix(".swift") else { continue }
            if path.contains("BainLuckTests/")
                || path.contains("BainLuckUITests/")
                || path.contains("/build/")
                || path.contains("/.build/")
                || path.contains("/DerivedData/") {
                continue
            }

            let rel = relativePath(of: fileURL, under: root)
            if rel == Self.helperPathSuffix {
                sawHelper = true
                continue
            }
            if Self.deferredBuilderCDraftSuffixes.contains(rel) {
                continue
            }

            let source = try String(contentsOf: fileURL, encoding: .utf8)
            if rel == Self.keyframeExemptSuffix {
                sawKeyframeExempt = true
                XCTAssertTrue(
                    source.contains("ReduceMotionSupport.isReduced("),
                    "\(rel) uses .keyframeAnimator and must gate via ReduceMotionSupport.isReduced(...)"
                )
                let hits = Self.findViolations(in: source).filter { $0.pattern != ".keyframeAnimator" }
                for hit in hits {
                    unexpectedViolations.append("\(rel):\(hit.line) raw \(hit.pattern)")
                }
                continue
            }

            for hit in Self.findViolations(in: source) {
                unexpectedViolations.append("\(rel):\(hit.line) raw \(hit.pattern)")
            }
        }

        XCTAssertTrue(sawHelper, "Missing \(Self.helperPathSuffix)")
        XCTAssertTrue(sawKeyframeExempt, "Missing \(Self.keyframeExemptSuffix)")
        XCTAssertTrue(
            unexpectedViolations.isEmpty,
            "Found raw animation API calls outside ReduceMotionSupport:\n" + unexpectedViolations.joined(separator: "\n")
        )
    }

    func testPlantedUnhelpedAnimationMutantFails() {
        let mutants = [
            "withAnimation(.easeInOut) { flag.toggle() }",
            "Text(\"hi\").animation(.default, value: flag)",
            "Text(\"hi\").transition(.move(edge: .bottom))",
            "let anim = Animation.linear(duration: 1).repeatForever(autoreverses: false)",
            "Circle().keyframeAnimator(initialValue: 0, trigger: flag) { v, _ in v }",
            "Circle().phaseAnimator([0, 1]) { v, _ in v }",
            "Text(\"50%\").contentTransition(.numericText())",
        ]
        for snippet in mutants {
            let hits = Self.findViolations(in: snippet)
            XCTAssertFalse(hits.isEmpty, "Scanner failed to catch planted mutant: \(snippet)")
        }

        let compliantAndComments = """
        // withAnimation(.easeInOut) { ignoredComment = true }
        /* .animation(.default, value: x) .transition(.opacity) */
        ReduceMotionSupport.withMotion(.easeInOut(duration: 0.2), reduceMotion: reduceMotion) { open.toggle() }
        Text("50%").motionContentTransition(.numericText(), reduceMotion: reduceMotion)
        Text("bar").motionAnimation(.easeOut(duration: 0.2), value: open, reduceMotion: reduceMotion)
        Text("toast").motionTransition(.move(edge: .bottom), reduceMotion: reduceMotion)
        """
        XCTAssertTrue(
            Self.findViolations(in: compliantAndComments).isEmpty,
            "Compliant ReduceMotionSupport usage and comments should not be flagged"
        )
    }

    // MARK: - Helper Policy Behavior

    func testReduceMotionSupportBehavior() {
        ReduceMotionSupport.testingOverride = nil
        defer { ReduceMotionSupport.testingOverride = nil }

        XCTAssertNil(ReduceMotionSupport.animation(.easeInOut(duration: 0.2), reduceMotion: true))
        XCTAssertNotNil(ReduceMotionSupport.animation(.easeInOut(duration: 0.2), reduceMotion: false))
        XCTAssertNil(ReduceMotionSupport.shimmerAnimation(reduceMotion: true))
        XCTAssertNotNil(ReduceMotionSupport.shimmerAnimation(reduceMotion: false))
        XCTAssertNil(ReduceMotionSupport.pulseAnimation(reduceMotion: true))
        XCTAssertNotNil(ReduceMotionSupport.pulseAnimation(reduceMotion: false))

        var value = 0
        var completed = false
        ReduceMotionSupport.withMotion(.easeOut(duration: 0.2), reduceMotion: true, {
            value = 42
        }, completion: {
            completed = true
        })
        XCTAssertEqual(value, 42)
        XCTAssertTrue(completed)

        ReduceMotionSupport.testingOverride = true
        XCTAssertTrue(ReduceMotionSupport.isReduced(false))
        XCTAssertNil(ReduceMotionSupport.animation(.default, reduceMotion: false))

        ReduceMotionSupport.testingOverride = false
        XCTAssertFalse(ReduceMotionSupport.isReduced(true))
        XCTAssertNotNil(ReduceMotionSupport.animation(.default, reduceMotion: true))
    }

    // MARK: - Simulator ON vs OFF Visual Comparison

    private var exportDir: URL? {
        let raw = ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_12527_DIR"]
            ?? ProcessInfo.processInfo.environment["EXPORT_12527_DIR"]
        guard let raw, !raw.isEmpty else { return nil }
        return URL(fileURLWithPath: raw, isDirectory: true)
    }

    private func renderPanel(reduceMotionOn: Bool) -> UIImage {
        ReduceMotionSupport.testingOverride = reduceMotionOn
        defer { ReduceMotionSupport.testingOverride = nil }

        let t0 = Date(timeIntervalSince1970: 1_793_000_000)
        let obs0 = EkgTracker.Observation(
            eventId: 12527,
            transportOpen: true,
            confirmedAt: t0,
            priceObservedAt: t0
        )
        let obs1 = EkgTracker.Observation(
            eventId: 12527,
            transportOpen: true,
            confirmedAt: t0.addingTimeInterval(6),
            priceObservedAt: t0
        )
        let tracker = EkgTracker.empty
            .stepped(obs0, now: t0.addingTimeInterval(1))
            .stepped(obs1, now: t0.addingTimeInterval(6.2))
        let asOf = t0.addingTimeInterval(10)

        let pinManager = PinManager()
        let content = VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text(reduceMotionOn ? "REDUCE MOTION: ON" : "REDUCE MOTION: OFF")
                    .font(.caption.weight(.heavy))
                    .foregroundStyle(reduceMotionOn ? DS.emerald : .orange)
                Spacer()
                Text(reduceMotionOn ? "Static updates · zero shimmer/pulse" : "Standard motion")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }

            // 1. Live pill + EKG heartbeat
            HStack(spacing: 12) {
                StatusBadge(status: "live", gameClock: "5:42", period: "5:42 - 3rd Quarter")
                EkgHeartbeatView(tracker: tracker, status: .live, asOf: asOf)
                Spacer()
                Text("64%")
                    .font(.headline.monospacedDigit().weight(.bold))
            }
            .padding(12)
            .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 12))

            // 2. Loading placeholder (`ShimmerModifier`)
            VStack(alignment: .leading, spacing: 8) {
                SkeletonShape(width: 96, height: 10)
                SkeletonShape(width: 220, height: 14)
                SkeletonShape(height: 8, cornerRadius: 4)
            }
            .padding(12)
            .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 12))
            .shimmer()

            // 3. Probability bar + Daily Challenge progress
            VStack(alignment: .leading, spacing: 8) {
                ProbabilityBar(
                    awayProb: 0.62,
                    homeProb: 0.38,
                    awayColor: .blue,
                    homeColor: .red,
                    animated: true
                )
                NativeDailyChallengeCard(guessesToday: 3)
            }
        }
        .padding(16)
        .frame(width: 390)
        .fixedSize(horizontal: false, vertical: true)
        .background(Color(uiColor: .systemGroupedBackground))
        .environment(\.colorScheme, .light)
        .environmentObject(pinManager)

        let host = hostForMeasurement(content, at: .large)
        host.overrideUserInterfaceStyle = .light
        host.additionalSafeAreaInsets = .zero
        host.view.insetsLayoutMarginsFromSafeArea = false
        host.traitOverrides.preferredContentSizeCategory = .large
        host.view.traitOverrides.preferredContentSizeCategory = .large

        let initialSize = CGSize(width: 390, height: 10)
        host.view.frame = CGRect(origin: .zero, size: initialSize)
        let measured = host.sizeThatFits(in: CGSize(width: 390, height: 4000))
        let bounds = CGRect(origin: .zero, size: CGSize(width: 390, height: max(240, ceil(measured.height))))

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        for _ in 0..<4 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(bounds: bounds, format: fmt).image { _ in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }
    }

    func testReduceMotionSimulatorVisualComparison12527() throws {
        let offImage = renderPanel(reduceMotionOn: false)
        let onImage = renderPanel(reduceMotionOn: true)

        guard let offPng = offImage.pngData(), let onPng = onImage.pngData() else {
            XCTFail("Failed to encode simulator PNGs")
            return
        }

        XCTAssertGreaterThan(offPng.count, 4000, "Reduce Motion OFF image should be non-empty")
        XCTAssertGreaterThan(onPng.count, 4000, "Reduce Motion ON image should be non-empty")
        XCTAssertNotEqual(offPng, onPng, "Reduce Motion ON must visibly replace trace/shimmer motion with static presentation")

        if let dir = exportDir {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try offPng.write(to: dir.appendingPathComponent("rm-off.png"), options: .atomic)
            try onPng.write(to: dir.appendingPathComponent("rm-on.png"), options: .atomic)
        }
    }
}
#endif
