"use client";

import {
  type ClaimTruthCardData,
  type ComparePairCardData,
  type KeepFixDropCardData,
  type QuestionKind,
} from "@/lib/ranking/unifiedLabelSession";

interface UnifiedLabelCardProps {
  kind: QuestionKind;
  prompt: string;
  card: ClaimTruthCardData | ComparePairCardData | KeepFixDropCardData;
}

export default function UnifiedLabelCard({ kind, prompt, card }: UnifiedLabelCardProps) {
  return (
    <div className="rounded-xl border border-surface-border bg-surface-card p-4 shadow-sm">
      <p className="text-sm font-semibold text-text-primary">{prompt}</p>

      {kind === "claim_truth" && <ClaimTruthBody card={card as ClaimTruthCardData} />}
      {kind === "compare_pair" && <ComparePairBody card={card as ComparePairCardData} />}
      {kind === "keep_fix_drop" && <KeepFixDropBody card={card as KeepFixDropCardData} />}

      {card.what_to_check.length > 0 && (
        <div className="mt-3 rounded-lg border border-surface-border bg-surface-elevated px-3 py-2.5">
          <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
            What to check
          </p>
          <ul className="mt-1 space-y-1 text-xs leading-relaxed text-text-secondary-strong">
            {card.what_to_check.map((tip) => (
              <li key={tip}>• {tip}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function ClaimTruthBody({ card }: { card: ClaimTruthCardData }) {
  return (
    <div className="mt-3 space-y-3">
      <div className="rounded-lg border border-surface-border bg-surface-deep p-3">
        <div className="flex flex-wrap items-center gap-1.5 text-xs text-text-secondary-strong">
          <span className="rounded bg-surface-card px-2 py-0.5 font-medium border border-surface-border">
            {card.category}
          </span>
          <span>{card.source}</span>
          <span>·</span>
          <span>{card.date_line}</span>
        </div>
        <h2 className="mt-2 text-base font-semibold leading-snug text-text-primary">
          {card.title}
        </h2>
        {card.outcomes.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {card.outcomes.map((name) => (
              <span
                key={name}
                className="rounded-md border border-surface-border bg-surface-card px-2 py-0.5 text-xs text-text-primary"
              >
                {name}
              </span>
            ))}
          </div>
        )}
        {card.rules_note && (
          <p className="mt-2 text-xs leading-relaxed text-text-secondary-strong">
            Card details: {card.rules_note}
          </p>
        )}
      </div>

      <div className="rounded-lg border border-accent-brand bg-accent-brand/5 p-3">
        <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
          Claim to check
        </p>
        <p className="mt-1 text-sm font-medium leading-relaxed text-text-primary">
          “{card.claim_text}”
        </p>
      </div>
    </div>
  );
}

function ComparePairBody({ card }: { card: ComparePairCardData }) {
  const sides = [card.card_a, card.card_b];
  return (
    <div className="mt-3 space-y-2.5">
      {card.context_line && (
        <p className="text-xs font-medium text-text-secondary-strong">{card.context_line}</p>
      )}
      {sides.map((side) => (
        <div
          key={side.label}
          className="rounded-lg border border-surface-border bg-surface-deep p-3"
        >
          <span className="inline-block rounded bg-surface-card px-2 py-0.5 text-xs font-semibold text-text-primary border border-surface-border">
            {side.label}
          </span>
          <h2 className="mt-1.5 text-base font-semibold leading-snug text-text-primary">
            {side.title}
          </h2>
          <p className="mt-0.5 text-xs text-text-secondary-strong">{side.subtitle}</p>
          {side.bullets.length > 0 && (
            <ul className="mt-2 space-y-1 text-xs text-text-primary">
              {side.bullets.map((b) => (
                <li key={b}>• {b}</li>
              ))}
            </ul>
          )}
        </div>
      ))}
    </div>
  );
}

function KeepFixDropBody({ card }: { card: KeepFixDropCardData }) {
  return (
    <div className="mt-3 rounded-lg border border-surface-border bg-surface-deep p-3">
      <div className="flex flex-wrap items-center gap-1.5 text-xs text-text-secondary-strong">
        <span className="rounded bg-surface-card px-2 py-0.5 font-medium border border-surface-border">
          {card.category}
        </span>
        <span>{card.source}</span>
        <span>·</span>
        <span>{card.date_line}</span>
        {card.probability_text && (
          <>
            <span>·</span>
            <span className="font-semibold text-text-primary">{card.probability_text}</span>
          </>
        )}
      </div>

      {card.headline && (
        <p className="mt-2 text-base font-semibold leading-snug text-text-primary">
          {card.headline}
        </p>
      )}
      <p
        className={`${
          card.headline ? "mt-1 text-xs text-text-secondary-strong" : "mt-2 text-base font-semibold leading-snug text-text-primary"
        }`}
      >
        {card.title}
      </p>

      {card.outcomes.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {card.outcomes.map((name) => (
            <span
              key={name}
              className="rounded-md border border-surface-border bg-surface-card px-2 py-0.5 text-xs text-text-primary"
            >
              {name}
            </span>
          ))}
        </div>
      )}
      {card.issue_context && (
        <p className="mt-2 text-xs leading-relaxed text-text-secondary-strong">
          Context: {card.issue_context}
        </p>
      )}
    </div>
  );
}
