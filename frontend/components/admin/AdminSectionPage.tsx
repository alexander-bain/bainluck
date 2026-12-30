"use client";

import { useEffect, useRef, type ReactNode } from "react";
import Link from "next/link";

import AdminErrorBoundary from "@/components/admin/AdminErrorBoundary";
import { adminHref, adminScreenKey, type AdminPlace, type AdminSection } from "@/lib/adminSections";

/** A section's name, what it is for, and the pages that belong to it but live elsewhere. */
export function AdminSectionHeader({ section }: { section: AdminSection }) {
  return (
    <header>
      <h1 className="text-xl font-bold text-text-primary">{section.label}</h1>
      <p className="mt-1 text-sm text-text-secondary-strong">{section.blurb}</p>
      {section.links && section.links.length > 0 && (
        <p className="mt-1 flex flex-wrap gap-x-4 text-sm">
          {section.links.map((link) => (
            <Link key={link.href} href={link.href} className="flex min-h-[36px] items-center font-medium text-kit-accent hover:underline">
              {link.label} →
            </Link>
          ))}
        </p>
      )}
    </header>
  );
}

/**
 * The frame every tabbed admin section shares (#16556): title, tabs, the smaller
 * row of screens inside a tab, then the screen itself.
 *
 * Tabs are links, so each one has an address that can be bookmarked, opened in a
 * new window and gone back to.
 */
export default function AdminSectionPage({
  section,
  place,
  children,
}: {
  section: AdminSection;
  place: AdminPlace;
  children: ReactNode;
}) {
  const tabs = section.tabs ?? [];
  const views = place.tab?.views ?? [];
  const screen = adminScreenKey(section, place);

  // On a phone the row of tabs is wider than the screen: bring the open one into
  // sight. Moves the row only, never the page.
  const row = useRef<HTMLElement>(null);
  useEffect(() => {
    const open = row.current?.querySelector<HTMLElement>('[aria-current="page"]');
    if (row.current && open) {
      row.current.scrollLeft = open.offsetLeft - (row.current.clientWidth - open.offsetWidth) / 2;
    }
  }, [screen]);

  return (
    <div className="space-y-5 pb-10">
      <AdminSectionHeader section={section} />

      <nav
        ref={row}
        aria-label={`${section.label} tabs`}
        className="relative -mx-4 flex gap-1 overflow-x-auto border-b border-surface-border px-4 scrollbar-hide md:mx-0 md:px-0"
      >
        {tabs.map((tab) => {
          const open = tab.key === place.tab?.key;
          return (
            <Link
              key={tab.key}
              href={adminHref(section, tab.key)}
              scroll={false}
              aria-current={open ? "page" : undefined}
              className={`flex min-h-[44px] shrink-0 items-center whitespace-nowrap border-b-2 px-3 text-sm font-medium transition-colors ${
                open
                  ? "border-kit-accent text-kit-accent"
                  : "border-transparent text-text-secondary-strong hover:text-text-primary"
              }`}
            >
              {tab.label}
            </Link>
          );
        })}
      </nav>

      {views.length > 0 && (
        <nav aria-label={`${place.tab?.label} screens`} className="flex flex-wrap gap-2">
          {views.map((view) => {
            const open = view.key === place.view?.key;
            return (
              <Link
                key={view.key}
                href={adminHref(section, place.tab?.key, view.key)}
                scroll={false}
                aria-current={open ? "page" : undefined}
                className={`flex min-h-[36px] items-center rounded-full border px-3.5 text-xs font-medium transition-colors ${
                  open
                    ? "border-kit-accent bg-accent-brand/10 text-kit-accent"
                    : "border-surface-border bg-surface-card text-text-secondary-strong hover:bg-surface-elevated"
                }`}
              >
                {view.label}
              </Link>
            );
          })}
        </nav>
      )}

      {/* Keyed, so one broken screen leaves the tabs working and the next tab starts clean. */}
      <AdminErrorBoundary key={screen}>{children}</AdminErrorBoundary>
    </div>
  );
}
