export interface BrowsePageLink {
  label: string;
  href: string;
  emoji?: string;
  brandMark?: boolean;
}

export const BROWSE_PAGES: readonly BrowsePageLink[] = [
  { label: "MMA", href: "/hub/mma", emoji: "🥊" },
  { label: "Boxing", href: "/hub/boxing", emoji: "🥊" },
  { label: "Golf", href: "/hub/golf", emoji: "⛳" },
  { label: "Tennis", href: "/hub/tennis", emoji: "🎾" },
  { label: "Esports", href: "/hub/esports", emoji: "🎮" },
  { label: "Politics", href: "/politics", emoji: "🏛" },
  { label: "Entertainment", href: "/entertainment", emoji: "🎬" },
  { label: "Economics", href: "/economics", emoji: "📈" },
  { label: "Weather", href: "/weather", emoji: "🌤" },
  { label: "AI", href: "/collections/ai", emoji: "🤖" },
  { label: "About", href: "/about", brandMark: true },
];
