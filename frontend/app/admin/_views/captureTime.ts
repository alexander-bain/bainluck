/** "Nov 30, 2026, 4:05 PM PT". Something that is not a date is shown as it came. */
export function formatCaptureTimePT(rawIso: string | null | undefined): string | null {
  if (!rawIso) return null;
  const parsed = new Date(rawIso);
  if (Number.isNaN(parsed.getTime())) return rawIso;
  const formatted = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Los_Angeles",
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
  }).format(parsed);
  return `${formatted} PT`;
}
