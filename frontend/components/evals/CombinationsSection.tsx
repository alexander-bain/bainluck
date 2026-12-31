"use client";

import EvalsSection from "@/components/evals/EvalsSection";
import Figure from "@/components/evals/Figure";
import { COMBINATIONS_COPY as COPY } from "@/lib/evals/copy";
import {
  COMBINATION_ROUND_ORDER,
  SINGLES_ROUND_ORDER,
  WAVE_FIVE_COMBO_GROUP_ORDER,
  WAVE_FIVE_DISCOVER_GROUP_ORDER,
  WAVE_FIVE_FAMILY_ORDER,
  WAVE_SIX_COMBO_GROUP_ORDER,
  WAVE_SIX_DISCOVER_GROUP_ORDER,
  WAVE_SIX_STRATA_ORDER,
  WAVE_SEVEN_B_COMBO_GROUP_ORDER,
  WAVE_SEVEN_B_DISCOVER_GROUP_ORDER,
  WAVE_FOUR_COMBO_GROUP_ORDER,
  WAVE_FOUR_DISCOVER_GROUP_ORDER,
  WAVE_FOUR_FAMILY_ORDER,
  WAVE_FOUR_LAYOUT_ORDER,
  WAVE_THREE_COMBO_GROUP_ORDER,
  WAVE_THREE_DISCOVER_GROUP_ORDER,
  WAVE_THREE_FAMILY_ORDER,
  combinationsStudyTruth,
  formatPValue,
  formatPercent,
  formatWholePercent,
  greatOrKeepCount,
  singlesStudyTruth,
  waveFiveStudyTruth,
  waveFourStudyTruth,
  waveSevenBExactTruth,
  waveSevenBStudyTruth,
  waveSixFreshnessTruth,
  waveSixStudyTruth,
  waveThreeStudyTruth,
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

function makeFormatters(truth: FigureTruth) {
  return {
    num: (value: number) => (
      <Figure truth={truth} value={String(value)}>
        {value.toLocaleString("en-US")}
      </Figure>
    ),
    dec: (value: number, digits = 3) => (
      <Figure truth={truth} value={String(value)}>
        {value.toFixed(digits)}
      </Figure>
    ),
    pct: (numerator: number, denominator: number) => {
      const label = formatPercent(numerator, denominator);
      return (
        <Figure truth={truth} value={label}>
          {label}
        </Figure>
      );
    },
    wholePct: (numerator: number, denominator: number) => {
      const label = formatWholePercent(numerator, denominator);
      return (
        <Figure truth={truth} value={label}>
          {label}
        </Figure>
      );
    },
    pVal: (value: number) => {
      const label = formatPValue(value);
      return (
        <Figure truth={truth} value={String(value)}>
          {label}
        </Figure>
      );
    },
  };
}

export default function CombinationsSection({ study }: { study: CombinationsStudy }) {
  const truth = combinationsStudyTruth(study);
  const singlesTruth = singlesStudyTruth(study);
  const w3Truth = waveThreeStudyTruth(study);
  const w4Truth = waveFourStudyTruth(study);
  const w5Truth = waveFiveStudyTruth(study);
  const w6Truth = waveSixStudyTruth(study);
  const w6FreshnessTruth = waveSixFreshnessTruth(study);
  const w7bTruth = waveSevenBStudyTruth(study);
  const w7bExactTruth = waveSevenBExactTruth(study);
  const c = study.component_check;
  const w3 = study.wave_three_prospective;
  const w3d = w3.discover;
  const w3c = w3.combinations;
  const w4 = study.wave_four_prospective;
  const w4d = w4.discover;
  const w4c = w4.combinations;
  const w5 = study.wave_five_prospective;
  const w5d = w5.discover;
  const w5c = w5.combinations;
  const w6 = study.wave_six_prospective;
  const w6d = w6.discover;
  const w6c = w6.combinations;
  const w7b = study.wave_seven_b_prospective;
  const w7bd = w7b.discover;
  const w7bc = w7b.combinations;
  const W3 = COPY.waveThree;
  const W4 = COPY.waveFour;
  const W5 = COPY.waveFive;
  const W6 = COPY.waveSix;
  const W7B = COPY.waveSevenB;
  const f3 = makeFormatters(w3Truth);
  const f4 = makeFormatters(w4Truth);
  const f5 = makeFormatters(w5Truth);
  const f6 = makeFormatters(w6Truth);
  const f6f = makeFormatters(w6FreshnessTruth);
  const f7b = makeFormatters(w7bTruth);
  const f7be = makeFormatters(w7bExactTruth);
  const legacyMissedTotal =
    w3d.ranking.great_outside_old_screen +
    w4d.ranking.great_outside_old_screen +
    w5d.ranking.great_outside_old_screen;
  const legacyGreatTotal = w3d.overall.great + w4d.overall.great + w5d.overall.great;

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
      study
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

        <div className="space-y-4 rounded-lg border border-surface-border bg-surface-deep p-4" data-testid="evals-wave-three" data-combining-wave-three="">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h3 className="text-caption-strong text-text-primary">{W3.heading}</h3>
            <a
              href={w3Truth.source.href}
              target="_blank"
              rel="noopener noreferrer"
              className="text-micro text-accent-brand hover:underline"
            >
              {W3.sourceLinkLabel}
            </a>
          </div>
          <p className="text-caption text-text-secondary">
            {W3.leadBefore} {f3.num(w3d.overall.total)} {W3.leadMiddle} {f3.num(w3c.overall.total)}{" "}
            {W3.leadAfter} {f3.num(w3.cumulative_cards)} {W3.leadEnd}
          </p>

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
                    <CountCell value={w3d.overall.total} truth={w3Truth} />
                    <CountCell value={w3d.overall.great} truth={w3Truth} />
                    <CountCell value={w3d.overall.keep} truth={w3Truth} />
                    <CountCell value={w3d.overall.dull} truth={w3Truth} />
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f3.num(greatOrKeepCount(w3d.overall))} ({f3.pct(greatOrKeepCount(w3d.overall), w3d.overall.total)})
                    </td>
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f3.pct(w3d.overall.great, w3d.overall.total)}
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
                        <CountCell value={row.total} truth={w3Truth} />
                        <CountCell value={row.great} truth={w3Truth} />
                        <CountCell value={row.keep} truth={w3Truth} />
                        <CountCell value={row.dull} truth={w3Truth} />
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f3.num(playable)} ({f3.pct(playable, row.total)})
                        </td>
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f3.pct(row.great, row.total)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p className="text-micro text-text-secondary" data-testid="evals-wave-three-caveat">
              {W3.discoverCaveatBefore} {f3.num(w3d.minutes_before_card_update)} {W3.discoverCaveatAfter}
            </p>
            <dl className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3 text-caption">
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statTopVsLiveGreat}</dt>
                <dd className="text-text-primary font-medium">{f3.pVal(w3d.fisher_p.top_vs_live_great)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statTopVsLivePlayable}</dt>
                <dd className="text-text-primary font-medium">{f3.pVal(w3d.fisher_p.top_vs_live_playable)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statOverlookedVsRandomPlayable}</dt>
                <dd className="text-text-primary font-medium">{f3.pVal(w3d.fisher_p.overlooked_vs_random_playable)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statAucGreat}</dt>
                <dd className="text-text-primary font-medium">{f3.dec(w3d.ranking.auc_great)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statAucPlayable}</dt>
                <dd className="text-text-primary font-medium">{f3.dec(w3d.ranking.auc_playable)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statAucGreatVsKeep}</dt>
                <dd className="text-text-primary font-medium">{f3.dec(w3d.ranking.auc_great_vs_keep)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statBrierGreat}</dt>
                <dd className="text-text-primary font-medium">{f3.dec(w3d.ranking.brier_great)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statExactGrade}</dt>
                <dd className="text-text-primary font-medium">
                  {f3.num(w3d.ranking.exact_correct)} {W3.ofWord} {f3.num(w3d.ranking.exact_total)} ({f3.wholePct(w3d.ranking.exact_correct, w3d.ranking.exact_total)})
                </dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statTopTwentyBefore}</dt>
                <dd className="text-text-primary font-medium">
                  {f3.num(w3d.ranking.top_twenty.great)} {W3.statTopTwentyGreat}{" "}
                  {f3.num(w3d.ranking.top_twenty.keep)} {W3.statTopTwentyKeep}{" "}
                  {f3.num(w3d.ranking.top_twenty.dull)} {W3.statTopTwentyDull}
                </dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5 sm:col-span-2 lg:col-span-3">
                <dt className="text-micro text-text-secondary">
                  {W3.statOldScreenBefore} {f3.num(w3d.ranking.old_screen_size)} {W3.statOldScreenAfter}
                </dt>
                <dd className="text-text-primary font-medium">
                  {f3.num(w3d.ranking.great_outside_old_screen)} {W3.ofWord} {f3.num(w3d.overall.great)} ({f3.wholePct(w3d.ranking.great_outside_old_screen, w3d.overall.great)})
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
                    <CountCell value={w3c.overall.total} truth={w3Truth} />
                    <CountCell value={w3c.overall.great} truth={w3Truth} />
                    <CountCell value={w3c.overall.keep} truth={w3Truth} />
                    <CountCell value={w3c.overall.dull} truth={w3Truth} />
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f3.num(greatOrKeepCount(w3c.overall))} ({f3.pct(greatOrKeepCount(w3c.overall), w3c.overall.total)})
                    </td>
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f3.pct(w3c.overall.great, w3c.overall.total)}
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
                        <CountCell value={row.total} truth={w3Truth} />
                        <CountCell value={row.great} truth={w3Truth} />
                        <CountCell value={row.keep} truth={w3Truth} />
                        <CountCell value={row.dull} truth={w3Truth} />
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f3.num(playable)} ({f3.pct(playable, row.total)})
                        </td>
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f3.pct(row.great, row.total)}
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
                <dd className="text-text-primary font-medium">{f3.pVal(w3c.fisher_p.model_vs_control_great)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statModelVsControlPlayable}</dt>
                <dd className="text-text-primary font-medium">{f3.pVal(w3c.fisher_p.model_vs_control_playable)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statExactGrade}</dt>
                <dd className="text-text-primary font-medium">
                  {f3.num(w3c.ranking.exact_correct)} {W3.ofWord} {f3.num(w3c.ranking.exact_total)} ({f3.wholePct(w3c.ranking.exact_correct, w3c.ranking.exact_total)})
                </dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statComboAucGreatModel}</dt>
                <dd className="text-text-primary font-medium">{f3.dec(w3c.ranking.auc_great_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statComboAucGreatAll}</dt>
                <dd className="text-text-primary font-medium">{f3.dec(w3c.ranking.auc_great_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statComboAucPlayableAll}</dt>
                <dd className="text-text-primary font-medium">{f3.dec(w3c.ranking.auc_playable_all)}</dd>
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
                            {f3.num(row.great)} {W3.ofWord} {f3.num(row.total)}
                          </td>
                          <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                            {f3.num(row.playable)} {W3.ofWord} {f3.num(row.total)}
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

        <div className="space-y-4 rounded-lg border border-surface-border bg-surface-deep p-4" data-testid="evals-wave-four" data-combining-wave-four="">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h3 className="text-caption-strong text-text-primary">{W4.heading}</h3>
            <a
              href={w4Truth.source.href}
              target="_blank"
              rel="noopener noreferrer"
              className="text-micro text-accent-brand hover:underline"
            >
              {W4.sourceLinkLabel}
            </a>
          </div>
          <p className="text-caption text-text-secondary">
            {W4.leadBefore} {f4.num(w4d.overall.total)} {W4.leadMiddle} {f4.num(w4c.overall.total)}{" "}
            {W4.leadAfter} {f4.num(w4.cumulative_cards)} {W4.leadEnd}
          </p>

          <div className="space-y-2">
            <h4 className="text-caption-strong text-text-primary">{W4.discoverHeading}</h4>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left" data-testid="evals-wave-four-discover">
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
                  <tr data-w4-discover-row="overall">
                    <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-medium text-text-primary whitespace-nowrap">
                      {W3.overallRow}
                    </th>
                    <CountCell value={w4d.overall.total} truth={w4Truth} />
                    <CountCell value={w4d.overall.great} truth={w4Truth} />
                    <CountCell value={w4d.overall.keep} truth={w4Truth} />
                    <CountCell value={w4d.overall.dull} truth={w4Truth} />
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f4.num(greatOrKeepCount(w4d.overall))} ({f4.pct(greatOrKeepCount(w4d.overall), w4d.overall.total)})
                    </td>
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f4.pct(w4d.overall.great, w4d.overall.total)}
                    </td>
                  </tr>
                  {WAVE_FOUR_DISCOVER_GROUP_ORDER.map((groupId) => {
                    const row = w4d.groups[groupId];
                    const playable = greatOrKeepCount(row);
                    return (
                      <tr key={groupId} data-w4-discover-row={groupId}>
                        <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                          {W4.discoverGroupLabels[groupId]}
                        </th>
                        <CountCell value={row.total} truth={w4Truth} />
                        <CountCell value={row.great} truth={w4Truth} />
                        <CountCell value={row.keep} truth={w4Truth} />
                        <CountCell value={row.dull} truth={w4Truth} />
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f4.num(playable)} ({f4.pct(playable, row.total)})
                        </td>
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f4.pct(row.great, row.total)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="space-y-1.5">
              <h5 className="text-micro font-medium text-text-secondary">{W4.layoutsHeading}</h5>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left" data-testid="evals-wave-four-layouts">
                  <thead>
                    <tr className="border-b border-surface-border text-micro text-text-secondary">
                      <th scope="col" className="py-1.5 pr-3 font-medium">{W4.colLayout}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colTotal}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colGreat}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colKeep}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colDull}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{W3.colPlayable}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {WAVE_FOUR_LAYOUT_ORDER.map((layoutId) => {
                      const row = w4d.layouts[layoutId];
                      const playable = greatOrKeepCount(row);
                      return (
                        <tr key={layoutId} data-w4-layout-row={layoutId}>
                          <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                            {W4.layoutLabels[layoutId]}
                          </th>
                          <CountCell value={row.total} truth={w4Truth} />
                          <CountCell value={row.great} truth={w4Truth} />
                          <CountCell value={row.keep} truth={w4Truth} />
                          <CountCell value={row.dull} truth={w4Truth} />
                          <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                            {f4.num(playable)} ({f4.pct(playable, row.total)})
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>

            <dl className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3 text-caption">
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statTopVsRandomPlayable}</dt>
                <dd className="text-text-primary font-medium">{f4.pVal(w4d.fisher_p.top_vs_random_playable)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statTopVsRandomGreat}</dt>
                <dd className="text-text-primary font-medium">{f4.pVal(w4d.fisher_p.top_vs_random_great)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statOverlookedVsRandomPlayable}</dt>
                <dd className="text-text-primary font-medium">{f4.pVal(w4d.fisher_p.overlooked_vs_random_playable)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statModelAucGreat}</dt>
                <dd className="text-text-primary font-medium">{f4.dec(w4d.ranking.auc_great_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statModelAucPlayable}</dt>
                <dd className="text-text-primary font-medium">{f4.dec(w4d.ranking.auc_playable_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statBrierGreat}</dt>
                <dd className="text-text-primary font-medium">{f4.dec(w4d.ranking.brier_great)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statAllAucGreat}</dt>
                <dd className="text-text-primary font-medium">{f4.dec(w4d.ranking.auc_great_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statAllAucPlayable}</dt>
                <dd className="text-text-primary font-medium">{f4.dec(w4d.ranking.auc_playable_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statExactGrade}</dt>
                <dd className="text-text-primary font-medium">
                  {f4.num(w4d.ranking.exact_correct)} {W3.ofWord} {f4.num(w4d.ranking.exact_total)} ({f4.wholePct(w4d.ranking.exact_correct, w4d.ranking.exact_total)})
                </dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statTopTwentyBefore}</dt>
                <dd className="text-text-primary font-medium">
                  {f4.num(w4d.ranking.top_twenty.great)} {W3.statTopTwentyGreat}{" "}
                  {f4.num(w4d.ranking.top_twenty.keep)} {W3.statTopTwentyKeep}{" "}
                  {f4.num(w4d.ranking.top_twenty.dull)} {W3.statTopTwentyDull}
                </dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5 sm:col-span-2">
                <dt className="text-micro text-text-secondary">
                  {W4.statOldScreenBefore} {f4.num(w4d.ranking.old_screen_size)} {W4.statOldScreenAfter}
                </dt>
                <dd className="text-text-primary font-medium">
                  {f4.num(w4d.ranking.great_outside_old_screen)} {W3.ofWord} {f4.num(w4d.overall.great)} ({f4.wholePct(w4d.ranking.great_outside_old_screen, w4d.overall.great)})
                </dd>
              </div>
            </dl>
          </div>

          <div className="space-y-2">
            <h4 className="text-caption-strong text-text-primary">{W4.combosHeading}</h4>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left" data-testid="evals-wave-four-combos">
                <thead>
                  <tr className="border-b border-surface-border text-micro text-text-secondary">
                    <th scope="col" className="py-2 pr-3 font-medium">{W3.colGroup}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colTotal}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colGreat}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colKeep}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colDull}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colDrop}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{W3.colPlayable}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{W3.colGreatShare}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr data-w4-combo-row="overall">
                    <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-medium text-text-primary whitespace-nowrap">
                      {W3.overallRow}
                    </th>
                    <CountCell value={w4c.overall.total} truth={w4Truth} />
                    <CountCell value={w4c.overall.great} truth={w4Truth} />
                    <CountCell value={w4c.overall.keep} truth={w4Truth} />
                    <CountCell value={w4c.overall.dull} truth={w4Truth} />
                    <CountCell value={w4c.overall.drop} truth={w4Truth} />
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f4.num(greatOrKeepCount(w4c.overall))} ({f4.pct(greatOrKeepCount(w4c.overall), w4c.overall.total)})
                    </td>
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f4.pct(w4c.overall.great, w4c.overall.total)}
                    </td>
                  </tr>
                  {WAVE_FOUR_COMBO_GROUP_ORDER.map((groupId) => {
                    const row = w4c.groups[groupId];
                    const playable = greatOrKeepCount(row);
                    return (
                      <tr key={groupId} data-w4-combo-row={groupId}>
                        <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                          {W4.comboGroupLabels[groupId]}
                        </th>
                        <CountCell value={row.total} truth={w4Truth} />
                        <CountCell value={row.great} truth={w4Truth} />
                        <CountCell value={row.keep} truth={w4Truth} />
                        <CountCell value={row.dull} truth={w4Truth} />
                        <CountCell value={row.drop} truth={w4Truth} />
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f4.num(playable)} ({f4.pct(playable, row.total)})
                        </td>
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f4.pct(row.great, row.total)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p className="text-micro text-text-secondary">
              {W4.lowPartsNoteBefore} {f4.num(w4c.great_from_low_standalone_parts)} {W4.lowPartsNoteAfter}
            </p>
            <div className="space-y-1.5">
              <h5 className="text-micro font-medium text-text-secondary">{W4.rankingComparisonHeading}</h5>
              <p className="text-micro text-text-secondary">{W4.rankingComparisonNote}</p>
              <dl className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3 text-caption">
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W4.statModelVsControlPlayable}</dt>
                  <dd className="text-text-primary font-medium">{f4.pVal(w4c.fisher_p.model_vs_control_playable)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W4.statModelVsControlGreat}</dt>
                  <dd className="text-text-primary font-medium">{f4.pVal(w4c.fisher_p.model_vs_control_great)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W4.statOrdinaryVsControlPlayable}</dt>
                  <dd className="text-text-primary font-medium">{f4.pVal(w4c.fisher_p.ordinary_vs_control_playable)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W4.statRubricGreatModel}</dt>
                  <dd className="text-text-primary font-medium">{f4.dec(w4c.ranking.rubric_auc_great_model)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W4.statRubricPlayableModel}</dt>
                  <dd className="text-text-primary font-medium">{f4.dec(w4c.ranking.rubric_auc_playable_model)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W4.statRubricGreatTopThirty}</dt>
                  <dd className="text-text-primary font-medium">{f4.dec(w4c.ranking.rubric_auc_great_top30)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W4.statRubricGreatAll}</dt>
                  <dd className="text-text-primary font-medium">{f4.dec(w4c.ranking.rubric_auc_great_all)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W4.statRubricPlayableAll}</dt>
                  <dd className="text-text-primary font-medium">{f4.dec(w4c.ranking.rubric_auc_playable_all)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W4.statLinearGreatModel}</dt>
                  <dd className="text-text-primary font-medium">{f4.dec(w4c.ranking.linear_auc_great_model)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W4.statLinearPlayableModel}</dt>
                  <dd className="text-text-primary font-medium">{f4.dec(w4c.ranking.linear_auc_playable_model)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W4.statLinearGreatTopThirty}</dt>
                  <dd className="text-text-primary font-medium">{f4.dec(w4c.ranking.linear_auc_great_top30)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W4.statLinearGreatAll}</dt>
                  <dd className="text-text-primary font-medium">{f4.dec(w4c.ranking.linear_auc_great_all)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W4.statLinearPlayableAll}</dt>
                  <dd className="text-text-primary font-medium">{f4.dec(w4c.ranking.linear_auc_playable_all)}</dd>
                </div>
              </dl>
            </div>
            <div className="space-y-1.5">
              <h5 className="text-micro font-medium text-text-secondary">{W4.familiesHeading}</h5>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left" data-testid="evals-wave-four-families">
                  <thead>
                    <tr className="border-b border-surface-border text-micro text-text-secondary">
                      <th scope="col" className="py-1.5 pr-3 font-medium">{W3.colIdeaType}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colGreat}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{W3.colPlayable}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {WAVE_FOUR_FAMILY_ORDER.map((familyId) => {
                      const row = w4c.families[familyId];
                      return (
                        <tr key={familyId} data-w4-family-row={familyId}>
                          <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                            {W4.familyLabels[familyId]}
                          </th>
                          <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                            {f4.num(row.great)} {W3.ofWord} {f4.num(row.total)}
                          </td>
                          <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                            {f4.num(row.playable)} {W3.ofWord} {f4.num(row.total)}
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

        <div className="space-y-4 rounded-lg border border-surface-border bg-surface-deep p-4" data-testid="evals-wave-five" data-combining-wave-five="">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h3 className="text-caption-strong text-text-primary">{W5.heading}</h3>
            <a
              href={w5Truth.source.href}
              target="_blank"
              rel="noopener noreferrer"
              className="text-micro text-accent-brand hover:underline"
            >
              {W5.sourceLinkLabel}
            </a>
          </div>
          <p className="text-caption text-text-secondary">
            {W5.leadBefore} {f5.num(w5d.overall.total)} {W5.leadMiddle} {f5.num(w5c.overall.total)}{" "}
            {W5.leadAfter} {f5.num(w5.cumulative_cards)} {W5.leadEnd}
          </p>

          <div className="space-y-2">
            <h4 className="text-caption-strong text-text-primary">{W5.discoverHeading}</h4>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left" data-testid="evals-wave-five-discover">
                <thead>
                  <tr className="border-b border-surface-border text-micro text-text-secondary">
                    <th scope="col" className="py-2 pr-3 font-medium">{W3.colGroup}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colTotal}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colGreat}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colKeep}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colFix}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{COPY.colDull}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{W3.colPlayable}</th>
                    <th scope="col" className="px-2 py-2 font-medium">{W3.colGreatShare}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr data-w5-discover-row="overall">
                    <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-medium text-text-primary whitespace-nowrap">
                      {W3.overallRow}
                    </th>
                    <CountCell value={w5d.overall.total} truth={w5Truth} />
                    <CountCell value={w5d.overall.great} truth={w5Truth} />
                    <CountCell value={w5d.overall.keep} truth={w5Truth} />
                    <CountCell value={w5d.overall.fix} truth={w5Truth} />
                    <CountCell value={w5d.overall.dull} truth={w5Truth} />
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f5.num(greatOrKeepCount(w5d.overall))} ({f5.pct(greatOrKeepCount(w5d.overall), w5d.overall.total)})
                    </td>
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f5.pct(w5d.overall.great, w5d.overall.total)}
                    </td>
                  </tr>
                  {WAVE_FIVE_DISCOVER_GROUP_ORDER.map((groupId) => {
                    const row = w5d.groups[groupId];
                    const playable = greatOrKeepCount(row);
                    return (
                      <tr key={groupId} data-w5-discover-row={groupId}>
                        <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                          {W5.discoverGroupLabels[groupId]}
                        </th>
                        <CountCell value={row.total} truth={w5Truth} />
                        <CountCell value={row.great} truth={w5Truth} />
                        <CountCell value={row.keep} truth={w5Truth} />
                        <CountCell value={row.fix} truth={w5Truth} />
                        <CountCell value={row.dull} truth={w5Truth} />
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f5.num(playable)} ({f5.pct(playable, row.total)})
                        </td>
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f5.pct(row.great, row.total)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="space-y-1.5">
              <h5 className="text-micro font-medium text-text-secondary">{W4.layoutsHeading}</h5>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left" data-testid="evals-wave-five-layouts">
                  <thead>
                    <tr className="border-b border-surface-border text-micro text-text-secondary">
                      <th scope="col" className="py-1.5 pr-3 font-medium">{W4.colLayout}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colTotal}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colGreat}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colKeep}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colFix}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colDull}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{W3.colPlayable}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {WAVE_FOUR_LAYOUT_ORDER.map((layoutId) => {
                      const row = w5d.layouts[layoutId];
                      const playable = greatOrKeepCount(row);
                      return (
                        <tr key={layoutId} data-w5-layout-row={layoutId}>
                          <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                            {W4.layoutLabels[layoutId]}
                          </th>
                          <CountCell value={row.total} truth={w5Truth} />
                          <CountCell value={row.great} truth={w5Truth} />
                          <CountCell value={row.keep} truth={w5Truth} />
                          <CountCell value={row.fix} truth={w5Truth} />
                          <CountCell value={row.dull} truth={w5Truth} />
                          <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                            {f5.num(playable)} ({f5.pct(playable, row.total)})
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>

            <dl className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3 text-caption">
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statModelAucGreat}</dt>
                <dd className="text-text-primary font-medium">{f5.dec(w5d.ranking.auc_great_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statModelAucPlayable}</dt>
                <dd className="text-text-primary font-medium">{f5.dec(w5d.ranking.auc_playable_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W5.statBrierGreatModel}</dt>
                <dd className="text-text-primary font-medium">{f5.dec(w5d.ranking.brier_great_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statAllAucGreat}</dt>
                <dd className="text-text-primary font-medium">{f5.dec(w5d.ranking.auc_great_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statAllAucPlayable}</dt>
                <dd className="text-text-primary font-medium">{f5.dec(w5d.ranking.auc_playable_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W5.statBrierGreatAll}</dt>
                <dd className="text-text-primary font-medium">{f5.dec(w5d.ranking.brier_great_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statExactGrade}</dt>
                <dd className="text-text-primary font-medium">
                  {f5.num(w5d.ranking.exact_correct)} {W3.ofWord} {f5.num(w5d.ranking.exact_total)} ({f5.wholePct(w5d.ranking.exact_correct, w5d.ranking.exact_total)})
                </dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5 sm:col-span-2">
                <dt className="text-micro text-text-secondary">
                  {W5.statOldScreenWaveFiveBefore} {f5.num(w5d.ranking.old_screen_size)} {W5.statOldScreenWaveFiveAfter}
                </dt>
                <dd className="text-text-primary font-medium">
                  {f5.num(w5d.ranking.great_outside_old_screen)} {W3.ofWord} {f5.num(w5d.overall.great)} ({f5.wholePct(w5d.ranking.great_outside_old_screen, w5d.overall.great)})
                </dd>
              </div>
            </dl>
            <p className="text-micro text-text-secondary">{W5.exhaustionNote}</p>
          </div>

          <div className="space-y-2">
            <h4 className="text-caption-strong text-text-primary">{W5.combosHeading}</h4>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left" data-testid="evals-wave-five-combos">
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
                  <tr data-w5-combo-row="overall">
                    <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-medium text-text-primary whitespace-nowrap">
                      {W3.overallRow}
                    </th>
                    <CountCell value={w5c.overall.total} truth={w5Truth} />
                    <CountCell value={w5c.overall.great} truth={w5Truth} />
                    <CountCell value={w5c.overall.keep} truth={w5Truth} />
                    <CountCell value={w5c.overall.dull} truth={w5Truth} />
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f5.num(greatOrKeepCount(w5c.overall))} ({f5.pct(greatOrKeepCount(w5c.overall), w5c.overall.total)})
                    </td>
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f5.pct(w5c.overall.great, w5c.overall.total)}
                    </td>
                  </tr>
                  {WAVE_FIVE_COMBO_GROUP_ORDER.map((groupId) => {
                    const row = w5c.groups[groupId];
                    const playable = greatOrKeepCount(row);
                    return (
                      <tr key={groupId} data-w5-combo-row={groupId}>
                        <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                          {W5.comboGroupLabels[groupId]}
                        </th>
                        <CountCell value={row.total} truth={w5Truth} />
                        <CountCell value={row.great} truth={w5Truth} />
                        <CountCell value={row.keep} truth={w5Truth} />
                        <CountCell value={row.dull} truth={w5Truth} />
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f5.num(playable)} ({f5.pct(playable, row.total)})
                        </td>
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f5.pct(row.great, row.total)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="space-y-1.5">
              <h5 className="text-micro font-medium text-text-secondary">{W5.rankingHeading}</h5>
              <p className="text-micro text-text-secondary">{W5.rankingNote}</p>
              <dl className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3 text-caption">
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W5.statOrdinaryVsControlPlayable}</dt>
                  <dd className="text-text-primary font-medium">{f5.pVal(w5c.fisher_p.ordinary_vs_control_playable)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W3.statExactGrade}</dt>
                  <dd className="text-text-primary font-medium">
                    {f5.num(w5c.ranking.exact_correct)} {W3.ofWord} {f5.num(w5c.ranking.exact_total)} ({f5.wholePct(w5c.ranking.exact_correct, w5c.ranking.exact_total)})
                  </dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W5.statSynergyBrierModel}</dt>
                  <dd className="text-text-primary font-medium">{f5.dec(w5c.ranking.synergy_brier_great_model)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W5.statRubricGreatModel}</dt>
                  <dd className="text-text-primary font-medium">{f5.dec(w5c.ranking.rubric_auc_great_model)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W5.statRubricPlayableModel}</dt>
                  <dd className="text-text-primary font-medium">{f5.dec(w5c.ranking.rubric_auc_playable_model)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W5.statSynergyGreatModel}</dt>
                  <dd className="text-text-primary font-medium">{f5.dec(w5c.ranking.synergy_auc_great_model)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W5.statSynergyPlayableModel}</dt>
                  <dd className="text-text-primary font-medium">{f5.dec(w5c.ranking.synergy_auc_playable_model)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W5.statCombinedGreatModel}</dt>
                  <dd className="text-accent-brand font-semibold">{f5.dec(w5c.ranking.combined_auc_great_model)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W5.statCombinedPlayableModel}</dt>
                  <dd className="text-text-primary font-medium">{f5.dec(w5c.ranking.combined_auc_playable_model)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W5.statRubricGreatAll}</dt>
                  <dd className="text-text-primary font-medium">{f5.dec(w5c.ranking.rubric_auc_great_all)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W5.statRubricPlayableAll}</dt>
                  <dd className="text-text-primary font-medium">{f5.dec(w5c.ranking.rubric_auc_playable_all)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W5.statSynergyGreatAll}</dt>
                  <dd className="text-text-primary font-medium">{f5.dec(w5c.ranking.synergy_auc_great_all)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W5.statSynergyPlayableAll}</dt>
                  <dd className="text-text-primary font-medium">{f5.dec(w5c.ranking.synergy_auc_playable_all)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W5.statCombinedGreatAll}</dt>
                  <dd className="text-text-primary font-medium">{f5.dec(w5c.ranking.combined_auc_great_all)}</dd>
                </div>
                <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                  <dt className="text-micro text-text-secondary">{W5.statCombinedPlayableAll}</dt>
                  <dd className="text-text-primary font-medium">{f5.dec(w5c.ranking.combined_auc_playable_all)}</dd>
                </div>
              </dl>
            </div>

            <div className="space-y-1.5">
              <h5 className="text-micro font-medium text-text-secondary">{W5.familiesHeading}</h5>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left" data-testid="evals-wave-five-families">
                  <thead>
                    <tr className="border-b border-surface-border text-micro text-text-secondary">
                      <th scope="col" className="py-1.5 pr-3 font-medium">{W3.colIdeaType}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colGreat}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{W3.colPlayable}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {WAVE_FIVE_FAMILY_ORDER.map((familyId) => {
                      const row = w5c.families[familyId];
                      return (
                        <tr key={familyId} data-w5-family-row={familyId}>
                          <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                            {W5.familyLabels[familyId]}
                          </th>
                          <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                            {f5.num(row.great)} {W3.ofWord} {f5.num(row.total)}
                          </td>
                          <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                            {f5.num(row.playable)} {W3.ofWord} {f5.num(row.total)}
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

        <div className="space-y-4 rounded-lg border border-surface-border bg-surface-deep p-4" data-testid="evals-wave-six" data-combining-wave-six="">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h3 className="text-caption-strong text-text-primary">{W6.heading}</h3>
            <a
              href={w6Truth.source.href}
              target="_blank"
              rel="noopener noreferrer"
              className="text-micro text-accent-brand hover:underline"
            >
              {W6.sourceLinkLabel}
            </a>
          </div>
          <p className="text-caption text-text-secondary">
            {W6.leadBefore} {f6.num(w6d.overall.total)} {W6.leadMiddle} {f6.num(w6c.overall.total)}{" "}
            {W6.leadAfter} {f6.num(w6.cumulative_cards)} {W6.leadEnd}
          </p>

          <div className="space-y-2">
            <h4 className="text-caption-strong text-text-primary">{W6.discoverHeading}</h4>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left" data-testid="evals-wave-six-discover">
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
                  <tr data-w6-discover-row="overall">
                    <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-medium text-text-primary whitespace-nowrap">
                      {W3.overallRow}
                    </th>
                    <CountCell value={w6d.overall.total} truth={w6Truth} />
                    <CountCell value={w6d.overall.great} truth={w6Truth} />
                    <CountCell value={w6d.overall.keep} truth={w6Truth} />
                    <CountCell value={w6d.overall.dull} truth={w6Truth} />
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f6.num(greatOrKeepCount(w6d.overall))} ({f6.pct(greatOrKeepCount(w6d.overall), w6d.overall.total)})
                    </td>
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f6.pct(w6d.overall.great, w6d.overall.total)}
                    </td>
                  </tr>
                  {WAVE_SIX_DISCOVER_GROUP_ORDER.map((groupId) => {
                    const row = w6d.groups[groupId];
                    const playable = greatOrKeepCount(row);
                    return (
                      <tr key={groupId} data-w6-discover-row={groupId}>
                        <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                          {W6.discoverGroupLabels[groupId]}
                        </th>
                        <CountCell value={row.total} truth={w6Truth} />
                        <CountCell value={row.great} truth={w6Truth} />
                        <CountCell value={row.keep} truth={w6Truth} />
                        <CountCell value={row.dull} truth={w6Truth} />
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f6.num(playable)} ({f6.pct(playable, row.total)})
                        </td>
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f6.pct(row.great, row.total)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="space-y-1.5">
              <h5 className="text-micro font-medium text-text-secondary">{W4.layoutsHeading}</h5>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left" data-testid="evals-wave-six-layouts">
                  <thead>
                    <tr className="border-b border-surface-border text-micro text-text-secondary">
                      <th scope="col" className="py-1.5 pr-3 font-medium">{W4.colLayout}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colTotal}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colGreat}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colKeep}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colDull}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{W3.colPlayable}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{W3.colGreatShare}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {WAVE_FOUR_LAYOUT_ORDER.map((layoutId) => {
                      const row = w6d.layouts[layoutId];
                      const playable = greatOrKeepCount(row);
                      return (
                        <tr key={layoutId} data-w6-layout-row={layoutId}>
                          <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                            {W4.layoutLabels[layoutId]}
                          </th>
                          <CountCell value={row.total} truth={w6Truth} />
                          <CountCell value={row.great} truth={w6Truth} />
                          <CountCell value={row.keep} truth={w6Truth} />
                          <CountCell value={row.dull} truth={w6Truth} />
                          <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                            {f6.num(playable)} ({f6.pct(playable, row.total)})
                          </td>
                          <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                            {f6.pct(row.great, row.total)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="space-y-1.5">
              <h5 className="text-micro font-medium text-text-secondary">{W6.freshVsArchivedHeading}</h5>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left" data-testid="evals-wave-six-discover-freshness">
                  <thead>
                    <tr className="border-b border-surface-border text-micro text-text-secondary">
                      <th scope="col" className="py-1.5 pr-3 font-medium">{W6.colCohort}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colGreat}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{W3.colPlayable}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(
                      [
                        ["fresh", W6.freshLabel, w6d.fresh_vs_archived.fresh],
                        ["archived", W6.archivedLabel, w6d.fresh_vs_archived.archived],
                      ] as const
                    ).map(([id, label, row]) => (
                      <tr key={id} data-w6-discover-cohort={id}>
                        <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                          {label}
                        </th>
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f6.num(row.great)} {W3.ofWord} {f6.num(row.total)}
                        </td>
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f6.num(greatOrKeepCount(row))} {W3.ofWord} {f6.num(row.total)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            <dl className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3 text-caption">
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W6.statFreshVsRandomGreat}</dt>
                <dd className="text-text-primary font-medium">{f6.pVal(w6d.fisher_p.fresh_vs_random_great)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W6.statFreshVsRandomPlayable}</dt>
                <dd className="text-text-primary font-medium">{f6.pVal(w6d.fisher_p.fresh_vs_random_playable)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W6.statTopVsRandomPlayable}</dt>
                <dd className="text-text-primary font-medium">{f6.pVal(w6d.fisher_p.top_vs_random_playable)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statModelAucGreat}</dt>
                <dd className="text-text-primary font-medium">{f6.dec(w6d.ranking.auc_great_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statModelAucPlayable}</dt>
                <dd className="text-text-primary font-medium">{f6.dec(w6d.ranking.auc_playable_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W5.statBrierGreatModel}</dt>
                <dd className="text-text-primary font-medium">{f6.dec(w6d.ranking.brier_great_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statAllAucGreat}</dt>
                <dd className="text-text-primary font-medium">{f6.dec(w6d.ranking.auc_great_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statAllAucPlayable}</dt>
                <dd className="text-text-primary font-medium">{f6.dec(w6d.ranking.auc_playable_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W5.statBrierGreatAll}</dt>
                <dd className="text-text-primary font-medium">{f6.dec(w6d.ranking.brier_great_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5 sm:col-span-2 lg:col-span-3">
                <dt className="text-micro text-text-secondary">{W3.statExactGrade}</dt>
                <dd className="text-text-primary font-medium">
                  {f6.num(w6d.ranking.exact_correct)} {W3.ofWord} {f6.num(w6d.ranking.exact_total)} ({f6.wholePct(w6d.ranking.exact_correct, w6d.ranking.exact_total)})
                </dd>
              </div>
            </dl>
          </div>

          <div className="space-y-2">
            <h4 className="text-caption-strong text-text-primary">{W6.combosHeading}</h4>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left" data-testid="evals-wave-six-combos">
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
                  <tr data-w6-combo-row="overall">
                    <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-medium text-text-primary whitespace-nowrap">
                      {W3.overallRow}
                    </th>
                    <CountCell value={w6c.overall.total} truth={w6Truth} />
                    <CountCell value={w6c.overall.great} truth={w6Truth} />
                    <CountCell value={w6c.overall.keep} truth={w6Truth} />
                    <CountCell value={w6c.overall.dull} truth={w6Truth} />
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f6.num(greatOrKeepCount(w6c.overall))} ({f6.pct(greatOrKeepCount(w6c.overall), w6c.overall.total)})
                    </td>
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f6.pct(w6c.overall.great, w6c.overall.total)}
                    </td>
                  </tr>
                  {WAVE_SIX_COMBO_GROUP_ORDER.map((groupId) => {
                    const row = w6c.groups[groupId];
                    const playable = greatOrKeepCount(row);
                    return (
                      <tr key={groupId} data-w6-combo-row={groupId}>
                        <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                          {W6.comboGroupLabels[groupId]}
                        </th>
                        <CountCell value={row.total} truth={w6Truth} />
                        <CountCell value={row.great} truth={w6Truth} />
                        <CountCell value={row.keep} truth={w6Truth} />
                        <CountCell value={row.dull} truth={w6Truth} />
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f6.num(playable)} ({f6.pct(playable, row.total)})
                        </td>
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f6.pct(row.great, row.total)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="space-y-1.5">
              <h5 className="text-micro font-medium text-text-secondary">{W6.strataHeading}</h5>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left" data-testid="evals-wave-six-strata">
                  <thead>
                    <tr className="border-b border-surface-border text-micro text-text-secondary">
                      <th scope="col" className="py-1.5 pr-3 font-medium">{W6.colStratum}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colGreat}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colKeep}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colDull}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{W6.colModelPlayable}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{W6.colControlPlayable}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {WAVE_SIX_STRATA_ORDER.map((stratumId) => {
                      const s = w6c.option_strata[stratumId];
                      const modelPlayable = greatOrKeepCount(s.model);
                      const controlPlayable = greatOrKeepCount(s.control);
                      return (
                        <tr key={stratumId} data-w6-stratum-row={stratumId}>
                          <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                            {W6.strataLabels[stratumId]}
                          </th>
                          <CountCell value={s.model.great} truth={w6Truth} />
                          <CountCell value={s.model.keep} truth={w6Truth} />
                          <CountCell value={s.model.dull} truth={w6Truth} />
                          <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                            {f6.num(modelPlayable)} {W3.ofWord} {f6.num(s.model.total)} ({f6.pct(modelPlayable, s.model.total)})
                          </td>
                          <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                            {f6.num(controlPlayable)} {W3.ofWord} {f6.num(s.control.total)} ({f6.pct(controlPlayable, s.control.total)})
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="space-y-1.5">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h5 className="text-micro font-medium text-text-secondary">{W6.freshVsArchivedCombosHeading}</h5>
                <a
                  href={w6FreshnessTruth.source.href}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-micro text-accent-brand hover:underline"
                >
                  {W6.freshnessAddendumLabel}
                </a>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left" data-testid="evals-wave-six-combos-freshness">
                  <thead>
                    <tr className="border-b border-surface-border text-micro text-text-secondary">
                      <th scope="col" className="py-1.5 pr-3 font-medium">{W6.colCohort}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{W6.colCohortSize}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colGreat}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{W3.colPlayable}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(
                      [
                        ["fresh", W6.freshLabel, w6c.fresh_vs_archived_model.fresh],
                        ["archived", W6.archivedLabel, w6c.fresh_vs_archived_model.archived],
                      ] as const
                    ).map(([id, label, row]) => (
                      <tr key={id} data-w6-combo-cohort={id}>
                        <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                          {label}
                        </th>
                        <td data-w6-cohort-size="" className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f6f.num(row.total)}
                        </td>
                        <td data-w6-cohort-outcome="" className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f6.num(row.great)} {W3.ofWord} {f6.num(row.total)}
                        </td>
                        <td data-w6-cohort-outcome="" className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f6.num(greatOrKeepCount(row))} {W3.ofWord} {f6.num(row.total)}
                        </td>
                      </tr>
                    ))}
                    <tr data-w6-combo-cohort="control-fresh">
                      <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                        {W6.freshLabelControls}
                      </th>
                      <td data-w6-cohort-size="" className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                        {f6f.num(w6c.fresh_vs_archived_control.fresh)}
                      </td>
                      <td data-w6-cohort-outcome="" className="border-b border-surface-border px-2 py-1.5 text-caption text-text-secondary whitespace-nowrap">
                        {W6.noObservations}
                      </td>
                      <td data-w6-cohort-outcome="" className="border-b border-surface-border px-2 py-1.5 text-caption text-text-secondary whitespace-nowrap">
                        {W6.noObservations}
                      </td>
                    </tr>
                    <tr data-w6-combo-cohort="control-archived">
                      <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                        {W6.archivedLabelControls}
                      </th>
                      <td data-w6-cohort-size="" className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                        {f6f.num(w6c.fresh_vs_archived_control.archived)}
                      </td>
                      <td data-w6-cohort-outcome="" className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                        {f6.num(w6c.groups.matched_control.great)} {W3.ofWord} {f6.num(w6c.fresh_vs_archived_control.archived)}
                      </td>
                      <td data-w6-cohort-outcome="" className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                        {f6.num(greatOrKeepCount(w6c.groups.matched_control))} {W3.ofWord} {f6.num(w6c.fresh_vs_archived_control.archived)}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p className="text-micro text-text-secondary">{W6.freshnessPendingNote}</p>
            </div>

            <p className="text-micro text-text-secondary">{W6.rankingNote}</p>
            <dl className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3 text-caption">
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W6.statModelVsControlPlayable}</dt>
                <dd className="text-text-primary font-medium">{f6.pVal(w6c.fisher_p.model_vs_control_playable)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W6.statPairsVsControlPlayable}</dt>
                <dd className="text-text-primary font-medium">{f6.pVal(w6c.fisher_p.pairs_model_vs_control_playable)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statExactGrade}</dt>
                <dd className="text-text-primary font-medium">
                  {f6.num(w6c.ranking.exact_correct)} {W3.ofWord} {f6.num(w6c.ranking.exact_total)} ({f6.wholePct(w6c.ranking.exact_correct, w6c.ranking.exact_total)})
                </dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W6.statRubricGreatModel}</dt>
                <dd className="text-text-primary font-medium">{f6.dec(w6c.ranking.rubric_auc_great_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W6.statRubricPlayableModel}</dt>
                <dd className="text-text-primary font-medium">{f6.dec(w6c.ranking.rubric_auc_playable_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W6.statModelGreatModel}</dt>
                <dd className="text-text-primary font-medium">{f6.dec(w6c.ranking.model_auc_great_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W6.statModelPlayableModel}</dt>
                <dd className="text-text-primary font-medium">{f6.dec(w6c.ranking.model_auc_playable_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W6.statRubricGreatAll}</dt>
                <dd className="text-text-primary font-medium">{f6.dec(w6c.ranking.rubric_auc_great_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W6.statRubricPlayableAll}</dt>
                <dd className="text-text-primary font-medium">{f6.dec(w6c.ranking.rubric_auc_playable_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W6.statModelGreatAll}</dt>
                <dd className="text-text-primary font-medium">{f6.dec(w6c.ranking.model_auc_great_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W6.statModelPlayableAll}</dt>
                <dd className="text-text-primary font-medium">{f6.dec(w6c.ranking.model_auc_playable_all)}</dd>
              </div>
            </dl>
          </div>

          <div className="space-y-1.5">
            <h4 className="text-caption-strong text-text-primary">{W6.topicHeading}</h4>
            <p className="text-micro text-text-secondary">{W6.topicNote}</p>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left" data-testid="evals-wave-six-topics">
                <thead>
                  <tr className="border-b border-surface-border text-micro text-text-secondary">
                    <th scope="col" className="py-1.5 pr-3 font-medium">{W6.colTopicGroup}</th>
                    <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colTotal}</th>
                    <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colGreat}</th>
                    <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colKeep}</th>
                    <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colDull}</th>
                    <th scope="col" className="px-2 py-1.5 font-medium">{W6.colDullShare}</th>
                    <th scope="col" className="px-2 py-1.5 font-medium">{W3.colPlayable}</th>
                  </tr>
                </thead>
                <tbody>
                  {(
                    [
                      ["low_interest", W6.lowInterestLabel, w6.topic_diagnostic.low_interest],
                      ["mainstream", W6.mainstreamLabel, w6.topic_diagnostic.mainstream],
                    ] as const
                  ).map(([id, label, row]) => (
                    <tr key={id} data-w6-topic-row={id}>
                      <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                        {label}
                      </th>
                      <CountCell value={row.total} truth={w6Truth} />
                      <CountCell value={row.great} truth={w6Truth} />
                      <CountCell value={row.keep} truth={w6Truth} />
                      <CountCell value={row.dull} truth={w6Truth} />
                      <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                        {f6.pct(row.dull, row.total)}
                      </td>
                      <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                        {f6.num(greatOrKeepCount(row))} {W3.ofWord} {f6.num(row.total)} ({f6.pct(greatOrKeepCount(row), row.total)})
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>

        <div className="space-y-4 rounded-lg border border-surface-border bg-surface-deep p-4" data-testid="evals-wave-seven-b" data-combining-wave-seven-b="">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h3 className="text-caption-strong text-text-primary">{W7B.heading}</h3>
            <a
              href={w7bTruth.source.href}
              target="_blank"
              rel="noopener noreferrer"
              className="text-micro text-accent-brand hover:underline"
            >
              {W7B.sourceLinkLabel}
            </a>
          </div>
          <p className="text-caption text-text-secondary">
            {W7B.leadBefore} {f7b.num(w7bd.overall.total)} {W7B.leadMiddle} {f7b.num(w7bc.overall.total)}{" "}
            {W7B.leadAfter} {f7b.num(w7b.cumulative_cards)} {W7B.leadEnd}
          </p>

          <div className="space-y-2">
            <h4 className="text-caption-strong text-text-primary">{W7B.discoverHeading}</h4>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left" data-testid="evals-wave-seven-b-discover">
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
                  <tr data-w7b-discover-row="overall">
                    <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-medium text-text-primary whitespace-nowrap">
                      {W3.overallRow}
                    </th>
                    <CountCell value={w7bd.overall.total} truth={w7bTruth} />
                    <CountCell value={w7bd.overall.great} truth={w7bTruth} />
                    <CountCell value={w7bd.overall.keep} truth={w7bTruth} />
                    <CountCell value={w7bd.overall.dull} truth={w7bTruth} />
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f7b.num(greatOrKeepCount(w7bd.overall))} ({f7b.pct(greatOrKeepCount(w7bd.overall), w7bd.overall.total)})
                    </td>
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f7b.pct(w7bd.overall.great, w7bd.overall.total)}
                    </td>
                  </tr>
                  {WAVE_SEVEN_B_DISCOVER_GROUP_ORDER.map((groupId) => {
                    const row = w7bd.groups[groupId];
                    const playable = greatOrKeepCount(row);
                    return (
                      <tr key={groupId} data-w7b-discover-row={groupId}>
                        <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                          {W7B.discoverGroupLabels[groupId]}
                        </th>
                        <CountCell value={row.total} truth={w7bTruth} />
                        <CountCell value={row.great} truth={w7bTruth} />
                        <CountCell value={row.keep} truth={w7bTruth} />
                        <CountCell value={row.dull} truth={w7bTruth} />
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f7b.num(playable)} ({f7b.pct(playable, row.total)})
                        </td>
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f7b.pct(row.great, row.total)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="space-y-1.5">
              <h5 className="text-micro font-medium text-text-secondary">{W7B.freshVsArchivedHeading}</h5>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left" data-testid="evals-wave-seven-b-discover-freshness">
                  <thead>
                    <tr className="border-b border-surface-border text-micro text-text-secondary">
                      <th scope="col" className="py-1.5 pr-3 font-medium">{W6.colCohort}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colGreat}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{W3.colPlayable}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(
                      [
                        ["fresh", W6.freshLabel, w7bd.fresh_vs_archived.fresh],
                        ["archived", W6.archivedLabel, w7bd.fresh_vs_archived.archived],
                      ] as const
                    ).map(([id, label, row]) => (
                      <tr key={id} data-w7b-discover-cohort={id}>
                        <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                          {label}
                        </th>
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f7b.num(row.great)} {W3.ofWord} {f7b.num(row.total)}
                        </td>
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f7b.num(greatOrKeepCount(row))} {W3.ofWord} {f7b.num(row.total)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            <dl className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3 text-caption">
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W7B.statFreshVsRandomPlayable}</dt>
                <dd className="text-text-primary font-medium">{f7b.pVal(w7bd.fisher_p.fresh_vs_random_playable)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W7B.statFreshVsRandomGreat}</dt>
                <dd className="text-text-primary font-medium">{f7b.pVal(w7bd.fisher_p.fresh_vs_random_great)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W3.statExactGrade}</dt>
                <dd className="text-text-primary font-medium">
                  {f7b.num(w7bd.ranking.exact_correct)} {W3.ofWord} {f7b.num(w7bd.ranking.exact_total)} ({f7b.wholePct(w7bd.ranking.exact_correct, w7bd.ranking.exact_total)})
                </dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statModelAucGreat}</dt>
                <dd className="text-text-primary font-medium">{f7b.dec(w7bd.ranking.auc_great_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statModelAucPlayable}</dt>
                <dd className="text-text-primary font-medium">{f7b.dec(w7bd.ranking.auc_playable_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W7B.statBrierGreatModel}</dt>
                <dd className="text-text-primary font-medium">{f7b.dec(w7bd.ranking.brier_great_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statAllAucGreat}</dt>
                <dd className="text-text-primary font-medium">{f7b.dec(w7bd.ranking.auc_great_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W4.statAllAucPlayable}</dt>
                <dd className="text-text-primary font-medium">{f7b.dec(w7bd.ranking.auc_playable_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W7B.statBrierGreatAll}</dt>
                <dd className="text-text-primary font-medium">{f7b.dec(w7bd.ranking.brier_great_all)}</dd>
              </div>
            </dl>
          </div>

          <div className="space-y-2">
            <h4 className="text-caption-strong text-text-primary">{W7B.combosHeading}</h4>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left" data-testid="evals-wave-seven-b-combos">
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
                  <tr data-w7b-combo-row="overall">
                    <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-medium text-text-primary whitespace-nowrap">
                      {W3.overallRow}
                    </th>
                    <CountCell value={w7bc.overall.total} truth={w7bTruth} />
                    <CountCell value={w7bc.overall.great} truth={w7bTruth} />
                    <CountCell value={w7bc.overall.keep} truth={w7bTruth} />
                    <CountCell value={w7bc.overall.dull} truth={w7bTruth} />
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f7b.num(greatOrKeepCount(w7bc.overall))} ({f7b.pct(greatOrKeepCount(w7bc.overall), w7bc.overall.total)})
                    </td>
                    <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                      {f7b.pct(w7bc.overall.great, w7bc.overall.total)}
                    </td>
                  </tr>
                  {WAVE_SEVEN_B_COMBO_GROUP_ORDER.map((groupId) => {
                    const row = w7bc.groups[groupId];
                    const playable = greatOrKeepCount(row);
                    return (
                      <tr key={groupId} data-w7b-combo-row={groupId}>
                        <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                          {W7B.comboGroupLabels[groupId]}
                        </th>
                        <CountCell value={row.total} truth={w7bTruth} />
                        <CountCell value={row.great} truth={w7bTruth} />
                        <CountCell value={row.keep} truth={w7bTruth} />
                        <CountCell value={row.dull} truth={w7bTruth} />
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f7b.num(playable)} ({f7b.pct(playable, row.total)})
                        </td>
                        <td className="border-b border-surface-border px-2 py-1.5 text-caption text-text-primary whitespace-nowrap">
                          {f7b.pct(row.great, row.total)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="space-y-1.5">
              <h5 className="text-micro font-medium text-text-secondary">{W7B.freshVsArchivedCombosHeading}</h5>
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left" data-testid="evals-wave-seven-b-combos-freshness">
                  <thead>
                    <tr className="border-b border-surface-border text-micro text-text-secondary">
                      <th scope="col" className="py-1.5 pr-3 font-medium">{W6.colCohort}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colTotal}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colGreat}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colKeep}</th>
                      <th scope="col" className="px-2 py-1.5 font-medium">{COPY.colDull}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(
                      [
                        ["model-fresh", W7B.freshModelLabel, w7bc.fresh_vs_archived_model.fresh],
                        ["model-archived", W7B.archivedModelLabel, w7bc.fresh_vs_archived_model.archived],
                        ["control-fresh", W7B.freshControlLabel, w7bc.fresh_vs_archived_control.fresh],
                        ["control-archived", W7B.archivedControlLabel, w7bc.fresh_vs_archived_control.archived],
                      ] as const
                    ).map(([id, label, row]) => (
                      <tr key={id} data-w7b-combo-cohort={id}>
                        <th scope="row" className="border-b border-surface-border py-1.5 pr-3 text-caption font-normal text-text-primary whitespace-nowrap">
                          {label}
                        </th>
                        <CountCell value={row.total} truth={w7bTruth} />
                        <CountCell value={row.great} truth={w7bTruth} />
                        <CountCell value={row.keep} truth={w7bTruth} />
                        <CountCell value={row.dull} truth={w7bTruth} />
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            <p className="text-micro text-text-secondary">{W7B.comboControlNote}</p>
            <dl className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3 text-caption">
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W7B.statRubricGreatModel}</dt>
                <dd className="text-accent-brand font-semibold">{f7b.dec(w7bc.ranking.rubric_auc_great_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W7B.statRubricPlayableModel}</dt>
                <dd className="text-text-primary font-medium">{f7b.dec(w7bc.ranking.rubric_auc_playable_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W7B.statComboBrierModel}</dt>
                <dd className="text-text-primary font-medium">{f7b.dec(w7bc.ranking.brier_great_model)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W7B.statRubricGreatAll}</dt>
                <dd className="text-text-primary font-medium">{f7b.dec(w7bc.ranking.rubric_auc_great_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W7B.statRubricPlayableAll}</dt>
                <dd className="text-text-primary font-medium">{f7b.dec(w7bc.ranking.rubric_auc_playable_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5">
                <dt className="text-micro text-text-secondary">{W7B.statComboBrierAll}</dt>
                <dd className="text-text-primary font-medium">{f7b.dec(w7bc.ranking.brier_great_all)}</dd>
              </div>
              <div className="rounded-lg border border-surface-border bg-surface-card p-2.5 sm:col-span-2 lg:col-span-3" data-w7b-exact-addendum="">
                <dt className="flex flex-wrap items-baseline justify-between gap-2 text-micro text-text-secondary">
                  <span>{W3.statExactGrade}</span>
                  <a
                    href={w7bExactTruth.source.href}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-accent-brand hover:underline"
                  >
                    {W7B.exactAddendumLabel}
                  </a>
                </dt>
                <dd className="text-text-primary font-medium">
                  {f7be.num(w7bc.ranking.exact_correct)} {W3.ofWord} {f7be.num(w7bc.ranking.exact_total)} ({f7be.wholePct(w7bc.ranking.exact_correct, w7bc.ranking.exact_total)})
                </dd>
              </div>
            </dl>
          </div>
        </div>

        <div className="space-y-2 rounded-lg border border-surface-border bg-surface-elevated p-4" data-testid="evals-three-wave-summary" data-combining-trajectory="">
          <h3 className="text-caption-strong text-text-primary">{W5.trajectoryHeading}</h3>
          <p className="text-caption text-text-primary">
            {W5.trajectoryWaveThree}: {f3.dec(w3c.ranking.auc_great_model)} ·{" "}
            {W5.trajectoryWaveFour}: {f4.dec(w4c.ranking.rubric_auc_great_model)} ·{" "}
            {W5.trajectoryWaveFive}: {f5.dec(w5c.ranking.rubric_auc_great_model)} ·{" "}
            {W5.trajectoryWaveSix}: {f6.dec(w6c.ranking.rubric_auc_great_model)} ·{" "}
            {W5.trajectoryWaveSevenB}: {f7b.dec(w7bc.ranking.rubric_auc_great_model)}
          </p>
          <p className="text-micro text-text-secondary">
            {W5.trajectoryCaveatBefore}{" "}
            {f7b.num(w7bc.groups.model_pairs.great + w7bc.groups.model_trio.great)}{" "}
            {W5.trajectoryCaveatMiddle}{" "}
            {f7b.num(w7bc.groups.model_pairs.total + w7bc.groups.model_trio.total)}{" "}
            {W5.trajectoryCaveatAfter}
          </p>
          <p className="text-micro text-text-secondary">
            {W5.statOldScreenCumulativeLabel}{" "}
            {f3.num(w3d.ranking.great_outside_old_screen)} + {f4.num(w4d.ranking.great_outside_old_screen)} +{" "}
            {f5.num(w5d.ranking.great_outside_old_screen)} = {f5.num(legacyMissedTotal)} {W3.ofWord}{" "}
            {f5.num(legacyGreatTotal)} ({f5.pct(legacyMissedTotal, legacyGreatTotal)})
          </p>
          <p className="text-micro text-text-secondary">{W5.auditPendingNote}</p>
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
          <a
            href={w3Truth.source.href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-accent-brand hover:underline"
          >
            {W3.sourceLinkLabel}
          </a>
          <a
            href={w4Truth.source.href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-accent-brand hover:underline"
          >
            {W4.sourceLinkLabel}
          </a>
          <a
            href={w5Truth.source.href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-accent-brand hover:underline"
          >
            {W5.sourceLinkLabel}
          </a>
          <a
            href={w6Truth.source.href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-accent-brand hover:underline"
          >
            {W6.sourceLinkLabel}
          </a>
          <a
            href={w6FreshnessTruth.source.href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-accent-brand hover:underline"
          >
            {W6.freshnessAddendumLabel}
          </a>
          <a
            href={w7bTruth.source.href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-accent-brand hover:underline"
          >
            {W7B.sourceLinkLabel}
          </a>
          <a
            href={w7bExactTruth.source.href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-accent-brand hover:underline"
          >
            {W7B.exactAddendumLabel}
          </a>
        </p>
      </div>
    </EvalsSection>
  );
}
