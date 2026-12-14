"use client";

import Figure from "@/components/evals/Figure";
import RepoRefLink from "@/components/evals/RepoRefLink";
import TruthChip from "@/components/evals/TruthChip";
import { CHIP_SHAPE, RESULT_TONE } from "@/components/evals/chipStyles";
import { LADDER_COPY as COPY } from "@/lib/evals/copy";
import {
  LADDER_AREAS,
  LADDER_STEP_ORDER,
  type LadderCell,
  type LadderCount,
  type LadderStatus,
} from "@/lib/evals/ladder";
import { issueRef, pacificDayLabel, type FigureTruth } from "@/lib/evals/truth";

const STATUS_TONE: Record<LadderStatus, string> = {
  met: RESULT_TONE.pass,
  under_way: "bg-accent-brand/10 text-accent-brand border-accent-brand/25",
  tested_not_yet: RESULT_TONE.held,
  not_started: RESULT_TONE.not_run,
  not_applicable: RESULT_TONE.unknown,
};

function CountLine({ count, truth }: { count: LadderCount; truth: FigureTruth }) {
  const sep = /^[.,;:!?]/.test(count.after) ? "" : " ";
  if (count.kind === "single") {
    return (
      <span>
        {count.before ? `${count.before} ` : ""}
        <Figure
          truth={truth}
          value={String(count.value)}
          className="font-semibold text-text-primary"
        >
          {count.value.toLocaleString("en-US")}
        </Figure>
        {sep}
        {count.after}
      </span>
    );
  }
  if (count.kind === "pair") {
    return (
      <span>
        {count.before}{" "}
        <Figure
          truth={truth}
          value={String(count.first)}
          className="font-semibold text-text-primary"
        >
          {count.first.toLocaleString("en-US")}
        </Figure>{" "}
        {count.middle}{" "}
        <Figure
          truth={truth}
          value={String(count.second)}
          className="font-semibold text-text-primary"
        >
          {count.second.toLocaleString("en-US")}
        </Figure>
        {sep}
        {count.after}
      </span>
    );
  }
  return (
    <span>
      {count.before ? `${count.before} ` : ""}
      <Figure
        truth={truth}
        value={String(count.numerator)}
        className="font-semibold text-text-primary"
      >
        {count.numerator.toLocaleString("en-US")}
      </Figure>{" "}
      {COPY.ofWord}{" "}
      <Figure
        truth={truth}
        value={String(count.denominator)}
        className="font-semibold text-text-primary"
      >
        {count.denominator.toLocaleString("en-US")}
      </Figure>
      {sep}
      {count.after}
    </span>
  );
}

function StepCellView({
  areaKey,
  stepKey,
  stepOrderLabel,
  stepTitle,
  cell,
}: {
  areaKey: string;
  stepKey: string;
  stepOrderLabel: string;
  stepTitle: string;
  cell: LadderCell;
}) {
  const dated = cell.truth ? pacificDayLabel(cell.truth.asOf) ?? cell.truth.asOf : null;

  return (
    <div
      data-testid={`evals-ladder-cell-${areaKey}-${stepKey}`}
      data-truth-scope={cell.truth?.kind}
      className="rounded-lg border border-surface-border bg-surface-deep/60 p-3 flex flex-col gap-1.5"
    >
      <div className="md:hidden text-micro font-semibold text-text-muted">
        {stepOrderLabel} · {stepTitle}
      </div>
      <div className="flex flex-wrap items-center gap-1.5">
        <span className={`${CHIP_SHAPE} ${STATUS_TONE[cell.status]}`}>
          {COPY.stepBadgeLabel[cell.status]}
        </span>
        {cell.truth && dated && (
          <time dateTime={cell.truth.asOf} className="text-micro text-text-secondary">
            {dated}
          </time>
        )}
      </div>

      <p className="text-caption text-text-secondary leading-snug">
        {cell.count && cell.truth ? (
          <CountLine count={cell.count} truth={cell.truth} />
        ) : (
          cell.summary
        )}
      </p>

      {(cell.truth || cell.issueNumber) && (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          {cell.truth && <TruthChip truth={cell.truth} />}
          {cell.issueNumber && <RepoRefLink repoRef={issueRef(cell.issueNumber)} />}
        </div>
      )}

      {cell.waitsOn && (
        <p className="text-micro text-text-muted leading-snug">
          <span className="font-medium text-text-secondary">{COPY.waitsOnPrefix}</span>{" "}
          {cell.waitsOn}
        </p>
      )}
    </div>
  );
}

export default function LadderSection() {
  return (
    <section
      id="ladder"
      aria-labelledby="ladder-heading"
      data-testid="evals-ladder-section"
      className="space-y-4"
    >
      <div className="space-y-1">
        <h2 id="ladder-heading" className="text-title-2 text-text-primary">
          {COPY.heading}
        </h2>
        <p className="text-body-sm text-text-secondary">{COPY.lead}</p>
      </div>

      <div className="hidden md:grid md:grid-cols-4 gap-3 rounded-xl border border-surface-border bg-surface-card p-3">
        {LADDER_STEP_ORDER.map((stepKey) => {
          const step = COPY.steps[stepKey];
          return (
            <div key={stepKey} className="space-y-1">
              <div className="text-micro font-semibold uppercase tracking-wide text-text-muted">
                {step.orderLabel}
              </div>
              <div className="text-caption font-semibold text-text-primary">{step.title}</div>
              <p className="text-micro text-text-secondary leading-snug">{step.metWhen}</p>
            </div>
          );
        })}
      </div>

      <div className="space-y-3">
        {LADDER_AREAS.map((area) => (
          <article
            key={area.key}
            data-testid={`evals-ladder-row-${area.key}`}
            className="rounded-xl border border-surface-border bg-surface-card p-4 space-y-3"
          >
            <h3 className="text-title-3 text-text-primary">{area.name}</h3>
            <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
              {LADDER_STEP_ORDER.map((stepKey) => {
                const step = COPY.steps[stepKey];
                return (
                  <StepCellView
                    key={stepKey}
                    areaKey={area.key}
                    stepKey={stepKey}
                    stepOrderLabel={step.orderLabel}
                    stepTitle={step.title}
                    cell={area.steps[stepKey]}
                  />
                );
              })}
            </div>
          </article>
        ))}
      </div>
    </section>
  );
}
