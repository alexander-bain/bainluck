import Link from "next/link";

const PAGES = [
  { key: "inbox", href: "/grade/label", label: "Owner inbox", subtitle: "Your active checks and optional queues." },
  { key: "friends", href: "/grade", label: "Helper daily round", subtitle: "The same daily pair round your helpers see." },
] as const;

/** The owner's two grading pages, one tap apart. It sits at the top of both. */
export default function GradeSwitch({ here }: { here: (typeof PAGES)[number]["key"] }) {
  const active = PAGES.find((p) => p.key === here) ?? PAGES[0];
  return (
    <div className="mb-3">
      <nav aria-label="Grading pages" className="grid grid-cols-2 gap-1 rounded-xl border border-surface-border bg-surface-card p-1">
        {PAGES.map(({ key, href, label }) => (
          <Link
            key={key}
            href={href}
            aria-current={key === here ? "page" : undefined}
            className={`inline-flex min-h-11 items-center justify-center rounded-lg px-2 text-center text-sm font-semibold ${
              key === here ? "bg-surface-elevated text-text-primary" : "text-kit-accent hover:bg-surface-elevated"
            }`}
          >
            {label}
          </Link>
        ))}
      </nav>
      <p className="mt-1 px-1 text-xs text-text-secondary-strong">{active.subtitle}</p>
    </div>
  );
}
