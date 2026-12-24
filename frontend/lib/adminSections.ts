/**
 * The map of the admin area (#16556): six sections, their tabs, and where every
 * retired address went.
 *
 * One list on purpose. The sidebar, the tab bars, the forwarding route and the
 * tests all read it, so a tab cannot exist without a way to reach it, and an old
 * bookmark cannot point at a tab that is gone.
 */

export interface AdminView {
  key: string;
  label: string;
}

export interface AdminTab {
  key: string;
  label: string;
  /** Screens inside the tab. The first one opens by default. */
  views?: readonly AdminView[];
}

export interface AdminLink {
  label: string;
  href: string;
}

export interface AdminSection {
  key: string;
  label: string;
  href: string;
  /** One plain sentence, shown under the title. */
  blurb: string;
  /** The first tab opens by default. */
  tabs?: readonly AdminTab[];
  /** Pages that belong here but keep an address of their own. */
  links?: readonly AdminLink[];
  /** Only the owner's account can use it, so nobody else is shown it. */
  ownerOnly?: boolean;
}

/** Labeling the facts of a market. It keeps its own address, never a forward:
 *  a phone can still hold unsent answers for that exact page. */
export const MARKET_FACT_CHECK_HREF = "/admin/cu-labeling";

export const ADMIN_SECTIONS: readonly AdminSection[] = [
  {
    key: "health",
    label: "Health",
    href: "/admin",
    blurb: "Is the site up, on budget and ready for tomorrow?",
  },
  {
    key: "analytics",
    label: "Analytics",
    href: "/admin/analytics",
    blurb: "Who visits, what they do, and who comes back.",
  },
  {
    key: "content",
    label: "Content Quality",
    href: "/admin/discover-quality",
    blurb: "Are the cards and the games any good?",
    tabs: [
      { key: "overview", label: "Overview" },
      {
        key: "review",
        label: "Review",
        views: [
          { key: "cards", label: "Grade cards" },
          { key: "boost", label: "Boost or demote" },
          { key: "pairs", label: "A or B" },
          { key: "feature", label: "Worth featuring" },
          { key: "readers", label: "Reader activity" },
        ],
      },
      { key: "daily-game", label: "Daily game" },
      { key: "proposed", label: "Proposed changes" },
      { key: "coverage", label: "Grading coverage" },
      {
        key: "card-preview",
        label: "Card preview",
        views: [
          { key: "samples", label: "Samples" },
          { key: "real-sets", label: "Real sets" },
          { key: "containers", label: "Containers" },
          { key: "groupings", label: "Groupings" },
        ],
      },
    ],
    links: [
      { label: "Grading inbox", href: "/grade/label" },
      { label: "Your own sets", href: "/grade/arena" },
      { label: "Market Fact Check", href: MARKET_FACT_CHECK_HREF },
    ],
  },
  {
    key: "data",
    label: "Data & Matching",
    href: "/admin/matching",
    blurb: "Are games, teams and sources joined up correctly?",
    tabs: [
      { key: "matching", label: "Matching" },
      {
        key: "sources",
        label: "Sources",
        views: [
          { key: "compare", label: "Who was right" },
          { key: "groups", label: "Accuracy by group" },
        ],
      },
      { key: "team-duplicates", label: "Team duplicates" },
      { key: "playoff-fixes", label: "Playoff fixes & history" },
      { key: "categories", label: "Categories" },
    ],
  },
  {
    key: "bugs",
    label: "Bug Reports",
    href: "/admin/bug-reports",
    blurb: "What people reported by shaking their phone.",
  },
  {
    key: "access",
    label: "Access & Invites",
    href: "/admin/access",
    blurb: "Who can grade, and the links that let friends and family in.",
    ownerOnly: true,
  },
];

export type AdminSectionKey = "health" | "analytics" | "content" | "data" | "bugs" | "access";

export function adminSection(key: AdminSectionKey): AdminSection {
  const found = ADMIN_SECTIONS.find((section) => section.key === key);
  if (!found) throw new Error(`Unknown admin section ${key}`);
  return found;
}

/** The section a page belongs to, so the sidebar can mark it. */
export function adminSectionForPath(pathname: string | null | undefined): AdminSection | null {
  if (!pathname) return null;
  return (
    ADMIN_SECTIONS.find(
      (section) =>
        section.href === pathname || (section.links ?? []).some((link) => link.href === pathname),
    ) ?? null
  );
}

export interface AdminPlace {
  tab: AdminTab | null;
  view: AdminView | null;
}

/** The tab and screen an address names. An unknown name opens the first one, never a blank page. */
export function resolveAdminPlace(
  section: AdminSection,
  params: { get(name: string): string | null },
): AdminPlace {
  const tabs = section.tabs ?? [];
  const tab = tabs.find((t) => t.key === params.get("tab")) ?? tabs[0] ?? null;
  const views = tab?.views ?? [];
  const view = views.find((v) => v.key === params.get("view")) ?? views[0] ?? null;
  return { tab, view };
}

/** The address of a tab or screen. Defaults are left out, so the short address is the usual one. */
export function adminHref(section: AdminSection, tabKey?: string, viewKey?: string): string {
  const params = new URLSearchParams();
  const tabs = section.tabs ?? [];
  const tab = tabs.find((t) => t.key === tabKey);
  const views = tab?.views ?? [];
  const hasView = Boolean(viewKey) && viewKey !== views[0]?.key;
  if (tab && (tab !== tabs[0] || hasView)) params.set("tab", tab.key);
  if (tab && hasView) params.set("view", viewKey as string);
  const query = params.toString();
  return query ? `${section.href}?${query}` : section.href;
}

/** The screen's name in `ADMIN_SCREENS`. */
export function adminScreenKey(section: AdminSection, place: AdminPlace): string {
  return [section.key, place.tab?.key, place.view?.key].filter(Boolean).join("/");
}

const CONTENT = adminSection("content");
const DATA = adminSection("data");

/** Every address the admin area used to have, and the exact place that replaced it. */
export const OLD_ADMIN_ADDRESSES: Readonly<Record<string, string>> = {
  "cohort-views": adminHref(DATA, "sources", "groups"),
  "containers-kit-preview": adminHref(CONTENT, "card-preview", "containers"),
  eval: adminHref(DATA, "playoff-fixes"),
  "feed-review": adminHref(CONTENT, "review", "boost"),
  "groupings-preview": adminHref(CONTENT, "card-preview", "groupings"),
  "guess-quality": adminHref(CONTENT, "daily-game"),
  "kit-v1-preview": adminHref(CONTENT, "card-preview"),
  "kit-v1-real-sets": adminHref(CONTENT, "card-preview", "real-sets"),
  "label-pass": adminHref(CONTENT, "proposed"),
  labeling: adminHref(CONTENT, "review"),
  "labeling-coverage": adminHref(CONTENT, "coverage"),
  "source-intelligence": adminHref(DATA, "sources"),
  story: "/admin",
  taxonomy: adminHref(DATA, "categories"),
  "team-clusters": adminHref(DATA, "team-duplicates"),
};

/** Never carried to the new address: the new place sets the first two itself,
 *  the walkthrough is gone, a secret does not belong in an address, and the
 *  last is Next's own marker for a page change inside the site. */
const DROPPED_PARAMS = new Set(["tab", "view", "story", "secret", "_rsc"]);

/**
 * Where an old `/admin/<name>` address goes now, or null when it never was one.
 * Anything else on the address (such as `?debug=1`) comes along.
 */
export function newAdminAddress(name: string, search?: URLSearchParams): string | null {
  if (!Object.prototype.hasOwnProperty.call(OLD_ADMIN_ADDRESSES, name)) return null;
  const [path, query] = OLD_ADMIN_ADDRESSES[name].split("?");
  const params = new URLSearchParams(query);
  search?.forEach((value, key) => {
    if (!DROPPED_PARAMS.has(key)) params.append(key, value);
  });
  const out = params.toString();
  return out ? `${path}?${out}` : path;
}
