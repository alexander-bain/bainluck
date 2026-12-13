import Combine
import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class BrowseHoldStill14341Tests: XCTestCase {

    private final class DelayedDiscoveryService14341: ContainerDiscoveryLoading {
        let delayNanoseconds: UInt64
        let nflResponse: ContainerDiscoveryResponse

        init(delayMs: UInt64, nflResponse: ContainerDiscoveryResponse) {
            self.delayNanoseconds = delayMs * 1_000_000
            self.nflResponse = nflResponse
        }

        func load(_ request: ContainerDiscoveryRequest) async throws -> ContainerDiscoveryResponse {
            if delayNanoseconds > 0 {
                try? await Task.sleep(nanoseconds: delayNanoseconds)
            }
            if request.league == .nfl { return nflResponse }
            let dec = JSONDecoder()
            dec.keyDecodingStrategy = .convertFromSnakeCase
            return try dec.decode(ContainerDiscoveryResponse.self, from: Data(#"{"collections":[]}"#.utf8))
        }
    }

    private final class DelayedPublicSetsService14341: BrowsePublicSetsLoading {
        let delayNanoseconds: UInt64
        let sets: [BrowsePublicSet402A]

        init(delayMs: UInt64, sets: [BrowsePublicSet402A]) {
            self.delayNanoseconds = delayMs * 1_000_000
            self.sets = sets
        }

        func loadPublicSets() async throws -> [BrowsePublicSet402A] {
            if delayNanoseconds > 0 {
                try? await Task.sleep(nanoseconds: delayNanoseconds)
            }
            return sets
        }
    }

    private enum MockLoadError14341: Error {
        case failed
    }

    private actor AsyncGate14341 {
        private var released = false
        private var waiters: [CheckedContinuation<Void, Never>] = []

        func wait() async {
            if released { return }
            await withCheckedContinuation { cont in
                waiters.append(cont)
            }
        }

        func release() {
            released = true
            for cont in waiters { cont.resume() }
            waiters.removeAll()
        }
    }

    private final class FailingDiscoveryService14341: ContainerDiscoveryLoading {
        let delayNanoseconds: UInt64
        let gate: AsyncGate14341?

        init(delayMs: UInt64, gate: AsyncGate14341? = nil) {
            self.delayNanoseconds = delayMs * 1_000_000
            self.gate = gate
        }

        func load(_ request: ContainerDiscoveryRequest) async throws -> ContainerDiscoveryResponse {
            if let gate {
                await gate.wait()
            }
            if delayNanoseconds > 0 {
                try? await Task.sleep(nanoseconds: delayNanoseconds)
            }
            throw MockLoadError14341.failed
        }
    }

    private final class ControllablePublicSetsService14341: BrowsePublicSetsLoading {
        let delayNanoseconds: UInt64
        let sets: [BrowsePublicSet402A]
        var shouldThrow: Bool
        let gate: AsyncGate14341?

        init(delayMs: UInt64, sets: [BrowsePublicSet402A], shouldThrow: Bool = false, gate: AsyncGate14341? = nil) {
            self.delayNanoseconds = delayMs * 1_000_000
            self.sets = sets
            self.shouldThrow = shouldThrow
            self.gate = gate
        }

        func loadPublicSets() async throws -> [BrowsePublicSet402A] {
            if let gate {
                await gate.wait()
            }
            if delayNanoseconds > 0 {
                try? await Task.sleep(nanoseconds: delayNanoseconds)
            }
            if shouldThrow {
                throw MockLoadError14341.failed
            }
            return sets
        }
    }

    private final class RefreshTrigger14341: ObservableObject {
        @Published var nonce = 0
    }

    private struct RefreshableCollectionsHost14341: View {
        let discoveryService: any ContainerDiscoveryLoading
        let publicSetsService: any BrowsePublicSetsLoading
        @ObservedObject var trigger: RefreshTrigger14341

        var body: some View {
            NavigationStack {
                VStack(alignment: .leading, spacing: 16) {
                    BrowseCollectionsView(
                        service: discoveryService,
                        publicSetsService: publicSetsService,
                        refreshNonce: trigger.nonce
                    )
                    Text("CATEGORIES")
                        .font(.caption.weight(.bold))
                }
                .frame(maxWidth: .infinity, alignment: .topLeading)
            }
        }
    }

    private final class TraitContainer14341: UIViewController {
        let child: UIViewController
        let traits: UITraitCollection

        init(child: UIViewController, traits: UITraitCollection) {
            self.child = child
            self.traits = traits
            super.init(nibName: nil, bundle: nil)
        }

        required init?(coder: NSCoder) { fatalError("unused") }

        override func viewDidLoad() {
            super.viewDidLoad()
            addChild(child)
            child.view.frame = view.bounds
            child.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            view.addSubview(child.view)
            child.didMove(toParent: self)
            setOverrideTraitCollection(traits, forChild: child)
        }
    }

    private struct TextObservation14341 {
        let text: String
        let topPt: CGFloat
    }

    private var sixSetsWithTwoLineTitle: [BrowsePublicSet402A] {
        [
            BrowsePublicSet402A(
                slug: "machinery-chess-milestones-and-curiosities",
                title: "World Chess & Grandmaster Races",
                subtitle: "Chess · 4 markets",
                imageURL: nil
            ),
            BrowsePublicSet402A(
                slug: "machinery-next-james-bond",
                title: "The Next James Bond Film",
                subtitle: "James Bond · 6 markets",
                imageURL: nil
            ),
            BrowsePublicSet402A(
                slug: "machinery-climate-water-and-energy",
                title: "Water, Rain & Climate Shifts",
                subtitle: "Water & Climate · 4 markets",
                imageURL: nil
            ),
            BrowsePublicSet402A(
                slug: "machinery-oscars-best-actor-2027",
                title: "Oscars 2027 Best Actor",
                subtitle: "Oscars · 6 markets",
                imageURL: nil
            ),
            BrowsePublicSet402A(
                slug: "machinery-afc-west-duel",
                title: "AFC West Title Race",
                subtitle: "NFL Divisions · 4 markets",
                imageURL: nil
            ),
            BrowsePublicSet402A(
                slug: "machinery-ai-and-big-tech-race",
                title: "The AI & Big Tech Race",
                subtitle: "Business · 5 markets",
                imageURL: nil
            ),
        ]
    }

    private func decodeDiscovery(names: [String]) throws -> ContainerDiscoveryResponse {
        let items: [[String: Any]] = names.enumerated().map { idx, name in
            let week = 13 - idx
            let slug = "nfl-2026-week-\(week)"
            return [
                "type": "collection",
                "id": 100 + week,
                "slug": slug,
                "name": name,
                "text": name,
                "state": "published",
                "revision": 10,
                "edition": [
                    "kind": "nfl_week",
                    "league": "nfl",
                    "season": 2026,
                    "stage": "Regular Season",
                    "week": week,
                ],
                "status": "scheduled",
                "game_count": 13,
                "question_count": 2100,
                "matched_event_ids": [],
                "destination": [
                    "kind": "container",
                    "slug": slug,
                    "api": "/api/containers/\(slug)",
                ],
            ]
        }
        let data = try JSONSerialization.data(withJSONObject: ["collections": items])
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(ContainerDiscoveryResponse.self, from: data)
    }

    private func makeHostedBrowse(
        discoveryService: any ContainerDiscoveryLoading,
        publicSetsService: any BrowsePublicSetsLoading,
        dynamicTypeSize: DynamicTypeSize = .large,
        height: CGFloat = 1120
    ) -> (UIWindow, TraitContainer14341) {
        let width: CGFloat = 390
        let uiSize: UIContentSizeCategory = {
            switch dynamicTypeSize {
            case .xxxLarge: return .extraExtraExtraLarge
            case .accessibility3: return .accessibilityExtraLarge
            default: return .large
            }
        }()

        let view = LeaguesView(
            previewDiscoveryService: discoveryService,
            previewSets: [],
            preloadedSetImages: [:],
            previewPublicSetsService: publicSetsService
        )
        .frame(width: width, height: height, alignment: .topLeading)
        .background(Color(UIColor.systemGroupedBackground))
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)
        .environment(\.dynamicTypeSize, dynamicTypeSize)
        .environmentObject(NavigationCoordinator())
        .environmentObject(PinManager(defaults: .standard, allowLegacyGuestPins: false))
        .environmentObject(AuthManager(restoreOnInit: false))

        let host = hostForMeasurement(view, at: dynamicTypeSize)
        let traits = UITraitCollection(traitsFrom: [
            UITraitCollection(horizontalSizeClass: .compact),
            UITraitCollection(userInterfaceStyle: .light),
            UITraitCollection(preferredContentSizeCategory: uiSize),
        ])
        let container = TraitContainer14341(child: host, traits: traits)
        let frame = CGRect(x: 0, y: 0, width: width, height: height)
        container.view.frame = frame

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = container
        window.isHidden = false
        window.makeKeyAndVisible()
        container.view.setNeedsLayout()
        container.view.layoutIfNeeded()
        return (window, container)
    }

    private func snapshot(_ container: UIViewController, height: CGFloat = 1120) -> UIImage {
        container.view.setNeedsLayout()
        container.view.layoutIfNeeded()
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: CGSize(width: 390, height: height), format: fmt).image { _ in
            container.view.drawHierarchy(in: container.view.bounds, afterScreenUpdates: true)
        }
    }

    private func ocrObservations(_ image: UIImage, heightPt: CGFloat = 1120) throws -> [TextObservation14341] {
        guard let cg = image.cgImage else { return [] }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { obs in
            guard let text = obs.topCandidates(1).first?.string else { return nil }
            // Vision origin is bottom-left normalized [0,1].
            let topPt = (1.0 - obs.boundingBox.maxY) * heightPt
            return TextObservation14341(text: text, topPt: topPt)
        }
    }

    private func topY(containing needle: String, in observations: [TextObservation14341]) -> CGFloat? {
        observations.first { $0.text.localizedCaseInsensitiveContains(needle) }?.topPt
    }

    private func topY(exact needle: String, in observations: [TextObservation14341]) -> CGFloat? {
        observations.first {
            $0.text.trimmingCharacters(in: .whitespacesAndNewlines).caseInsensitiveCompare(needle) == .orderedSame
        }?.topPt
    }

    /// Asserts exact 0.0 px horizontal band equality between `before` and `after` (#15068).
    private func bandPixelsAreIdentical14341(
        _ before: UIImage,
        _ after: UIImage,
        topPt: CGFloat,
        bandHeightPt: CGFloat,
        canvasHeightPt: CGFloat
    ) -> Bool {
        guard let cgBefore = before.cgImage,
              let cgAfter = after.cgImage,
              cgBefore.width == cgAfter.width,
              cgBefore.height == cgAfter.height else {
            return false
        }
        let scale = CGFloat(cgBefore.height) / canvasHeightPt
        let y0 = max(0, Int((topPt * scale).rounded(.down)))
        let y1 = min(cgBefore.height, Int(((topPt + bandHeightPt) * scale).rounded(.down)))
        let rect = CGRect(x: 0, y: y0, width: cgBefore.width, height: max(1, y1 - y0))
        guard let cropBefore = cgBefore.cropping(to: rect),
              let cropAfter = cgAfter.cropping(to: rect),
              let dataBefore = UIImage(cgImage: cropBefore).pngData(),
              let dataAfter = UIImage(cgImage: cropAfter).pngData() else {
            return false
        }
        return dataBefore == dataAfter
    }

    private func assertBandPixelsStationary14341(
        _ before: UIImage,
        _ after: UIImage,
        topPt: CGFloat,
        bandHeightPt: CGFloat,
        canvasHeightPt: CGFloat,
        label: String,
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        XCTAssertTrue(
            bandPixelsAreIdentical14341(
                before,
                after,
                topPt: topPt,
                bandHeightPt: bandHeightPt,
                canvasHeightPt: canvasHeightPt
            ),
            "\(label) shifted in rendered pixels within band y=\(topPt)...\(topPt + bandHeightPt)pt",
            file: file,
            line: line
        )
    }

    func testColdOpenHoldsCategoriesAndLeaguesStillAtDefaultAndLargeText() async throws {
        let emptyDiscovery = try decodeDiscovery(names: [])
        for (size, tag, h) in [
            (DynamicTypeSize.large, "default", CGFloat(1120)),
            (DynamicTypeSize.xxxLarge, "xxxl", CGFloat(1400)),
        ] {
            let (window, container) = makeHostedBrowse(
                discoveryService: DelayedDiscoveryService14341(delayMs: 150, nflResponse: emptyDiscovery),
                publicSetsService: DelayedPublicSetsService14341(delayMs: 550, sets: sixSetsWithTwoLineTitle),
                dynamicTypeSize: size,
                height: h
            )
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }

            try? await Task.sleep(for: .milliseconds(60))
            let img0 = snapshot(container, height: h)
            let obs0 = try ocrObservations(img0, heightPt: h)
            let obs0Texts = obs0.map { $0.text }
            let catY0 = try XCTUnwrap(topY(exact: "CATEGORIES", in: obs0), "t=0 missing CATEGORIES [\(tag)] in \(obs0Texts)")
            let polY0 = try XCTUnwrap(topY(containing: "Politics", in: obs0), "t=0 missing Politics [\(tag)] in \(obs0Texts)")
            let leaguesY0 = try XCTUnwrap(topY(containing: "MAJOR US LEAGUES", in: obs0), "t=0 missing MAJOR US LEAGUES [\(tag)] in \(obs0Texts)")

            try? await Task.sleep(for: .milliseconds(1000))
            let img1 = snapshot(container, height: h)
            let obs1 = try ocrObservations(img1, heightPt: h)
            _ = try XCTUnwrap(topY(exact: "CATEGORIES", in: obs1), "t=1s missing CATEGORIES [\(tag)]")
            _ = try XCTUnwrap(topY(containing: "Politics", in: obs1), "t=1s missing Politics [\(tag)]")
            _ = try XCTUnwrap(topY(containing: "MAJOR US LEAGUES", in: obs1), "t=1s missing MAJOR US LEAGUES [\(tag)]")

            assertBandPixelsStationary14341(img0, img1, topPt: catY0 - 2, bandHeightPt: 18, canvasHeightPt: h, label: "CATEGORIES [\(tag)]")
            assertBandPixelsStationary14341(img0, img1, topPt: polY0 - 2, bandHeightPt: 20, canvasHeightPt: h, label: "Politics [\(tag)]")
            assertBandPixelsStationary14341(img0, img1, topPt: leaguesY0 - 2, bandHeightPt: 18, canvasHeightPt: h, label: "MAJOR US LEAGUES [\(tag)]")

            let text1 = obs1.map { $0.text }.joined(separator: " ")
            XCTAssertTrue(text1.contains("World Chess & Grandmaster Races"), "Missing 1st set [\(tag)]")
            XCTAssertTrue(text1.contains("See all sets"), "Missing See all sets [\(tag)]")

            if let outDir = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_14341_BROWSE_RENDER_DIR"]
                ?? ProcessInfo.processInfo.environment["BL_14341_BROWSE_RENDER_DIR"], !outDir.isEmpty {
                let dir = URL(fileURLWithPath: outDir, isDirectory: true)
                try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
                try XCTUnwrap(img0.pngData()).write(to: dir.appendingPathComponent("browse-after-t0-\(tag)-390.png"))
                try XCTUnwrap(img1.pngData()).write(to: dir.appendingPathComponent("browse-after-t1-\(tag)-390.png"))
            }
        }
    }

    func testDelayedDualReadNeverFlashesDiscoveryBeforePublicSetsAndKeepsAllSets() async throws {
        let twoNFL = try decodeDiscovery(names: [
            "NFL 2026 · Week 13",
            "NFL 2026 · Week 12",
        ])
        let (window, container) = makeHostedBrowse(
            discoveryService: DelayedDiscoveryService14341(delayMs: 120, nflResponse: twoNFL),
            publicSetsService: DelayedPublicSetsService14341(delayMs: 650, sets: sixSetsWithTwoLineTitle),
            dynamicTypeSize: .large
        )
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        try? await Task.sleep(for: .milliseconds(60))
        let obs0 = try ocrObservations(snapshot(container))
        let catY0 = try XCTUnwrap(topY(exact: "CATEGORIES", in: obs0))

        // Mid-flight after discovery resolved (120ms) but before publicSets resolved (650ms).
        try? await Task.sleep(for: .milliseconds(250))
        let obsMid = try ocrObservations(snapshot(container))
        let midText = obsMid.map(\.text).joined(separator: " ")
        XCTAssertFalse(midText.contains("Week 13"), "Discovery sets must wait for public sets rather than flashing and getting replaced: \(midText)")

        try? await Task.sleep(for: .milliseconds(700))
        let obsFinal = try ocrObservations(snapshot(container))
        let catYFinal = try XCTUnwrap(topY(exact: "CATEGORIES", in: obsFinal))
        XCTAssertLessThanOrEqual(abs(catYFinal - catY0), 1.0, "CATEGORIES shifted across delayed dual-read (\(catY0) -> \(catYFinal))")

        let finalText = obsFinal.map(\.text).joined(separator: " ")
        XCTAssertTrue(finalText.contains("World Chess & Grandmaster Races"))
        XCTAssertTrue(finalText.contains("See all sets"))

        let entries = ContainerDiscoveryRequest(league: .nfl, season: 2026).entries(in: twoNFL)
        let merged = BrowseCollectionsView.mergeSets(
            previewSets: [],
            publicSets: sixSetsWithTwoLineTitle,
            discoveryEntries: entries
        )
        XCTAssertEqual(merged.count, 8, "Both 6 public sets and 2 NFL discovery sets must remain available via See all sets")
        XCTAssertTrue(merged.contains { $0.slug == "nfl-2026-week-13" })
    }

    func testColdOpenWithFailedAndEmptyReadsReleasesPlaceholderHeight() async throws {
        let gate = AsyncGate14341()
        let (window, container) = makeHostedBrowse(
            discoveryService: FailingDiscoveryService14341(delayMs: 0, gate: gate),
            publicSetsService: ControllablePublicSetsService14341(delayMs: 0, sets: [], shouldThrow: true, gate: gate),
            dynamicTypeSize: .large,
            height: 1120
        )
        defer {
            Task { await gate.release() }
            window.isHidden = true
            window.rootViewController = nil
        }

        try? await Task.sleep(for: .milliseconds(80))
        let obs0 = try ocrObservations(snapshot(container, height: 1120), heightPt: 1120)
        let catY0 = try XCTUnwrap(topY(exact: "CATEGORIES", in: obs0), "Missing t=0 CATEGORIES")
        let polY0 = try XCTUnwrap(topY(containing: "Politics", in: obs0), "Missing t=0 Politics")

        await gate.release()
        try? await Task.sleep(for: .milliseconds(250))
        let obs1 = try ocrObservations(snapshot(container, height: 1120), heightPt: 1120)
        let catY1 = try XCTUnwrap(topY(exact: "CATEGORIES", in: obs1), "Missing t=1 CATEGORIES")
        let polY1 = try XCTUnwrap(topY(containing: "Politics", in: obs1), "Missing t=1 Politics")
        XCTAssertLessThan(catY1, catY0 - 150, "CATEGORIES must collapse placeholder space when both reads fail (\(catY0) -> \(catY1))")
        XCTAssertLessThan(polY1, polY0 - 150, "Politics must collapse placeholder space when both reads fail (\(polY0) -> \(polY1))")
    }

    func testFailedRefreshPreservesAlreadyDisplayedSets() async throws {
        let trigger = RefreshTrigger14341()
        let emptyDiscovery = try decodeDiscovery(names: [])
        let discovery = DelayedDiscoveryService14341(delayMs: 30, nflResponse: emptyDiscovery)
        let publicSets = ControllablePublicSetsService14341(delayMs: 30, sets: sixSetsWithTwoLineTitle, shouldThrow: false)

        let view = RefreshableCollectionsHost14341(
            discoveryService: discovery,
            publicSetsService: publicSets,
            trigger: trigger
        )
        .frame(width: 390, height: 920, alignment: .topLeading)
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)
        .environment(\.dynamicTypeSize, .large)

        let host = hostForMeasurement(view, at: .large)
        let traits = UITraitCollection(traitsFrom: [
            UITraitCollection(horizontalSizeClass: .compact),
            UITraitCollection(userInterfaceStyle: .light),
            UITraitCollection(preferredContentSizeCategory: .large),
        ])
        let container = TraitContainer14341(child: host, traits: traits)
        let frame = CGRect(x: 0, y: 0, width: 390, height: 920)
        container.view.frame = frame

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = container
        window.isHidden = false
        window.makeKeyAndVisible()
        container.view.setNeedsLayout()
        container.view.layoutIfNeeded()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        try? await Task.sleep(for: .milliseconds(250))
        let obsBefore = try ocrObservations(snapshot(container, height: 920), heightPt: 920)
        let textBefore = obsBefore.map(\.text).joined(separator: " ")
        XCTAssertTrue(textBefore.contains("World Chess & Grandmaster Races"), "Initial sets missing: \(textBefore)")
        let catYBefore = try XCTUnwrap(topY(exact: "CATEGORIES", in: obsBefore))

        publicSets.shouldThrow = true
        trigger.nonce += 1
        try? await Task.sleep(for: .milliseconds(250))

        let obsAfter = try ocrObservations(snapshot(container, height: 920), heightPt: 920)
        let textAfter = obsAfter.map(\.text).joined(separator: " ")
        XCTAssertTrue(textAfter.contains("World Chess & Grandmaster Races"), "Failed refresh wiped already-displayed sets: \(textAfter)")
        let catYAfter = try XCTUnwrap(topY(exact: "CATEGORIES", in: obsAfter))
        XCTAssertLessThanOrEqual(abs(catYAfter - catYBefore), 1.0, "CATEGORIES shifted after failed refresh (\(catYBefore) -> \(catYAfter))")
    }

    func testStationaryBandHelperDetectsTwoPointVerticalShift() {
        let size = CGSize(width: 100, height: 100)
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        let img0 = UIGraphicsImageRenderer(size: size, format: fmt).image { ctx in
            UIColor.white.setFill()
            ctx.fill(CGRect(origin: .zero, size: size))
            UIColor.black.setFill()
            ctx.fill(CGRect(x: 10, y: 40, width: 80, height: 10))
        }
        let imgSame = UIGraphicsImageRenderer(size: size, format: fmt).image { ctx in
            UIColor.white.setFill()
            ctx.fill(CGRect(origin: .zero, size: size))
            UIColor.black.setFill()
            ctx.fill(CGRect(x: 10, y: 40, width: 80, height: 10))
        }
        let imgShifted2Pt = UIGraphicsImageRenderer(size: size, format: fmt).image { ctx in
            UIColor.white.setFill()
            ctx.fill(CGRect(origin: .zero, size: size))
            UIColor.black.setFill()
            ctx.fill(CGRect(x: 10, y: 42, width: 80, height: 10))
        }
        XCTAssertTrue(bandPixelsAreIdentical14341(img0, imgSame, topPt: 38, bandHeightPt: 18, canvasHeightPt: 100))
        XCTAssertFalse(bandPixelsAreIdentical14341(img0, imgShifted2Pt, topPt: 38, bandHeightPt: 18, canvasHeightPt: 100))
    }
}
