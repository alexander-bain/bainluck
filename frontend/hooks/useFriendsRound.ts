"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";

import { useOptionalAuthContext } from "@/components/AuthProvider";
import {
  accountToken,
  answerWarmUp,
  dealRound,
  joinRound,
  openLink,
  RoundError,
  saveGuesses,
  savePick,
  type Answers,
  type NoCards,
  type RoundPage,
  type RoundPair,
  type RoundResult,
  type Side,
  type Verdict,
  type WarmUpPair,
} from "@/lib/friendsRound";
import { forgetLinkCode, takeLinkCode } from "@/lib/roundLink";

/**
 * One friend's visit to `/grade` (#16556), from the link to the end of a round.
 *
 *   link → warm-up pair (never saved) → sign in → up to six pairs → the result
 *
 * Every screen is one value of `screen`, so two can never show at once.
 */
export type Screen =
  | { at: "loading" }
  /** No link, and not somebody who already plays. */
  | { at: "no_link"; why: "none" | "off" }
  | { at: "trouble" }
  | { at: "sign_in" }
  | { at: "play"; pair: RoundPair; step: Step }
  | { at: "pick"; pair: RoundPair; step: Step }
  | { at: "done"; result: RoundResult }
  | { at: "no_cards"; why: NoCards; byLink: boolean };

/** Where in the round a pair is. A warm-up has no number. */
export type Step = { warmUp: true } | { warmUp: false; index: number; total: number };

/** Whose other page this is a way to: the owner's private sets, or a helper's paid pairs. */
export type OtherPage = "owner" | "helper" | null;

/** Tells the page around a round whose it is, in the server's own words, so nothing has to ask again. */
export const WhoseRound = createContext<(whose: OtherPage) => void>(() => {});

export type Provider = "google" | "apple";
export type Picks = Partial<Record<Side, string>>;

export interface FriendsRound {
  screen: Screen;
  streak: number;
  /** The owner and a paid helper see one extra link, to their own page. */
  otherPage: OtherPage;
  /** Guesses on the pair being played. */
  picks: Picks;
  /** Something is on its way to the server. */
  busy: boolean;
  /** Said next to the buttons, which stay as they were. */
  problem: string | null;
  guess: (side: Side, option: string) => void;
  /** Send both guesses again after a problem. */
  resend: () => void;
  pick: (verdict: Verdict) => void;
  back: (() => void) | null;
  signIn: (provider: Provider) => void;
  playAgain: () => void;
  retry: () => void;
}

const PAID_PAGE = "/grade/arena";
const statusOf = (err: unknown) => (err instanceof RoundError ? err.status : null);
const wordsOf = (err: unknown) =>
  err instanceof RoundError ? err.message : "That did not work. Try again.";

const goTo = (href: string) => window.location.replace(href);

function warmUpAsPair(pair: WarmUpPair): RoundPair {
  return { id: "warm-up", a: pair.a, b: pair.b, answers: null, verdict: null };
}

export function useFriendsRound(leave: (href: string) => void = goTo): FriendsRound {
  const auth = useOptionalAuthContext();
  const account = auth?.user?.uid ?? null;
  const accountKnown = auth?.isLoading !== true;

  const [screen, setScreen] = useState<Screen>({ at: "loading" });
  const [streak, setStreak] = useState(0);
  const [otherPage, keepOtherPage] = useState<OtherPage>(null);
  const tell = useContext(WhoseRound);
  const setOtherPage = useCallback((whose: OtherPage) => {
    keepOtherPage(whose);
    tell(whose);
  }, [tell]);
  const [picks, setPicks] = useState<Picks>({});
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const code = useRef<string | null>(null);
  const warmUp = useRef<WarmUpPair | null>(null);
  const pairs = useRef<RoundPair[]>([]);
  /** Goes up with every fresh start, so a late reply to an older one is dropped. */
  const visit = useRef(0);
  /** The account this visit began with. */
  const startedAs = useRef<string | null | undefined>(undefined);
  /** Signed in with the buttons on this page, or doing so now. */
  const signedInHere = useRef(false);
  const sending = useRef(false);
  const shownAt = useRef(0);

  const show = useCallback((next: Screen) => {
    setProblem(null);
    setPicks({});
    shownAt.current = Date.now();
    setScreen(next);
  }, []);

  const showPair = useCallback(
    (index: number) => {
      const pair = pairs.current[index];
      const step: Step = { warmUp: false, index, total: pairs.current.length };
      show({ at: pair.answers ? "pick" : "play", pair, step });
    },
    [show],
  );

  const showPage = useCallback(
    (page: RoundPage) => {
      if (page.helper && !page.round && !page.no_cards) {
        leave(PAID_PAGE);
        return;
      }
      setStreak(page.streak ?? 0);
      setOtherPage(page.owner ? "owner" : page.helper ? "helper" : null);
      if (page.no_cards) {
        show({ at: "no_cards", why: page.no_cards, byLink: code.current !== null });
        return;
      }
      if (!page.round) {
        show({ at: "trouble" });
        return;
      }
      pairs.current = page.round.pairs;
      const next = pairs.current.findIndex((pair) => !pair.verdict);
      if (next >= 0) showPair(next);
      else if (page.round.result) show({ at: "done", result: page.round.result });
      else show({ at: "trouble" });
    },
    [leave, setOtherPage, show, showPair],
  );

  const dropLink = useCallback(() => {
    code.current = null;
    forgetLinkCode();
  }, []);

  /** Into a round with this account, by the link if there is one. */
  const enter = useCallback(
    async (token: string) => {
      const seen = warmUp.current ? [warmUp.current.a.market_id, warmUp.current.b.market_id] : [];
      try {
        const page = code.current ? await joinRound(token, code.current, seen) : await dealRound(token);
        showPage(page);
        // Once is enough, except for a paid helper: every round of theirs is opened by the
        // link. It lasts as long as this page does, so a later visit goes to the paid one.
        if (page.helper) forgetLinkCode();
        else dropLink();
      } catch (err) {
        if (statusOf(err) === 410) {
          dropLink();
          show({ at: "no_link", why: "off" });
        } else if (statusOf(err) === 403) {
          show({ at: "no_link", why: "none" });
          setProblem(wordsOf(err));
        } else {
          throw err;
        }
      }
    },
    [dropLink, show, showPage],
  );

  const start = useCallback(async () => {
    const mine = ++visit.current;
    const current = () => mine === visit.current;
    code.current = takeLinkCode() ?? code.current;
    signedInHere.current = false;
    show({ at: "loading" });
    try {
      const token = await accountToken();
      if (!current()) return;
      if (token) {
        try {
          const page = await dealRound(token);
          if (!current()) return;
          // A paid helper who opened a link came for the round, not for their own page.
          if (page.helper && code.current) return await enter(token);
          dropLink();
          return showPage(page);
        } catch (err) {
          // 401 and 403: signed in, but not somebody who plays yet. A link can fix that.
          if (statusOf(err) !== 403 && statusOf(err) !== 401) throw err;
        }
      }
      if (!current()) return;
      if (!code.current) return show({ at: "no_link", why: "none" });
      const pair = await openLink(code.current);
      if (!current()) return;
      if ("no_cards" in pair) return show({ at: "no_cards", why: pair.no_cards, byLink: true });
      warmUp.current = pair;
      show({ at: "play", pair: warmUpAsPair(pair), step: { warmUp: true } });
    } catch (err) {
      if (!current()) return;
      if (statusOf(err) === 410) {
        dropLink();
        show({ at: "no_link", why: "off" });
      } else {
        show({ at: "trouble" });
      }
    }
  }, [dropLink, enter, show, showPage]);

  // On arrival, when the account changes, and when a second link is opened in this tab.
  useEffect(() => {
    if (!accountKnown) return;
    const before = startedAs.current;
    startedAs.current = account;
    // Signing in on this page also arrives here, a moment late. The round goes on.
    if (before === null && account !== null && signedInHere.current) return;
    if (before === account) return;
    setOtherPage(null);
    void start();
  }, [account, accountKnown, setOtherPage, start]);
  useEffect(() => {
    const opened = () => {
      if (window.location.hash.includes("invite=")) void start();
    };
    window.addEventListener("hashchange", opened);
    return () => window.removeEventListener("hashchange", opened);
  }, [start]);
  useEffect(
    () => () => {
      visit.current += 1;
      startedAs.current = undefined;
    },
    [],
  );

  /**
   * One request at a time. A second tap while one is out does nothing.
   *
   * When the server and this page disagree about who is playing or which round it
   * is (another tab, a sign-out, a closed card), the server is right: start again
   * from what it says. Anything else keeps the screen as it was, with a way to retry.
   */
  const once = useCallback(async (work: (current: () => boolean) => Promise<void>) => {
    if (sending.current) return;
    sending.current = true;
    const mine = visit.current;
    const current = () => mine === visit.current;
    setBusy(true);
    setProblem(null);
    try {
      await work(current);
    } catch (err) {
      if (!current()) return;
      if ([401, 403, 409].includes(statusOf(err) ?? -1)) void start();
      else setProblem(wordsOf(err));
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }, [start]);

  const signedInToken = useCallback(async () => {
    const token = await accountToken({ justSignedIn: true });
    if (!token) throw new RoundError("You are signed out.", 401);
    return token;
  }, []);

  const sendGuesses = useCallback(
    (pair: RoundPair, step: Step, both: Record<Side, string>) =>
      once(async (current) => {
        const playMs = Math.min(600_000, Math.max(0, Date.now() - shownAt.current));
        const answers: Answers = step.warmUp
          ? await answerWarmUp(code.current ?? "", pair, both)
          : await saveGuesses(await signedInToken(), pair.id, both, playMs);
        if (!current()) return;
        const answered = { ...pair, answers };
        if (!step.warmUp) pairs.current[step.index] = answered;
        show({ at: "pick", pair: answered, step });
      }),
    [once, show, signedInToken],
  );

  const guess = useCallback(
    (side: Side, option: string) => {
      if (screen.at !== "play" || busy) return;
      const next = { ...picks, [side]: option };
      setPicks(next);
      if (next.a && next.b) void sendGuesses(screen.pair, screen.step, { a: next.a, b: next.b });
    },
    [busy, picks, screen, sendGuesses],
  );

  const resend = useCallback(() => {
    if (screen.at === "play" && picks.a && picks.b) {
      void sendGuesses(screen.pair, screen.step, { a: picks.a, b: picks.b });
    }
  }, [picks, screen, sendGuesses]);

  const pick = useCallback(
    (verdict: Verdict) => {
      if (screen.at !== "pick") return;
      const { pair, step } = screen;
      void once(async (current) => {
        if (step.warmUp) {
          // Somebody already signed in goes straight on. Everybody else is asked now.
          const token = await accountToken();
          if (!current()) return;
          if (!token) return show({ at: "sign_in" });
          return enter(token);
        }
        const { result } = await savePick(await signedInToken(), pair.id, verdict);
        if (!current()) return;
        pairs.current[step.index] = { ...pair, verdict };
        const next = pairs.current.findIndex((other) => !other.verdict);
        if (next >= 0) showPair(next);
        else if (result) {
          setStreak(result.streak);
          show({ at: "done", result });
        }
      });
    },
    [enter, once, screen, show, showPair, signedInToken],
  );

  const signIn = useCallback(
    (provider: Provider) => {
      if (!auth) return;
      void once(async () => {
        signedInHere.current = true;
        await (provider === "google" ? auth.signInWithGoogle() : auth.signInWithApple());
        const token = await accountToken({ justSignedIn: true });
        if (!token) {
          signedInHere.current = false;
          throw new RoundError(
            "Sign-in did not finish. If no window opened, open your link in Safari or Chrome and try again.",
            0,
          );
        }
        await enter(token);
      });
    },
    [auth, enter, once],
  );

  const index = (screen.at === "play" || screen.at === "pick") && !screen.step.warmUp ? screen.step.index : 0;

  return {
    screen,
    streak,
    otherPage,
    picks,
    busy,
    problem,
    guess,
    resend,
    pick,
    // The guess on an earlier pair stands, because its answer has been seen. The pick can change.
    back: index > 0 && !busy ? () => showPair(index - 1) : null,
    signIn,
    playAgain: () => void start(),
    retry: () => void start(),
  };
}
