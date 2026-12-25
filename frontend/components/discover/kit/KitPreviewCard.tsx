"use client";

import Link from "next/link";
import type { ComponentProps } from "react";
import { publicContainerSlug } from "@/lib/collections";
import { forYouCue, type ForYouCue } from "@/lib/discover/forYouCue";
import type { KitCardProps } from "@/lib/discover/kitPreview";
import { kitSpokenLabel } from "@/lib/discover/kitSpokenLabel";
import type { FeedBundleData, FeedFuturesData } from "@/lib/types";
import { BundleActionBar } from "../BundleActionBar";
import { bundleExpandLabel, bundleSeatCount } from "../constants";
import {
  ForYouChip,
  admitCollectionRef,
  rememberThemeCollectionReturn,
  type AdmittedCollectionRef,
} from "../shared";
import { KitCardRenderer, parseKitCardV1 } from "./KitCardRenderer";
import type { KitV1CardSpec } from "./types";

/** One server answer as a card that can be drawn, or null for today's card. */
export function readKitAnswer(answer: unknown): KitV1CardSpec | null {
  if (!answer || typeof answer !== "object") return null;
  const read = answer as { fits?: unknown; kit_card?: unknown; source_count_known?: unknown };
  const spec = read.fits === true ? parseKitCardV1(read.kit_card) : null;
  if (!spec || read.source_count_known === true) return spec;
  // A count nobody knows is not printed.
  return { ...spec, source_mark: undefined };
}

/** What today's card hands its own like, share and "not for me" buttons, by kind. */
function actionBarProps(
  data: FeedBundleData,
  page: AdmittedCollectionRef | null,
): Omit<ComponentProps<typeof BundleActionBar>, "positionIndex" | "onDismiss"> {
  const { items, title, id, collection_ref: ref, shared_question: question } = data;
  const pageName = page?.shortName || page?.name;
  const toPage = page && {
    sharePath: page.href,
    shareContentType: "collection" as const,
    isSingleComparison: Boolean(page.shortName),
  };
  if (data.kind === "roundup") {
    const setId = data.roundup?.machinery_card?.slug || ref?.slug || id;
    return {
      items,
      title: pageName || title,
      sharedQuestion: pageName || title,
      storyKey: data.story_key ?? id,
      setId,
      ...toPage,
      shareItemId: publicContainerSlug(ref?.slug || setId),
    };
  }
  if (data.kind === "theme") {
    return {
      items,
      title,
      sharedQuestion: pageName || question,
      storyKey: data.story_key ?? data.group_id,
      setId: id,
      ...toPage,
      shareItemId: page ? publicContainerSlug(ref?.slug ?? id) : null,
    };
  }
  return { items, title, sharedQuestion: question, setId: id };
}

/**
 * The "For you" marks today's card prints in its rows, once each, with the names
 * of the rows they are for. A mark on every row speaks for the card: no names.
 */
function cuesOfToday({ kind, items }: FeedBundleData): { cue: ForYouCue; names: string }[] {
  // Today a round-up prints no mark.
  const rows = kind === "roundup" ? [] : items.slice(0, bundleSeatCount(items.length));
  const found = new Map<string, { cue: ForYouCue; names: string[] }>();
  for (const row of rows) {
    const cue = row.type === "futures" ? forYouCue(row) : null;
    if (!cue) continue;
    const mark = found.get(cue.label) ?? { cue, names: [] };
    mark.names.push((row.data as FeedFuturesData).name);
    found.set(cue.label, mark);
  }
  return Array.from(found.values(), ({ cue, names }) => ({
    cue,
    names: names.length === rows.length ? "" : names.join(" · "),
  }));
}

/**
 * The Kit v1 look of one grouped Discover card (#13551), for the owner only.
 *
 * The whole card opens the page today's card opens. A set without a page keeps
 * today's "All N markets" button, which opens today's card with every member.
 */
export function KitPreviewCard({ spec, item, positionIndex, onDismiss, onOpenAll }: KitCardProps) {
  const data = item.data as FeedBundleData;
  const page = admitCollectionRef(data.collection_ref);
  const cues = cuesOfToday(data);
  const spoken = [
    kitSpokenLabel(spec),
    ...cues.map(({ cue, names }) =>
      `In your feed because: ${cue.label.toLowerCase()}${names && ` (${names})`}.`,
    ),
  ].join(" ");
  const face = (
    <KitCardRenderer
      spec={spec}
      alignScale
      note={cues.map(({ cue, names }) => (
        <p key={cue.label} className="mt-1.5 text-xs leading-snug text-kit-secondary">
          <ForYouChip cue={cue} /> {names}
        </p>
      ))}
    />
  );
  return (
    <div data-testid="kit-preview-card" data-kit-look={spec.layout}>
      {page ? (
        <Link
          href={page.href}
          aria-label={spoken}
          onClick={() => rememberThemeCollectionReturn(data.id, false)}
          className="block rounded-2xl no-underline focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--series-1)]"
        >
          {face}
        </Link>
      ) : (
        <>
          <div role="group" aria-label={spoken}>
            {face}
          </div>
          <button
            type="button"
            onClick={onOpenAll}
            className="w-full pt-2.5 text-center text-xs font-medium text-accent-brand hover:text-accent-brand/80"
          >
            {bundleExpandLabel(data.items)}
          </button>
        </>
      )}
      <div className="mt-[10px]">
        <BundleActionBar
          {...actionBarProps(data, page)}
          positionIndex={positionIndex}
          onDismiss={onDismiss}
        />
      </div>
    </div>
  );
}
