/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("next/link", () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const R = require("react");
  return {
    __esModule: true,
    default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) =>
      R.createElement("a", { href, ...rest }, children),
  };
});
jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => {}, replace: () => {}, prefetch: () => {} }),
}));
jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: () => {} }),
}));
jest.mock("@/lib/analytics", () => ({
  trackEvent: () => {},
}));

import { verifiedFilmPosterUrl } from "@/lib/discover/filmPosterArt";
import { FuturesCard } from "@/components/discover/FuturesCard";
import FeedCard from "@/components/FeedCard";
import { RoundupCard } from "@/components/discover/roundup/RoundupCard";
import type {
  FeedFuturesData,
  FeedItem,
  FeedRoundupContract,
  FeedThemeCollectionRef,
} from "@/lib/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const STATIC_NOW_ISO = "2025-11-15T12:00:00Z";
const STATIC_NOW_MS = Date.parse(STATIC_NOW_ISO);

function makeFuturesItem(data: FeedFuturesData): FeedItem {
  return {
    type: "futures",
    data,
    score: 90,
    reason: "Fixture",
    headline: data.name,
  };
}

function makeFilmDistributionFuturesData(opts: { withArt: boolean }): FeedFuturesData {
  const distributionOutcomes = [
    {
      label: "Harbor Lantern",
      probability: 0.44,
      movement: 0.04,
      ...(opts.withArt
        ? { art: { url: "https://image.tmdb.org/t/p/w500/harbor-lantern.jpg", kind: "tmdb_poster", detail: "2025" } }
        : {}),
    },
    {
      label: "Velvet Compass",
      probability: 0.31,
      movement: -0.02,
      ...(opts.withArt
        ? { art: { url: "https://image.tmdb.org/t/p/w500/velvet-compass.jpg", kind: "tmdb_poster", detail: "2025" } }
        : {}),
    },
    {
      label: "Paper Comet",
      probability: 0.15,
      movement: 0.01,
    },
    {
      label: "Saltwater Echo",
      probability: 0.10,
      movement: 0,
    },
  ];
  return {
    id: opts.withArt ? 910831 : 910832,
    name: opts.withArt ? "Highest grossing autumn feature?" : "Best robotics prototype award?",
    sport: "politics",
    sport_name: "Entertainment",
    llm_sport_category: "entertainment",
    source: "kalshi",
    source_count: 1,
    market_tier: 1,
    status: "open",
    resolution_date: "2025-12-20T00:00:00Z",
    price_observed_at: STATIC_NOW_ISO,
    top_outcomes: distributionOutcomes.map((o) => ({
      name: o.label,
      probability: o.probability,
      movement: o.movement,
    })),
    outcome_count: 6,
    canonical_market_key: "film-gross-fixture",
    discover_card: {
      suggested_format: "outcome_distribution",
      distribution_outcomes: distributionOutcomes,
      remaining_outcome_count: 2,
      field_is_a_race: true,
    },
  } as unknown as FeedFuturesData;
}

describe("#15079 & #15083 website TMDB poster rendering on film cards", () => {
  let host: HTMLDivElement | null = null;
  let root: Root | null = null;

  beforeEach(() => {
    host = document.createElement("div");
    document.body.appendChild(host);
  });

  afterEach(() => {
    if (root) {
      act(() => {
        root?.unmount();
      });
      root = null;
    }
    host?.remove();
    host = null;
  });

  it("verifiedFilmPosterUrl accepts only HTTPS image.tmdb.org URLs with kind tmdb_poster", () => {
    expect(
      verifiedFilmPosterUrl({
        url: " https://image.tmdb.org/t/p/w500/harbor.jpg ",
        kind: "tmdb_poster",
        detail: "2025",
      }),
    ).toBe("https://image.tmdb.org/t/p/w500/harbor.jpg");

    expect(
      verifiedFilmPosterUrl({
        url: "http://image.tmdb.org/t/p/w500/harbor.jpg",
        kind: "tmdb_poster",
      }),
    ).toBeNull();

    expect(
      verifiedFilmPosterUrl({
        url: "https://images.pexels.com/photos/123/harbor.jpg",
        kind: "tmdb_poster",
      }),
    ).toBeNull();

    expect(
      verifiedFilmPosterUrl({
        url: "https://image.tmdb.org/t/p/w500/harbor.jpg",
        kind: "tmdb_headshot",
      }),
    ).toBeNull();

    expect(verifiedFilmPosterUrl(null)).toBeNull();
    expect(verifiedFilmPosterUrl(undefined)).toBeNull();
  });

  it("FuturesCard renders posters only on rows with art and collapses cleanly on image error (#15083)", async () => {
    const withArtData = makeFilmDistributionFuturesData({ withArt: true });
    const withArtItem = makeFuturesItem(withArtData);

    root = createRoot(host!);
    await act(async () => {
      root!.render(
        <FuturesCard
          item={withArtItem}
          data={withArtData}
          liked={false}
          setLiked={() => {}}
          trending={false}
        />,
      );
    });

    const posters = Array.from(host!.querySelectorAll<HTMLImageElement>('[data-testid="distribution-row-poster"]'));
    const spacers = Array.from(host!.querySelectorAll('[data-testid="distribution-row-poster-spacer"]'));
    expect(posters).toHaveLength(2);
    expect(spacers).toHaveLength(2);
    expect(posters.map((img) => img.getAttribute("src"))).toEqual([
      "https://image.tmdb.org/t/p/w500/harbor-lantern.jpg",
      "https://image.tmdb.org/t/p/w500/velvet-compass.jpg",
    ]);

    // Trigger error on the first poster: image disappears and an aligned spacer keeps the rail aligned.
    await act(async () => {
      posters[0].dispatchEvent(new Event("error"));
    });
    const remainingPosters = Array.from(
      host!.querySelectorAll<HTMLImageElement>('[data-testid="distribution-row-poster"]'),
    );
    expect(remainingPosters).toHaveLength(1);
    expect(remainingPosters[0].getAttribute("src")).toBe("https://image.tmdb.org/t/p/w500/velvet-compass.jpg");
    expect(host!.querySelectorAll('[data-testid="distribution-row-poster-spacer"]')).toHaveLength(3);

    // Card without any row art renders zero poster elements and zero spacers.
    const noArtData = makeFilmDistributionFuturesData({ withArt: false });
    await act(async () => {
      root!.render(
        <FuturesCard
          item={makeFuturesItem(noArtData)}
          data={noArtData}
          liked={false}
          setLiked={() => {}}
          trending={false}
        />,
      );
    });
    expect(host!.querySelectorAll('[data-testid="distribution-row-poster"]')).toHaveLength(0);
    expect(host!.querySelectorAll('[data-testid="distribution-row-poster-spacer"]')).toHaveLength(0);
  });

  it("FuturesCard omits header avatar when image_url matches a row poster and keeps it otherwise (#15166)", async () => {
    const dupHeaderData = {
      ...makeFilmDistributionFuturesData({ withArt: true }),
      image_url: "https://image.tmdb.org/t/p/w780/harbor-lantern.jpg",
      image_presentation: "photo",
    } as unknown as FeedFuturesData;

    root = createRoot(host!);
    await act(async () => {
      root!.render(
        <FuturesCard
          item={makeFuturesItem(dupHeaderData)}
          data={dupHeaderData}
          liked={false}
          setLiked={() => {}}
          trending={false}
        />,
      );
    });
    expect(host!.querySelector('[data-testid="futures-subject-avatar"]')).toBeNull();

    const distinctHeaderData = {
      ...makeFilmDistributionFuturesData({ withArt: true }),
      image_url: "https://image.tmdb.org/t/p/w780/different-poster.jpg",
      image_presentation: "photo",
    } as unknown as FeedFuturesData;
    await act(async () => {
      root!.render(
        <FuturesCard
          item={makeFuturesItem(distinctHeaderData)}
          data={distinctHeaderData}
          liked={false}
          setLiked={() => {}}
          trending={false}
        />,
      );
    });
    expect(host!.querySelector('[data-testid="futures-subject-avatar"]')).not.toBeNull();
  });

  it("FeedCard FuturesFeedCard renders posters only when row art is present (#15083)", async () => {
    const withArtData = makeFilmDistributionFuturesData({ withArt: true });
    root = createRoot(host!);
    await act(async () => {
      root!.render(<FeedCard item={makeFuturesItem(withArtData)} />);
    });

    const boardPosters = Array.from(host!.querySelectorAll<HTMLImageElement>('[data-testid="feed-board-row-poster"]'));
    expect(boardPosters).toHaveLength(2);
    expect(host!.querySelectorAll('[data-testid="feed-board-row-poster-spacer"]')).toHaveLength(2);
    expect(boardPosters[0].getAttribute("src")).toBe("https://image.tmdb.org/t/p/w500/harbor-lantern.jpg");
    expect(boardPosters[1].getAttribute("src")).toBe("https://image.tmdb.org/t/p/w500/velvet-compass.jpg");

    const noArtData = makeFilmDistributionFuturesData({ withArt: false });
    await act(async () => {
      root!.render(<FeedCard item={makeFuturesItem(noArtData)} />);
    });
    expect(host!.querySelectorAll('[data-testid="feed-board-row-poster"]')).toHaveLength(0);
    expect(host!.querySelectorAll('[data-testid="feed-board-row-poster-spacer"]')).toHaveLength(0);
  });

  it("RoundupCard renders TMDB posters from box_office_card.art only where present (#15079)", async () => {
    const collectionRef: FeedThemeCollectionRef = {
      slug: "autumn-opening-box-office",
      name: "Opening weekend box office",
      revision: 1,
      collection_count: 3,
    };
    const filmContract: FeedRoundupContract = {
      kicker: "BOX OFFICE",
      footer: "Opening weekend range",
      rows: [
        {
          market_id: 77001,
          label: "Harbor Lantern · $45M+",
          probability: 0.62,
          rendered_percent: 62,
          observed_at: STATIC_NOW_ISO,
          box_office_card: {
            film_title: "Harbor Lantern",
            art: {
              url: "https://image.tmdb.org/t/p/w500/harbor-lantern.jpg",
              kind: "tmdb_poster",
              detail: "2025",
            },
          },
        },
        {
          market_id: 77002,
          label: "Copper Horizon · $30M+",
          probability: 0.41,
          rendered_percent: 41,
          observed_at: STATIC_NOW_ISO,
          art: {
            url: "https://image.tmdb.org/t/p/w500/copper-horizon.jpg",
            kind: "tmdb_poster",
            detail: "2025",
          },
        },
        {
          market_id: 77003,
          label: "Paper Comet · $20M+",
          probability: 0.25,
          rendered_percent: 25,
          observed_at: STATIC_NOW_ISO,
        },
      ],
    };

    root = createRoot(host!);
    await act(async () => {
      root!.render(
        <RoundupCard
          title="Opening weekend box office"
          contract={filmContract}
          collectionRef={collectionRef}
          items={[]}
          bundleId="roundup:autumn-opening-box-office"
          nowMs={STATIC_NOW_MS}
          previewOnly
        />,
      );
    });

    const rows = Array.from(host!.querySelectorAll('[data-testid="roundup-row"]'));
    expect(rows).toHaveLength(3);
    const poster0 = rows[0].querySelector<HTMLImageElement>('[data-testid="roundup-row-poster"]');
    const poster1 = rows[1].querySelector<HTMLImageElement>('[data-testid="roundup-row-poster"]');
    const poster2 = rows[2].querySelector<HTMLImageElement>('[data-testid="roundup-row-poster"]');
    expect(poster0?.getAttribute("src")).toBe("https://image.tmdb.org/t/p/w500/harbor-lantern.jpg");
    expect(poster1?.getAttribute("src")).toBe("https://image.tmdb.org/t/p/w500/copper-horizon.jpg");
    expect(poster2).toBeNull();
    expect(rows[2].querySelector('[data-testid="roundup-row-poster-spacer"]')).not.toBeNull();
  });
});
