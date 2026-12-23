import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

/// `#13771` (Decision 710: A + Ruling 659):
/// A pin is the whole market. Wherever a pinned market's card is drawn in My Stuff, it names the
/// market and shows both options on a two-option market (never one solitary `"Yes"`/`"No"` row)
/// and the top two or three options on many-option and ladder markets.
@MainActor
final class PinnedMarketWholeCard13771Tests: XCTestCase {

    private func decodeMarket(_ json: String) throws -> FeedFuturesData {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return try d.decode(FeedFuturesData.self, from: Data(json.utf8))
    }

    func testPinnedMarketNeverRendersASolitaryYesOrNoRow() throws {
        // 1. Two-option Yes/No market: shows BOTH "No" and "Yes" with their percentages (Ruling 659).
        let binary = try decodeMarket(#"""
        {
          "id": 997101,
          "name": "Will Northline Ferry open a winter pier route by Dec 31, 2027?",
          "sport": "politics",
          "sport_name": "Civic",
          "market_type": "binary",
          "status": "open",
          "outcome_count": 2,
          "top_outcomes": [
            {"id": 9971011, "name": "No", "probability": 0.73, "rank": 1},
            {"id": 9971012, "name": "Yes", "probability": 0.27, "rank": 2}
          ]
        }
        """#)
        let binaryRows = MyStuffPinnedSlotCard14337.displayedOptions(for: binary)
        XCTAssertEqual(binaryRows.map(\.name), ["Yes", "No"])
        XCTAssertEqual(binaryRows.compactMap(\.probability), [0.27, 0.73])

        // 2. Degenerate single-row "Yes" payload: derives partner so never 1 solitary "Yes" row.
        let solitaryYes = try decodeMarket(#"""
        {
          "id": 997102,
          "name": "Will Cedar Valley light rail reach Pier 4 before July 2027?",
          "sport": "politics",
          "sport_name": "Civic",
          "market_type": "binary",
          "status": "open",
          "outcome_count": 2,
          "top_outcomes": [
            {"id": 9971021, "name": "Yes", "probability": 0.04, "rank": 1}
          ]
        }
        """#)
        let derivedRows = MyStuffPinnedSlotCard14337.displayedOptions(for: solitaryYes)
        XCTAssertEqual(derivedRows.count, 2)
        XCTAssertEqual(derivedRows.map(\.name), ["Yes", "No"])
        XCTAssertEqual(derivedRows.compactMap(\.renderedPercent), [4, 96])
        XCTAssertFalse(
            derivedRows.count == 1 && MyStuffPinnedSlotCard14337.isBinarySideLabel(derivedRows[0].name),
            "Pinned market must never render exactly one row labelled Yes or No"
        )

        // 3. Priceless single "No" payload: withheld rather than drawing solitary "No".
        let pricelessNo = try decodeMarket(#"""
        {
          "id": 997103,
          "name": "Will East Basin drydock pass winter inspection?",
          "sport": "politics",
          "sport_name": "Civic",
          "market_type": "binary",
          "status": "open",
          "outcome_count": 2,
          "top_outcomes": [
            {"id": 9971031, "name": "No", "probability": null, "rank": 1}
          ]
        }
        """#)
        XCTAssertTrue(MyStuffPinnedSlotCard14337.displayedOptions(for: pricelessNo).isEmpty)

        // 4. Many-option market: shows top 3 leaders with their chances.
        let manyOption = try decodeMarket(#"""
        {
          "id": 997104,
          "name": "2028 Pacific Cup Sailing Champion",
          "sport": "other",
          "sport_name": "Sailing",
          "market_type": "winner",
          "status": "open",
          "outcome_count": 4,
          "top_outcomes": [
            {"id": 9971041, "name": "Silver Tern", "probability": 0.42, "rank": 1},
            {"id": 9971042, "name": "Harbor Fox", "probability": 0.28, "rank": 2},
            {"id": 9971043, "name": "North Gale", "probability": 0.18, "rank": 3},
            {"id": 9971044, "name": "Bay Wren", "probability": 0.12, "rank": 4}
          ]
        }
        """#)
        let manyRows = MyStuffPinnedSlotCard14337.displayedOptions(for: manyOption)
        XCTAssertEqual(manyRows.map(\.name), ["Silver Tern", "Harbor Fox", "North Gale"])

        // 5. Ladder market: shows 3 rungs with their chances, never collapsing to one side.
        let ladder = try decodeMarket(#"""
        {
          "id": 997105,
          "name": "Portland Winter Storms Before April",
          "sport": "climate",
          "sport_name": "Weather",
          "market_type": "threshold",
          "mutually_exclusive": false,
          "status": "open",
          "outcome_count": 4,
          "top_outcomes": [
            {"id": 9971051, "name": "3 or more", "probability": 0.78, "rank": 1, "sort_key": 3},
            {"id": 9971052, "name": "5 or more", "probability": 0.41, "rank": 2, "sort_key": 5},
            {"id": 9971053, "name": "8 or more", "probability": 0.14, "rank": 3, "sort_key": 8},
            {"id": 9971054, "name": "10 or more", "probability": 0.04, "rank": 4, "sort_key": 10}
          ]
        }
        """#)
        let ladderRows = MyStuffPinnedSlotCard14337.displayedOptions(for: ladder)
        XCTAssertEqual(ladderRows.count, 3)
        XCTAssertFalse(ladderRows.contains { MyStuffPinnedSlotCard14337.isBinarySideLabel($0.name) })
    }

    func testSettledPinnedMarketShowsWinnerInsteadOfDashesIncludingBinaryYes() throws {
        // 1. Settled multi-option market with unpriced outcomes shows winner, not dashes.
        let settledMulti = try decodeMarket(#"""
        {
          "id": 997201,
          "name": "2027 Eastern League Champion",
          "sport": "basketball",
          "sport_name": "Basketball",
          "market_type": "winner",
          "status": "resolved",
          "winner": "Boston Celtics",
          "outcome_count": 2,
          "top_outcomes": [
            {"id": 9972011, "name": "Boston Celtics", "probability": null, "rank": 1},
            {"id": 9972012, "name": "Miami Heat", "probability": null, "rank": 2}
          ]
        }
        """#)
        XCTAssertEqual(MyStuffPinnedSlotCard14337.settledWinnerLabel(for: settledMulti), "Boston Celtics")
        XCTAssertTrue(MyStuffPinnedSlotCard14337.displayedOptions(for: settledMulti).isEmpty)
        let multiStrings = try renderAndCapture(settledMulti)
        let multiJoined = multiStrings.joined(separator: " | ")
        XCTAssertTrue(multiJoined.contains("Boston Celtics"), "Settled winner missing: \(multiStrings)")
        XCTAssertTrue(multiJoined.contains(OutcomeVerdict.won.label), "Settled multi-option card must show 'Won' beside winner: \(multiStrings)")
        XCTAssertFalse(multiStrings.contains("—"), "Settled market with winner must not render dashes: \(multiStrings)")

        // 2. Settled binary market with winner "Yes" and unpriced outcomes renders "Yes" + "Won" (never blank or dashes).
        let settledBinary = try decodeMarket(#"""
        {
          "id": 997202,
          "name": "Will Northbay Ferry keep winter night service?",
          "sport": "politics",
          "sport_name": "Civic",
          "market_type": "binary",
          "status": "resolved",
          "winner": "Yes",
          "outcome_count": 2,
          "top_outcomes": [
            {"id": 9972021, "name": "Yes", "probability": null, "rank": 1},
            {"id": 9972022, "name": "No", "probability": null, "rank": 2}
          ]
        }
        """#)
        XCTAssertEqual(MyStuffPinnedSlotCard14337.settledWinnerLabel(for: settledBinary), "Yes")
        XCTAssertTrue(MyStuffPinnedSlotCard14337.displayedOptions(for: settledBinary).isEmpty)
        let binaryStrings = try renderAndCapture(settledBinary)
        let binaryJoined = binaryStrings.joined(separator: " | ")
        XCTAssertTrue(binaryJoined.contains("Yes"), "Settled binary winner missing: \(binaryStrings)")
        XCTAssertTrue(binaryJoined.contains(OutcomeVerdict.won.label), "Settled binary card must show 'Won' beside winner: \(binaryStrings)")
        XCTAssertFalse(binaryStrings.contains("—"), "Settled binary market with winner must not render dashes: \(binaryStrings)")
    }

    #if canImport(UIKit)
    override class func setUp() { super.setUp(); setAutomation(true) }
    override class func tearDown() { setAutomation(false); super.tearDown() }

    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }

    private func exportDir() -> URL? {
        let env = ProcessInfo.processInfo.environment
        guard let raw = env["BUILDER_C_EXPORT_13771_DIR"] ?? env["TEST_RUNNER_BUILDER_C_EXPORT_13771_DIR"],
              !raw.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: raw, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func renderAndCapture(
        _ futures: FeedFuturesData,
        fileName: String? = nil,
        dynamicType: DynamicTypeSize = .large,
        width: CGFloat = 390
    ) throws -> [String] {
        let suite = "PinnedMarketWholeCard13771.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        let pinManager = PinManager(defaults: defaults)
        let pin = SavedPin(type: "future", value: futures.id)
        let slotHeight = MyStuffPinnedSlotLayout14337.slotHeight(for: pin, dynamicTypeSize: dynamicType)
        let cardHeight = slotHeight + 32

        let wrapped = VStack(alignment: .leading, spacing: 12) {
            Text("Pinned")
                .font(.headline)
                .foregroundStyle(.primary)
            MyStuffPinnedSlotCard14337(
                pin: pin,
                state: .market(futures),
                cardSurface: Color.cardBackgroundDark,
                cardBorder: Color.gray.opacity(0.2),
                onOpenEvent: { _ in },
                onOpenMarket: { _ in },
                onRetry: {},
                onRemove: {}
            )
        }
        .padding(16)
        .environmentObject(pinManager)
        .frame(width: width, height: cardHeight + 60, alignment: .top)
        .background(Color.white)
        .environment(\.colorScheme, .light)
        .environment(\.horizontalSizeClass, .compact)

        let bounds = CGRect(x: 0, y: 0, width: width, height: cardHeight + 60)
        let host = hostForMeasurement(wrapped, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        host.view.frame = bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        if let fileName, let dir = exportDir() {
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            fmt.opaque = true
            let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
            if let data = image.pngData() {
                try data.write(to: dir.appendingPathComponent(fileName))
            }
        }
        return DailyGameAXTreeCall227.strings(in: host)
    }

    func testRendersBinaryManyOptionAndLadderPinnedCardsAt390ptLight() async throws {
        let binary = try decodeMarket(#"""
        {
          "id": 997101,
          "name": "Will Northline Ferry open a winter pier route by Dec 31, 2027?",
          "sport": "politics",
          "sport_name": "Civic",
          "market_type": "binary",
          "status": "open",
          "outcome_count": 2,
          "top_outcomes": [
            {"id": 9971011, "name": "No", "probability": 0.73, "rank": 1},
            {"id": 9971012, "name": "Yes", "probability": 0.27, "rank": 2}
          ]
        }
        """#)
        let binaryStrings = try renderAndCapture(binary, fileName: "13771-binary-yes-no-390.png")
        let binaryJoined = binaryStrings.joined(separator: " | ")
        XCTAssertTrue(binaryJoined.contains("No") && binaryJoined.contains("Yes"), "Both binary sides must render: \(binaryStrings)")
        XCTAssertTrue(binaryJoined.contains("73%") && binaryJoined.contains("27%"), "Both binary chances must render: \(binaryStrings)")

        let binaryAxStrings = try renderAndCapture(binary, fileName: "13771-binary-yes-no-ax5-390.png", dynamicType: .accessibility5)
        let binaryAxJoined = binaryAxStrings.joined(separator: " | ")
        XCTAssertTrue(binaryAxJoined.contains("No") && binaryAxJoined.contains("Yes"), "Both AX5 binary sides must render: \(binaryAxStrings)")
        XCTAssertTrue(binaryAxJoined.contains("73%") && binaryAxJoined.contains("27%"), "Both AX5 binary chances must render: \(binaryAxStrings)")

        let manyOption = try decodeMarket(#"""
        {
          "id": 997104,
          "name": "2028 Pacific Cup Sailing Champion",
          "sport": "other",
          "sport_name": "Sailing",
          "market_type": "winner",
          "status": "open",
          "outcome_count": 4,
          "top_outcomes": [
            {"id": 9971041, "name": "Silver Tern", "probability": 0.42, "rank": 1},
            {"id": 9971042, "name": "Harbor Fox", "probability": 0.28, "rank": 2},
            {"id": 9971043, "name": "North Gale", "probability": 0.18, "rank": 3},
            {"id": 9971044, "name": "Bay Wren", "probability": 0.12, "rank": 4}
          ]
        }
        """#)
        let manyStrings = try renderAndCapture(manyOption, fileName: "13771-many-option-390.png")
        let manyJoined = manyStrings.joined(separator: " | ")
        XCTAssertTrue(manyJoined.contains("Silver Tern") && manyJoined.contains("Harbor Fox") && manyJoined.contains("North Gale"), "Top 3 many-option names must render: \(manyStrings)")
        XCTAssertTrue(manyJoined.contains("42%") && manyJoined.contains("28%") && manyJoined.contains("18%"), "Top 3 many-option chances must render: \(manyStrings)")

        let ladder = try decodeMarket(#"""
        {
          "id": 997105,
          "name": "Portland Winter Storms Before April",
          "sport": "climate",
          "sport_name": "Weather",
          "market_type": "threshold",
          "mutually_exclusive": false,
          "status": "open",
          "outcome_count": 4,
          "top_outcomes": [
            {"id": 9971051, "name": "3 or more", "probability": 0.78, "rank": 1, "sort_key": 3},
            {"id": 9971052, "name": "5 or more", "probability": 0.41, "rank": 2, "sort_key": 5},
            {"id": 9971053, "name": "8 or more", "probability": 0.14, "rank": 3, "sort_key": 8},
            {"id": 9971054, "name": "10 or more", "probability": 0.04, "rank": 4, "sort_key": 10}
          ]
        }
        """#)
        let ladderStrings = try renderAndCapture(ladder, fileName: "13771-ladder-rung-390.png")
        let ladderJoined = ladderStrings.joined(separator: " | ")
        XCTAssertTrue(ladderJoined.contains("3 or more") && ladderJoined.contains("5 or more") && ladderJoined.contains("8 or more"), "Top 3 ladder rungs must render: \(ladderStrings)")
        XCTAssertTrue(ladderJoined.contains("78%") && ladderJoined.contains("41%") && ladderJoined.contains("14%"), "Top 3 ladder chances must render: \(ladderStrings)")

        let twoLineThreeRows = try decodeMarket(#"""
        {
          "id": 997106,
          "name": "Will the coastal ferry dock renovation finish before November 2027?",
          "sport": "politics",
          "sport_name": "Civic",
          "market_type": "winner",
          "status": "open",
          "outcome_count": 5,
          "top_outcomes": [
            {"id": 9971061, "name": "Summer Finish", "probability": 0.45, "rank": 1},
            {"id": 9971062, "name": "Autumn Finish", "probability": 0.35, "rank": 2},
            {"id": 9971063, "name": "Winter Delay", "probability": 0.20, "rank": 3}
          ]
        }
        """#)
        _ = try renderAndCapture(twoLineThreeRows, fileName: "13771-two-line-three-rows-390.png")
        _ = try renderAndCapture(twoLineThreeRows, fileName: "13771-two-line-three-rows-ax5-390.png", dynamicType: .accessibility5)

        let oneLineTwoRows = try decodeMarket(#"""
        {
          "id": 997107,
          "name": "Harbor Bridge Lights Complete",
          "sport": "other",
          "sport_name": "Civic",
          "market_type": "binary",
          "status": "open",
          "outcome_count": 2,
          "top_outcomes": [
            {"id": 9971071, "name": "Yes", "probability": 0.64, "rank": 1},
            {"id": 9971072, "name": "No", "probability": 0.36, "rank": 2}
          ]
        }
        """#)
        _ = try renderAndCapture(oneLineTwoRows, fileName: "13771-one-line-two-rows-390.png")

        let settled = try decodeMarket(#"""
        {
          "id": 997108,
          "name": "2027 Regional Rail Punctuality Leader",
          "sport": "other",
          "sport_name": "Civic",
          "market_type": "winner",
          "status": "settled",
          "winner": "Blue Line",
          "outcome_count": 4,
          "top_outcomes": [
            {"id": 9971081, "name": "Blue Line", "probability": 1.0, "rank": 1}
          ]
        }
        """#)
        let settledStrings = try renderAndCapture(settled, fileName: "13771-settled-390.png")
        let settledJoined = settledStrings.joined(separator: " | ")
        XCTAssertTrue(settledJoined.contains("Blue Line") && settledJoined.contains(OutcomeVerdict.won.label), "Settled 390pt card missing winner or Won: \(settledStrings)")

        let settledAxStrings = try renderAndCapture(settled, fileName: "13771-settled-ax5-390.png", dynamicType: .accessibility5)
        let settledAxJoined = settledAxStrings.joined(separator: " | ")
        XCTAssertTrue(settledAxJoined.contains("Blue Line") && settledAxJoined.contains(OutcomeVerdict.won.label), "Settled AX5 card missing winner or Won: \(settledAxStrings)")
    }

    func testPinnedMarketFitsSlotHeightAcrossAllDynamicTypeSizes() throws {
        let suite = "PinnedMarketWholeCard13771.Fit.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        let pinManager = PinManager(defaults: defaults)
        let threeRowMarket = try decodeMarket(#"""
        {
          "id": 997109,
          "name": "Will the coastal ferry dock renovation finish before November 2027?",
          "sport": "politics",
          "sport_name": "Civic",
          "market_type": "winner",
          "status": "open",
          "outcome_count": 5,
          "top_outcomes": [
            {"id": 9971091, "name": "Summer Finish", "probability": 0.45, "rank": 1},
            {"id": 9971092, "name": "Autumn Finish", "probability": 0.35, "rank": 2},
            {"id": 9971093, "name": "Winter Delay", "probability": 0.20, "rank": 3}
          ]
        }
        """#)
        let pin = SavedPin(type: "future", value: threeRowMarket.id)

        for size in DynamicTypeSize.allCases {
            let host = UIHostingController(
                rootView: MyStuffPinnedSlotCard14337(
                    pin: pin,
                    state: .market(threeRowMarket),
                    cardSurface: Color.cardBackgroundDark,
                    cardBorder: Color.gray.opacity(0.2),
                    onOpenEvent: { _ in },
                    onOpenMarket: { _ in },
                    onRetry: {},
                    onRemove: {},
                    applyFixedSlotHeight: false
                )
                .environmentObject(pinManager)
                .environment(\.dynamicTypeSize, size)
            )
            let intrinsic = host.sizeThatFits(in: CGSize(width: 358, height: 2_500)).height
            let reserved = MyStuffPinnedSlotLayout14337.slotHeight(for: pin, dynamicTypeSize: size)
            XCTAssertGreaterThan(intrinsic, 0)
            XCTAssertLessThanOrEqual(intrinsic, reserved, "Pinned card height exceeded slotHeight at \(size) (intrinsic=\(intrinsic), reserved=\(reserved))")
            XCTAssertLessThanOrEqual(reserved - intrinsic, 8.0, "Spare room under tallest pinned card must be <= 8 pt at \(size) (intrinsic=\(intrinsic), reserved=\(reserved))")
        }
    }
    #endif
}
