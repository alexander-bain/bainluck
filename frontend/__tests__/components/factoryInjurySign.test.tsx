import { renderToStaticMarkup } from "react-dom/server";
import InjurySign from "@/app/factory/InjurySign";
import type { InjuryClock } from "@/app/factory/types";

const reading: InjuryClock = {
  from: "2026-11-19T22:00:00Z",
  available: true,
  open_reports: 1,
  events: [
    { kind: "wrong-number", number: 12658, at: "2026-12-02T18:13:01Z" },
    { kind: "switched-off", number: 701, at: "2026-12-02T19:55:00Z" },
  ],
};

test("shows the open count and label age separately from a later switch-off", () => {
  const html = renderToStaticMarkup(<InjurySign reading={reading} through="2026-12-02T20:15:00Z" />);
  expect(html).toContain("1 open report</strong>");
  expect(html).toContain("2 hours since the");
  expect(html).toContain("/issues/12658");
  expect(html).toContain("Under one hour since a feature was switched off");
});

test("never uses an older title-based count or age as a label reading", () => {
  const html = renderToStaticMarkup(
    <InjurySign reading={{ ...reading, open_reports: undefined }} through="2026-12-02T20:15:00Z" />,
  );
  expect(html).toContain("Wrong-number reports are missing from this read.");
  expect(html).not.toContain("2 hours");
});
