import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

#if os(iOS)
@MainActor
final class TasteArenaModeSwitchingTests: XCTestCase {
    private func makeCard(id: Int, title: String) -> TasteArenaDuelCard {
        TasteArenaDuelCard(
            id: id,
            title: title,
            category: "Economics",
            dateLine: "Resolves Jun 30",
            kind: "binary",
            options: [
                TasteArenaCardOption(index: 0, optionId: "yes", label: "Yes"),
                TasteArenaCardOption(index: 1, optionId: "no", label: "No"),
            ]
        )
    }

    private func makeWaveComplete(label: String = "Wave 9") -> TasteArenaNextDuelResponse {
        TasteArenaNextDuelResponse(
            duelId: "stop_wave_complete",
            cardA: makeCard(id: 0, title: ""),
            cardB: makeCard(id: 0, title: ""),
            deck: TasteArenaDeckProgress(
                mode: "wave_complete",
                waveLabel: label,
                batchId: nil,
                batchLabel: "\(label) Complete",
                completedCards: 100,
                answeredCards: 100,
                offeredUnansweredCards: 0,
                unpairedCards: 0,
                totalCards: 100,
                remainingCards: 0,
                allAnswered: true,
                noPairsAvailable: false,
                waveComplete: true
            )
        )
    }

    private func makeStagedDuel(_ id: String) -> TasteArenaNextDuelResponse {
        TasteArenaNextDuelResponse(
            duelId: id,
            cardA: makeCard(id: 201, title: "Next US Fed rate cut before July?"),
            cardB: makeCard(id: 202, title: "Will inflation drop below 2.5%?"),
            deck: TasteArenaDeckProgress(
                mode: "staged_wave",
                waveLabel: "Wave 10",
                batchId: "label-drafts-w10",
                batchLabel: "Wave 10 · Blind Cards",
                completedCards: 0,
                answeredCards: 0,
                offeredUnansweredCards: 0,
                unpairedCards: 0,
                totalCards: 100,
                remainingCards: 100,
                allAnswered: false,
                noPairsAvailable: false,
                waveComplete: false
            )
        )
    }

    private func makePracticeDuel(_ id: String) -> TasteArenaNextDuelResponse {
        TasteArenaNextDuelResponse(
            duelId: id,
            cardA: makeCard(id: 301, title: "Live market A"),
            cardB: makeCard(id: 302, title: "Live market B"),
            deck: TasteArenaDeckProgress(
                mode: "live_pool",
                waveLabel: nil,
                batchId: nil,
                batchLabel: "Open Practice · Live Markets",
                completedCards: nil,
                answeredCards: nil,
                offeredUnansweredCards: nil,
                unpairedCards: nil,
                totalCards: nil,
                remainingCards: nil,
                allAnswered: nil,
                noPairsAvailable: nil,
                waveComplete: false
            )
        )
    }

    func testCheckForNewWaveClearsStickyPracticeIntentAfterFailedPracticeAndEmptyCheck() async {
        var calls: [Bool] = []
        var step = 0
        let model = TasteArenaViewModel(fetchNextDuel: { freePlay, _ in
            calls.append(freePlay)
            step += 1
            if step == 1 {
                throw URLError(.badServerResponse)
            }
            if step == 2 {
                return self.makeWaveComplete()
            }
            return self.makeStagedDuel("duel_w10_\(step)")
        })

        // 1) Practice fails (503-equivalent) -> freePlayIntent becomes true
        await model.startFreePlay()
        XCTAssertNotNil(model.errorMessage)
        XCTAssertEqual(calls, [true])

        // 2) First Check for new wave returns wave_complete -> clears sticky intent
        await model.loadNextDuel(freePlay: false)
        XCTAssertEqual(model.freePlayMode, false)
        XCTAssertEqual(calls, [true, false])

        // 3) Second Check for new wave loads staged wave
        await model.loadNextDuel(freePlay: false)
        XCTAssertEqual(model.freePlayMode, false)
        XCTAssertEqual(model.currentDuel?.duelId, "duel_w10_3")
        XCTAssertEqual(calls, [true, false, false])

        // 4) Subsequent Next duel stays on staged wave (freePlay == false)
        await model.loadNextDuel()
        XCTAssertEqual(model.freePlayMode, false)
        XCTAssertEqual(model.currentDuel?.duelId, "duel_w10_4")
        XCTAssertEqual(calls, [true, false, false, false])
    }

    func testRetryAfterFailedPracticeAndIntentionalPracticeStayOnFreePlay() async {
        var calls: [Bool] = []
        var failFirst = true
        let model = TasteArenaViewModel(fetchNextDuel: { freePlay, _ in
            calls.append(freePlay)
            if failFirst {
                failFirst = false
                throw URLError(.badServerResponse)
            }
            return self.makePracticeDuel("duel_p_\(calls.count)")
        })

        // Practice fails -> Retry (nil) preserves freePlayIntent
        await model.startFreePlay()
        XCTAssertNotNil(model.errorMessage)
        await model.loadNextDuel()
        XCTAssertTrue(model.freePlayMode)
        await model.loadNextDuel()
        XCTAssertTrue(model.freePlayMode)
        XCTAssertEqual(calls, [true, true, true])
    }

    func testExportWaveCompleteAndHowItWorksSimulatorRender() throws {
        guard let dirRaw = ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_ARENA_EXPLAINER_DIR"]
            ?? ProcessInfo.processInfo.environment["EXPORT_ARENA_EXPLAINER_DIR"],
              !dirRaw.isEmpty else {
            return
        }
        let dir = URL(fileURLWithPath: dirRaw, isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)

        let clover = TasteArenaCloverState(
            xp: 1120,
            stage: 5,
            stageName: "Golden Oracle",
            minXp: 1100,
            nextStageXp: nil,
            streak: 49,
            duelsToday: 50,
            duelsTotal: 100,
            mood: "delighted",
            lastQuip: "Clean sweep on Wave 10. Streak at 49."
        )

        let content = ScrollView {
            VStack(spacing: 12) {
                CloverCompanionView(
                    clover: clover,
                    wallet: nil,
                    xpPulse: nil,
                    walletPulseCents: nil,
                    stageUp: false
                )
                HStack(alignment: .top, spacing: 8) {
                    Text("Play both cards, then pick which one belongs higher.")
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Text("Hide guide")
                        .font(.caption2.weight(.semibold))
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .background(DS.emerald.opacity(0.12), in: Capsule())
                        .overlay(Capsule().stroke(DS.emerald, lineWidth: 1))
                        .foregroundStyle(DS.emeraldDark)
                        .fixedSize()
                }
                VStack(alignment: .leading, spacing: 8) {
                    Text("How Taste Arena works")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(DS.textPrimary)
                    Text("1. Play both cards first: Lock in your real guess on Card A and Card B so you feel whether each card is fun, clear, or too obvious before judging.")
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                    Text("2. Pick which card belongs higher: Choose Card A, Card B, Both were great, or Skip both (plus optional quick flags).")
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                    Text("3. Waves, Live Practice & Rewards: Staged waves are finite blind 100-card sets. Once a wave finishes, Practice on live markets deals fresh live pairs while the next wave is prepared.")
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                }
                .padding(14)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 10))
                .overlay(RoundedRectangle(cornerRadius: 10).stroke(DS.border, lineWidth: 1))

                VStack(spacing: 12) {
                    Text("Wave 10 complete!")
                        .font(.headline)
                        .foregroundStyle(DS.textPrimary)
                    Text("You answered all 100 staged cards in this wave.")
                        .font(.subheadline)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .multilineTextAlignment(.center)
                    Text("Tap Check for new wave to look for the next staged wave — or practice on live markets in the meantime.")
                        .font(.caption)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .multilineTextAlignment(.center)
                    VStack(spacing: 8) {
                        Button("Check for new wave") {}
                            .buttonStyle(.borderedProminent)
                            .tint(DS.emerald)
                        HStack(spacing: 10) {
                            Button("Practice on live markets") {}
                                .buttonStyle(.bordered)
                            Button("Back") {}
                                .buttonStyle(.bordered)
                        }
                    }
                }
                .padding(20)
                .frame(maxWidth: .infinity)
                .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 10))
                .overlay(RoundedRectangle(cornerRadius: 10).stroke(DS.border, lineWidth: 1))
            }
            .padding(14)
        }
        .frame(width: 390, height: 844, alignment: .top)
        .background(DS.surface)
        .environment(\.colorScheme, .light)

        let host = hostForMeasurement(content, at: .large)
        host.overrideUserInterfaceStyle = .light
        host.view.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        let window = UIWindow(frame: host.view.frame)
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
        let image = UIGraphicsImageRenderer(bounds: host.view.frame, format: fmt).image { _ in
            host.view.drawHierarchy(in: host.view.frame, afterScreenUpdates: true)
        }
        let data = try XCTUnwrap(image.pngData())
        XCTAssertGreaterThan(data.count, 4000)
        try data.write(to: dir.appendingPathComponent("ios-arena-wave-complete-390.png"), options: .atomic)
    }
}
#endif
