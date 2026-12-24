import Figure from "@/components/evals/Figure";
import RepoRefLink from "@/components/evals/RepoRefLink";
import TruthChip from "@/components/evals/TruthChip";
import { EVENING_READINGS, EVENING_COPY, EVENING_TRUTH } from "@/lib/evals/oneEvening";
import { issueRef } from "@/lib/evals/truth";

/** Seven rows' first numbers, from one evening: what was right, what was not, and what was not looked at. */
export default function OneEvening() {
  return (
    <div
      data-evals-observation="one-evening"
      data-truth-scope={EVENING_TRUTH.kind}
      className="space-y-2 border-t border-surface-border pt-2.5"
    >
      <div className="space-y-0.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-caption font-semibold text-text-primary">{EVENING_COPY.title}</span>
          <TruthChip truth={EVENING_TRUTH} />
        </div>
        <p className="text-micro text-text-secondary">{EVENING_COPY.lead}</p>
      </div>
      <ul className="grid gap-x-5 gap-y-2.5 md:grid-cols-2">
        {EVENING_READINGS.map((reading) => (
          <li key={reading.row} data-evals-reading={reading.row} className="space-y-0.5">
            <p className="text-caption text-text-secondary">
              <span className="font-semibold text-text-primary">{reading.title}</span>{" "}
              {reading.says.map((part, i) =>
                typeof part === "string" ? (
                  part
                ) : (
                  <Figure key={i} truth={EVENING_TRUTH} value={String(part.value)} className="font-semibold text-text-primary">
                    {part.text}
                  </Figure>
                )
              )}{" "}
              <RepoRefLink repoRef={issueRef(reading.issue)} />
            </p>
            <p className="text-micro text-text-secondary">{reading.not}</p>
          </li>
        ))}
      </ul>
    </div>
  );
}
