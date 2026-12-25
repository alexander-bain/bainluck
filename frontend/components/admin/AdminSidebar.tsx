"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import {
  Activity,
  Bug,
  ChevronLeft,
  Database,
  KeyRound,
  LayoutGrid,
  LineChart,
  Lock,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  X,
} from "lucide-react";

import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import {
  ADMIN_SECTIONS,
  adminSectionForPath,
  MARKET_FACT_CHECK_HREF,
  type AdminSection,
} from "@/lib/adminSections";

const ICONS: Record<string, ReactNode> = {
  health: <Activity className="h-4 w-4" />,
  analytics: <LineChart className="h-4 w-4" />,
  content: <LayoutGrid className="h-4 w-4" />,
  data: <Database className="h-4 w-4" />,
  bugs: <Bug className="h-4 w-4" />,
  access: <KeyRound className="h-4 w-4" />,
};

const COLLAPSE_KEY = "bainluck_admin_sidebar_collapsed";

/** The sections this person can use, and the one they are in. */
function useAdminNav(): { sections: readonly AdminSection[]; here: AdminSection | null } {
  const pathname = usePathname();
  const { accessLevel } = useAdminAuth();
  return {
    sections: ADMIN_SECTIONS.filter((section) => !section.ownerOnly || accessLevel === "owner"),
    here: adminSectionForPath(pathname),
  };
}

function SectionLinks({ onPick }: { onPick?: () => void }) {
  const { sections, here } = useAdminNav();
  return (
    <ul className="space-y-1">
      {sections.map((section) => {
        const open = section.key === here?.key;
        return (
          <li key={section.key}>
            <Link
              href={section.href}
              onClick={onPick}
              aria-current={open ? "page" : undefined}
              className={`flex min-h-[40px] items-center gap-2.5 rounded-lg px-3 text-sm font-medium transition-colors ${
                open
                  ? "bg-accent-brand/10 text-kit-accent"
                  : "text-text-secondary-strong hover:bg-surface-elevated hover:text-text-primary"
              }`}
            >
              {ICONS[section.key]}
              {section.label}
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

/**
 * Who is signed in, and the way back to the secret prompt from every admin page.
 *
 * #6024: a wrong secret used to be unrecoverable without knowing that a reload
 * clears it. #5952: on the account path the same control is an escape hatch to
 * the secret, and the line above it says which account the SERVER recognised, so
 * a reader who is seeing the wrong data knows whose view it is.
 */
function SignedInAs() {
  const { clearSecret, mode, email } = useAdminAuth();
  return (
    <div className="mt-3 border-t border-surface-border pt-3">
      {mode === "account" && (
        <p className="px-3 pb-1 text-[11px] leading-snug text-text-muted">
          Signed in as{" "}
          <span className="break-all text-text-secondary">{email ?? "your account"}</span>
        </p>
      )}
      <button
        type="button"
        onClick={() => clearSecret()}
        className="flex min-h-[40px] w-full items-center gap-2.5 rounded-lg px-3 text-xs font-medium text-text-secondary transition-colors hover:bg-surface-elevated hover:text-text-primary"
      >
        <Lock className="h-4 w-4" />
        {mode === "account" ? "Use the admin secret" : "Change admin secret"}
      </button>
    </div>
  );
}

/** The sidebar is hidden on a phone, so there the same six open from a button. */
export function AdminPhoneMenu() {
  const pathname = usePathname();
  const [open, setOpen] = useState(false);

  useEffect(() => setOpen(false), [pathname]);

  // Fact checking fills the phone's screen, and answers are saved there offline.
  if (pathname === MARKET_FACT_CHECK_HREF) return null;

  return (
    <div className="mb-4 md:hidden">
      <button
        type="button"
        aria-expanded={open}
        aria-controls="admin-phone-menu"
        onClick={() => setOpen(!open)}
        className="flex min-h-[44px] w-full items-center justify-between rounded-xl border border-surface-border bg-surface-card px-4 text-sm font-semibold text-text-primary"
      >
        Admin menu
        {open ? <X className="h-4 w-4 text-text-muted" /> : <Menu className="h-4 w-4 text-text-muted" />}
      </button>
      {open && (
        <nav
          id="admin-phone-menu"
          aria-label="Admin"
          className="mt-2 rounded-xl border border-surface-border bg-surface-card p-2"
        >
          <SectionLinks onPick={() => setOpen(false)} />
          <SignedInAs />
        </nav>
      )}
    </div>
  );
}

export default function AdminSidebar() {
  const pathname = usePathname();
  const { sections, here } = useAdminNav();
  const [collapsed, setCollapsed] = useState(false);

  useEffect(() => {
    if (pathname === MARKET_FACT_CHECK_HREF) {
      setCollapsed(true);
    } else {
      setCollapsed(localStorage.getItem(COLLAPSE_KEY) === "true");
    }
  }, [pathname]);

  const toggleCollapse = () => {
    const next = !collapsed;
    setCollapsed(next);
    localStorage.setItem(COLLAPSE_KEY, String(next));
  };

  if (collapsed) {
    return (
      <aside className="hidden w-12 shrink-0 flex-col items-center gap-3 border-r border-surface-border bg-surface-card py-4 md:flex">
        <button
          type="button"
          onClick={toggleCollapse}
          className="rounded-lg p-1.5 text-text-muted transition-colors hover:bg-surface-elevated hover:text-text-secondary"
          title="Expand sidebar"
          aria-label="Expand sidebar"
        >
          <PanelLeftOpen className="h-4 w-4" />
        </button>
        <div className="w-6 border-t border-surface-border" />
        <nav aria-label="Admin" className="flex flex-col items-center gap-3">
          {sections.map((section) => {
            const open = section.key === here?.key;
            return (
              <Link
                key={section.key}
                href={section.href}
                aria-current={open ? "page" : undefined}
                aria-label={section.label}
                title={section.label}
                className={`rounded-lg p-1.5 transition-colors ${
                  open
                    ? "bg-accent-brand/10 text-kit-accent"
                    : "text-text-muted hover:bg-surface-elevated hover:text-text-secondary"
                }`}
              >
                {ICONS[section.key]}
              </Link>
            );
          })}
        </nav>
      </aside>
    );
  }

  return (
    <aside className="hidden w-56 shrink-0 flex-col overflow-y-auto border-r border-surface-border bg-surface-card md:flex">
      <div className="flex items-center justify-between border-b border-surface-border px-4 py-3">
        <Link href="/admin" className="flex items-center gap-2 text-sm font-semibold text-text-primary">
          <ChevronLeft className="h-3.5 w-3.5 text-text-muted" />
          Admin
        </Link>
        <button
          type="button"
          onClick={toggleCollapse}
          className="rounded-md p-1 text-text-muted transition-colors hover:bg-surface-elevated hover:text-text-secondary"
          title="Collapse sidebar"
          aria-label="Collapse sidebar"
        >
          <PanelLeftClose className="h-4 w-4" />
        </button>
      </div>
      <nav aria-label="Admin" className="flex-1 px-2 py-3">
        <SectionLinks />
        <SignedInAs />
      </nav>
    </aside>
  );
}
