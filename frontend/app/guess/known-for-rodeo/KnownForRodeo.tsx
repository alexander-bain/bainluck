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
  knownForImageUrl,
  knownForScore,
  knownForStats,
  mergeKnownForDecks,
  startKnownForRide,
  type KnownForDeck,
  type KnownForDeckChunk,
  type KnownForDeckIndex,
  type KnownForHistory,
} from "@/lib/guess/knownForRodeo";
import { fetchKnownForDeckChunk } from "@/lib/guess/knownForRodeoChunkLoader";
import { KNOWN_FOR_STORAGE_KEY, readKnownForHistory, saveKnownForChange } from "@/lib/guess/knownForRodeoStorage";
import styles from "./knownForRodeo.module.css";

const HANDICAP_RULE = "Line up all your rides from shortest to longest. Your handicap is the one four-fifths of the way up, so only your best ride in five beats it. You get one after five rides.";
const TMDB_ATTRIBUTION = "This product uses the TMDB API but is not endorsed or certified by TMDB.";
const NOW = () => new Date().toISOString();

export interface KnownForRodeoProps {
  initialIndex?: KnownForDeckIndex | null;
  initialChunkFile?: string | null;
  initialDeck?: KnownForDeck | null;
  deck?: KnownForDeck | null;
  loadChunk?: (file: string) => Promise<KnownForDeckChunk>;
}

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
  const resolved = knownForImageUrl(source, portrait ? "portrait" : "poster");
  return (
    <span className={portrait ? styles.portrait : styles.poster} aria-hidden="true">
      <Film size={portrait ? 22 : 30} />
      {resolved && unavailable !== resolved && (
        <Image src={resolved} alt="" fill unoptimized onError={() => setUnavailable(resolved)} />
      )}
    </span>
  );
}

function RideStats({ best, handicap }: { best: number; handicap: number | null }) {
  return (
    <p className={styles.stats}>
      Best <strong>{best}</strong>
      {handicap !== null && (
        <>
          {" "}<span aria-hidden="true">·</span> Handicap <strong>{handicap}</strong>
        </>
      )}
    </p>
  );
}

export default function KnownForRodeo({
  initialIndex = null,
  initialChunkFile = null,
  initialDeck = null,
  deck = null,
  loadChunk = fetchKnownForDeckChunk,
}: KnownForRodeoProps) {
  usePageTracking({ pageType: "guess", pageTitle: "Known For Rodeo" });
  useScrollDepth({ pageType: "guess" });
  useEngagementTime({ pageType: "guess" });

  const startingDeck = initialDeck ?? deck ?? null;
  const [loadedDeck, setLoadedDeck] = useState<KnownForDeck | null>(startingDeck);
  const deckRef = useRef<KnownForDeck | null>(startingDeck);
  const loadedFilesRef = useRef<Set<string>>(new Set(initialChunkFile ? [initialChunkFile] : []));
  const [history, setHistory] = useState<KnownForHistory | null>(null);
  const [saving, setSaving] = useState(false);
  const [failedSave, setFailedSave] = useState(false);
  const writing = useRef(false);
  const focusAfterAction = useRef(false);
  const firstPoster = useRef<HTMLButtonElement>(null);
  const rideAgain = useRef<HTMLButtonElement>(null);

  const totalPeople = Math.max(loadedDeck?.people.length ?? 0, initialIndex?.totalPeople ?? 0);

  const loadSingleChunk = useCallback(async (file: string): Promise<KnownForDeck> => {
    const chunk = await loadChunk(file);
    loadedFilesRef.current.add(file);
    const merged = mergeKnownForDecks(deckRef.current ?? { captured: "", people: [] }, chunk);
    deckRef.current = merged;
    setLoadedDeck(merged);
    return merged;
  }, [loadChunk]);

  const ensurePersonLoaded = useCallback(async (personId: number): Promise<KnownForDeck | null> => {
    let currentDeck = deckRef.current;
    if (!currentDeck) return null;
    if (currentDeck.people.some(candidate => candidate.id === personId)) return currentDeck;
    if (!initialIndex) return currentDeck;

    const unloaded = initialIndex.chunks.filter(chunk => !loadedFilesRef.current.has(chunk.file));
    const targeted = unloaded.find(chunk => chunk.personIds?.includes(personId));
    if (targeted) {
      return await loadSingleChunk(targeted.file);
    }
    for (const chunk of unloaded) {
      currentDeck = await loadSingleChunk(chunk.file);
      if (currentDeck.people.some(candidate => candidate.id === personId)) {
        return currentDeck;
      }
    }
    return currentDeck;
  }, [initialIndex, loadSingleChunk]);

  const ensureNextPoolChunkLoaded = useCallback(async (snapshot: KnownForHistory): Promise<KnownForDeck | null> => {
    let currentDeck = deckRef.current;
    if (!currentDeck || !initialIndex) return currentDeck;
    // Nobody comes back while a file that is not here yet still holds somebody new.
    const seen = new Set(snapshot.rides.flatMap(ride => ride.cards.map(card => card.personId)));
    const onThisRide = new Set(snapshot.rides.at(-1)?.cards.map(card => card.personId));
    for (const chunk of initialIndex.chunks) {
      if (currentDeck.people.some(person => !seen.has(person.id))) break;
      if (loadedFilesRef.current.has(chunk.file)) continue;
      try {
        currentDeck = await loadSingleChunk(chunk.file);
      } catch (error) {
        // No connection: somebody met on an earlier ride keeps the game going.
        if (currentDeck.people.some(person => !onThisRide.has(person.id))) break;
        throw error;
      }
    }
    return currentDeck;
  }, [initialIndex, loadSingleChunk]);

  const update = useCallback(async (
    change: (previous: KnownForHistory, activeDeck: KnownForDeck) => KnownForHistory,
    prepare?: (snapshot: KnownForHistory, activeDeck: KnownForDeck) => Promise<KnownForDeck | null>,
  ) => {
    if (writing.current || !deckRef.current) return;
    writing.current = true;
    setSaving(true);
    try {
      let activeDeck: KnownForDeck = deckRef.current;
      const maxPeople = Math.max(activeDeck.people.length, initialIndex?.totalPeople ?? 0);
      if (prepare) {
        const snapshot = readKnownForHistory(activeDeck, maxPeople);
        const updatedDeck = await prepare(snapshot, activeDeck);
        if (updatedDeck) activeDeck = updatedDeck;
      }
      const nextTotal = Math.max(activeDeck.people.length, initialIndex?.totalPeople ?? 0);
      setHistory(await saveKnownForChange(activeDeck, previous => change(previous, activeDeck), nextTotal));
      setFailedSave(false);
    } catch {
      setFailedSave(true);
    } finally {
      writing.current = false;
      setSaving(false);
    }
  }, [initialIndex]);

  const open = useCallback(() => {
    if (!deckRef.current) return;
    void update(
      (previous, activeDeck) => currentKnownForDeal(previous) ? previous : startKnownForRide(previous, activeDeck, NOW()),
      async (snapshot, activeDeck) => {
        const existing = currentKnownForDeal(snapshot);
        if (existing) {
          return await ensurePersonLoaded(existing.card.personId);
        }
        return await ensureNextPoolChunkLoaded(snapshot) ?? activeDeck;
      },
    );
  }, [ensureNextPoolChunkLoaded, ensurePersonLoaded, update]);

  useEffect(open, [open]);
  useEffect(() => {
    function sync(event: StorageEvent) {
      if (event.key !== KNOWN_FOR_STORAGE_KEY || !deckRef.current) return;
      try {
        const maxPeople = Math.max(deckRef.current.people.length, initialIndex?.totalPeople ?? 0);
        const synced = readKnownForHistory(deckRef.current, maxPeople);
        setHistory(synced);
        const activeDeal = currentKnownForDeal(synced);
        if (activeDeal && !deckRef.current.people.some(candidate => candidate.id === activeDeal.card.personId)) {
          void ensurePersonLoaded(activeDeal.card.personId);
        }
      } catch {
        setFailedSave(true);
      }
    }
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, [ensurePersonLoaded, initialIndex]);

  const deal = history && currentKnownForDeal(history);
  const person = loadedDeck?.people.find(candidate => candidate.id === deal?.card.personId);
  const rideNumber = deal?.rideNumber;
  const cardNumber = deal?.cardNumber;
  const finished = Boolean(deal?.ride.finishedAt);
  const revealedAt = !finished ? deal?.card.answer?.at : undefined;
  const advance = useCallback(() => {
    if (rideNumber === undefined || cardNumber === undefined || !deckRef.current) return;
    void update(
      (previous, activeDeck) => advanceKnownForRide(previous, { rideNumber, cardNumber }, activeDeck, NOW()),
      async (snapshot) => await ensureNextPoolChunkLoaded(snapshot),
    );
  }, [cardNumber, ensureNextPoolChunkLoaded, rideNumber, update]);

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
  const perfect = finished && totalPeople > 0 && score === totalPeople;

  function pick(event: MouseEvent<HTMLButtonElement>, id: string) {
    if (writing.current || !deal || chosen || !loadedDeck) return;
    focusAfterAction.current = event.detail === 0;
    const limit = Math.max(loadedDeck.people.length, initialIndex?.totalPeople ?? 0);
    void update(previous => answerKnownForCard(previous, deal, id, limit, NOW()));
  }

  function restart(event: MouseEvent<HTMLButtonElement>) {
    if (writing.current || !deal?.ride.finishedAt || !loadedDeck) return;
    focusAfterAction.current = event.detail === 0;
    void update(
      (previous, activeDeck) => previous.rides.length === deal.rideNumber
        ? startKnownForRide(previous, activeDeck, NOW()) : previous,
      async (snapshot) => await ensureNextPoolChunkLoaded(snapshot),
    );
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

      {!loadedDeck ? (
        <div className={styles.loading}>
          <p role="status">The Known For Rodeo deck is not available yet.</p>
        </div>
      ) : deal && person ? (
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
              const choice = person.choices.find(option => option.id === id);
              if (!choice) return null;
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
          <p role="status">{failedSave ? "Could not open your ride." : "Getting the first card ready..."}</p>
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
