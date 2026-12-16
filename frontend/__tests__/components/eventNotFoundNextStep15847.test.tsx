import { readFileSync } from "node:fs";
import path from "node:path";
import { renderToStaticMarkup } from "react-dom/server";

import ErrorMessage from "@/components/ErrorMessage";
import EventLoadFailureLinks, { nonDuplicateEventMessage } from "@/components/event/EventLoadFailureCard";
import { describeLoadFailure } from "@/lib/loadFailure";

const PAGE_CODE = readFileSync(
  path.join(process.cwd(), "app/events/[id]/page.tsx"),
  "utf8",
);

function apiError(status: number | undefined, message: string) {
  const err = new Error(message) as Error & { status?: number };
  if (status !== undefined) err.status = status;
  return err;
}

describe("Event page & shared game link not-found next steps (#15847)", () => {
  it("offers Back to Discover and Search links without duplicating Event not found on 404", () => {
    const failure = describeLoadFailure(apiError(404, "Event not found"), "event");
    const html = renderToStaticMarkup(
      <div className="space-y-4">
        <ErrorMessage
          title={failure.title}
          message={nonDuplicateEventMessage(failure)}
          tone={failure.tone}
        />
        <EventLoadFailureLinks />
      </div>,
    );

    expect(html.match(/Event not found/g)).toHaveLength(1);
    expect(html).toContain("This event does not exist, or it has been removed.");
    expect(html).toContain('href="/discover"');
    expect(html).toContain("Back to Discover");
    expect(html).toContain('href="/search"');
    expect(html).toContain("Search games");
    expect(html).not.toContain("Tap to retry");
    expect(html).toContain("text-text-secondary");
  });

  it("offers next steps on retired 410 fixtures in neutral tone", () => {
    const failure = describeLoadFailure(
      apiError(410, "This fixture was removed from the schedule."),
      "event",
    );
    const html = renderToStaticMarkup(
      <div className="space-y-4">
        <ErrorMessage
          title={failure.title}
          message={nonDuplicateEventMessage(failure)}
          tone={failure.tone}
        />
        <EventLoadFailureLinks />
      </div>,
    );

    expect(html).toContain("This event is no longer listed");
    expect(html).toContain('href="/discover"');
    expect(html).not.toContain("Tap to retry");
    expect(html).toContain("text-text-secondary");
  });

  it("shows failure heading, danger styling, retry button, and navigation on 500 or offline", () => {
    const failure = describeLoadFailure(apiError(500, "Server error"), "event");
    const html = renderToStaticMarkup(
      <div className="space-y-4">
        <ErrorMessage
          title={failure.title}
          message={nonDuplicateEventMessage(failure)}
          onRetry={() => {}}
          tone={failure.tone}
        />
        <EventLoadFailureLinks />
      </div>,
    );

    expect(html).toContain("Couldn&#x27;t load this event");
    expect(html).toContain("Server error");
    expect(html).toContain("Tap to retry");
    expect(html).toContain('href="/discover"');
    expect(html).toContain("text-accent-danger");
  });

  it("keeps failure heading and omits duplicate detail on 429/500 without claiming event is gone", () => {
    for (const [status, detail] of [
      [429, "Too many requests"],
      [500, "Couldn't load this event"],
      [undefined, "Couldn't reach the server"],
    ] as const) {
      const failure = describeLoadFailure(apiError(status, detail), "event");
      const msg = nonDuplicateEventMessage(failure);
      expect(msg).toBe("");

      const html = renderToStaticMarkup(
        <div className="space-y-4">
          <ErrorMessage
            title={failure.title}
            message={msg}
            onRetry={() => {}}
            tone={failure.tone}
          />
          <EventLoadFailureLinks />
        </div>,
      );

      expect(html).toContain(failure.title.replace(/'/g, "&#x27;"));
      expect(html).not.toContain("does not exist");
      expect(html).not.toContain("Event not found");
      expect(html).toContain("Tap to retry");
      expect(html).toContain('href="/discover"');
      expect(html).toContain('href="/search"');
    }
  });

  it("wires EventLoadFailureLinks and nonDuplicateEventMessage in events/[id]/page.tsx", () => {
    expect(PAGE_CODE).toContain("EventLoadFailureLinks");
    expect(PAGE_CODE).toContain("nonDuplicateEventMessage(failure)");
    expect(PAGE_CODE).toContain("tone={failure.tone}");
  });
});
