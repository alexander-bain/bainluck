import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

#if os(iOS)
private final class TraitOverrideContainer14227: UIViewController {
    private let child: UIViewController
    private let overrideTraits: UITraitCollection

    init(child: UIViewController, traits: UITraitCollection) {
        self.child = child
        self.overrideTraits = traits
        super.init(nibName: nil, bundle: nil)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    override func viewDidLoad() {
        super.viewDidLoad()
        addChild(child)
        child.view.frame = view.bounds
        child.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        child.view.backgroundColor = .clear
        view.addSubview(child.view)
        setOverrideTraitCollection(overrideTraits, forChild: child)
        child.didMove(toParent: self)
    }
}

private final class LoadSignal14227: @unchecked Sendable {
    var didStartLoad = false
}

private struct MockOscarsHubService14227: ContainerHubLoading {
    let response: ContainerHubResponse
    let pairedSets: [PairedMetricSet]
    var loadSignal: LoadSignal14227? = nil

    nonisolated func load(slug: String) async throws -> ContainerHubResponse {
        loadSignal?.didStartLoad = true
        return response
    }

    nonisolated func loadPairedMetrics(slug: String) async -> [PairedMetricSet] {
        pairedSets
    }
}

/// #14227 — The Oscars page leads with the Best Picture card under its heading
/// directly after the title and one-line subtitle, whether `children` is empty
/// (guest) or populated (owner collection rows), with collection rows following
/// after the category cards.
@MainActor
final class OscarsHubOrder14227Tests: XCTestCase {

    private let bestPictureSetJSON = #"""
    {
      "set_id": "oscars-2027-best-picture",
      "category": "entertainment",
      "kicker": "OSCARS 2027 · BEST PICTURE",
      "title": "The Odyssey leads Best Picture, with 7 films at 75%+ to be nominated",
      "subtitle": "99th Academy Awards · Top 10 most likely to be nominated",
      "stage_1_label": "Nominated",
      "stage_2_label": "Wins",
      "stage_1_settled_yes_label": "Nominated",
      "stage_1_settled_no_label": "Not nominated",
      "stage_1_settled": false,
      "stage_1_market": { "id": 5165726, "companion_polymarket_id": 27988771 },
      "stage_2_market": { "id": 6173044 },
      "entries": [
        {
          "subject_key": "film:the-odyssey-2026",
          "subject": "The Odyssey",
          "detail": "Christopher Nolan · Universal Pictures",
          "stage_1_market_id": 5165726,
          "stage_1_probability": 0.978,
          "stage_1_settled_state": null,
          "stage_2_market_id": 6173044,
          "stage_2_probability": 0.47
        },
        {
          "subject_key": "film:you-can-see-everything-2026",
          "subject": "You Can See Everything",
          "detail": "Nathan Fielder & Lance Oppenheim · Blow Out Productions",
          "stage_1_market_id": 5165726,
          "stage_1_probability": 0.865,
          "stage_1_settled_state": null,
          "stage_2_market_id": 6173044,
          "stage_2_probability": 0.205
        },
        {
          "subject_key": "film:the-black-ball-2026",
          "subject": "The Black Ball",
          "detail": "Javier Ambrossi & Javier Calvo · Movistar Plus",
          "stage_1_market_id": 5165726,
          "stage_1_probability": 0.945,
          "stage_1_settled_state": null,
          "stage_2_market_id": 6173044,
          "stage_2_probability": 0.115
        },
        {
          "subject_key": "film:dune-part-three-2026",
          "subject": "Dune: Part Three",
          "detail": "Denis Villeneuve · Legendary Pictures",
          "stage_1_market_id": 5165726,
          "stage_1_probability": 0.8225,
          "stage_1_settled_state": null,
          "stage_2_market_id": 6173044,
          "stage_2_probability": 0.085
        },
        {
          "subject_key": "film:wild-horse-nine-2026",
          "subject": "Wild Horse Nine",
          "detail": "Martin McDonagh · Searchlight Pictures",
          "stage_1_market_id": 5165726,
          "stage_1_probability": 0.9375,
          "stage_1_settled_state": null,
          "stage_2_market_id": 6173044,
          "stage_2_probability": 0.015
        }
      ]
    }
    """#

    private static let sampleChildrenPayload: [[String: Any]] = [
        [
            "id": 9001,
            "name": "Oscars 2027 · Nominations (383 markets)",
            "slug": "oscars-2027-nominations",
            "status": "scheduled",
            "publication_state": "published",
            "edition": NSNull(),
            "destination": [
                "kind": "container",
                "id": NSNull(),
                "slug": "oscars-2027-nominations",
                "web": "/collections/oscars-2027-nominations",
                "api": "/api/containers/oscars-2027-nominations",
            ],
        ],
        [
            "id": 9002,
            "name": "The Odyssey (32 markets)",
            "slug": "oscars-2027-the-odyssey",
            "status": "scheduled",
            "publication_state": "published",
            "edition": NSNull(),
            "destination": [
                "kind": "container",
                "id": NSNull(),
                "slug": "oscars-2027-the-odyssey",
                "web": "/collections/oscars-2027-the-odyssey",
                "api": "/api/containers/oscars-2027-the-odyssey",
            ],
        ],
        [
            "id": 9003,
            "name": "Dune: Part Three (26 markets)",
            "slug": "oscars-2027-dune-part-three",
            "status": "scheduled",
            "publication_state": "published",
            "edition": NSNull(),
            "destination": [
                "kind": "container",
                "id": NSNull(),
                "slug": "oscars-2027-dune-part-three",
                "web": "/collections/oscars-2027-dune-part-three",
                "api": "/api/containers/oscars-2027-dune-part-three",
            ],
        ],
        [
            "id": 9004,
            "name": "Project Hail Mary (19 markets)",
            "slug": "oscars-2027-project-hail-mary",
            "status": "scheduled",
            "publication_state": "published",
            "edition": NSNull(),
            "destination": [
                "kind": "container",
                "id": NSNull(),
                "slug": "oscars-2027-project-hail-mary",
                "web": "/collections/oscars-2027-project-hail-mary",
                "api": "/api/containers/oscars-2027-project-hail-mary",
            ],
        ],
    ]

    func testOscarsHubLeadsWithBestPictureCardWhetherOrNotChildrenAreReturnedLightAndDark390() async throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase

        let pairedSet = try decoder.decode(PairedMetricSet.self, from: Data(bestPictureSetJSON.utf8))
        let baseData = try fixtureData("live_oscars_2027_13417")

        let guestResponse = try decoder.decode(ContainerHubResponse.self, from: baseData)
        XCTAssertTrue(ContainerHubPresentation(response: guestResponse).children.isEmpty)

        var ownerJSON = try XCTUnwrap(JSONSerialization.jsonObject(with: baseData) as? [String: Any])
        ownerJSON["children"] = Self.sampleChildrenPayload
        let ownerData = try JSONSerialization.data(withJSONObject: ownerJSON)
        let ownerResponse = try decoder.decode(ContainerHubResponse.self, from: ownerData)
        XCTAssertEqual(ContainerHubPresentation(response: ownerResponse).children.count, 4)

        let schemes: [(String, ColorScheme)] = [("light", .light), ("dark", .dark)]

        // 1. Guest payload (`children: []`): opening viewport leads with Best Picture under heading.
        for (schemeName, scheme) in schemes {
            let signal = LoadSignal14227()
            let service = MockOscarsHubService14227(response: guestResponse, pairedSets: [pairedSet], loadSignal: signal)
            let opening = await captureHub(
                ContainerHubView(slug: "oscars-2027", displayName: "Oscars 2027", service: service),
                width: 390,
                height: 844,
                scheme: scheme,
                loadSignal: signal
            )
            let obs = try ocrObservations(opening)
            let joined = obs.map(\.text).joined(separator: "\n")
            let title = try requireObs(obs, contains: "Oscars 2027", context: "guest-\(schemeName)", allText: joined)
            let reason = try requireObs(obs, contains: "Nomination and win chances", context: "guest-\(schemeName)", allText: joined)
            let heading = try requireObs(obs, contains: "Nominated & Wins by Category", context: "guest-\(schemeName)", allText: joined)
            let lead = try requireObs(obs, contains: "The Odyssey leads Best Picture", context: "guest-\(schemeName)", allText: joined)
            XCTAssertLessThan(title.midY, reason.midY)
            XCTAssertLessThan(reason.midY, heading.midY)
            XCTAssertLessThan(heading.midY, lead.midY)
            XCTAssertFalse(joined.contains("383 markets"), "Guest payload must not render child rows")
            XCTAssertFalse(joined.contains("…"), "Found ellipsis in guest-\(schemeName):\n\(joined)")
        }

        // 2. Owner/discovered payload (`children` present): opening viewport still leads with Best Picture,
        // and the full tall render keeps all 4 collection rows cleanly positioned after the category card.
        for (schemeName, scheme) in schemes {
            let openSignal = LoadSignal14227()
            let openService = MockOscarsHubService14227(response: ownerResponse, pairedSets: [pairedSet], loadSignal: openSignal)
            let opening = await captureHub(
                ContainerHubView(slug: "oscars-2027", displayName: "Oscars 2027", service: openService),
                width: 390,
                height: 844,
                scheme: scheme,
                loadSignal: openSignal
            )
            let openObs = try ocrObservations(opening)
            let openText = openObs.map(\.text).joined(separator: "\n")
            let openTitle = try requireObs(openObs, contains: "Oscars 2027", context: "open-\(schemeName)", allText: openText)
            let openReason = try requireObs(openObs, contains: "Nomination and win chances", context: "open-\(schemeName)", allText: openText)
            let openHeading = try requireObs(openObs, contains: "Nominated & Wins by Category", context: "open-\(schemeName)", allText: openText)
            let openLead = try requireObs(openObs, contains: "The Odyssey leads Best Picture", context: "open-\(schemeName)", allText: openText)
            XCTAssertLessThan(openTitle.midY, openReason.midY)
            XCTAssertLessThan(openReason.midY, openHeading.midY)
            XCTAssertLessThan(openHeading.midY, openLead.midY)
            XCTAssertFalse(openText.contains("…"), "Found ellipsis in open-\(schemeName):\n\(openText)")
            if let earlyChild = openObs.first(where: { $0.text.contains("383 markets") }) {
                XCTAssertGreaterThan(earlyChild.midY, openLead.midY, "Collection row cannot appear above Best Picture lead")
            }

            let tallSignal = LoadSignal14227()
            let tallService = MockOscarsHubService14227(response: ownerResponse, pairedSets: [pairedSet], loadSignal: tallSignal)
            let tall = await captureHub(
                ContainerHubView(slug: "oscars-2027", displayName: "Oscars 2027", service: tallService),
                width: 390,
                height: 1500,
                scheme: scheme,
                loadSignal: tallSignal
            )
            let tallObs = try ocrObservations(tall)
            let tallText = tallObs.map(\.text).joined(separator: "\n")
            let tallTitle = try requireObs(tallObs, contains: "Oscars 2027", context: "tall-\(schemeName)", allText: tallText)
            let tallReason = try requireObs(tallObs, contains: "Nomination and win chances", context: "tall-\(schemeName)", allText: tallText)
            let tallHeading = try requireObs(tallObs, contains: "Nominated & Wins by Category", context: "tall-\(schemeName)", allText: tallText)
            let tallLead = try requireObs(tallObs, contains: "The Odyssey leads Best Picture", context: "tall-\(schemeName)", allText: tallText)
            let lastContender = try requireObs(tallObs, contains: "Wild Horse Nine", context: "tall-\(schemeName)", allText: tallText)
            let child1 = try requireObs(tallObs, contains: "383 markets", context: "tall-\(schemeName)", allText: tallText)
            let child2 = try requireObs(tallObs, contains: "32 markets", context: "tall-\(schemeName)", allText: tallText)
            let child3 = try requireObs(tallObs, contains: "26 markets", context: "tall-\(schemeName)", allText: tallText)
            let child4 = try requireObs(tallObs, contains: "19 markets", context: "tall-\(schemeName)", allText: tallText)

            XCTAssertLessThan(tallTitle.midY, tallReason.midY)
            XCTAssertLessThan(tallReason.midY, tallHeading.midY)
            XCTAssertLessThan(tallHeading.midY, tallLead.midY)
            XCTAssertLessThan(tallLead.midY, lastContender.midY)
            XCTAssertLessThan(lastContender.midY, child1.midY, "Child collection rows must follow the Best Picture card")
            XCTAssertLessThan(child1.midY, child2.midY)
            XCTAssertLessThan(child2.midY, child3.midY)
            XCTAssertLessThan(child3.midY, child4.midY)
            XCTAssertFalse(tallText.contains("…"), "Found ellipsis in tall-\(schemeName):\n\(tallText)")

            if let dir = ProcessInfo.processInfo.environment["BAINLUCK_14227_RENDER_DIR"], !dir.isEmpty {
                let sheet = Self.renderOrderSheet(
                    title: "390 PX · OSCARS 2027 WITH CHILDREN (\(schemeName.uppercased()))",
                    opening: opening,
                    tall: tall
                )
                let dirURL = URL(fileURLWithPath: dir, isDirectory: true)
                try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
                if let png = sheet.pngData() {
                    try png.write(to: dirURL.appendingPathComponent("14227-oscars-order-\(schemeName)-390.png"))
                }
            }
        }
    }

    // MARK: - Helpers

    private func fixtureData(_ name: String) throws -> Data {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .appendingPathComponent("ContainerHubFixtures/\(name).json")
        return try Data(contentsOf: url)
    }

    private func captureHub<V: View>(
        _ view: V,
        width: CGFloat,
        height: CGFloat,
        scheme: ColorScheme,
        loadSignal: LoadSignal14227
    ) async -> UIImage {
        let bg = scheme == .dark ? Color.black : Color(UIColor.systemGroupedBackground)
        let root = NavigationStack {
            view.navigationBarTitleDisplayMode(.inline)
        }
        .frame(width: width, height: height, alignment: .topLeading)
        .background(bg)
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, scheme)
        .environment(\.dynamicTypeSize, .large)
        .environmentObject(NavigationCoordinator())
        .environmentObject(PinManager())
        .environmentObject(AuthManager())

        let traits = UITraitCollection(traitsFrom: [
            UITraitCollection(horizontalSizeClass: .compact),
            UITraitCollection(userInterfaceStyle: scheme == .dark ? .dark : .light),
        ])
        let host = hostForMeasurement(root, at: .large)
        let container = TraitOverrideContainer14227(child: host, traits: traits)
        container.view.frame = CGRect(x: 0, y: 0, width: width, height: height)

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: container.view.frame)
        window.frame = container.view.frame
        window.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
        window.rootViewController = container
        window.makeKeyAndVisible()

        container.view.setNeedsLayout()
        container.view.layoutIfNeeded()
        for _ in 0..<20 {
            if loadSignal.didStartLoad { break }
            try? await Task.sleep(nanoseconds: 25_000_000)
        }
        for _ in 0..<12 {
            container.view.setNeedsLayout()
            container.view.layoutIfNeeded()
            try? await Task.sleep(nanoseconds: 40_000_000)
        }

        let format = UIGraphicsImageRendererFormat()
        format.scale = 2.0
        format.opaque = true
        let renderer = UIGraphicsImageRenderer(size: container.view.bounds.size, format: format)
        let img = renderer.image { _ in
            container.view.drawHierarchy(in: container.view.bounds, afterScreenUpdates: true)
        }
        window.isHidden = true
        window.rootViewController = nil
        return img
    }

    private struct OCRObs {
        let text: String
        let midY: CGFloat
    }

    private func ocrObservations(_ image: UIImage) throws -> [OCRObs] {
        guard let cg = image.cgImage else { return [] }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([request])
        return (request.results ?? []).compactMap { obs in
            guard let top = obs.topCandidates(1).first else { return nil }
            return OCRObs(text: top.string, midY: 1.0 - obs.boundingBox.midY)
        }
    }

    private func requireObs(
        _ observations: [OCRObs],
        contains needle: String,
        context: String,
        allText: String
    ) throws -> OCRObs {
        try XCTUnwrap(
            observations.first { $0.text.localizedCaseInsensitiveContains(needle) },
            "[\(context)] Missing '\(needle)' in OCR:\n\(allText)"
        )
    }

    private static func renderOrderSheet(title: String, opening: UIImage, tall: UIImage) -> UIImage {
        let headerH: CGFloat = 28
        let sectionH: CGFloat = 24
        let gap: CGFloat = 14
        let width: CGFloat = 390
        let totalH = headerH + sectionH + opening.size.height + gap + sectionH + tall.size.height

        let format = UIGraphicsImageRendererFormat()
        format.scale = 2.0
        format.opaque = true
        return UIGraphicsImageRenderer(size: CGSize(width: width, height: totalH), format: format).image { ctx in
            UIColor(white: 0.14, alpha: 1).setFill()
            ctx.fill(CGRect(x: 0, y: 0, width: width, height: totalH))

            let titleAttrs: [NSAttributedString.Key: Any] = [
                .font: UIFont.systemFont(ofSize: 12, weight: .bold),
                .foregroundColor: UIColor.white,
            ]
            let subAttrs: [NSAttributedString.Key: Any] = [
                .font: UIFont.systemFont(ofSize: 11, weight: .semibold),
                .foregroundColor: UIColor(white: 0.82, alpha: 1),
            ]
            var y: CGFloat = 6
            (title as NSString).draw(at: CGPoint(x: 12, y: y), withAttributes: titleAttrs)
            y = headerH
            ("OPENING VIEWPORT (390×844)" as NSString).draw(at: CGPoint(x: 12, y: y + 4), withAttributes: subAttrs)
            y += sectionH
            opening.draw(in: CGRect(x: 0, y: y, width: width, height: opening.size.height))
            y += opening.size.height + gap
            ("FULL ORDER — CATEGORY CARD THEN COLLECTION ROWS" as NSString).draw(at: CGPoint(x: 12, y: y + 4), withAttributes: subAttrs)
            y += sectionH
            tall.draw(in: CGRect(x: 0, y: y, width: width, height: tall.size.height))
        }
    }
}
#endif
