import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #16702 — a game pinned in My Stuff was drawn in a box shorter than its card, and the card was cut to it. Two teams
/// lost the bottom of the home side's row, a soccer game lost that row, and at the largest text sizes half was gone.
/// Now the card is always whole, and nothing under Pinned moves when it arrives (#14337). A card taller than its room
/// is drawn smaller for that visit. The next one has the room it needs.
@MainActor
final class APinnedGamesCardIsWhole16702Tests: XCTestCase {
    private struct Game {
        let name: String
        let card: FeedEventData
    }

    private let pin = SavedPin(type: "event", value: 9_167_021)

    /// The game as its own page serves it, which is where a pinned card comes from. Every name is invented.
    private func game(
        _ sport: String, _ league: String, _ away: String, _ home: String,
        status: String, hasDraw: Bool, hasChances: Bool = true, id: Int? = nil
    ) throws -> FeedEventData {
        let chances = hasDraw
            ? #""home_probability": 0.51, "away_probability": 0.23, "draw_probability": 0.26, "home_rendered_percent": 51, "away_rendered_percent": 23, "draw_rendered_percent": 26"#
            : #""home_probability": 0.62, "away_probability": 0.38, "home_rendered_percent": 62, "away_rendered_percent": 38"#
        let hours: Double = ["live": -0.7, "completed": -4][status] ?? 5
        let start = ISO8601DateFormatter().string(from: Date().addingTimeInterval(hours * 3600))
        var parts: [String] = [
            "\"id\": \(id ?? pin.value)", "\"sport\": \"\(sport)\"", "\"sport_name\": \"\(league)\"",
            "\"away_team\": \"\(away)\"", "\"home_team\": \"\(home)\"", "\"status\": \"\(status)\"",
            "\"commence_time\": \"\(start)\"",
        ]
        if status == "live" || status == "completed" {
            parts.append(#""home_score": 2, "away_score": 1"#)
        }
        if hasChances {
            parts.append("\"\(status == "completed" ? "prematch_odds" : "current_odds")\": {\(chances)}")
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let detail = try decoder.decode(EventDetail.self, from: Data("{\(parts.joined(separator: ", "))}".utf8))
        return FeedEventData(savedPinDetail: detail)
    }

    private func states(
        _ name: String, _ sport: String, _ league: String, _ away: String, _ home: String, hasDraw: Bool
    ) throws -> [Game] {
        let coming = try game(sport, league, away, home, status: "scheduled", hasDraw: hasDraw)
        let noChances = try game(sport, league, away, home, status: "scheduled", hasDraw: hasDraw, hasChances: false)
        let live = try game(sport, league, away, home, status: "live", hasDraw: hasDraw)
        let over = try game(sport, league, away, home, status: "completed", hasDraw: hasDraw)
        let putOff = try game(sport, league, away, home, status: "postponed", hasDraw: hasDraw, hasChances: false)
        return [
            Game(name: name + " coming", card: coming), Game(name: name + " coming, no chances yet", card: noChances),
            Game(name: name + " live", card: live), Game(name: name + " over", card: over),
            Game(name: name + " put off", card: putOff),
        ]
    }

    private func shortNames() throws -> [Game] {
        try states("two teams", "basketball_nba", "NBA", "Ridge Foxes", "Harbor Herons", hasDraw: false)
            + states("with a draw", "soccer_epl", "Premier League", "Ridge United", "Harbor Town", hasDraw: true)
    }

    private func longNames() throws -> [Game] {
        try states("long names", "americanfootball_ncaaf", "College Football",
                   "Northwestern Riverton State Lumberjacks", "University of Port Lindenwood Captains", hasDraw: false)
            + states("long names with a draw", "soccer_uefa_champs_league", "Champions League",
                     "Wolverstone Wanderers Athletic", "Blackmoor Rovers Mittelbach", hasDraw: true)
    }

    // MARK: - Measuring

    private final class Ruler {
        var heights: [String: CGFloat] = [:]
    }

    private struct Measured<Content: View>: View {
        let name: String
        let ruler: Ruler
        @ViewBuilder let content: () -> Content

        var body: some View {
            content().background(
                GeometryReader { box in
                    Color.clear
                        .onAppear { ruler.heights[name] = box.size.height }
                        .onChange(of: box.size.height) { _, height in ruler.heights[name] = height }
                }
            )
        }
    }

    private func slot(_ state: MyStuffPinnedSlotState14337) -> some View {
        MyStuffPinnedSlotCard14337(
            pin: pin, state: state, cardSurface: .white, cardBorder: Color.gray.opacity(0.3),
            onOpenEvent: { _ in }, onOpenMarket: { _ in }, onRetry: {}, onRemove: {}
        )
    }

    private func open<Page: View>(_ page: Page, _ bounds: CGRect, at size: DynamicTypeSize) throws -> UIWindow {
        let defaults = try XCTUnwrap(UserDefaults(suiteName: "pinnedGame16702.\(UUID().uuidString)"))
        let host = hostForMeasurement(
            page.environmentObject(PinManager(defaults: defaults, allowLegacyGuestPins: false))
                .environmentObject(NavigationCoordinator())
                .environmentObject(AuthManager(restoreOnInit: false)),
            at: size
        )
        host.safeAreaRegions = []
        host.traitOverrides.horizontalSizeClass = .compact
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        return window
    }

    private func close(_ window: UIWindow) {
        window.isHidden = true
        window.rootViewController = nil
    }

    private func settle(_ window: UIWindow, turns: Int = 8) async {
        for _ in 0..<turns {
            try? await Task.sleep(for: .milliseconds(30))
            window.layoutIfNeeded()
        }
    }

    /// For each game: the card on its own, its slot while the card is on the way, and its slot with the card.
    private func heights(
        of games: [Game], page: CGFloat, at size: DynamicTypeSize, rooms: [String: [String: Double]] = [:]
    ) async throws -> (card: [String: CGFloat], waiting: [String: CGFloat], drawn: [String: CGFloat]) {
        let cards = Ruler(), waiting = Ruler(), drawn = Ruler()
        let column = ScrollView {
            VStack(spacing: 0) {
                ForEach(games, id: \.name) { game in
                    Measured(name: game.name, ruler: cards) {
                        EventCardView(event: game.card, reason: nil, compactScheduleStyle: true, showsTeamFollowBar: false)
                            .padding(.horizontal, 14)
                            .padding(.vertical, 8)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Measured(name: game.name, ruler: waiting) { self.slot(.loading) }
                        .environment(\.pinnedGameRooms16702, rooms[game.name] ?? [:])
                    Measured(name: game.name, ruler: drawn) { self.slot(.event(game.card)) }
                        .environment(\.pinnedGameRooms16702, rooms[game.name] ?? [:])
                }
            }
            .frame(width: page - 32)
        }
        let window = try open(column, CGRect(x: 0, y: 0, width: page, height: 900), at: size)
        defer { close(window) }
        await settle(window)
        XCTAssertEqual(drawn.heights.count, games.count)
        return (cards.heights, waiting.heights, drawn.heights)
    }

    // MARK: - Tests

    func testNothingUnderAPinnedGameMovesAndTheNextVisitHasItsRoom() async throws {
        let games = try shortNames() + longNames()
        let someSizes: [DynamicTypeSize] = [.large, .xxxLarge, .accessibility1, .accessibility5]
        for page in [390, 320, 375, 440] as [CGFloat] {
            for size in page == 390 ? DynamicTypeSize.allCases : someSizes {
                let at = "at \(size), \(Int(page)) points wide"
                let first = try await heights(of: games, page: page, at: size)
                for game in games {
                    let waiting = try XCTUnwrap(first.waiting[game.name]), gets = try XCTUnwrap(first.drawn[game.name])
                    XCTAssertEqual(gets, waiting, accuracy: 0.01, "\(game.name) moves the page on its first visit \(at)")
                }

                // The next time My Stuff opens, the room is what the card needed, whatever its names.
                let rooms = first.card.mapValues { [PinnedGameRoom16702.name(pin, size): Double($0)] }
                let next = try await heights(of: games, page: page, at: size, rooms: rooms)
                let least = MyStuffPinnedSlotLayout14337.leastGameHeight(for: size)
                for game in games {
                    let needs = try XCTUnwrap(first.card[game.name]), waiting = try XCTUnwrap(next.waiting[game.name])
                    let gets = try XCTUnwrap(next.drawn[game.name])
                    XCTAssertEqual(gets, waiting, accuracy: 0.01, "\(game.name) moves the page on the next visit \(at)")
                    XCTAssertEqual(gets, max(needs, least), accuracy: 0.5, "\(game.name) has spare room \(at)")
                }
            }
        }
    }

    /// The tallest card there is, with no room of its own yet. Cut to its box, it would run over the edges.
    func testACardTallerThanItsRoomIsDrawnWhole() async throws {
        let tallest = try XCTUnwrap(longNames().first { $0.name == "long names with a draw over" })
        for page in [390, 320, 375, 440] as [CGFloat] {
            // A 440-point phone fits each long name on one line at accessibility1, so there the card fits its room.
            let accessibility: DynamicTypeSize = page == 440 ? .accessibility2 : .accessibility1
            for size in [.large, .xxxLarge, accessibility, .accessibility5] as [DynamicTypeSize] {
                let at = "at \(size), \(Int(page)) points wide"
                let box = slot(.event(tallest.card)).frame(width: page - 32).frame(maxHeight: .infinity, alignment: .top)
                let window = try open(box, CGRect(x: 0, y: 0, width: page, height: 1_000), at: size)
                await settle(window)
                let drawing = try draw(window)
                close(window)
                let room = MyStuffPinnedSlotLayout14337.slotHeight(for: pin, dynamicTypeSize: size)
                let needs = try XCTUnwrap(PinnedGameRoom16702.all()[PinnedGameRoom16702.name(pin, size)])
                XCTAssertGreaterThan(CGFloat(needs), room, "This card is taller than its room \(at)")
                // Three to six points inside the box, clear of its line and its round corners, there is only the card's white.
                for edge in [3..<6, (room - 6)..<(room - 3)] as [Range<CGFloat>] {
                    let ink = drawing.ink(rows: edge, columns: 40..<(page - 40))
                    XCTAssertEqual(ink, 0, "The card runs over the \(edge.lowerBound == 3 ? "top" : "bottom") of its box \(at)")
                }
                XCTAssertGreaterThan(drawing.ink(rows: 6..<(room - 6), columns: 40..<(page - 40)), 1_000, "The card is drawn \(at)")
            }
        }
    }

    func testThePhoneRemembersWhatACardNeeded() throws {
        let suite = "pinnedGame16702.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        XCTAssertEqual(PinnedGameRoom16702.all(defaults), [:])
        PinnedGameRoom16702.keep(149.5, for: pin, at: .large, in: defaults)
        PinnedGameRoom16702.keep(171, for: pin, at: .accessibility1, in: defaults)
        PinnedGameRoom16702.keep(183.5, for: pin, at: .large, in: defaults)
        PinnedGameRoom16702.keep(0, for: pin, at: .large, in: defaults)
        XCTAssertEqual(PinnedGameRoom16702.all(defaults), [
            PinnedGameRoom16702.name(pin, .large): 183.5, PinnedGameRoom16702.name(pin, .accessibility1): 171,
        ])
        for id in 1...200 {
            PinnedGameRoom16702.keep(150, for: SavedPin(type: "event", value: id), at: .large, in: defaults)
        }
        XCTAssertLessThanOrEqual(PinnedGameRoom16702.all(defaults).count, 60)
        XCTAssertEqual(PinnedGameRoom16702.all(defaults)["200|large"], 150)
    }

    /// On the screen: the first visit holds still while the card arrives, and the next one has no spare room.
    func testMyStuffHoldsStillAndTheNextVisitFitsTheCard() async throws {
        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }
        // Two games this simulator has never drawn here. The second one's card is taller than the room for a new game.
        let id = Int.random(in: 20_000_000..<30_000_000)
        let saved = [SavedPin(type: "event", value: id), SavedPin(type: "event", value: id + 1)]
        let cards: [SavedPin: FeedEventData] = [
            saved[0]: try game("basketball_nba", "NBA", "Ridge Foxes", "Harbor Herons", status: "live", hasDraw: false, id: id),
            saved[1]: try game("soccer_uefa_champs_league", "Champions League", "Wolverstone Wanderers Athletic",
                               "Blackmoor Rovers Mittelbach", status: "completed", hasDraw: true, id: id + 1),
        ]
        let arrived = Flag()
        let content = SavedPinContentViewModel { pin in
            while !arrived.isUp { try? await Task.sleep(for: .milliseconds(20)) }
            guard let card = cards[pin] else { return .failed }
            return .event(card)
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let nothing = try decoder.decode(
            FeedResponse.self, from: Data(#"{"items": [], "total": 0, "limit": 12, "offset": 0, "has_more": false}"#.utf8)
        )
        let defaults = try XCTUnwrap(UserDefaults(suiteName: "pinnedGame16702.\(UUID().uuidString)"))
        let pins = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        for pin in saved { pins.togglePin(type: pin.type, id: pin.value) }
        let landing = MyStuffLandingViewModel295A(
            defaults: defaults,
            singleSubjectHydrator: { _ in MyStuffLandingViewModel295A.HydratedSubjectPack() },
            discoverFetcher: { nothing },
            coldOpenSettleWindow: 0.05
        )
        let checklist = FirstRunChecklistStore364A(defaults: defaults)
        checklist.dismissFromMyStuff()
        let tabs = NavigationCoordinator()
        tabs.selectedTab = .myStuff
        let page = TabView(selection: Binding(get: { tabs.selectedTab }, set: { tabs.selectedTab = $0 })) {
            MyStuffView(landingVMForTest: landing, pinContentForTest: content).tag(AppTab.myStuff)
            Text("Another tab").tag(AppTab.discover)
        }
        .environment(\.followManager295A, FollowManager295A(defaults: defaults))
        .environment(\.firstRunChecklistStore364A, checklist)
        let host = hostForMeasurement(
            page.environmentObject(pins).environmentObject(tabs).environmentObject(AuthManager(restoreOnInit: false))
        )
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        defer { close(window) }

        await settle(window, turns: 30)
        let waiting = try draw(window, picture: "1-waiting")
        arrived.raise()
        await settle(window, turns: 30)
        XCTAssertEqual(content.content.count, 2, "Both cards have arrived")
        let first = try draw(window, picture: "2-first-visit")
        XCTAssertEqual(try moved("See all on Discover", from: waiting, to: first), 0, "Nothing under Pinned moves when the cards arrive")

        tabs.selectedTab = .discover
        await settle(window, turns: 6)
        tabs.selectedTab = .myStuff
        await settle(window, turns: 30)
        let next = try draw(window, picture: "3-next-visit")
        let spare = try saved.map { pin -> CGFloat in
            let needed = try XCTUnwrap(PinnedGameRoom16702.all()[PinnedGameRoom16702.name(pin, .large)])
            return MyStuffPinnedSlotLayout14337.slotHeight(for: pin, dynamicTypeSize: .large) - CGFloat(needed)
        }
        XCTAssertGreaterThan(spare[0], 20, "Two teams need less than the first visit gave them")
        XCTAssertLessThan(spare[1], -20, "The long names need more")
        XCTAssertEqual(
            try moved("See all on Discover", from: first, to: next), -(spare[0] + spare[1]), accuracy: 0.5,
            "The next visit gives each card what it needs, and no more"
        )
    }

    private final class Flag: @unchecked Sendable {
        private let lock = NSLock()
        private var up = false
        var isUp: Bool { lock.withLock { up } }
        func raise() { lock.withLock { up = true } }
    }

    /// The page as it is drawn, three pixels to a point, and its bytes: four to a pixel, the top row first.
    private struct Drawing {
        let image: CGImage
        let width: Int, height: Int
        let bytes: [UInt8]

        /// How many pixels in these rows and columns, given in points, are anything but white.
        func ink(rows: Range<CGFloat>, columns: Range<CGFloat>) -> Int {
            var count = 0
            for row in Int(rows.lowerBound * 3)..<Int(rows.upperBound * 3) {
                for column in Int(columns.lowerBound * 3)..<Int(columns.upperBound * 3) {
                    let start = (row * width + column) * 4
                    if bytes[start] < 250 || bytes[start + 1] < 250 || bytes[start + 2] < 250 { count += 1 }
                }
            }
            return count
        }
    }

    private func draw(_ window: UIWindow, picture name: String? = nil) throws -> Drawing {
        let format = UIGraphicsImageRendererFormat()
        format.scale = 3
        let picture = UIGraphicsImageRenderer(size: window.bounds.size, format: format).image { _ in
            _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        if let name, let dir = ProcessInfo.processInfo.environment["PINNED_GAME_16702_DIR"], !dir.isEmpty {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? picture.pngData()?.write(to: URL(fileURLWithPath: dir).appendingPathComponent("my-stuff-16702-\(name).png"))
        }
        let image = try XCTUnwrap(picture.cgImage)
        let (width, height) = (image.width, image.height)
        var bytes = [UInt8](repeating: 0, count: width * height * 4)
        try bytes.withUnsafeMutableBytes { buffer in
            let context = try XCTUnwrap(CGContext(
                data: buffer.baseAddress, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width * 4,
                space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
            ))
            context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
        }
        return Drawing(image: image, width: width, height: height, bytes: bytes)
    }

    /// How far down the page a line moved between two drawings, in points. A text reader finds it in the first one.
    /// The reader can place the same pixels 1.6 points apart, so in the second those pixels themselves are looked for.
    private func moved(_ text: String, from first: Drawing, to second: Drawing) throws -> CGFloat {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: first.image, options: [:]).perform([request])
        let lines = request.results ?? []
        let found = try XCTUnwrap(
            lines.first { $0.topCandidates(1).first?.string.contains(text) == true },
            "No \(text) among \(lines.compactMap { $0.topCandidates(1).first?.string })"
        )
        let box = found.boundingBox
        let rows = Int((1 - box.maxY) * CGFloat(first.height))..<Int((1 - box.minY) * CGFloat(first.height))
        let left = Int(box.minX * CGFloat(first.width)) * 4
        let right = Int(box.maxX * CGFloat(first.width)) * 4
        func pixels(_ drawing: Drawing, _ row: Int) -> ArraySlice<UInt8> {
            let start = row * drawing.width * 4
            return drawing.bytes[(start + left)..<(start + right)]
        }
        let shifts = (-rows.lowerBound...(second.height - rows.upperBound)).filter { shift in
            rows.allSatisfy { row in pixels(first, row) == pixels(second, row + shift) }
        }
        XCTAssertEqual(shifts.count, 1, "\(text) is drawn once on the second picture, and looks the same")
        return try CGFloat(XCTUnwrap(shifts.first)) / 3
    }
}
