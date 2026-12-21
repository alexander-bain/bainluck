"use client";

import EvalsSection from "@/components/evals/EvalsSection";
import Figure from "@/components/evals/Figure";
import { COMBINATIONS_COPY as COPY } from "@/lib/evals/copy";
import {
  COMBINATION_ROUND_ORDER,
  SINGLES_ROUND_ORDER,
  combinationsStudyTruth,
  singlesStudyTruth,
  type CombinationsStudy,
  type UnreservedCombinationRound,
} from "@/lib/evals/combinationsStudy";
import type { FigureTruth } from "@/lib/evals/truth";

function hasUnreserved(
  round: CombinationsStudy["rounds"][keyof CombinationsStudy["rounds"]]
): round is UnreservedCombinationRound {
  return "unreserved_total" in round;
}

function CountCell({
  value,
  truth,
  testId,
}: {
  value: number;
  truth: FigureTruth;
  testId?: string;
}) {
  return (
    <td
      data-testid={testId}
      className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap"
    >
      <Figure truth={truth} value={String(value)}>
        {value.toLocaleString("en-US")}
      </Figure>
    </td>
  );
}

export default function CombinationsSection({ study }: { study: CombinationsStudy }) {
  const truth = combinationsStudyTruth(study);
  const singlesTruth = singlesStudyTruth(study);
  const c = study.component_check;

  const componentRows: { key: string; label: string; value: number }[] = [
    { key: "checked_combinations", label: COPY.componentLabels.checkedCombinations, value: c.checked_combinations },
    { key: "great_combinations", label: COPY.componentLabels.greatCombinations, value: c.great_combinations },
    { key: "great_without_great_part", label: COPY.componentLabels.greatWithoutGreatPart, value: c.great_without_great_part },
    { key: "great_from_all_dull_parts", label: COPY.componentLabels.greatFromAllDullParts, value: c.great_from_all_dull_parts },
    { key: "beat_best_part", label: COPY.componentLabels.beatBestPart, value: c.beat_best_part },
    { key: "matched_or_beat_best_part", label: COPY.componentLabels.matchedOrBeatBestPart, value: c.matched_or_beat_best_part },
  ];

  return (
    <EvalsSection
      id="combinations-study"
      title={COPY.title}
      lead={COPY.lead}
      detail={COPY.detail}
      truth={truth}
    >
      <div className="space-y-6">
        <div className="space-y-2">
          <h3 className="text-caption-strong text-text-primary">{COPY.roundsHeading}</h3>
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left" data-testid="evals-combinations-rounds">
              <thead>
                <tr className="border-b border-surface-border text-micro text-text-secondary">
                  <th scope="col" className="py-2 pr-3 font-medium">{COPY.colRound}</th>
                  <th scope="col" className="px-2 py-2 font-medium">{COPY.colTotal}</th>
                  <th scope="col" className="px-2 py-2 font-medium">{COPY.colGreat}</th>
                  <th scope="col" className="px-2 py-2 font-medium">{COPY.colKeep}</th>
                  <th scope="col" className="px-2 py-2 font-medium">{COPY.colFix}</th>
                  <th scope="col" className="px-2 py-2 font-medium">{COPY.colDull}</th>
                  <th scope="col" className="px-2 py-2 font-medium">{COPY.colDrop}</th>
                  <th scope="col" className="px-2 py-2 font-medium">{COPY.colUnreserved}</th>
                  <th scope="col" className="px-2 py-2 font-medium">{COPY.colUnreservedGreat}</th>
                  <th scope="col" className="px-2 py-2 font-medium">{COPY.colUnreservedKeep}</th>
                </tr>
              </thead>
              <tbody>
                {COMBINATION_ROUND_ORDER.map((roundId) => {
                  const row = study.rounds[roundId];
                  return (
                    <tr key={roundId} data-combinations-round={roundId}>
                      <th
                        scope="row"
                        className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap"
                      >
                        {COPY.roundLabels[roundId]}
                      </th>
                      <CountCell value={row.total} truth={truth} />
                      <CountCell value={row.great} truth={truth} />
                      <CountCell value={row.keep} truth={truth} />
                      <CountCell value={row.fix} truth={truth} />
                      <CountCell value={row.dull} truth={truth} />
                      <CountCell value={row.drop} truth={truth} />
                      {hasUnreserved(row) ? (
                        <>
                          <CountCell value={row.unreserved_total} truth={truth} />
                          <CountCell value={row.unreserved_great} truth={truth} />
                          <CountCell value={row.unreserved_keep} truth={truth} />
                        </>
                      ) : (
                        <>
                          <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-secondary">{COPY.none}</td>
                          <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-secondary">{COPY.none}</td>
                          <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-secondary">{COPY.none}</td>
                        </>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <p className="text-micro text-text-secondary">{COPY.unreservedNote}</p>
        </div>

        <div className="space-y-2">
          <h3 className="text-caption-strong text-text-primary">{COPY.singlesHeading}</h3>
          <p className="text-caption text-text-secondary">{COPY.singlesLead}</p>
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left" data-testid="evals-singles-rounds">
              <thead>
                <tr className="border-b border-surface-border text-micro text-text-secondary">
                  <th scope="col" className="py-2 pr-3 font-medium">{COPY.colRound}</th>
                  <th scope="col" className="px-2 py-2 font-medium">{COPY.colTotal}</th>
                  <th scope="col" className="px-2 py-2 font-medium">{COPY.colGreat}</th>
                  <th scope="col" className="px-2 py-2 font-medium">{COPY.colKeep}</th>
                  <th scope="col" className="px-2 py-2 font-medium">{COPY.colDull}</th>
                </tr>
              </thead>
              <tbody>
                {SINGLES_ROUND_ORDER.map((roundId) => {
                  const row = study.singles_rounds[roundId];
                  return (
                    <tr key={roundId} data-singles-round={roundId}>
                      <th
                        scope="row"
                        className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap"
                      >
                        {COPY.roundLabels[roundId]}
                      </th>
                      <CountCell value={row.total} truth={singlesTruth} />
                      <CountCell value={row.great} truth={singlesTruth} />
                      <CountCell value={row.keep} truth={singlesTruth} />
                      <CountCell value={row.dull} truth={singlesTruth} />
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>

        <div className="space-y-2" data-testid="evals-component-check">
          <h3 className="text-caption-strong text-text-primary">{COPY.componentHeading}</h3>
          <p className="text-caption text-text-secondary">{COPY.componentLead}</p>
          <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {componentRows.map((item) => (
              <div
                key={item.key}
                data-component-metric={item.key}
                className="rounded-lg border border-surface-border bg-surface-elevated p-3 space-y-1"
              >
                <dt className="text-caption text-text-secondary">{item.label}</dt>
                <dd className="text-title-3 text-text-primary">
                  <Figure truth={truth} value={String(item.value)}>
                    {item.value.toLocaleString("en-US")}
                  </Figure>
                </dd>
              </div>
            ))}
          </dl>
        </div>

        <p className="flex flex-wrap gap-x-3 gap-y-1 text-caption text-text-secondary">
          <span>{COPY.sourcesNoteBefore}</span>
          <a
            href={truth.source.href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-accent-brand hover:underline"
          >
            {COPY.combinationsSourceLink}
          </a>
          <a
            href={singlesTruth.source.href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-accent-brand hover:underline"
          >
            {COPY.singlesSourceLink}
          </a>
        </p>
      </div>
    </EvalsSection>
  );
}
