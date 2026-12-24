import type { Metadata } from "next";
import { redirect } from "next/navigation";
import type { EventDetailResponse } from "@/lib/types";
import { buildShareUrl } from "@/lib/share";
import { APP_STORE_CAMPAIGNS, smartAppBannerContent } from "@/lib/brandCopy";
import {
  buildEventShareCopy,
  isFinishedForShare,
  withSiteSuffix,
} from "@/lib/eventShareMeta";
import {
  isTournamentSportKey,
  resolveEventOutcome,
  type SettledOutcome,
} from "@/lib/eventOutcome";
import type { EventTournamentResponse } from "@/lib/types";
import EventBootScript from "@/components/event/EventBootScript";
import {
  unresolvedMetadata,
  unresolvedPath,
  type ResolutionFailure,
} from "@/lib/unresolvedShareMeta";
import { withMetadataTimeout } from "@/lib/metadataFetch";

/** The event, or WHY there is no event — #5840 needs the two apart. */
type EventLookup =
  | { ok: true; event: EventDetailResponse }
  | { ok: false; failure: ResolutionFailure };

const API_URL = (process.env.NEXT_PUBLIC_API_URL || "https://api.bainluck.com").replace(/\/$/, "");

/**
 * #5840: a 404 and a bad minute are NOT the same answer.
 *
 * This used to return `null` for both, and the miss branch then claimed the
 * game did not exist. Claiming absence on a 500 or a dropped connection would
 * `noindex` a real game for as long as the failure lasted, so absence is
 * claimed only on a 404 — the one status that means it — or on a segment that
 * could never be an id at all.
 */
async function fetchEvent(id: string): Promise<EventLookup> {
  const eventId = Number.parseInt(id, 10);
  if (!Number.isFinite(eventId) || eventId <= 0) {
    return { ok: false, failure: "not-found" };
  }

  try {
    // #14065: never serve a stale previous-visit Data Cache entry on a quiet
    // game; `cache: "no-store"` reads live on first visit within a 2s budget.
    return await withMetadataTimeout(async (signal) => {
      const response = await fetch(`${API_URL}/api/events/${eventId}`, {
        cache: "no-store",
        signal,
      });
      if (response.status === 404) return { ok: false, failure: "not-found" };
      if (!response.ok) return { ok: false, failure: "unavailable" };
      return { ok: true, event: await response.json() };
    });
  } catch {
    return { ok: false, failure: "unavailable" };
  }
}

/**
 * #15307: the game an old link leads to, when its row was merged into another.
 *
 * Asked only after the game's own address answered 404, so a page that exists
 * pays nothing. The server names a game only from the merge's own record, never
 * from matching teams; anything but a clear answer keeps today's "not found".
 */
async function fetchMovedGame(id: string): Promise<number | null> {
  const eventId = Number.parseInt(id, 10);
  if (!Number.isFinite(eventId) || eventId <= 0) return null;

  try {
    return await withMetadataTimeout(async (signal) => {
      const response = await fetch(`${API_URL}/api/events/${eventId}/moved`, {
        cache: "no-store",
        signal,
      });
      if (!response.ok) return null;
      const movedTo: unknown = (await response.json())?.moved_to;
      return typeof movedTo === "number" &&
        Number.isSafeInteger(movedTo) &&
        movedTo > 0 &&
        movedTo !== eventId
        ? movedTo
        : null;
    });
  } catch {
    return null;
  }
}

/**
 * The tournament container's decided result, for the metadata's rung 2.
 *
 * Asked ONLY for a finished event in a tournament sport — the same `eligible`
 * test `TournamentExtensions` uses, so this never fires on a Lakers game and
 * never costs a scheduled page anything. The route is the one the page itself
 * already calls and is cached for 180s upstream, so on a warm path this is a
 * cache read rather than a second build of the hub.
 *
 * Every failure returns `null`, which the ladder treats as "this rung did not
 * answer" — a metadata request must never take the page down over a section.
 */
async function fetchTournamentResult(
  event: EventDetailResponse,
): Promise<EventTournamentResponse["result"] | null> {
  if (!isFinishedForShare(event)) return null;
  if (!isTournamentSportKey(event.sport)) return null;

  try {
    return await withMetadataTimeout(async (signal) => {
      const response = await fetch(
        `${API_URL}/api/tournaments/by-event/${event.id}`,
        { cache: "no-store", signal },
      );
      if (!response.ok) return null;
      const payload: EventTournamentResponse = await response.json();
      return payload?.result ?? null;
    });
  } catch {
    return null;
  }
}

export async function generateMetadata({
  params,
}: {
  params: Promise<{ id: string }>;
}): Promise<Metadata> {
  const { id } = await params;
  const lookup = await fetchEvent(id);
  if (!lookup.ok) {
    // Here and not in the layout's body: this read already has the 404 in hand,
    // and the body must not wait for a fetch (see EventDetailLayout below).
    const movedTo =
      lookup.failure === "not-found" ? await fetchMovedGame(id) : null;
    if (movedTo) redirect(`/events/${movedTo}`);
    // #5840 — this branch used to return title+description and nothing else, so
    // Next inherited the root's `canonical: "/"` and `og:url: "/"` and a dead
    // game link previewed as the Bain Luck home page. Its title also carried a
    // suffix the root template appends again: `Event Odds - Bain Luck | Bain Luck`.
    // #5846 — the 4th argument, and why it is not cosmetic. Next's
    // `opengraph-image.tsx` file convention overrides `og:image` and NOT
    // `twitter:image`, so with nothing passed here a dead link shipped two
    // different pictures. Measured on production 2026-09-13 11:49:13Z:
    //
    //   og:image       …/events/99999999/opengraph-image?509a39…
    //   twitter:image  https://www.bainluck.com/opengraph-image
    //
    // X reads the `twitter:` namespace, so the same rotted link previewed as
    // this route's own card in Slack and as the HOME PAGE on X — the split
    // #5888 closed for `/tournaments` and `/event`, one namespace over.
    const deadPath = unresolvedPath("events", id);
    return unresolvedMetadata(
      deadPath,
      "game",
      lookup.failure,
      buildShareUrl(`${deadPath}/opengraph-image`),
    );
  }

  const event = lookup.event;

  // Q441/#1495: a settled event leads with the RESULT, not with the last price
  // captured before the final whistle. The copy decision lives in a pure module so
  // it is testable without a browser; this layout only wires it.
  const matchup = `${event.away_team} vs ${event.home_team}`;

  // CERT-1938: ask the SAME authority ladder the visible hero asks, so the tab and
  // the page cannot disagree about who won. `lib/eventOutcome` owns the order.
  //
  // The score rung is fed STRICTLY: scores go in only when the backend has already
  // stamped `hero_probability_source === "settled"`, which it does only for
  // `completed` with a real completion timestamp. Handing it `event.home_score`
  // unconditionally would re-admit `closed`'s frozen mid-game scores — measured to
  // invert the winner in 2 of 8 sampled rows — through the ladder's front door.
  // The tournament rung has no such problem: it is an independent authority that
  // names a winner outright, so it is trusted for `closed` too.
  const tournamentResult = await fetchTournamentResult(event);
  const scoresAreTrusted = event.hero_probability_source === "settled";
  const outcome: SettledOutcome | null = resolveEventOutcome({
    isFinished: isFinishedForShare(event),
    homeTeam: event.home_team,
    awayTeam: event.away_team,
    homeScore: scoresAreTrusted ? event.home_score ?? null : null,
    awayScore: scoresAreTrusted ? event.away_score ?? null : null,
    tournamentResult,
    linescore: event.linescore,
    sportKey: event.sport_key || event.sport,
  });

  const { title, description } = buildEventShareCopy(event, outcome);
  // The root layout's metadata template is `%s | Bain Luck`, so `title` must NOT
  // carry a suffix — appending one here is what printed `| Bain Luck | Bain Luck`
  // on every event page. og:/twitter: bypass the template and so add it explicitly.
  const socialTitle = withSiteSuffix(title);
  const url = buildShareUrl(`/events/${event.id}`);
  const image = buildShareUrl(`/events/${event.id}/opengraph-image`);

  return {
    title,
    description,
    alternates: { canonical: url },
    // #12311: replaces the root layout's banner key (`other` merges by key), so
    // the page still carries one banner tag, now with its own campaign and URL.
    other: {
      "apple-itunes-app": smartAppBannerContent(APP_STORE_CAMPAIGNS.bannerEventPage, url),
    },
    openGraph: {
      title: socialTitle,
      description,
      url,
      siteName: "Bain Luck",
      type: "article",
      images: [{ url: image, alt: matchup, width: 1200, height: 630 }],
    },
    twitter: {
      card: "summary_large_image",
      title: socialTitle,
      description,
      images: [image],
    },
  };
}

/**
 * LAT-P219 (#2846) — the boot script is rendered by the LAYOUT, not by the page.
 *
 * The other three boots (`/discover`, `/sports`, `/tournaments/{slug}`) sit inside their page's own
 * JSX, which works because those pages render one tree. `app/events/[id]/page.tsx` does not: it is a
 * `"use client"` page whose FIRST render — the one the server emits into the HTML — takes an early
 * `if (eventLoading)` return that paints a `LoadingSpinner` and nothing else. A boot script placed in
 * the page's main return would therefore never appear in the server-rendered document, never
 * execute, and never park anything, while every unit test that renders the loaded state still
 * passed. Putting it in the layout removes the dependency on which branch the page takes.
 */
export default async function EventDetailLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const eventId = Number.parseInt(id, 10);
  const bootable = Number.isFinite(eventId) && eventId > 0;

  return (
    <>
      {bootable && <EventBootScript eventId={eventId} />}
      {children}
    </>
  );
}
