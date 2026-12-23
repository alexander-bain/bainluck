// #12430: a page for one year's ceremony prints that year's date.
//
// An awards page serves no date of its own, so its header borrows one from the
// competition block. It borrowed `next_edition`, which is this page's own year only
// until the ceremony is over: the day after, "The Oscars 2027" would have carried
// the date of the 2028 show. The block now names the edition the page IS.

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import sourceFixture from "../fixtures/awardsCategoryTruth5349.SYNTHETIC.json";
import type { CompetitionEdition, EventConceptResponse } from "@/lib/types";

let mockEnvelope: EventConceptResponse;
jest.mock("next/navigation", () => ({
  useParams: () => ({ domain: "awards", slug: "oscars-2026" }),
  useRouter: () => ({ replace: () => {} }),
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ children, ...props }: { children: React.ReactNode }) => <a {...props}>{children}</a>,
}));
jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown[]) => ({
    data: key?.[0] === "event-concept" ? mockEnvelope : null,
    error: null,
    isLoading: false,
  }),
}));
jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
}));
jest.mock("@/lib/api", () => ({
  fetchEventConcept: () => Promise.resolve(null),
  fetchFuturesHistory: () => Promise.resolve(null),
  formatProbability: (p: number | null) => (p == null ? "—" : `${Math.round(p * 100)}%`),
}));

import EventConceptPage from "@/app/event/[domain]/[slug]/page";
import { headerEdition } from "@/lib/eventConceptDisplay";

const edition = (
  slug: string,
  day: string,
  date_confidence: "confirmed" | "approximate" = "confirmed",
): CompetitionEdition => ({
  name: slug,
  slug,
  concept_key: `event:awards:${slug}`,
  start: day,
  end: day,
  date_confidence,
});

const THIS_YEAR = edition("oscars-2020", "2020-02-09");
const NEXT_YEAR = edition("oscars-2021", "2021-04-25");

function headerOf(competition: EventConceptResponse["competition"]): string {
  mockEnvelope = JSON.parse(JSON.stringify(sourceFixture)) as EventConceptResponse;
  mockEnvelope.event = { ...mockEnvelope.event, start_date: null, end_date: null };
  mockEnvelope.competition = competition;
  const html = renderToStaticMarkup(<EventConceptPage />);
  return html.slice(html.indexOf("<header"), html.indexOf("</header>"));
}

const block = (extra: Partial<NonNullable<EventConceptResponse["competition"]>>) => ({
  slug: "academy-awards",
  name: "The Oscars",
  domain: "awards",
  ...extra,
});

test("after the ceremony the page still prints its own year, never the next one's", () => {
  const header = headerOf(
    block({ edition: THIS_YEAR, next_edition: NEXT_YEAR, last_edition: THIS_YEAR }),
  );
  expect(header).toContain("February 9, 2020");
  expect(header).not.toContain("2021");
});

test("before the ceremony the page prints the same date", () => {
  const header = headerOf(block({ edition: THIS_YEAR, next_edition: THIS_YEAR, last_edition: null }));
  expect(header).toContain("February 9, 2020");
});

test("a date nobody has announced is still only its month", () => {
  const guess = edition("oscars-2020", "2020-02-09", "approximate");
  const header = headerOf(block({ edition: guess, next_edition: guess, last_edition: null }));
  expect(header).toContain("February 2020");
  expect(header).not.toContain("February 9");
});

test("control: a standing page is no edition in particular and keeps the next one", () => {
  expect(headerOf(block({ edition: null, next_edition: NEXT_YEAR }))).toContain("April 25, 2021");
});

test("control: an envelope cached before the field existed reads as it did", () => {
  expect(headerEdition(block({ next_edition: NEXT_YEAR }))).toBe(NEXT_YEAR);
  expect(headerEdition(null)).toBeNull();
  expect(headerEdition(undefined)).toBeNull();
});
