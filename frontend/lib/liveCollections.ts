import { API_URL } from "@/lib/api";
import { isEventHubSlug, publicContainerSlug, safeCollectionSlug } from "@/lib/containerSlugs";
import type { KitContainerPageSpec } from "@/components/collections/KitContainerPageView";
import { ALLOWED_KIT_V1_LAYOUTS, type KitV1CardSpec, type KitV1NumberMark } from "@/components/discover/kit/types";
import { formatProbabilityPercent, NO_READING } from "@/lib/probabilityDisplay";

export type LiveSetsEnvelopeStatus =
  | "live"
  | "empty"
  | "not_available"
  | "unavailable"
  | "stale";

export interface LiveCollectionMember {
  id: number;
  name: string;
  href: string;
  /** Formatted percentage string (e.g. "64%" or "—"). Never "0%" when price is missing. */
  priceLabel: string;
}

export interface LiveKeptCollectionSpec extends Omit<KitContainerPageSpec, "state"> {
  state: "live";
  kind?: string;
  question_kind?: string;
  refilled_at?: string | null;
  interest_score?: number;
  members?: LiveCollectionMember[];
}

export type LiveCollectionsReadResult =
  | { status: "live"; collections: LiveKeptCollectionSpec[]; refilledAt: string | null }
  | { status: "empty" | "not_available" | "stale"; collections: []; refilledAt: string | null };

const EMPTY_STATUSES = new Set<LiveSetsEnvelopeStatus>(["empty", "not_available", "stale"]);

function isObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function nonEmptyText(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function normalizeQuestionKindSlug(kind: unknown): string | null {
  if (!nonEmptyText(kind)) return null;
  const candidate = kind.trim().toLowerCase().replace(/_/g, "-");
  return safeCollectionSlug(candidate) ? candidate : null;
}

function isUsablePercentPrice(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 1;
}

/**
 * Resolve a collection member's probability display without ever inventing `0` / `0%`
 * for an absent, null, or non-finite price.
 */
function resolveOutcomeProb(entry: Record<string, unknown>): string {
  const prob = entry.current_probability ?? entry.probability;
  if (!isUsablePercentPrice(prob)) {
    return NO_READING;
  }
  const rendered =
    typeof entry.rendered_percent === "number" && Number.isFinite(entry.rendered_percent)
      ? entry.rendered_percent
      : null;
  return formatProbabilityPercent(prob, { rendered });
}

export function formatLiveMemberPrice(raw: {
  probability?: unknown;
  rendered_percent?: unknown;
  unfloored_percent?: unknown;
  outcome_id?: unknown;
  primary_outcome_id?: unknown;
  outcomes?: unknown;
}): string {
  if (isUsablePercentPrice(raw.probability)) {
    const rendered =
      typeof raw.rendered_percent === "number" && Number.isFinite(raw.rendered_percent)
        ? raw.rendered_percent
        : null;
    return formatProbabilityPercent(raw.probability, { rendered });
  }
  if (Array.isArray(raw.outcomes)) {
    const entries = raw.outcomes.filter(isObject);
    const targetId = raw.outcome_id ?? raw.primary_outcome_id;
    if (targetId !== undefined && targetId !== null) {
      const matched = entries.find(
        (entry) => (entry.id ?? entry.outcome_id) === targetId,
      );
      return matched ? resolveOutcomeProb(matched) : NO_READING;
    }
    const named = entries.map((entry) => ({
      entry,
      label: typeof entry.name === "string"
        ? entry.name.trim().toLowerCase()
        : typeof entry.label === "string"
          ? entry.label.trim().toLowerCase()
          : "",
    }));
    const yesEntries = named.filter((item) => item.label === "yes");
    const isBinaryYesNo =
      named.length >= 1 &&
      named.length <= 2 &&
      yesEntries.length === 1 &&
      named.every((item) => item.label === "yes" || item.label === "no");
    if (isBinaryYesNo) {
      return resolveOutcomeProb(yesEntries[0].entry);
    }
  }
  return NO_READING;
}

function sanitizeNumberMark(mark: Record<string, unknown>): KitV1NumberMark {
  const unit = mark.unit as KitV1NumberMark["unit"];
  const rawValue = mark.value;
  const hasFiniteValue = typeof rawValue === "number" && Number.isFinite(rawValue);
  const rawDisplay = typeof mark.display === "string" ? mark.display.trim() : "";

  // Missing or non-finite numeric readings must never render as "0" or "0%".
  if (!hasFiniteValue) {
    return {
      ...(mark as unknown as KitV1NumberMark),
      value: Number.NaN,
      display: NO_READING,
      tone: "muted",
    };
  }

  // Out-of-range percentage marks must render as no reading rather than e.g. "140%" or "-5%".
  if (unit === "%" && (rawValue < 0 || rawValue > 100)) {
    return {
      ...(mark as unknown as KitV1NumberMark),
      value: Number.NaN,
      display: NO_READING,
      tone: "muted",
    };
  }

  return {
    ...(mark as unknown as KitV1NumberMark),
    display: rawDisplay || (unit === "%" ? formatProbabilityPercent(rawValue / 100) : String(rawValue)),
  };
}

function sanitizeKitTree(node: unknown): unknown {
  if (Array.isArray(node)) {
    return node.map(sanitizeKitTree);
  }
  if (!isObject(node)) {
    return node;
  }
  if (node.mark === "number") {
    return sanitizeNumberMark(node);
  }
  const out: Record<string, unknown> = {};
  for (const [key, val] of Object.entries(node)) {
    out[key] = sanitizeKitTree(val);
  }
  return out;
}

function parseExplicitMembers(rawMembers: unknown): LiveCollectionMember[] | undefined {
  if (!Array.isArray(rawMembers)) return undefined;
  const seen = new Set<number>();
  const out: LiveCollectionMember[] = [];
  for (const raw of rawMembers) {
    if (!isObject(raw)) continue;
    const id = raw.id ?? raw.market_id;
    const name = raw.name ?? raw.title;
    if (typeof id !== "number" || !Number.isSafeInteger(id) || id <= 0 || !nonEmptyText(name)) {
      continue;
    }
    if (seen.has(id)) continue;
    seen.add(id);
    out.push({
      id,
      name: name.trim(),
      href: `/futures/${id}`,
      priceLabel: formatLiveMemberPrice(raw),
    });
  }
  return out.length > 0 ? out : undefined;
}

function findPercentNumberMark(marks: unknown[]): Record<string, unknown> | undefined {
  return marks.find(
    (m) => isObject(m) && m.mark === "number" && m.unit === "%",
  ) as Record<string, unknown> | undefined;
}

function extractMembersFromSections(sections: KitV1CardSpec[]): LiveCollectionMember[] {
  const byId = new Map<number, LiveCollectionMember>();

  const consider = (
    name: unknown,
    marketId: unknown,
    numberMark: Record<string, unknown> | null,
  ) => {
    if (
      typeof marketId !== "number" ||
      !Number.isSafeInteger(marketId) ||
      marketId <= 0 ||
      !nonEmptyText(name) ||
      byId.has(marketId)
    ) {
      return;
    }
    const priceLabel = numberMark
      ? sanitizeNumberMark(numberMark).display
      : NO_READING;
    byId.set(marketId, {
      id: marketId,
      name: name.trim(),
      href: `/futures/${marketId}`,
      priceLabel,
    });
  };

  for (const section of sections) {
    const body = isObject(section.body) ? section.body : null;
    if (!body) continue;

    if (Array.isArray(body.items)) {
      for (const item of body.items) {
        if (!isObject(item)) continue;
        const route = isObject(item.route) ? item.route : null;
        const prov = isObject(item.provenance) ? item.provenance : null;
        const marketId =
          route?.kind === "market" ? route.id : prov?.market_id;
        const marks = Array.isArray(item.marks) ? item.marks : [];
        const word = marks.find((m) => isObject(m) && m.mark === "word" && nonEmptyText(m.text)) as
          | Record<string, unknown>
          | undefined;
        const num = findPercentNumberMark(marks);
        consider(word?.text, marketId, num ?? null);
      }
    }

    if (Array.isArray(body.rows)) {
      for (const row of body.rows) {
        if (!isObject(row)) continue;
        const leading = Array.isArray(row.leading) ? row.leading : [];
        const word = leading.find(
          (m) => isObject(m) && m.mark === "word" && m.style !== "rank" && nonEmptyText(m.text),
        ) as Record<string, unknown> | undefined;
        const cells = Array.isArray(row.cells) ? row.cells : [];
        let marketId: unknown = null;
        let num: Record<string, unknown> | undefined;
        for (const cell of cells) {
          if (!isObject(cell)) continue;
          const cProv = isObject(cell.provenance) ? cell.provenance : null;
          if (marketId == null && cProv?.market_id != null) {
            marketId = cProv.market_id;
          }
          if (!num && Array.isArray(cell.marks)) {
            num = findPercentNumberMark(cell.marks);
          }
        }
        consider(word?.text, marketId, num ?? null);
      }
    }

    if (Array.isArray(body.series)) {
      for (const series of body.series) {
        if (!isObject(series)) continue;
        const leading = Array.isArray(series.leading) ? series.leading : [];
        const word = leading.find((m) => isObject(m) && m.mark === "word" && nonEmptyText(m.text)) as
          | Record<string, unknown>
          | undefined;
        const marks = Array.isArray(series.marks) ? series.marks : [];
        const dot = marks.find((m) => isObject(m) && isObject(m.provenance) && m.provenance.market_id != null) as
          | Record<string, unknown>
          | undefined;
        const dotProv = dot && isObject(dot.provenance) ? dot.provenance : null;
        const num = findPercentNumberMark(marks);
        consider(word?.text, dotProv?.market_id, num ?? null);
      }
    }
  }

  return Array.from(byId.values());
}

export function parseLiveKeptCollection(raw: unknown): LiveKeptCollectionSpec | null {
  if (!isObject(raw)) return null;
  if (!safeCollectionSlug(raw.slug) || !nonEmptyText(raw.title)) return null;

  const rawSections = Array.isArray(raw.sections) ? raw.sections : [];
  const sections = rawSections
    .filter((s): s is KitV1CardSpec => isObject(s) && nonEmptyText(s.id))
    .map((s) => sanitizeKitTree(s) as KitV1CardSpec);

  const explicitMembers = parseExplicitMembers(raw.members);
  const derivedMembers = explicitMembers ?? extractMembersFromSections(sections);

  if (sections.length === 0 && derivedMembers.length === 0) {
    return null;
  }

  const coveredIds = Array.isArray(raw.covered_market_ids)
    ? raw.covered_market_ids.filter((id): id is number => typeof id === "number" && Number.isSafeInteger(id) && id > 0)
    : undefined;

  return {
    kit_page_version: typeof raw.kit_page_version === "number" ? raw.kit_page_version : 1,
    state: "live",
    kind: nonEmptyText(raw.kind) ? raw.kind.trim() : "question_kind",
    question_kind: nonEmptyText(raw.question_kind) ? raw.question_kind.trim() : undefined,
    slug: publicContainerSlug(raw.slug),
    family_fingerprint: typeof raw.family_fingerprint === "string" ? raw.family_fingerprint : null,
    page_fingerprint: typeof raw.page_fingerprint === "string" ? raw.page_fingerprint : null,
    title: raw.title.trim(),
    kicker: nonEmptyText(raw.kicker) ? raw.kicker.trim() : "COLLECTION",
    caption: nonEmptyText(raw.caption) ? raw.caption.trim() : undefined,
    snapshot_captured_at: typeof raw.snapshot_captured_at === "string" ? raw.snapshot_captured_at : undefined,
    refilled_at: typeof raw.refilled_at === "string" ? raw.refilled_at : null,
    covered_market_ids: coveredIds,
    market_count:
      typeof raw.market_count === "number" && Number.isSafeInteger(raw.market_count)
        ? raw.market_count
        : derivedMembers.length || coveredIds?.length || 0,
    section_count:
      typeof raw.section_count === "number" && Number.isSafeInteger(raw.section_count)
        ? raw.section_count
        : sections.length,
    variants: Array.isArray(raw.variants)
      ? raw.variants.filter((v): v is string => typeof v === "string")
      : [],
    sections,
    ...(derivedMembers.length > 0 ? { members: derivedMembers } : {}),
  };
}

export function parseLiveSetsEnvelope(payload: unknown): LiveCollectionsReadResult {
  if (!isObject(payload)) {
    throw new Error("Couldn't load this collection. Please try again.");
  }
  const status = payload.status as LiveSetsEnvelopeStatus | undefined;
  const refilledAt = typeof payload.refilled_at === "string" ? payload.refilled_at : null;
  if (status === "unavailable") {
    throw new Error("Couldn't load this collection. Please try again.");
  }
  if (status && EMPTY_STATUSES.has(status)) {
    return { status, collections: [], refilledAt };
  }
  if (status !== "live" || !Array.isArray(payload.collections)) {
    throw new Error("Couldn't load this collection. Please try again.");
  }
  const collections = payload.collections
    .map(parseLiveKeptCollection)
    .filter((c): c is LiveKeptCollectionSpec => c !== null);
  if (collections.length === 0) {
    return { status: "empty", collections: [], refilledAt };
  }
  return { status: "live", collections, refilledAt };
}

export type PublishedEventKit = Omit<LiveKeptCollectionSpec, "state"> & { state: "published" };

/** A generated page must carry its complete link list. Never infer it from marks. */
export function parsePublishedEventKit(raw: Record<string, unknown>, slug: string): PublishedEventKit | null {
  if (!isEventHubSlug(slug) || raw.slug !== slug || raw.kind !== "event_hub"
    || raw.state !== "published" || raw.kit_page_version !== 1
    || !Array.isArray(raw.sections) || !raw.sections.length
    || !Array.isArray(raw.members) || !raw.members.length || raw.members.length !== raw.market_count
    || !Array.isArray(raw.covered_market_ids) || raw.covered_market_ids.length !== raw.market_count) return null;

  const covered = new Set(raw.covered_market_ids);
  if (covered.size !== raw.market_count || !raw.members.every((member) =>
    isObject(member) && covered.has(member.id) && nonEmptyText(member.name)
    && (member.href == null || member.href === `/futures/${member.id}`)
    && isUsablePercentPrice(member.probability)
    && typeof member.rendered_percent === "number" && Number.isInteger(member.rendered_percent)
    && member.rendered_percent >= 0 && member.rendered_percent <= 100
  )) return null;

  const page = parseLiveKeptCollection(raw);
  if (!page || page.members?.length !== raw.market_count || page.covered_market_ids?.length !== raw.market_count
    || page.sections.length !== raw.sections.length || page.sections.length !== page.section_count
    || new Set(page.sections.map((s) => s.id)).size !== page.sections.length
    || !page.sections.every((s) => s.kit_version === 1 && s.layout && ALLOWED_KIT_V1_LAYOUTS.includes(s.layout)
      && isObject(s.body) && !s.refusal_reason && !s.fallback_today)) return null;
  return { ...page, state: "published" };
}

export function liveCollectionMatchesSlug(
  collection: Pick<LiveKeptCollectionSpec, "slug" | "question_kind">,
  slug: string,
): boolean {
  if (!safeCollectionSlug(slug)) return false;
  const canonical = publicContainerSlug(slug);
  if (isEventHubSlug(canonical)) return false;
  return (
    publicContainerSlug(collection.slug) === canonical ||
    normalizeQuestionKindSlug(collection.question_kind) === canonical
  );
}

export function findLiveKeptCollectionBySlug(
  collections: readonly LiveKeptCollectionSpec[],
  slug: string,
): LiveKeptCollectionSpec | null {
  return collections.find((col) => liveCollectionMatchesSlug(col, slug)) ?? null;
}

export async function fetchLiveKeptCollection(
  slug: string,
  signal?: AbortSignal,
): Promise<LiveKeptCollectionSpec | null> {
  if (!safeCollectionSlug(slug) || isEventHubSlug(publicContainerSlug(slug))) return null;
  const response = await fetch(`${API_URL}/api/containers/live-sets`, {
    cache: "no-store",
    signal,
  });
  if (response.status === 404) return null;
  if (!response.ok) {
    throw new Error("Couldn't load this collection. Please try again.");
  }
  const parsed = parseLiveSetsEnvelope(await response.json());
  if (parsed.status !== "live") return null;
  return findLiveKeptCollectionBySlug(parsed.collections, slug);
}
