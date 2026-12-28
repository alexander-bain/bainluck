import Foundation
import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #14193 (Part 2b) — Owner machinery preview cards (`discover.ownerMachineryPreview`)
/// in `DiscoverView` share the same swipe wrapper (`DiscoverGroupedSwipeContainer13668`),
/// bottom action bar (`DiscoverCardActionBar420D` via `.discoverCardLikeAction420D`),
/// tap guard (`DiscoverSwipeTapGuard13668`), session dismiss filtering, and `bundle`
/// feedback writes as the rest of Discover, while preserving `#13111` follow-up 2
/// (unpublished preview cards never offer Copy Link or Share).
@MainActor
final class DiscoverGroupedCardsSwipeAndActionBar14193Tests: XCTestCase {

    private func decodeEntry(_ json: String) throws -> MachineryPreviewEntry {
        let dec = JSONDecoder()
        return try dec.decode(MachineryPreviewEntry.self, from: Data(json.utf8))
    }

    private func politicsRaceJSON(slug: String = "2028-presidential-race", state: String? = "published") -> String {
        let containerBlock: String
        if let state {
            containerBlock = """
            ,
            "container": {
              "state": "\(state)",
              "slug": "\(slug)",
              "revision": 1001,
              "subtitle": "",
              "container": {
                "id": 1001,
                "kind": "roundup",
                "name": "2028 race",
                "slug": "\(slug)",
                "category": "politics",
                "status": "\(state)"
              },
              "children": [],
              "sections": [],
              "member_count": 3,
              "withheld": [],
              "withheld_count": 0,
              "assembled": true,
              "known_classes": []
            }
            """
        } else {
            containerBlock = ""
        }
        return """
        {
          "slug": "\(slug)",
          "definition": {
            "slug": "\(slug)",
            "name": "2028 race",
            "category": "politics",
            "kicker": "POLITICS · 2028 RACE",
            "footer": ""
          },
          "feed_item": {
            "data": {
              "roundup": {
                "machinery_card": {
                  "slug": "\(slug)",
                  "form_id": "contender_spotlight",
                  "kicker": "POLITICS · 2028 RACE",
                  "title": "Presidential Election Winner 2028 leads at 29%",
                  "subtitle": "Early front-runners in the 2028 White House market.",
                  "footer": "",
                  "scale_ordered": false,
                  "section_count": 2,
                  "item_count": 3,
                  "item_noun": "markets",
                  "destination_href": "/collections/\(slug)",
                  "rows": [
                    {"outcome_id": 1, "name": "J.D. Vance", "probability": 0.29, "rendered_percent": 29},
                    {"outcome_id": 2, "name": "Gavin Newsom", "probability": 0.21, "rendered_percent": 21},
                    {"outcome_id": 3, "name": "Marco Rubio", "probability": 0.14, "rendered_percent": 14}
                  ]
                }
              }
            }
          }
          \(containerBlock)
        }
        """
    }

    private func iosAppFile(_ relPath: String) throws -> String {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck")
            .appendingPathComponent(relPath)
        return try String(contentsOf: url, encoding: .utf8)
    }

    private func renderCard<V: View>(_ view: V, scheme: ColorScheme) -> UIImage {
        let width: CGFloat = 390
        let container = VStack(spacing: 0) {
            view
                .padding(.horizontal, 16)
                .padding(.vertical, 16)
        }
        .frame(width: width)
        .background(scheme == .dark ? Color.black : Color(UIColor.systemGroupedBackground))
        .environment(\.colorScheme, scheme)

        let host = hostForMeasurement(container, at: .large)
        host.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
        let fitting = host.sizeThatFits(in: CGSize(width: width, height: 1_200))
        let renderSize = CGSize(width: width, height: ceil(fitting.height))
        host.view.frame = CGRect(origin: .zero, size: renderSize)

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) }
            ?? UIWindow(frame: host.view.frame)
        window.frame = host.view.frame
        window.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        for _ in 0..<5 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(bounds: host.view.bounds, format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }
    }

    private func ocr(_ img: UIImage) throws -> [String] {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        try VNImageRequestHandler(cgImage: XCTUnwrap(img.cgImage), options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }

    // MARK: - 1. Filtering, Keys, Share Gate, and Category Resolution

    func testVisibleMachineryPreviewEntriesDedupsServedAndFiltersActiveDismissals() throws {
        let race = try decodeEntry(politicsRaceJSON(slug: "2028-presidential-race", state: "published"))
        let served = try decodeEntry(politicsRaceJSON(slug: "served-set", state: "published"))
        let bareDismissed = try decodeEntry(politicsRaceJSON(slug: "bare-dismissed-set", state: "published"))
        let expiredDismissed = try decodeEntry(politicsRaceJSON(slug: "expired-set", state: "published"))
        let emptyCard = MachineryPreviewEntry(
            slug: "no-card",
            definition: MachineryPreviewDefinition(slug: "no-card", name: "No Card"),
            feedItem: nil,
            container: nil
        )

        let now: TimeInterval = 1_800_000_000
        let dismissTTL: TimeInterval = 14 * 24 * 3600
        let dismissedAt: [String: TimeInterval] = [
            DiscoverView.machineryPreviewDismissKey(slug: "2028-presidential-race"): now - 60,
            "bare-dismissed-set": now - 120,
            DiscoverView.machineryPreviewDismissKey(slug: "expired-set"): now - dismissTTL - 10,
        ]

        let visible = DiscoverView.visibleMachineryPreviewEntries(
            [race, served, bareDismissed, expiredDismissed, emptyCard],
            servedSlugs: ["served-set"],
            dismissedAt: dismissedAt,
            now: now
        )
        XCTAssertEqual(visible.map(\.slug), ["expired-set"])

        // When nothing is dismissed or served, the Politics entry remains visible.
        let visibleClean = DiscoverView.visibleMachineryPreviewEntries(
            [race, served],
            servedSlugs: ["served-set"],
            dismissedAt: [:],
            now: now
        )
        XCTAssertEqual(visibleClean.map(\.slug), ["2028-presidential-race"])
    }

    func testMachineryPreviewKeysShareGateAndCategoryResolution() throws {
        let slug = "2028-presidential-race"
        let collectionRef = FeedThemeCollectionRef(
            slug: slug,
            name: "2028 race",
            revision: 1,
            collectionCount: 2
        )
        XCTAssertEqual(
            DiscoverView.machineryPreviewLikeKey(slug: "  \(slug) "),
            DiscoverView.stableGroupLikeKey(
                title: "2028 race",
                items: [],
                kind: "roundup",
                theme: "politics",
                collectionRef: collectionRef
            )
        )
        XCTAssertEqual(
            DiscoverView.machineryPreviewDismissKey(slug: " \(slug) "),
            "bundle:\(slug)"
        )

        let publishedEntry = try decodeEntry(politicsRaceJSON(slug: slug, state: "published"))
        let publishedCard = try XCTUnwrap(publishedEntry.machineryCard)
        XCTAssertEqual(
            DiscoverView.machineryPreviewShareURL(entry: publishedEntry, card: publishedCard)?.absoluteString,
            "https://www.bainluck.com/containers/\(slug)?utm_source=share&utm_medium=native&utm_campaign=card&content_type=collection&item_id=\(slug)"
        )

        let unpublishedEntry = try decodeEntry(politicsRaceJSON(slug: "machinery-draft", state: "unpublished"))
        let unpublishedCard = try XCTUnwrap(unpublishedEntry.machineryCard)
        XCTAssertNil(DiscoverView.machineryPreviewShareURL(entry: unpublishedEntry, card: unpublishedCard))

        let nilContainerEntry = try decodeEntry(politicsRaceJSON(slug: "machinery-nocontainer", state: nil))
        let nilContainerCard = try XCTUnwrap(nilContainerEntry.machineryCard)
        XCTAssertNil(DiscoverView.machineryPreviewShareURL(entry: nilContainerEntry, card: nilContainerCard))

        XCTAssertEqual(DiscoverView.machineryPreviewCategory(for: publishedEntry), "politics")

        let kickerFallbackEntry = MachineryPreviewEntry(
            slug: "fallback",
            definition: MachineryPreviewDefinition(slug: "fallback", name: "Fallback", category: ""),
            feedItem: MachineryPreviewFeedItem(
                roundup: MachineryRoundupEnvelope(
                    machineryCard: MachineryCardContract(
                        slug: "fallback",
                        formId: .duelBar,
                        kicker: "Economics · Central Bank",
                        title: "Fed Move"
                    )
                )
            ),
            container: nil
        )
        XCTAssertEqual(DiscoverView.machineryPreviewCategory(for: kickerFallbackEntry), "economics")
    }

    // MARK: - 2. Source Invariants in DiscoverView

    func testEveryMachineryDiscoverEntryCardInDiscoverViewHasSwipeActionBarAndTapGuard() throws {
        let discoverSource = try iosAppFile("Views/DiscoverView.swift")
        let previewStart = try XCTUnwrap(discoverSource.range(of: "let unservedPreviewItems ="))
        let previewEnd = try XCTUnwrap(
            discoverSource.range(
                of: ".accessibilityIdentifier(\"discover.ownerMachineryPreview\")",
                range: previewStart.upperBound..<discoverSource.endIndex
            )
        )
        let previewBlock = String(discoverSource[previewStart.lowerBound..<previewEnd.upperBound])

        XCTAssertTrue(previewBlock.contains("Self.visibleMachineryPreviewEntries("))
        XCTAssertTrue(previewBlock.contains("machineryPreviewCard(entry: entry, card: card)"))
        XCTAssertFalse(
            previewBlock.contains("MachineryDiscoverEntryCardView("),
            "ownerMachineryPreview layout must render only via machineryPreviewCard(entry:card:), never bare"
        )

        let helperStart = try XCTUnwrap(discoverSource.range(of: "private func machineryPreviewCard("))
        let helperEnd = try XCTUnwrap(
            discoverSource.range(
                of: "private func toggleMachineryPreviewLike(",
                range: helperStart.upperBound..<discoverSource.endIndex
            )
        )
        let helperBlock = String(discoverSource[helperStart.lowerBound..<helperEnd.upperBound])

        XCTAssertTrue(helperBlock.contains("DiscoverGroupedSwipeContainer13668("))
        XCTAssertTrue(helperBlock.contains("MachineryDiscoverEntryCardView("))
        XCTAssertTrue(helperBlock.contains("guard tapGuard.allowsTap() else { return }"))
        XCTAssertEqual(
            helperBlock.components(separatedBy: "guard tapGuard.allowsTap() else { return }").count - 1,
            2,
            "machineryPreviewCard must guard both onOpenContainer and onOpenMarket callbacks"
        )
        XCTAssertTrue(
            helperBlock.contains(".environment(\\.discoverCardLikeAction420D, machineryPreviewLikeAction(entry: entry, card: card))")
        )
        XCTAssertTrue(helperBlock.contains(".contextMenu"))
        XCTAssertTrue(helperBlock.contains("discoverMachineryPreviewCardMenu(entry: entry, card: card)"))
        XCTAssertTrue(discoverSource.contains("itemType: \"bundle\""))
        XCTAssertTrue(discoverSource.contains("action: .likeUndo"))
        XCTAssertTrue(discoverSource.contains("action: .unlike"))
    }

    // MARK: - 3. Tap Guard During Horizontal & Vertical Drag

    func testMachineryCardTapGuardSuppressesOpenDuringHorizontalOrVerticalDrag() {
        var now = Date(timeIntervalSince1970: 1_800_000_000)
        let tapGuard = DiscoverSwipeTapGuard13668(
            cancelCooldown: 0.25,
            commitCooldown: 0.50,
            clock: { now }
        )

        var openedSlug: String?
        let attemptOpen: (String) -> Void = { slug in
            guard tapGuard.allowsTap() else { return }
            openedSlug = slug
        }

        // Horizontal swipe leaves card unopened during swipe + cooldown
        tapGuard.beginHorizontalDrag()
        attemptOpen("2028-presidential-race")
        XCTAssertNil(openedSlug)
        tapGuard.endHorizontalDrag(committed: true)
        attemptOpen("2028-presidential-race")
        XCTAssertNil(openedSlug)

        now = now.addingTimeInterval(0.55)

        // Vertical scroll drag leaves card unopened during drag + cooldown
        tapGuard.beginVerticalDrag()
        attemptOpen("2028-presidential-race")
        XCTAssertNil(openedSlug)
        tapGuard.endVerticalDrag()
        attemptOpen("2028-presidential-race")
        XCTAssertNil(openedSlug)

        now = now.addingTimeInterval(0.30)
        attemptOpen("2028-presidential-race")
        XCTAssertEqual(openedSlug, "2028-presidential-race")
    }

    // MARK: - 4. Hosted 390pt Light & Dark Render Check (Like + Share)

    func testMachineryDiscoverEntryCardRendersHeartAndShareAt390LightAndDark() throws {
        let entry = try decodeEntry(politicsRaceJSON(slug: "2028-presidential-race", state: "published"))
        let card = try XCTUnwrap(entry.machineryCard)
        let action = DiscoverCardLikeAction420D(
            itemKey: DiscoverView.machineryPreviewLikeKey(slug: card.slug),
            isLiked: false,
            pinType: nil,
            pinId: nil,
            shareURL: DiscoverView.machineryPreviewShareURL(entry: entry, card: card),
            shareTitle: card.title,
            shareMessage: card.title,
            onToggle: {},
            onShare: {}
        )
        let wrappedCard = MachineryDiscoverEntryCardView(
            card: card,
            pairedMetricSet: entry.pairedMetricSet,
            onOpenContainer: { _, _ in },
            onOpenMarket: { _ in }
        )
        .environment(\.discoverCardLikeAction420D, action)

        let lightImg = renderCard(wrappedCard, scheme: .light)
        let darkImg = renderCard(wrappedCard, scheme: .dark)

        for (label, img) in [("light-390", lightImg), ("dark-390", darkImg)] {
            let lines = try ocr(img)
            let joined = lines.joined(separator: " | ")
            XCTAssertFalse(
                lines.contains(where: { $0.contains("…") || $0.contains("...") }),
                "\(label) must not truncate card text: \(joined)"
            )
            XCTAssertTrue(joined.localizedCaseInsensitiveContains("POLITICS"), "\(label) missing kicker: \(joined)")
            XCTAssertTrue(joined.localizedCaseInsensitiveContains("Presidential Election Winner"), "\(label) missing title: \(joined)")
            XCTAssertTrue(joined.contains("29%"), "\(label) missing lead percent: \(joined)")
            XCTAssertTrue(lines.contains(where: { $0.trimmingCharacters(in: .whitespacesAndNewlines) == "Like" }), "\(label) missing Like heart control: \(joined)")
        }

        if let outDir = ProcessInfo.processInfo.environment["BUILDER_C_RENDER_DIR_14193_2B"], !outDir.isEmpty {
            let dirURL = URL(fileURLWithPath: outDir, isDirectory: true)
            try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
            try XCTUnwrap(lightImg.pngData()).write(to: dirURL.appendingPathComponent("14193-part2b-grouped-card-light-390.png"))
            try XCTUnwrap(darkImg.pngData()).write(to: dirURL.appendingPathComponent("14193-part2b-grouped-card-dark-390.png"))
        }
    }
}
