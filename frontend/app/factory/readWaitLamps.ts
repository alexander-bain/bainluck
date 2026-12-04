import { builderLanes, type NamedBuilder } from "./types";
import { addLanePosts, lampsFromPosts, type LanePost, type WaitLampReading } from "./waitLamps";

const ISSUE_API = "https://api.github.com/repos/alexander-bain/bainluck/issues";
// The browser checks once a minute. A 45-second shared reading keeps a
// healthy source under two minutes without polling between visits.
const READ_INTERVAL_MS = 45_000;
const READ_TIMEOUT_MS = 3_500;

type Page = { comments: unknown[]; last: number };
type IssueReading = {
  tail?: number;
  historyPage?: number;
  posts: Partial<Record<NamedBuilder, LanePost>>;
  reading?: WaitLampReading;
  attemptedAt: number;
  pending?: Promise<WaitLampReading | undefined>;
};

function lastPage(link: string | null, current: number) {
  const lastLink = /<([^>]+)>;\s*rel="last"/.exec(link ?? "")?.[1];
  const last = lastLink && Number(new URL(lastLink).searchParams.get("page"));
  return typeof last === "number" && Number.isSafeInteger(last) && last > current ? last : current;
}

export function createWaitLampReader(fetcher: typeof fetch = fetch, now = Date.now) {
  const issues = new Map<number, IssueReading>();

  async function refresh(issue: number, state: IssueReading) {
    const signal = AbortSignal.timeout(READ_TIMEOUT_MS);
    const pages = new Map<number, Page>();
    async function page(number: number) {
      const cached = pages.get(number);
      if (cached) return cached;
      const url = ISSUE_API + "/" + issue + "/comments?per_page=100&page=" + number;
      const response = await fetcher(url, {
        cache: "no-store", signal, headers: { Accept: "application/vnd.github+json" },
      });
      if (!response.ok) throw new Error("NOW could not be read");
      const comments: unknown = await response.json();
      if (!Array.isArray(comments)) throw new Error("NOW did not return comments");
      const result = { comments, last: lastPage(response.headers.get("link"), number) };
      pages.set(number, result);
      return result;
    }

    const first = state.tail ?? 1;
    const tail = (await page(first)).last;
    const posts = { ...state.posts };
    for (let number = tail; number >= (state.tail ?? tail); number--) {
      addLanePosts(posts, (await page(number)).comments);
    }

    // Resolve quieter builders from older pages. On a slow read, resume that
    // history next time while keeping what was already verified at the tail.
    let history = state.historyPage ?? tail - 1;
    while (history > 0 && !builderLanes.every(lane => posts[lane])) {
      try {
        addLanePosts(posts, (await page(history)).comments);
        history--;
      } catch {
        break;
      }
    }

    state.historyPage = history;
    state.tail = tail;
    state.posts = posts;
    state.reading = { at: new Date(now()).toISOString(), lamps: lampsFromPosts(posts) };
    return state.reading;
  }

  return async function read(issue: number | undefined) {
    if (!issue || !Number.isSafeInteger(issue) || issue < 1) return;
    const state: IssueReading = issues.get(issue) ?? { posts: {}, attemptedAt: -Infinity };
    issues.set(issue, state);
    if (state.pending) return state.pending;
    if (now() - state.attemptedAt < READ_INTERVAL_MS) return state.reading;
    state.attemptedAt = now();
    state.pending = refresh(issue, state).catch(() => state.reading).finally(() => {
      state.pending = undefined;
    });
    return state.pending;
  };
}

export const readWaitLamps = createWaitLampReader();
