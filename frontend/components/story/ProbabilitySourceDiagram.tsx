import { PROBABILITY_SOURCE_LIST } from "@/lib/probabilitySourceCopy";

export default function ProbabilitySourceDiagram() {
  return (
    <figure
      aria-hidden="true"
      className="flex items-center justify-between gap-3 rounded-xl border border-surface-border bg-surface-deep px-3.5 py-2.5 text-xs text-text-secondary"
    >
      <span className="min-w-0 font-medium">{PROBABILITY_SOURCE_LIST}</span>
      <span className="flex shrink-0 items-center gap-1.5">
        <span className="text-text-muted">&rarr;</span>
        <span className="rounded-md bg-accent-brand/15 px-2 py-0.5 font-bold text-accent-brand">
          One chance
        </span>
      </span>
    </figure>
  );
}
