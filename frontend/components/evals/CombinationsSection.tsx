"use client";

import EvalsSection from "@/components/evals/EvalsSection";
import Figure from "@/components/evals/Figure";
import { COMBINATIONS_COPY as COPY } from "@/lib/evals/copy";
import {
  COMBINATION_ROUND_ORDER,
  SINGLES_ROUND_ORDER,
  WAVE_THREE_COMBO_GROUP_ORDER,
  WAVE_THREE_DISCOVER_GROUP_ORDER,
  WAVE_THREE_FAMILY_ORDER,
  combinationsStudyTruth,
  formatPValue,
  formatPercent,
  formatWholePercent,
  greatOrKeepCount,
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
  const w3 = study.wave_three_prospective;
  const w3d = w3.discover;
  const w3c = w3.combinations;
  const W3 = COPY.waveThree;
  const num = (value: number) => (
    <Figure truth={truth} value={String(value)}>
      {value.toLocaleString("en-US")}
    </Figure>
  );
  const dec = (value: number, digits = 3) => (
    <Figure truth={truth} value={String(value)}>
      {value.toFixed(digits)}
    </Figure>
  );
  const pct = (numerator: number, denominator: number) => {
    const label = formatPercent(numerator, denominator);
    return (
      <Figure truth={truth} value={label}>
        {label}
      </Figure>
    );
  };
  const wholePct = (numerator: number, denominator: number) => {
    const label = formatWholePercent(numerator, denominator);
    return (
      <Figure truth={truth} value={label}>
        {label}
      </Figure>
    );
  };
  const pVal = (value: number) => {
    const label = formatPValue(value);
    return (
      <Figure truth={truth} value={String(value)}>
        {label}
      </Figure>
    );
  };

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

        <div className="space-y-4 rounded-lg border border-surface-border bg-surface-deep p-4" data-testid="evals-wave-three">
          <div className="space-y-1">
            <h3 className="text-caption-strong text-text-primary">{W3.heading}</h3>
            <p className="text-caption text-text-secondary">
              {W3.leadBefore} {num(w3d.overall.total)} {W3.leadMiddle} {num(w3c.overall.total)}{" "}
              {W3.leadAfter} {num(w3.cumulative_cards)} {W3.leadEnd}
            </p>
          </div>

          <div className="space-y-2">
            <h4 className="text-caption-strong text-text-primary">{W3.discoverHeading}</h4>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left" data-testid="evals-wave-three-discover">
                <thead>
                  <tr className="border-b border-surface-border text-micro text-text-secondary">
                    <th scope="col" className="py-2 pr-3 font-medium">{W3.colGroup}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colTotal}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colGreat}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colKeep}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colDull}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{W3.colPlayable}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{W3.colGreatShare}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr data-w3-discover-row="overall">
                    <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-medium text-text-primary whitespace-nowrap">
                      {W3.overallRow}
                    </th>
                    <CountCell value={w3d.overall.total} truth={truth} />
                    <CountCell value={w3d.overall.great} truth={truth} />
                    <CountCell value={w3d.overall.keep} truth={truth} />
                    <CountCell value={w3d.overall.dull} truth={truth} />
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {num(greatOrKeepCount(w3d.overall))} ({pct(greatOrKeepCount(w3d.overall), w3d.overall.total)})
                    </td>
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {pct(w3d.overall.great, w3d.overall.total)}
                    </td>
                  </tr>
                  {WAVE_THREE_DISCOVER_GROUP_ORDER.map((groupId) => {
                    const row = w3d.groups[groupId];
                    const playable = greatOrKeepCount(row);
                    return (
                      <tr key={groupId} data-w3-discover-row={groupId}>
                        <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                          {W3.discoverGroupLabels[groupId]}
                        </th>
                        <CountCell value={row.total} truth={truth} />
                        <CountCell value={row.great} truth={truth} />
                        <CountCell value={row.keep} truth={truth} />
                        <CountCell value={row.dull} truth={truth} />
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {num(playable)} ({pct(playable, row.total)})
                        </td>
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {pct(row.great, row.total)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p className="text-micro text-text-secondary" data-testid="evals-wave-three-caveat">
              {W3.discoverCaveatBefore} {num(w3d.minutes_before_card_update)} {W3.discoverCaveatAfter}
            </p>
            <dl className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3 text-caption">
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statTopVsLiveGreat}</dt>
                <dd className="text-text-primary font-medium">{pVal(w3d.fisher_p.top_vs_live_great)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statTopVsLivePlayable}</dt>
                <dd className="text-text-primary font-medium">{pVal(w3d.fisher_p.top_vs_live_playable)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statOverlookedVsRandomPlayable}</dt>
                <dd className="text-text-primary font-medium">{pVal(w3d.fisher_p.overlooked_vs_random_playable)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statAucGreat}</dt>
                <dd className="text-text-primary font-medium">{dec(w3d.ranking.auc_great)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statAucPlayable}</dt>
                <dd className="text-text-primary font-medium">{dec(w3d.ranking.auc_playable)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statAucGreatVsKeep}</dt>
                <dd className="text-text-primary font-medium">{dec(w3d.ranking.auc_great_vs_keep)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statBrierGreat}</dt>
                <dd className="text-text-primary font-medium">{dec(w3d.ranking.brier_great)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statExactGrade}</dt>
                <dd className="text-text-primary font-medium">
                  {num(w3d.ranking.exact_correct)} {W3.ofWord} {num(w3d.ranking.exact_total)} ({wholePct(w3d.ranking.exact_correct, w3d.ranking.exact_total)})
                </dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statTopTwentyBefore}</dt>
                <dd className="text-text-primary font-medium">
                  {num(w3d.ranking.top_twenty.great)} {W3.statTopTwentyGreat}{" "}
                  {num(w3d.ranking.top_twenty.keep)} {W3.statTopTwentyKeep}{" "}
                  {num(w3d.ranking.top_twenty.dull)} {W3.statTopTwentyDull}
                </dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5 sm:col-span-2 lg:col-span-3">
                <dt className="text-micro text-text-secondary">
                  {W3.statOldScreenBefore} {num(w3d.ranking.old_screen_size)} {W3.statOldScreenAfter}
                </dt>
                <dd className="text-text-primary font-medium">
                  {num(w3d.ranking.great_outside_old_screen)} {W3.ofWord} {num(w3d.overall.great)} ({wholePct(w3d.ranking.great_outside_old_screen, w3d.overall.great)})
                </dd>
              </div>
            </dl>
          </div>

          <div className="space-y-2">
            <h4 className="text-caption-strong text-text-primary">{W3.combosHeading}</h4>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left" data-testid="evals-wave-three-combos">
                <thead>
                  <tr className="border-b border-surface-border text-micro text-text-secondary">
                    <th scope="col" className="py-2 pr-3 font-medium">{W3.colGroup}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colTotal}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colGreat}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colKeep}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colDull}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{W3.colPlayable}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{W3.colGreatShare}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr data-w3-combo-row="overall">
                    <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-medium text-text-primary whitespace-nowrap">
                      {W3.overallRow}
                    </th>
                    <CountCell value={w3c.overall.total} truth={truth} />
                    <CountCell value={w3c.overall.great} truth={truth} />
                    <CountCell value={w3c.overall.keep} truth={truth} />
                    <CountCell value={w3c.overall.dull} truth={truth} />
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {num(greatOrKeepCount(w3c.overall))} ({pct(greatOrKeepCount(w3c.overall), w3c.overall.total)})
                    </td>
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {pct(w3c.overall.great, w3c.overall.total)}
                    </td>
                  </tr>
                  {WAVE_THREE_COMBO_GROUP_ORDER.map((groupId) => {
                    const row = w3c.groups[groupId];
                    const playable = greatOrKeepCount(row);
                    return (
                      <tr key={groupId} data-w3-combo-row={groupId}>
                        <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                          {W3.comboGroupLabels[groupId]}
                        </th>
                        <CountCell value={row.total} truth={truth} />
                        <CountCell value={row.great} truth={truth} />
                        <CountCell value={row.keep} truth={truth} />
                        <CountCell value={row.dull} truth={truth} />
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {num(playable)} ({pct(playable, row.total)})
                        </td>
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {pct(row.great, row.total)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <dl className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3 text-caption">
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statModelVsControlGreat}</dt>
                <dd className="text-text-primary font-medium">{pVal(w3c.fisher_p.model_vs_control_great)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statModelVsControlPlayable}</dt>
                <dd className="text-text-primary font-medium">{pVal(w3c.fisher_p.model_vs_control_playable)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statExactGrade}</dt>
                <dd className="text-text-primary font-medium">
                  {num(w3c.ranking.exact_correct)} {W3.ofWord} {num(w3c.ranking.exact_total)} ({wholePct(w3c.ranking.exact_correct, w3c.ranking.exact_total)})
                </dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statComboAucGreatAll}</dt>
                <dd className="text-text-primary font-medium">{dec(w3c.ranking.auc_great_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statComboAucGreatModel}</dt>
                <dd className="text-text-primary font-medium">{dec(w3c.ranking.auc_great_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statComboAucPlayableAll}</dt>
                <dd className="text-text-primary font-medium">{dec(w3c.ranking.auc_playable_all)}</dd>
              </div>
            </dl>
            <div className="space-y-1.5">
              <h5 className="text-micro font-medium text-text-secondary">{W3.familiesHeading}</h5>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left" data-testid="evals-wave-three-families">
                  <thead>
                    <tr className="border-b border-surface-border text-micro text-text-secondary">
                      <th scope="col" className="py-1.5 pr-3 font-medium">{W3.colIdeaType}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colGreat}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{W3.colPlayable}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {WAVE_THREE_FAMILY_ORDER.map((familyId) => {
                      const row = w3c.families[familyId];
                      return (
                        <tr key={familyId} data-w3-family-row={familyId}>
                          <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                            {W3.familyLabels[familyId]}
                          </th>
                          <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                            {num(row.great)} {W3.ofWord} {num(row.total)}
                          </td>
                          <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                            {num(row.playable)} {W3.ofWord} {num(row.total)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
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
