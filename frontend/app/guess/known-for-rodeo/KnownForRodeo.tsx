"use client";

import { Clapperboard, Film } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type MouseEvent } from "react";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import {
  advanceKnownForRide,
  answerKnownForCard,
  currentKnownForDeal,
  KNOWN_FOR_REVEAL_MS,
  knownForScore,
  knownForStats,
  startKnownForRide,
  type KnownForDeck,
  type KnownForHistory,
} from "@/lib/guess/knownForRodeo";
import { KNOWN_FOR_STORAGE_KEY, readKnownForHistory, saveKnownForChange } from "@/lib/guess/knownForRodeoStorage";
import styles from "./knownForRodeo.module.css";

const HANDICAP_RULE = "Line up all your rides from shortest to longest. Your handicap is the one four-fifths of the way up, so only your best ride in five beats it. You get one after five rides.";
const TMDB_ATTRIBUTION = "This product uses the TMDB API but is not endorsed or certified by TMDB.";
const NOW = () => new Date().toISOString();

function Attribution() {
  return (
    <div className={styles.attribution}>
      <Image src="/tmdb-blue-short.svg" alt="The Movie Database" width={64} height={17} unoptimized />
      <span>{TMDB_ATTRIBUTION}</span>
    </div>
  );
}

function Artwork({ source, portrait = false }: { source: string; portrait?: boolean }) {
  const [unavailable, setUnavailable] = useState<string>();
  return (
    <span className={portrait ? styles.portrait : styles.poster} aria-hidden="true">
      <Film size={portrait ? 22 : 30} />
      {source && unavailable !== source && (
        <Image src={source} alt="" fill unoptimized onError={() => setUnavailable(source)} />
      )}
    </span>
  );
}

function RideStats({ best, handicap }: { best: number; handicap: number | null }) {
  return <p className={styles.stats}>Best <strong>{best}</strong> <span aria-hidden="true">·</span> Handicap <strong>{handicap ?? "—"}</strong></p>;
}

export default function KnownForRodeo({ deck }: { deck: KnownForDeck }) {
  usePageTracking({ pageType: "guess", pageTitle: "Known For Rodeo" });
  useScrollDepth({ pageType: "guess" });
  useEngagementTime({ pageType: "guess" });

  const [history, setHistory] = useState<KnownForHistory | null>(null);
  const [saving, setSaving] = useState(false);
  const [failedSave, setFailedSave] = useState(false);
  const writing = useRef(false);
  const focusAfterAction = useRef(false);
  const firstPoster = useRef<HTMLButtonElement>(null);
  const rideAgain = useRef<HTMLButtonElement>(null);

  const update = useCallback(async (change: (previous: KnownForHistory) => KnownForHistory) => {
    if (writing.current) return;
    writing.current = true;
    setSaving(true);
    try {
      setHistory(await saveKnownForChange(deck, change));
      setFailedSave(false);
    } catch {
      setFailedSave(true);
    } finally {
      writing.current = false;
      setSaving(false);
    }
  }, [deck]);

  const open = useCallback(() => {
    void update(previous => currentKnownForDeal(previous) ? previous : startKnownForRide(previous, deck, NOW()));
  }, [deck, update]);

  useEffect(open, [open]);
  useEffect(() => {
    function sync(event: StorageEvent) {
      if (event.key !== KNOWN_FOR_STORAGE_KEY) return;
      try { setHistory(readKnownForHistory(deck)); }
      catch { setFailedSave(true); }
    }
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, [deck]);

  const deal = history && currentKnownForDeal(history);
  const person = deck.people.find(candidate => candidate.id === deal?.card.personId);
  const rideNumber = deal?.rideNumber;
  const cardNumber = deal?.cardNumber;
  const finished = Boolean(deal?.ride.finishedAt);
  const revealedAt = !finished ? deal?.card.answer?.at : undefined;
  const advance = useCallback(() => {
    if (rideNumber === undefined || cardNumber === undefined) return;
    void update(previous => advanceKnownForRide(previous, { rideNumber, cardNumber }, deck, NOW()));
  }, [cardNumber, deck, rideNumber, update]);

  useEffect(() => {
    if (!revealedAt) return;
    const remaining = Date.parse(revealedAt) + KNOWN_FOR_REVEAL_MS - Date.now();
    const timer = window.setTimeout(advance, Math.max(0, remaining));
    return () => window.clearTimeout(timer);
  }, [advance, revealedAt]);

  const shownCard = deal?.card;
  useEffect(() => {
    if (!focusAfterAction.current || !shownCard) return;
    if (finished) rideAgain.current?.focus({ preventScroll: true });
    else if (!shownCard.answer) firstPoster.current?.focus({ preventScroll: true });
    else return;
    focusAfterAction.current = false;
  }, [finished, shownCard]);

  const stats = knownForStats(history ?? { rides: [] });
  const chosen = deal?.card.answer;
  const score = deal ? knownForScore(deal.ride) : 0;
  const perfect = finished && score === deck.people.length;

  function pick(event: MouseEvent<HTMLButtonElement>, id: string) {
    if (writing.current || !deal || chosen) return;
    focusAfterAction.current = event.detail === 0;
    void update(previous => answerKnownForCard(previous, deal, id, deck.people.length, NOW()));
  }

  function restart(event: MouseEvent<HTMLButtonElement>) {
    if (writing.current || !deal?.ride.finishedAt) return;
    focusAfterAction.current = event.detail === 0;
    void update(previous => previous.rides.length === deal.rideNumber
      ? startKnownForRide(previous, deck, NOW()) : previous);
  }

  return (
    <div className={styles.paper}>
      <header className={styles.masthead}>
        <div className={styles.title}>
          <Clapperboard aria-hidden="true" size={32} />
          <h1>Known For Rodeo</h1>
        </div>
        <RideStats {...stats} />
      </header>

      {deal && person ? (
        <section className={styles.round} aria-labelledby="known-for-question">
          <div className={styles.intro}>
            <div className={styles.filmstrip}><Artwork source={person.portrait} portrait /></div>
            <h2 id="known-for-question">Which of these is {person.name} best <em>known</em> for?</h2>
            <div className={styles.ticket}>
              <span>Streak</span>
              <strong>{score}</strong>
            </div>
          </div>

          <div className={styles.choices}>
            {deal.card.choiceIds.map((id, index) => {
              const choice = person.choices.find(option => option.id === id)!;
              const correct = chosen && chosen.answerId === id;
              const missed = chosen && chosen.pickedId === id && !correct;
              return (
                <button
                  key={id}
                  ref={index === 0 ? firstPoster : undefined}
                  type="button"
                  className={styles.choice}
                  data-result={correct ? "answer" : missed ? "pick" : undefined}
                  onClick={event => pick(event, id)}
                  disabled={Boolean(chosen) || saving}
                >
                  <Artwork source={choice.poster} />
                  <span className={styles.choiceText}>
                    <strong>{choice.title}</strong>
                    <span>{choice.year || "Year unknown"} · {id.startsWith("tv/") ? "TV series" : "Film"}</span>
                    {correct && <span className={styles.correct}>{chosen.pickedId === id ? "Correct" : "Answer"}</span>}
                    {missed && <span className={styles.missed}>Your pick</span>}
                  </span>
                </button>
              );
            })}
          </div>

          {chosen && !finished && <p className={styles.reveal} role="status">Correct! {score} in a row.</p>}
          {finished && (
            <section className={styles.results} aria-label="Ride result">
              <h2>{perfect ? "Perfect ride!" : "Ride over"}</h2>
              <p role="status">{score} correct</p>
              <RideStats {...stats} />
              <button ref={rideAgain} type="button" className={styles.action} onClick={restart} disabled={saving}>Ride again</button>
            </section>
          )}
          {failedSave && (
            <div className={styles.error}>
              <p role="alert">Not saved. Tap again.</p>
              {chosen && !finished && <button type="button" className={styles.action} onClick={advance}>Next card</button>}
            </div>
          )}
        </section>
      ) : (
        <div className={styles.loading}>
          <p role="status">{failedSave ? "Couldn’t open your ride." : "Getting the first card ready…"}</p>
          {failedSave && <button type="button" className={styles.action} onClick={open}>Try again</button>}
        </div>
      )}

      <details className={styles.rules}>
        <summary>Rules &amp; credits</summary>
        <p>Pick the title a person is best known for. A correct pick adds one point. A miss ends the ride. A miss on the first card is a ride of zero.</p>
        <p>{HANDICAP_RULE}</p>
        <p>{stats.finished} {stats.finished === 1 ? "ride" : "rides"} finished.</p>
        <Attribution />
      </details>
      <footer className={styles.footer}>
        <Attribution />
        <Link href="/guess/start">Back to Oddly Fun</Link>
      </footer>
    </div>
  );
}
