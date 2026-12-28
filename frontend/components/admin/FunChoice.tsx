import BackNext from "@/components/admin/BackNext";
import {
  hasLabelText,
  type ComparePairSide,
  type UnifiedBatchDetailResponse,
  type UnifiedLabelItem,
  type UnifiedLabelSummaryResponse,
} from "@/lib/ranking/unifiedLabelSession";

export const FUN_CHOICE = "label-fun-choice-v1";
export const FUN_SURFACE = "label_fun_choice";
const PROMPT = "Which would you be more excited to guess?";
const responses = [
  ["left", "Left"], ["right", "Right"], ["both", "Both are good"], ["neither", "Neither"],
] as const;

interface Side extends ComparePairSide {
  prompt: string;
  titles: string[];
}

function readable(text: unknown): text is string {
  return hasLabelText(text) && !/%|\b(?:percent|odds|probabilit(?:y|ies))\b/i.test(text.normalize("NFKC").replace(/\p{Cf}/gu, ""));
}

function validSide(side: ComparePairSide, label: string): side is Side {
  // The combined title is the snapshot text. Do not submit a different list
  // under its item key, even if an earlier cached shape still looks readable.
  return side?.label === label && side.layout === "bare" &&
    typeof side.prompt === "string" && (!side.prompt || readable(side.prompt)) &&
    Array.isArray(side.titles) && side.titles.length > 0 && side.titles.every(readable) &&
    new Set(side.titles).size === side.titles.length &&
    side.title === [side.prompt, ...side.titles].join("\n").trim();
}

function validItem(item: UnifiedLabelItem): boolean {
  if (item?.kind !== "compare_pair" || item.prompt !== PROMPT || item.choices != null ||
      typeof item.item_key !== "string" || !/^choice-[0-9a-f]{64}$/.test(item.item_key) ||
      !item.card || typeof item.card !== "object" || !("card_a" in item.card) || item.card.layout !== "fun_choice") return false;
  const { card_a: left, card_b: right, comparison_kind: kind } = item.card;
  if (!validSide(left, "Left") || !validSide(right, "Right")) return false;
  if (kind === "market") return !left.prompt && !right.prompt && left.titles.length === 1 && right.titles.length === 1 &&
    left.titles[0] !== right.titles[0];
  if (kind !== "presentation") return false;
  const [single, group] = left.titles.length === 1 ? [left, right] : [right, left];
  return single.titles.length === 1 && group.titles.length > 1 && group.titles.length <= 5 &&
    group.titles.includes(single.titles[0]) && !!single.prompt && !!group.prompt;
}

export function validFunChoiceBatch(detail: UnifiedBatchDetailResponse): boolean {
  const { batch_id, surface, choices, total_items: total, already_completed: done, items } = detail;
  if (batch_id !== FUN_CHOICE || surface !== FUN_SURFACE || detail.question_kind !== "compare_pair" ||
      !Number.isSafeInteger(total) || total < 0 || !Number.isSafeInteger(done) || done < 0 ||
      !Array.isArray(items) || items.length + done !== total ||
      !Array.isArray(detail.examples) || detail.examples.length !== 0 ||
      !Array.isArray(choices) || choices.length !== responses.length ||
      !responses.every(([value, label], index) =>
        choices[index]?.label === label && choices[index].value === value)) return false;
  return items.every((item, i) => validItem(item) && Number.isSafeInteger(item.position) &&
    item.position > (items[i - 1]?.position ?? 0) && item.position <= total) &&
    new Set(items.map(item => item.item_key)).size === items.length;
}

export function choiceConsistency(summary: UnifiedLabelSummaryResponse): string | null {
  const stats = summary.consistency;
  if (!stats || !Number.isSafeInteger(stats.compared) || stats.compared < 1 ||
      stats.compared * 2 > summary.done_count || !Number.isSafeInteger(stats.matched) ||
      stats.matched < 0 || stats.matched > stats.compared) return null;
  return `You made the same choice on ${stats.matched} of ${stats.compared} repeat${stats.compared === 1 ? "" : "s"} with the sides swapped.`;
}

interface Props {
  item: UnifiedLabelItem;
  completed: number;
  total: number;
  saving: boolean;
  error: string | null;
  notice: string | null;
  omitted: number | null;
  chooseOmission: (position: number | null) => void;
  submit: (value: string) => void;
  /** To the pair before this one. Missing when there is none. */
  back?: () => void;
  /** On again, from a pair that already has its answer. */
  next?: () => void;
  /** The answer this pair has. */
  chosen: string | null;
  /** A change to this pair got no reply, so either answer may be the one that is stored. */
  unsure: boolean;
  close: () => void;
}

export function FunChoice({ item, completed, total, saving, error, notice, omitted, chooseOmission, submit, back, next, chosen, unsure, close }: Props) {
  if (!("card_a" in item.card)) return null;
  const sides = [item.card.card_a, item.card.card_b];
  // Position is within the displayed group, including its shared market.
  const group = item.card.comparison_kind === "presentation"
    ? sides.find(side => side.titles && side.titles.length >= 3 && side.titles.length <= 5)
    : undefined;
  return (
    <section className="sentry-block" data-testid="fun-comparison" aria-labelledby="compare-heading">
      <div className="mb-1 flex items-center justify-between gap-2 text-sm font-medium text-text-secondary-strong">
        <button type="button" disabled={saving} onClick={close}
          className="min-h-11 text-kit-accent underline-offset-4 hover:underline disabled:opacity-60">
          Back to inbox
        </button>
        <span className="tabular-nums">{completed} of {total} saved</span>
      </div>
      <div role="progressbar" aria-label="Choices saved" aria-valuemin={0} aria-valuenow={completed} aria-valuemax={total}
        className="h-1 overflow-hidden rounded-full bg-surface-border">
        <div className="h-full rounded-full bg-kit-accent" style={{ width: `${100 * completed / total}%` }} />
      </div>
      <div className="mt-3"><BackNext busy={saving} back={back} next={next} shortcut="Z" /></div>
      {(chosen || unsure) && (
        <p role="status" data-testid="comparison-answer" className="mt-3 text-sm text-text-secondary-strong">
          {unsure ? "Could not confirm your change to this pair. Choose again." : <>
            You chose <strong className="text-text-primary">{responses.find(([value]) => value === chosen)?.[1]}</strong>. Tap another to change it.
          </>}
        </p>
      )}
      <h1 id="compare-heading" className="my-5 text-balance text-2xl font-bold leading-tight tracking-tight text-text-primary">
        {item.prompt}
      </h1>
      {completed === 0 && (
        <p className="-mt-2 mb-4 text-sm leading-relaxed text-text-secondary-strong">
          A market can come back. Choose what you’d rather play each time.
        </p>
      )}
      {group && (
        <p id="omit-instruction" className="-mt-2 mb-4 text-sm leading-relaxed text-text-secondary-strong">
          Each market keeps its own dates and rules. If one spoils the group, tap it before answering.
          Tap again to clear.
        </p>
      )}
      <div aria-live="polite" aria-atomic="true" className="grid grid-cols-2 gap-2 sm:gap-3">
        {sides.map((side, i) => (
          <div key={side.label} id={`compare-side-${i}`}
            className={`min-w-0 rounded-xl border border-surface-border bg-surface-card px-3 py-4 text-text-primary [overflow-wrap:anywhere] ${group && side !== group ? "sticky top-20 self-start" : ""}`}>
            <span className="block text-xs font-bold uppercase tracking-wider text-kit-accent">{side.label}</span>
            {side.prompt && <h2 className="mt-2 whitespace-pre-line text-sm font-semibold leading-snug text-text-secondary-strong">{side.prompt}</h2>}
            <ul className="mt-2 divide-y divide-surface-border">
              {side.titles?.map((title, index) => {
                const marked = omitted === index + 1;
                return (
                  <li key={title} className="whitespace-pre-line py-3 text-base font-semibold leading-snug first:pt-0 last:pb-0">
                    {side !== group ? title : (
                      <button type="button" disabled={saving} aria-pressed={marked} aria-describedby="omit-instruction"
                        onClick={() => chooseOmission(marked ? null : index + 1)}
                        className="min-h-11 w-full whitespace-pre-line rounded-md text-left outline-offset-4 hover:bg-surface-elevated focus-visible:outline-kit-accent disabled:opacity-60 aria-pressed:bg-surface-elevated aria-pressed:ring-2 aria-pressed:ring-kit-accent aria-pressed:ring-offset-4">
                        {title}
                        {marked && <span className="mt-1 block text-xs font-semibold text-kit-accent">Marked · tap to clear</span>}
                      </button>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </div>
      <div className="mt-4">
        <div className="grid grid-cols-2 gap-2 sm:gap-3" data-testid="label-choices-container">
          {responses.map(([value, label], i) => (
            <button key={value} type="button" disabled={saving} onClick={() => submit(value)}
              aria-pressed={chosen ? chosen === value : undefined}
              aria-keyshortcuts={String(i + 1)} aria-describedby={i < 2 ? `compare-side-${i}` : undefined}
              className="flex min-h-[52px] min-w-0 items-center justify-center gap-2 rounded-xl border border-surface-border bg-surface-card px-2 py-3 text-sm font-semibold text-text-primary [@media(hover:hover)]:hover:border-kit-accent focus-visible:outline-kit-accent active:bg-surface-elevated disabled:opacity-60 aria-pressed:border-kit-accent aria-pressed:bg-kit-accent/10 sm:text-base">
              {label}
              <kbd aria-hidden="true" className="hidden rounded border border-surface-border px-1.5 text-xs text-text-secondary-strong sm:inline-block">{i + 1}</kbd>
            </button>
          ))}
        </div>
        {error ? <p role="alert" className="mt-2 text-sm text-text-primary">{error}</p> :
          saving && <p role="status" className="mt-2 text-center text-sm text-text-secondary-strong">{notice || "Saving…"}</p>}
      </div>
    </section>
  );
}
