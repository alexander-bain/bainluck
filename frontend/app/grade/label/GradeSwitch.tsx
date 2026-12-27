import Link from "next/link";

const PAGES = [
  { key: "inbox", href: "/grade/label", label: "Grading inbox" },
  { key: "friends", href: "/grade", label: "Friends & family" },
] as const;

/** The owner's two grading pages, one tap apart. It sits at the top of both. */
export default function GradeSwitch({ here }: { here: (typeof PAGES)[number]["key"] }) {
  return (
    <nav aria-label="Grading pages" className="mb-3 grid grid-cols-2 gap-1 rounded-xl border border-surface-border bg-surface-card p-1">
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
  );
}
