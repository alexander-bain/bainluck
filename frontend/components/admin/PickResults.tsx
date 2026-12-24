"use client";

import { useState } from "react";
import Link from "next/link";
import useSWR from "swr";

import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import { adminFetchJSON } from "@/lib/adminFetch";
import { adminErrorSummary } from "@/lib/adminHealthStatus";

interface CardLine {
  market_id: number;
  title: string;
  /** Times it was called fun, by itself or with the other card. */
  fun: number;
  shown: number;
}

interface PickView {
  id: "alex" | "friends" | "everyone";
  label: string;
  people: number;
  pairs: number;
  pairs_last_7_days: number;
  one_was_more_fun: number;
  both: number;
  neither: number;
  guesses: number;
  right: number;
  arms: { arm: string; pairs: number; neither: number }[];
  most_fun: CardLine[];
  least_fun: CardLine[];
}

interface PickResultsAnswer {
  views: PickView[];
  /** Cards that could be dealt now. Null when the server could not read them. */
  cards: { ready: number; explorable: number } | null;
  private_pairs_left_out: number;
  cut: boolean;
}

/** Two cards to a pair, six pairs to a round. */
const CARDS_IN_A_ROUND = 12;

const count = (n: number) => n.toLocaleString("en-US");
const share = (part: number, whole: number) => (whole ? `${Math.round((part / whole) * 100)}%` : "0%");
const pairs = (n: number) => (n === 1 ? "1 pair" : `${count(n)} pairs`);

/** What people picked, in three views: Alex, friends and family, everyone (#16556). */
export default function PickResults() {
  const { secret } = useAdminAuth();
  const { data, error, isLoading } = useSWR(["pick-results", secret], () =>
    adminFetchJSON<PickResultsAnswer>("/api/admin/taste-arena/results", secret),
  );
  const [open, setOpen] = useState<PickView["id"]>("friends");
  const view = data?.views.find((v) => v.id === open);

  return (
    <section aria-label="What people pick" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg font-bold text-text-primary">What people pick</h2>
        {data && (
          <div role="group" aria-label="Whose picks" className="flex rounded-lg bg-surface-elevated p-1">
            {data.views.map((v) => (
              <button
                key={v.id}
                type="button"
                aria-pressed={v.id === open}
                onClick={() => setOpen(v.id)}
                className={`min-h-[36px] rounded-md px-3 text-sm font-medium ${
                  v.id === open ? "bg-surface-card text-text-primary shadow-card" : "text-text-secondary-strong"
                }`}
              >
                {v.label}
              </button>
            ))}
          </div>
        )}
      </div>

      {isLoading && <p className="text-sm text-text-muted">Loading…</p>}
      {error && !data && (
        <p role="alert" className="text-sm text-accent-danger">
          The picks could not be loaded. {adminErrorSummary(error)}
        </p>
      )}
      {view && (view.pairs === 0 ? <Nothing view={view} /> : <View view={view} />)}
      {data && (
        <p className="text-sm text-text-secondary-strong">
          {data.cards
            ? `Ready to deal now: ${count(data.cards.ready)} cards, enough for ${count(
                Math.floor(data.cards.ready / CARDS_IN_A_ROUND),
              )} new rounds each. ${count(data.cards.explorable)} of them have enough guesses to explore.`
            : "How many cards are ready to deal could not be read just now."}
        </p>
      )}
      {data && (data.private_pairs_left_out > 0 || data.cut) && (
        <p className="text-xs text-text-secondary-strong">
          {data.private_pairs_left_out > 0 &&
            `Only public cards are counted. ${pairs(data.private_pairs_left_out)} with a private card ${
              data.private_pairs_left_out === 1 ? "is" : "are"
            } left out. `}
          {data.cut && "There are more picks than can be read at once, so the oldest are not counted."}
        </p>
      )}
    </section>
  );
}

function Nothing({ view }: { view: PickView }) {
  return (
    <p className="rounded-xl border border-surface-border bg-surface-card p-4 text-sm text-text-secondary-strong">
      {view.id === "friends"
        ? "No friend has judged a pair yet. Send someone a link from Access & Invites."
        : "No public pair has been judged yet."}
    </p>
  );
}

function View({ view }: { view: PickView }) {
  const regular = view.arms.find((a) => a.arm === "exploit");
  const explore = view.arms
    .filter((a) => a.arm !== "exploit")
    .reduce((sum, a) => ({ pairs: sum.pairs + a.pairs, neither: sum.neither + a.neither }), { pairs: 0, neither: 0 });
  const dealt = (regular?.pairs ?? 0) + explore.pairs;
  return (
    <>
      <dl className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Number name="People" value={count(view.people)} />
        <Number name="Pairs judged" value={count(view.pairs)} note={`${count(view.pairs_last_7_days)} in the last 7 days`} />
        <Number
          name="One was more fun"
          value={share(view.one_was_more_fun, view.pairs)}
          note={`Both ${share(view.both, view.pairs)}, neither ${share(view.neither, view.pairs)}`}
        />
        <Number
          name="Guesses right"
          value={view.guesses ? share(view.right, view.guesses) : "None yet"}
          note={view.guesses ? `${count(view.right)} of ${count(view.guesses)}` : undefined}
        />
      </dl>
      <div className="grid gap-4 md:grid-cols-2">
        <Cards title="Most fun" cards={view.most_fun} />
        <Cards title="Least fun" cards={view.least_fun} />
      </div>
      {dealt > 0 && (
        <ul className="space-y-1 text-sm text-text-secondary-strong">
          {regular && (
            <li>
              Regular pairs: {count(regular.pairs)}. Neither card was fun in {share(regular.neither, regular.pairs)}.
            </li>
          )}
          <li>
            {explore.pairs > 0
              ? `Explore pairs: ${count(explore.pairs)}, which is ${share(explore.pairs, dealt)} of all pairs. Neither card was fun in ${share(explore.neither, explore.pairs)}.`
              : "Explore pairs: none yet. They need cards that several people have already guessed on."}
          </li>
        </ul>
      )}
    </>
  );
}

function Number({ name, value, note }: { name: string; value: string; note?: string }) {
  return (
    <div className="rounded-xl border border-surface-border bg-surface-card p-4">
      <dt className="text-xs text-text-secondary-strong">{name}</dt>
      <dd className="mt-1 text-2xl font-bold tabular-nums text-text-primary">{value}</dd>
      {note && <dd className="mt-0.5 text-xs text-text-secondary-strong">{note}</dd>}
    </div>
  );
}

function Cards({ title, cards }: { title: string; cards: CardLine[] }) {
  return (
    <div className="rounded-xl border border-surface-border bg-surface-card p-4">
      <h3 className="text-sm font-semibold text-text-primary">{title}</h3>
      {cards.length === 0 ? (
        <p className="mt-2 text-sm text-text-secondary-strong">Nothing stands out yet.</p>
      ) : (
        <ol className="mt-1 divide-y divide-surface-border">
          {cards.map((card) => (
            <li key={card.market_id} className="flex items-baseline justify-between gap-3 py-2 text-sm">
              <Link href={`/futures/${card.market_id}`} className="min-w-0 break-words text-text-primary hover:underline">
                {card.title}
              </Link>
              <span className="shrink-0 tabular-nums text-text-secondary-strong">
                {card.fun} of {card.shown}
              </span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
