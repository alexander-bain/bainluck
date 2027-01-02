// One board for two people, from one card sent to a friend (#15273).
//
// A dare's link can carry a board's code (`rival`). It is an ordinary group board: nothing knows about
// it until somebody finishes all fifteen cards, and then their game goes on it the way a finished game
// always gets a board. It isn't called `group` on the link, because a group opens on its own screen and
// the one card would never show.
//
// This browser remembers one thing per Pacific day: the code on its own dares, or the friend's board
// its player chose to join. Never both, so a friend's board is not passed on to a third person.
//
// This file imports nothing that runs. `api.ts` reads it when a game finishes, and `storage.ts` reads
// `api.ts`.

import type { FriendQuestion } from "./oneQuestion";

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

/** A friend's board, and the card and answer that came with it, which tell their row from the others. */
export interface RivalBoard extends FriendQuestion {
  code: string;
}

interface RivalDay {
  /** The code on this browser's own dares. */
  mine?: string;
  /** One of those was really sent, so a friend may be on that board. */
  sent?: true;
  /** A friend's link offered this board. Nothing is joined until the player says so. */
  offered?: RivalBoard;
  joined?: RivalBoard;
  /** A finished game has gone on the board. Another go that day gets a board of its own. */
  used?: true;
}

const DAY = /^\d{4}-\d{2}-\d{2}$/;
const slotFor = (day: string) => `bainluck_guess_rival_v1:${day}`;

/** Days this browser would not store. They last as long as the page does. */
const unstored = new Map<string, RivalDay>();

function readBoard(raw: unknown): RivalBoard | undefined {
  const { code, index, pick } = (raw ?? {}) as Record<string, unknown>;
  const whole = (value: unknown, most: number): value is number =>
    typeof value === "number" && Number.isInteger(value) && value >= 0 && value <= most;
  return typeof code === "string" && isValidGroupCode(code) && whole(index, 14) && whole(pick, 100)
    ? { code, index, pick }
    : undefined;
}

function read(day: string): RivalDay {
  if (typeof window === "undefined" || !DAY.test(day)) return {};
  const kept = unstored.get(day);
  if (kept) return kept;
  try {
    const raw = JSON.parse(window.localStorage.getItem(slotFor(day)) ?? "{}") as Record<string, unknown> | null;
    const mine = typeof raw?.mine === "string" && isValidGroupCode(raw.mine) ? raw.mine : undefined;
    return {
      mine,
      sent: mine && raw?.sent === true ? true : undefined,
      offered: readBoard(raw?.offered),
      joined: readBoard(raw?.joined),
      used: raw?.used === true ? true : undefined,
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

/** A dare with that code on it was really sent. */
export function noteRivalSent(day: string): void {
  const now = read(day);
  if (now.mine && !now.joined) write(day, { ...now, sent: true });
}

/**
 * A friend's link was opened, with this board or with none (null). It is the offer of the link on
 * screen, so a later link replaces it: nobody joins one friend's board from another friend's card.
 * This browser's own dare, or a board already joined, stands.
 */
export function offerRivalBoard(day: string, board: RivalBoard | null): void {
  const now = read(day);
  const offered = board && board.code !== now.mine ? readBoard(board) : undefined;
  if (offered || now.offered) write(day, { ...now, offered });
}

/** The board a friend offered that is still there to join. */
export function offeredRivalBoard(day: string): RivalBoard | null {
  const now = read(day);
  return now.sent || now.joined ? null : now.offered ?? null;
}

/** The player said yes to keeping score with the friend who sent the card. */
export function joinRivalBoard(day: string): void {
  const offered = offeredRivalBoard(day);
  if (offered) write(day, { ...read(day), joined: offered });
}

export function joinedRivalBoard(day: string): RivalBoard | null {
  return read(day).joined ?? null;
}

/** The board this browser's finished game goes on: the friend's it joined, or its own once one was sent. */
export function rivalBoardForFinish(day: string): string | null {
  const now = read(day);
  if (now.used) return null;
  return now.joined?.code ?? (now.sent ? now.mine ?? null : null);
}

let openDay: string | null = null;

/** The day whose cards are on screen, which is the day a game that finishes belongs to. Null for a built-in set. */
export function noteOpenGame(day: string | null): void {
  openDay = day;
}

/** The shared board for the game that just finished, given out once. A second go would clash with the first's name. */
export function takeRivalBoard(): string | null {
  if (openDay === null) return null;
  const code = rivalBoardForFinish(openDay);
  if (code) write(openDay, { ...read(openDay), used: true });
  return code;
}
