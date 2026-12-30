import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
#if canImport(Vision)
import Vision
#endif
import XCTest
@testable import Bain_Luck

/// `#14822 A8`: Audits every `#12619` Daily Game screen at `390pt`, `Light`, `.accessibility5`
/// across Easy (`side`), Medium (`four`), Hard (`chance`), Between Rounds (`stepComplete`),
/// Finished Result (`finished`), and Group Standings (`DailyGameGroupBoardCard12619`).
@MainActor
final class DailyGameLargestText14822A8Tests: XCTestCase {

    #if canImport(UIKit)
    override class func setUp() { super.setUp(); setAutomation(true) }
    override class func tearDown() { setAutomation(false); super.tearDown() }

    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }

    private func accessibilityChildren(of root: NSObject) -> [NSObject] {
        var children: [NSObject] = []
        if let elements = root.accessibilityElements as? [NSObject] { children += elements }
        let count = root.accessibilityElementCount()
        if count != NSNotFound, count > 0 {
            children += (0..<count).compactMap { root.accessibilityElement(at: $0) as? NSObject }
        }
        if let view = root as? UIView { children += view.subviews }
        if let vc = root as? UIViewController {
            children.append(vc.view)
            children += vc.children
        }
        return children
    }

    private func accessibilityElement(
        in root: NSObject,
        matchingLabel predicate: (String) -> Bool
    ) -> NSObject? {
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        while !queue.isEmpty {
            let current = queue.removeFirst()
            if let label = current.accessibilityLabel, predicate(label) {
                return current
            }
            for child in accessibilityChildren(of: current) {
                let id = ObjectIdentifier(child)
                if visited.insert(id).inserted {
                    queue.append(child)
                }
            }
        }
        return nil
    }
    #endif

    private func makeEditionJSON() -> String {
        """
        {
          "day": "2026-12-04",
          "today_day": "2026-12-04",
          "is_today": true,
          "edition_code": "7Q",
          "frozen_at": "2026-12-04T14:00:00Z",
          "pack": {
            "id": "2026-12-04",
            "code": "7Q",
            "asOf": "Fri Dec 4, 6:00 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Above or below 50%? Which is more likely? One tap each."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number. Closest wins."}
            ],
            "coinTaps": [0, 0, 0, 0, 1, 1, 0, 2, 2, 3, null, null, null, null, null],
            "topics": ["Odd stuff", "Sports", "Stars"],
            "cards": [
              {"id":"r1","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🌌","extras":["❄️","🧭"],"prompt":"Green aurora visible from downtown Portland tonight","short":"Portland aurora","context":"Solar kp forecast is modest tonight.","answer":18},
              {"id":"r2","kind":"versus","flavor":"versus","ours":true,"topic":"Odd stuff","emoji":"☄️","prompt":"Which is more likely?","short":"Comet vs trench dive","context":"Viewing window vs vessel schedule.","options":[{"label":"Comet seen without binoculars","short":"Comet","emoji":"🔭","percent":66},{"label":"Research sub reaches 10km","short":"Sub dive","emoji":"🌊","percent":29}]},
              {"id":"r3","kind":"side","flavor":"side","ours":false,"topic":"Stars","emoji":"🏛️","extras":["🖼️","🎟️"],"prompt":"Civic art wing opens on schedule in October","short":"Art wing opens","context":"Structural inspection completed.","answer":72},
              {"id":"r4","kind":"versus","flavor":"versus","ours":true,"topic":"Sports","emoji":"⛴️","prompt":"Which happens sooner?","short":"Ferry vs rail line","context":"Municipal transit milestones.","options":[{"label":"Electric harbor ferry launches","short":"Ferry","emoji":"⚡","percent":34},{"label":"Mountain tunnel rail opens","short":"Rail line","emoji":"🚆","percent":61}]},
              {"id":"r5","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🌉","extras":["🎨","🌤️"],"prompt":"North span repaint finishes ahead of winter","short":"Bridge repaint","context":"Crew progress is halfway.","answer":41},

              {"id":"r6","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛳","extras":["🏌️","🏆"],"prompt":"Championship favorite finishes inside top five","short":"Top five finish","context":"Opening round tee times set.","answer":28,"options":[12,28,45,68]},
              {"id":"r7","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"🌋","extras":["🛰️","🪨"],"prompt":"Seismic swarm stays below magnitude four","short":"Calm week","context":"Historical vent monitoring.","answer":54,"options":[8,19,39,54]},
              {"id":"r8","kind":"leader","flavor":"leader","ours":false,"topic":"Stars","emoji":"📚","prompt":"Pick the bestselling fiction imprint","short":"Book imprint","context":"Holiday pre-orders.","independent":false,"options":[{"label":"Oak Press","short":"Oak","emoji":"🌳","percent":44},{"label":"Pine House","short":"Pine","emoji":"🌲","percent":28},{"label":"Birch Books","short":"Birch","emoji":"🍃","percent":17},{"label":"Cedar Editions","short":"Cedar","emoji":"🪵","percent":11}]},
              {"id":"r9","kind":"four","flavor":"four","ours":false,"topic":"Odd stuff","emoji":"🧪","extras":["🔬","⚗️"],"prompt":"Battery pilot passes thousand-cycle target","short":"Cell test","context":"Bench trials mid-run.","answer":14,"options":[14,33,52,76]},
              {"id":"r10","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛷️","extras":["🏔️","🌨️"],"prompt":"Summit bowl opens by next weekend","short":"Bowl open","context":"Snowmaking overnight.","answer":48,"options":[16,29,48,63]},

              {"id":"r11","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏹","extras":["🎯","🥇"],"prompt":"Top seed holds overall cup lead through Friday","short":"Seed holds lead","context":"Two stages remaining.","answer":58,"roastHigh":"Way overconfident on the leader.","roastLow":"Underrating a clean lead."},
              {"id":"r12","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🚲","extras":["🛣️","🌱"],"prompt":"Bike-share trips top 500k next month","short":"Bike-share goal","context":"Mild autumn weather.","answer":44,"roastHigh":"Hard to hit in rainy weeks.","roastLow":"Ridership already beats last year."},
              {"id":"r13","kind":"chance","flavor":"straight","ours":false,"topic":"Stars","emoji":"🎻","extras":["🎼","🏛️"],"prompt":"Symphony hall sells out opening night","short":"Opening night","context":"Single-ticket sales start Monday.","answer":67,"roastHigh":"Nearly full before doors open.","roastLow":"Suburban subscriptions lag a bit."},
              {"id":"r14","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏄","extras":["🌊","☀️"],"prompt":"Break reaches 20 feet during swell alert","short":"Big swell","context":"Buoy readings climbing.","answer":73,"roastHigh":"Expecting a record wall of water.","roastLow":"Far calmer than the forecast."},
              {"id":"r15","kind":"chance","flavor":"straight","ours":false,"topic":"Odd stuff","emoji":"🪁","extras":["🌬️","🏖️"],"prompt":"Steady 18-knot breeze on festival Saturday","short":"Festival breeze","context":"Marine layer clearing at noon.","answer":49,"roastHigh":"Stronger winds than most years.","roastLow":"Calmer afternoon expected."}
            ]
          }
        }
        """
    }

    private func makeEdition() throws -> DailyGameEdition12619 {
        try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(makeEditionJSON().utf8))
    }

    private func makeIsolatedTracker() -> DailyGameReturnPing12619 {
        let suiteName = "DailyGameA8AX5.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
    }

    #if canImport(UIKit)
    private func renderOutDir() -> URL? {
        guard let dir = ProcessInfo.processInfo.environment["BL_A8_RENDER_DIR"]
            ?? ProcessInfo.processInfo.environment["TEST_RUNNER_BL_A8_RENDER_DIR"],
              !dir.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func firstScrollView(in root: UIView) -> UIScrollView? {
        if let sv = root as? UIScrollView { return sv }
        for sub in root.subviews {
            if let found = firstScrollView(in: sub) { return found }
        }
        return nil
    }

    private func captureResultObservations(
        _ view: some View,
        fileName: String? = nil,
        dynamicType: DynamicTypeSize = .accessibility5,
        width: CGFloat = 390,
        height: CGFloat = 2200,
        scrollFullContent: Bool = false,
        inspectAccessibility: ((UIViewController) -> Void)? = nil
    ) throws -> (UIImage, [String]) {
        // Keep the UIWindow height <= 2700pt (8100px at 3x) so Metal backing stores stay within 8192px.
        let windowHeight = min(height, 2600)
        let bounds = CGRect(x: 0, y: 0, width: width, height: windowHeight)
        let wrapped = view
            .frame(width: width, height: windowHeight, alignment: .top)
            .background(Color.white)
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)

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
        inspectAccessibility?(host)

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true

        let image: UIImage
        var axStrings: [String] = []
        var axSeen = Set<String>()
        func appendAXStrings() {
            for s in DailyGameAXTreeCall227.strings(in: host) where axSeen.insert(s).inserted {
                axStrings.append(s)
            }
        }
        appendAXStrings()
        if scrollFullContent, let sv = firstScrollView(in: host.view), sv.contentSize.height > bounds.height + 10 {
            let totalHeight = min(sv.contentSize.height + 24, 5200)
            var slices: [(CGFloat, UIImage)] = []
            var y: CGFloat = 0
            let overlap: CGFloat = 100
            while y < totalHeight - 1 {
                let maxOffset = max(0, sv.contentSize.height - sv.bounds.height)
                let clampedY = min(y, maxOffset)
                sv.setContentOffset(CGPoint(x: 0, y: clampedY), animated: false)
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.03))
                appendAXStrings()
                let slice = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                    _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
                }
                slices.append((clampedY, slice))
                if clampedY >= maxOffset { break }
                y += bounds.height - overlap
            }
            let stitchFmt = UIGraphicsImageRendererFormat()
            stitchFmt.scale = 1.5
            stitchFmt.opaque = true
            let fullSize = CGSize(width: width, height: (slices.last?.0 ?? 0) + bounds.height)
            image = UIGraphicsImageRenderer(size: fullSize, format: stitchFmt).image { ctx in
                UIColor.white.setFill()
                ctx.fill(CGRect(origin: .zero, size: fullSize))
                for (index, pair) in slices.enumerated() {
                    let (offsetY, slice) = pair
                    if index == 0 {
                        slice.draw(in: CGRect(x: 0, y: offsetY, width: width, height: bounds.height))
                    } else if let cgSlice = slice.cgImage {
                        let cropTopPt: CGFloat = 80
                        let scale = slice.scale
                        let cropRectPx = CGRect(
                            x: 0,
                            y: cropTopPt * scale,
                            width: CGFloat(cgSlice.width),
                            height: CGFloat(cgSlice.height) - cropTopPt * scale
                        )
                        if let cropped = cgSlice.cropping(to: cropRectPx) {
                            UIImage(cgImage: cropped, scale: scale, orientation: .up).draw(
                                in: CGRect(x: 0, y: offsetY + cropTopPt, width: width, height: bounds.height - cropTopPt)
                            )
                        }
                    }
                }
            }
        } else {
            image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
        }

        if let fileName, let outDir = renderOutDir(), let png = image.pngData() {
            try png.write(to: outDir.appendingPathComponent(fileName))
        }

        _ = try XCTUnwrap(image.cgImage)
        return (image, axStrings)
    }

    private func captureAX5<V: View>(
        _ view: V,
        fileName: String,
        width: CGFloat = 390,
        height: CGFloat = 1500,
        scrollFullContent: Bool = false
    ) throws -> (UIImage, [String]) {
        try captureResultObservations(
            view,
            fileName: fileName,
            dynamicType: .accessibility5,
            width: width,
            height: height,
            scrollFullContent: scrollFullContent
        )
    }

    func testExportsAllSixDailyGameScreensAt390ptLightAX5() async throws {
        let edition = try makeEdition()

        // 1. Play tab / Easy (`side`) card
        do {
            let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 0, phase: .playingCard, secondsRemaining: 12)
            let (img, lines) = try captureAX5(
                NavigationStack { DailyGameView12619(vm: vm) },
                fileName: "a8-1-easy.png",
                height: 2500
            )
            let joined = lines.joined(separator: " | ")
            XCTAssertTrue(joined.contains("Below 50%") && joined.contains("Above 50%"), "Easy card choices missing: \(joined)")
            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
            XCTAssertTrue(ellipses.isEmpty, "Unexpected ellipsis in Easy AX5: \(ellipses)")
        }

        // 2. Medium (`four`) card
        do {
            let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 5, answers: [0, 1, 0, 1, 1], phase: .playingCard, secondsRemaining: 12)
            let (img, lines) = try captureAX5(
                NavigationStack { DailyGameView12619(vm: vm) },
                fileName: "a8-2-medium.png",
                height: 2700
            )
            let joined = lines.joined(separator: " | ")
            XCTAssertTrue(joined.contains("12%") && joined.contains("68%"), "Medium card options missing: \(joined)")
            XCTAssertFalse(joined.contains("To- | day's") || joined.contains("to- | day"), "Hyphenated header/badge in Medium AX5: \(joined)")
            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
            XCTAssertTrue(ellipses.isEmpty, "Unexpected ellipsis in Medium AX5: \(ellipses)")
        }

        // 3. Hard (`chance` slider) card
        do {
            let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 10, answers: [0, 1, 0, 1, 1, 1, 0, 1, 0, 2], phase: .playingCard, secondsRemaining: 12)
            let (img, lines) = try captureAX5(
                NavigationStack { DailyGameView12619(vm: vm) },
                fileName: "a8-3-hard.png",
                height: 2700
            )
            let joined = lines.joined(separator: " | ")
            XCTAssertTrue(
                joined.contains("Slide to the") && joined.contains("Lock in") && joined.contains("50%"),
                "Hard card controls missing: \(joined)"
            )
            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
            XCTAssertTrue(ellipses.isEmpty, "Unexpected ellipsis in Hard AX5: \(ellipses)")
        }

        // 4. Between rounds (`stepComplete`)
        do {
            let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            vm.seedForTesting(edition, startAtIndex: 5, answers: [0, 1, 0, 1, 1], phase: .stepComplete(0))
            let (img, lines) = try captureAX5(
                NavigationStack { DailyGameView12619(vm: vm) },
                fileName: "a8-4-between-rounds.png",
                height: 2200
            )
            let joined = lines.joined(separator: " | ")
            XCTAssertTrue(joined.contains("Medium") || joined.contains("Start"), "Between-rounds content missing: \(joined)")
            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
            XCTAssertTrue(ellipses.isEmpty, "Unexpected ellipsis in Between-rounds AX5: \(ellipses)")
        }

        // 5. Result (`finished`)
        do {
            let suiteName = "DailyGameLargestText14822A8.Result.\(UUID().uuidString)"
            let defaults = UserDefaults(suiteName: suiteName)!
            defaults.removePersistentDomain(forName: suiteName)
            defer { defaults.removePersistentDomain(forName: suiteName) }

            let emptyGroup = DailyGameGroupBoardResponse12619(day: "2026-12-04", editionCode: "7Q", groupCode: "a8mockgrp", entries: [])
            let emptyPublic = DailyGamePublicBoardResponse12619(day: "2026-12-04", editionCode: "7Q", totalCount: 0, page: 1, pageSize: 20, totalPages: 1, entries: [], me: nil)
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in emptyGroup }, submitter: { _, _ in emptyGroup })
            await groupVM.load(groupCode: "a8mockgrp", day: "2026-12-04")
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in emptyPublic })
            await pubVM.load(day: "2026-12-04", page: 1, entryId: nil)
            let groupStore = DailyGameGroupStore12619(defaults: defaults)
            groupStore.saveBoardName("Sam")
            groupStore.saveKeptGroupCode("a8mockgrp")
            groupStore.recordSubmitted(groupCode: "a8mockgrp", dayPT: "2026-12-04", nickname: "Sam")
            let autoSender = DailyGameBoardAutoSenderCall211(
                store: groupStore,
                tracker: makeIsolatedTracker(),
                submitter: { _, _ in emptyGroup }
            )

            let vm = DailyGameViewModel12619(tracker: makeIsolatedTracker(), runClockLoop: false)
            let finishedAnswers = [0, 1, 0, 1, 1, 1, 0, 1, 0, 2, 64, 38, 70, 75, 80]
            vm.seedForTesting(edition, startAtIndex: 14, answers: finishedAnswers, phase: .finished, postResultAsk: .challenge)
            var scoreHeightAX5: CGFloat = 0
            var hasPureLuckAX5 = false
            let (img, lines) = try captureResultObservations(
                NavigationStack {
                    DailyGameView12619(
                        vm: vm,
                        isSignedIn: true,
                        playerName: "Sam",
                        groupCode: "a8mockgrp",
                        groupBoardVM: groupVM,
                        groupStore: groupStore,
                        publicBoardVM: pubVM,
                        boardAutoSender: autoSender
                    )
                },
                fileName: "a8-5-result.png",
                dynamicType: .accessibility5,
                height: 2200,
                scrollFullContent: true,
                inspectAccessibility: { host in
                    hasPureLuckAX5 = self.accessibilityElement(in: host, matchingLabel: { $0.contains("Pure Luck") }) != nil
                    if let el = self.accessibilityElement(in: host, matchingLabel: { $0.contains("128") && $0.contains("of 225") }) {
                        scoreHeightAX5 = el.accessibilityFrame.height
                    }
                }
            )
            _ = lines
            XCTAssertTrue(hasPureLuckAX5, "Finished coin comparison missing in accessibility tree")
            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
            XCTAssertTrue(ellipses.isEmpty, "Unexpected ellipsis in Finished AX5: \(ellipses)")

            // #14848 review: finished score scales with Dynamic Type and stays larger than the caption above it at AX5.
            var scoreHeightDefault: CGFloat = 0
            _ = try captureResultObservations(
                NavigationStack {
                    DailyGameView12619(
                        vm: vm,
                        isSignedIn: true,
                        playerName: "Sam",
                        groupCode: "a8mockgrp",
                        groupBoardVM: groupVM,
                        groupStore: groupStore,
                        publicBoardVM: pubVM,
                        boardAutoSender: autoSender
                    )
                },
                dynamicType: .large,
                height: 1200,
                scrollFullContent: false,
                inspectAccessibility: { host in
                    if let el = self.accessibilityElement(in: host, matchingLabel: { $0.contains("128") && $0.contains("of 225") }) {
                        scoreHeightDefault = el.accessibilityFrame.height
                    }
                }
            )
            XCTAssertGreaterThan(scoreHeightAX5, 0, "Missing finished score accessibility element at AX5")
            XCTAssertGreaterThan(scoreHeightDefault, 0, "Missing finished score accessibility element at large")
            XCTAssertGreaterThan(
                scoreHeightAX5,
                scoreHeightDefault * 1.25,
                "Finished score must scale up at AX5 (default pt \(scoreHeightDefault), AX5 pt \(scoreHeightAX5))"
            )
        }

        // 6. Group board (`DailyGameGroupBoardCard12619`)
        do {
            let board = DailyGameGroupBoardResponse12619(
                day: "2026-12-04",
                editionCode: "7Q",
                groupCode: "crew8f2a99",
                entries: [
                    DailyGameGroupBoardEntry12619(entryId: 1, nickname: "Sam", points: 175, totalTimeSeconds: 45),
                    DailyGameGroupBoardEntry12619(entryId: 2, nickname: "Quinn", points: 150, totalTimeSeconds: 60),
                    DailyGameGroupBoardEntry12619(entryId: 3, nickname: "Maya", points: 135, totalTimeSeconds: 72),
                ]
            )
            let fixedNow = Calendar.current.date(from: DateComponents(year: 2026, month: 12, day: 4, hour: 12, minute: 55))!
            let boardVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in board }, nowProvider: { fixedNow })
            await boardVM.load(groupCode: "crew8f2a99")
            let card = DailyGameGroupBoardCard12619(
                vm: boardVM,
                groupCode: "crew8f2a99",
                day: "2026-12-04",
                currentPlayerNickname: "Sam",
                addScoreTitle: "Add my score",
                onAddScore: {}
            )
            .padding(16)
            let (img, lines) = try captureAX5(
                card,
                fileName: "a8-6-group-board.png",
                height: 1100
            )
            let joined = lines.joined(separator: " | ")
            XCTAssertTrue(joined.contains("Your group") && joined.contains("You") && joined.contains("Quinn") && joined.contains("Maya"), "Group board entries missing: \(joined)")
            let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
            XCTAssertTrue(ellipses.isEmpty, "Unexpected ellipsis in Group Board AX5: \(ellipses)")
        }
    }

    func testGroupBoardUpdatedTimestampIsWholeAndOneLineAtAX5On390WidePhone() async throws {
        let board = DailyGameGroupBoardResponse12619(
            day: "2026-12-04",
            editionCode: "7Q",
            groupCode: "crew8f2a99",
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 1, nickname: "Sam", points: 175, totalTimeSeconds: 45),
                DailyGameGroupBoardEntry12619(entryId: 2, nickname: "Quinn", points: 150, totalTimeSeconds: 60),
                DailyGameGroupBoardEntry12619(entryId: 3, nickname: "Maya", points: 135, totalTimeSeconds: 72),
            ]
        )
        let fixedNow = Calendar.current.date(from: DateComponents(year: 2026, month: 12, day: 4, hour: 12, minute: 55))!
        let formatter = DateFormatter()
        formatter.dateStyle = .none
        formatter.timeStyle = .short
        let expectedTime = formatter.string(from: fixedNow)
            .replacingOccurrences(of: "\u{202F}", with: " ")
            .replacingOccurrences(of: "\u{00A0}", with: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let expectedTimestamp = "Updated \(expectedTime) \(clockZoneLabel(for: fixedNow))"

        let boardVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in board }, nowProvider: { fixedNow })
        await boardVM.load(groupCode: "crew8f2a99")
        let card = DailyGameGroupBoardCard12619(
            vm: boardVM,
            groupCode: "crew8f2a99",
            day: "2026-12-04",
            currentPlayerNickname: "Sam",
            addScoreTitle: "Add my score",
            onAddScore: {}
        )
        .padding(16)

        var baselineLineHeight: CGFloat = 0
        _ = try captureResultObservations(
            Text("Updated")
                .font(.caption)
                .lineLimit(1)
                .frame(width: 358, alignment: .leading),
            dynamicType: .accessibility5,
            width: 390,
            height: 300,
            inspectAccessibility: { host in
                baselineLineHeight = self.accessibilityElement(
                    in: host,
                    matchingLabel: { $0 == "Updated" }
                )?.accessibilityFrame.height ?? 0
            }
        )

        var refreshedFrame: CGRect = .zero
        var hostBounds: CGRect = .zero
        let (img, _) = try captureResultObservations(
            card,
            fileName: "15135-group-board-ax5-390.png",
            dynamicType: .accessibility5,
            width: 390,
            height: 1100,
            inspectAccessibility: { host in
                hostBounds = host.view.convert(host.view.bounds, to: nil)
                var queue: [NSObject] = [host]
                var visited: Set<ObjectIdentifier> = [ObjectIdentifier(host)]
                while !queue.isEmpty {
                    let cur = queue.removeFirst()
                    let ident = (cur as? UIAccessibilityIdentification)?.accessibilityIdentifier
                        ?? (cur.responds(to: NSSelectorFromString("accessibilityIdentifier"))
                            ? cur.value(forKey: "accessibilityIdentifier") as? String
                            : nil)
                    let label = cur.accessibilityLabel ?? ""
                    if ident == "dailyGame12619.groupBoard.refreshedAt" || label.hasPrefix("Updated ") {
                        refreshedFrame = cur.accessibilityFrame
                        break
                    }
                    for child in self.accessibilityChildren(of: cur) where visited.insert(ObjectIdentifier(child)).inserted {
                        queue.append(child)
                    }
                }
            }
        )

        let ellipses = try DailyGameAXTreeCall227.drawnEllipsisLines(in: img)
        XCTAssertTrue(ellipses.isEmpty, "Unexpected ellipsis on Group Board at AX5 390pt: \(ellipses)")

        #if canImport(Vision)
        let cg = try XCTUnwrap(img.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        let drawnLines = (req.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .map {
                $0.replacingOccurrences(of: "\u{202F}", with: " ")
                    .replacingOccurrences(of: "\u{00A0}", with: " ")
            }
        XCTAssertTrue(
            drawnLines.contains(where: { $0.contains(expectedTimestamp) && !$0.contains("…") && !$0.contains("...") }),
            "Expected whole single-line '\(expectedTimestamp)' in drawn image lines: \(drawnLines)"
        )
        #endif

        XCTAssertGreaterThan(baselineLineHeight, 0, "Expected non-zero baseline single-line caption height")
        XCTAssertGreaterThan(refreshedFrame.height, 0, "Missing refreshedAt accessibility frame")
        XCTAssertLessThanOrEqual(
            refreshedFrame.height,
            baselineLineHeight * 1.45,
            "Expected Updated timestamp to stay one line (height \(refreshedFrame.height) vs baseline \(baselineLineHeight))"
        )
        XCTAssertLessThanOrEqual(
            refreshedFrame.maxX,
            hostBounds.maxX + 1.0,
            "Expected Updated timestamp to fit within 390pt host width"
        )
    }
    #endif
}
