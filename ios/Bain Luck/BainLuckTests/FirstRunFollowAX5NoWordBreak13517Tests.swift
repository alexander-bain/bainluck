import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #13517 — At `.large` and `.accessibility5` across `390pt` and `440pt`, the first-run
/// follow step (`FirstRunFollowStepView364A`) must render every team name and `"Following"` /
/// `"Follow"` pill cleanly without mid-word breaks or ellipsis truncation.
@MainActor
final class FirstRunFollowAX5NoWordBreak13517Tests: XCTestCase {
    private func makeBostonViewModel(defaults: UserDefaults) throws -> FirstRunViewModel212A {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase

        let byLocationJSON = """
        [
          {"id":11,"name":"New England Patriots","location":"New England","sport_key":"americanfootball_nfl","logo_url":null,"abbreviation":"NE","sports":[]},
          {"id":100,"name":"Boston Celtics","location":"Boston","sport_key":"basketball_nba","logo_url":null,"abbreviation":"BOS","sports":[]},
          {"id":10709,"name":"Boston Red Sox","location":"Boston","sport_key":"baseball_mlb","logo_url":null,"abbreviation":"BOS","sports":[]},
          {"id":574,"name":"Boston Bruins","location":"Boston","sport_key":"icehockey_nhl","logo_url":null,"abbreviation":"BOS","sports":[]},
          {"id":20,"name":"New England Revolution","location":"New England Revolution","sport_key":"soccer_usa_mls","logo_url":null,"abbreviation":"NE","sports":[]},
          {"id":1203,"name":"Boston College Eagles","location":"Boston College","sport_key":"basketball_ncaab","logo_url":null,"abbreviation":"BC","sports":[]}
        ]
        """
        let emptySearch = try decoder.decode(
            SearchResponse.self,
            from: Data(#"{"query":"Boston","teams":[],"event_concepts":[],"results":[],"futures":[]}"#.utf8)
        )
        let locTeams = try decoder.decode([TeamSearchResult].self, from: Data(byLocationJSON.utf8))

        return FirstRunViewModel212A(
            initialStep: 3,
            defaults: defaults,
            debounceNs: 0,
            searchLocationTeams: { _ in locTeams },
            searchTeamsByName: { _ in locTeams },
            searchGlobal: { _ in emptySearch },
            sentenceParser: nil
        )
    }

    private func renderAndRecognize(
        vm: FirstRunViewModel212A,
        followManager: FollowManager295A,
        width: CGFloat,
        height: CGFloat,
        size: DynamicTypeSize
    ) throws -> (UIImage, [String]) {
        let view = FirstRunFollowStepView364A(
            vm: vm,
            subjectArtByCategory: [:]
        )
        .environment(\.followManager295A, followManager)
        .environment(\.colorScheme, .light)
        .frame(width: width, height: height)
        .background(DS.surface)
        .ignoresSafeArea()

        let host = hostForMeasurement(view, at: size)
        host.overrideUserInterfaceStyle = .light
        host.view.frame = CGRect(origin: .zero, size: CGSize(width: width, height: height))

        let window: UIWindow
        if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first {
            window = UIWindow(windowScene: scene)
        } else {
            window = UIWindow(frame: host.view.frame)
        }
        window.frame = host.view.frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let until = Date().addingTimeInterval(0.3)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.015))
        } while Date() < until

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        let img = UIGraphicsImageRenderer(bounds: host.view.bounds, format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        try VNImageRequestHandler(cgImage: XCTUnwrap(img.cgImage), options: [:]).perform([req])
        let lines = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        return (img, lines)
    }

    private func exportPNGIfRequested(_ image: UIImage, name: String) throws {
        let env = ProcessInfo.processInfo.environment
        guard let dir = env["BAINLUCK_13517_RENDER_DIR"], !dir.isEmpty else { return }
        let prefix = env["BAINLUCK_13517_PREFIX"].flatMap { $0.isEmpty ? nil : $0 } ?? "after"
        let outDir = URL(fileURLWithPath: dir, isDirectory: true)
        try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
        let data = try XCTUnwrap(image.pngData())
        try data.write(to: outDir.appendingPathComponent("\(prefix)-\(name).png"))
    }

    func testBostonTeamNamesAndFollowPillsStayIntactAt390And440DefaultAndAX5() async throws {
        let suiteName = "FirstRunFollowAX5NoWordBreak13517Tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let followManager = FollowManager295A(defaults: defaults, initialSubjects: [])
        let vm = try makeBostonViewModel(defaults: defaults)
        vm.searchQuery = "Boston"
        await vm.performTypeahead(query: "Boston")

        if let patriots = vm.suggestions.first(where: { $0.name == "New England Patriots" }) {
            vm.toggleSuggestion(patriots, followManager: followManager)
        } else {
            XCTFail("Expected New England Patriots in deterministic Boston suggestions")
        }

        let specs: [(slug: String, width: CGFloat, height: CGFloat, size: DynamicTypeSize)] = [
            ("390-default", 390, 844, .large),
            ("390-ax5", 390, 2400, .accessibility5),
            ("440-default", 440, 956, .large),
            ("440-ax5", 440, 2400, .accessibility5),
        ]

        var failures: [String] = []
        for spec in specs {
            let (img, lines) = try renderAndRecognize(
                vm: vm,
                followManager: followManager,
                width: spec.width,
                height: spec.height,
                size: spec.size
            )
            try exportPNGIfRequested(img, name: spec.slug)

            let joined = lines.joined(separator: "\n")
            let lowerTokens = Set(
                lines
                    .flatMap { $0.components(separatedBy: .whitespacesAndNewlines) }
                    .map { $0.trimmingCharacters(in: CharacterSet.punctuationCharacters.subtracting(CharacterSet(charactersIn: "-"))).lowercased() }
                    .filter { !$0.isEmpty }
            )
            let hyphenatedBreaks = lines.filter { line in
                let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
                guard trimmed.hasSuffix("-") else { return false }
                let chars = Array(trimmed)
                return chars.count >= 2 && chars[chars.count - 2].isLetter
            }
            let hasEllipsis = joined.contains("…") || joined.contains("...")

            var reasons: [String] = []
            if hasEllipsis {
                reasons.append("ellipsis present")
            }
            if !hyphenatedBreaks.isEmpty {
                reasons.append("hyphenated mid-word breaks=\(hyphenatedBreaks)")
            }
            for required in ["boston", "celtics", "bruins", "following", "follow"] {
                if !lowerTokens.contains(required) {
                    reasons.append("missing intact '\(required)'")
                }
            }
            if spec.size == .accessibility5 {
                // Ensure the suggestion row below the search box didn't split "Boston" / "Patriots"
                if !lowerTokens.contains("patriots") {
                    reasons.append("missing intact 'patriots'")
                }
            }
            if !reasons.isEmpty {
                failures.append("\(spec.slug): \(reasons.joined(separator: "; "))\nOCR:\n\(joined)")
            }
        }

        XCTAssertTrue(
            failures.isEmpty,
            "#13517 first-run follow screen cut off or broke words:\n\n" + failures.joined(separator: "\n\n")
        )
    }
}
