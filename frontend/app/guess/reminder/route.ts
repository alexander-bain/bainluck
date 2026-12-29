import { remindCalendarFile } from "@/lib/guess/remindTomorrow";

/** `GET /guess/reminder?day=2025-11-19`: the calendar file behind "Remind me tomorrow" on an iPhone (#15273). */
export function GET(request: Request): Response {
  const file = remindCalendarFile(new URL(request.url).searchParams.get("day") ?? "");
  if (file === null) return new Response("Not found", { status: 404 });
  return new Response(file, {
    headers: {
      "Content-Type": "text/calendar; charset=utf-8",
      // Inline, so Safari offers to add it instead of saving a file.
      "Content-Disposition": 'inline; filename="bain-luck.ics"',
      "Cache-Control": "public, max-age=3600",
      "X-Robots-Tag": "noindex",
    },
  });
}
