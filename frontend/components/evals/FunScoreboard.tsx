"use client";

import EvalsSection from "@/components/evals/EvalsSection";
import Figure from "@/components/evals/Figure";
import TruthChip from "@/components/evals/TruthChip";
import { FUN_TARGETS, funMeasures, type FunBoard, type FunTotals, type ShortReview } from "@/lib/evals/funScoreboard";
import { FUN_TOTALS_SOURCE, sourceLink } from "@/lib/evals/sources";
import type { FigureTruth } from "@/lib/evals/truth";

export const FUN_TITLE = "What’s fun to guess?";

function ScoreRow({ heading, totals, target = false }: {
  heading: string;
  totals: FunTotals;
  target?: boolean;
}) {
  const truth: FigureTruth = {
    kind: target ? "reviewed" : "last_run",
    asOf: totals.as_of,
    source: target ? sourceLink("fun-targets") : FUN_TOTALS_SOURCE,
  };
  return (
    <div data-truth-scope={truth.kind} className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-caption-strong text-text-primary">{heading}</h3>
        <TruthChip truth={truth} />
      </div>
      <dl className="grid grid-cols-2 gap-2 rounded-lg bg-surface-deep px-3 py-3 sm:grid-cols-4">
        {funMeasures(totals).map(({ label, value }) => (
          <div className="flex min-w-0 flex-col justify-between gap-1" key={label}>
            <dt className="text-caption text-text-secondary-strong">{label}</dt>
            <dd className="text-base font-semibold text-text-primary sm:text-lg">
              <Figure truth={truth}>{value}</Figure>
            </dd>
          </div>
        ))}
      </dl>
      {!target && (
        <p className="text-caption text-text-secondary-strong">
          Across the whole batch, <Figure truth={truth}>{String(totals.great)}</Figure> of{" "}
          <Figure truth={truth}>{String(totals.judgments)}</Figure> grades were Great.
        </p>
      )}
    </div>
  );
}

function UnscoredReview({ review }: { review: ShortReview }) {
  const truth: FigureTruth = { kind: "last_run", asOf: review.as_of, source: FUN_TOTALS_SOURCE };
  return (
    <div data-truth-scope={truth.kind} className="space-y-2 border-l-2 border-kit-accent pl-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-caption-strong text-text-primary">Review complete</h3>
        <TruthChip truth={truth} />
      </div>
      <p className="text-sm text-text-primary">
        This batch had <Figure truth={truth}>{String(review.judgments)}</Figure>{" "}
        {review.judgments === 1 ? "eligible grade" : "eligible grades"}. We need at least{" "}
        <Figure truth={truth}>{String(review.minimum)}</Figure> to score a batch.
        We’ll use a fresh batch for the first score.
      </p>
    </div>
  );
}

export default function FunScoreboard({ board }: { board: FunBoard | null }) {
  return (
    <EvalsSection id="fun-picks" title={FUN_TITLE}
      lead="A reviewer grades new markets without seeing how we picked them. We check the quality and variety of our top picks, then count how often the reviewer chose Great across the whole batch.">
      <div className="space-y-5">
        {!board ? (
          <p role="status" className="text-sm text-text-primary">The review totals are unavailable.</p>
        ) : board.unscored ? (
          <UnscoredReview review={board.unscored} />
        ) : !board.baseline ? (
          <p className="border-l-2 border-kit-accent pl-3 text-sm text-text-primary">
            Waiting for the first blind review of at least a hundred new markets. Earlier practice grades don’t count.
          </p>
        ) : (
          <>
            {board.current && <ScoreRow heading="Latest review" totals={board.current} />}
            <ScoreRow heading="First blind review" totals={board.baseline} />
          </>
        )}
        <ScoreRow heading="Targets" totals={FUN_TARGETS} target />
      </div>
    </EvalsSection>
  );
}
