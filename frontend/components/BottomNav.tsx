"use client";

import { useState, useRef, useEffect } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useAnalyticsContext } from "@/components/Analytics";
import BainLuckMark from "@/components/BainLuckMark";
import { GUESS_STORAGE_CHANGED_EVENT, hasPlayedTodayGame } from "@/lib/guess/storage";

const browsePages: { label: string; href: string; emoji?: string; brandMark?: boolean }[] = [
  { label: "MMA", href: "/hub/mma", emoji: "🥊" },
  { label: "Boxing", href: "/hub/boxing", emoji: "🥊" },
  { label: "Golf", href: "/hub/golf", emoji: "⛳" },
  { label: "Tennis", href: "/hub/tennis", emoji: "🎾" },
  { label: "Esports", href: "/hub/esports", emoji: "🎮" },
  { label: "Politics", href: "/politics", emoji: "🏛" },
  { label: "Entertainment", href: "/entertainment", emoji: "🎬" },
  { label: "Economics", href: "/economics", emoji: "📈" },
  { label: "Weather", href: "/weather", emoji: "🌤" },
  { label: "About", href: "/about", brandMark: true },
];

export default function BottomNav() {
  const pathname = usePathname();
  const { track } = useAnalyticsContext();
  const [browseOpen, setBrowseOpen] = useState(false);
  const [showPlayDot, setShowPlayDot] = useState(false);
  const browseRef = useRef<HTMLDivElement>(null);
  const browseButtonRef = useRef<HTMLButtonElement>(null);

  const isBrowseActive = browsePages.some((p) => pathname === p.href);

  // #10476 — a page change (a followed link, Back) always leaves Browse shut.
  useEffect(() => {
    setBrowseOpen(false);
  }, [pathname]);

  // Decision 625: A — dot on Play until today's daily game is finished on this device.
  useEffect(() => {
    const syncPlayDot = () => setShowPlayDot(!hasPlayedTodayGame());
    syncPlayDot();
    if (typeof window === "undefined") return;
    window.addEventListener(GUESS_STORAGE_CHANGED_EVENT, syncPlayDot);
    window.addEventListener("storage", syncPlayDot);
    return () => {
      window.removeEventListener(GUESS_STORAGE_CHANGED_EVENT, syncPlayDot);
      window.removeEventListener("storage", syncPlayDot);
    };
  }, [pathname]);

  useEffect(() => {
    if (!browseOpen) return;
    function handleClick(e: MouseEvent) {
      if (browseRef.current && !browseRef.current.contains(e.target as Node)) {
        setBrowseOpen(false);
      }
    }
    function handleKey(e: KeyboardEvent) {
      // #10479 — closing unmounts the link that held focus; hand it back to
      // Browse (as DesktopNav does) instead of dropping it to <body>.
      if (e.key === "Escape") {
        setBrowseOpen(false);
        browseButtonRef.current?.focus();
      }
    }
    document.addEventListener("mousedown", handleClick);
    document.addEventListener("keydown", handleKey);
    return () => {
      document.removeEventListener("mousedown", handleClick);
      document.removeEventListener("keydown", handleKey);
    };
  }, [browseOpen]);

  const tabs = [
    {
      label: "Discover",
      href: "/",
      icon: DiscoverIcon,
      isActive: pathname === "/" || pathname === "" || pathname === "/discover",
    },
    {
      label: "Sports",
      href: "/sports",
      icon: FeedIcon,
      isActive: pathname === "/sports",
    },
    {
      label: "Play",
      href: "/guess",
      icon: PlayIcon,
      isActive: pathname === "/guess" || Boolean(pathname?.startsWith("/guess/")),
    },
    {
      label: "Browse",
      href: null as string | null,
      icon: BrowseIcon,
      isActive: isBrowseActive,
    },
    {
      label: "My Stuff",
      href: "/my-stuff",
      icon: UserIcon,
      isActive: pathname === "/my-stuff" || pathname === "/preferences" || pathname === "/onboarding",
    },
  ];

  return (
    <nav
      className="md:hidden fixed bottom-0 left-0 right-0 z-50"
      ref={browseRef}
      aria-label="Mobile navigation"
      /* #7848 — this bar is painted OVER the page at z-50, so the bottom of the
         viewport is not the bottom of what a reader can see: the last 57px of any
         overlay are behind it. Anything that positions itself against the bottom
         of the screen reads this marker and stops above it. Today that is the
         win-probability chart tooltip (`chartTooltipViewportShift`), whose card is
         taller than its plot. Marked here rather than matched on the class list so
         the coupling is greppable from both ends and a restyle cannot silently
         break it — `md:hidden` means the element is display:none on desktop, and a
         zero-height rect is read as "no obstruction". */
      data-viewport-bottom-obstruction=""
    >
      {browseOpen && (
        <>
          <div
            className="fixed inset-0 bg-black/20 z-40" aria-hidden="true"
            onClick={() => setBrowseOpen(false)}
          />
          {/* #10476 — bounded to the screen above the tab bar and scrollable,
              so every link in a long menu can still be reached and tapped. */}
          <div
            id="mobile-browse-panel"
            className="relative z-50 mx-4 mb-2 max-h-[calc(100dvh-7rem)] overflow-y-auto overscroll-contain bg-surface-card rounded-2xl border border-surface-border shadow-lg"
          >
            {browsePages.map((page) => (
              <Link
                key={page.href}
                href={page.href}
                onClick={() => {
                  setBrowseOpen(false);
                  track("navigation_click", {
                    click_type: "nav_tab" as const,
                    from_page: pathname || "/",
                    to_page: page.href,
                  });
                }}
                className={`flex items-center gap-3 px-4 py-3 text-sm transition-colors ${
                  pathname === page.href
                    ? "text-accent-brand bg-accent-brand/5"
                    : "text-text-primary hover:bg-surface-elevated active:bg-surface-elevated"
                }`}
              >
                <span className="text-base">{page.brandMark ? <BainLuckMark size={16} /> : page.emoji}</span>
                <span className="font-medium">{page.label}</span>
              </Link>
            ))}
          </div>
        </>
      )}

      <div className="bg-surface-card/95 backdrop-blur-lg border-t border-surface-border bottom-nav-safe">
        <div className="flex items-center justify-around h-14 max-w-md mx-auto">
          {tabs.map((tab) =>
            tab.href ? (
              <Link
                key={tab.label}
                href={tab.href}
                onClick={() => {
                  if (!tab.isActive) {
                    track("navigation_click", {
                      click_type: "nav_tab" as const,
                      from_page: pathname || "/",
                      to_page: tab.href,
                    });
                  }
                }}
                aria-current={tab.isActive ? "page" : undefined}
                aria-label={tab.label}
                className={`flex flex-col items-center justify-center gap-0.5 flex-1 h-full transition-colors ${
                  tab.isActive
                    ? "text-accent-brand"
                    : "text-text-muted hover:text-text-secondary"
                }`}
              >
                <span className="relative inline-flex">
                  <tab.icon active={tab.isActive} />
                  {tab.href === "/guess" && showPlayDot && (
                    <span
                      data-testid="play-unplayed-dot"
                      aria-hidden="true"
                      className="absolute -top-0.5 -right-1 w-2 h-2 rounded-full bg-accent-danger"
                    />
                  )}
                </span>
                <span className="text-[10px] font-medium tracking-wide">
                  {tab.label}
                </span>
              </Link>
            ) : (
              <button
                key={tab.label}
                ref={browseButtonRef}
                onClick={() => {
                  setBrowseOpen(!browseOpen);
                  if (!browseOpen) {
                    track("navigation_click", {
                      click_type: "nav_tab" as const,
                      from_page: pathname || "/",
                      to_page: "/browse",
                    });
                  }
                }}
                aria-expanded={browseOpen}
                aria-controls={browseOpen ? "mobile-browse-panel" : undefined}
                aria-label="Browse"
                className={`flex flex-col items-center justify-center gap-0.5 flex-1 h-full transition-colors ${
                  tab.isActive || browseOpen
                    ? "text-accent-brand"
                    : "text-text-muted hover:text-text-secondary"
                }`}
              >
                <tab.icon active={tab.isActive || browseOpen} />
                <span className="text-[10px] font-medium tracking-wide">
                  {tab.label}
                </span>
              </button>
            )
          )}
        </div>
      </div>
    </nav>
  );
}

function FeedIcon({ active }: { active: boolean }) {
  return (
    <svg
      aria-hidden="true"
      width="22"
      height="22"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={active ? 2.5 : 1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <rect x="3" y="3" width="7" height="7" rx="1" />
      <rect x="14" y="3" width="7" height="7" rx="1" />
      <rect x="3" y="14" width="7" height="7" rx="1" />
      <rect x="14" y="14" width="7" height="7" rx="1" />
    </svg>
  );
}

function DiscoverIcon({ active }: { active: boolean }) {
  return (
    <svg
      aria-hidden="true"
      width="22"
      height="22"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={active ? 2.5 : 1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <circle cx="12" cy="12" r="10" />
      <polygon points="16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76" fill={active ? "currentColor" : "none"} />
    </svg>
  );
}

function BrowseIcon({ active }: { active: boolean }) {
  return (
    <svg
      aria-hidden="true"
      width="22"
      height="22"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={active ? 2.5 : 1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <circle cx="8" cy="8" r="4" />
      <circle cx="16" cy="8" r="4" />
      <circle cx="8" cy="16" r="4" />
      <circle cx="16" cy="16" r="4" />
    </svg>
  );
}

function UserIcon({ active }: { active: boolean }) {
  return (
    <svg
      aria-hidden="true"
      width="22"
      height="22"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={active ? 2.5 : 1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M20 21v-2a4 4 0 00-4-4H8a4 4 0 00-4 4v2" />
      <circle cx="12" cy="7" r="4" />
    </svg>
  );
}

function PlayIcon({ active }: { active: boolean }) {
  return (
    <svg
      aria-hidden="true"
      width="22"
      height="22"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={active ? 2.5 : 1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <circle cx="12" cy="12" r="9.5" />
      <polygon
        points="10 8.5 16 12 10 15.5 10 8.5"
        fill={active ? "currentColor" : "none"}
      />
    </svg>
  );
}
