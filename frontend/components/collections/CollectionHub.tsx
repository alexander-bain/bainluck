"use client";

import Link from "next/link";
import MachineryExplanation from "./MachineryExplanation";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { CollectionWeekNavigation } from "./CollectionWeekNavigation";
import { CollectionMemberCard } from "./CollectionMemberCard";
import { KitContainerPageView } from "./KitContainerPageView";
import HubStoryPanel from "./HubStoryPanel";
import {
  fetchLiveKeptCollection,
  liveCollectionMatchesSlug,
  type LiveKeptCollectionSpec,
} from "@/lib/liveCollections";
import PartyControlRow from "@/components/politics/PartyControlRow";
import { MidtermsAtlasChamberControl, MidtermsAtlasMemberCard } from "./MidtermsAtlasSection";
import { useAtlasPageOptIn } from "@/components/atlas/CategoryAtlasComponents";
import AwardCategoryPairedCard from "@/components/discover/forms/AwardCategoryPairedCard";
import MachinerySectionRenderer, {
  isMachinerySlice1Enabled,
} from "./MachinerySectionRenderer";
import { fetchPairedMetricsByCeremony } from "@/lib/api";
import { APP_STORE_CAMPAIGNS, appStoreCampaignUrl } from "@/lib/brandCopy";
import { AsOfStamp } from "@/components/AsOfStamp";
import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import PageShareControl from "@/components/PageShareControl";
import {
  buildCollectionPageShareSentence,
  toBundleShareMemberFromFutures,
  type BundleShareMember,
} from "@/lib/share";
import type { PairedMetricSet } from "@/lib/discover/visualForms";
import type { FeedFuturesData, FeedItem } from "@/lib/types";
import { useDiscoverPriceStream } from "@/hooks/useDiscoverPriceStream";
import { usePairedMetricSetStream } from "@/hooks/usePairedMetricSetStream";
import { usePriceVisibility } from "@/hooks/usePriceVisibility";
import { patchMachineryVisualBlock } from "@/lib/machineryVisualBlockPatch";
import {
  explanationRepeatsCardNumbers,
  isComparisonOrderStillTrue,
  isDiscoverCollectionExplanationsEnabled,
} from "@/lib/discover/collectionExplanation";
import { priceKey } from "@/lib/discover/priceRefresh";
import ReminderStoryAnswerCard from "@/components/ReminderStoryAnswerCard";
import {
  acceptedCollection, collectionMemberDomId, collectionReadAdmitted, collectionRefreshInterval, containerPath, fetchCollection, MACHINERY_SLUG_PREFIX, openCollectionRead, publicContainerSlug, reconcileCollectionContext,
  isEventHubSlug,
  isNflWeekCollectionSlug, pricedCollectionMember, relatedMarketLinks, servedSettledMember, settleCollectionPage, settleCollectionRead,
  type CollectionHub as Hub, type CollectionMember, type CollectionPageRequest, type CollectionReadingContext,
  type CollectionWeekNavigation as WeekNavigation,
} from "@/lib/collections";

const storageKey = (slug: string) => `collection-reading:${slug}`;
/** #13772: served beside `sets`; absent from an older server, then nothing is drawn. */
const acrossShowsOf = (res: unknown): PairedMetricSet[] =>
  (res as { across_shows?: PairedMetricSet[] }).across_shows ?? [];

/**
 * #10090: tells the price stream this member is on screen, so it is re-read
 * and streamed like a Discover card (the same `usePriceVisibility` rule).
 */
function PricedMemberShell({ owner, item, report, children }: {
  owner: string;
  item: FeedItem;
  report: (owner: string, keys: string[], visible: boolean) => void;
  children: ReactNode;
}) {
  const items = useMemo(() => [item], [item]);
  const ref = usePriceVisibility(owner, items, report);
  return <div ref={ref}>{children}</div>;
}

function PricedSectionShell({ owner, members, report, children }: {
  owner: string;
  members: CollectionMember[];
  report: (owner: string, keys: string[], visible: boolean) => void;
  children: ReactNode;
}) {
  const items = useMemo(() => members.map((m) => m.item), [members]);
  const ref = usePriceVisibility(owner, items, report);
  return <div ref={ref}>{children}</div>;
}

export default function CollectionHub({
  slug,
  initialHub = null,
  initialLiveCollection = null,
  initialNavigation = null,
}: {
  slug: string;
  initialHub?: Hub | null;
  initialLiveCollection?: LiveKeptCollectionSpec | null;
  initialNavigation?: WeekNavigation | null;
}) {
  const atlasEnabled = useAtlasPageOptIn();
  const seededHub = initialHub?.slug === slug ? initialHub : acceptedCollection(slug);
  // An unavailable generated page is authoritative too. Do not repeat its
  // server read during hydration or attempt to resolve a legacy collection.
  const hasInitialPage = initialHub?.slug === slug && (initialHub.state === "published" || isEventHubSlug(slug));
  const seededLive =
    initialLiveCollection && liveCollectionMatchesSlug(initialLiveCollection, slug)
      ? initialLiveCollection
      : null;
  const [hub, setHub] = useState<Hub | null>(() => seededHub);
  const [liveCollection, setLiveCollection] = useState<LiveKeptCollectionSpec | null>(() => seededLive);
  const [error, setError] = useState<string | null>(null);
  const [fetching, setFetching] = useState(() => !hasInitialPage && !seededLive);
  const [isAndroid, setIsAndroid] = useState(false);
  const [navigationRead, setNavigationRead] = useState(0);
  const [paging, setPaging] = useState(false);
  const [pageError, setPageError] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);
  const pageRequest = useRef<AbortController | null>(null);
  const latest = useRef<Hub | null>(hub);
  const latestLive = useRef<LiveKeptCollectionSpec | null>(liveCollection);
  const restoredRevision = useRef<string | null>(null);
  const restoredMember = useRef<string | null>(null);
  const userMoved = useRef(false);
  const pendingRestore = useRef<{ memberKey: string; offset: number } | null>(null);
  const consumedInitialHub = useRef<Hub | null>(null);
  const consumedInitialLive = useRef<LiveKeptCollectionSpec | null>(null);

  useEffect(() => {
    if (typeof navigator !== "undefined" && /android/i.test(navigator.userAgent)) {
      setIsAndroid(true);
    }
  }, []);

  const load = useCallback(async () => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    const ticket = openCollectionRead();
    setFetching(true);
    setNavigationRead((value) => value + 1);
    const timeout = window.setTimeout(() => controller.abort(), 12000);
    try {
      const fresh = await fetchCollection(slug, controller.signal);
      if (request.current !== controller || !collectionReadAdmitted(slug, ticket)) return;
      if (fresh.state === "unavailable" && !isEventHubSlug(slug)) {
        const liveMatch = await fetchLiveKeptCollection(slug, controller.signal);
        if (request.current !== controller || !collectionReadAdmitted(slug, ticket)) return;
        if (liveMatch) {
          pageRequest.current?.abort();
          pageRequest.current = null;
          setPaging(false);
          latestLive.current = liveMatch;
          setLiveCollection(liveMatch);
          latest.current = null;
          setHub(null);
          setError(null);
          setPageError(null);
          return;
        }
      }
      latestLive.current = null;
      setLiveCollection(null);
      const next = settleCollectionRead(slug, { hub: fresh });
      if (next.hub?.revision !== latest.current?.revision || next.hub?.state !== "published") {
        pageRequest.current?.abort(); pageRequest.current = null; setPaging(false);
      }
      latest.current = next.hub?.slug === slug ? next.hub : null;
      setHub(next.hub); setError(next.error); setPageError(null);
    } catch {
      if (request.current !== controller || !collectionReadAdmitted(slug, ticket)) return;
      if (latestLive.current && liveCollectionMatchesSlug(latestLive.current, slug)) {
        setLiveCollection(latestLive.current);
        setHub(null);
        setError("Couldn't load this collection. Please try again.");
        return;
      }
      // A failed read is not a withdrawal: keep this slug's last accepted hub
      // (with an honest error) or, with none, show the error alone.
      const next = settleCollectionRead(slug, { failed: true });
      latest.current = next.hub?.slug === slug ? next.hub : null;
      setHub(next.hub); setError(next.error);
    } finally {
      window.clearTimeout(timeout);
      if (request.current === controller) setFetching(false);
    }
  }, [slug]);

  useEffect(() => {
    restoredRevision.current = null; restoredMember.current = null; userMoved.current = false; pendingRestore.current = null;
    setError(null); setPageError(null); setPaging(false);
    const hasFreshServerHub = hasInitialPage && consumedInitialHub.current !== initialHub;
    const hasFreshServerLive =
      !hasFreshServerHub &&
      initialLiveCollection !== null &&
      liveCollectionMatchesSlug(initialLiveCollection, slug) &&
      consumedInitialLive.current !== initialLiveCollection;
    if (hasFreshServerHub) {
      consumedInitialHub.current = initialHub;
      latestLive.current = null;
      setLiveCollection(null);
      const settled = settleCollectionRead(slug, { hub: initialHub });
      latest.current = settled.hub?.slug === slug ? settled.hub : null;
      setHub(settled.hub);
      setFetching(false);
      setNavigationRead((value) => value + 1);
    } else if (hasFreshServerLive) {
      consumedInitialLive.current = initialLiveCollection;
      latestLive.current = initialLiveCollection;
      setLiveCollection(initialLiveCollection);
      latest.current = null;
      setHub(null);
      setFetching(false);
      setNavigationRead((value) => value + 1);
    } else {
      setLiveCollection(null);
      setHub(acceptedCollection(slug));
      void load();
    }
    const freshRead = () => { if (document.visibilityState !== "hidden") void load(); };
    window.addEventListener("focus", freshRead);
    window.addEventListener("pageshow", freshRead);
    return () => {
      request.current?.abort(); request.current = null; pageRequest.current?.abort(); pageRequest.current = null;
      window.removeEventListener("focus", freshRead); window.removeEventListener("pageshow", freshRead);
    };
  }, [hasInitialPage, initialHub, initialLiveCollection, load, slug]);

  // Never draw another slug's hub, even for the frame before the reset effect.
  const shown = hub?.slug === slug ? hub : null;
  latest.current = shown;
  const liveFallback =
    (!shown || shown.state === "unavailable") &&
    liveCollection !== null &&
    liveCollectionMatchesSlug(liveCollection, slug)
      ? liveCollection
      : null;
  latestLive.current = liveFallback;
  const shownLive = shown?.eventKit ?? liveFallback;

  // Keep the browser tab title aligned with the loaded collection when SSR timed out
  // and rendered the generic "Collection" fallback title.
  useEffect(() => {
    const pageTitle = shown?.title ?? shownLive?.title;
    if (pageTitle) {
      document.title = `${pageTitle} | Bain Luck`;
    } else if (isEventHubSlug(slug)) {
      document.title = "Collection | Bain Luck";
    }
  }, [shown?.title, shownLive?.title, slug]);

  // #12577: Oscars collection surfaces paired Nominated % + Wins % category cards with posters
  const isOscarsHub = slug === "oscars-2027" || slug === "oscars" || slug === "the-oscars";
  const [oscarsPairedSets, setOscarsPairedSets] = useState<PairedMetricSet[]>([]);
  // #13772: one award at two shows (a film's Golden Globe chance beside its Oscar chance).
  const [acrossShowsSets, setAcrossShowsSets] = useState<PairedMetricSet[]>([]);
  useEffect(() => {
    if (!isOscarsHub) {
      setOscarsPairedSets([]);
      setAcrossShowsSets([]);
      return;
    }
    const ctrl = new AbortController();
    fetchPairedMetricsByCeremony("oscars", ctrl.signal)
      .then((res) => {
        if (ctrl.signal.aborted) return;
        setOscarsPairedSets(res.sets ?? []);
        setAcrossShowsSets(acrossShowsOf(res));
      })
      .catch(() => {
        if (ctrl.signal.aborted) return;
        setOscarsPairedSets([]);
        setAcrossShowsSets([]);
      });
    return () => ctrl.abort();
  }, [isOscarsHub]);

  const isMachineryCollection =
    Boolean(shown?.storedSlug?.startsWith(MACHINERY_SLUG_PREFIX)) ||
    slug.startsWith(MACHINERY_SLUG_PREFIX);
  const allowMachineryBlocks = isMachinerySlice1Enabled() || isMachineryCollection;
  const machinerySectionsActive =
    allowMachineryBlocks && Boolean(shown?.sections.some((s) => s.visualBlock));
  const machineryReadIncomplete =
    isMachineryCollection &&
    Boolean(
      shown &&
        (shown.state !== "published" ||
          Boolean(shown.note) ||
          shown.sections.length === 0),
    );

  const activePairedSets: PairedMetricSet[] = useMemo(() => {
    if (machinerySectionsActive) return [];
    if (isOscarsHub && oscarsPairedSets.length > 0) return oscarsPairedSets;
    if (shown?.pairedMetricSet) return [shown.pairedMetricSet];
    return [];
  }, [machinerySectionsActive, isOscarsHub, oscarsPairedSets, shown?.pairedMetricSet]);

  const machineryPairedSets: PairedMetricSet[] = useMemo(() => {
    if (!allowMachineryBlocks || !shown?.sections) return [];
    return shown.sections.flatMap((s) =>
      s.visualBlock?.form_id === "paired_stage_bars" && s.visualBlock.paired_metric_set
        ? [s.visualBlock.paired_metric_set]
        : [],
    );
  }, [allowMachineryBlocks, shown?.sections]);

  const pairedStreamSets = useMemo(
    () => [...activePairedSets, ...machineryPairedSets, ...acrossShowsSets],
    [activePairedSets, machineryPairedSets, acrossShowsSets],
  );
  const refreshPairedSets = useCallback(() => {
    if (isOscarsHub && oscarsPairedSets.length > 0) {
      void fetchPairedMetricsByCeremony("oscars")
        .then((res) => {
          setOscarsPairedSets(res.sets ?? []);
          setAcrossShowsSets(acrossShowsOf(res));
        })
        .catch(() => {
          // Transient paired-metrics refresh failure keeps current served sets.
        });
      return;
    }
    void load();
  }, [isOscarsHub, oscarsPairedSets.length, load]);
  usePairedMetricSetStream(pairedStreamSets, refreshPairedSets, !machineryReadIncomplete);

  const pairedCoveredMarketIds = useMemo(() => {
    const ids = new Set<number>();
    for (const ps of activePairedSets) {
      if (ps.stage_1_market?.id) ids.add(ps.stage_1_market.id);
      if (ps.stage_1_market?.companion_polymarket_id) ids.add(ps.stage_1_market.companion_polymarket_id);
      if (ps.stage_2_market?.id) ids.add(ps.stage_2_market.id);
    }
    return ids;
  }, [activePairedSets]);

  // #10090: the same price stream Discover and Sports run. On-screen members
  // get a fresh price read, then live pushes (event frames, market
  // invalidations) re-read them within seconds. A futures-only collection had
  // no refresh at all (`collectionRefreshInterval` is 0 without games).
  // A collection reads the same for every reader, so the book is keyed on the
  // slug rather than the signed-in user: a new slug starts from its own prices.
  // A member already settled by the official result keeps its winner, so it
  // is never read (`servedSettledMember`).
  const priceGroups = useMemo(
    () => (shown?.members ?? [])
      .filter((member) => !servedSettledMember(member))
      .map((member) => ({ type: "single" as const, item: member.item })),
    [shown],
  );
  const streamed = useDiscoverPriceStream(priceGroups, `collection:${slug}`);
  const reportPriceVisibility = streamed.setPriceVisibility;
  const pricedByKey = useMemo(
    () => new Map(streamed.items.flatMap((group) => {
      const key = group.item ? priceKey(group.item) : null;
      return group.item && key ? [[key, group.item] as const] : [];
    })),
    [streamed.items],
  );
  const priced = (member: CollectionMember) => pricedCollectionMember(member, pricedByKey);

  // #9925: one more page of a theme collection, only when the reader asks.
  const loadMore = async () => {
    const base = latest.current;
    if (!base?.theme?.nextCursor || base.revision === null || pageRequest.current) return;
    const requested: CollectionPageRequest = { revision: base.revision, cursor: base.theme.nextCursor };
    const controller = new AbortController();
    pageRequest.current = controller;
    const ticket = openCollectionRead();
    setPaging(true); setPageError(null);
    const timeout = window.setTimeout(() => controller.abort(), 12000);
    try {
      const page = await fetchCollection(slug, controller.signal, requested);
      if (pageRequest.current !== controller || !latest.current || !collectionReadAdmitted(slug, ticket)) return;
      // Settled state is current at once, not at the next render: a second
      // answer in the same interval is admitted against it.
      const settled = settleCollectionPage(slug, latest.current, requested, page);
      latest.current = settled;
      setHub(settled); setError(null);
    } catch {
      // A failed page leaves every loaded question where it is.
      if (pageRequest.current === controller) setPageError("Couldn't load more markets. Please try again.");
    } finally {
      window.clearTimeout(timeout);
      if (pageRequest.current === controller) { pageRequest.current = null; setPaging(false); }
    }
  };
  const restoreTo = (key: string, offset: number): boolean => {
    const element = document.getElementById(collectionMemberDomId(key));
    if (element) window.scrollTo({ top: Math.max(0, window.scrollY + element.getBoundingClientRect().top - offset), behavior: "instant" });
    return !!element;
  };
  const interval = collectionRefreshInterval(shown);
  useEffect(() => {
    if (!interval) return;
    const timer = window.setInterval(() => { if (document.visibilityState !== "hidden") void load(); }, interval);
    return () => window.clearInterval(timer);
  }, [interval, load]);

  useEffect(() => {
    if (!shown) return;
    const revisionKey = `${shown.state}:${shown.revision ?? ""}`;
    if (restoredRevision.current === revisionKey) return;
    restoredRevision.current = revisionKey;
    let context: CollectionReadingContext | null = null;
    try {
      const raw = JSON.parse(sessionStorage.getItem(storageKey(slug)) ?? "null");
      context = reconcileCollectionContext(raw, shown);
      if (raw && typeof raw === "object" && (raw as { slug?: unknown }).slug === slug && !context?.memberKey) {
        sessionStorage.removeItem(storageKey(slug));
      }
    } catch { /* blocked/corrupt storage never stops browsing */ }
    pendingRestore.current = null;
    if (userMoved.current) return;
    // No disclosures to reopen since #10146, so the drawn layout is the one the reader left (#9982).
    if (context?.memberKey && restoreTo(context.memberKey, context.offset)) {
      restoredMember.current = context.memberKey;
      pendingRestore.current = { memberKey: context.memberKey, offset: context.offset };
    } else if (restoredMember.current !== null) {
      restoredMember.current = null;
      window.scrollTo({ top: 0, behavior: "instant" });
    }
  }, [shown, slug]);

  // #11555: the week links draw after their own read, above the games, so the
  // first restore lands short by their height. Once they settle the offset is
  // applied one more time — unless the reader has already moved the page.
  useEffect(() => {
    const release = () => { userMoved.current = true; pendingRestore.current = null; };
    const inputs = ["wheel", "touchstart", "pointerdown", "keydown"] as const;
    inputs.forEach((input) => window.addEventListener(input, release, { passive: true }));
    return () => { pendingRestore.current = null; inputs.forEach((input) => window.removeEventListener(input, release)); };
  }, [slug]);
  const settleWeekNavigation = () => {
    const pending = pendingRestore.current;
    pendingRestore.current = null;
    if (pending) restoreTo(pending.memberKey, pending.offset);
  };

  const remember = (key: string) => {
    const element = document.getElementById(collectionMemberDomId(key));
    const context: CollectionReadingContext = { slug, memberKey: key, offset: element?.getBoundingClientRect().top ?? 0, expanded: [] };
    try { sessionStorage.setItem(storageKey(slug), JSON.stringify(context)); } catch { /* browser Back remains available without storage */ }
  };

  const card = (member: CollectionMember, presentation?: string) => <div id={collectionMemberDomId(member.key)} key={member.key} data-collection-member={member.key} onClickCapture={(event) => {
    const anchor = (event.target as Element).closest("a");
    if (anchor?.getAttribute("href") === member.href) remember(member.key);
  }}><PricedMemberShell owner={member.key} item={member.item} report={reportPriceVisibility}>
    <CollectionMemberCard member={priced(member)} presentation={presentation} />
  </PricedMemberShell></div>;

  const control = (id: number) => {
    const served = shown?.members.find(m => m.id === id);
    if (!served) return null;
    const member = priced(served);
    const data = member.item.data as FeedFuturesData & { settled_winner?: string };
    const gop = data.top_outcomes.find(o => /^republican(?:s| party)?$|^gop$/i.test(o.name))?.probability;
    const dem = data.top_outcomes.find(o => /^democrat(?:s|ic(?: party)?)?$/i.test(o.name))?.probability;
    if (!data.settled_winner && (gop == null || dem == null)) return null;
    return { market_id: id, gop: (gop ?? 0) * 100, dem: (dem ?? 0) * 100, source: data.source ?? undefined, winner: data.settled_winner };
  };

  // Back from a market returns to its game, the drawn row it was listed under.
  const relatedLinks = (game: CollectionMember) => {
    const links = shown ? relatedMarketLinks(shown, game.key) : [];
    const secondary = shown ? relatedMarketLinks(shown, game.key, "secondary") : [];
    const list = (markets: CollectionMember[]) => <ul data-related-markets={game.key} className="divide-y divide-surface-border/60 rounded-card border border-surface-border bg-surface-card text-sm">
      {markets.map((market) => <li key={market.key}><Link href={market.href} data-related-market={market.key} onClick={() => remember(game.key)} className="flex justify-between gap-4 px-4 py-2.5 text-text-secondary hover:bg-surface-elevated hover:text-text-primary">
        <span className="min-w-0">{(market.item.data as FeedFuturesData).name}</span><span aria-hidden>›</span>
      </Link></li>)}
    </ul>;
    return <>
      {links.length > 0 && list(links)}
      {secondary.length > 0 && <details data-secondary-markets={game.key} className="rounded-card border border-surface-border bg-surface-card text-sm text-text-secondary">
        <summary className="cursor-pointer px-4 py-2.5">More linked markets</summary>
        {list(secondary)}
      </details>}
    </>;
  };

  const headerSubline = (() => {
    const candidate = shown?.subtitle ?? shown?.edition ?? shownLive?.caption ?? null;
    if (!candidate) return null;
    if (shown?.dek && candidate.trim().toLowerCase() === shown.dek.trim().toLowerCase()) return null;
    return candidate;
  })();

  const canonicalSlug = publicContainerSlug(slug);
  const canonicalPath = containerPath(slug) ?? `/containers/${canonicalSlug}`;

  return <div className={`mx-auto min-h-[85vh] w-full space-y-6${canonicalSlug === "midterms-2026" ? "" : " max-w-4xl"}`} data-collection-hub={canonicalSlug}>
    <ReminderStoryAnswerCard pathname={canonicalPath} />
    <header className="space-y-2" data-collection-header>
      {shown?.parent && (
        <Link href={shown.parent.href} data-collection-parent={shown.parent.slug} className="inline-flex items-center gap-1 text-sm font-medium text-text-secondary hover:text-text-primary hover:underline">
          <span aria-hidden>←</span>
          <span>{shown.parent.name}</span>
        </Link>
      )}
      {shownLive?.kicker && !shown?.parent && (
        <p className="text-xs font-semibold uppercase tracking-wide text-accent-brand">{shownLive.kicker}</p>
      )}
      <h1 id="collection-title" className="text-2xl font-bold tracking-tight text-text-primary">{shown?.title ?? shownLive?.title ?? "Collection"}</h1>
      {/* #11040 / #13103: the set's one-line reason sits directly under the title. */}
      {shown?.dek && <p data-collection-dek className="text-sm text-text-secondary">{shown.dek}</p>}
      {headerSubline && <p data-collection-subline className="text-xs text-text-muted">{headerSubline}</p>}
      {shown?.state === "published" && !shown.eventKit && (() => {
        const ordered = [...shown.sections.flatMap((s) => s.members), ...shown.members];
        const seenKeys = new Set<string>();
        const marketMembers: BundleShareMember[] = [];
        for (const member of ordered) {
          if (member.type !== "market" || seenKeys.has(member.key)) continue;
          seenKeys.add(member.key);
          const liveMember = priced(member);
          const initialData = member.item.data as FeedFuturesData | undefined;
          const data = liveMember.item.data as FeedFuturesData & {
            settled_winner?: string | null;
            winning_outcome?: string | null;
            is_settled?: boolean;
          };
          marketMembers.push(
            toBundleShareMemberFromFutures(data, {
              shortLabel: member.shortLabel ?? data?.short_label ?? initialData?.short_label ?? null,
              forceSettled: servedSettledMember(member),
            }),
          );
        }
        const totalMarkets =
          shown.theme && typeof shown.theme.totalCount === "number" && shown.theme.totalCount > 0
            ? shown.theme.totalCount
            : marketMembers.length;
        const { title: shareTitle, sentence: shareSentence } = buildCollectionPageShareSentence({
          title: shown.title,
          shortName: shown.shortName ?? null,
          parentName: shown.parent?.name ?? null,
          isTheme: shown.theme != null,
          isPairedComparison: shown.pairedMetricSet != null,
          members: marketMembers,
          totalMarkets,
        });
        return (
          <PageShareControl
            path={canonicalPath}
            contentType="collection"
            itemId={canonicalSlug}
            title={shareTitle}
            shareSentence={shareSentence}
            sourceSection="collection_page"
            className="pt-1"
          />
        );
      })()}
      <div className="min-h-4">
        {fetching && (shown || shownLive) && <p role="status" className="text-xs leading-4 text-text-muted">Updating…</p>}
      </div>
      {/* #12233 / #16555: zero-number commentary with live-order freshness check */}
      {(() => {
        if (shown?.machineryExplanation != null) {
          const block = shown.sections[0]?.visualBlock;
          if (!allowMachineryBlocks || shown.sections.length !== 1 || !block) return null;
          return <MachineryExplanation
            hub
            saved={shown.machineryExplanation}
            slug={shown.storedSlug ?? shown.slug}
            visual={{ ...patchMachineryVisualBlock(block, pricedByKey) }}
            items={shown.members.map(member => priced(member).item)}
          />;
        }
        const cap = shown?.caption;
        if (!cap) return null;
        if (isDiscoverCollectionExplanationsEnabled() && cap.order) {
          if (explanationRepeatsCardNumbers(cap.commentary)) return null;
          const liveRows = (shown?.members ?? []).flatMap((member): Record<string, unknown>[] => {
            const live = priced(member);
            const data = live.item.data as Record<string, unknown> | undefined;
            if (!data) return [];
            const outcomes = Array.isArray(data.top_outcomes) ? data.top_outcomes : null;
            if (outcomes && outcomes.length > 0) {
              return outcomes.map((o): Record<string, unknown> => {
                const row = o as Record<string, unknown>;
                const parentMark =
                  data.source_mark && typeof data.source_mark === "object"
                    ? (data.source_mark as Record<string, unknown>)
                    : null;
                return {
                  outcome_id: row.id ?? row.outcome_id,
                  market_id: member.id,
                  rendered_percent: row.rendered_percent,
                  probability: row.probability,
                  status: row.status ?? data.status,
                  is_winner: row.is_winner,
                  resolution_source: row.resolution_source ?? data.resolution_source,
                  is_settled: row.is_settled ?? data.is_settled,
                  settled: row.settled ?? data.settled,
                  source_mark:
                    parentMark?.state === "settled"
                      ? data.source_mark
                      : (row.source_mark ?? data.source_mark),
                };
              });
            }
            return [{
              market_id: member.type === "market" ? member.id : undefined,
              event_id: member.type === "event" ? member.id : undefined,
              id: member.id,
              rendered_percent: data.rendered_percent,
              probability: data.probability ?? data.home_probability,
              status: data.status,
              is_settled: data.is_settled,
              settled: data.settled,
              resolution_source: data.resolution_source,
              source_mark: data.source_mark,
            }];
          });
          if (!isComparisonOrderStillTrue(cap.order, liveRows, Date.now(), cap.factsAsOf)) {
            return null;
          }
        }
        return (
          <div data-collection-caption className="rounded-card border border-surface-border bg-surface-card p-3.5 space-y-2">
            <p data-collection-caption-commentary className="text-sm text-text-primary">
              {cap.commentary}
            </p>
            {cap.figures.length > 0 && (
              <div data-collection-caption-figures className="flex flex-wrap gap-2 pt-0.5">
                {cap.figures.map((fig, idx) => (
                  <Link
                    key={`${fig.sourceHref}-${idx}`}
                    href={fig.sourceHref}
                    data-collection-caption-figure={fig.memberId || String(idx)}
                    className="inline-flex items-center gap-1.5 rounded-md border border-surface-border bg-surface-elevated px-2.5 py-1 text-xs text-text-secondary hover:text-text-primary"
                  >
                    <span className="font-medium text-text-primary">{fig.label}</span>
                    <span className="font-semibold text-accent-brand">{fig.value}</span>
                    <span className="text-text-muted">({fig.source} · {fig.asOfLabel})</span>
                  </Link>
                ))}
              </div>
            )}
          </div>
        );
      })()}
    </header>
    {!machineryReadIncomplete &&
      shown?.state === "published" &&
      (shown.storyRankedModules || shown.storyCommentary) && (
        <HubStoryPanel
          rankedModules={shown.storyRankedModules}
          commentary={shown.storyCommentary}
        />
      )}
    {fetching && !shown && !shownLive && !error && <p role="status" className="min-h-[85vh] py-8 text-text-secondary">Loading collection…</p>}
    {error && (shown || shownLive) && !machineryReadIncomplete && <div role="status" className="sticky top-16 z-40 flex items-center justify-between gap-3 rounded-card border border-surface-border bg-surface-card px-4 py-2 text-sm shadow-sm">
      <p className="text-text-secondary">{error}</p>
      <button type="button" disabled={fetching} onClick={() => void load()} className="shrink-0 text-accent-brand hover:underline disabled:text-text-muted">Try again</button>
    </div>}
    {((error && !shown && !shownLive) || (!fetching && machineryReadIncomplete)) && <div role="alert" data-testid="machinery-collection-error" className="rounded-card border border-surface-border bg-surface-card p-5 space-y-3">
      <p className="text-text-secondary">{error || "Couldn't load this collection. Please try again."}</p>
      <button type="button" onClick={() => void load()} className="text-accent-brand hover:underline">Try again</button>
    </div>}
    {shownLive && (
      <div data-testid="live-collection-view" className="space-y-4">
        {shownLive.sections.length > 0 && (
          <KitContainerPageView
            page={{ ...shownLive, state: "published" }}
            surfaceScheme="light"
            showDebugMeta={false}
            showHeader={!shown?.eventKit}
          />
        )}
        {shownLive.members && shownLive.members.length > 0 && (
          <section
            aria-label="Collection markets"
            data-testid="live-collection-members"
            className="space-y-2"
          >
            <h2 className="text-base font-semibold text-text-primary">Markets in this collection</h2>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {shownLive.members.map((item) => (
                <Link
                  key={item.id}
                  href={item.href}
                  id={shown?.eventKit ? collectionMemberDomId(`market:${item.id}`) : undefined}
                  onClick={shown?.eventKit ? () => remember(`market:${item.id}`) : undefined}
                  data-testid={`live-collection-member-${item.id}`}
                  className="flex items-center justify-between gap-3 rounded-card border border-surface-border bg-surface-card px-4 py-3 text-sm hover:bg-surface-elevated transition-colors"
                >
                  <span className="min-w-0 break-words font-medium text-text-primary">{item.name}</span>
                  <span className="shrink-0 font-mono font-semibold tabular-nums text-text-secondary">
                    {item.priceLabel}
                  </span>
                </Link>
              ))}
            </div>
          </section>
        )}
      </div>
    )}
    {!machineryReadIncomplete && shown?.state === "published" && isNflWeekCollectionSlug(slug) && <CollectionWeekNavigation key={slug} slug={slug} read={navigationRead} initialNavigation={initialNavigation} onSettle={settleWeekNavigation} onNavigate={() => {
      const member = shown.members.find((member) => (document.getElementById(collectionMemberDomId(member.key))?.getBoundingClientRect().bottom ?? 0) > 0);
      if (member) remember(member.key);
    }} />}
    {!shownLive && !machineryReadIncomplete && (shown?.state === "unavailable" ? (
      <div className="space-y-3" data-testid="collection-unavailable">
        <p role="status" className="text-sm text-text-secondary">{shown.note ?? "Nothing on this list right now."}</p>
        <Link href="/discover" className="inline-block text-sm font-semibold text-accent-brand hover:underline">
          Back to Discover
        </Link>
      </div>
    ) : shown?.note ? (
      <p role="status" className="text-sm text-text-secondary">{shown.note}</p>
    ) : null)}
    {!machineryReadIncomplete && shown?.theme && !shown.theme.inventoryComplete && <p className="text-sm text-text-secondary">This list may not include every market yet.</p>}
    {!machineryReadIncomplete && shown?.children.map((child) => <Link key={child.key} id={collectionMemberDomId(child.key)} data-collection-child={child.key.replace(/^container:/, "")} href={child.href} onClick={() => remember(child.key)} className="flex justify-between gap-4 rounded-card border border-surface-border bg-surface-card p-4 font-semibold text-text-primary hover:bg-surface-elevated">{child.name}<span aria-hidden>›</span></Link>)}
    {!machineryReadIncomplete && activePairedSets.length > 0 && (
      <section data-testid="collection-paired-award-categories" className="space-y-4">
        {isOscarsHub && (
          <div className="space-y-0.5">
            <h2 className="text-lg font-semibold text-text-primary">Nominated &amp; Wins by Category</h2>
            <p className="text-sm text-text-secondary">Each contender&apos;s chance of being nominated and chance of winning side by side.</p>
          </div>
        )}
        <div className="grid grid-cols-1 gap-4">
          {activePairedSets.map((ps) => (
            <AwardCategoryPairedCard
              key={ps.set_id}
              set={ps}
              surface="collection"
              defaultExpanded={!isOscarsHub && activePairedSets.length === 1}
            />
          ))}
        </div>
      </section>
    )}
    {!machineryReadIncomplete && acrossShowsSets.length > 0 && (
      <section data-testid="collection-across-award-shows" className="space-y-4">
        <div className="space-y-0.5">
          <h2 className="text-lg font-semibold text-text-primary">Across the Award Shows</h2>
          <p className="text-sm text-text-secondary">The same film&apos;s chance at another show, beside its chance at the Oscars.</p>
        </div>
        <div className="grid grid-cols-1 gap-4">
          {acrossShowsSets.map((ps) => (
            <AwardCategoryPairedCard key={ps.set_id} set={ps} surface="collection" />
          ))}
        </div>
      </section>
    )}
    {/* #10985: a hub served as one unclassified list (every provider event) has no
        section to name, so "More" would follow nothing; the page title names it. */}
    {!shown?.eventKit && !machineryReadIncomplete && (() => {
      const firstLeaderBarsKey =
        shown?.sections.find((s) => s.visualBlock?.form_id === "leader_bars")?.key ?? null;
      return <div data-collection-sections className={shown?.slug === "midterms-2026" ? "grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-6 items-start" : "space-y-6"}>
    {(shown?.slug === "midterms-2026"
      ? [shown.sections.slice(0, 2), ...shown.sections.slice(2).map(section => [section])]
      : [shown?.sections ?? []]).map((group, groupIndex) => <div key={group[0]?.key ?? groupIndex} className={shown?.slug === "midterms-2026" && groupIndex === 0 ? "grid grid-cols-1 md:col-span-2 md:grid-cols-2 xl:col-span-1 xl:grid-cols-1 gap-6 items-start" : "space-y-6 min-w-0"}>
    {group.map((section, sectionIndex) => {
      const isLeaderBars = section.visualBlock?.form_id === "leader_bars";
      const visibleSectionMembers = pairedCoveredMarketIds.size > 0
        ? section.members.filter((m) => !(m.type === "market" && pairedCoveredMarketIds.has(m.id)))
        : section.members;
      if (visibleSectionMembers.length === 0 && section.layout !== "party" && !isLeaderBars) return null;
      const lone = shown?.sections.length === 1 && section.cls === "unclassified";
      const midterms = shown?.slug === "midterms-2026";
      const repeatsPageHeadline =
        groupIndex === 0 &&
        sectionIndex === 0 &&
        Boolean(shown?.title) &&
        section.title.trim().toLowerCase() === (shown?.title ?? "").trim().toLowerCase();
      return <section key={section.key} className="min-w-0 space-y-3" aria-labelledby={lone || repeatsPageHeadline ? "collection-title" : `section-${section.key}`}>
      {!lone && !repeatsPageHeadline && <div className="space-y-1">
        <h2 id={`section-${section.key}`} className="text-lg font-semibold text-text-primary">{section.title}</h2>
        {/* #11040: one plain sentence saying how this section's markets settle. */}
        {section.note && <p data-section-note={section.cls} className="text-sm text-text-secondary">{section.note}</p>}
      </div>}
      {!lone && repeatsPageHeadline && section.note && (
        <p data-section-note={section.cls} className="text-sm text-text-secondary">{section.note}</p>
      )}
      {(allowMachineryBlocks || isLeaderBars) && section.visualBlock ? (() => {
        const machineryContent = visibleSectionMembers.length > 0 ? (
          <PricedSectionShell
            owner={`section-${section.key}`}
            members={visibleSectionMembers}
            report={reportPriceVisibility}
          >
            <MachinerySectionRenderer
              visualBlock={patchMachineryVisualBlock(section.visualBlock, pricedByKey)}
              members={visibleSectionMembers.map(priced)}
            />
          </PricedSectionShell>
        ) : (
          <MachinerySectionRenderer
            visualBlock={section.visualBlock}
            members={[]}
          />
        );
        const partialLeaders =
          isLeaderBars &&
          section.key === firstLeaderBarsKey &&
          shown?.weekLeaders &&
          shown.weekLeaders.evaluated_game_count !== null &&
          shown.weekLeaders.evaluated_game_count < shown.weekLeaders.game_count
            ? shown.weekLeaders
            : null;
        return partialLeaders ? (
          <div className="space-y-2">
            {machineryContent}
            <p
              data-testid="week-leaders-partial-note"
              className="text-sm text-text-secondary"
            >
              From {partialLeaders.evaluated_game_count} of {partialLeaders.game_count} games
            </p>
          </div>
        ) : (
          machineryContent
        );
      })() : section.layout === "party" && control(108620) && control(108621) ? (
        midterms && atlasEnabled ? (
          <MidtermsAtlasChamberControl senate={control(108620)} house={control(108621)} />
        ) : (
          <PartyControlRow senate={control(108620)} house={control(108621)} stacked />
        )
      ) : (
        <div className={midterms && atlasEnabled ? "grid grid-cols-1 gap-4 items-start" : midterms && section.cls === "senate_races" ? "divide-y divide-surface-border overflow-hidden rounded-card border border-surface-border bg-surface-card" : midterms ? "grid grid-cols-1 gap-3 items-start" : "grid grid-cols-1 sm:grid-cols-2 gap-4 items-start"}>
          {visibleSectionMembers.map((member) => <div key={member.key} className="min-w-0 space-y-3">
            {midterms && atlasEnabled && member.item.type === "futures" ? (
              <div id={collectionMemberDomId(member.key)} data-collection-member={member.key}>
                <PricedMemberShell owner={member.key} item={member.item} report={reportPriceVisibility}>
                  <MidtermsAtlasMemberCard member={priced(member)} sectionTitle={section.title} />
                </PricedMemberShell>
              </div>
            ) : (
              card(member, midterms ? section.layout ?? "auto" : undefined)
            )}
            {/* #5342: a short list of the game's attached markets, each to its own page. */}
            {relatedLinks(member)}
            {/* #10146: a game's questions open deliberately on its own page, never as hundreds of contracts inline. */}
            {!!(shown?.related[member.key]?.length || member.relatedMarketCount) && <Link href={member.href} data-more-on-game={member.key} onClick={() => remember(member.key)} className="flex justify-between gap-4 rounded-card border border-surface-border bg-surface-card px-4 py-2.5 text-sm font-semibold text-text-secondary hover:bg-surface-elevated hover:text-text-primary">More on this game<span aria-hidden>›</span></Link>}
          </div>)}
        </div>
      )}
    </section>;
    })}
    </div>)}
    </div>;
    })()}
    {shown?.relatedSummary && shown.relatedSummary.count > 0 && <p data-related-market-summary className="text-sm text-text-secondary">
      {shown.relatedSummary.count.toLocaleString()} more linked markets
      {shown.relatedSummary.unclassifiedCount > 0 && <> · {shown.relatedSummary.unclassifiedCount.toLocaleString()} uncategorized</>}
    </p>}
    {shown?.theme && shown.members.length > 0 && <div className="flex flex-col items-center gap-2 pb-2" data-collection-pager={shown.revision ?? ""}>
      <p className="text-sm text-text-secondary">{shown.members.length} of {Math.max(shown.theme.totalCount, shown.members.length)} markets</p>
      {shown.theme.nextCursor && <button type="button" disabled={paging} onClick={() => void loadMore()} className="rounded-card border border-surface-border bg-surface-card px-4 py-2 text-sm font-semibold text-text-primary hover:bg-surface-elevated disabled:text-text-muted">{paging ? "Loading…" : "Load more"}</button>}
      {pageError && <p role="status" className="text-sm text-text-secondary">{pageError}</p>}
    </div>}
    {!machineryReadIncomplete && shown?.moreSets && shown.moreSets.length > 0 && (
      <section data-collection-more-sets aria-labelledby="collection-more-sets-heading" className="space-y-3">
        <h2 id="collection-more-sets-heading" className="text-base font-semibold text-text-primary">
          More sets worth a look
        </h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          {shown.moreSets.map((set) => (
              <Link
                key={set.slug}
                href={set.href}
                data-collection-more-set={set.slug}
                className="flex flex-col justify-between gap-2.5 rounded-card border border-surface-border bg-surface-card p-4 hover:bg-surface-elevated transition-colors"
              >
                <div className="space-y-1">
                  <p className="text-sm font-semibold text-text-primary leading-snug">{set.name}</p>
                  {set.dek && (
                    <p className="text-xs text-text-secondary leading-relaxed">{set.dek}</p>
                  )}
                </div>
                <div className="flex flex-wrap items-baseline justify-between gap-2 pt-2 border-t border-surface-border/60 text-xs">
                  {set.leadLabel && set.leadProbability != null ? (
                    <span className="text-text-secondary">
                      <span className="font-medium text-text-primary">{set.leadLabel}</span>{" "}
                      <span className="font-mono font-semibold text-accent-brand">
                        {formatProbabilityPercent(set.leadProbability, { rendered: set.leadRenderedPercent })}
                      </span>
                      <AsOfStamp
                        iso={set.asOf}
                        prefix=" · "
                        className="text-text-muted whitespace-nowrap"
                      />
                    </span>
                  ) : (
                    <span className="text-text-muted">Live probabilities</span>
                  )}
                  <span className="text-text-muted whitespace-nowrap">
                    {set.memberCount} {set.memberCount === 1 ? "market" : "markets"}{" "}
                    <span aria-hidden>›</span>
                  </span>
                </div>
              </Link>
          ))}
        </div>
      </section>
    )}
    <footer data-collection-landing-footer className="rounded-card border border-surface-border bg-surface-card p-4 sm:p-5 space-y-3">
      <div className="space-y-1">
        <p className="text-sm font-semibold text-text-primary">Explore more live probabilities on Bain Luck</p>
        <p className="text-xs text-text-secondary">Follow games, sports, and world events — free, with no sign-in needed.</p>
      </div>
      <div className="flex flex-wrap items-center gap-2.5">
        {!isAndroid && (
          <a
            href={appStoreCampaignUrl(APP_STORE_CAMPAIGNS.footerGetTheApp)}
            target="_blank"
            rel="noopener noreferrer"
            data-collection-app-cta
            className="inline-flex items-center justify-center rounded-lg bg-accent-brand px-3.5 py-2 text-xs font-semibold text-white hover:opacity-90"
          >
            Get the iPhone App
          </a>
        )}
        <Link
          href="/discover"
          data-collection-discover-cta
          className="inline-flex items-center justify-center rounded-lg border border-surface-border bg-surface-elevated px-3.5 py-2 text-xs font-semibold text-text-primary hover:bg-surface-base"
        >
          Explore Discover
        </Link>
      </div>
    </footer>
  </div>;
}
