import { renderToStaticMarkup } from "react-dom/server";
import BuilderWaitLamp from "../BuilderWaitLamp";
import ReadingTime from "../ReadingTime";
import fixture from "./fixtures/dec4-now-wait-lamps.json";

const [ownerPost] = fixture;

beforeAll(() => {
  jest.useFakeTimers().setSystemTime(new Date(ownerPost.created_at));
});

afterAll(() => {
  jest.useRealTimers();
});

test("keeps the time and PT in the same header timestamp", () => {
  const at = ownerPost.created_at;
  expect(renderToStaticMarkup(<ReadingTime at={at} />)).toBe(
    `<time class="readingTime" dateTime="${at}">10:34 AM PT</time>`,
  );
});

test("keeps the date with a retained lamp reading across Pacific midnight", () => {
  const at = ownerPost.created_at;
  const now = new Date(Date.parse(at) + 24 * 60 * 60_000).toISOString();
  const html = renderToStaticMarkup(<BuilderWaitLamp
    builder="B" now={now} readAt={at} lamp={{ on: "owner", at, reason: "Waiting on a review." }}
  />);
  expect(html).toContain(`Last read at <time class="readingTime" dateTime="${at}">10:34 AM PT</time> on Dec 4`);
});
