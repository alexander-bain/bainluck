// One board for two people, from one card sent to a friend (#15273).
//
// A dare's link can carry a board's code (`rival`). It is an ordinary group board: nothing knows about
// it until somebody finishes all fifteen cards, and then their game goes on it the way a finished game
// always gets a board. It isn't called `group` on the link, because a group opens on its own screen and
// the one card would never show.
//
// This browser remembers, per Pacific day, the code on its own dares and the friend's board its player
// chose to join. A friend's board is never put on a one-card dare. Once a finished game is on it, it is
// that game's group board, and "Challenge on all 15" passes it on the way it passes on any group.
//
// This file imports nothing that runs. `api.ts` reads it when a game finishes, and `storage.ts` reads
// `api.ts`.

export const GROUP_CODE_RE = /^[a-z0-9]{8,24}$/;

/** 32 of them, so each of a random byte's values is as likely to pick one as another. */
const CODE_CHARS = "0123456789abcdefghijklmnopqrstuv";
const CODE_LENGTH = 10;

export function isValidGroupCode(raw: string | null | undefined): raw is string {
  return typeof raw === "string" && GROUP_CODE_RE.test(raw);
}

/** A new 10-character lowercase alphanumeric code that no board has. */
export function freshGroupCode(): string {
  const bytes = new Uint8Array(CODE_LENGTH);
  if (typeof globalThis.crypto?.getRandomValues === "function") {
    globalThis.crypto.getRandomValues(bytes);
  } else {
    bytes.forEach((_, i) => {
      bytes[i] = Math.floor(Math.random() * 256);
    });
  }
  return Array.from(bytes, (byte) => CODE_CHARS[byte & 31]).join("");
}

interface RivalDay {
  /** The code on this browser's own dares. */
  mine?: string;
  /** One of those left this page, so a friend may be on that board. */
  sent?: true;
  /** A friend's link offered this board. Nothing is joined until the player says so. */
  offered?: string;
  joined?: string;
}

const DAY = /^\d{4}-\d{2}-\d{2}$/;
const slotFor = (day: string) => `bainluck_guess_rival_v1:${day}`;

/** Days this browser would not store. They last as long as the page does. */
const unstored = new Map<string, RivalDay>();

const readCode = (raw: unknown): string | undefined =>
  typeof raw === "string" && isValidGroupCode(raw) ? raw : undefined;

function read(day: string): RivalDay {
  if (typeof window === "undefined" || !DAY.test(day)) return {};
  const kept = unstored.get(day);
  if (kept) return kept;
  try {
    const raw = JSON.parse(window.localStorage.getItem(slotFor(day)) ?? "{}") as Record<string, unknown> | null;
    const mine = readCode(raw?.mine);
    return {
      mine,
      sent: mine && raw?.sent === true ? true : undefined,
      offered: readCode(raw?.offered),
      joined: readCode(raw?.joined),
    };
  } catch {
    return {};
  }
}

function write(day: string, next: RivalDay): void {
  if (typeof window === "undefined" || !DAY.test(day)) return;
  try {
    window.localStorage.setItem(slotFor(day), JSON.stringify(next));
    unstored.delete(day);
  } catch {
    unstored.set(day, next);
  }
}

/** The code for this browser's own dares that day. Null once it has joined a friend's board. */
export function myRivalCode(day: string): string | null {
  const now = read(day);
  if (now.joined || !DAY.test(day)) return null;
  if (now.mine) return now.mine;
  const mine = freshGroupCode();
  write(day, { ...now, mine });
  return mine;
}

/** A dare with that code on it was sent, or its link was shown to copy by hand. From then on no friend's board is offered. */
export function noteRivalSent(day: string): void {
  const now = read(day);
  if (now.mine && !now.joined) write(day, { ...now, sent: true });
}

/**
 * A friend's link was opened, with this board or with none (null). It is the offer of the link on
 * screen, so a later link replaces it: nobody joins one friend's board from another friend's card.
 * This browser's own dare, or a board already joined, stands.
 */
export function offerRivalBoard(day: string, code: string | null): void {
  const now = read(day);
  const offered = code === now.mine ? undefined : readCode(code);
  if (offered || now.offered) write(day, { ...now, offered });
}

/** The board a friend offered that is still there to join. */
export function offeredRivalBoard(day: string): string | null {
  const now = read(day);
  return now.sent || now.joined ? null : now.offered ?? null;
}

/**
 * The player said yes to keeping score with the friend who sent the card. `code` is the board their
 * screen offered, and it is the one they join, whatever another tab has changed here since.
 */
export function joinRivalBoard(day: string, code: string): void {
  const joined = readCode(code);
  if (joined) write(day, { ...read(day), joined });
}

export function joinedRivalBoard(day: string): string | null {
  return read(day).joined ?? null;
}

/** The board this browser's finished game goes on: the friend's it joined, or the one on its own dares. */
export function rivalBoardForFinish(day: string): string | null {
  const now = read(day);
  return now.joined ?? now.mine ?? null;
}

/**
 * A finished game was saved on this board, which was all the day's record was for. Whoever plays on this
 * phone next starts with none: their own dares get a new code, and a friend's link can offer them a board.
 * A save that failed changes nothing, and is tried again on the same board.
 */
export function noteBoardSaved(day: string, code: string): void {
  if (rivalBoardForFinish(day) === code) write(day, {});
}

let openDay: string | null = null;

/** The day whose cards are on screen, which is the day a game that finishes belongs to. Null for a built-in set. */
export function noteOpenGame(day: string | null): void {
  openDay = day;
}

/** The shared board for the game on screen, when it has one. */
export function openRivalBoard(): string | null {
  return openDay === null ? null : rivalBoardForFinish(openDay);
}
