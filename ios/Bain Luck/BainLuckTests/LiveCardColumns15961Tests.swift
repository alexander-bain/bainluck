import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class LiveCardColumns15961Tests: XCTestCase {

    private func decodeFeedEvent(_ json: String) throws -> FeedEventData {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(FeedEventData.self, from: Data(json.utf8))
    }

    private func captureCards<V: View>(_ view: V, width: CGFloat = 390, size: DynamicTypeSize = .large) -> UIImage {
        let wrapped = view
            .padding(16)
            .frame(width: width, alignment: .topLeading)
            .background(Color(UIColor.systemGroupedBackground))
            .environment(\.colorScheme, .light)
        let measureHost = hostForMeasurement(wrapped, at: size)
        measureHost.overrideUserInterfaceStyle = .light
        let h = min(max(measureHost.sizeThatFits(in: CGSize(width: width, height: 2400)).height + 16, 200), 2400)
        let host = hostForMeasurement(wrapped.frame(width: width, height: h, alignment: .topLeading), at: size)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: CGRect(x: 0, y: 0, width: width, height: h))
        window.frame = CGRect(x: 0, y: 0, width: width, height: h)
        host.view.frame = window.bounds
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
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        }
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        fmt.opaque = true
        fmt.preferredRange = .standard
        return UIGraphicsImageRenderer(size: CGSize(width: width, height: h), format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
    }

    func testInspectSportsLiveCardColumnsAt390() throws {
        let nbaLiveWhole = try decodeFeedEvent("""
        {
          "id": 996101,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "away_team": "Harbor Owls",
          "home_team": "Northside Falcons",
          "commence_time": "2026-12-15T23:00:00Z",
          "status": "live",
          "away_score": 104,
          "home_score": 112,
          "away_team_data": {"abbreviation": "HAR", "primary_color": "#0055AA", "record": "12-8"},
          "home_team_data": {"abbreviation": "NSF", "primary_color": "#B02A30", "record": "15-5"},
          "current_odds": {
            "away_probability": 0.36,
            "home_probability": 0.64,
            "away_rendered_percent": 36,
            "home_rendered_percent": 64,
            "live_projection": {
              "projected_away_score": 109.2,
              "projected_home_score": 118.4,
              "kind": "in_play",
              "boundary": "commence_time",
              "boundary_at": "2026-12-15T23:00:00Z",
              "earliest_confirmed_at": "2026-12-15T23:45:00Z",
              "latest_captured_at": "2026-12-15T23:46:00Z",
              "source": "sportsbooks",
              "basis": "consensus_spread_total",
              "bookmaker_count": 6,
              "unit": "points",
              "period": "full_game"
            }
          },
          "prematch_odds": {"away_probability": 0.42, "home_probability": 0.58},
          "espn": {"period": "Q4", "game_clock": "4:12", "broadcast": "ESPN"}
        }
        """)
        let nflLive = try decodeFeedEvent("""
        {
          "id": 996102,
          "sport": "americanfootball_nfl",
          "sport_name": "NFL",
          "away_team": "River Bears",
          "home_team": "Summit Foxes",
          "commence_time": "2026-12-15T23:00:00Z",
          "status": "live",
          "away_score": 17,
          "home_score": 21,
          "away_team_data": {"abbreviation": "RVB", "primary_color": "#1E3A8A"},
          "home_team_data": {"abbreviation": "SMF", "primary_color": "#15803D"},
          "current_odds": {
            "away_probability": 0.338,
            "home_probability": 0.662,
            "away_rendered_percent": 34,
            "home_rendered_percent": 66,
            "live_projection": {
              "projected_away_score": 24.0,
              "projected_home_score": 28.0,
              "kind": "in_play",
              "boundary": "commence_time",
              "boundary_at": "2026-12-15T23:00:00Z",
              "earliest_confirmed_at": "2026-12-15T23:45:00Z",
              "latest_captured_at": "2026-12-15T23:46:00Z",
              "source": "sportsbooks",
              "basis": "consensus_spread_total",
              "bookmaker_count": 5,
              "unit": "points",
              "period": "full_game"
            }
          },
          "prematch_odds": {"away_probability": 0.44, "home_probability": 0.56},
          "espn": {"period": "Q3", "game_clock": "7:05"}
        }
        """)
        let nflTwoCol = try decodeFeedEvent("""
        {
          "id": 996103,
          "sport": "americanfootball_nfl",
          "sport_name": "NFL",
          "away_team": "Valley Wolves",
          "home_team": "Canyon Hawks",
          "commence_time": "2026-12-15T23:00:00Z",
          "status": "live",
          "away_score": 14,
          "home_score": 20,
          "current_odds": {"away_probability": 0.28, "home_probability": 0.72, "away_rendered_percent": 28, "home_rendered_percent": 72},
          "espn": {"period": "Q2", "game_clock": "1:55"}
        }
        """)

        let stack = VStack(spacing: 12) {
            EventCardView(event: nbaLiveWhole, reason: nil, showsTeamFollowBar: false)
                .padding(.horizontal, 14).padding(.vertical, 10)
                .background(Color.white).clipShape(RoundedRectangle(cornerRadius: 16))
            EventCardView(event: nbaLiveWhole, reason: nil, showsTeamFollowBar: false)
                .environment(\.liveOddsRefreshActive, true)
                .padding(.horizontal, 14).padding(.vertical, 10)
                .background(Color.white).clipShape(RoundedRectangle(cornerRadius: 16))
            EventCardView(event: nflLive, reason: nil, showsTeamFollowBar: false)
                .padding(.horizontal, 14).padding(.vertical, 10)
                .background(Color.white).clipShape(RoundedRectangle(cornerRadius: 16))
            EventCardView(event: nflLive, reason: nil, showsTeamFollowBar: false)
                .environment(\.liveOddsRefreshActive, true)
                .padding(.horizontal, 14).padding(.vertical, 10)
                .background(Color.white).clipShape(RoundedRectangle(cornerRadius: 16))
            EventCardView(event: nflTwoCol, reason: nil, showsTeamFollowBar: false)
                .padding(.horizontal, 14).padding(.vertical, 10)
                .background(Color.white).clipShape(RoundedRectangle(cornerRadius: 16))
        }
        .environmentObject(PinManager(defaults: .standard, allowLegacyGuestPins: false))
        .environmentObject(NavigationCoordinator())

        let outDir = URL(fileURLWithPath: "/tmp/renders-15961", isDirectory: true)
        if ProcessInfo.processInfo.environment["CAPTURE_15961_RENDERS"] == "1" {
            let imgLarge = captureCards(stack, size: .large)
            let imgXXLarge = captureCards(stack, size: .xxLarge)
            let imgAX2 = captureCards(stack, size: .accessibility2)
            let imgAX5 = captureCards(stack, size: .accessibility5)
            try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
            let prefix = ProcessInfo.processInfo.environment["CAPTURE_15961_PREFIX"] ?? "after"
            try XCTUnwrap(imgLarge.pngData()).write(to: outDir.appendingPathComponent("15961-\(prefix)-large-390.png"))
            try XCTUnwrap(imgXXLarge.pngData()).write(to: outDir.appendingPathComponent("15961-\(prefix)-xxl-390.png"))
            try XCTUnwrap(imgAX2.pngData()).write(to: outDir.appendingPathComponent("15961-\(prefix)-ax2-390.png"))
            try XCTUnwrap(imgAX5.pngData()).write(to: outDir.appendingPathComponent("15961-\(prefix)-ax5-390.png"))
        }

        // Measure exact rendered ink-span column gaps on single live 3-column card
        func measureSingleCard(_ event: FeedEventData, tenths: Bool, size: DynamicTypeSize) throws -> (headerGapRatio: CGFloat, valueGapRatio: CGFloat, headerGaps: (CGFloat, CGFloat), valueGaps: (CGFloat, CGFloat), valRightEdges: [CGFloat], texts: [String]) {
            let single = EventCardView(event: event, reason: nil, showsTeamFollowBar: false)
                .environment(\.liveOddsRefreshActive, tenths)
                .padding(.horizontal, 14).padding(.vertical, 10)
                .background(Color.white)
                .environmentObject(PinManager(defaults: .standard, allowLegacyGuestPins: false))
                .environmentObject(NavigationCoordinator())
            let img = captureCards(single, size: size)
            let cg = try XCTUnwrap(img.cgImage)
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate
            req.usesLanguageCorrection = false
            try VNImageRequestHandler(cgImage: cg).perform([req])
            let obs: [(text: String, candidate: VNRecognizedText)] = (req.results ?? []).compactMap { o in
                guard let top = o.topCandidates(1).first else { return nil }
                return (top.string, top)
            }
            func boxFor(_ target: String) throws -> CGRect {
                for item in obs {
                    if let range = item.text.range(of: target, options: .caseInsensitive),
                       let box = try? item.candidate.boundingBox(for: range)?.boundingBox {
                        return box
                    }
                }
                throw NSError(domain: "LiveCardColumns15961", code: 1, userInfo: [NSLocalizedDescriptionKey: "Missing '\(target)' in \(obs.map(\.text))"])
            }
            let scoreHdr = try boxFor("Score")
            _ = try boxFor("Proj.")
            _ = try boxFor("Now")
            let v1Box = try boxFor("\(event.awayScore!)")
            let projAway = event.currentOdds?.liveProjection?.projectedAwayScore.map { "\(Int($0.rounded()))" } ?? ""
            _ = try boxFor(projAway)
            let pAwayInt = Int(((event.currentOdds?.awayProbability ?? 0) * 100).rounded())
            let nowStr = tenths ? String(format: "%.1f%%", (event.currentOdds?.awayProbability ?? 0) * 100) : "\(pAwayInt)%"
            _ = try boxFor(nowStr)

            let scale = img.scale
            let imgW = cg.width
            let imgH = cg.height
            let data = try XCTUnwrap(cg.dataProvider?.data)
            let ptr = try XCTUnwrap(CFDataGetBytePtr(data))
            let bpp = cg.bitsPerPixel / 8
            let bpr = cg.bytesPerRow

            func pixelRuns(inNormalizedYRect box: CGRect, minXNorm: CGFloat, mergeGapPt: CGFloat) -> [(CGFloat, CGFloat)] {
                let yTop = max(0, Int(floor((1.0 - box.maxY) * CGFloat(imgH))) - 2)
                let yBot = min(imgH - 1, Int(ceil((1.0 - box.minY) * CGFloat(imgH))) + 2)
                let xMin = max(0, Int(floor(minXNorm * CGFloat(imgW))))
                var active = [Bool](repeating: false, count: imgW)
                for y in yTop...yBot {
                    for x in xMin..<imgW {
                        let off = y * bpr + x * bpp
                        let lum = min(Int(ptr[off]), min(Int(ptr[off + 1]), Int(ptr[off + 2])))
                        if lum < 175 { active[x] = true }
                    }
                }
                let mergePx = Int(ceil(mergeGapPt * scale))
                var runs: [(CGFloat, CGFloat)] = []
                var startPx: Int? = nil
                var x = xMin
                while x < imgW {
                    if active[x] {
                        if startPx == nil { startPx = x }
                        x += 1
                    } else if let s = startPx {
                        let lookaheadEnd = min(imgW, x + mergePx)
                        if let nextOn = (x..<lookaheadEnd).first(where: { active[$0] }) {
                            x = nextOn
                        } else {
                            runs.append((CGFloat(s) / scale, CGFloat(x - 1) / scale))
                            startPx = nil
                            x += 1
                        }
                    } else {
                        x += 1
                    }
                }
                if let s = startPx {
                    runs.append((CGFloat(s) / scale, CGFloat(imgW - 1) / scale))
                }
                return runs
            }

            let headerMergePt: CGFloat = size.isAccessibilitySize ? 10.0 : 5.0
            let valueMergePt: CGFloat = size.isAccessibilitySize ? 13.0 : 8.0
            let hdrMinXNorm = max(0, scoreHdr.minX - 0.03)
            let valMinXNorm = max(0.08, v1Box.minX - 0.03)

            let hdrRuns = pixelRuns(inNormalizedYRect: scoreHdr, minXNorm: hdrMinXNorm, mergeGapPt: headerMergePt)
            let valRuns = pixelRuns(inNormalizedYRect: v1Box, minXNorm: valMinXNorm, mergeGapPt: valueMergePt)
            XCTAssertEqual(hdrRuns.count, 3, "Expected 3 separated header columns at \(size), got \(hdrRuns)")
            XCTAssertEqual(valRuns.count, 3, "Expected 3 separated value columns at \(size), got \(valRuns)")
            guard hdrRuns.count == 3, valRuns.count == 3 else {
                return (99, 99, (0, 0), (0, 0), [], obs.map(\.text))
            }
            let hg1 = hdrRuns[1].0 - hdrRuns[0].1
            let hg2 = hdrRuns[2].0 - hdrRuns[1].1
            let vg1 = valRuns[1].0 - valRuns[0].1
            let vg2 = valRuns[2].0 - valRuns[1].1
            return (max(hg1, hg2) / max(min(hg1, hg2), 1), max(vg1, vg2) / max(min(vg1, vg2), 1), (hg1, hg2), (vg1, vg2), valRuns.map(\.1), obs.map(\.text))
        }

        let mWholeLarge = try measureSingleCard(nbaLiveWhole, tenths: false, size: .large)
        let mTenthsLarge = try measureSingleCard(nbaLiveWhole, tenths: true, size: .large)
        let mTwoDigitWhole = try measureSingleCard(nflLive, tenths: false, size: .large)
        let mTwoDigitTenths = try measureSingleCard(nflLive, tenths: true, size: .large)
        let mXXLarge = try measureSingleCard(nbaLiveWhole, tenths: false, size: .xxLarge)
        let mAX2 = try measureSingleCard(nbaLiveWhole, tenths: false, size: .accessibility2)

        let mAX5 = try measureSingleCard(nbaLiveWhole, tenths: false, size: .accessibility5)

        let cases: [(String, (headerGapRatio: CGFloat, valueGapRatio: CGFloat, headerGaps: (CGFloat, CGFloat), valueGaps: (CGFloat, CGFloat), valRightEdges: [CGFloat], texts: [String]), CGFloat)] = [
            ("wholeLarge", mWholeLarge, 1.30),
            ("tenthsLarge", mTenthsLarge, 1.30),
            ("twoDigitWholeLarge", mTwoDigitWhole, 1.30),
            ("twoDigitTenthsLarge", mTwoDigitTenths, 1.30),
            ("xxLarge", mXXLarge, 1.55),
            ("ax2", mAX2, 1.55),
            ("ax5", mAX5, 1.55)
        ]

        for (label, m, maxHeaderRatio) in cases {
            print(String(format: "15961[%@]: hdr=(%.1f, %.1f) ratio=%.2f val=(%.1f, %.1f) ratio=%.2f", label, m.headerGaps.0, m.headerGaps.1, m.headerGapRatio, m.valueGaps.0, m.valueGaps.1, m.valueGapRatio))
            XCTAssertFalse(m.texts.contains { $0.contains("…") || $0.contains("...") }, "\(label) truncated: \(m.texts)")
            XCTAssertGreaterThanOrEqual(m.headerGaps.0, 10.0, "\(label) Score->Proj. header gap collapsed: \(m.headerGaps)")
            XCTAssertGreaterThanOrEqual(m.headerGaps.1, 10.0, "\(label) Proj.->Now header gap collapsed: \(m.headerGaps)")
            XCTAssertGreaterThanOrEqual(m.valueGaps.0, 12.0, "\(label) Score->Proj. value gap collapsed: \(m.valueGaps)")
            XCTAssertGreaterThanOrEqual(m.valueGaps.1, 12.0, "\(label) Proj.->Now value gap collapsed: \(m.valueGaps)")
            XCTAssertLessThanOrEqual(m.headerGapRatio, maxHeaderRatio, "\(label) header gaps uneven (Score->Proj=\(m.headerGaps.0) vs Proj->Now=\(m.headerGaps.1))")
            XCTAssertLessThanOrEqual(m.valueGapRatio, 1.40, "\(label) value gaps uneven (Score->Proj=\(m.valueGaps.0) vs Proj->Now=\(m.valueGaps.1))")
        }

        func makeTransitionCard(scoreAway: Int, scoreHome: Int, projAway: Double, projHome: Double, awayProb: Double, homeProb: Double) throws -> FeedEventData {
            try decodeFeedEvent("""
            {
              "id": 996109,
              "sport": "basketball_nba",
              "sport_name": "NBA",
              "away_team": "River Bears",
              "home_team": "Summit Foxes",
              "commence_time": "2026-12-15T23:00:00Z",
              "status": "live",
              "away_score": \(scoreAway),
              "home_score": \(scoreHome),
              "current_odds": {
                "away_probability": \(awayProb),
                "home_probability": \(homeProb),
                "away_rendered_percent": \(Int((awayProb * 100).rounded())),
                "home_rendered_percent": \(Int((homeProb * 100).rounded())),
                "live_projection": {
                  "projected_away_score": \(projAway),
                  "projected_home_score": \(projHome),
                  "kind": "in_play",
                  "boundary": "commence_time",
                  "boundary_at": "2026-12-15T23:00:00Z",
                  "earliest_confirmed_at": "2026-12-15T23:45:00Z",
                  "latest_captured_at": "2026-12-15T23:46:00Z",
                  "source": "sportsbooks",
                  "basis": "consensus_spread_total",
                  "bookmaker_count": 5,
                  "unit": "points",
                  "period": "full_game"
                }
              },
              "espn": {"period": "Q3", "game_clock": "7:05"}
            }
            """)
        }
        let wholeBefore = try measureSingleCard(try makeTransitionCard(scoreAway: 99, scoreHome: 99, projAway: 109.0, projHome: 118.0, awayProb: 0.09, homeProb: 0.91), tenths: false, size: .large)
        let wholeAfter = try measureSingleCard(try makeTransitionCard(scoreAway: 100, scoreHome: 99, projAway: 109.0, projHome: 118.0, awayProb: 0.10, homeProb: 0.90), tenths: false, size: .large)
        for i in 0..<3 {
            XCTAssertLessThanOrEqual(abs(wholeBefore.valRightEdges[i] - wholeAfter.valRightEdges[i]), 1.0, "Whole column \(i) right edge shifted on 99->100 / 9%->10%")
        }
        let tenthsBefore = try measureSingleCard(try makeTransitionCard(scoreAway: 99, scoreHome: 99, projAway: 109.0, projHome: 118.0, awayProb: 0.094, homeProb: 0.906), tenths: true, size: .large)
        let tenthsAfter = try measureSingleCard(try makeTransitionCard(scoreAway: 100, scoreHome: 99, projAway: 109.0, projHome: 118.0, awayProb: 0.102, homeProb: 0.898), tenths: true, size: .large)
        for i in 0..<3 {
            XCTAssertLessThanOrEqual(abs(tenthsBefore.valRightEdges[i] - tenthsAfter.valRightEdges[i]), 1.0, "Tenths column \(i) right edge shifted on 99->100 / 9.4%->10.2%")
        }
        let twoDigitWholeBefore = try measureSingleCard(try makeTransitionCard(scoreAway: 17, scoreHome: 21, projAway: 24.0, projHome: 28.0, awayProb: 0.09, homeProb: 0.91), tenths: false, size: .large)
        let twoDigitWholeAfter = try measureSingleCard(try makeTransitionCard(scoreAway: 17, scoreHome: 21, projAway: 24.0, projHome: 28.0, awayProb: 0.10, homeProb: 0.90), tenths: false, size: .large)
        for i in 0..<3 {
            XCTAssertLessThanOrEqual(abs(twoDigitWholeBefore.valRightEdges[i] - twoDigitWholeAfter.valRightEdges[i]), 1.0, "Two-digit whole column \(i) right edge shifted on 9%->10%")
        }
    }
}
