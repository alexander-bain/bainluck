/**
 * #14670 — A CLOCK TIME A READER SEES NAMES ITS TIME ZONE.
 *
 * "4:30 PM PT" for a reader in Pacific time; for everyone else the zone's own short
 * name on that day ("7:30 PM EST", "12:30 AM UTC"). `formatAtlasTimestampLocal` has
 * kept this rule since #12628; the zone's name now lives here, so that function and
 * every other clock on the site print the same one.
 *
 * A ROW OF TIMES NAMES ITS ZONE ONCE, AT THE END: "Oct 18, 9:29 AM – 9:59 AM PT", or the
 * last label under a chart. They are one clock, and a phone has no room for five "PT"s.
 *
 * No `timeZone` means the reader's own (the browser's). Tests pass one, or read the
 * suite's fixed UTC.
 */
const PACIFIC = "America/Los_Angeles";

function zoneName(at: Date, timeZone?: string): string {
  const format = new Intl.DateTimeFormat("en-US", {
    timeZoneName: "short",
    ...(timeZone ? { timeZone } : {}),
  });
  if (format.resolvedOptions().timeZone === PACIFIC) return "PT";
  return format.formatToParts(at).find((part) => part.type === "timeZoneName")?.value ?? "";
}

/** The reader's zone by its offset that day, so a page of cards asks `Intl` once. */
const readerZone = new Map<number, string>();

/** "PT", or the zone's short name at that instant. "" only if the runtime has none. */
export function readerZoneName(at: Date, timeZone?: string): string {
  if (timeZone) return zoneName(at, timeZone);
  const offset = at.getTimezoneOffset();
  const known = readerZone.get(offset);
  if (known !== undefined) return known;
  const name = zoneName(at);
  readerZone.set(offset, name);
  return name;
}

/** `clock` with its zone after it: "Today 4:30 PM" becomes "Today 4:30 PM PT". */
export function withReaderZone(clock: string, at: Date, timeZone?: string): string {
  if (!clock || Number.isNaN(at.getTime())) return clock;
  const zone = readerZoneName(at, timeZone);
  return zone ? `${clock} ${zone}` : clock;
}

/** "Dec 22, 4:10 PM PT": the day, the time and the zone, for a line that dates something. */
export function readerStamp(at: Date, timeZone?: string): string {
  return withReaderZone(
    at.toLocaleString("en-US", {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
      ...(timeZone ? { timeZone } : {}),
    }),
    at,
    timeZone,
  );
}
