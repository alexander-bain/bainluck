import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #14911 PR 2 ("Say what happened") — guarantees neither the first-run team picker
/// nor the Team Page masks a refused/failed read (429 / 5xx / timeout) as empty or "Team Not Found".
@MainActor
final class SayWhatHappened14911Tests: XCTestCase {

    private func renderAndRecognize<V: View>(
        _ view: V,
        dynamicTypeSize: DynamicTypeSize,
        width: CGFloat = 390,
        height: CGFloat = 844,
        fileName: String? = nil
    ) throws -> String {
        let host = UIHostingController(
            rootView: view
                .environment(\.colorScheme, .light)
                .environment(\.dynamicTypeSize, dynamicTypeSize)
                .environment(\.horizontalSizeClass, .compact)
                .frame(width: width, height: height)
        )
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact

        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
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
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }

        if let fileName,
           let dir = ProcessInfo.processInfo.environment["SAY_WHAT_HAPPENED_14911_RENDER_DIR"],
           !dir.isEmpty,
           let data = image.pngData() {
            let url = URL(fileURLWithPath: dir, isDirectory: true).appendingPathComponent(fileName)
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try data.write(to: url, options: .atomic)
        }

        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        let cgImage = try XCTUnwrap(image.cgImage)
        try VNImageRequestHandler(cgImage: cgImage, options: [:]).perform([request])
        let lines = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        return lines.joined(separator: " ")
    }

    // MARK: - 1. Team page error classification

    func testTeamPageLoadErrorDistinguishes404From429AndTransientFailures() {
        XCTAssertEqual(
            TeamPageLoadError14911.classify(APIError.httpError(statusCode: 404, body: nil)),
            .notFound
        )
        XCTAssertEqual(
            TeamPageLoadError14911.classify(APIError.httpError(statusCode: 429, body: #"{"retry_after":10}"#)),
            .loadFailed
        )
        XCTAssertEqual(
            TeamPageLoadError14911.classify(APIError.httpError(statusCode: 503, body: nil)),
            .loadFailed
        )
        XCTAssertEqual(
            TeamPageLoadError14911.classify(URLError(.timedOut)),
            .loadFailed
        )
    }

    // MARK: - 2. First-run picker: partial 429 with 0 results never says "Nothing found"

    func testPickerPartial429WithEmptyResultsSaysCouldNotSearchAndOffersTryAgain390() async throws {
        let suite = "SayWhatHappened14911.PartialEmpty.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { UserDefaults.standard.removePersistentDomain(forName: suite) }

        let vm = FirstRunViewModel212A(
            initialStep: 3,
            defaults: defaults,
            debounceNs: 0,
            searchLocationTeams: { _ in [] },
            searchTeamsByName: { _ in throw APIError.httpError(statusCode: 429, body: #"{"retry_after":12}"#) },
            searchGlobal: { _ in throw APIError.httpError(statusCode: 429, body: #"{"retry_after":12}"#) },
            sentenceParser: nil
        )
        vm.searchQuery = "Boston"
        await vm.performTypeahead(query: "Boston")

        XCTAssertTrue(vm.searchFailed, "Partial 429 leaving 0 matches must classify as failure")
        XCTAssertFalse(vm.searchCompletedOnce, "Partial 429 leaving 0 matches must not render Nothing found")
        XCTAssertFalse(vm.searchPartiallyFailed)

        let followManager = FollowManager295A()
        for (size, tag, height) in [
            (DynamicTypeSize.large, "default", CGFloat(844)),
            (DynamicTypeSize.accessibility5, "largest", CGFloat(1650)),
        ] {
            let ocr = try renderAndRecognize(
                FirstRunFollowStepView364A(vm: vm, subjectArtByCategory: [:])
                    .environment(\.followManager295A, followManager),
                dynamicTypeSize: size,
                height: height,
                fileName: "picker-partial-429-\(tag)-390.png"
            )
            XCTAssertTrue(
                ocr.localizedCaseInsensitiveContains("Couldn't search right now")
                    || ocr.localizedCaseInsensitiveContains("Couldn’t search right now"),
                "Missing failure message [\(tag)]: \(ocr)"
            )
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Try again"), "Missing Try again [\(tag)]: \(ocr)")
            XCTAssertFalse(ocr.localizedCaseInsensitiveContains("Nothing found"), "Must not print Nothing found [\(tag)]: \(ocr)")
        }
    }

    // MARK: - 3. First-run picker: partial 429 alongside 1 hit flags incomplete results

    func testPickerPartial429WithSomeResultsSaysCouldNotLoadAllResultsAndOffersTryAgain390() async throws {
        let suite = "SayWhatHappened14911.PartialSome.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { UserDefaults.standard.removePersistentDomain(forName: suite) }

        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let teams = try decoder.decode(
            [TeamSearchResult].self,
            from: Data(#"[{"id":901,"name":"Harbor Hawks","location":"Boston","sport_key":"basketball_nba","logo_url":null,"abbreviation":"HHK","sports":[]}]"#.utf8)
        )

        let vm = FirstRunViewModel212A(
            initialStep: 3,
            defaults: defaults,
            debounceNs: 0,
            searchLocationTeams: { _ in teams },
            searchTeamsByName: { _ in throw APIError.httpError(statusCode: 429, body: #"{"retry_after":12}"#) },
            searchGlobal: { _ in throw APIError.httpError(statusCode: 429, body: #"{"retry_after":12}"#) },
            sentenceParser: nil
        )
        vm.searchQuery = "Boston"
        await vm.performTypeahead(query: "Boston")

        XCTAssertFalse(vm.searchFailed)
        XCTAssertTrue(vm.searchPartiallyFailed)
        XCTAssertEqual(vm.suggestions.map(\.name), ["Harbor Hawks"])

        let followManager = FollowManager295A()
        for (size, tag, height) in [
            (DynamicTypeSize.large, "default", CGFloat(844)),
            (DynamicTypeSize.accessibility5, "largest", CGFloat(1650)),
        ] {
            let ocr = try renderAndRecognize(
                FirstRunFollowStepView364A(vm: vm, subjectArtByCategory: [:])
                    .environment(\.followManager295A, followManager),
                dynamicTypeSize: size,
                height: height,
                fileName: "picker-partial-results-429-\(tag)-390.png"
            )
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Harbor Hawks"), "Missing match [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Couldn't load all results"), "Missing partial notice [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Try again"), "Missing Try again [\(tag)]: \(ocr)")
        }
    }

    // MARK: - 4 & 5. Team Page 429 says "Couldn't load team" + "Try again"; 404 says "Team not found"

    func testTeamPage429ShowsLoadErrorAndTryAgainNeverTeamNotFound390() async throws {
        let attemptsLock = NSLock()
        var attempts = 0
        for (size, tag, height) in [
            (DynamicTypeSize.large, "default", CGFloat(844)),
            (DynamicTypeSize.accessibility5, "largest", CGFloat(1650)),
        ] {
            let view = NavigationStack {
                TeamDetailView(
                    slug: "harbor-hawks",
                    teamPageFetchForTest: { _ in
                        attemptsLock.withLock { attempts += 1 }
                        throw APIError.httpError(statusCode: 429, body: #"{"retry_after":15}"#)
                    }
                )
            }
            let host = UIHostingController(
                rootView: view
                    .environment(\.colorScheme, .light)
                    .environment(\.dynamicTypeSize, size)
                    .environment(\.horizontalSizeClass, .compact)
                    .frame(width: 390, height: height)
            )
            host.safeAreaRegions = []
            host.overrideUserInterfaceStyle = .light
            host.traitOverrides.horizontalSizeClass = .compact
            let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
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
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try? await Task.sleep(for: .milliseconds(250))

            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2
            fmt.opaque = true
            let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
            if let dir = ProcessInfo.processInfo.environment["SAY_WHAT_HAPPENED_14911_RENDER_DIR"],
               !dir.isEmpty,
               let data = image.pngData() {
                let url = URL(fileURLWithPath: dir, isDirectory: true).appendingPathComponent("team-page-429-\(tag)-390.png")
                try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
                try data.write(to: url, options: .atomic)
            }

            let request = VNRecognizeTextRequest()
            request.recognitionLevel = .accurate
            request.usesLanguageCorrection = false
            let cg = try XCTUnwrap(image.cgImage)
            try VNImageRequestHandler(cgImage: cg, options: [:]).perform([request])
            let ocr = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")

            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Couldn't load team"), "Missing load error [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Try again in a moment"), "Missing detail [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Try again"), "Missing Try again button [\(tag)]: \(ocr)")
            XCTAssertFalse(ocr.localizedCaseInsensitiveContains("Team Not Found"), "Must not print Team Not Found on 429 [\(tag)]: \(ocr)")
        }
        XCTAssertGreaterThanOrEqual(attemptsLock.withLock { attempts }, 2)
    }

    func testTeamPage404ShowsTeamNotFoundAndNeverCouldNotLoadTeam() async throws {
        let view = NavigationStack {
            TeamDetailView(
                slug: "nonexistent-team-synth",
                teamPageFetchForTest: { _ in
                    throw APIError.httpError(statusCode: 404, body: nil)
                }
            )
        }
        let host = UIHostingController(
            rootView: view
                .environment(\.colorScheme, .light)
                .environment(\.dynamicTypeSize, .large)
                .environment(\.horizontalSizeClass, .compact)
                .frame(width: 390, height: 844)
        )
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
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
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        try? await Task.sleep(for: .milliseconds(250))

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        let cg = try XCTUnwrap(image.cgImage)
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([request])
        let ocr = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")

        XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Team not found"), "Expected Team not found on 404: \(ocr)")
        XCTAssertFalse(ocr.localizedCaseInsensitiveContains("Couldn't load team"), "Must not print Couldn't load team on 404: \(ocr)")
    }
}
