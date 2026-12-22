import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

#if os(iOS)
@MainActor
final class TasteArenaReduceMotionTests: XCTestCase {

    override func tearDown() {
        ReduceMotionSupport.testingOverride = nil
        super.tearDown()
    }

    private var exportDir: URL? {
        let raw = ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_TASTE_ARENA_DIR"]
            ?? ProcessInfo.processInfo.environment["EXPORT_TASTE_ARENA_DIR"]
        guard let raw, !raw.isEmpty else { return nil }
        return URL(fileURLWithPath: raw, isDirectory: true)
    }

    private func iosSourceRoot() throws -> URL {
        var url = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        for _ in 0..<8 {
            let candidate = url.appendingPathComponent("ios/Bain Luck/Bain Luck/Views/TasteArenaView.swift")
            if FileManager.default.fileExists(atPath: candidate.path) {
                return url.appendingPathComponent("ios/Bain Luck/Bain Luck", isDirectory: true)
            }
            url.deleteLastPathComponent()
        }
        throw NSError(domain: "TasteArenaReduceMotionTests", code: 1, userInfo: [
            NSLocalizedDescriptionKey: "Could not locate ios/Bain Luck/Bain Luck from \(#filePath)",
        ])
    }

    func testTasteArenaFilesHaveZeroReduceMotionViolations() throws {
        let root = try iosSourceRoot()
        let targets = [
            "Components/CloverCompanionView.swift",
            "Views/TasteArenaView.swift",
            "ViewModels/TasteArenaViewModel.swift",
            "Models/TasteArenaModels.swift",
        ]
        var violations: [String] = []
        for rel in targets {
            let source = try String(contentsOf: root.appendingPathComponent(rel), encoding: .utf8)
            for hit in ReduceMotionGuard12527Tests.findViolations(in: source) {
                violations.append("\(rel):\(hit.line) raw \(hit.pattern)")
            }
        }
        XCTAssertTrue(
            violations.isEmpty,
            "Found raw animation API calls in Taste Arena files:\n" + violations.joined(separator: "\n")
        )
    }

    private func cloverState(xp: Int) -> TasteArenaCloverState {
        TasteArenaCloverState(
            xp: xp,
            stage: 1,
            stageName: "Sprout Scout",
            minXp: 0,
            nextStageXp: 100,
            streak: 2,
            duelsToday: 1,
            duelsTotal: 1,
            mood: "delighted",
            lastQuip: "Clean read. Clover approves."
        )
    }

    private func renderAtPhoneWidth<Content: View>(
        _ content: Content,
        reduceMotionOn: Bool
    ) -> UIImage {
        ReduceMotionSupport.testingOverride = reduceMotionOn
        let wrapped = content
            .frame(width: 390, height: 844, alignment: .top)
            .background(DS.surface)
            .environment(\.colorScheme, .light)

        let host = hostForMeasurement(wrapped, at: .large)
        host.overrideUserInterfaceStyle = .light
        host.additionalSafeAreaInsets = .zero
        host.view.insetsLayoutMarginsFromSafeArea = false
        host.traitOverrides.preferredContentSizeCategory = .large
        host.view.traitOverrides.preferredContentSizeCategory = .large
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        host.view.frame = bounds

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

    private func retainedCloverAndRevealPanel(xp: Int, reduceMotionOn: Bool) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text(reduceMotionOn ? "REDUCE MOTION: ON" : "REDUCE MOTION: OFF")
                    .font(.caption.weight(.heavy))
                    .foregroundStyle(reduceMotionOn ? DS.emerald : DS.amber)
                Spacer()
                Text("Clover XP \(xp)/100")
                    .font(.caption2.weight(.semibold))
                    .monospacedDigit()
                    .foregroundStyle(DS.textSecondaryReadable)
            }

            CloverCompanionView(
                clover: cloverState(xp: xp),
                wallet: nil,
                xpPulse: xp == 30 ? 10 : nil,
                walletPulseCents: nil,
                stageUp: false
            )

            // Binary reveal bar (0.4s -> gated via motionAnimation)
            VStack(alignment: .leading, spacing: 8) {
                Text("Will OpenAI run a Super Bowl ad?")
                    .font(.headline)
                    .foregroundStyle(DS.textPrimary)
                HStack {
                    Text("Yes 62%")
                        .foregroundStyle(DS.emeraldDark)
                    Spacer()
                    Text("No 38%")
                        .foregroundStyle(DS.textSecondaryReadable)
                }
                .font(.caption2.weight(.semibold))
                .monospacedDigit()
                GeometryReader { geo in
                    HStack(spacing: 2) {
                        Capsule()
                            .fill(DS.emerald)
                            .frame(width: geo.size.width * 0.62)
                        Capsule()
                            .fill(DS.trackBg)
                    }
                    .motionAnimation(.easeOut(duration: 0.4), value: 62, reduceMotion: reduceMotionOn)
                }
                .frame(height: 10)
            }
            .padding(14)
            .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(DS.border, lineWidth: 1))

            // Multi-option reveal bars (0.4s -> gated via motionAnimation)
            VStack(alignment: .leading, spacing: 8) {
                Text("Which outcome is more likely?")
                    .font(.headline)
                    .foregroundStyle(DS.textPrimary)
                ForEach([("Option A", 68, true), ("Option B", 32, false)], id: \.0) { label, pct, isLeader in
                    ZStack(alignment: .leading) {
                        GeometryReader { geo in
                            RoundedRectangle(cornerRadius: 14)
                                .fill(isLeader ? DS.emerald.opacity(0.18) : DS.trackBg)
                                .frame(width: geo.size.width * (Double(pct) / 100.0))
                                .motionAnimation(.easeOut(duration: 0.4), value: pct, reduceMotion: reduceMotionOn)
                        }
                        HStack {
                            Text(label)
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(DS.textPrimary)
                            Spacer()
                            Text("\(pct)%")
                                .font(.subheadline.weight(.bold))
                                .monospacedDigit()
                                .foregroundStyle(DS.textPrimary)
                        }
                        .padding(.horizontal, 12)
                        .padding(.vertical, 10)
                    }
                    .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 14))
                    .overlay(RoundedRectangle(cornerRadius: 14).stroke(isLeader ? DS.emerald.opacity(0.45) : DS.border, lineWidth: 1))
                }
            }
            .padding(14)
            .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(DS.border, lineWidth: 1))
        }
        .padding(16)
    }

    func testRetainedCloverAndRevealViewsUnderReduceMotionOnAndOff() throws {
        // Verify helper policy directly for both 0.3s Clover bar and 0.4s reveal bars.
        ReduceMotionSupport.testingOverride = true
        XCTAssertNil(ReduceMotionSupport.animation(.easeOut(duration: 0.3), reduceMotion: false))
        XCTAssertNil(ReduceMotionSupport.animation(.easeOut(duration: 0.4), reduceMotion: false))
        ReduceMotionSupport.testingOverride = false
        XCTAssertNotNil(ReduceMotionSupport.animation(.easeOut(duration: 0.3), reduceMotion: true))
        XCTAssertNotNil(ReduceMotionSupport.animation(.easeOut(duration: 0.4), reduceMotion: true))

        // Retained Clover XP progression 20 -> 30 (minXp: 0, nextStageXp: 100) + reveal bars at 390x844
        let off20 = renderAtPhoneWidth(retainedCloverAndRevealPanel(xp: 20, reduceMotionOn: false), reduceMotionOn: false)
        let off30 = renderAtPhoneWidth(retainedCloverAndRevealPanel(xp: 30, reduceMotionOn: false), reduceMotionOn: false)
        let on20 = renderAtPhoneWidth(retainedCloverAndRevealPanel(xp: 20, reduceMotionOn: true), reduceMotionOn: true)
        let on30 = renderAtPhoneWidth(retainedCloverAndRevealPanel(xp: 30, reduceMotionOn: true), reduceMotionOn: true)

        guard let off20Png = off20.pngData(),
              let off30Png = off30.pngData(),
              let on20Png = on20.pngData(),
              let on30Png = on30.pngData() else {
            XCTFail("Failed to encode Taste Arena Reduce Motion PNGs")
            return
        }

        XCTAssertGreaterThan(off20Png.count, 4000)
        XCTAssertGreaterThan(off30Png.count, 4000)
        XCTAssertGreaterThan(on20Png.count, 4000)
        XCTAssertGreaterThan(on30Png.count, 4000)
        XCTAssertNotEqual(off20Png, off30Png, "Clover fill must advance from 20% to 30% with Reduce Motion OFF")
        XCTAssertNotEqual(on20Png, on30Png, "Clover fill must jump immediately from 20% to 30% with Reduce Motion ON")

        if let dir = exportDir {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try off30Png.write(to: dir.appendingPathComponent("taste-arena-rm-off-xp30.png"), options: .atomic)
            try on30Png.write(to: dir.appendingPathComponent("taste-arena-rm-on-xp30.png"), options: .atomic)
            try on20Png.write(to: dir.appendingPathComponent("taste-arena-rm-on-xp20.png"), options: .atomic)
        }
    }
}
#endif
