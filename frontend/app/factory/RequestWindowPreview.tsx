"use client";

import { useId, useState } from "react";
import { Bell, Package } from "lucide-react";
import styles from "./requestWindowPreview.module.css";

const limit = 280;
const kinds = ["An idea", "Something is wrong"] as const;
const characters = new Intl.Segmenter("en", { granularity: "grapheme" });
type Kind = (typeof kinds)[number];

const example = {
  nickname: "Copperfinch",
  kind: kinds[1],
  words: "The numbers on the crates are hard to read.",
  replies: [
    { label: "Taken", words: "We’ll make the numbers on the crates bigger." },
    { label: "Already there", words: "Tap any crate to read its number in larger type." },
    { label: "Not now", words: "We’re fixing the belt first." },
  ],
};

function fitRequest(value: string) {
  let count = 0;
  for (const { index } of characters.segment(value)) {
    if (count === limit) return { value: value.slice(0, index), count };
    count++;
  }
  return { value, count };
}

export default function RequestWindowPreview() {
  const id = useId();
  const [kind, setKind] = useState<Kind>(kinds[0]);
  const [draft, setDraft] = useState({ value: "", count: 0 });
  const [preview, setPreview] = useState<{ kind: Kind; words: string }>();
  const crate = preview ?? example;

  return (
    <section className={styles.window} aria-labelledby={`${id}-title`}>
      <header className={styles.header}>
        <h2 id={`${id}-title`}>Request window</h2>
        <p>Your words stay on this page.</p>
      </header>

      <div className={styles.layout}>
        <div className={styles.composer}>
          <fieldset className={styles.kinds}>
            <legend>What kind of request?</legend>
            <div>
              {kinds.map(option => (
                <label key={option}>
                  <input type="radio" name={`${id}-kind`} checked={kind === option} onChange={() => setKind(option)} />
                  {option}
                </label>
              ))}
            </div>
          </fieldset>

          <div className={styles.message}>
            <label htmlFor={`${id}-words`}>What would you like us to make or fix?</label>
            <textarea
              id={`${id}-words`}
              rows={4}
              autoComplete="off"
              spellCheck={false}
              aria-describedby={`${id}-count`}
              value={draft.value}
              onChange={event => setDraft(fitRequest(event.target.value))}
            />
          </div>

          <div className={styles.actions}>
            <span id={`${id}-count`}>{draft.count} of {limit} characters</span>
            <button
              type="button"
              disabled={!draft.value.trim()}
              onClick={() => setPreview({ kind, words: draft.value })}
            >
              Preview crate
            </button>
          </div>
        </div>

        <div className={styles.readout}>
          <h3>{preview ? "Crate preview" : "Example crate"}</h3>
          <div className={styles.crates}>
            <section className={styles.crate} aria-label="Home crate">
              <div className={styles.crateLabel}><Package aria-hidden="true" /> Home crate</div>
              <strong>{example.nickname}</strong>
              <span>{crate.kind}</span>
              <p className={styles.crateWords} aria-live="polite">{crate.words}</p>
            </section>
            <section className={styles.crate} aria-label="Public crate">
              <div className={styles.crateLabel}><Package aria-hidden="true" /> Public crate</div>
              <p>A request from home</p>
            </section>
          </div>
        </div>

        <div className={styles.replies}>
          <h3>Example replies</h3>
          <dl>
            {example.replies.map(reply => (
              <div key={reply.label}>
                <dt>{reply.label}</dt>
                <dd>{reply.words}</dd>
              </div>
            ))}
          </dl>
        </div>

        <div className={styles.delivery}>
          <h3><Bell aria-hidden="true" /> The bell rings when a request goes live</h3>
          <dl className={styles.plaques}>
            <div><dt>Home plaque</dt><dd>Made for {example.nickname}</dd></div>
            <div><dt>Public plaque</dt><dd>Made from a request</dd></div>
          </dl>
        </div>
      </div>
    </section>
  );
}
