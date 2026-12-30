import SwiftUI
import XCTest
@testable import Bain_Luck

#if canImport(UIKit)
import UIKit
#elseif canImport(AppKit)
import AppKit
#endif

/// App half of #15079 (film box-office poster) and #15083 (many-outcome film distribution poster).
final class FilmAndDistributionPosters15079Tests: XCTestCase {

    private func makePreloadedPosterImage() -> PairedPlatformImage {
        #if canImport(UIKit)
        let renderer = UIGraphicsImageRenderer(size: CGSize(width: 40, height: 60))
        return renderer.image { ctx in
            UIColor.systemIndigo.setFill()
            ctx.fill(CGRect(x: 0, y: 0, width: 40, height: 60))
        }
        #elseif canImport(AppKit)
        let img = NSImage(size: NSSize(width: 40, height: 60))
        img.lockFocus()
        NSColor.systemIndigo.setFill()
        NSBezierPath(rect: NSRect(x: 0, y: 0, width: 40, height: 60)).fill()
        img.unlockFocus()
        return img
        #endif
    }

    // MARK: - #15079 Box Office Card Poster Decoding & Validation

    func testServedBoxOfficeDecodesArtOnlyWithHostSafety() throws {
        let jsonWithArt = """
        {
          "market_id": 1455501,
          "film_title": "Spider-Man: Brand New Day",
          "weekend_number": 1,
          "most_likely_range_label": "$120M–$140M",
          "most_likely_percent": 42,
          "art": {
            "url": "https://image.tmdb.org/t/p/w342/spidermanPoster.jpg",
            "kind": "tmdb_poster",
            "detail": "2026"
          },
          "ranges": [
            { "outcome_id": 1, "label": "$120M–$140M", "probability": 0.42, "rendered_percent": 42, "is_leader": true }
          ]
        }
        """
        let servedArt = try JSONDecoder().decode(ServedBoxOfficeCard14555.self, from: Data(jsonWithArt.utf8))
        let convertedArt = try XCTUnwrap(FilmBoxOfficeCard14555.fromServed(servedArt))
        XCTAssertEqual(
            convertedArt.verifiedPosterURL?.absoluteString,
            "https://image.tmdb.org/t/p/w342/spidermanPoster.jpg"
        )

        // Legacy/guessed top-level poster URL keys are ignored; only `art` is decoded.
        let jsonWithPosterURLOnly = """
        {
          "market_id": 1455502,
          "film_title": "Avengers: Doomsday",
          "weekend_number": 2,
          "most_likely_range_label": "$150M+",
          "most_likely_percent": 55,
          "poster_url": "https://image.tmdb.org/t/p/w342/avengersPoster.jpg",
          "image_url": "https://image.tmdb.org/t/p/w342/avengersPoster2.jpg",
          "ranges": [
            { "outcome_id": 2, "label": "$150M+", "probability": 0.55, "rendered_percent": 55, "is_leader": true }
          ]
        }
        """
        let servedURL = try JSONDecoder().decode(ServedBoxOfficeCard14555.self, from: Data(jsonWithPosterURLOnly.utf8))
        let convertedURL = try XCTUnwrap(FilmBoxOfficeCard14555.fromServed(servedURL))
        XCTAssertNil(convertedURL.verifiedPosterURL)

        // Disallowed host and insecure scheme fall back cleanly to monogram (nil URL).
        let jsonBadHost = """
        {
          "market_id": 1455503,
          "film_title": "Untrusted Film",
          "weekend_number": 1,
          "most_likely_range_label": "$10M–$20M",
          "most_likely_percent": 50,
          "art": { "url": "https://evil.example.com/poster.jpg", "kind": "tmdb_poster" },
          "ranges": [
            { "outcome_id": 3, "label": "$10M–$20M", "probability": 0.50, "rendered_percent": 50, "is_leader": true }
          ]
        }
        """
        let servedBad = try JSONDecoder().decode(ServedBoxOfficeCard14555.self, from: Data(jsonBadHost.utf8))
        let convertedBad = try XCTUnwrap(FilmBoxOfficeCard14555.fromServed(servedBad))
        XCTAssertNil(convertedBad.verifiedPosterURL)
    }

    @MainActor
    func testFilmBoxOfficeCardViewRendersWithPosterAndWithMonogramFallback() throws {
        let posterURL = "https://image.tmdb.org/t/p/w342/spidermanPoster.jpg"
        let withPoster = FilmBoxOfficeCardData14555(
            id: "bo-poster-1",
            filmTitle: "Spider-Man: Brand New Day",
            shortPillTitle: "Spider-Man",
            weekendNumber: 1,
            regionSubtitle: "US & Canada",
            categoryTag: "ENTERTAINMENT",
            posterMonogram: "SM",
            posterPalette: .crimsonGold,
            summaryHeading: "Most likely opening total",
            mostLikelyRangeLabel: "$120M–$140M",
            mostLikelyPercent: 42,
            posterArt: MachinerySubjectArt(url: posterURL, kind: "tmdb_poster"),
            ranges: [
                FilmBoxOfficeRange14555(label: "$120M–$140M", percent: 42, isLeader: true),
                FilmBoxOfficeRange14555(label: "$140M+", percent: 30),
            ]
        )

        let posterRenderer = rendererForMeasurement(
            FilmBoxOfficeCardView14555(data: withPoster)
                .frame(width: 390)
                .environment(\.machineryPreloadedImages12288, [posterURL: makePreloadedPosterImage()])
        )
        XCTAssertNotNil(posterRenderer.uiImage)

        let withoutPoster = FilmBoxOfficeCardData14555(
            id: "bo-mono-1",
            filmTitle: "Hunger Games",
            shortPillTitle: "Hunger Games",
            weekendNumber: 3,
            regionSubtitle: "US & Canada",
            categoryTag: "ENTERTAINMENT",
            posterMonogram: "HG",
            posterPalette: .amberCrimson,
            summaryHeading: "Most likely weekend total",
            mostLikelyRangeLabel: "$20M–$30M",
            mostLikelyPercent: 40,
            ranges: [
                FilmBoxOfficeRange14555(label: "$20M–$30M", percent: 40, isLeader: true),
                FilmBoxOfficeRange14555(label: "$30M–$40M", percent: 30),
            ]
        )
        let monogramRenderer = rendererForMeasurement(
            FilmBoxOfficeCardView14555(data: withoutPoster)
                .frame(width: 390)
        )
        XCTAssertNotNil(monogramRenderer.uiImage)
    }

    // MARK: - #15083 Distribution Card Outcome Posters

    func testFeedDiscoverDistributionOutcomeDecodesTMDBPosterArt() throws {
        let json = """
        {
          "label": "Spider-Man: Brand New Day",
          "probability": 0.77,
          "rendered_percent": 77,
          "movement": 0.03,
          "art": {
            "url": "https://image.tmdb.org/t/p/w342/spidermanPoster.jpg",
            "kind": "tmdb_poster",
            "detail": "2026"
          }
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        let outcome = try dec.decode(FeedDiscoverDistributionOutcome.self, from: Data(json.utf8))
        XCTAssertEqual(outcome.art?.kind, "tmdb_poster")
        XCTAssertEqual(outcome.art?.isPoster, true)
        XCTAssertEqual(outcome.art?.verifiedURL?.absoluteString, "https://image.tmdb.org/t/p/w342/spidermanPoster.jpg")
    }

    @MainActor
    func testDistributionCardViewRendersPosterArtAndReservesSlotForArtlessSiblingAtStandardAndAX5() throws {
        let spiderURL = "https://image.tmdb.org/t/p/w342/spidermanPoster.jpg"
        let avengersURL = "https://image.tmdb.org/t/p/w342/avengersPoster.jpg"
        let movieDist = try makeDistributionFutures(
            outcomes: [
                FeedDiscoverDistributionOutcome(
                    renderedPercent: 77,
                    label: "Spider-Man: Brand New Day",
                    probability: 0.77,
                    movement: nil,
                    art: MachinerySubjectArt(url: spiderURL, kind: "tmdb_poster")
                ),
                FeedDiscoverDistributionOutcome(
                    renderedPercent: 24,
                    label: "Avengers: Doomsday",
                    probability: 0.24,
                    movement: nil,
                    art: MachinerySubjectArt(url: avengersURL, kind: "tmdb_poster")
                ),
                FeedDiscoverDistributionOutcome(
                    renderedPercent: 0,
                    label: "Obsession",
                    probability: 0.005,
                    movement: nil,
                    art: nil // Ruling 387: A initials slot keeps row alignment
                ),
            ]
        )

        let preloaded: [String: PairedPlatformImage] = [
            spiderURL: makePreloadedPosterImage(),
            avengersURL: makePreloadedPosterImage(),
        ]
        for size in [DynamicTypeSize.large, .accessibility5] {
            let renderer = rendererForMeasurement(
                DistributionCardView(data: movieDist, navigationPath: .constant(NavigationPath()))
                    .frame(width: 390)
                    .environment(\.machineryPreloadedImages12288, preloaded),
                at: size
            )
            XCTAssertNotNil(renderer.uiImage, "DistributionCardView failed to render at \(size)")
        }

        // Non-art card renders without any poster slots.
        let textOnlyDist = try makeDistributionFutures(
            outcomes: [
                FeedDiscoverDistributionOutcome(renderedPercent: 52, label: "3.75%", probability: 0.52, movement: nil),
                FeedDiscoverDistributionOutcome(renderedPercent: 31, label: "4.00%", probability: 0.31, movement: nil),
            ]
        )
        let textOnlyRenderer = rendererForMeasurement(
            DistributionCardView(data: textOnlyDist, navigationPath: .constant(NavigationPath()))
                .frame(width: 390)
        )
        XCTAssertNotNil(textOnlyRenderer.uiImage)
    }

    // MARK: - #13776 / #14888 Team rows

    private let gullsLogo = "https://logos.example.com/gulls.png"

    @MainActor
    func testATeamRowFillsItsBarInTheTeamsColourWhenItCanBeSeen14888() throws {
        func hex(_ color: String, kind: String = "team_logo", url: String?, scheme: ColorScheme = .light) -> String? {
            DistributionTeamBar14888.hex(
                for: MachinerySubjectArt(url: url, kind: kind, accentColor: color),
                scheme: scheme
            )
        }
        XCTAssertEqual(hex("#0A5C8F", url: gullsLogo), "#0A5C8F")
        XCTAssertNil(hex("#FFFFFF", url: gullsLogo), "white on a white card keeps the card's own bar")
        XCTAssertNil(hex("", url: gullsLogo), "no colour served")
        XCTAssertNil(hex("#0A5C8F", url: nil), "no logo drawn")
        XCTAssertNil(hex("#0A5C8F", kind: "tmdb_poster", url: gullsLogo), "a film poster is not a team")
        XCTAssertNil(DistributionTeamBar14888.hex(for: nil, scheme: .light))

        let onDark = try XCTUnwrap(hex("#0A2343", url: gullsLogo, scheme: .dark))
        XCTAssertTrue(
            TeamTextContrast.readableOnSurface(onDark, surfaceLuminance: TeamTextContrast.darkSurfaceLuminance),
            "a very dark colour is lightened on the dark card"
        )
    }

    @MainActor
    func testARankedTeamCardDrawsLogosAtStandardAndAX5() throws {
        let card = try makeDistributionFutures(
            outcomes: [
                FeedDiscoverDistributionOutcome(
                    renderedPercent: 41,
                    label: "Harbor City Gulls",
                    probability: 0.41,
                    movement: nil,
                    art: MachinerySubjectArt(url: gullsLogo, kind: "team_logo", detail: "HCG", accentColor: "#0A5C8F")
                ),
                FeedDiscoverDistributionOutcome(
                    renderedPercent: 29,
                    label: "Lakeside Comets",
                    probability: 0.29,
                    movement: nil,
                    art: MachinerySubjectArt(url: gullsLogo, kind: "team_logo", detail: "LAC", accentColor: "#FFFFFF")
                ),
                FeedDiscoverDistributionOutcome(
                    renderedPercent: 12,
                    label: "Saltmarsh Herons",
                    probability: 0.12,
                    movement: nil,
                    art: nil // Ruling 387: A initials slot keeps row alignment
                ),
            ]
        )
        for size in [DynamicTypeSize.large, .accessibility5] {
            let renderer = rendererForMeasurement(
                DistributionCardView(data: card, navigationPath: .constant(NavigationPath()))
                    .frame(width: 390)
                    .environment(\.machineryPreloadedImages12288, [gullsLogo: makePreloadedPosterImage()]),
                at: size
            )
            XCTAssertNotNil(renderer.uiImage, "DistributionCardView failed to render at \(size)")
        }
    }

    private func makeDistributionFutures(outcomes: [FeedDiscoverDistributionOutcome]) throws -> FeedFuturesData {
        let baseJSON = """
        {
          "id": 915083,
          "name": "Highest grossing movie in 2026?",
          "sport": null,
          "sport_name": null,
          "llm_sport_category": "entertainment",
          "source": "kalshi",
          "source_count": 1,
          "sources": ["kalshi"],
          "status": "open",
          "confidence_tier": "high"
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        var market = try dec.decode(FeedFuturesData.self, from: Data(baseJSON.utf8))
        market = FeedFuturesData(
            id: market.id,
            name: market.name,
            sport: market.sport,
            sportName: market.sportName,
            llmSportCategory: market.llmSportCategory,
            source: market.source,
            sourceCount: market.sourceCount,
            sources: market.sources,
            marketTier: 2,
            status: market.status,
            resolutionDate: nil,
            topOutcomes: [],
            outcomeCount: 20,
            canonicalMarketKey: nil,
            groupId: nil,
            groupType: nil,
            imageUrl: nil,
            hookDescription: nil,
            matchedOutcomes: nil,
            discoverCard: FeedDiscoverCard(
                suggestedFormat: "outcome_distribution",
                bundleCandidate: false,
                comparisonTheme: nil,
                thresholdPoints: nil,
                distributionOutcomes: outcomes,
                remainingOutcomeCount: 16,
                qaSignals: nil,
                publicSourceDisagreement: nil,
                reasons: nil
            ),
            confidenceTier: market.confidenceTier,
            confidenceScore: nil,
            resolved: nil,
            winner: nil,
            winnerOpeningProbability: nil,
            storyKey: nil,
            priceObservedAt: nil,
            cardSumReason: nil
        )
        return market
    }
}
