import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
import Vision
#endif
import XCTest
@testable import Bain_Luck

#if os(iOS)
private nonisolated struct MockEventDetailClient492: EventDetailProviding {
    let event: EventDetail
    let historyJSON: String

    func fetchEvent(id: Int) async throws -> EventDetail { event }

    func fetchEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(EventHistoryResponse.self, from: Data(historyJSON.utf8))
    }

    func fetchRelatedFutures(eventId: Int) async throws -> RelatedFuturesResponse {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        let json = """
        { "event_id": \(event.id), "home_team": "\(event.homeTeam)", "away_team": "\(event.awayTeam)" }
        """
        return try dec.decode(RelatedFuturesResponse.self, from: Data(json.utf8))
    }

    func fetchTeamProgression(eventId: Int) async throws -> TeamProgressionResponse {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(TeamProgressionResponse.self, from: Data(#"{"event_id":\#(event.id)}"#.utf8))
    }

    func fetchGameMarkets(eventId: Int) async throws -> GameMarketsResponse {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        let json = """
        { "event_id": \(event.id), "home_team": "\(event.homeTeam)", "away_team": "\(event.awayTeam)", "status": "\(event.status ?? "live")" }
        """
        return try dec.decode(GameMarketsResponse.self, from: Data(json.utf8))
    }

    func fetchLineMovement(eventId: Int) async throws -> LineMovementResponse {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(LineMovementResponse.self, from: Data(#"{"event_id":\#(event.id),"movements":[]}"#.utf8))
    }
}

/// #12312 Rulings 492: A, 493: A, 494: B — captures BEFORE/AFTER Light & Dark renders
/// across default `.large`, `.xxxLarge`, and `.accessibility5` on 390pt iPhone, enforces
/// first-screen chart start + zero cutoff on sticky title/chart buttons + `.large` pixel parity.
@MainActor
final class GamePageRulings492to494Tests: XCTestCase {

    private var exportDir: URL? {
        let raw = ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_492_DIR"]
            ?? ProcessInfo.processInfo.environment["EXPORT_492_DIR"]
        guard let raw, !raw.isEmpty else { return nil }
        return URL(fileURLWithPath: raw, isDirectory: true)
    }

    private var captureOnly: Bool {
        (ProcessInfo.processInfo.environment["TEST_RUNNER_CAPTURE_492_ONLY"]
            ?? ProcessInfo.processInfo.environment["CAPTURE_492_ONLY"]) == "1"
    }

    private func decoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    private func uiCategory(for size: DynamicTypeSize) -> UIContentSizeCategory {
        switch size {
        case .accessibility5: return .accessibilityExtraExtraExtraLarge
        case .accessibility4: return .accessibilityExtraExtraLarge
        case .accessibility3: return .accessibilityExtraLarge
        case .accessibility2: return .accessibilityLarge
        case .accessibility1: return .accessibilityMedium
        case .xxxLarge: return .extraExtraExtraLarge
        case .xxLarge: return .extraExtraLarge
        case .xLarge: return .extraLarge
        default: return .large
        }
    }

    private func nflFixture() throws -> (detail: EventDetail, historyJSON: String) {
        let eventJSON = #"""
        {
          "id": 492001,
          "sport": "americanfootball_nfl",
          "sport_name": "NFL",
          "home_team": "Washington Commanders",
          "away_team": "San Francisco 49ers",
          "commence_time": "2026-11-29T18:00:00Z",
          "status": "live",
          "home_score": 21,
          "away_score": 24,
          "home_team_data": { "abbreviation": "WAS", "record": "8-4", "primary_color": "#5A1414" },
          "away_team_data": { "abbreviation": "SF", "record": "9-3", "primary_color": "#AA0000" },
          "current_odds": {
            "home_probability": 0.37,
            "away_probability": 0.63,
            "home_rendered_percent": 37,
            "away_rendered_percent": 63,
            "updated_at": "2026-11-29T20:00:00Z"
          },
          "espn": { "period": "3", "game_clock": "6:12" },
          "win_probability_sources": {
            "betting": { "value": 0.37, "display_name": "Sportsbooks" },
            "kalshi": { "value": 0.38, "display_name": "Kalshi" }
          }
        }
        """#
        let histJSON = historyPayload(
            eventId: 492001,
            home: "Washington Commanders",
            away: "San Francisco 49ers",
            startISO: "2026-11-29T13:00:00Z",
            commenceISO: "2026-11-29T18:00:00Z"
        )
        return (try decoder().decode(EventDetail.self, from: Data(eventJSON.utf8)), histJSON)
    }

    private func nbaFixture() throws -> (detail: EventDetail, historyJSON: String) {
        let eventJSON = #"""
        {
          "id": 492002,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "home_team": "Minnesota Timberwolves",
          "away_team": "Oklahoma City Thunder",
          "commence_time": "2026-11-29T18:00:00Z",
          "status": "live",
          "home_score": 104,
          "away_score": 108,
          "home_team_data": { "abbreviation": "MIN", "record": "12-6", "primary_color": "#0C2340" },
          "away_team_data": { "abbreviation": "OKC", "record": "15-3", "primary_color": "#007AC1" },
          "current_odds": {
            "home_probability": 0.386,
            "away_probability": 0.614,
            "home_rendered_percent": 39,
            "away_rendered_percent": 61,
            "updated_at": "2026-11-29T20:00:00Z"
          },
          "espn": { "period": "4", "game_clock": "2:18" },
          "win_probability_sources": {
            "betting": { "value": 0.386, "display_name": "Sportsbooks" },
            "kalshi": { "value": 0.39, "display_name": "Kalshi" }
          }
        }
        """#
        let histJSON = historyPayload(
            eventId: 492002,
            home: "Minnesota Timberwolves",
            away: "Oklahoma City Thunder",
            startISO: "2026-11-29T13:00:00Z",
            commenceISO: "2026-11-29T18:00:00Z"
        )
        return (try decoder().decode(EventDetail.self, from: Data(eventJSON.utf8)), histJSON)
    }

    private func historyPayload(eventId: Int, home: String, away: String, startISO: String, commenceISO: String) -> String {
        let f = ISO8601DateFormatter()
        let start = f.date(from: startISO)!
        let probs = [0.50, 0.46, 0.41, 0.44, 0.37, 0.42, 0.48, 0.52, 0.44, 0.39, 0.37, 0.38, 0.37]
        let points = probs.enumerated().map { idx, p in
            let t = f.string(from: start.addingTimeInterval(TimeInterval(idx * 1800)))
            return """
            {"timestamp":"\(t)","home_probability":\(p),"away_probability":\(1 - p),"source":"betting"}
            """
        }.joined(separator: ",")
        return """
        {
          "event_id": \(eventId),
          "home_team": "\(home)",
          "away_team": "\(away)",
          "status": "live",
          "commence_time": "\(commenceISO)",
          "commence_time_is_kickoff": true,
          "history": [\(points)]
        }
        """
    }

    private func loadedVM(detail: EventDetail, historyJSON: String) async -> EventDetailViewModel {
        let client = MockEventDetailClient492(event: detail, historyJSON: historyJSON)
        let vm = EventDetailViewModel(eventId: detail.id, client: client)
        await vm.load(fresh: false, awaitingOptionalSections: true)
        return vm
    }

    private func renderPage(
        detail: EventDetail,
        vm: EventDetailViewModel,
        size: DynamicTypeSize,
        colorScheme: ColorScheme,
        scrollToOffset: CGFloat? = nil
    ) -> (image: UIImage, winProbY: CGFloat?, navBarTextFrames: [(text: String, frame: CGRect)], buttonFrames: [(text: String, frame: CGRect)]) {
        let auth = AuthManager()
        auth.user = nil
        auth.isLoading = false
        let view = NavigationStack {
            EventDetailView(
                eventId: detail.id,
                viewModel: vm,
                displayAsOf: ISO8601DateFormatter().date(from: "2026-11-29T19:00:00Z")
            )
            .withLoadedEventForTest12278(detail, viewModel: vm)
        }
        .frame(width: 390, height: 844, alignment: .topLeading)
        .environment(\.colorScheme, colorScheme)
        .environment(\.dynamicTypeSize, size)
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.timeZone, TimeZone(identifier: "America/Los_Angeles")!)
        .environmentObject(NavigationCoordinator())
        .environmentObject(PinManager())
        .environmentObject(auth)

        let host = hostForMeasurement(view, at: size)
        host.overrideUserInterfaceStyle = colorScheme == .dark ? .dark : .light
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = uiCategory(for: size)
        host.view.traitOverrides.preferredContentSizeCategory = uiCategory(for: size)

        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = colorScheme == .dark ? .dark : .light
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        host.view.frame = bounds
        for _ in 0..<6 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        if let scrollToOffset {
            func findScrollView(in root: UIView) -> UIScrollView? {
                if let sv = root as? UIScrollView, sv.contentSize.height > sv.bounds.height {
                    return sv
                }
                for sub in root.subviews {
                    if let found = findScrollView(in: sub) { return found }
                }
                return nil
            }
            if let sv = findScrollView(in: window) {
                sv.setContentOffset(CGPoint(x: 0, y: min(scrollToOffset, max(0, sv.contentSize.height - sv.bounds.height))), animated: false)
                for _ in 0..<5 {
                    host.view.setNeedsLayout()
                    host.view.layoutIfNeeded()
                    RunLoop.current.run(until: Date().addingTimeInterval(0.03))
                }
            }
        }

        var winProbY: CGFloat?
        var navLabels: [(String, CGRect)] = []
        var buttonFrames: [(String, CGRect)] = []
        func walk(_ v: UIView) {
            let f = v.convert(v.bounds, to: window)
            if let lbl = v as? UILabel, let text = lbl.text, !text.isEmpty {
                if text.contains("Win Probability") {
                    winProbY = winProbY.map { min($0, f.minY) } ?? f.minY
                }
                if f.minY >= 0 && f.maxY <= 125 {
                    navLabels.append((text, f))
                }
                if text == "All" || text == "Since Start" {
                    buttonFrames.append((text, f))
                }
            }
            if let acc = v.accessibilityLabel, !acc.isEmpty {
                if acc.contains("Win Probability") {
                    winProbY = winProbY.map { min($0, f.minY) } ?? f.minY
                }
                if acc == "All" || acc == "Since Start" {
                    buttonFrames.append((acc, f))
                }
            }
            for sub in v.subviews { walk(sub) }
        }
        walk(window)

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        let img = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            _ = window.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }
        return (img, winProbY, navLabels, buttonFrames)
    }

    private struct RecognizedTextBox {
        let text: String
        /// Coordinates in 390x844 UIKit points (origin at top-left).
        let rect: CGRect
    }

    private func ocrBoxes(in image: UIImage) throws -> [RecognizedTextBox] {
        guard let cg = image.cgImage else { return [] }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["en-US"]
        request.usesLanguageCorrection = false
        let handler = VNImageRequestHandler(cgImage: cg, options: [:])
        try handler.perform([request])
        let size = image.size
        return (request.results ?? []).compactMap { obs in
            guard let top = obs.topCandidates(1).first else { return nil }
            let bb = obs.boundingBox
            let rect = CGRect(
                x: bb.minX * size.width,
                y: (1.0 - bb.maxY) * size.height,
                width: bb.width * size.width,
                height: bb.height * size.height
            )
            return RecognizedTextBox(text: top.string, rect: rect)
        }
    }

    private func ocrTokenRect(in image: UIImage, token: String, minY: CGFloat) throws -> CGRect? {
        guard let cg = image.cgImage else { return nil }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["en-US"]
        request.usesLanguageCorrection = false
        let handler = VNImageRequestHandler(cgImage: cg, options: [:])
        try handler.perform([request])
        let size = image.size
        for obs in request.results ?? [] {
            guard let top = obs.topCandidates(1).first else { continue }
            guard let range = top.string.range(of: #"(?:^|\s)"# + NSRegularExpression.escapedPattern(for: token) + #"(?:\s|$)"#, options: .regularExpression),
                  let tokenRange = top.string.range(of: token, range: range),
                  let boxObs = try? top.boundingBox(for: tokenRange) else {
                continue
            }
            let bb = boxObs.boundingBox
            let rect = CGRect(
                x: bb.minX * size.width,
                y: (1.0 - bb.maxY) * size.height,
                width: bb.width * size.width,
                height: bb.height * size.height
            )
            guard rect.minY > minY else { continue }
            // When Vision merges "24 63.0%" onto one observation, boundingBox(for:) reports the
            // taller 63.0% line height. Trim to tight ink bounds inside the token's X-span.
            if let tight = tightInkRect(in: cg, pointSize: size, scale: image.scale, searchRect: rect.insetBy(dx: -2, dy: -2)) {
                return tight
            }
            return rect
        }
        return nil
    }

    private func tightInkRect(in cg: CGImage, pointSize: CGSize, scale: CGFloat, searchRect: CGRect) -> CGRect? {
        let pxRect = CGRect(
            x: max(0, Int(floor(searchRect.minX * scale))),
            y: max(0, Int(floor(searchRect.minY * scale))),
            width: min(cg.width, Int(ceil(searchRect.maxX * scale))) - max(0, Int(floor(searchRect.minX * scale))),
            height: min(cg.height, Int(ceil(searchRect.maxY * scale))) - max(0, Int(floor(searchRect.minY * scale)))
        )
        guard pxRect.width > 0, pxRect.height > 0, let cropped = cg.cropping(to: pxRect) else { return nil }
        let w = cropped.width, h = cropped.height
        var rgba = [UInt8](repeating: 0, count: w * h * 4)
        let cs = CGColorSpaceCreateDeviceRGB()
        guard let ctx = CGContext(data: &rgba, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4, space: cs, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else {
            return nil
        }
        ctx.draw(cropped, in: CGRect(x: 0, y: 0, width: w, height: h))
        // Top-left corner pixel of the glyph padding box is background ink.
        let bgR = Int(rgba[0]), bgG = Int(rgba[1]), bgB = Int(rgba[2])
        var minRow = h, maxRow = -1, minCol = w, maxCol = -1
        for row in 0..<h {
            for col in 0..<w {
                let off = (row * w + col) * 4
                let diff = abs(Int(rgba[off]) - bgR) + abs(Int(rgba[off + 1]) - bgG) + abs(Int(rgba[off + 2]) - bgB)
                if diff > 45 {
                    if row < minRow { minRow = row }
                    if row > maxRow { maxRow = row }
                    if col < minCol { minCol = col }
                    if col > maxCol { maxCol = col }
                }
            }
        }
        guard maxRow >= minRow, maxCol >= minCol else { return nil }
        return CGRect(
            x: (pxRect.minX + CGFloat(minCol)) / scale,
            y: (pxRect.minY + CGFloat(minRow)) / scale,
            width: CGFloat(maxCol - minCol + 1) / scale,
            height: CGFloat(maxRow - minRow + 1) / scale
        )
    }

    private func ocrBoxesInBand(of image: UIImage, minY: CGFloat, maxY: CGFloat) throws -> [RecognizedTextBox] {
        guard let cg = image.cgImage else { return [] }
        let s = image.scale
        let y0 = max(0, Int(floor(minY * s)))
        let y1 = min(cg.height, Int(ceil(maxY * s)))
        guard y1 > y0, let band = cg.cropping(to: CGRect(x: 0, y: y0, width: cg.width, height: y1 - y0)) else { return [] }
        let bandImg = UIImage(cgImage: band, scale: s, orientation: .up)
        return try ocrBoxes(in: bandImg).map {
            RecognizedTextBox(
                text: $0.text,
                rect: CGRect(x: $0.rect.minX, y: $0.rect.minY + CGFloat(y0) / s, width: $0.rect.width, height: $0.rect.height)
            )
        }
    }

    private func finishedMultiHourFixture() throws -> (detail: EventDetail, historyJSON: String) {
        let eventJSON = #"""
        {
          "id": 492003,
          "sport": "americanfootball_nfl",
          "sport_name": "NFL",
          "home_team": "Washington Commanders",
          "away_team": "San Francisco 49ers",
          "commence_time": "2026-11-29T13:00:00Z",
          "status": "final",
          "home_score": 21,
          "away_score": 24,
          "home_team_data": { "abbreviation": "WAS", "record": "8-4", "primary_color": "#5A1414" },
          "away_team_data": { "abbreviation": "SF", "record": "9-3", "primary_color": "#AA0000" },
          "current_odds": {
            "home_probability": 0.0,
            "away_probability": 1.0,
            "home_rendered_percent": 0,
            "away_rendered_percent": 100,
            "updated_at": "2026-11-29T19:00:00Z"
          },
          "win_probability_sources": {
            "betting": { "value": 0.0, "display_name": "Sportsbooks" }
          }
        }
        """#
        let histJSON = historyPayload(
            eventId: 492003,
            home: "Washington Commanders",
            away: "San Francisco 49ers",
            startISO: "2026-11-29T13:00:00Z",
            commenceISO: "2026-11-29T13:00:00Z"
        )
        return (try decoder().decode(EventDetail.self, from: Data(eventJSON.utf8)), histJSON)
    }

    private func save(_ image: UIImage, name: String) throws {
        guard let dir = exportDir else { return }
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let data = try XCTUnwrap(image.pngData())
        try data.write(to: dir.appendingPathComponent("\(name).png"), options: .atomic)
    }

    func testAccessibilityThinnedTicksEveryOtherHour() throws {
        let tz = TimeZone(identifier: "America/Los_Angeles")!
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = tz
        let start = cal.date(from: DateComponents(year: 2026, month: 11, day: 29, hour: 5, minute: 0))!
        let hourly = (0..<6).map { cal.date(byAdding: .hour, value: $0, to: start)! }
        let hourlyPlan = OddsChartView.XAxisPlan(component: .hour, count: 1, labelStyle: .hourOfDay, timeZone: tz)
        let twoHourPlan = OddsChartView.XAxisPlan(component: .hour, count: 2, labelStyle: .hourOfDay, timeZone: tz)

        XCTAssertEqual(
            OddsChartView.accessibilityThinnedTicks(hourly, plan: hourlyPlan, isAccessibilitySize: false),
            hourly,
            "Standard sizes keep every hour tick"
        )
        XCTAssertEqual(
            OddsChartView.accessibilityThinnedTicks(hourly, plan: hourlyPlan, isAccessibilitySize: true),
            [hourly[0], hourly[2], hourly[4]],
            "Accessibility sizes thin hourly ticks to every other hour"
        )
        let twoHourly = [hourly[0], hourly[2], hourly[4], cal.date(byAdding: .hour, value: 6, to: start)!]
        XCTAssertEqual(
            OddsChartView.accessibilityThinnedTicks(twoHourly, plan: twoHourPlan, isAccessibilitySize: true),
            twoHourly,
            "2-hour stride already shows every other hour and must not double-thin to 4 hours"
        )
    }

    func testCaptureAndVerifyGamePageRulings492to494() async throws {
        let nfl = try nflFixture()
        let nba = try nbaFixture()
        let finished = try finishedMultiHourFixture()
        let nflVM = await loadedVM(detail: nfl.detail, historyJSON: nfl.historyJSON)
        let nbaVM = await loadedVM(detail: nba.detail, historyJSON: nba.historyJSON)
        let finVM = await loadedVM(detail: finished.detail, historyJSON: finished.historyJSON)

        // Warm up logo/image caches once so `.large` BEFORE and AFTER compare crests cleanly.
        _ = renderPage(detail: nfl.detail, vm: nflVM, size: .large, colorScheme: .light)
        _ = renderPage(detail: nba.detail, vm: nbaVM, size: .large, colorScheme: .light)

        let schemes: [(String, ColorScheme)] = [("light", .light), ("dark", .dark)]
        let sizes: [(String, DynamicTypeSize)] = [
            ("large", .large),
            ("xxxl", .xxxLarge),
            ("ax5", .accessibility5),
        ]

        for (schemeName, scheme) in schemes {
            var nflHeaderHBySize: [DynamicTypeSize: CGFloat] = [:]
            var nflNameHBySize: [DynamicTypeSize: CGFloat] = [:]
            var nflScoreHBySize: [DynamicTypeSize: CGFloat] = [:]

            for (sizeName, size) in sizes {
                let topNFL = renderPage(detail: nfl.detail, vm: nflVM, size: size, colorScheme: scheme)
                try save(topNFL.image, name: "\(schemeName)-top-nfl-\(sizeName)")

                let topNBA = renderPage(detail: nba.detail, vm: nbaVM, size: size, colorScheme: scheme)
                try save(topNBA.image, name: "\(schemeName)-top-nba-\(sizeName)")

                let scrolledNFL = renderPage(detail: nfl.detail, vm: nflVM, size: size, colorScheme: scheme, scrollToOffset: 420)
                try save(scrolledNFL.image, name: "\(schemeName)-scrolled-nfl-\(sizeName)")

                let scrolledNBA = renderPage(detail: nba.detail, vm: nbaVM, size: size, colorScheme: scheme, scrollToOffset: 420)
                try save(scrolledNBA.image, name: "\(schemeName)-scrolled-nba-\(sizeName)")

                let finishedChart = renderPage(detail: finished.detail, vm: finVM, size: size, colorScheme: scheme, scrollToOffset: 300)
                try save(finishedChart.image, name: "\(schemeName)-finished-nfl-\(sizeName)")

                if !captureOnly {
                    let topNFLBoxes = try ocrBoxes(in: topNFL.image)
                    let topNBABoxes = try ocrBoxes(in: topNBA.image)

                    if let hBox = topNFLBoxes.first(where: { $0.text.contains("Score") && $0.rect.minY > 110 && $0.rect.minY < 450 }) {
                        nflHeaderHBySize[size] = hBox.rect.height
                    }
                    if let nBox = topNFLBoxes.first(where: { $0.text.contains("Commanders") && $0.rect.minY > 150 }) {
                        nflNameHBySize[size] = nBox.rect.height
                    }
                    if let sRect = try ocrTokenRect(in: topNFL.image, token: "24", minY: 150) {
                        nflScoreHBySize[size] = sRect.height
                    }

                    // Sticky title when scrolled (Ruling 493: A)
                    for (label, scrolledImg, expectedShort) in [
                        ("NFL", scrolledNFL.image, "SF 24 - WAS 21"),
                        ("NBA", scrolledNBA.image, "OKC 108 - MIN 104"),
                    ] {
                        let navBoxes = try ocrBoxes(in: scrolledImg).filter { $0.rect.maxY <= 120 && $0.rect.minX > 45 && $0.rect.maxX < 310 }
                        let rawJoined = navBoxes.map(\.text).joined(separator: " ")
                        // Vision occasionally emits Cyrillic homoglyphs (e.g. О in OKC) under language-agnostic detection.
                        let joined = rawJoined
                            .replacingOccurrences(of: "\u{041E}", with: "O")
                            .replacingOccurrences(of: "\u{041A}", with: "K")
                            .replacingOccurrences(of: "\u{0421}", with: "C")
                        XCTAssertFalse(joined.contains("…") || joined.contains("..."),
                                       "\(label) \(schemeName) \(sizeName) sticky nav title clipped: \(joined)")
                        if size == .accessibility5 {
                            XCTAssertEqual(navBoxes.count, 1, "\(label) \(schemeName) ax5 sticky title must be 1 line: \(joined)")
                            XCTAssertTrue(joined.contains(expectedShort),
                                          "\(label) \(schemeName) ax5 sticky title expected '\(expectedShort)', got '\(joined)'")
                        }
                    }

                    // Chart range buttons on one row without truncation (Ruling 494: B)
                    for (label, pageImg, fullBoxes) in [("NFL", topNFL.image, topNFLBoxes), ("NBA", topNBA.image, topNBABoxes)] {
                        let boxes: [RecognizedTextBox] = try {
                            let hasFull = fullBoxes.contains(where: { ($0.text.contains("All") && $0.text.contains("Since Start")) || $0.text == "All" })
                            if hasFull { return fullBoxes }
                            if let wp = fullBoxes.first(where: { $0.text.contains("Win") && $0.rect.minY > 250 }) {
                                return try ocrBoxesInBand(of: pageImg, minY: wp.rect.minY - 8, maxY: wp.rect.maxY + 110)
                            }
                            return fullBoxes
                        }()
                        if let combined = boxes.first(where: { $0.text.contains("All") && $0.text.contains("Since Start") }) {
                            XCTAssertLessThanOrEqual(combined.rect.height, 44.0,
                                                     "\(label) \(schemeName) \(sizeName) chart buttons wrapped onto multiple lines: \(combined.rect)")
                        } else {
                            let allBtn = boxes.first(where: { $0.text == "All" })
                            let sinceBtn = boxes.first(where: { $0.text.contains("Since") })
                            XCTAssertNotNil(allBtn, "\(label) \(schemeName) \(sizeName) missing 'All' chart button (got \(boxes.map(\.text)))")
                            XCTAssertNotNil(sinceBtn, "\(label) \(schemeName) \(sizeName) missing 'Since Start' chart button")
                            if let a = allBtn, let s = sinceBtn {
                                XCTAssertTrue(s.text.contains("Since Start"), "\(label) \(schemeName) \(sizeName) button truncated: \(s.text)")
                                XCTAssertLessThanOrEqual(abs(a.rect.midY - s.rect.midY), 6.0,
                                                         "\(label) \(schemeName) \(sizeName) chart buttons wrapped onto two rows (All y=\(a.rect.midY), Since Start y=\(s.rect.midY))")
                            }
                        }
                    }

                    // 492: A — First-screen chart start at AX5 + 494: B finished every-other-hour ticks
                    if size == .accessibility5 {
                        for (label, boxes) in [("NFL", topNFLBoxes), ("NBA", topNBABoxes)] {
                            let wp = boxes.first(where: { $0.text.contains("Win") && $0.rect.minY > 300 })
                            XCTAssertNotNil(wp, "\(label) \(schemeName) ax5 missing 'Win Probability' on first screen")
                            let yAxisTop = boxes.first(where: { $0.text == "50%" && $0.rect.minY > 450 })
                            XCTAssertNotNil(yAxisTop, "\(label) \(schemeName) ax5 chart start ('50%') pushed off 844pt first screen!")
                            if let yBox = yAxisTop {
                                XCTAssertLessThan(yBox.rect.maxY, 840, "\(label) \(schemeName) ax5 chart start too low: \(yBox.rect)")
                            }
                        }
                        let finBoxes = try ocrBoxes(in: finishedChart.image)
                        let hourBoxes = finBoxes
                            .filter { ($0.text.contains("AM") || $0.text.contains("PM")) && $0.rect.minY > 350 && $0.rect.maxY < 750 }
                            .sorted { $0.rect.minX < $1.rect.minX }
                        let hourTokenRegex = try NSRegularExpression(pattern: #"\b\d{1,2}\s?(?:AM|PM)\b"#)
                        let hourTokens: [String] = hourBoxes.flatMap { box in
                            let ns = box.text as NSString
                            let matches = hourTokenRegex.matches(in: box.text, range: NSRange(location: 0, length: ns.length))
                            return matches.map { ns.substring(with: $0.range) }
                        }
                        XCTAssertGreaterThanOrEqual(hourTokens.count, 3,
                                                    "494: B finished 6h chart should show every-other-hour ticks (>=3), got \(hourBoxes.map(\.text))")
                        for idx in 1..<hourBoxes.count {
                            XCTAssertLessThan(hourBoxes[idx - 1].rect.maxX, hourBoxes[idx].rect.minX,
                                              "494: B hour labels overlap: \(hourBoxes.map(\.text))")
                        }
                    }
                }
            }

            if !captureOnly {
                if let h3 = nflHeaderHBySize[.xxxLarge], let h5 = nflHeaderHBySize[.accessibility5] {
                    XCTAssertGreaterThan(h5, h3 + 2.0, "492: A header ('Score') should grow past .xxxLarge (\(h3) -> \(h5))")
                } else {
                    XCTFail("Could not measure 'Score' header height across sizes for \(schemeName)")
                }
                if let n3 = nflNameHBySize[.xxxLarge], let n5 = nflNameHBySize[.accessibility5] {
                    XCTAssertGreaterThan(n5, n3 + 1.5, "492: A team name ('Commanders') should grow past .xxxLarge (\(n3) -> \(n5))")
                } else {
                    XCTFail("Could not measure 'Commanders' name height across sizes for \(schemeName)")
                }
                if let s3 = nflScoreHBySize[.xxxLarge], let s5 = nflScoreHBySize[.accessibility5] {
                    XCTAssertLessThanOrEqual(abs(s5 - s3), 2.5, "492: A top big score ('24') must stay capped at .xxxLarge (\(s3) vs \(s5))")
                } else {
                    XCTFail("Could not measure '24' score height across sizes for \(schemeName)")
                }
            }
        }
    }
}
#endif
