import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import type { FeedItem } from "@/lib/types";

const capturedPageShares: { title: string; shareSentence?: string | null; path: string }[] = [];
let mockStreamItems: { item?: FeedItem }[] = [];

jest.mock("@/lib/api", () => ({
  API_URL: "http://fixture.invalid",
  fetchPairedMetricsByCeremony: jest.fn(async () => ({ sets: [] })),
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...props }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...props}>{children}</a>
  ),
}));
jest.mock("@/components/collections/CollectionMemberCard", () => ({
  CollectionMemberCard: ({ member }: { member: { href: string; key: string } }) => (
    <a href={member.href} data-testid={`member-${member.key}`}>{member.key}</a>
  ),
}));
jest.mock("@/components/PageShareControl", () => ({
  __esModule: true,
  default: (props: { title: string; shareSentence?: string | null; path: string }) => {
    capturedPageShares.push({
      title: props.title,
      shareSentence: props.shareSentence,
      path: props.path,
    });
    return <div data-testid="page-share-control" data-sentence={props.shareSentence ?? ""} />;
  },
}));
jest.mock("@/hooks/useDiscoverPriceStream", () => ({
  useDiscoverPriceStream: () => ({
    items: mockStreamItems,
    setPriceVisibility: jest.fn(),
  }),
}));

import CollectionHub from "@/components/collections/CollectionHub";
import { forgetAcceptedCollections, parseCollection } from "@/lib/collections";

describe("CollectionHub share sentence uses open leader and live streamed prices", () => {
  beforeEach(() => {
    capturedPageShares.length = 0;
    mockStreamItems = [];
    forgetAcceptedCollections();
  });

  afterEach(() => {
    forgetAcceptedCollections();
  });

  function buildComparisonHub(slug: string, members: Record<string, unknown>[]) {
    return parseCollection(
      {
        state: "published",
        slug,
        revision: 901,
        container: {
          slug,
          name: "Best Picture Winner 2027",
          short_name: "Oscars Best Picture",
          kind: "roundup",
          category: "entertainment",
          status: "open",
        },
        sections: [
          {
            class: "deadline_2027_03_01",
            title: "Contenders",
            layout: "field",
            count: members.length,
            members,
          },
        ],
      },
      slug,
    );
  }

  it("ignores settled members, picks highest open leader, and updates from live price stream", () => {
    const slug = "oscars-best-picture-14758";
    const hub = buildComparisonHub(slug, [
      {
        type: "market",
        id: 101,
        short_label: "Already Decided Film",
        destination: { kind: "market", id: 101, web: "/futures/101", api: "/api/futures/101" },
        card: {
          id: 101,
          name: "Will Already Decided Film win Best Picture?",
          short_label: "Already Decided Film",
          status: "settled",
          settled_winner: "No",
          top_outcomes: [
            { id: 1, name: "No", probability: 1.0, rendered_percent: 100 },
            { id: 2, name: "Yes", probability: 0.0, rendered_percent: 0 },
          ],
        },
      },
      {
        type: "market",
        id: 102,
        short_label: "Runner Up Film",
        destination: { kind: "market", id: 102, web: "/futures/102", api: "/api/futures/102" },
        card: {
          id: 102,
          name: "Will Runner Up Film win Best Picture?",
          short_label: "Runner Up Film",
          status: "open",
          top_outcomes: [
            { id: 3, name: "Yes", probability: 0.18, rendered_percent: 18 },
            { id: 4, name: "No", probability: 0.82, rendered_percent: 82 },
          ],
        },
      },
      {
        type: "market",
        id: 103,
        short_label: "Open Frontrunner",
        destination: { kind: "market", id: 103, web: "/futures/103", api: "/api/futures/103" },
        card: {
          id: 103,
          name: "Will Open Frontrunner win Best Picture?",
          short_label: "Open Frontrunner",
          status: "open",
          top_outcomes: [
            { id: 5, name: "Yes", probability: 0.25, rendered_percent: 25 },
            { id: 6, name: "No", probability: 0.75, rendered_percent: 75 },
          ],
        },
      },
    ]);

    renderToStaticMarkup(<CollectionHub slug={slug} initialHub={hub} />);
    expect(capturedPageShares.at(-1)?.shareSentence).toBe(
      "Oscars Best Picture: Open Frontrunner, 25% chance.",
    );

    mockStreamItems = [
      {
        item: {
          type: "futures",
          id: 103,
          data: {
            id: 103,
            name: "Will Open Frontrunner win Best Picture?",
            short_label: "Open Frontrunner",
            status: "open",
            top_outcomes: [
              { id: 5, name: "Yes", probability: 0.61, rendered_percent: 61 },
              { id: 6, name: "No", probability: 0.39, rendered_percent: 39 },
            ],
          },
        } as unknown as FeedItem,
      },
    ];

    renderToStaticMarkup(<CollectionHub slug={slug} initialHub={hub} />);
    expect(capturedPageShares.at(-1)?.shareSentence).toBe(
      "Oscars Best Picture: Open Frontrunner, 61% chance.",
    );
  });

  it("falls back when all set members are settled so historical winners never read as an open chance", () => {
    const slug = "oscars-best-picture-all-settled";
    const hub = buildComparisonHub(slug, [
      {
        type: "market",
        id: 201,
        short_label: "Former Contender",
        destination: { kind: "market", id: 201, web: "/futures/201", api: "/api/futures/201" },
        card: {
          id: 201,
          name: "Oscars Best Picture Winner",
          status: "settled",
          top_outcomes: [{ id: 1, name: "Former Contender", probability: 1.0, rendered_percent: 100 }],
        },
      },
    ]);

    renderToStaticMarkup(<CollectionHub slug={slug} initialHub={hub} />);
    expect(capturedPageShares.at(-1)?.shareSentence).toBe("Oscars Best Picture on Bain Luck.");
  });
});
