/** Shared by the collection and Kit readers. Only legacy machinery uses an alias. */
export const MACHINERY_SLUG_PREFIX = "machinery-";
export const publicContainerSlug = (slug: string): string =>
  slug.startsWith(MACHINERY_SLUG_PREFIX) ? slug.slice(MACHINERY_SLUG_PREFIX.length) : slug;
export const safeCollectionSlug = (value: unknown): value is string => typeof value === "string" && value.length <= 200 && /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(value);
export const isEventHubSlug = (slug: string): boolean => /^event-[0-9a-f]{20}$/.test(slug);
