import type { NamedBuilder } from "./types";

export type WaitLamp = { on: "owner" | "coordinator"; at: string; reason: string };
export type WaitLampReading = { at: string; lamps: Partial<Record<NamedBuilder, WaitLamp>> };

type Comment = {
  id?: unknown;
  body?: unknown;
  created_at?: unknown;
  author_association?: unknown;
};

export type LanePost = { builder: NamedBuilder; id: number; at: string; lamp: WaitLamp | null };

const lanes: Record<string, NamedBuilder> = {
  speed: "S", "builder b": "B", "builder c": "C", atlas: "D", "builder e": "E",
  "builder f": "F", apple: "F", "wee-bey": "W", factory: "Factory", "the factory": "Factory",
};
const byline = /^\*{0,2}(speed|builder [b-f]|atlas|apple|wee-bey|(?:the )?factory)\*{0,2}(?: \([^)]{1,35}\))?\s*(?:[·:—–]| - )\s*\*{0,2}\s*(.+)$/i;
const trusted = new Set(["OWNER", "MEMBER", "COLLABORATOR"]);
const sentenceBreak = new Intl.Segmenter("en", { granularity: "sentence" });
const ownerAction = /\b(?:owner|alex)\s+(?:must|should|needs? to|has to|to confirm|confirmation|approval)\b|\b(?:waiting (?:on|for)|awaiting|requires?|needs?)\s+(?:the\s+)?(?:owner|alex)\b|\b(?:(?:owner|alex)[’']s|his)\s+(?:line|word|paste|tap|go-ahead|confirmation|approval)\b/i;
const privateDetail = /\b(?:alex|owner|boss|he|she|his|hers?|him|family|friend|home|away|location|address|travel|vacation|asleep|dinner|lunch|school|appointment|password|secret|nickname)\b|[@<>]|https?:\/\//i;
const publicNames = new Set([
  "A", "All", "An", "App", "Apps", "At", "Build", "Builder", "Checks", "CI", "Factory",
  "Fable", "GitHub", "Git", "Master", "Merge", "No", "NOW", "PostgreSQL", "PR", "Release",
  "Review", "Server", "Still", "TestFlight", "Tests", "The", "There", "This", "Waiting", "Website",
]);

function publicReason(text: string, on: WaitLamp["on"]) {
  const plain = text.replace(/\[[^\]]*\]\([^)]*\)/g, "").replace(/[*_\x60]/g, "").trim();
  const first = sentenceBreak.segment(plain)[Symbol.iterator]().next().value?.segment.trim() ?? "";
  // Trusted lane notes can still contain personal details. Only publish a
  // plain, public work sentence from the note.
  const work = /#\d+|\b(?:checks?|release|merge|push|build|tests?|review|window|code|change|verdict|approval|patch|deploy)\b/i;
  const properNames = first.match(/\p{Lu}[\p{L}\p{M}’-]*/gu) ?? [];
  if (first && work.test(first) && !privateDetail.test(first) &&
      properNames.every(word => publicNames.has(word) || /^[A-F]$/.test(word))) {
    const letters = [...first];
    if (letters.length <= 90) return first;
    const clipped = letters.slice(0, 90).join("");
    return (/\s/.test(letters[90]) ? clipped : clipped.replace(/\s+\S*$/, "")).trimEnd();
  }
  return on === "owner" ? "This change needs the owner’s go-ahead." : "The builder reported a wait.";
}

export function lanePost(comment: Comment): LanePost | undefined {
  const { id, body, created_at: at, author_association: association } = comment;
  if (typeof id !== "number" || !Number.isSafeInteger(id) ||
      typeof association !== "string" || !trusted.has(association) ||
      typeof body !== "string" || typeof at !== "string" || !Number.isFinite(Date.parse(at))) return;
  const line = body.trimStart().split(/\r?\n/, 1)[0];
  const match = byline.exec(line);
  if (!match) return;
  const builder = lanes[match[1].toLowerCase()];
  if (!/^stuck\s*:/i.test(match[2])) return { builder, id, at, lamp: null };
  const reason = match[2].replace(/^stuck\s*:\s*\*{0,2}\s*/i, "");
  const on = ownerAction.test(reason) ? "owner" : "coordinator";
  return { builder, id, at, lamp: { on, at, reason: publicReason(reason, on) } };
}

export function addLanePosts(latest: Partial<Record<NamedBuilder, LanePost>>, comments: unknown[]) {
  for (const comment of comments) {
    if (typeof comment !== "object" || comment === null) continue;
    const post = lanePost(comment);
    if (!post) continue;
    const previous = latest[post.builder];
    if (!previous || Date.parse(post.at) > Date.parse(previous.at) ||
        (post.at === previous.at && post.id >= previous.id)) {
      latest[post.builder] = post;
    }
  }
}

export function lampsFromPosts(latest: Partial<Record<NamedBuilder, LanePost>>) {
  const lamps: WaitLampReading["lamps"] = {};
  for (const post of Object.values(latest)) {
    if (post.lamp) lamps[post.builder] = post.lamp;
  }
  return lamps;
}
