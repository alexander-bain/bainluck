"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useAnalyticsContext } from "@/components/Analytics";
import BainLuckMark from "@/components/BainLuckMark";
import { GUESS_STORAGE_CHANGED_EVENT, hasPlayedTodayGame } from "@/lib/guess/storage";
import { useState, useRef, useEffect } from "react";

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

export default function DesktopNav() {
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
    function handleKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setBrowseOpen(false);
        browseButtonRef.current?.focus();
      }
    }
    document.addEventListener("keydown", handleKey);
    return () => document.removeEventListener("keydown", handleKey);
  }, [browseOpen]);

  useEffect(() => {
    function handleClick(e: MouseEvent) {
      if (browseRef.current && !browseRef.current.contains(e.target as Node)) {
        setBrowseOpen(false);
      }
    }
    document.addEventListener("mousedown", handleClick);
    return () => document.removeEventListener("mousedown", handleClick);
  }, []);

  const tabs = [
    {
      label: "Discover",
      href: "/",
      isActive: pathname === "/" || pathname === "" || pathname === "/discover",
    },
    {
      label: "Sports",
      href: "/sports",
      isActive: pathname === "/sports",
    },
    {
      label: "Play",
      href: "/guess",
      isActive: pathname === "/guess" || Boolean(pathname?.startsWith("/guess/")),
    },
    {
      label: "My Stuff",
      href: "/my-stuff",
      isActive: pathname === "/my-stuff" || pathname === "/preferences" || pathname === "/onboarding",
    },
  ];

  return (
    <nav className="hidden md:flex items-center gap-1 shrink-0" aria-label="Main navigation">
      {tabs.slice(0, 3).map((tab) => (
        <Link
          key={tab.href}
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
          className={`relative inline-flex items-center px-2.5 lg:px-3 py-1.5 rounded-lg text-sm font-medium whitespace-nowrap shrink-0 transition-colors ${
            tab.isActive
              ? "text-accent-brand bg-accent-brand/10"
              : "text-text-muted hover:text-text-secondary hover:bg-surface-elevated"
          }`}
        >
          {tab.label}
          {tab.href === "/guess" && showPlayDot && (
            <span
              data-testid="play-unplayed-dot"
              aria-hidden="true"
              className="absolute top-1 right-1 w-1.5 h-1.5 rounded-full bg-accent-danger pointer-events-none"
            />
          )}
        </Link>
      ))}

      {/* Browse dropdown */}
      <div ref={browseRef} className="relative shrink-0">
        <button
          ref={browseButtonRef}
          onClick={() => setBrowseOpen(!browseOpen)}
          onMouseEnter={() => setBrowseOpen(true)}
          aria-expanded={browseOpen}
          aria-controls={browseOpen ? "desktop-browse-panel" : undefined}
          className={`px-2.5 lg:px-3 py-1.5 rounded-lg text-sm font-medium whitespace-nowrap shrink-0 transition-colors flex items-center gap-1 ${
            isBrowseActive
              ? "text-accent-brand bg-accent-brand/10"
              : "text-text-muted hover:text-text-secondary hover:bg-surface-elevated"
          }`}
        >
          Browse
          <svg aria-hidden="true" className={`w-3 h-3 transition-transform ${browseOpen ? "rotate-180" : ""}`} fill="none" viewBox="0 0 24 24" strokeWidth={2.5} stroke="currentColor">
            <path strokeLinecap="round" strokeLinejoin="round" d="m19.5 8.25-7.5 7.5-7.5-7.5" />
          </svg>
        </button>
        {browseOpen && (
          <div
            id="desktop-browse-panel"
            className="absolute top-full left-0 mt-1 w-60 max-h-[min(70vh,36rem)] overflow-y-auto overscroll-contain bg-surface-card border border-surface-border rounded-xl shadow-lg py-1 z-50"
            onMouseLeave={() => setBrowseOpen(false)}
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
                className={`flex items-center gap-2.5 px-4 py-2.5 text-sm transition-colors ${
                  pathname === page.href
                    ? "text-accent-brand bg-accent-brand/5"
                    : "text-text-secondary hover:bg-surface-elevated hover:text-text-primary"
                }`}
              >
                <span>{page.brandMark ? <BainLuckMark size={16} /> : page.emoji}</span>
                <span className="font-medium">{page.label}</span>
              </Link>
            ))}
          </div>
        )}
      </div>

      {tabs.slice(3).map((tab) => (
        <Link
          key={tab.href}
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
          className={`relative inline-flex items-center px-2.5 lg:px-3 py-1.5 rounded-lg text-sm font-medium whitespace-nowrap shrink-0 transition-colors ${
            tab.isActive
              ? "text-accent-brand bg-accent-brand/10"
              : "text-text-muted hover:text-text-secondary hover:bg-surface-elevated"
          }`}
        >
          {tab.label}
          {tab.href === "/guess" && showPlayDot && (
            <span
              data-testid="play-unplayed-dot"
              aria-hidden="true"
              className="absolute top-1 right-1 w-1.5 h-1.5 rounded-full bg-accent-danger pointer-events-none"
            />
          )}
        </Link>
      ))}
    </nav>
  );
}
