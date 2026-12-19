"use client";

import { useEffect, useRef, useState } from "react";
import { pacificDayLabel } from "@/lib/evals/truth";
import { parseFunProgress, TRAITS, type FunProgress } from "@/lib/ranking/funProgress";

const MAX_BYTES = 16 * 1024;

function date(day: string) {
  return <time dateTime={day}>{pacificDayLabel(day)}, {day.slice(0, 4)}</time>;
}

function GreatRate({ great, total }: { great: number; total: number }) {
  return (
    <span className="tabular-nums">
      <strong className="block font-semibold text-text-primary">
        {(great / total).toLocaleString("en-US", { style: "percent", maximumFractionDigits: 1 })}
      </strong>
      {great} of {total}
    </span>
  );
}

function Change({ previous_great_20: before, current_great_20: now }: NonNullable<FunProgress["comparison"]>) {
  const difference = now - before;
  return (
    <>
      <p className="text-base font-semibold text-text-primary">
        {difference === 0 ? "No change" : `${Math.abs(difference)} ${difference > 0 ? "more" : "fewer"} Great ${Math.abs(difference) === 1 ? "pick" : "picks"}`}
      </p>
      <p>Both rankings used the same set of markets. The new top 20 had {now} Great {now === 1 ? "pick" : "picks"}. The previous top 20 had {before}.</p>
    </>
  );
}

function FunProgressReading({ report }: { report: FunProgress }) {
  return (
    <div className="space-y-4 text-sm leading-relaxed text-text-secondary-strong [overflow-wrap:anywhere]">
      <div className="rounded-lg bg-surface-deep p-3">
        <p className="text-xs font-medium">{date(report.week_start)} through {date(report.as_of)}</p>
        <p className="mt-1 text-2xl font-bold tabular-nums text-text-primary">{report.great} Great {report.great === 1 ? "pick" : "picks"}</p>
        <p>This report covers {report.judgments} {report.judgments === 1 ? "market" : "markets"}.</p>
        <p>Grades set aside for testing still count as finished. We leave them out of this report.</p>
      </div>
      <section>
        <h3 className="mb-1 font-semibold text-text-primary">How the two rankings compared</h3>
        {report.comparison ? <Change {...report.comparison} /> : <p>Waiting for two comparable sets of fresh picks.</p>}
      </section>
      <section>
        <h3 className="mb-1 font-semibold text-text-primary">What your grades suggest</h3>
        {report.lessons.length ? (
          <>
            <p>How often you chose Great for markets with each trait and for the rest.</p>
            <table className="mt-2 w-full table-fixed text-left text-xs">
              <thead>
                <tr>
                  <th scope="col" className="w-2/5 py-2">Trait</th>
                  <th scope="col" className="p-1">With it</th>
                  <th scope="col" className="p-1">The rest</th>
                </tr>
              </thead>
              <tbody>
                {report.lessons.map(row => (
                  <tr key={row.field} className="border-t border-surface-border">
                    <th scope="row" className="py-2 pr-1 font-medium text-text-primary">{TRAITS[row.field]}</th>
                    <td className="p-1"><GreatRate great={row.great} total={row.judgments} /></td>
                    <td className="p-1"><GreatRate great={row.other_great} total={row.other_judgments} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-1 text-xs">Other traits can overlap, so a pattern alone can’t tell us why you chose Great.</p>
          </>
        ) : <p>No patterns to report yet.</p>}
      </section>
    </div>
  );
}

function LocalReport() {
  const input = useRef<HTMLInputElement>(null);
  const request = useRef(0);
  const [report, setReport] = useState<FunProgress | null>(null);
  const [state, setState] = useState<"idle" | "reading" | "invalid">("idle");
  useEffect(() => () => { request.current++; }, []);

  async function open(file: File) {
    const id = ++request.current;
    setState("reading");
    setReport(null);
    let next = null;
    try {
      if (file.size > 0 && file.size <= MAX_BYTES) next = parseFunProgress(JSON.parse(await file.text()));
    } catch {
      // Keep raw file text and parse failures off the page and out of logs.
    }
    if (request.current !== id) return;
    setState(next ? "idle" : "invalid");
    setReport(next);
  }

  return (
    <div className="space-y-3 border-t border-surface-border pt-3">
      {report && <FunProgressReading report={report} />}
      {state === "invalid" && (
        <p role="alert" className="text-sm text-text-primary">Couldn’t read the weekly totals. Choose a progress report in JSON format.</p>
      )}
      <p className="text-xs leading-relaxed text-text-secondary-strong">
        Open a weekly report from this device. It stays in this tab until you close this panel.
      </p>
      <input ref={input} type="file" hidden aria-label="Weekly progress report" accept=".json,application/json"
        onChange={event => {
          const file = event.currentTarget.files?.[0];
          event.currentTarget.value = "";
          if (file) void open(file);
        }} />
      <button type="button" onClick={() => input.current?.click()}
        className="min-h-11 w-full rounded-lg border border-surface-border bg-surface-deep px-3 text-sm font-semibold text-kit-accent">
        {state === "reading" ? "Reading…" : report ? "Open another report" : "Open weekly report"}
      </button>
    </div>
  );
}

export default function FunProgressPanel() {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const close = () => setOpen(false);
    window.addEventListener("pagehide", close);
    return () => window.removeEventListener("pagehide", close);
  }, []);
  return (
    <section className="sentry-block mb-3 rounded-xl border border-surface-border bg-surface-card px-4 text-text-primary">
      <h2>
        <button type="button" aria-expanded={open} onClick={() => setOpen(value => !value)}
          className="flex min-h-12 w-full items-center justify-between gap-2 py-2 text-left text-sm font-semibold">
          Your weekly picks
          <span className="text-xs font-medium text-kit-accent">{open ? "Close" : "View progress"}</span>
        </button>
      </h2>
      {open && <div className="pb-4"><LocalReport /></div>}
    </section>
  );
}
