// Links that open a calendar with an event filled in. Nothing is sent by us: the reader taps, and saving is theirs.

/** Google Calendar's own "new event" page. Times are `YYYYMMDDTHHMMSS`, with no zone: the reader's own clock. */
export function googleCalendarEventUrl(event: { title: string; start: string; end: string; details: string }): string {
  const params = new URLSearchParams({
    action: "TEMPLATE",
    text: event.title,
    dates: `${event.start}/${event.end}`,
    details: event.details,
  });
  return `https://calendar.google.com/calendar/render?${params.toString()}`;
}

/**
 * An https address for an Android phone to open in the app that takes it, or in its own browser,
 * from inside another app's browser. Where nothing takes it, the same page opens in place.
 */
export function androidOpenUrl(url: string): string {
  const { host, pathname, search } = new URL(url);
  return `intent://${host}${pathname}${search}#Intent;scheme=https;action=android.intent.action.VIEW;S.browser_fallback_url=${encodeURIComponent(url)};end`;
}
