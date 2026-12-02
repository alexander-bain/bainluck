import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #14193 (Part 1) — A vertical drag starting on a Discover set card must
/// never open it on touch-up; set cards use `.onTapGesture` gated by
/// `DiscoverSwipeTapGuard13668` across both horizontal swipes and vertical drags.
@MainActor
final class DiscoverRoundupVerticalDrag14193Tests: XCTestCase {

    // MARK: - Vertical drag & scroll parent guard state machine

    func testVerticalDragSuppressionAndParentScrollGuardLifecycle() {
        var now = Date(timeIntervalSince1970: 1_700_000_000)
        let scrollGuard = DiscoverSwipeTapGuard13668(
            cancelCooldown: 0.25,
            commitCooldown: 0.50,
            clock: { now }
        )
        let cardGuard = DiscoverSwipeTapGuard13668(
            cancelCooldown: 0.25,
            commitCooldown: 0.50,
            clock: { now }
        )
        cardGuard.setParent(scrollGuard)

        XCTAssertTrue(cardGuard.allowsTap(), "Taps start enabled before any drag")

        // 1. Direct vertical drag on card
        cardGuard.beginVerticalDrag()
        XCTAssertFalse(cardGuard.allowsTap(), "Taps must stay suppressed during a vertical drag")

        cardGuard.endVerticalDrag()
        XCTAssertFalse(cardGuard.allowsTap(), "Touch-up immediately after vertical drag must remain suppressed")

        now = now.addingTimeInterval(0.24)
        XCTAssertFalse(cardGuard.allowsTap(), "Taps inside cooldown after vertical drag stay suppressed")

        now = now.addingTimeInterval(0.02)
        XCTAssertTrue(cardGuard.allowsTap(), "Taps re-enable once vertical drag cooldown expires")

        // 2. Parent ScrollView phase interaction suppresses child card taps
        scrollGuard.beginVerticalDrag()
        XCTAssertFalse(cardGuard.allowsTap(), "Child card tap guard must respect parent ScrollView interaction")

        scrollGuard.endVerticalDrag()
        XCTAssertFalse(cardGuard.allowsTap(), "Parent ScrollView lift keeps brief cooldown on child cards")

        now = now.addingTimeInterval(0.26)
        XCTAssertTrue(cardGuard.allowsTap(), "Child card taps resume once parent ScrollView cooldown clears")

        // 3. Cancel clears both horizontal and vertical flags immediately
        cardGuard.beginHorizontalDrag()
        cardGuard.beginVerticalDrag()
        XCTAssertFalse(cardGuard.allowsTap())
        cardGuard.cancel()
        XCTAssertTrue(cardGuard.allowsTap(), "cancel() must clear active horizontal and vertical drag flags")
    }

    // MARK: - Source invariants

    private func iosFile(_ relPath: String) throws -> String {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck")
            .appendingPathComponent(relPath)
        return try String(contentsOf: url, encoding: .utf8)
    }

    func testSetCardsUseGuardedTapGestureNotWholeCardButtons() throws {
        let roundupSource = try iosFile("Components/DiscoverRoundupCardView.swift")
        XCTAssertTrue(
            roundupSource.contains("@Environment(\\.discoverSwipeTapGuard13668) private var tapGuard"),
            "DiscoverRoundupCardView must read discoverSwipeTapGuard13668"
        )
        XCTAssertTrue(
            roundupSource.contains("guard tapGuard?.allowsTap() != false else { return }"),
            "DiscoverRoundupCardView must gate onOpenCollection behind tapGuard?.allowsTap()"
        )
        XCTAssertTrue(
            roundupSource.contains(".accessibilityIdentifier(\"discover.roundup.card.\\(ref.slug)\")"),
            "DiscoverRoundupCardView must expose discover.roundup.card.<slug> for UI regression checks"
        )
        XCTAssertFalse(
            roundupSource.contains("Button {"),
            "DiscoverRoundupCardView must not wrap the card in a whole-card SwiftUI Button (#14193)"
        )

        let machinerySource = try iosFile("Components/GroupingMachineryViews12288.swift")
        XCTAssertEqual(
            machinerySource.components(separatedBy: "@Environment(\\.discoverSwipeTapGuard13668) private var tapGuard").count - 1,
            2,
            "MachineryDiscoverEntryCardView and MachineryDiscoverCardView must both read discoverSwipeTapGuard13668"
        )
        XCTAssertEqual(
            machinerySource.components(separatedBy: "guard tapGuard?.allowsTap() != false else { return }").count - 1,
            2,
            "MachineryDiscoverEntryCardView.openSectionsPill and MachineryDiscoverCardView must both gate taps via tapGuard"
        )
        let entryRange = try XCTUnwrap(machinerySource.range(of: "struct MachineryDiscoverEntryCardView: View"))
        let entryAndCardSection = String(machinerySource[entryRange.lowerBound...])
        let nextSectionRange = entryAndCardSection.range(of: "private func cardHeroImage") ?? entryAndCardSection.endIndex..<entryAndCardSection.endIndex
        let relevantMachinery = String(entryAndCardSection[..<nextSectionRange.lowerBound])
        XCTAssertFalse(
            relevantMachinery.contains("Button {\n                    onOpenContainer(")
            || relevantMachinery.contains("Button {\n                onOpenContainer("),
            "Discover machinery set cards must not wrap the card or pill in Button { onOpenContainer(...) } (#14193)"
        )

        let collectionSource = try iosFile("Components/DiscoverCollectionCard.swift")
        XCTAssertTrue(
            collectionSource.contains("@Environment(\\.discoverSwipeTapGuard13668) private var tapGuard")
            && collectionSource.contains("guard tapGuard?.allowsTap() != false else { return }"),
            "DiscoverCollectionCard must gate .onTapGesture behind discoverSwipeTapGuard13668"
        )

        let discoverSource = try iosFile("Views/DiscoverView.swift")
        XCTAssertTrue(discoverSource.contains("feedScrollTapGuard"), "DiscoverView must own feedScrollTapGuard")
        XCTAssertTrue(discoverSource.contains("DiscoverFeedScrollPhaseGuardModifier14193"))
        XCTAssertTrue(discoverSource.contains(".environment(\\.discoverFeedScrollTapGuard14193, feedScrollTapGuard)"))
        XCTAssertTrue(discoverSource.contains("@GestureState private var isDragGestureActive = false"))
        XCTAssertTrue(discoverSource.contains("activeTapGuard.beginVerticalDrag()"))
        XCTAssertTrue(discoverSource.contains("activeTapGuard.endVerticalDrag()"))
    }

    // MARK: - Hosted 390pt roundup set card render & tap guard check

    func testHostedRoundupSetCardRendersAndSuppressesTapDuringVerticalDrag() async throws {
        let fixedNow = Date(timeIntervalSince1970: 1_764_500_000)
        let contract = FeedRoundupContract(
            kicker: "OSCARS 2027",
            subtitle: "Best Picture races",
            completeGroup: true,
            footer: "3 markets",
            order: "probability",
            rows: [
                FeedRoundupRow(marketId: 101, label: "The Odyssey", probability: 0.42, renderedPercent: 42, sourceMark: nil),
                FeedRoundupRow(marketId: 102, label: "Dune: Messiah", probability: 0.24, renderedPercent: 24, sourceMark: nil),
                FeedRoundupRow(marketId: 103, label: "You Can See Everything", probability: 0.14, renderedPercent: 14, sourceMark: nil),
            ]
        )
        let model = try XCTUnwrap(
            DiscoverRoundupCardModel.build(
                title: "Who leads the 2027 Oscars?",
                contract: contract,
                now: fixedNow
            )
        )
        let ref = try XCTUnwrap(
            FeedThemeCollectionRef(
                slug: "oscars-2027",
                name: "Oscars 2027",
                revision: 1,
                collectionCount: 18
            )
        )

        var now = fixedNow
        let tapGuard = DiscoverSwipeTapGuard13668(clock: { now })
        tapGuard.beginVerticalDrag()
        tapGuard.endVerticalDrag()

        var openedCount = 0
        let openHandler: (FeedThemeCollectionRef) -> Void = { _ in
            guard tapGuard.allowsTap() else { return }
            openedCount += 1
        }
        openHandler(ref)
        XCTAssertEqual(openedCount, 0, "Vertical drag touch-up must not open set card")

        now = now.addingTimeInterval(0.30)
        openHandler(ref)
        XCTAssertEqual(openedCount, 1, "Tap after vertical-drag cooldown opens set card")

        for typeSize in [DynamicTypeSize.large, .accessibility5] {
            let card = DiscoverRoundupCardView(
                model: model,
                collectionRef: ref,
                now: fixedNow,
                onOpenCollection: { _ in }
            )
            .environment(\.discoverSwipeTapGuard13668, tapGuard)
            .padding(16)
            .background(Color.white)

            let image = renderHosted(card, width: 390, typeSize: typeSize)
            let ocr = try recognizeText(image)
            XCTAssertTrue(
                ocr.contains("Oscars"),
                "Hosted roundup card at \(typeSize) should draw title; saw: \(ocr)"
            )
            XCTAssertTrue(
                ocr.contains("The Odyssey"),
                "Hosted roundup card at \(typeSize) should draw contenders; saw: \(ocr)"
            )
        }
    }

    private func renderHosted<V: View>(_ view: V, width: CGFloat, typeSize: DynamicTypeSize) -> UIImage {
        let host = hostForMeasurement(view, at: typeSize)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        let targetSize = CGSize(width: width, height: 1200)
        let fitted = host.sizeThatFits(in: targetSize)
        let bounds = CGRect(x: 0, y: 0, width: width, height: max(220, fitted.height))
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        host.view.frame = bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
    }

    private func recognizeText(_ image: UIImage) throws -> String {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: XCTUnwrap(image.cgImage)).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
    }
}
